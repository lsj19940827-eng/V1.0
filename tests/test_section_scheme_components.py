"""Project-specific profiles keep analytical area, location and material identity."""
from copy import deepcopy

import pytest
from shapely.geometry import box, Polygon

from 土石方计算.services.section_scheme_components import apply_scheme_profiles, validate_scheme_profile


def structure():
    outer, void = box(-1.2, 9.8, 1.2, 11.5), box(-1., 10., 1., 11.5)
    return {"outer": outer, "net_void": void, "materials": {"concrete": outer.difference(void)},
            "component_regions": {}, "component_surfaces": {}}


def test_retaining_wall_analytic_area_absolute_level_and_grade_are_independent():
    source = structure()
    asset = {"section": {"retaining_wall_profile": {"points": [[2,-1],[4,-1],[4,2],[3.5,2]],
              "material": "masonry", "grade": "M10", "reference": "inner_invert"}}}
    result = apply_scheme_profiles(source, asset, 10.)
    wall = result["component_regions"]["retaining_wall"]
    assert wall["geometry"].area == pytest.approx((2+.5)/2*3)
    assert wall["geometry"].bounds == pytest.approx((2,9,4,12))
    assert wall["material"] == "masonry" and wall["grade"] == "M10"
    assert wall["unit"] == "m3" and wall["occupies_space"]
    assert result["occupancy"].covers(wall["geometry"])
    assert not source["component_regions"]


def test_wedge_replacement_keeps_exact_profile_and_does_not_guess_grade():
    value = {"section": {"foundation_replacement_profile": [[-1.2,-.2],[1.2,-.2],[1.2,-1.2],[-1.2,-.7]]}}
    result = apply_scheme_profiles(structure(), value, 10.)
    region = result["component_regions"]["foundation_replacement_profile"]
    assert region["geometry"].area == pytest.approx(2.4 * (.5+1.) / 2)
    assert region["material"] == "concrete" and region["grade"] == ""
    assert region["geometry"].intersection(result["outer"]).area == 0


@pytest.mark.parametrize("points", [ [[0,0],[1,1],[0,1],[1,0]], [[0,0],[1,0],[2,0]], [[0,0],[float('nan'),1],[2,0]] ])
def test_invalid_profiles_are_rejected_without_geometry_repair(points):
    with pytest.raises(ValueError):
        validate_scheme_profile(points)


def test_overlap_with_net_void_or_lining_is_rejected_and_original_unchanged():
    original = structure()
    before = deepcopy(original)
    with pytest.raises(ValueError, match="占位重叠"):
        apply_scheme_profiles(original, {"section": {"retaining_wall_profile": [[0,0],[2,0],[2,2],[0,2]]}}, 10)
    assert original["outer"].equals(before["outer"])
    assert original["component_regions"] == {}


def test_two_material_profiles_cannot_double_count_the_same_region():
    points = [[2,0],[3,0],[3,2],[2,2]]
    with pytest.raises(ValueError, match="占位重叠"):
        apply_scheme_profiles(structure(), {"section": {"retaining_wall_profile": points,
                             "foundation_replacement_profile": points}}, 10)


def test_gabion_measures_fill_region_with_no_invented_mesh_quantity():
    result = apply_scheme_profiles(structure(), {"section": {"gabion_profile": [[2,0],[4,0],[4,1],[2,1]]}}, 10)
    region = result["component_regions"]["gabion"]
    assert region["section_measure"] == 2 and region["material"] == "rockfill"
    assert region["unit"] == "m3" and "mesh_quantity" not in region


def test_pipe_profile_uses_actual_inner_invert_not_pipe_axis():
    from shapely.geometry import Point
    outer, void = Point(0,10).buffer(1.), Point(0,10).buffer(.8)
    source = {"outer":outer,"net_void":void,"materials":{"concrete":outer.difference(void)}}
    result = apply_scheme_profiles(source,{"section_type":"circular_siphon", "section":{
        "gabion_profile":[[2,-1],[3,-1],[3,0],[2,0]]}},elevation=10)
    assert result["component_regions"]["gabion"]["geometry"].bounds == pytest.approx((2,8.2,3,9.2))


def test_gabion_and_large_rockfill_are_separate_material_quantities_and_cannot_overlap():
    asset = {"section": {"gabion_profile":[[2,0],[3,0],[3,1],[2,1]],
                         "rockfill_profile":[[3,0],[5,0],[5,.8],[3,.8]]}}
    result=apply_scheme_profiles(structure(),asset,10)
    assert result["component_regions"]["gabion"]["section_measure"] == 1.
    assert result["component_regions"]["rockfill"]["section_measure"] == pytest.approx(1.6)
    asset["section"]["rockfill_profile"]=[[2,0],[4,0],[4,.8],[2,.8]]
    with pytest.raises(ValueError,match="占位重叠"):
        apply_scheme_profiles(structure(),asset,10)
