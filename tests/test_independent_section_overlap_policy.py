"""Independent section takeoff keeps local quantities at overlapping routes."""
import math

import numpy as np
import pytest
from shapely.geometry import shape

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import NetworkAlignment, build_ip_alignment
from 土石方计算.services.network_section_calculator import (
    NetworkSectionCalculationError, calculate_network_sections,
)


def _terrain():
    return TINModel(np.array([[-100, -100, 10], [100, -100, 10],
                              [100, 100, 10], [-100, 100, 10]], float),
                    np.array([[0, 1, 2], [0, 2, 3]]))


def _asset(identifier="a", *, embankment=False):
    elevation = 10.5 if embankment else 8.
    return {"asset_id": identifier, "name": identifier, "workbench_geometry": True,
        "station_start": 0., "station_end": 10.,
        "section_type": "rectangular_channel" if embankment else "rectangular_culvert",
        "section": {"inner_width": 2., "inner_height": 1., "wall_thickness": .2,
            "base_thickness": .2, "roof_thickness": .2, "material": "concrete",
            "material_specs": {"concrete": {"material": "concrete", "grade": "C25"}}},
        "construction": {"target_mode": "union_terrain" if embankment else "restore_terrain",
            "working_space_left": .5, "working_space_right": .5,
            "bedding_thickness": .1, "bedding_extension": .2,
            "excavation_slope_left": 0., "excavation_slope_right": 0.,
            "bank_top_width_left": .5, "bank_top_width_right": .5,
            "bank_slope_left": .5, "bank_slope_right": .5},
        "profile_points": [{"station": 0., "elevation": elevation},
                           {"station": 10., "elevation": elevation}]}


def _calculate(assets, alignment=None, **options):
    return calculate_network_sections(_terrain(), {
        "alignment": alignment or build_ip_alignment([{"x": 0, "y": 0}, {"x": 10, "y": 0}]),
        "assets": assets}, profile_step=5., relative_tolerance=1e-6,
        absolute_tolerance=1e-7, max_refinements=2, terrain_event_policy="regular", **options)


def test_direct_calculator_keeps_spatial_union_as_compatible_default():
    result = _calculate([_asset("a"), _asset("b")])
    explicit = _calculate([_asset("a"), _asset("b")], overlap_policy="spatial_union")
    assert result.quantities == pytest.approx(explicit.quantities)
    assert result.quantities["excavation_volume"] == pytest.approx(87.4)
    assert result.quantities["backfill_volume"] == pytest.approx(51.)
    assert 0 < result.quantities["concrete_volume"] < 27.2
    assert result.assets[1]["excavation_volume"] == pytest.approx(0., abs=1e-9)
    assert result.validation["overlap_policy"] == "spatial_union"
    assert result.to_dict()["allocation_policy"] == "section_Z_interval_station_first_owner"


@pytest.mark.parametrize("embankment", [False, True])
def test_overlapping_sections_each_retain_complete_local_earth_and_materials(embankment):
    one = _calculate([_asset(embankment=embankment)], overlap_policy="independent_sections")
    two = _calculate([_asset("a", embankment=embankment), _asset("b", embankment=embankment)],
                     overlap_policy="independent_sections", material_joint_policy="section_union")
    for name, quantity in one.quantities.items():
        assert two.quantities[name] == pytest.approx(2 * quantity, abs=1e-8)
        assert all(row[name] == pytest.approx(quantity, abs=1e-8) for row in two.assets)
    if embankment:
        assert two.quantities["embankment_volume"] > 0
    else:
        assert two.quantities["excavation_volume"] == pytest.approx(174.8)
        assert two.quantities["backfill_volume"] == pytest.approx(102.)
    for section in two.sections:
        for role, metrics in section["roles"].items():
            assert metrics["weighted_area"] == pytest.approx(section["gross_weighted_areas"][role])
        fill = shape(section["roles"]["backfill"]["geometry"])
        assert fill.intersection(shape(section["structure_geometry"]["outer"])).area == pytest.approx(0)
        assert fill.intersection(shape(section["structure_geometry"]["materials"]["bedding"])).area == pytest.approx(0)
        assert section["overlap_diagnostics"]["foreign_sections_queried"] is False
        assert section["overlap_diagnostics"]["overlap_bands"] == 0
    assert all(abs(v) < 1e-9 for v in two.convergence_history[-1]["overlap_correction_volumes"].values())
    payload = two.to_dict()
    assert payload["allocation_policy"] == "independent_sections_no_overlap_deduction"
    assert payload["validation"]["overlap_method"] == "none_independent_sections"
    assert payload["input_metadata"]["overlap_policy"] == "independent_sections"
    assert any(d["code"] == "independent_section_quantities" for d in payload["diagnostics"])
    assert not any(d["code"] == "section_joint_approximation" for d in payload["diagnostics"])


def test_independent_sections_skip_foreign_preimages_and_cross_object_material_conflicts(monkeypatch):
    from 土石方计算.services.network_section_projection import Catalog

    first, second = _asset("a"), _asset("b")
    second["section"]["material_specs"]["concrete"]["grade"] = "C30"
    with pytest.raises(NetworkSectionCalculationError, match="等级不同"):
        _calculate([first, second])

    def reject_foreign_query(*args, **kwargs):
        raise AssertionError("Independent takeoff must not project into other sections")

    monkeypatch.setattr(Catalog, "preimages", reject_foreign_query)
    result = _calculate([first, second], overlap_policy="independent_sections")
    assert result.quantities["concrete_volume"] == pytest.approx(27.2)
    assert result.converged


def test_independent_sections_keep_true_curvature_and_sloping_pipe_axis_length():
    radius, sweep = 10., 4 * math.pi
    length = radius * sweep
    alignment = NetworkAlignment([{"kind": "arc", "station_start": 0., "station_end": length,
        "length": length, "center_xy": [0., 0.], "radius": radius,
        "start_angle": 0., "sweep_angle": sweep}], [])
    pipe = _asset()
    pipe.update(section_type="circular_siphon", station_end=length)
    pipe["section"] = {"inner_diameter": 1., "wall_thickness": .1,
                        "pipe_count": 1, "pipe_spacing": 0., "material": "concrete"}
    slope = .01
    pipe["profile_points"] = [{"station": 0., "elevation": 7.},
                               {"station": length, "elevation": 7. + slope * length}]
    result = _calculate([pipe], alignment, overlap_policy="independent_sections")
    assert result.quantities["concrete_volume"] == pytest.approx(
        math.pi * (.6**2 - .5**2) * math.hypot(1., slope) * length, rel=1e-9)
    assert all(s["roles"]["concrete"]["weighted_area"] == pytest.approx(
        s["gross_weighted_areas"]["concrete"]) for s in result.sections)
    assert result.validation["curvature_method"] == (
        "area_plus_first_lateral_moment_absolute_Jacobian_split_at_curvature_center")


def test_independent_sections_still_reject_material_overlap_inside_one_section():
    own = _asset()
    own["construction"]["encasement"] = {"bottom_thickness": .2}
    with pytest.raises(ValueError, match="垫层"):
        _calculate([own], overlap_policy="independent_sections")


def test_unknown_overlap_policy_is_rejected_before_calculation():
    with pytest.raises(NetworkSectionCalculationError, match="重叠计量口径"):
        _calculate([_asset()], overlap_policy="ignore_unknown_policy")
