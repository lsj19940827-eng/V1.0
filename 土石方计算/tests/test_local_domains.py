"""局部辅助域按真实查询范围收敛，保持设计和TEST来源身份。"""
from copy import deepcopy
import json
import math
from pathlib import Path

import pytest

from 土石方计算.adapters.source_adapters import adapt_profile_nodes
from 土石方计算.services.construction_templates import apply_test_profile, prepare_assets
from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.local_domains import derive_local_domains


SETTINGS = {"base_z": -1000.0, "clip_top_z": 10000.0,
            "section_max_spacing": 10.0, "arc_segments": 64,
            "linear_tolerance": 0.001}
TERRAIN = {"mesh_sha256": "frozen-actual-terrain-bytes",
           "min_z": -10000.0, "max_z": 1000000.0}


def _pipe_asset(identity="pipe-1"):
    source = {"asset_id": identity, "name": identity, "kind": "culvert",
              "section_type": "circular_culvert", "enabled": True,
              "section": {"inner_diameter": 1.4}, "construction": {},
              "alignment": {"plan_points": [{"x": 0.0, "y": 0.0, "station": 0.0},
                                             {"x": 20.0, "y": 0.0, "station": 20.0}],
                            "profile_points": [], "plan_geometry": "source_ip_polyline"},
              "original_fields": {"source": "不可覆盖的原资料", "water_level": 408.344},
              "test_overrides": {}}
    return apply_test_profile([source], ground_elevations={identity: [100.0, 100.0]})[0]


class RectangleTerrainTruth:
    """独立真值stub：矩形内平面高程精确查询，不按调用轮次伪造回复。"""

    def __init__(self, patches):
        # patch = (xmin, ymin, xmax, ymax, z)，允许不连续分片作为包络真值。
        self.patches = patches
        self.calls = []

    def __call__(self, boxes):
        self.calls.append(deepcopy(boxes))
        result = []
        for xmin, ymin, xmax, ymax in boxes:
            values = [z for pxmin, pymin, pxmax, pymax, z in self.patches
                      if min(xmax, pxmax) >= max(xmin, pxmin)
                      and min(ymax, pymax) >= max(ymin, pymin)]
            result.append({"min_z": min(values), "max_z": max(values)} if values else None)
        return result


def test_domain_expands_monotonically_until_newly_reached_terrain_is_enclosed():
    asset = _pipe_asset()
    saved = deepcopy(asset)
    settings = deepcopy(SETTINGS)
    # 初始槽边约3.075m；第一次上界扩展后才接触3.3m外的较高地形。
    truth = RectangleTerrainTruth([(-100, -100, 100, 100, 100),
                                   (-100, 3.3, 100, 100, 103)])
    result = derive_local_domains([asset], settings, TERRAIN, truth)
    assert len(truth.calls) == 3
    assert truth.calls[0][0][3] < 3.3 < truth.calls[1][0][3]
    assert truth.calls[2][0][3] > truth.calls[1][0][3]
    for previous, current in zip(truth.calls, truth.calls[1:]):
        assert len(previous) == len(current) == 2
        for old, new in zip(previous, current):
            assert new[0] <= old[0] and new[1] <= old[1]
            assert new[2] >= old[2] and new[3] >= old[3]
    for limit in result[0]["calculation_domain_sections"]:
        assert limit["clip_top_z"] == pytest.approx(104.0)
    assert result[0]["calculation_domain_basis"]["iterations"] == 3
    assert result[0]["calculation_domain_basis"]["mesh_sha256"] == TERRAIN["mesh_sha256"]
    assert result[0]["calculation_domain_basis"]["not_design_elevation"] is True
    assert asset == saved
    assert settings == SETTINGS
    prepared_before = prepare_assets([asset], SETTINGS)[0]
    prepared_after = prepare_assets(result, SETTINGS)[0]
    for old, new in zip(prepared_before["geometry_sections"], prepared_after["geometry_sections"]):
        assert new["origin"] == old["origin"]
        assert new["permanent"] == old["permanent"]
        assert new["trench_floor_z"] == old["trench_floor_z"]


