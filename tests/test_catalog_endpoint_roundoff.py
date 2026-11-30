"""Asset ends remain queryable when a sub-ULP zero-XY plan residue is omitted."""
from copy import deepcopy

import numpy as np
import pytest

from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.network_section_projection import Catalog
from 土石方计算.services.network_section_calculator import calculate_network_sections, section_result_publishable
from test_fixed_spacing_sections import source, terrain


def tail_case():
    case = source()
    end = 45. + 7.548806024715304e-11
    case["alignment"] = NetworkAlignment([
        {"kind": "line", "station_start": 0., "station_end": 20., "length": 20.,
         "start_xy": [0., 0.], "end_xy": [20., 0.], "tangent_angle": 0.},
        {"kind": "line", "station_start": 20., "station_end": 45., "length": 25.,
         "start_xy": [20., 0.], "end_xy": [45., 0.], "tangent_angle": 0.},
        {"kind": "line", "station_start": 45., "station_end": end, "length": end - 45.,
         "start_xy": [45., 0.], "end_xy": [45., 0.], "tangent_angle": 0.}], [])
    case["assets"][0]["station_end"] = end
    case["assets"][0]["profile_points"][-1]["station"] = end
    return case


def test_part_lookup_and_frame_share_the_legitimate_zero_xy_tail_endpoint():
    case = tail_case()
    asset = case["assets"][0]
    before = deepcopy(asset)
    catalog = Catalog(case["alignment"], case["assets"], [0., 0.], {"a": 10.})
    assert len(catalog.parts) == 2
    assert catalog.part_at("a", asset["station_end"], "left") == 1
    assert catalog.endpoint_station("a", asset["station_end"]) == 45.
    center, tangent, curvature = catalog.center_tangent_curvature(1, asset["station_end"])
    assert np.array_equal(center, [45., 0.]) and np.array_equal(tangent, [1., 0.]) and curvature == 0.
    assert asset == before
    assert catalog.part_at("a", 20., "left") == 0
    assert catalog.part_at("a", 20., "right") == 1
    assert catalog.part_at("a", 20. - 5e-8, "right") == 0
    assert catalog.part_at("a", 20. + 5e-8, "left") == 1
    with pytest.raises(ValueError, match="Station is outside"):
        catalog.part_at("a", 45. + 2e-7, "left")
    with pytest.raises(ValueError, match="Station is outside"):
        catalog.center_tangent_curvature(1, 45. + 2e-7)


def test_fixed_20m_sections_use_physical_endpoint_without_extra_station_or_extrapolation():
    case = tail_case()
    before = deepcopy(case["alignment"].to_dict())
    result = calculate_network_sections(terrain(), case, sampling_mode="fixed", profile_step=20.,
                                        overlap_policy="independent_sections")
    assert result.publishable
    assert section_result_publishable(result.to_dict())
    assert [row["station"] for row in result.sections] == [0., 20., 40., 45.]
    assert sum(row["length"] for row in result.segments) == 45.
    assert result.assets[0]["station_end"] == 45.
    assert result.validation["section_endpoint_adjustments"][0]["original_source_range"][-1] > 45.
    assert case["alignment"].to_dict() == before
    assert case["assets"][0]["station_end"] > 45.


def test_a_real_chainage_length_with_zero_xy_is_still_rejected():
    case = tail_case()
    tail = case["alignment"].elements[-1]
    tail.update(station_end=45.001, length=.001)
    case["assets"][0]["station_end"] = 45.001
    with pytest.raises(ValueError, match="超过坐标精度"):
        Catalog(case["alignment"], case["assets"], [0., 0.], {"a": 10.})
