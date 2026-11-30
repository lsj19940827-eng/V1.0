"""Outer contours remove local spikes and use single straight corner chamfers."""
from copy import deepcopy

import numpy as np
import pytest
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Polygon, box

from test_plan_opening_boundaries import (
    LAYERS, _add_asset, _assert_regularized_shape, _opening, _role, _saved, _source,
)
from test_plan_envelope_route_joins import _set_route


def _regularized(source):
    from 土石方计算.io.workbench_drawings import _regularize_plan_envelope

    before = source.wkb
    result, audit = _regularize_plan_envelope(source)
    assert source.wkb == before
    assert isinstance(result, Polygon) and result.is_valid
    assert not result.is_empty and result.area > 0
    assert result.exterior.is_simple and not result.interiors
    assert audit["topology_preserved"] is True
    assert 0 <= audit["cleanup_radius_m"] <= .1
    assert audit["rounding_radius_m"] == 0
    assert 0 <= audit["bevel_distance_m"] <= .25
    assert 0 <= audit["simplify_tolerance_m"] <= .005
    assert audit["vertices_before"] == len(source.exterior.coords) - 1
    assert audit["vertices_after"] == len(result.exterior.coords) - 1
    assert audit["added_area_m2"] == pytest.approx(result.difference(source).area, abs=1e-6)
    assert audit["removed_area_m2"] == pytest.approx(source.difference(result).area, abs=1e-6)
    return result, audit


def _corner_angles(polygon):
    points = np.asarray(polygon.exterior.coords[:-1])
    first = np.roll(points, 1, axis=0) - points
    last = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(first, axis=1) * np.linalg.norm(last, axis=1)
    return np.degrees(np.arccos(np.clip(np.sum(first * last, axis=1) / lengths, -1., 1.)))


@pytest.mark.parametrize("mouth", [.002, .1])
@pytest.mark.parametrize("origin", [(0., 0.), (436000., 3042900.)])
def test_deep_narrow_inward_slit_is_removed_without_retaining_an_internal_hairline(mouth, origin):
    low, high = 10. - mouth / 2., 10. + mouth / 2.
    # A valid single polygon can still contain an eight-metre interior slit.
    source = Polygon([(0., 0.), (20., 0.), (20., 10.), (high, 10.),
                      (10., 2.), (low, 10.), (0., 10.)])
    source = translate(source, *origin)
    ideal = translate(box(0., 0., 20., 10.), *origin)
    result, audit = _regularized(source)
    _assert_regularized_shape(result, ideal, tolerance=.3)
    center_of_old_slit = translate(LineString([(10., 3.), (10., 9.)]), *origin)
    assert result.boundary.distance(center_of_old_slit) > .5
    assert audit["added_area_m2"] > .25 * mouth


@pytest.mark.parametrize("origin", [(0., 0.), (436000., 3042900.)])
def test_long_outward_needle_is_pruned_instead_of_merely_rounding_its_tip(origin):
    source = Polygon([(0., 0.), (20., 0.), (20., 10.), (10.001, 10.),
                      (10., 18.), (9.999, 10.), (0., 10.)])
    result, audit = _regularized(translate(source, *origin))
    _assert_regularized_shape(result, translate(box(0., 0., 20., 10.), *origin), tolerance=.3)
    assert result.bounds[3] < origin[1] + 10.3
    assert audit["removed_area_m2"] > .005


def test_real_triangle_endpoint_is_chamfered_without_pruning_the_triangle():
    source = Polygon([(0., 0.), (20., 0.), (0., 12.)])
    assert min(_corner_angles(source)) < 35.
    result, audit = _regularized(source)
    # A true tapered endpoint has no returning shoulder. Only its small corner
    # chamfer may change; it must not be mistaken for an attached spike.
    minimum_angle = np.deg2rad(min(_corner_angles(source)))
    half_angle_sine = np.sin(minimum_angle / 2.)
    tip_allowance = audit["bevel_distance_m"] * (1. / half_angle_sine - half_angle_sine)
    _assert_regularized_shape(result, source, tolerance=max(.4, tip_allowance + .02))
    assert source.buffer(-.4).difference(result.buffer(1e-8)).area < 1e-7
    assert min(_corner_angles(result)) > 70., "A small corner must use one straight chamfer"
    assert 3 <= len(result.exterior.coords) - 1 <= 6
    assert audit["bevel_distance_m"] > 0
    assert audit["acute_corners_before"] > audit["acute_corners_after"]
    assert result.area > .98 * source.area


