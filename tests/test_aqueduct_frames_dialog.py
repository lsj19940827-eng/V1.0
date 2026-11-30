"""The frame editor previews actual elevations and applies without mutating input."""
from copy import deepcopy
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from app_渠系计算前端.earthwork.aqueduct_frames_dialog import AqueductFramesDialog
from tests.test_aqueduct_frame_generation import asset, alignment, layout, terrain


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_foundation_entry_focuses_its_fields_without_changing_saved_configuration(app):
    from tests.test_aqueduct_foundation_generation import foundation_layout
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    current = generate_aqueduct_frames(asset(), terrain(), layout=foundation_layout(), alignment=alignment())
    original = deepcopy(current)
    dialog = AqueductFramesDialog(current, terrain(), alignment=alignment(), initial_component="foundation")
    try:
        dialog.show(); app.processEvents()
        assert dialog.initial_component == "foundation"
        assert dialog.windowTitle().startswith("渡槽 · 扩大基础")
        for target in (dialog.foundation_length_edit, dialog.foundation_width_edit, dialog.foundation_pit_table):
            point = target.mapTo(dialog._scroll_area.viewport(), target.rect().center())
            assert dialog._scroll_area.viewport().rect().contains(point)
        assert dialog.asset == original and current == original
        assert dialog.foundation_mode_combo.currentData() == "weathering"
        dialog.reject()
        assert current == original
    finally:
        dialog.close()


def test_foundation_entry_keeps_legacy_offset_mode_until_user_changes_it(app):
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    current = generate_aqueduct_frames(asset(), terrain(), layout=layout(), alignment=alignment())
    original = deepcopy(current)
    dialog = AqueductFramesDialog(current, terrain(), alignment=alignment(), initial_component="foundation")
    try:
        dialog.show(); app.processEvents()
        assert dialog.foundation_mode_combo.currentData() == "offset"
        assert not dialog.foundation_enable_check.isChecked()
        point = dialog.foundation_mode_combo.mapTo(dialog._scroll_area.viewport(), dialog.foundation_mode_combo.rect().center())
        assert dialog._scroll_area.viewport().rect().contains(point)
        assert dialog.asset == original and current == original
    finally:
        dialog.reject()


def test_editor_previews_then_applies_and_preserves_sources(app):
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    current = generate_aqueduct_frames(asset(), terrain(), layout=layout(), alignment=alignment())
    original = deepcopy(current)
    dialog = AqueductFramesDialog(current, terrain(), alignment=alignment().to_dict())
    try:
        updated = dialog.preview()
        assert updated is not None
        assert dialog.preview_table.rowCount() == 4
        assert dialog.preview_table.item(0, 7).text() == "5.900"
        assert dialog.preview_table.item(1, 7).text() == "6.700"
        assert current == original
        dialog.foundation_offset_edit.setText("-0.5")
        dialog.apply()
        assert dialog.result() == QDialog.Accepted
        assert dialog.asset["section"]["aqueduct_frame_layout"]["foundation_top_offset_m"] == -.5
        assert current == original
        loaded = AqueductFramesDialog(dialog.asset, terrain(), alignment=alignment())
        try:
            assert loaded.preview() is not None
            assert loaded.preview_table.item(0, 7).text() == "6.600"
        finally:
            loaded.close()
    finally:
        dialog.close()


def test_new_editor_keeps_unknown_dimensions_blank_and_missing_ground_blocked(app):
    current = asset()
    dialog = AqueductFramesDialog(current, None, alignment=alignment())
    try:
        assert dialog.spacing_edit.text() == ""
        assert dialog.columns_table.item(0, 2).text() == ""
        assert dialog.columns_table.item(0, 3).text() == ""
        assert dialog.foundation_mode_combo.currentData() == "offset"
        assert dialog.foundation_offset_edit.isEnabled()
        assert not dialog.weathering_group.isEnabled()
        assert dialog.foundation_enable_check.isChecked()
        assert not dialog.foundation_enable_check.isEnabled()
        assert dialog.foundation_length_edit.text() == ""
        assert dialog.foundation_width_edit.text() == ""
        assert dialog.foundation_grade_edit.text() == ""
        assert all(dialog.foundation_pit_table.item(row, col).text() == ""
                   for row in range(4) for col in (1, 2))
        for edit in (dialog.strong_top_depth_edit, dialog.strong_bottom_depth_edit,
                     dialog.weak_bottom_depth_edit, dialog.embedment_edit, dialog.foundation_thickness_edit):
            assert edit.text() == ""
        assert "地形" in dialog.status_label.text()
        dialog.apply()
        assert dialog.result() != QDialog.Accepted
        assert "地形" in dialog.status_label.text()
        assert "aqueduct_frame_layout" not in current["section"]
    finally:
        dialog.close()


