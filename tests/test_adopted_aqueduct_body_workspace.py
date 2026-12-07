from copy import deepcopy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QToolButton

from app_渠系计算前端.earthwork.aqueduct_body_dialog import AqueductBodyDialog
from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from tests.workspace_history_host import undo_project, workspace_with_history
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from 土石方计算.services.aqueduct_body_takeoff import preview_body_range
from tests.test_aqueduct_frame_generation import asset


@pytest.fixture
def workbench():
    app = QApplication.instance() or QApplication([])
    part = asset()
    part.update(section_type="aqueduct_u", station_start=100., station_end=127.)
    part["section"].update(inner_radius=2.1, inner_height=3.9, base_thickness=0.44, wall_thickness=0.22,
                           aqueduct_body={"template_id": "SZ3", "spans": [12., 15.],
                                          "station_start": 100., "station_end": 127.,
                                          "overrides": {"Wall": 0.13}})
    board = workspace_with_history(inputs={"networks": [{"network_id": "route", "assets": [part]}]})
    board.use_workbench_navigation()
    board.show()
    app.processEvents()
    yield board
    board.dispose_workspace()
    board.runner.wait(3000)
    board.close()
    board.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


def test_waterstop_draft_survives_navigation_and_applies_only_after_validation(workbench):
    editor = workbench
    editor._restore_aqueduct_component("scope")
    panel = editor.scope_panel
    panel.material.setText("现场止水带")
    panel.single.setText("长度待核")
    state = editor.export_workspace_state()
    assert state["pending_draft"] and state["aqueduct_waterstop_drafts"]
    editor._restore_aqueduct_component("body")
    editor.discard_pending_draft()
    assert not editor.has_pending_draft()
    assert editor.restore_workspace_state(state)
    assert not editor.apply_waterstop_draft()
    assert panel.single.text() == "长度待核" and panel.message.text()
    panel.single.setText("4.25")
    assert editor.apply_waterstop_draft()
    stop = editor._current_part()["section"]["aqueduct_body"]["waterstop"]
    assert stop == dict(enabled=True,material="现场止水带",length_per_joint_m=4.25)
    assert not panel.export_draft(editor._asset())


def test_template_preview_inspection_and_edit_match_saved_body(workbench, monkeypatch):
    board = workbench
    board.station_edit.setText("119")
    board.view_mode.setCurrentIndex(board.view_mode.findData("model"))
    board._show_parametric_model()
    assert board.preview_stack.currentWidget() is board.body_model_view
    assert "中小型 U 形槽身" in board.ranges_table.item(0, 3).text()
    assert "第 2 跨" in board.view_status.text()
    assert board.body_diagram._parameters["Wall"] == .13
    assert board.body_diagram._span["net_length"] == 14.98
    contents = board.parameter_scroll.widget()
    labels = "\n".join(item.text() for item in contents.findChildren(QLabel))
    assert "内半径 0.7 m" in labels and "槽壁厚 0.13 m" in labels
    assert "手工净尺寸" in labels
    result = preview_body_range(board._current_part())
    for key in ("shell_m3", "ribs_m3", "haunches_m3", "ties_m3", "total_m3"):
        assert f"{result[key]:.3f} m³" in labels
    assert "选中工程对象" not in labels
    assert "section.base_thickness" not in board._parameter_edits
    assert "section.inner_height" not in board._parameter_edits
    assert board.net_override.isHidden() and board.net_restore.isHidden()
    assert "construction.excavation_slope_left" in board._parameter_edits
    assert "construction.working_space_left" in board._parameter_edits
    assert not board._parameter_edits["construction.working_space_left"].isVisibleTo(contents)
    assert board.aqueduct_body_button.property("ewRole") == "primary"
    assert board.parameter_panel.isAncestorOf(board.aqueduct_body_button)
    assert board.apply_button.isHidden() and board.discard_draft_button.isHidden()
    assert board.advanced_parameters_button.isHidden()
    board.set_inspection_mode(True)
    assert "内净高 1.3 m" in board.inspection_values.text()
    assert "3.9" not in board.inspection_values.text()
    assert "0.44" not in board.inspection_values.text()
    board.set_inspection_mode(False)

    visited = []
    def view_dimension(dialog):
        visited.append(dialog.table.currentRow())
        assert dialog.edits["Wall"].selectedText() == "0.13"
        assert dialog.edits["Wall"].text() == "0.13"
        return QDialog.Rejected
    monkeypatch.setattr(AqueductBodyDialog, "exec", view_dimension)
    board.body_diagram.parameterRequested.emit("Wall")
    assert visited == [1]

    def inspect_advanced(dialog):
        visited.append("advanced")
        assert dialog.parameter_groups["结构厚度"].isHidden()
        assert dialog.parameter_groups["断面尺寸"].isHidden()
        assert not dialog.parameter_groups["开挖与工作面"].isHidden()
        return QDialog.Rejected
    monkeypatch.setattr(AssetParameterDialog, "exec", inspect_advanced)
    board._advanced_parameters("施工参数")
    assert visited[-1] == "advanced"


