"""Saved byte identities and portable section-workbench project readback."""
from copy import deepcopy
import json
from pathlib import Path
import shutil

import pytest

from app_渠系计算前端.earthwork.project_resources import prepare_project_resources, restore_project_resources, _hash_file
from app_渠系计算前端.earthwork.project_state import normalize_earthwork_payload
from app_渠系计算前端.project_codec import ProjectCodec, ProjectFormatError


def sample_project(tmp_path):
    source=tmp_path/"source";source.mkdir()
    paths=[]
    for name,contents in (("当前地形.dwg",b"real-current-dwg-bytes"),("当前网格.npz",b"current-tin-bytes"),
                          ("历史地形.dxf",b"historical-dxf-bytes"),("历史网格.npz",b"historical-tin-bytes"),
                          ("渠道输入.json",b'{"source":"actual-design"}')):
        path=source/name;path.write_bytes(contents);paths.append(path)
    current,cache,historical,oldcache,design=paths
    identity=lambda p,c:{"path":str(p),"source_sha256":_hash_file(p),"cache_path":str(c),"cache_sha256":_hash_file(c)}
    work={"networks":[],"pits":[],"excluded":[],"diagnostics":[],"input_files":[{"path":str(design),"sha256":_hash_file(design)}]}
    result={"method":"exact_tin_actual_midpoint_section_integration","status":"READY","converged":True,
            "input_hash":"actual-input-identity","terrain":identity(historical,oldcache),
            "sections":[{"section_id":"A:1","asset_id":"A","station":12.5,"center_xy":[20.,30.],
                         "ground_points":[[-5.,10.],[5.,10.]],"roles":{}}],
            "inputs":{"workbench":deepcopy(work)},"excavation_volume":123.456}
    data={"version":"2.0","earthwork_panel":{"schema_version":"1.0","kind":"section_workbench",
          "project_id":"stable-section-project","workbench_inputs":work,"terrain":identity(current,cache),
          "last_result":result,"result_status":"STALE"}}
    return data,paths


def test_section_project_relocates_current_and_historical_actual_file_types(tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"cache"))
    data,paths=sample_project(tmp_path)
    before=deepcopy(data)
    old=tmp_path/"old";old.mkdir();project=old/"工程.qxproj"
    saved=prepare_project_resources(data,project)
    project.write_text(json.dumps(saved,ensure_ascii=False),encoding="utf8")
    portable=saved["earthwork_panel"]["relative_resource_paths"]
    assert len(portable)==6
    assert portable["terrain.path"]["path"].endswith(".dwg")
    assert portable["terrain.cache_path"]["path"].endswith(".npz")
    assert portable["last_result.terrain.path"]["path"].endswith(".dxf")
    assert portable["workbench_inputs.input_files/0"]["path"].endswith(".json")
    moved=tmp_path/"moved";shutil.copytree(old,moved)
    for path in paths:path.unlink()
    restored=ProjectCodec.read(moved/project.name)["earthwork_panel"]
    assert restored["project_id"]=="stable-section-project"
    assert not restored.get("resource_issues")
    for key in ("terrain","last_result"):
        terrain=restored[key] if key=="terrain" else restored[key]["terrain"]
        assert Path(terrain["path"]).is_file() and _hash_file(terrain["path"])==terrain["source_sha256"]
        assert Path(terrain["cache_path"]).suffix==".npz"
        assert _hash_file(terrain["cache_path"])==terrain["cache_sha256"]
    assert restored["last_result"]["sections"]==before["earthwork_panel"]["last_result"]["sections"]
    assert restored["last_result"]["excavation_volume"]==123.456
    assert restored["last_result"]["input_hash"]=="actual-input-identity"
    assert data==before
    again=prepare_project_resources({"earthwork_panel":restored},tmp_path/"resaved.qxproj")
    assert again["earthwork_panel"]["project_id"]=="stable-section-project"


