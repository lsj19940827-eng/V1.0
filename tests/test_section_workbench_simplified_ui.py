"""The short quantity workflow stays usable without changing calculation inputs."""
from copy import deepcopy
import threading

import pytest
from PySide6.QtCore import Qt, QPoint, QRect, QTimer
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFrame, QLabel, QMessageBox, QPushButton
from qfluentwidgets import MessageBox

from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from app_渠系计算前端.earthwork.workbench_workflow import WorkbenchWorkflowMixin
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from test_section_workbench_ui import ui, inputs, wait_for, terrain_file, ready


def attach_inputs(panel, assets=None):
    panel._inputs = inputs(pipe=assets is not None)
    if assets is not None:
        panel._inputs["networks"][0]["assets"] = assets
    panel._refresh_assets()


@pytest.mark.parametrize(("label", "decision"), [
    ("应用全部修改并继续", "apply"), ("逐项处理", "review"), (None, "stay"),
])
def test_draft_leave_dialog_choices_and_escape(ui, label, decision):
    app, create, _, _ = ui
    panel = create()
    panel.show()
    visible = []

    def choose():
        box = panel.findChild(MessageBox)
        if isinstance(box, MessageBox):
            buttons = {button.text(): button for button in box.buttonGroup.findChildren(QPushButton)}
            visible.extend(buttons)
            if label in buttons:
                buttons[label].click()
            else:
                QTest.keyClick(box, Qt.Key_Escape)

    QTimer.singleShot(0, choose)
    assert WorkbenchWorkflowMixin._draft_leave_decision(panel) == decision
    assert set(visible) == {"应用全部修改并继续", "逐项处理", "留在此页"}


def mixed_pipes():
    first = inputs(pipe=True)["networks"][0]["assets"][0]
    result = []
    for identifier, kind, shape in (
        ("selected", "pressure_pipe", "circular_siphon"),
        ("same-form", "pressure_pipe", "circular_siphon"),
        ("different-kind", "siphon", "circular_siphon"),
        ("different-shape", "pressure_pipe", "circular_channel"),
    ):
        asset = deepcopy(first)
        asset.update(asset_id=identifier, name=identifier, kind=kind, section_type=shape)
        result.append(asset)
    return result


def test_preparation_overview_follows_terrain_and_selected_ranges(ui, terrain_file):
    app, create, _, _ = ui
    panel = create()
    attach_inputs(panel)
    panel._show_preparation_overview()
    assert panel.parameter_overview.topLevelItem(0).text(5) == "待补地形"
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel.parameter_overview.topLevelItem(0).text(5) == "可算"
    panel._apply_inclusion([panel._all_assets()[0][1]], False)
    assert panel.parameter_overview.topLevelItem(0).text(5) == "不计"


def test_top_steps_keep_the_object_rail_for_construction(ui):
    app, create, _, _ = ui
    panel = create()
    panel.resize(1440, 1050)
    panel.show()
    app.processEvents()

    steps = panel.workflow_buttons
    assert all(button.isVisible() for button in steps)
    assert [button.text() for button in steps] == ["1 工程与地形", "2 断面与施工", "3 算量与成果"]
    assert all(button.parentWidget() is panel.workflow_stepper for button in steps)
    assert not panel.workbench_rail.isVisible() and panel.workbench_calculate.text() == "检查断面 →"
    assert not panel.workbench_calculate.isEnabled()
    assert panel.load_button.property("sourcePrimary") and not panel.terrain_button.property("sourcePrimary")
    assert panel.workflow_stack.currentIndex() == 0 and steps[0].isChecked()
    assert all(button.isEnabled() for button in steps)
    assert panel.terrain_button.isEnabled()
    assert not panel.calculate_button.isEnabled()
    assert all(widget.isVisible() for widget in (
        panel.import_button, panel.load_button, panel.terrain_button,
        panel.terrain_canvas, panel.centerline_source_button,
    ))
    for badge, title in ((panel.design_badge, "设计资料"), (panel.terrain_badge, "计算地形")):
        card = badge.parentWidget()
        assert isinstance(card, QFrame) and card.accessibleName() == title
        label = next(label for label in card.findChildren(QLabel) if label.text() == title)
        assert label.geometry().right() < badge.x()
        assert abs(label.geometry().center().y() - badge.geometry().center().y()) <= 1
    assert panel.design_badge.parentWidget().findChildren(QPushButton) == [panel.import_button, panel.load_button]
    assert panel.terrain_mode.count() == 1
    assert panel.terrain_mode.currentText() == "等高点+等高线（自动处理）"
    assert not hasattr(panel, "terrain_settings_button")
    assert panel.centerline_source_button.text() == "剖纵断面"
    assert not panel.step.isVisible()
    assert not any(hasattr(panel, name) for name in (
        "setup_button", "advanced_controls", "more_button", "details_button"))
    assert not panel.cancel_button.isVisible()
    for index in (1, 2, 0):
        steps[index].click()
        assert panel.preparation_tree.isVisible() == (index == 1)


