"""Actual view-only sections survive project save without changing integration."""
from copy import deepcopy
import hashlib
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from app_渠系计算前端.project_codec import ProjectCodec
from app_渠系计算前端.earthwork.project_resources import prepare_project_resources
from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
from atomic_json import atomic_write_json
from test_section_workbench_ui import ui, terrain_file, ready, wait_for


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def queried(ui, terrain_file):
    panel = ready(ui, terrain_file)
    original = canonical(panel._result)
    panel.view_combo.setCurrentIndex(panel.view_combo.findData("section"))
    panel.station_spin.setValue(103.333)
    QTest.mouseClick(panel.query_button, Qt.LeftButton)
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert panel._records[0]["station"] == pytest.approx(103.333, abs=1e-8)
    assert panel._records[0]["view_only"] is True
    assert canonical(panel._result) == original
    assert all(abs(section["station"] - 103.333) > 1e-8 for section in panel._result["sections"])
    assert "未加入积分" in panel.section_label.text()
    return panel


def forbid_recalculation(monkeypatch):
    from 土石方计算.services import workbench_calculator as core
    def fail(*_args, **_kwargs):
        pytest.fail("saved query restoration recalculated using current input")
    monkeypatch.setattr(core, "query_workbench_section", fail)
    monkeypatch.setattr(core, "calculate_workbench", fail)


def test_actual_query_public_button_project_codec_save_and_read_restores_same_drawing_record(ui, terrain_file, tmp_path, monkeypatch):
    panel = queried(ui, terrain_file)
    result = deepcopy(panel._result)
    inputs = serialize_inputs(panel._inputs)
    record = json.loads(canonical(panel._records[0]))
    saved = panel.to_project_dict()
    assert saved["ui_state"]["query_station"] == 103.333
    assert saved["ui_state"]["query_view"]["source_asset_id"] == "A"
    assert saved["ui_state"]["query_view"]["result_identity"]["input_hash"] == result["input_hash"]
    assert canonical(saved["last_result"]) == canonical(result)
    path = tmp_path / "实际微算例_查询断面保存回载.qxproj"
    atomic_write_json(path, prepare_project_resources({"version": "2.0", "earthwork_panel": saved}, path))
    file_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    forbid_recalculation(monkeypatch)
    restored = ProjectCodec.read(str(path))["earthwork_panel"]
    reopened = ui[1]()
    reopened.from_project_dict(restored)
    assert reopened._valid and reopened.file_delivery_button.isEnabled()
    assert reopened.file_delivery_button.text() == "打开成果目录"
    assert not reopened.runner.isRunning()
    assert reopened.station_spin.value() == 103.333
    assert reopened.slider.value() == reopened.slider.maximum() == 0
    assert canonical(reopened._records) == canonical([record])
    assert reopened.figure.axes[0].patches, "actual restored structure/earthwork figure was empty"
    assert "查看断面（未加入积分）" in reopened.section_label.text()
    assert "历史查看" not in reopened.section_label.text()
    for key in ("inputs", "sections", "segments", "rows", "input_hash", "excavation_volume", "backfill_volume", "embankment_volume", "concrete_volume", "bedding_volume"):
        assert canonical(reopened._result[key]) == canonical(result[key])
    assert canonical(serialize_inputs(reopened._inputs)) == canonical(inputs)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == file_sha


def test_stale_save_restores_bound_historical_query_without_using_changed_dimensions(ui, terrain_file, monkeypatch):
    panel = queried(ui, terrain_file)
    old_result = canonical(panel._result)
    old_view = canonical(panel._records[0])
    panel._inputs["networks"][0]["assets"][0]["section"]["inner_width"] = 7.
    panel.step.setValue(panel.step.value() + 1.)
    assert not panel._valid and "历史查看断面（未加入积分）" in panel.section_label.text()
    saved = json.loads(canonical(panel.to_project_dict()))
    assert saved["ui_state"]["query_view"] and saved["result_status"] == "STALE"
    forbid_recalculation(monkeypatch)
    for _ in range(2):
        reopened = ui[1]()
        reopened.from_project_dict(saved)
        assert reopened.station_spin.value() == 103.333
        assert canonical(reopened._records[0]) == old_view
        assert canonical(reopened._result) == old_result
        assert reopened._inputs["networks"][0]["assets"][0]["section"]["inner_width"] == 7.
        assert not reopened._valid and reopened.file_delivery_button.isEnabled()
        assert reopened.file_delivery_button.text() == "打开上次成果目录"
        assert "历史查看断面（未加入积分）" in reopened.section_label.text()
        assert "历史成果" in reopened.summary.text()
        assert not reopened.runner.isRunning()
        saved = json.loads(canonical(reopened.to_project_dict()))