def weathering_editor():
    """Open an existing valid layout, then opt into user-supplied geology."""
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    current = generate_aqueduct_frames(asset(), terrain(), layout=layout(), alignment=alignment())
    dialog = AqueductFramesDialog(current, terrain(), alignment=alignment())
    dialog.foundation_mode_combo.setCurrentIndex(dialog.foundation_mode_combo.findData("weathering"))
    dialog.strong_top_depth_edit.setText("0.8")
    dialog.strong_bottom_depth_edit.setText("3")
    dialog.embedment_edit.setText("0.4")
    dialog.foundation_thickness_edit.setText("0.5")
    return current, dialog


def test_weathering_strong_layer_previews_column_bottom_and_reopens(app):
    current, dialog = weathering_editor()
    original = deepcopy(current)
    try:
        assert dialog.weathering_group.isEnabled()
        assert not dialog.foundation_offset_edit.isEnabled()
        assert "必填" in dialog.strong_top_depth_label.text()
        assert not dialog.foundation_enable_check.isChecked()
        updated = dialog.preview()
        assert updated is not None
        # First actual column terrain is 3.4: foundation bottom=3.4-.8-.4,
        # foundation top=2.2+.5 and column top=9.5, so height=6.8.
        assert dialog.preview_table.item(0, 7).text() == "6.800"
        assert dialog.preview_table.item(0, 8).text() == "2.600"
        assert dialog.preview_table.item(0, 9).text() == "0.400"
        assert dialog.preview_table.item(0, 10).text() == "—"
        assert dialog.preview_table.item(0, 11).text() == "2.200"
        assert dialog.preview_table.item(0, 12).text() == "2.700"
        assert current == original
        dialog.apply()
        assert dialog.result() == QDialog.Accepted
        saved = json.loads(json.dumps(dialog.asset, ensure_ascii=False))
        config = saved["section"]["aqueduct_frame_layout"]
        assert config["foundation_mode"] == "weathering"
        assert config["weathering_foundation"]["bearing_layer"] == "strong"
        assert config["weathering_foundation"]["strong_top_depth_m"] == .8
        assert current == original
        reopened = AqueductFramesDialog(saved, terrain(), alignment=alignment())
        try:
            assert reopened.foundation_mode_combo.currentData() == "weathering"
            assert reopened.strong_top_depth_edit.text() == "0.8"
            assert reopened.foundation_thickness_edit.text() == "0.5"
            assert not reopened.foundation_enable_check.isChecked()
            assert reopened.preview() is not None
            assert reopened.preview_table.item(0, 7).text() == "6.800"
            assert reopened.asset == saved
        finally:
            reopened.close()
    finally:
        dialog.close()


def test_weak_layer_uses_strong_lower_boundary_and_optional_bounds(app):
    current, dialog = weathering_editor()
    original = deepcopy(current)
    try:
        dialog.bearing_layer_combo.setCurrentIndex(dialog.bearing_layer_combo.findData("weak"))
        dialog.strong_top_depth_edit.clear()
        assert "可选" in dialog.strong_top_depth_label.text()
        assert dialog.preview() is not None
        assert dialog.preview_table.item(0, 7).text() == "9.000"
        assert dialog.preview_table.item(0, 8).text() == "—"
        assert dialog.preview_table.item(0, 9).text() == "0.400"
        assert dialog.preview_table.item(0, 11).text() == "0.000"
        assert dialog.preview_table.item(0, 12).text() == "0.500"
        # A supplied weak lower boundary must also contain the foundation bottom.
        dialog.weak_bottom_depth_edit.setText("3.2")
        assert dialog.preview() is None
        assert dialog.preview_table.rowCount() == 0
        assert "持力层下限" in dialog.status_label.text()
        dialog.reject()
        assert current == original
        assert dialog.asset == original
    finally:
        dialog.close()


