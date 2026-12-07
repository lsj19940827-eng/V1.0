"""Exercise the 1280×820 workbench and a saved aqueduct with actual survey coordinates."""
from copy import deepcopy
import json
import math
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel

from app_渠系计算前端.earthwork.channel_batch_parameters import ChannelBatchParametersDialog
from app_渠系计算前端.project_codec import ProjectCodec
from calc_渠系计算算法内核.渡槽设计 import quick_calculate_rect
from test_section_workbench_ui import inputs, ui, wait_for
from test_workbench_transition_connections import node, source
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
from 土石方计算.services.section_scheme_bindings import apply_section_scheme
from 土石方计算.services.section_scheme_catalog import load_section_schemes
from tests.test_aqueduct_frame_generation import weathering_layout


def open_row(panel, row):
    item = panel._preparation_items[row.route_id, row.asset_id]
    panel.preparation_tree.scrollToItem(item)
    panel._preparation_object_clicked(item, 0)


def test_overview_channel_draft_transition_and_full_route_profile(ui, monkeypatch, tmp_path):
    app, create, _, warnings = ui
    transition = {"is_transition": True, "structure_type": "渐变段", "name": "-",
                  "station_MC": 20., "transition_length": 5., "bottom_elevation": 0.}
    project = source([node("明渠-梯形", "上游渠道", s) for s in (0., 9.)] +
                     [node("隧洞-圆拱直墙型", "洞口", s) for s in (10., 20.)] + [transition] +
                     [node("有压管道", "压力管", s, bottom=0.) for s in (25., 35.)])
    for record in project["merged_panel"]["calculated_nodes"][:2]:
        record["section_params"] = {"B": 1.8, "m": 1.5}
    panel = create(project_provider=lambda: project)
    panel.resize(1280, 820)
    panel.show()
    assert panel.import_current_project()
    terrain = tmp_path / "混合线路受控地形.npz"
    np.savez(terrain, points=[[-20., -20., 101.], [55., -20., 104.], [55., 20., 105.], [-20., 20., 103.]],
             triangles=[[0, 1, 2], [0, 2, 3]])
    panel.load_terrain_path(terrain)
    wait_for(app, lambda: not panel.runner.isRunning())
    panel.section_page_button.click()
    assert panel.section_views.currentWidget() is panel.preparation_overview
    rows = panel._section_preparation().rows
    channel = next(row for row in rows if row.name == "上游渠道")
    connection = next(row for row in rows if row.transition_id)
    open_row(panel, channel)
    app.processEvents()
    editor = panel._section_workspace
    assert editor.channel_tabs.tabText(0) == "标准断面与参数" and editor.start_edit.isHidden()
    assert editor.support_button.isVisible() and "已配 0 条" in editor.support_button.text()
    assert editor.apply_button.isVisible() and panel.rect().contains(editor.apply_button.mapTo(panel, editor.apply_button.rect().center()))
    assert panel.grab().save(str(tmp_path / "渠道对象1280x820.png"))
    editor.channel_tabs.setCurrentIndex(1)
    assert editor.start_edit.isVisible() and editor.end_edit.isVisible()
    editor.channel_tabs.setCurrentIndex(0)
    path = "construction.excavation_slope_left"
    field = editor._parameter_edits[path]
    field.selectAll()
    QTest.keyClicks(field, "0.73")
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: pytest.fail("浏览对象时应保留草稿"))
    panel.section_page_button.click()
    assert panel.section_views.currentWidget() is panel.preparation_overview
    open_row(panel, channel)
    app.processEvents()
    editor = panel._section_workspace
    assert editor._parameter_edits[path].text() == "0.73"
    editor.apply_button.click()
    adopted = next(a for _, a in panel._all_assets() if a.get("name") == channel.name)
    assert adopted["construction"]["excavation_slope_left"] == .73
    panel.section_page_button.click()
    pending = next(row for row in rows if row.transition_state == "待设置")
    open_row(panel, pending)
    app.processEvents()
    assert panel.section_views.currentWidget() is panel.connection_page
    inline = panel.connection_page.widget()
    assert inline.focus_id == pending.transition_id and inline.preview.isVisible()
    assert "中点至净内底" in inline.depth_label.text()
    assert inline.apply_current_button.isVisible()
    assert panel.grab().save(str(tmp_path / "单段连接1280x820.png"))
    key, = panel._preparation_channel_profile_items
    panel._show_channel_profile(key)
    app.processEvents()
    page = panel.route_profile_page
    assert page.source_box.isVisible() and not page.isAncestorOf(panel.pipe_profile_editor)
    assert page._group.members and len(page.chart._boundaries) >= 3
    assert page.source_choice.count() >= 1 and not warnings
    page.open_source.click()
    assert panel.section_views.currentWidget() is panel.pipe_profile_page
    settings = panel.pipe_profile_editor
    settings.depth.setValue(2.8)
    assert settings.depth.value() == 2.8
    settings.apply.click()
    wait_for(app, lambda: not panel.runner.isRunning())
    panel._show_channel_profile(key)
    wait_for(app, lambda: not panel.runner.isRunning() and bool(page.chart._ground) and
             any(role == "cover" for role, _ in page.chart._design_styles))
    assert panel.section_views.currentWidget() is page
    assert page.chart.draft_notice.isHidden()
    ground, = page.chart._ground
    assert ground[0].x() == 0. and ground[-1].x() == 35.
    assert any(connection.name in label for _, label in page.chart._boundaries)
    assert page.chart.height() >= 165 and page.source_choice.isVisible()
    assert panel.grab().save(str(tmp_path / "全线设计纵断面1280x820.png"))


