"""User-visible feedback across actual background calculation and saved delivery."""
from contextlib import nullcontext
from copy import deepcopy
import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from test_section_workbench_ui import ui, terrain_file, inputs, wait_for
from test_workbench_current_project_feedback import notifications


def prepare(ui, terrain_file, tmp_path):
    app, create, _, _ = ui
    panel = create()
    panel.output_directory.setText(str(tmp_path / "成果"))
    panel.auto_delivery.setChecked(False)
    panel._inputs = inputs()
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._tin is not None
    panel.resize(1440, 1000)
    panel.show()
    app.processEvents()
    return panel


def test_start_wait_cancel_and_late_progress_are_visible_without_details(ui, terrain_file, tmp_path, monkeypatch):
    from 土石方计算.services import workbench_calculator as core
    app, _, releases, _ = ui
    panel = prepare(ui, terrain_file, tmp_path)
    gate, entered = threading.Event(), threading.Event()
    releases.append(gate)
    actual = core.calculate_workbench

    def blocked(*args, **kwargs):
        entered.set()
        gate.wait(10)
        return actual(*args, **kwargs)

    monkeypatch.setattr(core, "calculate_workbench", blocked)
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    wait_for(app, entered.is_set)
    generation = panel.runner.generation
    assert panel.feedback.isVisible() and panel.feedback.active
    assert not panel.result_details.isVisible()
    assert "挖填量计算" in panel.feedback.state_label.text()
    assert panel.progress.maximum() == 0
    assert panel.cancel_button.isVisible() and panel.cancel_button.isEnabled()
    wait_for(app, lambda: panel.feedback.elapsed_label.text() != "已用 0秒", timeout=3)
    QTest.mouseClick(panel.cancel_button, Qt.LeftButton)
    assert "正在取消" in panel.feedback.state_label.text()
    assert not panel.cancel_button.isEnabled()
    gate.set()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert "已取消" in panel.feedback.state_label.text()
    assert not panel.feedback.active and not panel._valid
    assert panel.progress.value() == 0
    final_message = panel.feedback.message_label.text()
    panel._task_progress_event.emit(generation, "sections", .8, "迟到的旧进度")
    app.processEvents()
    assert panel.feedback.message_label.text() == final_message


