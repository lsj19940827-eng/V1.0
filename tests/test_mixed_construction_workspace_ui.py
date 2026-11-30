"""Design-source imports expose each structure's construction workspace on the same rail."""
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFormLayout

from app_渠系计算前端.earthwork.special_pipe_materials_widget import SpecialPipeMaterialsWidget
from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from test_section_workbench_ui import inputs, ui, wait_for
from 土石方计算.adapters.workbench_sources import import_workbench_project


_CHANNEL_STRUCTURES = ("明渠-梯形", "暗涵-矩形", "暗涵-圆形", "渡槽-矩形", "隧洞-圆形", "倒虹吸")
_PIPE_STRUCTURES = ("有压管道", "定向钻", "顶管")


def _design_snapshot(structures):
    nodes = [
        {"structure_type": kind, "name": kind, "profile_row_id": f"{index}-{station}",
         "station_MC": station, "x": station, "y": 0., "structure_height": 2.,
         "bottom_elevation": 8., "top_elevation": 10.,
         "section_params": {"B": 2., "D": 1.4, "m": 1.5}}
        for index, kind in enumerate(structures)
        for station in (index * 20., index * 20. + 19.)
    ]
    return {"water_profile_panel": {"calculated_nodes": nodes}}


def _design_inputs(structures):
    return import_workbench_project(_design_snapshot(structures))


def _open_object(app, panel, row):
    if panel.workflow_stack.currentWidget() is not panel.section_page:
        panel.section_page_button.click()
    tree = panel.preparation_tree
    item = panel._preparation_items[(row.route_id, row.asset_id)]
    tree.scrollToItem(item)
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(item).center())
    app.processEvents()


def test_channel_secondary_fields_follow_the_last_common_field(ui):
    app, create, _, _ = ui
    panel = create()
    panel._inputs = inputs()
    panel._refresh_assets()
    panel.show()
    _open_object(app, panel, panel._section_preparation().rows[0])
    editor = panel._section_workspace
    for widget in (editor, editor.workspace_body_scroll.viewport(), editor.parameter_scroll.widget()):
        assert widget.grab().toImage().pixelColor(1, 1).name() == "#ffffff"
    form = editor.parameter_scroll.widget().layout()
    toggle = editor._extra_parameters
    split, _ = form.getWidgetPosition(toggle)
    for path in ("section.base_thickness", "section.wall_thickness_left", "section.wall_thickness_right"):
        assert form.getWidgetPosition(editor._parameter_edits[path])[0] < split
    details = [form.itemAt(row, QFormLayout.FieldRole).widget() for row in range(split + 1, form.rowCount())]
    assert editor._parameter_edits["construction.bedding_extension"] in details
    assert all(not form.isRowVisible(field) for field in details)
    assert editor.focus_parameter("construction.bedding_extension")
    assert toggle.isChecked() and all(form.isRowVisible(field) for field in details)


def test_pipe_station_row_fits_a_narrow_scrolling_sidebar(ui):
    from test_default_section_schemes import source
    from app_渠系计算前端.earthwork.section_preparation import _BADGE_ROLE

    app, create, _, _ = ui
    panel = create()
    panel._inputs = source()
    panel._refresh_assets()
    panel.resize(1070, 630)
    panel.show()
    row = panel._section_preparation().rows[0]
    _open_object(app, panel, row)
    item = panel._preparation_items[row.route_id, row.asset_id]
    assert item.data(0, _BADGE_ROLE) == "真实纵断面"
    assert panel.pipe_general.parameter_scroll.widget().grab().toImage().pixelColor(1, 1).name() == "#ffffff"
    panel.pipe_tabs.setCurrentIndex(2)
    page = panel.pipe_segments
    page.open_add()
    page.schemes.setCurrentIndex(0)
    page.scroll.setFixedWidth(270)
    page.add_station_row_button.click()
    app.processEvents()
    button = page.station_remove_buttons[1]
    page.scroll.ensureWidgetVisible(button)
    app.processEvents()
    viewport = page.scroll.viewport()
    assert viewport.grab().toImage().pixelColor(1, 1).name() == "#ffffff"
    assert page.scroll.horizontalScrollBar().maximum() == 0
    assert viewport.rect().contains(button.rect().translated(button.mapTo(viewport, QPoint())))
    assert button.width() == button.height() == 26
    assert button.toolTip() == button.accessibleName() == "删除第 2 行桩号"
    button.click()
    assert len(page.station_edits) == 1


