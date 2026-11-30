"""Manual reading reports the outcome on the engineering and terrain page."""
import json
from copy import deepcopy

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from app_渠系计算前端.project_codec import ProjectCodec
from app_渠系计算前端.project_session import ProjectSession
from test_default_pipe_radius_earthwork import batch_workbook
from test_section_workbench_ui import inputs, terrain_file, ui, wait_for
from 土石方计算.services.batch_water_profile import calculate_batch_water_profile


def test_saved_water_recovery_rejects_engineering_edits_after_batch_resync():
    from app_渠系计算前端.water_profile.panel import EDITABLE_COLS
    from app_渠系计算前端.water_profile.saved_results import matches_batch_resync

    cells = [""] * 44
    cells[2], cells[5], cells[21], cells[24], cells[38] = "有压管道", "100", "0.700", "0.0140", "0.2440"
    override = {"enabled": True, "total_head_loss": .244}
    node = {"profile_row_id": "original", "roughness": .014, "x": 100.,
            "pressure_pipe_window_override": override, "section_params": {"D": .7}, "water_level": 99.}
    saved = {
        "nodes": [node], "calculated_nodes": [node], "water_result_current": True,
        "water_result_input_signature": "previous-calculation",
        "merged_section": {"sync_ready": True, "transition_topology_prepared": True},
        "batch_panel_compat": {"input_rows": [["有压管道", "0.7"]]},
        "table_state": {"rows": [{"cells": cells, "cell_data": {"0": {"_profile_row_id": "original"}}}]},
    }
    live = deepcopy(saved)
    live.update(calculated_nodes=[], water_result_current=False)
    live["nodes"][0].update(profile_row_id="rebuilt", pressure_pipe_window_override={}, water_level=0.)
    live["merged_section"]["transition_topology_prepared"] = False
    rebuilt = live["table_state"]["rows"][0]
    rebuilt["cell_data"]["0"]["_profile_row_id"] = "rebuilt"
    rebuilt["cells"][21], rebuilt["cells"][24], rebuilt["cells"][38] = "0.7000", "", ""
    assert matches_batch_resync(live, saved, EDITABLE_COLS)

    rebuilt["cells"][38] = "0.01"
    assert not matches_batch_resync(live, saved, EDITABLE_COLS)
    rebuilt["cells"][38] = ""
    rebuilt["cell_data"]["0"]["_numeric_display_values"] = {"5": {"text": "100", "value": 100.0001}}
    assert not matches_batch_resync(live, saved, EDITABLE_COLS)


@pytest.fixture
def notifications(monkeypatch):
    from app_渠系计算前端.earthwork.workbench_panel import InfoBar

    calls = []

    def capture(level):
        def show(title, content, **kwargs):
            calls.append((level, title, content))
        return show

    for level in ("success", "warning", "error"):
        monkeypatch.setattr(InfoBar, level, capture(level))
    return calls


def test_manual_read_reports_pressure_pipe_from_completed_water_profile(ui, notifications, tmp_path):
    app, create, _, warnings = ui
    workbook = batch_workbook(tmp_path / "有压管道.xlsx")
    snapshot = calculate_batch_water_profile(workbook)
    settings = snapshot["merged_panel"]["project_settings"]
    settings["渠道名称"] = "城南供水"
    settings["project_name"] = "供水工程旧名称"
    snapshot["merged_panel"]["ui_settings"]["channel_name"] = "城南供水"
    session = ProjectSession()
    session.commit(snapshot, str(tmp_path / "供水改造工程.qxproj"))
    panel = create(project_provider=lambda: session.data, session_provider=lambda: session)

    assert panel.import_current_project() is True
    assert not notifications

    for _ in range(2):
        QTest.mouseClick(panel.import_button, Qt.LeftButton)
        app.processEvents()

    pipe, = [asset for _, asset in panel._all_assets() if asset["kind"] == "pipe"]
    assert pipe["section"]["inner_diameter"] == pytest.approx(1.2)
    assert pipe["station_end"] == pytest.approx(snapshot["merged_panel"]["calculated_nodes"][-1]["station_MC"])
    assert panel.workflow_stack.currentIndex() == 0
    saved = json.loads(json.dumps(panel.to_project_dict()))
    reopened = create()
    reopened.from_project_dict(saved)
    assert reopened.input_label.text() == panel.input_label.text()
    saved["ui_state"].pop("source_channel_name")
    legacy_project = {**snapshot, "earthwork_panel": saved}
    normalized = ProjectCodec.normalize(legacy_project)["earthwork_panel"]
    assert normalized["ui_state"]["source_channel_name"] == "城南供水支管"
    assert normalized["workbench_inputs"] == saved["workbench_inputs"]
    saved["source_project_hash"] = "unrelated-design"
    normalized = ProjectCodec.normalize(legacy_project)["earthwork_panel"]
    assert "source_channel_name" not in normalized["ui_state"]
    assert len(notifications) == 2
    for level, title, content in notifications:
        assert level == "success" and "成功" in title
        for summary in (content, panel.input_label.text()):
            assert summary.splitlines() == ["渠道名称 城南供水支管"]
    assert not warnings