def test_silent_stage_feedback_does_not_invent_percentage_or_completion(ui, monkeypatch):
    from app_渠系计算前端 import task_feedback
    _, create, _, _ = ui
    feedback = create().feedback
    clock = [100.]
    monkeypatch.setattr(task_feedback, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    feedback.start("挖填量计算", "正在读取计算地形")
    feedback.update_progress("sections", .4, "渠道A K100.000；已完成 2/10 张断面")
    assert feedback.bar.value() == 40
    clock[0] += 16
    feedback._tick()
    assert feedback.elapsed_label.text() == "已用 16秒"
    assert not feedback.message_label.isHidden()
    assert "2/10 张断面" in feedback.message_label.text()
    assert feedback.bar.text() == "40%"
    feedback.update_progress("convergence", 1., "本轮完成，正在校核")
    assert feedback.active and feedback.bar.maximum() == 0
    # Delivery is part of the same operation and keeps the elapsed time.
    feedback.start("算量成果保存", "正在生成工程量表")
    assert feedback.elapsed_label.text() == "已用 16秒"
    feedback.fail("目录不可写；已计算数量保留，可重新导出。")
    assert not feedback.active and feedback.bar.value() == 0
    feedback.update_progress("delivery", 1., "旧事件")
    assert "目录不可写" in feedback.message_label.text()
    feedback.start("算量成果保存")
    assert feedback.elapsed_label.text() == "已用 0秒"
    assert feedback.bar.maximum() == 0
    feedback.succeed("文件已保存")
    assert feedback.elapsed_label.text() == "耗时 0秒"
    assert feedback.bar.value() == 100 and not feedback.active


def test_completed_feedback_is_dismissible_and_cannot_hide_the_next_task(ui):
    app, create, _, _ = ui
    panel = create()
    panel.show()
    feedback = panel.feedback
    assert feedback._success_timer.interval() == 3500
    feedback._success_timer.setInterval(30)
    feedback.start("计算地形")
    app.processEvents()
    assert feedback.height() == 36 and feedback.bar.isVisible()
    feedback.succeed()
    assert feedback.bar.isHidden() and feedback.dismiss.isVisible()
    feedback.start("生成覆土管轴")
    QTest.qWait(60)
    assert feedback.isVisible() and feedback.active and feedback.bar.isVisible()
    feedback.succeed()
    wait_for(app, feedback.isHidden)
    feedback.start("算量")
    feedback.fail("读取地形失败")
    QTest.qWait(60)
    assert feedback.isVisible() and feedback.message_label.isVisible()
    feedback.dismiss.click()
    assert feedback.isHidden()


def test_one_click_finishes_only_after_real_saved_delivery_and_readback(ui, terrain_file, tmp_path, monkeypatch):
    from 土石方计算.services import workbench_delivery
    app, create, releases, _ = ui
    panel = prepare(ui, terrain_file, tmp_path)
    panel.auto_delivery.setChecked(True)
    gate, entered = threading.Event(), threading.Event()
    releases.append(gate)
    actual = workbench_delivery.save_workbench_delivery

    def held_save(*args, **kwargs):
        entered.set()
        gate.wait(10)
        return actual(*args, **kwargs)

    monkeypatch.setattr(workbench_delivery, "save_workbench_delivery", held_save)
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    wait_for(app, entered.is_set)
    assert panel._valid and panel.feedback.active
    assert "成果保存" in panel.feedback.state_label.text()
    assert "数量已算好" in panel.feedback.message_label.text()
    assert panel.progress.maximum() == 0 and not panel.open_delivery_button.isEnabled()
    panel.result_tabs.setCurrentIndex(2)
    panel.station_spin.setValue(103.421)
    assert panel.query_button.isEnabled()
    QTest.mouseClick(panel.query_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.review_runner.isRunning())
    assert panel._records[0]["station"] == pytest.approx(103.421)
    assert panel.runner.isRunning() and not panel.import_button.isEnabled()
    gate.set()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid and not panel.feedback.active
    assert panel.progress.value() == 100
    assert "计算与保存已完成" in panel.feedback.message_label.text()
    directory = Path(panel.last_delivery_path)
    assert (directory / "工程量.xlsx").is_file()
    assert (directory / "施工断面.dxf").is_file()
    from PySide6.QtGui import QDesktopServices
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    panel.result_files_table.cellDoubleClicked.emit(0, 0)
    panel.result_files_table.cellWidget(0, 2).click()
    assert opened == [directory / "工程量.xlsx"] * 2
    manifest = workbench_delivery.read_delivery_manifest(directory)
    assert manifest["status"] == "READY"
    reopened = create()
    monkeypatch.setattr(QFileDialog, "getOpenFileName",
                        lambda *args: (str(directory / "工程量.xlsx"), ""))
    QTest.mouseClick(reopened.load_button, Qt.LeftButton)
    wait_for(app, lambda: not reopened.runner.isRunning())
    wait_for(app, lambda: not reopened.map_terrain_runner.isRunning())
    assert reopened._tin is not None
    assert "完成" in reopened.feedback.state_label.text()
    assert not reopened.feedback.active and reopened.progress.value() == 100
    assert reopened._valid
    assert reopened._result["excavation_volume"] == panel._result["excavation_volume"]
    assert reopened._result["inputs"]["accuracy"]["overlap_policy"] == "independent_sections"


def test_export_failure_has_recovery_message_and_keeps_calculated_quantities(ui, terrain_file, tmp_path, monkeypatch):
    from 土石方计算.services import workbench_delivery
    app, _, _, _ = ui
    panel = prepare(ui, terrain_file, tmp_path)
    panel.auto_delivery.setChecked(True)
    save_delivery = workbench_delivery.save_workbench_delivery

    def fail(*args, **kwargs):
        raise OSError("无法写入成果目录")

    monkeypatch.setattr(workbench_delivery, "save_workbench_delivery", fail)
    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid and panel._result and panel.file_delivery_button.isEnabled()
    assert panel.feedback.isVisible()
    assert not panel.feedback.active and panel.progress.value() == 0
    assert "未完成" in panel.feedback.state_label.text()
    assert "当前计算结果已保留" in panel.feedback.message_label.text()
    assert "重新保存" in panel.feedback.message_label.text()
    assert panel.calculate_button.isEnabled()
    assert not panel.last_delivery_path and panel.open_delivery_button is panel.file_delivery_button
    assert "已保存" not in panel.results_settings_note.text()
    assert panel.file_delivery_button.text() == "保存全部成果"
    assert panel.result_tabs.currentIndex() == 3
    assert panel._result_setting_mode == "delivery"
    calculated = panel._result

    monkeypatch.setattr(workbench_delivery, "save_workbench_delivery", save_delivery)
    target = tmp_path / "重新选择的成果目录"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(target))
    panel._navigate_workflow(2, prepare=False)
    QTest.mouseClick(panel.output_directory_button, Qt.LeftButton)
    panel.result_tabs.setCurrentIndex(0)
    assert panel.open_delivery_button.isVisible() and panel.open_delivery_button.isEnabled()
    assert panel.open_delivery_button.text() == "保存全部成果"
    QTest.mouseClick(panel.open_delivery_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._result is calculated
    assert (Path(panel.last_delivery_path) / "工程量.xlsx").is_file()
    assert Path(panel.last_delivery_path).parent == target
    assert panel.result_tabs.currentIndex() == 0
    assert panel.file_delivery_button.text() == "打开成果目录"


@pytest.mark.parametrize("updated_result_ready", [True, False])
def test_changed_design_points_to_current_source_and_keeps_history(
        ui, terrain_file, tmp_path, notifications, updated_result_ready):
    from app_渠系计算前端.earthwork.workbench_panel import source_hash

    app, _, _, warnings = ui
    panel = prepare(ui, terrain_file, tmp_path)
    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    result = panel._result
    before = {"water_profile_panel": {"calculated_nodes": [{"station_MC": 100., "x": 1.}]}}
    after = deepcopy(before)
    after["water_profile_panel"]["calculated_nodes"][0]["x"] = 2.
    after["water_profile_panel"]["water_result_current"] = updated_result_ready
    panel._source_hash = source_hash(before)
    panel._project_provider = lambda: after
    panel._navigate_workflow(2, prepare=False)
    QTest.mouseClick(panel.results_recalculate_button, Qt.LeftButton)
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    app.processEvents()

    assert not panel.runner.isRunning() and panel._result is result and not panel._valid
    assert panel.workflow_stack.currentIndex() == 2 and panel.upstream_button.isVisible()
    assert ("同步当前工程" if updated_result_ready else "查看设计资料") in panel.upstream_button.text()
    assert "读取水面线成果" in panel.messages.toPlainText()
    assert not panel.file_delivery_button.isEnabled()
    assert not warnings and not notifications


def test_station_input_locates_unique_measured_section_on_same_route(
        ui, terrain_file, tmp_path, notifications):
    from 土石方计算.services.design_profiles import normalize_design_profile

    app, _, _, warnings = ui
    panel = prepare(ui, terrain_file, tmp_path)
    network = panel._inputs["networks"][0]
    first, = network["assets"]
    second = {**deepcopy(first), "asset_id": "B", "name": "渠道B"}
    for asset, start, end in ((first, 100., 105.), (second, 105., 110.)):
        asset.update(station_start=start, station_end=end, design_profile=normalize_design_profile([
            {"station": start, "elevation": 8.}, {"station": end, "elevation": 8.},
        ], reference="inner_invert"))
    network["assets"].append(second)
    panel._refresh_assets()
    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid
    panel._navigate_workflow(2, prepare=False)
    panel.result_tabs.setCurrentIndex(2)
    panel.table.selectRow(0)
    panel.station_spin.setValue(110.)
    QTest.mouseClick(panel.query_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())

    assert panel.selected_asset()[1]["asset_id"] == "B"
    assert panel._records[panel.slider.value()]["station"] == 110.
    assert "已按桩号定位至渠道B" in panel.messages.toPlainText()
    assert not notifications

    panel.station_spin.setValue(120.)
    QTest.mouseClick(panel.query_button, Qt.LeftButton)
    app.processEvents()
    assert not panel.runner.isRunning() and panel._valid
    assert panel.selected_asset()[1]["asset_id"] == "B"
    assert panel._records[panel.slider.value()]["station"] == 110.
    assert not warnings
    assert notifications[0][:2] == ("warning", "查看断面")


def test_unopenable_or_replaced_delivery_keeps_export_available(
        ui, terrain_file, tmp_path, monkeypatch, notifications):
    app, _, _, warnings = ui
    panel = prepare(ui, terrain_file, tmp_path)
    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    directory = tmp_path / "已保存成果"
    directory.mkdir()
    manifest = directory / "成果清单.json"
    matching = {"status": "READY", "input_hash": panel._result["input_hash"], "project_id": panel.project_id}
    manifest.write_text(json.dumps(matching), encoding="utf8")
    panel.last_delivery_path = str(directory)
    panel._navigate_workflow(2, prepare=False)
    panel.result_tabs.setCurrentIndex(3)
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda _url: False)
    QTest.mouseClick(panel.file_delivery_button, Qt.LeftButton)
    assert panel.last_delivery_path == str(directory)
    assert str(directory) in notifications[-1][2]

    manifest.write_text(json.dumps({**matching, "project_id": "另一个工程"}), encoding="utf8")
    QTest.mouseClick(panel.file_delivery_button, Qt.LeftButton)
    assert not panel.last_delivery_path and panel._valid
    assert panel.file_delivery_button.isVisible() and panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "保存全部成果"
    assert not warnings and "从当前结果重新保存" in notifications[-1][2]


