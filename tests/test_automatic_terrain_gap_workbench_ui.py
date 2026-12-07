"""Terrain gaps leave the workbench usable and export a saved range schedule."""
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
import pytest

from test_automatic_unsupported_workbench_ui import (
    _calculate, _dialog_spies, _export_quantity, _listed_files, _load_pipe_panel, _write_terrain,
)
from test_section_workbench_ui import terrain_file, ui, wait_for

GAP = "survey_terrain_unmeasured"


def _write_partial_terrain(path, left):
    points = np.array([[left, -30., 10.], [30., -30., 10.],
                       [30., 30., 10.], [left, 30., 10.]])
    with path.open("wb") as stream:
        np.savez(stream, points=points, triangles=np.array([[0, 1, 2], [0, 2, 3]]))


def test_partial_gap_can_be_queried_and_exported(ui, terrain_file, tmp_path, monkeypatch):
    app, _, _, warnings = ui
    dialogs = _dialog_spies(monkeypatch)
    _write_partial_terrain(terrain_file, 4.25)
    panel, _ = _load_pipe_panel(ui, terrain_file, axis=8.)

    panel.station_spin.setValue(102.)
    QTest.mouseClick(panel.query_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert "地形缺测" in panel.section_label.text()

    result = _calculate(app, panel)
    gaps = [row for row in result["excluded_assets"] if row.get("code") == GAP]
    assert len(gaps) == 1
    assert gaps[0]["station_start"] == 100.
    assert gaps[0]["station_end"] == pytest.approx(104.25, abs=.10)
    assert result["sections"] and result["segments"]
    assert "地形缺测1段" in panel.summary.text()
    assert _listed_files(panel) == {"工程量.xlsx", "施工断面.dxf", "挖填平面外包络.dxf"}

    panel.show_project_and_terrain()
    assert panel.terrain_gap_button.isVisibleTo(panel) and panel.terrain_coverage.text() == "施工断面地形缺测 1 段"
    panel.terrain_gap_button.click()
    assert panel.workflow_stack.currentIndex() == 2 and panel.result_tabs.currentIndex() == 2
    assert panel._skipped_review_section == gaps[0]["review_section"]
    assert panel.station_spin.value() == pytest.approx(gaps[0]["review_section"]["station"], abs=.001)
    assert panel._result is result

    panel.station_spin.setValue(102.)
    QTest.mouseClick(panel.query_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert "地形缺测" in panel.section_label.text()
    assert "K0+100.000" in panel.section_label.text()
    assert panel.station_spin.value() == 102.
    assert panel._skipped_review_section["station"] == 102.
    assert "102.000" in panel.figure.axes[0].get_title()
    assert panel._valid

    workbook = _export_quantity(app, panel, tmp_path / "局部缺测工程量.xlsx", monkeypatch)
    try:
        assert "悬空区段" not in workbook.sheetnames
        rows = list(workbook["地形缺测区段"].values)
        assert rows[1][2:5] == pytest.approx((gaps[0]["station_start"], gaps[0]["station_end"], gaps[0]["length_m"]))
        assert rows[1][5] == "原地形缺测" and rows[2][4] == pytest.approx(gaps[0]["length_m"])
    finally:
        workbook.close()
    assert not warnings and not dialogs["question"] and not dialogs["dialog"]


def test_fully_unmeasured_keeps_export_and_recalculation_available(ui, terrain_file, tmp_path, monkeypatch):
    app, create, _, warnings = ui
    dialogs = _dialog_spies(monkeypatch)
    _write_partial_terrain(terrain_file, 20.)
    panel, original_profile = _load_pipe_panel(ui, terrain_file, axis=8.)
    result = _calculate(app, panel)
    assert result["validation"]["automatic_terrain_unmeasured_only"]
    assert result["sections"] == [] and result["segments"] == []
    assert "地形缺测1段" in panel.result_basis.text()
    assert panel.result_metrics.text() == "本次无已计施工断面"
    assert panel.result_issue_table.item(0, 0).text() == "原地形缺测"
    panel.result_issue_table.selectRow(0)
    panel.result_locate_button.click()
    assert panel.result_tabs.currentIndex() == 2
    assert "地形缺测" in panel.section_label.text()
    assert panel.review_excluded_picker.count() == 1
    panel.review_excluded_picker.activated.emit(0)
    witness = result["terrain_unmeasured_ranges"]["ranges"][0]["review_section"]
    assert panel.station_spin.value() == pytest.approx(witness["station"], abs=.001)
    assert panel._skipped_review_section == witness
    assert f"{witness['station']:.3f}" in panel.figure.axes[0].get_title()
    panel.station_spin.setValue(103.)
    assert panel.query_button.isEnabled()
    QTest.mouseClick(panel.query_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._skipped_review_section["station"] == 103.
    assert panel.calculate_button.isEnabled()
    assert _listed_files(panel) == {"工程量.xlsx"}

    workbook = _export_quantity(app, panel, tmp_path / "缺测区段工程量.xlsx", monkeypatch)
    try:
        assert workbook["地形缺测区段"]["E3"].value == 10.
        assert workbook["分建筑物工程量"].max_row == 1
    finally:
        workbook.close()
    reopened = create()
    reopened.from_project_dict(panel.to_project_dict())
    assert reopened._valid
    assert "地形缺测1段" in reopened.summary.text()
    assert reopened.calculate_button.isEnabled() and reopened.file_delivery_button.isEnabled()
    assert reopened.file_delivery_button.text() == "保存全部成果"
    assert _listed_files(reopened) == {"工程量.xlsx"}

    replacement = tmp_path / "补充地形.npz"
    _write_terrain(replacement)
    reopened.load_terrain_path(replacement)
    wait_for(app, lambda: not reopened.runner.isRunning())
    restored = _calculate(app, reopened)
    assert not restored.get("terrain_unmeasured_ranges")
    assert restored["sections"]
    asset = reopened._inputs["networks"][0]["assets"][0]
    assert asset["asset_id"] == "A" and asset["design_profile"] == original_profile
    assert not warnings and not dialogs["question"] and not dialogs["dialog"]


def test_interrupted_recalculation_keeps_adopted_gap_ranges_and_can_retry(ui, terrain_file, monkeypatch):
    from 土石方计算.services import workbench_calculator

    app, create, _, _ = ui
    _write_partial_terrain(terrain_file, 4.25)
    panel, _ = _load_pipe_panel(ui, terrain_file, axis=8.)
    old_result = _calculate(app, panel)
    previous = panel.to_project_dict()

    def fail(*args, **kwargs):
        raise RuntimeError("本次算量中断")

    with monkeypatch.context() as patch:
        patch.setattr(workbench_calculator, "calculate_workbench", fail)
        panel.start_calculation()
        wait_for(app, lambda: not panel.runner.isRunning())

    assert panel._valid and panel._result is old_result
    assert panel.to_project_dict()["workbench_inputs"] == previous["workbench_inputs"]
    assert panel.last_delivery_path == previous["last_delivery_path"]
    assert panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "保存全部成果"
    reopened = create()
    reopened.from_project_dict(panel.to_project_dict())
    assert reopened._valid and reopened._result["terrain_unmeasured_ranges"] == old_result["terrain_unmeasured_ranges"]
    assert _calculate(app, panel)["excavation_volume"] == pytest.approx(old_result["excavation_volume"])
