import math
import copy

import numpy as np
import pytest

from 土石方计算.models.alignment import Alignment
from 土石方计算.models.section import DesignProfile, ExcavationSlope, SlopeGrade
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.independent_calculator import (
    ConstructionSection, IndependentCalculationError, LinearCalculationConfig, calculate_linear,
)


def terrain(height=10, cross_slope=0, *, width=10):
    xy = np.asarray([[-1, -width], [11, -width], [11, width], [-1, width]], dtype=float)
    return TINModel(np.column_stack([xy, height+cross_slope*xy[:, 1]]), np.asarray([[0, 1, 2], [0, 2, 3]]))


def config(kind="rectangular_trench", *, elevation=8):
    return LinearCalculationConfig(
        DesignProfile(station_elevation_table={0: elevation, 10: elevation}),
        ConstructionSection(kind, bottom_width=2, height=1, left_ratio=1, right_ratio=1),
        ExcavationSlope(0, 10, [SlopeGrade(0, math.inf, 0)], [SlopeGrade(0, math.inf, 0)]),
        left_width=5, right_width=5, initial_interval=10,
        relative_tolerance=1e-8, absolute_tolerance=1e-8)


def line():
    return Alignment.from_polyline_points([(0, 0), (10, 0)])


def test_vertical_trench_uses_construction_floor_and_exact_midpoints():
    result = calculate_linear(terrain(), line(), config())
    assert result.excavation_volume == pytest.approx(40)
    assert result.backfill_volume is None
    assert result.surface_fill_volume == 0
    assert result.volume_result.prismatoid_source == "actual_mid_sections"
    assert result.converged
    assert any(section.station == 5 for section in result.sections)
    serialized = result.to_dict()
    assert serialized["schema"] == "1.0"
    assert serialized["sections"][0]["area_result"]["backfill_area"] is None


def test_trapezoidal_excavation_volume_matches_area():
    # Design shoulder at z=9, floor z=8, ground z=10: area 3+4=7 m².
    result = calculate_linear(terrain(), line(), config("trapezoidal_channel"))
    assert result.excavation_volume == pytest.approx(70)


def test_half_fill_without_complete_construction_state_is_rejected():
    with pytest.raises(IndependentCalculationError) as error:
        calculate_linear(terrain(height=8, cross_slope=1), line(), config())
    assert error.value.code == "missing_construction_state"


def test_explicit_surface_separates_cut_fill_and_backfill():
    settings = config()
    settings.section = ConstructionSection("explicit_surface", relative_points=[(-2, 0), (2, 0)])
    result = calculate_linear(terrain(height=8, cross_slope=1), line(), settings)
    assert result.excavation_volume == pytest.approx(20)
    assert result.surface_fill_volume == pytest.approx(20)
    assert result.backfill_volume is None


def test_missing_terrain_is_not_accepted_as_zero_volume():
    with pytest.raises(IndependentCalculationError) as error:
        calculate_linear(terrain(width=2), line(), config())
    assert error.value.code == "missing_terrain"


def test_profile_does_not_extrapolate_endpoint_elevations():
    settings = config()
    settings.design_profile = DesignProfile(station_elevation_table={2: 8, 8: 8})
    with pytest.raises(IndependentCalculationError) as error:
        calculate_linear(terrain(), line(), settings)
    assert error.value.code == "missing_design"


def rectangle(x0, z0, x1, z1):
    return [(x0, z0), (x1, z0), (x1, z1), (x0, z1), (x0, z0)]


def prepared(station):
    return {"station": station, "domain": [rectangle(-5, 0, 5, 12)],
            "excavation": [rectangle(-2, 8, 2, 12)],
            "permanent": [rectangle(-.5, 8, .5, 9)],
            "measured": [rectangle(-2, 8, 2, 8.5)],
            "open_air": [], "target": [], "target_mode": "restore_terrain"}


def test_explicit_construction_state_separates_real_backfill_and_occupancy_union():
    settings = LinearCalculationConfig(geometry_section_provider=prepared,
        left_width=5, right_width=5, initial_interval=10,
        relative_tolerance=1e-8, absolute_tolerance=1e-8)
    result = calculate_linear(terrain(), line(), settings)
    assert result.excavation_volume == pytest.approx(80)
    # Excavation area 8 minus occupancy union (1+2-.5)=2.5 is 5.5.
    assert result.backfill_volume == pytest.approx(55)
    assert result.embankment_volume == 0
    assert result.surface_fill_volume is None
    assert result.sections[0].area_result.design_invert_elevation == 8
    assert result.volume_result.total_backfill_prismatoid == pytest.approx(55)
    assert result.volume_result.total_embankment_prismatoid == 0
    payload = result.to_dict()
    assert payload["total_fill_volume"] == pytest.approx(55)
    assert sum(s["total_fill_volume"] for s in payload["segments"]) == pytest.approx(55)
    assert all(s["area_result"]["backfill_area"] == pytest.approx(5.5) for s in payload["sections"])


def test_prepared_section_list_interpolates_only_same_topology():
    settings = LinearCalculationConfig(geometry_sections=[prepared(0), prepared(10)], left_width=5, right_width=5)
    result = calculate_linear(terrain(), line(), settings)
    assert result.backfill_volume == pytest.approx(55)
    settings.geometry_sections[1]["target_mode"] = "finished_profile"
    with pytest.raises(IndependentCalculationError) as error:
        calculate_linear(terrain(), line(), settings)
    assert error.value.code == "incompatible_sections"


