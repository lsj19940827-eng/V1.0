"""Public calculations cannot revive saved cross-section deduction settings."""
from copy import deepcopy

import pytest

from test_fixed_spacing_sections import source, terrain
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section
from 土石方计算.services.network_project import calculate_network_request
from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT, result_contract_is_current


def overlapping_inputs(multiple_routes=False):
    first = source(10.)
    second = deepcopy(first)
    if multiple_routes:
        first["route_id"] = "first"
        second["route_id"] = "second"
        return {"networks": [first, second]}
    second["assets"][0]["asset_id"] = "b"
    first["assets"].extend(second["assets"])
    return first


@pytest.mark.parametrize("multiple_routes", [False, True])
def test_workbench_recalculation_ignores_saved_deduction_without_mutating_inputs(multiple_routes):
    case = overlapping_inputs(multiple_routes)
    settings = {"overlap_policy": "spatial_union", "sampling_mode": "adaptive", "profile_step": 5.}
    before = deepcopy(settings)
    _, payload = calculate_workbench(terrain(), case, accuracy=settings)
    assert settings == before
    assert payload["inputs"]["accuracy"]["overlap_policy"] == "independent_sections"
    assert payload["validation"]["overlap_policy"] == "independent_sections"
    assert payload["excavation_volume"] == pytest.approx(174.8)
    assert payload["backfill_volume"] == pytest.approx(102.)
    assert payload["concrete_volume"] == pytest.approx(27.2)
    assert all(row["excavation_volume"] == pytest.approx(87.4) for row in payload["rows"])


def test_batch_network_request_keeps_full_sections_with_legacy_settings():
    settings = {"overlap_policy": "spatial_union", "profile_step": 5.}
    _, payload = calculate_network_request(terrain(), overlapping_inputs(), accuracy=settings)
    assert settings["overlap_policy"] == "spatial_union"
    assert payload["inputs"]["accuracy"]["overlap_policy"] == "independent_sections"
    assert payload["excavation_volume"] == pytest.approx(174.8)


@pytest.mark.parametrize("multiple_routes", [False, True])
def test_station_query_uses_current_full_area_with_legacy_settings(multiple_routes):
    case = overlapping_inputs(multiple_routes)
    identifier = "second::a" if multiple_routes else "b"
    settings = {"overlap_policy": "spatial_union"}
    record = query_workbench_section(terrain(), case, identifier, 5., accuracy=settings)
    assert settings == {"overlap_policy": "spatial_union"}
    assert record["roles"]["excavation"]["area"] == pytest.approx(8.74)
    assert record["roles"]["backfill"]["area"] == pytest.approx(5.1)
    assert record["overlap_diagnostics"]["overlap_policy"] == "independent_sections"


@pytest.mark.parametrize("contract", [COMPUTATION_CONTRACT,
    "workbench_engineering_sections_4.8_support_dn_aqueduct_frames"])
@pytest.mark.parametrize("policy", [None, "spatial_union"])
def test_current_contract_label_cannot_promote_historical_deducted_quantities(contract, policy):
    payload = {"calculation_contract": contract, "input_hash": "original-result-hash",
        "inputs": {"calculation_contract": contract, "accuracy": {"overlap_policy": policy},
            "workbench": {"networks": [], "pits": []}}, "excavation_volume": 87.4}
    before = deepcopy(payload)
    assert not result_contract_is_current(payload)
    assert payload == before