@pytest.mark.parametrize("output_occupied", [True, False])
def test_single_export_saves_another_copy_only_when_the_target_is_occupied(
        ui, terrain_file, tmp_path, monkeypatch, output_occupied):
    from 土石方计算.io import section_exporter

    app, _, _, warnings = ui
    panel = prepare(ui, terrain_file, tmp_path)
    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid
    target = tmp_path / "工程量.xlsx"
    original = b"previous workbook stays available"
    target.write_bytes(original)
    calls = []
    export = section_exporter.export_section_result

    def check_sharing(payload, path, **options):
        calls.append(Path(path))
        if len(calls) == 1 and not (output_occupied and os.name == "nt"):
            occupied = target if output_occupied else terrain_file
            raise PermissionError(13, "文件正在使用", str(occupied))
        return export(payload, path, **options)

    monkeypatch.setattr(section_exporter, "export_section_result", check_sharing)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), "Excel 文件 (*.xlsx)"))
    panel._navigate_workflow(2, prepare=False)
    panel.result_tabs.setCurrentIndex(3)
    held_file = target.open("rb") if output_occupied and os.name == "nt" else nullcontext()
    with held_file:
        panel.choose_result_export("quantities")
        wait_for(app, lambda: not panel.runner.isRunning())

    assert target.read_bytes() == original and panel._valid and not warnings
    if output_occupied:
        assert len(calls) == 2 and calls[1].parent == target.parent and calls[1].suffix == target.suffix
        assert calls[1].is_file() and not calls[1].with_suffix(".xlsx.audit.json").exists()
        assert "已另存并回读核对" in panel.feedback.message_label.text()
        assert str(calls[1]) in panel.feedback.message_label.text()
    else:
        assert calls == [target]
        assert "成果文件无法写入" in panel.feedback.message_label.text()


