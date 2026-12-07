"""Sparse special ranges should leave ordinary sections implicit and editable."""
from copy import deepcopy
import json

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from tests.workspace_history_host import undo_project, workspace_with_history
from test_section_scheme_board import app, board
from test_section_workbench_ui import ui


def _parts(dialog):
    return dialog.updated_inputs["networks"][0]["assets"]


def _choose_scheme(dialog, scheme_id):
    row = next(index for index, scheme in enumerate(dialog._visible_schemes)
               if scheme["scheme_id"] == scheme_id)
    dialog.scheme_list.setCurrentRow(row)


def _apply_special(dialog, scheme_id, start, end):
    _choose_scheme(dialog, scheme_id)
    QTest.mouseClick(dialog.add_special_button, Qt.LeftButton)
    dialog.start_edit.setText(str(start))
    dialog.end_edit.setText(str(end))
    assert dialog.apply_button.isEnabled()
    QTest.mouseClick(dialog.apply_button, Qt.LeftButton)


def test_ordinary_pipe_is_presented_as_default_without_creating_bindings(board):
    original = deepcopy(board.updated_inputs)
    assert "一般埋管" in board.default_summary.text()
    assert "默认" in board.default_summary.text()
    assert board.ranges_table.item(0, 3).text() == "一般埋管段"
    assert "默认采用" in board.ranges_table.item(0, 4).text()
    assert "待匹配" not in board.ranges_table.item(0, 4).text()
    assert board.updated_inputs == original
    assert not _parts(board)[0].get("section_scheme_binding")
    assert not board.has_changes and not board.project_host.edit_history.undo


def test_add_special_requires_explicit_both_endpoints_and_never_applies_whole_line(board):
    original = deepcopy(board.updated_inputs)
    assert board._scheme()["condition"] == "general"
    QTest.mouseClick(board.add_special_button, Qt.LeftButton)
    assert board._scheme()["scheme_id"] == "paddy"
    assert board.start_edit.text() == board.end_edit.text() == ""
    assert board._preview_candidate and not board.batch_check.isChecked()
    assert not board.apply_button.isEnabled()
    board._apply()
    assert board.updated_inputs == original
    board.start_edit.setText("K0+080")
    assert not board.apply_button.isEnabled()
    board._apply()
    assert board.updated_inputs == original
    board.end_edit.setText("120")
    assert board.apply_button.isEnabled()
    assert not board.has_changes and not board.project_host.edit_history.undo


def test_locating_a_station_preserves_unapplied_special_range(board):
    QTest.mouseClick(board.add_special_button, Qt.LeftButton)
    board.start_edit.setText("180")
    board.end_edit.setText("220")
    board.station_edit.setText("30")
    QTest.mouseClick(board.locate_button, Qt.LeftButton)
    assert (board.start_edit.text(), board.end_edit.text()) == ("180", "220")
    assert "未应用" in board.notice.text() and board.has_pending_draft()


def test_preview_completion_keeps_parameter_focus_and_unfinished_decimal(board, app):
    from test_section_workbench_ui import wait_for
    edit = board._parameter_edits["construction.bedding_thickness"]
    board.parameters_toggle.setChecked(True)
    edit.setFocus()
    edit.selectAll()
    QTest.keyClicks(edit, "0.")
    wait_for(app, lambda: board._record is not None and not board.runner.isRunning()
             and not board._debounce.isActive())
    assert board._parameter_edits["construction.bedding_thickness"] is edit
    assert edit.hasFocus() and edit.text() == "0."
    QTest.keyClicks(edit, "45")
    assert edit.text() == "0.45"


def test_add_special_keeps_selected_condition_and_exits_batch_mode(board):
    original = deepcopy(board.updated_inputs)
    _choose_scheme(board, "road")
    board.batch_check.setChecked(True)
    board.ranges_table.item(0, 0).setCheckState(Qt.Checked)
    QTest.mouseClick(board.add_special_button, Qt.LeftButton)
    assert board._scheme()["scheme_id"] == "road"
    assert not board.batch_check.isChecked()
    assert not board.start_edit.text() and not board.end_edit.text()
    assert not board.apply_button.isEnabled()
    assert board.updated_inputs == original and not board.has_changes


def test_special_apply_preserves_both_default_ends_and_marks_only_special_range(board):
    original = deepcopy(board.updated_inputs)
    _apply_special(board, "road", "180米", "K0+220")
    parts = _parts(board)
    assert [(part["station_start"], part["station_end"]) for part in parts] == [
        (0, 180), (180, 220), (220, 300)]
    assert [part["construction"]["bedding_thickness"] for part in parts] == [.1, .3, .1]
    assert not parts[0].get("section_scheme_binding")
    assert parts[1]["section_scheme_binding"]["scheme_id"] == "road"
    assert not parts[2].get("section_scheme_binding")
    for row in (0, 2):
        assert board.ranges_table.item(row, 3).text() == "一般埋管段"
        assert "默认采用" in board.ranges_table.item(row, 4).text()
    assert "已设置" in board.ranges_table.item(1, 4).text()
    assert board._test_original == original


