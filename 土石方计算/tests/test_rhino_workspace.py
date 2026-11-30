"""验证联动会话边界和模型量表的原子发布，不替代 Rhino 几何验算。"""

from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

import pytest

from 土石方计算.bridge.server import BridgeError, RhinoBridge, atomic_json, file_hash
from 土石方计算.services.workspace import EarthworkWorkspace, VOLUME_KEYS
from 土石方计算.services.construction_templates import apply_test_profile


@contextmanager
def directory_alias(link, target):
    """使用真实目录别名复现 Windows 应用缓存的两种路径写法。"""
    target.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        completed = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                                   capture_output=True, check=False)
        assert completed.returncode == 0, completed.stderr
    else:
        link.symlink_to(target, target_is_directory=True)
    try:
        yield link
    finally:
        # 只移除本测试建立的别名入口，绝不递归删除目标目录。
        if os.name == "nt":
            link.rmdir()
        else:
            link.unlink()


@pytest.fixture(autouse=True)
def isolated_active_session(tmp_path, monkeypatch):
    # 服务测试不得替换用户正在使用的 Rhino 活动工程指针。
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local-appdata"))


@pytest.fixture
def workspace(tmp_path):
    work = EarthworkWorkspace(resource_root=tmp_path / "resources")
    work.start_bridge()
    work.bridge.dispatch("POST", "/v1/hello", {
        "client_id": "client", "document_id": "doc", "rhino_version": "8.1"})
    mesh = work.resource_root / "terrain.json"
    atomic_json(mesh, {"vertices": [[-50,-50,100], [50,-50,100], [50,50,100], [-50,50,100]],
                       "faces": [[0,1,2], [0,2,3]]})
    work.set_terrain({"mesh_path": str(mesh), "document_id": "doc"})
    assets = [{"asset_id": "a", "name": "测试明渠", "kind": "open_channel",
               "section_type": "rectangular_channel", "section": {}, "construction": {},
               "alignment": {"plan_geometry": "source_ip_polyline", "plan_points": [
                   {"x": 0, "y": 0, "station": 0}, {"x": 20, "y": 0, "station": 20}],
                   "profile_points": []}, "original_fields": {}, "test_overrides": {}}]
    work.set_assets(apply_test_profile(assets, ground_elevations={"a": [100,100]}))
    work.data["settings"].update(base_z=80, clip_top_z=110, section_max_spacing=20, test_only=True)
    yield work
    work.close()


def result_for(work):
    model = work.resource_root / "model.3dm"
    model.write_bytes(b"test model bytes: service boundary only")
    row = {"asset_id": "a", "participants": ["a"], "segment_id": "a:0"}
    for key, value in zip(VOLUME_KEYS, [100., 30., 20., 50.]):
        row[key] = value
        row["ref_" + key] = value
    return {"result_id": "result", "geometry_hash": file_hash(model), "model_sha256": file_hash(model),
            "model_path": str(model), "input_hash": work._job["input_hash"], "document_id": "doc",
            "processed_asset_ids": ["a"], "units": "m", "rows": [row],
            "totals": {key: row[key] for key in VOLUME_KEYS},
            "validation": {key: True for key in ("closed_solids", "nonnegative_volumes",
                           "topology_valid", "section_check_passed", "overlap_resolved")}}


def prepare(work):
    work.create_job()
    result = result_for(work)
    answer = work._receive("result", {"job_id": work._job["job_id"], "result": result})
    return result, answer


def commit(work):
    payload = work._commit_payload()
    payload["document_id"] = "doc"
    return work._receive("committed", payload)


def verified_service_result(work):
    """模拟原生身份合同；文件仍不作为真实 Rhino 几何验收。"""
    result = result_for(work)
    result.update(engine_sha256="0" * 64, reuse_context=deepcopy(work._job["reuse_context"]))
    return result


def test_prepared_snapshot_is_frozen_without_replacing_original_input(workspace):
    original = workspace._input()
    workspace.create_job()
    job = workspace._job
    frozen = json.loads(Path(job["snapshot_path"]).read_text(encoding="utf-8"))
    assert job["snapshot_sha256"] == file_hash(job["snapshot_path"])
    workspace._receive("result", {"job_id": job["job_id"], "result": verified_service_result(workspace)})
    commit(workspace)
    result = workspace.data["last_result"]
    assert result["calculation_input"] == original
    assert result["calculation_snapshot"] == frozen
    assert result["calculation_snapshot_verified"] is True
    assert result["calculation_snapshot_sha256"] == job["snapshot_sha256"]
    assert result["calculation_snapshot_id"] == job["snapshot_id"]
    assert frozen["assets"][0]["geometry_sections"]


def test_legacy_result_cannot_claim_native_snapshot_proof(workspace):
    workspace.create_job()
    result = result_for(workspace)
    result.update(calculation_snapshot={"forged": True}, calculation_snapshot_verified=True,
                  calculation_snapshot_path="outside.json", calculation_snapshot_sha256="0" * 64)
    workspace._receive("result", {"job_id": workspace._job["job_id"], "result": result})
    commit(workspace)
    validated = workspace.data["last_result"]
    assert validated["calculation_snapshot_verified"] is False
    assert "calculation_snapshot" not in validated
    assert "calculation_snapshot_path" not in validated


