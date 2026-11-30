"""新挖填工作区的持久化、失效隔离及工程任务合同。"""

import copy
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from app_渠系计算前端.earthwork.panel import EarthworkPanel, ParameterDialog, _source_hash, _station_label
from app_渠系计算前端.earthwork.exporters import export_quantity_table
from app_渠系计算前端.earthwork.project_resources import prepare_project_resources, restore_project_resources
from app_渠系计算前端.earthwork.project_state import normalize_earthwork_payload
from app_渠系计算前端.project_codec import ProjectCodec, ProjectFormatError


class FakeWorkspace:
    """只替代外部 Rhino 会话，不替代被测 UI 的状态处理。"""

    def __init__(self, data=None):
        self.data = {"schema_version": "1.0", "project_id": "ui-test", "assets": [],
                     "terrain": None, "last_result": None, **copy.deepcopy(data or {})}
        self.state = {"connected": False, "job_state": "DRAFT", "events": []}
        self.closed = False
        self.selected = []
        self.invalidated = []

    def status(self):
        return copy.deepcopy(self.state)

    def set_assets(self, assets):
        self.data["assets"] = copy.deepcopy(assets)
        self.invalidate("design")

    def invalidate(self, kind="construction"):
        self.invalidated.append(kind)
        self.state["job_state"] = "STALE"

    def create_job(self):
        self.state["job_state"] = "RUNNING"
        return "job-test"

    def cancel_job(self, identity):
        self.state["job_state"] = "CANCELLED"

    def select(self, asset_id):
        self.selected.append(asset_id)

    def complete_ui_action(self, action, error=None):
        self.last_action_result = (action, error)

    def sample_terrain(self, points, request_id=None):
        self.sample_request = {"points": copy.deepcopy(points), "request_id": request_id}
        return request_id

    def to_dict(self):
        return copy.deepcopy(self.data)

    def close(self):
        self.closed = True


@pytest.fixture
def ui():
    app = QApplication.instance() or QApplication([])
    panels = []

    def create(**kwargs):
        panel = EarthworkPanel(workspace_factory=FakeWorkspace, **kwargs)
        panels.append(panel)
        return panel

    yield app, create
    for panel in panels:
        panel.shutdown()
        assert panel.calculation_runner.wait(3000)
        panel.deleteLater()
    app.processEvents()


def asset(**extra):
    return {"asset_id": "channel-1", "name": "测试明渠", "kind": "open_channel",
            "section_type": "trapezoidal_channel", "station_start": 0, "station_end": 10,
            "section": {"inner_width": 2, "inner_height": 2}, "construction": {}, **extra}


def test_legacy_payload_is_retained_without_certifying_results():
    old = {"results": [123], "fixed_thickness": 0.5}
    migrated = normalize_earthwork_payload(old)
    assert migrated["legacy_payload"] == old
    assert migrated["migration_status"] == "legacy_unverified"
    assert migrated["last_result"] is None
    assert old == {"results": [123], "fixed_thickness": 0.5}


@pytest.mark.parametrize("patch", [
    {"schema_version": "9.0"}, {"assets": [None]}, {"terrain": []},
    {"assets": [asset(), asset()]}, {"settings": {"bad": float("nan")}},
])
def test_bad_workspace_rejected_by_project_codec_before_restore(patch):
    with pytest.raises(ProjectFormatError, match="挖填"):
        ProjectCodec.normalize({"earthwork_panel": {"schema_version": "1.0", **patch}})


def test_roundtrip_preserves_unknown_fields_and_reset_clears_previous_project(ui):
    _app, create = ui
    panel = create()
    payload = {"schema_version": "1.0", "assets": [asset()], "custom": {"future_note": "保留"},
               "ui_state": {"station": 1.234, "stage": "cut", "selected_asset_id": "channel-1"}}
    notifications = []
    panel.data_changed.connect(lambda: notifications.append(True))
    original = panel.workspace
    panel.from_project_dict(payload)
    assert original.closed
    assert panel.to_project_dict()["custom"] == payload["custom"]
    assert panel.to_project_dict()["ui_state"] == payload["ui_state"]
    assert notifications == []
    panel.reset_to_default()
    assert panel.asset_table.rowCount() == 0
    assert panel.workspace.data["last_result"] is None


def test_result_table_keeps_cut_and_fill_separate_and_missing_not_zero(ui):
    _app, create = ui
    panel = create()
    panel._display_result({"rows": [{"asset_id": "channel-1", "name": "第一区段", "cut_volume": 120,
                                    "backfill_volume": 60, "fill_volume": 60}],
                           "totals": {"cut_volume": 120, "fill_volume": 60}})
    assert panel.result_table.item(0, 1).text() == "120.000"
    assert panel.result_table.item(0, 3).text() == "—"
    assert "未完成" in panel.totals_label.text()
    panel.result_table.selectRow(0)
    assert panel.workspace.selected == ["channel-1"]


