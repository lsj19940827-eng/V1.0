from copy import deepcopy
from itertools import count
import math

import numpy as np
import pytest

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import NetworkAlignment, build_ip_alignment
from 土石方计算.services.unsupported_pipe_ranges import detect_unsupported_ranges, UnsupportedPipeTerrainError


def terrain(xs=(-1., 11.), ys=(-4., 4.), height=lambda x, y: 10., holes=()):
    points = np.array([(x, y, height(x, y)) for x in xs for y in ys], dtype=float)
    faces = []
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            if (i, j) in holes:
                continue
            a, b = i*len(ys) + j, (i + 1)*len(ys) + j
            faces.extend(((a, b, b + 1), (a, b + 1, a + 1)))
    return TINModel(points, np.array(faces, dtype=np.int64))


def pipe(start=0., end=10., z=10., slope=0.):
    return {"asset_id": "pipe-a", "name": "管道A", "kind": "pipe", "section_type": "circular_culvert",
        "station_start": start, "station_end": end,
        "section": {"earthwork_envelope_only": True, "outer_diameter": 1., "inner_diameter": 1.},
        "design_profile": {"reference": "pipe_axis", "elements": [{"kind": "line", "station_start": start,
            "station_end": end, "z_start": z, "slope": slope}]},
        "construction": {"target_mode": "restore_terrain", "installation_mode": "buried"}}


def inputs(asset, alignment=None, flat=False):
    network = {"network_id": "route-a", "alignment": alignment or build_ip_alignment([{"x": 0., "y": 0.}, {"x": 10., "y": 0.}]),
        "assets": [asset]}
    return network if flat else {"networks": [network]}


def test_supported_and_fully_unsupported_preserve_original_inputs_and_mesh():
    asset = pipe(); data = inputs(asset, flat=True); original = deepcopy(asset)
    tin = terrain(height=lambda x, y: 20.); points = tin.points.copy(); faces = tin.triangles.copy()
    assert detect_unsupported_ranges(tin, data) == []
    assert np.array_equal(tin.points, points)
    tin.points[:, 2] = 0.
    rows = detect_unsupported_ranges(tin, data)
    assert len(rows) == 1
    assert (rows[0]["station_start"], rows[0]["station_end"], rows[0]["length_m"]) == (0., 10., 10.)
    assert rows[0]["reason"] == "管道悬空"
    assert rows[0]["pipe_indices"] == [1]
    assert asset == original
    assert np.array_equal(tin.triangles, faces)
    assert np.array_equal(tin.points[:, :2], points[:, :2])
    assert np.all(tin.points[:, 2] == 0.)


def test_short_interior_terrain_island_is_not_missed_between_two_metre_stations():
    xs = (-1., 4.99, 5., 5.01, 11.)
    tin = terrain(xs=xs, height=lambda x, y: 8. if x == 5. else 10.)
    rows = detect_unsupported_ranges(tin, inputs(pipe()))
    assert len(rows) == 1
    assert rows[0]["station_start"] == pytest.approx(4.9925, abs=1e-6)
    assert rows[0]["station_end"] == pytest.approx(5.0075, abs=1e-6)
    assert rows[0]["length_m"] == pytest.approx(.015, abs=2e-6)


def test_vertical_arc_short_island_has_supported_endpoints_and_exact_interior_peak():
    asset = pipe(start=4.9, end=5.1)
    asset["design_profile"] = {"reference": "pipe_axis", "elements": [{"kind": "arc", "station_start": 4.9,
        "station_end": 5.1, "center_station": 5., "center_elevation": 9.000001, "radius": 1., "branch": 1.}]}
    rows = detect_unsupported_ranges(terrain(height=lambda x, y: 9.5), inputs(asset))
    half = math.sqrt(.5**2 - (.5 - .000001)**2)
    assert len(rows) == 1
    assert rows[0]["station_start"] == pytest.approx(5. - half, abs=1e-6)
    assert rows[0]["station_end"] == pytest.approx(5. + half, abs=1e-6)
    assert rows[0]["maximum_support_gap_m"] == pytest.approx(.000001, abs=1e-10)