def test_nearby_high_terrain_affects_only_sections_of_its_intersecting_interval():
    asset = _pipe_asset()
    asset["alignment"]["plan_points"][-1].update(x=30.0, station=30.0)
    asset["alignment"]["profile_points"][-1]["station"] = 30.0
    truth = RectangleTerrainTruth([(-100, -100, 100, 100, 100),
                                   (0.0, 1.0, 1.0, 2.0, 110)])
    result = derive_local_domains([asset], SETTINGS, TERRAIN, truth)
    limits = result[0]["calculation_domain_sections"]
    assert [limit["station"] for limit in limits] == [0, 10, 20, 30]
    assert [limit["clip_top_z"] for limit in limits] == pytest.approx([111, 111, 101, 101])
    basis = result[0]["calculation_domain_basis"]
    assert [{key: bound[key] for key in ("min_z", "max_z")} for bound in basis["bounds"]] == [
        {"min_z": 100, "max_z": 110}, {"min_z": 100, "max_z": 100}, {"min_z": 100, "max_z": 100}]
    for limit_pair, bound in zip(zip(limits, limits[1:]), basis["bounds"]):
        lower = bound["min_z"] - max(item["base_z"] for item in limit_pair)
        upper = min(item["clip_top_z"] for item in limit_pair) - bound["max_z"]
        assert bound["lower_clearance_m"] == pytest.approx(lower)
        assert bound["upper_clearance_m"] == pytest.approx(upper)
        assert min(lower, upper) >= basis["required_vertical_clearance_m"]
    assert basis["expansion_padding_m"] == 1.0


def test_peak_outside_queried_xy_domains_does_not_inflate_slope_or_vertical_clip():
    asset = _pipe_asset()
    local_truth = RectangleTerrainTruth([(-100, -100, 100, 100, 100)])
    remote_truth = RectangleTerrainTruth([(-100, -100, 100, 100, 100),
                                          (-10, 1000, 30, 1010, 9000)])
    baseline = derive_local_domains([asset], SETTINGS, TERRAIN, local_truth)
    with_remote_peak = derive_local_domains([asset], SETTINGS, TERRAIN, remote_truth)
    assert with_remote_peak == baseline
    assert remote_truth.calls == local_truth.calls
    assert len(remote_truth.calls) == 2
    assert all(box[3] < 1000 for boxes in remote_truth.calls for box in boxes)
    assert all(limit["clip_top_z"] == 101 for limit in with_remote_peak[0]["calculation_domain_sections"])
    # 同时证明全图高程统计不被误用为当前沟槽包络。
    assert max(limit["clip_top_z"] for limit in with_remote_peak[0]["calculation_domain_sections"]) < TERRAIN["max_z"]


def test_xy_query_has_no_intersection_with_terrain_fails_without_creating_domains():
    asset = _pipe_asset()
    saved = deepcopy(asset)
    truth = RectangleTerrainTruth([(1000, 1000, 1100, 1100, 100)])
    with pytest.raises(ConstructionInputError, match="pipe-1 第1施工区间缺少真实地形覆盖"):
        derive_local_domains([asset], SETTINGS, TERRAIN, truth)
    assert len(truth.calls) == 1
    assert asset == saved
    assert "calculation_domain_sections" not in asset


def test_terrain_steeper_than_excavation_has_no_finite_envelope_and_fails_at_limit():
    asset = _pipe_asset()
    saved = deepcopy(asset)
    calls = []

    def rising_terrain_truth(boxes):
        # 固定真值z=100+3|y|；槽坡1:0.5的每次外扩都遇到更高地面。
        calls.append(deepcopy(boxes))
        return [{"min_z": 100.0, "max_z": 100.0 + 3.0 * max(abs(box[1]), abs(box[3]))}
                for box in boxes]

    with pytest.raises(ConstructionInputError, match="32轮仍未稳定.*未生成工程量"):
        derive_local_domains([asset], SETTINGS, TERRAIN, rising_terrain_truth)
    assert len(calls) == 32
    assert calls[-1][0][3] > calls[0][0][3] * 100
    assert asset == saved


@pytest.mark.parametrize("reply, message", [
    ([], "回复数量不完整"),
    ([{"min_z": 110, "max_z": 100}] * 2, "高程上下界颠倒"),
    ([{"min_z": 100, "max_z": math.nan}] * 2, "有限数值"),
])
def test_invalid_native_bounds_reply_is_rejected(reply, message):
    with pytest.raises(ConstructionInputError, match=message):
        derive_local_domains([_pipe_asset()], SETTINGS, TERRAIN, lambda boxes: deepcopy(reply))