def test_missing_layer_values_block_apply_and_modes_keep_independent_values(app):
    _current, dialog = weathering_editor()
    try:
        dialog.strong_top_depth_edit.clear()
        dialog.apply()
        assert dialog.result() != QDialog.Accepted
        assert "强风化" in dialog.status_label.text()
        assert dialog.preview_table.rowCount() == 0
        dialog.foundation_mode_combo.setCurrentIndex(dialog.foundation_mode_combo.findData("offset"))
        assert dialog.foundation_offset_edit.isEnabled()
        assert not dialog.weathering_group.isEnabled()
        assert dialog.foundation_offset_edit.text() == "0.2"
        assert "weathering_foundation" not in dialog.layout_values()
        assert dialog.preview() is not None
        assert dialog.preview_table.item(0, 7).text() == "5.900"
        dialog.foundation_mode_combo.setCurrentIndex(dialog.foundation_mode_combo.findData("weathering"))
        assert dialog.embedment_edit.text() == "0.4"
        assert dialog.strong_bottom_depth_edit.text() == "3"
        assert not dialog.foundation_offset_edit.isEnabled()
        dialog.bearing_layer_combo.setCurrentIndex(dialog.bearing_layer_combo.findData("weak"))
        dialog.strong_bottom_depth_edit.clear()
        dialog.apply()
        assert dialog.result() != QDialog.Accepted
        assert "强风化" in dialog.status_label.text()
    finally:
        dialog.close()


def test_explicit_chainages_and_preview_failure_are_visible(app):
    dialog = AqueductFramesDialog(asset(), terrain(), alignment=alignment())
    try:
        dialog.mode_combo.setCurrentIndex(1)
        dialog.stations_edit.setPlainText("K0+110，K0+130")
        dialog.top_deduction_edit.setText("0.6")
        dialog.foundation_offset_edit.setText("0.2")
        for col, value in enumerate(("TEST柱", "-2", ".4", ".5")):
            dialog.columns_table.item(0, col).setText(value)
        dialog.columns_table.item(0, 5).setText("C30")
        assert dialog.preview() is not None
        assert dialog.preview_table.rowCount() == 2
        dialog.foundation_offset_edit.setText("20")
        assert dialog.preview() is None
        assert dialog.preview_table.rowCount() == 0
        assert "K110.000" in dialog.status_label.text()
        assert "柱高" in dialog.status_label.text()
    finally:
        dialog.close()


def full_foundation_editor():
    current, dialog = weathering_editor()
    dialog.foundation_enable_check.setChecked(True)
    dialog.foundation_length_edit.setText("2")
    dialog.foundation_width_edit.setText("2")
    dialog.foundation_grade_edit.setText("C25")
    dialog.foundation_same_space_edit.setText("0.2")
    dialog.foundation_same_slope_edit.setText("0.5")
    dialog.foundation_same_button.click()
    return current, dialog


