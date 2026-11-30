"""CAD index conversion preserves original geometry and rejects lossy exports."""
from fractions import Fraction
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from 土石方计算.io.network_exporter import _model, _normalize_zero_edges


def octahedron():
    points = np.array([[1., 0., 0.], [0., 1., 0.], [-1., 0., 0.], [0., -1., 0.],
                       [0., 0., 1.], [0., 0., -1.]], dtype=np.float64)
    faces = np.array([[4, i, (i+1) % 4] for i in range(4)]
                     + [[5, (i+1) % 4, i] for i in range(4)], dtype=np.int64)
    return points, faces


def noncontractible_zero_edge():
    # A seven-vertex torus has extra common neighbours on edge 0--1.
    faces = np.array([[i, (i+1) % 7, (i+3) % 7] for i in range(7)]
                     + [[i, (i+3) % 7, (i+2) % 7] for i in range(7)], dtype=np.int64)
    points = np.array([[0., 0., 0.], [0., 0., 0.], [1., 0., 0.], [0., 1., 0.],
                       [0., 0., 1.], [1., 1., 1.], [2., -1., .5]], dtype=np.float64)
    return points, faces


def test_no_zero_edges_return_original_arrays_and_require_closed_indices():
    points, faces = octahedron()
    result_points, result_faces, report = _normalize_zero_edges(points, faces)
    assert result_points is points and result_faces is faces and not report['changed']
    assert report['source_array_sha256'] == report['post_array_sha256']
    with pytest.raises(ValueError, match='两个反向半边'):
        _normalize_zero_edges(points, faces[:-1])


def test_misoriented_original_index_edge_is_rejected():
    points, faces = octahedron()
    faces[0] = faces[0, ::-1]
    with pytest.raises(ValueError, match='两个反向半边'):
        _normalize_zero_edges(points, faces)


def test_link_safe_zero_edge_contracts_only_its_identical_endpoints():
    points, faces = octahedron()
    points[1] = points[0]
    before_points, before_faces = points.copy(), faces.copy()
    result_points, result_faces, report = _normalize_zero_edges(points, faces)
    assert np.array_equal(points.view(np.uint64), before_points.view(np.uint64))
    assert np.array_equal(faces, before_faces)
    assert np.array_equal(result_points.view(np.uint64), points.view(np.uint64))
    assert len(result_faces) == 6 and report['vertex_aliases'] == [[1, 0]]
    assert not report['added_midpoints'] and len(report['removed_zero_faces']) == 2
    assert report['post_topology']['closed_oriented_two_halfedges_every_edge']
    assert Fraction(report['exact_volume_delta_m3']) == 0


def test_only_bit_identical_edge_endpoints_may_contract():
    points, faces = octahedron()
    points[1] = points[0]
    points[1, 1] = -0.0
    result_points, result_faces, report = _normalize_zero_edges(points, faces)
    assert result_points is points and result_faces is faces and not report['changed']


def test_bad_link_edges_get_independent_midpoints_and_keep_two_halfedges():
    points, faces = noncontractible_zero_edge()
    original_points, original_faces = points.copy(), faces.copy()
    result_points, result_faces, report = _normalize_zero_edges(points, faces)
    assert np.array_equal(points.view(np.uint64), original_points.view(np.uint64))
    assert np.array_equal(faces, original_faces)
    assert np.array_equal(result_points[:len(points)].view(np.uint64), points.view(np.uint64))
    assert len(report['added_midpoints']) == 6 and len(result_faces) == 24
    assert len({row['index'] for row in report['added_midpoints']}) == 6
    assert report['post_topology'] == {'boundary_edges': 0, 'multiple_edges': 0,
        'direction_imbalances': 0, 'loop_halfedges': 0, 'closed_oriented_two_halfedges_every_edge': True}
    assert report['unmodified_triangle_xyz_bits_exact'] and Fraction(report['exact_volume_delta_m3']) == 0
    for midpoint in report['added_midpoints']:
        for axis in midpoint['axis_rounding']:
            assert abs(Fraction(axis['error_m'])) <= Fraction(axis['half_ulp_m'])