def test_asset_status_follows_published_result_and_parameter_invalidation(ui):
    _app, create = ui
    panel = create()
    panel.set_assets([asset()])
    panel.asset_table.selectRow(0)
    assert panel.asset_table.item(0, 5).text() == "待计算"
    result = {"result_id": "published-1", "rows": [
        {"asset_id": "channel-1", "segment_id": f"channel-1:{index}", "validation_status": "PASS"}
        for index in range(4)
    ]}
    panel.workspace.data["last_result"] = result
    panel.workspace.state.update(job_state="READY", result_status="READY", result=result)
    panel._poll_status()
    assert panel.asset_table.item(0, 5).text() == "有效"
    assert panel.selected_asset_id() == "channel-1"
    assert panel.result_table.rowCount() == 4

    # 真实工作区的已完成任务仍可为 READY，参数修改只把正式成果置为 STALE。
    panel.workspace.state["result_status"] = "STALE"
    panel._poll_status()
    assert panel.asset_table.item(0, 5).text() == "待重算"
    assert panel.state_label.text() == "原成果已过期，请重新计算"
    assert panel.selected_asset_id() == "channel-1"
    panel.set_assets([asset(construction={"working_space": 0.8})])
    assert panel.asset_table.item(0, 5).text() == "待重算"


def test_latest_asset_failure_is_not_hidden_by_previous_valid_result(ui):
    _app, create = ui
    panel = create()
    panel.set_assets([asset(), asset(asset_id="disabled", enabled=False)])
    result = {"result_id": "previous-success", "rows": [
        {"asset_id": "channel-1", "validation_status": "PASS"}
    ]}
    panel.workspace.state.update(job_state="FAILED", result_status="READY", result=result)
    for _ in range(2):
        panel._poll_status()
        assert panel.asset_table.item(0, 5).text() == "计算失败"
        assert panel.asset_table.item(1, 5).text() == "未纳入计算"
    panel.workspace.state["result_status"] = "STALE"
    panel._poll_status()
    assert panel.state_label.text() == "计算失败 · 原成果已过期，请重新计算"
    assert panel.asset_table.item(0, 5).text() == "计算失败"


@pytest.mark.parametrize("result_state,validation,label", [
    ("READY", "PASS", "有效"),
    ("READY", "FAIL", "核验失败"),
    ("READY", "UNKNOWN", "待核验"),
    ("STALE", "PASS", "待重算"),
    ("MISSING", "PASS", "结果失效"),
    ("DISCONNECTED", "PASS", "待核对（未连接）"),
])
def test_asset_status_matches_shared_rows_and_requires_each_row_valid(ui, result_state, validation, label):
    _app, create = ui
    panel = create()
    panel.set_assets([asset(), asset(asset_id="uncomputed")])
    panel.workspace.state.update(job_state="READY", result_status=result_state, result={
        "result_id": "shared-result", "rows": [
            {"asset_id": "channel-1", "validation_status": "PASS"},
            {"asset_id": "__common__", "participants": ["channel-1", "another-channel"],
             "validation_status": validation},
        ],
    })
    panel._poll_status()
    assert panel.asset_table.item(0, 5).text() == label
    assert panel.asset_table.item(1, 5).text() == "待计算"
    if result_state != "READY":
        assert "已完成" not in panel.state_label.text()
        assert "结果结果" not in panel.state_label.text()


def test_design_edit_invalidates_imported_source_but_report_edit_does_not(ui):
    _app, create = ui
    project = {"water_profile_panel": {"nodes": [{"x": 0, "y": 0}]}, "report_meta": {"name": "甲"}}
    panel = create(project_provider=lambda: copy.deepcopy(project))
    panel.workspace.data["source_project_hash"] = _source_hash(project)
    project["report_meta"]["name"] = "乙"
    assert panel._check_source()
    assert not panel.workspace.invalidated
    project["water_profile_panel"]["nodes"][0]["x"] = 12
    assert not panel._check_source()
    assert panel.workspace.invalidated == ["design"]
    assert panel.workspace.data["source_requires_refresh"]


def test_background_job_visible_to_project_manager_and_cancellation_finishes(ui):
    app, create = ui
    session = SimpleNamespace(generation=3, revision=0)
    panel = create(session_provider=lambda: session)
    panel.start_calculation()
    assert panel.calculation_runner.isRunning()
    assert not panel.calculate_button.isEnabled()
    end = time.monotonic() + 3
    while panel.workspace.state["job_state"] != "RUNNING" and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    panel.cancel_calculation()
    end = time.monotonic() + 3
    while panel.calculation_runner.isRunning() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert not panel.calculation_runner.isRunning()
    assert panel.workspace.state["job_state"] == "CANCELLED"
    assert panel.calculate_button.isEnabled()