def test_save_shortcut_applies_draft_and_writes_project(ui, tmp_path, monkeypatch):
    app, create, _, _ = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    panel.show()
    panel.activateWindow()
    panel.section_page_button.click()
    panel._show_pipe_segments("N", "A")
    assert panel.workbench_calculate.property("ewRole") == "secondary"
    field = panel.pipe_general.edits["construction.working_space_left"]
    from app_渠系计算前端.project_manager import ProjectManager
    from app_渠系计算前端.project_codec import ProjectCodec
    manager = panel.project_manager = ProjectManager(panel)
    manager._current_path = str(tmp_path / "草稿工程.qxproj")
    monkeypatch.setattr(manager, "_get_panel", lambda slot, **_: panel if slot == "earthwork_panel" else None)
    monkeypatch.setattr(manager, "_collect_project_data", lambda: {"version": "2.0", "earthwork_panel": panel.to_project_dict()})
    receipts = []
    manager.status_message.connect(receipts.append)
    action = QAction(panel)
    action.setShortcut("Ctrl+S")
    action.triggered.connect(manager.save_project)
    panel.addAction(action)
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(field, "0.83")
    app.processEvents()
    assert panel._workspace_has_draft() and field.property("ewDirty")
    QTest.keyClick(field, Qt.Key_S, Qt.ControlModifier)
    app.processEvents()
    assert panel._inputs["networks"][0]["assets"][0]["construction"]["working_space_left"] == .83
    assert not panel._workspace_has_draft()
    assert receipts[-1] == "已应用修改并保存工程"
    saved = ProjectCodec.read(manager._current_path)["earthwork_panel"]
    assert saved["workbench_inputs"]["networks"][0]["assets"][0]["construction"]["working_space_left"] == .83
    field = panel.pipe_general.edits["construction.working_space_left"]
    field.selectAll()
    QTest.keyClicks(field, "-2")
    QTest.keyClick(field, Qt.Key_S, Qt.ControlModifier)
    assert panel._workspace_has_draft() and field.property("ewInvalid")
    assert ProjectCodec.read(manager._current_path)["earthwork_panel"]["workbench_inputs"] == saved["workbench_inputs"]


def test_channel_design_profile_is_one_line_entry_and_restores_as_a_separate_view(ui):
    from 土石方计算.services.design_profiles import normalize_design_profile

    app, create, _, _ = ui
    panel = create()
    project = inputs()
    network = project["networks"][0]
    following = deepcopy(network["assets"][0])
    following.update(asset_id="B", station_start=112., station_end=120.,
                     design_profile=normalize_design_profile(
                         [{"station": 112., "elevation": 8.}, {"station": 120., "elevation": 8.}],
                         reference="inner_invert"))
    network["assets"].append(following)
    panel._inputs = project
    panel._refresh_assets()
    panel.show()
    panel.section_page_button.click()
    app.processEvents()

    key, = panel._preparation_channel_profile_items
    item = panel._preparation_channel_profile_items[key]
    tree = panel.preparation_tree
    assert item.text(0) == "设计纵断面"
    assert item.text(2) == "K0+100.000 ～ K0+120.000"
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(item).center())
    app.processEvents()
    wait_for(app, lambda: bool(panel.route_profile_page._preview._profiles))
    assert panel.section_views.currentWidget() is panel.route_profile_page
    assert [(line[0], line[-1]) for line, _ in panel.route_profile_page._preview._profiles] == [
        (100., 110.), (112., 120.)]

    reopened = create()
    reopened.from_project_dict(panel.to_project_dict())
    assert reopened.section_views.currentWidget() is reopened.route_profile_page
    assert reopened.preparation_tree.currentItem() is reopened._preparation_channel_profile_items[key]

    ordinary = panel._preparation_items[("N", "A")]
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(ordinary).center())
    app.processEvents()
    assert panel.section_views.currentWidget() is panel.section_scroll
    assert not panel.route_profile_page.isVisible()


def test_confirmation_returns_to_the_missing_design_or_terrain_control(ui, terrain_file, monkeypatch):
    app, create, _, _ = ui
    panel = create()
    panel.show()
    panel._navigate_workflow(2)
    app.processEvents()
    assert panel.empty_project_actions.isVisible()
    buttons = {b.text(): b for b in panel.empty_project_actions.findChildren(QPushButton)}
    opened = []
    monkeypatch.setattr(panel, "choose_input", lambda: opened.append(True))
    buttons["打开项目文件"].click()
    assert opened == [True]

    attach_inputs(panel)
    panel._navigate_workflow(2)
    assert panel.results_source_button.isVisible()
    assert panel.results_source_button.text() == "导入地形图"
    panel.results_source_button.click()
    assert panel.terrain_button.hasFocus()
    panel.terrain_path.setText(str(terrain_file))
    panel._navigate_workflow(2)
    assert not panel.results_source_button.isVisible()
    assert panel.calculate_button.isEnabled()


def test_section_and_result_actions_follow_current_task(ui):
    app, create, _, _ = ui
    panel = create()
    panel.resize(1440, 1050)
    panel.show()
    app.processEvents()

    QTest.mouseClick(panel.source_page_button, Qt.LeftButton)
    app.processEvents()
    assert panel.workflow_stack.currentWidget() is panel.source_page
    assert not panel.preparation_tree.isVisible() and not panel.preparation_tasks.isVisible()
    assert panel._section_workspace is None
    assert not any(widget.isVisible() for widget in (
        panel.other_profile_button, panel.culvert_cover_button,
    ))
    QTest.mouseClick(panel.results_page_button, Qt.LeftButton)
    app.processEvents()
    assert panel.workflow_stack.currentIndex() == 2
    assert panel.result_states.currentWidget() is panel.result_preflight
    assert not panel.calculate_button.isVisible() and panel.empty_project_actions.isVisible()
    assert not panel.records_toggle.isVisible()
    assert not panel.step.isVisible() and not panel.output_directory.isVisible()
    assert not panel.canvas.isVisible() and not panel.file_delivery_button.isVisible()
    assert not panel.results_interval_button.isVisible()
    assert not panel.results_delivery_settings_button.isVisible()
    assert not panel.output_directory.isVisible()
    assert not panel.messages.isVisible()
    attach_inputs(panel)
    panel._refresh_workflow()
    assert panel.records_toggle.isVisible()
    QTest.mouseClick(panel.records_toggle, Qt.LeftButton)
    assert panel.messages.isVisible()
    QTest.mouseClick(panel.records_toggle, Qt.LeftButton)
    assert not panel.messages.isVisible()
    panel._show_records()
    assert panel.messages.isVisible()
    assert all(button.isVisible() for button in panel.workflow_buttons)


