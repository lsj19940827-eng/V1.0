"""Plan earthwork boundaries survive DXF save/reopen as editable closed areas."""
from copy import deepcopy

import ezdxf
import numpy as np
import pytest
from shapely import make_valid, set_precision
from shapely.geometry import LineString, MultiPolygon, Polygon, box, mapping
from shapely.ops import unary_union

from test_section_workbench_drawings import payload
from test_section_workbench_ui import ui
from 土石方计算.io.workbench_drawings import save_dxf


SOURCE_ROLES = ("excavation", "embankment")
LAYERS = {"excavation": "开挖开口线", "embankment": "填筑边界线", "combined": "挖填联合包络线"}
PRECISION_GRID = 1e-5
SHAPE_TOLERANCE_M = .4


def _assert_regularized_shape(polygon, expected, *, tolerance=SHAPE_TOLERANCE_M):
    """Keep the footprint and its core while permitting deliberate corner fillets.

    Exact perimeter/area equality would forbid removing needle cracks and
    rounding sharp corners. These checks instead bound the drawing adjustment
    and reject an interior line that reaches into the expected footprint core.
    """
    assert polygon.is_valid and polygon.area > 0
    assert polygon.exterior.is_simple and not polygon.interiors
    assert expected.difference(polygon.buffer(tolerance)).area < 1e-7
    assert polygon.difference(expected.buffer(tolerance)).area < 1e-7
    core = expected.buffer(-tolerance)
    assert core.difference(polygon.buffer(2 * PRECISION_GRID)).area < 1e-7
    assert polygon.boundary.intersection(core).length < 1e-7
    assert polygon.area > .5 * expected.area


def test_local_cell_repairs_do_not_emit_degenerate_subnanometre_area_rings():
    from 土石方计算.io.workbench_drawings import _simple_plan_boundary_rings
    points=np.array([[433484.65420318727,3040494.7417134033],
                     [433484.6112154403,3040494.829853116],
                     [433484.65420319256,3040494.7417134047]])
    assert Polygon(points).is_valid and Polygon(points).area<1e-9
    assert list(_simple_plan_boundary_rings(points))==[]


def _role(section, role, left, right):
    geometry = box(left, 7.7, right, 10.)
    section["roles"][role] = {"area": geometry.area, "geometry": mapping(geometry)}


def _source(stations, *, origin=(0., 0.), tangent=(1., 0.)):
    source = payload()
    sample = source["sections"][0]
    source["sections"] = []
    for index, station in enumerate(stations):
        section = deepcopy(sample)
        section.update(section_id=f"A{index}", station=float(station),
                       center_xy=(np.asarray(origin) + station * np.asarray(tangent)).tolist(),
                       tangent=list(tangent))
        _role(section, "excavation", -2., 3.)
        _role(section, "embankment", -4., 5.)
        source["sections"].append(section)
    return source


def _expected(sections, role):
    """Project each section's outermost limits, ignoring internal transverse gaps."""
    from shapely.geometry import shape
    left, right = [], []
    for section in sections:
        shapes = [shape(section["roles"][item]["geometry"])
                  for item in (SOURCE_ROLES if role == "combined" else (role,))]
        bounds = [geometry.bounds for geometry in shapes if not geometry.is_empty]
        assert bounds, "Expected envelope must not bridge a truly empty source station"
        tangent = np.asarray(section["tangent"])
        normal = np.array([tangent[1], -tangent[0]])
        center = np.asarray(section["center_xy"])
        left.append(center + min(item[0] for item in bounds) * normal)
        right.append(center + max(item[2] for item in bounds) * normal)
    return set_precision(make_valid(Polygon([*left, *reversed(right)])), PRECISION_GRID)


def _polygon_parts(geometry):
    if isinstance(geometry, Polygon):
        return [geometry] if not geometry.is_empty else []
    return [part for child in getattr(geometry, "geoms", ()) for part in _polygon_parts(child)]