def test_parameter_edit_uses_template_fields_and_drops_cached_geometry(ui):
    _app, _create = ui
    original = asset(geometry_sections=[{"stale": True}])
    dialog = ParameterDialog(original)
    row = next(i for i, field in enumerate(dialog.FIELDS) if field[0] == "section.inner_width")
    dialog.table.item(row, 1).setText("3.25")
    dialog.accept()
    assert dialog.asset["section"]["inner_width"] == 3.25
    assert "geometry_sections" not in dialog.asset
    assert original["section"]["inner_width"] == 2
    dialog.deleteLater()


def test_rhino_selection_event_does_not_echo_selection_command(ui):
    _app, create = ui
    panel = create()
    panel.set_assets([asset()])
    panel.workspace.state["events"] = [{"id": 1, "event": "selection", "asset_id": "channel-1"}]
    panel._poll_status()
    assert panel.selected_asset_id() == "channel-1"
    assert not panel.workspace.selected


def test_real_terrain_samples_create_explicit_test_profile_preserving_original(ui):
    _app, create = ui
    panel = create()
    item = asset(alignment={"plan_points": [{"x": 0, "y": 0, "station": 0},
                                            {"x": 10, "y": 0, "station": 10}]},
                 original_fields={"source": "原始资料不可改"})
    panel.set_assets([item])
    panel.workspace.data["terrain"] = {"geometry_hash": "terrain-original"}
    panel.request_test_profile([item], {"open_invert_depth": 0.8})
    request = panel.workspace.sample_request
    assert request["points"] == [[0, 0], [10, 0]]
    assert not panel.workspace.data["assets"][0].get("is_test")
    panel._apply_terrain_samples({"request_id": request["request_id"],
                                  "points_xyz": [[0, 0, 100], [10, 0, 102]]})
    actual = panel.workspace.data["assets"][0]
    assert actual["is_test"]
    assert actual["alignment"]["profile_points"][0]["elevation"] == pytest.approx(99.2)
    assert actual["original_fields"] == item["original_fields"]
    assert actual["test_overrides"]["ground_source"] == "sampled_terrain"


def test_missing_or_stale_terrain_samples_do_not_modify_assets(ui):
    _app, create = ui
    panel = create()
    item = asset(alignment={"plan_points": [{"x": 0, "y": 0, "station": 0},
                                            {"x": 10, "y": 0, "station": 10}]})
    panel.set_assets([item])
    panel.request_test_profile([item], {})
    request_id = panel.workspace.sample_request["request_id"]
    with pytest.raises(ValueError, match="缺少真实地形"):
        panel._apply_terrain_samples({"request_id": request_id, "points_xyz": [], "missing_indices": [1]})
    assert panel.workspace.data["assets"] == [item]
    panel.request_test_profile([item], {})
    request_id = panel.workspace.sample_request["request_id"]
    panel.workspace.data["assets"][0]["name"] = "后来的编辑"
    with pytest.raises(ValueError, match="资料已改变"):
        panel._apply_terrain_samples({"request_id": request_id, "points_xyz": [[0, 0, 100], [10, 0, 102]]})
    assert not panel.workspace.data["assets"][0].get("is_test")


def test_station_display_rounding_and_columns_keep_readable_widths(ui):
    _app, create = ui
    panel = create()
    panel.resize(1200, 800)
    panel.set_assets([asset(station_start=15.188853672049206, station_end=999.9999)])
    assert _station_label(999.9999) == "1+000.000"
    assert panel.asset_table.item(0, 2).text() == "0+015.189 ～ 1+000.000"
    assert "15.188853672049206" in panel.asset_table.item(0, 2).toolTip()
    assert panel.asset_table.columnWidth(2) >= 200
    assert panel.result_table.columnWidth(2) >= 150


def test_native_axis_binding_preserves_source_and_uses_exact_curve_resource(ui):
    _app, create = ui
    panel = create()
    original = asset(alignment={"profile_points": [{"station": 0, "elevation": 100}]})
    panel.set_assets([original])
    panel._pending_axis = {"asset_id": "channel-1", "asset": copy.deepcopy(original)}
    bound = {"source": "rhino_curve", "native_curve_path": "curve.3dm", "native_curve_sha256": "a" * 64,
             "elevation_reference": "inner_invert", "native_samples": [
                 {"station": 20, "origin": [0, 0, 101], "tangent": [1, 0, 0]},
                 {"station": 30, "origin": [10, 0, 100], "tangent": [1, 0, 0]}]}
    panel._apply_native_axis({"asset_id": "channel-1", "alignment": bound})
    actual = panel.workspace.data["assets"][0]
    assert actual["alignment"]["native_curve_sha256"] == "a" * 64
    assert actual["station_start"] == 20
    assert actual["original_fields"]["alignment_before_rhino"] == original["alignment"]