@pytest.mark.parametrize("terrain_first", [False, True])
def test_source_actions_lead_with_design_and_continue_after_either_import_order(
        ui, terrain_file, tmp_path, monkeypatch, terrain_first):
    app, create, _, warnings = ui
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    workbook = batch_workbook(tmp_path / "水面线.xlsx", coordinates=[(0., 0.), (10., 0.), (10., 10.)])
    snapshot = calculate_batch_water_profile(workbook)
    panel = create(project_provider=lambda: snapshot)
    panel.auto_delivery.setChecked(False)
    panel.resize(1190, 860)
    panel.show()
    app.processEvents()
    monkeypatch.setattr(panel, "choose_terrain_file", lambda: str(terrain_file))

    def adopt_terrain():
        QTest.mouseClick(panel.terrain_button, Qt.LeftButton)
        wait_for(app, lambda: not panel.runner.isRunning())
        assert panel._tin is not None

    assert panel.import_button.text() == "读取水面线成果"
    assert panel.import_button.property("sourcePrimary")
    assert not panel.terrain_button.property("sourcePrimary")
    assert panel.workbench_calculate.isVisible() and panel.workbench_calculate.text() == "检查断面 →"
    if terrain_first:
        adopt_terrain()
        assert panel.terrain_button.text() == "更换地形图"
        assert panel.import_button.property("sourcePrimary")
        assert panel.workflow_stack.currentWidget() is panel.source_page
        assert panel.workbench_calculate.text() == "检查断面 →"

    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    app.processEvents()
    assert panel._all_assets()
    assert not panel.import_button.property("sourcePrimary")
    assert panel.workflow_stack.currentWidget() is panel.source_page
    if not terrain_first:
        assert panel.terrain_button.text() == "导入地形图"
        assert panel.terrain_button.property("sourcePrimary")
        assert panel.workbench_calculate.text() == "检查断面 →"
        adopt_terrain()

    assert panel.terrain_button.text() == "更换地形图"
    assert not panel.terrain_button.property("sourcePrimary")
    assert panel.workflow_stack.currentWidget() is panel.source_page
    assert panel.workbench_calculate.isVisible()
    assert not panel.preparation_group.isVisible()
    QTest.mouseClick(panel.workbench_calculate, Qt.LeftButton)
    assert panel.workflow_stack.currentIndex() == 1
    assert panel.preparation_group.isVisible()
    assert panel.preparation_status.text() == "本次可算 1   ·   待补 0   ·   本次不计 0"
    assert panel.workbench_calculate.text() == "确认算量范围 →"
    assert not panel.runner.isRunning() and panel._result is None

    QTest.mouseClick(panel.workbench_calculate, Qt.LeftButton)
    assert panel.workflow_stack.currentWidget() is panel.results_page
    assert panel.results_title.text() == "确认算量范围"
    assert "本次可算 1 个对象" in panel.preflight_count.text()
    assert panel.calculate_button.isVisible() and panel.calculate_button.isEnabled()
    assert panel.calculate_button.text() == "开始算量"
    assert not panel.runner.isRunning() and panel._result is None

    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning(), timeout=30)
    assert panel._valid, panel.messages.toPlainText()
    assert panel._result["sections"] and panel._result["excavation_volume"] > 0
    assert not warnings


