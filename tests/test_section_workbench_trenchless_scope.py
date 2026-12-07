"""Trenchless exclusions must survive historical inputs and both main APIs."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from test_section_workbench_ui import ui, wait_for
from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.batch_cover_profiles import needs_cover_generation, prepare_batch_cover_profiles
from 土石方计算.services.earthwork_scope import TRENCHLESS_EXCLUSION_RULE, trenchless_exclusion
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.network_section_calculator import calculate_network_sections, section_result_publishable
from 土石方计算.services.pipe_axis_continuity import is_in_calculation_scope, inspect_pipe_axis_continuity
from 土石方计算.services.support_validation import support_required
from 土石方计算.services.workbench_calculator import calculate_workbench, prepare_workbench_inputs


def terrain():
    return TINModel(np.array([[-10.,-20.,10.],[60.,-20.,10.],[60.,20.,10.],[-10.,20.,10.]]),
                    np.array([[0,1,2],[0,2,3]]))


def pipe(identifier, start, end):
    return {"asset_id":identifier,"name":identifier,"kind":"pipe","source_type":"有压管道",
        "section_type":"circular_culvert","enabled":True,"station_start":start,"station_end":end,
        "section":{"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"material":"steel","pipe_count":1,"pipe_spacing":0.},
        "construction":{"installation_mode":"buried","target_mode":"restore_terrain","working_space_left":.5,
            "working_space_right":.5,"bedding_thickness":.1,"bedding_extension":.2,
            "excavation_slope_left":0.,"excavation_slope_right":0.},
        "alignment":{"elevation_reference":"pipe_axis"},
        "design_profile":{"reference":"pipe_axis","elements":[{"kind":"line","station_start":start,
            "station_end":end,"z_start":8.,"slope":0.}]}}


def network(assets, length=50.):
    return {"route_id":"route","alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":length,"y":0.}]),
            "assets":assets}


FIXED={"sampling_mode":"fixed","profile_step":10.,"max_refinements":0,"overlap_policy":"independent_sections"}


@pytest.mark.parametrize("facts,method",[
    ({"source_type":"顶管"},"顶管"),
    ({"structure_type":"定向钻"},"定向钻"),
    ({"construction":{"installation_mode":"pipe_jacking"}},"顶管"),
    ({"construction":{"construction_method":"HDD"}},"定向钻"),
    ({"original_fields":{"segment_type":"顶管"}},"顶管"),
    ({"original_fields":{"records":[{"structure_type":"有压管道","备注":"采用定向钻施工"}]}},"定向钻"),
])
def test_explicit_method_and_saved_pressure_remarks_are_auditable(facts,method):
    asset={**pipe("excluded",10.,20.),**facts};before=deepcopy(asset)
    record=trenchless_exclusion(asset,route_id="route")
    assert asset==before
    assert record["code"]==TRENCHLESS_EXCLUSION_RULE and record["construction_method"]==method
    assert record["station_start"]==10. and record["station_end"]==20.
    assert record["matched_source_field"] and record["matched_source_value"]
    assert record["original_asset_snapshot"]==before
    assert not is_in_calculation_scope(asset) and not support_required(asset)
    assert not needs_cover_generation(asset,None,{})


def test_normal_pressure_pipe_tunnels_and_aqueducts_keep_existing_scope():
    assert trenchless_exclusion(pipe("open",0.,10.)) is None
    assert trenchless_exclusion({"kind":"tunnel","source_type":"隧洞-圆形"}) is None
    assert trenchless_exclusion({"kind":"aqueduct","source_type":"渡槽-U形"}) is None
    assert is_in_calculation_scope(pipe("open",0.,10.))


@pytest.mark.parametrize("description",["双桥DN900定向钻前","双桥DN900定向钻后", "顶管段前明挖管",
    "与顶管相接的明挖管","邻近定向钻段的有压管道","定向钻出口连接段","不采用顶管施工"])
def test_adjacent_trenchless_references_do_not_exclude_normal_pressure_pipe(description):
    asset=pipe("open",0.,10.);asset["name"]=description
    asset["original_fields"]={"remarks":description}
    assert trenchless_exclusion(asset) is None
    assert is_in_calculation_scope(asset)


def test_explicit_method_still_excludes_even_when_its_name_describes_an_endpoint():
    asset=pipe("open",0.,10.);asset.update(name="定向钻出口",structure_type="定向钻")
    assert trenchless_exclusion(asset)["matched_source_field"]=="structure_type"


def mixed_inputs():
    retained=[pipe("before",0.,10.),pipe("middle",20.,30.),pipe("after",40.,50.)]
    # Missing profiles/materials are intentional: excluded design facts must
    # never be validated as open-cut or prevent calculation of the other spans.
    drill={"asset_id":"drill","name":"D","kind":"pipe","source_type":"有压管道",
        "section_type":"circular_culvert","station_start":10.,"station_end":20.,
        "construction":{"installation_mode":"hdd"},"original_fields":{"remarks":"定向钻穿越"}}
    jack={"asset_id":"jack","name":"J","kind":"pipe","section_type":"circular_culvert",
        "station_start":30.,"station_end":40.,"source_type":"顶管"}
    return network([retained[0],drill,retained[1],jack,retained[2]]),retained


def test_workbench_fixed_10m_excludes_both_methods_and_never_integrates_across_gaps():
    source,retained=mixed_inputs();before=deepcopy(source)
    _,payload=calculate_workbench(terrain(),source,accuracy=FIXED)
    _,reference=calculate_workbench(terrain(),network([pipe("reference",0.,30.)],30.),accuracy=FIXED)
    assert source["assets"]==before["assets"] and source["alignment"].to_dict()==before["alignment"].to_dict()
    assert {r["asset_id"] for r in payload["rows"]}=={"before","middle","after"}
    assert {r["asset_id"] for r in payload["excluded_assets"]}=={"drill","jack"}
    assert all(r["code"]==TRENCHLESS_EXCLUSION_RULE for r in payload["excluded_assets"])
    for role in ("excavation","backfill","embankment","total_fill"):
        assert payload[role+"_volume"]==pytest.approx(reference[role+"_volume"])
    assert sum(r["length"] for r in payload["segments"])==pytest.approx(30.)
    assert not any(r["station_start"]<20. and r["station_end"]>10. or
                   r["station_start"]<40. and r["station_end"]>30. for r in payload["segments"])
    assert all(r["length"]<=10. for r in payload["segments"])
    json.dumps(payload,ensure_ascii=False,allow_nan=False)


def test_direct_network_core_and_axis_scope_apply_the_same_exclusion():
    source,retained=mixed_inputs()
    for asset in source["assets"]:asset["workbench_geometry"]=True
    result=calculate_network_sections(terrain(),source,**FIXED)
    reference=calculate_network_sections(terrain(),network(retained),**FIXED)
    assert result.quantities["excavation_volume"]==pytest.approx(reference.quantities["excavation_volume"])
    assert {r["asset_id"] for r in result.to_dict()["excluded_assets"]}=={"drill","jack"}
    inspected=inspect_pipe_axis_continuity({"networks":[source]},scope="calculation")
    assert inspected["valid"]
    assert all(d.get("asset_id") not in {"drill","jack"} for d in inspected["diagnostics"])


def test_batch_cover_skips_trenchless_even_when_explicitly_selected():
    source,_=mixed_inputs();only=[a for a in source["assets"] if a["asset_id"] in {"drill","jack"}]
    original={"networks":[network(only)]}
    prepared,report=prepare_batch_cover_profiles(terrain(),original,asset_ids={"drill","jack"},only_pending=False)
    assert prepared["networks"][0]["assets"]==original["networks"][0]["assets"]
    assert report["valid"] and not report["completed"] and not report["failures"]
    assert {r["asset_id"] for r in report["skipped"]}=={"drill","jack"}
    assert all(r["code"]==TRENCHLESS_EXCLUSION_RULE for r in report["skipped"])


@pytest.mark.parametrize("kind",["顶管","定向钻"])
def test_source_import_excludes_raw_type_and_retains_station_reason(kind):
    nodes=[{"structure_type":kind,"name":"穿路","profile_row_id":str(s),"station_MC":s,"x":s,"y":0.}
           for s in (10.,20.)]
    source={"water_profile_panel":{"calculated_nodes":nodes}}
    before=deepcopy(source);result=import_workbench_project(source)
    assert source==before and not result["networks"]
    record,=result["excluded"]
    assert record["code"]==TRENCHLESS_EXCLUSION_RULE
    assert record["station_start"]==10. and record["station_end"]==20.
    assert record["construction_method"]==kind and kind in record["reason"]


def test_special_pressure_import_recognizes_construction_method_in_remarks():
    cfg={"name":"穿路管","structure_type":"有压管道","remarks":"采用顶管施工","start_mc":10.,"end_mc":20.,
         "ip_points":[{"x":10.,"y":0.,"chainage":10.},{"x":20.,"y":0.,"chainage":20.}]}
    result=import_workbench_project({"pressure_pipe_manager_data":{"pipes":{"P":cfg}}})
    assert not result["networks"]
    record,=result["excluded"]
    assert record["source_identity"]=="pressure:P" and record["construction_method"]=="顶管"
    assert record["matched_source_field"]=="remarks" and record["station_start"]==10.
    line, = record["plan_elements"]
    assert (line["start_xy"], line["end_xy"]) == ([10., 0.], [20., 0.])


@pytest.mark.parametrize("legacy", [False, True])
def test_terrain_plan_draws_both_trenchless_spans_after_reopening(ui, legacy):
    _, create, _, warnings = ui
    alignment = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 50., "y": 0., "turn_radius": 20.},
                                    {"x": 50., "y": 60.}])
    _, arc, _ = alignment.elements
    arc_start, arc_end = arc["station_start"], arc["station_end"]
    spans = [("有压管道", 0., arc_start), ("定向钻", arc_start, arc_end),
             ("有压管道", arc_end, 70.), ("顶管", 70., 90.), ("有压管道", 90., alignment.end_station)]
    nodes = []
    for index, (kind, start, end) in enumerate(spans):
        for offset, station in enumerate((start, end)):
            x, y = alignment.get_xy_at_station(station)
            nodes.append({"structure_type": kind, "name": f"{kind}{index}",
                          "profile_row_id": f"{index}-{offset}", "station_MC": station,
                          "x": x, "y": y, "section_params": {"D": 1.}})
        if kind == "定向钻":
            nodes[-2]["arc_geometry"] = {"start_chainage": start, "end_chainage": end,
                "start": arc["start_xy"], "end": arc["end_xy"], "center": arc["center_xy"],
                "radius": arc["radius"], "sweep_rad": arc["sweep_angle"], "clockwise": False}

    inputs = import_workbench_project({"water_profile_panel": {
        "plan_elements": alignment.elements, "calculated_nodes": nodes}})
    assert [(n["alignment"].start_station, n["alignment"].end_station) for n in inputs["networks"]] == [
        (0., arc_start), (arc_end, 70.), (90., alignment.end_station)]
    assert [record["construction_method"] for record in inputs["excluded"]] == ["定向钻", "顶管"]
    assert [record["plan_elements"][0]["kind"] for record in inputs["excluded"]] == ["arc", "line"]
    if legacy:
        for record in inputs["excluded"]:
            record.pop("plan_elements")

    panel = create()
    panel._inputs = inputs
    reopened = create()
    reopened.from_project_dict(json.loads(json.dumps(panel.to_project_dict())))
    axes, = reopened.terrain_figure.axes
    from app_渠系计算前端.earthwork.source_summary import route_length
    lengths = ((group, plan.start_station, plan.end_station) for group, plan in reopened._source_plans)
    assert route_length(lengths) == pytest.approx(alignment.total_length)
    labels = {line.get_label(): line for line in axes.lines}
    assert {"线路", "定向钻", "顶管"} <= labels.keys()
    drill = labels["定向钻"].get_xydata()
    assert len(drill) > 2
    np.testing.assert_allclose(drill[[0, -1]], [arc["start_xy"], arc["end_xy"]], atol=1e-9)
    np.testing.assert_allclose(np.linalg.norm(drill - np.asarray(arc["center_xy"]), axis=1), arc["radius"])
    np.testing.assert_allclose(labels["顶管"].get_xydata()[[0, -1]],
                               [alignment.get_xy_at_station(s) for s in (70., 90.)])
    assert not warnings


def test_all_trenchless_can_publish_bore_without_terrain_or_open_cut_sections():
    excluded = {**pipe("D", 0., 10.), "source_type": "定向钻", "D": 1.}
    result=calculate_network_sections(None,network([excluded],10.),**FIXED)
    payload=result.to_dict()
    assert section_result_publishable(payload) and payload["validation"]["trenchless_only"]
    assert not payload["sections"] and not payload["segments"]
    assert payload["excavation_volume"]==0.
    assert payload["trenchless_excavation_volume"]==pytest.approx(math.pi*.7**2*10.)


@pytest.mark.parametrize("archive_only", [False, True])
def test_trenchless_object_pages_edit_bore_parameters(ui, archive_only, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFormLayout

    app, create, _, warnings = ui
    panel = create()
    drill = {**pipe("钻孔", 10., 20.), "source_type": "定向钻", "D": .8}
    drill["design_profile"]["elements"][0]["slope"] = .75
    jacking = {**pipe("待核顶管", 20., 30.), "source_type": "顶管", "section": {}}
    archived = [trenchless_exclusion(jacking, route_id="route")]
    if archive_only:
        archived.append(trenchless_exclusion(drill, route_id="route"))
        networks = []
    else:
        networks = [network([pipe("明挖管", 0., 10.), drill], 30.)]
    panel._inputs = {"networks": networks, "excluded": archived}
    panel._refresh_assets()
    panel.resize(1120, 780)
    panel.show()
    panel.section_page_button.click()
    app.processEvents()
    tree = panel.preparation_tree
    card = panel.section_bore_card

    def open_object(identifier):
        item = panel._preparation_items[("route", identifier)]
        tree.scrollToItem(item)
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(item).center())
        wait_for(app, lambda: panel.section_views.currentWidget() is panel.section_object_summary
                 and panel.section_object_name.text() == identifier)
        assert panel.section_object_action.isHidden()
        assert panel.section_object_detail.isHidden()
        assert panel.section_object_span.text().endswith(panel._preparation_items[("route", identifier)].text(2))

    def edit(widget, value):
        widget.setFocus()
        widget.selectAll()
        QTest.keyClicks(widget, value)

    open_object("钻孔")
    assert card.isVisible()
    form = card.form
    assert [(form.itemAt(index, QFormLayout.LabelRole) or form.itemAt(index, QFormLayout.SpanningRole)).widget().text()
            for index in range(form.rowCount()) if form.isRowVisible(index)] == [
        "管体尺寸（mm）", "公称直径 DN（mm）", "尺寸来源", "圆孔开挖参数", "单侧预留（m）",
        "开挖洞径 = 公称直径 DN + 2 × 单侧预留（均按 m 换算）", "开挖直径（m）", "计量长度", "计量结果",
    ]
    assert not card.nominal_diameter.isReadOnly()
    assert card.nominal_diameter.text() == "800"
    assert not card.diameter_edit.isReadOnly() and not card.clearance_edit.isReadOnly()
    assert float(card.diameter_edit.text()) == pytest.approx(1.2)
    assert float(card.clearance_edit.text()) == .2
    assert card.length.text() == "12.500 m · 设计纵断面空间长度"
    assert card.length.toolTip() == "设计纵断面空间长度"
    assert card.volume.text() == "14.137 m³"
    assert not card.save_button.isEnabled()

    edit(card.diameter_edit, "-1")
    assert not card.save_button.isEnabled() and card.error.isVisible()
    QTest.mouseClick(card.cancel_button, Qt.LeftButton)
    assert card.volume.text() == "14.137 m³" and card.error.isHidden()

    edit(card.diameter_edit, "0.79")
    assert not card.save_button.isEnabled()
    assert card.error.isVisible() and "公称直径" in card.error.text()
    edit(card.diameter_edit, "0.8")
    assert float(card.clearance_edit.text()) == 0.
    assert card.save_button.isEnabled() and card.error.isHidden()
    edit(card.diameter_edit, "1.5")
    assert float(card.clearance_edit.text()) == pytest.approx(.35)
    assert card.volume.text() == "22.089 m³" and card.restore_button.isEnabled()
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: "apply")
    open_object("待核顶管")
    assert card.nominal_diameter.text() == ""
    assert card.nominal_diameter.placeholderText() == "待补公称直径"
    assert card.diameter_edit.text() == ""
    assert card.diameter_edit.placeholderText() == "待补公称直径"
    assert card.length.text() == "10.000 m · 设计纵断面空间长度" and card.volume.text() == "待计量"
    open_object("钻孔")
    assert card.nominal_diameter.text() == "800"
    assert card.diameter_edit.text() == "1.5" and card.save_button.isEnabled()
    assert float(card.clearance_edit.text()) == pytest.approx(.35)
    QTest.mouseClick(card.save_button, Qt.LeftButton)
    assert card.first_unapplied_edit() is None
    assert not card.save_button.isEnabled()
    QTest.mouseClick(card.restore_button, Qt.LeftButton)
    assert float(card.diameter_edit.text()) == pytest.approx(1.5)
    assert float(card.clearance_edit.text()) == pytest.approx(.35)
    assert not card.restore_button.isEnabled()
    QTest.mouseClick(card.cancel_button, Qt.LeftButton)
    assert card.diameter_edit.text() == "1.5"
    assert card.restore_button.isEnabled()

    edit(card.clearance_edit, "0.30")
    assert float(card.diameter_edit.text()) == pytest.approx(1.4)
    assert not card.restore_button.isEnabled()
    assert card.volume.text() == "19.242 m³"
    QTest.mouseClick(card.save_button, Qt.LeftButton)
    assert card.first_unapplied_edit() is None
    open_object("待核顶管")
    assert float(card.clearance_edit.text()) == .2
    edit(card.diameter_edit, "1.3")
    assert card.save_button.isEnabled()
    assert card.clearance_edit.text() == ""
    assert card.clearance_edit.placeholderText() == "待补公称直径"
    assert card.volume.text() == "13.273 m³"
    QTest.mouseClick(card.save_button, Qt.LeftButton)
    assert card.first_unapplied_edit() is None
    open_object("钻孔")
    assert float(card.clearance_edit.text()) == .3
    assert float(card.diameter_edit.text()) == pytest.approx(1.4)
    assert not warnings


def test_trenchless_subsections_keep_separate_edits(ui):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    app, create, _, warnings = ui
    panel = create()
    parts = [dict(pipe(identifier, start, end), source_type="顶管", name="分段顶管", D=nominal,
                  source_identity="原顶管", parent_asset_id="原顶管")
             for identifier, start, end, nominal in (("左段", 0., 10., .8), ("右段", 10., 20., .9))]
    panel._inputs = {"networks": [network(parts, 20.)]}
    panel._refresh_assets()
    panel.resize(1120, 780)
    panel.show()
    panel.section_page_button.click()
    app.processEvents()
    tree = panel.preparation_tree
    item = panel._preparation_items[("route", "原顶管")]
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(item).center())
    card = panel.section_bore_card
    wait_for(app, lambda: card.isVisible())
    assert card.span_choice.isVisible() and card.span_choice.count() == 2
    assert card.nominal_diameter.text() == "800"

    card.diameter_edit.selectAll()
    QTest.keyClicks(card.diameter_edit, "1.5")
    assert float(card.clearance_edit.text()) == pytest.approx(.35)
    first_key = card.first_unapplied_edit()
    card.span_choice.setCurrentIndex(1)
    assert card.nominal_diameter.text() == "900"
    assert float(card.diameter_edit.text()) == pytest.approx(1.3)
    assert float(card.clearance_edit.text()) == .2
    card.clearance_edit.selectAll()
    QTest.keyClicks(card.clearance_edit, "0.4")
    assert float(card.diameter_edit.text()) == pytest.approx(1.7)
    assert card.first_unapplied_edit() != first_key
    QTest.mouseClick(card.save_button, Qt.LeftButton)
    assert float(card.clearance_edit.text()) == .4
    assert card.first_unapplied_edit() == first_key
    assert card.select_edit(first_key)
    assert card.nominal_diameter.text() == "800"
    assert card.diameter_edit.text() == "1.5"
    assert float(card.clearance_edit.text()) == pytest.approx(.35)
    QTest.mouseClick(card.cancel_button, Qt.LeftButton)
    assert float(card.diameter_edit.text()) == pytest.approx(1.2)
    assert float(card.clearance_edit.text()) == .2
    assert card.first_unapplied_edit() is None
    assert not warnings


@pytest.mark.parametrize("saved_terrain_missing", [False, True])
def test_mixed_workbench_saves_bore_and_recalculates_open_cut_when_terrain_is_ready(
        ui, tmp_path, saved_terrain_missing):
    from openpyxl import load_workbook
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    app, create, _, warnings = ui
    panel = create()
    open_cut = pipe("明挖管", 0., 10.)
    bore = {**pipe("过路顶管", 10., 20.), "source_type": "顶管", "D": 1.}
    panel._inputs = {"networks": [network([open_cut, bore], 20.)]}
    delivery = tmp_path / "分项成果"
    panel.output_directory.setText(str(delivery))
    panel.auto_delivery.setChecked(True)
    missing = tmp_path / "暂不可用地形.npz"
    if saved_terrain_missing:
        panel.terrain_path.setText(str(missing))
        panel._terrain_identity = {"path": str(missing), "source_sha256": "f" * 64}
    panel._refresh_assets()
    QTest.mouseClick(panel.results_page_button, Qt.LeftButton)
    assert panel.calculate_button.isEnabled()
    assert panel.calculate_button.text() == "先算非开挖洞挖"
    assert "本次可算 1 段" in panel.preflight_count.text()
    assert not panel.results_source_button.isHidden()
    assert panel.results_source_button.text() == ("恢复地形" if saved_terrain_missing else "导入地形图")
    assert {panel.result_preflight_table.item(row, 3).text()
            for row in range(panel.result_preflight_table.rowCount())} == {"本次计量 · 非开挖", "待补地形"}
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())

    assert not warnings
    partial = panel._result
    assert panel._valid and partial["validation"]["trenchless_only"], panel.messages.toPlainText()
    assert not partial["sections"] and not partial["quantity_scope_complete"]
    assert partial["trenchless_excavation_volume"] == pytest.approx(math.pi * .7**2 * 10)
    (deferred,) = partial["calculation_deferred_assets"]
    assert (deferred["name"], deferred["code"], deferred["station_end"]) == ("明挖管", "missing_terrain", 10.)
    assert "地形" in deferred["reason"]
    from pathlib import Path
    folder = Path(panel.last_delivery_path)
    book = load_workbook(folder / "工程量.xlsx", data_only=True)
    assert any("明挖管" in row and any("地形" in str(value) for value in row)
               for sheet in book for row in sheet.values)
    book.close()

    restored = create()
    restored.load_input(folder / "工程量.xlsx")
    assert restored._valid and restored._result["input_hash"] == partial["input_hash"]
    assert restored._pending_terrain_path == (str(missing) if saved_terrain_missing else "")
    mesh = tmp_path / "补齐的计算地形.npz"
    tin = terrain()
    np.savez(mesh, points=tin.points, triangles=tin.triangles)
    restored.auto_delivery.setChecked(False)
    restored.load_terrain_path(mesh)
    wait_for(app, lambda: not restored.runner.isRunning())
    restored.start_calculation()
    wait_for(app, lambda: not restored.runner.isRunning())
    assert restored._valid and restored._result["sections"]
    assert restored._result["excavation_volume"] > 0 and not restored._result.get("calculation_deferred_assets")
    assert restored._result["trenchless_excavation_volume"] == partial["trenchless_excavation_volume"]


def test_no_terrain_or_measurable_bore_lists_both_missing_inputs(ui):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    app, create, _, warnings = ui
    panel = create()
    bore = {**pipe("待核顶管", 10., 20.), "source_type": "顶管", "section": {}}
    panel._inputs = {"networks": [network([pipe("明挖管", 0., 10.), bore], 20.)]}
    panel._refresh_assets()
    QTest.mouseClick(panel.results_page_button, Qt.LeftButton)
    assert not panel.calculate_button.isEnabled()
    assert "本次可算 0 段" in panel.preflight_count.text()
    assert panel.results_source_button.text() == "导入地形图"
    assert "缺少批量计算表公称直径" in panel.results_task_table.topLevelItem(0).text(0)
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    assert not panel.runner.isRunning() and panel._result is None

    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())

    assert not warnings and not panel._valid and panel._result is None
    assert "尚未导入计算地形" in panel.feedback.message_label.text()
    assert "待核顶管：缺少批量计算表公称直径" in panel.messages.toPlainText()
    assert panel.records_toggle.isChecked()


def test_overlapping_ordinary_pipe_cannot_reintroduce_a_trenchless_range():
    broad=pipe("broad",0.,50.);drill=pipe("D",10.,20.);drill["source_type"]="定向钻"
    with pytest.raises(ValueError,match="按非开挖起止桩拆分") as error:
        prepare_workbench_inputs(terrain(),network([broad,drill]))
    assert error.value.code=="trenchless_open_cut_scope_overlap"
    assert error.value.diagnostics[0]["station_start"]==10.


def test_saved_json_and_excel_keep_trenchless_extent_and_reason(tmp_path):
    import csv
    import ezdxf
    from openpyxl import load_workbook
    from 土石方计算.io.section_exporter import export_section_result
    source, _ = mixed_inputs()
    source["name"] = "测试支管"
    source["assets"][1]["D"] = source["assets"][3]["D"] = 0.7
    _, payload = calculate_workbench(terrain(), source, accuracy=FIXED)
    json_path=tmp_path/"quantities.json";xlsx_path=tmp_path/"quantities.xlsx"
    export_section_result(payload,json_path)
    export_section_result(payload,xlsx_path)
    reopened=json.loads(json_path.read_text(encoding="utf8"))
    assert reopened["excluded_assets"]==payload["excluded_assets"]
    workbook=load_workbook(xlsx_path,data_only=True)
    assert workbook.sheetnames == ["结构形式汇总", "分建筑物工程量", "结构分类汇总", "表土剥离区段"]
    stripping = list(workbook["表土剥离区段"].values)[1:-1]
    assert [(row[2], row[3]) for row in stripping] == [(0., 10.), (20., 30.), (40., 50.)]
    rows=list(workbook["分建筑物工程量"].values)[1:]
    for bore in payload["trenchless_excavation_rows"]:
        matches=[row for row in rows if row[1]==bore["construction_method"] and row[2]=="非开挖洞挖"]
        assert len(matches)==1 and matches[0][4]==pytest.approx(bore["trenchless_excavation_volume"])
    classification, group, total, separator, title, headers, *records = workbook["结构分类汇总"].values
    assert classification[0] == "结构分类" and group[0] == "有压管道"
    assert group[1:4] == (3, 30., pytest.approx(payload["excavation_volume"]))
    assert total[0] == "全线合计" and total[1:] == group[1:]
    assert all(value is None for value in separator) and title[0] == "非开挖洞挖明细"
    assert headers == ("线路", "建筑物", "施工方式", "起桩（m）", "终桩（m）", "计量长度（m）", "洞挖量（m³）",
                       "公称直径（mm）", "洞径（m）", "洞面积（m²）", "长度依据")
    saved_bores = {row[1]: dict(zip(headers, row)) for row in records}
    for bore in payload["trenchless_excavation_rows"]:
        saved = saved_bores[bore["name"]]
        assert saved["公称直径（mm）"] == pytest.approx(1000 * bore["pipe_diameter_m"])
        assert saved["线路"] == "测试支管" and saved["施工方式"] == bore["construction_method"]
        assert saved["起桩（m）"] == bore["station_start"] and saved["终桩（m）"] == bore["station_end"]
        assert saved["长度依据"] == "平面桩号差" and saved["计量长度（m）"] == bore["length_m"]
        assert saved["洞挖量（m³）"] == pytest.approx(bore["trenchless_excavation_volume"])
    workbook.close()
    csv_path=tmp_path/"quantities.csv";dxf_path=tmp_path/"quantities.dxf"
    export_section_result(payload,csv_path)
    audit=export_section_result(payload,dxf_path,drawing_options={"include_plan":False,"include_profile":False})
    with csv_path.open(encoding="utf-8-sig",newline="") as stream:
        csv_rows=list(csv.reader(stream))
    assert any("定向钻" in row and "10.0" in row and "20.0" in row for row in csv_rows)
    drawing=ezdxf.readfile(dxf_path)
    assert not drawing.audit().errors
    audit=json.loads(dxf_path.with_suffix(".dxf.audit.json").read_text(encoding="utf8"))
    assert audit["concise"] and not audit["excluded_scope"]
    bore_ids={row.get("asset_id") for row in payload["trenchless_excavation_rows"]}-{None}
    assert all(view["asset_id"] not in bore_ids for view in audit["sections"])