@pytest.mark.parametrize("width", [.002, .02, .2])
def test_real_narrow_long_fill_band_survives_adaptive_chamfering(width):
    source = box(0., 0., 20., width)
    result, audit = _regularized(source)
    assert result.area > .9 * source.area
    assert result.covers(LineString([(1., width / 2.), (19., width / 2.)]))
    assert result.bounds[2] - result.bounds[0] > 19.9
    assert audit["bevel_distance_m"] <= .1 * (2. * source.area / source.length) + 1e-9


def test_thin_neck_between_broad_areas_is_not_split_by_corner_chamfering():
    source = box(0., 0., 4., 4.).union(box(6., 0., 10., 4.)).union(box(4., 1.99, 6., 2.01))
    result, audit = _regularized(source)
    assert result.covers(LineString([(2., 2.), (8., 2.)]))
    assert result.area > .9 * source.area
    assert audit["topology_preserved"] is True


def test_seam_cleanup_retries_when_a_tight_return_creates_an_extra_polygon():
    source = Polygon([(0.700, 0.636), (0.700, 0.286), (0.728, 0.286),
                      (0.700, 0.223), (0.510, -10.), (-10., -10.)])

    result, audit = _regularized(source)

    assert audit["cleanup_retries"] >= 1
    assert audit["cleanup_radius_m"] < .1
    assert result.covers(source.buffer(-.5))
    assert result.area > .99 * source.area


def test_rectangle_corners_have_only_two_endpoints_and_one_straight_chamfer():
    result, _ = _regularized(box(0., 0., 20., 10.))
    points = np.asarray(result.exterior.coords[:-1])
    assert 4 <= len(points) <= 8, "A rectangle must not contain sampled circular fillets"
    for x, y in ((0., 0.), (20., 0.), (20., 10.), (0., 10.)):
        near_corner = points[np.linalg.norm(points - [x, y], axis=1) < .6]
        assert len(near_corner) <= 2, "Only the chamfer's two endpoints belong at a corner"


@pytest.mark.parametrize("variant", ["original", "cycled", "rotated_survey"])
def test_reentrant_l_corner_has_one_chord_instead_of_stacked_short_bevels(variant):
    source = Polygon([(0., 0.), (20., 0.), (20., 10.), (10., 10.),
                      (10., 20.), (0., 20.)])
    corner = np.asarray([10., 10.])
    if variant == "rotated_survey":
        from shapely.geometry import Point

        transformed = translate(rotate(Point(corner), 37., origin=(0., 0.)),
                                436000., 3042900.)
        corner = np.asarray(transformed.coords[0])
    result, _ = _regularized(_transform_ring(source, variant))
    points = np.asarray(result.exterior.coords[:-1])
    near_corner = points[np.linalg.norm(points - corner, axis=1) < .6]
    assert 1 <= len(near_corner) <= 2, \
        "A reentrant corner must not retain the buffer's three/four-point short chain"
    _assert_regularized_shape(result, _transform_ring(source, variant), tolerance=.3)


@pytest.mark.parametrize("detail", ["small_step", "small_turn"])
def test_straightening_does_not_delete_surviving_original_small_bends(detail):
    from 土石方计算.io.workbench_drawings import _straighten_plan_envelope_bevels

    top = ([(10.4, 10.), (10.4, 10.1), (10., 10.1)] if detail == "small_step"
           else [(10.4, 10.), (10.2, 10.08), (10., 10.05)])
    height = top[-1][1]
    source = Polygon([(0., 0.), (20., 0.), (20., 10.), *top, (0., height)])
    before = source.wkb
    result, _ = _straighten_plan_envelope_bevels(source, source,
                                               chain_limit=.7, deviation_limit=.125)
    assert source.wkb == before
    assert result.equals_exact(source, 1e-10), \
        "Short original steps/turns must survive; only artificial bevel chains may be straightened"


