"""Material length schedules preserve actual positioned earthwork and saved identity."""
from copy import deepcopy
import json

import numpy as np
import pytest

from test_section_workbench_trenchless_scope import pipe, network, FIXED
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.default_section_schemes import ensure_default_section_schemes
from 土石方计算.services.section_scheme_bindings import apply_section_scheme
from 土石方计算.services.section_scheme_catalog import load_section_schemes
from 土石方计算.services.special_pipe_materials import (
    list_special_material_groups, apply_length_materials, set_special_material_mode,
)
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section
from 土石方计算.services.workbench_identity import result_contract_is_current


SOIL = ("excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume")
ROAD = {"construction.encasement.side_thickness": .3,
        "construction.encasement.bottom_thickness": .3,
        "construction.encasement.top_thickness": .3}


def plain(value):
    if hasattr(value, "to_dict"):
        return plain(value.to_dict())
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return value


def source():
    return ensure_default_section_schemes({"networks": [network([pipe("pipe", 0., 50.)])]})[0]


def ground():
    # The sections see different actual elevations and cross slopes. No
    # unlocated material length may choose an arbitrary one of these sections.
    points = np.array([[x, y, 10.+.01*x+.02*y] for x, y in
                       ((-10., -30.), (60., -30.), (60., 30.), (-10., 30.))])
    return TINModel(points, np.array([[0, 1, 2], [0, 2, 3]]))


def length_source(value, length=10.):
    group = list_special_material_groups(value)[0]
    rows = [] if not length else [{"scheme_id": "tzk_pipe_d", "length_m": length, "overrides": ROAD}]
    return apply_length_materials(value, group["group_id"], rows)


def assert_same_soil(before, after):
    assert {key: after[key] for key in SOIL} == {key: before[key] for key in SOIL}
    assert after["sections"] == before["sections"]
    assert after["segments"] == before["segments"]


def test_public_calculation_changes_materials_only_and_returns_consistent_totals():
    value = source()
    original = deepcopy(value)
    baseline_result, baseline = calculate_workbench(ground(), value, accuracy=FIXED)
    changed = length_source(value)
    result, payload = calculate_workbench(ground(), changed, accuracy=FIXED)
    assert plain(value) == plain(original)
    assert_same_soil(baseline, payload)
    assert payload["bedding_volume"] == pytest.approx(baseline["bedding_volume"]*.8)
    pipe_before = [i for i in baseline["quantity_items"] if i["component_id"].startswith("pipe_wall")]
    pipe_after = [i for i in payload["quantity_items"] if i["component_id"].startswith("pipe_wall")]
    assert pipe_before == pipe_after
    assert payload["all_concrete_volume"] > baseline["all_concrete_volume"]
    assert payload["all_concrete_volume"] == pytest.approx(sum(i["quantity"] for i in payload["quantity_items"]
        if i["unit"] == "m3" and "concrete" in i.get("material", "")))
    assert result.quantities["bedding_volume"] == payload["bedding_volume"]
    assert result.to_dict()["bedding_volume"] == payload["bedding_volume"]
    assert payload["quantities"]["bedding_volume"] == payload["bedding_volume"]
    assert payload["materials"]["bedding"] == payload["bedding_volume"]
    assert payload["materials"]["all_concrete"] == payload["all_concrete_volume"]
    assert result.to_dict()["all_concrete_volume"] == payload["all_concrete_volume"]
    assert result.to_dict()["component__pipe_encasement_volume"] == payload["component__pipe_encasement_volume"]
    assert payload["special_pipe_materials"]["length_mode_active"]
    assert result_contract_is_current(payload)
    assert payload["input_hash"] != baseline["input_hash"]
    assert baseline_result.quantities["bedding_volume"] == baseline["bedding_volume"]
    for row in payload["special_pipe_material_items"]:
        assert row["station_start"] is None and row["station_end"] is None


@pytest.mark.parametrize("length,ratio", [(0., 1.), (50., 0.)])
def test_empty_and_full_length_replace_only_material_endpoints(length, ratio):
    value = source()
    _, baseline = calculate_workbench(ground(), value, accuracy=FIXED)
    _, payload = calculate_workbench(ground(), length_source(value, length), accuracy=FIXED)
    assert_same_soil(baseline, payload)
    assert payload["bedding_volume"] == pytest.approx(baseline["bedding_volume"]*ratio)


def test_switch_existing_positioned_special_to_length_retains_soil_and_can_restore_station_materials():
    value = source()
    scheme = next(s for s in load_section_schemes() if s["scheme_id"] == "tzk_pipe_d")
    value = apply_section_scheme(value, route_id="route", asset_id="pipe", scheme=scheme,
                                 station_start=20., station_end=30., overrides=ROAD)
    _, positioned = calculate_workbench(ground(), value, accuracy=FIXED)
    group = next(g for g in list_special_material_groups(value) if g["has_station_specials"])
    changed = set_special_material_mode(value, group["group_id"], "length")
    assert plain(changed["networks"]) == plain(value["networks"])
    assert changed["section_scheme_bindings"] == value["section_scheme_bindings"]
    _, length_result = calculate_workbench(ground(), changed, accuracy=FIXED)
    assert_same_soil(positioned, length_result)
    assert sum(r["length_m"] for r in length_result["special_pipe_materials"]["rows"]) == pytest.approx(10.)
    query_before = query_workbench_section(ground(), value, "pipe", 25.)
    query_after = query_workbench_section(ground(), changed, "pipe", 25.)
    assert query_after == query_before
    reverted = set_special_material_mode(changed, group["group_id"], "station")
    _, station_result = calculate_workbench(ground(), reverted, accuracy=FIXED)
    assert_same_soil(positioned, station_result)
    assert station_result["quantity_items"] == positioned["quantity_items"]
    assert not station_result["special_pipe_materials"]["length_mode_active"]