def test_cancellation_does_not_publish_and_progress_is_delivered():
    with pytest.raises(IndependentCalculationError) as error:
        calculate_linear(terrain(), line(), config(), cancelled=lambda: True)
    assert error.value.code == "cancelled"
    progress = []
    result = calculate_linear(terrain(), line(), config(), progress=lambda *args: progress.append(args))
    assert result.converged
    assert progress[-1][0] == "complete"


def test_false_chainage_length_is_rejected():
    alignment = Alignment.from_station_table([(0, 0, 0), (20, 10, 0)])
    with pytest.raises(IndependentCalculationError, match="里程"):
        calculate_linear(terrain(), alignment, config())


@pytest.mark.parametrize("rows", [
    [(0,0,0),(5,5,0),(10,0,0)],                    # 同一槽往返，旧算法会重复计量。
    [(0,0,0),(5,5,0),(10,5,5)],                    # 直角转折。
    [(0,0,0),(5,3,4),(9,3,0),(14,0,4)],            # 自交路线，各段真实长度均有效。
    [(0,0,0),(5,3,4),(10,7,7)],                    # 已离散平面曲线。
])
def test_retracing_turning_and_self_crossing_alignments_are_rejected(rows):
    alignment = Alignment.from_station_table(rows)
    with pytest.raises(IndependentCalculationError) as error:
        calculate_linear(terrain(), alignment, config())
    assert error.value.code == "unsupported_alignment"
    assert "共向共线" in str(error.value)


@pytest.mark.parametrize("end_station", [10.0002,10.05,math.sqrt(125)])
def test_small_chainage_mismatch_and_space_curve_arc_length_are_rejected(end_station):
    # 旧有5%松限会把部分曲线里程当成平面直线长度。
    alignment = Alignment.from_station_table([(0,0,0),(end_station,10,0)])
    with pytest.raises(IndependentCalculationError,match="平面弦长") as error:
        calculate_linear(terrain(),alignment,config())
    assert error.value.code == "unsupported_alignment"


def test_forward_collinear_multiple_vertices_keep_correct_quantity():
    alignment = Alignment.from_station_table([(0,0,0),(3,3,0),(10,10,0)])
    result = calculate_linear(terrain(),alignment,config())
    assert result.excavation_volume == pytest.approx(40)
    assert any(s.station == 3 for s in result.sections)


def test_collinear_route_at_survey_coordinates_respects_rounding_tolerance():
    origin = (624500.12345678,3481500.12345678)
    ground = terrain()
    ground.points[:,:2] += origin
    alignment = Alignment.from_station_table([(100,origin[0],origin[1]),
        (103,origin[0]+3,origin[1]),(110,origin[0]+10,origin[1])])
    settings = config()
    settings.design_profile.station_elevation_table = {100:8,110:8}
    settings.slope_config.start_station,settings.slope_config.end_station = 100,110
    result = calculate_linear(ground,alignment,settings)
    assert result.excavation_volume == pytest.approx(40,abs=1e-7)


def test_source_section_variation_marker_is_rejected_through_request_service():
    from 土石方计算.services.independent_project import calculate_request
    # 声明直线只解决平面几何，不能把同段不同施工尺寸变成一致尺寸。
    inputs = {"mode":"asset","asset":{"asset_id":"changing-section","enabled":True,
        "section_type":"trapezoidal_channel","section_variation_requires_resolution":True,
        "alignment":{"plan_geometry":"explicit_polyline","station_basis":"user_defined",
            "plan_points":[{"station":0,"x":0,"y":0},{"station":10,"x":10,"y":0}]}}}
    before = copy.deepcopy(inputs)
    with pytest.raises(ValueError,match="尺寸冲突"):
        calculate_request(terrain(),inputs)
    assert inputs == before


def test_narrow_ridge_between_uniform_sections_is_not_missed():
    xs = [-1, 4, 4.37, 4.4, 11]
    heights = [10, 10, 11, 10, 10]
    points = np.asarray([(x, y, z) for x, z in zip(xs, heights) for y in (-10, 10)])
    triangles = np.asarray([(2*i, 2*i+2, 2*i+3) for i in range(4)]
                           + [(2*i, 2*i+3, 2*i+1) for i in range(4)])
    result = calculate_linear(TINModel(points, triangles), line(), config())
    assert result.excavation_volume == pytest.approx(40.4, abs=1e-8)
    assert any(abs(section.station-4.37) < 1e-7 for section in result.sections)


def test_nonconvergence_and_mid_calculation_cancel_do_not_publish():
    def nonlinear(station):
        section = prepared(station)
        section["permanent"] = section["measured"] = []
        section["excavation"] = [rectangle(-1, 8-(station/10)**4, 1, 12)]
        return section
    settings = LinearCalculationConfig(geometry_section_provider=nonlinear,
        left_width=5, right_width=5, initial_interval=10,
        relative_tolerance=1e-12, absolute_tolerance=1e-12, max_refinements=1)
    with pytest.raises(IndependentCalculationError) as error:
        calculate_linear(terrain(), line(), settings)
    assert error.value.code == "not_converged"
    cancellation = {"value": False}
    def progress(stage, *_):
        if stage == "convergence":
            cancellation["value"] = True
    with pytest.raises(IndependentCalculationError) as error:
        calculate_linear(terrain(), line(), config(), progress=progress, cancelled=lambda: cancellation["value"])
    assert error.value.code == "cancelled"
