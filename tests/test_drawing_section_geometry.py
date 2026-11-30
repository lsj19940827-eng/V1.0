"""Drawing dimensions checked against hand geometry, not catalogue totals."""
from copy import deepcopy
import json
import math

import pytest
from shapely.geometry import LineString, box, shape

from 土石方计算.services.section_geometry import (
    add_foundation_materials, section_structure, structure_mapping, translate_structure,
)


def shihe_box():
    return {"asset_id": "shihe-test", "section_type": "rectangular_culvert",
            "workbench_geometry": True,
            "section": {"inner_width": 2.2, "inner_height": 2., "wall_thickness": .3,
                        "base_thickness": .3, "roof_thickness": .3, "inner_chamfers": .3}}


def mapeng_u():
    return {"asset_id": "mapeng-test", "section_type": "u_channel", "workbench_geometry": True,
            "section": {"inner_radius": .5, "inner_height": 1.4, "wall_thickness": .08,
                        "base_thickness": .08, "u_arc_angle_degrees": 152.,
                        "u_side_angle_degrees": 14., "component_specs": [
                {"component_id": "mortar", "name": "M10砂浆找平", "material": "mortar",
                 "grade": "M10", "unit": "m3", "geometry_kind": "outer_offset_layer",
                 "offset_m": 0., "thickness_m": .02},
                {"component_id": "membrane", "name": "0.5mm防渗膜", "material": "geomembrane",
                 "unit": "m2", "geometry_kind": "outer_surface", "offset_m": 0.,
                 "nominal_thickness_m": .0005}]}}


def test_shihe_haunches_and_c15_match_independent_hand_section():
    asset = shihe_box()
    original = deepcopy(asset)
    structure = add_foundation_materials(section_structure(asset, elevation=10.),
                                        {"bedding_extension": .3, "bedding_thickness": .1})
    # 2.8*2.6 minus 2.2*2.0 plus four triangular 0.30*0.30/2 haunches.
    assert structure["materials"]["concrete"].area == pytest.approx(3.06, abs=1e-12)
    assert structure["net_void"].area == pytest.approx(4.22, abs=1e-12)
    assert structure["materials"]["bedding"].area == pytest.approx(3.4*.1, abs=1e-12)
    assert structure["outer"].area == pytest.approx(2.8*2.6, abs=1e-12)
    assert structure["net_void"].bounds == pytest.approx((-1.1, 10., 1.1, 12.))
    assert asset == original
    # Source table rounded values: 290.64 m3 and 32.29 m3 for 94.98 m.
    assert round(structure["materials"]["concrete"].area*94.98, 2) == 290.64
    assert round(structure["materials"]["bedding"].area*94.98, 2) == 32.29


def test_asymmetric_chamfers_have_real_corners_and_legacy_singular_is_supported():
    asset = shihe_box()
    asset["section"]["inner_chamfers"] = {"bottom_left": [.2, .4], "top_right": [.3, .1]}
    structure = section_structure(asset)
    assert structure["materials"]["concrete"].area == pytest.approx(2.88+.2*.4/2+.3*.1/2)
    assert structure["materials"]["concrete"].intersection(box(-1.1, 0., -.9, .4)).area == pytest.approx(.04)
    del asset["section"]["inner_chamfers"]
    asset["section"]["inner_chamfer"] = .3
    assert section_structure(asset)["materials"]["concrete"].area == pytest.approx(3.06)


@pytest.mark.parametrize("chamfers", [-.3, {"bottom_left": [.3, 0.]},
    {"top_left": 1.2, "top_right": 1.2}, {"upper_left": .3}, {"bottom_right": [1., 2., 3.]}])
def test_impossible_or_ambiguous_chamfers_are_rejected(chamfers):
    asset = shihe_box()
    asset["section"]["inner_chamfers"] = chamfers
    with pytest.raises(ValueError, match="倒角"):
        section_structure(asset)


def _mapeng_outer_wetted_perimeter(radius, *, inner_radius=.5, height=1.4, arc_angle=152., side_angle=14.):
    # Arc centre stays at inner_radius; its radial ends and walls are tangent.
    theta = math.radians(arc_angle)
    half, alpha = theta/2, math.radians(side_angle)
    return theta*radius+2*(height-inner_radius+radius*math.cos(half))/math.cos(alpha)