@pytest.mark.parametrize("sign", [1., -1.])
def test_real_plan_arc_with_vertical_slope_uses_common_curved_pipe_bottom(sign):
    length = 10.*math.pi/2
    element = {"kind": "arc", "station_start": 0., "station_end": length, "length": length,
        "center_xy": [0., 0.], "radius": 10., "start_angle": 0., "sweep_angle": sign*math.pi/2}
    alignment = NetworkAlignment([element], [])
    asset = pipe(end=length, slope=.1)
    tin = terrain(xs=(-20., 20.), ys=(-20., 20.), height=lambda x, y: 9.5)
    rows = detect_unsupported_ranges(tin, inputs(asset, alignment))
    assert len(rows) == 1
    assert 0. < rows[0]["station_start"] < .1
    assert rows[0]["station_end"] == length
    from 土石方计算.services.section_geometry import section_structure
    boundary = rows[0]["station_start"]
    shape = section_structure(asset, elevation=10. + .1*boundary, slope=.1, station=boundary, plan_curvature=sign*.1)
    assert shape["pipes"][0]["outer_bottom"] <= 9.5 + 1e-10


def test_one_of_two_actual_pipe_feet_is_unsupported():
    asset = pipe()
    asset["section"].update(pipe_spacing=1., pipes=[{"outer_diameter": 1., "offset": -1.}, {"outer_diameter": 1., "offset": 1.}])
    tin = terrain(height=lambda x, y: 9.5 + y)
    rows = detect_unsupported_ranges(tin, inputs(asset))
    assert len(rows) == 1
    assert rows[0]["pipe_indices"] == [2]
    assert rows[0]["length_m"] == 10.
    both = detect_unsupported_ranges(terrain(height=lambda x, y: 0.), inputs(asset))
    assert both[0]["pipe_indices"] == [1, 2]


def test_support_detects_low_ground_under_edge_of_real_bedding():
    asset = pipe(z=10.5)
    tin = terrain(height=lambda x, y: 10.2 + .8 * y)
    assert detect_unsupported_ranges(tin, inputs(asset)) == []

    asset["construction"].update(bedding_thickness=.2, bedding_extension=.1)
    rows = detect_unsupported_ranges(tin, inputs(asset))

    assert len(rows) == 1
    assert (rows[0]["station_start"], rows[0]["station_end"]) == (0., 10.)
    assert rows[0]["maximum_support_gap_m"] == pytest.approx(.08)


def test_short_interior_island_on_a_plan_arc_is_found_from_face_extremum():
    length = 10.*math.pi/2
    element = {"kind": "arc", "station_start": 0., "station_end": length, "length": length,
        "center_xy": [0., 0.], "radius": 10., "start_angle": 0., "sweep_angle": math.pi/2}
    level = 9.5 + 10.*math.sqrt(2.) - .000001
    tin = terrain(xs=(-20., 20.), ys=(-20., 20.), height=lambda x, y: level - x - y)
    rows = detect_unsupported_ranges(tin, inputs(pipe(end=length), NetworkAlignment([element], [])))
    half = 10.*math.acos((level - 9.5)/(10.*math.sqrt(2.)))
    assert len(rows) == 1
    assert rows[0]["station_start"] == pytest.approx(length/2 - half, abs=1e-6)
    assert rows[0]["station_end"] == pytest.approx(length/2 + half, abs=1e-6)


def test_original_terrain_hole_is_an_error_even_when_the_whole_axis_is_high():
    tin = terrain(xs=(-1., 4., 6., 11.), height=lambda x, y: 0., holes={(1, 0)})
    with pytest.raises(UnsupportedPipeTerrainError, match="缺少原地形"):
        detect_unsupported_ranges(tin, inputs(pipe()))


def test_cancel_before_and_during_detection_and_progress():
    tin = terrain(); data = inputs(pipe()); events = []
    with pytest.raises(InterruptedError):
        detect_unsupported_ranges(tin, data, cancelled=lambda: True)
    calls = [0]
    def cancelled():
        calls[0] += 1
        return calls[0] > 6
    with pytest.raises(InterruptedError):
        detect_unsupported_ranges(tin, data, cancelled=cancelled)
    assert detect_unsupported_ranges(tin, data, progress=lambda *event: events.append(event)) == []
    assert events[0][1] == 0. and events[-1][1] == 1.


def test_support_progress_reports_objects_and_active_stations_without_changing_ranges(monkeypatch):
    from 土石方计算.services import unsupported_pipe_ranges

    first = pipe(end=5.)
    second = {**pipe(start=5.), "asset_id": "pipe-b", "kind": "culvert", "name": "-"}
    data = inputs(first)
    data["networks"][0]["assets"].append(second)
    tin = terrain(height=lambda x, y: 0.)
    expected = detect_unsupported_ranges(tin, data)
    ticks = count()
    tick = 0.
    updates = []

    def clock():
        nonlocal tick
        tick = next(ticks) / 2.
        return tick

    monkeypatch.setattr(unsupported_pipe_ranges, "monotonic", clock)
    actual = detect_unsupported_ranges(tin, data, progress=lambda *event: updates.append((tick, *event)))

    assert actual == expected
    working = [row for row in updates if "桩号" in row[3]]
    assert any(row[2] == 0. and "1/2 管道A" in row[3] for row in working)
    assert any(row[2] == .5 and "2/2 圆管涵" in row[3] for row in working)
    assert len({row[3].split("桩号 ")[1] for row in working if "1/2" in row[3]}) > 1
    assert all(right[0] - left[0] >= 2. for left, right in zip(working, working[1:]))
    assert updates[-1][2] == 1. and "2/2 个对象" in updates[-1][3]


