# -*- coding: utf-8 -*-
"""验证施工断面实际边界、来源保护和管轴合同，不替代 Rhino 实体验收。"""

from copy import deepcopy
import json
import math

import pytest
from shapely.geometry import Polygon

from 土石方计算.services.contracts import ConstructionInputError, SECTION_TYPES, validate_snapshot
from 土石方计算.services.construction_templates import (
    apply_test_profile, build_construction_section, prepare_assets,
)
from 土石方计算.adapters.source_adapters import adapt_profile_nodes, adapt_siphon_config


SETTINGS={"base_z":80.0,"clip_top_z":110.0,"section_max_spacing":5.0,"arc_segments":64}


def source_asset(section_type="rectangular_channel"):
    return {"asset_id":"a1","name":"测试断面","kind":"open_channel" if section_type.endswith("channel") else (
        "siphon" if section_type=="circular_siphon" else "culvert"),"section_type":section_type,
        "enabled":True,"section":{},"construction":{},"alignment":{
            "plan_points":[{"x":0.0,"y":0.0,"station":0.0},{"x":20.0,"y":0.0,"station":20.0}],
            "profile_points":[],"plan_geometry":"source_ip_polyline"},
        "original_fields":{"sentinel":"原资料"},"test_overrides":{}}


def test_test_profile_requires_explicit_ground_and_does_not_change_source():
    source=source_asset()
    saved=deepcopy(source)
    with pytest.raises(ConstructionInputError,match="地形采样"):
        apply_test_profile([source])
    tested=apply_test_profile([source],ground_elevations={"a1":[100.0,100.0]})[0]
    assert source==saved
    assert tested["original_fields"]==saved["original_fields"]
    assert tested["is_test"] is True
    assert tested["test_overrides"]["ground_source"]=="sampled_terrain"
    assert tested["alignment"]["profile_points"][0]["elevation"]==pytest.approx(99.2)
    assert tested["construction"]["target_mode"]=="union_terrain"


@pytest.mark.parametrize("section_type",sorted(SECTION_TYPES))
def test_templates_have_valid_outer_occupancy_and_common_domain(section_type):
    tested=apply_test_profile([source_asset(section_type)],ground_elevations={"a1":[100,100]})
    prepared=prepare_assets(tested,SETTINGS)[0]
    assert len(prepared["geometry_sections"])==5
    for section in prepared["geometry_sections"]:
        domain=Polygon(section["domain"][0])
        for field in ("excavation","permanent","measured","target"):
            for ring in section[field]:
                polygon=Polygon(ring)
                assert polygon.is_valid and polygon.area>0
                assert domain.covers(polygon)
        assert section["lateral"]==[0.0,-1.0,0.0]
        assert section["origin"][2]>section["trench_floor_z"]
        assert section["coordinate_mode"]=="offset_absolute_elevation"
    if "circular" in section_type:
        assert prepared["permanent_mode"]=="native_pipe"
        assert prepared["outer_diameter"]==pytest.approx(1.8)
        assert len(prepared["pipe_axes"][0])==5
    else:
        assert prepared["permanent_mode"]=="loft_sections"


def test_rectangular_channel_material_offset_and_measured_bedding_are_exact():
    asset=apply_test_profile([source_asset()],ground_elevations={"a1":[100,100]})[0]
    section=build_construction_section(asset,station=0,origin=[0,0,99.2],tangent=[1,0,0],settings=SETTINGS)
    outer=Polygon(section["permanent"][0])
    assert outer.bounds==pytest.approx((-1.2,99.0,1.2,100.7))
    assert outer.area==pytest.approx(2.4*1.7)
    measured=Polygon(section["measured"][0])
    assert measured.area==pytest.approx(2.8*0.15)
    assert outer.intersection(measured).area==pytest.approx(0)
    assert section["trench_floor_z"]==pytest.approx(98.85)


def test_deep_open_channel_never_refills_the_air_above_wall_crest():
    asset=apply_test_profile([source_asset()],ground_elevations={"a1":[100,100]},
                             profile={"open_invert_depth":3})[0]
    section=prepare_assets([asset],SETTINGS)[0]["geometry_sections"][0]
    from shapely.geometry import box
    air=Polygon(section["open_air"][0])
    cut=Polygon(section["excavation"][0])
    ground_above_wall=box(-100,98.5,100,100)
    assert air.intersection(ground_above_wall).area==pytest.approx(cut.intersection(ground_above_wall).area)
    assert Polygon(section["permanent"][0]).intersection(air).area==pytest.approx(0)