def _transform_ring(polygon, variant):
    if variant == "rotated_survey":
        polygon = translate(rotate(polygon, 37., origin=(0., 0.)), 436000., 3042900.)
    coordinates = list(polygon.exterior.coords[:-1])
    if variant in ("cycled", "rotated_survey"):
        coordinates = coordinates[3:] + coordinates[:3]
    if variant in ("reversed", "rotated_survey"):
        coordinates.reverse()
    return Polygon(coordinates)


@pytest.mark.parametrize("direction", ["outward", "inward"])
@pytest.mark.parametrize("variant", ["original", "cycled", "reversed", "rotated_survey"])
def test_metre_wide_returning_spike_is_replaced_by_its_two_shoulder_points(direction, variant):
    # A 4 m-wide root is much larger than the old 0.25 m opening radius. Merely
    # rounding the eight-metre spike tip leaves the user's reported defect.
    tip_y = 38. if direction == "outward" else 22.
    source = Polygon([(0., 0.), (40., 0.), (40., 30.), (22., 30.),
                      (20., tip_y), (18., 30.), (0., 30.)])
    ideal = box(0., 0., 40., 30.)
    probe = LineString([(20., 31.), (20., 37.)] if direction == "outward"
                       else [(20., 23.), (20., 29.)])
    if variant == "rotated_survey":
        probe = translate(rotate(probe, 37., origin=(0., 0.)), 436000., 3042900.)
    result, audit = _regularized(_transform_ring(source, variant))
    _assert_regularized_shape(result, _transform_ring(ideal, variant), tolerance=.3)
    assert result.boundary.distance(probe) > .5
    area_key = "removed_area_m2" if direction == "outward" else "added_area_m2"
    assert audit[area_key] > 15.
    assert "spike_pruning" in audit


@pytest.mark.parametrize("variant", ["original", "cycled", "rotated_survey"])
def test_returning_spike_with_one_convex_shoulder_uses_the_red_line_chord(variant):
    # The shoulders need not both be reentrant. This mirrors the screenshot's
    # kink at one end and a nearly continuous incoming edge at the other end.
    source = Polygon([(0., 0.), (20., 0.), (20., 10.), (10., 10.),
                      (18., 16.), (8., 12.), (0., 8.)])
    ideal = Polygon([(0., 0.), (20., 0.), (20., 10.), (10., 10.),
                     (8., 12.), (0., 8.)])
    result, audit = _regularized(_transform_ring(source, variant))
    _assert_regularized_shape(result, _transform_ring(ideal, variant), tolerance=.3)
    assert audit["removed_area_m2"] > 13.


def test_real_width_step_and_rectangular_extension_are_preserved():
    source = box(0., 0., 20., 10.).union(box(20., 3., 30., 7.))
    result, _ = _regularized(source)
    _assert_regularized_shape(result, source, tolerance=.3)
    assert result.covers(box(20.3, 3.3, 29.7, 6.7))
    assert result.bounds[2] > 29.7


def test_slender_body_still_closes_a_slit_with_a_sixteen_centimetre_mouth():
    # The long, 0.8 m-wide body has 2A/P about 0.71 m. A tenth of
    # that width cannot heal this 0.16 m mouth; the crack is 1.5 m deep.
    source = Polygon([(0., 0.), (20., 0.), (20., .32), (18.5, .4),
                      (20., .48), (20., .8), (0., .8)])
    result, audit = _regularized(source)
    assert .65 < 2. * source.area / source.length < .8
    _assert_regularized_shape(result, box(0., 0., 20., .8), tolerance=.15)
    old_slit_center = LineString([(18.6, .4), (19.7, .4)])
    assert result.boundary.distance(old_slit_center) > .2
    assert audit["cleanup_radius_m"] >= .08


