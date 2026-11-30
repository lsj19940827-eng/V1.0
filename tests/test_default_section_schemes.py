"""Sparse special ranges leave executable general buried sections elsewhere."""
from copy import deepcopy
import json

import pytest

from test_section_workbench_trenchless_scope import pipe, network, terrain, FIXED
from test_section_scheme_bindings import scheme
from 土石方计算.services.default_section_schemes import (
    default_section_scheme, ensure_default_section_schemes, restore_default_section_range,
)
from 土石方计算.services.section_scheme_bindings import (
    apply_section_scheme, validate_section_scheme_bindings, replay_section_schemes,
)
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section
from 土石方计算.services.workbench_identity import result_contract_is_current


def source():
    return {"networks": [network([pipe("pipe", 0., 50.)])]}


def assets(value):
    return value["networks"][0]["assets"]


def apply(value, start, end, selected, **kwargs):
    return apply_section_scheme(value, route_id="route", asset_id="pipe",
        station_start=start, station_end=end, scheme=selected, **kwargs)


def test_defaults_are_actual_bindings_preserve_project_parameters_and_are_idempotent():
    value = source()
    before = deepcopy(assets(value))
    updated, report = ensure_default_section_schemes(value)
    assert report["changed"] and not report["errors"]
    assert assets(value) == before
    actual = assets(updated)[0]
    assert actual["asset_id"] == "pipe"
    assert actual["section"] == before[0]["section"] | {"material_specs": {"bedding": {"name":"砂垫层","material":"sand","grade":""}}}
    assert actual["section_scheme_id"] == "tzk_pipe_b"
    assert actual["construction"]["pipe_seat"]["base_thickness"] == .1
    assert actual["construction"]["working_space_left"] == .5
    assert not actual["section_scheme_binding"]["overrides"]
    assert actual["section_scheme_parameter_sources"]["construction.pipe_seat.base_thickness"]["inherited"]
    assert actual["parameter_sources"]["construction.pipe_seat.base_thickness"].startswith("沿用当前工程参数：")
    assert validate_section_scheme_bindings(updated)["valid"]
    from 土石方计算.services.section_terrain_variants import terrain_variant_asset
    terrain_selected = terrain_variant_asset(actual, "cut")
    assert terrain_selected["construction"]["working_space_left"] == .5
    assert terrain_selected["construction"]["pipe_seat"]["base_thickness"] == .1
    twice, report = ensure_default_section_schemes(updated)
    assert not report["changed"]
    assert assets(twice) == assets(updated)


def test_siphon_uses_its_own_general_family_and_fixture_catalogs_only_recommend():
    value = source()
    assets(value)[0].update(kind="siphon", section_type="circular_siphon")
    assert default_section_scheme(assets(value)[0])["scheme_id"] == "tzk_siphon_a"
    updated, _ = ensure_default_section_schemes(value)
    assert assets(updated)[0]["section_scheme_id"] == "tzk_siphon_a"
    fixture = scheme("general")
    assert default_section_scheme(assets(source())[0], [fixture])["scheme_id"] == "general"
    untouched, report = ensure_default_section_schemes(source(), [fixture])
    assert not report["changed"] and not untouched.get("section_scheme_bindings")


def test_editing_same_general_family_keeps_existing_dimensions_without_reapplying_source_table():
    value, _ = ensure_default_section_schemes(source())
    selected = default_section_scheme(assets(value)[0])
    updated = apply(value, 0, 50, selected, overrides={"construction.excavation_slope_left": 1.})
    part = assets(updated)[0]
    assert part["construction"]["working_space_left"] == .5
    assert part["construction"]["pipe_seat"]["base_thickness"] == .1
    assert part["construction"]["excavation_slope_left"] == 1.
    assert validate_section_scheme_bindings(updated)["valid"]


def test_one_special_span_automatically_leaves_general_on_both_sides():
    value = apply(source(), 20, 30, scheme("road"))
    special = deepcopy(assets(value)[1])
    updated, report = ensure_default_section_schemes(value)
    assert report["applied_count"] == 2
    assert [(a["station_start"], a["station_end"], a["section_scheme_id"]) for a in assets(updated)] == [
        (0, 20, "tzk_pipe_b"), (20, 30, "road"), (30, 50, "tzk_pipe_b")]
    assert assets(updated)[1] == special
    assert validate_section_scheme_bindings(updated)["valid"]


@pytest.mark.parametrize("facts", [
    {"enabled": False},
    {"construction": {"installation_mode": "elevated"}},
    {"construction": {"installation_mode": "exposed"}},
    {"original_fields": {"施工方式": "顶管"}},
    {"drawing_bindings": [{"template_id": "existing"}]},
    {"construction": {"encasement": {"enabled": True, "side_thickness": .2}}},
    {"construction": {"pipe_seat": {"material_role": "concrete", "base_thickness": .3}}},
])
def test_explicit_nonordinary_and_excluded_construction_remains_untouched(facts):
    value = source()
    assets(value)[0].update(facts)
    original = deepcopy(assets(value))
    updated, report = ensure_default_section_schemes(value)
    assert not report["changed"] and assets(updated) == original


@pytest.mark.parametrize("fields", [
    {"construction.pipe_seat.material_role": "concrete", "construction.pipe_seat.base_thickness": .3,
     "construction.pipe_seat.bottom_width_mode": "support_chord_plus_sides"},
    {"construction.installation_mode": "elevated", "construction.pipe_seat.enabled": False},
])
def test_automatic_general_parameters_do_not_override_a_later_special_family(fields):
    value, _ = ensure_default_section_schemes(source())
    updated = apply(value, 20, 30, scheme("special", fields=fields))
    part = assets(updated)[1]
    from 土石方计算.services.section_scheme_bindings import _get
    assert all(_get(part, path) == expected for path, expected in fields.items())
    assert not part["section_scheme_binding"]["overrides"]
    assert validate_section_scheme_bindings(updated)["valid"]