def test_segment_selection_from_rhino_is_exact_and_no_echo(ui):
    _app, create = ui
    panel = create()
    result = {"rows": [{"asset_id": "channel-1", "segment_id": "s1", "name": "第一段"},
                       {"asset_id": "channel-1", "segment_id": "s2", "name": "第二段"}]}
    panel._display_result(result)
    panel.workspace.state["events"] = [{"id": 1, "event": "selection_changed", "asset_id": "channel-1", "segment_id": "s2"}]
    panel.workspace.state["progress"] = 0.55
    panel._poll_status()
    assert panel.result_table.currentRow() == 1
    assert not panel.workspace.selected
    assert panel.progress.value() == 55


def test_workbench_events_use_current_asset_and_do_not_repeat(ui):
    _app, create = ui
    panel = create()
    panel.set_assets([asset()])
    panel.workspace.state["events"] = [{"id": 1, "event": "ui_action", "action": "select",
                                        "data": {"asset_id": "channel-1"}}]
    panel._poll_status()
    panel._poll_status()
    assert panel.selected_asset_id() == "channel-1"
    assert panel.workspace.selected == ["channel-1"]
    assert panel.workspace.last_action_result == ("select", None)


def test_workbench_rejection_is_returned_without_changing_selection(ui):
    _app, create = ui
    panel = create()
    panel.set_assets([asset()])
    panel.workspace.state["events"] = [{"id": 1, "event": "ui_action", "action": "axis",
                                        "data": {"asset_id": "removed"}}]
    panel._poll_status()
    assert panel.workspace.last_action_result[0] == "axis"
    assert "建筑物已改变" in panel.workspace.last_action_result[1]
    assert panel._pending_axis is None


def test_workbench_repeated_open_while_rhino_starts_does_not_spawn_again(ui, monkeypatch):
    _app, create = ui
    panel = create()
    panel._rhino_process = SimpleNamespace(poll=lambda: None)
    started = []
    monkeypatch.setattr(panel, "start_bridge", lambda: started.append(True))
    monkeypatch.setattr("app_渠系计算前端.earthwork.panel.subprocess.Popen", lambda *_: pytest.fail("重复启动 Rhino"))
    panel.open_rhino_workbench()
    panel.open_rhino_workbench()
    assert len(started) == 2


