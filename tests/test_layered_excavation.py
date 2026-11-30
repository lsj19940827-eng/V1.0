"""Independent hand calculations for vertical-thickness, two-material slopes."""
from copy import deepcopy
import math

import pytest
from shapely.geometry import MultiPolygon, Polygon, box

from 土石方计算.core.construction_geometry import compute_construction_state
from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.layered_excavation import (
    LAYERED_SECTION_TYPES, interface_points, layer_config,
    split_excavation_layers, trace_layered_to_ground, validate_layer_asset,
)
from 土石方计算.services.section_geometry import (
    add_foundation_materials, construction_on_ground, section_structure,
)


def construction(**changes):
    result = {"excavation_layer_mode": "surface_thickness", "overburden_thickness": 2.,
              "overburden_slope_left": 1.5, "overburden_slope_right": 1.,
              "bedrock_slope_left": .25, "bedrock_slope_right": .5,
              "target_mode": "restore_terrain"}
    result.update(changes)
    return result


def simple_structure():
    outer = box(-1., 0., 1., 1.)
    return {"outer": outer, "occupancy": outer, "measured": Polygon()}


def state_for(asset, structure, ground):
    prepared = construction_on_ground(asset, structure, ground, bottom=-10., top=30.)
    roles = prepared["roles"]
    state = compute_construction_state(prepared["soil"], roles["excavation"], prepared["target"],
                                       roles["permanent"], roles["measured"])
    return prepared, state


def test_flat_ground_asymmetric_two_material_excavation_matches_hand_calculation():
    c = construction()
    ground = [(-20., 6.), (20., 6.)]
    asset = {"section_type": "rectangular_culvert", "construction": c}
    prepared, state = state_for(asset, simple_structure(), ground)
    # 0..4 m rock: width 2 + (.25+.5)z, area 14.
    # 4..6 m cover: starting width 5, side slopes 1.5+1, area 15.
    assert prepared["floor_path"] == [(-1., 0.), (1., 0.)]
    assert prepared["daylight"] == pytest.approx([-5., 5.])
    assert state.excavation.area == pytest.approx(29.)
    assert state.backfill.area == pytest.approx(27.)
    assert state.embankment.area == 0
    parts = split_excavation_layers(state.excavation, ground, c)
    assert parts["bedrock"].area == pytest.approx(14.)
    assert parts["overburden"].area == pytest.approx(15.)
    assert parts["bedrock"].intersection(parts["overburden"]).area == 0
    assert parts["bedrock"].union(parts["overburden"]).symmetric_difference(state.excavation).area < 1e-9


def test_sloping_interface_uses_actual_horizontal_position_at_the_change():
    # Ground z=8+.5u, interface z=6+.5u.  Rock ray u=.5z
    # reaches the interface at (4,8), not at centre-derived z=6.
    ground = [(-20., -2.), (20., 18.)]
    trace = trace_layered_to_ground((0., 0.), ground, construction(), "right")
    assert trace == pytest.approx([(0., 0.), (4., 8.), (8., 12.)])


def test_interface_is_vertical_thickness_and_keeps_all_ground_vertices():
    ground = [(-4., 8.), (0., 6.), (3., 9.)]
    assert interface_points(ground, construction()) == [(-4., 6.), (0., 4.), (3., 7.)]


def test_each_side_classifies_its_own_start_and_can_be_entirely_cover():
    ground = [(-20., -2.), (20., 18.)]
    c = construction()
    # Left toe is in cover; its 1.5:1 slope rises 1/(1+.75)=4/7 m.
    left = trace_layered_to_ground((-2., 6.), ground, c, "left")
    assert left == pytest.approx([(-2., 6.), (-20./7, 46./7)])
    right = trace_layered_to_ground((2., 4.), ground, c, "right")
    assert right == pytest.approx([(2., 4.), (4., 8.), (8., 12.)])


@pytest.mark.parametrize("thickness", [6., 20.])
def test_start_on_interface_or_in_cover_uses_cover_slope(thickness):
    trace = trace_layered_to_ground((0., 0.), [(-20., 6.), (20., 6.)],
                                    construction(overburden_thickness=thickness), "right")
    assert trace == [(0., 0.), (6., 6.)]


