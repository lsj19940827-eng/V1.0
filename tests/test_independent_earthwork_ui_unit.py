"""独立算量工作台：真实后台、文件身份、工程保存和迟到结果边界。

仅替代外部 Rhino 会话。地形读入、算量核心、Qt 任务线程及成果写入
均使用实际实现；线程门用于重现用户在任务结束前改变工程的情形。
"""
from __future__ import annotations

import copy
import csv
import json
import os
from pathlib import Path
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QThread, Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QTableWidgetItem, QDialog, QMessageBox

from app_渠系计算前端.earthwork.independent_panel import IndependentEarthworkPanel, IndependentSlopeDialog
from app_渠系计算前端.earthwork.panel import EarthworkPanel
from app_渠系计算前端.project_codec import ProjectCodec, ProjectFormatError
from 土石方计算.io.independent_terrain import load_terrain
from 土石方计算.io.independent_exporter import export_result
from 土石方计算.services.independent_project import calculate_request, input_hash, terrain_identity


def wait_for(app, condition, timeout=15):
    end = time.monotonic()+timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            app.processEvents()
            return
        # 让出执行时间给 Python 后台任务，随后继续处理 Qt 事件。
        time.sleep(.005)
    assert condition(), "Qt后台任务未在限定时间内完成"


class ExternalWorkspace:
    """真实 UI 的外部会话接缝，不创建 Rhino 或网络服务。"""
    def __init__(self, data=None):
        self.data = {"schema_version": "1.0", "project_id": "independent-ui-test", "assets": [],
                     "terrain": None, "last_result": None, **copy.deepcopy(data or {})}
        self.closed = False
    def status(self):
        return {"connected": False, "job_state": "DRAFT", "events": []}
    def to_dict(self):
        return copy.deepcopy(self.data)
    def close(self):
        self.closed = True


@pytest.fixture
def ui():
    app = QApplication.instance() or QApplication([])
    # Windows 的 offscreen 插件不枚举系统字体；注册实际字体供视觉核验。
    font_path = Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts"/"msyh.ttc"
    if font_path.is_file() and "Microsoft YaHei" not in QFontDatabase.families():
        QFontDatabase.addApplicationFont(str(font_path))
    if "Microsoft YaHei" in QFontDatabase.families():
        app.setFont(QFont("Microsoft YaHei",9))
    panels, releases = [], []
    def create(*, outer=False):
        panel = EarthworkPanel(workspace_factory=ExternalWorkspace) if outer else IndependentEarthworkPanel()
        panels.append(panel)
        return panel
    yield app, create, releases
    for release in releases:
        release.set()
    for panel in panels:
        panel.shutdown()
        runner = panel.independent_panel.runner if isinstance(panel, EarthworkPanel) else panel.runner
        assert runner.wait(5000)
        if isinstance(panel, EarthworkPanel):
            assert panel.calculation_runner.wait(5000)
        panel.close()
        panel.deleteLater()
    app.processEvents()


@pytest.fixture
def mesh_file(tmp_path):
    path = tmp_path / "现成地形.json"
    path.write_text(json.dumps({"units": "m", "vertices": [[-30,-30,10], [30,-30,10],
        [30,30,10], [-30,30,10]], "faces": [[0,1,2],[0,2,3]]}), encoding="utf-8")
    return path


def configure_line(panel, kind="rectangular_trench"):
    panel.section_source.setCurrentIndex(panel.section_source.findData("manual"))
    panel.linear_multistage.setChecked(False)
    panel._set_rows(panel.line_table, [[0,0,0,8], [10,10,0,8]])
    panel.section_type.setCurrentIndex(panel.section_type.findData(kind))
    panel.bottom_width.setValue(2)
    panel.section_height.setValue(1)
    panel.inner_left.setValue(1)
    panel.inner_right.setValue(1)
    panel.outer_left.setValue(0)
    panel.outer_right.setValue(0)
    panel.search_width.setValue(5)
    panel.interval.setValue(10)
    panel._changed()


def configure_site(panel):
    panel.mode_tabs.setCurrentIndex(1)
    panel.site_multistage.setChecked(False)
    panel._set_rows(panel.site_table, [[-2,-2],[2,-2],[2,2],[-2,2]])
    panel.bottom_elevation.setValue(7)
    panel.site_ratio.setValue(1)
    panel._changed()