def test_batch_same_shape_writes_manual_fields_only_to_checked_reaches(ui):
    data = inputs()
    owner = data["networks"][0]
    original = owner["assets"][0]
    owner["assets"].extend([
        {**deepcopy(original), "asset_id": "B", "station_start": 110., "station_end": 120.},
        {**deepcopy(original), "asset_id": "C", "section_type": "trapezoidal_channel"}])
    owner["assets"][1]["construction"]["bank_top_width_left"] = .52
    dialog = ChannelBatchParametersDialog(data)
    dialog.shape.setCurrentIndex(dialog.shape.findData("rectangular_channel"))
    assert dialog.targets.count() == 2
    check, edit = dialog.fields["bank_top_width"]
    assert "2 / 2" in dialog.targets_label.text()
    assert not edit.text() and edit.placeholderText() == "各段当前值不同"
    dialog.targets.item(1).setCheckState(Qt.Unchecked)
    assert "1 / 2" in dialog.targets_label.text() and edit.text() == "0.3"
    check.setChecked(True)
    edit.setText("abc")
    dialog.accept()
    assert edit.property("ewRole") == "danger" and dialog.updated_inputs is None
    edit.setText("0.82")
    dialog.accept()
    assert dialog.result() == QDialog.Accepted
    a, b, c = dialog.updated_inputs["networks"][0]["assets"]
    assert a["construction"]["bank_top_width_left"] == a["construction"]["bank_top_width_right"] == .82
    assert a["drawing_user_overrides"]["construction.bank_top_width_right"] == .82
    assert b == owner["assets"][1] and c == owner["assets"][2]
    assert original["construction"]["bank_top_width_left"] == .3


@pytest.mark.parametrize("shape,kind,key,path", [
    ("rectangular_culvert", "culvert", "base_thickness", "section.base_thickness"),
    ("circular_culvert", "culvert", "working_space", "construction.working_space_left"),
    ("arch_tunnel", "tunnel", "excavation_clearance", "construction.excavation_clearance"),
    ("sluice_gate", "gate", "gate_length", "construction.gate_length"),
])
def test_non_channel_batch_edits_only_selected_structure(ui, shape, kind, key, path):
    data = inputs()
    first = data["networks"][0]["assets"][0]
    part = {**deepcopy(first), "asset_id": "second", "section_type": shape, "kind": kind,
            "station_start": 110., "station_end": 120.}
    if shape == "sluice_gate":
        part.update(station_start=115., station_end=115., gate_station=115.)
    data["networks"][0]["assets"].append(part)
    editor = ChannelBatchParametersDialog(data)
    try:
        editor.shape.setCurrentIndex(editor.shape.findData(shape))
        assert editor.targets.count() == 1
        check, field = editor.fields[key]
        assert not check.isHidden()
        check.setChecked(True)
        field.setText("0.45")
        editor.accept()
        assert editor.result() == QDialog.Accepted, editor.message.text()
        before, updated = editor.updated_inputs["networks"][0]["assets"]
        group, name = path.split(".")
        assert updated[group][name] == .45
        assert before == first and part[group].get(name) != .45
        if shape == "sluice_gate":
            assert path in updated["gate_user_overrides"]
    finally:
        editor.close()


