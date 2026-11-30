"""Real TIN topology and analytical chainage tests for independent profiles."""
import copy
import json
import math

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.centerline_profile import cut_centerline_profile
from 土石方计算.services.network_alignment import NetworkAlignment, build_ip_alignment


def strip(xs, heights=None, *, gap=None):
    heights = heights or [100.]*len(xs)
    points = np.asarray([(x, y, z) for x, z in zip(xs, heights) for y in (-2., 2.)])
    faces = []
    for i in range(len(xs)-1):
        if gap is not None and i == gap:
            continue
        j = 2*i
        faces.extend(((j, j+2, j+3), (j, j+3, j+1)))
    return TINModel(points=points, triangles=np.asarray(faces, dtype=int))


def line_network(length=10., *, assets=None, start=0.):
    return {"route_id": "actual-route", "name": "真实中心线",
            "alignment": build_ip_alignment([{"x": 0., "y": 0.}, {"x": length, "y": 0.}], start_station=start),
            "assets": assets or []}


def arc_network(radius=5., sweep=math.pi/2):
    length = radius*abs(sweep)
    element = {"kind": "arc", "station_start": 100., "station_end": 100.+length,
               "length": length, "radius": radius, "center_xy": [0., 0.],
               "start_angle": 0., "sweep_angle": sweep,
               "start_xy": [radius, 0.], "end_xy": [radius*math.cos(sweep), radius*math.sin(sweep)]}
    return {"route_id": "arc", "alignment": NetworkAlignment([element], [], start_station=100.), "assets": []}


def plane_tin():
    pts = np.asarray([[-10., -10.], [10., -10.], [10., 10.], [-10., 10.]])
    points = np.column_stack((pts, 100.+2*pts[:, 0]+3*pts[:, 1]))
    return TINModel(points=points, triangles=np.asarray([[0, 1, 2], [0, 2, 3]]))


def test_keeps_narrow_real_peaks_valleys_and_does_not_calculate_quantities():
    tin = strip([0., 4.999, 5., 5.001, 7., 7.001, 10.], [100., 100., 130., 100., 100., 70., 100.])
    network = line_network()
    original, old = tin.points.copy(), copy.deepcopy(network["assets"])
    result = cut_centerline_profile(tin, network, sample_step=10.)
    values = {round(p["station"], 7): p["ground_elevation"] for p in result["points"]}
    assert values[5.] == pytest.approx(130.)
    assert values[7.001] == pytest.approx(70.)
    assert not result["missing_ranges"]
    assert all(p["design_elevation"] is None for p in result["points"])
    assert result["metadata"]["quantity_calculated"] is False
    assert np.array_equal(tin.points, original) and network["assets"] == old
    json.dumps(result, ensure_ascii=False, allow_nan=False)


def test_substep_tin_hole_and_outside_bounds_remain_disconnected():
    tin = strip([1., 4.999, 5.001, 9.], gap=1)
    result = cut_centerline_profile(tin, line_network(), sample_step=20.)
    assert result["missing_ranges"] == [
        {"station_start": 0., "station_end": 1.},
        {"station_start": 4.999, "station_end": 5.001},
        {"station_start": 9., "station_end": 10.}]
    before = {p["ground_run_id"] for p in result["points"] if 1. <= p["station"] <= 4.999}
    after = {p["ground_run_id"] for p in result["points"] if 5.001 <= p["station"] <= 9.}
    assert before.isdisjoint(after)
    assert any(4.999 < p["station"] < 5.001 and p["ground_elevation"] is None for p in result["points"])


@pytest.mark.parametrize("sweep", [math.pi/2, -math.pi/2])
def test_arc_follows_real_circle_true_chainage_and_original_face_plane(sweep):
    network = arc_network(sweep=sweep)
    result = cut_centerline_profile(plane_tin(), network, sample_step=2.)
    assert result["station_end"]-100. == pytest.approx(5*abs(sweep))
    for point in result["points"]:
        theta = math.copysign((point["station"]-100.)/5., sweep)
        assert (point["x"], point["y"]) == pytest.approx((5*math.cos(theta), 5*math.sin(theta)))
        assert point["ground_elevation"] == pytest.approx(100.+2*point["x"]+3*point["y"])
    assert result["missing_ranges"] == []
    if sweep > 0:
        # A genuine elevation maximum inside one face is retained, independent of display step.
        peak_station = 100.+5*math.atan2(3., 2.)
        peak = next(p for p in result["points"] if abs(p["station"]-peak_station) < 1e-10)
        assert peak["ground_elevation"] == pytest.approx(100.+5*math.sqrt(13))


