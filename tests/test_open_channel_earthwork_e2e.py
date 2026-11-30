"""Open-channel cuts, survey limits, and delivery through the workbench entry point."""
import math

import ezdxf
import numpy as np
import pytest
from openpyxl import load_workbook

from test_section_workbench_geometry import asset, network, terrain
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section
from 土石方计算.services.workbench_identity import result_contract_is_current
from 土石方计算.services.unmeasured_terrain_scope import AUTOMATIC_TERRAIN_GAP_FIELD


TYPES = ("trapezoidal_channel", "rectangular_channel", "u_channel", "compound_trapezoidal_channel")


def channel(section_type, elevation):
    item = asset(section_type, z=elevation)
    item.update(kind="open_channel", name="试验渠")
    item["section"].update(inner_side_slope=1., compound_lower_height=.5, compound_bench_width=.5,
                           compound_upper_slope=1., compound_lower_slope=.75, compound_right_slope=.8)
    item["construction"].update(target_mode="union_terrain", bank_top_width_left=.25,
                                bank_top_width_right=.25, bank_slope_left=1., bank_slope_right=1.,
                                excavation_slope_left=1., excavation_slope_right=1.,
                                bedding_thickness=0., bedding_extension=0.)
    return {"networks": [dict(network(item), network_id="N", name="试验线路")]}


@pytest.mark.parametrize("section_type", TYPES)
@pytest.mark.parametrize("case,elevation,tilt", [("cut", 5., 0.), ("mixed", 9.6, .45), ("fill", 12., 0.)])
def test_channel_quantities_use_actual_cross_section(section_type, case, elevation, tilt):
    source = channel(section_type, elevation)
    tin = terrain(tilt)
    result, payload = calculate_workbench(tin, source, accuracy={"profile_step": 5.})
    assert result.publishable and result_contract_is_current(payload)
    assert not payload.get(AUTOMATIC_TERRAIN_GAP_FIELD)
    assert math.fsum(row["length"] for row in payload["segments"]) == pytest.approx(10.)
    cut = query_workbench_section(tin, source, "a", 5.)
    assert cut["terrain_case"]["code"] == case
    assert {row["terrain_case"]["code"] for row in payload["sections"]} == {case}
    for role in ("excavation", "embankment", "concrete"):
        assert payload[role+"_volume"] == pytest.approx(cut["roles"][role]["area"] * 10.)
    if case == "cut":
        assert payload["excavation_volume"] > 0. and abs(payload["embankment_volume"]) < 1.e-7
    elif case == "fill":
        assert abs(payload["excavation_volume"]) < 1.e-7 and payload["embankment_volume"] > 0.
    else:
        assert min(payload["excavation_volume"], payload["embankment_volume"]) > 0.
    if section_type == "u_channel":
        assert payload["bedding_volume"] == 0.


def limited_survey():
    # Keep both banks between 0 and 3, narrow the survey from 3 to 6, and
    # leave the entire perpendicular cut uncovered from 6 to 8.
    xs, ys = [-5., 3., 6., 8., 15.], [-20., -3.8, 3.8, 20.]
    vertices = [(x, y, 11.) for x in xs for y in ys]
    faces = []
    for i in range(len(xs)-1):
        for j in range(len(ys)-1):
            if i == 2 or i == 1 and j != 1:
                continue
            a, b = i*len(ys)+j, (i+1)*len(ys)+j
            faces.extend(((a, b, b+1), (a, b+1, a+1)))
    return TINModel(np.asarray(vertices), np.asarray(faces))