def test_channel_applies_rounded_survey_bounds_and_exact_typed_special_range(ui, monkeypatch):
    app, create, _, warnings = ui
    lower, upper = 2984.783376819471, 3018.0616192593875
    project = source([node("明渠-矩形", "渠道", s) for s in (lower, upper)])
    panel = create(project_provider=lambda: project)
    panel.show()
    assert panel.import_current_project()
    panel.section_page_button.click()
    row = next(row for row in panel._section_preparation().rows if row.name == "渠道")
    open_row(panel, row)
    app.processEvents()
    editor = panel._section_workspace
    field = editor._parameter_edits["construction.working_space_left"]
    field.selectAll()
    QTest.keyClicks(field, "x")
    assert editor.impact.isVisible() and not editor.apply_button.isEnabled()
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: pytest.fail("浏览对象时应保留草稿"))
    panel.section_page_button.click()
    assert panel.section_views.currentWidget() is panel.preparation_overview
    open_row(panel, row)
    app.processEvents()
    editor = panel._section_workspace
    field = editor._parameter_edits["construction.working_space_left"]
    assert field.text() == "x" and not editor.apply_button.isEnabled()
    field.selectAll()
    QTest.keyClicks(field, "0.81")
    assert editor.apply_button.isEnabled(), editor.impact.text()
    editor.apply_button.click()
    asset, = [asset for _, asset in panel._all_assets()]
    assert (asset["station_start"], asset["station_end"]) == (lower, upper)
    assert asset["construction"]["working_space_left"] == .81
    editor.channel_tabs.setCurrentIndex(1)
    editor.start_edit.setText("2990.1234")
    editor.end_edit.setText("3000.125")
    field = editor._parameter_edits["construction.working_space_left"]
    field.selectAll()
    QTest.keyClicks(field, "0.93")
    assert editor.apply_button.isEnabled(), editor.impact.text()
    editor.apply_button.click()
    parts = sorted((a["station_start"], a["station_end"], a["construction"]["working_space_left"])
                   for _, a in panel._all_assets())
    assert parts == [(lower, 2990.1234, .81), (2990.1234, 3000.125, .93), (3000.125, upper, .81)]
    assert not warnings