@pytest.mark.parametrize("nested", [False, True], ids=["original-project", "section-workbench-save-as"])
def test_archived_quantity_and_frozen_snapshot_survive_project_relocation(tmp_path, monkeypatch, nested):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    model_path = tmp_path / "archived-model.bin"
    model_path.write_bytes(b"archived model bytes")
    snapshot_path = tmp_path / "archived-snapshot.json"
    snapshot = {"input_hash": "frozen-input", "snapshot_id": "archived-calculation"}
    snapshot_path.write_text(json.dumps(snapshot), encoding="utf-8")
    result = {
        "status": "READY",
        "method": "archived_solid_calculation",
        "excavation_volume": 123.456,
        "input_hash": snapshot["input_hash"],
        "calculation_snapshot_id": snapshot["snapshot_id"],
        "calculation_snapshot": snapshot,
        "calculation_snapshot_path": str(snapshot_path),
        "calculation_snapshot_sha256": _hash_file(snapshot_path),
        "calculation_snapshot_verified": True,
        "model_path": str(model_path),
        "model_sha256": _hash_file(model_path),
    }
    archived = {
        "schema_version": "1.0",
        "project_id": "archived-quantity-project",
        "assets": [],
        "last_result": result,
    }
    payload = archived
    if nested:
        original = tmp_path / "original" / "旧工程.qxproj"
        saved_original = prepare_project_resources({"earthwork_panel": archived}, original)
        archived = restore_project_resources(saved_original, original)["earthwork_panel"]
        payload = {
            "schema_version": "1.0",
            "kind": "section_workbench",
            "project_id": "current-section-project",
            "workbench_inputs": {"networks": [], "pits": []},
            "legacy_payload": archived,
        }
    data = {"version": "2.0", "earthwork_panel": payload}
    project = tmp_path / "saved" / "工程.qxproj"
    saved = prepare_project_resources(data, project)
    project.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    moved = tmp_path / "moved"
    shutil.copytree(project.parent, moved)
    model_path.unlink()
    snapshot_path.unlink()

    reopened = ProjectCodec.read(moved / project.name)
    reopened_payload = reopened["earthwork_panel"]
    restored_archive = reopened_payload["legacy_payload"] if nested else reopened_payload
    restored = restored_archive["last_result"]
    for key in ("status", "method", "excavation_volume", "calculation_snapshot", "input_hash"):
        assert restored[key] == result[key]
    assert _hash_file(restored["model_path"]) == result["model_sha256"]
    assert _hash_file(restored["calculation_snapshot_path"]) == result["calculation_snapshot_sha256"]

    restored["calculation_snapshot_id"] = "different-snapshot"
    with pytest.raises(ValueError, match="实际计算快照"):
        prepare_project_resources(reopened, tmp_path / "invalid.qxproj")


def test_corrupt_new_resource_does_not_substitute_previous_cache(tmp_path,monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"cache"))
    data,_=sample_project(tmp_path);data["earthwork_panel"]["result_status"]="READY"
    project=tmp_path/"project.qxproj";saved=prepare_project_resources(data,project)
    assert not restore_project_resources(saved,project)["earthwork_panel"].get("resource_issues")
    entry=saved["earthwork_panel"]["relative_resource_paths"]["last_result.terrain.cache_path"]
    (project.parent/entry["path"]).write_bytes(b"changed-after-save")
    restored=restore_project_resources(saved,project)["earthwork_panel"]
    assert restored["result_status"]=="MISSING"
    assert not restored["valid_result"]
    assert "portable_resources" not in restored["last_result"]["terrain"]["cache_path"]
    assert restored["last_result"]["excavation_volume"]==123.456


def test_normalizer_accepts_new_workbench_shape_and_rejects_duplicate_ids(tmp_path):
    data,_=sample_project(tmp_path)
    payload=data["earthwork_panel"]
    assert normalize_earthwork_payload(payload)==payload
    malformed=deepcopy(payload);malformed["workbench_inputs"]["networks"]=[{"assets":[{"asset_id":"same"},{"asset_id":"same"}]}]
    with pytest.raises(ValueError,match="唯一"):
        normalize_earthwork_payload(malformed)
    malformed=deepcopy(payload);malformed["workbench_inputs"]["pits"]=[{"asset_id":"P","section":{"floor_elevation":float('nan')}}]
    with pytest.raises(ValueError,match="非有限"):
        normalize_earthwork_payload(malformed)