def test_arc_keeps_original_edge_events_and_substep_missing_interval():
    # Arc moves from x=5 to 0; a narrow uncovered vertical strip intersects it.
    tin = strip([-1., 2.999, 3.001, 6.], gap=1)
    # Extend the same original rectangles vertically without retriangulating.
    tin.points[:, 1] *= 4
    network = arc_network()
    result = cut_centerline_profile(tin, network, sample_step=50.)
    expected = (100.+5*math.acos(3.001/5), 100.+5*math.acos(2.999/5))
    assert len(result["missing_ranges"]) == 1
    gap = result["missing_ranges"][0]
    assert (gap["station_start"], gap["station_end"]) == pytest.approx(expected)
    assert any(expected[0] < p["station"] < expected[1] and p["ground_elevation"] is None for p in result["points"])


def test_design_baselines_break_between_assets_and_keep_actual_endpoint_values():
    assets = [
        {"asset_id": "channel", "station_start": 0., "station_end": 5.,
         "design_profile": {"reference": "inner_invert", "elements": [
             {"kind": "line", "station_start": 0., "station_end": 5., "z_start": 95., "slope": -.2}]}},
        {"asset_id": "pipe", "station_start": 5., "station_end": 10.,
         "alignment": {"elevation_reference": "pipe_axis"},
         "profile_points": [{"station": 5., "elevation": 90.}, {"station": 10., "elevation": 89.}]}]
    result = cut_centerline_profile(strip([0., 10.]), line_network(assets=assets), sample_step=7.)
    boundary = [p for p in result["points"] if p["station"] == 5.]
    assert len(boundary) == 2
    assert [p["design_elevation"] for p in boundary] == pytest.approx([94., 90.])
    assert {p["design_reference"] for p in boundary} == {"inner_invert", "pipe_axis"}
    assert len({p["design_run_id"] for p in boundary}) == 2
    assert len({p["ground_run_id"] for p in boundary}) == 1
    assert result["metadata"]["design_series"][1]["label"] == "首管管轴"


def test_partial_design_is_not_extrapolated_and_invalid_profile_does_not_hide_terrain():
    assets = [{"asset_id": "partial", "station_start": 0., "station_end": 10.,
               "profile_points": [{"station": 2., "elevation": 95.}, {"station": 6., "elevation": 94.}]},
              {"asset_id": "invalid", "station_start": 0., "station_end": 10.,
               "profile_points": [{"station": 5., "elevation": 90.}, {"station": 4., "elevation": 91.}]}]
    result = cut_centerline_profile(strip([0., 10.]), line_network(assets=assets), sample_step=3.)
    assert all(p["design_elevation"] is None for p in result["points"] if p["station"] < 2. or p["station"] > 6.)
    assert result["metadata"]["design_issues"][0]["asset_id"] == "invalid"
    assert result["metadata"]["design_series"][0]["reference"] is None
    assert all(p["ground_elevation"] == pytest.approx(100.) for p in result["points"])


def test_clipping_and_serialized_alignment_use_actual_nonzero_station_basis():
    network = line_network(start=100.)
    network["alignment"] = network["alignment"].to_dict()
    result = cut_centerline_profile(strip([0., 10.]), network, station_start=102., station_end=109., sample_step=3.)
    assert result["points"][0]["station"] == 102.
    assert result["points"][-1]["station"] == 109.
    assert result["points"][0]["x"] == pytest.approx(2.)
    assert result["points"][-1]["x"] == pytest.approx(9.)


def test_complete_project_alignment_cuts_between_quantity_segments():
    from 土石方计算.adapters.workbench_sources import clip_plan_alignment, merge_workbench_profile_routes

    full = line_network()["alignment"]
    snapshot = {"merged_panel": {"calculated_nodes": [{"x": 0., "y": 0.}, {"x": 10., "y": 0.}],
        "alignment": full.to_dict(), "project_settings": {"channel_name": "完整线路"}}}
    networks = []
    for identifier, start, end in (("first", 0., 4.), ("second", 6., 10.)):
        asset = {"asset_id": identifier, "station_start": start, "station_end": end,
                 "alignment": {"elevation_reference": "pipe_axis"},
                 "profile_points": [{"station": start, "elevation": 90.}, {"station": end, "elevation": 90.}]}
        networks.append({"network_id": identifier, "name": "当前渠道工程", "assets": [asset],
            "source_identity": "water_profile", "source": {"kind": "water_profile_panel"},
            "source_route_extent": [0., 10.], "alignment": clip_plan_alignment(full, start, end).to_dict()})
    other = {"network_id": "other", "source": {"kind": "siphon_manager_data"}, "alignment": full.to_dict()}
    source = [*networks, other]
    saved = copy.deepcopy(source)
    merged, independent = merge_workbench_profile_routes(source, snapshot)
    assert independent == other
    assert merged["name"] == "完整线路"
    assert merged["profile_segment_ids"] == ["first", "second"]
    profile = cut_centerline_profile(strip([0., 10.]), merged)
    assert profile["station_start"] == 0. and profile["station_end"] == 10.
    middle = next(p for p in profile["points"] if p["station"] == 5.)
    assert middle["ground_elevation"] == 100.
    assert middle["design_elevation"] is None
    assert len(profile["metadata"]["design_series"]) == 2
    assert source == saved