def test_adopted_connection_opens_editable_section_and_tracks_missing_terrain(ui, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs()
    asset = panel._inputs["networks"][0]["assets"][0]
    asset["transition_candidate_id"] = "link-1"
    panel._inputs["transition_candidates"] = [{
        "candidate_id": "link-1", "route_id": "N", "asset_id": "A", "name": "进口连接",
        "station_start": 100., "station_end": 110., "status": "applied"}]
    panel._refresh_assets()
    panel.show()
    panel.section_page_button.click()
    row = next(row for row in panel._section_preparation().rows if row.transition_id == "link-1")
    tree_item = panel._preparation_items[row.route_id, row.asset_id]
    assert "已采用" in tree_item.text(3) and "待补地形" in tree_item.text(3)
    open_row(panel, row)
    app.processEvents()
    assert panel.section_views.currentWidget() is panel.section_scroll
    editor = panel._section_workspace
    assert editor.selected_asset_id() == "A" and panel.connection_settings_button.isVisible()
    field = editor._parameter_edits["construction.working_space_left"]
    field.selectAll()
    QTest.keyClicks(field, "0.93")
    assert editor.apply_button.isEnabled(), editor.impact.text()
    editor.apply_button.click()
    assert panel._inputs["networks"][0]["assets"][0]["construction"]["working_space_left"] == .93
    panel.connection_settings_button.click()
    assert panel.section_views.currentWidget() is panel.connection_page
    assert panel.connection_page.widget().focus_id == "link-1" and not warnings
    panel._source_hash = "adopted-design"
    panel._workbench_design_stale = True
    panel.section_page_button.click()
    assert "待更新设计" in panel._preparation_items[row.route_id, row.asset_id].text(3)


def test_circular_culvert_mm_edits_and_legacy_metre_draft(ui, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    asset = panel._inputs["networks"][0]["assets"][0]
    asset.update(kind="culvert", section_type="circular_culvert")
    asset["section"] = {"nominal_diameter_m": .8, "wall_thickness": .01, "earthwork_envelope_only": True,
                        "outer_diameter": .82, "pipe_count": 1}
    panel._refresh_assets()
    panel.show()
    panel.section_page_button.click()
    panel._open_section_preparation_item("N", "A")
    app.processEvents()
    editor = panel._section_workspace
    dn, wall = "section.nominal_diameter_m", "section.wall_thickness"
    assert [editor._parameter_edits[k].text() for k in (dn, wall)] == ["800", "10"]
    assert all("mm" in editor._parameter_label(k) for k in (dn, wall))
    warning = editor.parameter_scroll.widget().findChild(QLabel, "nominalUnitWarning")
    editor._parameter_edits[dn].setText("0.8")
    assert warning.isVisible() and "20 mm" in warning.text()
    editor._parameter_edits[dn].setText("800")
    assert warning.isHidden()
    field = editor._parameter_edits[wall]
    field.selectAll()
    QTest.keyClicks(field, "12")
    state = editor.export_workspace_state()
    assert state["pipe_dimension_unit"] == "mm" and state["parameter_text"][wall] == "12"
    del state["pipe_dimension_unit"]
    state["parameter_text"].update({dn: "0.8", wall: "0.012"})
    assert editor.restore_workspace_state(state)
    assert editor._parameter_edits[wall].text() == "12"
    assert editor.apply_button.isEnabled(), editor.impact.text()
    editor.apply_button.click()
    adopted = panel._inputs["networks"][0]["assets"][0]
    assert adopted["section"]["wall_thickness"] == .012 and adopted["section"]["nominal_diameter_m"] == .8
    assert not warnings


@pytest.mark.parametrize("count", [1, 2])
def test_circular_culvert_edits_adopt_actual_individual_pipe_dimensions(ui, monkeypatch, count):
    from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
    from 土石方计算.services.section_geometry import pipe_specs, section_structure

    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    asset = panel._inputs["networks"][0]["assets"][0]
    asset.update(kind="culvert", section_type="circular_culvert", workbench_geometry=True)
    rows = [{"nominal_diameter_m": nominal, "wall_thickness": wall, "material": "concrete",
             "outer_diameter": nominal+.02, "construction_wall_thickness_m": .01,
             "material_outer_diameter_m": nominal+.01} for nominal, wall in ((.8,.008),(.6,.005))[:count]]
    asset["section"] = {"pipe_count":count, "pipe_spacing":.4, "nominal_diameter_m":.75,
                        "wall_thickness":.007, "material":"concrete", "pipes":rows}
    panel._refresh_assets()
    panel.show()
    panel.section_page_button.click()
    panel._open_section_preparation_item("N", "A")
    app.processEvents()
    editor = panel._section_workspace
    dn, wall = "section.nominal_diameter_m", "section.wall_thickness"
    if count == 1:
        for key, original, adopted in ((dn,"800","900"), (wall,"8","12")):
            field = editor._parameter_edits[key]
            assert field.text() == original
            field.selectAll()
            QTest.keyClicks(field, adopted)
    else:
        assert dn not in editor._parameter_edits and wall not in editor._parameter_edits
        def edit_second_pipe(dialog):
            assert dialog.pipe_table.rowCount() == 2
            dialog.pipe_table.item(1, 6).setText("900")
            dialog.pipe_table.item(1, 2).setText("12")
            dialog.accept()
            return dialog.result()
        monkeypatch.setattr(AssetParameterDialog, "exec", edit_second_pipe)
        editor.advanced_parameters_button.click()
    assert editor.apply_button.isEnabled(), editor.impact.text()
    editor.apply_button.click()
    adopted_asset = panel._inputs["networks"][0]["assets"][0]
    section = adopted_asset["section"]
    pipes = pipe_specs(section)
    actual = pipes[-1]
    assert (actual["nominal_diameter_m"], actual["outer_diameter"], actual["wall_thickness"]) == pytest.approx((.9,.92,.012))
    if count == 2:
        assert (pipes[0]["nominal_diameter_m"], pipes[0]["wall_thickness"]) == pytest.approx((.8,.008))
    geometry = section_structure(adopted_asset, elevation=10., arc_segments=256)
    assert geometry["outer"].bounds[2]-geometry["outer"].bounds[0] == pytest.approx(.92 if count==1 else .82+.4+.92)
    expected_concrete = sum(math.pi * (pipe["material_outer_diameter_m"]-pipe["wall_thickness"])*pipe["wall_thickness"]
                            for pipe in pipes)
    assert geometry["materials"]["concrete"].area == pytest.approx(expected_concrete, rel=.001)
    assert not warnings


def _liujia_aqueduct():
    path = Path(__file__).parents[1] / "data/南峰寺_支渠_20260304_123847.qxproj"
    rows = [row for row in ProjectCodec.read(path)["batch_panel"]["input_rows"] if row[2] == "刘家沟"]
    assert len(rows) == 2
    left, right = (tuple(map(float, row[4:6])) for row in rows)
    length = math.dist(left, right)
    section = quick_calculate_rect(*map(float, rows[0][6:9]), *map(float, rows[0][18:20]),
                                  depth_width_ratio=float(rows[0][14]), chamfer_angle=float(rows[0][15]),
                                  chamfer_length=float(rows[0][16]))
    assert section["success"]
    # Original batch contains coordinates and hydraulics. Elevation datum, soil,
    # foundation layout and change of invert below are controlled test inputs.
    nodes = []
    for row, station in zip(rows, (0., length), strict=True):
        invert = 100.-station/float(row[8])
        nodes.append({**node(row[3], row[2], station, bottom=invert),
                      "x": float(row[4]), "y": float(row[5]), "structure_height": section["H_total"],
                      "top_elevation": invert+section["H_total"], "section_params": {"B": section["B"]}})
    return source(nodes), np.asarray((left, right))


def test_liujia_aqueduct_frames_foundation_pits_saved_binding_and_stale_tabs(ui, tmp_path, monkeypatch):
    app, create, _, warnings = ui
    project, xy = _liujia_aqueduct()
    panel = create(project_provider=lambda: project)
    panel.show()
    panel.resize(1280, 820)
    assert panel.import_current_project()
    lo, hi = xy.min(axis=0)-20., xy.max(axis=0)+20.
    terrain = tmp_path / "刘家沟受控地形.npz"
    np.savez(terrain, points=[[lo[0], lo[1], 96.], [hi[0], lo[1], 96.],
                              [hi[0], hi[1], 96.], [lo[0], hi[1], 96.]],
             triangles=[[0, 1, 2], [0, 2, 3]])
    panel.load_terrain_path(terrain)
    wait_for(app, lambda: not panel.runner.isRunning())
    owner, asset = panel._all_assets()[0]
    route = owner.get("route_id") or owner["network_id"]
    scheme = next(item for item in load_section_schemes() if item["scheme_id"] == "tzk_aqueduct_rect")
    panel._inputs = apply_section_scheme(panel._inputs, route_id=route, asset_id=asset["asset_id"],
        station_start=asset["station_start"], station_end=asset["station_end"], scheme=scheme,
        overrides={"section.inner_width": 2.4, "section.source_review_confirmed": True})
    owner, asset = panel._all_assets()[0]
    config = weathering_layout("weak")
    config["stations"] = [10., 24.]
    config["foundation"] = {"enabled": True, "length_m": 2., "width_m": 2., "material": "concrete", "grade": "C25",
        "pit_construction": {**{f"{key}_{side}": 0. for key in ("working_space", "excavation_slope")
                               for side in ("left", "right", "front", "back")},
                             "bedding_thickness": 0., "bedding_extension": 0.}}
    owner["assets"][0] = generate_aqueduct_frames(asset, panel._tin, layout=config, alignment=owner["alignment"])
    panel._refresh_assets()
    panel.auto_delivery.setChecked(False)
    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning(), timeout=60)
    assert panel._valid, panel.messages.toPlainText()
    pit_rows = [row for row in panel._result["rows"] if row.get("generated_aqueduct_foundation")]
    assert len(pit_rows) == 4
    assert sum(r["concrete_volume"] for r in pit_rows) == pytest.approx(12.8)
    assert sum(r["excavation_volume"] for r in pit_rows) == pytest.approx(73.6)
    assert sum(r["backfill_volume"] for r in pit_rows) == pytest.approx(57.76)
    panel._open_section_preparation_item(route, asset["asset_id"])
    app.processEvents()
    editor = panel._section_workspace
    editor.channel_tabs.setCurrentIndex(1)
    wait_for(app, lambda: not editor._debounce.isActive() and not editor.runner.isRunning())
    assert editor.frame_button.isVisible() and editor.aqueduct_component_summary.isVisible()
    assert "基坑开挖 73.600" in editor.aqueduct_component_summary.text()
    assert editor.channel_tabs.tabText(1) == "排架、基础与基坑"
    assert editor.preview_stack.currentWidget() is editor.assembly_panel
    assert len(editor.assembly_panel.rows) == 2
    assert panel.grab().save(str(tmp_path / "渡槽扩大基础1280x820.png"))
    destination = tmp_path / "复核.qxproj"
    destination.write_text(json.dumps({**project, "version": "2.0", "earthwork_panel": panel.to_project_dict()},
                                      ensure_ascii=False), encoding="utf8")
    restored = create(project_provider=lambda: project)
    restored.show()
    restored.from_project_dict(ProjectCodec.read(destination)["earthwork_panel"])
    before = deepcopy(restored._all_assets()[0][1]["section"]["aqueduct_frame_layout"])
    assert restored._valid
    for design in project["merged_panel"]["calculated_nodes"]:
        design["bottom_elevation"] += 1.
        design["top_elevation"] += 1.
    assert restored.import_current_project()
    assert not restored._valid
    owner, asset = restored._all_assets()[0]
    assert asset["section"]["inner_width"] == 2.4
    assert asset["section_scheme_binding"]["scheme_id"] == scheme["scheme_id"]
    assert asset["section"]["aqueduct_frame_layout"] == before
    restored._open_section_preparation_item(route, asset["asset_id"])
    wait_for(app, lambda: restored._section_workspace is not None)
    restored_editor = restored._section_workspace
    assert "需重新生成" in restored_editor.channel_tabs.tabText(1)
    restored_editor.channel_tabs.setCurrentIndex(1)
    original_station = restored_editor.station_edit.text()
    for invalid in ("9999", ""):
        restored_editor.station_edit.setText(invalid)
        restored_editor.station_edit.editingFinished.emit()
        assert [restored_editor.channel_tabs.tabData(i) for i in range(restored_editor.channel_tabs.count())] == [
            "body", "columns", "scope"]
        assert "需重新生成" in restored_editor.channel_tabs.tabText(1)
        assert restored_editor.channel_tabs.currentIndex() == 1
        assert not restored_editor.frame_button.isEnabled()
    restored_editor.station_edit.setText(original_station)
    restored_editor.station_edit.editingFinished.emit()
    assert restored_editor.frame_button.isEnabled()
    assert restored_editor.preview_stack.currentWidget() is restored_editor.stale_panel
    assert restored_editor.regenerate_button.isVisible()
    restored_editor.regenerate_button.click()
    updated = restored._all_assets()[0][1]
    assert "需重新生成" not in restored_editor.channel_tabs.tabText(1)
    assert len(updated["section"]["discrete_components"]) == 8
    assert updated["section"]["aqueduct_frame_layout"]["generated_snapshot"]["columns"][0]["height_m"] == pytest.approx(
        before["generated_snapshot"]["columns"][0]["height_m"]+1.)
    assert not warnings