@pytest.mark.parametrize("break_kind", ["count", "station"])
def test_frozen_local_domains_cannot_be_reused_with_different_section_stations(break_kind):
    result = derive_local_domains([_pipe_asset()], SETTINGS, TERRAIN,
                                  RectangleTerrainTruth([(-100, -100, 100, 100, 100)]))
    if break_kind == "count":
        result[0]["calculation_domain_sections"].pop()
    else:
        result[0]["calculation_domain_sections"][1]["station"] += 0.1
    with pytest.raises(ConstructionInputError, match="局部施工辅助范围与冻结断面桩号不一致"):
        prepare_assets(result, SETTINGS)


def _fourteen_luojisi_source_groups():
    # 使用已有冻结211行审计资料，不依赖用户桌面Excel，也不修改原表。
    path = Path(__file__).parent / "fixtures/rhino8_source_audit/luojisi_source_audit.json"
    source = json.loads(path.read_text(encoding="utf-8"))
    nodes = []
    for row in source["rows"]:
        raw = dict(zip(source["headers"], row["values"]))
        section = {key: raw[header] for key, header in (("D", "直径D(m)"), ("B", "底宽B(m)"),
                                                       ("R", "半径R(m)"), ("m", "边坡系数m"))
                   if raw.get(header) not in (None, "")}
        nodes.append({"structure_type": raw["结构形式"], "name": raw["建筑物名称"],
                      "x": raw["X"], "y": raw["Y"], "section_params": section,
                      "turn_radius": raw["转弯半径(m)"],
                      "station_MC": row["derived_chord_chainage_m"],
                      "excel_source_row": row["excel_row"], "raw_excel_fields": raw})
    imported = adapt_profile_nodes(nodes, source={"circular_means_culvert": True,
                                                 "sha256": source["source_sha256"]})
    enabled = [asset for asset in imported["assets"] if asset["enabled"]]
    assert len(imported["assets"]) == 27 and len(enabled) == 14
    return enabled


def test_all_fourteen_source_reaches_preserve_test_design_source_records_and_identity():
    original = _fourteen_luojisi_source_groups()
    original_saved = deepcopy(original)
    tested = apply_test_profile(original,
                               ground_elevations={asset["asset_id"]: [100.0] * len(asset["alignment"]["plan_points"])
                                                  for asset in original},
                               profile={"profile_id": "local_domain_test_only_14_source_reaches"})
    before = deepcopy(tested)
    truth = RectangleTerrainTruth([(600000, 3460000, 640000, 3490000, 100)])
    result = derive_local_domains(tested, SETTINGS, TERRAIN, truth)
    assert len(result) == 14
    assert original == original_saved and tested == before
    assert {asset["asset_id"] for asset in result} == {asset["asset_id"] for asset in before}
    for old, new in zip(before, result):
        # 辅助界限不属于设计，不能改变原始字段、采样设计高程或TEST假定。
        for field in ("asset_id", "kind", "section_type", "section", "construction", "alignment",
                      "original_fields", "is_test", "test_only", "test_overrides"):
            assert new[field] == old[field]
        assert new["is_test"] is True and new["test_only"] is True
        assert new["calculation_domain_basis"]["not_design_elevation"] is True
        assert new["calculation_domain_basis"]["mesh_sha256"] == TERRAIN["mesh_sha256"]
    prepared = prepare_assets(result, SETTINGS)
    assert all(len(asset["geometry_sections"]) >= 2 for asset in prepared)


def test_formal_design_identity_is_not_relabelled_as_test_by_auxiliary_domain_derivation():
    asset = _pipe_asset()
    asset.update(is_test=False, test_only=False, test_overrides={})
    asset["alignment"]["plan_geometry"] = "explicit_straight_alignment"
    saved = deepcopy(asset)
    result = derive_local_domains([asset], SETTINGS, TERRAIN,
                                  RectangleTerrainTruth([(-100, -100, 100, 100, 100)]))[0]
    assert result["is_test"] is False and result["test_only"] is False
    assert result["test_overrides"] == {}
    assert result["alignment"] == saved["alignment"]
    assert result["original_fields"] == saved["original_fields"]
    assert asset == saved


