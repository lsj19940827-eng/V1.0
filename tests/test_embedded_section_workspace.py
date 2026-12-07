"""Embedded section editing commits explicitly and survives step navigation."""
from copy import deepcopy
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QStackedWidget, QVBoxLayout, QWidget

from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from tests.workspace_history_host import undo_project, workspace_with_history
from test_section_scheme_board import _inputs, _scheme, _section


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def workspace(app, tmp_path, monkeypatch):
    from 土石方计算.services import section_scheme_catalog
    import app_渠系计算前端.earthwork.engineering_drawings_dialog as module
    schemes = [_scheme(), _scheme("road", "道路穿越", .3)]
    load_catalog = section_scheme_catalog.load_section_schemes
    monkeypatch.setattr(section_scheme_catalog, "load_section_schemes",
                        lambda path=None: deepcopy(schemes) if path == tmp_path / "section_schemes.json" else load_catalog(path))
    monkeypatch.setattr(module, "list_drawings", lambda path: [])
    host = QWidget()
    layout = QVBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    stack = QStackedWidget()
    layout.addWidget(stack)
    original = _inputs()
    second = deepcopy(original["networks"][0]["assets"][0])
    second.update(asset_id="pipe-2", name="第二管道")
    original["networks"][0]["assets"].append(second)
    board = workspace_with_history(inputs=original,
        library_path=tmp_path / "catalog.json", preview_callback=lambda data, asset, station, **kw: _section(station))
    stack.addWidget(board)
    stack.addWidget(QWidget())
    host.resize(1100, 650)
    host.show()
    app.processEvents()
    board._test_host, board._test_stack = host, stack
    yield board
    board.dispose_workspace()
    board.runner.wait(3000)
    host.close()
    host.deleteLater()
    app.processEvents()


def test_embedded_layout_fits_and_core_controls_stay_visible(workspace, app):
    board = workspace
    assert board.windowType() == Qt.Widget
    assert board.size().width() <= 1100 and board.size().height() <= 650
    assert board.minimumSizeHint().width() <= 1100
    assert board.minimumSizeHint().height() <= 650
    assert board.parameter_panel.isVisible() and board.range_panel.isVisible()
    assert board.structure_parameters_button.isVisible() and board.construction_parameters_button.isVisible()
    assert not board.parameters_toggle.isVisible()
    assert not board.ranges_toggle.isCheckable()
    board.parameters_toggle.setChecked(False)
    board._toggle_ranges(False)
    assert board.parameter_panel.isVisible() and board.range_panel.isVisible()
    assert board.done_button.isVisible() and board.discard_draft_button.isHidden()
    assert not board.discard_draft_button.isEnabled()


def test_compact_workspace_keeps_range_and_adoption_actions_inside_view(workspace, app):
    board = workspace
    board._test_host.resize(1100, 600)
    app.processEvents()
    assert board.width() == 1100 and board.height() == 600
    assert board.minimumSizeHint().height() <= 600
    path = "construction.bedding_thickness"
    board._parameter_edits[path].setText("0.45")
    board._parameter_changed(path)
    for control in (board.range_panel, board.start_edit, board.end_edit, board.apply_button,
                    board.done_button, board.discard_draft_button):
        assert control.isVisible()
        visible_rect = QRect(control.mapTo(board, QPoint(0, 0)), control.size())
        assert board.rect().contains(visible_rect), (control.objectName(), visible_rect, board.rect())
    before = board.apply_button.mapTo(board, QPoint(0, 0))
    board.parameter_scroll.verticalScrollBar().setValue(board.parameter_scroll.verticalScrollBar().maximum())
    app.processEvents()
    assert board.apply_button.mapTo(board, QPoint(0, 0)) == before
    assert board.parameter_panel.isVisible() and board.range_panel.isVisible()


def test_topsoil_default_and_zero_override_are_applied_to_selected_station_range(workspace):
    board = workspace
    path = "construction.topsoil_stripping_thickness_m"
    assert board._parameter_edits[path].text() == "0.40"

    board.start_edit.setText("K0+100")
    board.end_edit.setText("K0+200")
    field = board._parameter_edits[path]
    field.setText("0")
    board._parameter_changed(path)
    assert board.apply_button.isEnabled(), board.impact.text()
    board.apply_button.click()

    parts = [asset for asset in board.updated_inputs["networks"][0]["assets"]
             if asset["name"] != "第二管道"]
    assert [(part["station_start"], part["station_end"]) for part in parts] == [
        (0., 100.), (100., 200.), (200., 300.)]
    assert [part["construction"].get("topsoil_stripping_thickness_m") for part in parts] == [None, 0., None]