@pytest.mark.parametrize("structures", [_CHANNEL_STRUCTURES, _PIPE_STRUCTURES,
    _CHANNEL_STRUCTURES + _PIPE_STRUCTURES], ids=["channels", "pipes", "mixed"])
def test_imported_objects_open_their_construction_workspaces_without_adopting_edits(ui, structures, monkeypatch):
    app, create, _, warnings = ui
    material_contexts = []
    monkeypatch.setattr(SpecialPipeMaterialsWidget, "set_context",
                        lambda *args, **kwargs: material_contexts.append(args))
    panel = create()
    panel._inputs = _design_inputs(structures)
    panel._refresh_assets()
    panel.resize(1180, 800)
    panel.show()
    app.processEvents()
    baseline = serialize_inputs(panel._inputs)
    rows = {row.name: row for row in panel._section_preparation().rows if row.name in structures}
    assert set(rows) == set(structures)
    for name in structures:
        row = rows[name]
        _open_object(app, panel, row)
        if row.is_bore:
            assert panel.section_views.currentWidget() is panel.section_object_summary
        elif name in ("倒虹吸", "有压管道"):
            assert panel.section_views.currentWidget() is panel.pipe_page
            assert panel.pipe_title.text() == name
            assert panel.pipe_general.isVisible()
        else:
            assert panel.section_views.currentWidget() is panel.section_scroll
            editor = panel._section_workspace
            assert editor.selected_asset_id() == row.asset_id
            assert editor.selected_route_id() == row.route_id
            assert panel.section_title.text() == name
            assert row.route_name in panel.section_span.text() and row.span in panel.section_span.text()
            assert editor.preview_stack.currentWidget().isVisible(), name
            assert any(field.isVisible() and not field.isReadOnly()
                       for field in editor._parameter_edits.values()), name
        assert not panel.route_profile_page.isVisible()
        assert not panel.pipe_special_page.isVisible()
    assert serialize_inputs(panel._inputs) == baseline
    assert not material_contexts and not warnings


def test_channel_and_pipe_changes_stay_with_their_owner_on_leaving(ui, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = _design_inputs(("明渠-梯形", "有压管道", "定向钻"))
    panel._refresh_assets()
    panel.resize(1180, 800)
    panel.show()
    app.processEvents()
    rows = {row.name: row for row in panel._section_preparation().rows}
    baseline = serialize_inputs(panel._inputs)
    field = "construction.working_space_left"

    _open_object(app, panel, rows["明渠-梯形"])
    editor = panel._section_workspace
    channel_width = editor._parameter_edits[field]
    channel_width.selectAll()
    QTest.keyClicks(channel_width, "0.43")
    assert editor.has_pending_draft()

    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: "apply")
    _open_object(app, panel, rows["有压管道"])
    pipe_width = panel.pipe_general.edits[field]
    pipe_width.selectAll()
    QTest.keyClicks(pipe_width, "0.67")
    assert panel.pipe_general.first_unapplied_edit()

    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: "stay")
    _open_object(app, panel, rows["定向钻"])
    assert panel.section_views.currentWidget() is panel.pipe_page
    assert pipe_width.text() == "0.67"
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: "discard")
    _open_object(app, panel, rows["定向钻"])
    assert panel.section_views.currentWidget() is panel.section_object_summary
    _open_object(app, panel, rows["明渠-梯形"])
    assert panel.section_views.currentWidget() is panel.section_scroll
    assert panel._section_workspace._parameter_edits[field].text() == "0.43"
    _open_object(app, panel, rows["有压管道"])
    assert panel.section_views.currentWidget() is panel.pipe_page
    assert panel.pipe_general.edits[field].text() != "0.67"
    _type(panel.pipe_general.edits[field], "0.67")

    panel.pipe_general.save_button.click()
    _open_object(app, panel, rows["明渠-梯形"])
    editor = panel._section_workspace
    assert editor._parameter_edits[field].text() == "0.43"
    assert not editor.has_pending_draft()
    adopted = {asset["name"]: asset["construction"]["working_space_left"]
               for _, asset in panel._all_assets()}
    assert adopted == {"明渠-梯形": .43, "有压管道": .67}
    assert serialize_inputs(panel._inputs)["excluded"] == baseline["excluded"]
    assert not warnings