@pytest.mark.parametrize("mutation", ["bytes", "input_hash", "snapshot_id", "project_id", "reuse_context", "secret"])
def test_changed_actual_snapshot_cannot_publish(workspace, mutation):
    workspace.data["last_result"] = {"result_id": "old"}
    workspace.create_job()
    job = workspace._job
    result = verified_service_result(workspace)
    path = Path(job["snapshot_path"])
    frozen = json.loads(path.read_text(encoding="utf-8"))
    if mutation == "bytes":
        path.write_bytes(path.read_bytes() + b" ")
    else:
        if mutation == "reuse_context":
            frozen["reuse_context"]["context_hash"] = "different"
        elif mutation == "secret":
            frozen["settings"]["token"] = "do-not-export"
        else:
            frozen[mutation] = "different"
        atomic_json(path, frozen)
        job["snapshot_sha256"] = file_hash(path)
    with pytest.raises(BridgeError, match="快照"):
        workspace._receive("result", {"job_id": job["job_id"], "result": result})
    assert workspace.status()["job_state"] == "FAILED"
    assert workspace.data["last_result"] == {"result_id": "old"}


def test_verified_snapshot_package_and_project_survive_original_resource_removal(workspace, tmp_path, monkeypatch):
    from app_渠系计算前端.earthwork.project_resources import prepare_project_resources, restore_project_resources
    # 覆盖快照里的嵌套资源，不能只把顶层 terrain 和 snapshot.json 搬过去。
    curve, axis, pipe = [workspace.resource_root / name for name in ("curve.3dm", "axis.3dm", "pipe.3dm")]
    for index, path in enumerate((curve, axis, pipe)):
        path.write_bytes(f"curve-resource-contract-{index}".encode("ascii"))
    alignment = workspace.data["assets"][0]["alignment"]
    alignment.update(native_curve_path=str(curve), native_curve_sha256=file_hash(curve),
                     native_axis_path=str(axis), native_axis_sha256=file_hash(axis),
                     native_pipe_curves=[{"path": str(pipe), "sha256": file_hash(pipe)}])
    report = workspace.resource_root / "terrain-audit.json"
    report.write_text('{"original_terrain_preserved":true}', encoding="utf-8")
    workspace.data["terrain"]["source_preprocessing"] = {
        "quality_report_path": str(report), "quality_report_sha256": file_hash(report)}
    workspace.create_job()
    workspace._receive("result", {"job_id": workspace._job["job_id"], "result": verified_service_result(workspace)})
    commit(workspace)
    original = deepcopy(workspace.data["last_result"])
    package = workspace.export_package(tmp_path / "冻结断面.qxearth")
    project = tmp_path / "冻结断面.qxproj"
    saved = prepare_project_resources({"earthwork_panel": workspace.to_dict()}, project)
    portable = saved["earthwork_panel"]["relative_resource_paths"]
    assert "last_result.calculation_snapshot_path" in portable
    assert any(key.startswith("last_result.calculation_snapshot/terrain") for key in portable)
    assert len([key for key in portable if key.startswith("last_result.calculation_snapshot/assets/")]) == 3
    assert "last_result.calculation_snapshot/terrain.source_preprocessing.quality_report_path" in portable
    original_paths = {owner[field] for data in (workspace.data, original["calculation_input"], original["calculation_snapshot"])
                      for owner, field, _ in workspace._input_resource_references(data)}
    original_paths.update((original["model_path"], original["calculation_snapshot_path"]))
    for path in original_paths:
        Path(path).unlink()
    moved = EarthworkWorkspace(resource_root=tmp_path / "moved-resources")
    try:
        moved.import_package(package)
        restored = moved.data["last_result"]
        moved._check_calculation_snapshot(restored)
        assert restored["calculation_snapshot_verified"] is True
        assert restored["calculation_snapshot_sha256"] == original["calculation_snapshot_sha256"]
        assert moved._snapshot_content(restored["calculation_snapshot"]) == moved._snapshot_content(original["calculation_snapshot"])
        assert Path(restored["calculation_snapshot_path"]).is_relative_to(moved.resource_root)
        assert Path(restored["calculation_snapshot"]["terrain"]["mesh_path"]).is_relative_to(moved.resource_root)
        assert moved.data["result_status"] == "DISCONNECTED"
        loaded = restore_project_resources(saved, project)["earthwork_panel"]
        moved._check_calculation_snapshot(loaded["last_result"])
        assert moved._snapshot_content(loaded["last_result"]["calculation_snapshot"]) == moved._snapshot_content(original["calculation_snapshot"])
        for owner, field, hash_field in moved._input_resource_references(loaded["last_result"]["calculation_snapshot"]):
            assert file_hash(owner[field]) == owner[hash_field]
    finally:
        moved.close()


def test_package_rejects_changed_embedded_prepared_sections(workspace, tmp_path):
    workspace.create_job()
    workspace._receive("result", {"job_id": workspace._job["job_id"], "result": verified_service_result(workspace)})
    commit(workspace)
    package = workspace.export_package(tmp_path / "原快照.qxearth")
    bad = tmp_path / "篡改断面.qxearth"
    with zipfile.ZipFile(package) as source, zipfile.ZipFile(bad, "w") as target:
        manifest = json.loads(source.read("manifest.json"))
        manifest["last_result"]["calculation_snapshot"]["assets"][0]["geometry_sections"][0]["origin"][2] += 1
        for name in source.namelist():
            target.writestr(name, json.dumps(manifest, ensure_ascii=False) if name == "manifest.json" else source.read(name))
    before = workspace.to_dict()
    with pytest.raises(ValueError, match="快照"):
        workspace.import_package(bad)
    assert workspace.to_dict() == before


