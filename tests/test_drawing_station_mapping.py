"""Real source station evidence, including rejection of plausible wrong inputs."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from 土石方计算.services.drawing_station_mapping import infer_drawing_station_mapping


@pytest.fixture
def mapeng():
    path = Path(__file__).parent/"fixtures"/"drawing_station_mapping_mapeng.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_actual_mapeng_source_has_identity_mapping_and_excludes_conflicting_rows(mapeng):
    before = deepcopy(mapeng)
    mapping = infer_drawing_station_mapping(mapeng)
    assert mapping["confirmed"] is True
    assert mapping["mapping_kind"] == "identity_source_MC"
    assert mapping["source_record_count"] == 124
    assert mapping["source_MC_max_difference_m"] < 2e-9
    assert len(mapping["anchors"]) == 11
    assert len(mapping["safe_ranges"]) == 34
    assert sum(r["station_difference_m"] for r in mapping["safe_ranges"]) == pytest.approx(1099.64)
    blocked = {r["station_handle"]:r for r in mapping["blocked_ranges"]}
    assert set(blocked) == {"9899", "989F", "98A2", "9905"}
    assert blocked["989F"]["parsed_station_m"] == [5014.55, 1234.06]
    assert blocked["9899"]["overlapping_assets"][0]["section_type"] == "circular_culvert"
    assert {a["section_type"] for a in blocked["98A2"]["overlapping_assets"]} == {"u_channel", "circular_culvert"}
    assert mapeng == before
    json.dumps(mapping, allow_nan=False)


@pytest.mark.parametrize("mutation", ["case", "provenance", "hash", "MC", "end", "basis", "chain", "identity", "row_identity"])
def test_mismatch_is_pending_even_when_a_manual_checkbox_claims_confirmation(mapeng, mutation):
    mapeng["drawing_project_context"] = {"station_mapping_confirmed": True,
                                          "mapping": {"confirmed": True}}
    network = mapeng["networks"][0]
    if mutation == "case": mapeng["case_name"] = "罗寂寺支渠"
    elif mutation == "provenance": mapeng["design_source"]["water_profile_provenance"]["channel_name"] = "石河"
    elif mutation == "hash": mapeng["design_source"]["workbook_sha256"] = "f"*64
    elif mutation == "MC": network["assets"][0]["original_fields"]["records"][0]["station_MC"] += .002
    elif mutation == "end": network["alignment"]["end_station"] += .02
    elif mutation == "basis": network["alignment"]["station_basis"] = "station_IP_chords"
    elif mutation == "chain": network["alignment"]["elements"][1]["station_start"] += .01
    elif mutation == "identity": network["source_identity"] = "manual_import"
    elif mutation == "row_identity": network["alignment"]["ip_points"][1]["profile_row_id"] = "other-engineering-row"
    result = infer_drawing_station_mapping(mapeng)
    assert result["confirmed"] is False and result["status"] == "pending"
    assert result["mapping_kind"] is None and result["reasons"]


def test_few_endpoints_cannot_confirm_mapping_from_one_coincidental_station(mapeng, monkeypatch):
    from 土石方计算.services import drawing_station_mapping as module
    from 土石方计算.services.engineering_drawings import load_catalog
    catalog = deepcopy(load_catalog())
    drawing = next(row for row in catalog["drawings"] if row["drawing_id"] == "mp")
    drawing["facts"] = [{"value": [{"station_text": "马鹏支6+878.06～马鹏支6+909.82",
        "station_handle": "993C", "status": "verified_source", "parsed_station_m": [6878.06, 6909.82]}]}]
    monkeypatch.setattr(module, "load_catalog", lambda: catalog)
    result = infer_drawing_station_mapping(mapeng)
    assert result["confirmed"] is False
    assert "锚点不足" in result["reasons"][0]