def _expected_exteriors(fragments):
    """Only the union's exterior rings are exported; no cell seams or hole rings."""
    region = unary_union([set_precision(part, PRECISION_GRID)
                          for fragment in fragments for part in _polygon_parts(make_valid(fragment))])
    # Filling holes can cover a formerly disconnected interior island. Union
    # the filled shells once more so it cannot survive as an internal outline.
    region = unary_union([Polygon(part.exterior) for part in _polygon_parts(region)])
    return [Polygon(part.exterior) for part in _polygon_parts(region)]


def _adjacent_fragments(sections, role):
    """Project each simple adjacent band independently of the export's run grouping."""
    return [_expected([first, last], role) for first, last in zip(sections, sections[1:])]


def _add_asset(source, asset_id, sections):
    asset = deepcopy(source["assets"][0])
    asset.update(asset_id=asset_id, name=f"对象{asset_id}")
    # The fixture's lists may share the same asset object, but are separate lists.
    for assets in (source["assets"], source["rows"], source["inputs"]["network"]["assets"]):
        assets.append(deepcopy(asset))
    for index, section in enumerate(sections):
        section.update(asset_id=asset_id, section_id=f"{asset_id}{index}")
    source["sections"].extend(sections)


def _saved(path, source, **kwargs):
    before = deepcopy(source)
    audit = save_dxf(source, path, include_profile=False, **kwargs)
    saved = ezdxf.readfile(path)
    assert source == before, "Export must not rewrite saved quantities or source sections"
    assert not saved.audit().errors
    return audit, saved


def _opening(audit, saved):
    opening = audit["plan"]["opening_boundaries"]
    assert opening["saved_closed_polylines_verified"] is True
    assert opening["precision_grid_m"] == PRECISION_GRID
    assert opening["quantity_snapshot_unchanged"] is True
    contours = opening["contours"]
    for role, layer in LAYERS.items():
        entities = list(saved.modelspace().query(f'LWPOLYLINE[layer=="{layer}"]'))
        records = [record for record in contours if record["role"] == role]
        assert {entity.dxf.handle for entity in entities} == {record["handle"] for record in records}
        assert opening[f"{role}_polyline_count"] == len(entities)
    return contours


def _assert_boundary(audit, saved, record, expected):
    entity = saved.entitydb[record["handle"]]
    assert entity.dxftype() == "LWPOLYLINE"
    assert entity.dxf.layer == LAYERS[record["role"]]
    assert entity.closed and entity.dxf.flags & 1
    assert entity.get_xdata("QX_DRAWING_VIEW")[0].value == audit["plan"]["view_id"]
    points = np.asarray(list(entity.get_points("xy")), dtype=float)
    world = points - audit["plan"]["model_xy_origin"] + audit["plan"]["world_xy_origin"]
    assert world == pytest.approx(np.asarray(record["world_xy"]), abs=1e-8, rel=0)
    polygon = Polygon(world)
    _assert_regularized_shape(polygon, expected)
    return polygon


def _assert_saved_exteriors(audit, saved, records, fragments):
    expected = _expected_exteriors(fragments)
    assert len(records) == len(expected), "Export one closed line per connected outer envelope"
    remaining = list(expected)
    result = []
    for record in records:
        outline = Polygon(record["world_xy"])
        match = min(remaining, key=lambda candidate: outline.symmetric_difference(candidate).area)
        result.append(_assert_boundary(audit, saved, record, match))
        remaining.remove(match)
    return result


def test_excavation_and_embankment_export_exact_world_closed_polylines(tmp_path):
    source = _source([0., 5., 10.], origin=(523000., 3456000.), tangent=(.6, .8))
    for index, section in enumerate(source["sections"]):
        _role(section, "excavation", -2. - index, 3. + index / 2.)
        _role(section, "embankment", -4. - index / 2., 5. + index)
    audit, saved = _saved(tmp_path / "closed_boundaries.dxf", source)
    contours = _opening(audit, saved)
    assert len(contours) == 3
    for record in contours:
        assert record["asset_id"] == "A"
        assert (record["station_start"], record["station_end"]) == (0., 10.)
        _assert_boundary(audit, saved, record, _expected(source["sections"], record["role"]))