def test_real_design_vertical_arc_is_evaluated_without_chord_replacement():
    asset = {"asset_id": "real-vertical-arc", "station_start": 0., "station_end": 10.,
             "design_profile": {"reference": "pipe_axis", "elements": [
                 {"kind": "arc", "station_start": 0., "station_end": 10., "center_station": 5.,
                  "center_elevation": 50., "radius": 20., "branch": 1}]}}
    result = cut_centerline_profile(strip([0., 10.]), line_network(assets=[asset]), sample_step=10.)
    midpoint = next(p for p in result["points"] if p["station"] == 5.)
    assert midpoint["design_elevation"] == pytest.approx(70.)
    assert midpoint["design_elevation"] > result["points"][0]["design_elevation"]


def test_terrain_and_axis_source_fingerprint_changes_with_actual_bytes():
    tin, network = strip([0., 10.]), line_network()
    first = cut_centerline_profile(tin, network)
    tin.points[:, 2] += 1.
    second = cut_centerline_profile(tin, network)
    assert first["metadata"]["source_identity"] != second["metadata"]["source_identity"]
    assert first["metadata"]["terrain_sha256"] != second["metadata"]["terrain_sha256"]


def test_test_and_generated_design_provenance_are_retained_without_promoting_to_design():
    asset = {"asset_id": "generated", "station_start": 0., "station_end": 10.,
             "profile_points": [{"station": 0., "elevation": 95.}, {"station": 10., "elevation": 94.}],
             "alignment": {"elevation_reference": "pipe_axis"},
             "profile_source": {"kind": "terrain_with_user_pipe_top_cover", "cover_m": 2.5}}
    network = line_network(assets=[asset])
    generated = cut_centerline_profile(strip([0., 10.]), network)
    series = generated["metadata"]["design_series"][0]
    assert series["is_assumed"] and generated["metadata"]["contains_assumed_design"]
    assert series["source"]["profile_source"] == asset["profile_source"]
    assert series["source_label"] == "地形与用户埋深生成"
    assert all(p["design_is_assumed"] for p in generated["points"])
    network["test_only"] = True
    network["design_source"] = {"label": "现有TEST纵断面", "formal": False}
    network["quantity_basis"] = {"label": "施工假定"}
    network["construction_assumptions"] = {"cover": "用户参数"}
    tested = cut_centerline_profile(strip([0., 10.]), network)
    assert tested["metadata"]["test_only"]
    assert tested["metadata"]["design_series"][0]["test_only"]
    assert all(p["design_is_test"] and "TEST" in p["design_label"] for p in tested["points"])
    for key in ("design_source", "quantity_basis", "construction_assumptions"):
        assert tested["metadata"][key] == network[key]


def test_large_mesh_selects_complete_original_faces_and_keeps_original_fingerprint(monkeypatch):
    # The threshold path is exercised with a valid strip mesh, while the
    # instrumented selector keeps two original faces for a 1m route.
    from 土石方计算.services import network_project
    tin = strip(list(range(50_002)))
    chosen = TINModel(points=tin.points[:4].copy(), triangles=tin.triangles[:2].copy())
    calls = []
    def select(original, network, width, cancelled):
        assert original is tin and width == 5.
        calls.append(True)
        return chosen
    monkeypatch.setattr(network_project, "select_network_terrain", select)
    result = cut_centerline_profile(tin, line_network(1.))
    assert calls
    assert result["metadata"]["terrain_selection"] == {
        "original_face_count": 100_002, "selected_face_count": 2, "retriangulated": False,
        "method": "whole_original_faces_near_exact_route", "conservative_margin_m": 10.}
    assert all(p["ground_elevation"] == 100. for p in result["points"])


def test_separate_real_routes_cannot_be_joined_by_internal_ownership_station():
    first = line_network(5.)["alignment"].elements[0]
    second = copy.deepcopy(first)
    second.update(station_start=5., station_end=10., start_xy=[50., 0.], end_xy=[55., 0.])
    network = {"alignment": NetworkAlignment([first, second], []), "assets": []}
    with pytest.raises(ValueError, match="不同实际线路"):
        cut_centerline_profile(strip([0., 60.]), network)