def test_switching_ordinary_objects_reuses_prepared_workspace(ui, monkeypatch):
    from app_渠系计算前端.earthwork import workbench_panel

    app, create, _, _ = ui
    panel = create()
    names = ("明渠-梯形", "暗涵-矩形", "渡槽-矩形", "隧洞-圆形")
    panel._inputs = _design_inputs(names)
    panel._refresh_assets()
    panel.resize(1180, 800)
    panel.show()
    app.processEvents()
    rows = {row.name: row for row in panel._section_preparation().rows}
    _open_object(app, panel, rows[names[0]])
    editor = panel._section_workspace
    serialize = Mock(wraps=workbench_panel.serialize_inputs)
    preview_context = Mock(wraps=panel._workspace_preview_context)
    bind_preview_context = Mock(wraps=editor.set_preview_context)
    prepare_defaults = Mock(wraps=editor._prepare_editing_defaults)
    monkeypatch.setattr(workbench_panel, "serialize_inputs", serialize)
    monkeypatch.setattr(panel, "_workspace_preview_context", preview_context)
    monkeypatch.setattr(editor, "set_preview_context", bind_preview_context)
    monkeypatch.setattr(editor, "_prepare_editing_defaults", prepare_defaults)

    for name in (*names[1:], *reversed(names)):
        _open_object(app, panel, rows[name])
        assert panel._section_workspace is editor
        assert editor.selected_asset_id() == rows[name].asset_id
        assert panel.section_title.text() == name

    assert serialize.call_count == 0
    assert preview_context.call_count == 0
    assert bind_preview_context.call_count == 0
    assert prepare_defaults.call_count == 0

    panel.step.setValue(panel.step.value() + 2)
    _open_object(app, panel, rows[names[1]])
    _open_object(app, panel, rows[names[2]])

    assert panel._section_workspace is editor
    assert preview_context.call_count == 1
    assert bind_preview_context.call_count == 1


def test_reimported_design_replaces_ordinary_workspace_inputs(ui):
    app, create, _, warnings = ui
    snapshot = _design_snapshot(("明渠-梯形", "暗涵-矩形"))
    panel = create(project_provider=lambda: snapshot)
    assert panel.import_current_project()
    panel.resize(1180, 800)
    panel.show()
    app.processEvents()
    rows = {row.name: row for row in panel._section_preparation().rows}
    channel = "明渠-梯形"
    _open_object(app, panel, rows[channel])
    old = panel._section_workspace
    path = "section.inner_width"
    assert old._parameter_edits[path].text() == "2"

    for node in snapshot["water_profile_panel"]["calculated_nodes"]:
        if node["name"] == channel:
            node["section_params"]["B"] = 3.4
    assert panel.import_current_project()
    rows = {row.name: row for row in panel._section_preparation().rows}
    _open_object(app, panel, rows[channel])
    editor = panel._section_workspace
    assert editor is not old and editor._parameter_edits[path].text() == "3.4"
    _open_object(app, panel, rows["暗涵-矩形"])
    _open_object(app, panel, rows[channel])
    assert panel._section_workspace is editor and editor._parameter_edits[path].text() == "3.4"
    assert not warnings