def test_envelopes_only_export_contains_three_world_coordinate_closed_polylines(tmp_path):
    source = _source([0., 5., 10.], origin=(523000., 3456000.), tangent=(.6, .8))
    audit, saved = _saved(tmp_path / "world_envelopes_only.dxf", source, envelopes_only=True)
    assert audit["envelopes_only"] is True
    assert audit["world_coordinates_unchanged"] is True
    assert audit["plan"]["world_xy_origin"] == [0., 0.]
    assert audit["plan"]["model_xy_origin"] == [0., 0.]
    contours = _opening(audit, saved)
    entities = list(saved.modelspace())
    assert len(contours) == len(entities) == 3
    assert {entity.dxf.layer for entity in entities} == set(LAYERS.values())
    assert all(entity.dxftype() == "LWPOLYLINE" and entity.closed for entity in entities)
    assert all(len(layout) == 0 for layout in saved.layouts if layout.name != "Model")
    for record in contours:
        entity = saved.entitydb[record["handle"]]
        world = np.asarray(list(entity.get_points("xy")))
        assert world == pytest.approx(np.asarray(record["world_xy"]), abs=1e-8, rel=0)
        expected = _expected(source["sections"], record["role"])
        _assert_regularized_shape(Polygon(world), expected)


def test_empty_role_sections_split_boundaries_without_bridging_missing_ranges(tmp_path):
    source = _source([0., 5., 10., 15., 20., 25., 30.])
    empty = mapping(Polygon())
    for index in (3,):
        source["sections"][index]["roles"]["excavation"] = {"area": 0., "geometry": empty}
    for index in (2, 3, 4):
        source["sections"][index]["roles"]["embankment"] = {"area": 0., "geometry": empty}
    audit, saved = _saved(tmp_path / "missing_ranges.dxf", source)
    contours = _opening(audit, saved)
    expected_groups = {"excavation": [(0, 2), (4, 6)], "embankment": [(0, 1), (5, 6)]}
    assert len(contours) == 6
    for role, ranges in expected_groups.items():
        records = sorted((c for c in contours if c["role"] == role), key=lambda c: c["station_start"])
        assert len(records) == 2
        for record, (first, last) in zip(records, ranges):
            sections = source["sections"][first:last + 1]
            assert (record["station_start"], record["station_end"]) == (sections[0]["station"], sections[-1]["station"])
            _assert_boundary(audit, saved, record, _expected(sections, role))
    combined = [record for record in contours if record["role"] == "combined"]
    fragments = [_expected(source["sections"][:3], "combined"),
                 _expected(source["sections"][4:], "combined")]
    _assert_saved_exteriors(audit, saved, combined, fragments)


def test_overlapping_assets_merge_into_one_exterior_per_role_without_internal_seams(tmp_path):
    source = _source([0., 5., 10.])
    sections_a = source["sections"][:]
    sections_b = deepcopy(source["sections"])
    for section in sections_b:
        section["center_xy"][0] += 5.
    _add_asset(source, "B", sections_b)
    # Interleaving prevents an implementation from relying on input grouping.
    source["sections"] = [item for pair in zip(sections_a, sections_b) for item in pair]
    audit, saved = _saved(tmp_path / "overlapping_assets_envelope.dxf", source)
    contours = _opening(audit, saved)
    assert len(contours) == 3
    for record in contours:
        role = record["role"]
        assert record["asset_ids"] == ["A", "B"]
        assert record["asset_id"].startswith(f"envelope:{role}:")
        assert set(record["source_section_ids"]) == {s["section_id"] for s in source["sections"]}
        assert record["station_ranges"] == [
            {"asset_id": "A", "station_start": 0., "station_end": 10.},
            {"asset_id": "B", "station_start": 0., "station_end": 10.},
        ]
        _assert_saved_exteriors(audit, saved, [record],
                               [_expected(sections_a, role), _expected(sections_b, role)])


