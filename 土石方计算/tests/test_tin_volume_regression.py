# -*- coding: utf-8 -*-
"""双 TIN 共同域体积差：不同拓扑、正负切分和缺失覆盖的手算回归。"""

import numpy as np
import pytest

from 土石方计算.core.volume_calculator import VolumeCalculator
from 土石方计算.models.terrain import TINModel
from 土石方计算.models.alignment import Alignment


def tin(points, triangles):
    return TINModel(points=np.asarray(points, dtype=float),
                    triangles=np.asarray(triangles, dtype=int))


def volume(ground, design):
    alignment = Alignment.from_polyline_points([(0, 0), (1, 0)])
    return VolumeCalculator._tin_volume_method(ground, design, alignment)


@pytest.mark.parametrize("shift", [0, 35000000])
def test_mixed_triangle_separates_cut_and_fill(shift):
    """各一半三角域、各平均高差三分之一，挖填均为十二分之一。"""
    ground = tin([[shift, shift, 1], [shift + 1, shift, -1],
                  [shift, shift + 1, 0]], [[0, 1, 2]])
    design = tin(ground.points.copy(), [[0, 1, 2]])
    design.points[:, 2] = 0
    assert volume(ground, design) == pytest.approx((1 / 12, 1 / 12))


@pytest.mark.parametrize("height,expected", [(2, (1, 0)), (-2, (0, 1)), (0, (0, 0))])
def test_pure_cut_fill_and_identical_surface(height, expected):
    ground = tin([[0, 0, height], [1, 0, height], [0, 1, height]], [[0, 1, 2]])
    design = tin([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]])
    assert volume(ground, design) == pytest.approx(expected)


def test_different_diagonals_preserve_each_surface_breakline():
    """两组对角线形成的高度差是一座高二分之一、底面积一的四棱锥。"""
    points = [[0, 0, 0], [1, 0, 0], [1, 1, 1], [0, 1, 0]]
    ground = tin(points, [[0, 1, 2], [0, 2, 3]])
    design = tin(points, [[0, 1, 3], [1, 2, 3]])
    assert volume(ground, design) == pytest.approx((1 / 6, 0))
    assert volume(design, ground) == pytest.approx((0, 1 / 6))


def test_interior_design_peak_cannot_be_missed_by_ground_vertices():
    """设计面中心高一点，地面只有四个角点，体积为四棱锥三分之一。"""
    corners = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]]
    ground = tin(corners, [[0, 1, 2], [0, 2, 3]])
    design = tin(corners + [[0.5, 0.5, 1]], [[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]])
    assert volume(ground, design) == pytest.approx((0, 1 / 3))


def test_partial_coverage_integrates_only_common_domain():
    ground = tin([[0, 0, 2], [2, 0, 2], [0, 2, 2]], [[0, 1, 2]])
    design = tin([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]])
    assert volume(ground, design) == pytest.approx((1, 0))


def test_disjoint_surfaces_report_no_effective_domain():
    ground = tin([[0, 0, 2], [1, 0, 2], [0, 1, 2]], [[0, 1, 2]])
    design = tin([[3, 0, 0], [4, 0, 0], [3, 1, 0]], [[0, 1, 2]])
    with pytest.raises(ValueError, match="共同有效域"):
        volume(ground, design)


def test_overlapping_faces_rejected_instead_of_double_counted():
    ground = tin([[0, 0, 2], [1, 0, 2], [0, 1, 2]], [[0, 1, 2], [0, 1, 2]])
    design = tin([[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 1, 2]])
    with pytest.raises(ValueError, match="覆盖重叠"):
        volume(ground, design)


def test_tin_request_requires_both_surfaces():
    alignment = Alignment.from_polyline_points([(0, 0), (1, 0)])
    with pytest.raises(ValueError, match="同时提供"):
        VolumeCalculator().compute_all([], alignment, compute_tin_volume=True)
