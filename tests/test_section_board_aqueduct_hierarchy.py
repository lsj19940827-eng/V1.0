"""Aqueduct component navigation preserves the body and edits actual parts."""
from copy import deepcopy
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QTableWidget

from app_渠系计算前端.earthwork.engineering_drawings_dialog import EngineeringDrawingsDialog
from app_渠系计算前端.earthwork.aqueduct_frames_dialog import AqueductFramesDialog
from tests.test_aqueduct_frame_generation import asset, alignment, terrain
from test_section_scheme_board import _section


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def board(app):
    first, second = asset(), asset()
    for item, ident, start, end in ((first, "aq-left", 100., 120.), (second, "aq-right", 120., 140.)):
        item.update(asset_id=ident, section_scheme_root_asset_id="aqueduct", station_start=start, station_end=end)
    pipe = {"asset_id": "pipe", "name": "TEST管道", "kind": "pipe", "section_type": "circular_culvert",
        "station_start": 100., "station_end": 140., "section": {"inner_diameter": 1., "wall_thickness": .1},
        "construction": {}, "profile_points": deepcopy(first["profile_points"])}
    original = {"networks": [{"network_id": "route", "name": "TEST线路", "station_prefix": "Q",
        "alignment": alignment().to_dict(), "assets": [first, second, pipe]}]}
    source_snapshot = deepcopy(original)
    calls = []
    def preview(inputs, asset_id, station, **kwargs):
        calls.append(deepcopy(inputs))
        return _section(station)
    dialog = EngineeringDrawingsDialog(inputs=original, terrain=terrain(), preview_callback=preview)
    assert original == source_snapshot
    dialog._test_original = original
    # General pipe defaults are adopted at initialization; later browsing and
    # component edits must preserve this baseline and the caller's source data.
    dialog._test_adopted = deepcopy(dialog.updated_inputs)
    dialog._test_adopted_has_changes = dialog.has_changes
    dialog._test_preview_calls = calls
    dialog.show()
    dialog.station_edit.setText("Q0+110")
    dialog._station_changed()
    app.processEvents()
    yield dialog
    assert original == source_snapshot
    dialog.reject()
    dialog.runner.wait(3000)
    dialog.deleteLater()
    app.processEvents()


def choose(dialog, component):
    dialog.aqueduct_component_choice.setCurrentIndex(dialog.aqueduct_component_choice.findData(component))


def finish_preview(dialog, app):
    dialog._debounce.stop()
    dialog._start_preview()
    deadline = time.monotonic()+3
    while time.monotonic()<deadline:
        app.processEvents()
        if not dialog.runner.isRunning() and dialog._record is not None:
            return
        QTest.qWait(10)
    pytest.fail("component preview did not finish")


def test_aqueduct_components_are_inside_category_and_body_keeps_real_schemes(board):
    assert board.structure_choice.currentText() == "渡槽"
    assert [board.aqueduct_component_choice.itemText(i) for i in range(3)] == ["槽身", "排架柱", "扩大基础"]
    assert board.aqueduct_component_choice.currentData() == "body"
    assert board.aqueduct_component_panel.isVisible()
    assert board.scheme_list.isVisible() and board.frame_button.isHidden()
    assert {scheme["scheme_id"] for scheme in board._visible_schemes} == {"tzk_aqueduct_u", "tzk_aqueduct_rect"}
    assert board.aqueduct_component_panel.isAncestorOf(board.frame_button)
    choose(board, "columns")
    assert board.frame_button.isVisible() and board.frame_button.isEnabled()
    assert board.frame_button.text() == "设置排架柱…"
    assert "Q0+100 ～ Q0+120" in board.aqueduct_component_summary.text()
    assert board.scheme_list.isHidden() and board.apply_button.isHidden()
    assert board.parameters_toggle.isHidden() and board.view_mode.isHidden()
    assert board.ranges_toggle.isHidden() and board.start_edit.isHidden()
    choose(board, "foundation")
    assert board.frame_button.text() == "设置扩大基础…"
    assert board.aqueduct_manual_button.isVisible()


def test_component_browsing_preserves_pending_body_values_and_queries_actual_inputs(board, app):
    board.parameters_toggle.setChecked(True)
    board._overrides["section.inner_width"] = 3.7
    board._preview_candidate = True
    body_edit = board._parameter_edits["section.inner_width"]
    body_edit.setText("待核尺寸")
    board._scheme()["source_review_required"] = "TEST原图核定"
    board.source_review.blockSignals(True)
    board.source_review.setChecked(True)
    board.source_review.blockSignals(False)
    board.view_mode.setCurrentIndex(board.view_mode.findData("source"))
    original = deepcopy(board.updated_inputs)
    saved = (deepcopy(board._overrides), board._preview_candidate, deepcopy(board._history), board.has_changes,
             board.start_edit.text(), board.end_edit.text(), board._scheme()["scheme_id"])
    choose(board, "columns")
    assert board.source_review.isHidden() and board.parameter_panel.isHidden()
    finish_preview(board, app)
    assert board._test_preview_calls[-1] == original
    assert "当前实际区段断面" in board.view_status.text()
    assert "候选" not in board.view_status.text()
    choose(board, "foundation")
    finish_preview(board, app)
    choose(board, "body")
    assert board._parameter_edits["section.inner_width"] is body_edit
    assert body_edit.text() == "待核尺寸"
    assert board.source_review.isChecked() and board.source_review.isVisible()
    assert board.parameter_panel.isVisible() and board.parameters_toggle.isChecked()
    assert board.view_mode.currentData() == "source"
    assert (board._overrides, board._preview_candidate, board._history, board.has_changes,
            board.start_edit.text(), board.end_edit.text(), board._scheme()["scheme_id"]) == saved
    assert board.updated_inputs == original == board._test_adopted