@pytest.mark.parametrize("finished_z", [150.0, 20.0])
def test_explicit_finished_profile_outside_permanent_structure_bootstraps_and_converges(finished_z):
    asset = _pipe_asset()
    asset["construction"].update(target_mode="finished_profile",
                                  target_profile=[[-6.0, finished_z], [6.0, finished_z]])
    saved = deepcopy(asset)
    truth = RectangleTerrainTruth([(-100, -100, 100, 100, 100)])
    result = derive_local_domains([asset], SETTINGS, TERRAIN, truth)
    assert truth.calls
    assert result[0]["construction"]["target_profile"] == saved["construction"]["target_profile"]
    prepared = prepare_assets(result, SETTINGS)[0]
    for limit, section in zip(result[0]["calculation_domain_sections"], prepared["geometry_sections"]):
        assert limit["base_z"] < min(finished_z, section["trench_floor_z"])
        assert limit["clip_top_z"] > max(finished_z, max(p[1] for ring in section["permanent"] for p in ring))
        assert all(limit["base_z"] <= point[1] <= limit["clip_top_z"]
                   for ring in section["target"] for point in ring)
    assert asset == saved


def test_multistage_excavation_bootstrap_covers_all_intermediate_levels_before_tin_query():
    asset = _pipe_asset()
    asset["construction"]["excavation_stages_left"] = [
        {"height": 5.0, "slope": 0.5, "berm_width": 1.0},
        {"height": 50.0, "slope": 0.75, "berm_width": 0.0}]
    asset["construction"]["excavation_stages_right"] = [
        {"height": 2.0, "slope": 0.5, "berm_width": 0.5},
        {"height": 4.0, "slope": 0.75, "berm_width": 0.8},
        {"height": 50.0, "slope": 1.0, "berm_width": 0.0}]
    saved = deepcopy(asset)
    truth = RectangleTerrainTruth([(-100, -100, 100, 100, 100)])
    result = derive_local_domains([asset], SETTINGS, TERRAIN, truth)
    assert len(truth.calls) == 1
    prepared = prepare_assets(result, SETTINGS)[0]
    for limit, section in zip(result[0]["calculation_domain_sections"], prepared["geometry_sections"]):
        assert limit["clip_top_z"] == pytest.approx(section["trench_floor_z"] + 6.0 + 1.0)
        # 最终级的高度是上裁剪面延伸，不能错误地把50m计作必要中间级高。
        assert limit["clip_top_z"] < section["trench_floor_z"] + 50.0
        levels = {round(p[1] - section["trench_floor_z"], 7) for p in section["excavation"][0]}
        assert {2.0, 5.0, 6.0}.issubset(levels)
    assert result[0]["construction"] == saved["construction"]
    assert asset == saved