def test_restore_general_clears_special_overrides_and_restores_original_bedding_depth():
    value, _ = ensure_default_section_schemes(source())
    road = scheme("road", fields={"construction.bedding_thickness": .3,
        "construction.encasement.enabled": True, "construction.encasement.side_thickness": .2})
    value = apply(value, 20, 30, road, overrides={"construction.encasement.side_thickness": .4,
        "section.wall_thickness": .1})
    restored = restore_default_section_range(value, route_id="route", asset_id="pipe", station_start=20, station_end=30)
    part = assets(restored)[1]
    assert part["construction"]["bedding_thickness"] == .1
    assert part["construction"]["pipe_seat"]["base_thickness"] == .1
    assert not part["construction"].get("encasement", {}).get("enabled")
    assert "construction.encasement.side_thickness" not in part["section_scheme_binding"]["overrides"]
    assert part["section"]["wall_thickness"] == .1
    assert validate_section_scheme_bindings(restored)["valid"]


def test_unbound_calculation_and_query_share_default_geometry_and_frozen_input_hash():
    value = source()
    before = deepcopy(assets(value))
    explicit, _ = ensure_default_section_schemes(value)
    query = query_workbench_section(terrain(), value, "pipe", 25.)
    _, implicit_payload = calculate_workbench(terrain(), value, accuracy=FIXED)
    _, explicit_payload = calculate_workbench(terrain(), explicit, accuracy=FIXED)
    assert assets(value) == before
    assert implicit_payload["input_hash"] == explicit_payload["input_hash"]
    assert implicit_payload["bedding_volume"] == pytest.approx(query["roles"]["bedding"]["area"] * 50.)
    frozen = implicit_payload["inputs"]["workbench"]
    assert assets(frozen)[0]["section_scheme_id"] == "tzk_pipe_b"
    saved = json.loads(json.dumps(frozen, ensure_ascii=False))
    assert validate_section_scheme_bindings(saved)["valid"]
    replay = replay_section_schemes(source(), saved)
    assert validate_section_scheme_bindings(replay)["valid"]
    assert assets(replay)[0]["construction"]["pipe_seat"]["base_thickness"] == .1


def test_unknown_diameter_does_not_acquire_an_invented_wall_or_outer_diameter():
    value = source()
    assets(value)[0]["section"] = {"inner_diameter": 1.}
    before = deepcopy(assets(value))
    updated, report = ensure_default_section_schemes(value)
    assert report["errors"] and not report["changed"]
    assert assets(updated) == before


def test_old_unassigned_pipe_result_becomes_historical_without_any_mutation():
    contract = "workbench_engineering_sections_4.8_support_dn_aqueduct_frames"
    payload = {"input_hash": "old", "bedding_volume": 17., "calculation_contract": contract,
        "inputs": {"calculation_contract": contract, "workbench": source(),
                   "accuracy": {"overlap_policy": "independent_sections"}}}
    before = deepcopy(assets(payload["inputs"]["workbench"]))
    assert not result_contract_is_current(payload)
    assert payload["input_hash"] == "old" and payload["bedding_volume"] == 17.
    assert assets(payload["inputs"]["workbench"]) == before
    payload["inputs"]["workbench"], _ = ensure_default_section_schemes(source())
    assert result_contract_is_current(payload)


@pytest.mark.parametrize("identifier", ["tzk_siphon_d", "tzk_siphon_b", "tzk_pipe_a", "tzk_pipe_d", "tzk_pipe_paddy"])
def test_verified_concrete_types_replace_general_sand_without_overlap_and_restore_it(identifier):
    from 土石方计算.services.section_scheme_catalog import load_section_schemes
    value = source()
    assets(value)[0]["construction"]["bedding_thickness"] = .15
    if identifier.startswith("tzk_siphon"):
        assets(value)[0].update(kind="siphon", section_type="circular_siphon")
    value, _ = ensure_default_section_schemes(value)
    baseline = query_workbench_section(terrain(), value, "pipe", 25.)
    chosen = next(s for s in load_section_schemes() if s["scheme_id"] == identifier)
    assert chosen["fields"]["construction.bedding_thickness"] == 0.
    assert any("本典型无独立砂垫层" in note for note in chosen["source_design_notes"])
    if identifier.endswith("_d"):
        overrides = {f"construction.encasement.{side}_thickness": .3 for side in ("side", "bottom", "top")}
    else:
        overrides = {"construction.pipe_seat.base_thickness": .3, "construction.pipe_seat.extension": .2}
    if identifier == "tzk_pipe_paddy":
        overrides.update({"construction.foundation_replacement_width": 3.,
                          "construction.foundation_replacement.side_slope": 0.})
    updated = apply(value, 20, 30, chosen, overrides=overrides)
    # Actual section geometry rejects coincident materials, so a successful
    # query verifies the failure path rather than only inspecting dictionaries.
    special = query_workbench_section(terrain(), updated, "pipe", 25.)
    assert special["roles"]["bedding"]["area"] == 0.
    assert any(item.get("material") == "concrete" and item.get("rate", 0.) > 0.
               for item in special["quantity_components"])
    restored = restore_default_section_range(updated, route_id="route", asset_id="pipe", station_start=20, station_end=30)
    returned = query_workbench_section(terrain(), restored, "pipe", 25.)
    assert returned["roles"]["bedding"]["area"] == pytest.approx(baseline["roles"]["bedding"]["area"])
    assert assets(restored)[1]["construction"]["bedding_thickness"] == .15
    assert validate_section_scheme_bindings(restored)["valid"]