def _type(field, text):
    field.selectAll()
    QTest.keyClicks(field, text)


def test_channel_flow_sections_restore_interrupted_draft_and_apply_the_selected_range(ui):
    from test_construction_flow_sections import _project

    app, create, _, warnings = ui
    panel = create()
    panel._inputs = import_workbench_project(_project("明渠-梯形"))
    panel._refresh_assets()
    panel.resize(1180, 800)
    panel.show()
    app.processEvents()
    first, second = panel._section_preparation().rows
    assert (first.flow_section, second.flow_section) == ("第1流量段", "第2流量段")
    _open_object(app, panel, first)
    editor = panel._section_workspace
    path = "construction.working_space_left"
    editor.channel_tabs.setCurrentIndex(1)
    _type(editor._parameter_edits[path], "0.43")
    editor.start_edit.setText("2")
    editor.end_edit.setText("8")

    restored = create()
    restored.from_project_dict(panel.to_project_dict())
    restored.resize(1180, 800)
    restored.show()
    app.processEvents()
    editor = restored._section_workspace
    assert editor._parameter_edits[path].text() == "0.43"
    assert editor.start_edit.text() == "2" and editor.end_edit.text() == "8"
    assert editor.apply_button.isEnabled()
    editor.apply_button.click()
    changed = [asset for _, asset in restored._all_assets()
               if asset["construction"].get("working_space_left") == .43]
    assert [(asset["flow_section"], asset["station_start"], asset["station_end"])
            for asset in changed] == [("1", 2., 8.)]
    _open_object(app, restored, second)
    _type(editor._parameter_edits[path], "0.67")
    assert editor._parameter_edits[path].text() == "0.67"
    assert not warnings