@pytest.mark.parametrize("mode", ["cover_depth", "finished_profile", "union_terrain"])
def test_explicit_finished_surfaces_are_not_automatically_excluded(mode):
    asset = pipe(); asset["construction"]["target_mode"] = mode
    assert detect_unsupported_ranges(terrain(height=lambda x, y: 0.), inputs(asset)) == []


@pytest.mark.parametrize("kind,stype", [("open_channel", "circular_channel"), ("tunnel", "circular_tunnel"), ("aqueduct", "aqueduct_rectangular")])
def test_other_structure_types_are_not_scanned(kind, stype):
    asset = pipe(); asset.update(kind=kind, section_type=stype)
    assert detect_unsupported_ranges(TINModel(), inputs(asset)) == []


def test_missing_profiles_invalid_ranges_and_explicit_exposed_or_trenchless_keep_original_validation():
    for change in ("missing_profile", "range", "exposed", "trenchless"):
        asset = pipe()
        if change == "missing_profile": asset.pop("design_profile")
        if change == "range": asset["station_end"] = 11.
        if change == "exposed": asset["construction"]["installation_mode"] = "exposed"
        if change == "trenchless": asset["construction_method"] = "顶管"
        assert detect_unsupported_ranges(TINModel(), inputs(asset)) == []


@pytest.mark.parametrize("stype", ["rectangular_culvert", "arch_culvert"])
def test_closed_culvert_checks_real_bedding_footprint_including_interior_low_ground(stype):
    asset = pipe()
    asset.update(kind="culvert", section_type=stype)
    asset["section"] = {"inner_width": 2., "inner_height": 2., "wall_height": 2., "arch_angle_degrees": 180.,
        "wall_thickness": .2, "base_thickness": .2, "roof_thickness": .2}
    asset["construction"].update(bedding_thickness=.1, bedding_extension=.1)
    asset["design_profile"]["reference"] = "inner_invert"
    # The two outer footing edges are supported; the original interior TIN
    # vertex exposes the gap under the physical base, rather than its centre.
    tin = terrain(ys=(-4., -.1, 0., .1, 4.), height=lambda x, y: 9.5 if y == 0. else 10.)
    rows = detect_unsupported_ranges(tin, inputs(asset))
    assert len(rows) == 1
    assert rows[0]["length_m"] == 10.
    assert rows[0]["pipe_indices"] == []
    assert rows[0]["maximum_support_gap_m"] == pytest.approx(.2)


def test_exact_line_endpoints_on_the_original_tin_boundary_are_legal():
    tin = terrain(xs=(0., 10.), height=lambda x, y: 20.)
    assert detect_unsupported_ranges(tin, inputs(pipe())) == []


def test_short_interior_low_ground_under_closed_footing_is_not_missed():
    asset = pipe(); asset.update(kind="culvert", section_type="rectangular_culvert")
    asset["section"] = {"inner_width": 2., "inner_height": 2., "wall_thickness": .2,
        "base_thickness": .2, "roof_thickness": .2}
    asset["construction"].update(bedding_thickness=.1, bedding_extension=.1)
    asset["design_profile"]["reference"] = "inner_invert"
    tin = terrain(xs=(-1., 4.99, 5., 5.01, 11.), ys=(-4., 0., 4.),
        height=lambda x, y: 9.5 if x == 5. and y == 0. else 10.)
    rows = detect_unsupported_ranges(tin, inputs(asset))
    assert len(rows) == 1
    assert rows[0]["station_start"] == pytest.approx(4.996, abs=1e-6)
    assert rows[0]["station_end"] == pytest.approx(5.004, abs=1e-6)


def test_invalid_alignment_is_left_for_the_original_input_validation():
    assert detect_unsupported_ranges(TINModel(), inputs(pipe(), alignment={"elements": []})) == []


def test_flat_network_without_id_and_source_identity_route_keep_real_identity():
    data = inputs(pipe(), flat=True)
    data.pop("network_id")
    tin = terrain(height=lambda x, y: 0.)
    assert detect_unsupported_ranges(tin, data)[0]["network_id"] is None
    data["source_identity"] = "original-route"
    assert detect_unsupported_ranges(tin, data)[0]["network_id"] == "original-route"
