"""Current parameter labels follow UI edits without rewriting saved history."""
from copy import deepcopy
import json

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from test_section_workbench_ui import ui, inputs, terrain_file, wait_for


def configured_inputs():
    data = inputs(pipe=True)
    data["networks"][0]["assets"][0]["construction"].update(
        burial_mode="cover_depth", cover_depth=2.5)
    data["quantity_basis"] = {
        "design_elevation_source": "water_profile_calculation",
        "construction_parameters": "assumed",
        "pipe_cover_depth_m": 2.5,
        "label": "水面线设计高程＋施工参数假定（管顶覆土2.5m）"}
    data["construction_assumptions"] = [{
        "asset_id": "A", "field": "construction.cover_depth", "value": 2.5,
        "reason": "初始导入时的默认值记录"}]
    return data


def test_profile_source_save_refreshes_current_basis_and_keeps_assumption_history(ui):
    _, create, _, warnings = ui
    panel = create()
    panel._inputs = configured_inputs()
    history = deepcopy(panel._inputs["construction_assumptions"])
    panel._refresh_assets()

    assert panel._show_pipe_source("N", "A")
    editor = panel.pipe_profile_editor
    editor.source.select("cover")
    editor.depth.setValue(2.)
    assert editor.apply.isEnabled()
    editor.apply.click()
    basis = panel._inputs["quantity_basis"]
    assert basis["pipe_cover_depth_m"] == 2.
    assert "2m" in basis["label"]
    assert "2.5m" not in basis["label"]
    assert panel._inputs["construction_assumptions"] == history
    assert not warnings


def test_excluding_a_different_cover_range_updates_basis_to_remaining_active_range(ui):
    app, create, _, warnings = ui
    panel = create()
    data = configured_inputs()
    first = data["networks"][0]["assets"][0]
    first["construction"]["cover_depth"] = 2.
    second = deepcopy(first)
    second.update(asset_id="B", name="第二管段")
    second["construction"]["cover_depth"] = 3.
    data["networks"][0]["assets"].append(second)
    panel._inputs = data
    panel._invalidate()
    panel._refresh_assets()
    assert data["quantity_basis"]["pipe_cover_depths_m"] == [2., 3.]
    panel.table.item(1, 0).setCheckState(Qt.Unchecked)
    app.processEvents()
    assert data["quantity_basis"]["pipe_cover_depth_m"] == 2.
    assert "pipe_cover_depths_m" not in data["quantity_basis"]
    assert not warnings


def test_restore_does_not_relabel_a_historical_project(ui):
    _, create, _, warnings = ui
    original = create()
    original._inputs = configured_inputs()
    original._inputs["networks"][0]["assets"][0]["construction"]["cover_depth"] = 2.
    saved = json.loads(json.dumps(original.to_project_dict()))
    reopened = create()
    reopened.from_project_dict(saved)
    assert reopened._inputs["quantity_basis"]["pipe_cover_depth_m"] == 2.5
    assert reopened._inputs["quantity_basis"]["label"] == saved["workbench_inputs"]["quantity_basis"]["label"]
    assert not warnings


def test_restored_basis_refreshes_before_actual_recalculation(ui, terrain_file):
    app, create, _, warnings = ui
    original = create()
    original._inputs = configured_inputs()
    original._inputs["networks"][0]["assets"][0]["construction"]["cover_depth"] = 2.
    reopened = create()
    reopened.from_project_dict(json.loads(json.dumps(original.to_project_dict())))
    assert reopened._inputs["quantity_basis"]["pipe_cover_depth_m"] == 2.5
    reopened.load_terrain_path(terrain_file)
    wait_for(app, lambda: not reopened.runner.isRunning())
    QTest.mouseClick(reopened.calculate_button, Qt.LeftButton)
    wait_for(app, lambda: not reopened.runner.isRunning())
    assert reopened._valid, reopened.messages.toPlainText()
    assert reopened._inputs["quantity_basis"]["pipe_cover_depth_m"] == 2.
    assert reopened._result["quantity_basis"]["pipe_cover_depth_m"] == 2.
    assert reopened._result["inputs"]["workbench"]["quantity_basis"]["pipe_cover_depth_m"] == 2.
    assert not warnings