def test_same_station_width_step_merges_outer_envelope_and_removes_shared_end_cap(tmp_path):
    source = _source([0., 5., 5., 10.])
    start, left, right, end = source["sections"]
    left["side"] = "left"
    right["side"] = "right"
    for role in SOURCE_ROLES:
        _role(start, role, -1., 2.)
        _role(left, role, -1., 2.)
        _role(right, role, -3., 4.)
        _role(end, role, -3., 4.)
    source["sections"] = [right, end, left, start]
    audit, saved = _saved(tmp_path / "same_station_step.dxf", source)
    contours = _opening(audit, saved)
    assert len(contours) == 3
    for role in LAYERS:
        records = [c for c in contours if c["role"] == role]
        assert len(records) == 1
        assert (records[0]["station_start"], records[0]["station_end"]) == (0., 10.)
        polygons = _assert_saved_exteriors(audit, saved, records,
                                           [_expected([start, left], role), _expected([right, end], role)])
        internal_cap = LineString([(5., -2.), (5., 1.)])
        assert polygons[0].boundary.intersection(internal_cap).length < 1e-7


def test_identical_left_right_samples_do_not_split_a_continuous_boundary(tmp_path):
    source = _source([0., 5., 5., 10.])
    source["sections"][1]["side"] = "left"
    source["sections"][2]["side"] = "right"
    source["sections"] = [source["sections"][2], source["sections"][3], source["sections"][0], source["sections"][1]]
    audit, saved = _saved(tmp_path / "identical_same_station.dxf", source)
    contours = _opening(audit, saved)
    assert len(contours) == 3
    sections = sorted(source["sections"], key=lambda s: (s["station"], s.get("side", "")))
    for record in contours:
        assert (record["station_start"], record["station_end"]) == (0., 10.)
        _assert_boundary(audit, saved, record, _expected(sections, record["role"]))


def test_turning_many_adjacent_cells_export_only_the_outer_envelope(tmp_path):
    cell_count = 40
    stations = np.linspace(0., 50., cell_count + 1)
    angles = np.linspace(0., np.deg2rad(140.), cell_count + 1)
    widths = [.8 + (index % 4) * .2 for index in range(cell_count)]
    source = _source([0., 1.])
    template = source["sections"][0]
    source["sections"] = []
    incoming, outgoing = {}, {}
    for index, (station, angle) in enumerate(zip(stations, angles)):
        for side, width in (("left", widths[max(0, index - 1)]),
                            ("right", widths[min(index, cell_count - 1)])):
            if (index == 0 and side == "left") or (index == cell_count and side == "right"):
                continue
            section = deepcopy(template)
            section.update(section_id=f"turn{index}:{side}", station=float(station), side=side,
                           center_xy=[20. * np.sin(angle), 20. * (1. - np.cos(angle))],
                           tangent=[np.cos(angle), np.sin(angle)])
            for role in SOURCE_ROLES:
                _role(section, role, -width, width)
            (incoming if side == "left" else outgoing)[index] = section
            source["sections"].append(section)
    # Scrambling must not affect which adjacent one-sided samples are connected.
    source["sections"].reverse()
    audit, saved = _saved(tmp_path / "turning_outer_envelope.dxf", source)
    contours = _opening(audit, saved)
    assert len(contours) == 3
    for role in LAYERS:
        records = [record for record in contours if record["role"] == role]
        fragments = [_expected([outgoing[index], incoming[index + 1]], role)
                     for index in range(cell_count)]
        assert len(records) == 1, "Adjacent route cells must form one closed outer line"
        record = records[0]
        entity = saved.entitydb[record["handle"]]
        assert entity.dxftype() == "LWPOLYLINE" and entity.closed
        world = (np.asarray(list(entity.get_points("xy")), dtype=float)
                 - audit["plan"]["model_xy_origin"] + audit["plan"]["world_xy_origin"])
        assert world == pytest.approx(np.asarray(record["world_xy"]), abs=1e-8, rel=0)
        outline = Polygon(world)
        assert outline.is_valid and outline.area > 0 and not outline.interiors
        original = unary_union(fragments)
        # Corner fillets may trim the exterior width steps; the band cores
        # and route continuity must survive within the drawing tolerance.
        _assert_regularized_shape(outline, original)
        for index in range(1, cell_count):
            section = incoming[index]
            tangent = np.asarray(section["tangent"])
            normal = np.array([tangent[1], -tangent[0]])
            center = np.asarray(section["center_xy"])
            half_width = .75 * min(widths[index - 1], widths[index])
            internal_cap = LineString([center - half_width * normal, center + half_width * normal])
            assert outline.boundary.distance(internal_cap) > 2 * PRECISION_GRID, \
                "A near-parallel cap seam must not remain inside the envelope"
        assert audit["plan"]["opening_boundaries"]["source_fragment_counts"][role] >= cell_count
        assert set(records[0]["source_section_ids"]) == {s["section_id"] for s in source["sections"]}


