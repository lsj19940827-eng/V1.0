"""Independent circle geometry, tangent continuity, and full route partition."""
import math
from pathlib import Path

import numpy as np
import pytest

from 土石方计算.services.network_alignment import build_ip_alignment, NetworkAlignment
from 土石方计算.adapters.test_case_network import build_test_case_network, serializable_network, _constrain_buried_profile, TEST_DEFAULTS, _section
from 土石方计算.core.tin_interpolator import TINInterpolator
from 土石方计算.models.terrain import TINModel


def test_right_angle_curve_uses_analytic_circle_and_true_length():
    line = build_ip_alignment([{"x": 0, "y": 0}, {"x": 10, "y": 0, "turn_radius": 2}, {"x": 10, "y": 10}])
    assert line.total_length == pytest.approx(16+math.pi)
    arc = next(e for e in line.elements if e["kind"] == "arc")
    assert arc["center_xy"] == pytest.approx([8, 2])
    middle = 8+math.pi/2
    assert line.get_xy_at_station(middle) == pytest.approx((8+math.sqrt(2), 2-math.sqrt(2)))
    assert line.get_tangent_angle_at_station(middle) == pytest.approx(math.pi/4)
    assert line.curvature_at(middle) == pytest.approx(.5)
    assert NetworkAlignment.from_dict(line.to_dict()).get_xy_at_station(middle) == pytest.approx(line.get_xy_at_station(middle))
    with pytest.raises(ValueError, match="禁止外推"):
        line.get_xy_at_station(-1)


def test_competing_curves_are_rejected_or_explicitly_adjusted_for_test():
    points = [{"x": 0, "y": 0}, {"x": 3, "y": 0, "turn_radius": 3, "source_row": 4},
              {"x": 3, "y": 1, "turn_radius": 3, "source_row": 5}, {"x": 6, "y": 1}]
    with pytest.raises(ValueError, match="重叠"):
        build_ip_alignment(points)
    line = build_ip_alignment(points, allow_test_radius_adjustment=True)
    assert len(line.adjustments) == 2
    assert points[1]["turn_radius"] == 3
    assert all(a["test_only"] and a["test_radius"] < a["original_radius"] for a in line.adjustments)
    for a, b in zip(line.elements, line.elements[1:]):
        assert a["end_xy"] == pytest.approx(b["start_xy"], abs=1e-10)
        eps = min(a["length"], b["length"])*1e-7
        before = line.get_tangent_angle_at_station(a["station_end"]-eps)
        after = line.get_tangent_angle_at_station(b["station_start"]+eps)
        assert math.sin(after-before) == pytest.approx(0, abs=1e-5)
    assert min(e["length"] for e in line.elements) > 0


@pytest.mark.parametrize("section_type, cover", [("circular_siphon", 1.0), ("arch_tunnel", 6.0)])
def test_buried_test_profile_lowers_below_real_ravine_without_moving_terrain(section_type, cover):
    points = np.asarray([(x, y, z) for x, z in [(0,100), (5,80), (10,100)] for y in [-10,10]], dtype=float)
    faces = np.asarray([[0,2,3], [0,3,1], [2,4,5], [2,5,3]])
    original = points.copy()
    tin = TINModel(points=points, triangles=faces)
    line = build_ip_alignment([{"x": 0, "y": 0}, {"x": 10, "y": 0}])
    profile = [{"station": s, "elevation": 95} for s in [0,5,10]]
    asset = {"section_type": section_type, "section": TEST_DEFAULTS["section"].copy(),
             "station_start": 0, "station_end": 10, "profile_points": profile,
             "alignment": {"profile_points": profile}}
    report = _constrain_buried_profile(asset, line, TINInterpolator(tin), TEST_DEFAULTS)
    assert report["passed"] and report["profile_modified"]
    assert report["actual_minimum_cover"] >= cover+.1-1e-9
    assert np.array_equal(tin.points, original)
    for a, b in zip(asset["profile_points"], asset["profile_points"][1:]):
        assert abs((b["elevation"]-a["elevation"])/(b["station"]-a["station"])) <= .15+1e-9


@pytest.mark.parametrize("case, filename, group_count, record_count", [
    ("mapeng", "马鹏支渠批量计算表.xlsx", 15, 124),
    ("luojisi", "1  罗寂寺支渠批量计算用表.xlsx", 27, 211)])