def test_mapeng_mortar_uses_normal_layer_and_membrane_does_not_span_open_crown():
    asset = mapeng_u()
    original = deepcopy(asset)
    structure = add_foundation_materials(section_structure(asset, arc_segments=2048),
                                        {"bedding_thickness": .8, "bedding_extension": 3.})
    perimeter = _mapeng_outer_wetted_perimeter(.58)
    perimeter_derivative = math.radians(152.)+2*math.tan(math.radians(14.))
    expected_mortar = .02*perimeter+.02**2/2*perimeter_derivative
    mortar = structure["component_regions"]["mortar"]
    membrane = structure["component_surfaces"]["membrane"]
    assert mortar["geometry"].area == pytest.approx(expected_mortar, rel=2e-6)
    assert mortar["geometry"].bounds[1] == pytest.approx(-.1)
    assert membrane["geometry"].length == pytest.approx(perimeter, rel=2e-6)
    assert membrane["geometry"].intersection(LineString([(-10., 1.4), (10., 1.4)])).length == 0
    assert structure["materials"]["bedding"].is_empty
    assert mortar["geometry"].intersection(structure["outer"]).area < 1e-10
    assert structure["measured"].area == pytest.approx(mortar["geometry"].area)
    assert structure["occupancy"].area == pytest.approx(structure["outer"].area+expected_mortar, rel=2e-6)
    assert asset == original


def test_membrane_contact_face_is_explicit_and_geometry_survives_mapping_and_translation():
    asset = mapeng_u()
    spec = asset["section"]["component_specs"][1]
    del spec["offset_m"]
    spec["after_component_id"] = "mortar"
    structure = add_foundation_materials(section_structure(asset, arc_segments=1024), {})
    membrane = structure["component_surfaces"]["membrane"]
    assert membrane["offset_m"] == .02
    assert membrane["geometry"].length == pytest.approx(_mapeng_outer_wetted_perimeter(.6), rel=4e-6)
    moved = translate_structure(structure, 23.)
    saved = structure_mapping(moved)
    json.dumps(saved, allow_nan=False)
    assert shape(saved["component_regions"]["mortar"]["geometry"]).bounds[1] == pytest.approx(22.9)
    assert shape(saved["component_surfaces"]["membrane"]["geometry"]).length == pytest.approx(membrane["geometry"].length)
    assert moved["occupancy"].bounds[1] == pytest.approx(22.9)
    assert structure["occupancy"].bounds[1] == pytest.approx(-.1)


@pytest.mark.parametrize("actual_height", [1.151, 1.8])
def test_current_waterline_height_controls_geometry_and_old_drawing_height_is_reference_only(actual_height):
    asset = mapeng_u()
    asset["section"].update(inner_height=actual_height, structural_inner_height=1.4,
                            reference_dimensions={"inner_height": 1.4})
    original = deepcopy(asset)
    structure = add_foundation_materials(section_structure(asset, elevation=10., arc_segments=1024), {})
    assert asset == original
    assert structure["hydraulic_inner_height"] == actual_height
    assert structure["reference_dimensions"]["inner_height"] == 1.4
    assert structure["reference_dimensions"]["legacy_structural_inner_height"] == 1.4
    assert "structural_inner_height" not in structure
    assert structure["outer"].bounds[3] == pytest.approx(10.+actual_height)
    assert structure["net_void"].bounds[3] == pytest.approx(10.+actual_height)
    assert structure["component_surfaces"]["membrane"]["geometry"].length == pytest.approx(
        _mapeng_outer_wetted_perimeter(.58, height=actual_height), rel=4e-6)
    saved = structure_mapping(structure)
    assert saved["hydraulic_inner_height"] == actual_height
    assert saved["reference_dimensions"] == structure["reference_dimensions"]