def test_full_foundation_previews_footprint_level_volume_and_json_reopens(app):
    current, dialog = full_foundation_editor()
    original = deepcopy(current)
    try:
        assert not dialog.foundation_parameters_content.isHidden()
        assert "0.5" in dialog.foundation_thickness_value_label.text()
        updated = dialog.preview()
        assert updated is not None, dialog.status_label.text()
        # The 2x2m footing sees terrain 3.1..3.7m; use 3.1 rather than
        # centre terrain 3.4, making base=1.9m and foundation top=2.4m.
        assert dialog.preview_table.item(0, 5).text() == "3.400"
        assert dialog.preview_table.item(0, 7).text() == "7.100"
        assert dialog.preview_table.item(0, 11).text() == "1.900"
        assert dialog.preview_table.item(0, 12).text() == "2.400"
        assert dialog.preview_table.item(0, 13).text() == "2.000×2.000×0.500"
        assert dialog.preview_table.item(0, 14).text() == "2.000"
        assert dialog.preview_table.item(0, 15).text() == "3.100 / 3.700"
        assert "基础混凝土 8.000 m³" in dialog.status_label.text()
        assert current == original
        dialog.apply()
        assert dialog.result() == QDialog.Accepted
        saved = json.loads(json.dumps(dialog.asset, ensure_ascii=False))
        config = saved["section"]["aqueduct_frame_layout"]
        assert config["foundation"]["enabled"] is True
        assert config["foundation"]["grade"] == "C25"
        assert config["foundation"]["width_m"] == config["foundation"]["length_m"] == 2.
        assert "foundation_thickness_m" not in config["foundation"]
        assert config["weathering_foundation"]["foundation_thickness_m"] == .5
        assert len(config["generated_snapshot"]["foundations"]) == 4
        reopened = AqueductFramesDialog(saved, terrain(), alignment=alignment())
        try:
            assert reopened.foundation_enable_check.isChecked()
            assert reopened.foundation_length_edit.text() == "2"
            assert reopened.foundation_grade_edit.text() == "C25"
            assert all(reopened.foundation_pit_table.item(row, 1).text() == "0.2" for row in range(4))
            assert all(reopened.foundation_pit_table.item(row, 2).text() == "0.5" for row in range(4))
            assert reopened.preview() is not None
            assert reopened.preview_table.item(0, 7).text() == "7.100"
            assert reopened.asset == saved
        finally:
            reopened.close()
    finally:
        dialog.close()


def test_full_foundation_missing_design_fields_and_pit_sides_block_apply(app):
    _current, dialog = weathering_editor()
    try:
        dialog.foundation_enable_check.setChecked(True)
        dialog.apply()
        assert dialog.result() != QDialog.Accepted
        assert "基础" in dialog.status_label.text()
        dialog.foundation_length_edit.setText("2")
        dialog.foundation_width_edit.setText("2")
        dialog.apply()
        assert dialog.result() != QDialog.Accepted
        assert "工作面" in dialog.status_label.text()
        # The shortcut must never turn omitted values into assumed zeroes.
        dialog.foundation_same_button.click()
        assert all(dialog.foundation_pit_table.item(row, col).text() == "" for row in range(4) for col in (1, 2))
        dialog.foundation_same_space_edit.setText("0.2")
        dialog.foundation_same_slope_edit.setText("0.5")
        dialog.foundation_same_button.click()
        dialog.foundation_pit_table.item(2, 2).setText("")
        dialog.apply()
        assert dialog.result() != QDialog.Accepted
        assert "坡" in dialog.status_label.text()
        dialog.foundation_pit_table.item(2, 2).setText("0.5")
        updated = dialog.preview()
        assert updated is not None
        assert updated["section"]["aqueduct_frame_layout"]["foundation"]["grade"] == ""
        assert "等级待明确" in dialog.status_label.text()
        dialog.foundation_parameters_toggle.setChecked(False)
        assert dialog.foundation_parameters_content.isHidden()
        # Collapsing the editor does not omit the explicit foundation settings.
        assert dialog.layout_values()["foundation"]["pit_construction"]["excavation_slope_front"] == "0.5"
    finally:
        dialog.close()


def test_full_foundation_cancel_isolated_and_disable_removes_generated_foundations(app):
    current, dialog = full_foundation_editor()
    original = deepcopy(current)
    try:
        updated = dialog.preview()
        assert updated is not None
        dialog.reject()
        assert dialog.asset == original and current == original
    finally:
        dialog.close()
    reopened = AqueductFramesDialog(updated, terrain(), alignment=alignment())
    try:
        reopened.foundation_enable_check.setChecked(False)
        assert reopened.layout_values()["foundation"] == {"enabled": False}
        reopened.apply()
        assert reopened.result() == QDialog.Accepted
        config = reopened.asset["section"]["aqueduct_frame_layout"]
        assert not config.get("foundation", {}).get("enabled", False)
        assert not any(member.get("generated_aqueduct_foundation_member")
                       for member in reopened.asset["section"]["discrete_components"])
        assert "当前仅生成柱身" in reopened.status_label.text()
        assert any(member.get("generated_aqueduct_foundation_member") for member in updated["section"]["discrete_components"])
    finally:
        reopened.close()
