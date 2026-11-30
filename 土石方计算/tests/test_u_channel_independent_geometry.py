"""Independent hydraulic anchors, normal offsets and analytic U-section areas."""
from copy import deepcopy
import math
import numpy as np
import pytest
from shapely.geometry import LineString, Polygon
from app_渠系计算前端.section_shapes import build_open_channel_u_shape
from calc_渠系计算算法内核.明渠设计 import _u_arc_geometry
from 土石方计算.services.construction_templates import _section_outer
from 土石方计算.services.contracts import ConstructionInputError


def section(**changes):
    return {"inner_radius": .5, "inner_height": 1.5, "wall_thickness": .2,
            "base_thickness": .9, "u_arc_angle_degrees": 152, "u_side_angle_degrees": 14, **changes}


def analytic_tangent_areas(radius, theta_degrees, height, thickness):
    half = math.radians(theta_degrees)/2
    alpha = math.pi/2-half
    slope = math.tan(alpha)
    join = radius*(1-math.cos(half))
    upper = height-join
    inner_area = radius**2*(half-math.sin(half)*math.cos(half)) + 2*radius*math.sin(half)*upper+slope*upper**2
    outer_radius = radius+thickness
    outer_join = radius-outer_radius*math.cos(half)
    upper = height-outer_join
    outer_area = outer_radius**2*(half-math.sin(half)*math.cos(half)) + 2*outer_radius*math.sin(half)*upper+slope*upper**2
    return inner_area, outer_area


def test_mapeng_152_14_preserves_original_hydraulic_anchors_and_normal_wall():
    data = section()
    frozen = deepcopy(data)
    ring, metadata = _section_outer("u_channel", data, 128)
    shape = Polygon(ring[0])
    assert data == frozen and shape.is_valid and shape.exterior.is_ccw
    source = build_open_channel_u_shape(.5, 14, 152, 1.5)
    inner_join, inner_top = source.lines[0].points
    alpha = math.radians(14)
    normal = np.array([math.cos(alpha), -math.sin(alpha)])
    expected_join = np.asarray(inner_join)+.2*normal
    expected_top = np.asarray(inner_top)+np.array([.2/math.cos(alpha), 0])
    points = np.asarray(ring[0][:-1])
    assert min(np.linalg.norm(points-expected_join, axis=1)) < 1e-14
    assert min(np.linalg.norm(points-expected_top, axis=1)) < 1e-14
    assert shape.bounds == pytest.approx((-expected_top[0], -.2, expected_top[0], 1.5), abs=1e-14)
    arc = points[points[:, 1] <= expected_join[1]+1e-13]
    assert np.linalg.norm(arc-np.array([0, .5]), axis=1) == pytest.approx(np.full(len(arc), .7), abs=1e-14)
    side_offset = np.dot(expected_top-np.asarray(inner_top), normal)
    assert side_offset == pytest.approx(.2, abs=1e-14)
    assert metadata["height"] == 1.5


def test_mapeng_hand_area_and_existing_hydraulic_area_match_without_using_template_formula():
    inner, outer = analytic_tangent_areas(.5, 152, 1.5, .2)
    hydraulic_area, _, hydraulic_width = _u_arc_geometry(.5, 14, 152, 1.5)
    assert hydraulic_area == pytest.approx(inner, abs=1e-14)
    ring, _ = _section_outer("u_channel", section(), 512)
    shape = Polygon(ring[0])
    # Circular chords lie inside the exact circular arc; the upper straight
    # walls and top are exact. A 512-segment request resolves this below 1e-5m².
    assert 0 < outer-shape.area < 1e-5
    assert shape.bounds[2]*2-hydraulic_width == pytest.approx(.4/math.cos(math.radians(14)), abs=1e-14)
    assert outer-inner > 0