def test_union_discards_hole_rings_and_islands_inside_the_outer_envelope(tmp_path):
    source = _source([0., 20.], origin=(-10., 9.))
    for section in source["sections"]:
        for role in SOURCE_ROLES:
            _role(section, role, -1., 1.)
    for asset_id, stations, origin, tangent in (
        ("B", [0., 20.], (-10., -9.), (1., 0.)),
        ("C", [0., 20.], (-9., -10.), (0., 1.)),
        ("D", [0., 20.], (9., -10.), (0., 1.)),
        ("E", [0., 2.], (-1., 0.), (1., 0.)),
    ):
        sections = _source(stations, origin=origin, tangent=tangent)["sections"]
        for section in sections:
            for role in SOURCE_ROLES:
                _role(section, role, -1., 1.)
        _add_asset(source, asset_id, sections)
    fragments = [box(-10., 8., 10., 10.), box(-10., -10., 10., -8.),
                 box(-10., -10., -8., 10.), box(8., -10., 10., 10.), box(-1., -1., 1., 1.)]
    region = unary_union(fragments)
    assert len(_polygon_parts(region)) == 2
    assert sum(len(part.interiors) for part in _polygon_parts(region)) == 1
    audit, saved = _saved(tmp_path / "outer_ring_and_interior_island.dxf", source)
    contours = _opening(audit, saved)
    assert len(contours) == 3
    for role in LAYERS:
        records = [record for record in contours if record["role"] == role]
        assert records[0]["asset_ids"] == ["A", "B", "C", "D", "E"]
        polygons = _assert_saved_exteriors(audit, saved, records, fragments)
        _assert_regularized_shape(polygons[0], box(-10., -10., 10., 10.))
    omitted = audit["plan"]["opening_boundaries"]["interior_rings_omitted"]
    assert omitted >= 3


def test_roles_remain_separate_and_global_envelope_does_not_change_independent_quantities(tmp_path):
    from 土石方计算.io.workbench_drawings import _plan_opening_envelopes

    source = _source([0., 5., 10.])
    duplicate_sections = deepcopy(source["sections"])
    _add_asset(source, "B", duplicate_sections)
    source["inputs"]["accuracy"] = {"overlap_policy": "independent_sections"}
    source.update(excavation_volume=230., backfill_volume=120., embankment_volume=414., total_fill_volume=534.)
    source["quantity_basis"] = {"label": "各断面完整面积分别计量"}
    before = deepcopy(source)
    envelopes = _plan_opening_envelopes(source)
    assert source == before
    audit, saved = _saved(tmp_path / "quantity_snapshot_unchanged.dxf", source)
    contours = _opening(audit, saved)
    assert source == before
    assert len(envelopes["contours"]) == len(contours) == 3
    for role in LAYERS:
        records = [record for record in contours if record["role"] == role]
        raw = [record for record in envelopes["contours"] if record["role"] == role]
        assert len(records) == len(raw) == 1
        assert Polygon(records[0]["world_xy"]).equals(Polygon(raw[0]["world_xy"]))
        _assert_saved_exteriors(audit, saved, records, [_expected(before["sections"][:3], role)])
    excavation = Polygon(next(record["world_xy"] for record in contours if record["role"] == "excavation"))
    embankment = Polygon(next(record["world_xy"] for record in contours if record["role"] == "embankment"))
    _assert_regularized_shape(excavation, box(0., -3., 10., 2.))
    _assert_regularized_shape(embankment, box(0., -5., 10., 4.))
    assert embankment.covers(excavation)