def test_step_navigation_and_preview_context_keep_invalid_draft(workspace, app):
    board = workspace
    field = board._parameter_edits["construction.bedding_thickness"]
    field.setText("待核厚度")
    board._parameter_changed("construction.bedding_thickness")
    assert board.has_pending_draft()
    before = deepcopy(board.updated_inputs)
    board._test_stack.setCurrentIndex(1)
    app.processEvents()
    assert not board._closed
    callback = lambda *args, **kwargs: _section()
    terrain = object()
    board.set_preview_context(callback, terrain)
    board._test_stack.setCurrentIndex(0)
    app.processEvents()
    assert board._parameter_edits["construction.bedding_thickness"] is field
    assert field.text() == "待核厚度"
    assert board.updated_inputs == before
    assert board._preview_callback is callback and board._terrain is terrain


def test_finish_blocks_draft_then_discard_navigates_without_commit(workspace):
    board = workspace
    emitted, navigation = [], []
    board.inputs_applied.connect(emitted.append)
    board.request_calculation.connect(lambda: navigation.append(True))
    before = deepcopy(board.updated_inputs)
    board.scheme_list.setCurrentRow(1)
    board._finish_workspace()
    assert not navigation and not emitted and not board._closed
    assert "未应用" in board.notice.text()
    board.discard_pending_draft()
    assert board.updated_inputs == before and not board.has_pending_draft()
    board._finish_workspace()
    assert navigation == [True] and not emitted and not board._closed


def test_apply_undo_emit_detached_complete_snapshots_only(workspace):
    board = workspace
    emitted = []
    board.inputs_applied.connect(emitted.append)
    before = deepcopy(board.updated_inputs)
    board.scheme_list.setCurrentRow(1)
    board.start_edit.setText("100")
    board.end_edit.setText("200")
    assert not emitted
    board._apply()
    assert len(emitted) == 1
    assert emitted[-1] == board.updated_inputs and not board.has_pending_draft()
    emitted[0]["networks"][0]["name"] = "observer change"
    assert board.updated_inputs["networks"][0]["name"] != "observer change"
    undo_project(board)
    assert len(emitted) == 1 and serialize_inputs(board.updated_inputs) == serialize_inputs(before)


def test_asset_selection_does_not_destroy_draft(workspace):
    board = workspace
    assert board.selected_asset_id() == "pipe"
    board.scheme_list.setCurrentRow(1)
    assert not board.select_asset("pipe-2")
    assert board.selected_asset_id() == "pipe" and board.has_pending_draft()
    board.asset_choice.setCurrentIndex(1)
    assert board.selected_asset_id() == "pipe" and board.has_pending_draft()
    board.discard_pending_draft()
    assert board.select_asset("pipe-2") and board.selected_asset_id() == "pipe-2"
    assert not board.select_asset("unknown")


def test_split_asset_selection_locates_its_exact_range(workspace):
    board = workspace
    board.scheme_list.setCurrentRow(1)
    board.start_edit.setText("100")
    board.end_edit.setText("200")
    board._apply()
    last = board.updated_inputs["networks"][0]["assets"][2]
    # An async rebuild can already point at this part while retaining the
    # whole-group range. An explicit part selection must still narrow it.
    board._building = True
    board.station_edit.setText("250")
    board.start_edit.setText("0")
    board.end_edit.setText("300")
    board._building = False
    assert board.selected_asset_id() == last["asset_id"]
    assert board.select_asset(last["asset_id"])
    assert board._current_part()["asset_id"] == last["asset_id"]
    assert board.selected_asset_id() == last["asset_id"]
    assert board._parse(board.start_edit.text()) == 200
    assert board._parse(board.end_edit.text()) == 300
    board._parameter_edits["construction.bedding_thickness"].setText("待核")
    board._parameter_changed("construction.bedding_thickness")
    middle = board.updated_inputs["networks"][0]["assets"][1]
    assert not board.select_asset(middle["asset_id"])
    assert board.selected_asset_id() == last["asset_id"]


def test_support_commit_emits_complete_inputs(workspace, monkeypatch):
    import app_渠系计算前端.earthwork.slope_support_dialog as module
    class Editor:
        def __init__(self, inputs, *args, **kwargs):
            self.updated_inputs = deepcopy(inputs)
            self.updated_inputs["slope_support_rows"] = [{"support_type": "A", "length_m": 20}]

        def exec(self):
            return QDialog.Accepted

    monkeypatch.setattr(module, "SlopeSupportDialog", Editor)
    emitted = []
    workspace.inputs_applied.connect(emitted.append)
    workspace._edit_slope_support()
    assert len(emitted) == 1 and emitted[0] == workspace.updated_inputs
    assert emitted[0]["slope_support_rows"][0]["length_m"] == 20


def test_dn_commit_emits_complete_inputs(workspace):
    emitted = []
    workspace.inputs_applied.connect(emitted.append)
    workspace._use_dn_envelope()
    assert len(emitted) == 1 and emitted[0] == workspace.updated_inputs
    section = emitted[0]["networks"][0]["assets"][0]["section"]
    assert section["nominal_diameter_m"] == 1.5
    assert section["wall_thickness"] == .1


