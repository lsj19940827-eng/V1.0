"""U hydraulic angles are editable and survive actual workspace serialization."""
import copy
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtWidgets import QApplication, QDialog
from qfluentwidgets import InfoBar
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


@pytest.mark.parametrize("key,invalid,corrected", [
    ("u_arc_angle_degrees", "0", "270"), ("u_arc_angle_degrees", "360.01", "360"),
    ("u_side_angle_degrees", "90", "14"), ("u_side_angle_degrees", "nan", "0")])
def test_current_workspace_keeps_failed_u_angle_edits_open_for_correction(app, monkeypatch, key, invalid, corrected):
    warnings = []
    monkeypatch.setattr(InfoBar, "warning", lambda title, message, **kwargs: warnings.append(message))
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