def test_direct_inputs_contract_files_are_also_portable(tmp_path):
    data,paths=sample_project(tmp_path)
    earth=data["earthwork_panel"]
    earth["inputs"]=earth.pop("workbench_inputs")
    saved=prepare_project_resources(data,tmp_path/"direct.qxproj")["earthwork_panel"]
    assert "inputs.input_files/0" in saved["relative_resource_paths"]
    assert normalize_earthwork_payload(saved)["project_id"]==earth["project_id"]


def test_siphon_axis_file_moves_with_draft_and_calculated_snapshot(tmp_path, monkeypatch):
    from 土石方计算.services.independent_project import input_hash, terrain_identity
    from 土石方计算.io.section_exporter import _source_records

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    data, paths = sample_project(tmp_path)
    axis_path = paths[0].parent / "倒虹吸中心轴线.dxf"
    axis_path.write_bytes(b"siphon axis source")
    source = {"kind": "quantity_dxf", "path": str(axis_path), "sha256": _hash_file(axis_path)}
    workbench = data["earthwork_panel"]["workbench_inputs"]
    workbench.pop("input_files")
    workbench["networks"] = [{"assets": [{"asset_id": "S1", "kind": "siphon",
                                        "siphon_axis_input": {"source": source}}]}]
    result = data["earthwork_panel"]["last_result"]
    result["inputs"]["workbench"] = deepcopy(workbench)
    terrain = terrain_identity(result["terrain"])
    result["input_hash"] = input_hash(result["inputs"], terrain)

    project = tmp_path / "saved" / "工程.qxproj"
    saved = prepare_project_resources(data, project)
    project.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf8")
    axis_path.unlink()
    reopened = ProjectCodec.read(str(project))["earthwork_panel"]
    assert not reopened.get("resource_issues")
    restored = reopened["last_result"]
    assert input_hash(restored["inputs"], terrain) == result["input_hash"]
    restored_sources = [item for item in _source_records(restored) if item.get("kind") == "quantity_dxf"]
    assert len(restored_sources) == 1
    assert Path(restored_sources[0]["path"]).suffix == ".dxf"
    assert _hash_file(restored_sources[0]["path"]) == source["sha256"]
    restored_sources[0]["sha256"] = "a" * 64
    assert input_hash(restored["inputs"], terrain) != result["input_hash"]


def test_project_normalization_preserves_independent_inputs():
    saved = {"schema_version": "1.0", "independent": {"schema_version": "1.0",
             "line_rows": [["0","1","",""], ["","","",""]]}}
    source = {"version":"2.0", "earthwork_panel":saved, "future_annotation":{"note":"原样"}}
    before = deepcopy(source)
    normalized = ProjectCodec.normalize(source)
    assert source == before
    assert normalized["earthwork_panel"]["independent"] == saved["independent"]
    assert ProjectCodec.normalize(normalized) == normalized
    assert normalized["future_annotation"] == source["future_annotation"]
@pytest.mark.parametrize("independent", [[], {"schema_version":"9.0"}])
def test_bad_independent_block_is_rejected_before_project_ui_restore(independent):
    with pytest.raises(ProjectFormatError):
        ProjectCodec.normalize({"version":"2.0", "earthwork_panel":{
            "schema_version":"1.0","assets":[],"independent":independent}})


@pytest.mark.parametrize("field,bad_value", [
    ("section_source","unknown"), ("section_source",None), ("section_source",False),
    ("use_linear_grades","false"), ("use_linear_grades",1), ("use_linear_grades",None),
    ("use_site_grades","true"), ("use_site_grades",0), ("use_site_grades",None),
])
def test_invalid_saved_modes_are_rejected(field, bad_value):
    incoming = dict({field:bad_value, "line_rows":[[0,0,0,1],[10,10,0,1]],
                     "terrain_path":"不应载入.json", "last_result":None})
    source = {"version":"2.0", "earthwork_panel":{
        "schema_version":"1.0", "assets":[], "independent":incoming}}
    untouched = deepcopy(source)
    with pytest.raises(ProjectFormatError):
        ProjectCodec.normalize(source)
    assert source == untouched
