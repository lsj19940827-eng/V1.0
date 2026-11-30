"""Formal exports keep recorded quantity policy and actual terrain resources."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from 土石方计算.io import section_exporter as exporter
from 土石方计算.services.workbench_delivery import save_workbench_delivery
from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT


def result(policy="independent_sections", *, workbench=True):
    payload = {"method": exporter.METHOD, "status": "READY", "converged": True,
               "input_hash": "export-regression", "inputs": {"accuracy": {}}}
    if policy is not None:
        payload["inputs"]["accuracy"]["overlap_policy"] = policy
    if workbench:
        payload["kind"] = "workbench"
        payload["calculation_contract"] = COMPUTATION_CONTRACT
        payload["inputs"]["calculation_contract"] = COMPUTATION_CONTRACT
    return payload


@pytest.mark.parametrize("policy", ["spatial_union", None])
def test_formal_export_rejects_old_policy_without_relabelling_or_overwriting(tmp_path, policy):
    payload = result(policy)
    before = deepcopy(payload)
    target = tmp_path / "existing.json"
    target.write_text("previous deliverable", encoding="utf8")
    audit = target.with_suffix(".json.audit.json")
    audit.write_text("previous audit", encoding="utf8")
    with pytest.raises(ValueError, match="重新计算|重新算量"):
        exporter.export_section_result(payload, target)
    assert payload == before
    assert target.read_text(encoding="utf8") == "previous deliverable"
    assert audit.read_text(encoding="utf8") == "previous audit"


def test_network_export_cannot_publish_explicit_spatial_union(tmp_path):
    with pytest.raises(ValueError, match="重新计算|重新算量"):
        exporter.export_section_result(result("spatial_union", workbench=False), tmp_path / "result.json")
    assert not list(tmp_path.iterdir())


def test_delivery_rejects_old_policy_before_creating_final_or_staging_directory(tmp_path):
    target = tmp_path / "delivery"
    with pytest.raises(ValueError, match="重新计算|重新算量"):
        save_workbench_delivery(result("spatial_union"), target)
    assert not list(tmp_path.iterdir())


def test_changed_calculation_cache_blocks_export_and_preserves_previous_result(tmp_path):
    original = tmp_path / "survey.dxf"
    cache = tmp_path / "actual-terrain.npz"
    original.write_bytes(b"unchanged original survey")
    cache.write_bytes(b"actual original calculation mesh")
    payload = result(workbench=False)
    payload["terrain"] = {"path": str(original), "source_sha256": exporter.sha(original),
                          "cache_path": str(cache), "cache_sha256": exporter.sha(cache)}
    target = tmp_path / "result.json"
    exporter.export_section_result(payload, target)
    previous = target.read_bytes()
    previous_audit = target.with_suffix(".json.audit.json").read_bytes()
    cache.write_bytes(b"different calculation mesh")
    with pytest.raises(ValueError, match="源文件已改变"):
        exporter.export_section_result(payload, target)
    assert target.read_bytes() == previous
    assert target.with_suffix(".json.audit.json").read_bytes() == previous_audit


def test_each_source_hashed_once_per_check_but_rechecked_after_writing(tmp_path, monkeypatch):
    source = tmp_path / "route.json"
    source.write_bytes(b"route input")
    record = {"path": str(source), "sha256": exporter.sha(source)}
    payload = result(workbench=False)
    payload["network_file"] = deepcopy(record)
    payload["inputs"]["workbench"] = {"input_files": [deepcopy(record), deepcopy(record)]}
    actual_sha, calls = exporter.sha, []

    def counted(path):
        calls.append(Path(path).resolve())
        return actual_sha(path)

    monkeypatch.setattr(exporter, "sha", counted)
    exporter.export_section_result(payload, tmp_path / "result.json")
    assert calls.count(source.resolve()) == 2


def test_portable_mesh_delivery_with_moved_original_drawing_checks_adopted_resources(tmp_path):
    original = {"path": str(tmp_path / "已移动的原图.dwg"), "source_sha256": "a" * 64}
    cache = tmp_path / "portable.npz"
    cache.write_bytes(b"adopted portable mesh")
    digest = exporter.sha(cache)
    payload = result(workbench=False)
    payload["terrain"] = {"path": str(cache), "source_sha256": digest}
    payload["inputs"]["terrain_choice"] = {"original_source": original, "cache_file_sha256": digest,
                                           "loaded_source_sha256": digest}
    target = tmp_path / "工程量.json"
    target.write_text("previous", encoding="utf8")
    exporter.export_section_result(payload, target)
    assert json.loads(target.read_text(encoding="utf8"))["inputs"]["terrain_choice"]["original_source"] == original
    with pytest.raises(ValueError, match="不能覆盖"):
        exporter.export_section_result(payload, original["path"])
    # The same path remains mandatory when explicitly listed as a project input.
    payload["inputs"]["workbench"] = {"input_files": [original]}
    with pytest.raises(FileNotFoundError):
        exporter._verify_sources(payload)
    payload["inputs"].pop("workbench")
    cache.write_bytes(b"changed mesh")
    with pytest.raises(ValueError, match="源文件已改变"):
        exporter.export_section_result(payload, target)


def test_deduplicated_resource_check_still_rejects_conflicting_expected_hashes(tmp_path):
    source = tmp_path / "route.json"
    source.write_bytes(b"route input")
    payload = {"inputs": {"workbench": {"input_files": [
        {"path": str(source), "sha256": exporter.sha(source)},
        {"path": str(source), "sha256": "0" * 64}]}}}
    with pytest.raises(ValueError, match="源文件已改变"):
        exporter._verify_sources(payload)


def test_audit_sidecar_cannot_overwrite_an_imported_source(tmp_path):
    target = tmp_path / "result.json"
    source = target.with_suffix(".json.audit.json")
    source.write_bytes(b"actual source document")
    payload = result(workbench=False)
    payload["network_file"] = {"path": str(source), "sha256": exporter.sha(source)}
    with pytest.raises(ValueError, match="不能覆盖"):
        exporter.export_section_result(payload, target)
    assert source.read_bytes() == b"actual source document"
    assert not target.exists()


@pytest.mark.parametrize("field", ["validation", "input_metadata", "top_level", "allocation_policy"])
def test_conflicting_recorded_policy_cannot_be_hidden_by_current_input_settings(tmp_path, field):
    payload = result()
    if field == "allocation_policy":
        payload[field] = "section_Z_interval_station_first_owner"
    elif field == "top_level":
        payload["overlap_policy"] = "spatial_union"
    else:
        payload[field] = {"overlap_policy": "spatial_union"}
    before = deepcopy(payload)
    with pytest.raises(ValueError, match="重新计算|重新算量"):
        exporter.export_section_result(payload, tmp_path / "result.json")
    assert payload == before
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("policy", ["spatial_union", "independent_sections"])
def test_actual_low_level_snapshot_policy_is_enforced_without_relabelling(tmp_path, policy):
    from test_independent_section_overlap_policy import _calculate, _asset
    calculation = _calculate([_asset("a")], overlap_policy=policy)
    payload = calculation.to_dict()
    assert payload["status"] == "READY" and payload["converged"] is True
    # The request wrapper normally supplies this snapshot identity. Adding it
    # does not alter the low-level calculator's recorded policy or quantities.
    payload["input_hash"] = "actual-low-level-" + policy
    assert "inputs" not in payload
    before = deepcopy(payload)
    target = tmp_path / "result.json"
    if policy == "spatial_union":
        with pytest.raises(ValueError, match="重新计算|重新算量"):
            exporter.export_section_result(payload, target)
        assert not target.exists()
    else:
        exporter.export_section_result(payload, target)
        assert json.loads(target.read_text(encoding="utf8")) == json.loads(json.dumps(before))
    assert payload == before
