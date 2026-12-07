from copy import deepcopy
from math import pi

import pytest

from tests.test_aqueduct_frame_generation import alignment, asset
from tests.test_aqueduct_foundation_pit_quantities import flat_ground
from 土石方计算.services.dedicated_structure_geometry import aqueduct_foundation_pits
from 土石方计算.services.network_section_calculator import section_result_publishable
from 土石方计算.services.workbench_calculator import calculate_workbench


def stepped_pier():
    sides = ("left", "right", "front", "back")
    base = dict(length=3.4, width=4.9, height=.6, bottom_elevation=2.1, top_elevation=2.7)
    upper = dict(length=2., width=3.7, height=.6, bottom_elevation=2.7, top_elevation=3.3)
    columns = [dict(kind="column", local_start=-.3, local_end=.3, left=y-.2, right=y+.2,
                    bottom_elevation=3.3, top_elevation=6.6) for y in (-1.05, 1.05)]
    beam = dict(kind="beam", local_start=-.14, local_end=.14, left=-.85, right=.85,
                bottom_elevation=4.25, top_elevation=4.9, profile_axis="y",
                profile_points=[[-.85, 4.25], [-.70,4.4],[.70,4.4],[.85,4.25],
                                [.85,4.9],[.70,4.75],[-.70,4.75],[-.85,4.9]])
    return {
        "pier_id": "pier-02", "label": "2#", "station": 110., "ground_elevation": 6.,
        "frame_top_elevation": 6.8, "foundation_tiers": [base, upper], "occupancies": [*columns, beam],
        "foundation_top_elevation": 3.3, "geology": {"overburden_thickness_m": 2.},
        "pit_defaults": {"working_space": dict.fromkeys(sides, .5), "rock_slope": dict.fromkeys(sides, .5),
                         "overburden_slope": dict.fromkeys(sides, 1.5), "backfill_top_clearance_below_frame_top_m": 1.},
        "preset": {"foundation": {"foundation_kind": "stepped_spread","bedding_thickness": .1,
                                  "bedding_grade": "C20", "concrete_grade": "C25F50", "excavate_pit": True}},
    }


def make_pits(*piers):
    aqueduct = asset()
    aqueduct["section"]["aqueduct_frame_layout"] = {"schema_version": 2, "generated_snapshot": {"piers": list(piers)}}
    return aqueduct_foundation_pits(aqueduct, alignment(), route_id="r1", tin=flat_ground())


def frustum(length, width, height, slope):
    # Horizontal area (L+2mz)(W+2mz) integrated over the layer thickness.
    return length*width*height+(length+width)*slope*height**2+4*slope**2*height**3/3


@pytest.mark.parametrize("step", [1., 20.])
def test_two_slopes_two_steps_fill_ceiling_and_buried_frame_match_hand_volume(step):
    [pit] = make_pits(stepped_pier())
    assert pit["parent_component_id"] == "substructure-pier-02"
    assert [g["slope"] for g in pit["construction"]["excavation_stages_left"]] == [.5, 1.5]
    # Replay the actual generated pit as a standalone object with the normal
    # workbench fixed-grid path, isolating it from the parent trough quantity.
    del pit["generated_aqueduct_foundation"]
    _, result = calculate_workbench(flat_ground(), {"networks": [], "pits": [pit]},
                                    accuracy={"profile_step": step}, include_independent_pits=True)
    [row] = result["rows"]
    rock = frustum(4.4, 5.9, 2., .5)
    cover = frustum(6.4, 7.9, 2., 1.5)
    assert row["bedrock_volume"] == pytest.approx(rock, abs=1e-5)
    assert row["overburden_volume"] == pytest.approx(cover, abs=1e-5)
    assert row["excavation_volume"] == pytest.approx(rock+cover, abs=1e-5)
    assert row["concrete_volume"] == pytest.approx(14.436, abs=1e-5)
    assert row["bedding_volume"] == pytest.approx(1.666, abs=1e-5)
    buried_columns = 2*.4*.6*(5.8-3.3)
    fill = rock+frustum(6.4, 7.9, 1.8, 1.5) - 14.436 - 1.666 - buried_columns - .1792
    assert row["backfill_volume"] == pytest.approx(fill, abs=1e-5)
    assert section_result_publishable(result)
    assert all(s["integration_rule"]=="actual_midpoint_Simpson" for s in result["segments"])
    original = deepcopy(result)
    original["segments"][0].pop("mid_section_id")
    assert not section_result_publishable(original)


def test_endpoint_extent_and_asymmetric_working_spaces():
    pier = stepped_pier()
    pier.update(station=100., label="1#", pier_id="end")
    pier["preset"]["foundation"].update(foundation_kind="end_abutment", allow_boundary_overhang=True)
    pier["pit_defaults"]["working_space"].update(front=1.1, left=1.)
    [pit] = make_pits(pier)
    assert pit["boundary_overhang"] and pit["parent_station_start"] == pytest.approx(98.3)
    assert pit["section"]["bottom_extents"] == pytest.approx(dict(front=2.8, back=2.2, left=3.45, right=2.95))


def test_each_independent_footing_has_its_own_center_column_and_component_identity():
    pier = stepped_pier()
    pier["preset"]["foundation"]["shared_across_columns"] = False
    pier["foundation_tiers"] = [dict(t, width=w, offset_y=y) for y in (-1.05, 1.05)
                                for t,w in zip(pier["foundation_tiers"], (1.6, 1.0))]
    pits = make_pits(pier)
    assert len({p["parent_component_id"] for p in pits}) == 2
    assert {p["substructure_pier_id"] for p in pits} == {"pier-02"}
    assert [p["placement"]["center_xy"] for p in pits] == [[10., 1.05], [10., -1.05]]
    for pit in pits:
        [column] = [o for o in pit["associated_pier_occupancy"] if o["kind"]=="column"]
        assert (column["left"], column["right"]) == pytest.approx((-.2, .2))