@pytest.mark.parametrize("separate_range", [False, True])
def test_combined_envelope_connects_complementary_roles_but_preserves_true_gaps(tmp_path, separate_range):
    source = _source(list(range(13)))
    excavation_ranges = [(0, 3), (6, 9)]
    embankment_ranges = [(2, 7), (9, 12)]
    empty = mapping(Polygon())
    for index, section in enumerate(source["sections"]):
        for role, ranges in (("excavation", excavation_ranges), ("embankment", embankment_ranges)):
            if any(first <= index <= last for first, last in ranges):
                _role(section, role, -2. if role == "excavation" else -1.,
                      2. if role == "excavation" else 3.)
            else:
                section["roles"][role] = {"area": 0., "geometry": empty}
    expected = {
        role: [_expected(source["sections"][first:last + 1], role) for first, last in ranges]
        for role, ranges in (("excavation", excavation_ranges), ("embankment", embankment_ranges))
    }
    expected_combined = [_expected(source["sections"], "combined")]
    if separate_range:
        sections_b = _source([0., 4.], origin=(30., 0.))["sections"]
        _add_asset(source, "B", sections_b)
        for role in SOURCE_ROLES:
            expected[role].append(_expected(sections_b, role))
        expected_combined.append(_expected(sections_b, "combined"))
    audit, saved = _saved(tmp_path / f"combined_complementary_{separate_range}.dxf", source)
    contours = _opening(audit, saved)
    for role in SOURCE_ROLES:
        records = [record for record in contours if record["role"] == role]
        assert len(records) == 2 + int(separate_range)
        _assert_saved_exteriors(audit, saved, records, expected[role])
    records = [record for record in contours if record["role"] == "combined"]
    polygons = _assert_saved_exteriors(audit, saved, records, expected_combined)
    assert len(polygons) == 1 + int(separate_range)
    main = next(polygon for polygon in polygons if polygon.bounds[0] < 1.)
    assert main.bounds[0] == pytest.approx(0., abs=SHAPE_TOLERANCE_M)
    assert main.bounds[2] == pytest.approx(12., abs=SHAPE_TOLERANCE_M)
    # Both roles cross this line inside their overlap. The joint outline has
    # only the outside perimeter and cannot expose their interior division.
    assert main.boundary.intersection(LineString([(2.5, -1.), (2.5, 0.)])).length < 1e-7


def test_internal_transverse_islands_are_enclosed_by_one_outer_envelope(tmp_path):
    source = _source([0., 5., 10.])
    intervals = [(-6., -4.), (2., 5.)]
    for section in source["sections"]:
        for role in SOURCE_ROLES:
            geometry = MultiPolygon([box(left, 7.7, right, 10.) for left, right in intervals])
            section["roles"][role] = {"area": geometry.area, "geometry": mapping(geometry)}
    audit, saved = _saved(tmp_path / "disconnected_regions.dxf", source)
    contours = _opening(audit, saved)
    assert len(contours) == 3
    for role in LAYERS:
        records = [c for c in contours if c["role"] == role]
        assert len(records) == 1
        polygon = _assert_boundary(audit, saved, records[0], box(0., -5., 10., 6.))
        assert polygon.covers(box(SHAPE_TOLERANCE_M, -2., 10. - SHAPE_TOLERANCE_M, 4.))


