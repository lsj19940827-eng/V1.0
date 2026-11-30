"""Drawing dimensions remain consistent across segment editing and excavation."""
from copy import deepcopy

import pytest
import numpy as np
from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
from test_default_section_schemes import apply, assets, source
from test_section_workbench_trenchless_scope import FIXED, terrain
from test_special_pipe_materials import group, selected
from test_special_pipe_materials_ui import app
from 土石方计算.services.pipe_special_segments import segment_records
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.section_scheme_catalog import encasement_uniform_dimension
from 土石方计算.services.section_geometry import (
    add_foundation_materials, construction_on_ground, section_structure, translate_structure,
)
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section
from 土石方计算.services.special_pipe_materials import draft_special_material_fields, list_special_material_groups


def test_only_verified_historical_drawings_share_the_b1_editor():
    for key in ("tzk_pipe_d", "tzk_pipe_e", "tzk_siphon_d"):
        historical = selected(key)
        historical.pop("encasement_uniform_dimension")
        assert encasement_uniform_dimension(historical) == "b1"
        assert encasement_uniform_dimension({**historical, "source_sha256": "0"*64}) is None
        assert encasement_uniform_dimension({**historical, "scheme_id": "custom"}) is None


@pytest.mark.parametrize("mode", ["station", "length"])
def test_drawing_b1_sets_all_four_faces_through_segment_editor(mode, app):
    value = source()
    initial = deepcopy(assets(value))
    widget = PipeSpecialSegmentsWidget()
    info = group(value)
    widget.set_context(value, info["route_id"], info["asset_id"])
    widget.open_add()
    widget.modes[mode].click()
    if mode == "station":
        widget.edits["start"].setText("5")
        widget.edits["end"].setText("15")
    else:
        widget.edits["length"].setText("10")

    dialog = widget._inline_editor
    thickness = dialog.fields["construction.encasement.side_thickness"]
    assert float(thickness.text()) == .35
    thickness.setText(".41")
    if mode == "station":
        dialog.fields["construction.working_space_left"].setText(".73")
        dialog.fields["construction.working_space_right"].setText(".73")
    assert widget.save(), widget.error.text()
    record, = [record for resulting_group in list_special_material_groups(widget._inputs)
               for record in segment_records(resulting_group)]
    expected = {f"construction.encasement.{face}_thickness": .41 for face in ("top", "side", "bottom")}
    if mode == "station":
        expected.update({"construction.working_space_left": .73, "construction.working_space_right": .73})
    assert record["overrides"] == expected
    if mode == "length":
        assert assets(widget._inputs) == initial
    else:
        segment = assets(widget._inputs)[1]
        construction = segment["construction"]
        structure = add_foundation_materials(section_structure(segment, elevation=8.), construction)
        body = structure["component_regions"]["pipe_encasement"]["geometry"]
        outer = structure["outer"].bounds
        assert body.bounds == pytest.approx((outer[0]-.41, outer[1]-.41, outer[2]+.41, outer[3]+.41))
        cross = construction_on_ground(segment, structure, [(-15,10.), (15,10.)], bottom=0., top=15.)
        assert cross["floor_path"][0][0] == pytest.approx(body.bounds[0]-construction["working_space_left"])
    widget.close()


def test_c_drawing_replaces_inherited_layer_and_preserves_a_requested_bed_under_concrete():
    value = source()
    assert assets(value)[0]["construction"]["bedding_thickness"] == .1
    scheme = selected("tzk_pipe_c")
    dimensions = {"construction.foundation_replacement_width": 3., "construction.foundation_replacement.side_slope": .5}
    adopted = apply(value, 5., 15., scheme, overrides=dimensions)
    section = query_workbench_section(terrain(), adopted, "pipe", 10.)
    assert section["roles"]["bedding"]["area"] == 0.
    customized = apply(value, 5., 15., scheme, overrides={**dimensions, "construction.bedding_thickness": .12})
    asset = assets(customized)[1]
    geometry = add_foundation_materials(section_structure(asset, elevation=8.), asset["construction"])
    seat = geometry["component_regions"]["pipe_seat"]["geometry"]
    bed = geometry["materials"]["bedding"]
    assert bed.bounds[3] == pytest.approx(seat.bounds[1])
    assert bed.bounds[3]-bed.bounds[1] == pytest.approx(.12)
    assert bed.intersection(seat).area == pytest.approx(0.)
    assert query_workbench_section(terrain(), customized, "pipe", 10.)["roles"]["bedding"]["area"] > 0.

    general = assets(value)[0]
    general["construction"]["bedding_thickness"] = .18
    general.setdefault("parameter_sources", {})["construction.bedding_thickness"] = "用户设置"
    length_asset, _ = draft_special_material_fields(general, scheme, dimensions)
    material = add_foundation_materials(section_structure(length_asset, elevation=8.), length_asset["construction"])
    assert material["materials"]["bedding"].bounds[3] == pytest.approx(material["component_regions"]["pipe_seat"]["geometry"].bounds[1])
    assert length_asset["construction"]["bedding_thickness"] == .18