def test_body_page_offers_only_adopted_section_and_resizes_vector_canvas(workbench):
    board = workbench
    row = next(i for i, scheme in enumerate(board._visible_schemes)
               if scheme["scheme_id"] == "tzk_aqueduct_u")
    board._choose_workbench_scheme(row)
    assert not board._explicit_scheme
    assert board.scheme_bar.isHidden() and board.view_mode.view().isRowHidden(board.view_mode.findData("source"))
    board._show_parametric_model()
    assert board.preview_stack.currentWidget() is board.body_model_view
    assert "施工图槽身" in board.view_status.text()
    assert "section.inner_radius" not in board._parameter_edits
    QApplication.processEvents()
    board.body_model_view.fit_to_window()
    fit_size = board.body_diagram.size()
    board.body_model_view.zoom(1.5)
    assert board.body_diagram.width() > fit_size.width()
    board.body_model_view.fit_to_window()
    assert board.body_diagram.size() == fit_size
    assert board.body_model_view.widget() is board.body_diagram


def test_scope_tab_updates_current_joints_and_exclusions_in_saved_inputs(workbench):
    from 土石方计算.services.aqueduct_components import quantity_rule_items

    board = workbench
    assert [board.channel_tabs.tabData(i) for i in range(board.channel_tabs.count())] == ["body", "columns", "scope"]
    board.channel_tabs.setCurrentIndex(2)
    board._start_preview()
    panel = board.scope_panel
    assert board.preview_stack.currentWidget() is panel
    assert board.start_edit.isHidden() and board.add_special_button.isHidden()
    assert "1 道伸缩缝" in panel.joints.text()
    panel.material.setText("紫铜止水")
    panel.single.setText("4.25")
    panel.generate.click()
    part = board._current_part()
    stop, = quantity_rule_items(part)
    assert (stop["quantity"], stop["material"], stop["station_start"]) == (4.25, "紫铜止水", 112.)
    assert "4.250 m" in panel.rows["joint_waterstop"][0].text()
    assert not panel.rows["joint_waterstop"][1].isEnabled()
    panel.remove.click()
    assert quantity_rule_items(board._current_part()) == []
    panel.rows["joint_waterstop"][1].click()
    assert board._current_part()["section"]["quantity_scope_not_applicable"] == ["joint_waterstop"]
    assert not panel.generate.isEnabled()
    editor = AqueductBodyDialog(board._current_part())
    assert not editor.waterstop_check.isEnabled()
    editor.reject()
    conflicting = deepcopy(board._current_part())
    conflicting["section"]["aqueduct_body"]["waterstop"]["enabled"] = True
    with pytest.raises(ValueError, match="不适用"):
        quantity_rule_items(conflicting)
    undo_project(board)
    assert not board._current_part()["section"].get("quantity_scope_not_applicable")


def test_scope_totals_include_only_current_route_and_its_generated_pits():
    from app_渠系计算前端.earthwork.aqueduct_scope import _scope_quantities

    source = asset()
    rows = [dict(asset_id=f"{route}-A", original_asset_id=source["asset_id"], route_id=route) for route in ("西", "东")]
    items = [dict(parent_asset_id=f"{route}-A", parent_route_id=route, asset_id=f"{route}-pit",
                  route_id="independent_pits", scope_category="foundation", unit="m3", quantity=value)
             for route, value in (("西", 10.), ("东", 20.))]
    totals, measured = _scope_quantities(source, "西", {"rows": rows, "quantity_items": items})
    assert measured and totals["foundation"] == {"m3": 10.}