@pytest.mark.parametrize("segments", [32, 64, 128])
def test_missing_angles_and_180_0_are_compatible_with_previous_semicircle(segments):
    data = section()
    data.pop("u_arc_angle_degrees"); data.pop("u_side_angle_degrees")
    default, _ = _section_outer("u_channel", data, segments)
    explicit, _ = _section_outer("u_channel", {**data, "u_arc_angle_degrees": 180, "u_side_angle_degrees": 0}, segments)
    old = [(.7*math.cos(math.pi+i*math.pi/segments), .5+.7*math.sin(math.pi+i*math.pi/segments))
           for i in range(segments+1)]+[(.7, 1.5), (-.7, 1.5)]
    assert default == explicit
    assert Polygon(default[0]).hausdorff_distance(Polygon(old)) < 1e-14
    assert Polygon(default[0]).area == pytest.approx(Polygon(old).area, abs=1e-14)


@pytest.mark.parametrize("theta,alpha", [(120, 20), (152, 0), (152, 30), (270, 0), (350, 10)])
def test_independent_non_tangent_walls_remain_parallel_with_normal_thickness(theta, alpha):
    data = section(u_arc_angle_degrees=theta, u_side_angle_degrees=alpha)
    ring, _ = _section_outer("u_channel", data, 128)
    polygon = Polygon(ring[0])
    source = build_open_channel_u_shape(.5, alpha, theta, 1.5)
    a, b = map(np.asarray, source.lines[0].points)
    normal = np.array([math.cos(math.radians(alpha)), -math.sin(math.radians(alpha))])
    expected_top = b+np.array([.2/math.cos(math.radians(alpha)), 0])
    assert polygon.is_valid and polygon.bounds[3] == 1.5
    points = np.asarray(ring[0][:-1])
    # For arcs exceeding 180 degrees the widest point is below the crown.
    top_points = points[points[:, 1] == 1.5]
    assert top_points[:, 0].max() == pytest.approx(expected_top[0], abs=1e-13)
    right = points[(points[:, 0] > 0) & (np.abs(np.linalg.norm(points-[0, .5], axis=1)-.7) < 1e-12)]
    join = right[np.argmax(right[:, 1])]
    assert np.dot(join-a, normal) == pytest.approx(.2, abs=1e-13)
    assert np.dot(expected_top-b, normal) == pytest.approx(.2, abs=1e-13)
    assert LineString([join, expected_top]).distance(LineString([a, b])) == pytest.approx(.2, abs=1e-13)


def test_shallow_non_semicircle_height_is_checked_against_actual_arc_not_radius():
    ring, _ = _section_outer("u_channel", section(inner_height=.4), 128)
    assert Polygon(ring[0]).bounds[3] == .4
    with pytest.raises(ConstructionInputError, match="底弧段高度"):
        _section_outer("u_channel", section(inner_height=.3), 128)


def test_u_bottom_normal_wall_thickness_retains_old_semantics_independent_of_base_field():
    first, _ = _section_outer("u_channel", section(base_thickness=.1), 128)
    second, _ = _section_outer("u_channel", section(base_thickness=9), 128)
    assert first == second and min(p[1] for p in first[0]) == pytest.approx(-.2, abs=1e-15)


def test_reentrant_arc_outer_circle_is_clipped_at_actual_low_crown_height():
    radius, thickness, height = .5, .2, 1.0
    ring, _ = _section_outer("u_channel", section(u_arc_angle_degrees=350,
        u_side_angle_degrees=0, inner_height=height), 512)
    points = np.asarray(ring[0][:-1])
    assert points[:, 1].max() == height
    # Here the parallel side walls lie inside the outward circular arc. The
    # actual top is a horizontal cut of the circle, not a raised wall crest.
    outer_radius = radius+thickness
    y = height-radius
    cap_halfwidth = math.sqrt(outer_radius**2-y**2)
    top = points[points[:, 1] == height]
    assert sorted(top[:, 0]) == pytest.approx([-cap_halfwidth, cap_halfwidth], abs=1e-14)
    exact = outer_radius**2*(math.pi/2+math.asin(y/outer_radius))+y*cap_halfwidth
    assert 0 < exact-Polygon(ring[0]).area < 2e-5