def test_structure_filter_only_changes_visible_rows_and_selection(ui):
    app, create, _, _ = ui
    panel = create()
    attach_inputs(panel, mixed_pipes())
    panel._result = {"result_id": "historical-quantity", "sections": []}
    panel._valid = True
    before_inputs = serialize_inputs(panel._inputs)
    before_result = deepcopy(panel._result)
    changes = []
    panel.data_changed.connect(lambda: changes.append(True))

    group_index = next(index for index in range(1, panel.structure_filter.count())
                       if tuple(panel.structure_filter.itemData(index)) == ("siphon", "circular_siphon"))
    panel.structure_filter.setCurrentIndex(group_index)
    app.processEvents()
    assert [row for row in range(panel.table.rowCount()) if not panel.table.isRowHidden(row)] == [2]
    assert panel.selected_asset()[1]["asset_id"] == "different-kind"
    panel.structure_filter.setCurrentIndex(0)
    app.processEvents()

    assert all(not panel.table.isRowHidden(row) for row in range(panel.table.rowCount()))
    assert serialize_inputs(panel._inputs) == before_inputs
    assert panel._result == before_result
    assert panel._valid
    assert not changes


def test_preparation_task_opens_exact_route_and_scope_changes_only_selected_range(ui, monkeypatch):
    app, create, _, _ = ui
    panel = create()
    attach_inputs(panel)
    original = panel._inputs["networks"][0]
    other = deepcopy(original)
    other.update(network_id="N2", name="南支线")
    asset = other["assets"][0]
    asset["name"] = "南支线待补段"
    asset.pop("design_profile")
    asset.pop("profile_points", None)
    panel._inputs["networks"].append(other)
    panel._refresh_assets()
    panel.show()
    app.processEvents()

    snapshot = panel._section_preparation()
    assert len(snapshot.ready) == len(snapshot.pending) == 1
    assert snapshot.tasks[0].route_id == "N2"
    assert snapshot.tasks[0].action_label == "补充设计纵断面"
    selected = []
    monkeypatch.setattr(panel, "import_profile", lambda: selected.append(panel.selected_asset()))
    task = panel.preparation_tasks.topLevelItem(0)
    QTest.mouseClick(panel.preparation_tasks.viewport(), Qt.LeftButton,
                     pos=panel.preparation_tasks.visualItemRect(task).center())
    app.processEvents()
    assert selected == [(other, asset)]
    assert panel._section_workspace.selected_route_id() == "N2"
    assert panel.section_views.currentWidget() is panel.section_scroll

    panel._open_section_scope()
    assert panel.preparation_scope_filter.isHidden()
    assert panel.preparation_scope_display.label.text() == snapshot.ready[0].structure
    row = panel.preparation_scope_tree.topLevelItem(1)
    row.setCheckState(0, Qt.Unchecked)
    app.processEvents()
    assert original["assets"][0].get("enabled", True)
    assert asset["enabled"] is False
    updated = panel._section_preparation()
    assert len(updated.ready) == len(updated.excluded) == 1
    assert updated.pending == updated.tasks == ()


def test_preparation_respects_automatic_cover_and_explicit_axis_review():
    from app_渠系计算前端.earthwork.section_preparation import preparation_snapshot

    project = inputs(pipe=True)
    asset = project["networks"][0]["assets"][0]
    asset.pop("design_profile")
    asset.pop("profile_points", None)
    snapshot = preparation_snapshot(project)
    assert len(snapshot.ready) == 1 and not snapshot.tasks
    assert snapshot.ready[0].detail == "算量时按覆土生成纵断面"
    assert "design_profile" not in asset

    asset["siphon_axis_choice"] = {"status": "mismatch", "message": "倒虹吸实际轴线待补"}
    snapshot = preparation_snapshot(project)
    assert len(snapshot.pending) == len(snapshot.tasks) == 1
    assert snapshot.tasks[0].action == "profile"
    assert snapshot.tasks[0].message == "倒虹吸实际轴线待补"


def test_default_scheme_resolves_only_its_own_fields_before_proceeding_to_calculation(ui, terrain_file):
    from app_渠系计算前端.earthwork.section_preparation import preparation_snapshot
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes

    app, create, _, warnings = ui
    project = inputs(pipe=True)
    asset = project["networks"][0]["assets"][0]
    construction = asset["construction"]
    fields = ("working_space_left", "bedding_extension", "excavation_slope_left")
    for field in fields:
        del construction[field]
    asset["missing_fields"] = ["construction." + field for field in fields]
    prepared, report = ensure_default_section_schemes(project)
    adopted = prepared["networks"][0]["assets"][0]["construction"]
    assert report["applied_count"] == 1 and not report["errors"]
    assert adopted["working_space_left"] == 1.0 and adopted["bedding_extension"] == 0.0
    assert adopted.get("excavation_slope_left") is None
    snapshot = preparation_snapshot(project)
    assert len(snapshot.tasks) == 1
    assert snapshot.tasks[0].field == "construction.excavation_slope_left"
    assert "工作面" not in snapshot.tasks[0].message and "垫层" not in snapshot.tasks[0].message
    assert all(field not in construction for field in fields)
    construction["excavation_slope_left"] = 1.5
    panel = create()
    panel.auto_delivery.setChecked(False)
    panel._inputs = project
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._workbench_readiness().action == "calculate"
    panel.workbench_calculate.click()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid and panel._result["excavation_volume"] > 0 and not warnings


