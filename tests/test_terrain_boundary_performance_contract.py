"""Boundary performance changes must preserve exact mesh and constraint results."""

import hashlib
from statistics import median
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from 土石方计算.core.tin_builder import TINBuilder
from 土石方计算.models.terrain import ConstraintEdge, TerrainPoint, TINModel


def _legacy_constraints(triangles, constraints, excluded, remap):
    """Original retained-triangle tuple-set implementation, used as the oracle."""
    actual_edges = {tuple(sorted((int(first), int(last))))
                    for triangle in triangles[~excluded]
                    for first, last in ((triangle[0], triangle[1]),
                                        (triangle[1], triangle[2]), (triangle[2], triangle[0]))}
    return [ConstraintEdge(int(remap[edge.i]), int(remap[edge.j]))
            for edge in constraints if tuple(sorted((edge.i, edge.j))) in actual_edges]


def _edge_incidence(triangles):
    adjacency = {}
    for face, triangle in enumerate(triangles):
        for first, last in ((triangle[0], triangle[1]),
                            (triangle[1], triangle[2]), (triangle[2], triangle[0])):
            adjacency.setdefault(tuple(sorted((int(first), int(last)))), []).append(face)
    keys = sorted(adjacency)
    return (np.asarray(keys, dtype=np.int64),
            np.asarray([adjacency[key][0] for key in keys]),
            np.asarray([adjacency[key][1] if len(adjacency[key]) == 2 else -1 for key in keys]))


@pytest.mark.parametrize("first_deleted,second_deleted", [
    (False, False), (True, False), (False, True), (True, True),
])
def test_constraint_incidence_matches_legacy_for_both_one_or_no_retained_sides(first_deleted, second_deleted):
    triangles = np.array([[0, 1, 2], [2, 1, 3], [2, 3, 4]])
    excluded = np.array([first_deleted, second_deleted, False])
    constraints = [ConstraintEdge(*edge) for edge in
                   [(2, 1), (0, 1), (4, 3), (1, 2), (0, 4), (4, 0),
                    (100, 101), (-2, -1), (2, 2), (2, 1)]]
    used = np.unique(triangles[~excluded])
    remap = np.full(5, -1, dtype=int)
    remap[used] = np.arange(len(used))
    edges, first_faces, second_faces = _edge_incidence(triangles)
    arrays = (edges, first_faces, second_faces, excluded, remap)
    originals = [value.copy() for value in arrays]
    expected = _legacy_constraints(triangles, constraints, excluded, remap)
    actual = TINBuilder._filter_retained_constraint_edges(constraints, *arrays)
    assert actual == expected
    assert (ConstraintEdge(int(remap[2]), int(remap[1])) in actual) == (not (first_deleted and second_deleted))
    for value, original in zip(arrays, originals):
        np.testing.assert_array_equal(value, original)


def test_no_constraints_needs_no_retained_edge_lookup():
    assert TINBuilder._filter_retained_constraint_edges([], None, None, None, None, None) == []


@pytest.mark.parametrize("with_constraints", [False, True])
def test_complete_boundary_clip_preserves_recorded_mesh_order_and_entire_report(with_constraints):
    """Expected values were captured from the original algorithm before editing."""
    points = np.array([[x, y, 100 + x + y] for x in range(3) for y in range(3)]
                      + [[100, 1, 100]], dtype=float)
    triangles = []
    for x in range(2):
        for y in range(2):
            first = x * 3 + y
            triangles.extend([[first, first + 3, first + 1], [first + 3, first + 4, first + 1]])
    triangles = np.array(triangles + [[6, 9, 7], [7, 9, 8]])
    constraints = ([ConstraintEdge(*edge) for edge in
                    [(9, 6), (7, 6), (0, 4), (0, 3), (8, 9), (3, 0), (4, 7)]]
                   if with_constraints else [])
    tin = TINModel(points=points.copy(), triangles=triangles.copy(), constraint_edges=constraints)
    TINBuilder._clip_automatic_boundary(tin, 4)
    np.testing.assert_array_equal(tin.points, points[:9])
    np.testing.assert_array_equal(tin.triangles, triangles[:8])
    assert tin.constraint_edges == ([ConstraintEdge(*edge) for edge in
                                     [(7, 6), (0, 3), (3, 0), (4, 7)]] if with_constraints else [])
    assert tin.boundary_report == {
        "mode": "automatic_local_spacing", "gap_factor": 4.0,
        "spacing_neighbors": 6, "neighbor_scale_limit": 2.0,
        "input_face_count": 10, "output_face_count": 8, "removed_face_count": 2,
        "unsupported_candidate_face_count": 2, "retained_internal_candidate_face_count": 0,
        "automatic_boundary_rule": "unsupported_faces_reachable_from_original_naked_edges",
        "independent_scatter_support_rule": "restore_only_original_faces_fully_covered_by_independently_trimmed_scatter_domain",
        "independent_scatter_supported_face_count": 0, "independent_scatter_support_face_count": 0,
        "removed_unreferenced_point_count": 1,
        "removed_constraint_edge_count": 3 if with_constraints else 0,
    }