def test_material_quantities_follow_changed_waterline_height():
    asset = mapeng_u()
    asset["section"].update(inner_height=1.151, structural_inner_height=1.4)
    short = section_structure(asset, arc_segments=2048)
    asset["section"]["inner_height"] = 1.8
    tall = section_structure(asset, arc_segments=2048)
    delta = 1.8-1.151
    cosine = math.cos(math.radians(14.))
    assert tall["materials"]["concrete"].area-short["materials"]["concrete"].area == pytest.approx(
        2*.08*delta/cosine, abs=1e-10)
    assert tall["component_regions"]["mortar"]["geometry"].area-short["component_regions"]["mortar"]["geometry"].area == pytest.approx(
        2*.02*delta/cosine, abs=1e-10)
    assert tall["component_surfaces"]["membrane"]["geometry"].length-short["component_surfaces"]["membrane"]["geometry"].length == pytest.approx(
        2*delta/cosine, abs=1e-10)


@pytest.mark.parametrize("radius,height,arc_angle,side_angle,lining", [
    (.8, 2.4, 120., 30., .11), (.35, .9, 180., 0., .06)])
def test_u_geometry_materials_and_laid_surface_use_current_radius_and_angles(radius, height, arc_angle, side_angle, lining):
    asset = mapeng_u()
    asset["section"].update(inner_radius=radius, inner_height=height,
        u_arc_angle_degrees=arc_angle, u_side_angle_degrees=side_angle,
        wall_thickness=lining, base_thickness=lining,
        reference_dimensions={"inner_radius": .5, "inner_height": 1.4,
                              "u_arc_angle_degrees": 152., "u_side_angle_degrees": 14.})
    original = deepcopy(asset)
    structure = section_structure(asset, arc_segments=2048)
    perimeter = _mapeng_outer_wetted_perimeter(radius, inner_radius=radius, height=height,
                                               arc_angle=arc_angle, side_angle=side_angle)
    derivative = math.radians(arc_angle)+2*math.tan(math.radians(side_angle))
    assert structure["materials"]["concrete"].area == pytest.approx(
        lining*perimeter+lining**2*derivative/2, rel=2e-6)
    assert structure["component_surfaces"]["membrane"]["geometry"].length == pytest.approx(
        perimeter+lining*derivative, rel=2e-6)
    assert structure["net_void"].bounds[3] == pytest.approx(height)
    assert structure["outer"].bounds[1] == pytest.approx(-lining)
    assert asset == original


@pytest.mark.parametrize("width,height,wall,base,roof,chamfer", [
    (1.6, 1.2, .2, .25, .18, .15), (3.4, 2.8, .4, .35, .3, .25)])
def test_box_dimensions_and_construction_thicknesses_are_parameters(width, height, wall, base, roof, chamfer):
    asset = shihe_box()
    asset["section"].update(inner_width=width, inner_height=height, wall_thickness=wall,
        base_thickness=base, roof_thickness=roof, inner_chamfers=chamfer,
        structural_inner_height=2., reference_dimensions={"inner_width": 2.2, "inner_height": 2.})
    structure = section_structure(asset)
    expected = (width+2*wall)*(height+base+roof)-width*height+2*chamfer**2
    assert structure["materials"]["concrete"].area == pytest.approx(expected, abs=1e-12)
    assert structure["net_void"].bounds == pytest.approx((-width/2, 0., width/2, height))


def test_components_reject_overlap_and_bad_contact_references():
    asset = mapeng_u()
    asset["section"]["component_specs"].append({**asset["section"]["component_specs"][0], "component_id": "duplicate"})
    with pytest.raises(ValueError, match="同一区域"):
        section_structure(asset)
    asset = mapeng_u()
    asset["section"]["component_specs"][1].update(after_component_id="missing")
    with pytest.raises(ValueError, match="前置材料"):
        section_structure(asset)


def test_external_layer_conflicting_with_bedding_is_rejected_before_double_counting():
    asset = shihe_box()
    asset["section"]["component_specs"] = [{"component_id": "mortar", "material": "mortar",
        "geometry_kind": "outer_offset_layer", "thickness_m": .02}]
    with pytest.raises(ValueError, match="垫层"):
        add_foundation_materials(section_structure(asset), {"bedding_thickness": .1})