@pytest.mark.parametrize("installed_change", [None, "rhp", "gha", "missing_rhp"])
def test_launcher_uses_one_verified_standard_plugin_source(tmp_path, monkeypatch, installed_change):
    from app_渠系计算前端.earthwork.panel import _installed_workbench_plugin
    source = tmp_path / "开发构建" / "QxEarthwork.Rhino8.rhp"
    source.parent.mkdir()
    source.write_bytes(b"current-plugin")
    appdata = tmp_path / "AppData"
    monkeypatch.setenv("APPDATA", str(appdata))
    installed = appdata / "Grasshopper/Libraries/QxEarthwork/QxEarthwork.Rhino8.rhp"
    installed.parent.mkdir(parents=True)
    installed.write_bytes(source.read_bytes())
    engine = installed.with_name("QxEarthwork.Grasshopper.gha")
    engine.write_bytes(b"current-engine")
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {"plugin_sha256": digest(source), "gha_sha256": digest(engine)}
    source.with_name("grasshopper-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    if installed_change == "rhp":
        installed.write_bytes(b"previous-plugin")
        manifest["plugin_sha256"] = digest(installed)
    elif installed_change == "gha":
        engine.write_bytes(b"previous-engine")
        manifest["gha_sha256"] = digest(engine)
    elif installed_change == "missing_rhp":
        installed.unlink()
    installed.with_name("grasshopper-manifest.json").write_text(json.dumps(manifest), encoding="utf-8-sig")
    if installed_change:
        with pytest.raises(ValueError, match="重新安装当前完整工具包"):
            _installed_workbench_plugin(source)
    else:
        assert _installed_workbench_plugin(source) == installed


@pytest.mark.parametrize("load_result, command_success", [
    ("success", True), ("already_loaded", True), ("failed", True), ("success", False),
])
def test_workbench_launcher_preserves_rhino_raw_argument_and_bootstrap_paths(
    ui, tmp_path, monkeypatch, load_result, command_success
):
    _app, create = ui
    panel = create()
    root = tmp_path / "中文 & 有空格 '工程'"
    executable = root / "Rhino 8" / "System" / "Rhino.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"test-only-not-launched")
    plugin = root / "插件包" / "QxEarthwork.Rhino8.rhp"
    discovery = root / "计算缓存" / "session" / "connection.json"
    panel.workspace.resource_root = root / "计算缓存"
    monkeypatch.setenv("ProgramFiles", str(root))
    monkeypatch.setenv("APPDATA", str(root / "AppData"))

    def no_registry(*_args):
        raise OSError("测试使用独立安装目录")

    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(HKEY_LOCAL_MACHINE=0, OpenKey=no_registry))
    monkeypatch.setattr("app_渠系计算前端.earthwork.panel.plugin_locations", lambda: (plugin, None))
    monkeypatch.setattr(panel, "start_bridge", lambda: discovery)
    invocations = []

    def spawn(command_line, **kwargs):
        invocations.append((command_line, kwargs))
        return SimpleNamespace(poll=lambda: None)

    monkeypatch.setattr("app_渠系计算前端.earthwork.panel.subprocess.Popen", spawn)
    panel.open_rhino_workbench()
    assert len(invocations) == 1
    command_line, options = invocations[0]
    bootstrap = panel.workspace.resource_root / "session" / "open-workbench.py"
    assert isinstance(command_line, str)
    assert options == {"executable": str(executable), "shell": False}
    prefix = subprocess.list2cmdline([str(executable), "/nosplash", "/notemplate", "/netfx"])
    assert command_line == prefix + f' /runscript="-_RunPythonScript ({bootstrap})"'
    assert '"/runscript=' not in command_line

    # 执行生成脚本的控制分支，核对中文、空格、单引号和 & 均作为路径原文传递。
    # CLR 引用参数由替身提供；此处不冒充 IronPython 或 Rhino 桌面验收。
    class References:
        def __getitem__(self, value_type):
            assert value_type is object
            return SimpleNamespace

    calls = []

    def load_plugin(path, reference):
        assert path == str(plugin)
        assert isinstance(reference, SimpleNamespace)
        calls.append(("load", path))
        return load_result

    def run_macro(macro, echo):
        calls.append(("run", macro, echo))
        return command_success

    rhino = SimpleNamespace(
        PlugIns=SimpleNamespace(PlugIn=SimpleNamespace(LoadPlugIn=load_plugin),
                                LoadPlugInResult=SimpleNamespace(Success="success", SuccessAlreadyLoaded="already_loaded")),
        RhinoApp=SimpleNamespace(RunScript=run_macro),
    )
    monkeypatch.setitem(sys.modules, "Rhino", rhino)
    monkeypatch.setitem(sys.modules, "System", SimpleNamespace(Guid=object))
    monkeypatch.setitem(sys.modules, "clr", SimpleNamespace(Reference=References()))
    source = compile(bootstrap.read_text(encoding="utf-8"), str(bootstrap), "exec")
    if load_result == "failed":
        with pytest.raises(RuntimeError, match="plugin could not load"):
            exec(source, {})
        assert calls == [("load", str(plugin))]
    elif command_success:
        exec(source, {})
        assert calls == [("load", str(plugin)), ("run", f'_QxEarthworkConnect "{discovery}"', False)]
    else:
        with pytest.raises(RuntimeError, match="command could not start"):
            exec(source, {})
        assert calls == [("load", str(plugin)), ("run", f'_QxEarthworkConnect "{discovery}"', False)]
    log = bootstrap.with_suffix(".log").read_text(encoding="utf-8")
    assert log.startswith("bootstrap_started\n")
    assert f"plugin_loaded={load_result}" in log
    assert str(discovery) not in log and str(plugin) not in log
    if load_result == "failed" or not command_success:
        assert "bootstrap_error=RuntimeError" in log
    else:
        assert "workbench_opened=True" in log
        assert "bootstrap_error" not in log


@pytest.mark.parametrize("rhino_running", [False, True])
def test_workbench_polling_keeps_connection_status_encapsulated(ui, rhino_running):
    _app, create = ui
    panel = create()
    panel._discovery_path = r"C:\Users\测试\缓存\session\connection.json"
    if rhino_running:
        panel._rhino_process = SimpleNamespace(poll=lambda: None)
    panel._poll_status()
    panel._poll_status()
    label = panel.connection_label.text()
    assert "工作台连接" in label
    assert ("已启动" in label) is rhino_running
    assert all(text not in label for text in ("Grasshopper", "发现文件", "connection.json", panel._discovery_path))


@pytest.mark.parametrize("stale_field", [None, "expected_design_revision", "expected_project_generation"])
def test_grasshopper_axis_binding_rejects_changed_design_or_project(ui, stale_field):
    _app, create = ui
    panel = create()
    original = asset(alignment={"profile_points": [{"station": 0, "elevation": 100}]})
    panel.set_assets([original])
    panel.workspace.data.update(revisions={"design": 3}, project_generation=4)
    event = {"source": "grasshopper", "asset_id": "channel-1",
             "expected_design_revision": 3, "expected_project_generation": 4,
             "alignment": {"source": "rhino_curve", "native_curve_path": "curve.3dm",
                           "native_curve_sha256": "a" * 64, "elevation_reference": "inner_invert",
                           "native_samples": [{"station": 0, "origin": [0, 0, 101]},
                                              {"station": 10, "origin": [10, 0, 100]}]}}
    if stale_field:
        event[stale_field] -= 1
        with pytest.raises(ValueError, match="工程或建筑物已修改"):
            panel._apply_native_axis(event)
        assert panel.workspace.data["assets"] == [original]
    else:
        # GH按钮可独立发起绑定，无需先进入 Rhino 弹窗选择流程。
        assert panel._pending_axis is None
        panel._apply_native_axis(event)
        assert panel.workspace.data["assets"][0]["alignment"]["source"] == "rhino_curve"