def test_preparation_primary_action_recovers_empty_excluded_and_missing_source(ui):
    app, create, _, warnings = ui
    panel = create()
    panel.resize(1280, 820)
    panel.show()
    assert panel.workflow_stack.currentWidget() is panel.source_page
    assert "打开" in panel.source_guidance.text()

    attach_inputs(panel)
    network = panel._inputs["networks"][0]
    network["assets"][0]["enabled"] = False
    network["alignment"] = None
    panel._refresh_assets()
    panel.workbench_calculate.click()
    panel.preparation_scope_button.click()
    assert panel.section_views.currentWidget() is panel.section_scope
    assert "（1）" in panel.preparation_scope_actions[True].text()
    assert not panel.preparation_scope_actions[False].isEnabled()
    panel.preparation_scope_actions[True].click()
    app.processEvents()
    assert not panel.preparation_scope_actions[True].isEnabled()
    panel.source_page_button.click()
    panel.workbench_calculate.click()
    panel._preparation_task_clicked(panel.preparation_tasks.topLevelItem(0), 0)
    app.processEvents()
    assert panel.workflow_stack.currentIndex() == 0
    assert panel.workflow_hint.isVisible() and "缺少实际平面轴线" in panel.workflow_hint.text()
    assert "渠道A" in panel.workflow_hint.text() and not warnings


def test_one_building_with_mixed_ready_and_pending_parts_can_continue(ui, terrain_file):
    panel = ui[1]()
    data = inputs()
    network = data["networks"][0]
    left = network["assets"][0]
    right = deepcopy(left)
    left.update(asset_id="left", section_scheme_root_asset_id="A", station_end=105.)
    right.update(asset_id="right", section_scheme_root_asset_id="A", station_start=105.)
    right.pop("design_profile")
    network["assets"].append(right)
    panel._inputs = data
    panel._refresh_assets()
    snapshot = panel._section_preparation()
    assert len(snapshot.rows) == len(snapshot.pending) == 1
    assert snapshot.has_ready_work and snapshot.priority_task is None
    assert panel._workbench_readiness().ready_count == 0
    assert panel.terrain_button.property("sourcePrimary")
    panel.terrain_path.setText(str(terrain_file))
    panel._refresh_workflow()
    assert panel._workbench_readiness().rows[0].status == "partial"
    panel.section_page_button.click()
    panel.workbench_calculate.click()
    assert panel.workflow_stack.currentIndex() == 2


def test_unmarked_missing_working_space_is_actionable_but_bound_exposed_pipe_is_in_scope():
    from app_渠系计算前端.earthwork.section_preparation import preparation_snapshot

    data = inputs()
    channel = data["networks"][0]["assets"][0]
    channel["construction"].pop("working_space_left")
    snapshot = preparation_snapshot(data)
    issue, = snapshot.tasks
    assert issue.field == "construction.working_space_left" and "左侧" in issue.message and "工作面" in issue.message

    data = inputs(pipe=True)
    pipe = data["networks"][0]["assets"][0]
    pipe["construction"]["installation_mode"] = "exposed"
    assert len(preparation_snapshot(data).excluded) == 1
    pipe["section_scheme_binding"] = {"scheme_id": "adopted"}
    assert len(preparation_snapshot(data).ready) == 1


@pytest.mark.parametrize("archived_record", [False, True])
def test_preparation_points_to_missing_bore_data_and_keeps_other_work_available(archived_record):
    from app_渠系计算前端.earthwork.section_preparation import preparation_snapshot
    from 土石方计算.services.earthwork_scope import trenchless_exclusion

    project = inputs()
    network = project["networks"][0]
    bore = {"asset_id": "J", "name": "穿路顶管", "kind": "pipe", "source_type": "顶管",
            "section_type": "circular_culvert", "station_start": 110., "station_end": 120.}
    if archived_record:
        project["excluded"].append(trenchless_exclusion(bore, route_id="N"))
    else:
        network["assets"].append(bore)
    snapshot = preparation_snapshot(project)
    assert snapshot.has_ready_work and snapshot.priority_task is None
    task, = snapshot.tasks
    assert (task.asset_id, task.action, task.route_id) == ("J", "bore_source", "N")
    assert "公称直径" in task.message
    network["assets"][0]["enabled"] = False
    assert preparation_snapshot(project).priority_task is not None


def test_preparation_board_previews_selected_route_with_duplicate_ids(ui, terrain_file):
    app, create, _, warnings = ui
    panel = create()
    attach_inputs(panel)
    second = deepcopy(panel._inputs["networks"][0])
    second.update(network_id="N2", name="南支线")
    second["assets"][0]["section"]["inner_width"] = 4.
    panel._inputs["networks"].append(second)
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    panel._open_section_preparation_item("N2", "A")
    board = panel._section_workspace
    board.view_mode.setCurrentIndex(board.view_mode.findData("current"))
    wait_for(app, lambda: board._record is not None)
    assert board._record["route_id"] == "N2" and board._record["asset_id"] == "N2::A"
    assert not warnings


def test_type_parameter_application_matches_both_kind_and_section_shape(ui, monkeypatch):
    panel = ui[1]()
    attach_inputs(panel, mixed_pipes())
    before_profiles = [deepcopy(asset["design_profile"]) for _, asset in panel._all_assets()]
    monkeypatch.setattr(panel, "preview_selected", lambda: None)

    def edit(dialog):
        dialog.fields["construction.bedding_thickness"].setText("0.35")
        dialog.scope.setCurrentIndex(dialog.scope.findData("type"))
        dialog.accept()
        assert dialog.result() == QDialog.Accepted
        return dialog.result()

    monkeypatch.setattr(AssetParameterDialog, "exec", edit)
    panel.edit_parameters()

    assets = [asset for _, asset in panel._all_assets()]
    assert [asset["construction"]["bedding_thickness"] for asset in assets] == [.35, .35, .1, .1]
    assert [asset["design_profile"] for asset in assets] == before_profiles
    assert not ui[3]


def test_failed_terrain_import_keeps_calculation_unavailable_and_exposes_reason(ui, tmp_path):
    app, create, _, warnings = ui
    panel = create()
    attach_inputs(panel)
    panel.load_terrain_path(tmp_path / "missing-terrain.npz")
    wait_for(app, lambda: not panel.runner.isRunning())

    assert not panel.terrain_path.text()
    assert "missing-terrain.npz" in panel.terrain_source_label.text()
    assert panel._tin is None
    assert not panel._workbench_readiness().can_calculate
    assert "地形处理未完成" not in panel.terrain_display_status.text()
    assert panel.workflow_stack.currentIndex() == 0
    assert "地形处理未完成" in panel.messages.toPlainText()
    assert not warnings


