"""施工断面的占位、材料和几何校验，以及导入轴线的来源保持。"""

import json
import math

import pytest
from shapely.geometry import Polygon, box

from 土石方计算.adapters.source_adapters import adapt_profile_nodes, adapt_siphon_config
from 土石方计算.services.construction_templates import build_construction_section
from 土石方计算.services.contracts import ConstructionInputError


SETTINGS = {"base_z": 80.0, "clip_top_z": 110.0, "arc_segments": 64}


def section_asset(section_type, section, *, target_mode="restore_terrain"):
    return {
        "section_type": section_type,
        "section": section,
        "construction": {
            "bedding_thickness": 0.15,
            "bedding_extension": 0.2,
            "working_space_left": 0.5,
            "working_space_right": 0.5,
            "excavation_slope_left": 1.0,
            "excavation_slope_right": 1.0,
            "bank_top_width_left": 0.3,
            "bank_top_width_right": 0.3,
            "bank_slope_left": 1.0,
            "bank_slope_right": 1.0,
            "target_mode": target_mode,
        },
    }


def channel_asset():
    return section_asset(
        "rectangular_channel",
        {"inner_width": 2.0, "inner_height": 1.5, "wall_thickness": 0.2, "base_thickness": 0.2},
        target_mode="union_terrain",
    )


def build(asset, *, elevation=99.2, vertical_slope=0.0):
    return build_construction_section(
        asset,
        station=0,
        origin=[0, 0, elevation],
        tangent=[1, 0, 0],
        settings=SETTINGS,
        vertical_slope=vertical_slope,
    )


def test_rectangular_channel_material_offset_and_measured_bedding_are_exact():
    section = build(channel_asset())
    outer = Polygon(section["permanent"][0])
    measured = Polygon(section["measured"][0])
    assert outer.bounds == pytest.approx((-1.2, 99.0, 1.2, 100.7))
    assert outer.area == pytest.approx(2.4 * 1.7)
    assert measured.area == pytest.approx(2.8 * 0.15)
    assert outer.intersection(measured).area == pytest.approx(0)
    assert section["trench_floor_z"] == pytest.approx(98.85)
    domain = Polygon(section["domain"][0])
    for field in ("excavation", "permanent", "measured", "target"):
        for ring in section[field]:
            polygon = Polygon(ring)
            assert polygon.is_valid and polygon.area > 0
            assert domain.covers(polygon)
    assert section["lateral"] == [0.0, -1.0, 0.0]
    assert section["coordinate_mode"] == "offset_absolute_elevation"


def test_deep_open_channel_keeps_the_space_above_wall_crest_open():
    section = build(channel_asset(), elevation=97.0)
    air = Polygon(section["open_air"][0])
    cut = Polygon(section["excavation"][0])
    ground_above_wall = box(-100, 98.5, 100, 100)
    assert air.intersection(ground_above_wall).area == pytest.approx(cut.intersection(ground_above_wall).area)
    assert Polygon(section["permanent"][0]).intersection(air).area == pytest.approx(0)


def test_sloping_two_pipe_trench_respects_clear_spacing_and_normal_tube():
    asset = section_asset(
        "circular_siphon",
        {"inner_diameter": 1.4, "wall_thickness": 0.2, "pipe_count": 2, "pipe_spacing": 0.6},
    )
    section = build(asset, elevation=95, vertical_slope=3 / 7)
    left, right = (Polygon(ring) for ring in section["permanent"])
    assert right.bounds[0] - left.bounds[2] == pytest.approx(0.6)
    assert section["trench_floor_z"] == pytest.approx(95 - 0.9 * math.hypot(1, 3 / 7) - 0.15)


def test_channel_requires_explicit_wall_and_valid_u_height():
    rectangular = channel_asset()
    del rectangular["section"]["wall_thickness"]
    with pytest.raises(ConstructionInputError, match="wall_thickness"):
        build(rectangular)

    u_channel = section_asset(
        "u_channel", {"inner_radius": 0.75, "inner_height": 0.5, "wall_thickness": 0.2}
    )
    with pytest.raises(ConstructionInputError, match="U形"):
        build(u_channel)


def test_profile_adapter_keeps_zero_uncomputed_elevation_missing_and_circle_scope():
    nodes=[{"structure_type":"明渠-圆形","x":0,"y":0,"station_MC":0,"bottom_elevation":0,
            "section_params":{"D":1.4}}, {"structure_type":"明渠-圆形","x":10,"y":0,"station_MC":10,
            "bottom_elevation":0,"section_params":{"D":1.4}}]
    generic=adapt_profile_nodes(nodes)
    assert generic["assets"][0]["section_type"]=="circular_culvert"
    assert generic["assets"][0]["kind"]=="culvert"
    scoped=adapt_profile_nodes(nodes,source={"circular_means_culvert":True})
    assert scoped["assets"][0]["section_type"]=="circular_culvert"
    assert scoped["assets"][0]["alignment"]["profile_points"]==[]
    assert len(scoped["assets"][0]["original_fields"]["records"])==2


def test_siphon_adapter_preserves_axis_elevation_and_station_instead_of_water_level():
    config={"diameter":1.4,"num_pipes":2,"plan_feature_points":[
        {"x":0,"y":0,"chainage":1000,"turn_radius":0},
        {"x":20,"y":0,"chainage":1020,"turn_radius":0}],
        "longitudinal_nodes":[{"chainage":1000,"elevation":98}, {"chainage":1020,"elevation":97}]}
    result=adapt_siphon_config(config)
    asset=result["assets"][0]
    assert asset["alignment"]["elevation_reference"]=="pipe_axis"
    assert asset["alignment"]["plan_points"][0]["station"]==1000
    assert asset["alignment"]["profile_points"][1]["elevation"]==97
    assert asset["section"]["pipe_count"]==2
    assert not asset["alignment"]["curves_require_resolution"]
    json.dumps(result,allow_nan=False)


def test_siphon_mismatched_curve_station_is_not_accepted_as_a_straight_axis():
    config={"diameter":1.4,"num_pipes":1,"plan_feature_points":[
        {"x":0,"y":0,"chainage":1000},{"x":20,"y":0,"chainage":1030}],
        "longitudinal_nodes":[{"chainage":1000,"elevation":98},{"chainage":1030,"elevation":98}]}
    result=adapt_siphon_config(config)
    assert result["assets"][0]["alignment"]["curves_require_resolution"]
