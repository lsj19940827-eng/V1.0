"""Area integration regression for very close and dense terrain breakpoints."""
import math

import pytest

from 土石方计算.core.cross_section import signed_line_areas


@pytest.mark.parametrize("left", [1.0, -1.0, 1000000.0])
def test_adjacent_float_offsets_have_a_valid_area_without_a_float_midpoint(left):
    right = math.nextafter(left, math.inf)
    area = signed_line_areas([(left, 2.0), (right, 2.0)],
                             [(left, 0.0), (right, 0.0)])
    assert area.excavation_area == 2*(right-left)
    assert area.fill_area == 0


def test_adjacent_float_crossing_retains_separate_cut_and_fill():
    left = 1.0
    right = math.nextafter(left, math.inf)
    area = signed_line_areas([(left, -2.0), (right, 2.0)],
                             [(left, 0.0), (right, 0.0)])
    assert area.excavation_area == (right-left)/2
    assert area.fill_area == (right-left)/2


def test_internal_vertical_wall_preserves_both_one_sided_design_elevations():
    area = signed_line_areas([(0, 1), (1, 1), (2, 1)],
                             [(0, 0), (1, 0), (1, 2), (2, 2)])
    assert area.excavation_area == pytest.approx(1)
    assert area.fill_area == pytest.approx(1)


def test_dense_alternating_ground_retains_every_small_cut_and_fill_region():
    # Each two-metre triangular wave encloses 0.5 m2 cut and 0.5 m2 fill.
    count = 10000
    ground = [(float(i), 1.0 if i % 2 else -1.0) for i in range(count+1)]
    area = signed_line_areas(ground, [(0, 0), (count, 0)])
    assert area.excavation_area == pytest.approx(count/4)
    assert area.fill_area == pytest.approx(count/4)


def test_dense_design_and_ground_use_their_own_offset_partitions():
    ground = [(float(i), float(i)) for i in range(101)]
    design = [(i/2, 50.0) for i in range(201)]
    area = signed_line_areas(ground, design)
    assert area.excavation_area == pytest.approx(1250)
    assert area.fill_area == pytest.approx(1250)
