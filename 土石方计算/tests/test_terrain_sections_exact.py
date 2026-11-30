# -*- coding: utf-8 -*-
"""原三角网精确剖切：窄峰谷、缺测、局部坐标及共享边的解析回归。"""

import math
import numpy as np
import pytest

from 土石方计算.core.cross_section import signed_line_areas
from 土石方计算.core.profile_cutter import ProfileCutter
from 土石方计算.core.terrain_sections import TerrainSectionIndex
from 土石方计算.core.tin_interpolator import TINInterpolator
from 土石方计算.models.alignment import Alignment
from 土石方计算.models.terrain import TINModel


def strip(offsets, heights, *, omitted=(), shift=0.0):
    points = [[x+shift, -offset+shift, height]
              for offset, height in zip(offsets, heights) for x in (-1.0, 1.0)]
    faces = []
    for i in range(len(offsets)-1):
        if i not in omitted:
            a, b, c, d = 2*i, 2*i+1, 2*i+2, 2*i+3
            faces.extend([[a, c, b], [b, c, d]])
    return TINModel(points=np.asarray(points), triangles=np.asarray(faces, dtype=int))


def cut(tin, *, step=0.5, shift=0.0, method="exact", left=1.0, right=1.0):
    alignment = Alignment.from_polyline_points([(shift-1, shift), (shift+1, shift)])
    return ProfileCutter(TINInterpolator(tin)).cut_cross_section(
        alignment, 1.0, left, right, step, method=method)


@pytest.mark.parametrize("shift", [0.0, 35000000.0])
def test_narrow_peak_and_valley_preserve_exact_area_even_between_display_samples(shift):
    offsets = [-1, -0.375, -0.25, -0.125, 0, 0.125, 0.25, 0.375, 1]
    heights = [100, 100, 120, 100, 100, 100, 80, 100, 100]
    tin = strip(offsets, heights, shift=shift)
    section = cut(tin, shift=shift)
    assert (-0.25, 120.0) in section.ground_points
    assert (0.25, 80.0) in section.ground_points
    areas = signed_line_areas(section.ground_points, [(-1, 100), (1, 100)])
    # 每座峰/谷底宽 0.25、高 20，解析面积分别为 2.5。
    assert areas.excavation_area == pytest.approx(2.5, abs=1e-10)
    assert areas.fill_area == pytest.approx(2.5, abs=1e-10)
    sampled = cut(tin, shift=shift, method="sampled")
    sampled_areas = signed_line_areas(sampled.ground_points, [(-1, 100), (1, 100)])
    assert sampled_areas.excavation_area == pytest.approx(0.0)
    assert sampled_areas.fill_area == pytest.approx(0.0)


def test_exact_geometry_is_independent_of_display_step():
    tin = strip([-1, 0.125, 0.25, 0.375, 1], [100, 100, 120, 100, 100])
    for step in (0.01, 0.5, 100.0):
        section = cut(tin, step=step)
        area = signed_line_areas(section.ground_points, [(-1, 100), (1, 100)])
        assert area.excavation_area == pytest.approx(2.5, abs=1e-10)


@pytest.mark.parametrize("shift", [0.0, 35000000.0])
def test_hole_smaller_than_display_step_is_never_bridged(shift):
    tin = strip([-1, 0.125, 0.25, 1], [100]*4, omitted=(1,), shift=shift)
    section = cut(tin, shift=shift)
    assert any(0.125 < offset < 0.25 and math.isnan(z) for offset, z in section.ground_points)
    assert (0.125, 100.0) in section.ground_points
    assert (0.25, 100.0) in section.ground_points
    with pytest.raises(ValueError, match="有限"):
        signed_line_areas(section.ground_points, [(-1, 90), (1, 90)])


def test_outside_domain_is_not_filled_with_endpoint_height():
    section = cut(strip([-0.5, 0.5], [100, 110]))
    assert math.isnan(section.ground_points[0][1])
    assert math.isnan(section.ground_points[-1][1])
    assert (-0.5, 100.0) in section.ground_points
    assert (0.5, 110.0) in section.ground_points


def test_exact_cut_includes_requested_right_endpoint_for_nondivisible_step():
    section = cut(strip([-2, 2], [100, 100]), step=0.5, left=0.8, right=0.9)
    assert section.ground_points[0] == pytest.approx((-0.8, 100))
    assert section.ground_points[-1] == pytest.approx((0.9, 100))
    assert any(offset == 0.0 for offset, _ in section.ground_points)


def test_shared_diagonal_and_oblique_plane_have_no_artificial_gap():
    xy = np.array([[-2, -2], [2, -2], [2, 2], [-2, 2]], dtype=float)
    tin = TINModel(np.c_[xy, 10+2*xy[:, 0]+3*xy[:, 1]], np.array([[0, 1, 2], [0, 2, 3]]))
    points = TINInterpolator(tin).section_line((0, 0), (2**-0.5, 2**-0.5), -1, 1)
    assert all(math.isfinite(z) for _, z in points)
    for offset, height in points:
        assert height == pytest.approx(10+5*offset/math.sqrt(2), abs=1e-12)


def test_touching_point_cannot_connect_two_separate_valid_domains():
    tin = TINModel(np.array([[0, 0, 1], [-1, 1, 1], [1, 1, 1]], dtype=float),
                   np.array([[0, 2, 1]]))
    points = TINInterpolator(tin).section_line((0, 0), (1, 0), -1, 1)
    assert (0.0, 1.0) in points
    assert any(-1 < offset < 0 and math.isnan(z) for offset, z in points)
    assert any(0 < offset < 1 and math.isnan(z) for offset, z in points)


def test_overlapping_faces_are_rejected_even_when_heights_agree():
    tin = TINModel(np.array([[0, 0, 1], [2, 0, 1], [0, 2, 1]], dtype=float),
                   np.array([[0, 1, 2], [0, 1, 2]]))
    index = TerrainSectionIndex(tin)
    with pytest.raises(ValueError, match="覆盖重叠"):
        index.section_line((0.5, 0.5), (1, 0), -0.25, 0.25)
    with pytest.raises(ValueError, match="覆盖重叠"):
        TINInterpolator(tin).section_line((0.5, 0.5), (1, 0), -0.25, 0.25)


def test_exact_section_does_not_require_global_matplotlib_trifinder(monkeypatch):
    def reject_query_engine(self):
        raise AssertionError("精确剖切不得先构造整网采样查询器")
    monkeypatch.setattr(TINInterpolator, "_init_engine", reject_query_engine)
    section = cut(strip([-1, 1], [100, 110]))
    assert all(math.isfinite(z) for _, z in section.ground_points)


@pytest.mark.parametrize("step", [0.0, -0.5, float("nan"), float("inf")])
def test_invalid_display_step_is_rejected(step):
    with pytest.raises(ValueError, match="采样间距"):
        cut(strip([-1, 1], [100, 100]), step=step)