def result_snapshot():
    volumes = {"cut_volume": 120.123456789, "backfill_volume": 40.25, "embankment_volume": 19.75, "fill_volume": 60.0}
    return {"result_id": "result-export", "input_hash": "source-fingerprint", "totals": volumes,
            "rows": [{"asset_id": "asset", "segment_id": "s1", "name": "=危险公式不是公式",
                      "station_start": 0.0, "station_end": 10.0, **volumes}]}


def test_excel_and_csv_export_actual_snapshot_values_with_history_and_test_mark(tmp_path):
    from openpyxl import load_workbook
    result = result_snapshot()
    path = tmp_path / "工程量.xlsx"
    export_quantity_table(result, path, result_status="STALE", test_only=True)
    book = load_workbook(path, read_only=True, data_only=False)
    values = list(book["挖填工程量"].values)
    assert values[1][0] == "历史结果 / STALE"
    assert "测试参数" in values[1][1]
    assert values[1][2].startswith("'=")
    assert values[1][6] == result["rows"][0]["cut_volume"]
    assert values[1][9] == 60.0
    book.close()
    csv_path = tmp_path / "工程量.csv"
    export_quantity_table(result, csv_path, result_status="READY")
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert "天然体积" in rows[0][7]
    assert float(rows[1][7]) == result["rows"][0]["cut_volume"]


def test_export_rejects_invalid_sum_without_overwriting_old_file(tmp_path):
    path = tmp_path / "旧结果.csv"
    path.write_text("旧文件", encoding="utf-8")
    result = result_snapshot()
    result["rows"][0]["fill_volume"] = 99
    with pytest.raises(ValueError, match="分项不一致"):
        export_quantity_table(result, path, result_status="READY")
    assert path.read_text(encoding="utf-8") == "旧文件"


def portable_project(tmp_path):
    source = tmp_path / "原缓存"
    source.mkdir()
    mesh = source / "terrain.json"
    model = source / "model.3dm"
    curve = source / "curve.3dm"
    mesh.write_text('{"vertices": [[0, 0, 1]], "faces": []}', encoding="utf-8")
    model.write_bytes(b"unit-test-model")
    curve.write_bytes(b"unit-test-curve")
    (source / "session-secret.json").write_text("不会复制", encoding="utf-8")
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    return {"version": "2.0", "earthwork_panel": {"schema_version": "1.0", "project_id": "portable-test",
            "terrain": {"mesh_path": str(mesh), "mesh_sha256": digest(mesh)},
            "last_result": {"model_path": str(model), "model_sha256": digest(model)},
            "assets": [asset(alignment={"native_curve_path": str(curve), "native_curve_sha256": digest(curve)})]}}


@pytest.mark.parametrize("import_suffix", [".zip", ".qxearth"])
def test_panel_package_export_roundtrip_uses_real_workspace(ui, tmp_path, monkeypatch, import_suffix):
    from app_渠系计算前端.earthwork import panel as panel_module
    from 土石方计算.services.workspace import EarthworkWorkspace
    app, _create = ui
    payload = portable_project(tmp_path)["earthwork_panel"]
    payload["last_result"].update(result_snapshot())
    source = EarthworkPanel(workspace_factory=lambda data=None: EarthworkWorkspace(
        data=data or payload, resource_root=tmp_path / "导出服务资源"))
    restored = EarthworkPanel(workspace_factory=lambda data=None: EarthworkWorkspace(
        data=data, resource_root=tmp_path / "导入服务资源"))
    target = tmp_path / "用户选择的完整工程包.zip"
    target.write_bytes(b"previous-package")
    monkeypatch.setattr(panel_module.QFileDialog, "getSaveFileName", lambda *args: (str(target), "工程包 (*.zip)"))
    try:
        source.export_package()
        assert source.calculation_runner.wait(3000)
        assert "已导出工程快照、资源和现有成果" in source.message_box.toPlainText()
        assert "导出失败" not in source.message_box.toPlainText()
        assert zipfile.is_zipfile(target)
        with zipfile.ZipFile(target) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["last_result"]["totals"] == payload["last_result"]["totals"]
            assert len([name for name in archive.namelist() if name.startswith("resources/")]) == 3
        assert not list(tmp_path.glob(".qx-*"))
        assert not list(tmp_path.glob("*.tmp*"))

        imported_path = target
        if import_suffix == ".qxearth":
            imported_path = target.with_suffix(import_suffix)
            shutil.copyfile(target, imported_path)
        monkeypatch.setattr(panel_module.QFileDialog, "getOpenFileName", lambda *args: (str(imported_path), ""))
        restored.import_workspace()
        actual = restored.workspace.data
        assert actual["project_id"] == payload["project_id"]
        assert actual["last_result"]["rows"] == payload["last_result"]["rows"]
        for restored_path, original_path in (
            (actual["terrain"]["mesh_path"], payload["terrain"]["mesh_path"]),
            (actual["assets"][0]["alignment"]["native_curve_path"], payload["assets"][0]["alignment"]["native_curve_path"]),
            (actual["last_result"]["model_path"], payload["last_result"]["model_path"]),
        ):
            assert Path(restored_path).is_relative_to(tmp_path / "导入服务资源")
            assert Path(restored_path).read_bytes() == Path(original_path).read_bytes()
        assert restored.asset_table.rowCount() == 1
        assert restored.result_table.rowCount() == 1
    finally:
        for panel in (source, restored):
            panel.shutdown()
            assert panel.calculation_runner.wait(3000)
            panel.deleteLater()
        app.processEvents()


