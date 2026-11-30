"""Adjacent route bands save as one editable exterior without inward end caps."""
from math import cos, sin

import pytest
from shapely.geometry import LineString, Polygon, box

from test_plan_opening_boundaries import (
    LAYERS, PRECISION_GRID, _add_asset, _assert_regularized_shape, _expected,
    _opening, _saved, _source,
)


def _set_route(source, route_id, asset_id=None):
    for records in (source["sections"], source["assets"], source["rows"],
                    source["inputs"]["network"]["assets"]):
        for record in records:
            if asset_id is None or record["asset_id"] == asset_id:
                record["route_id"] = route_id


def _joined(audit, saved, source_bands, interior_caps, *, joins=1):
    contours = _opening(audit, saved)
    assert len(contours) == len(LAYERS)
    opening = audit["plan"]["opening_boundaries"]
    for role in LAYERS:
        records = [record for record in contours if record["role"] == role]
        assert len(records) == 1, "Adjacent route objects must share one outer closed line"
        record = records[0]
        entity = saved.entitydb[record["handle"]]
        assert entity.dxftype() == "LWPOLYLINE" and entity.closed
        polygon = Polygon(list(entity.get_points("xy")))
        assert polygon.is_valid and polygon.area > 0
        assert polygon.equals(Polygon(record["world_xy"]))
        for band in source_bands:
            # Local fillets may trim corners but must preserve each source
            # band's core and keep the drawing adjustment bounded.
            original = _expected(band, role)
            assert original.difference(polygon.buffer(.4)).area < 1e-8
            assert original.buffer(-.4).difference(polygon).area < 1e-8
        for cap in interior_caps:
            assert polygon.boundary.intersection(cap).length < 2 * PRECISION_GRID, \
                "An end cap must not remain as a line pointing inside the outline"
        assert opening["join_patch_counts"][role] >= joins
        evidence = [item for item in opening["continuous_joins"] if item["role"] == role]
        assert len(evidence) >= joins
        for item in evidence:
            assert item["section_ids"] and item["asset_ids"]
            assert "route_id" in item
            assert item["station_start"] <= item["station_end"]
    return contours


def test_same_station_one_sided_tangents_leave_no_inward_end_cap(tmp_path):
    source = _source([0., 5., 5., 10.])
    start, incoming, outgoing, end = source["sections"]
    incoming["side"] = "left"
    outgoing["side"] = "right"
    outgoing["tangent"] = [cos(.002), sin(.002)]
    # A saved single asset needs no route_id to join its one-sided samples.
    source["sections"] = [outgoing, end, incoming, start]
    audit, saved = _saved(tmp_path / "one_sided_normal_join.dxf", source, envelopes_only=True)
    _joined(audit, saved, [[start, incoming], [outgoing, end]],
            [LineString([(5., -2.), (5., 1.)])])


def test_same_route_adjacent_asset_caps_bridge_a_small_coordinate_gap(tmp_path):
    source = _source([0., 5.])
    first = source["sections"][:]
    second = _source([5., 10.])["sections"]
    second[0]["center_xy"][0] += .002
    _add_asset(source, "B", second)
    _set_route(source, "route-main")
    audit, saved = _saved(tmp_path / "same_route_coordinate_gap.dxf", source, envelopes_only=True)
    contours = _joined(audit, saved, [first, second],
                       [LineString([(x, -2.), (x, 1.)]) for x in (5., 5.002)])
    for record in contours:
        assert record["asset_ids"] == ["A", "B"]
        expected = box(0., -3., 10., 2.) if record["role"] == "excavation" else box(0., -5., 10., 4.)
        _assert_regularized_shape(Polygon(record["world_xy"]), expected)


def test_short_middle_asset_is_absorbed_into_the_same_route_outer_line(tmp_path):
    source = _source([0., 4.])
    first = source["sections"][:]
    middle = _source([4., 6.])["sections"]
    middle[0]["center_xy"][0] += .002
    middle[-1]["center_xy"][0] -= .002
    last = _source([6., 10.])["sections"]
    _add_asset(source, "B", middle)
    _add_asset(source, "C", last)
    _set_route(source, "route-main")
    source["sections"].reverse()
    audit, saved = _saved(tmp_path / "short_middle_route_object.dxf", source, envelopes_only=True)
    contours = _joined(audit, saved, [first, middle, last],
                       [LineString([(x, -2.), (x, 1.)]) for x in (4., 4.002, 5.998, 6.)], joins=2)
    for record in contours:
        assert record["asset_ids"] == ["A", "B", "C"]
        assert set(record["source_section_ids"]) == {s["section_id"] for s in source["sections"]}
        expected = box(0., -3., 10., 2.) if record["role"] == "excavation" else box(0., -5., 10., 4.)
        _assert_regularized_shape(Polygon(record["world_xy"]), expected)


def test_turning_one_sided_caps_are_inside_one_closed_outer_line(tmp_path):
    source = _source([0., 5., 5., 10.])
    start, incoming, outgoing, end = source["sections"]
    incoming["side"] = "left"
    outgoing["side"] = "right"
    for section, center in ((outgoing, [5., 0.]), (end, [5., 5.])):
        section["center_xy"] = center
        section["tangent"] = [0., 1.]
    _set_route(source, "route-turn")
    audit, saved = _saved(tmp_path / "turning_cap_join.dxf", source, envelopes_only=True)
    _joined(audit, saved, [[start, incoming], [outgoing, end]],
            [LineString([(5., -2.), (5., 1.)]), LineString([(3.5, 0.), (7.5, 0.)])])


@pytest.mark.parametrize("disconnection", ["different_routes", "explicit_coverage_gap"])
def test_join_patches_preserve_explicit_route_or_coverage_separation(tmp_path, disconnection):
    if disconnection == "different_routes":
        source = _source([0., 5.])
        second = _source([5., 10.])["sections"]
        second[0]["center_xy"][0] += .002
        _add_asset(source, "B", second)
        _set_route(source, "route-first", "A")
        _set_route(source, "route-second", "B")
    else:
        # Even a declared coverage break smaller than the station join
        # tolerance must not be silently repaired as a coordinate seam.
        source = _source([0., 5., 5.000005, 10.])
        source["sections"][2]["center_xy"][0] = 5.002
        _set_route(source, "route-main")
        source["segments"] = [
            {"asset_id": "A", "station_start": 0., "station_end": 5.},
            {"asset_id": "A", "station_start": 5.000005, "station_end": 10.},
        ]
    audit, saved = _saved(tmp_path / f"preserve_{disconnection}.dxf", source, envelopes_only=True)
    contours = _opening(audit, saved)
    opening = audit["plan"]["opening_boundaries"]
    for role in LAYERS:
        records = [record for record in contours if record["role"] == role]
        assert len(records) == 2
        polygons = [Polygon(record["world_xy"]) for record in records]
        assert all(polygon.is_valid and polygon.area > 0 for polygon in polygons)
        assert polygons[0].distance(polygons[1]) == pytest.approx(.002, abs=2 * PRECISION_GRID)
        assert opening["join_patch_counts"][role] == 0
        assert not [item for item in opening["continuous_joins"] if item["role"] == role]