def test_clearance_on_sloping_lining_checks_terrain_to_the_actual_crown():
    # The 3:1 outer wall expands from x=4.632 to x=7.795 at crest level
    # with 1 m normal clearance. Only a 20 mm strip of the route has a hole.
    xs, ys = (-10., 6.99, 7.01, 20.), (-20., 6.4, 6.5, 20.)
    points = [(x, y, 10.) for x in xs for y in ys]
    faces = []
    for i in range(3):
        for j in range(3):
            if (i, j) == (1, 1):
                continue
            a, b = i*len(ys)+j, (i+1)*len(ys)+j
            faces.extend(((a, b, b+1), (a, b+1, a+1)))
    tin = TINModel(np.asarray(points), np.asarray(faces))
    source = channel("trapezoidal_channel", 8.)
    section = source["networks"][0]["assets"][0]
    section["section"]["inner_side_slope"] = 3.
    section["construction"].update(excavation_clearance=1., excavation_slope_left=0., excavation_slope_right=0.,
                                   bank_top_width_left=0., bank_top_width_right=0.,
                                   working_space_left=0., working_space_right=0.)
    _, payload = calculate_workbench(tin, source, accuracy={"profile_step":5.})
    gap, = payload[AUTOMATIC_TERRAIN_GAP_FIELD]["ranges"]
    assert (gap["station_start"], gap["station_end"]) == pytest.approx((6.99, 7.01), abs=.001)


def test_compound_trapezoid_calculates_both_excavation_layers():
    source = channel("compound_trapezoidal_channel", 5.)
    source["networks"][0]["assets"][0]["construction"].update(
        excavation_layer_mode="surface_thickness", overburden_thickness=2.,
        overburden_slope_left=1.5, overburden_slope_right=1.,
        bedrock_slope_left=.25, bedrock_slope_right=.5)
    _, result = calculate_workbench(terrain(), source)
    assert min(result["overburden_volume"], result["bedrock_volume"]) > 0.
    assert result["excavation_volume"] == pytest.approx(result["overburden_volume"]+result["bedrock_volume"])


@pytest.mark.parametrize("section_type", TYPES)
def test_adjacent_slope_overrun_and_gap_have_one_scope(section_type):
    source = channel(section_type, 5.)
    result, payload = calculate_workbench(limited_survey(), source)
    assert result.publishable and result_contract_is_current(payload)
    slope, gap = payload[AUTOMATIC_TERRAIN_GAP_FIELD]["ranges"]
    assert (slope["reason"], gap["reason"]) == ("边坡放坡超测区", "原地形缺测")
    assert (slope["station_start"], slope["station_end"], gap["station_end"]) == pytest.approx((3., 6., 8.), abs=.001)
    assert slope["station_end"] == gap["station_start"]
    assert {g["kind"] for g in gap["review_section"]["design_slope_guides"]} == {"cut", "fill"}
    assert math.fsum(r["length"] for r in payload["segments"]) == pytest.approx(5., abs=.002)
    review = slope["review_section"]
    cut = query_workbench_section(limited_survey(), payload["inputs"]["workbench"], "a", review["station"])
    assert cut["review_section"] == review and cut["skipped"] and not cut["roles"]
    assert review["ground_points"] and len(review["slope_trace"]) >= 2
    nearby_station = review["station"] + .0004
    nearby = query_workbench_section(limited_survey(), payload["inputs"]["workbench"], "a", nearby_station)
    assert nearby["review_section"]["station"] == nearby_station
    opposite = query_workbench_section(limited_survey(), payload["inputs"]["workbench"], "a", review["station"], "left")
    assert opposite["review_section"]["side"] == "left"
    for inputs in (source, payload["inputs"]["workbench"]):
        other = query_workbench_section(limited_survey(), inputs, "N::a", 3.525)
        assert other["skipped"] and not other["roles"]
        assert other["review_section"]["station"] == 3.525
        assert other["review_section"]["survey_edges"] and len(other["review_section"]["slope_trace"]) >= 2
    assert all(row["station"] <= slope["station_start"] or row["station"] >= gap["station_end"]
               for row in payload["sections"])
    _, recovered = calculate_workbench(terrain(), payload["inputs"]["workbench"])
    assert not recovered.get(AUTOMATIC_TERRAIN_GAP_FIELD)
    assert math.fsum(r["length"] for r in recovered["segments"]) == pytest.approx(10.)