def test_zero_thickness_is_all_rock_and_ignores_cover_ratio():
    c = construction(overburden_thickness=0., overburden_slope_right=10.)
    ground = [(-20., 6.), (20., 6.)]
    assert trace_layered_to_ground((0., 0.), ground, c, "right") == [(0., 0.), (3., 6.)]
    parts = split_excavation_layers(box(-1., 0., 1., 6.), ground, c)
    assert parts["overburden"].is_empty
    assert parts["bedrock"].area == 12


def test_vertical_two_material_slope_remains_a_valid_trace_and_partition():
    c = construction(bedrock_slope_right=0., overburden_slope_right=0.)
    assert trace_layered_to_ground((0., 0.), [(-1., 6.), (1., 6.)], c, "right") == [
        (0., 0.), (0., 4.), (0., 6.)]


def test_cover_ray_reentering_rock_is_rejected_before_quantities_exist():
    ground = [(-10., 4.), (2., 4.), (4., 8.), (20., 8.)]
    with pytest.raises(ConstructionInputError, match="再次穿入基岩"):
        trace_layered_to_ground((0., 0.), ground, construction(), "right")


def test_cover_ray_that_cannot_leave_interface_is_rejected():
    ground = [(-10., 2.), (0., 2.), (4., 8.), (20., 8.)]
    with pytest.raises(ConstructionInputError, match="无法向覆盖层延伸"):
        trace_layered_to_ground((0., -1.), ground, construction(), "right")


def test_cover_tangent_touch_without_reentry_is_allowed():
    ground = [(-10., 4.), (2., 4.), (4., 7.), (20., 7.)]
    trace = trace_layered_to_ground((0., 0.), ground, construction(), "right")
    assert trace == [(0., 0.), (1., 2.), (6., 7.)]


def test_partition_uses_sloping_interface_and_preserves_holes_and_multiple_parts():
    c = construction(overburden_thickness=1.)
    ground = [(-4., 3.), (4., 7.)]  # Interface z=4+.5u.
    # Both unit-width, three-metre-high strips are below the interface.
    first = box(-2., 0., -1., 3.)
    second = box(1., 0., 2., 3.)
    shape = MultiPolygon([first, second])
    parts = split_excavation_layers(shape, ground, c)
    assert parts["overburden"].area == 0
    assert parts["bedrock"].area == pytest.approx(6.)
    # Hand integral on a width-two, height-six domain under z=5+.5u:
    # the one-metre vertical surface strip has area 2, less a .5x.2 hole.
    soil = Polygon([(-1., 0.), (1., 0.), (1., 5.5), (-1., 4.5)])
    excavation = soil.difference(box(-.25, 4.4, .25, 4.6))
    parts = split_excavation_layers(excavation, ground, c)
    assert parts["overburden"].area == pytest.approx(1.9)
    assert parts["bedrock"].area == pytest.approx(excavation.area - 1.9)
    assert parts["bedrock"].union(parts["overburden"]).equals(excavation)


@pytest.mark.parametrize("field,value", [
    ("overburden_thickness", -1.), ("overburden_thickness", math.nan),
    ("overburden_slope_left", math.inf), ("bedrock_slope_right", -.5),
    ("bedrock_slope_left", True), ("overburden_slope_right", None),
])
def test_all_enabled_parameters_must_be_explicit_nonnegative_finite_numbers(field, value):
    with pytest.raises(ConstructionInputError):
        layer_config(construction(**{field: value}))


@pytest.mark.parametrize("side", ["left", "right", "front", "back"])
def test_enabled_mode_rejects_existing_stage_parameters(side):
    with pytest.raises(ConstructionInputError, match="不能同时设置分级边坡"):
        layer_config(construction(**{"excavation_stages_" + side: []}))


@pytest.mark.parametrize("mode", [None, "none", ""])
def test_disabled_or_historical_mode_does_not_validate_unused_layer_parameters(mode):
    assert layer_config({"excavation_layer_mode": mode, "overburden_thickness": -1}) is None
    assert validate_layer_asset({"section_type": "rectangular_pit", "construction": {}}) is None


@pytest.mark.parametrize("stype", ["rectangular_pit", "arch_tunnel", "aqueduct_u", "unknown"])
def test_unsupported_assets_are_explicitly_rejected(stype):
    with pytest.raises(ConstructionInputError, match="仅适用于普通线性明挖结构"):
        validate_layer_asset({"section_type": stype, "construction": construction()})