def ready_panel(ui, mesh_file, *, mode="rectangular_trench"):
    app, create, _ = ui
    panel = create()
    configure_site(panel) if mode == "site" else configure_line(panel, mode)
    panel.load_terrain(mesh_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._tin is not None
    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._result is not None, panel.messages.toPlainText()
    return panel


def edit_active_number(ui, panel, name, value):
    """以控件实际键盘输入修改有效参数，不替代输入或计算服务。"""
    field = getattr(panel, name)
    assert field.isEnabled(), f"当前有效参数 {name} 不可编辑"
    editor = field.lineEdit()
    QTest.keyClick(editor, Qt.Key_A, Qt.ControlModifier)
    QTest.keyClicks(editor, str(value))
    QTest.keyClick(editor, Qt.Key_Return)
    ui[0].processEvents()
    assert field.value() == pytest.approx(value)


def calculate_by_button(ui, panel, monkeypatch):
    warnings = []
    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
        assert panel.calculate_button.isEnabled()
        QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
        wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert not warnings, warnings
    assert panel._result is not None, panel.messages.toPlainText()
    assert panel._result["status"] == "READY"
    assert panel._result["converged"]
    return copy.deepcopy(panel._result)


def apply_real_stage_dialog(panel, monkeypatch, *, site=False):
    stages = ([{"ratio":1,"height":1,"berm_width":2}, {"ratio":1,"height":None,"berm_width":0}]
              if site else [{"ratio":0,"height":1,"berm_width":1}, {"ratio":0,"height":None,"berm_width":0}])
    def accepted(dialog):
        for table in dialog.tables.values():
            table.setRowCount(2)
            for row, stage in enumerate(stages):
                for column, key in enumerate(("ratio","height","berm_width")):
                    value = stage[key]
                    table.setItem(row,column,QTableWidgetItem("" if value is None else str(value)))
        dialog.accept()  # 使用实际对话框校验、序列化及 Accepted 路径。
        return dialog.result()
    with monkeypatch.context() as patch:
        patch.setattr(IndependentSlopeDialog,"exec",accepted)
        panel.edit_site_grades() if site else panel.edit_linear_grades()


def assert_linear_amount_and_geometry(payload, volume, left, right):
    assert payload["excavation_volume"] == pytest.approx(volume,abs=1e-8)
    assert sum(row["excavation_volume"] for row in payload["segments"]) == pytest.approx(volume)
    assert payload["sections"][0]["area_result"]["excavation_total"] == pytest.approx(volume/10)
    boundary = payload["sections"][0]["excavation_boundary"]
    assert min(x for x,z in boundary) == pytest.approx(left)
    assert max(x for x,z in boundary) == pytest.approx(right)


def capture_parameter_preview(ui,panel,name):
    directory = os.environ.get("INDEPENDENT_UI_SCREENSHOT_DIR")
    if not directory:
        return
    directory = Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    panel.resize(1500,1100)
    panel.show()
    ui[0].processEvents()
    panel.canvas.draw()
    screenshot = directory/(name+".png")
    assert panel.grab().save(str(screenshot))
    assert screenshot.stat().st_size > 10_000


def asset(identity="a1", elevation=8):
    return {"asset_id": identity, "name": f"建筑物 {identity}", "enabled": True, "kind": "culvert",
        "section_type": "rectangular_culvert",
        "section": {"inner_width":2, "inner_height":1, "wall_thickness":.2,
                    "base_thickness":.2, "roof_thickness":.2},
        "construction": {"working_space_left":.5,"working_space_right":.5,"bedding_thickness":.15,
                         "bedding_extension":.2,"excavation_slope_left":0,"excavation_slope_right":0,
                         "target_mode":"restore_terrain"},
        "alignment": {"plan_points":[{"station":0,"x":0,"y":0},{"station":10,"x":10,"y":0}],
            "profile_points":[{"station":0,"elevation":elevation},{"station":10,"elevation":elevation}],
            "elevation_reference":"inner_invert"},
        "original_fields":{"start_water_level":999,"future_source_note":"保留原始来源"}, "geometry_sections":[]}


@pytest.mark.parametrize("mode, volume", [("rectangular_trench",40), ("trapezoidal_channel",70), ("site",156)])
def test_actual_background_calculation_and_view(ui, mesh_file, monkeypatch, mode, volume):
    import 土石方计算.services.independent_project as service
    actual = service.calculate_request
    worker_threads = []
    def recorded(*args, **kwargs):
        worker_threads.append(QThread.currentThread())
        return actual(*args, **kwargs)
    monkeypatch.setattr(service, "calculate_request", recorded)
    panel = ready_panel(ui, mesh_file, mode=mode)
    assert worker_threads and all(thread != panel.thread() for thread in worker_threads)
    assert panel._result["status"] == "READY"
    assert panel._result["excavation_volume"] == pytest.approx(volume)
    assert panel._result["backfill_volume"] is None
    assert panel.export_button.isEnabled()
    assert panel.figure.axes
    assert "挖方" in panel.result_label.text()
    assert "保留原网格" in panel.terrain_label.text()
    panel.resize(1500, 1100)
    panel.show()
    ui[0].processEvents()
    panel.canvas.draw()
    directory = Path(os.environ.get("INDEPENDENT_UI_SCREENSHOT_DIR", mesh_file.parent / "ui_previews"))
    directory.mkdir(parents=True, exist_ok=True)
    screenshot = directory / f"{mode}.png"
    assert panel.grab().save(str(screenshot))
    assert screenshot.stat().st_size > 10_000


def test_layered_grades_and_berms_reach_real_calculator(ui, mesh_file):
    panel = ready_panel(ui, mesh_file)
    panel.linear_grades = {key:[{"ratio":0,"height":1,"berm_width":1},
                               {"ratio":0,"height":None,"berm_width":0}]
                          for key in ("excavation_stages_left","excavation_stages_right")}
    panel.linear_multistage.setChecked(True)
    panel._changed()
    panel.start_calculation()
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert panel._result["excavation_volume"] == pytest.approx(60)
    configure_site(panel)
    panel.site_grades = [{"ratio":1,"height":1,"berm_width":2}, {"ratio":1,"height":None,"berm_width":0}]
    panel.site_multistage.setChecked(True)
    panel.start_calculation()
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert panel._result["excavation_volume"] == pytest.approx(316)


@pytest.mark.parametrize("field,value,volume,left,right", [
    ("bottom_width",4,80,-2,2),
    ("outer_left",1,60,-3,1),
    ("outer_right",1,60,-1,3),
])
def test_rectangular_active_parameter_changes_recompute_actual_volume_and_shape(
        ui,mesh_file,monkeypatch,field,value,volume,left,right):
    panel = ready_panel(ui,mesh_file)
    before = copy.deepcopy(panel._result)
    assert_linear_amount_and_geometry(before,40,-1,1)
    edit_active_number(ui,panel,field,value)
    assert panel._result is None and not panel.export_button.isEnabled()
    after = calculate_by_button(ui,panel,monkeypatch)
    assert after["input_hash"] != before["input_hash"]
    assert_linear_amount_and_geometry(after,volume,left,right)


def test_rectangular_left_and_right_slopes_both_reach_calculation(ui,mesh_file,monkeypatch):
    panel = ready_panel(ui,mesh_file)
    edit_active_number(ui,panel,"outer_left",1)
    first = calculate_by_button(ui,panel,monkeypatch)
    assert_linear_amount_and_geometry(first,60,-3,1)
    edit_active_number(ui,panel,"outer_right",1)
    second = calculate_by_button(ui,panel,monkeypatch)
    assert_linear_amount_and_geometry(second,80,-3,3)
    assert second["input_hash"] != first["input_hash"]


@pytest.mark.parametrize("field,value,volume,left,right,shoulder_height", [
    ("bottom_width",4,110,-3,3,1),
    ("section_height",1.5,77.5,-2.5,2.5,1.5),
    ("inner_left",2,85,-3,2,1),
    ("inner_right",2,85,-2,3,1),
    ("outer_left",1,75,-3,2,1),
    ("outer_right",1,75,-2,3,1),
])
def test_trapezoid_each_parameter_changes_real_area_and_correct_side(
        ui,mesh_file,monkeypatch,field,value,volume,left,right,shoulder_height):
    # D=2,H=1,b=2,mL=mR=1：A=bD+(mL+mR)(HD-H²/2)=7m²。
    # H=1.5时 A=4+2(3-1.125)=7.75m²；外接坡只作用于肩以上余高。
    panel = ready_panel(ui,mesh_file,mode="trapezoidal_channel")
    before = copy.deepcopy(panel._result)
    assert_linear_amount_and_geometry(before,70,-2,2)
    edit_active_number(ui,panel,field,value)
    assert panel._result is None and not panel.export_button.isEnabled()
    after = calculate_by_button(ui,panel,monkeypatch)
    assert after["input_hash"] != before["input_hash"]
    assert_linear_amount_and_geometry(after,volume,left,right)
    design = after["sections"][0]["design_points"]
    assert design[0][1] == pytest.approx(8+shoulder_height)
    assert design[-1][1] == pytest.approx(8+shoulder_height)
    if field == "inner_left":
        assert design[0][0] == -3 and design[-1][0] == 2
    elif field == "inner_right":
        assert design[0][0] == -2 and design[-1][0] == 3
    elif field == "section_height":
        capture_parameter_preview(ui,panel,"trapezoidal_height_changed")


def test_rectangular_inactive_trapezoid_fields_do_not_change_effective_inputs(ui,mesh_file,monkeypatch):
    panel = ready_panel(ui,mesh_file)
    before = copy.deepcopy(panel._result)
    for name,value in (("section_height",1.5),("inner_left",3),("inner_right",2)):
        field = getattr(panel,name)
        assert not field.isEnabled()
        field.setValue(value)  # 仅验证程序恢复/写入灰态字段不污染有效算量。
    after = calculate_by_button(ui,panel,monkeypatch)
    assert after["input_hash"] == before["input_hash"]
    assert_linear_amount_and_geometry(after,40,-1,1)
    panel.section_type.setCurrentIndex(panel.section_type.findData("trapezoidal_channel"))
    assert all(getattr(panel,n).isEnabled() for n in ("section_height","inner_left","inner_right"))


def test_source_switch_uses_visible_parameters_without_losing_imported_asset(ui,mesh_file,monkeypatch):
    panel = ready_panel(ui,mesh_file)
    prepared = asset()
    panel.set_assets([prepared])
    assert panel.section_source.currentData() == "asset"
    assert not panel.manual_parameters.isEnabled()
    from_asset = calculate_by_button(ui,panel,monkeypatch)
    assert from_asset["inputs"]["mode"] == "asset"
    # 槽宽3.8、挖深2.35；扣除外包3.36m²与垫层0.42m²。
    assert from_asset["excavation_volume"] == pytest.approx(89.3)
    assert from_asset["backfill_volume"] == pytest.approx(51.5)
    assert panel.result_table.columnCount() == 8
    assert sum(float(panel.result_table.item(r,4).text()) for r in range(panel.result_table.rowCount())) == pytest.approx(51.5)
    assert all(panel.result_table.item(r,5).text() == "0.000" for r in range(panel.result_table.rowCount()))
    assert "总填方 51.500" in panel.result_label.text()
    assert any(patch.get_label() == "结构周边回填" for patch in panel.figure.axes[0].patches)
    capture_parameter_preview(ui,panel,"asset_source")
    panel.section_source.setCurrentIndex(panel.section_source.findData("manual"))
    assert panel.manual_parameters.isEnabled()
    assert panel._result is None
    edit_active_number(ui,panel,"bottom_width",4)
    manual = calculate_by_button(ui,panel,monkeypatch)
    assert manual["inputs"]["mode"] == "linear"
    assert manual["backfill_volume"] is None
    assert all(panel.result_table.item(r,4).text() == "不适用" for r in range(panel.result_table.rowCount()))
    assert_linear_amount_and_geometry(manual,80,-2,2)
    capture_parameter_preview(ui,panel,"manual_source_after_asset")
    assert panel.asset_combo.count() == 1
    assert panel.asset_combo.itemData(0)["section"] == prepared["section"]
    panel.section_source.setCurrentIndex(panel.section_source.findData("asset"))
    again = calculate_by_button(ui,panel,monkeypatch)
    assert again["excavation_volume"] == pytest.approx(89.3)
    assert again["backfill_volume"] == pytest.approx(51.5)
    assert again["input_hash"] == from_asset["input_hash"]
    assert panel.asset_combo.itemData(0)["original_fields"] == prepared["original_fields"]


def test_real_linear_stage_dialog_and_single_slope_toggle_change_quantities(ui,mesh_file,monkeypatch):
    panel = ready_panel(ui,mesh_file)
    apply_real_stage_dialog(panel,monkeypatch)
    assert panel.linear_multistage.isChecked()
    assert not panel.outer_left.isEnabled() and not panel.outer_right.isEnabled()
    staged = calculate_by_button(ui,panel,monkeypatch)
    assert_linear_amount_and_geometry(staged,60,-2,2)
    capture_parameter_preview(ui,panel,"linear_multistage")
    saved_stages = copy.deepcopy(panel.linear_grades)
    panel.linear_multistage.setChecked(False)
    assert panel.outer_left.isEnabled() and panel.outer_right.isEnabled()
    edit_active_number(ui,panel,"outer_left",.25)
    single = calculate_by_button(ui,panel,monkeypatch)
    assert_linear_amount_and_geometry(single,45,-1.5,1)
    capture_parameter_preview(ui,panel,"linear_single_stage")
    assert single["input_hash"] != staged["input_hash"]
    assert len(single["inputs"]["left_grades"]) == 1
    assert panel.linear_grades == saved_stages
    panel.linear_multistage.setChecked(True)
    again = calculate_by_button(ui,panel,monkeypatch)
    assert_linear_amount_and_geometry(again,60,-2,2)
    assert again["input_hash"] == staged["input_hash"]


@pytest.mark.parametrize("field,value,volume,extent", [
    ("bottom_elevation",6,832/3,6),
    ("site_ratio",.5,93,3.5),
])
def test_site_active_parameters_recompute_real_volume_and_footprint(ui,mesh_file,monkeypatch,field,value,volume,extent):
    from shapely.geometry import shape
    panel = ready_panel(ui,mesh_file,mode="site")
    before = copy.deepcopy(panel._result)
    edit_active_number(ui,panel,field,value)
    after = calculate_by_button(ui,panel,monkeypatch)
    assert after["excavation_volume"] == pytest.approx(volume,abs=1e-7)
    assert after["input_hash"] != before["input_hash"]
    assert shape(after["calculation_boundary"]).bounds == pytest.approx((-extent,-extent,extent,extent))


def test_real_site_stage_dialog_and_single_slope_toggle_change_quantities(ui,mesh_file,monkeypatch):
    panel = ready_panel(ui,mesh_file,mode="site")
    apply_real_stage_dialog(panel,monkeypatch,site=True)
    assert panel.site_multistage.isChecked() and not panel.site_ratio.isEnabled()
    staged = calculate_by_button(ui,panel,monkeypatch)
    assert staged["excavation_volume"] == pytest.approx(316)
    capture_parameter_preview(ui,panel,"site_multistage")
    panel.site_multistage.setChecked(False)
    edit_active_number(ui,panel,"site_ratio",.5)
    single = calculate_by_button(ui,panel,monkeypatch)
    assert single["excavation_volume"] == pytest.approx(93)
    capture_parameter_preview(ui,panel,"site_single_stage")
    assert single["input_hash"] != staged["input_hash"]
    panel.site_multistage.setChecked(True)
    again = calculate_by_button(ui,panel,monkeypatch)
    assert again["excavation_volume"] == pytest.approx(316)
    assert again["input_hash"] == staged["input_hash"]


def test_explicit_saved_source_and_inactive_stage_modes_restore_real_quantities(ui,mesh_file,monkeypatch):
    panel = ready_panel(ui,mesh_file)
    panel.set_assets([asset()])
    panel.section_source.setCurrentIndex(panel.section_source.findData("manual"))
    apply_real_stage_dialog(panel,monkeypatch)
    panel.linear_multistage.setChecked(False)
    edit_active_number(ui,panel,"outer_left",.25)
    expected = calculate_by_button(ui,panel,monkeypatch)
    assert expected["excavation_volume"] == pytest.approx(45)
    saved = panel.to_project_dict()
    other = ui[1]()
    other.from_project_dict(saved)
    assert other.section_source.currentData() == "manual"
    assert not other.linear_multistage.isChecked() and other.linear_grades
    assert other.asset_combo.count() == 1
    assert other.outer_left.isEnabled() and not other.section_height.isEnabled()
    other.load_terrain(mesh_file)
    wait_for(ui[0],lambda:not other.runner.isRunning())
    actual = calculate_by_button(ui,other,monkeypatch)
    assert actual["excavation_volume"] == pytest.approx(45)
    assert actual["input_hash"] == expected["input_hash"]


@pytest.mark.parametrize("mode,expected", [("manual_staged",60),("asset",89.3),("site_staged",316)])
def test_legacy_project_infers_saved_asset_and_stage_source_then_recalculates(ui,mesh_file,monkeypatch,mode,expected):
    panel = ready_panel(ui,mesh_file,mode="site" if mode=="site_staged" else "rectangular_trench")
    if mode == "asset":
        panel.set_assets([asset()])
    else:
        apply_real_stage_dialog(panel,monkeypatch,site=mode=="site_staged")
    legacy = panel.to_project_dict()
    for key in ("source","section_source","use_linear_grades","use_site_grades"):
        legacy.pop(key,None)
    other = ui[1]()
    other.from_project_dict(legacy)
    if mode == "asset":
        assert other.section_source.currentData() == "asset" and not other.manual_parameters.isEnabled()
    elif mode == "manual_staged":
        assert other.linear_multistage.isChecked() and not other.outer_left.isEnabled()
    else:
        assert other.site_multistage.isChecked() and not other.site_ratio.isEnabled()
    other.load_terrain(mesh_file)
    wait_for(ui[0],lambda:not other.runner.isRunning())
    payload = calculate_by_button(ui,other,monkeypatch)
    assert payload["excavation_volume"] == pytest.approx(expected)


@pytest.mark.parametrize("mode", ["rectangular_trench","trapezoidal_channel","asset","linear_staged","site_staged"])
def test_actual_worker_busy_finish_preserves_parameter_scope_disabled_state(ui,mesh_file,monkeypatch,mode):
    import 土石方计算.services.independent_project as service
    panel = ready_panel(ui,mesh_file,mode="site" if mode=="site_staged" else
                        ("trapezoidal_channel" if mode=="trapezoidal_channel" else "rectangular_trench"))
    if mode == "asset":
        panel.set_assets([asset()])
    elif mode.endswith("staged"):
        apply_real_stage_dialog(panel,monkeypatch,site=mode=="site_staged")
    entered,release = threading.Event(),threading.Event()
    ui[2].append(release)
    actual = service.calculate_request
    def delayed(*args,**kwargs):
        entered.set()
        assert release.wait(10)
        return actual(*args,**kwargs)
    monkeypatch.setattr(service,"calculate_request",delayed)
    panel.start_calculation()
    wait_for(ui[0],entered.is_set)
    assert panel.runner.isRunning()
    assert not panel.mode_tabs.isEnabled()
    assert not panel.bottom_width.isEnabled()
    assert not panel.section_source.isEnabled()
    release.set()
    wait_for(ui[0],lambda:not panel.runner.isRunning())
    assert panel._result is not None,panel.messages.toPlainText()
    assert panel.mode_tabs.isEnabled() and panel.section_source.isEnabled()
    if mode == "asset":
        assert not panel.manual_parameters.isEnabled() and not panel.bottom_width.isEnabled()
    elif mode == "linear_staged":
        assert panel.manual_parameters.isEnabled()
        assert not panel.outer_left.isEnabled() and not panel.outer_right.isEnabled()
    elif mode == "site_staged":
        assert not panel.site_ratio.isEnabled()
    else:
        assert panel.manual_parameters.isEnabled() and panel.outer_left.isEnabled()
        assert panel.section_height.isEnabled() == (mode=="trapezoidal_channel")
        assert panel.inner_left.isEnabled() == (mode=="trapezoidal_channel")
        assert panel.inner_right.isEnabled() == (mode=="trapezoidal_channel")


def test_slope_dialog_keeps_last_stage_to_ground_as_json_null(ui):
    stages = [{"ratio":0,"height":1,"berm_width":1},{"ratio":.5,"height":None,"berm_width":0}]
    dialog = IndependentSlopeDialog({"左侧":stages,"右侧":stages})
    try:
        dialog.accept()
        assert dialog.result() == QDialog.Accepted
        assert dialog.stages["左侧"][-1]["height"] is None
        encoded = json.dumps(dialog.stages,allow_nan=False)
        assert "null" in encoded and "Infinity" not in encoded
    finally:
        dialog.deleteLater()


@pytest.mark.parametrize("ratio,height", [("nan","1"),("-1","1"),("1","0"),("1","")])
def test_slope_dialog_rejects_invalid_parameters_before_accepting(ui,monkeypatch,ratio,height):
    dialog = IndependentSlopeDialog({"左侧":[{"ratio":1,"height":1,"berm_width":0},
                                             {"ratio":1,"height":None,"berm_width":0}]})
    messages = []
    monkeypatch.setattr(QMessageBox,"warning",lambda *args:messages.append(args[-1]))
    dialog.tables["左侧"].setItem(0,0,QTableWidgetItem(ratio))
    dialog.tables["左侧"].setItem(0,1,QTableWidgetItem(height))
    try:
        dialog.accept()
        assert dialog.result() != QDialog.Accepted
        assert messages
    finally:
        dialog.deleteLater()


def test_site_holes_survive_inputs_calculation_and_project_roundtrip(ui, mesh_file):
    panel = ready_panel(ui, mesh_file, mode="site")
    panel.site_ratio.setValue(0)
    panel.site_holes = [[[-1,-1],[1,-1],[1,1],[-1,1]]]
    panel._changed()
    panel.start_calculation()
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert panel._result["excavation_volume"] == pytest.approx(36)
    saved = panel.to_project_dict()
    other = ui[1]()
    other.from_project_dict(saved)
    assert other.inputs()["site_holes"] == saved["site_holes"]
    assert not other.export_button.isEnabled()


def test_prepared_asset_parameters_use_actual_construction_backfill(ui, mesh_file):
    app, create, _ = ui
    panel = create()
    configure_line(panel)
    prepared = asset()
    panel.set_assets([prepared])
    panel.load_terrain(mesh_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._result is not None, panel.messages.toPlainText()
    assert panel._result["backfill_volume"] is not None and panel._result["backfill_volume"] > 0
    assert panel._result["surface_fill_volume"] is None
    assert panel._result["inputs"]["asset"]["original_fields"] == prepared["original_fields"]
    assert "周边回填" in panel.result_label.text()


@pytest.mark.parametrize("edit", ["width", "row", "mode", "terrain"])
def test_user_edits_invalidate_result_and_prevent_export(ui, mesh_file, tmp_path, edit):
    panel = ready_panel(ui, mesh_file)
    if edit == "width":
        panel.bottom_width.setValue(3)
    elif edit == "row":
        panel.line_table.setItem(1, 3, QTableWidgetItem("7.5"))
    elif edit == "mode":
        panel.mode_tabs.setCurrentIndex(1)
    else:
        panel.terrain_path.setFocus()
        QTest.keyClicks(panel.terrain_path, "x")
    assert panel._result is None
    assert panel.result_table.rowCount() == 0
    assert not panel.export_button.isEnabled()
    output = tmp_path / "过期结果.json"
    with pytest.raises(ValueError):
        panel.export_to(output)
    assert not output.exists()


def test_export_hash_catches_programmatic_edit_without_signal(ui, mesh_file, tmp_path):
    panel = ready_panel(ui, mesh_file)
    panel.bottom_width.blockSignals(True)
    panel.bottom_width.setValue(3)
    panel.bottom_width.blockSignals(False)
    assert panel._result is not None
    with pytest.raises(ValueError, match="输入已改变"):
        panel.export_to(tmp_path / "不能导出.xlsx")


def test_changed_mesh_file_is_rejected_before_calculation_and_export(ui, mesh_file, tmp_path):
    panel = ready_panel(ui, mesh_file)
    mesh_file.write_text(mesh_file.read_text(encoding="utf-8")+"\n", encoding="utf-8")
    output = tmp_path / "已变地形结果.xlsx"
    panel.export_to(output)
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert not output.exists()
    assert panel._result is None
    assert panel.result_table.rowCount() == 0 and not panel.figure.axes
    assert "地形文件已改变" in panel.messages.toPlainText()
    panel.start_calculation()
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert panel._result is None
    assert "原地形文件已改变" in panel.messages.toPlainText()


def test_save_completes_with_reported_path_and_cannot_be_cancelled_mid_write(ui,mesh_file,tmp_path,monkeypatch):
    import 土石方计算.io.independent_exporter as exporter
    original = exporter.export_result
    entered,release = threading.Event(),threading.Event()
    ui[2].append(release)
    def held_write(*args,**kwargs):
        entered.set()
        assert release.wait(10)
        return original(*args,**kwargs)
    monkeypatch.setattr(exporter,"export_result",held_write)
    panel = ready_panel(ui,mesh_file)
    path = tmp_path / "完整保存.json"
    panel.export_to(path)
    wait_for(ui[0],entered.is_set)
    assert not panel.cancel_button.isEnabled()
    assert not panel.test_only.isEnabled()
    release.set()
    wait_for(ui[0],lambda:not panel.runner.isRunning())
    assert json.loads(path.read_text(encoding="utf-8"))["excavation_volume"] == 40
    assert str(path) in panel.messages.toPlainText()
    assert not panel._saving


def test_incomplete_rows_save_as_editable_text_but_never_calculate(ui, tmp_path, monkeypatch):
    panel = ui[1]()
    panel._set_rows(panel.line_table, [["0","100","", "12.3456"], ["未确定", "", "", ""]])
    panel._set_rows(panel.site_table, [["100", ""], ["", "200"]])
    output = tmp_path / "未完成独立工程.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(output), ""))
    panel.save_project()
    other = ui[1]()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(output), ""))
    other.open_project()
    assert other.to_project_dict()["line_rows"] == panel.to_project_dict()["line_rows"]
    assert other.to_project_dict()["site_rows"] == panel.to_project_dict()["site_rows"]
    with pytest.raises(ValueError, match="缺项"):
        other.inputs()