def test_non_aqueduct_object_can_browse_but_cannot_edit_and_other_categories_hide_entry(board, monkeypatch):
    board.asset_choice.setCurrentIndex(1)
    assert board.structure_choice.currentText() != "渡槽"
    assert board.aqueduct_component_panel.isHidden() and not board.frame_button.isVisible()
    board.structure_choice.setCurrentIndex(board.structure_choice.findText("渡槽"))
    choose(board, "foundation")
    assert board.aqueduct_component_panel.isVisible()
    assert not board.frame_button.isEnabled() and not board.aqueduct_manual_button.isEnabled()
    assert "仅浏览" in board.aqueduct_component_summary.text()
    before = deepcopy(board.updated_inputs)
    monkeypatch.setattr(AqueductFramesDialog, "__init__", lambda *args, **kwargs: pytest.fail("non-aqueduct editor opened"))
    board._edit_aqueduct_frames("foundation")
    board._apply()
    assert board.updated_inputs == before
    assert board.has_changes == board._test_adopted_has_changes
    other = next(i for i in range(board.structure_choice.count()) if board.structure_choice.itemText(i) != "渡槽")
    board.structure_choice.setCurrentIndex(other)
    assert board.aqueduct_component_choice.currentData() == "body"
    assert board.aqueduct_component_panel.isHidden() and board.frame_button.isHidden()
    board.asset_choice.setCurrentIndex(0)
    assert board.structure_choice.currentText() == "渡槽"
    assert board.aqueduct_component_choice.currentData() == "body"
    assert board._scheme()["scheme_id"] == "tzk_aqueduct_rect"


def test_component_summary_tracks_actual_part_and_boundary_side(board):
    choose(board, "columns")
    board.station_edit.setText("Q0+120")
    board.side_choice.setCurrentIndex(board.side_choice.findData("left"))
    board._station_changed()
    assert "Q0+100 ～ Q0+120" in board.aqueduct_component_summary.text()
    board.side_choice.setCurrentIndex(board.side_choice.findData("right"))
    assert "Q0+120 ～ Q0+140" in board.aqueduct_component_summary.text()
    board.station_edit.setText("Q0+150")
    board._station_changed()
    assert not board.frame_button.isEnabled()
    assert "有效桩号区段" in board.aqueduct_component_summary.text()


@pytest.mark.parametrize("component", ["columns", "foundation"])
def test_component_actions_open_focused_real_editor_commit_actual_part_and_undo(board, monkeypatch, component):
    original = deepcopy(board.updated_inputs)
    choose(board, component)
    def edit(dialog):
        assert dialog.initial_component == component
        assert dialog._station_prefix == "Q"
        assert dialog._source["asset_id"] == "aq-left"
        dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData("explicit"))
        dialog.stations_edit.setPlainText("Q0+110")
        dialog.top_deduction_edit.setText("0.6")
        for column, value in enumerate(("TEST柱", "0", "0.4", "0.5")):
            dialog.columns_table.item(0, column).setText(value)
        dialog.columns_table.item(0, 5).setText("C30")
        if component == "columns":
            dialog.foundation_offset_edit.setText("0.2")
        else:
            dialog.foundation_mode_combo.setCurrentIndex(dialog.foundation_mode_combo.findData("weathering"))
            for field, value in ((dialog.strong_top_depth_edit, "0.8"), (dialog.strong_bottom_depth_edit, "3"),
                    (dialog.embedment_edit, "0.4"), (dialog.foundation_thickness_edit, "0.5"),
                    (dialog.foundation_length_edit, "2"), (dialog.foundation_width_edit, "2"),
                    (dialog.foundation_grade_edit, "C25"), (dialog.foundation_same_space_edit, "0.2"),
                    (dialog.foundation_same_slope_edit, "0.5")):
                field.setText(value)
            dialog.foundation_same_button.click()
        dialog.apply()
        assert dialog.result() == QDialog.Accepted, dialog.status_label.text()
        return dialog.result()
    monkeypatch.setattr(AqueductFramesDialog, "exec", edit)
    board.frame_button.click()
    parts = board.updated_inputs["networks"][0]["assets"]
    assert parts[1:] == original["networks"][0]["assets"][1:]
    assert parts[0]["section"]["inner_width"] == original["networks"][0]["assets"][0]["section"]["inner_width"]
    assert len(parts[0]["section"]["aqueduct_frame_layout"]["generated_snapshot"]["columns"]) == 1
    foundations = [member for member in parts[0]["section"]["discrete_components"] if member.get("generated_aqueduct_foundation_member")]
    assert len(foundations) == (component == "foundation")
    assert board.has_changes and len(board._history) == 1
    assert board.aqueduct_component_choice.currentData() == component
    assert board._current_part()["asset_id"] == "aq-left"
    assert board.station_edit.text() == "Q0+110"
    assert board._test_adopted == original
    board._undo()
    assert board.updated_inputs == original
    assert board.has_changes == board._test_adopted_has_changes