@pytest.mark.parametrize("station_span", [.00001, .00005])
def test_nearly_zero_station_projection_slivers_are_omitted_with_audit_only(tmp_path, station_span):
    source = _source([0., station_span])
    # The crossbar is metres long, but longitudinal coverage is only microns.
    # Independent section quantities remain untouched even when this DXF
    # projection cannot provide a meaningful visible perimeter.
    source.update(excavation_volume=230., embankment_volume=414.)
    before = deepcopy(source)
    audit, saved = _saved(tmp_path / "degenerate_projection.dxf", source, envelopes_only=True)
    assert source == before
    assert _opening(audit, saved) == []
    omitted = audit["plan"]["opening_boundaries"]["degenerate_projection_slivers"]
    assert len(omitted) == 3
    assert {record["role"] for record in omitted} == set(LAYERS)
    assert all(record["characteristic_width_m"] < .001 for record in omitted)
    assert all(record["station_span_m"] <= .0001 for record in omitted)
    assert all(record["source_section_ids"] and record["world_xy"] for record in omitted)
    assert all("drawing_only" in record["reason"] for record in omitted)


def test_real_submillimetre_band_with_long_station_coverage_is_preserved(tmp_path):
    source = _source([0., 20.])
    for section in source["sections"]:
        for role in ("excavation", "embankment"):
            _role(section, role, -.00025, .00025)
    before = deepcopy(source)
    audit, saved = _saved(tmp_path / "real_thin_band.dxf", source, envelopes_only=True)
    assert source == before
    contours = _opening(audit, saved)
    assert len(contours) == 3
    assert audit["plan"]["opening_boundaries"]["degenerate_projection_slivers"] == []
    for record in contours:
        polygon = Polygon(record["world_xy"])
        assert polygon.area > .009
        assert polygon.covers(LineString([(1., 0.), (19., 0.)]))
        assert record["station_end"] - record["station_start"] == 20.


def test_short_station_metadata_alone_does_not_hide_a_broad_footprint(tmp_path):
    source = _source([0., .00001])
    source["sections"][-1]["center_xy"] = [5., 0.]
    audit, saved = _saved(tmp_path / "short_station_broad_footprint.dxf", source, envelopes_only=True)
    assert len(_opening(audit, saved)) == 3
    assert audit["plan"]["opening_boundaries"]["degenerate_projection_slivers"] == []
    assert all(Polygon(record["world_xy"]).area > 20.
               for record in audit["plan"]["opening_boundaries"]["contours"])


def test_three_roles_default_to_regularized_continuous_exteriors_after_dxf_reopen(tmp_path):
    source = _source([0., 4.])
    middle = _source([4., 6.])["sections"]
    middle[0]["center_xy"][0] += .002
    middle[-1]["center_xy"][0] -= .002
    last = _source([6., 10.])["sections"]
    _add_asset(source, "B", middle)
    _add_asset(source, "C", last)
    _set_route(source, "continuous-main")
    before = deepcopy(source)
    audit, saved = _saved(tmp_path / "all_roles_regularized.dxf", source, envelopes_only=True)
    contours = _opening(audit, saved)
    assert source == before
    for role in LAYERS:
        records = [record for record in contours if record["role"] == role]
        assert len(records) == 1
        polygon = Polygon(records[0]["world_xy"])
        expected = box(0., -3., 10., 2.) if role == "excavation" else box(0., -5., 10., 4.)
        _assert_regularized_shape(polygon, expected)
        assert 4 <= len(polygon.exterior.coords) - 1 <= 8, \
            "Every role must use single straight chamfers without sampled circular fillets"
        assert saved.entitydb[records[0]["handle"]].closed
        assert polygon.boundary.distance(LineString([(4., -1.), (6., -1.)])) > 1.


def test_smoothing_does_not_bridge_an_explicit_millimetre_coverage_gap(tmp_path):
    source = _source([0., 5., 5.000005, 10.])
    source["sections"][2]["center_xy"][0] = 5.002
    _set_route(source, "continuous-route-with-explicit-break")
    source["segments"] = [
        {"asset_id": "A", "station_start": 0., "station_end": 5.},
        {"asset_id": "A", "station_start": 5.000005, "station_end": 10.},
    ]
    audit, saved = _saved(tmp_path / "real_coverage_gap.dxf", source, envelopes_only=True)
    for role in LAYERS:
        records = [record for record in _opening(audit, saved) if record["role"] == role]
        assert len(records) == 2
        outlines = [Polygon(record["world_xy"]) for record in records]
        assert outlines[0].disjoint(outlines[1])
        assert outlines[0].distance(outlines[1]) >= .0019
