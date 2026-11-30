# -*- coding: utf-8 -*-
"""已有建筑物纯数据适配：真实外包、接地范围、来源与缺失检查。"""
from copy import deepcopy
import math
import numpy as np
import pytest
from shapely.geometry import Polygon

from 土石方计算.adapters.independent_assets import prepare_asset_config, calculate_asset
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.construction_templates import build_construction_section
from 土石方计算.services.contracts import ConstructionInputError


def terrain(z=100):
    points = np.array([[-1, -20, z], [11, -20, z], [11, 20, z], [-1, 20, z]], dtype=float)
    return TINModel(points, np.array([[0, 1, 2], [0, 2, 3]]))


def asset(section_type="rectangular_channel", *, elevation=97):
    return {"asset_id": "a1", "name": "已给定建筑物", "enabled": True, "section_type": section_type,
            "section": {"inner_width": 2.0, "inner_height": 1.5, "inner_side_slope": 1,
                        "inner_radius": 0.7, "inner_diameter": 1.4, "wall_thickness": 0.2,
                        "base_thickness": 0.2, "roof_thickness": 0.2, "wall_height": 0.8,
                        "arch_angle_degrees": 180, "pipe_count": 1, "pipe_spacing": 0},
            "construction": {"working_space_left": 0.5, "working_space_right": 0.5,
                             "bedding_thickness": 0.15, "bedding_extension": 0.2,
                             "excavation_slope_left": 0.5, "excavation_slope_right": 0.5,
                             "target_mode": "union_terrain" if section_type.endswith("channel") else "restore_terrain",
                             "bank_top_width_left": 0.5, "bank_top_width_right": 0.5,
                             "bank_slope_left": 1, "bank_slope_right": 1},
            "alignment": {"plan_points": [{"station": 0, "x": 0, "y": 0}, {"station": 10, "x": 10, "y": 0}],
                          "profile_points": [{"station": 0, "elevation": elevation}, {"station": 10, "elevation": elevation}],
                          "elevation_reference": "pipe_axis" if "circular" in section_type else "inner_invert"},
            "original_fields": {"start_water_level": 800}, "geometry_sections": []}


@pytest.mark.parametrize("section_type", ["trapezoidal_channel", "rectangular_channel", "u_channel",
                                           "circular_channel", "circular_siphon", "circular_culvert",
                                           "rectangular_culvert", "arch_culvert"])
def test_supported_structures_have_valid_explicit_occupancy_and_actual_daylight(section_type):
    data = asset(section_type)
    before = deepcopy(data)
    alignment, config = prepare_asset_config(terrain(), data)
    prepared = config.geometry_section_provider(5)
    assert alignment.total_length == 10
    assert prepared["permanent"].is_valid and prepared["permanent"].area > 0
    assert prepared["excavation"].is_valid
    assert prepared["domain"].covers(prepared["permanent"])
    assert prepared["domain"].covers(prepared["excavation"])
    assert prepared["independent_domain_basis"] == "exact_fixed_TIN_daylight_and_explicit_occupancy"
    assert data == before


def test_pipe_outer_diameter_and_restoration_are_verified_by_analytic_area():
    data = asset("circular_culvert", elevation=98)
    data["construction"].update(excavation_slope_left=0, excavation_slope_right=0)
    result = calculate_asset(terrain(), data, {"arc_segments": 512}, initial_interval=5, include_terrain_stations=False)
    outer_radius = 0.7+0.2
    floor = 98-outer_radius-0.15
    width = 2*outer_radius+2*(0.2+0.5)
    assert result.excavation_volume == pytest.approx(width*(100-floor)*10, abs=1e-9)
    # 回填扣整管外包（含内腔），再扣宽2.2、厚0.15的垫层。
    assert result.backfill_volume == pytest.approx((width*(100-floor)-math.pi*outer_radius**2-2.2*0.15)*10, abs=0.001)
    assert result.embankment_volume == pytest.approx(0)


def test_inner_invert_is_shifted_by_inner_radius_not_outer_radius():
    data = asset("circular_culvert", elevation=97)
    data["alignment"]["elevation_reference"] = "inner_invert"
    _, config = prepare_asset_config(terrain(), data)
    prepared = config.geometry_section_provider(5)
    assert prepared["origin"][2] == pytest.approx(97.7)
    assert prepared["permanent"].bounds[1] == pytest.approx(96.8)
    assert data["alignment"]["profile_points"][0]["elevation"] == 97


def test_remote_high_point_does_not_expand_actual_excavation_footprint():
    tin = terrain()
    # 同一已有TIN中的远处独立山顶；工程横断面不穿过该峰。
    tin.points = np.vstack([tin.points, [[50, 50, 1000], [60, 50, 1000], [50, 60, 1000]]])
    tin.triangles = np.vstack([tin.triangles, [[4, 5, 6]]])
    data = asset("rectangular_culvert", elevation=97)
    _, config = prepare_asset_config(tin, data)
    prepared = config.geometry_section_provider(0)
    assert prepared["domain"].bounds[2]-prepared["domain"].bounds[0] < 40