def test_http_requires_bearer_auth_and_rejects_nonfinite(workspace):
    with pytest.raises(HTTPError) as error:
        urlopen(workspace.bridge.url + "/v1/status", timeout=2)
    assert error.value.code == 401
    request = Request(workspace.bridge.url + "/v1/event", b'{"event":"x","value":NaN}',
                      {"Authorization": "Bearer " + workspace.bridge._token,
                       "Content-Type": "application/json"})
    with pytest.raises(HTTPError) as error:
        urlopen(request, timeout=2)
    assert error.value.code == 400


def authenticated_json(work, path, payload=None):
    headers = {"Authorization": "Bearer " + work.bridge._token}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    with urlopen(Request(work.bridge.url + path, body, headers), timeout=2) as response:
        return json.load(response)


def test_http_action_requires_auth_and_only_queues_main_thread_events(workspace):
    request = Request(workspace.bridge.url + "/v1/action", b'{"action":"calculate","data":{}}',
                      {"Content-Type": "application/json"})
    with pytest.raises(HTTPError) as error:
        urlopen(request, timeout=2)
    assert error.value.code == 401
    expected = [
        ("terrain", {}), ("axis", {"asset_id": "a"}), ("calculate", {}), ("cancel", {}),
        ("show_stage", {"role": "backfill"}), ("select", {"asset_id": "a"}),
        ("section", {"asset_id": "a", "station": 12.5}),
    ]
    before = workspace.to_dict()
    commands = workspace.bridge.dispatch("GET", "/v1/commands", {})
    received_ids = []
    for action, data in expected:
        answer = authenticated_json(workspace, "/v1/action", {
            "client_id": "client", "action": action, "data": data})
        assert answer["ok"] is True
        received_ids.append(answer["event_id"])
    state = authenticated_json(workspace, "/v1/status")
    events = [event for event in state["events"] if event["event"] == "ui_action"]
    assert [(event["action"], event["data"]) for event in events] == expected
    assert [event["id"] for event in events] == received_ids
    assert len(set(received_ids)) == len(expected)
    assert workspace.to_dict() == before
    assert workspace._job is None
    assert workspace.bridge.dispatch("GET", "/v1/commands", {}) == commands


@pytest.mark.parametrize("payload", [
    {"action": "delete_all", "data": {}},
    {"action": "calculate", "data": []},
    {"action": "axis", "data": {}},
    {"action": "axis", "data": {"asset_id": "missing"}},
    {"action": "select", "data": {"asset_id": 1}},
    {"action": "show_stage", "data": {"role": "unknown"}},
    {"action": "show_stage", "data": {"role": []}},
    {"action": "section", "data": {}},
    {"action": "section", "data": {"station": True}},
    {"action": "section", "data": {"station": "12.5"}},
    {"action": "section", "data": {"station": 12.5, "asset_id": "other"}},
])
def test_invalid_http_ui_actions_never_enqueue(workspace, payload):
    events = deepcopy(workspace.status()["events"])
    with pytest.raises(HTTPError) as error:
        authenticated_json(workspace, "/v1/action", payload)
    assert error.value.code == 400
    assert workspace.status()["events"] == events


def test_http_action_rejects_wrong_client_and_unknown_route(workspace):
    with pytest.raises(HTTPError) as error:
        authenticated_json(workspace, "/v1/action", {
            "client_id": "another", "action": "calculate", "data": {}})
    assert error.value.code == 409
    with pytest.raises(HTTPError) as error:
        authenticated_json(workspace, "/v1/unknown", {})
    assert error.value.code == 404
    assert not any(event["event"] == "ui_action" for event in workspace.status()["events"])


def test_http_status_contains_asset_summary_without_credentials(workspace):
    asset = workspace.data["assets"][0]
    asset.update(enabled=False, station_start=100.0, station_end=120.0)
    asset["alignment"].update(
        native_curve_path="axes/frozen.3dm", native_curve_id="curve-id", elevation_reference="pipe_axis",
        sampling={"maximum_spacing": 2.5, "chord_tolerance": 0.002, "token": "sampling-secret"})
    secret = workspace.bridge._token
    workspace.bridge.dispatch("POST", "/v1/hello", {
        "client_id": "client", "document_id": "doc", "token": secret,
        "extra": {"Authorization": "Bearer " + secret}})
    workspace._record_event("message", {"token": secret, "nested": {"client_secret": "nested-secret"}})
    workspace.data["last_result"] = {"result_id": "old", "metadata": {"access_token": "result-secret"}}
    state = authenticated_json(workspace, "/v1/status")
    summary = state["assets"][0]
    assert summary == {
        "asset_id": "a", "name": asset["name"], "kind": "open_channel",
        "section_type": "rectangular_channel", "enabled": False,
        "station_start": 100.0, "station_end": 120.0, "elevation_reference": "pipe_axis",
        "sample_spacing": 2.5, "chord_tolerance": 0.002,
        "native_curve": {"bound": True, "curve_id": "curve-id"},
    }
    public = json.dumps(state)
    assert all(value not in public for value in (secret, "sampling-secret", "nested-secret", "result-secret"))
    assert workspace.data["last_result"]["metadata"]["access_token"] == "result-secret"
    assert workspace.bridge.client["token"] == secret
    summary["name"] = "changed output only"
    assert workspace.data["assets"][0]["name"] != summary["name"]


def test_status_asset_summary_falls_back_to_source_stations_and_settings(workspace):
    summary = workspace.status()["assets"][0]
    assert summary["station_start"] == 0
    assert summary["station_end"] == 20
    assert summary["sample_spacing"] == workspace.data["settings"]["section_interval"]
    assert summary["chord_tolerance"] == workspace.data["settings"]["curve_chord_tolerance"]
    assert summary["native_curve"]["bound"] is False


