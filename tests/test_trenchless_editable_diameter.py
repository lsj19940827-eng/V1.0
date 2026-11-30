from copy import deepcopy
from math import pi

import pytest

from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.earthwork_scope import (
    LEGACY_TRENCHLESS_EXCAVATION_RULE, NOMINAL_TRENCHLESS_EXCAVATION_RULE, TRENCHLESS_EXCAVATION_RULE,
    TRENCHLESS_SECTION_OVERRIDE, trenchless_bore_values, trenchless_edit_key, trenchless_exclusion,
    trenchless_excavation_quantities, trenchless_exclusions, update_trenchless_section,
)
from 土石方计算.services.network_section_calculator import section_result_publishable
from 土石方计算.services.workbench_calculator import calculate_workbench
from 土石方计算.services.workbench_identity import result_contract_is_current


def _bore(*, start=10., end=30., nominal=.7):
    return {"asset_id": "bore", "source_identity": "B-1", "name": "陈家咀", "construction_method": "定向钻",
            "station_start": start, "station_end": end, "source_nominal_diameter_m": nominal,
            "D": .7, "section": {"outer_diameter": 1.0}}


def _row(excluded, **kwargs):
    row, = trenchless_excavation_quantities([excluded], **kwargs)["trenchless_excavation_rows"]
    return row


def test_edited_diameter_overrides_only_the_exact_active_source_and_keeps_the_archive():
    asset = _bore()
    archive = trenchless_exclusion(asset, route_id="R1")
    other_span = trenchless_exclusion(_bore(start=30., end=45.), route_id="R1")
    source = {"networks": [
        {"route_id": "R1", "source_identity": "source", "assets": [asset]},
        {"route_id": "R2", "source_identity": "source", "assets": [deepcopy(asset)]},
    ], "excluded": [archive, other_span]}
    key = trenchless_edit_key(archive)
    updated = update_trenchless_section(source, key, radial_clearance_m=0., bore_diameter_override_m=1.5)
    assert TRENCHLESS_SECTION_OVERRIDE not in asset
    assert updated["excluded"] is source["excluded"]
    assert updated["networks"][1] is source["networks"][1]
    assert updated["networks"][0]["assets"][0][TRENCHLESS_SECTION_OVERRIDE] == {
        "radial_clearance_m": 0., "bore_diameter_override_m": 1.5,
    }

    _measured, payload = calculate_workbench(None, updated, accuracy={
        "sampling_mode": "fixed", "profile_step": 10., "max_refinements": 0,
        "overlap_policy": "independent_sections",
    })
    assert section_result_publishable(payload) and result_contract_is_current(payload)
    by_key = {trenchless_edit_key(row): row for row in payload["trenchless_excavation_rows"]}
    assert len(by_key) == 3
    assert by_key[key]["trenchless_excavation_volume"] == pytest.approx(pi * .75**2 * 20.)
    assert by_key[key]["radial_clearance_m"] == 0.
    assert by_key[trenchless_edit_key(other_span)]["bore_diameter_m"] == pytest.approx(1.1)
    assert by_key[("R2", "B-1", "定向钻", 10., 30.)]["bore_diameter_m"] == pytest.approx(1.1)


def test_archived_bore_can_reset_manual_diameter_while_keeping_zero_clearance():
    archived = trenchless_exclusion(_bore(), route_id="R1")
    source = {"networks": [], "excluded": [archived]}
    key = trenchless_edit_key(archived)
    updated = update_trenchless_section(source, key, bore_diameter_override_m=1.4, radial_clearance_m=0)
    edited, = trenchless_exclusions(updated)
    assert _row(edited)["bore_diameter_m"] == 1.4
    assert _row(edited)["pipe_diameter_m"] == .7

    automatic = update_trenchless_section(updated, key, bore_diameter_override_m=None, radial_clearance_m=0)
    edited, = trenchless_exclusions(automatic)
    assert _row(edited)["bore_diameter_m"] == .7
    assert _row(edited)["bore_diameter_override_m"] is None
    assert edited["original_asset_snapshot"] is archived["original_asset_snapshot"]
    reset = update_trenchless_section(automatic, key, bore_diameter_override_m=None, radial_clearance_m=None)
    assert reset == source


@pytest.mark.parametrize(("policy", "diameter"), [(LEGACY_TRENCHLESS_EXCAVATION_RULE, 1.4),
                                                    (NOMINAL_TRENCHLESS_EXCAVATION_RULE, 1.1)])
def test_old_policies_keep_their_original_arithmetic_and_output_shape(policy, diameter):
    archive = trenchless_exclusion(_bore(), route_id="R1")
    history = trenchless_excavation_quantities([archive], policy=policy)
    edited = {**archive, TRENCHLESS_SECTION_OVERRIDE: {"radial_clearance_m": 0.,
                                                     "bore_diameter_override_m": 1.8}}
    assert trenchless_excavation_quantities([edited], policy=policy) == history
    row, = history["trenchless_excavation_rows"]
    assert row["bore_diameter_m"] == pytest.approx(diameter)
    assert "radial_clearance_m" not in row and "bore_diameter_override_m" not in row
    assert trenchless_excavation_quantities([edited])["trenchless_excavation_policy"] == TRENCHLESS_EXCAVATION_RULE


@pytest.mark.parametrize(("clearance", "bore"), [(float("nan"), None), (-.1, None), (0., 0.),
                                                  (0., float("inf")), (0., False)])
def test_invalid_edited_values_are_rejected_without_changing_inputs(clearance, bore):
    archive = trenchless_exclusion(_bore(), route_id="R1")
    source = {"networks": [], "excluded": [archive]}
    before = deepcopy(source)
    with pytest.raises(ConstructionInputError):
        update_trenchless_section(source, trenchless_edit_key(archive),
                                  bore_diameter_override_m=bore, radial_clearance_m=clearance)
    assert source == before


def test_manual_diameter_works_if_nominal_diameter_is_missing_and_calculation_stays_finite():
    archive = trenchless_exclusion(_bore(nominal=None), route_id="R1")
    updated = update_trenchless_section({"networks": [], "excluded": [archive]}, trenchless_edit_key(archive),
                                        bore_diameter_override_m=1.2, radial_clearance_m=0.)
    row = _row(updated["excluded"][0])
    assert row["pipe_diameter_m"] is None and row["status"] == "calculated"
    assert row["trenchless_excavation_volume"] == pytest.approx(pi * .6**2 * 20.)
    assert trenchless_bore_values(1e308, 20., 1e308, None) == (None, None, None)


def test_oversized_combined_bores_never_store_an_infinite_total():
    records = []
    for start in (10., 11.):
        record = trenchless_exclusion(_bore(start=start, end=start + 1), route_id="R1")
        record[TRENCHLESS_SECTION_OVERRIDE] = {"bore_diameter_override_m": 1.2e154}
        records.append(record)
    result = trenchless_excavation_quantities(records)
    assert all(row["trenchless_excavation_volume"] is not None for row in result["trenchless_excavation_rows"])
    assert result["total_excavation_volume"] is None