def test_full_original_network_retains_disabled_single_point_and_connecting_ranges(case, filename, group_count, record_count):
    root = Path(__file__).resolve().parents[1]
    source = root/"联动rhino8的测试文件"/filename
    if not source.is_file():
        pytest.skip("Real workbook unavailable")
    # A fixed real-topology plane supports input preparation independent of
    # the production surveyed terrain files; this test does not assert volume.
    points = np.asarray([[0,0,100], [4e6,0,100], [4e6,4e6,100], [0,4e6,100]], dtype=float)
    tin = TINModel(points=points, triangles=np.asarray([[0,1,2], [0,2,3]]))
    network = build_test_case_network(source, tin, case_id=case)
    report = network["report"]
    assert report["source_structure_group_count"] == group_count
    assert report["source_record_count"] == record_count
    assert report["all_original_group_ids_retained"]
    assert report["profile_report"]["missing_ground_samples"] == 0
    assert sum(a["station_end"]-a["station_start"] for a in network["assets"]) == pytest.approx(network["alignment"].total_length)
    for a, b in zip(network["assets"], network["assets"][1:]):
        assert a["station_end"] == pytest.approx(b["station_start"])
    assert all(a["enabled"] and a["test_only"] and a["profile_points"] for a in network["assets"])
    assert sum(len(a["original_fields"]["records"]) for a in network["assets"]) == record_count
    if case == "luojisi":
        kinds = {a["kind"] for a in network["assets"]}
        assert {"tunnel", "gate", "pressure_pipe", "siphon", "test_connector"} <= kinds
        assert all(a["construction"]["excavation_method"] == "underground"
                   for a in network["assets"] if a["kind"] == "tunnel")
        assert next(a for a in network["assets"] if a["kind"] == "gate")["station_end"] > next(a for a in network["assets"] if a["kind"] == "gate")["station_start"]
    encoded = serializable_network(network)
    assert encoded["alignment"]["geometry_kind"] == "analytic_tangent_line_circular_arc"
    assert encoded["report"]["profile_report"]["same_profile_required_for_both_terrain_modes"]


def test_factory_default_half_metre_cover_margin_preserves_controls_and_open_channel_wave():
    root = Path(__file__).resolve().parents[1]
    source = root/"联动rhino8的测试文件/马鹏支渠批量计算表.xlsx"
    if not source.is_file():
        pytest.skip("Real workbook unavailable")
    tin = TINModel(points=np.asarray([[0,0,100],[4e6,0,100],[4e6,4e6,100],[0,4e6,100]],dtype=float),
                   triangles=np.asarray([[0,1,2],[0,2,3]]))
    plain = build_test_case_network(source,tin,settings={"buried_profile_safety_margin":0.})
    protected = build_test_case_network(source,tin)
    checked = 0
    for a,b in zip(plain["assets"],protected["assets"]):
        assert [p["station"] for p in a["profile_points"]] == [p["station"] for p in b["profile_points"]]
        if "actual_cover_audit" in b["test_overrides"]:
            assert all(pa["elevation"]-pb["elevation"] == pytest.approx(.5) for pa,pb in zip(a["profile_points"],b["profile_points"]))
            assert b["test_overrides"]["actual_cover_audit"]["actual_minimum_cover"] >= 1.6-1e-8
            checked += 1
        else:
            assert a["profile_points"] == b["profile_points"]
    assert checked > 0


def test_original_U_angles_override_defaults_including_zero_wall_tilt():
    from copy import deepcopy
    defaults = deepcopy(TEST_DEFAULTS)
    defaults["section"]["u_side_angle_degrees"] = 15.
    asset = {"section_type": "u_channel", "original_fields": {"records": [
        {"section": {"inner_radius": .5, "u_arc_angle_degrees": 152., "u_side_angle_degrees": 0.}}]}}
    values = _section(asset, defaults)
    assert values["u_arc_angle_degrees"] == 152.
    assert values["u_side_angle_degrees"] == 0.
    asset["original_fields"]["records"][0]["section"] = {"inner_radius": .5}
    missing = _section(asset, TEST_DEFAULTS)
    assert missing["u_arc_angle_degrees"] == 180. and missing["u_side_angle_degrees"] == 0.
