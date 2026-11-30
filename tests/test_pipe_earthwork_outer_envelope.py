"""Outside-diameter earthwork stays independent of unavailable pipe walls."""
from copy import deepcopy

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.construction_defaults import apply_assumed_construction
from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.network_section_calculator import calculate_network_sections
from 土石方计算.services.section_geometry import (
    add_foundation_materials, construction_on_ground, pipe_specs, section_structure,
)


def pipe(*, wall=None, extension=.1, reference="pipe_outer"):
    section = {"outer_diameter": .9, "pipe_count": 1}
    if wall is None:
        section["earthwork_envelope_only"] = True
    else:
        section.update(wall_thickness=wall, inner_diameter=.9-2*wall,
                       material="球墨铸铁管")
    return {"asset_id": "pipe", "kind": "pipe", "name": "single pipe",
            "section_type": "circular_culvert", "section": section,
            "workbench_geometry": True, "station_start": 0., "station_end": 10.,
            "alignment": {"elevation_reference": "pipe_axis"},
            "profile_points": [{"station": 0., "elevation": 7.5},
                               {"station": 10., "elevation": 7.5}],
            "construction": {"working_space_left": .8, "working_space_right": .8,
                "working_space_reference": reference, "excavation_base_mode": "flat",
                "excavation_slope_left": 1., "excavation_slope_right": 1.,
                "bedding_thickness": .2, "bedding_extension": extension,
                "target_mode": "restore_terrain", "installation_mode": "buried",
                "burial_mode": "actual_axis"}}


def quantity(asset):
    tin = TINModel(np.array([[-100., -100., 10.], [100., -100., 10.],
                             [100., 100., 10.], [-100., 100., 10.]]),
                   np.array([[0, 1, 2], [0, 2, 3]]))
    alignment = build_ip_alignment([{"x": 0., "y": 0.}, {"x": 10., "y": 0.}])
    return calculate_network_sections(tin, {"alignment": alignment, "assets": [asset]},
        profile_step=10., sampling_mode="fixed", max_refinements=0,
        terrain_event_policy="regular", material_joint_policy="section_union",
        overlap_policy="independent_sections")


def prepared(asset):
    structure = add_foundation_materials(section_structure(asset, elevation=7.5), asset["construction"])
    return structure, construction_on_ground(asset, structure, [(-20., 10.), (20., 10.)],
                                             bottom=0., top=12.)


def test_same_outer_diameter_gives_identical_earthwork_for_unknown_and_real_walls():
    results = [quantity(pipe(wall=wall)) for wall in (None, .03, .08)]
    for key in ("excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume"):
        assert results[0].quantities[key] == pytest.approx(results[1].quantities[key], abs=1e-10)
        assert results[0].quantities[key] == pytest.approx(results[2].quantities[key], abs=1e-10)
    # A 2.5 m bottom, 3.15 m deep, with 1:1 sides, over a 10 m straight.
    assert results[0].quantities["excavation_volume"] == pytest.approx((2.5*3.15+3.15**2)*10)
    structure, _ = prepared(pipe())
    assert structure["outer"].area > 0
    assert structure["net_void"].equals(structure["outer"])
    assert all(structure["materials"][role].area == 0 for role in ("concrete", "pipe_wall", "lining"))
    assert results[0].quantities["concrete_volume"] == 0


@pytest.mark.parametrize("extension", [0., .1])
def test_workspace_is_eight_decimetres_from_pipe_wall_despite_bedding_extension(extension):
    structure, state = prepared(pipe(extension=extension))
    left, right = state["floor_path"][0], state["floor_path"][-1]
    assert left == pytest.approx((-.45-.8, 7.5-.45-.2))
    assert right == pytest.approx((.45+.8, 7.5-.45-.2))
    assert right[0]-left[0] == pytest.approx(.9+1.6)
    assert structure["measured"].bounds[0] == pytest.approx(-.45-extension)


def test_default_workspace_keeps_existing_occupancy_reference():
    asset = pipe(reference="occupancy")
    asset["construction"].pop("working_space_reference")
    _, state = prepared(asset)
    assert state["floor_path"][-1][0]-state["floor_path"][0][0] == pytest.approx(.9+.2+1.6)


def test_assumption_defaults_do_not_invent_bore_wall_or_material_for_envelope_mode():
    asset = pipe()
    inputs = {"networks": [{"assets": [asset]}]}
    apply_assumed_construction(inputs)
    apply_assumed_construction(inputs)
    for key in ("inner_diameter", "wall_thickness", "lining_thickness", "material"):
        assert key not in asset["section"]
    assert len([note for note in asset["quantity_scope_notes"] if "管壁厚度" in note]) == 1
    spec = pipe_specs(asset["section"], require_material=True)[0]
    assert spec["outer_diameter"] == spec["inner_diameter"] == .9
    assert spec["inner_diameter_is_placeholder"] is True
    assert spec["wall_thickness"] == spec["lining_thickness"] == spec["concrete_normal_area"] == 0
    assert not any(a["field"] == "section.wall_thickness" for a in inputs["construction_assumptions"])


def test_envelope_mode_supports_multiple_outside_envelopes_and_requires_outer_diameter():
    pipes = pipe_specs({"earthwork_envelope_only": True, "outer_diameter": .9,
                        "pipe_count": 2, "pipe_spacing": .5})
    assert [p["offset"] for p in pipes] == pytest.approx([-.7, .7])
    assert all(p["concrete_normal_area"] == 0 for p in pipes)
    with pytest.raises(ConstructionInputError, match="outer_diameter"):
        pipe_specs({"earthwork_envelope_only": True, "inner_diameter": .9})


def test_envelope_mode_requires_pipe_axis_reference():
    asset = pipe()
    asset["alignment"]["elevation_reference"] = "inner_invert"
    with pytest.raises(ConstructionInputError, match="真实管轴"):
        section_structure(asset, elevation=7.5)


def test_unflagged_pipe_retains_strict_wall_and_dimension_validation():
    with pytest.raises(ConstructionInputError, match="wall_thickness"):
        pipe_specs({"outer_diameter": .9})
    asset = pipe(wall=.03)
    asset["section"]["inner_diameter"] = .7
    with pytest.raises(ConstructionInputError, match="不一致"):
        pipe_specs(asset["section"])
