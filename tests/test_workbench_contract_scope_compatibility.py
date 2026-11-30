from copy import deepcopy

import pytest

from 土石方计算.services.earthwork_scope import trenchless_exclusion, trenchless_excavation_quantities
from 土石方计算.services.network_section_calculator import ROLES, section_result_publishable
from 土石方计算.services.workbench_identity import result_contract_is_current, COMPUTATION_CONTRACT


def saved():
    contract="workbench_engineering_sections_4.4_independent_sections"
    return {"calculation_contract":contract,"input_hash":"unchanged",
        "inputs":{"calculation_contract":contract,"accuracy":{"overlap_policy":"independent_sections"},
            "workbench":{"networks":[{"assets":[{"asset_id":"a","section_type":"rectangular_culvert",
                "construction":{"installation_mode":"buried"},"records":[]}]}],"pits":[]}},
        "excluded_assets":[]}


def test_unaffected_independent_snapshot_stays_valid_without_relabelling_or_hash_changes():
    payload=saved();before=deepcopy(payload)
    assert result_contract_is_current(payload)
    assert payload==before


@pytest.mark.parametrize("fact",[
    {"construction_method":"顶管"},
    {"construction":{"installation_mode":"directional_drilling"}},
    {"records":[{"remarks":"采用定向钻施工"}]},
    {"original_fields":{"施工工法":"顶管"}},
])
def test_old_snapshot_with_newly_excluded_method_requires_recalculation(fact):
    payload=saved();payload["inputs"]["workbench"]["networks"][0]["assets"][0].update(fact)
    assert not result_contract_is_current(payload)


@pytest.mark.parametrize("contract",[None,"workbench_engineering_sections_4.3_layered_excavation_vertical_thickness",
                                      "unknown_future_contract"])
def test_no_other_historical_contract_is_promoted(contract):
    payload=saved();payload["calculation_contract"]=payload["inputs"]["calculation_contract"]=contract
    assert not result_contract_is_current(payload)


def test_mismatched_policy_contract_and_exclusion_cannot_use_compatibility():
    payload=saved();payload["inputs"]["accuracy"]["overlap_policy"]="spatial_union"
    assert not result_contract_is_current(payload)
    payload=saved();payload["inputs"]["calculation_contract"]="other"
    assert not result_contract_is_current(payload)
    payload=saved();payload["excluded_assets"]=[{"code":"trenchless_no_earthwork_v1"}]
    assert not result_contract_is_current(payload)


def test_current_contract_remains_current():
    payload=saved();payload["calculation_contract"]=payload["inputs"]["calculation_contract"]=COMPUTATION_CONTRACT
    assert result_contract_is_current(payload)


@pytest.mark.parametrize("new_input",["support","template","dn","frame"])
def test_47_snapshot_with_new_supplementary_inputs_needs_recalculation(new_input):
    payload=saved()
    payload["calculation_contract"]=payload["inputs"]["calculation_contract"]="workbench_engineering_sections_4.7_section_scheme_terrain_variants"
    source=payload["inputs"]["workbench"]
    asset=source["networks"][0]["assets"][0]
    if new_input=="support":source["slope_support_rows"]=[{"id":"new_support"}]
    elif new_input=="template":source["slope_support_templates"]=[{"id":"new_template"}]
    elif new_input=="dn":asset["section"]={"nominal_diameter_m":1.4}
    else:asset["section"]={"aqueduct_frame_layout":{"mode":"explicit"}}
    before=deepcopy(payload)
    assert not result_contract_is_current(payload)
    assert payload==before


def test_unaffected_47_drawing_bound_result_keeps_original_identity():
    payload=saved()
    payload["calculation_contract"]=payload["inputs"]["calculation_contract"]="workbench_engineering_sections_4.7_section_scheme_terrain_variants"
    payload["inputs"]["workbench"]["section_scheme_bindings"]=[{"scheme_id":"existing"}]
    before=deepcopy(payload)
    assert result_contract_is_current(payload)
    assert payload==before


