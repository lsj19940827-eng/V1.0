"""Real Qt calculation, export and project round trips for suspended pipes."""
from copy import deepcopy
import json
import os
from pathlib import Path

import numpy as np
from openpyxl import load_workbook
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox
import pytest

from test_section_workbench_ui import ui, terrain_file, inputs, wait_for
from 土石方计算.services.design_profiles import normalize_design_profile


CODE = "automatic_unsupported_pipe_range"
FIELD = "automatic_unsupported_pipe_ranges"


def _write_terrain(path, *, level=10., slope=0.):
    points = np.array([[-30., -30., level - 30 * slope],
                       [30., -30., level + 30 * slope],
                       [30., 30., level + 30 * slope],
                       [-30., 30., level - 30 * slope]])
    with path.open("wb") as stream:
        np.savez(stream, points=points, triangles=np.array([[0, 1, 2], [0, 2, 3]]))


def _dialog_spies(monkeypatch):
    calls = {"question": [], "dialog": [], "information": []}
    def question(*args, **kwargs):
        calls["question"].append(args[1:])
        return QMessageBox.No
    def dialog(instance):
        calls["dialog"].append(instance.windowTitle())
        return QDialog.Rejected
    def information(*args, **kwargs):
        calls["information"].append(args[1:])
        return QMessageBox.Ok
    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "information", information)
    monkeypatch.setattr(QDialog, "exec", dialog)
    return calls


def _load_pipe_panel(ui, terrain_file, *, axis):
    app, create, _, warnings = ui
    source = inputs(pipe=True)
    asset = source["networks"][0]["assets"][0]
    asset["name"] = "实际轴线管道"
    asset["design_profile"] = normalize_design_profile(
        [{"station": 100., "elevation": axis}, {"station": 110., "elevation": axis}],
        reference="pipe_axis")
    original_profile = deepcopy(asset["design_profile"])
    panel = create()
    panel.auto_delivery.setChecked(False)
    panel._inputs = source
    panel.step.setValue(2.)
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._tin is not None, panel.messages.toPlainText()
    assert not warnings
    return panel, original_profile


def _calculate(app, panel):
    assert panel.calculate_button.isEnabled(), panel.messages.toPlainText()
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid and panel._result is not None, panel.messages.toPlainText()
    assert panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "保存全部成果"
    return panel._result


def _ranges(payload):
    return [row for row in payload.get("excluded_assets", []) if row.get("code") == CODE]


def _export_quantity(app, panel, path, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(path), "Excel 文件 (*.xlsx)"))
    panel.choose_result_export("quantities")
    wait_for(app, lambda: not panel.runner.isRunning())
    assert path.is_file(), panel.messages.toPlainText()
    return load_workbook(path, data_only=True)


def _listed_files(panel):
    table = panel.result_files_table
    return {table.item(row, 0).text() for row in range(table.rowCount())}


def test_range_result_table_uses_original_building_identity(ui):
    from test_unsupported_pipe_export import automatic_range

    _, create, _, _ = ui
    panel = create()
    stored_range = {**automatic_range("route", 100., 104., name="-"), "source_asset_ref": "original-culvert"}
    measured_range = {**automatic_range("route", 105., 107., name="—"),
                      "section_type": "circular_culvert", "kind": "culvert"}
    payload = {
        "inputs": {"workbench": {FIELD: {"source_assets": [{
            "source_asset_ref": "original-culvert",
            "asset": {"name": "旧图渠涵", "kind": "culvert", "section_type": "circular_culvert"},
        }]}}},
        "excluded_assets": [stored_range, measured_range],
        "quantity_scope_issues": [{"source_asset_ref": "original-culvert", "message": "原渠涵特殊材料暂缓计量"}],
    }
    panel._populate_result_issues(payload, {"route": "马鹏支渠"})

    assert panel.result_issue_table.item(0, 1).text() == "马鹏支渠 / 旧图渠涵"
    assert panel.result_issue_table.item(0, 0).text() == "悬空 · 原渠涵特殊材料暂缓计量"
    assert panel.result_issue_table.item(1, 0).text() == "悬空"
    assert panel.result_issue_table.item(1, 1).text() == "马鹏支渠 / 圆管涵"
    assert panel.result_issue_table.item(1, 3).text() == "2.000"


