import math

import numpy as np
import pytest
from shapely.geometry import Polygon, box

from 土石方计算.core.site_excavation import (
    SiteExcavationConfig, SiteExcavationError, calculate_site,
)
from 土石方计算.models.section import SlopeGrade
from 土石方计算.models.terrain import TINModel


def plane(height=10, slope_x=0, *, width=30, origin=(0, 0)):
    xy = np.asarray([[-width, -width], [width, -width], [width, width], [-width, width]], dtype=float)
    z = height+slope_x*xy[:, 0]
    xy += origin
    return TINModel(np.column_stack([xy, z]), np.asarray([[0, 1, 2], [0, 2, 3]]))


def test_flat_vertical_pit_matches_exact_prism():
    result = calculate_site(plane(), SiteExcavationConfig(box(-2, -3, 2, 3), 7, [SlopeGrade(0, math.inf, 0)]))
    assert result.excavation_volume == pytest.approx(72)
    assert result.surface_fill_volume == 0
    assert result.backfill_volume is None
    assert result.converged
    assert result.to_dict()["kind"] == "site"


def test_sloped_square_matches_analytic_pyramid_integral():
    # At height h area is (4+2h)^2; integral from 0 to 3 is 156.
    result = calculate_site(plane(), SiteExcavationConfig(box(-2, -2, 2, 2), 7, [SlopeGrade(1, math.inf, 0)]))
    assert result.excavation_volume == pytest.approx(156, abs=1e-9)


def test_berm_is_real_area_jump_at_defined_grade_top():
    # h=0..1: (4+2h)^2; h=1..3 after 2m berm: (10+2(h-1))^2.
    result = calculate_site(plane(), SiteExcavationConfig(box(-2, -2, 2, 2), 7,
        [SlopeGrade(1, 1, 2), SlopeGrade(1, math.inf, 0)]))
    assert result.excavation_volume == pytest.approx(316, abs=1e-8)


def test_bottom_holes_are_preserved_at_every_layer():
    boundary = Polygon([(-2, -2), (2, -2), (2, 2), (-2, 2)],
                       holes=[[(-1, -1), (1, -1), (1, 1), (-1, 1)]])
    result = calculate_site(plane(), SiteExcavationConfig(boundary, 7, [SlopeGrade(0, math.inf, 0)]))
    assert result.excavation_volume == pytest.approx(36)
    assert result.bottom_boundary.area == pytest.approx(12)
    assert len(result.calculation_boundary.interiors) == 1
    result = calculate_site(plane(), SiteExcavationConfig(boundary, 7, [SlopeGrade(1, math.inf, 0)]))
    assert result.excavation_volume == pytest.approx(144)


def test_cut_and_bottom_surface_fill_are_separated():
    result = calculate_site(plane(height=0, slope_x=1), SiteExcavationConfig(box(-2, -1, 2, 1), 0,
        [SlopeGrade(0, math.inf, 0)], absolute_tolerance=1e-8, relative_tolerance=1e-8))
    assert result.excavation_volume == pytest.approx(4)
    assert result.surface_fill_volume == pytest.approx(4)
    assert result.backfill_volume is None


def test_missing_terrain_and_internal_hole_are_rejected():
    missing = plane(width=1)
    with pytest.raises(SiteExcavationError, match="缺测面积") as error:
        calculate_site(missing, SiteExcavationConfig(box(-2, -2, 2, 2), 7, [SlopeGrade(0, math.inf, 0)]))
    assert error.value.code == "missing_terrain"
    # Single triangle does not cover the square; a convex-hull fill is prohibited.
    missing.triangles = np.asarray([[0, 1, 2]])
    with pytest.raises(SiteExcavationError) as error:
        calculate_site(missing, SiteExcavationConfig(box(-.5, -.5, .5, .5), 7, [SlopeGrade(0, math.inf, 0)]))
    assert error.value.code == "missing_terrain"


def test_overlapping_faces_are_rejected():
    terrain = plane()
    terrain.triangles = np.asarray([[0, 1, 2], [0, 2, 3], [0, 1, 2]])
    with pytest.raises(SiteExcavationError) as error:
        calculate_site(terrain, SiteExcavationConfig(box(-2, -2, 2, 2), 7, [SlopeGrade(0, math.inf, 0)]))
    assert error.value.code == "overlapping_terrain"


def test_large_world_coordinates_keep_identical_volume():
    origin = (4_000_000, 30_000_000)
    result = calculate_site(plane(origin=origin), SiteExcavationConfig(
        box(origin[0]-2, origin[1]-2, origin[0]+2, origin[1]+2), 7, [SlopeGrade(1, math.inf, 0)]))
    assert result.excavation_volume == pytest.approx(156)


def test_remote_high_mountain_does_not_expand_local_pit():
    # Terrain is flat within the pit; a remote disconnected measured mountain is irrelevant.
    local = plane()
    points = np.vstack([local.points, [[1000, 1000, 1000], [1001, 1000, 1000], [1000, 1001, 1000]]])
    triangles = np.vstack([local.triangles, [[4, 5, 6]]])
    result = calculate_site(TINModel(points, triangles), SiteExcavationConfig(
        box(-2, -2, 2, 2), 7, [SlopeGrade(1, math.inf, 0)]))
    assert result.excavation_volume == pytest.approx(156)
    assert result.calculation_area == pytest.approx(100)


def test_terrain_beyond_bottom_is_included_by_verified_daylight_expansion():
    result = calculate_site(plane(height=10, slope_x=.2), SiteExcavationConfig(
        box(-2, -2, 2, 2), 7, [SlopeGrade(1, math.inf, 0)], relative_tolerance=1e-6, absolute_tolerance=1e-6))
    history = next(d["extent_history"] for d in result.diagnostics if d["code"] == "daylight_extent")
    assert len(history) >= 3
    assert history[-1]["local_required_height"] <= history[-1]["height"]+1e-9
    assert result.excavation_volume > 156


def test_cancellation_and_evaluation_limit_do_not_publish():
    config = SiteExcavationConfig(box(-2, -2, 2, 2), 7, [SlopeGrade(1, math.inf, 0)])
    with pytest.raises(SiteExcavationError) as error:
        calculate_site(plane(), config, cancelled=lambda: True)
    assert error.value.code == "cancelled"
    config.max_evaluations = 5
    config.grades = [SlopeGrade(1, 1, 2), SlopeGrade(1, math.inf, 0)]
    with pytest.raises(SiteExcavationError) as error:
        calculate_site(plane(), config)
    assert error.value.code == "evaluation_limit"