def test_channel_gap_excel_and_plan_follow_integration(tmp_path):
    from 土石方计算.services.workbench_delivery import save_workbench_delivery
    from 土石方计算.io.independent_terrain import save_terrain, load_terrain
    path = tmp_path/"地形.npz"
    save_terrain(limited_survey(), path)
    _, payload = calculate_workbench(load_terrain(path), channel("trapezoidal_channel", 5.))
    delivery = tmp_path/"成果"
    save_workbench_delivery(payload, delivery)
    workbook = load_workbook(delivery/"工程量.xlsx", read_only=True, data_only=True)
    try:
        header, slope, gap, total = workbook["地形缺测区段"].values
        assert header[-1] == "原因" and slope[-1] == "边坡放坡超测区" and gap[-1] == "原地形缺测"
        assert total[4] == pytest.approx(payload[AUTOMATIC_TERRAIN_GAP_FIELD]["total_length_m"])
    finally:
        workbook.close()
    plan = ezdxf.readfile(delivery/"挖填平面外包络.dxf")
    ranges = [sorted(x for x, _ in line.get_points("xy"))
              for line in plan.modelspace().query('LWPOLYLINE[layer=="开挖开口线"]')]
    assert len(ranges) == 2
    assert np.asarray([(r[0], r[-1]) for r in sorted(ranges)]) == pytest.approx(
        np.asarray([(0., slope[2]), (gap[3], 10.)]), abs=1.e-8)


def test_fully_unmeasured_channel_exports_and_recovers(tmp_path):
    from 土石方计算.io.section_exporter import export_section_result

    original = terrain()
    uncovered = TINModel(original.points + np.array([1000., 0., 0.]), original.triangles)
    source = channel("u_channel", 5.)
    result, payload = calculate_workbench(uncovered, source)
    assert result.publishable and not payload["segments"]
    gap, = payload[AUTOMATIC_TERRAIN_GAP_FIELD]["ranges"]
    assert (gap["reason"], gap["station_start"], gap["station_end"]) == ("原地形缺测", 0., 10.)
    path = tmp_path / "全线缺测.xlsx"
    export_section_result(payload, path)
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        _, row, total = workbook["地形缺测区段"].values
        assert row[-1] == gap["reason"] and total[4] == pytest.approx(10.)
    finally:
        workbook.close()
    _, recovered = calculate_workbench(original, payload["inputs"]["workbench"])
    assert not recovered.get(AUTOMATIC_TERRAIN_GAP_FIELD)
    assert math.fsum(row["length"] for row in recovered["segments"]) == pytest.approx(10.)


def test_channel_new_slopes_and_alignment_refresh_excluded_ranges():
    from copy import deepcopy
    from 土石方计算.services.network_alignment import build_ip_alignment
    from 土石方计算.services.workbench_automatic_ranges import restore_workbench_automatic_ranges
    ground = limited_survey()
    _, first = calculate_workbench(ground, channel("rectangular_channel", 5.))
    original = restore_workbench_automatic_ranges(first["inputs"]["workbench"])
    route, = original["networks"]
    edited = route["assets"][0]["construction"]
    edited.update(excavation_slope_left=.1, excavation_slope_right=.1)
    _, after_slope = calculate_workbench(ground, original)
    only, = after_slope[AUTOMATIC_TERRAIN_GAP_FIELD]["ranges"]
    assert only["reason"] == "原地形缺测" and only["length_m"] == pytest.approx(2., abs=.001)
    moved = deepcopy(after_slope["inputs"]["workbench"])
    moved["networks"][0]["alignment"] = build_ip_alignment([{"x":8., "y":0.}, {"x":18., "y":0.}])
    _, after_move = calculate_workbench(ground, moved)
    end, = after_move[AUTOMATIC_TERRAIN_GAP_FIELD]["ranges"]
    assert end["station_start"] == pytest.approx(7., abs=.001) and end["station_end"] == 10.