def test_workflow_refresh_cannot_enable_editing_during_background_work(ui):
    app, create, releases, _ = ui
    panel = create()
    attach_inputs(panel, mixed_pipes())
    panel.terrain_path.setText("terrain.npz")
    release = threading.Event()
    releases.append(release)
    panel.runner.submit(lambda token: release.wait(5))
    panel._refresh_assets()
    panel._refresh_workflow()
    app.processEvents()

    assert panel.runner.isRunning()
    assert all(not widget.isEnabled() for widget in (
        panel.source_page, panel.section_page, panel.import_button,
        panel.terrain_button, panel.calculate_button,
        panel.structure_filter, panel.sampling_controls,
    ))
    assert all(button.isEnabled() for button in panel.workflow_buttons)
    for step in (0, 1, 2):
        panel._navigate_workflow(step)
        assert panel.workflow_stack.currentIndex() == step
        assert not panel.source_page.isEnabled() and not panel.section_page.isEnabled()
    assert panel.cancel_button.isEnabled()
    release.set()
    wait_for(app, lambda: not panel.runner.isRunning())


def test_reopening_valid_result_clears_previous_terrain_failure(ui, terrain_file):
    panel = ready(ui, terrain_file)
    payload = deepcopy(panel._result)
    panel._terrain_failed(ValueError("地形读取失败"))
    assert not panel._workbench_readiness().can_calculate

    panel.load_result(payload)
    assert panel._valid and panel._workbench_readiness().can_calculate
    assert "地形处理未完成" not in panel.workflow_hint.text()


def test_changed_terrain_replaces_calculation_action_with_recovery_and_keeps_history(ui, terrain_file):
    import numpy as np

    app = ui[0]
    panel = ready(ui, terrain_file)
    previous = deepcopy(panel._result)
    panel.show()
    panel.results_page_button.click()
    with np.load(terrain_file) as saved:
        points, triangles = saved["points"], saved["triangles"]
    points[:, 2] += 1
    np.savez(terrain_file, points=points, triangles=triangles)

    panel.results_recalculate_button.click()
    wait_for(app, lambda: not panel.runner.isRunning())

    assert panel._result == previous and not panel._valid
    assert panel._workbench_readiness().action == "retry_terrain"
    assert panel.results_title.text() == "上次成果 · 需重算"
    assert panel.results_recalculate_button.text() == "恢复地形"
    assert not panel.calculate_button.isVisible()


def test_programmatic_selection_reveals_selected_asset_outside_current_filter(ui):
    panel = ui[1]()
    attach_inputs(panel, mixed_pipes())
    group_index = next(index for index in range(1, panel.structure_filter.count())
                       if tuple(panel.structure_filter.itemData(index)) == ("siphon", "circular_siphon"))
    panel.structure_filter.setCurrentIndex(group_index)
    assert panel.table.isRowHidden(0)

    panel.table.selectRow(0)
    assert panel.structure_filter.currentData() is None
    assert not panel.table.isRowHidden(panel.table.currentRow())
    assert panel.selected_asset()[1]["asset_id"] == "selected"


@pytest.fixture
def section_workspace(ui, terrain_file, monkeypatch):
    """Use the actual main panel/editor wiring with a small known scheme catalog."""
    from 土石方计算.services import section_scheme_catalog
    import app_渠系计算前端.earthwork.engineering_drawings_dialog as module
    from test_section_scheme_board import _scheme, _section

    schemes = [_scheme(), _scheme("road", "道路构造", .3)]
    for scheme in schemes:
        scheme.update(structure_group="明渠", section_types=["rectangular_channel"])
    monkeypatch.setattr(section_scheme_catalog, "load_section_schemes", lambda path: deepcopy(schemes))
    monkeypatch.setattr(module, "list_drawings", lambda path: [])
    app, create, _, _ = ui
    panel = create()
    panel.auto_delivery.setChecked(False)
    attach_inputs(panel)
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    monkeypatch.setattr(panel, "_workspace_preview_context",
        lambda *_: lambda data, asset, station, **kwargs: _section(station))
    panel.resize(1440, 1050)
    panel.show()
    app.processEvents()
    assert panel._section_workspace is None and panel.workflow_stack.currentWidget() is panel.source_page
    QTest.mouseClick(panel.section_page_button, Qt.LeftButton)
    item = panel._preparation_items[("N", "A")]
    QTest.mouseClick(panel.preparation_tree.viewport(), Qt.LeftButton,
                     pos=panel.preparation_tree.visualItemRect(item).center())
    app.processEvents()
    assert panel._section_workspace is not None
    board = panel._section_workspace
    assert board.parameter_panel.isVisible()
    assert board._parameter_edits["construction.bedding_thickness"].isVisible()
    assert board.view_mode.currentData() == "model" and board.model_view.isVisible()
    assert not board.scheme_list.isVisible()
    return panel, panel._section_workspace


def test_inline_existing_parameters_keep_current_scheme_and_scope(section_workspace, ui):
    panel, board = section_workspace
    original = panel._all_assets()[0][1]
    field = board._parameter_edits["construction.bedding_thickness"]
    board.start_edit.setText("102")
    board.end_edit.setText("108")
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(field, "0.46")
    assert board.has_pending_draft() and board.apply_button.isEnabled()
    assert panel._all_assets()[0][1] == original
    board.apply_button.click()
    ui[0].processEvents()
    parts = [asset for _, asset in panel._all_assets() if asset.get("base_name", asset["name"]) == original["name"]]
    adopted = next(asset for asset in parts if asset["station_start"] == 102)
    assert adopted["station_end"] == 108
    assert adopted["construction"]["bedding_thickness"] == .46
    assert not adopted.get("section_scheme_binding")
    assert all(part["construction"]["bedding_thickness"] == original["construction"]["bedding_thickness"]
               for part in parts if part is not adopted)


