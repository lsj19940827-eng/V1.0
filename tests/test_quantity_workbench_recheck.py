"""Acceptance regressions for reopening, correcting and delivering quantity work."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from openpyxl import load_workbook
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QFileDialog, QTableWidget

from test_section_workbench_ui import inputs, ready, terrain_file, ui
from test_workbench_readiness import _readiness
from 土石方计算.io.concise_quantities import save_concise_xlsx
from 土石方计算.services.workbench_diagnostics import restore_workbench_diagnostics


def test_older_workbook_uses_saved_prefix_and_user_facing_parameter_names(tmp_path):
    payload = {
        "inputs": {"workbench": {"networks": [{"network_id": "route-1", "station_prefix": "支"}]}},
        "rows": [{"asset_id": "A", "name": "-", "route_id": "route-1", "section_type": "rectangular_channel",
                  "station_start": -2., "station_end": 3., "excavation_volume": 2.34567}],
        "calculation_deferred_assets": [{"asset_id": "B", "name": "二号渠", "route_id": "route-1",
            "station_start": 3., "station_end": 6., "reason": "需先补全参数：construction.working_space_left"}],
    }
    original = deepcopy(payload)
    path = tmp_path / "工程量.xlsx"
    save_concise_xlsx(payload, path)
    book = load_workbook(path, read_only=True)
    try:
        data = list(book["待计区段"].values)
        assert data[1] == ("线路 1", "二号渠", 3, 6, 3, "需先补全参数：左侧施工工作面宽度")
        labels = [r[0] for r in list(book["分建筑物工程量"].values)[1:]]
        assert any("支-0+002.000～支0+003.000" in str(label) for label in labels)
    finally:
        book.close()
    assert payload == original


def test_axis_issue_retains_unformatted_evidence_and_uses_survey_chainage():
    raw = {"asset_id": "A", "side": "left/right", "station": 4.25,
           "message": "渠道 K0+004.250：需先补全参数：construction.working_space_left"}
    asset = {"asset_id": "A", "route_id": "route-2", "station_prefix": "支", "name": "灌渠", "station_offset": -1000.}
    result, = restore_workbench_diagnostics([raw], [asset])
    assert result["message"] == "灌渠（线路 2） 支1+004.250（桩号前后两侧）：需先补全参数：左侧施工工作面宽度"
    assert result["backend_diagnostic"] == raw


def test_ready_project_offers_section_review_and_changes_primary_action_when_stale(ui, terrain_file, monkeypatch):
    app, _, _, _ = ui
    panel = ready(ui, terrain_file)
    panel._navigate_workflow(0)
    panel.show()
    app.processEvents()
    assert panel.workbench_calculate.text().startswith("直接确认")
    assert panel.review_before_calculate.isVisible() and panel.review_before_calculate.isEnabled()
    QTest.mouseClick(panel.review_before_calculate, Qt.LeftButton)
    assert panel.workflow_stack.currentIndex() == 1
    panel._navigate_workflow(2)
    assert panel.open_delivery_button.property("ewRole") == "primary"
    assert not panel.result_issue_empty.isHidden() and panel.result_issue_table.isHidden()
    assert all(button.isHidden() for button in panel.issue_filters.values())
    assert panel.review_area_chips["topsoil_stripping"].isHidden()
    monkeypatch.setattr(panel, "_refresh_result_files", lambda *_: {"施工断面.dxf": "写入失败"})
    panel._invalidate(reason="断面间距已调整")
    assert panel.results_stale_reason.text() == "断面间距已调整"
    assert not panel.results_stale_reason.isHidden() and "待补导" in panel.results_settings_note.text()
    assert panel.results_recalculate_button.property("ewRole") == "primary"
    assert panel.open_delivery_button.property("ewRole") == "secondary"


def test_long_profile_scale_pan_and_double_click_use_full_plot(ui, terrain_file):
    from matplotlib.backend_bases import MouseEvent

    panel = ready(ui, terrain_file)
    panel.resize(1200, 800)
    panel.show()
    panel._navigate_workflow(2)
    panel.result_tabs.setCurrentIndex(2)
    network, asset = panel.selected_asset()
    panel._section_groups[panel._measured_asset_id(network, asset)] = [
        {"station": 0., "design_elevation": 500.}, {"station": 2000., "design_elevation": 505.}]
    panel.view_combo.setCurrentIndex(panel.view_combo.findData("profile"))
    for factor in (1, 5, 20):
        panel.profile_exaggeration.setCurrentIndex(panel.profile_exaggeration.findData(factor))
        panel.canvas.draw()
        axes = panel.figure.axes[0]
        assert axes.bbox.height > panel.figure.bbox.height * .4
        left, right = axes.get_xlim()
        assert left <= 0 and right >= 2000
    x, y = axes.bbox.get_points().mean(axis=0)
    def mouse(name, px=x, **kw):
        event = MouseEvent(name, panel.canvas, px, y, button=1, **kw)
        panel.canvas.callbacks.process(name, event)
    mouse("button_press_event")
    mouse("motion_notify_event", x+30)
    mouse("button_release_event", x+30)
    assert axes.get_xlim()[0] < left
    mouse("button_press_event", dblclick=True)
    panel.canvas.draw()
    assert abs(panel.figure.axes[0].get_xlim()[0] - left) < 1e-6


def test_section_refresh_keeps_station_controls_and_quantity_strip_in_their_view(ui):
    from app_渠系计算前端.earthwork.engineering_drawings_dialog import ConstructionSectionWorkspace

    board = ConstructionSectionWorkspace(inputs=inputs())
    try:
        board.use_workbench_navigation()
        board.open_inline_parameters()
        for mode in ("model", "source", "current", "model"):
            board.view_mode.setCurrentIndex(board.view_mode.findData(mode))
            board._update_aqueduct_component_ui()
            board._update_inspection_ui()
            for control in (board.station_label, board.station_edit, board.locate_button):
                assert control.isHidden() == (mode != "current")
            assert board.quantity_estimate.isHidden() == (mode != "model")
    finally:
        board.dispose_workspace()
        board.runner.wait(3000)
        board.close()


def test_filtered_scope_counts_sections_and_standalone_support_separately(ui):
    panel = ui[1]()
    state = replace(_readiness(inputs(), terrain_ready=True), pending_support=("请核对支护所属线路",))
    panel._refresh_calculation_confirmation(False, state)
    pending = panel.preflight_count.buttons["pending"]
    assert pending.text() == "待补 0 段、1 项支护"
    pending.click()
    grid = panel.result_preflight_table
    assert [grid.item(i,1).text() for i in range(grid.rowCount()) if not grid.isRowHidden(i)] == ["未归属的坡面支护"]
    assert "跳过 0" not in panel.partial_scope_note.text()


def test_trenchless_review_uses_the_saved_route_prefix(ui):
    panel = ui[1]()
    panel._result = {"inputs": {"workbench": {"networks": [{"network_id": "r", "station_prefix": "干"}]}},
                     "trenchless_excavation_rows": [{"asset_id": "b", "route_id": "r", "station_start": -2.,
                         "station_end": 1001.25, "length_m": 1003.25, "construction_method": "顶管"}]}
    panel.show_trenchless_quantities()
    dialog = next(d for d in panel.findChildren(QDialog) if d.windowTitle() == "非开挖洞挖明细")
    grid = dialog.findChild(QTableWidget)
    assert [grid.item(0,i).text() for i in (3,4)] == ["干-0+002.000", "干1+001.250"]
    assert grid.item(0,8).text() == "1,003.250"
    dialog.close()


def test_explicit_project_export_folder_precedes_remembered_folder(ui, tmp_path, monkeypatch):
    from app_渠系计算前端.export_utils import choose_export_path
    from PySide6.QtCore import QSettings
    panel = ui[1]()
    prior = QSettings("ShuiFa", "QuxiDesign").value("files/export_dir", None)
    target = tmp_path / "新工程" / "工程量.xlsx"
    seen = []
    def cancel(_parent, _title, initial, _filter):
        seen.append(Path(initial))
        return "", ""
    monkeypatch.setattr(QFileDialog, "getSaveFileName", cancel)
    choose_export_path(panel, "另存", target, "*.xlsx")
    assert seen == [target]
    assert QSettings("ShuiFa", "QuxiDesign").value("files/export_dir", None) == prior


def test_replacing_terrain_clears_the_visible_action_on_the_same_step(ui, terrain_file):
    from test_section_workbench_ui import wait_for
    app, create, _, _ = ui
    panel = create()
    panel._show_workflow_hint("terrain", "请重新选择该区段的地形")
    assert not panel.workflow_hint.isHidden()
    panel.load_terrain_path(str(terrain_file))
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel.workflow_stack.currentIndex() == 0 and panel._tin is not None
    assert panel.workflow_hint.isHidden() and panel.hint_dismiss.isHidden()