def _legacy_deduplicate(points, tolerance):
    if not len(points):
        return points.copy(), np.empty(0, dtype=bool), np.empty(0, dtype=int)
    order = np.lexsort((points[:, 1], points[:, 0]))
    differences = np.diff(points[order], axis=0)
    duplicates = np.r_[False, np.hypot(differences[:, 0], differences[:, 1]) < tolerance]
    keep = ~duplicates
    groups = np.cumsum(keep) - 1
    for index in range(1, len(points)):
        if duplicates[index]:
            groups[index] = groups[index - 1]
    mask = np.zeros(len(points), dtype=bool)
    mask[order[keep]] = True
    group_to_output = np.empty(np.count_nonzero(keep), dtype=int)
    group_to_output[np.argsort(order[keep])] = np.arange(len(group_to_output))
    mapping = np.empty(len(points), dtype=int)
    mapping[order] = group_to_output[groups]
    return points[mask], mask, mapping


@pytest.mark.parametrize("points", [
    np.empty((0, 2)),
    np.array([[4., 2.]]),
    np.array([[4., 2.], [4., 2.], [4., 2.], [4., 2.]]),
    np.array([[4., 2.], [-1., 0.], [4., 2.], [1., 1.], [-1., 0.], [1., 1.]]),
    # Adjacent distances form a tolerance chain; keep its original grouping.
    np.array([[0.9e-6, 0.], [3., 1.], [0., 0.], [1.8e-6, 0.], [3., 1.]]),
])
def test_deduplicate_without_redundant_loop_matches_legacy_groups_and_input_order(points):
    before = points.copy()
    expected = _legacy_deduplicate(points, 1e-6)
    actual = TINBuilder._deduplicate_points(points, 1e-6)
    for actual_array, expected_array in zip(actual, expected):
        np.testing.assert_array_equal(actual_array, expected_array)
    np.testing.assert_array_equal(points, before)


def _legacy_spacing_scales(edges, lengths, point_count):
    adjacency = [[] for _ in range(point_count)]
    for (first, last), length in zip(edges, lengths):
        if length > 0:
            adjacency[first].append((float(length), int(last)))
            adjacency[last].append((float(length), int(first)))
    initial = np.asarray([median(sorted(length for length, _ in neighbors)[:6])
                          if neighbors else 0.0 for neighbors in adjacency])
    return np.asarray([min(initial[index], 2.0 * median(initial[neighbor] for _, neighbor in neighbors))
                       if neighbors else 0.0 for index, neighbors in enumerate(adjacency)])


def _unique_face_edges(triangles):
    return np.asarray(sorted({tuple(sorted((int(first), int(last))))
                              for triangle in triangles
                              for first, last in ((triangle[0], triangle[1]),
                                                  (triangle[1], triangle[2]), (triangle[2], triangle[0]))}))


@pytest.mark.parametrize("distribution", ["random", "mixed_density", "high_degree_fan", "zero_and_isolated", "empty"])
def test_numeric_spacing_medians_exactly_match_legacy_adjacency(distribution):
    rng = np.random.default_rng(20261021)
    if distribution in ("random", "mixed_density"):
        from scipy.spatial import Delaunay
        points = (rng.uniform(-30, 50, (200, 2)) if distribution == "random" else
                  np.vstack((rng.uniform(0, 1, (100, 2)), rng.uniform(10, 1000, (60, 2)))))
        edges = _unique_face_edges(Delaunay(points).simplices)
    elif distribution == "high_degree_fan":
        angles = np.arange(257) * 2 * np.pi / 257
        points = np.vstack(([0., 0.], np.column_stack((np.cos(angles), np.sin(angles)))))
        triangles = [[0, index + 1, (index + 1) % len(angles) + 1] for index in range(len(angles))]
        edges = _unique_face_edges(triangles)
    elif distribution == "zero_and_isolated":
        # Vertex 4 has only a zero-length edge; vertices 6 and 7 are isolated.
        points = np.array([[0., 0.], [1., 0.], [0., 2.], [3., 4.], [0., 0.], [8., 9.],
                           [-50., -60.], [100., 100.]])
        edges = np.array([[0, 1], [0, 2], [0, 3], [0, 4], [1, 2], [1, 3], [2, 3], [3, 5]])
    else:
        points, edges = np.empty((3, 2)), np.empty((0, 2), dtype=int)
    lengths = np.linalg.norm(points[edges[:, 0]] - points[edges[:, 1]], axis=1)
    original_edges, original_lengths = edges.copy(), lengths.copy()
    actual = TINBuilder._boundary_spacing_scales(edges, lengths, len(points))
    expected = _legacy_spacing_scales(edges, lengths, len(points))
    np.testing.assert_array_equal(actual, expected)
    np.testing.assert_array_equal(edges, original_edges)
    np.testing.assert_array_equal(lengths, original_lengths)