def test_adopting_a_draft_checks_live_inputs_even_without_a_refresh(section_workspace, ui):
    panel, board = section_workspace
    field = board._parameter_edits["construction.bedding_thickness"]
    field.selectAll()
    QTest.keyClicks(field, "0.46")
    assert board.has_pending_draft() and board.apply_button.isEnabled()

    live = panel._inputs["networks"][0]["assets"][0]
    live["construction"]["working_space_left"] = .91
    before = serialize_inputs(panel._inputs)
    board.apply_button.click()

    assert serialize_inputs(panel._inputs) == before
    assert "已阻止旧草稿覆盖更新后的工程" in panel.messages.toPlainText()
    ui[0].processEvents()
    refreshed = panel._section_workspace
    assert refreshed is not board
    assert refreshed._parameter_edits["construction.working_space_left"].text() == "0.91"
    assert refreshed._parameter_edits["construction.bedding_thickness"].text() == "0.1"


def test_browsing_preserves_invalid_text_and_review_locates_it(section_workspace, ui, monkeypatch):
    panel, board = section_workspace
    before = serialize_inputs(panel._inputs)
    board.start_edit.setText("102")
    board.end_edit.setText("108")
    field = board._parameter_edits["construction.bedding_thickness"]
    field.setText("待核厚度")
    board._parameter_changed("construction.bedding_thickness")
    station = board.station_edit.text()
    assert board.has_pending_draft()

    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: pytest.fail("只读切换不应询问草稿"))
    for button, page in ((panel.results_page_button, panel.results_page), (panel.source_page_button, panel.source_page)):
        QTest.mouseClick(button, Qt.LeftButton)
        ui[0].processEvents()
        assert panel.workflow_stack.currentWidget() is page

    assert panel._section_workspace is board and not board._closed
    assert board.start_edit.text() == "102" and board.end_edit.text() == "108"
    assert board.station_edit.text() == station
    assert board._parameter_edits["construction.bedding_thickness"] is field
    assert field.text() == "待核厚度" and board.has_pending_draft()
    assert serialize_inputs(panel._inputs) == before
    assert "渠道A" in panel.preparation_tasks.topLevelItem(0).text(0)
    panel._open_section_scope()
    assert panel.section_views.currentWidget() is panel.section_scope and panel.preparation_scope_draft.isVisible()
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: "review")
    assert not panel._require_applied_workspace()
    assert board.has_pending_draft()
    assert not panel._require_applied_workspace(apply_all=True)
    assert field.property("ewInvalid")
    board.discard_draft_button.click()
    panel._open_section_scope()
    item = panel.preparation_scope_tree.topLevelItem(0)
    assert item is not None and item.flags() & Qt.ItemIsUserCheckable
    assert serialize_inputs(panel._inputs) == before


def test_main_workspace_resize_keeps_range_and_application_actions_visible(section_workspace, ui):
    panel, board = section_workspace
    panel.resize(1100, 798)
    ui[0].processEvents()
    viewport = panel.section_scroll.viewport()
    assert panel.width() == 1100 and panel.height() == 798
    assert panel.section_scroll.verticalScrollBar().maximum() == 0
    assert not board.start_edit.isVisible() and not board.end_edit.isVisible()
    tab = next(i for i in range(board.channel_tabs.count()) if board.channel_tabs.tabData(i) == "range")
    board.channel_tabs.setCurrentIndex(tab)
    ui[0].processEvents()
    for control in (board.start_edit, board.end_edit, board.apply_button):
        assert control.isVisible()
        rect = QRect(control.mapTo(viewport, QPoint(0, 0)), control.size())
        assert viewport.rect().contains(rect)
    assert panel.workbench_calculate.isVisible()


def test_unapplied_workspace_draft_blocks_calculation_and_keeps_history(section_workspace, ui, monkeypatch):
    panel, board = section_workspace
    history = {"result_id": "previous-calculation", "sections": [], "excavation_volume": 12.5}
    panel._result = deepcopy(history)
    panel._valid = True
    before = serialize_inputs(panel._inputs)
    field = board._parameter_edits["construction.bedding_thickness"]
    field.setText("0.35")
    board._parameter_changed("construction.bedding_thickness")
    assert board.has_pending_draft()
    submitted = []
    monkeypatch.setattr(panel.runner, "submit", lambda *args, **kwargs: submitted.append(args))
    assert panel._navigate_workflow(2)
    assert not panel._require_applied_workspace()
    ui[0].processEvents()

    assert not submitted and not panel.runner.isRunning()
    assert panel.workflow_stack.currentIndex() == 2
    assert "未应用" in panel.draft_banner.text()
    assert field.text() == "0.35" and board.has_pending_draft()
    assert serialize_inputs(panel._inputs) == before
    assert panel._result == history and panel._valid


def test_applying_embedded_range_invalidates_current_result_and_preserves_history(section_workspace, ui):
    panel, board = section_workspace
    history = {"result_id": "previous-calculation", "sections": [], "excavation_volume": 12.5}
    panel._result = deepcopy(history)
    panel._valid = True
    before = serialize_inputs(panel._inputs)
    board.scheme_list.setCurrentRow(1)
    board.start_edit.setText("102")
    board.end_edit.setText("108")
    assert board.has_pending_draft() and board.apply_button.isEnabled()
    assert serialize_inputs(panel._inputs) == before and panel._valid
    QTest.mouseClick(board.apply_button, Qt.LeftButton)
    ui[0].processEvents()

    assets = panel._inputs["networks"][0]["assets"]
    assert [(asset["station_start"], asset["station_end"]) for asset in assets] == [
        (100., 102.), (102., 108.), (108., 110.)]
    assert [asset["construction"]["bedding_thickness"] for asset in assets] == [.1, .3, .1]
    assert not board.has_pending_draft()
    assert panel._result == history and not panel._valid
    assert not panel.file_delivery_button.isEnabled() and "历史成果" in panel.summary.text()
    board_assets = board.updated_inputs["networks"][0]["assets"]
    assert [asset["asset_id"] for asset in assets] == [asset["asset_id"] for asset in board_assets]
    assert [asset.get("section_scheme_binding") for asset in assets] == [
        asset.get("section_scheme_binding") for asset in board_assets]


