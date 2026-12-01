"""Independent acceptance references: clipping, exact integral, and missing coverage."""
import math

import numpy as np
import pytest

from tools.verify_independent_earthwork import (
    reference_tin_plane, reference_line_pieces, reference_line_value, verify_profile,
)
from 土石方计算.models.terrain import TINModel
from 土石方计算.io.independent_terrain import load_terrain


def ridge_tin(origin=(0., 0.)):
    # A 10 m high, 0.2 m wide ridge between display samples must not disappear.
    xs = [0., 1.9, 2., 2.1, 4.]
    points = np.array([(x + origin[0], y + origin[1], 10 if x == 2 else 0)
                       for x in xs for y in [0., 4.]])
    triangles = np.array([(2*i, 2*i+2, 2*i+3) for i in range(4)]
                         + [(2*i, 2*i+3, 2*i+1) for i in range(4)])
    return TINModel(points=points, triangles=triangles)


@pytest.mark.parametrize("origin", [(0., 0.), (624500., 3481500.)])
def test_independent_integral_keeps_narrow_ridge_at_survey_coordinates(origin):
    tin = ridge_tin(origin)
    x, y = origin
    report = reference_tin_plane(tin, [(x,y),(x+4,y),(x+4,y+4),(x,y+4)], 0)
    assert report["cut_volume"] == pytest.approx(4, abs=1e-7)
    assert report["fill_volume"] == 0
    assert report["coverage_fraction"] == pytest.approx(1)


def test_independent_integral_splits_positive_and_negative_volume():
    points = np.array([(0,0,-2),(4,0,2),(4,4,2),(0,4,-2)], dtype=float)
    tin = TINModel(points=points, triangles=np.array([(0,1,2),(0,2,3)]))
    report = reference_tin_plane(tin, [(0,0),(4,0),(4,4),(0,4)], 0)
    assert report["cut_volume"] == pytest.approx(8)
    assert report["fill_volume"] == pytest.approx(8)


def test_missing_triangle_is_detected_by_area_and_line_reference():
    tin = TINModel(points=np.array([(0,0,1),(4,0,1),(4,4,1),(0,4,1)], dtype=float),
                   triangles=np.array([(0,1,2)]))
    report = reference_tin_plane(tin, [(0,0),(4,0),(4,4),(0,4)], 0)
    assert report["coverage_fraction"] == pytest.approx(.5)
    pieces = reference_line_pieces(tin, (0,2), (1,0), 0, 4)
    assert math.isnan(reference_line_value(pieces, 1))
    assert reference_line_value(pieces, 3) == pytest.approx(1)


def test_production_exact_profile_matches_independent_ridge_reference():
    report = verify_profile(ridge_tin((624500., 3481500.)),
                            (624500., 3481502.), (1.,0.), 0, 4)
    assert report["passed"]
    assert report["ground_relief_m"] == pytest.approx(10)


def test_npz_terrain_preserves_double_precision_and_original_face_indices(tmp_path):
    xyz = np.array([[624500.0000123456, 3481500.00004321, 410.123456789],
                    [624501.0000123456, 3481500.00004321, 411.123456789],
                    [624500.0000123456, 3481501.00004321, 409.123456789]])
    faces = np.array([[2, 0, 1]], dtype=np.int32)
    path = tmp_path / "mesh.npz"
    np.savez(path, points=xyz, triangles=faces)

    terrain = load_terrain(path)

    assert np.array_equal(terrain.points, xyz)
    assert np.array_equal(terrain.triangles, faces)
    assert terrain.points.dtype == np.float64
    assert terrain.triangles.dtype == np.int64


def test_npz_terrain_rejects_truncated_faces(tmp_path):
    path = tmp_path / "broken.npz"
    np.savez(path, points=np.eye(3), triangles=np.array([[0, 1]]))

    with pytest.raises(ValueError, match="三顶点整数索引"):
        load_terrain(path)