@pytest.mark.parametrize("recorded",["workbench_engineering_sections_4.4_independent_sections",
                                     "workbench_engineering_sections_4.5_trenchless_excluded"])
def test_old_rectangle_bedding_is_historical_without_recalculating_or_mutating_it(recorded):
    payload=saved()
    payload["calculation_contract"]=payload["inputs"]["calculation_contract"]=recorded
    asset=payload["inputs"]["workbench"]["networks"][0]["assets"][0]
    asset["construction"]["pipe_seat"]={"enabled":True,"material_role":"bedding",
        "bottom_width_mode":"trench_bottom","support_angle":120.,"base_thickness":.2}
    before=deepcopy(payload)
    assert not result_contract_is_current(payload)
    assert payload==before
    payload["calculation_contract"]=payload["inputs"]["calculation_contract"]=COMPUTATION_CONTRACT
    assert result_contract_is_current(payload)


@pytest.mark.parametrize("seat_change,construction_change",[
    ({"side_boundary_mode":"vertical"},{}),
    ({"enabled":False},{}),
    ({"material_role":"concrete"},{}),
    ({"bottom_width_mode":"support_chord"},{}),
    ({},{"installation_mode":"exposed"}),
])
def test_unaffected_45_result_remains_current_without_relabelling(seat_change,construction_change):
    payload=saved()
    payload["calculation_contract"]=payload["inputs"]["calculation_contract"]="workbench_engineering_sections_4.5_trenchless_excluded"
    construction=payload["inputs"]["workbench"]["networks"][0]["assets"][0]["construction"]
    construction["pipe_seat"]={"enabled":True,"material_role":"bedding","bottom_width_mode":"trench_bottom",
                               **seat_change}
    construction.update(construction_change)
    before=deepcopy(payload)
    assert result_contract_is_current(payload)
    assert payload==before


OLD_BORE_POLICY = "trenchless_single_circular_bore_v1"
NOMINAL_BORE_POLICY = "trenchless_single_circular_bore_nominal_diameter_v2"


def _saved_bore(policy, outer_diameter):
    record = trenchless_exclusion({
        "asset_id": "bore", "name": "试验定向钻", "construction_method": "定向钻",
        "station_start": 10., "station_end": 30., "D": .7,
        "section": {"outer_diameter": outer_diameter},
    }, route_id="route")
    records = [record]
    contract = ("workbench_engineering_sections_4.12_automatic_unsupported_ranges"
                if policy == OLD_BORE_POLICY else COMPUTATION_CONTRACT)
    return {
        "status": "READY", "input_hash": "saved-inputs", "calculation_contract": contract,
        "integration_method": policy, "validation": {"trenchless_only": True},
        "inputs": {"calculation_contract": contract, "accuracy": {"overlap_policy": "independent_sections"},
                   "workbench": {"networks": [], "excluded": records}},
        "excluded_assets": records,
        **{role + "_volume": 0. for role in ROLES},
        **trenchless_excavation_quantities(records, policy=policy),
    }


@pytest.mark.parametrize(("outer_diameter", "still_current"), [(.7, True), (.9, False)])
def test_old_bore_only_result_is_kept_and_stays_current_only_if_diameter_basis_agrees(
        outer_diameter, still_current):
    payload = _saved_bore(OLD_BORE_POLICY, outer_diameter)
    saved_snapshot = deepcopy(payload)

    assert section_result_publishable(payload)
    assert result_contract_is_current(payload) is still_current
    assert payload["trenchless_excavation_rows"][0]["bore_diameter_m"] == pytest.approx(outer_diameter + .4)
    assert payload == saved_snapshot


def test_new_bore_result_uses_the_nominal_diameter_and_checks_saved_rows():
    payload = _saved_bore(NOMINAL_BORE_POLICY, .9)
    assert payload["trenchless_excavation_rows"][0]["bore_diameter_m"] == pytest.approx(1.1)
    assert section_result_publishable(payload)
    assert result_contract_is_current(payload)

    payload["trenchless_excavation_rows"][0]["bore_diameter_m"] = 1.3
    assert not section_result_publishable(payload)
    assert not result_contract_is_current(payload)