@pytest.mark.parametrize(("workflow_step", "expected_step"), [(0, 0), (1, 1), (2, 2)])
def test_saved_project_reopens_workflow_step_output_directory_and_export_settings(
        ui, tmp_path, workflow_step, expected_step):
    from app_渠系计算前端.project_codec import ProjectCodec
    from atomic_json import atomic_write_json

    panel = ui[1]()
    attach_inputs(panel)
    output = str(tmp_path / "工程成果目录")
    panel.output_directory.setText(output)
    panel.auto_delivery.setChecked(False)
    panel.step.setValue(10.)
    panel._drawing_options.update(interval=40., all_sections=False, paper="A1", scale=200)
    panel._navigate_workflow(workflow_step, prepare=False)
    saved = panel.to_project_dict()
    if workflow_step == 1:
        saved["ui_state"]["workbench_view"] = "overview"
    path = tmp_path / "三步工作区保存回读.qxproj"
    atomic_write_json(path, {"version": "2.0", "earthwork_panel": saved})
    restored = ProjectCodec.read(str(path))["earthwork_panel"]
    reopened = ui[1]()
    reopened.from_project_dict(restored)

    assert reopened.workflow_stack.currentIndex() == expected_step
    assert reopened.workflow_button_group.checkedId() == expected_step
    assert reopened.output_directory.text() == output and not reopened.auto_delivery.isChecked()
    assert reopened.step.value() == 10. and reopened._accuracy()["sampling_mode"] == "fixed"
    assert reopened._drawing_options == panel._drawing_options
    assert serialize_inputs(reopened._inputs) == serialize_inputs(panel._inputs)
    assert not reopened.runner.isRunning() and reopened._result is None


def test_reopened_old_browsing_position_does_not_report_a_draft(section_workspace, ui):
    panel, board = section_workspace
    saved = panel.to_project_dict()
    state = saved["ui_state"]["section_workspace"]
    assert not state["editor"]["pending_draft"]
    state["basis"] = "prior-input-snapshot"
    reopened = ui[1]()
    reopened.from_project_dict(saved)
    reopened._tin = panel._tin
    reopened._open_section_preparation_item(board.selected_route_id(), board.selected_asset_id())

    assert reopened._section_workspace is not None
    assert reopened._pending_workspace_state is None
    assert "原草稿" not in reopened.workspace_status.text()


@pytest.mark.parametrize("saved_step", [0, 2], ids=["project-terrain", "calculation-results"])
@pytest.mark.parametrize("resolve_draft", ["discard", "apply"])
def test_reopened_uninstantiated_draft_blocks_calculation_until_explicit_resolution(
        section_workspace, ui, tmp_path, monkeypatch, saved_step, resolve_draft):
    from app_渠系计算前端.project_codec import ProjectCodec
    from atomic_json import atomic_write_json
    from test_section_scheme_board import _section

    panel, board = section_workspace
    board.start_edit.setText("102")
    board.end_edit.setText("108")
    field = board._parameter_edits["construction.bedding_thickness"]
    field.setText("待核厚度")
    board._parameter_changed("construction.bedding_thickness")
    assert board.has_pending_draft()
    saved = panel.to_project_dict()
    # Older projects may have been saved on another page while a draft existed.
    saved["ui_state"]["workflow_step"] = saved_step
    assert saved["ui_state"]["section_workspace"]["editor"]["pending_draft"] is True
    path = tmp_path / "未采用草稿跨步骤保存.qxproj"
    atomic_write_json(path, {"version": "2.0", "earthwork_panel": saved})
    restored = ProjectCodec.read(str(path))["earthwork_panel"]
    reopened = ui[1]()
    monkeypatch.setattr(reopened, "_workspace_preview_context",
        lambda *_: lambda data, asset, station, **kwargs: _section(station))
    reopened.from_project_dict(restored)
    # The same verified terrain is already available in this fixture. Isolate
    # calculation admission from the separate lazy terrain-loading task.
    reopened._tin = panel._tin
    reopened.resize(1440, 1050)
    reopened.show()
    ui[0].processEvents()
    assert reopened.workflow_stack.currentIndex() == saved_step
    assert reopened._section_workspace is None
    assert reopened._pending_workspace_state["editor"]["pending_draft"] is True
    original_inputs = serialize_inputs(reopened._inputs)
    submissions = []
    monkeypatch.setattr(reopened.runner, "submit", lambda *args, **kwargs: submissions.append(args))

    monkeypatch.setattr(reopened, "_draft_leave_decision", lambda: "apply")
    assert not reopened._require_applied_workspace()
    ui[0].processEvents()

    assert not submissions and not reopened.runner.isRunning()
    assert reopened.workflow_stack.currentIndex() == 1
    recovered = reopened._section_workspace
    assert recovered is not None and recovered.has_pending_draft()
    assert recovered.start_edit.text() == "102" and recovered.end_edit.text() == "108"
    assert recovered._parameter_edits["construction.bedding_thickness"].text() == "待核厚度"
    assert serialize_inputs(reopened._inputs) == original_inputs
    assert "未应用" in reopened.draft_banner.text()

    if resolve_draft == "discard":
        QTest.mouseClick(recovered.discard_draft_button, Qt.LeftButton)
        assert serialize_inputs(reopened._inputs) == original_inputs
    else:
        field = recovered._parameter_edits["construction.bedding_thickness"]
        field.setText("0.35")
        recovered._parameter_changed("construction.bedding_thickness")
        assert recovered.apply_button.isEnabled()
        QTest.mouseClick(recovered.apply_button, Qt.LeftButton)
        assets = reopened._inputs["networks"][0]["assets"]
        assert [(asset["station_start"], asset["station_end"]) for asset in assets] == [
            (100., 102.), (102., 108.), (108., 110.)]
        assert [asset["construction"]["bedding_thickness"] for asset in assets] == [.1, .35, .1]
    ui[0].processEvents()
    assert not reopened._workspace_has_draft()
    assert not submissions
    reopened._navigate_workflow(2)
    QTest.mouseClick(reopened.calculate_button, Qt.LeftButton)
    ui[0].processEvents()
    assert len(submissions) == 1