@pytest.mark.parametrize("bad", ["result_hash", "replayed_fake_hash", "project", "object", "record_object", "route", "record_station", "geometry", "query_station", "missing_section"])
def test_invalid_query_identity_or_record_falls_back_to_actual_formal_sections(ui, terrain_file, monkeypatch, bad):
    panel = queried(ui, terrain_file)
    saved = json.loads(canonical(panel.to_project_dict()))
    view = saved["ui_state"]["query_view"]
    if bad == "result_hash": view["result_identity"]["input_hash"] = "0" * 64
    elif bad == "replayed_fake_hash":
        saved["last_result"]["input_hash"] = view["result_identity"]["input_hash"] = "0" * 64
    elif bad == "project": view["result_identity"]["project_id"] = "another-project"
    elif bad == "object": view["source_asset_id"] = "another-object"
    elif bad == "record_object": view["section"]["asset_id"] = "another-object"
    elif bad == "route": view["section"]["route_id"] = "another-route"
    elif bad == "record_station": view["section"]["station"] += 1.
    elif bad == "geometry": view["section"]["ground_points"][0][1] += 1.
    elif bad == "query_station": saved["ui_state"]["query_station"] = 109.999
    else: view.pop("section")
    last_result = canonical(saved["last_result"])
    forbid_recalculation(monkeypatch)
    reopened = ui[1]()
    reopened.from_project_dict(saved)
    assert reopened._query_view is None
    assert reopened._records and all(not section.get("view_only") for section in reopened._records)
    assert reopened.station_spin.value() == pytest.approx(reopened._records[0]["station"], abs=.0005)
    assert canonical(reopened._result) == last_result
    assert reopened.to_project_dict()["ui_state"]["query_view"] is None
    assert not reopened.runner.isRunning()


def test_empty_project_clears_query_record_and_station_and_result(ui, terrain_file, monkeypatch):
    panel = queried(ui, terrain_file)
    forbid_recalculation(monkeypatch)
    panel.from_project_dict({"kind": "section_workbench", "schema_version": "1.0", "project_id": "new-empty",
                             "workbench_inputs": {"networks": [], "pits": []}})
    assert panel._query_view is None and panel.station_spin.value() == 0.
    assert not panel._records and not panel._section_groups and panel._result is None
    assert panel.section_label.text() == "" and panel.summary.text() == "尚无计算成果"
    assert panel.to_project_dict()["ui_state"]["query_view"] is None
    assert not panel._valid and not panel.file_delivery_button.isEnabled()


def test_old_project_without_query_fields_keeps_formal_slider_selection(ui, terrain_file, monkeypatch):
    panel = ready(ui, terrain_file)
    panel.slider.setValue(panel.slider.maximum())
    station = panel.station_spin.value()
    saved = panel.to_project_dict()
    saved["ui_state"].pop("query_station")
    saved["ui_state"].pop("query_view")
    forbid_recalculation(monkeypatch)
    reopened = ui[1]()
    reopened.from_project_dict(saved)
    assert reopened._query_view is None and reopened._valid
    assert reopened.slider.value() == panel.slider.value()
    assert reopened.station_spin.value() == station
    assert all(not section.get("view_only") for section in reopened._records)


def test_returning_to_actual_formal_station_does_not_save_previous_query_view(ui, terrain_file):
    panel = queried(ui, terrain_file)
    formal_station = panel._result["sections"][0]["station"]
    panel.station_spin.setValue(formal_station)
    QTest.mouseClick(panel.query_button, Qt.LeftButton)
    ui[0].processEvents()
    assert not panel.runner.isRunning()
    assert panel._records and all(not section.get("view_only") for section in panel._records)
    assert panel.to_project_dict()["ui_state"]["query_view"] is None
