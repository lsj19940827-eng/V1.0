"""Located segment pipe-table edits retain both manual and DN-driven diameters."""
from copy import deepcopy

import pytest
from PySide6.QtWidgets import QDialog

from app_渠系计算前端.earthwork.parameter_section_view import ParameterSectionView
from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
from app_渠系计算前端.earthwork.segment_parameter_dialog import LocatedSegmentParameters
from test_default_section_schemes import source
from test_special_pipe_materials import group
from test_special_pipe_materials_ui import app
from 土石方计算.services.pipe_dimensions import mark_imported_pipe_diameter
from 土石方计算.services.section_geometry import pipe_specs
from 土石方计算.services.section_scheme_bindings import replay_section_schemes, validate_section_scheme_bindings


def edit_detailed_parameters(widget, edit):
    scheme = widget._scheme()
    source, defaults, required, general = widget._parameter_context()
    source["section_scheme_binding"] = {"scheme_id": scheme["scheme_id"], "scheme_snapshot": scheme}
    dialog = LocatedSegmentParameters(source, scheme, set(defaults) | required, required, "K", None,
                                      general=general, view=ParameterSectionView())
    try:
        edit(dialog)
        widget._draft()["overrides"].update(dialog.adopted_changes())
    finally:
        dialog.parameter_preview.detach()
        dialog.close()


def test_reopened_located_segment_retains_dn_material_and_actual_gaps(app):
    value = source()
    asset = value["networks"][0]["assets"][0]
    asset["section"] = {"inner_diameter": 1., "pipe_count": 2, "pipe_spacing": .25,
                        "pipes": [{"inner_diameter": 1.}, {"inner_diameter": .8}]}
    mark_imported_pipe_diameter(asset)
    baseline = deepcopy(asset)
    g = group(value)
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(value, g["route_id"], g["asset_id"])
    widget.open_add()
    widget.edits["start"].setText("5")
    widget.edits["end"].setText("15")
    def edit(dialog):
        for face in ("top", "bottom", "side"):
            dialog.fields[f"construction.encasement.{face}_thickness"].setText(".42")
        dialog.pipe_table.item(0, 6).setText("1200")
        dialog.pipe_table.item(1, 1).setText(".94")
        dialog.pipe_table.item(1, 2).setText("70")
        materials = dialog.pipe_table.cellWidget(1, 3)
        materials.setCurrentIndex(materials.findData("steel"))
        dialog.fields["section.pipe_spacing"].setText(".45")
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, dialog._inline_message.text()

    edit_detailed_parameters(widget, edit)
    overrides = widget._draft()["overrides"]
    assert "section.outer_diameter" not in overrides
    assert "section.dn_envelope_diameter_m" not in overrides
    assert overrides["section.pipes"][0]["dn_envelope_diameter_m"] == 1.2
    assert widget.save(), widget.error.text()
    assert widget.table.currentRow() == 0
    widget._edit()

    def change_dn(dialog):
        assert float(dialog.pipe_table.item(0, 1).text()) == 1.2
        assert float(dialog.pipe_table.item(1, 1).text()) == .94
        assert dialog.pipe_table.cellWidget(1, 3).currentData() == "steel"
        assert float(dialog.fields["section.pipe_spacing"].text()) == .45
        dialog.pipe_table.item(0, 6).setText("1300")
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, dialog._inline_message.text()

    edit_detailed_parameters(widget, change_dn)
    assert widget.save(), widget.error.text()
    replayed = replay_section_schemes(value, widget._inputs)
    assert validate_section_scheme_bindings(replayed)["valid"]
    for state in (widget._inputs, replayed):
        before, edited, after = state["networks"][0]["assets"]
        assert before["section"]["pipe_spacing"] == after["section"]["pipe_spacing"] == .25
        assert edited["section"]["pipe_spacing"] == .45
        first, second = pipe_specs(edited["section"], require_material=True)
        assert first["outer_diameter"] == first["nominal_diameter_m"] == first["dn_envelope_diameter_m"] == 1.3
        assert second["outer_diameter"] == pytest.approx(.94)
        assert second["material"] == "steel" and second["wall_thickness"] == .07
        assert second["offset"] - first["offset"] == pytest.approx(.45 + (1.3 + .94)/2)
    assert asset == baseline


def test_same_dialog_updates_drawing_dimensions_preserving_project_and_manual_values(app):
    value = source()
    pipe = value["networks"][0]["assets"][0]
    pipe["section"] = {"inner_diameter":1., "pipe_spacing":0.}
    pipe["construction"]["working_space_left"] = .72
    mark_imported_pipe_diameter(pipe)
    g = group(value)
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(value, g["route_id"], g["asset_id"])
    widget.open_add()
    widget.edits["start"].setText("5")
    widget.edits["end"].setText("15")
    def edit(dialog):
        diameter = dialog.pipe_table.item(0,6)
        common = dialog.fields["construction.encasement.side_thickness"]
        top = dialog.fields["construction.encasement.top_thickness"]
        bottom = dialog.fields["construction.encasement.bottom_thickness"]
        work = dialog.fields["construction.working_space_left"]
        assert float(common.text()) == .35
        top.setText(".48")
        diameter.setText("500")
        assert float(common.text()) == float(bottom.text()) == .35
        assert float(work.text()) == .5
        assert float(top.text()) == .48
        diameter.setText("1200")
        assert common.text() == bottom.text() == ""
        assert float(work.text()) == .72
        diameter.setText("1000")
        assert float(common.text()) == float(bottom.text()) == .35
        diameter.setText("500")
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, dialog._inline_message.text()

    edit_detailed_parameters(widget, edit)
    changes = widget._draft()["overrides"]
    assert changes["construction.encasement.top_thickness"] == .48
    assert "construction.encasement.side_thickness" not in changes
    assert "construction.encasement.bottom_thickness" not in changes
    assert widget.save(), widget.error.text()
    special = widget._inputs["networks"][0]["assets"][1]
    encasement = special["construction"]["encasement"]
    assert encasement["side_thickness"] == encasement["bottom_thickness"] == .35
    assert encasement["top_thickness"] == .48
