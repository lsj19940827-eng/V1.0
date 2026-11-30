"""Open saved hydraulic designs through the engineering and terrain page."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from app_渠系计算前端.project_codec import ProjectCodec
from test_default_pipe_radius_earthwork import batch_workbook
from test_section_workbench_ui import inputs, terrain_file, ui, wait_for
from test_workbench_current_project_feedback import notifications
from 土石方计算.services.batch_water_profile import calculate_batch_water_profile
from 土石方计算.services.workbench_delivery import delivery_project_path, delivery_support_directory


@pytest.fixture
def design(tmp_path):
    workbook = batch_workbook(tmp_path / "城南有压管道.xlsx", coordinates=[(0., 0.), (10., 0.), (10., 10.)])
    snapshot = calculate_batch_water_profile(workbook)
    snapshot["merged_panel"]["project_settings"]["渠道名称"] = "城南供水"
    snapshot["earthwork_panel"] = None
    return snapshot


def open_saved_project(app, panel, monkeypatch, path, snapshot):
    content = json.dumps(snapshot, ensure_ascii=False)
    path.write_text(content, encoding="utf8")
    file_filters = []

    def choose_file(parent=None, caption="", dir="", filter="", *args, **kwargs):
        file_filters.append(filter)
        return str(path), filter

    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose_file)
    QTest.mouseClick(panel.load_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    (file_filter,) = file_filters
    assert file_filter.count("*.qxproj") == 1
    assert path.read_text(encoding="utf8") == content


@pytest.mark.parametrize("has_empty_workbench", [False, True])
def test_open_saved_design_uses_live_defaults_and_presents_terrain_step(
        ui, design, terrain_file, tmp_path, monkeypatch, notifications, has_empty_workbench):
    app, create, _, warnings = ui
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    active_project_calls = []

    def active_project():
        active_project_calls.append(True)
        return {"merged_panel": {"water_result_current": False}}

    panel = create(project_provider=active_project)
    panel._inputs = inputs()
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._tin is not None
    if has_empty_workbench:
        design["earthwork_panel"] = create().to_project_dict()

    live = create(project_provider=lambda: design)
    assert live.import_current_project()
    path = tmp_path / "已算水面线.qxproj"
    open_saved_project(app, panel, monkeypatch, path, design)

    (_, pipe), = panel._all_assets()
    (_, live_pipe), = live._all_assets()
    assert pipe["kind"] == "pipe" and pipe["section"]["inner_diameter"] == pytest.approx(1.2)
    assert pipe["construction"] == live_pipe["construction"]
    assert pipe["construction"]["cover_depth"] == pytest.approx(2.5)
    assert panel.input_label.text() == live.input_label.text()
    assert panel.workflow_stack.currentIndex() == 0
    assert panel.terrain_button.isEnabled() and panel.terrain_button.property("sourcePrimary")
    assert panel.terrain_source_label.text() == "尚未导入地形"
    assert panel._tin is None and not panel.terrain_path.text()
    assert panel._result is None
    assert not panel._workbench_readiness().can_calculate and panel.workbench_calculate.text() == "检查断面 →"
    (level, title, message), = notifications
    assert level == "success" and title == "项目已打开"
    assert "城南供水支管" in message and "地形" in message
    assert not warnings

    panel.auto_delivery.setChecked(has_empty_workbench)
    panel.output_directory.setText(str(tmp_path / "算量成果"))
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel.workflow_stack.currentIndex() == 0 and panel.terrain_figure.axes
    QTest.mouseClick(panel.workbench_calculate, Qt.LeftButton)
    assert panel.workflow_stack.currentIndex() == 1
    assert panel.workbench_calculate.text() == "确认算量范围 →"
    QTest.mouseClick(panel.workbench_calculate, Qt.LeftButton)
    assert panel.workflow_stack.currentIndex() == 2
    assert panel.result_states.currentWidget() is panel.result_preflight
    assert panel.calculate_button.isEnabled()
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid, panel.messages.toPlainText()
    if has_empty_workbench:
        assert panel.last_delivery_path, panel.messages.toPlainText()
        delivery = Path(panel.last_delivery_path)
        exported = ProjectCodec.read(delivery_project_path(delivery))
        assert not exported.get("merged_panel") and not exported.get("water_profile_panel")
        assert exported["earthwork_panel"]["result_status"] == "READY"
        assert exported["earthwork_panel"]["last_result"]["excavation_volume"] == panel._result["excavation_volume"]

        workbook = delivery / "工程量.xlsx"

        def choose_workbook(_parent, _title, _directory, file_filter):
            assert "一键算量成果 (工程量.xlsx)" in file_filter
            return str(workbook), "一键算量成果 (工程量.xlsx)"

        reopened = create()
        monkeypatch.setattr(QFileDialog, "getOpenFileName", choose_workbook)
        QTest.mouseClick(reopened.load_button, Qt.LeftButton)
        wait_for(app, lambda: not reopened.runner.isRunning())
        assert reopened._valid and reopened.last_delivery_path == str(delivery)
        assert reopened._result["excavation_volume"] == panel._result["excavation_volume"]

        reopened.load_input(workbook)
        assert reopened._valid and reopened.last_delivery_path == str(delivery)
        original = workbook.read_bytes()
        try:
            workbook.write_bytes(original + b"changed")
            reopened.load_input(workbook)
            assert reopened._valid and reopened.last_delivery_path == str(delivery)
        finally:
            workbook.write_bytes(original)

        manifest_path = delivery_support_directory(delivery) / "成果清单.json"
        manifest_text = manifest_path.read_text(encoding="utf8")
        manifest = json.loads(manifest_text)
        try:
            manifest_path.write_text(json.dumps({**manifest, "input_hash": "other-result"}), encoding="utf8")
            with pytest.raises(ValueError, match="工程记录与选中的算量成果不一致"):
                reopened.load_input(workbook)
        finally:
            manifest_path.write_text(manifest_text, encoding="utf8")
    assert not active_project_calls
    assert not warnings


@pytest.mark.parametrize("stale, message", [(True, "重新推求水面线"), (False, "没有已计算的水面线")])
def test_open_invalid_saved_design_preserves_existing_data(
        ui, design, terrain_file, tmp_path, monkeypatch, stale, message):
    app, create, _, _ = ui
    panel = create()
    panel._inputs = inputs()
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    old_terrain = panel._tin
    assert old_terrain is not None
    if stale:
        design["merged_panel"]["water_result_current"] = False
    else:
        design = {"version": "2.0", "earthwork_panel": None}

    open_saved_project(app, panel, monkeypatch, tmp_path / "水面线待更新.qxproj", design)

    assert panel._all_assets()[0][1]["asset_id"] == "A"
    assert panel._tin is old_terrain
    assert message in panel.feedback.message_label.text()


@pytest.mark.parametrize("has_quantity_result", [False, True])
def test_open_combined_project_restores_saved_earthwork(
        ui, design, terrain_file, tmp_path, monkeypatch, notifications, has_quantity_result):
    app, create, _, warnings = ui
    previous = create()
    previous._inputs = inputs()
    previous._refresh_assets()
    previous.load_terrain_path(terrain_file)
    wait_for(app, lambda: not previous.runner.isRunning())
    assert previous._tin is not None
    if has_quantity_result:
        previous.auto_delivery.setChecked(False)
        QTest.mouseClick(previous.calculate_button, Qt.LeftButton)
        wait_for(app, lambda: not previous.runner.isRunning())
        assert previous._valid, previous.messages.toPlainText()
    design["earthwork_panel"] = previous.to_project_dict()
    design["merged_panel"]["water_result_current"] = False

    panel = create()
    open_saved_project(app, panel, monkeypatch, tmp_path / "含挖填工程的设计.qxproj", design)

    (_, asset), = panel._all_assets()
    assert asset["asset_id"] == "A"
    assert panel.terrain_path.text() == str(terrain_file)
    assert panel._valid is has_quantity_result
    if has_quantity_result:
        assert panel._result["excavation_volume"] == previous._result["excavation_volume"]
    else:
        assert panel._result is None
    (level, title, message), = notifications
    assert level == "success" and title == "项目已打开"
    assert ("算量成果" if has_quantity_result else "挖填进度") in message
    assert not warnings


def test_open_terrain_only_draft_adds_saved_water_design_and_keeps_terrain(
        ui, design, terrain_file, tmp_path, monkeypatch, notifications):
    app, create, _, warnings = ui
    previous = create()
    previous.load_terrain_path(terrain_file)
    previous.step.setValue(5.)
    previous.output_directory.setText(str(tmp_path / "已有输出目录"))
    wait_for(app, lambda: not previous.runner.isRunning())
    assert previous._tin is not None and not previous._all_assets()
    design["earthwork_panel"] = previous.to_project_dict()

    panel = create()
    open_saved_project(app, panel, monkeypatch, tmp_path / "含地形的工程草稿.qxproj", design)

    (_, pipe), = panel._all_assets()
    assert pipe["kind"] == "pipe"
    assert pipe["construction"]["cover_depth"] == pytest.approx(2.5)
    assert panel.terrain_path.text() == str(terrain_file)
    assert panel.step.value() == 5.
    assert panel.output_directory.text() == str(tmp_path / "已有输出目录")
    assert panel.calculate_button.isEnabled()
    (level, title, message), = notifications
    assert level == "success" and title == "项目已打开"
    assert "城南供水支管" in message and "地形" in message
    assert not warnings