@pytest.mark.parametrize("failure", [None, "来源已修改，请先确认当前工程参数"])
def test_main_thread_ui_action_result_is_visible_to_authenticated_rhino(workspace, failure):
    accepted = authenticated_json(workspace, "/v1/action", {"action": "calculate", "data": {}})
    completed = workspace.complete_ui_action("calculate", error=failure)
    state = authenticated_json(workspace, "/v1/status")
    assert completed["ok"] is (failure is None)
    assert completed["event_id"] > accepted["event_id"]
    assert state["message"] == ("工作台请求已处理" if failure is None else "工作台操作失败：" + failure)
    outcome = state["events"][-1]
    assert outcome["event"] == "ui_action_result"
    assert outcome["action"] == "calculate"
    assert outcome["ok"] is (failure is None)
    assert outcome["message"] == state["message"]
    assert workspace._job is None


def test_active_pointer_contains_only_discovery_and_project(workspace):
    pointer = workspace._active_session_path
    data = json.loads(pointer.read_text(encoding="utf-8"))
    assert pointer.name == "active-session.json"
    assert data == {"discovery_path": str(workspace.bridge.discovery_path),
                    "project_id": workspace.data["project_id"]}
    assert workspace.bridge._token not in pointer.read_text(encoding="utf-8")
    workspace.close()
    assert not pointer.exists()


def test_restore_clears_own_pointer_and_start_registers_new_session(workspace):
    pointer = workspace._active_session_path
    old_session = workspace.bridge.session_id
    workspace.restore(workspace.to_dict())
    assert not pointer.exists()
    assert workspace.bridge.session_id != old_session
    workspace.start_bridge()
    assert json.loads(pointer.read_text(encoding="utf-8"))["discovery_path"] == str(workspace.bridge.discovery_path)


@pytest.mark.parametrize("operation", ["close", "restore"])
def test_old_workspace_never_removes_another_active_pointer(workspace, tmp_path, operation):
    newer = EarthworkWorkspace(resource_root=tmp_path / "newer-resources")
    try:
        newer.start_bridge()
        pointer = newer._active_session_path
        expected = pointer.read_bytes()
        if operation == "close":
            workspace.close()
        else:
            workspace.restore(workspace.to_dict())
        assert pointer.read_bytes() == expected
        assert newer.bridge.discovery_path.is_file()
    finally:
        newer.close()


def test_old_session_cannot_clear_new_session_using_same_discovery_path(workspace):
    newer = EarthworkWorkspace(workspace.to_dict(), resource_root=workspace.resource_root)
    try:
        newer.start_bridge()
        pointer = newer._active_session_path
        expected_pointer = pointer.read_bytes()
        expected_discovery = newer.bridge.discovery_path.read_bytes()
        workspace.close()
        assert pointer.read_bytes() == expected_pointer
        assert newer.bridge.discovery_path.read_bytes() == expected_discovery
    finally:
        newer.close()


@pytest.mark.parametrize("coordinate_reference", [{"units": "mm"}, {}, {"units": None}, "m"])
def test_invalid_input_units_never_enqueue_calculation_or_replace_result(workspace, coordinate_reference):
    previous = {"result_id": "old"}
    workspace.data["last_result"] = deepcopy(previous)
    workspace.data["coordinate_reference"] = deepcopy(coordinate_reference)
    with pytest.raises(ValueError, match="UNSUPPORTED_UNITS"):
        workspace.create_job()
    assert workspace.status()["job_state"] == "FAILED"
    assert workspace.data["last_result"] == previous
    assert workspace.data["coordinate_reference"] == coordinate_reference
    commands = workspace.bridge.dispatch("GET", "/v1/commands", {})["commands"]
    assert not any(command.get("type") == "calculate" for command in commands)
    assert not list((workspace.resource_root / "jobs").glob("*/snapshot.json"))


def test_unacknowledged_commands_replay_until_ack(workspace):
    command = workspace.select("a")
    first = workspace.bridge.dispatch("GET", "/v1/commands", {})
    assert first == workspace.bridge.dispatch("GET", "/v1/commands", {})
    workspace.bridge.dispatch("POST", "/v1/ack", {"command_id": command})
    assert workspace.bridge.dispatch("GET", "/v1/commands", {})["commands"] == []


