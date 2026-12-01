"""U hydraulic angles are editable and survive actual workspace serialization."""
import copy
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
from app_渠系计算前端.earthwork.independent_parameter_dialog import ParameterDialog
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from app_渠系计算前端.project_codec import ProjectCodec


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def source(**section):
    return {"asset_id": "u-source", "name": "马鹏原U形", "kind": "open_channel", "section_type": "u_channel",
            "enabled": True, "station_start": 0, "station_end": 10,
            "section": {"inner_radius": .5, "inner_height": 1.5, "wall_thickness": .2, **section},
            "construction": {}, "geometry_sections": [{"old": True}],
            "original_fields": {"theta": 152, "alpha": 14}}


def item(dialog, key):
    row = next(i for i, field in enumerate(dialog.FIELDS) if field[0] == "section."+key)
    assert dialog.table.item(row, 2).text() == "°"
    return dialog.table.item(row, 1)


def test_u_defaults_display_without_mutating_original_or_cancelled_record(app):
    original = source()
    snapshot = copy.deepcopy(original)
    dialog = ParameterDialog(original)
    assert float(item(dialog, "u_arc_angle_degrees").text()) == 180
    assert float(item(dialog, "u_side_angle_degrees").text()) == 0
    dialog.reject()
    assert original == snapshot and "u_arc_angle_degrees" not in dialog.asset["section"]
    dialog.deleteLater()


def test_u_hydraulic_angles_edit_and_actual_codec_json_roundtrip(app):
    original = source(u_arc_angle_degrees=152, u_side_angle_degrees=14)
    snapshot = copy.deepcopy(original)
    dialog = ParameterDialog(original)
    assert float(item(dialog, "u_arc_angle_degrees").text()) == 152
    assert float(item(dialog, "u_side_angle_degrees").text()) == 14
    item(dialog, "u_arc_angle_degrees").setText("150.5")
    item(dialog, "u_side_angle_degrees").setText("13.25")
    dialog.accept()
    assert dialog.result() == QDialog.Accepted
    assert original == snapshot and "geometry_sections" not in dialog.asset
    document = {"earthwork_panel": {"schema_version": "1.0", "assets": [dialog.asset]}}
    normalized = ProjectCodec.normalize(json.loads(json.dumps(document, ensure_ascii=False)))
    restored = normalized["earthwork_panel"]["assets"][0]
    assert restored["section"]["u_arc_angle_degrees"] == 150.5
    assert restored["section"]["u_side_angle_degrees"] == 13.25
    assert restored["original_fields"] == original["original_fields"]
    reopened = ParameterDialog(restored)
    assert float(item(reopened, "u_arc_angle_degrees").text()) == 150.5
    assert float(item(reopened, "u_side_angle_degrees").text()) == 13.25
    reopened.deleteLater(); dialog.deleteLater()


def test_u_defaults_are_explicit_after_user_saves_existing_u_record(app):
    dialog = ParameterDialog(source())
    dialog.accept()
    assert dialog.asset["section"]["u_arc_angle_degrees"] == 180
    assert dialog.asset["section"]["u_side_angle_degrees"] == 0
    dialog.deleteLater()


def test_unrelated_section_does_not_receive_u_defaults(app):
    original = source()
    original["section_type"] = "rectangular_channel"
    dialog = ParameterDialog(original)
    assert not item(dialog, "u_arc_angle_degrees").text()
    assert not item(dialog, "u_side_angle_degrees").text()
    dialog.accept()
    assert "u_arc_angle_degrees" not in dialog.asset["section"]
    assert "u_side_angle_degrees" not in dialog.asset["section"]
    dialog.deleteLater()


def test_u_editor_accepts_hydraulic_angles_above_semicircle(app):
    dialog = ParameterDialog(source(u_arc_angle_degrees=270, u_side_angle_degrees=0))
    dialog.accept()
    assert dialog.result() == QDialog.Accepted and dialog.asset["section"]["u_arc_angle_degrees"] == 270
    dialog.deleteLater()


@pytest.mark.parametrize("field,value", [("u_arc_angle_degrees", "0"), ("u_arc_angle_degrees", "360.01"),
    ("u_side_angle_degrees", "90"), ("u_side_angle_degrees", "nan")])
def test_invalid_u_angles_stay_in_editor_without_mutating_original(app, monkeypatch, field, value):
    original = source(u_arc_angle_degrees=152, u_side_angle_degrees=14)
    snapshot = copy.deepcopy(original)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    dialog = ParameterDialog(original)
    item(dialog, field).setText(value)
    dialog.accept()
    assert dialog.result() == QDialog.Rejected and warnings
    assert original == snapshot and dialog.asset == original
    dialog.deleteLater()


@pytest.mark.parametrize("key,invalid,corrected", [
    ("u_arc_angle_degrees", "0", "270"), ("u_arc_angle_degrees", "360.01", "360"),
    ("u_side_angle_degrees", "90", "14"), ("u_side_angle_degrees", "nan", "0")])
def test_current_workspace_keeps_failed_u_angle_edits_open_for_correction(app, monkeypatch, key, invalid, corrected):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    original = source()
    dialog = AssetParameterDialog(original)
    before = copy.deepcopy(dialog.asset)
    field = dialog.fields["section." + key]
    assert float(field.text()) == (180 if key == "u_arc_angle_degrees" else 0)
    dialog.fields["section.inner_radius"].setText("0.6")
    field.setText(invalid)
    dialog.accept()
    assert dialog.result() == QDialog.Rejected and warnings and dialog.asset == before
    assert original["section"]["inner_radius"] == .5 and key not in original["section"]
    field.setText(corrected)
    dialog.accept()
    assert dialog.result() == QDialog.Accepted, warnings
    assert dialog.asset["section"][key] == float(corrected) and dialog.asset["section"]["inner_radius"] == .6
    dialog.deleteLater()