def test_portable_resources_survive_project_directory_move(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "应用缓存"))
    data = portable_project(tmp_path)
    old = tmp_path / "工程原目录"
    old.mkdir()
    project = old / "设计.qxproj"
    saved = prepare_project_resources(data, project)
    project.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    resources = project.with_name(project.name + ".resources")
    assert len(list(resources.iterdir())) == 3
    assert all(not Path(entry["path"]).is_absolute() for entry in saved["earthwork_panel"]["relative_resource_paths"].values())
    moved = tmp_path / "搬迁后目录"
    shutil.copytree(old, moved)
    restored = ProjectCodec.read(moved / project.name)
    earthwork = restored["earthwork_panel"]
    assert not earthwork.get("resource_issues")
    assert Path(earthwork["terrain"]["mesh_path"]).is_file()
    model_path = Path(earthwork["last_result"]["model_path"])
    cache_path = tmp_path / "应用缓存"
    # Windows 扩展路径与普通路径属于同一目录，先统一命名空间再检查缓存归属。
    if str(model_path).startswith("\\\\?\\"):
        cache_path = Path("\\\\?\\" + str(cache_path.resolve()))
    assert model_path.is_relative_to(cache_path)
    assert Path(earthwork["assets"][0]["alignment"]["native_curve_path"]).is_file()
    assert data["earthwork_panel"]["terrain"]["mesh_path"].endswith("terrain.json")


def test_corrupt_portable_resource_does_not_use_old_matching_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "缓存"))
    data = portable_project(tmp_path)
    project = tmp_path / "设计.qxproj"
    saved = prepare_project_resources(data, project)
    valid = restore_project_resources(saved, project)
    assert Path(valid["earthwork_panel"]["last_result"]["model_path"]).is_file()
    entry = saved["earthwork_panel"]["relative_resource_paths"]["last_result.model_path"]
    (project.parent / entry["path"]).write_bytes(b"corrupt")
    invalid = restore_project_resources(saved, project)["earthwork_panel"]
    assert invalid["result_status"] == "MISSING"
    assert "哈希不符" in invalid["resource_issues"][0]["message"]
    assert not Path(invalid["last_result"]["model_path"]).is_relative_to(tmp_path / "缓存")


def test_failed_resource_copy_prevents_project_json_overwrite(tmp_path, monkeypatch):
    from app_渠系计算前端.project_manager import ProjectManager
    data = portable_project(tmp_path)
    path = tmp_path / "原工程.qxproj"
    path.write_text("旧工程正文", encoding="utf-8")
    data["earthwork_panel"]["terrain"]["mesh_sha256"] = "0" * 64
    manager = ProjectManager()
    monkeypatch.setattr(manager, "_collect_project_data", lambda: data)
    with pytest.raises(ValueError, match="哈希不符"):
        manager._save_to_file(str(path))
    assert path.read_text(encoding="utf-8") == "旧工程正文"
    manager.deleteLater()


def test_history_resources_are_portable_and_missing_model_allows_parameter_save(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "缓存"))
    data = portable_project(tmp_path)
    earth = data["earthwork_panel"]
    earth["last_result"]["calculation_input"] = {"terrain": copy.deepcopy(earth["terrain"]),
                                                  "assets": copy.deepcopy(earth["assets"])}
    path = tmp_path / "设计.qxproj"
    saved = prepare_project_resources(data, path)
    index = saved["earthwork_panel"]["relative_resource_paths"]
    assert "last_result.calculation_input/terrain.mesh_path" in index
    model_entry = index["last_result.model_path"]
    (path.parent / model_entry["path"]).unlink()
    restored = restore_project_resources(saved, path)
    assert restored["earthwork_panel"]["result_status"] == "MISSING"
    resaved = prepare_project_resources(restored, tmp_path / "新参数.qxproj")
    assert resaved["earthwork_panel"]["result_status"] == "MISSING"
    assert resaved["earthwork_panel"]["resource_issues"]


