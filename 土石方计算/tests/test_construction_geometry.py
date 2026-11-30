# -*- coding: utf-8 -*-
"""显式施工状态的手算面积与非法输入回归。"""
import math
import pytest
from shapely.geometry import Polygon, Point, box
from 土石方计算.core.construction_geometry import (
    ConstructionGeometryError, compute_construction_state,
)


def test_pure_cut_has_no_fill():
    original = box(0, 0, 10, 10)
    excavation = box(0, 8, 10, 10)
    result = compute_construction_state(original, excavation, box(0, 0, 10, 8), Polygon())
    assert result.excavation_area == pytest.approx(20)
    assert result.retained_area == pytest.approx(80)
    assert result.fill_area == 0


def test_pure_embankment_without_excavation():
    result = compute_construction_state(box(0, 0, 10, 2), Polygon(), box(0, 0, 10, 5), Polygon())
    assert result.excavation_area == 0
    assert result.fill_area == pytest.approx(30)
    assert result.embankment_area == pytest.approx(30)
    assert result.backfill_area == 0


def test_restored_buried_culvert_excludes_full_outer_envelope_and_cavity():
    original = box(0, 0, 10, 10)
    result = compute_construction_state(original, box(2, 2, 8, 10), original, box(3, 3, 7, 6))
    # 开挖宽六、高八；涵洞外包宽四、高三，内部空腔不另行填土。
    assert result.excavation_area == pytest.approx(48)
    assert result.fill_area == pytest.approx(36)
    assert result.fill.intersection(box(3, 3, 7, 6)).area == 0
    assert result.backfill_area == pytest.approx(36)
    assert result.embankment_area == 0
    assert result.excavation.intersection(result.fill).area == pytest.approx(36)


def test_restored_pipe_excludes_circular_outer_disk():
    original = box(0, 0, 10, 10)
    outer_pipe = Point(5, 5).buffer(1, quad_segs=256)
    result = compute_construction_state(original, box(3, 3, 7, 10), original, outer_pipe)
    assert result.excavation_area == pytest.approx(28)
    assert result.fill_area == pytest.approx(28-math.pi, abs=3e-5)
    assert result.fill.intersection(outer_pipe).area == 0


def test_occupancy_union_is_not_double_deducted():
    original = box(0, 0, 10, 10)
    result = compute_construction_state(original, box(2, 2, 8, 10), original,
                                        box(3, 3, 7, 6), box(2, 3, 5, 6))
    # 两个占位分别十二和九，交叠六；并集十五，回填三十三。
    assert result.excluded_occupancy.area == pytest.approx(15)
    assert result.fill_area == pytest.approx(33)


@pytest.mark.parametrize("target, occupancy", [
    (box(0, 0, 10, 10), box(1, 1, 3, 3)),
    (box(0, 0, 10, 9), Polygon()),
])
def test_insufficient_excavation_is_rejected(target, occupancy):
    with pytest.raises(ConstructionGeometryError, match="应挖未挖"):
        compute_construction_state(box(0, 0, 10, 10), Polygon(), target, occupancy)


def test_area_tolerance_only_allows_small_state_discrepancy():
    original = box(0, 0, 1, 1)
    target = box(0, 0, 1, 1-1e-10)
    result = compute_construction_state(original, Polygon(), target, Polygon())
    assert result.fill_area == 0
    with pytest.raises(ConstructionGeometryError, match="应挖未挖"):
        compute_construction_state(original, Polygon(), target, Polygon(), area_tolerance=1e-12)


@pytest.mark.parametrize("bad", [
    None, Point(0, 0),
    Polygon([(0, 0), (2, 2), (0, 2), (2, 0)]),
    Polygon([(0, 0, 1), (1, 0, 1), (0, 1, 1)]),
])
def test_invalid_regions_are_not_repaired_or_projected(bad):
    with pytest.raises(ConstructionGeometryError):
        compute_construction_state(bad, Polygon(), Polygon(), Polygon())


def test_target_is_required_and_no_default_restoration_is_assumed():
    with pytest.raises(ConstructionGeometryError, match="目标土体"):
        compute_construction_state(box(0, 0, 1, 1), Polygon(), None, Polygon())


@pytest.mark.parametrize("tolerance", [-1, math.inf, math.nan])
def test_invalid_tolerance_is_rejected(tolerance):
    with pytest.raises(ConstructionGeometryError, match="容差"):
        compute_construction_state(Polygon(), Polygon(), Polygon(), Polygon(), area_tolerance=tolerance)


def test_touching_excavation_returns_polygonal_empty_not_line():
    result = compute_construction_state(box(0, 0, 1, 1), box(1, 0, 2, 1), box(0, 0, 1, 1), Polygon())
    assert isinstance(result.excavation, Polygon)
    assert result.excavation.is_empty


def test_open_channel_crest_above_terrain_has_backfill_and_embankment():
    # 横断面单位米。施工图给定外侧填筑包络，不从水力净空推测渠堤。
    original = box(-5, 0, 5, 2)
    excavation = box(-3, 1, 3, 5)
    channel_outer_envelope = box(-1.5, 1, 1.5, 4)
    target = original.union(box(-3, 0, 3, 4))
    result = compute_construction_state(original, excavation, target, channel_outer_envelope)
    assert result.excavation_area == pytest.approx(6)
    assert result.backfill_area == pytest.approx(3)   # 原地面下：6 - 3
    assert result.embankment_area == pytest.approx(6)  # 原地面上：12 - 6
    assert result.fill_area == pytest.approx(9)
    assert result.fill.intersection(channel_outer_envelope).area == 0
    assert result.backfill.intersection(result.embankment).area == 0
    assert result.backfill.union(result.embankment).symmetric_difference(result.fill).area == 0


def test_cross_sloping_terrain_splits_fill_at_original_surface():
    original = Polygon([(-5, 0), (5, 0), (5, 4), (-5, 2)])
    excavation = box(-3, 1, 3, 6)
    target = original.union(box(-3, 0, 3, 4))
    occupancy = box(-1, 1, 1, 4)
    result = compute_construction_state(original, excavation, target, occupancy)
    assert result.excavation_area == pytest.approx(12)
    assert result.backfill_area == pytest.approx(8)
    assert result.embankment_area == pytest.approx(4)
    # 恢复回填全部处于原地面内，设计填筑全部处于原地面外。
    assert result.backfill.difference(original).area == 0
    assert result.embankment.intersection(original).area == 0


def test_parallel_siphon_pipes_and_bedding_are_counted_once():
    original = box(-5, 0, 5, 8)
    excavation = box(-3, 1, 3, 8)
    pipes = Point(-1, 3).buffer(0.8, quad_segs=256).union(
        Point(1, 3).buffer(0.8, quad_segs=256))
    bedding = box(-3, 1, 3, 1.5)
    result = compute_construction_state(original, excavation, original, pipes, bedding)
    assert result.excavation_area == pytest.approx(42)
    assert result.backfill_area == pytest.approx(42-3-2*math.pi*0.8**2, abs=3e-5)
    assert result.embankment_area == 0
    assert result.fill.intersection(pipes.union(bedding)).area == 0