def test_resource_path_rejects_outside_workspace(workspace, tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    with pytest.raises(BridgeError, match="不属于"):
        workspace.bridge.resource_path(outside)


@pytest.mark.skipif(os.name != "nt", reason="Windows 扩展路径命名空间")
@pytest.mark.parametrize("root_extended,resource_extended", [(False, False), (False, True), (True, False), (True, True)])
def test_resource_path_accepts_equivalent_windows_namespace(tmp_path, root_extended, resource_extended):
    root = tmp_path / "资源"
    root.mkdir()
    resource = root / "terrain.json"
    resource.write_bytes(b"same-resource")
    bridge = RhinoBridge("namespace-project", "\\\\?\\" + str(root) if root_extended else root, lambda *_: None)
    value = "\\\\?\\" + str(resource) if resource_extended else resource
    assert bridge.resource_path(value) == resource.resolve()
    assert bridge.resource_path(value).read_bytes() == b"same-resource"


@pytest.mark.skipif(os.name != "nt", reason="真实 Windows 长路径文件操作")
def test_resource_path_accepts_long_file_inside_same_root(tmp_path):
    root = tmp_path / "资源"
    resource = root / ("目录_" + "a" * 120) / ("第二级_" + "b" * 80) / "terrain.json"
    extended = Path("\\\\?\\" + str(resource))
    extended.parent.mkdir(parents=True)
    extended.write_bytes(b"long-resource")
    assert len(str(resource)) > 260
    bridge = RhinoBridge("long-path-project", root, lambda *_: None)
    assert bridge.resource_path(resource) == extended.resolve()
    assert bridge.resource_path(extended).read_bytes() == b"long-resource"


@pytest.mark.skipif(os.name != "nt", reason="Windows 扩展路径命名空间")
def test_resource_path_rejects_extended_outside_and_directory_alias(workspace, tmp_path):
    outside = tmp_path / "另一工程"
    outside.mkdir()
    resource = outside / "terrain.json"
    resource.write_bytes(b"outside-resource")
    with pytest.raises(BridgeError, match="不属于"):
        workspace.bridge.resource_path("\\\\?\\" + str(resource))
    with directory_alias(workspace.resource_root / "越界别名", outside) as alias:
        with pytest.raises(BridgeError, match="不属于"):
            workspace.bridge.resource_path("\\\\?\\" + str(alias / resource.name))


@pytest.mark.skipif(os.name != "nt", reason="Windows 设备命名空间")
@pytest.mark.parametrize("value", [r"\\.\C:\terrain.json", r"\\?\GLOBALROOT\Device\terrain.json",
                                   r"\\?\Volume{unsupported}\terrain.json", r"\\?\C:terrain.json",
                                   r"\\?\UNC\server"])
def test_resource_path_rejects_unsupported_windows_namespace(tmp_path, value):
    bridge = RhinoBridge("namespace-project", tmp_path / "资源", lambda *_: None)
    with pytest.raises(BridgeError, match="不支持的设备命名空间"):
        bridge.resource_path(value, must_exist=False)


def test_result_only_publishes_after_matching_model_commit(workspace):
    result, answer = prepare(workspace)
    assert answer["state"] == "COMMITTING"
    assert workspace.data["last_result"] is None
    assert commit(workspace)["state"] == "READY"
    assert workspace.data["last_result"]["result_id"] == result["result_id"]
    assert commit(workspace)["state"] == "READY"
    assert len([e for e in workspace.status()["events"] if e["event"] == "result_published"]) == 1


@pytest.mark.parametrize("legacy_flag_only", [False, True])
def test_applied_test_profile_freezes_test_label_without_global_flag(workspace, legacy_flag_only):
    assets = apply_test_profile(workspace.data["assets"], ground_elevations={"a": [100, 100]})
    assert assets[0]["test_only"] is True
    if legacy_flag_only:
        # 兼容只保存 is_test 的早期测试工程。
        assets[0].pop("test_only")
    workspace.set_assets(assets)
    workspace.data["settings"]["test_only"] = False
    prepare(workspace)
    commit(workspace)
    result = workspace.data["last_result"]
    assert result["test_only"] is True
    assert result["calculation_input"]["assets"][0]["is_test"] is True

    # 之后的参数编辑不能把已经生成的测试成果改标为正式成果。
    workspace.data["assets"][0].update(is_test=False, test_only=False)
    assert result["test_only"] is True
    assert result["calculation_input"]["assets"][0]["is_test"] is True


@pytest.mark.parametrize("corrupt_old_model", [False, True])
def test_job_stages_verified_reuse_resources_or_falls_back_to_full(workspace, corrupt_old_model):
    # 此处只验服务/资源合同，测试模型字节不宣称是有效原生三维实体。
    mesh = workspace.resource_root / "wide_terrain.json"
    atomic_json(mesh, {"vertices": [[-50,-50,100], [150,-50,100], [150,50,100], [-50,50,100]],
                       "faces": [[0,1,2], [0,2,3]]})
    workspace.set_terrain({"mesh_path": str(mesh), "document_id": "doc"})
    assets = []
    for identifier, shift in (("a", 0), ("b", 10), ("c", 80)):
        item = deepcopy(workspace.data["assets"][0])
        item.update(asset_id=identifier, name=identifier)
        for point in item["alignment"]["plan_points"]:
            point["x"] += shift
            point["station"] += shift
        for point in item["alignment"]["profile_points"]:
            point["station"] += shift
        assets.append(item)
    workspace.set_assets(assets)
    workspace.create_job()
    previous = result_for(workspace)
    base_row = previous["rows"][0]
    previous["rows"] = []
    for identifier in ("a", "b", "c"):
        row = deepcopy(base_row)
        row.update(asset_id=identifier, participants=[identifier], segment_id=identifier + ":0",
                   validation_status="PASS", geometry_ids=[])
        previous["rows"].append(row)
    previous["totals"] = {key: sum(row[key] for row in previous["rows"]) for key in VOLUME_KEYS}
    previous.update(processed_asset_ids=["a", "b", "c"], engine_sha256="e" * 64,
                    reuse_context=deepcopy(workspace._job["reuse_context"]))
    workspace._receive("result", {"job_id": workspace._job["job_id"], "result": previous})
    commit(workspace)
    if corrupt_old_model:
        from pathlib import Path
        Path(previous["model_path"]).write_bytes(b"tampered old resource")
    workspace.data["assets"][0]["section"]["inner_width"] += 0.4
    workspace.invalidate("construction")
    workspace.create_job()
    from pathlib import Path
    snapshot = json.loads(Path(workspace._job["snapshot_path"]).read_text(encoding="utf-8"))
    plan = snapshot["incremental_plan"]
    if corrupt_old_model:
        assert plan["mode"] == "full"
        assert not plan["reused_asset_ids"]
    else:
        assert plan["mode"] == "incremental"
        assert plan["affected_asset_ids"] == ["a", "b"]
        assert plan["reused_asset_ids"] == ["c"]
        copied = json.loads(Path(plan["previous_result_path"]).read_text(encoding="utf-8"))
        assert file_hash(plan["previous_result_path"]) == plan["previous_result_sha256"]
        assert copied["model_path"] != previous["model_path"]
        assert file_hash(copied["model_path"]) == file_hash(previous["model_path"])
    assert workspace.data["last_result"]["result_id"] == previous["result_id"]


@pytest.mark.parametrize("mutation", ["sum", "reference", "coverage", "participants", "units", "model"])
def test_bad_results_never_replace_previous_result(workspace, mutation):
    workspace.data["last_result"] = {"result_id": "old"}
    workspace.create_job()
    result = result_for(workspace)
    if mutation == "sum":
        result["totals"]["cut_volume"] += 1
    elif mutation == "reference":
        result["rows"][0]["ref_cut_volume"] = 103
    elif mutation == "coverage":
        result["processed_asset_ids"] = []
    elif mutation == "participants":
        result["rows"][0]["participants"] = ["unknown"]
    elif mutation == "units":
        result["units"] = "mm"
    else:
        result["geometry_hash"] = "wrong"
    with pytest.raises(BridgeError):
        workspace._receive("result", {"job_id": workspace._job["job_id"], "result": result})
    assert workspace.status()["job_state"] == "FAILED"
    assert workspace.data["last_result"] == {"result_id": "old"}


def test_edit_during_job_rejects_late_result(workspace):
    job_id = workspace.create_job()
    result = result_for(workspace)
    workspace.invalidate("construction")
    with pytest.raises(BridgeError, match="失效"):
        workspace._receive("result", {"job_id": job_id, "result": result})
    assert workspace.data["last_result"] is None


def test_cancel_during_commit_requests_rollback(workspace):
    prepare(workspace)
    workspace.cancel_job(workspace._job["job_id"])
    kinds = [c["type"] for c in workspace.bridge.dispatch("GET", "/v1/commands", {})["commands"]]
    assert "rollback" in kinds and "cancel" in kinds and "commit" not in kinds
    with pytest.raises(BridgeError):
        commit(workspace)


def test_pending_commit_recovers_only_identical_inputs(workspace):
    prepare(workspace)
    saved = workspace.to_dict()
    workspace.restore(saved)
    assert workspace.status()["job_state"] == "COMMITTING"
    changed = deepcopy(saved)
    changed["settings"]["section_interval"] = 99
    workspace.restore(changed)
    assert workspace.status()["job_state"] == "IDLE"


def test_package_restores_resources_generation_and_never_secrets(workspace, tmp_path):
    prepare(workspace)
    commit(workspace)
    old_generation = workspace.data["project_generation"]
    package = workspace.export_package(tmp_path / "工程备份.qxearth")
    with zipfile.ZipFile(package) as archive:
        assert all("connection" not in item and "session" not in item for item in archive.namelist())
        assert workspace.bridge._token not in archive.read("manifest.json").decode("utf-8")
    restored = workspace.import_package(package)
    assert restored["project_generation"] == old_generation + 1
    assert restored["result_status"] == "DISCONNECTED"
    assert file_hash(restored["terrain"]["mesh_path"]) == restored["terrain"]["mesh_sha256"]


def test_corrupt_package_preserves_active_workspace(workspace, tmp_path):
    old = workspace.to_dict()
    manifest = deepcopy(old)
    manifest["terrain"].update(mesh_path="resources/bad.json", mesh_sha256="bad")
    package = tmp_path / "bad.qxearth"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("resources/bad.json", b"{}")
    with pytest.raises(ValueError, match="校验失败"):
        workspace.import_package(package)
    assert workspace.to_dict() == old


@pytest.mark.parametrize("route", ["package", "package_then_project", "existing_alias"])
def test_recalculate_after_resource_alias_restore_uses_canonical_session_paths(
    workspace, tmp_path, monkeypatch, route
):
    from app_渠系计算前端.earthwork.project_resources import (
        prepare_project_resources, restore_project_resources,
    )

    # 同时冻结地形和三种原生曲线引用，文件仅验证资源合同，不作为几何验收。
    axis = workspace.resource_root / "axis.3dm"
    axis.write_bytes(b"native-axis-resource-for-path-contract")
    alignment = workspace.data["assets"][0]["alignment"]
    alignment.update(native_curve_path=str(axis), native_curve_sha256=file_hash(axis),
                     native_axis_path=str(axis), native_axis_sha256=file_hash(axis),
                     native_pipe_curves=[{"path": str(axis), "sha256": file_hash(axis)}])
    package = workspace.export_package(tmp_path / "完整工程包.qxearth")
    with directory_alias(tmp_path / "缓存入口", tmp_path / "真实缓存") as alias:
        monkeypatch.setenv("LOCALAPPDATA", str(alias))
        restored = EarthworkWorkspace()
        try:
            restored.import_package(package)
            if route == "package_then_project":
                project = tmp_path / "保存再打开.qxproj"
                saved = prepare_project_resources({"earthwork_panel": restored.to_dict()}, project)
                project.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
                loaded = restore_project_resources(json.loads(project.read_text(encoding="utf-8")), project)
                restored.restore(loaded["earthwork_panel"])
            elif route == "existing_alias":
                # 旧版本在缓存中保留的是别名，提交前也必须规范化且保持设计不变。
                for owner, field, _ in restored._input_resource_references(restored.data):
                    owner[field] = str(alias / Path(owner[field]).relative_to(alias.resolve()))
            if route != "existing_alias":
                assert all(owner[field] == str(Path(owner[field]).resolve())
                           for owner, field, _ in restored._input_resource_references(restored.data))
            restored.start_bridge()
            restored.bridge.dispatch("POST", "/v1/hello", {
                "client_id": "restored-client", "document_id": "doc", "rhino_version": "8.1"})
            before = restored.to_dict()
            expected_input = restored._input_hash()
            restored.create_job(force_full=True)
            frozen = json.loads(Path(restored._job["snapshot_path"]).read_text(encoding="utf-8"))
            assert restored.to_dict() == before
            assert frozen["input_hash"] == expected_input
            refs = restored._input_resource_references(frozen)
            assert len(refs) == 4
            for owner, field, hash_field in refs:
                raw = owner[field]
                # C# 的 GetFullPath 不解析目录链接，必须连文本前缀也属于真实会话根。
                assert raw.lower().startswith(str(restored.resource_root).lower() + os.sep)
                assert raw == str(restored.bridge.resource_path(raw))
                assert file_hash(raw) == owner[hash_field]
            assert restored.status()["job_state"] == "QUEUED"
        finally:
            restored.close()


def test_calculation_rejects_alias_that_really_escapes_session(workspace, tmp_path):
    outside = tmp_path / "另一工程"
    outside.mkdir()
    mesh = outside / "terrain.json"
    mesh.write_bytes(Path(workspace.data["terrain"]["mesh_path"]).read_bytes())
    with directory_alias(workspace.resource_root / "越界别名", outside) as alias:
        workspace.data["terrain"]["mesh_path"] = str(alias / mesh.name)
        with pytest.raises(BridgeError, match="资源不属于当前工程"):
            workspace.create_job()
        assert workspace.status()["job_state"] == "FAILED"
        assert not list((workspace.resource_root / "jobs").glob("*/snapshot.json"))


def test_history_retains_original_test_parameters_and_resources(workspace, tmp_path):
    prepare(workspace)
    commit(workspace)
    old_mesh = workspace.data["terrain"]["mesh_sha256"]
    original = deepcopy(workspace.data["assets"])
    workspace.data["settings"]["test_only"] = False
    workspace.data["assets"][0]["test_only"] = False
    workspace.data["assets"][0]["section"]["inner_width"] = 123
    other_mesh = workspace.resource_root / "updated_terrain.json"
    atomic_json(other_mesh, {"vertices": [[-50,-50,101], [50,-50,101], [50,50,101], [-50,50,101]],
                            "faces": [[0,1,2], [0,2,3]]})
    workspace.set_terrain({"mesh_path": str(other_mesh), "document_id": "doc"})
    package = workspace.export_package(tmp_path / "历史成果.qxearth")
    workspace.import_package(package)
    result = workspace.data["last_result"]
    assert result["test_only"] is True
    assert result["calculation_input"]["assets"] == original
    terrain = result["calculation_input"]["terrain"]
    assert terrain["mesh_sha256"] == old_mesh == file_hash(terrain["mesh_path"])
    assert workspace.data["terrain"]["mesh_sha256"] != old_mesh


def test_switch_document_invalidates_binding(workspace):
    workspace.bridge.dispatch("POST", "/v1/hello", {"client_id": "new", "document_id": "other"})
    with pytest.raises(ValueError, match="文档已改变"):
        workspace.create_job()


def test_exclusive_client_cannot_be_stolen_and_disconnect_releases_it(workspace):
    authenticated_json(workspace, "/v1/hello", {"client_id": "client", "document_id": "doc", "exclusive_session": True})
    with pytest.raises(HTTPError) as error:
        authenticated_json(workspace, "/v1/hello", {"client_id": "second", "document_id": "second-doc", "exclusive_session": True})
    assert error.value.code == 409
    assert workspace.bridge.client["client_id"] == "client"
    workspace.create_job()
    authenticated_json(workspace, "/v1/disconnect", {"client_id": "client"})
    assert workspace.status()["connected"] is False
    assert workspace.status()["job_state"] == "CANCELLED"
    authenticated_json(workspace, "/v1/hello", {"client_id": "second", "document_id": "second-doc", "exclusive_session": True})
    assert workspace.bridge.client["client_id"] == "second"


@pytest.mark.parametrize("legacy_event", [False, True])
def test_document_close_reopen_preserves_input_fingerprint_and_restores_ready(workspace, legacy_event):
    prepare(workspace)
    commit(workspace)
    previous = deepcopy(workspace.data["last_result"])
    revisions = deepcopy(workspace.data["revisions"])
    input_hash = workspace._input_hash()
    confirmation = {key: previous[key] for key in
                    ("result_id", "input_hash", "geometry_hash", "document_id")}
    confirmation.update(geometry_verified=True, object_count=4)
    if legacy_event:
        authenticated_json(workspace, "/v1/event", {
            "client_id": "client", "event": "document_closed", "document_id": "doc"})
    authenticated_json(workspace, "/v1/disconnect", {
        "client_id": "client", "reason": "document_closed", "document_id": "doc"})
    assert workspace.status()["connected"] is False
    assert workspace.status()["result_status"] == "DISCONNECTED"
    assert workspace.data["revisions"] == revisions
    assert workspace._input_hash() == input_hash
    assert workspace.data["last_result"] == previous
    assert any(event["event"] == "document_closed" for event in workspace.status()["events"])
    authenticated_json(workspace, "/v1/hello", {
        "client_id": "reopened", "document_id": "doc", "exclusive_session": True,
        "published_result": confirmation})
    assert workspace.status()["result_status"] == "READY"
    assert workspace.data["revisions"] == revisions
    assert workspace._input_hash() == input_hash


@pytest.mark.parametrize("changed", ["geometry", "document", "input"])
def test_document_reopen_still_rejects_changed_model_or_input(workspace, changed):
    prepare(workspace)
    commit(workspace)
    previous = deepcopy(workspace.data["last_result"])
    confirmation = {key: previous[key] for key in
                    ("result_id", "input_hash", "geometry_hash", "document_id")}
    confirmation.update(geometry_verified=True, object_count=4)
    authenticated_json(workspace, "/v1/disconnect", {
        "client_id": "client", "reason": "document_closed", "document_id": "doc"})
    if changed == "geometry":
        confirmation["geometry_verified"] = False
    elif changed == "input":
        workspace.invalidate("construction")
    authenticated_json(workspace, "/v1/hello", {
        "client_id": "reopened", "document_id": "another" if changed == "document" else "doc",
        "published_result": confirmation})
    assert workspace.status()["result_status"] == "STALE"


def test_document_close_cancels_unfinished_job_without_design_revision(workspace):
    workspace.create_job()
    before = deepcopy(workspace.data["revisions"])
    authenticated_json(workspace, "/v1/disconnect", {
        "client_id": "client", "reason": "document_closed", "document_id": "doc"})
    assert workspace.status()["job_state"] == "CANCELLED"
    assert workspace.data["revisions"] == before


@pytest.mark.parametrize("event", ["model_modified", "model_undone"])
def test_actual_model_change_still_invalidates_design(workspace, event):
    prepare(workspace)
    commit(workspace)
    before = workspace.data["revisions"]["design"]
    authenticated_json(workspace, "/v1/event", {"client_id": "client", "event": event})
    assert workspace.data["revisions"]["design"] == before + 1
    assert workspace.status()["result_status"] == "STALE"


def test_document_close_does_not_hide_missing_resources(workspace):
    prepare(workspace)
    commit(workspace)
    workspace.data["result_status"] = "MISSING"
    authenticated_json(workspace, "/v1/event", {
        "client_id": "client", "event": "document_closed", "document_id": "doc"})
    authenticated_json(workspace, "/v1/disconnect", {
        "client_id": "client", "reason": "document_closed", "document_id": "doc"})
    assert workspace.status()["result_status"] == "MISSING"


def test_incompatible_protocol_cannot_replace_connected_document(workspace):
    previous = workspace.bridge.client
    with pytest.raises(BridgeError, match="版本不兼容"):
        workspace.bridge.dispatch("POST", "/v1/hello", {
            "client_id": "new", "document_id": "new", "protocol_version": "2.0"})
    assert workspace.bridge.client == previous


def test_computed_closure_planes_use_actual_elevations_without_filling_design(workspace):
    workspace.data["settings"].pop("base_z")
    workspace.data["settings"].pop("clip_top_z")
    original = deepcopy(workspace.data["assets"])
    workspace.create_job()
    snapshot = json.loads(__import__("pathlib").Path(workspace._job["snapshot_path"]).read_text(encoding="utf-8"))
    assert 80 < snapshot["settings"]["base_z"] < 98
    assert 101 < snapshot["settings"]["clip_top_z"] < 120
    assert workspace.data["assets"] == original
    assert snapshot["derived_calculation_domain"]["not_design_elevation"] is True


def test_missing_resource_status_survives_project_restore(workspace):
    saved = workspace.to_dict()
    saved["last_result"] = {"result_id": "old"}
    saved["result_status"] = "MISSING"
    workspace.restore(saved)
    assert workspace.status()["result_status"] == "MISSING"


def test_relocated_package_recovers_identical_published_model(workspace, tmp_path):
    prepare(workspace)
    commit(workspace)
    previous = deepcopy(workspace.data["last_result"])
    package = workspace.export_package(tmp_path / "搬迁.qxearth")
    before_hash = workspace._input_hash()
    workspace.import_package(package)
    assert workspace._input_hash() == before_hash
    confirmation = {key: previous[key] for key in
                    ("result_id", "input_hash", "geometry_hash", "document_id")}
    confirmation.update(geometry_verified=True, object_count=4)
    workspace.bridge.dispatch("POST", "/v1/hello", {
        "client_id": "reopened", "document_id": "doc", "published_result": confirmation})
    assert workspace.status()["result_status"] == "READY"
    confirmation["geometry_verified"] = False
    workspace.bridge.dispatch("POST", "/v1/hello", {
        "client_id": "reopened", "document_id": "doc", "published_result": confirmation})
    assert workspace.status()["result_status"] == "STALE"


def test_native_curve_relocation_keeps_hash_but_changed_content_does_not(workspace):
    alignment = workspace.data["assets"][0]["alignment"]
    alignment.update(native_curve_path="old/axis.3dm", native_curve_sha256="same-content")
    previous = workspace._input_hash()
    alignment["native_curve_path"] = "new/axis.3dm"
    assert workspace._input_hash() == previous
    alignment["native_curve_sha256"] = "changed-content"
    assert workspace._input_hash() != previous


def test_snapshot_preparation_does_not_hold_status_lock(workspace, monkeypatch):
    from 土石方计算.services import construction_templates
    original = construction_templates.prepare_assets
    entered, release = threading.Event(), threading.Event()
    failures = []
    def slow(*args):
        entered.set()
        assert release.wait(3)
        return original(*args)
    def run():
        try:
            workspace.create_job()
        except Exception as exc:
            failures.append(exc)
    monkeypatch.setattr(construction_templates, "prepare_assets", slow)
    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert entered.wait(3)
        assert workspace.status()["job_state"] == "VALIDATING"
        workspace.cancel_job(workspace._job["job_id"])
    finally:
        release.set()
        worker.join(3)
    assert not worker.is_alive()
    assert workspace.status()["job_state"] == "CANCELLED"
    assert failures