def test_undo_redo_discard_and_committed_scope(ui):
    app, create, _, _ = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    panel.show()
    panel._show_pipe_segments("N", "A")
    field = panel.pipe_general.edits["construction.working_space_left"]
    field.selectAll()
    QTest.keyClicks(field, "0.84")
    panel.pipe_general.cancel_button.click()
    assert not panel._workspace_has_draft()
    assert panel.edit_history.restore() and panel._workspace_has_draft()
    assert panel.pipe_general.edits["construction.working_space_left"].text() == "0.84"
    assert panel.edit_history.restore(redo=True) and not panel._workspace_has_draft()
    panel.set_visible_inclusion(False)
    assert not panel._all_assets()[0][1]["enabled"]
    QTest.keyClick(panel, Qt.Key_Z, Qt.ControlModifier)
    assert panel._all_assets()[0][1].get("enabled", True)
    assert panel.edit_history.redo
    for key, (expected, _) in panel.edit_history.redo[-1][1].items():
        assert panel.edit_history.snapshot()[key] == expected
    QTest.keyClick(panel, Qt.Key_Y, Qt.ControlModifier)
    assert not panel._all_assets()[0][1]["enabled"]


def test_drawing_settings_follows_calculation_step_and_places_all_sections_first(ui, monkeypatch):
    from PySide6.QtWidgets import QDialog, QFormLayout

    _, create, _, _ = ui
    panel = create()
    panel.step.setValue(100.)
    assert panel._drawing_options["interval"] == pytest.approx(100.)

    dialog, controls = panel._build_drawing_settings_dialog()
    form = dialog.layout()
    assert isinstance(form, QFormLayout)
    all_row, _ = form.getWidgetPosition(controls["all_sections"])
    interval_row, _ = form.getWidgetPosition(controls["interval"])
    assert all_row < interval_row
    assert controls["all_sections"].isChecked()
    assert not controls["interval"].isEnabled()
    assert controls["interval"].value() == pytest.approx(100.)
    assert "100 m" in controls["interval_hint"].text() and "不生效" in controls["interval_hint"].text()

    controls["all_sections"].setChecked(False)
    assert controls["interval"].isEnabled()
    assert controls["interval"].value() == pytest.approx(100.)
    assert "100 m" in controls["interval_hint"].text() and "不会密于算量间距" in controls["interval_hint"].text()

    # Explicitly customizing interval keeps it even when calculation step changes later.
    controls["interval"].setValue(200.)
    monkeypatch.setattr(panel, "_build_drawing_settings_dialog", lambda: (dialog, controls))
    monkeypatch.setattr(dialog, "exec", lambda: QDialog.Accepted)
    panel.drawing_settings()
    assert not panel._drawing_options["all_sections"]
    assert panel._drawing_options["interval"] == pytest.approx(200.)

    panel.step.setValue(50.)
    assert panel._drawing_options["interval"] == pytest.approx(200.)

    # Reopening shows custom 200 m when unchecked, current 50 m when checked, and restores 200 m if unchecked again.
    monkeypatch.undo()
    dialog2, controls2 = panel._build_drawing_settings_dialog()
    assert not controls2["all_sections"].isChecked()
    assert controls2["interval"].isEnabled()
    assert controls2["interval"].value() == pytest.approx(200.)

    controls2["all_sections"].setChecked(True)
    assert not controls2["interval"].isEnabled()
    assert controls2["interval"].value() == pytest.approx(50.)

    controls2["all_sections"].setChecked(False)
    assert controls2["interval"].isEnabled()
    assert controls2["interval"].value() == pytest.approx(200.)

    # Switching back to all_sections and accepting resumes following calculation step.
    controls2["all_sections"].setChecked(True)
    monkeypatch.setattr(panel, "_build_drawing_settings_dialog", lambda: (dialog2, controls2))
    monkeypatch.setattr(dialog2, "exec", lambda: QDialog.Accepted)
    panel.drawing_settings()
    assert panel._drawing_options["all_sections"]
    assert panel._drawing_options["interval"] == pytest.approx(50.)

    panel.step.setValue(80.)
    assert panel._drawing_options["interval"] == pytest.approx(80.)


def test_reopening_legacy_saved_project_syncs_default_drawing_interval_to_calc_step(ui):
    _, create, _, _ = ui
    panel = create()
    saved = panel.to_project_dict()
    saved["settings"] = {"sampling_mode": "fixed", "profile_step": 100.}
    saved["drawing_options"] = {**saved["drawing_options"], "interval": 20., "all_sections": True}
    saved["ui_state"].pop("drawing_interval_custom", None)

    reopened = create()
    reopened.from_project_dict(saved)
    assert reopened.step.value() == pytest.approx(100.)
    assert reopened._drawing_options["all_sections"] is True
    assert reopened._drawing_options["interval"] == pytest.approx(100.)

    dialog, controls = reopened._build_drawing_settings_dialog()
    assert controls["all_sections"].isChecked()
    assert not controls["interval"].isEnabled()
    assert controls["interval"].value() == pytest.approx(100.)
    dialog.close()