@pytest.mark.parametrize("tolerance_m, required_clearance", [(0.001, 0.05), (0.006, 0.06)])
def test_continuous_sloping_terrain_stops_with_proved_clearance_without_exact_fixed_point(tolerance_m, required_clearance):
    asset = _pipe_asset()
    settings = {**SETTINGS, "tolerance_m": tolerance_m}
    calls = []

    def affine_truth(boxes):
        # 连续平面z=100+0.9y，矩形内真实上下界恰在两个y边界上。
        calls.append(deepcopy(boxes))
        return [{"min_z": 100.0 + 0.9 * box[1], "max_z": 100.0 + 0.9 * box[3]}
                for box in boxes]

    # 原“每次追到恰好1m再严格float相等”的上界是收缩系数0.45的递推。
    # 用平面真值及已准备槽底/工作面独立复算，32次后仍有非零变化。
    section = prepare_assets([asset], settings)[0]["geometry_sections"][0]
    floor = section["trench_floor_z"]
    trench_right = max(p[0] for p in section["permanent"][0]) + asset["construction"]["bedding_extension"] + asset["construction"]["working_space_right"]
    slope = asset["construction"]["excavation_slope_right"]
    legacy_top = max(p[1] for p in section["permanent"][0]) + 1.0
    for _ in range(32):
        next_top = 100.0 + 0.9 * (trench_right + slope * (legacy_top - floor) + settings["linear_tolerance"]) + 1.0
        assert next_top > legacy_top
        legacy_top = next_top

    result = derive_local_domains([asset], settings, TERRAIN, affine_truth)
    basis = result[0]["calculation_domain_basis"]
    assert len(calls) == basis["iterations"] == 3
    assert basis["required_vertical_clearance_m"] == pytest.approx(required_clearance)
    prepared = prepare_assets(result, settings)[0]
    limits = result[0]["calculation_domain_sections"]
    final_boxes = []
    for pair in zip(prepared["geometry_sections"], prepared["geometry_sections"][1:]):
        points = [(s["origin"][0] + s["lateral"][0] * p[0],
                   s["origin"][1] + s["lateral"][1] * p[0])
                  for s in pair for ring in s["domain"] for p in ring]
        m = settings["linear_tolerance"]
        final_boxes.append([min(p[0] for p in points) - m, min(p[1] for p in points) - m,
                            max(p[0] for p in points) + m, max(p[1] for p in points) + m])
    # 完成时没有再偷偷扩张：保存的域正是最后一次真实查询的域。
    assert final_boxes == calls[-1]
    for pair, box, bound in zip(zip(limits, limits[1:]), final_boxes, basis["bounds"]):
        true_min, true_max = 100 + 0.9 * box[1], 100 + 0.9 * box[3]
        assert bound["min_z"] == pytest.approx(true_min)
        assert bound["max_z"] == pytest.approx(true_max)
        lower = true_min - max(endpoint["base_z"] for endpoint in pair)
        upper = min(endpoint["clip_top_z"] for endpoint in pair) - true_max
        assert min(lower, upper) >= required_clearance
        assert bound["lower_clearance_m"] == pytest.approx(lower)
        assert bound["upper_clearance_m"] == pytest.approx(upper)
        assert upper < 1.0  # 保存实测正余量，不能声称停止时仍处处满足1m。
        # 双端最不利界限同时覆盖整个XY矩形的平面真值，也覆盖任何线性中间断面。
        for ratio in (0.0, 0.25, 0.5, 0.75, 1.0):
            base = pair[0]["base_z"] * (1 - ratio) + pair[1]["base_z"] * ratio
            top = pair[0]["clip_top_z"] * (1 - ratio) + pair[1]["clip_top_z"] * ratio
            assert base + required_clearance <= true_min
            assert top - required_clearance >= true_max


@pytest.mark.parametrize("tolerance_m", [0.2, 0.5])
def test_clearance_larger_than_one_metre_uses_outward_padding_and_monotone_boxes(tolerance_m):
    asset = _pipe_asset()
    saved = deepcopy(asset)
    settings = {**SETTINGS, "tolerance_m": tolerance_m}
    calls = []

    def affine_truth(boxes):
        calls.append(deepcopy(boxes))
        return [{"min_z": 100.0 + 0.9 * box[1], "max_z": 100.0 + 0.9 * box[3]}
                for box in boxes]

    result = derive_local_domains([asset], settings, TERRAIN, affine_truth)
    basis = result[0]["calculation_domain_basis"]
    required = 10 * tolerance_m
    assert required > 1.0
    assert basis["required_vertical_clearance_m"] == pytest.approx(required)
    assert basis["expansion_padding_m"] == pytest.approx(2 * required)
    assert len(calls) == basis["iterations"] == 3
    for previous, current in zip(calls, calls[1:]):
        for old, new in zip(previous, current):
            assert new[0] <= old[0] and new[1] <= old[1]
            assert new[2] >= old[2] and new[3] >= old[3]
    for pair, box, bound in zip(zip(result[0]["calculation_domain_sections"], result[0]["calculation_domain_sections"][1:]),
                                calls[-1], basis["bounds"]):
        true_min, true_max = 100 + 0.9 * box[1], 100 + 0.9 * box[3]
        assert min(endpoint["clip_top_z"] for endpoint in pair) - true_max >= required
        assert true_min - max(endpoint["base_z"] for endpoint in pair) >= required
        assert min(bound["lower_clearance_m"], bound["upper_clearance_m"]) >= required
    assert asset == saved