def test_all_imported_assets_and_current_edited_rows_survive_save(ui):
    panel = ui[1]()
    assets = [asset("a1"), asset("a2",7), asset("a3",6)]
    panel.set_assets(assets)
    panel.asset_combo.setCurrentIndex(1)
    panel.line_table.setItem(1,3,QTableWidgetItem("7.125"))
    saved = panel.to_project_dict()
    other = ui[1]()
    other.from_project_dict(saved)
    assert other.asset_combo.count() == 3
    assert [other.asset_combo.itemData(i)["asset_id"] for i in range(3)] == ["a1","a2","a3"]
    assert other._asset["asset_id"] == "a2"
    assert other.line_table.item(1,3).text() == "7.125"
    assert other.asset_combo.itemData(2)["original_fields"] == assets[2]["original_fields"]


def test_asset_switch_preserves_incomplete_and_edited_line_drafts(ui):
    panel = ui[1]()
    panel.set_assets([asset("a1"),asset("a2",7)])
    panel.line_table.setItem(1,3,QTableWidgetItem("7.125"))
    panel.line_table.setItem(0,2,QTableWidgetItem(""))
    panel.asset_combo.setCurrentIndex(1)
    panel.line_table.setItem(1,3,QTableWidgetItem("6.875"))
    panel.asset_combo.setCurrentIndex(0)
    assert panel.line_table.item(1,3).text() == "7.125"
    assert panel.line_table.item(0,2).text() == ""
    other = ui[1]()
    other.from_project_dict(panel.to_project_dict())
    other.asset_combo.setCurrentIndex(1)
    assert other.line_table.item(1,3).text() == "6.875"
    other.asset_combo.setCurrentIndex(0)
    assert other.line_table.item(0,2).text() == ""
    # 编辑草稿不覆盖原始工程来源。
    assert other.asset_combo.itemData(0)["original_fields"]["start_water_level"] == 999