def test_large_wcs_arc_line_joint_uses_one_canonical_xy_not_two_rounded_formula_values():
    # Two real Sailong primitives preserve the large-coordinate/arc rounding
    # trigger, with a small independently known plane replacing the huge TIN.
    arc = {"kind": "arc", "station_start": 76.31935381404891, "station_end": 81.89629720013849,
           "length": 5.576943386089575, "start_xy": [644593.4596883026, 3363424.4851060756],
           "end_xy": [644588.6641616435, 3363421.7818847783],
           "center_xy": [644586.3410742254, 3363431.5083057466], "radius": 10.,
           "start_angle": -.7786512948413115, "sweep_angle": -.5576943386089576}
    line = {"kind": "line", "station_start": 81.89629720013849, "station_end": 121.14837064016515,
            "length": 39.25207344002666, "start_xy": arc["end_xy"],
            "end_xy": [644550.4859426287, 3363412.6632849844], "tangent_angle": -2.9071419602563613}
    alignment = NetworkAlignment([arc, line], [], start_station=arc["station_start"])
    origin = np.asarray(line["start_xy"])
    xy = origin+np.asarray([[-60., -40.], [20., -40.], [20., 40.], [-60., 40.]])
    heights = 340.+(xy-origin)@np.asarray([.3, .8])
    tin = TINModel(points=np.column_stack((xy, heights)), triangles=np.asarray([[0, 1, 2], [0, 2, 3]]))
    result = cut_centerline_profile(tin, {"alignment": alignment, "assets": []})
    seam = next(p for p in result["points"] if p["station"] == line["station_start"])
    assert (seam["x"], seam["y"]) == tuple(line["start_xy"])
    assert seam["ground_elevation"] == pytest.approx(340., abs=1e-12)
    assert not result["missing_ranges"]


def test_canonical_xy_query_still_rejects_true_adjacent_face_elevation_conflict():
    from 土石方计算.core.terrain_sections import TerrainSectionIndex
    from 土石方计算.services.centerline_profile import _ground_at_xy
    # Adjacent faces share a geometric edge but deliberately disagree in Z.
    points = np.asarray([[0., 0., 100.], [1., 0., 100.], [0., 1., 100.],
                         [0., 0., 101.], [0., 1., 101.], [-1., 0., 101.]])
    index = TerrainSectionIndex(TINModel(points=points, triangles=np.asarray([[0, 1, 2], [3, 4, 5]])))
    with pytest.raises(ValueError, match="互相矛盾"):
        _ground_at_xy(index, (0., .5))


def test_large_wcs_arc_crossing_faces_is_evaluated_in_local_coordinates():
    network = arc_network()
    shift = np.asarray([644586.3410742254, 3363431.5083057466])
    element = network["alignment"].elements[0]
    for key in ("center_xy", "start_xy", "end_xy"):
        element[key] = (np.asarray(element[key])+shift).tolist()
    xy = np.asarray([[-12., -12.], [12., -12.], [12., 12.], [-12., 12.]])+shift
    # Two distinct terrain gradients share the original diagonal edge.
    tin = TINModel(points=np.column_stack((xy, [100., 100., 120., 180.])),
                   triangles=np.asarray([[0, 1, 2], [0, 2, 3]]))
    result = cut_centerline_profile(tin, network)
    crossing = 100.+5*math.pi/4
    point = min(result["points"], key=lambda p: abs(p["station"]-crossing))
    assert point["station"] == pytest.approx(crossing, abs=1e-10)
    assert point["ground_elevation"] == pytest.approx(100.+(12.+5/math.sqrt(2))/24*20.)
    assert not result["missing_ranges"]


def test_actual_core_output_roundtrips_through_saved_editable_bundle(tmp_path):
    from 土石方计算.io.centerline_profile_exporter import save_centerline_profile_bundle, load_centerline_profile
    result = cut_centerline_profile(strip([0., 4.999, 5.001, 10.], gap=1), line_network(), sample_step=20.)
    bundle = save_centerline_profile_bundle(result, tmp_path/"实际剖切成果")
    assert bundle
    loaded = load_centerline_profile(bundle["json_path"])
    assert loaded["points"] == result["points"]
    assert loaded["missing_ranges"] == result["missing_ranges"]


@pytest.mark.parametrize("kwargs, match", [({"sample_step": 0}, "必须为正"),
    ({"sample_step": float("nan")}, "有限"), ({"station_start": -1}, "禁止外推"),
    ({"station_end": 11}, "禁止外推"), ({"station_start": 7, "station_end": 6}, "大于"),
    ({"station_start": float("inf")}, "有限")])
def test_invalid_inputs_are_rejected(kwargs, match):
    with pytest.raises(ValueError, match=match):
        cut_centerline_profile(strip([0., 10.]), line_network(), **kwargs)


def test_cancel_and_progress_contract():
    tin, network = strip([0., 10.]), line_network()
    with pytest.raises(InterruptedError, match="取消"):
        cut_centerline_profile(tin, network, cancelled=lambda: True)
    events = []
    cut_centerline_profile(tin, network, progress=lambda *event: events.append(event))
    assert events[0][0] == "profile_prepare"
    assert events[-1][0:2] == ("profile_complete", 1.)