def test_two_pipe_axes_use_clear_spacing_and_true_native_circle():
    asset=apply_test_profile([source_asset("circular_siphon")],ground_elevations={"a1":[100,100]},
        profile={"section":{"pipe_count":2,"pipe_spacing":0.6}})
    prepared=prepare_assets(asset,SETTINGS)[0]
    first,second=prepared["pipe_axes"]
    assert abs(first[0][1]-second[0][1])==pytest.approx(1.8+0.6)
    assert first[0][2]==pytest.approx(98.1)
    assert prepared["permanent_section_semantics"]=="reference_only_native_normal_pipe_used"


def test_vertical_break_is_preserved_and_sloping_pipe_trench_covers_normal_tube():
    asset=apply_test_profile([source_asset("circular_siphon")],ground_elevations={"a1":[100,100]})[0]
    asset["alignment"]["profile_points"]=[{"station":0,"elevation":98},{"station":7,"elevation":95},
                                           {"station":20,"elevation":98}]
    prepared=prepare_assets([asset],SETTINGS)[0]
    section=next(s for s in prepared["geometry_sections"] if s["station"]==7)
    assert section["origin"][2]==95
    assert section["trench_floor_z"]==pytest.approx(95-0.9*math.hypot(1,3/7)-0.15)


def test_missing_wall_or_conflicting_height_never_silently_defaults():
    tested=apply_test_profile([source_asset()],ground_elevations={"a1":[100,100]})[0]
    del tested["section"]["wall_thickness"]
    with pytest.raises(ConstructionInputError,match="wall_thickness"):
        prepare_assets([tested],SETTINGS)
    tested=apply_test_profile([source_asset("u_channel")],ground_elevations={"a1":[100,100]})[0]
    tested["section"]["inner_height"]=0.5
    with pytest.raises(ConstructionInputError,match="U形"):
        prepare_assets([tested],SETTINGS)


def test_real_ip_curves_are_blocked_until_resolved():
    asset=apply_test_profile([source_asset()],ground_elevations={"a1":[100,100]})[0]
    asset["alignment"]["plan_geometry"]="source_ip_polyline"
    asset["alignment"]["plan_points"][0]["turn_radius"]=10
    with pytest.raises(ConstructionInputError,match="曲线"):
        prepare_assets([asset],SETTINGS)


def test_circular_inner_invert_converts_with_inner_radius_to_pipe_axis():
    asset=apply_test_profile([source_asset("circular_culvert")],ground_elevations={"a1":[100,100]})[0]
    asset["alignment"]["elevation_reference"]="inner_invert"
    asset["alignment"]["profile_points"]=[{"station":0,"elevation":97.0},{"station":20,"elevation":97.0}]
    prepared=prepare_assets([asset],SETTINGS)[0]
    assert prepared["pipe_axes"][0][0][2]==pytest.approx(97.7)
    assert prepared["geometry_elevation_transform"]["shift_m"]==pytest.approx(0.7)
    assert asset["alignment"]["profile_points"][0]["elevation"]==97.0


def test_unknown_elevation_reference_is_rejected_instead_of_guessed():
    asset=apply_test_profile([source_asset()],ground_elevations={"a1":[100,100]})[0]
    del asset["alignment"]["elevation_reference"]
    with pytest.raises(ConstructionInputError,match="高程含义"):
        prepare_assets([asset],SETTINGS)


def test_snapshot_contract_accepts_external_input_hash_and_rejects_open_ring():
    assets=prepare_assets(apply_test_profile([source_asset()],ground_elevations={"a1":[100,100]}),SETTINGS)
    snapshot={"schema":"1.0","project_id":"p","snapshot_id":"s","input_hash":"preparation-input-hash",
              "revisions":{},"coordinate_reference":{"units":"m"},"terrain":{},"assets":assets,"settings":SETTINGS}
    assert validate_snapshot(snapshot)["valid"]
    snapshot["assets"][0]["geometry_sections"][0]["excavation"][0].pop()
    assert not validate_snapshot(snapshot)["valid"]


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