def test_spacing_odd_median_does_not_average_or_round_the_selected_value():
    edges = np.array([[0, 1], [0, 2], [0, 3], [0, 4], [0, 5], [0, 6], [0, 7], [0, 8], [0, 9]])
    # Mix subnormal and large finite values: odd groups must return the source
    # value directly, whereas even groups use (left + right) / 2 like Python.
    lengths = np.array([5e-324, 1e-323, .1, .2, .3, .4, .5, 1e308, 1e308])
    with np.errstate(over="ignore", under="ignore"):
        actual = TINBuilder._boundary_spacing_scales(edges, lengths, 10)
        expected = _legacy_spacing_scales(edges, lengths, 10)
    np.testing.assert_array_equal(actual, expected)


@pytest.mark.parametrize("allow_intersections", [False, True])
def test_build_without_cache_does_not_hash_all_source_points(monkeypatch, allow_intersections):
    builder = TINBuilder()
    builder.add_elevation_points([TerrainPoint(x, y, 100.) for x in (0., 1.) for y in (0., 1.)])
    monkeypatch.setattr(builder, "_build_signature", lambda *args:
                        pytest.fail("No cache consumes this signature; do not build the full source arrays."))
    tin = builder.build(filter_outliers=False, auto_boundary=False,
                        allow_constraint_intersections=allow_intersections)
    assert len(tin.points) == 4
    assert len(tin.triangles) == 2


@pytest.mark.parametrize("allow_intersections", [False, True])
def test_cache_build_still_hashes_and_reuses_the_exact_existing_signature(tmp_path, monkeypatch, allow_intersections):
    builder = TINBuilder()
    builder.add_elevation_points([TerrainPoint(x, y, 100.) for x in (0., 1.) for y in (0., 1.)])
    path = tmp_path / "terrain.npz"
    original_signature = builder._build_signature
    signatures = []

    def tracked_signature(*args):
        result = original_signature(*args)
        signatures.append(result)
        return result

    monkeypatch.setattr(builder, "_build_signature", tracked_signature)
    first = builder.build(cache_path=str(path), filter_outliers=False, auto_boundary=False,
                          allow_constraint_intersections=allow_intersections)
    expected = (hashlib.sha256((signatures[0] + ":consistent_constraint_intersections_v1").encode()).hexdigest()
                if allow_intersections else signatures[0])
    with np.load(path, allow_pickle=False) as saved:
        assert saved["cache_signature"].item() == expected
    monkeypatch.setattr(builder, "_run_cdt", lambda **kwargs:
                        pytest.fail("The unchanged cache signature must reuse the saved terrain."))
    second = builder.build(cache_path=str(path), filter_outliers=False, auto_boundary=False,
                           allow_constraint_intersections=allow_intersections)
    assert len(signatures) == 2
    assert signatures[0] == signatures[1]
    np.testing.assert_array_equal(first.points, second.points)
    np.testing.assert_array_equal(first.triangles, second.triangles)


@pytest.mark.parametrize("permutation", [(0, 1, 2, 3), (2, 0, 3, 1)])
def test_triangle_exact_prefix_or_reordered_fallback_preserves_source_and_intersection_heights(monkeypatch, permutation):
    builder = TINBuilder()
    original = np.array([[0., 0., 100.], [2., 2., 110.], [0., 2., 106.], [2., 0., 104.]])
    builder.add_contour_points([TerrainPoint(*point) for point in original],
                               [ConstraintEdge(0, 1), ConstraintEdge(2, 3)])
    order = np.asarray(permutation)
    inverse = np.argsort(order)
    expected_xy = np.vstack((original[order, :2], [1., 1.]))
    faces = np.array([[inverse[0], inverse[3], 4], [inverse[3], inverse[1], 4],
                      [inverse[1], inverse[2], 4], [inverse[2], inverse[0], 4]])
    segments = np.array([[inverse[0], 4], [4, inverse[1]], [inverse[2], 4], [4, inverse[3]]])

    def triangulate(values, options):
        np.testing.assert_array_equal(values["vertices"], original[:, :2])
        assert options == "pc"
        return {"vertices": expected_xy.copy(), "triangles": faces.copy(),
                "segments": segments.copy(), "segment_markers": np.full((4, 1), 2)}

    monkeypatch.setitem(sys.modules, "triangle", SimpleNamespace(triangulate=triangulate))
    original_interpolation = TINBuilder._constraint_intersection_heights
    intersection_calls = []

    def tracked_interpolation(vertices, *args):
        intersection_calls.append(vertices.copy())
        return original_interpolation(vertices, *args)

    monkeypatch.setattr(TINBuilder, "_constraint_intersection_heights", staticmethod(tracked_interpolation))
    tin = builder._run_cdt(allow_constraint_intersections=True)
    np.testing.assert_array_equal(tin.points[:, :2], expected_xy)
    np.testing.assert_array_equal(tin.points[:, 2], np.r_[original[order, 2], 105.])
    np.testing.assert_array_equal(tin.triangles, faces)
    assert tin.constraint_edges == [ConstraintEdge(int(first), int(last)) for first, last in segments]
    assert len(intersection_calls) == 1
    np.testing.assert_array_equal(intersection_calls[0], [[1., 1.]])