def test_gate_workspace_reference_calculator_and_applied_quantities(ui, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel.auto_delivery.setChecked(False)
    panel._inputs = inputs()
    channel = panel._inputs["networks"][0]["assets"][0]
    channel.update(flow_section="1", enabled=False)
    channel["water_profile_lining"] = dict(base_thickness=.24, wall_thickness_left=.27, wall_thickness_right=.29)
    gates = [{"asset_id": f"G{flow}", "name": name, "section_type": "sluice_gate", "kind": "gate",
              "gate_station": 105., "gate_design_flow": 2., "flow_section": str(flow),
              "section": {}, "construction": {}}
             for flow, name in ((1, "进水闸"), (2, "分水闸"))]
    gates[1]["gate_channel_inputs"] = {"flow": 2., "roughness": .016, "slope_inverse": 2500., "increase_percent": 30.}
    gates[1]["water_profile_lining"] = dict(base_thickness=.31, wall_thickness_left=.31, wall_thickness_right=.31)
    panel._inputs["networks"][0]["assets"].extend(gates)
    panel._refresh_assets()
    panel.resize(1180, 800)
    panel.show()
    app.processEvents()
    gate_rows = {row.name: row for row in panel._section_preparation().rows if row.structure == "闸"}
    _open_object(app, panel, gate_rows["进水闸"])
    page = panel.gate_page
    assert panel.section_views.currentWidget() is page
    assert page.calculator.isHidden()
    assert page.edits["section.base_thickness"].text() == "0.36"
    assert page.edits["section.inner_width"].text() == "2"
    assert not panel._workspace_has_draft()
    _type(page.edits["construction.gate_length"], "4")
    _type(page.edits["section.wall_thickness_left"], "0.35")
    _type(page.edits["construction.gate_lining_multiplier"], "2")
    assert page.edits["section.wall_thickness_left"].text() == "0.35"
    assert page.edits["section.wall_thickness_right"].text() == "0.58"
    wall = page.edits["section.wall_thickness_left"]
    wall.selectAll()
    QTest.keyClick(wall, Qt.Key_Backspace)
    wall.editingFinished.emit()
    assert wall.text() == "0.54"
    assert "K0+103 ～ K0+107" in page.span.text()

    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: "apply")
    _open_object(app, panel, gate_rows["分水闸"])
    assert page.calculator.isVisible()
    assert page.calculator.fields["flow"].text() == "2.0"
    assert page.calculator.fields["roughness"].text() == "0.016"
    assert page.calculator.fields["increase_percent"].text() == "30.0"
    assert float(page.edits["section.inner_width"].text()) > 0
    assert page.edits["section.base_thickness"].text() == "0.465"
    _type(page.calculator.fields["increase_percent"], "35")
    page.calculator.calculate_button.click()
    page.calculator.apply_button.click()
    assert float(page.edits["section.inner_width"].text()) > 0
    assert float(page.edits["section.inner_height"].text()) > 0
    _type(page.edits["construction.gate_length"], "6")
    _type(page.edits["section.wall_thickness_left"], "0.4")
    page.apply_button.click()
    _open_object(app, panel, gate_rows["进水闸"])
    assert float(page.edits["construction.gate_length"].text()) == 4.
    assert float(page.edits["construction.gate_lining_multiplier"].text()) == 2.
    assert panel._gate_entry("N", "G1")[1]["construction"]["gate_length"] == 4.
    restored = create()
    restored.from_project_dict(panel.to_project_dict())
    assert restored.section_views.currentWidget() is restored.gate_page
    panel, page = restored, restored.gate_page
    assert float(page.edits["construction.gate_length"].text()) == 4.
    page.apply_button.click()
    assert not panel._workspace_has_draft()
    panel._open_section_preparation_item("N", "G2")
    assert page.calculator.fields["increase_percent"].text() == "35"

    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid, panel.messages.toPlainText()
    assert panel._result["validation"]["sluice_gate_only"]
    first = [item for item in panel._result["quantity_items"] if item["asset_id"] == "G1"]
    assert [item["quantity"] for item in first] == pytest.approx([4 * (2 + .54 + .58) * .48, 4 * .54, 4 * .58])
    second = [item for item in panel._result["quantity_items"] if item["asset_id"] == "G2"]
    assert second[0]["input_snapshot"]["base_thickness"] == pytest.approx(.465)
    assert second[0]["input_snapshot"]["wall_thickness_left"] == pytest.approx(.4)
    assert set(item["flow_section"] for item in panel._result["quantity_items"]) == {"1", "2"}
    assert not warnings


def test_gate_prefill_follows_water_profile_lining_after_refresh(ui):
    app, create, _, warnings = ui
    source = _design_snapshot(("明渠-梯形",))
    profile = source["water_profile_panel"]
    for node in profile["calculated_nodes"]:
        node["flow_section"] = "1"
    profile["calculated_nodes"].append({"profile_row_id": "gate", "name": "节制闸", "structure_type": "节制闸",
                                        "station_MC": 20., "x": 20., "y": 0., "flow_section": "1"})
    settings = {"wall_t": .32}
    profile["extra_caches"] = {"custom_struct_thickness": {"trap_channel": settings}}
    panel = create(project_provider=lambda: source)
    panel.show()
    assert panel.import_current_project()
    row = next(row for row in panel._section_preparation().rows if row.structure == "闸")
    panel._open_section_preparation_item(row.route_id, row.asset_id)
    page = panel.gate_page
    assert page.edits["section.base_thickness"].text() == "0.48"
    _type(page.edits["construction.gate_length"], "4")
    _type(page.edits["section.wall_thickness_left"], "0.61")
    page.apply_button.click()

    settings["wall_t"] = .36
    assert panel.import_current_project()
    panel._open_section_preparation_item(row.route_id, row.asset_id)
    app.processEvents()
    assert page.edits["section.base_thickness"].text() == "0.54"
    assert page.edits["section.wall_thickness_right"].text() == "0.54"
    assert page.edits["section.wall_thickness_left"].text() == "0.61"
    assert not warnings