def test_component_commit_keeps_independent_body_draft_and_emits(workspace):
    board = workspace
    emitted = []
    board.inputs_applied.connect(emitted.append)
    field = board._parameter_edits["construction.bedding_thickness"]
    field.setText("待核")
    board._parameter_changed("construction.bedding_thickness")
    part = board._current_part()
    updated = deepcopy(part)
    updated["section"]["material_grade"] = "C30"
    board._commit_aqueduct_part(part, updated, "body", "构件已采用")
    assert len(emitted) == 1 and emitted[0] == board.updated_inputs
    assert board._parameter_edits["construction.bedding_thickness"] is field
    assert field.text() == "待核" and board.has_pending_draft()


@pytest.mark.parametrize("tab_name", ["结构参数", "施工参数"])
def test_parameter_buttons_target_visible_tab_and_remain_draft(workspace, monkeypatch, tab_name):
    from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
    seen = []
    def inspect(editor):
        seen.append(editor.tabs.tabText(editor.tabs.currentIndex()))
        return QDialog.Rejected
    monkeypatch.setattr(AssetParameterDialog, "exec", inspect)
    emitted = []
    workspace.inputs_applied.connect(emitted.append)
    workspace._advanced_parameters(tab_name)
    assert seen == [tab_name] and not emitted


def test_dispose_is_explicit_and_stops_preview(workspace):
    workspace.hide()
    assert not workspace._closed
    workspace.dispose_workspace()
    assert workspace._closed and not workspace._debounce.isActive()


def test_workspace_state_json_roundtrip_preserves_raw_draft_without_adoption(workspace, app):
    board = workspace
    board.scheme_list.setCurrentRow(1)
    board.start_edit.setText("100")
    board.end_edit.setText("200")
    board._apply()
    last = board.updated_inputs["networks"][0]["assets"][2]
    board.select_asset(last["asset_id"])
    board.side_choice.setCurrentIndex(board.side_choice.findData("left"))
    board.station_edit.setText("  K0+250  ")
    board.start_edit.setText("  K0+225  ")
    board.end_edit.setText("终点待核")
    board.batch_check.setChecked(True)
    board.ranges_table.item(2, 0).setCheckState(Qt.Checked)
    board.net_override.setChecked(True)
    board._parameter_edits["section.inner_diameter"].setText("  1.65  ")
    board._parameter_changed("section.inner_diameter")
    board._parameter_edits["construction.bedding_thickness"].setText("厚度待核")
    board._parameter_changed("construction.bedding_thickness")
    board.source_review.setChecked(True)
    board.view_mode.setCurrentIndex(board.view_mode.findData("source"))
    # The first numeric override remains in the draft while the next field is invalid.
    state = json.loads(json.dumps(board.export_workspace_state(), ensure_ascii=False))
    assert state["pending_draft"] is True
    actual = deepcopy(board.updated_inputs)
    restored = workspace_with_history(inputs=actual, library_path=board.library_path)
    emitted = []
    restored.inputs_applied.connect(emitted.append)
    try:
        assert restored.restore_workspace_state(state)
        assert restored.export_workspace_state() == state
        assert restored.selected_asset_id() == last["asset_id"]
        assert restored._parameter_edits["construction.bedding_thickness"].text() == "厚度待核"
        assert restored._parameter_edits["section.inner_diameter"].text() == "  1.65  "
        assert restored.start_edit.text() == "  K0+225  " and restored.end_edit.text() == "终点待核"
        assert restored.has_pending_draft() and not restored.has_changes and not restored.project_host.edit_history.undo
        assert not emitted and restored.updated_inputs == actual
        wrong = deepcopy(state)
        wrong["group_id"] = "different-project-object"
        assert not restored.restore_workspace_state(wrong)
        assert restored.export_workspace_state() == state
        assert not emitted and restored.updated_inputs == actual
    finally:
        restored.dispose_workspace()
        restored.runner.wait(3000)
        restored.deleteLater()
        app.processEvents()


def test_draft_change_marks_edits_but_not_restore_or_step_navigation(workspace, app):
    board = workspace
    changed, adopted = [], []
    board.draft_changed.connect(lambda: changed.append(True))
    board.inputs_applied.connect(adopted.append)
    actual = deepcopy(board.updated_inputs)
    field = board._parameter_edits["construction.bedding_thickness"]
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(field, "unfinished")
    assert changed and board.has_pending_draft()
    count = len(changed)
    board.start_edit.setText("15")
    assert len(changed) > count
    state = board.export_workspace_state()
    count = len(changed)
    assert board.restore_workspace_state(state)
    board._test_stack.setCurrentIndex(1)
    board._test_stack.setCurrentIndex(0)
    app.processEvents()
    assert len(changed) == count and not adopted and board.updated_inputs == actual
    board.discard_pending_draft()
    assert len(changed) == count + 1
    assert not adopted and board.updated_inputs == actual