def test_paddy_material_length_keeps_general_soil_and_counts_seat_and_shaped_replacement():
    value = source()
    group = list_special_material_groups(value)[0]
    overrides = {"construction.pipe_seat.base_thickness": .2,
                 "construction.pipe_seat.extension": .2,
                 "construction.foundation_replacement_width": 2.5,
                 "construction.foundation_replacement.side_slope": .5}
    changed = apply_length_materials(value, group["group_id"],
        [{"scheme_id": "tzk_pipe_paddy", "length_m": 10., "overrides": overrides}])
    _, baseline = calculate_workbench(ground(), value, accuracy=FIXED)
    _, payload = calculate_workbench(ground(), changed, accuracy=FIXED)
    assert_same_soil(baseline, payload)
    rock = [i for i in payload["special_pipe_material_items"] if i["component_id"] == "foundation_replacement"]
    # Top width 2.5 m, 0.6 m deep, two inward slopes each 0.5H.
    assert sum(i["quantity"] for i in rock) == pytest.approx((2.5+(2.5-2*.5*.6))*.6/2*10.)
    assert any(i["component_id"] == "pipe_seat" and i["grade"] == "C20F50"
               for i in payload["special_pipe_material_items"])
    assert payload["bedding_volume"] == pytest.approx(baseline["bedding_volume"]*.8)


def test_json_roundtrip_preserves_material_schedule_and_input_identity():
    changed = length_source(source())
    _, payload = calculate_workbench(ground(), changed, accuracy=FIXED)
    saved = json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=False))
    _, reopened = calculate_workbench(ground(), saved["inputs"]["workbench"], accuracy=FIXED)
    assert reopened["input_hash"] == payload["input_hash"]
    assert reopened["quantity_items"] == payload["quantity_items"]
    assert reopened["special_pipe_materials"] == payload["special_pipe_materials"]
    assert_same_soil(payload, reopened)


def test_positioned_paddy_excavation_is_preserved_when_its_material_length_changes():
    value = source()
    scheme = next(s for s in load_section_schemes() if s["scheme_id"] == "tzk_pipe_paddy")
    overrides = {"construction.pipe_seat.base_thickness": .2,
                 "construction.pipe_seat.extension": .2,
                 "construction.foundation_replacement_width": 2.5,
                 "construction.foundation_replacement.side_slope": .5}
    _, general = calculate_workbench(ground(), value, accuracy=FIXED)
    value = apply_section_scheme(value, route_id="route", asset_id="pipe", scheme=scheme,
        station_start=20., station_end=30., overrides=overrides)
    _, positioned = calculate_workbench(ground(), value, accuracy=FIXED)
    assert positioned["excavation_volume"] != general["excavation_volume"]
    group = next(g for g in list_special_material_groups(value) if g["has_station_specials"])
    changed = set_special_material_mode(value, group["group_id"], "length")
    row = next(iter(changed["special_pipe_materials"]["groups"].values()))["rows"][0]
    row["length_m"] = 20.
    changed = apply_length_materials(changed, group["group_id"], [row])
    _, payload = calculate_workbench(ground(), changed, accuracy=FIXED)
    assert_same_soil(positioned, payload)
    assert payload["special_pipe_materials"]["rows"][0]["length_m"] == 20.
    actual_paddy = next(a for a in payload["inputs"]["workbench"]["networks"][0]["assets"]
        if a["station_start"] == 20.)
    assert actual_paddy["construction"]["excavation_slope_left"] == 0.
    assert actual_paddy["construction"]["excavation_slope_right"] == 0.
    assert actual_paddy["construction"]["foundation_replacement_thickness"] == .6


def test_old_material_contract_cannot_validate_new_schedule_and_unaffected_old_results_keep_identity():
    _, payload = calculate_workbench(ground(), length_source(source()), accuracy=FIXED)
    before = deepcopy(payload)
    payload["calculation_contract"] = payload["inputs"]["calculation_contract"] = "workbench_engineering_sections_4.9_general_buried_defaults"
    assert not result_contract_is_current(payload)
    payload = deepcopy(before)
    payload.pop("special_pipe_materials_policy")
    assert not result_contract_is_current(payload)
    _, unaffected = calculate_workbench(ground(), source(), accuracy=FIXED)
    unaffected["calculation_contract"] = unaffected["inputs"]["calculation_contract"] = "workbench_engineering_sections_4.9_general_buried_defaults"
    copy = deepcopy(unaffected)
    assert result_contract_is_current(unaffected)
    assert unaffected == copy
    before["calculation_contract"] = before["inputs"]["calculation_contract"] = "workbench_engineering_sections_4.10_special_pipe_material_lengths"
    assert result_contract_is_current(before)


def test_saved_material_config_tampering_requires_recalculation():
    _, payload = calculate_workbench(ground(), length_source(source()), accuracy=FIXED)
    assert result_contract_is_current(payload)
    changed = deepcopy(payload)
    config = changed["inputs"]["workbench"]["special_pipe_materials"]["groups"]
    next(iter(config.values()))["rows"][0]["length_m"] += 1.
    assert not result_contract_is_current(changed)
