"""恢复回填、设计填筑分项随真实断面积分，未知分项不得伪装为零。"""
import math

import pytest

from 土石方计算.core.volume_calculator import VolumeCalculator
from 土石方计算.models.alignment import Alignment
from 土石方计算.models.section import CrossSectionData, SectionAreaResult


def section(station, *, fill, backfill=None, embankment=None):
    return CrossSectionData(station, [], [], [], area_result=SectionAreaResult(
        station, excavation_total=5, fill_area=fill,
        backfill_area=backfill, embankment_area=embankment))


def alignment():
    return Alignment.from_polyline_points([(0, 0), (10, 0)])


def test_average_section_preserves_each_fill_component():
    result = VolumeCalculator().compute_all([
        section(0, fill=3, backfill=1, embankment=2),
        section(10, fill=7, backfill=3, embankment=4),
    ], alignment())
    assert result.total_backfill_avg == pytest.approx(20)
    assert result.total_embankment_avg == pytest.approx(30)
    assert result.total_fill_avg == pytest.approx(50)
    assert result.total_backfill_prismatoid == pytest.approx(20)
    assert result.total_embankment_prismatoid == pytest.approx(30)


def test_actual_midpoint_integrates_backfill_and_embankment_separately():
    result = VolumeCalculator().compute_prismatoid_precise([
        section(0, fill=3, backfill=1, embankment=2),
        section(10, fill=7, backfill=3, embankment=4),
    ], [section(5, fill=12, backfill=8, embankment=4)], alignment())
    assert result.total_backfill_prismatoid == pytest.approx(60)
    assert result.total_embankment_prismatoid == pytest.approx(110/3)
    assert result.total_fill_prismatoid == pytest.approx(290/3)
    assert result.total_backfill_avg == pytest.approx(20)
    assert result.total_embankment_avg == pytest.approx(30)


def test_surface_difference_fill_remains_unclassified():
    result = VolumeCalculator().compute_all([
        section(0, fill=3), section(10, fill=3),
    ], alignment())
    assert result.total_fill_avg == pytest.approx(30)
    assert result.total_backfill_avg is None
    assert result.total_embankment_avg is None
    assert result.total_backfill_prismatoid is None
    assert result.total_embankment_prismatoid is None


def test_unclassified_midpoint_does_not_hide_endpoint_breakdown():
    result = VolumeCalculator().compute_prismatoid_precise([
        section(0, fill=3, backfill=1, embankment=2),
        section(10, fill=3, backfill=1, embankment=2),
    ], [section(5, fill=6)], alignment())
    assert result.total_backfill_avg == pytest.approx(10)
    assert result.total_embankment_avg == pytest.approx(20)
    assert result.total_backfill_prismatoid is None
    assert result.total_embankment_prismatoid is None


def test_pure_cut_section_needs_no_additional_breakdown():
    result = VolumeCalculator().compute_all([
        section(0, fill=0), section(10, fill=3, backfill=1, embankment=2),
    ], alignment())
    assert result.total_backfill_avg == pytest.approx(5)
    assert result.total_embankment_avg == pytest.approx(10)


@pytest.mark.parametrize("backfill, embankment", [(1, None), (None, 1), (-1, 4),
                                                (math.nan, 3), (math.inf, 3), (1, 1)])
def test_invalid_or_unbalanced_fill_components_are_rejected(backfill, embankment):
    with pytest.raises(ValueError, match="面积|之和"):
        VolumeCalculator().compute_all([
            section(0, fill=3, backfill=backfill, embankment=embankment),
            section(10, fill=3),
        ], alignment())


def test_mixed_classified_and_unclassified_segments_do_not_understate_totals():
    result = VolumeCalculator().compute_all([
        section(0, fill=3, backfill=1, embankment=2),
        section(5, fill=3, backfill=1, embankment=2),
        section(10, fill=3),
    ], alignment())
    assert result.segments[0].backfill_avg == pytest.approx(5)
    assert result.segments[1].backfill_avg is None
    assert result.total_backfill_avg is None
    assert result.total_embankment_avg is None
    assert result.total_fill_avg == pytest.approx(30)