def test_new_retaining_wall_uses_its_actual_foundation_coverage():
    from 土石方计算.services.workbench_automatic_ranges import restore_workbench_automatic_ranges
    source = channel("u_channel", 5.)
    item = source["networks"][0]["assets"][0]
    item["construction"].update(excavation_slope_left=.1, excavation_slope_right=.1)
    _, first = calculate_workbench(limited_survey(), source)
    assert first[AUTOMATIC_TERRAIN_GAP_FIELD]["total_length_m"] == pytest.approx(2., abs=.001)
    changed = restore_workbench_automatic_ranges(first["inputs"]["workbench"])
    changed["networks"][0]["assets"][0]["section"]["retaining_wall_profile"] = {
        "points": [[4.5,-1.], [5.5,-1.], [5.5,1.], [5.,1.]],
        "reference": "inner_invert", "material": "masonry", "grade": "M10"}
    _, updated = calculate_workbench(limited_survey(), changed)
    gap, = updated[AUTOMATIC_TERRAIN_GAP_FIELD]["ranges"]
    assert gap["reason"] == "原地形缺测" and gap["length_m"] == pytest.approx(5., abs=.001)
    assert len(gap["review_section"]["structure_profiles"]) >= 2


def test_compound_profile_source_keeps_upper_lower_and_right_slopes():
    from test_workbench_transition_connections import node, source
    from 土石方计算.adapters.workbench_sources import import_workbench_project

    nodes = [node("明渠-复式梯形", "复式段", s) for s in (0., 10.)]
    for row in nodes:
        row["section_params"].update(B2=2., B1=.5, m1=1., m2=.75, m3=.8, h1=.5)
    imported = import_workbench_project(source(nodes))
    item, = [a for n in imported["networks"] for a in n["assets"]]
    assert item["section_type"] == "compound_trapezoidal_channel"
    assert tuple(item["section"][key] for key in ("inner_width", "compound_bench_width", "compound_upper_slope",
                 "compound_lower_slope", "compound_right_slope", "compound_lower_height")) == (2., .5, 1., .75, .8, .5)


def test_grid_near_a_channel_transition_keeps_both_physical_sides():
    from copy import deepcopy
    source = channel("rectangular_channel", 5.)
    route = source["networks"][0]
    upstream, = route["assets"]
    transition = deepcopy(upstream)
    boundary = 5.0004
    upstream["station_end"] = boundary
    transition.update(asset_id="transition", name="进口渐变段", station_start=boundary)
    transition["section"]["inner_width"] = 2.2
    route["assets"].append(transition)
    _, result = calculate_workbench(terrain(), source, accuracy={"profile_step": 5.})
    assert [r["length"] for r in result["segments"]] == pytest.approx([boundary, 10.-boundary])
    assert {(r["asset_id"],r["side"]) for r in result["sections"] if r["station"] == boundary} == {
        ("a", "left"), ("transition", "right")}


def test_specified_finished_surface_reaches_beyond_trench_and_supports_fill():
    item = asset("rectangular_culvert", z=12.)
    item["construction"].update(target_mode="finished_profile", target_profile=[[-6., 13.5], [6., 13.5]])
    # Every original ground point is below the base. The adopted finish
    # surface supplies the support fill and fixes its measured width.
    _, result = calculate_workbench(terrain(), network(item))
    assert not result.get("automatic_unsupported_pipe_ranges") and not result.get(AUTOMATIC_TERRAIN_GAP_FIELD)
    assert result["embankment_volume"] > 0 and abs(result["excavation_volume"]) < 1.e-8
    _, narrow = calculate_workbench(limited_survey(), network(item))
    assert narrow[AUTOMATIC_TERRAIN_GAP_FIELD]["total_length_m"] == pytest.approx(5., abs=.002)


@pytest.mark.parametrize("profile", [
    [[-5., 3.], [5., 3.]], [[-.25, 15.], [.25, 15.]],
    [[-5., 15.], [-.3, 15.], [0., 11.], [.3, 15.], [5., 15.]]])
def test_finished_profile_must_support_entire_culvert_footing(profile):
    item = asset("rectangular_culvert", z=12.)
    item["construction"].update(target_mode="finished_profile", target_profile=profile)
    with pytest.raises(ValueError, match="指定完成面未"):
        calculate_workbench(terrain(), network(item))