def test_importing_empty_asset_list_clears_old_asset_and_result(ui,mesh_file):
    panel = ready_panel(ui,mesh_file)
    panel.set_assets([asset()])
    panel.start_calculation()
    wait_for(ui[0],lambda:not panel.runner.isRunning())
    assert panel._result is not None
    panel.set_assets([])
    assert panel.asset_combo.count() == 0
    assert panel._asset is None
    assert panel._result is None
    assert not panel.export_button.isEnabled()


def test_history_restore_requires_terrain_reload_and_fresh_calculation(ui, mesh_file, tmp_path):
    panel = ready_panel(ui, mesh_file)
    other = ui[1]()
    other.from_project_dict(panel.to_project_dict())
    assert other._result is not None
    assert other._tin is None
    assert "历史结果" in other.result_label.text()
    assert not other.export_button.isEnabled()
    with pytest.raises(ValueError):
        other.export_to(tmp_path / "历史不能导出.json")
    other.load_terrain(mesh_file)
    wait_for(ui[0], lambda: not other.runner.isRunning())
    assert other._result is None
    other.start_calculation()
    wait_for(ui[0], lambda: not other.runner.isRunning())
    assert other._result["status"] == "READY"
    assert other.export_button.isEnabled()


@pytest.mark.parametrize("action", ["cancel", "change", "restore"])
def test_cancel_and_late_result_are_isolated_from_current_project(ui, mesh_file, monkeypatch, action):
    import 土石方计算.services.independent_project as service
    app, create, releases = ui
    panel = create()
    configure_line(panel)
    panel.load_terrain(mesh_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    actual = service.calculate_request
    completed, release = threading.Event(), threading.Event()
    releases.append(release)
    def delayed(*args, **kwargs):
        value = actual(*args, **kwargs)
        completed.set()
        assert release.wait(10)
        return value
    monkeypatch.setattr(service,"calculate_request",delayed)
    panel.start_calculation()
    wait_for(app, completed.is_set)
    assert panel.runner.isRunning()
    assert not panel.calculate_button.isEnabled()
    assert panel.cancel_button.isEnabled()
    if action == "cancel":
        panel.runner.cancel()
    elif action == "change":
        panel.bottom_width.setValue(3)
    else:
        panel.from_project_dict({"schema_version":"1.0","line_rows":[[0,0,0,7],[10,10,0,7]]})
    release.set()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._result is None
    assert not panel.export_button.isEnabled()
    if action == "cancel":
        assert "已取消计算" in panel.messages.toPlainText()
    elif action == "change":
        assert panel.bottom_width.value() == 3
    else:
        assert panel.line_table.item(0,3).text() == "7"
        assert panel._tin is None


def test_terrain_loading_feedback_is_immediate_keeps_time_and_acknowledges_cancel(ui, mesh_file, monkeypatch):
    import 土石方计算.io.independent_terrain as terrain_io
    app, create, releases = ui
    panel = create()
    entered, release = threading.Event(), threading.Event()
    releases.append(release)
    original = terrain_io.load_terrain
    def held_read(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return original(*args, **kwargs)
    monkeypatch.setattr(terrain_io, "load_terrain", held_read)
    panel.progress.setValue(100)
    panel.load_terrain(mesh_file)
    assert panel.feedback.active
    assert panel.progress.maximum() == 0
    assert "读取地形" in panel.feedback.state_label.text()
    assert "地形三角网" in panel.feedback.message_label.text()
    wait_for(app, entered.is_set)
    elapsed = panel.feedback.elapsed_label.text()
    wait_for(app, lambda: panel.feedback.elapsed_label.text() != elapsed, timeout=3)
    generation = panel.feedback.generation
    panel._task_progress(generation - 1, "sections", .8, "旧任务进度不得覆盖")
    assert "旧任务" not in panel.feedback.message_label.text()
    QTest.mouseClick(panel.cancel_button, Qt.LeftButton)
    assert "正在取消" in panel.feedback.state_label.text()
    assert not panel.cancel_button.isEnabled()
    release.set()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert not panel.feedback.active
    assert "已取消" in panel.feedback.state_label.text()
    assert panel._tin is None
    finished_message = panel.feedback.message_label.text()
    panel._task_progress(generation, "sections", .9, "终态后迟到的进度")
    assert panel.feedback.message_label.text() == finished_message


def test_calculation_failure_finishes_feedback_and_releases_controls(ui, mesh_file, monkeypatch):
    import 土石方计算.services.independent_project as service
    panel = ready_panel(ui, mesh_file)
    assert panel.progress.value() == 100
    def failure(*args, **kwargs):
        raise ValueError("施工断面无法闭合，请核对边坡参数")
    monkeypatch.setattr(service, "calculate_request", failure)
    panel.start_calculation()
    assert panel.progress.maximum() == 0
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert not panel.feedback.active
    assert "未完成" in panel.feedback.state_label.text()
    assert "无法闭合" in panel.feedback.message_label.text()
    assert panel.progress.value() == 0
    assert panel.calculate_button.isEnabled()
    assert not panel.cancel_button.isEnabled()
    assert panel._result is None


def test_nonconverged_worker_result_never_reports_completed_feedback(ui, mesh_file, monkeypatch):
    import 土石方计算.services.independent_project as service
    panel = ready_panel(ui, mesh_file)
    monkeypatch.setattr(service, "calculate_request", lambda *args, **kwargs:
                        (None, {"status": "FAILED", "converged": False}))
    panel.start_calculation()
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert "未完成" in panel.feedback.state_label.text()
    assert "收敛校核" in panel.feedback.message_label.text()
    assert panel.progress.value() == 0
    assert panel._result is None
    assert not panel.export_button.isEnabled()


@pytest.mark.parametrize("suffix", [".json", ".csv", ".xlsx", ".dxf"])
def test_actual_saved_results_reopen_with_correct_quantities(ui, mesh_file, tmp_path, suffix):
    panel = ready_panel(ui, mesh_file)
    path = tmp_path / ("独立成果"+suffix)
    panel.export_to(path)
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert path.is_file(), panel.messages.toPlainText()
    if suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["excavation_volume"] == 40
        assert payload["input_hash"] == input_hash(payload["inputs"], terrain_identity(payload["terrain"]))
        assert payload["sections"][0]["area_result"]["design_invert_elevation"] == 8
    elif suffix == ".csv":
        with path.open(encoding="utf-8-sig",newline="") as stream:
            rows = list(csv.reader(stream))
        assert ["天然开挖","40.0","m³"] in rows
    elif suffix == ".xlsx":
        from openpyxl import load_workbook
        workbook = load_workbook(path,data_only=True)
        assert workbook["工程量与计算依据"]["B2"].value == 40
        assert workbook["工程量与计算依据"]["B3"].value == "不适用"
        assert workbook["断面面积"]["B2"].value == 4
        workbook.close()
    else:
        import ezdxf
        document = ezdxf.readfile(path)
        assert not document.audit().errors
        assert document.units == 6
        assert len(document.modelspace().query('LWPOLYLINE[layer=="原地面"]')) > 0
        assert len(document.modelspace().query('LWPOLYLINE[layer=="施工开挖"]')) > 0


def test_exported_convergence_evidence_contains_actual_change_and_evaluation_count(mesh_file, tmp_path):
    tin = load_terrain(mesh_file)
    inputs = {"mode":"site", "site_boundary":[[-2,-2],[2,-2],[2,2],[-2,2]],
        "bottom_elevation":7, "site_grades":[{"ratio":1,"height":None,"berm_width":0}]}
    _, payload = calculate_request(tin,inputs)
    output = tmp_path / "基坑评估记录.csv"
    export_result(payload,output)
    with output.open(encoding="utf-8-sig",newline="") as stream:
        rows = list(csv.reader(stream))
    start = next(i for i,row in enumerate(rows) if row and row[0]=="加密轮次")
    last = rows[-1]
    assert int(last[1]) == payload["convergence_history"][-1]["evaluation_count"]
    assert float(last[3]) == pytest.approx(payload["convergence_history"][-1]["successive_change"])


def test_request_binds_detached_inputs_and_terrain_identity(mesh_file):
    tin = load_terrain(mesh_file)
    inputs = {"mode":"site", "site_boundary":[[-2,-2],[2,-2],[2,2],[-2,2]],
        "bottom_elevation":7,"site_grades":[{"ratio":0,"height":None,"berm_width":0}]}
    _, payload = calculate_request(tin,inputs)
    inputs["bottom_elevation"] = 5
    tin.import_report["source_sha256"] = "changed"
    assert payload["inputs"]["bottom_elevation"] == 7
    assert payload["terrain"]["source_sha256"] != "changed"
    assert payload["input_hash"] == input_hash(payload["inputs"],terrain_identity(payload["terrain"]))


def test_loader_rejects_source_changed_during_read(mesh_file, monkeypatch):
    import 土石方计算.io.independent_terrain as loader
    original = loader.validate_mesh
    def replacing_source(points, faces):
        result = original(points, faces)
        mesh_file.write_text(mesh_file.read_text(encoding="utf-8")+"\n", encoding="utf-8")
        return result
    monkeypatch.setattr(loader, "validate_mesh", replacing_source)
    with pytest.raises(ValueError, match="读取期间地形文件已改变"):
        loader.load_terrain(mesh_file)


def test_same_file_different_native_meshes_have_distinct_quantity_identity(tmp_path):
    rhino3dm = pytest.importorskip("rhino3dm")
    from tools.terrain_mesh_reader.reader import HELPER
    if not HELPER.is_file() or os.name != "nt":
        pytest.skip("需要已构建的 Windows 官方地形读取器")
    model = rhino3dm.File3dm()
    model.Settings.ModelUnitSystem = rhino3dm.UnitSystem.Meters
    for elevation in (10, 20):
        mesh = rhino3dm.Mesh()
        for x,y in ((-30,-30),(30,-30),(30,30),(-30,30)):
            mesh.Vertices.Add(x,y,elevation)
        mesh.Faces.AddFace(0,1,2)
        mesh.Faces.AddFace(0,2,3)
        model.Objects.AddMesh(mesh)
    path = tmp_path / "双地形.3dm"
    assert model.Write(str(path), 8)
    with pytest.raises(ValueError, match="mesh count=2"):
        load_terrain(path)
    inputs = {"mode":"site", "site_boundary":[[-2,-2],[2,-2],[2,2],[-2,2]],
        "bottom_elevation":7,"site_grades":[{"ratio":0,"height":None,"berm_width":0}]}
    first = calculate_request(load_terrain(path,mesh_index=0),inputs)[1]
    second = calculate_request(load_terrain(path,mesh_index=1),inputs)[1]
    assert first["excavation_volume"] == 48
    assert second["excavation_volume"] == 208
    assert first["terrain"]["source_sha256"] == second["terrain"]["source_sha256"]
    assert first["terrain"]["mesh_index"] == 0
    assert second["terrain"]["mesh_index"] == 1
    assert first["input_hash"] != second["input_hash"]


def test_mesh_selection_invalidates_loaded_result_and_roundtrips(ui,mesh_file):
    panel = ready_panel(ui,mesh_file)
    panel.mesh_index.setValue(1)
    assert panel._tin is None and panel._result is None
    assert not panel.export_button.isEnabled()
    restored = ui[1]()
    restored.from_project_dict(panel.to_project_dict())
    assert restored.mesh_index.value() == 1


def test_line_declaration_does_not_resolve_conflicting_section_sizes(ui,mesh_file):
    panel = ui[1]()
    conflicting = asset()
    conflicting["section_variation_requires_resolution"] = True
    panel.set_assets([conflicting])
    assert panel.polyline_declared.isChecked()
    assert panel.inputs()["asset"]["section_variation_requires_resolution"] is True
    panel.load_terrain(mesh_file)
    wait_for(ui[0],lambda:not panel.runner.isRunning())
    panel.start_calculation()
    wait_for(ui[0],lambda:not panel.runner.isRunning())
    assert panel._result is None
    assert "断面" in panel.messages.toPlainText()


def test_outer_default_tab_normalization_and_old_workspace_compatibility(ui):
    panel = ui[1](outer=True)
    assert panel.calculation_tabs.currentIndex() == 0
    assert panel.calculation_tabs.tabText(0) == "独立算量"
    panel.independent_panel._set_rows(panel.independent_panel.line_table, [["0","1","", ""], ["", "", "", ""]])
    saved = panel.to_project_dict()
    source = {"version":"2.0", "earthwork_panel":saved, "future_annotation":{"note":"原样"}}
    before = copy.deepcopy(source)
    normalized = ProjectCodec.normalize(source)
    assert source == before
    assert normalized["earthwork_panel"]["independent"] == saved["independent"]
    assert ProjectCodec.normalize(normalized) == normalized
    assert normalized["future_annotation"] == source["future_annotation"]
    panel.from_project_dict({"schema_version":"1.0","assets":[asset()]})
    assert panel.asset_table.rowCount() == 1
    assert panel.independent_panel._asset is None
    assert panel.independent_panel._result is None


@pytest.mark.parametrize("independent", [[], {"schema_version":"9.0"}])
def test_bad_independent_block_is_rejected_before_project_ui_restore(independent):
    with pytest.raises(ProjectFormatError):
        ProjectCodec.normalize({"version":"2.0", "earthwork_panel":{
            "schema_version":"1.0","assets":[],"independent":independent}})


@pytest.mark.parametrize("field,bad_value", [
    ("section_source","unknown"), ("section_source",None), ("section_source",False),
    ("use_linear_grades","false"), ("use_linear_grades",1), ("use_linear_grades",None),
    ("use_site_grades","true"), ("use_site_grades",0), ("use_site_grades",None),
])
def test_invalid_saved_modes_are_rejected_before_existing_ready_state_changes(ui,mesh_file,field,bad_value):
    panel = ready_panel(ui,mesh_file)
    before = copy.deepcopy(panel.to_project_dict())
    tin, result, result_object = panel._tin, panel._result, panel._result_object
    generation = panel.runner.generation
    incoming = copy.deepcopy(before)
    incoming.update({field:bad_value, "line_rows":[[0,0,0,1],[10,10,0,1]],
                     "terrain_path":"不应载入.json", "last_result":None})
    source = {"version":"2.0", "earthwork_panel":{
        "schema_version":"1.0", "assets":[], "independent":incoming}}
    untouched = copy.deepcopy(source)
    with pytest.raises(ProjectFormatError):
        ProjectCodec.normalize(source)
    assert source == untouched
    with pytest.raises(ValueError):
        panel.from_project_dict(incoming)
    assert panel.to_project_dict() == before
    assert panel._tin is tin and panel._result is result and panel._result_object is result_object
    assert panel.runner.generation == generation
    assert panel.export_button.isEnabled()


def test_legacy_selected_asset_without_redundant_asset_field_restores_real_calculation(ui,mesh_file,monkeypatch):
    panel = ready_panel(ui,mesh_file)
    panel.set_assets([asset("a1",8),asset("a2",7)])
    panel.asset_combo.setCurrentIndex(1)
    legacy = panel.to_project_dict()
    legacy["asset"] = None
    for key in ("section_source","use_linear_grades","use_site_grades"):
        legacy.pop(key,None)
    other = ui[1]()
    other.from_project_dict(legacy)
    assert other.asset_combo.currentIndex() == 1
    assert other._asset["asset_id"] == "a2"
    assert other.section_source.currentData() == "asset"
    assert not other.manual_parameters.isEnabled()
    assert other.line_table.item(0,3).text() == "7"
    other.load_terrain(mesh_file)
    wait_for(ui[0],lambda:not other.runner.isRunning())
    payload = calculate_by_button(ui,other,monkeypatch)
    # 基底 = 管内底7 - 底板0.2 - 垫层0.15；开挖宽3.8，深3.35。
    assert payload["excavation_volume"] == pytest.approx(127.3)
    assert payload["backfill_volume"] == pytest.approx(89.5)
    assert payload["inputs"]["asset"]["asset_id"] == "a2"
    assert other.asset_combo.count() == 2


@pytest.mark.parametrize("status, converged", [("STALE",True),("READY",False),("CANCELLED",False)])
def test_exporter_rejects_nonready_results_without_creating_files(tmp_path,status,converged):
    path = tmp_path / "不得创建.json"
    with pytest.raises(ValueError):
        export_result({"status":status,"converged":converged},path)
    assert not path.exists()