def test_replacement_excavation_uses_both_rims_and_asymmetric_workspaces():
    asset = assets(source())[0]
    construction = asset["construction"]
    construction.update(working_space_left=.4, working_space_right=.9, bedding_thickness=0.,
        working_space_reference="occupancy", excavation_slope_left=.7, excavation_slope_right=.95,
        pipe_seat={"enabled": True, "support_angle": 120., "base_thickness": .2,
                   "bottom_width_mode": "support_chord_plus_sides", "extension": .2,
                   "separate_material": True},
        foundation_replacement={"thickness": .6, "width_reference": "excavation_bottom",
                                "side_slope": .5, "material": "rockfill", "excavation_follows_outline": True})
    local = add_foundation_materials(section_structure(asset, elevation=0.), construction)
    actual = translate_structure(local, 8.)
    section = construction_on_ground(asset, actual, [(-15.,10.), (15.,10.)], bottom=0., top=15.)
    seat = actual["component_regions"]["pipe_seat"]["geometry"]
    left, base, right, _ = seat.bounds
    wanted = [(left-.4,base), (left-.4+.3,base-.6), (right+.9-.3,base-.6), (right+.9,base)]
    for point, expected in zip(section["floor_path"], wanted, strict=True):
        assert point == pytest.approx(expected)


def test_work_area_tin_only_needs_to_span_the_actual_replacement_top_width():
    adopted = apply(source(), 5., 15., selected("tzk_pipe_c"), overrides={
        "construction.foundation_replacement_width": 4., "construction.foundation_replacement.side_slope": .5,
        "construction.excavation_slope_left": 0., "construction.excavation_slope_right": 0.})
    tin = TINModel(np.array([[-10.,-2.01,10.], [60.,-2.01,10.], [60.,2.01,10.], [-10.,2.01,10.]]),
                   np.array([[0,1,2], [0,2,3]]))
    actual = query_workbench_section(tin, adopted, "pipe", 10.)
    assert actual["roles"]["excavation"]["area"] == pytest.approx(13.82)
    narrow = calculate_workbench(tin, adopted, accuracy=FIXED)[1]
    full = calculate_workbench(terrain(), adopted, accuracy=FIXED)[1]
    assert narrow["excavation_volume"] == pytest.approx(full["excavation_volume"])


@pytest.mark.parametrize("with_gabion", [False, True])
def test_saved_siphon_workspace_starts_at_the_c10_bedding_edge(with_gabion):
    candidate = assets(source())[0]
    candidate.update(kind="siphon", section_type="circular_siphon")
    candidate["construction"].update(
        pipe_seat={"enabled": True, "material_role": "concrete", "grade": "C15", "support_angle": 120.,
                   "bottom_width_mode": "inner_diameter_offset", "base_thickness": .3, "extension": .3},
        bedding_reference="pipe_seat_bottom", bedding_thickness=.1, bedding_extension=.2,
        working_space_reference="pipe_foundation", working_space_left=.75, working_space_right=.75)
    candidate["section"]["material_specs"] = {"bedding": {"material": "concrete", "grade": "C10"}}
    if with_gabion:
        # A saved near-surface gabion is wider than the bottom trench.
        candidate["section"]["gabion_profile"] = [[-3.,1.2], [3.,1.2], [3.,1.5], [-3.,1.5]]
    c = candidate["construction"]
    shape = add_foundation_materials(section_structure(candidate, elevation=8.), c)
    section = construction_on_ground(candidate, shape, [(-15.,10.), (15.,10.)], bottom=0., top=15.)
    left, bottom, right, _ = shape["materials"]["bedding"].bounds
    assert section["floor_path"] == pytest.approx([(left-.75, bottom), (right+.75, bottom)])
