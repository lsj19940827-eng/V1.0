"""Two real parameter-editor saves keep DN derivation distinct from manual OD."""
from PySide6.QtWidgets import QDialog, QMessageBox, QTableWidgetItem

import pytest

from test_section_scheme_board import app, board, _choose_range
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from 土石方计算.services.pipe_dimensions import mark_imported_pipe_diameter
from 土石方计算.services.section_geometry import pipe_specs
from 土石方计算.services.section_scheme_bindings import validate_section_scheme_bindings


def prepare_dn(board):
    asset = board.updated_inputs["networks"][0]["assets"][0]
    asset["section"] = {"inner_diameter": 1., "pipe_spacing": 0.}
    mark_imported_pipe_diameter(asset)
    board._refresh_assets(("route", "pipe"))
    _choose_range(board, 0, 0., 300.)


def edit_and_apply(board, monkeypatch, *, dn=None, outer=None, wall=None):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(str(args[-1])))
    def edit(dialog):
        if dn is not None:dialog.pipe_table.setItem(0, 6, QTableWidgetItem(str(dn)))
        if outer is not None:dialog.pipe_table.setItem(0, 1, QTableWidgetItem(str(outer)))
        if wall is not None:
            dialog.pipe_table.setItem(0, 2, QTableWidgetItem(str(wall)))
            material = dialog.pipe_table.cellWidget(0, 3)
            material.setCurrentIndex(material.findData("steel"))
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, warnings
        return dialog.result()
    monkeypatch.setattr(AssetParameterDialog, "exec", edit)
    board._advanced_parameters()
    assert board.apply_button.isEnabled(), board.impact.text()
    board._apply()
    assert validate_section_scheme_bindings(board.updated_inputs)["valid"]
    return board.updated_inputs["networks"][0]["assets"][0]


def test_two_bound_editor_saves_keep_1000_1200_1300_dn_automatically_driving_outside(board, monkeypatch):
    prepare_dn(board)
    for dn, metres in ((1200, 1.2), (1300, 1.3)):
        asset = edit_and_apply(board, monkeypatch, dn=dn)
        spec = pipe_specs(asset["section"], require_material=True)[0]
        assert spec["nominal_diameter_m"] == spec["outer_diameter"] == metres
        assert spec["dn_envelope_diameter_m"] == metres
        assert spec["diameter_basis"] == "nominal_dn_construction_envelope"
        record = board.updated_inputs["section_scheme_bindings"][0]
        assert "section.outer_diameter" not in record["overrides"]
        assert "section.dn_envelope_diameter_m" not in record["overrides"]
        assert asset["section"]["hydraulic_inner_diameter_m"] == 1.


def test_manual_outside_override_remains_fixed_when_dn_changes_again(board, monkeypatch):
    prepare_dn(board)
    asset = edit_and_apply(board, monkeypatch, dn=1200, outer=1.35)
    assert asset["section"]["outer_diameter"] == 1.35
    assert board.updated_inputs["section_scheme_bindings"][0]["overrides"]["section.outer_diameter"] == 1.35
    asset = edit_and_apply(board, monkeypatch, dn=1300)
    assert pipe_specs(asset["section"], require_material=True)[0]["outer_diameter"] == 1.35
    assert not asset["section"]["pipes"][0].get("dn_envelope_diameter_m")


def test_wall_edits_keep_derived_construction_bore_out_of_scalar_user_overrides(board, monkeypatch):
    prepare_dn(board)
    for wall, bore in ((50., .9), (60., .88)):
        asset = edit_and_apply(board, monkeypatch, wall=wall)
        assert pipe_specs(asset["section"], require_material=True)[0]["inner_diameter"] == pytest.approx(bore)
        assert not asset["section"].get("earthwork_envelope_only")
        record = board.updated_inputs["section_scheme_bindings"][0]
        assert "section.construction_inner_diameter_m" not in record["overrides"]
        assert "section.diameter_basis" not in record["overrides"]
        assert asset["section"]["hydraulic_inner_diameter_m"] == 1.