@pytest.mark.parametrize("stype", sorted(LAYERED_SECTION_TYPES))
def test_ordinary_linear_open_cut_types_are_admitted(stype):
    assert validate_layer_asset({"section_type": stype, "construction": construction()}) is not None


@pytest.mark.parametrize("mode", ["exposed", "elevated", "open", "above_ground"])
def test_unburied_installations_are_explicitly_rejected(mode):
    with pytest.raises(ConstructionInputError, match="不适用于明设或架空"):
        validate_layer_asset({"section_type": "circular_siphon", "construction": construction(installation_mode=mode)})


def test_dedicated_structure_cannot_silently_bypass_layered_slopes():
    structure = {"dedicated_construction": True}
    asset = {"section_type": "rectangular_culvert", "construction": construction()}
    with pytest.raises(ConstructionInputError, match="专用结构施工断面暂不支持"):
        construction_on_ground(asset, structure, [(-20., 6.), (20., 6.)], bottom=-10., top=20.)


@pytest.mark.parametrize("ground,start", [
    ([(-1., 6.), (1., 6.)], (0., 0.)),
    ([(1., 6.), (2., 6.)], (0., 0.)),
])
def test_no_terrain_endpoint_extrapolation(ground, start):
    with pytest.raises(ValueError, match="有效地形范围"):
        trace_layered_to_ground(start, ground, construction(), "right")


def test_partition_rejects_extrapolation_and_above_ground_regions():
    c = construction()
    with pytest.raises(ValueError, match="有效地形范围"):
        split_excavation_layers(box(-2., 0., 2., 5.), [(-1., 6.), (1., 6.)], c)
    with pytest.raises(ConstructionInputError, match="原地面以下的实际开挖区域"):
        split_excavation_layers(box(-1., 0., 1., 7.), [(-2., 6.), (2., 6.)], c)
    with pytest.raises(ConstructionInputError, match="尚未启用"):
        split_excavation_layers(box(-1., 0., 1., 5.), [(-2., 6.), (2., 6.)], {})


def test_empty_actual_excavation_keeps_both_layer_items_empty():
    parts = split_excavation_layers(Polygon(), [(-1., 6.), (1., 6.)], construction())
    assert set(parts) == {"overburden", "bedrock"}
    assert all(shape.is_empty for shape in parts.values())


def test_toe_already_on_ground_has_no_fictitious_extra_slope():
    assert trace_layered_to_ground((0., 6.), [(-2., 6.), (2., 6.)], construction(), "right") == [(0., 6.)]
    with pytest.raises(ConstructionInputError, match="坡脚高于地面"):
        trace_layered_to_ground((0., 7.), [(-2., 6.), (2., 6.)], construction(), "right")


def test_equal_material_ratios_keep_existing_channel_crown_and_finished_geometry():
    asset = {"section_type": "u_channel", "workbench_geometry": True,
             "section": {"inner_width": 1., "inner_height": 2., "inner_radius": .6,
                         "wall_thickness": .1, "base_thickness": .1},
             "construction": {"bedding_thickness": 0., "bedding_extension": 0.,
                              "working_space_left": .7, "working_space_right": .9,
                              "bank_top_width_left": .4, "bank_top_width_right": .8,
                              "excavation_slope_left": .5, "excavation_slope_right": 1.,
                              "bank_slope_left": 1., "bank_slope_right": 1., "target_mode": "union_terrain"}}
    structure = add_foundation_materials(section_structure(asset, arc_segments=64), asset["construction"])
    ground = [(-30., 6.), (30., 6.)]
    previous, old_state = state_for(asset, structure, ground)
    layered = deepcopy(asset)
    layered["construction"].update(construction(overburden_slope_left=.5, bedrock_slope_left=.5,
                                                bedrock_slope_right=1., target_mode="union_terrain"))
    current, new_state = state_for(layered, structure, ground)
    assert current["floor_path"] == previous["floor_path"]
    assert current["floor_path"][0][1] == structure["outer"].bounds[3]
    assert current["daylight"] == pytest.approx(previous["daylight"])
    for name in ("excavation", "backfill", "embankment"):
        assert getattr(new_state, name).symmetric_difference(getattr(old_state, name)).area < 1e-9