def test_export_uses_frozen_result_test_flag(tmp_path):
    result = result_snapshot()
    result["test_only"] = True
    path = tmp_path / "历史测试结果.csv"
    export_quantity_table(result, path, result_status="STALE", test_only=False)
    assert "测试参数验收" in path.read_text(encoding="utf-8-sig")


def test_real_workspace_derives_auxiliary_domain_after_terrain_and_design(ui, tmp_path):
    from 土石方计算.services.workspace import EarthworkWorkspace
    app, _create = ui
    panel = EarthworkPanel(workspace_factory=lambda data=None: EarthworkWorkspace(data=data, resource_root=tmp_path / "服务资源"))
    try:
        panel.workspace.data["terrain"] = {"geometry_hash": "test", "bounds": [[0, 0, 95], [10, 10, 105]],
                                           "vertex_count": 4, "face_count": 2}
        item = asset(alignment={"profile_points": [{"station": 0, "elevation": 90}, {"station": 10, "elevation": 100}]})
        panel.set_assets([item])
        settings = panel.workspace.data["settings"]
        assert settings["base_z"] < 90
        assert settings["clip_top_z"] > 105
        assert settings["domain_auto"]
        assert "不是设计高程" in panel.domain_label.text()
        old_base = settings["base_z"]
        item["alignment"]["profile_points"][0]["elevation"] = 80
        panel.set_assets([item])
        assert panel.workspace.data["settings"]["base_z"] < old_base
        saved = panel.to_project_dict()
        panel.from_project_dict(saved)
        assert panel.workspace.data["assets"] == [item]
    finally:
        panel.shutdown()
        panel.deleteLater()
        app.processEvents()


def test_terrain_import_filters_in_background_before_rhino(ui, tmp_path, monkeypatch):
    import ezdxf
    from app_渠系计算前端.earthwork import panel as panel_module
    from 土石方计算.io import terrain_preprocessor
    app, create = ui
    panel = create()
    panel.workspace.resource_root = tmp_path / "资源"
    requests = []
    panel.workspace.request_terrain = lambda **options: requests.append(options)
    panel.workspace.data["terrain"] = {"geometry_hash": "previous"}
    doc = ezdxf.new()
    doc.blocks.new("GC200")
    for z in (451.306, 0, -2):
        doc.modelspace().add_blockref("GC200", (1, 2, z), dxfattribs={"layer": "GCD"})
    doc.modelspace().add_text("999", dxfattribs={"layer": "GCD"})
    path = tmp_path / "原图.dxf"
    doc.saveas(path)
    monkeypatch.setattr(panel_module.QFileDialog, "getOpenFileName", lambda *args: (str(path), ""))
    panel.import_terrain()
    assert panel.calculation_runner.isRunning()
    assert not panel.import_terrain_button.isEnabled()
    end = time.monotonic() + 5
    while panel.calculation_runner.isRunning() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert not panel.calculation_runner.isRunning()
    assert panel.import_terrain_button.isEnabled()
    assert not panel._local_task_label
    report = panel.workspace.data["terrain_preprocessing"]["report"]
    assert report["gcd_insert_count"] == 3 and report["ignored_entities"] == 1
    assert panel.workspace.data["terrain"] == {"geometry_hash": "previous"}
    assert len(requests) == 1 and requests[0]["source_path"] != str(path)
    assert requests[0]["layer_names"] == ["GCD"]
    assert requests[0]["meshing_method"] == "meshpatch_points"
    assert requests[0]["conflict_policy"] == "gcd_max"
    assert Path(requests[0]["source_path"]).is_file()


@pytest.mark.parametrize("action", ["cancel", "change_project"])
def test_terrain_preprocessing_cancel_or_project_change_never_enqueues(ui, tmp_path, monkeypatch, action):
    import threading
    from app_渠系计算前端.earthwork import panel as panel_module
    from 土石方计算.io import terrain_preprocessor
    app, create = ui
    panel = create()
    original = panel.workspace
    original.resource_root = tmp_path
    requests = []
    original.request_terrain = lambda **options: requests.append(options)
    entered = threading.Event()

    def slow(_path, _output, *, cancel_token):
        entered.set()
        while not cancel_token.is_cancelled:
            time.sleep(.01)
        cancel_token.raise_if_cancelled()

    monkeypatch.setattr(terrain_preprocessor, "prepare_terrain_source", slow)
    monkeypatch.setattr(panel_module.QFileDialog, "getOpenFileName", lambda *args: (str(tmp_path / "大图.dwg"), ""))
    panel.import_terrain()
    assert entered.wait(2)
    # 本地前处理取消不得取消 Rhino 的旧任务。
    panel._current_job = "old-job"
    if action == "cancel":
        panel.cancel_calculation()
    else:
        panel.from_project_dict({"schema_version": "1.0", "assets": []})
    end = time.monotonic() + 3
    while panel.calculation_runner.isRunning() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)
    assert not panel.calculation_runner.isRunning()
    assert not requests
    assert original.state["job_state"] == "DRAFT"