def test_world_midpoint_rounding_is_bounded_by_half_ulp():
    _, faces = noncontractible_zero_edge()
    points = np.random.default_rng(7412).normal(size=(7, 3))*10 + [436062.3911, 3042920.5607, 2376.26]
    points[1] = points[0]
    _, _, report = _normalize_zero_edges(points, faces)
    delta = Fraction(report['exact_volume_delta_m3'])
    assert abs(delta) < Fraction(1, 1000000)
    assert any(Fraction(axis['error_m']) != 0 for row in report['added_midpoints'] for axis in row['axis_rounding'])
    assert all(abs(Fraction(axis['error_m'])) <= Fraction(axis['half_ulp_m'])
               for row in report['added_midpoints'] for axis in row['axis_rounding'])


def test_large_world_rounding_volume_change_rejects_export():
    _, faces = noncontractible_zero_edge()
    points = np.random.default_rng(7412).normal(size=(7, 3))*1000 + [1e12, 3e12, 1e12]
    points[1] = points[0]
    with pytest.raises(ValueError, match='1e-6'):
        _normalize_zero_edges(points, faces)


@pytest.mark.parametrize('points,faces', [
    (np.array([[0, 0, 0]], dtype=np.float32), np.empty((0, 3), dtype=np.int64)),
    (np.array([[float('nan'), 0, 0]], dtype=np.float64), np.empty((0, 3), dtype=np.int64)),
    (np.zeros((1, 3), dtype=np.float64), np.array([[0, 0, 2]], dtype=np.int64)),
])
def test_invalid_raw_arrays_reject(points, faces):
    with pytest.raises(ValueError, match='有限double坐标'):
        _normalize_zero_edges(points, faces)


def test_model_audit_attaches_role_conversion_and_keeps_calculation_volume(tmp_path, monkeypatch):
    from tools.terrain_mesh_reader import writer
    points, faces = noncontractible_zero_edge()
    original_points, original_faces = points.copy(), faces.copy()
    solid = SimpleNamespace(is_empty=lambda: False, volume=lambda: 123.456,
                            to_mesh64=lambda: SimpleNamespace(vert_properties=points, tri_verts=faces))
    calculation = SimpleNamespace(origin=np.zeros(3), solids={'backfill': solid})
    captured = []
    def append(attached, staged, specs, **kwargs):
        captured.extend(specs)
        Path(staged).write_bytes(b'review writer stand-in')
        return {'meshes': [{'role': 'backfill', 'closed': True, 'all_xyz_and_faces_equal': True}],
                'all_original_terrain_xyz_and_faces_equal': True}
    monkeypatch.setattr(writer, 'append_meshes', append)
    target = tmp_path/'model.3dm'
    payload = {'input_hash': 'frozen', 'test_only': True, 'integration_method': 'real closed volume',
               'excavation_volume': 1., 'backfill_volume': 123.456, 'embankment_volume': 2., 'total_fill_volume': 125.456}
    _model(payload, target, calculation)
    audit = json.loads(target.with_suffix('.3dm.audit.json').read_text(encoding='utf8'))
    row = audit['meshes'][0]
    assert row['cad_topology_normalization']['post_topology']['closed_oriented_two_halfedges_every_edge']
    assert audit['closed_mesh_readbacks'][0] == row
    assert captured[0]['user_strings']['qx_volume_m3'] == format(123.456, '.17g')
    assert len(captured[0]['vertices']) == 13 and len(captured[0]['faces']) == 24
    assert np.array_equal(points.view(np.uint64), original_points.view(np.uint64))
    assert np.array_equal(faces, original_faces)
    assert payload['backfill_volume'] == 123.456