def test_assembly_drawing_selects_and_opens_the_actual_pier(workbench, monkeypatch):
    from app_渠系计算前端.earthwork.aqueduct_substructure_dialog import AqueductSubstructureDialog
    from tests.test_aqueduct_mixed_substructure import mixed_project

    board = workbench
    tin, route, source = mixed_project()
    owner = board.updated_inputs["networks"][0]
    owner.update(assets=[source], alignment=route.to_dict())
    board._refresh_assets()
    board.set_preview_context(None, tin)
    board.channel_tabs.setCurrentIndex(1)
    board._start_preview()
    panel = board.assembly_panel
    assert board.preview_stack.currentWidget() is panel and panel.drawing.mode == "profile"
    panel.drawing.pierRequested.emit(3)
    assert panel.choice.currentIndex() == 3
    assert panel.rows[3]["label"] in board.pier_summary.text()
    panel.modes.setCurrentIndex(2)
    assert panel.drawing.mode == "pit" and panel.drawing.selected == 3
    visited = []
    def inspect(dialog):
        visited.append(dialog._draft()["pier_id"])
        dialog.reject()
        return QDialog.Rejected
    monkeypatch.setattr(AqueductSubstructureDialog, "exec", inspect)
    panel.drawing.pierActivated.emit(3)
    assert visited == [panel.rows[3]["pier_id"]]


def test_working_space_edit_and_restore_ordinary_geometry(workbench, monkeypatch):
    board = workbench
    cfg = deepcopy(board._current_part()["section"]["aqueduct_body"])
    path = "construction.working_space_left"
    contents = board.parameter_scroll.widget()
    contents.findChild(QToolButton, "localEarthworkToggle").click()
    assert board._parameter_edits[path].isVisibleTo(contents)
    board._parameter_edits[path].setText("0.75")
    board._parameter_changed(path)
    assert board.apply_button.isEnabled(), board.impact.text()
    board.body_mode.setCurrentIndex(0)
    assert board.body_mode.currentIndex() == 1 and board.has_pending_draft()
    assert board._parameter_edits[path].text() == "0.75"
    local_apply = contents.findChild(QPushButton, "applyLocalEarthwork")
    assert local_apply.isEnabled() and board.apply_button.isHidden()
    local_apply.click()
    assert board._current_part()["construction"]["working_space_left"] == .75
    assert board._current_part()["section"]["aqueduct_body"] == cfg

    board.simple_body_button.click()
    assert "aqueduct_body" not in board._current_part()["section"]
    assert board._parameter_edits["section.base_thickness"].text() == "0.44"
    assert board._parameter_edits["section.inner_height"].text() == "3.9"
    assert board._parameter_label("section.wall_thickness") == "槽壁厚（m）"
    assert board.body_mode.currentIndex() == 0
    assert board.aqueduct_body_button.text() == "启用施工图槽身算量…"
    board._show_parametric_model()
    assert board.preview_stack.currentWidget() is board.model_view

    # Cancelling the editor from the segmented control keeps the current mode.
    assert board._current_part()["section"]["archived_aqueduct_body"] == cfg
    def inspect_reopened(editor):
        assert editor.saved == cfg
        return QDialog.Rejected
    monkeypatch.setattr(AqueductBodyDialog, "exec", inspect_reopened)
    board.body_mode.setCurrentIndex(1)
    assert board.body_mode.currentIndex() == 0
    assert "aqueduct_body" not in board._current_part()["section"]
    undo_project(board)
    assert board._current_part()["section"]["aqueduct_body"] == cfg
    assert board.body_mode.currentIndex() == 1


def test_local_quantity_and_edits_follow_a_split_measurement_range(workbench):
    board = workbench
    route = board.updated_inputs["networks"][0]
    first = route["assets"][0]
    first.update(section_scheme_root_asset_id="group", station_end=109.)
    second = deepcopy(first)
    second.update(asset_id="second", station_start=109., station_end=127.)
    route["assets"].append(second)
    board._refresh_assets()
    board.station_edit.setText("105")
    board._station_changed()
    contents = board.parameter_scroll.widget()
    amount = preview_body_range(first)["total_m3"]
    assert f"{amount:.3f} m³" in contents.findChild(QLabel, "bodyTotalVolume").text()
    contents.findChild(QToolButton, "localEarthworkToggle").click()
    path = "construction.working_space_left"
    board._parameter_edits[path].setText("0.55")
    board._parameter_changed(path)
    QTest.keyClick(board._parameter_edits[path], Qt.Key_Return, Qt.ControlModifier)
    QTest.qWait(150)  # QPushButton animates keyboard-triggered clicks.
    parts = board.updated_inputs["networks"][0]["assets"]
    assert [(p["station_start"], p["station_end"], p["construction"]["working_space_left"]) for p in parts] == [
        (100., 109., .55), (109., 127., 0.)]
    assert board._parse(board.station_edit.text()) == 105.