@pytest.mark.skipif(os.name != "nt", reason="Windows 长路径")
def test_selected_long_folder_supports_workbook_bundle_and_reopening(ui, terrain_file, tmp_path, monkeypatch):
    from atomic_json import atomic_write_json
    from app_渠系计算前端.earthwork.project_resources import prepare_project_resources
    from app_渠系计算前端.project_codec import ProjectCodec
    from test_earthwork_resource_paths import _extended_windows_path

    app, create, _, warnings = ui
    folder = tmp_path / ("项目分册" + "深" * 106) / ("施工资料" + "层" * 100)
    assert len(str(folder)) >= 260
    folder_io = _extended_windows_path(folder)
    folder_io.mkdir(parents=True)
    _write_terrain(terrain_file, level=8., slope=.4)
    panel, _ = _load_pipe_panel(ui, terrain_file, axis=10.6)
    result = _calculate(app, panel)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(folder))
    panel.output_directory_button.click()
    assert panel.output_directory.text() == str(folder)
    panel._navigate_workflow(2)
    panel.result_tabs.setCurrentIndex(3)
    panel.file_delivery_button.click()
    wait_for(app, lambda: not panel.runner.isRunning())
    directory = Path(panel.last_delivery_path)
    assert directory.parent == folder, panel.feedback.message_label.text()
    assert panel._delivery_matches_result(directory, result)
    assert panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "打开成果目录"
    panel.results_delivery_settings_button.click()
    assert panel.save_copy_button.isVisibleTo(panel.results_page)
    with monkeypatch.context() as copy_check:
        saved_with = []
        copy_check.setattr(panel, "choose_export_all", lambda: saved_with.append(panel.output_directory.text()))
        panel.save_copy_button.click()
        assert saved_with == [str(folder)]
    panel.results_delivery_settings_button.click()
    bundle_io = _extended_windows_path(directory)
    assert {entry.name for entry in bundle_io.iterdir()} == {"工程量.xlsx", "施工断面.dxf", "挖填平面外包络.dxf"}
    reopened = create()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(directory / "工程量.xlsx"), ""))
    reopened.load_button.click()
    wait_for(app, lambda: not reopened.runner.isRunning())
    assert reopened._valid and reopened.last_delivery_path == str(directory)
    assert reopened._result["input_hash"] == result["input_hash"]
    saved_project = folder / "算量复核工程.qxproj"
    (folder_io / saved_project.name).write_text("{}", encoding="utf8")
    project_data = {"version": "2.0", "earthwork_panel": reopened.to_project_dict()}
    atomic_write_json(saved_project, prepare_project_resources(project_data, saved_project))
    assert ProjectCodec.read(saved_project)["earthwork_panel"]["last_result"]["input_hash"] == result["input_hash"]

    name = "管段复核.xlsx"
    (folder_io / name).write_bytes(b"formerly saved file")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(folder / name), "Excel 文件 (*.xlsx)"))
    panel.choose_result_export("quantities")
    wait_for(app, lambda: not panel.runner.isRunning())
    book = load_workbook(folder_io / name, read_only=True, data_only=True)
    try:
        assert book["悬空区段"]["E3"].value == pytest.approx(result[FIELD]["total_length_m"])
    finally:
        book.close()
    assert not warnings


