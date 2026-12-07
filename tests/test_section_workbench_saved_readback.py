"""Actual small public calculations exercise the final saved-record audit."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil

import numpy as np
import pytest

from 土石方计算.io.independent_terrain import load_terrain, save_terrain
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.independent_project import input_hash, terrain_identity
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.workbench_calculator import _collection, calculate_workbench
from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT


ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "outputs/section_workbench_core_20261014"
MANIFEST = QA / "finite_helix_final_freeze_manifest.json"
CORRECTED = QA / "verify_saved_cases_corrected.py"
pytestmark = pytest.mark.skipif(
    not MANIFEST.is_file() or not CORRECTED.is_file(), reason="需要本地历史工程回读验收归档"
)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf8"))


def load_reader(path=CORRECTED):
    spec = importlib.util.spec_from_file_location("actual_saved_case_reader", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def frozen_bytes():
    frozen = read_json(MANIFEST)
    for relative, expected in frozen["backend_sha256"].items():
        assert sha(ROOT / relative) == expected
    for name, expected in frozen["qa_helper_sha256"].items():
        assert sha(QA / name) == expected
    return {str(MANIFEST): sha(MANIFEST),
            **{str(ROOT / relative): sha(ROOT / relative) for relative in frozen["backend_sha256"]},
            **{str(QA / name): sha(QA / name) for name in frozen["qa_helper_sha256"]}}


@pytest.fixture(scope="module")
def actual_case(tmp_path_factory):
    """No fabricated rows, convergence checks, ground or READY status."""
    before = frozen_bytes()
    base = tmp_path_factory.mktemp("actual_saved_readback")
    case = base / "ready"
    case.mkdir()
    terrain_path = base / "original_terrain.npz"
    tin = TINModel(
        np.array([[-30., -30., 10.], [30., -30., 10.], [30., 30., 10.], [-30., 30., 10.]]),
        np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64),
    )
    tin.import_report = {"terrain_mode": "points", "terrain_options": {}, "units": "m"}
    save_terrain(tin, terrain_path)
    actual_tin = load_terrain(terrain_path)
    source = _collection({
        "alignment": build_ip_alignment([{"x": 0., "y": 0.}, {"x": 10., "y": 0.}]),
        "assets": [{
            "asset_id": "actual-pipe", "name": "真实保存回读小算例", "enabled": True,
            "kind": "pipe", "section_type": "circular_siphon", "station_start": 0., "station_end": 10.,
            "profile_points": [{"station": 0., "elevation": 8.}, {"station": 10., "elevation": 8.}],
            "section": {"inner_diameter": 1., "wall_thickness": .1, "material": "concrete"},
            "construction": {"installation_mode": "buried", "target_mode": "restore_terrain",
                             "bedding_thickness": .1, "bedding_extension": .2,
                             "working_space_left": .5, "working_space_right": .5,
                             "excavation_slope_left": 0., "excavation_slope_right": 0.},
        }],
    })
    inputs_path = case / "显式TEST输入.json"
    write_json(inputs_path, source)
    frozen = read_json(MANIFEST)
    accuracy = deepcopy(frozen["strict_accuracy"])
    binding = {"computation_contract": COMPUTATION_CONTRACT,
               "freeze_manifest_path": str(MANIFEST.resolve()), "freeze_manifest_sha256": sha(MANIFEST)}
    # This small test really calls the public API from this test driver. It does
    # not claim that the full-line production driver executed this fixture.
    startup = {**binding, "driver_path": str(Path(__file__).resolve()),
               "driver_start_sha256": sha(__file__), "backend_sha256": frozen["backend_sha256"],
               "actual_accuracy": accuracy, "explicit_TEST_input_file_sha256": sha(inputs_path),
               "actual_terrain_cache_path": str(terrain_path.resolve()),
               "actual_terrain_cache_sha256": sha(terrain_path)}
    write_json(case / "startup_identity.json", startup)
    _, payload = calculate_workbench(actual_tin, source, accuracy=accuracy)
    assert payload["status"] == "READY" and payload["converged"] is True
    assert payload["support_validation"]["passed"] is True
    assert payload["validation"]["relative_tolerance"] == .001
    assert payload["validation"]["absolute_tolerance_m3"] == .01
    payload["test_only"] = True
    payload["acceptance_scope"] = "Actual public-API small calculation; final full-line cases remain separate."
    payload_path = case / "新工作台工程量_TEST.json"
    write_json(payload_path, payload)
    acceptance = {**binding, "passed": payload["status"] == "READY" and payload["converged"],
                  "source_payload_sha256": sha(payload_path), "input_hash": payload["input_hash"],
                  "accuracy": accuracy, "startup_identity": startup}
    write_json(case / "acceptance.json", acceptance)
    assert frozen_bytes() == before
    yield case
    assert frozen_bytes() == before


@pytest.fixture
def case_copy(actual_case, tmp_path):
    case = tmp_path / "copy"
    shutil.copytree(actual_case, case)
    return case


@pytest.fixture(scope="module")
def actual_two_route_case(actual_case, tmp_path_factory):
    """Two actual routes retain equal original IDs but distinct source chainage."""
    case = tmp_path_factory.mktemp("actual_two_route_readback")
    base = read_json(actual_case / "显式TEST输入.json")
    networks = []
    for index, (station, y) in enumerate(((100., -5.), (200., 5.)), 1):
        network = deepcopy(base["networks"][0])
        network["route_id"] = f"actual-route-{index}"
        network["alignment"] = build_ip_alignment(
            [{"x": 0., "y": y}, {"x": 10., "y": y}], start_station=station)
        asset = network["assets"][0]
        asset.update(station_start=station, station_end=station + 10.)
        asset["profile_points"] = [{"station": station, "elevation": 8.},
                                   {"station": station + 10., "elevation": 8.}]
        networks.append(network)
    source = _collection({"networks": networks, "pits": [], "excluded": []})
    write_json(case / "显式TEST输入.json", source)
    startup = read_json(actual_case / "startup_identity.json")
    startup["driver_start_sha256"] = sha(__file__)
    startup["explicit_TEST_input_file_sha256"] = sha(case / "显式TEST输入.json")
    write_json(case / "startup_identity.json", startup)
    tin = load_terrain(startup["actual_terrain_cache_path"])
    _, payload = calculate_workbench(tin, source, accuracy=startup["actual_accuracy"])
    assert payload["status"] == "READY" and payload["converged"]
    payload["test_only"] = True
    write_json(case / "新工作台工程量_TEST.json", payload)
    acceptance = read_json(actual_case / "acceptance.json")
    acceptance.update(startup_identity=startup, input_hash=payload["input_hash"],
                      source_payload_sha256=sha(case / "新工作台工程量_TEST.json"),
                      passed=payload["status"] == "READY" and payload["converged"])
    write_json(case / "acceptance.json", acceptance)
    return case


def rebind_payload(case, payload):
    """Tamper-test SHA rebinding still cannot bypass independent geometry checks."""
    payload_path = case / "新工作台工程量_TEST.json"
    write_json(payload_path, payload)
    acceptance = read_json(case / "acceptance.json")
    acceptance["source_payload_sha256"] = sha(payload_path)
    acceptance["input_hash"] = payload["input_hash"]
    write_json(case / "acceptance.json", acceptance)
    return payload_path


def test_original_new_worker_branch_reproduces_unbound_payload_sha(actual_case):
    with pytest.raises(UnboundLocalError, match="payload_sha"):
        load_reader(QA / "verify_saved_cases.py").verify(actual_case / "新工作台工程量_TEST.json")


def test_actual_saved_ready_case_verifies_all_records_and_reader_bytes(actual_case):
    paths = [actual_case / name for name in ("显式TEST输入.json", "startup_identity.json", "acceptance.json",
                                             "新工作台工程量_TEST.json")]
    original = {str(path): sha(path) for path in paths}
    report = load_reader().verify(actual_case / "新工作台工程量_TEST.json")
    payload = read_json(actual_case / "新工作台工程量_TEST.json")
    assert report["passed"]
    assert report["counts"] == {key: len(payload[key]) for key in ("sections", "segments", "rows", "convergence_history")}
    assert report["five_global_and_asset_categories"] and report["local_check_count"] > 0
    assert report["buried_restore_support"]["passed"]
    assert report["buried_restore_support"]["applicable_sections"] == len(payload["sections"])
    assert report["actual_terrain_identity_audit"]["passed"]
    assert report["reader_identity"] == {"path": str(CORRECTED.resolve()), "sha256": sha(CORRECTED),
                                         "completion_source_sha256": sha(CORRECTED)}
    assert report["freeze_manifest_sha256"] == sha(MANIFEST)
    assert report["actual_prepared_asset_scope"]["asset_count"] == 1
    assert {str(path): sha(path) for path in paths} == original


def test_changed_actual_payload_bytes_rejected(case_copy):
    path = case_copy / "新工作台工程量_TEST.json"
    path.write_bytes(path.read_bytes() + b"\n ")
    changed = path.read_bytes()
    with pytest.raises(ValueError, match="actual successful case"):
        load_reader().verify(path)
    assert path.read_bytes() == changed


def test_wrong_acceptance_payload_sha_rejected(case_copy):
    acceptance_path = case_copy / "acceptance.json"
    acceptance = read_json(acceptance_path)
    acceptance["source_payload_sha256"] = "0" * 64
    write_json(acceptance_path, acceptance)
    with pytest.raises(ValueError, match="actual successful case"):
        load_reader().verify(case_copy / "新工作台工程量_TEST.json")


def test_actual_input_file_whitespace_change_still_rejected(case_copy):
    path = case_copy / "显式TEST输入.json"
    path.write_bytes(path.read_bytes() + b"\n ")
    changed = path.read_bytes()
    with pytest.raises(ValueError, match="Actual TEST input bytes differ"):
        load_reader().verify(case_copy / "新工作台工程量_TEST.json")
    assert path.read_bytes() == changed


def test_actual_terrain_byte_change_rejected_without_touching_original(case_copy):
    payload = read_json(case_copy / "新工作台工程量_TEST.json")
    original = Path(payload["terrain"]["path"])
    original_sha = sha(original)
    changed = case_copy / "changed_terrain.npz"
    changed.write_bytes(original.read_bytes() + b"\n ")
    payload["terrain"]["path"] = str(changed.resolve())
    path = rebind_payload(case_copy, payload)
    with pytest.raises(ValueError, match="Actual terrain SHA differs"):
        load_reader().verify(path)
    assert sha(original) == original_sha


@pytest.mark.parametrize("name", ["显式TEST输入.json", "startup_identity.json", "acceptance.json",
                                  "新工作台工程量_TEST.json"])
def test_missing_actual_case_file_rejected(case_copy, name):
    (case_copy / name).unlink()
    remaining = {str(p): sha(p) for p in case_copy.iterdir() if p.is_file()}
    with pytest.raises((ValueError, FileNotFoundError)):
        load_reader().verify(case_copy / "新工作台工程量_TEST.json")
    assert {str(p): sha(p) for p in case_copy.iterdir() if p.is_file()} == remaining


def test_missing_actual_terrain_file_rejected(case_copy):
    payload = read_json(case_copy / "新工作台工程量_TEST.json")
    payload["terrain"]["path"] = str(case_copy / "missing_terrain.npz")
    payload["inputs"]["terrain_choice"]["cache_file_sha256"] = payload["terrain"]["source_sha256"]
    payload["input_hash"] = input_hash(payload["inputs"], terrain_identity(payload["terrain"]))
    path = rebind_payload(case_copy, payload)
    with pytest.raises(FileNotFoundError):
        load_reader().verify(path)


def test_changed_actual_startup_file_rejected(case_copy):
    startup_path = case_copy / "startup_identity.json"
    startup = read_json(startup_path)
    startup["actual_accuracy"]["relative_tolerance"] = .01
    write_json(startup_path, startup)
    with pytest.raises(ValueError, match="Actual startup file differs"):
        load_reader().verify(case_copy / "新工作台工程量_TEST.json")


@pytest.mark.parametrize("field,value", [("actual_accuracy", {"relative_tolerance": .01}),
                                        ("explicit_TEST_input_file_sha256", "0" * 64),
                                        ("actual_terrain_cache_sha256", "0" * 64)])
def test_rebound_startup_still_requires_actual_frozen_input_and_terrain(case_copy, field, value):
    startup = read_json(case_copy / "startup_identity.json")
    startup[field] = value
    write_json(case_copy / "startup_identity.json", startup)
    acceptance = read_json(case_copy / "acceptance.json")
    acceptance["startup_identity"] = startup
    write_json(case_copy / "acceptance.json", acceptance)
    with pytest.raises(ValueError, match="accuracy|TEST input bytes|terrain cache"):
        load_reader().verify(case_copy / "新工作台工程量_TEST.json")


def test_actual_saved_floating_support_rejected_after_payload_rebinding(case_copy):
    payload = read_json(case_copy / "新工作台工程量_TEST.json")
    for point in payload["sections"][0]["ground_points"]:
        point[1] = -1000.
    path = rebind_payload(case_copy, payload)
    tampered = path.read_bytes()
    with pytest.raises(ValueError, match="support is floating or unknown"):
        load_reader().verify(path)
    support = read_json(case_copy / "buried_restore_support_readback.json")
    assert support["passed"] is False and support["failed_sections"] >= 1
    assert support["diagnostics"] and path.read_bytes() == tampered


def test_saved_convergence_failure_cannot_be_rebound_into_pass(case_copy):
    payload = read_json(case_copy / "新工作台工程量_TEST.json")
    check = payload["convergence_history"][-1]["checks"][0]
    check["difference_m3"] = check["allowed_m3"] + 1.
    path = rebind_payload(case_copy, payload)
    with pytest.raises(ValueError, match="Saved convergence failure"):
        load_reader().verify(path)


def test_actual_frozen_original_qa_helper_bytes_still_checked(case_copy, tmp_path):
    copied_qa = tmp_path / "copied_freeze"
    copied_qa.mkdir()
    manifest = read_json(MANIFEST)
    copied_manifest = copied_qa / MANIFEST.name
    copied_manifest.write_bytes(MANIFEST.read_bytes())
    for name in manifest["qa_helper_sha256"]:
        (copied_qa / name).write_bytes((QA / name).read_bytes())
    copied_helper = copied_qa / "verify_saved_cases.py"
    copied_helper.write_bytes(copied_helper.read_bytes() + b"\n# helper bytes changed\n")
    startup = read_json(case_copy / "startup_identity.json")
    startup["freeze_manifest_path"] = str(copied_manifest.resolve())
    startup["freeze_manifest_sha256"] = sha(copied_manifest)
    write_json(case_copy / "startup_identity.json", startup)
    acceptance = read_json(case_copy / "acceptance.json")
    acceptance.update(freeze_manifest_path=startup["freeze_manifest_path"],
                      freeze_manifest_sha256=startup["freeze_manifest_sha256"], startup_identity=startup)
    write_json(case_copy / "acceptance.json", acceptance)
    with pytest.raises(ValueError, match="Frozen QA helper changed: verify_saved_cases.py"):
        load_reader().verify(case_copy / "新工作台工程量_TEST.json")


def _recompute_retained_record_totals(payload):
    """Only for tamper tests: retain real saved geometry and integration values."""
    keys = ("excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume",
            "concrete_volume", "bedding_volume")
    references = {segment[key] for segment in payload["segments"]
                  for key in ("start_section_id", "mid_section_id", "end_section_id")}
    payload["sections"] = [section for section in payload["sections"] if section["section_id"] in references]
    for row in payload["rows"]:
        for key in keys:
            row[key] = sum(segment[key] for segment in payload["segments"] if segment["asset_id"] == row["asset_id"])
    for key in keys:
        total = sum(row[key] for row in payload["rows"])
        payload[key] = payload["quantities"][key] = total
    payload["convergence_history"][-1].update(section_count=len(payload["sections"]),
                                             segment_count=len(payload["segments"]))


def test_two_real_routes_use_prepared_ids_and_original_source_ranges(actual_two_route_case):
    report = load_reader().verify(actual_two_route_case / "新工作台工程量_TEST.json")
    scope = report["actual_prepared_asset_scope"]
    assert scope["asset_count"] == 2
    assert scope["assets"]["actual-pipe"]["station_start"] == 100.
    assert scope["assets"]["actual-route-2::actual-pipe"]["station_end"] == 210.


def test_support_receives_actual_unique_prepared_asset_for_each_saved_route(actual_two_route_case, monkeypatch):
    reader = load_reader()
    actual_inspect = reader.inspect_section_support
    seen = []

    def inspect_actual_source(asset, section):
        assert asset["asset_id"] == section["asset_id"]
        assert asset["route_id"] == section["route_id"]
        assert asset["original_asset_id"] == section["original_asset_id"]
        seen.append(asset["asset_id"])
        return actual_inspect(asset, section)

    monkeypatch.setattr(reader, "inspect_section_support", inspect_actual_source)
    report = reader.verify(actual_two_route_case / "新工作台工程量_TEST.json")
    assert report["buried_restore_support"]["passed"]
    assert len(seen) == report["counts"]["sections"]
    assert set(seen) == {"actual-pipe", "actual-route-2::actual-pipe"}


def test_removed_actual_object_with_self_consistent_saved_totals_rejected(actual_two_route_case, tmp_path):
    case = tmp_path / "removed_actual_object"
    shutil.copytree(actual_two_route_case, case)
    payload = read_json(case / "新工作台工程量_TEST.json")
    removed = "actual-route-2::actual-pipe"
    payload["rows"] = [row for row in payload["rows"] if row["asset_id"] != removed]
    payload["segments"] = [segment for segment in payload["segments"] if segment["asset_id"] != removed]
    for history in payload["convergence_history"]:
        history["checks"] = [check for check in history["checks"] if check["asset_id"] != removed]
    _recompute_retained_record_totals(payload)
    path = rebind_payload(case, payload)
    # Proves why checking actual prepared scope is necessary: the previous
    # corrected reader accepted these mutually consistent, incomplete tables.
    assert load_reader(QA / "verify_saved_cases_corrected_before_row_scope.py").verify(path)["passed"]
    with pytest.raises(ValueError, match="omit actual prepared assets"):
        load_reader().verify(path)


def test_shortened_actual_source_range_rejected_even_with_exact_retained_geometry(actual_two_route_case, tmp_path):
    case = tmp_path / "shortened_actual_source_range"
    shutil.copytree(actual_two_route_case, case)
    payload = read_json(case / "新工作台工程量_TEST.json")
    row = next(row for row in payload["rows"] if row["asset_id"] == "actual-pipe")
    row["station_end"] = 105.
    payload["segments"] = [segment for segment in payload["segments"]
                           if segment["asset_id"] != "actual-pipe" or segment["station_end"] <= 105.]
    _recompute_retained_record_totals(payload)
    path = rebind_payload(case, payload)
    assert load_reader(QA / "verify_saved_cases_corrected_before_row_scope.py").verify(path)["passed"]
    with pytest.raises(ValueError, match="source station range differs"):
        load_reader().verify(path)


@pytest.mark.parametrize("during", [False, True])
def test_actual_reader_source_change_rejected_without_touching_original(case_copy, tmp_path, monkeypatch, during):
    reader = load_reader()
    copy_path = tmp_path / "reader_copy.py"
    copy_path.write_bytes(CORRECTED.read_bytes())
    original_sha = sha(CORRECTED)
    monkeypatch.setattr(reader, "READER_PATH", copy_path.resolve())
    monkeypatch.setattr(reader, "READER_START_SHA256", sha(copy_path))
    if during:
        actual_verify = reader.verify_terrain_choice

        def changed_after_terrain_check(metadata):
            result = actual_verify(metadata)
            copy_path.write_bytes(copy_path.read_bytes() + b"\n# actual source changed during audit\n")
            return result

        monkeypatch.setattr(reader, "verify_terrain_choice", changed_after_terrain_check)
    else:
        copy_path.write_bytes(copy_path.read_bytes() + b"\n# actual source changed before audit\n")
    with pytest.raises(ValueError, match="reader changed"):
        reader.verify(case_copy / "新工作台工程量_TEST.json")
    assert sha(CORRECTED) == original_sha


def test_original_frozen_twenty_sources_and_four_helpers_unchanged():
    actual = frozen_bytes()
    assert len(actual) == 25