@pytest.mark.parametrize("path", [("section", "wall_thickness"), ("construction", "working_space_left"),
                                   ("construction", "bedding_thickness"), ("construction", "target_mode")])
def test_missing_construction_fields_are_not_defaulted(path):
    data = asset()
    del data[path[0]][path[1]]
    with pytest.raises(ConstructionInputError):
        prepare_asset_config(terrain(), data)


def test_water_level_cannot_replace_missing_profile():
    data = asset()
    data["alignment"]["profile_points"] = []
    with pytest.raises(ConstructionInputError, match="水位不能"):
        prepare_asset_config(terrain(), data)


def test_half_fill_open_channel_requires_explicit_bank_or_finished_profile():
    data = asset(elevation=99)
    data["construction"]["target_mode"] = "restore_terrain"
    with pytest.raises(ConstructionInputError, match="半挖半填"):
        prepare_asset_config(terrain(), data)
    data["construction"]["target_mode"] = "union_terrain"
    result = calculate_asset(terrain(), data, initial_interval=5, include_terrain_stations=False)
    assert result.embankment_volume > 0


def test_prepared_sections_interpolate_and_reject_topology_changes():
    data = asset("rectangular_culvert")
    settings = {"base_z": 90, "clip_top_z": 101, "arc_segments": 64}
    data["geometry_sections"] = [build_construction_section(data, station=s, origin=[s, 0, 97+s/10],
                                                              tangent=[1, 0, 0], settings=settings) for s in (0, 10)]
    data["section"] = {}  # 已明确准备的施工状态本身就是有效输入。
    _, config = prepare_asset_config(terrain(), data)
    prepared = config.geometry_section_provider(5)
    assert Polygon(prepared["permanent"][0]).bounds[1] == pytest.approx(97.3)
    assert prepared["origin"] == pytest.approx([5, 0, 97.5])
    data["geometry_sections"][1]["permanent"][0].insert(1, [-1.2, 96.8])
    with pytest.raises(ConstructionInputError):
        prepare_asset_config(terrain(), data)


def test_unresolved_curve_and_station_length_mismatch_are_rejected():
    data = asset()
    data["alignment"]["curves_require_resolution"] = True
    with pytest.raises(ConstructionInputError, match="曲线"):
        prepare_asset_config(terrain(), data)
    data["alignment"].pop("curves_require_resolution")
    data["alignment"]["plan_points"][-1]["station"] = 12
    with pytest.raises(ConstructionInputError, match="平面长度"):
        prepare_asset_config(terrain(), data)


def test_explicit_channel_embankment_can_fill_without_any_excavation():
    data = asset(elevation=103)
    result = calculate_asset(terrain(), data, initial_interval=5, include_terrain_stations=False)
    assert result.excavation_volume == pytest.approx(0)
    assert result.backfill_volume == pytest.approx(0)
    assert result.embankment_volume > 0


def test_staged_slopes_use_actual_ground_intersections():
    data = asset("rectangular_culvert", elevation=94)
    for side in ("left", "right"):
        data["construction"]["excavation_stages_"+side] = [
            {"height": 2, "slope": 0.5, "berm_width": 0.8},
            {"height": 3, "slope": 1, "berm_width": 0},
        ]
    _, config = prepare_asset_config(terrain(), data)
    section = config.geometry_section_provider(5)
    assert section["excavation"].bounds[3] == pytest.approx(100)
    assert section["excavation"].area > 0


def test_missing_working_face_terrain_is_not_extrapolated():
    data = asset("rectangular_culvert")
    narrow = terrain()
    narrow.points[:, 1] *= 0.01
    with pytest.raises(ConstructionInputError, match="缺测"):
        prepare_asset_config(narrow, data)


def test_finished_target_profile_requires_and_uses_absolute_elevations():
    data = asset("rectangular_culvert")
    data["construction"]["target_mode"] = "finished_profile"
    with pytest.raises(ConstructionInputError, match="target_profile"):
        prepare_asset_config(terrain(), data)
    data["construction"]["target_profile"] = [[-8, 100], [8, 100]]
    _, config = prepare_asset_config(terrain(), data)
    assert config.geometry_section_provider(5)["target"].bounds[3] == pytest.approx(100)


def test_circular_channel_half_fill_also_requires_explicit_target():
    data = asset("circular_channel", elevation=100)
    data["construction"]["target_mode"] = "restore_terrain"
    with pytest.raises(ConstructionInputError, match="半挖半填"):
        prepare_asset_config(terrain(), data)


def test_settings_propagate_actual_accuracy_and_refinement_choices():
    _, config = prepare_asset_config(terrain(), asset(),
                                      {"relative_tolerance": 0.0001, "initial_interval": 3, "max_refinements": 12})
    assert config.relative_tolerance == 0.0001
    assert config.initial_interval == 3
    assert config.max_refinements == 12