def test_cancelled_component_editor_keeps_source_and_pending_body_candidate(board, monkeypatch):
    board._overrides = {"section.base_thickness": .77}
    board._preview_candidate = True
    choose(board, "foundation")
    original = deepcopy(board.updated_inputs)
    def cancel(dialog):
        dialog.asset["section"]["inner_width"] = 999.
        dialog.reject()
        return dialog.result()
    monkeypatch.setattr(AqueductFramesDialog, "exec", cancel)
    board.frame_button.click()
    assert board.updated_inputs == original == board._test_adopted
    assert board._overrides == {"section.base_thickness": .77} and board._preview_candidate
    assert board.has_changes == board._test_adopted_has_changes and not board._history


def test_component_commit_preserves_nonmiddle_part_and_unfinished_independent_body_draft(board, app):
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    from tests.test_aqueduct_frame_generation import layout
    board.parameters_toggle.setChecked(True)
    board._overrides = {"section.inner_width": 3.7}
    board._preview_candidate = True
    body_edit = board._parameter_edits["section.inner_width"]
    body_edit.setText("尚待核对的尺寸")
    board.start_edit.setText("Q0+105")
    board.end_edit.setText("Q0+115")
    board.batch_check.setChecked(True)
    board.ranges_table.item(0, 0).setCheckState(Qt.Checked)
    board.view_mode.setCurrentIndex(board.view_mode.findData("source"))
    choose(board, "foundation")
    original = deepcopy(board.updated_inputs)
    part = board._current_part()
    config = layout()
    config["stations"] = [110.]
    updated = generate_aqueduct_frames(part, terrain(), layout=config, alignment=alignment())
    board._commit_aqueduct_part(part, updated, "foundation", "TEST已采用")
    assert board._current_part()["asset_id"] == "aq-left"
    assert board.station_edit.text() == "Q0+110" and board.side_choice.currentData() == "right"
    assert "Q0+100 ～ Q0+120" in board.aqueduct_component_summary.text()
    assert board.start_edit.text() == "Q0+105" and board.end_edit.text() == "Q0+115"
    assert board.batch_check.isChecked() and board.ranges_table.item(0, 0).checkState() == Qt.Checked
    assert board.ranges_table.item(1, 0).checkState() == Qt.Unchecked
    assert board._overrides == {"section.inner_width": 3.7} and board._preview_candidate
    assert len(board._history) == 1 and board.has_changes
    finish_preview(board, app)
    choose(board, "body")
    assert board._parameter_edits["section.inner_width"] is body_edit
    assert body_edit.text() == "尚待核对的尺寸"
    assert board.parameters_toggle.isChecked() and board.parameter_panel.isVisible()
    assert board.view_mode.currentData() == "source"
    assert board._current_part()["section"]["inner_width"] == 2.
    assert board._test_adopted == original
    board._undo()
    assert board.updated_inputs == original
    assert board.has_changes == board._test_adopted_has_changes


def test_manual_component_entry_saves_actual_part_and_has_single_undo(board, monkeypatch):
    choose(board, "columns")
    original = deepcopy(board.updated_inputs)
    def edit(dialog):
        table = dialog.findChildren(QTableWidget)[0]
        for column, value in ((0, "手工墩柱"), (4, "Q0+105"), (5, "Q0+106"), (6, "0"),
                (7, "0.6"), (8, "3"), (9, "5")):
            table.item(0, column).setText(value)
        table.cellWidget(0, 1).setCurrentIndex(table.cellWidget(0, 1).findData("pier"))
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        return dialog.result()
    monkeypatch.setattr(QDialog, "exec", edit)
    board.aqueduct_manual_button.click()
    part = board.updated_inputs["networks"][0]["assets"][0]
    assert part["section"]["discrete_components"][0]["name"] == "手工墩柱"
    assert part["section"]["discrete_components"][0]["station_start"] == 105.
    assert not board._overrides and board.has_changes and len(board._history) == 1
    assert board.aqueduct_component_choice.currentData() == "columns"
    assert board._test_adopted == original
    board._undo()
    assert board.updated_inputs == original
    assert board.has_changes == board._test_adopted_has_changes
