# -*- coding: utf-8 -*-
"""断面正负面积分离、边坡真实交点及原型边界的手算回归。"""
import math
import pytest
from 土石方计算.core.cross_section import CrossSectionCalculator, signed_line_areas
from 土石方计算.models.section import (
    BackfillConfig, ChannelType, CrossSectionData, DesignSection, ExcavationSlope, SlopeGrade,
)


def _sample(ground_height=3.0, outer_ratio=1.0):
    section = CrossSectionData(0, [(-20, ground_height), (20, ground_height)], [], [])
    design = DesignSection(bottom_width=2, depth=2, inner_slope_left=1, inner_slope_right=1)
    slopes = ExcavationSlope(0, 10, [SlopeGrade(outer_ratio, math.inf, 0)], [SlopeGrade(outer_ratio, math.inf, 0)])
    return section, design, slopes


@pytest.mark.parametrize("ground, cut, fill", [
    ([(0, 2), (4, 2)], 8, 0),
    ([(0, -2), (4, -2)], 0, 8),
    ([(0, -2), (4, 2)], 2, 2),
    ([(0, -1), (1, 1), (3, -1), (4, 1)], 1, 1),
])
def test_signed_areas_split_at_each_crossing(ground, cut, fill):
    result = signed_line_areas(ground, [(0, 0), (4, 0)])
    assert result.excavation_area == pytest.approx(cut)
    assert result.fill_area == pytest.approx(fill)


def test_vertical_design_walls_do_not_change_horizontal_integral():
    result = signed_line_areas([(-1, 3), (1, 3)], [(-1, 2), (-1, 0), (1, 0), (1, 2)])
    assert result.excavation_area == pytest.approx(6)
    assert result.fill_area == 0


def test_full_cut_trapezoid_has_correct_area_and_zero_default_fill():
    section, design, slopes = _sample()
    result = CrossSectionCalculator().compute(section, design, slopes, 0, BackfillConfig()).area_result
    # 下部梯形面积八，上部外扩一米面积七。
    assert result.excavation_total == pytest.approx(15)
    assert result.fill_area == 0
    assert result.excavation_width == pytest.approx(8)


def test_vertical_excavation_slope_reaches_ground():
    section, design, slopes = _sample(outer_ratio=0)
    result = CrossSectionCalculator().compute(section, design, slopes, 0).area_result
    assert result.excavation_total == pytest.approx(14)
    assert result.fill_area == 0


def test_finite_grade_stops_when_it_reaches_ground_early():
    points = CrossSectionCalculator._trace_slope(0, 0, [(-10, 1), (10, 1)], [SlopeGrade(1, 5, 2)], 1)
    assert points == [(0, 0), (1, 1)]


def test_left_slope_selects_nearest_not_first_ground_segment():
    point = CrossSectionCalculator._find_slope_ground_intersect(
        0, 0, 1, -1, [(-6, 7), (-4, 3), (-2, 3), (0, 1)])
    assert point == pytest.approx((-3, 3))


def test_no_ground_intersection_cannot_snap_to_terrain_boundary():
    with pytest.raises(ValueError, match="未与地面相交"):
        CrossSectionCalculator._trace_slope(0, 0, [(-1, 10), (1, 10)], [SlopeGrade(1, math.inf, 0)], 1)


def test_finite_grades_not_reaching_ground_are_rejected():
    with pytest.raises(ValueError, match="尚未到达地面"):
        CrossSectionCalculator._trace_slope(0, 0, [(-10, 10), (10, 10)], [SlopeGrade(1, 2, 0)], 1)


@pytest.mark.parametrize("kind", [ChannelType.RECTANGULAR, ChannelType.CIRCULAR, ChannelType.SIPHON, ChannelType.CUSTOM])
def test_unsupported_types_do_not_silently_become_trapezoids(kind):
    section, design, slopes = _sample()
    design.channel_type = kind
    with pytest.raises(ValueError, match="显式结构外包"):
        CrossSectionCalculator().compute(section, design, slopes, 0)
    assert section.area_result is None


@pytest.mark.parametrize("height", [-1, 1])
def test_fill_channel_requires_explicit_embankment_geometry(height):
    section, design, slopes = _sample(ground_height=height)
    with pytest.raises(ValueError, match="渠堤"):
        CrossSectionCalculator().compute(section, design, slopes, 0)
    assert section.design_points == []


def test_lining_and_automatic_thickness_fill_are_rejected():
    section, design, slopes = _sample()
    design.lining_thickness = 0.3
    with pytest.raises(ValueError, match="结构厚度"):
        CrossSectionCalculator().compute(section, design, slopes, 0)
    design.lining_thickness = 0
    with pytest.raises(ValueError, match="显式材料"):
        CrossSectionCalculator().compute(section, design, slopes, 0,
                                         BackfillConfig(thickness=0.3, include_slope_backfill=True))


@pytest.mark.parametrize("ground", [[(0, 1), (0, 2)], [(1, 1), (0, 2)], [(0, math.nan), (1, 2)]])
def test_invalid_ground_line_is_rejected(ground):
    with pytest.raises(ValueError):
        signed_line_areas(ground, [(0, 0), (1, 0)])


def test_missing_ground_coverage_cannot_be_extrapolated():
    with pytest.raises(ValueError, match="未覆盖"):
        signed_line_areas([(0, 1), (1, 1)], [(-1, 0), (1, 0)])