def test_design_summary_separates_hydraulic_buildings_from_specialist_pipe_line(ui):
    _, create, _, _ = ui
    panel = create()
    panel._source_channel_name = "茶亭支渠"
    hydraulic = {"name": "当前渠道工程", "source": {"kind": "water_profile_panel"}}
    specialist = {"name": "城南输水管线", "source": {
        "kind": "pressure_pipe_manager_data", "route_key": "flow1-route1"}}
    estimated = {"source": {"kind": "estimated_water_profile_connection"}}
    assets = [
        (hydraulic, {"kind": "siphon", "name": "蔡家沟"}),
        (hydraulic, {"kind": "siphon", "name": "陈家湾"}),
        (hydraulic, {"kind": "aqueduct", "name": "东溪渡槽"}),
        (hydraulic, {"kind": "tunnel", "name": "凤凰寨"}),
        (hydraulic, {"kind": "culvert", "name": "青山暗涵", "source_type": "暗涵-圆形"}),
        (hydraulic, {"kind": "culvert", "name": "圆形明渠", "source_type": "明渠-圆形"}),
        (hydraulic, {"kind": "culvert", "name": "暗涵-圆形", "source_type": "暗涵-圆形"}),
        (hydraulic, {"kind": "pipe", "name": "沿渠埋管"}),
        (hydraulic, {"kind": "pipe", "name": "估算连接段", "transition_candidate_id": "transition"}),
        (estimated, {"kind": "culvert", "name": "蔡家沟至陈家湾连接段（估算）"}),
        (specialist, {"kind": "pipe", "name": "已分段管道"}),
    ]
    panel._inputs["excluded"] = [{"name": "汪家咀", "construction_method": "顶管"}]
    assert panel._design_source_names(assets).splitlines() == [
        "渠道名称 茶亭支渠、城南输水管线", "建筑物名称 蔡家沟、陈家湾、东溪渡槽、凤凰寨、青山暗涵、汪家咀",
    ]


@pytest.mark.parametrize("channel_name", ["供水干管", "供水支管", "透龙寺分支管"])
def test_pipeline_summary_shows_only_named_directional_drilling_and_jacking(ui, channel_name):
    _, create, _, _ = ui
    panel = create()
    panel._source_channel_name = channel_name
    assets = [
        (None, {"kind": "pipe", "name": "普通埋管"}),
        (None, {"kind": "pipe", "name": "定向钻后段"}),
        (None, {"kind": "pipe", "name": "陈家咀", "construction_method": "定向钻"}),
        (None, {"kind": "siphon", "name": "沿线倒虹吸"}),
    ]
    panel._inputs["excluded"] = [
        {"name": "陈家咀", "construction_method": "定向钻"},
        {"name": "汪家咀", "original_asset_snapshot": {"name": "汪家咀", "construction_method": "顶管"}},
        {"name": "顶管", "construction_method": "顶管"},
    ]
    assert panel._design_source_names(assets).splitlines() == [
        f"渠道名称 {channel_name}", "建筑物名称 陈家咀、汪家咀",
    ]


@pytest.mark.parametrize("with_segment", [False, True])
def test_manual_read_hides_generated_route_and_segment_names(ui, notifications, with_segment):
    app, create, _, warnings = ui
    route_key = "flow1-route1"
    manager = {
        "routes": {route_key: {"display_name": "流量段1 整线1"}},
    }
    if with_segment:
        manager["pipes"] = {"P1": {"route_key": route_key, "name": "主线分段"}}
    snapshot = {
        "merged_panel": {
            "project_settings": {"渠道名称": "城南供水支管", "渠道级别": "支管"},
            "calculated_nodes": [
                {"name": "-", "structure_type": "有压管道", "station_MC": x,
                 "x": x, "y": 0., "section_params": {"D": 1.2}}
                for x in (0., 10.)
            ],
        },
        "pressure_pipe_manager_data": manager,
    }
    panel = create(project_provider=lambda: snapshot)

    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    app.processEvents()

    (level, _, content), = notifications
    assert level == "success"
    for summary in (content, panel.input_label.text()):
        assert summary.splitlines() == ["渠道名称 城南供水支管"]
    assert {asset["name"] for _, asset in panel._all_assets()} == {
        "-", "主线分段" if with_segment else "流量段1 整线1",
    }
    assert not warnings


@pytest.mark.parametrize(("snapshot", "reason"), [
    ({}, "请先完成水面线计算"),
    ({"merged_panel": {"calculated_nodes": [{}], "water_result_current": False}}, "重新推求水面线"),
    ({"merged_panel": {"calculated_nodes": [{"structure_type": "节制闸", "name": "闸"}]}}, "没有可导入"),
])
def test_manual_read_reports_failure_cause(ui, notifications, snapshot, reason):
    app, create, _, warnings = ui
    panel = create(project_provider=lambda: snapshot)

    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    app.processEvents()

    (level, title, content), = notifications
    assert level == "error" and "失败" in title
    assert reason in content
    assert not panel._all_assets()
    assert not warnings


def test_manual_read_stays_on_current_page_when_user_keeps_edits(ui, notifications, monkeypatch):
    app, create, _, warnings = ui

    def read_project():
        pytest.fail("Source was read while section edits were pending")

    panel = create(project_provider=read_project)
    panel._inputs = inputs()
    panel._refresh_assets()
    monkeypatch.setattr(panel, "_workspace_has_draft", lambda: True)

    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    app.processEvents()

    assert not notifications
    assert panel.workflow_stack.currentIndex() == 0
    assert not warnings