def test_consecutive_special_ranges_keep_unfilled_gaps_default_and_undo_separately(board):
    original = deepcopy(board.updated_inputs)
    _apply_special(board, "paddy", 30, 60)
    first = deepcopy(board.updated_inputs)
    _apply_special(board, "road", 180, 220)
    parts = _parts(board)
    assert [(part["station_start"], part["station_end"]) for part in parts] == [
        (0, 30), (30, 60), (60, 180), (180, 220), (220, 300)]
    assert [part["construction"]["bedding_thickness"] for part in parts] == [.1, .2, .1, .3, .1]
    assert sum(bool(part.get("section_scheme_binding")) for part in parts) == 2
    undo_project(board)
    assert serialize_inputs(board.updated_inputs) == serialize_inputs(first) and board.has_changes
    undo_project(board)
    assert serialize_inputs(board.updated_inputs) == serialize_inputs(original) and not board.has_changes


def test_selecting_ordinary_range_clears_special_candidate_selection(board):
    _apply_special(board, "road", 180, 220)
    board._select_range(1)
    assert board._scheme()["scheme_id"] == "road"
    board._select_range(0)
    assert board._scheme()["condition"] == "general"
    assert not board._preview_candidate
    assert board.start_edit.text() == "K0+000.000"
    assert board.end_edit.text() == "K0+180.000"
    assert board._parameter_edits["construction.bedding_thickness"].text() == "0.1"


def test_restore_default_changes_only_filled_range_and_supports_undo(board):
    _apply_special(board, "road", 100, 200)
    previous = deepcopy(board.updated_inputs)
    board._select_range(1)
    board.start_edit.setText("120")
    board.end_edit.setText("180")
    assert board.restore_default_button.isEnabled()
    QTest.mouseClick(board.restore_default_button, Qt.LeftButton)
    parts = _parts(board)
    assert [(part["station_start"], part["station_end"]) for part in parts] == [
        (0, 100), (100, 120), (120, 180), (180, 200), (200, 300)]
    assert [part["construction"]["bedding_thickness"] for part in parts] == [.1, .3, .1, .3, .1]
    assert parts[2]["section_scheme_binding"]["scheme_id"] == "general"
    undo_project(board)
    assert serialize_inputs(board.updated_inputs) == serialize_inputs(previous)


def test_unfinished_special_draft_reopens_with_raw_range_and_parameters(board, app):
    _apply_special(board, "paddy", 30, 60)
    _choose_scheme(board, "road")
    QTest.mouseClick(board.add_special_button, Qt.LeftButton)
    board.start_edit.setText("  K0+180  ")
    board._parameter_edits["construction.bedding_thickness"].setText("  0.45  ")
    board._parameter_changed("construction.bedding_thickness")
    state = json.loads(json.dumps(board.export_workspace_state(), ensure_ascii=False))
    actual = deepcopy(board.updated_inputs)
    restored = workspace_with_history(inputs=actual, library_path=board.library_path)
    adopted = []
    restored.inputs_applied.connect(adopted.append)
    try:
        assert restored.restore_workspace_state(state)
        assert restored.start_edit.text() == "  K0+180  "
        assert restored.end_edit.text() == ""
        assert restored._scheme()["scheme_id"] == "road"
        assert restored._parameter_edits["construction.bedding_thickness"].text() == "  0.45  "
        assert restored._preview_candidate and restored.has_pending_draft()
        assert not restored.apply_button.isEnabled()
        assert restored.updated_inputs == actual and not adopted
        assert not restored.has_changes and not restored.project_host.edit_history.undo
        restored.end_edit.setText("220")
        assert restored.apply_button.isEnabled()
        restored._apply()
        assert [part["construction"]["bedding_thickness"] for part in _parts(restored)] == [
            .1, .2, .1, .45, .1]
    finally:
        restored.close()
        restored.runner.wait(3000)
        restored.deleteLater()
        app.processEvents()


def test_nonpipe_unbound_range_is_current_structure_section_not_missing_match(board):
    asset = _parts(board)[0]
    asset["section_type"] = "trapezoidal"
    asset["kind"] = "channel"
    asset["section"] = {"inner_width": 2., "inner_height": 1., "side_slope": 1.}
    for scheme in board.schemes:
        scheme["section_types"] = ["trapezoidal"]
        scheme["structure_group"] = "明渠"
    board._refresh_assets()
    assert board.ranges_table.item(0, 3).text() == "当前结构断面"
    assert "待匹配" not in board.ranges_table.item(0, 4).text()
    assert not board.has_changes
    _apply_special(board, "road", 100, 120)
    assert [(part["station_start"], part["station_end"]) for part in _parts(board)] == [
        (0, 100), (100, 120), (120, 300)]