def test_one_click_keeps_verified_delivery_when_a_drawing_cannot_be_generated(ui, terrain_file, tmp_path, monkeypatch):
    from app_渠系计算前端.earthwork import workbench_panel
    from 土石方计算.io import workbench_drawings
    from 土石方计算.services.workbench_delivery import read_delivery_manifest

    app, create, _, warnings = ui
    panel = prepare(ui, terrain_file, tmp_path)
    default_folder = tmp_path / "默认成果"
    monkeypatch.setattr(workbench_panel, "default_delivery_root", lambda: default_folder)
    panel.output_directory.clear()
    panel.auto_delivery.setChecked(True)
    make_drawing = workbench_drawings.save_dxf

    def fail_plan(payload, path, **options):
        if options.get("envelopes_only"):
            raise ValueError("开口线读回校核失败")
        return make_drawing(payload, path, **options)

    monkeypatch.setattr(workbench_drawings, "save_dxf", fail_plan)
    panel._navigate_workflow(2, prepare=False)
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid and not warnings
    assert panel.result_tabs.currentIndex() == 0
    panel.result_tabs.setCurrentIndex(3)
    assert panel.file_delivery_button.text() == "打开成果目录"
    assert panel.retry_delivery_button.isVisible()
    assert panel.retry_delivery_button.text() == "重新生成完整成果"
    assert not panel.feedback._success_timer.isActive() and panel.feedback.dismiss.isVisible()
    assert "1 份图纸待补导" in panel.feedback.message_label.text()
    delivery = Path(panel.last_delivery_path)
    manifest = read_delivery_manifest(delivery)
    assert delivery.parent == default_folder
    assert manifest["status"] == "READY_WITH_DRAWING_ISSUES"
    assert manifest["drawing_failures"] == {"挖填平面外包络.dxf": "开口线读回校核失败"}
    assert {path.name for path in delivery.iterdir()} == {"工程量.xlsx", "施工断面.dxf"}

    reopened = create()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(delivery / "工程量.xlsx"), ""))
    QTest.mouseClick(reopened.load_button, Qt.LeftButton)
    wait_for(app, lambda: not reopened.runner.isRunning())
    assert reopened._valid and reopened.last_delivery_path == str(delivery)
    assert reopened._result["input_hash"] == panel._result["input_hash"]
    assert "挖填平面外包络.dxf" in reopened.result_file_status.text()
    assert "开口线读回校核失败" in reopened.result_files_table.item(2, 1).text()

    monkeypatch.setattr(workbench_drawings, "save_dxf", make_drawing)
    reopened.result_tabs.setCurrentIndex(3)
    previous_result = reopened._result
    assert reopened.retry_delivery_button.isVisibleTo(reopened.result_tabs)
    QTest.mouseClick(reopened.retry_delivery_button, Qt.LeftButton)
    wait_for(app, lambda: not reopened.runner.isRunning())
    assert reopened._result is previous_result and Path(reopened.last_delivery_path) != delivery
    assert (delivery / "工程量.xlsx").is_file()
    assert read_delivery_manifest(delivery)["drawing_failures"] == manifest["drawing_failures"]
    assert read_delivery_manifest(reopened.last_delivery_path)["status"] == "READY"
    assert (Path(reopened.last_delivery_path) / "挖填平面外包络.dxf").is_file()
    assert reopened.retry_delivery_button.isHidden()