def test_buried_tie_pit_deducts_round_shafts_and_haunches_without_second_concrete_item():
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    from 土石方计算.services.aqueduct_substructure_presets import default_layout
    config = default_layout()
    config["piers"] = [{"station": 110., "preset_id": "YDS_SP_PILE", "elevation_mode": "ground_offset",
                        "overrides": {"ground_offset_m": -.4}}]
    for key, value in (("working_space", 1.), ("overburden_slope", 0.), ("rock_slope", 0.)):
        config["pit_defaults"][key] = dict.fromkeys(("left", "right", "front", "back"), value)
    tin, line = flat_ground(), alignment()
    generated = generate_aqueduct_frames(asset(), tin, layout=config, alignment=line)
    _, result = calculate_workbench(tin, {"networks": [{"network_id": "R", "alignment": line, "assets": [generated]}]})
    [row] = [r for r in result["rows"] if r.get("substructure_pier_id")]
    cut = 2.8*3.5*1.4
    assert row["concrete_volume"] == 0.
    assert row["excavation_volume"] == pytest.approx(cut, abs=1e-5)
    assert row["backfill_volume"] == pytest.approx(cut - pi*.5 - .97635239 - 2*.45*.70*.4, abs=1e-4)
    assert section_result_publishable(result)


def test_actual_opening_stops_at_connected_daylight_and_reports_real_survey_edges():
    import numpy as np
    from shapely.geometry import shape
    from 土石方计算.models.terrain import TINModel
    from 土石方计算.services.pit_sections import pit_route
    [pit] = make_pits(stepped_pier())
    # The toe is on a local flat shelf. A separate steep hill can exceed the
    # infinite extrapolation of the excavation slope on the far side.
    xs = [-15., 5., 25., 35., 45., 65.]
    xy = [(x,y) for x in xs for y in (-15.,15.)]
    points = np.array([[x,y,46. if x==45. else 6.] for x,y in xy])
    faces = np.array([[a,b,c] for i in range(len(xs)-1) for a,b,c in
                      [(2*i,2*i+2,2*i+1),(2*i+1,2*i+2,2*i+3)]])
    _, cfg, lo = pit_route(pit, TINModel(points, faces))
    assert lo == pytest.approx(-6.2)
    assert shape(cfg["surveyed_opening"]).bounds == pytest.approx((-6.2,-6.95,6.2,6.95))
    # Removing genuine ground coverage through the opening must remain visible.
    with pytest.raises(ValueError, match="测区"):
        pit_route(pit, TINModel(points, faces[2:]))


@pytest.mark.parametrize("template,offset,sloped", [("YDS_END_BASE", 0., False), ("YDS_SP_PILE", 1.4, True)])
def test_airborne_base_and_one_buried_tie_corner_keep_material_once(template, offset, sloped):
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    from 土石方计算.services.aqueduct_substructure_presets import default_layout
    config = default_layout()
    config["piers"] = [{"station": 110., "preset_id": template, "elevation_mode": "ground_offset" if sloped else "weathering",
                        "overrides": {"ground_offset_m": offset}}]
    for side in ("left", "right", "front", "back"):
        config["pit_defaults"]["overburden_slope"][side] = 0.
        config["pit_defaults"]["rock_slope"][side] = 0.
    tin, line = flat_ground(), alignment()
    if sloped:
        tin.points[:,2] += tin.points[:,1]
    generated = generate_aqueduct_frames(asset(), tin, layout=config, alignment=line)
    _, payload = calculate_workbench(tin, {"networks": [{"network_id": "R", "alignment": line, "assets": [generated]}]})
    [pier] = payload["aqueduct_substructure_piers"]
    pits = [r for r in payload["rows"] if r.get("substructure_pier_id")]
    if sloped:
        assert pier["foundation_bottom_elevation"] > pier["ground_elevation"]
        [pit] = pits
        assert pit["excavation_volume"] > 0 and pit["concrete_volume"] == 0.
        [tie] = [i for i in payload["quantity_items"] if i["component_id"] == "substructure_tie_net"]
        assert tie["quantity"] == pytest.approx(.976352, abs=1e-6)
    else:
        assert not pits
        [foot] = [i for i in payload["quantity_items"] if i["component_id"] == "substructure_footing"]
        assert foot["quantity"] == pytest.approx(6.)


def test_four_shaft_cap_bedding_excludes_four_physical_pile_heads():
    from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
    from 土石方计算.services.aqueduct_substructure_presets import default_layout
    config = default_layout()
    config["piers"] = [{"station": 110., "preset_id": "YDS_DP_PILE",
                        "overrides": {"foundation": {"bedding_thickness": .1}}}]
    tin, line = flat_ground(), alignment()
    member = generate_aqueduct_frames(asset(), tin, layout=config, alignment=line)
    _, payload = calculate_workbench(tin, {"networks": [{"network_id": "R", "alignment": line, "assets": [member]}]})
    [pit] = [row for row in payload["rows"] if row.get("substructure_pier_id")]
    [bedding] = [i for i in payload["quantity_items"] if i["asset_id"]==pit["asset_id"] and i["component_id"]=="bedding"]
    net = (4.50*3.90-4*pi*.50**2)*.1
    assert pit["bedding_volume"] == pytest.approx(net, abs=1e-4)
    assert bedding["quantity"] == pit["bedding_volume"] and bedding["grade"] == "C20"
