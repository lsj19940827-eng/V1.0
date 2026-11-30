"""The dimensions shown for a pipe cradle agree with the selected drawing and geometry."""
from copy import deepcopy
import math

import pytest
from PySide6.QtWidgets import QDialog

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from 土石方计算.services.section_geometry import add_foundation_materials, section_structure
from test_section_workbench_envelope_parameters import envelope_pipe
from test_section_workbench_shape_parameters import dialog_ui


@pytest.mark.parametrize("mode", ["support_chord_plus_sides", "inner_diameter_offset"])
def test_each_pipe_width_uses_its_actual_bore_or_chord_and_both_margins(dialog_ui, mode):
    _, warnings = dialog_ui
    source = envelope_pipe()
    source["section"] = {"pipes": [
        {"outer_diameter": .9, "inner_diameter": .8, "wall_thickness": .05, "material": "steel"},
        {"outer_diameter": .7, "inner_diameter": .6, "wall_thickness": .05, "material": "steel"},
    ], "pipe_spacing": 1.}
    source["construction"]["bedding_thickness"] = 0.
    source["construction"]["pipe_seat"] = dict(enabled=True, bottom_width_mode=mode,
        support_angle=120., extension=.1, base_thickness=.15, bottom_width=99.)
    dialog = AssetParameterDialog(source, context_title="当前图纸")
    try:
        assert "construction.pipe_seat.height" not in dialog.fields
        assert "construction.pipe_seat.bottom_width" not in dialog.fields
        dialog.fields["construction.pipe_seat.extension"].setText(".2")
        dialog.fields["construction.pipe_seat.support_angle"].setText("90")
        widths = [d * math.sin(math.pi/4) + .4 for d in (.9,.7)] if mode=="support_chord_plus_sides" else [1.2,1.]
        for i, width in enumerate(widths, 1):
            assert f"{i}号管 {width:.6f}" in dialog.pipe_seat_width_hint.text()
        dialog.accept()
        assert dialog.result()==QDialog.Accepted, warnings
        saved = dialog.asset
        seat = saved["construction"]["pipe_seat"]
        assert seat["extension"]==.2 and "bottom_width" not in seat
        geometry = section_structure(saved, elevation=100.)
        materials = add_foundation_materials(geometry, saved["construction"])["materials"]["concrete"]
        parts = sorted(materials.geoms, key=lambda part:part.bounds[0])
        assert [p.bounds[2]-p.bounds[0] for p in parts] == pytest.approx(widths)
    finally:
        dialog.close()


@pytest.mark.parametrize("offsets", [None, (-1.4,1.2)])
def test_trench_bottom_live_width_tracks_whole_row_and_gap_or_explicit_offsets(dialog_ui, offsets):
    source=envelope_pipe()
    pipes=[{"outer_diameter":d,"earthwork_envelope_only":True} for d in (.9,.7)]
    if offsets:
        for pipe, offset in zip(pipes, offsets):
            pipe["offset"]=offset
    source["section"].update(pipes=pipes, pipe_spacing=.45)
    source["construction"]["bedding_thickness"]=0.
    source["construction"]["pipe_seat"]={"enabled":True,"bottom_width_mode":"trench_bottom","material_role":"bedding",
        "base_thickness":.15,"support_angle":120.,"side_boundary_mode":"vertical"}
    dialog=AssetParameterDialog(source)
    try:
        width=(1.2+.35)-(-1.4-.45)+1.6 if offsets else .9+.7+.45+1.6
        assert f"{width:.6f}" in dialog.pipe_seat_width_hint.text()
        dialog.fields["section.pipe_spacing"].setText(".65")
        assert f"{width+(0. if offsets else .2):.6f}" in dialog.pipe_seat_width_hint.text()
        dialog.accept()
        assert dialog.result()==QDialog.Accepted,dialog_ui[1]
        result=add_foundation_materials(section_structure(dialog.asset,elevation=100.),dialog.asset["construction"])
        left,_,right,_=result["materials"]["bedding"].bounds
        assert right-left==pytest.approx(width+(0. if offsets else .2))
    finally:
        dialog.close()


def test_explicit_width_and_height_take_priority_over_fallback_dimensions(dialog_ui):
    source=envelope_pipe()
    source["construction"]["pipe_seat"]={"enabled":True,"bottom_width":1.5,"extension":.1,"height":.3}
    editor=AssetParameterDialog(source)
    prefix="construction.pipe_seat."
    try:
        assert editor.fields[prefix+"extension"].isHidden()
        assert editor.fields[prefix+"support_angle"].isHidden()
        editor.fields[prefix+"bottom_width"].clear()
        editor.fields[prefix+"height"].clear()
        assert not editor.fields[prefix+"extension"].isHidden()
        assert not editor.fields[prefix+"support_angle"].isHidden()
        assert "1.100000" in editor.pipe_seat_width_hint.text()
        editor.accept()
        assert editor.result()==QDialog.Accepted,dialog_ui[1]
        assert editor.asset["construction"]["pipe_seat"]["extension"]==.1
        assert "bottom_width" not in editor.asset["construction"]["pipe_seat"]
    finally:
        editor.close()


@pytest.mark.parametrize("count",[1,2])
def test_matching_new_dn_uses_updated_pipe_envelope_for_derived_drawing_width(count):
    from test_section_scheme_bindings import inputs, parts, apply, scheme
    from 土石方计算.services.pipe_dimensions import mark_imported_pipe_diameter
    source=inputs(1.)
    asset=parts(source)[0]
    asset["section"]={"inner_diameter":1.,"pipe_spacing":0.}
    mark_imported_pipe_diameter(asset)
    width_path="construction.pipe_seat.bottom_width"
    tables=[{"match_field":"section.inner_diameter","rows":[{"match_value":1.2,"fields":{},
        "derived_fields":{width_path:{"formula":"support_chord_plus_sides","support_angle":120.,"side_width":.3}}}]}]
    selected=scheme(dimension_schedules=tables)
    row=deepcopy(asset["section"])
    row.update(nominal_diameter_m=1.2,dn_envelope_diameter_m=1.2,outer_diameter=1.2)
    updated=apply(source,0.,300.,selected,{"section.nominal_diameter_m":1.2,"section.pipes":[deepcopy(row) for _ in range(count)]})
    expected=1.2*math.sin(math.pi/3)+.6
    assert all(pipe["outer_diameter"]==1.2 for pipe in parts(updated)[0]["section"]["pipes"])
    assert updated["section_scheme_bindings"][0]["resolved_fields"][width_path]==pytest.approx(expected)
