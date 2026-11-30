"""Automatic survey gaps share exact clipping with floating ranges."""
from copy import deepcopy
import json

import pytest

from test_unsupported_pipe_scope import inputs, parts, ranges, spans

from 土石方计算.services.design_profiles import evaluate_profile
from 土石方计算.services.section_scheme_bindings import validate_section_scheme_bindings
from 土石方计算.services.unmeasured_terrain_scope import (
    AUTOMATIC_TERRAIN_GAP_CODE as GAP_CODE,
    AUTOMATIC_TERRAIN_GAP_FIELD as GAP_FIELD,
    apply_detected_terrain_gaps,
    has_terrain_gap_source_assets,
    restore_automatic_terrain_gaps,
    terrain_gap_at,
    terrain_gap_scope_matches_snapshot,
    terrain_gap_section_record,
)
from 土石方计算.services.unsupported_pipe_scope import (
    AUTOMATIC_UNSUPPORTED_PIPE_CODE as FLOAT_CODE,
    AUTOMATIC_UNSUPPORTED_PIPE_FIELD as FLOAT_FIELD,
    apply_detected_exclusions,
    automatic_scope_matches_snapshot,
    restore_automatic_exclusions,
)


def test_gap_and_floating_scopes_remain_distinct_and_reversible():
    original = inputs(bound=True)
    original["excluded"] = [{
        "asset_id": "bore", "route_id": "route", "station_start": 310.,
        "station_end": 320., "code": "trenchless_no_earthwork_v1", "construction_method": "定向钻",
    }]
    scoped, gaps = apply_detected_terrain_gaps(original, ranges((120., 180.)))
    float_range = ranges((210., 240.), asset_id=parts(scoped)[1]["asset_id"])
    scoped, floating = apply_detected_exclusions(scoped, float_range)
    assert spans(scoped) == [(0., 120.), (180., 210.), (240., 300.)]
    assert validate_section_scheme_bindings(scoped)["valid"]
    assert [r["code"] for r in scoped["excluded"]] == ["trenchless_no_earthwork_v1", GAP_CODE, FLOAT_CODE]
    assert gaps["ranges"][0]["route_name"] == "测试线路"
    assert gaps["total_length_m"] == 60. and floating["total_length_m"] == 30.
    for asset in parts(scoped):
        for station in (asset["station_start"], asset["station_end"]):
            assert evaluate_profile(asset, station) == pytest.approx(evaluate_profile(parts(original)[0], station))
    saved = json.loads(json.dumps(scoped, ensure_ascii=False))
    payload = {GAP_FIELD: gaps, FLOAT_FIELD: floating, "inputs": {"workbench": deepcopy(saved)},
               "excluded_assets": deepcopy(saved["excluded"])}
    assert automatic_scope_matches_snapshot(payload, saved)
    assert terrain_gap_scope_matches_snapshot(payload, saved)
    restored = restore_automatic_terrain_gaps(restore_automatic_exclusions(saved))
    assert parts(restored) == parts(original)
    assert restored["excluded"] == original["excluded"]
    assert restored["section_scheme_bindings"] == original["section_scheme_bindings"]
    assert GAP_FIELD not in restored and FLOAT_FIELD not in restored


def test_recalculation_preserves_manual_decisions_and_adopted_working_space():
    original = inputs(bound=True)
    value, _ = apply_detected_terrain_gaps(original, ranges((120., 180.)))
    parts(value)[0]["construction"]["working_space_left"] = 2.5
    value["excluded"].append({
        "asset_id": "manual", "source_asset_id": "pipe", "route_id": "route",
        "station_start": 150., "station_end": 160., "code": "user_excluded",
    })
    restored = restore_automatic_terrain_gaps(value)
    refreshed, report = apply_detected_terrain_gaps(restored, [])
    assert spans(refreshed) == [(0., 120.), (120., 150.), (160., 300.)]
    assert parts(refreshed)[0]["construction"]["working_space_left"] == 2.5
    assert parts(refreshed)[2]["construction"]["working_space_left"] == 1.
    assert [r["code"] for r in refreshed["excluded"]] == ["user_excluded"]
    assert report["range_count"] == 0 and validate_section_scheme_bindings(refreshed)["valid"]


def test_edit_inside_nested_float_split_survives_both_restorations():
    original = inputs(bound=True)
    value, _ = apply_detected_terrain_gaps(original, ranges((120., 180.)))
    value, _ = apply_detected_exclusions(value, ranges((210., 240.), asset_id=parts(value)[1]["asset_id"]))
    parts(value)[-1]["construction"]["working_space_right"] = 2.5
    restored = restore_automatic_terrain_gaps(restore_automatic_exclusions(value))
    assert spans(restored) == [(0., 240.), (240., 300.)]
    assert [asset["construction"]["working_space_right"] for asset in parts(restored)] == [1., 2.5]
    assert validate_section_scheme_bindings(restored)["valid"]


def test_full_gap_retains_one_source_and_can_restore_after_save():
    original = inputs(bound=True)
    value, report = apply_detected_terrain_gaps(original, ranges((0., 300.)))
    assert not parts(value) and has_terrain_gap_source_assets(value)
    saved = json.loads(json.dumps(value))
    assert terrain_gap_at(saved, "pipe", 100.) == report["ranges"][0]
    assert validate_section_scheme_bindings(saved)["valid"]
    restored = restore_automatic_terrain_gaps(saved)
    assert not has_terrain_gap_source_assets(restored)
    assert parts(restored) == parts(original)


def test_station_query_accepts_qualified_root_and_measured_child():
    original = inputs()
    parts(original)[0].update(asset_id="manual-child", parent_asset_id="pipe")
    value, report = apply_detected_terrain_gaps(original, ranges((120., 180.), asset_id="manual-child"))
    row = report["ranges"][0]
    assert terrain_gap_at(value, "route::pipe", 120., "left") is None
    assert terrain_gap_at(value, "route::pipe", 120., "right") == row
    assert terrain_gap_at(value, parts(value)[1]["asset_id"], 180., "left") == row
    assert terrain_gap_at(value, parts(value)[1]["asset_id"], 180., "right") is None
    assert terrain_gap_at(value, "another-route::pipe", 150.) is None
    record = terrain_gap_section_record(row, "pipe", 150.)
    assert record["skipped"] and record["skip_code"] == GAP_CODE
    assert record["roles"] == {} and "60.000 m" in record["message"]


def test_result_rejects_changed_report_and_range_names():
    value, report = apply_detected_terrain_gaps(inputs(), ranges((120., 180.)))
    payload = {GAP_FIELD: report, "inputs": {"workbench": deepcopy(value)},
               "excluded_assets": deepcopy(value["excluded"])}
    assert terrain_gap_scope_matches_snapshot(payload, value)
    payload["excluded_assets"][0]["route_name"] = "changed"
    assert not terrain_gap_scope_matches_snapshot(payload, value)