def test_combined_envelope_spans_internal_transverse_gap_between_excavation_and_fill(tmp_path):
    source = _source([0., 5., 10.])
    for section in source["sections"]:
        _role(section, "excavation", -6., -4.)
        _role(section, "embankment", 2., 5.)
    before = deepcopy(source)
    audit, saved = _saved(tmp_path / "combined_transverse_outer_limits.dxf", source)
    contours = _opening(audit, saved)
    assert len(contours) == 3
    expected = {"excavation": box(0., 4., 10., 6.),
                "embankment": box(0., -5., 10., -2.),
                "combined": box(0., -5., 10., 6.)}
    for record in contours:
        _assert_boundary(audit, saved, record, expected[record["role"]])
    combined = Polygon(next(record["world_xy"] for record in contours if record["role"] == "combined"))
    assert combined.covers(box(SHAPE_TOLERANCE_M, -2., 10. - SHAPE_TOLERANCE_M, 4.))
    assert source == before, "Drawing-only envelope must not fill gaps in calculation geometry"


def test_plan_disabled_does_not_export_opening_boundaries(tmp_path):
    source = _source([0., 5., 10.])
    audit, saved = _saved(tmp_path / "without_plan.dxf", source, include_plan=False)
    assert audit["plan"] == {} and audit["plan_included"] is False
    assert not [entity for entity in saved.modelspace() if entity.dxf.layer in LAYERS.values()]


def test_one_two_one_transition_exports_outer_limits_without_internal_fingers(tmp_path):
    source = _source([0., 5., 10.])
    intervals_by_station = [
        [(-6., 5.)],
        [(-6., -4.), (2., 5.)],
        [(-6., 5.)],
    ]
    for section, intervals in zip(source["sections"], intervals_by_station):
        for role in SOURCE_ROLES:
            parts = [box(left, 7.7, right, 10.) for left, right in intervals]
            geometry = parts[0] if len(parts) == 1 else MultiPolygon(parts)
            section["roles"][role] = {"area": geometry.area, "geometry": mapping(geometry)}
    audit, saved = _saved(tmp_path / "one_two_one_islands.dxf", source)
    contours = _opening(audit, saved)
    for role in LAYERS:
        records = [record for record in contours if record["role"] == role]
        assert len(records) == 1
        polygon = _assert_boundary(audit, saved, records[0], box(0., -5., 10., 6.))
        assert polygon.boundary.intersection(LineString([(5., -2.), (5., 4.)])).length < 1e-7


def test_explicit_segment_coverage_gap_stays_open_without_an_empty_section(tmp_path):
    source = _source([0., 5., 10., 15.])
    source["segments"] = [
        {"asset_id": "A", "station_start": 0., "station_end": 5.},
        {"asset_id": "A", "station_start": 10., "station_end": 15.},
    ]
    audit, saved = _saved(tmp_path / "explicit_segment_gap.dxf", source)
    contours = _opening(audit, saved)
    for role in LAYERS:
        records = sorted((record for record in contours if record["role"] == role),
                         key=lambda record: record["station_start"])
        assert [(record["station_start"], record["station_end"]) for record in records] == [(0., 5.), (10., 15.)]
        polygons = [_assert_boundary(audit, saved, record, _expected(sections, role))
                    for record, sections in zip(records, (source["sections"][:2], source["sections"][2:]))]
        region = unary_union(polygons)
        assert region.intersection(box(5. + 1e-6, -20., 10. - 1e-6, 20.)).area == 0.