def test_workbench_adopts_real_general_default_and_preserves_historical_result(app):
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel, serialize_inputs
    from test_section_workbench_ui import inputs

    source = inputs(pipe=True)
    panel = SectionWorkbenchPanel()
    try:
        panel._inputs = source
        panel._refresh_assets()
        source_snapshot = serialize_inputs(source)
        historical = {"result_id": "historical-before-default", "sections": [],
                      "inputs": {"workbench": deepcopy(source_snapshot)}}
        panel._result = deepcopy(historical)
        panel._valid = True
        editor = panel._ensure_section_workspace()

        binding = panel._inputs["networks"][0]["assets"][0]["section_scheme_binding"]
        assert binding["scheme_id"] == "tzk_siphon_a"
        assert binding["scheme_snapshot"]["condition"] == "general"
        assert panel._workspace_inputs == serialize_inputs(panel._inputs)
        assert editor.updated_inputs["networks"][0]["assets"][0]["section_scheme_binding"] == binding
        assert panel._result == historical
        assert not panel._valid and not panel.file_delivery_button.isEnabled()
        assert serialize_inputs(source) == source_snapshot
        assert panel._ensure_section_workspace() is editor
    finally:
        panel.shutdown()
        assert panel.runner.wait(5000)
        if hasattr(panel, "terrain_display_runner"):
            assert panel.terrain_display_runner.wait(5000)
        panel.close()
        panel.deleteLater()
        app.processEvents()


def test_general_comparison_previews_defaults_without_changing_calculation(ui):
    from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
    from test_section_workbench_ui import inputs
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes

    app, create, _, _ = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    owner, asset = panel._all_assets()[0]
    before = serialize_inputs(panel._inputs)
    historical = {"result_id": "existing", "sections": [], "excavation_volume": 72.0}
    panel._result = deepcopy(historical)
    panel._valid = True
    panel.show()
    panel._open_section_preparation_item(owner["network_id"], asset["asset_id"])
    app.processEvents()
    panel.pipe_tabs.setCurrentIndex(1)
    board = panel.pipe_general
    assert panel._section_workspace is None
    model = board.comparison.model
    assert board.comparison.source.source_path and not board.comparison.source.isVisible()
    assert model.isVisible() and model.width() == board.comparison.width()
    path = "construction.working_space_left"
    field = board.edits[path]
    original_text = field.text()
    original_floor = tuple(model.geometry_model.floor)
    assert field.isVisible() and not field.isReadOnly()
    assert not board.save_button.isEnabled() and not board.cancel_button.isEnabled()
    assert board.first_unapplied_edit() is None
    assert not asset.get("section_scheme_binding")
    assert serialize_inputs(panel._inputs) == before
    assert panel._result == historical and panel._valid

    formal, report = ensure_default_section_schemes(panel._inputs)
    assert report["changed"]
    previewed = board._group()["asset"]
    adopted = formal["networks"][0]["assets"][0]
    assert previewed["section"]["outer_diameter"] == adopted["section"]["outer_diameter"]
    for key in ("working_space_left", "working_space_right"):
        assert previewed["construction"][key] == adopted["construction"][key]
    assert previewed["construction"]["pipe_seat"] == adopted["construction"]["pipe_seat"]

    QTest.mouseClick(field, Qt.LeftButton)
    field.selectAll()
    QTest.keyClicks(field, "0.95")
    assert tuple(model.geometry_model.floor) != original_floor
    assert board.save_button.isEnabled() and board.cancel_button.isEnabled()
    assert board.first_unapplied_edit() == ("N", "A")
    assert serialize_inputs(panel._inputs) == before
    assert panel._result == historical and panel._valid

    field.selectAll()
    QTest.keyClick(field, Qt.Key_Backspace)
    assert board.error.isVisible() and not board.save_button.isEnabled()
    assert board.cancel_button.isEnabled()
    QTest.mouseClick(board.cancel_button, Qt.LeftButton)
    app.processEvents()
    field = board.edits[path]
    assert field.isVisible() and field.text() == original_text
    assert not board.error.isVisible()
    assert tuple(model.geometry_model.floor) == original_floor
    assert not board.save_button.isEnabled() and not board.cancel_button.isEnabled()
    assert board.first_unapplied_edit() is None

    model.parameterRequested.emit(path)
    assert field.selectedText() == original_text
    QTest.keyClicks(field, "0.95")
    QTest.mouseClick(board.save_button, Qt.LeftButton)
    app.processEvents()
    assert board.edits[path].isVisible() and float(board.edits[path].text()) == 0.95
    assert panel._all_assets()[0][1]["construction"]["working_space_left"] == 0.95
    assert board.first_unapplied_edit() is None
    assert panel._result == historical and not panel._valid