def test_partial_suspension_calculates_queries_and_exports_without_confirmation(ui, terrain_file, tmp_path, monkeypatch):
    app, _, _, warnings = ui
    dialogs = _dialog_spies(monkeypatch)
    # The support bed is 0.10 m below the pipe bottom at EL 10.00.
    # EL 9.90 intersects the original ground at x = 4.75 m.
    _write_terrain(terrain_file, level=8., slope=.4)
    panel, original_profile = _load_pipe_panel(ui, terrain_file, axis=10.6)
    panel.station_spin.setValue(102.)
    QTest.mouseClick(panel.query_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._skipped_section_message
    assert "悬空" in panel.section_label.text()
    assert not warnings and not dialogs["question"] and not dialogs["dialog"]
    result = _calculate(app, panel)
    ranges = _ranges(result)
    assert len(ranges) == 1
    assert ranges[0]["station_start"] == pytest.approx(100., abs=.002)
    assert ranges[0]["station_end"] == pytest.approx(104.75, abs=.002)
    assert ranges[0]["length_m"] == pytest.approx(4.75, abs=.002)
    assert result["sections"] and result["segments"]
    assert all(section["station"] >= ranges[0]["station_end"] - 1e-7 for section in result["sections"])
    assert result["excavation_volume"] > 0
    assert panel._inputs[FIELD]["source_assets"][0]["asset"]["design_profile"] == original_profile
    assert "已跳过1处悬空区段，共" in panel.messages.toPlainText()
    assert _listed_files(panel) == {"工程量.xlsx", "施工断面.dxf", "挖填平面外包络.dxf"}
    saved = _export_quantity(app, panel, tmp_path / "部分悬空.xlsx", monkeypatch)
    try:
        assert {"结构形式汇总", "分建筑物工程量", "悬空区段"} <= set(saved.sheetnames)
        sheet = saved["悬空区段"]
        assert sheet["C2"].value == pytest.approx(ranges[0]["station_start"])
        assert sheet["D2"].value == pytest.approx(ranges[0]["station_end"])
        assert sheet["E2"].value == pytest.approx(ranges[0]["length_m"])
        assert sheet["E3"].value == pytest.approx(ranges[0]["length_m"])
    finally:
        saved.close()
    assert not warnings and not dialogs["question"] and not dialogs["dialog"]


def test_fully_suspended_route_exports_table_then_restores_after_terrain_change(ui, terrain_file, tmp_path, monkeypatch):
    app, _, _, warnings = ui
    dialogs = _dialog_spies(monkeypatch)
    panel, original_profile = _load_pipe_panel(ui, terrain_file, axis=12.)
    result = _calculate(app, panel)
    assert result["validation"]["automatic_unsupported_only"]
    assert result["sections"] == [] and result["segments"] == []
    assert len(_ranges(result)) == 1
    assert _ranges(result)[0]["station_start"] == 100.
    assert _ranges(result)[0]["station_end"] == 110.
    assert _listed_files(panel) == {"工程量.xlsx"}
    export_choices=[]
    def choose_table(*args, **kwargs):
        export_choices.append(args)
        return "", ""
    monkeypatch.setattr(QFileDialog, "getSaveFileName", choose_table)
    panel.choose_result_export("quantities")
    assert Path(export_choices[0][2]).name == "工程量.xlsx"
    assert export_choices[0][3] == "Excel 文件 (*.xlsx)"
    saved = _export_quantity(app, panel, tmp_path / "全悬空.xlsx", monkeypatch)
    try:
        assert saved["悬空区段"]["E2"].value == 10.
        assert saved["悬空区段"]["E3"].value == 10.
        # No synthetic zero-quantity building replaces the skipped pipe.
        assert saved["结构形式汇总"].max_row == 1
        assert saved["分建筑物工程量"].max_row == 1
    finally:
        saved.close()
    replacement = tmp_path / "较高实际地形.npz"
    _write_terrain(replacement, level=14.)
    panel.load_terrain_path(replacement)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel.calculate_button.isEnabled()
    restored = _calculate(app, panel)
    assert not restored["validation"].get("automatic_unsupported_only")
    assert _ranges(restored) == []
    assert restored["sections"] and restored["excavation_volume"] > 0
    active = [asset for network in panel._inputs["networks"] for asset in network["assets"]]
    assert len(active) == 1 and active[0]["asset_id"] == "A"
    assert active[0]["station_start"] == 100. and active[0]["station_end"] == 110.
    assert active[0]["design_profile"] == original_profile
    assert _listed_files(panel) == {"工程量.xlsx", "施工断面.dxf", "挖填平面外包络.dxf"}
    saved = _export_quantity(app, panel, tmp_path / "更换地形后.xlsx", monkeypatch)
    try:
        assert "悬空区段" not in saved.sheetnames
        assert saved["分建筑物工程量"].max_row > 1
    finally:
        saved.close()
    assert not warnings and not dialogs["question"] and not dialogs["dialog"]


def test_portable_project_preserves_automatic_ranges_and_recalculation_does_not_duplicate(ui, terrain_file, tmp_path, monkeypatch):
    from app_渠系计算前端.earthwork.project_resources import prepare_project_resources, _hash_file
    from app_渠系计算前端.project_codec import ProjectCodec

    app, create, _, warnings = ui
    dialogs = _dialog_spies(monkeypatch)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "runtime-cache"))
    _write_terrain(terrain_file, level=8., slope=.4)
    panel, _ = _load_pipe_panel(ui, terrain_file, axis=10.6)
    result = _calculate(app, panel)
    original_ranges = deepcopy(_ranges(result))
    original_boundaries = [(a["asset_id"], a["station_start"], a["station_end"])
        for n in panel._inputs["networks"] for a in n["assets"]]
    for identity in (panel._terrain_identity, result["terrain"]):
        identity.update(cache_path=str(terrain_file), cache_sha256=_hash_file(terrain_file))
    target = tmp_path / "自动范围.qxproj"
    saved = prepare_project_resources({"version": "2.0", "earthwork_panel": panel.to_project_dict()}, target)
    target.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf8")
    state = ProjectCodec.read(target)["earthwork_panel"]
    assert not state.get("resource_issues")
    assert state["workbench_inputs"][FIELD]["ranges"] == panel._inputs[FIELD]["ranges"]
    reopened = create()
    reopened.from_project_dict(state)
    assert reopened._valid and reopened.file_delivery_button.isEnabled()
    assert reopened.file_delivery_button.text() == "保存全部成果"
    assert _ranges(reopened._result) == original_ranges
    recalculated = _calculate(app, reopened)
    assert _ranges(recalculated) == original_ranges
    assert len(reopened._inputs[FIELD]["source_assets"]) == 1
    assert [(a["asset_id"], a["station_start"], a["station_end"])
        for n in reopened._inputs["networks"] for a in n["assets"]] == original_boundaries
    saved = _export_quantity(app, reopened, tmp_path / "工程回读后.xlsx", monkeypatch)
    try:
        assert saved["悬空区段"].max_row == 3
        assert saved["悬空区段"]["E3"].value == pytest.approx(original_ranges[0]["length_m"])
    finally:
        saved.close()
    assert not warnings and not dialogs["question"] and not dialogs["dialog"]