@pytest.mark.parametrize("route", ["crossing", "returning_loop"])
def test_crossing_and_returning_routes_export_union_exteriors_across_assets(tmp_path, route):
    diagonal = 2. ** -.5
    if route == "crossing":
        centers = [(0., 0.), (10., 10.), (0., 10.), (10., 0.)]
        tangents = [(diagonal, diagonal), (-1., 0.), (diagonal, -diagonal), (diagonal, -diagonal)]
        assert not LineString(centers).is_simple
    else:
        centers = [(0., 0.), (10., 0.), (10., 10.), (0., 10.), (0., 0.)]
        tangents = [(1., 0.), (0., 1.), (-1., 0.), (0., -1.), (1., 0.)]
        assert LineString(centers).is_ring
    source = _source([10. * index for index in range(len(centers))])
    for section, center, tangent in zip(source["sections"], centers, tangents):
        section.update(center_xy=list(center), tangent=list(tangent))
        _role(section, "excavation", -1., 1.)
        _role(section, "embankment", -2., 2.)
    sections_a = source["sections"][:]
    # Duplicate footprints must not emit duplicate lines or retain cell seams.
    sections_b = deepcopy(source["sections"])
    _add_asset(source, "B", sections_b)
    audit, saved = _saved(tmp_path / (route + ".dxf"), source)
    contours = _opening(audit, saved)
    assert audit["plan"]["opening_boundaries"]["saved_simple_rings_verified"] is True
    for role in LAYERS:
        records = [record for record in contours if record["role"] == role]
        assert records and all(record["asset_ids"] == ["A", "B"] for record in records)
        fragments = _adjacent_fragments(sections_a, role)
        if route == "crossing":
            # This continuous, self-crossing route creates two raw shells
            # separated only by rounded-cell precision cracks. Unlike an
            # explicit coverage break, their shared route must remain whole.
            raw = _expected_exteriors(fragments)
            assert len(raw) == (2 if role == "excavation" else 1)
            if len(raw) == 2:
                assert raw[0].distance(raw[1]) <= 1e-4
            repaired = unary_union(raw).buffer(1e-4).buffer(-1e-4)
            assert repaired.geom_type == "Polygon"
            fragments = [Polygon(repaired.exterior)]
        _assert_saved_exteriors(audit, saved, records, fragments)
        for station in (5. + 10. * index for index in range(len(centers) - 1)):
            assert any(record["station_start"] < station < record["station_end"] for record in records)


def test_isolated_positive_section_between_empty_sections_is_explicitly_audited(tmp_path):
    source = _source([0., 5., 10., 15., 20., 25.])
    for index in (0, 2, 5):
        for role in SOURCE_ROLES:
            source["sections"][index]["roles"][role] = {"area": 0., "geometry": mapping(Polygon())}
    audit, saved = _saved(tmp_path / "isolated_positive_section.dxf", source)
    contours = _opening(audit, saved)
    assert len(contours) == 3
    for record in contours:
        assert (record["station_start"], record["station_end"]) == (15., 20.)
        _assert_boundary(audit, saved, record, _expected(source["sections"][3:5], record["role"]))
    unconnected = audit["plan"]["opening_boundaries"]["unconnected_sections"]
    assert {(record["asset_id"], record["section_id"], record["role"], record["station"])
            for record in unconnected} == {("A", "A1", role, 5.) for role in LAYERS}
    assert len(unconnected) == 3


@pytest.mark.parametrize("kind,options", [
    ("opening", {"envelopes_only": True}),
    ("sections", {"sections_only": True}),
])
def test_export_dialog_routes_selected_dxf_mode(ui, monkeypatch, tmp_path, kind, options):
    from PySide6.QtWidgets import QFileDialog

    app, create, _, warnings = ui
    panel = create()
    panel._result = _source([0., 5., 10.])
    path = str(tmp_path / "selected_export.dxf")
    dialogs, calls = [], []

    def choose(*args):
        dialogs.append(args)
        return path, "DXF 文件 (*.dxf)"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    monkeypatch.setattr(panel, "export_to", lambda target, **options: calls.append((target, options)))
    panel.choose_result_export(kind)
    app.processEvents()
    assert len(dialogs) == 1 and dialogs[0][3] == "DXF 文件 (*.dxf)"
    assert calls == [(path, {"write_audit": False, **options})]
    assert not warnings


def test_export_dialog_offers_only_excel_when_no_sections_were_measured(ui, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog

    app, create, _, warnings = ui
    panel = create()
    panel._result = {"sections": [], "validation": {"automatic_terrain_unmeasured_only": True}}
    target = tmp_path / "地形缺测区段.xlsx"
    calls = []

    def choose(_parent, _title, suggested, filters):
        assert suggested.endswith(".xlsx")
        assert filters == "Excel 文件 (*.xlsx)"
        return str(target), filters

    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
    monkeypatch.setattr(panel, "export_to", lambda filename, **options: calls.append((filename, options)))
    panel.choose_result_export("quantities")
    app.processEvents()
    assert calls == [(str(target), {"write_audit": False})]
    assert not warnings