@pytest.mark.parametrize("from_editor", [False, True])
def test_copy_preview_commits_once_and_undo_restores_both_routes(workbench, monkeypatch, from_editor):
    from app_渠系计算前端.earthwork.aqueduct_body_copy_dialog import CopyAqueductBodyDialog

    board = workbench
    route = board.updated_inputs["networks"][0]
    source = route["assets"][0]
    source["flow_section"] = "1"
    source["section"]["aqueduct_body"]["overrides"]["TieMode"] = 3
    target = deepcopy(source)
    target.update(asset_id="second", station_start=200., station_end=224.)
    target["section"].update(inner_radius=.72, inner_height=1.32)
    target["section"].pop("aqueduct_body")
    target["aqueduct_source_inputs"] = {"Q": 1.15, "n": .014, "slope_inv": 1000.}
    route["assets"].append(target)
    # Identical asset IDs and names are allowed on another route.
    other = deepcopy(target)
    other.update(asset_id=source["asset_id"], flow_section="2")
    board.updated_inputs["networks"].append({"network_id": "second-route", "assets": [other]})
    board._refresh_assets(("route", source["asset_id"]))
    before = deepcopy(board.updated_inputs)
    signals = []
    board.inputs_applied.connect(signals.append)
    assert not board.copy_body_button.isHidden()

    def choose_targets(dialog):
        assert dialog.table.rowCount() == 1
        dialog.scope.setCurrentIndex(2)
        assert dialog.table.rowCount() == 2
        dialog.select_all_button.click()
        assert dialog.apply_button.isEnabled(), [p.message for p in dialog.previews]
        dialog.apply_button.click()
        return dialog.result()

    def edit_source(dialog):
        dialog.edits["Wall"].setText("0.14")
        button = next(b for b in dialog.action_buttons.buttons() if "复用" in b.text())
        button.click()
        return dialog.result()

    monkeypatch.setattr(AqueductBodyDialog, "exec", edit_source)
    button = board.aqueduct_body_button if from_editor else board.copy_body_button
    monkeypatch.setattr(CopyAqueductBodyDialog, "exec", lambda _: QDialog.Rejected)
    button.click()
    assert board.updated_inputs == before and not signals
    monkeypatch.setattr(CopyAqueductBodyDialog, "exec", choose_targets)
    button.click()
    assert len(board.project_host.edit_history.undo) == len(signals) == 1
    left, right = board.updated_inputs["networks"]
    source_cfg = left["assets"][0]["section"]["aqueduct_body"]
    assert source_cfg["overrides"]["Wall"] == (.14 if from_editor else .13)
    for part in (left["assets"][1], right["assets"][0]):
        cfg = part["section"]["aqueduct_body"]
        assert cfg["overrides"]["Wall"] == source_cfg["overrides"]["Wall"]
        assert cfg["spans"] == [12., 12.] and cfg["hydraulics"]["Q"] == 1.15
        assert cfg["overrides"]["R"] == .72
    undo_project(board)
    assert len(signals) == 1 and serialize_inputs(board.updated_inputs) == serialize_inputs(before)


def test_stale_batch_target_leaves_all_inputs_and_history_untouched(workbench):
    board = workbench
    before = deepcopy(board.updated_inputs)
    part = board._current_part()
    changed = deepcopy(part)
    changed["section"]["aqueduct_body"]["overrides"]["Wall"] = .16
    board._commit_aqueduct_part(part, changed, "body", "复用",
                                copied_bodies={("removed-route", "removed-target"): {}}, project_presets=[])
    assert board.updated_inputs == before
    assert not board.project_host.edit_history.undo and "重新打开预演" in board.notice.text()


def test_project_preset_is_committed_with_body_and_works_without_its_catalog(workbench, monkeypatch):
    board = workbench
    before = deepcopy(board.updated_inputs)
    def name_preset(dialog):
        dialog.edits["Wall"].setText("0.15")
        dialog.save_current_preset("支渠标准槽身", 15.)
        dialog.apply_button.click()
        return dialog.result()

    monkeypatch.setattr(AqueductBodyDialog, "exec", name_preset)
    board.aqueduct_body_button.click()
    assert len(board.project_host.edit_history.undo) == 1
    record, = board.updated_inputs["aqueduct_body_presets"]
    part = board._current_part()
    config = part["section"]["aqueduct_body"]
    assert config["template_id"] == "SZ3" and config["preset_id"] == record["preset_id"]
    assert config["preset_name"] == "支渠标准槽身"
    assert "支渠标准槽身" in board.ranges_table.item(0, 3).text()
    adopted = preview_body_range(part)
    standalone = AqueductBodyDialog(part, project_presets=[])
    assert standalone._result["total_m3"] == pytest.approx(adopted["total_m3"])
    standalone.apply_button.click()
    assert standalone.asset["section"]["aqueduct_body"]["overrides"] == config["overrides"]
    undo_project(board)
    assert serialize_inputs(board.updated_inputs) == serialize_inputs(before)
