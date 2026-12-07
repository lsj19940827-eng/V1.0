"""Real Qt section-workbench flows, actual terrain/calculation and saved records."""
from copy import deepcopy
import json
import math
import os
import shutil
from pathlib import Path
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFont,QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QLabel,QApplication,QDialog,QPushButton,QMessageBox,QFileDialog,
    QTableWidget,QComboBox,QDialogButtonBox,QCheckBox)

from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.design_profiles import normalize_design_profile,evaluate_profile,clip_alignment


def wait_for(app,predicate,timeout=15):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        app.processEvents()
        if predicate():app.processEvents();return
        time.sleep(.005)
    assert predicate(),"Qt task did not finish in time"


def inputs(pipe=False):
    alignment=NetworkAlignment([{"kind":"line","station_start":100.,"station_end":110.,"length":10.,
        "start_xy":[0.,0.],"end_xy":[10.,0.],"tangent_angle":0.}],[],start_station=100.)
    asset={"asset_id":"A","name":"渠道A","kind":"pressure_pipe" if pipe else "open_channel",
           "section_type":"circular_siphon" if pipe else "rectangular_channel","station_start":100.,"station_end":110.,
           "section":{"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"pipe_count":1,"pipe_spacing":0.,
                      "material":"steel","pipes":[{"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1}]} if pipe else
                     {"inner_width":2.,"inner_height":1.,"wall_thickness_left":.15,"wall_thickness_right":.15,"base_thickness":.15},
           "construction":{"bedding_thickness":.1,"bedding_extension":.1,"working_space_left":.2,"working_space_right":.2,
             "excavation_slope_left":1.,"excavation_slope_right":1.,"bank_top_width_left":.3,"bank_top_width_right":.3,
             "bank_slope_left":1.5,"bank_slope_right":1.5,"target_mode":"restore_terrain" if pipe else "union_terrain",
             "installation_mode":"buried","excavation_base_mode":"flat","burial_mode":"actual_axis"},
           "workbench_geometry":True,"design_profile":normalize_design_profile([{"station":100.,"elevation":8.},{"station":110.,"elevation":8.}],reference="pipe_axis" if pipe else "inner_invert")}
    return {"networks":[{"schema_version":"1.0","network_id":"N","name":"N","alignment":alignment,"assets":[asset]}],
            "pits":[],"excluded":[],"diagnostics":[]}


def click_design_import(panel):
    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    wait_for(QApplication.instance(), lambda: not panel.runner.isRunning())


@pytest.fixture
def ui(monkeypatch, tmp_path):
    from app_渠系计算前端.earthwork import workbench_panel

    monkeypatch.setattr(workbench_panel, "default_delivery_root", lambda: tmp_path / "工作台成果")
    app=QApplication.instance() or QApplication([])
    font=Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts/msyh.ttc"
    if font.is_file() and "Microsoft YaHei" not in QFontDatabase.families():QFontDatabase.addApplicationFont(str(font))
    if "Microsoft YaHei" in QFontDatabase.families():app.setFont(QFont("Microsoft YaHei",9))
    panels=[];releases=[];warnings=[]
    monkeypatch.setattr(QMessageBox,"warning",lambda *a:warnings.append(a[-1]))
    from qfluentwidgets import InfoBar
    monkeypatch.setattr(InfoBar, "warning", lambda title, content, **kwargs: warnings.append(content))
    monkeypatch.setattr(workbench_panel, "fluent_info", lambda parent, title, message: warnings.append(message))
    # A navigation test that leaves a draft must explicitly choose to apply or discard it.
    monkeypatch.setattr(SectionWorkbenchPanel, "_draft_leave_decision", lambda self: "stay")
    def create(**kw):
        panel=SectionWorkbenchPanel(**kw);panels.append(panel);return panel
    yield app,create,releases,warnings
    for event in releases:event.set()
    for panel in panels:
        panel.shutdown();assert panel.runner.wait(5000)
        if hasattr(panel,"terrain_display_runner"):assert panel.terrain_display_runner.wait(5000)
        assert panel.map_terrain_runner.wait(5000)
        assert panel.coverage_runner.wait(5000)
        panel.close();panel.deleteLater()
    app.processEvents()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture
def terrain_file(tmp_path):
    path=tmp_path/"terrain.npz"
    points=np.array([[-30.,-30.,10.],[30.,-30.,10.],[30.,30.,10.],[-30.,30.,10.]])
    with path.open("wb") as stream:np.savez(stream,points=points,triangles=np.array([[0,1,2],[0,2,3]]))
    return path


def ready(ui,terrain_file):
    app,create,_,warnings=ui
    panel=create()
    panel._inputs=inputs();panel._refresh_assets();panel.load_terrain_path(terrain_file)
    wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._tin is not None, panel.messages.toPlainText()
    QTest.mouseClick(panel.calculate_button,Qt.LeftButton)
    wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._valid and panel._result is not None,panel.messages.toPlainText()
    assert not warnings
    return panel


def test_main_factory_instantiates_section_workbench(ui):
    from app_渠系计算前端.app import _create_earthwork_panel
    panel=_create_earthwork_panel(project_provider=lambda:{},session_provider=lambda:None)
    try:
        assert isinstance(panel,SectionWorkbenchPanel)
    finally:panel.shutdown();panel.deleteLater()


def test_real_import_button_reads_source_snapshot_into_editable_rows(ui):
    app,create,_,warnings=ui
    snapshot={"water_profile_panel":{"calculated_nodes":[{"structure_type":"明渠-矩形","name":"A","x":x,"y":0.,
        "station_MC":100+x,"structure_height":1.,"bottom_elevation":8.,"top_elevation":9.,"section_params":{"B":2.}}
        for x in (0.,10.)]}}
    panel=create(project_provider=lambda:snapshot)
    QTest.mouseClick(panel.import_button,Qt.LeftButton);wait_for(app, lambda: not panel.runner.isRunning())
    assert panel.table.rowCount()==1
    asset=panel._all_assets()[0][1]
    assert asset["section"]["inner_width"]==2. and asset["section"]["inner_height"]==1.
    assert asset["original_fields"]["records"]==snapshot["water_profile_panel"]["calculated_nodes"]
    assert asset["construction"]["working_space_left"]==.5
    assert asset["parameter_sources"]["construction.working_space_left"].startswith("施工参数假定")
    assert asset["parameter_sources"]["section.base_thickness"].startswith("施工参数假定")
    assert evaluate_profile(asset,105.)==(8.,0.)
    assert not warnings


def test_direct_parameter_editor_applies_only_requested_segment_and_keeps_design(ui,monkeypatch):
    app,create,_,warnings=ui
    panel=create();panel._inputs=inputs();panel._refresh_assets()
    original=deepcopy(panel._all_assets()[0][1])
    def edit(dialog):
        assert isinstance(dialog,AssetParameterDialog)
        dialog.fields["section.base_thickness"].setText("0.35")
        dialog.start.setText("102");dialog.end.setText("108")
        dialog.accept();return dialog.result()
    monkeypatch.setattr(AssetParameterDialog,"exec",edit)
    assert panel._guard(panel.edit_parameters);app.processEvents()
    rows=panel._inputs["networks"][0]["assets"]
    assert [(a["station_start"],a["station_end"]) for a in rows]==[(100.,102.),(102.,108.),(108.,110.)]
    assert [a["section"]["base_thickness"] for a in rows]==[.15,.35,.15]
    assert all(a["design_profile"]==original["design_profile"] for a in rows)
    assert not warnings


def test_cover_preview_real_background_and_accept_applies_only_selected_pipe_segment(ui,terrain_file,monkeypatch):
    from app_渠系计算前端.earthwork.pipe_preview_chart import PipePreviewChart

    app,create,_,warnings=ui
    panel=create();panel._inputs=inputs(pipe=True)
    asset=panel._inputs["networks"][0]["assets"][0];asset["station_start"],asset["station_end"]=102.,108.
    asset["construction"].update(burial_mode="cover_depth",cover_depth=3.)
    original=deepcopy(asset["design_profile"])
    panel._refresh_assets();panel.load_terrain_path(terrain_file);wait_for(app,lambda:not panel.runner.isRunning())
    def accept_preview(dialog):
        chart = dialog.findChild(PipePreviewChart)
        chart.resize(800, 450)
        assert chart.vertical_exaggeration == pytest.approx(5.)
        assert chart._design_styles == [("", "管道中心轴线")]
        axis, = chart._design
        assert (axis[0].x(), axis[-1].x()) == pytest.approx((102., 108.))
        assert all(point.y() == pytest.approx(6.39) for point in axis)
        ground, = chart._ground
        assert (ground[0].x(), ground[-1].x()) == pytest.approx((102., 108.))
        assert all(point.y() == pytest.approx(10.) for point in ground)
        assert {point.x() for point in axis} <= {point.x() for point in ground}
        return QDialog.Accepted

    monkeypatch.setattr(QDialog, "exec", accept_preview)
    panel.generate_cover();wait_for(app,lambda:not panel.runner.isRunning())
    assert asset["cover_preview_confirmed"],panel.messages.toPlainText()
    assert asset["design_profile"]["station_start"]==102.
    assert asset["design_profile"]["station_end"]==108.
    assert asset["design_profile"]["reference"]=="pipe_axis"
    axis_elevation,_=evaluate_profile(asset,105.)
    actual_cover=asset["axis_cover_samples"][0]["pipes"][0]["actual_cover"]
    assert actual_cover>=3.  # The engineering profile includes a 0.01 m allowance.
    assert axis_elevation+asset["section"]["outer_diameter"]/2+actual_cover==pytest.approx(10.)
    assert asset["original_design_profile"]==original
    assert not warnings


def test_cover_preview_compares_ground_above_bores_and_breaks_at_unmeasured_stations(ui, tmp_path, monkeypatch):
    from app_渠系计算前端.earthwork.pipe_preview_chart import PipePreviewChart
    from app_渠系计算前端.earthwork.pipe_profile_mapping import profile_key
    from test_pipe_construction_objects import _three_pressure_runs

    app, create, _, warnings = ui
    panel = create()
    project = _three_pressure_runs()
    panel._inputs = project
    section = inputs(pipe=True)["networks"][0]["assets"][0]["section"]
    candidates = {}
    for owner in project["networks"]:
        for asset in owner["assets"]:
            asset["section"] = deepcopy(section)
            asset["construction"].update(burial_mode="cover_depth", cover_depth=2.5)
            candidates[profile_key(owner, asset)] = asset
    for bore in project["excluded"]:
        bore["trenchless_route_profile"] = normalize_design_profile(
            [(bore["station_start"], 6.), (bore["station_end"], 6.)], reference="pipe_axis")

    terrain = tmp_path / "bore-ground.npz"
    points = [(x, y, 10.) for x in (-1., 14., 16., 51.) for y in (-2., 2.)]
    np.savez(terrain, points=points, triangles=[(0, 2, 3), (0, 3, 1), (4, 6, 7), (4, 7, 5)])
    panel._refresh_assets()
    panel.load_terrain_path(terrain)
    wait_for(app, lambda: not panel.runner.isRunning())
    viewed = []

    def inspect_preview(dialog):
        chart = dialog.findChild(PipePreviewChart)
        chart.resize(800, 450)
        assert chart.effective_vertical_exaggeration == pytest.approx(5.)
        assert set(chart._design_styles) == {("", "管道中心轴线")}
        bore, = [run for run in chart._design if run[0].x() == 10.]
        assert (bore[0].y(), bore[-1].x(), bore[-1].y()) == (6., 20., 6.)
        left, right = chart._ground
        assert 13. < left[-1].x() <= 14.
        assert 16. <= right[0].x() < 17.
        assert all(point.y() == pytest.approx(10.) for run in chart._ground for point in run)
        viewed.append(True)
        return QDialog.Rejected

    monkeypatch.setattr(QDialog, "exec", inspect_preview)
    panel.generate_cover(source_inputs=project, candidates=candidates)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert viewed and not warnings, panel.messages.toPlainText()


def test_all_actual_result_sections_are_browsable_and_saved_history_reopens(ui,terrain_file):
    app,create,_,_=ui
    panel=ready(ui,terrain_file)
    assert len(panel._records)==len(panel._result["sections"])
    assert panel.slider.maximum()==len(panel._records)-1
    panel.slider.setValue(panel.slider.maximum());app.processEvents()
    station=panel._records[-1]["station"]
    assert panel.station_spin.value()==station
    saved=panel.to_project_dict();reopened=create();reopened.from_project_dict(json.loads(json.dumps(saved)))
    assert reopened._result==json.loads(json.dumps(panel._result))
    assert reopened.project_id==panel.project_id
    assert reopened.slider.value()==panel.slider.value()
    assert reopened._valid and reopened.file_delivery_button.isEnabled()
    assert reopened.file_delivery_button.text() == "打开成果目录"
    panel.step.setValue(panel.step.value()+1);app.processEvents()
    assert panel._result==saved["last_result"] and not panel._valid
    stale=create();stale.from_project_dict(panel.to_project_dict())
    assert not stale._valid and stale.file_delivery_button.isEnabled()
    assert stale.file_delivery_button.text() == "打开上次成果目录"
    assert stale._result==saved["last_result"]


@pytest.mark.parametrize("changed_inputs", [False, True])
def test_cancel_recalculation_preserves_previous_result_and_its_validity(ui,terrain_file,monkeypatch,changed_inputs):
    from 土石方计算.services import workbench_calculator as core
    app,_,releases,_=ui
    panel=ready(ui,terrain_file);old=deepcopy(panel._result)
    if changed_inputs:
        panel.step.setValue(panel.step.value()+1)
    old_directory=panel.last_delivery_path
    gate=threading.Event();entered=threading.Event();releases.append(gate)
    actual=core.calculate_workbench
    def blocked(*args,**kw):
        entered.set();gate.wait(5)
        return actual(*args,**kw)
    monkeypatch.setattr(core,"calculate_workbench",blocked)
    QTest.mouseClick(panel.calculate_button,Qt.LeftButton)
    wait_for(app,entered.is_set)
    assert panel.cancel_button.isEnabled() and not panel.import_button.isEnabled()
    QTest.mouseClick(panel.cancel_button,Qt.LeftButton);gate.set();wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._result==old and panel._valid == (not changed_inputs)
    assert panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == ("打开上次成果目录" if changed_inputs else "打开成果目录")
    assert panel.last_delivery_path == old_directory
    assert "已取消" in panel.messages.toPlainText()


def test_main_design_change_during_calculation_cannot_publish_current_result(ui,terrain_file,monkeypatch):
    from 土石方计算.services import workbench_calculator as core
    from app_渠系计算前端.earthwork.workbench_panel import source_hash
    app,_,releases,_=ui
    panel=ready(ui,terrain_file)
    snapshot={"water_profile_panel":{"calculated_nodes":[{"bottom_elevation":8.}]}}
    panel._project_provider=lambda:snapshot;panel._source_hash=source_hash(snapshot)
    gate=threading.Event();entered=threading.Event();releases.append(gate)
    actual=core.calculate_workbench
    def blocked(*args,**kw):
        entered.set();gate.wait(5);return actual(*args,**kw)
    monkeypatch.setattr(core,"calculate_workbench",blocked)
    QTest.mouseClick(panel.calculate_button,Qt.LeftButton);wait_for(app,entered.is_set)
    snapshot["water_profile_panel"]["calculated_nodes"][0]["bottom_elevation"]=9.
    gate.set();wait_for(app,lambda:not panel.runner.isRunning())
    assert not panel._valid,"late result used an outdated main-program design snapshot"
    assert panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "打开上次成果目录"


def test_terrain_changed_on_disk_makes_previous_quantities_historical(ui, terrain_file):
    app, _, _, _ = ui
    panel = ready(ui, terrain_file)
    previous = panel._result
    with np.load(terrain_file) as ground:
        points, faces = ground["points"].copy(), ground["triangles"].copy()
    points[:, 2] += 1.
    np.savez(terrain_file, points=points, triangles=faces)

    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._result is previous and not panel._valid
    assert panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "打开上次成果目录"
    assert "重新导入" in panel.feedback.message_label.text()


def test_failed_view_only_section_does_not_invalidate_unchanged_quantity_result(ui,terrain_file,monkeypatch):
    from 土石方计算.services import workbench_calculator as core
    app,_,_,_=ui
    panel=ready(ui,terrain_file);original=deepcopy(panel._result)
    def fail(*_a,**_kw):raise ValueError("查看断面缺测，原量表输入没有改变")
    monkeypatch.setattr(core,"query_workbench_section",fail)
    panel.station_spin.setValue(105.123)
    QTest.mouseClick(panel.query_button,Qt.LeftButton);wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._result==original
    assert panel._valid and panel.file_delivery_button.isEnabled(), "view-only failure discarded valid saved quantities"
    assert panel.file_delivery_button.text() == "打开成果目录"


def test_clip_alignment_preserves_source_chainage_and_actual_arc_positions():
    length=5*math.pi
    alignment=NetworkAlignment([{"kind":"arc","station_start":100.,"station_end":100.+length,"length":length,
        "center_xy":[0.,0.],"radius":10.,"start_angle":0.,"sweep_angle":math.pi/2,
        "start_xy":[10.,0.],"end_xy":[0.,10.]}],[],start_station=100.)
    cropped=clip_alignment(alignment,103.,109.)
    assert cropped.start_station==103. and cropped.end_station==109.
    assert cropped.elements[0]["kind"]=="arc" and cropped.elements[0]["radius"]==10.
    assert cropped.get_xy_at_station(107.)==pytest.approx(alignment.get_xy_at_station(107.))


def test_actual_saved_project_relocates_then_browses_and_exports_dxf_without_recompute(ui,terrain_file,tmp_path,monkeypatch):
    import ezdxf
    from app_渠系计算前端.earthwork.project_resources import prepare_project_resources,_hash_file
    from app_渠系计算前端.project_codec import ProjectCodec
    from 土石方计算.services import workbench_calculator as core
    app,create,_,_=ui
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path/"runtime-cache"))
    panel=ready(ui,terrain_file)
    # This existing NPZ is also a genuine, byte-identical portable TIN cache.
    for identity in (panel._terrain_identity,panel._result["terrain"]):
        identity.update(cache_path=str(terrain_file),cache_sha256=_hash_file(terrain_file))
    original=json.loads(json.dumps(panel._result));old=tmp_path/"old-project";old.mkdir()
    path=old/"真实断面工程.qxproj"
    saved=prepare_project_resources({"version":"2.0","earthwork_panel":panel.to_project_dict()},path)
    path.write_text(json.dumps(saved,ensure_ascii=False),encoding="utf8")
    moved=tmp_path/"moved-project";shutil.copytree(old,moved);terrain_file.unlink()
    restored=ProjectCodec.read(moved/path.name)["earthwork_panel"]
    assert Path(restored["terrain"]["path"]).suffix==".npz"
    assert _hash_file(restored["terrain"]["cache_path"])==restored["terrain"]["cache_sha256"]
    monkeypatch.setattr(core,"calculate_workbench",lambda *_a,**_kw:pytest.fail("saved result was recomputed"))
    reopened=create();reopened.from_project_dict(restored)
    assert reopened._valid and reopened._tin is None
    assert reopened._result["sections"]==original["sections"]
    assert reopened._result["excavation_volume"]==original["excavation_volume"]
    reopened.slider.setValue(reopened.slider.maximum());app.processEvents()
    assert len(reopened._records)==len(original["sections"])
    target=moved/"搬移后断面.dxf"
    reopened._drawing_options["all_sections"]=True
    reopened.export_to(target);wait_for(app,lambda:not reopened.runner.isRunning())
    assert target.is_file(),reopened.messages.toPlainText()
    assert not ezdxf.readfile(target).audit().errors
    audit=json.loads(target.with_suffix('.dxf.audit.json').read_text(encoding="utf8"))
    assert audit["input_hash"]==original["input_hash"]
    assert audit["terrain_sha256"]==original["terrain"]["source_sha256"]


def import_profile_file(button):
    QTest.mouseClick(button, Qt.LeftButton)
    wait_for(QApplication.instance(), button.isEnabled)
    return button.window().findChild(QLabel, "profileImportStatus").text()


def confirm_profile(button):
    from app_渠系计算前端.task_runner import TaskRunner
    reader = button.window().findChild(TaskRunner)
    QTest.mouseClick(button, Qt.LeftButton)
    wait_for(QApplication.instance(), lambda: not reader.isRunning())


def profile_controls(dialog):
    table=dialog.findChild(QTableWidget)
    reference=dialog.findChild(QComboBox)
    load=dialog.findChild(QPushButton,"profileImportFile")
    confirm=dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok)
    return table,reference,load,confirm


@pytest.mark.parametrize("contents,line_number",[
    ("station,elevation\n100,8\n105,broken\n110,8\n",3),
    ("100,8\n\n110,8\n",2),
    ("100,8\n105,nan\n110,8\n",2),
    ("100,8\n100,9\n110,8\n",2),
    ("100,8\n105,9,unexpected\n110,8\n",2),
    ("100,8\n105,9,\n110,8\n",2),
])
def test_profile_csv_rejects_bad_rows_without_skipping_or_replacing_source(ui,tmp_path,monkeypatch,contents,line_number):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs();panel._refresh_assets()
    asset=panel._all_assets()[0][1];original=deepcopy(asset)
    source=tmp_path/"bad.csv";source.write_text(contents,encoding="utf8")
    monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *_a,**_kw:(str(source),""))
    def interact(dialog):
        table,_,load,_=profile_controls(dialog)
        before=[[table.item(i,j).text() for j in (0,1)] for i in range(table.rowCount())]
        assert f"第{line_number}行" in import_profile_file(load)
        assert [[table.item(i,j).text() for j in (0,1)] for i in range(table.rowCount())]==before
        return QDialog.Rejected
    monkeypatch.setattr(QDialog,"exec",interact)
    panel.import_profile()
    assert asset==original


@pytest.mark.parametrize("suffix",[".csv",".json"])
def test_imported_linear_profile_uses_subsequent_control_edits_and_current_reference(ui,tmp_path,monkeypatch,suffix):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=True)
    asset=panel._inputs["networks"][0]["assets"][0]
    asset.update(kind="pipe",section_type="circular_culvert",axis_cover_samples=[{"old_preview":True}])
    panel._refresh_assets()
    source=tmp_path/("profile"+suffix)
    if suffix==".csv":source.write_text("桩号(m),高程(m)\n100,8\n110,8\n",encoding="utf8")
    else:source.write_text(json.dumps(normalize_design_profile([{"station":100.,"elevation":8.},{"station":110.,"elevation":8.}],reference="pipe_axis")),encoding="utf8")
    monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *_a,**_kw:(str(source),""))
    def interact(dialog):
        table,reference,load,confirm=profile_controls(dialog)
        import_profile_file(load);app.processEvents()
        table.item(0,1).setText("9")
        reference.setCurrentIndex(reference.findData("common_outer_bottom"))
        confirm_profile(confirm);return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact)
    panel.import_profile()
    assert evaluate_profile(asset,105.)==pytest.approx((8.5,-.1))
    assert asset["design_profile"]["reference"]=="common_outer_bottom"
    assert asset["profile_points"][0]["elevation"]==9.
    assert asset["alignment"]["elevation_reference"]=="common_outer_bottom"
    assert asset["profile_source_file"]["control_values_edited"]
    assert panel._inputs["input_files"][0]["path"]==str(source.resolve())
    assert "axis_cover_samples" not in asset
    assert not warnings


def arc_profile():
    return normalize_design_profile({"reference":"pipe_axis","elements":[{"kind":"arc",
        "station_start":100.,"station_end":110.,"center_station":100.,"center_elevation":20.,"radius":20.,"branch":-1}]})


def test_unchanged_true_arc_is_preserved_and_table_comes_from_current_geometry(ui,monkeypatch):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=True);panel._refresh_assets()
    asset=panel._all_assets()[0][1];asset["design_profile"]=arc_profile()
    asset["profile_points"]=[{"station":100.,"elevation":999.},{"station":110.,"elevation":999.}]
    def interact(dialog):
        table,reference,_,confirm=profile_controls(dialog)
        assert float(table.item(0,1).text())==0.
        assert float(table.item(1,1).text())==pytest.approx(20-math.sqrt(300))
        reference.setCurrentIndex(reference.findData("common_outer_bottom"))
        confirm_profile(confirm);return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact)
    panel.import_profile()
    assert asset["design_profile"]["elements"][0]["kind"]=="arc"
    assert asset["design_profile"]["reference"]=="common_outer_bottom"
    assert evaluate_profile(asset,105.)[0]==pytest.approx(20-math.sqrt(375))
    assert not warnings


@pytest.mark.parametrize("explicit_replace",[False,True])
def test_edited_arc_never_silently_uses_cached_curve_or_chord(ui,monkeypatch,explicit_replace):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=True);panel._refresh_assets()
    asset=panel._all_assets()[0][1];asset["design_profile"]=arc_profile();before=deepcopy(asset)
    def interact(dialog):
        table,_,_,confirm=profile_controls(dialog)
        table.item(0,1).setText("1")
        dialog.findChild(QCheckBox).setChecked(explicit_replace)
        confirm_profile(confirm);app.processEvents();return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact)
    panel.import_profile()
    if explicit_replace:
        assert asset["design_profile"]["elements"][0]["kind"]=="line"
        assert evaluate_profile(asset,100.)[0]==1.
        assert asset["original_design_profile"]==before["design_profile"]
        assert not warnings
    else:
        assert asset==before
        assert warnings and "原圆弧不能继续沿用" in warnings[-1]


def test_partial_profile_cannot_be_extended_to_missing_segment(ui,monkeypatch):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs();panel._refresh_assets()
    asset=panel._all_assets()[0][1];before=deepcopy(asset)
    def interact(dialog):
        table,_,_,confirm=profile_controls(dialog)
        table.item(1,0).setText("106")
        confirm_profile(confirm);app.processEvents();return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact)
    panel.import_profile()
    assert asset==before
    assert warnings and "禁止外推" in warnings[-1]


def test_profile_source_changing_while_editor_is_open_prevents_apply(ui,tmp_path,monkeypatch):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs();panel._refresh_assets()
    asset=panel._all_assets()[0][1];before=deepcopy(asset)
    source=tmp_path/"profile.csv";source.write_text("100,8\n110,8\n",encoding="utf8")
    monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *_a,**_kw:(str(source),""))
    def interact(dialog):
        _,_,load,confirm=profile_controls(dialog)
        import_profile_file(load)
        source.write_text("100,9\n110,9\n",encoding="utf8")
        confirm_profile(confirm);app.processEvents();return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact)
    panel.import_profile()
    assert asset==before
    assert warnings and "源文件已改变" in warnings[-1]


def test_profile_json_missing_middle_is_rejected_before_replacing_controls(ui,tmp_path,monkeypatch):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs();panel._refresh_assets()
    asset=panel._all_assets()[0][1];before=deepcopy(asset)
    source=tmp_path/"gap.json";source.write_text(json.dumps({"elements":[
        {"kind":"line","station_start":100.,"station_end":103.,"z_start":8.,"slope":0.},
        {"kind":"line","station_start":107.,"station_end":110.,"z_start":8.,"slope":0.}]}),encoding="utf8")
    monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *_a,**_kw:(str(source),""))
    def interact(dialog):
        table,_,load,_=profile_controls(dialog)
        old=[[table.item(i,j).text() for j in (0,1)] for i in range(table.rowCount())]
        assert "缺段" in import_profile_file(load)
        assert [[table.item(i,j).text() for j in (0,1)] for i in range(table.rowCount())]==old
        return QDialog.Rejected
    monkeypatch.setattr(QDialog,"exec",interact);panel.import_profile()
    assert asset == before


def test_profile_dxf_bulge_import_keeps_true_arc(ui,tmp_path,monkeypatch):
    import ezdxf
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=True);panel._refresh_assets()
    asset=panel._all_assets()[0][1]
    source=tmp_path/"vertical-arc.dxf";doc=ezdxf.new();doc.header["$INSUNITS"]=6
    doc.modelspace().add_lwpolyline([(100.,0.,math.tan(math.pi/24)),(110.,20-math.sqrt(300),0.)],format="xyb");doc.saveas(source)
    monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *_a,**_kw:(str(source),""))
    def interact(dialog):
        _,_,load,confirm=profile_controls(dialog);import_profile_file(load)
        confirm_profile(confirm);return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact);panel.import_profile()
    assert asset["design_profile"]["elements"][0]["kind"]=="arc"
    assert evaluate_profile(asset,105.)[0]==pytest.approx(20-math.sqrt(375))
    assert not warnings


def test_unknown_profile_reference_is_preserved_until_explicitly_resolved(ui,monkeypatch):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=True);panel._refresh_assets()
    asset=panel._all_assets()[0][1];asset["design_profile"]["reference"]="unknown_source_datum";before=deepcopy(asset)
    def interact(dialog):
        _,reference,_,confirm=profile_controls(dialog)
        assert reference.currentData()=="unknown_source_datum"
        confirm_profile(confirm);return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact);panel.import_profile()
    assert asset==before and warnings and "未识别" in warnings[-1]


def test_imported_json_explicit_reference_is_preserved_in_visible_editor(ui,tmp_path,monkeypatch):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=True);panel._refresh_assets()
    source=tmp_path/"common-bottom.json"
    source.write_text(json.dumps(normalize_design_profile([{"station":100.,"elevation":7.},{"station":110.,"elevation":7.}],reference="common_outer_bottom")),encoding="utf8")
    monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *_a,**_kw:(str(source),""))
    def interact(dialog):
        _,reference,load,confirm=profile_controls(dialog)
        assert reference.currentData()=="pipe_axis"
        import_profile_file(load)
        assert reference.currentData()=="common_outer_bottom"
        confirm_profile(confirm);return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact);panel.import_profile()
    assert panel._all_assets()[0][1]["design_profile"]["reference"]=="common_outer_bottom"
    assert not warnings


@pytest.mark.parametrize("kind",["closed","three_dimensional"])
def test_profile_dxf_rejects_closed_or_ambiguous_3d_axes(ui,tmp_path,monkeypatch,kind):
    import ezdxf
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=True);panel._refresh_assets()
    asset=panel._all_assets()[0][1];before=deepcopy(asset)
    source=tmp_path/"ambiguous.dxf";doc=ezdxf.new();doc.header["$INSUNITS"]=6
    if kind=="closed":doc.modelspace().add_lwpolyline([(100.,8.),(110.,8.)],close=True)
    else:doc.modelspace().add_polyline3d([(100.,8.,50.),(110.,8.,70.)])
    doc.saveas(source)
    monkeypatch.setattr(QFileDialog,"getOpenFileName",lambda *_a,**_kw:(str(source),""))
    def interact(dialog):
        _,_,load,_=profile_controls(dialog)
        assert ("不能闭合" if kind=="closed" else "不能忽略三维坐标") in import_profile_file(load)
        return QDialog.Rejected
    monkeypatch.setattr(QDialog,"exec",interact);panel.import_profile()
    assert asset == before


def test_round_culvert_profile_editor_keeps_actual_inner_invert_and_converts_axis_only_for_geometry(ui,monkeypatch):
    from 土石方计算.services.design_profiles import evaluate_pipe_axis
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=True)
    asset=panel._all_assets()[0][1];asset.update(kind="culvert",section_type="circular_culvert")
    asset["design_profile"]=normalize_design_profile([{"station":100.,"elevation":8.},{"station":110.,"elevation":8.}],reference="inner_invert")
    original=deepcopy(asset["design_profile"]);panel._refresh_assets()
    panel.resize(1440, 1050)
    panel.show()
    panel._open_section_preparation_item("N", "A")
    app.processEvents()
    assert panel.other_profile_button.isVisible() and panel.other_profile_button.isEnabled()
    assert panel.culvert_cover_button.isVisible() and panel.culvert_cover_button.isEnabled()
    def interact(dialog):
        table,reference,_,confirm=profile_controls(dialog)
        assert reference.currentData()=="inner_invert" and "净内底" in reference.currentText()
        table.item(0,1).setText("9")
        confirm_profile(confirm);return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact)
    QTest.mouseClick(panel.other_profile_button, Qt.LeftButton)
    assert asset["design_profile"]["reference"]=="inner_invert"
    assert evaluate_profile(asset,105.)==pytest.approx((8.5,-.1))
    assert evaluate_pipe_axis(asset,.6,.6,105.)==pytest.approx((8.5+.5*math.hypot(1.,.1),-.1))
    assert asset["original_design_profile"]==original and not warnings


def test_round_culvert_profile_editor_retains_true_inner_invert_arc(ui,monkeypatch):
    from 土石方计算.services.design_profiles import pipe_profile_circle
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=True)
    asset=panel._all_assets()[0][1];asset.update(kind="culvert",section_type="circular_culvert")
    asset["design_profile"]=arc_profile();asset["design_profile"]["reference"]="inner_invert"
    original=deepcopy(asset["design_profile"]);panel._refresh_assets()
    def interact(dialog):
        _,reference,_,confirm=profile_controls(dialog)
        assert reference.currentData()=="inner_invert"
        confirm_profile(confirm);return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact);panel.import_profile()
    assert asset["design_profile"]==original and asset["design_profile"]["elements"][0]["kind"]=="arc"
    assert pipe_profile_circle(asset,.6,.6,105.)["radius"]==pytest.approx(19.5)
    assert not warnings


def test_round_culvert_inner_invert_edit_without_real_diameters_cannot_relabel_or_apply(ui,monkeypatch):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(pipe=True)
    asset=panel._all_assets()[0][1];asset.update(kind="culvert",section_type="circular_culvert",section={"pipes":[{"material":"concrete"}]})
    asset["design_profile"]=normalize_design_profile([{"station":100.,"elevation":8.},{"station":110.,"elevation":8.}],reference="inner_invert")
    panel._refresh_assets();before=deepcopy(asset)
    def interact(dialog):
        table,reference,_,confirm=profile_controls(dialog);assert reference.currentData()=="inner_invert"
        table.item(0,1).setText("9");confirm_profile(confirm);return dialog.result()
    monkeypatch.setattr(QDialog,"exec",interact);panel.import_profile()
    assert asset==before and warnings and "真实净内径" in warnings[-1]


def test_source_page_automatically_displays_terrain_then_overlays_design(ui, terrain_file):
    app, create, _, warnings = ui
    panel = create()
    panel.show()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning() and not panel.terrain_display_runner.isRunning())

    assert panel.workflow_stack.currentIndex() == 0 and panel.terrain_canvas.isVisible()
    axes, = panel.terrain_figure.axes
    assert axes.collections and not axes.lines
    assert panel._terrain_display_cache and panel.terrain_display_range.text() == "已加载范围"

    panel._inputs = inputs()
    panel._refresh_assets()
    axes, = panel.terrain_figure.axes
    assert axes.lines[0].get_label() == "线路"
    assert panel.terrain_display_range.text() == "已加载范围" and panel._result is None and not warnings


def test_plan_terrain_layers_are_real_widgets_and_display_switches_do_not_invalidate_quantities(ui,terrain_file):
    app,_,_,warnings=ui;panel=ready(ui,terrain_file);panel.show();app.processEvents()
    original=deepcopy(panel._result);original_faces=panel._tin.triangles.copy()
    panel._navigate_workflow(0)
    wait_for(app,lambda:not panel.terrain_display_runner.isRunning())
    assert panel.terrain_canvas.isVisible() and panel.plan_display_controls.isHidden()
    panel.terrain_layer_button.click()
    assert panel.plan_display_controls.isVisible()
    assert set(panel.terrain_layers)=={"points","source_contours","generated_contours","boundary","anomalies"}
    assert all(not box.isVisible() for box in panel.layers.values())
    assert panel._terrain_display_cache
    for key in panel.terrain_layers:
        box=panel.terrain_layers[key];box.setChecked(False);app.processEvents()
        box.setChecked(True);app.processEvents()
    wait_for(app,lambda:not panel.terrain_display_runner.isRunning())
    assert panel._result==original and panel._valid and panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "打开成果目录"
    np.testing.assert_array_equal(panel._tin.triangles,original_faces)
    panel._navigate_workflow(2)
    assert panel.view_combo.findData("plan")==-1 and not panel.terrain_canvas.isVisible() and not warnings


def test_terrain_display_runs_off_gui_thread_and_late_old_tin_cannot_replace_new_context(ui,terrain_file,monkeypatch):
    from 土石方计算.io import terrain_display as display_module
    from 土石方计算.models.terrain import TINModel
    from PySide6.QtCore import QThread
    app,create,releases,warnings=ui;panel=create();panel._inputs=inputs();panel._refresh_assets()
    first=TINModel(points=np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,1.]]),triangles=np.array([[0,1,2]]))
    second=TINModel(points=np.array([[100.,100.,0.],[101.,100.,0.],[100.,101.,1.]]),triangles=np.array([[0,1,2]]))
    gate=threading.Event();entered=threading.Event();releases.append(gate);calls=[]
    actual=display_module.build_terrain_display
    def blocked(tin,**kw):
        assert QThread.currentThread()!=app.thread()
        calls.append(tin)
        if tin is first:entered.set();gate.wait(5)
        return actual(tin,**kw)
    monkeypatch.setattr(display_module,"build_terrain_display",blocked)
    panel._tin=first;panel._navigate_workflow(0);panel._refresh_terrain_plan()
    wait_for(app,entered.is_set)
    panel._tin=second;panel._terrain_identity={"source_sha256":"second-terrain"};panel._refresh_terrain_plan()
    assert panel._terrain_display_pending[1] is second
    gate.set();wait_for(app,lambda:not panel.terrain_display_runner.isRunning())
    assert calls==[first,second]
    cache=list(panel._terrain_display_cache.values())
    assert len(cache)==1 and cache[0]["bounds"]==[100.,100.,101.,101.]
    assert not warnings


def test_cancel_terrain_display_is_nonblocking_and_does_not_cancel_or_invalidate_quantity_work(ui,terrain_file,monkeypatch):
    from 土石方计算.io import terrain_display as display_module
    app,_,releases,warnings=ui;panel=ready(ui,terrain_file)
    gate=threading.Event();entered=threading.Event();releases.append(gate);tokens=[]
    actual=display_module.build_terrain_display
    def blocked(tin,**kw):
        entered.set();tokens.append(kw["cancelled"]);gate.wait(5)
        return actual(tin,**kw)
    monkeypatch.setattr(display_module,"build_terrain_display",blocked)
    panel._terrain_display_cache.clear();panel._navigate_workflow(0)
    panel._redraw_terrain_plan()
    wait_for(app,entered.is_set);original=deepcopy(panel._result)
    start=time.monotonic();QTest.mouseClick(panel.terrain_display_button,Qt.LeftButton)
    assert time.monotonic()-start<.2
    assert tokens[0]() and panel._valid and panel._result==original
    gate.set();wait_for(app,lambda:not panel.terrain_display_runner.isRunning())
    assert not panel._terrain_display_cache
    assert panel._valid and panel.file_delivery_button.isEnabled() and not warnings
    assert panel.file_delivery_button.text() == "打开成果目录"


def test_returning_to_plan_before_cancelled_display_worker_finishes_requeues_current_layers(ui,monkeypatch):
    from 土石方计算.io import terrain_display as display_module
    from 土石方计算.models.terrain import TINModel
    app,create,releases,warnings=ui;panel=create()
    panel._tin=TINModel(points=np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,1.]]),triangles=np.array([[0,1,2]]))
    gate=threading.Event();entered=threading.Event();releases.append(gate);calls=[]
    actual=display_module.build_terrain_display
    def blocked(tin,**kw):
        calls.append(tin)
        if len(calls)==1:entered.set();gate.wait(5)
        return actual(tin,**kw)
    monkeypatch.setattr(display_module,"build_terrain_display",blocked)
    panel._navigate_workflow(0);panel._refresh_terrain_plan();wait_for(app,entered.is_set)
    panel._navigate_workflow(2)
    panel._navigate_workflow(0)
    assert panel._terrain_display_pending
    gate.set();wait_for(app,lambda:not panel.terrain_display_runner.isRunning())
    assert len(calls)==2 and panel._terrain_display_cache and not warnings


@pytest.mark.parametrize("source_kind", ["terrain", "axis", "axis_alias"])
def test_individual_dxf_export_preserves_engineering_source_files(ui, terrain_file, tmp_path, monkeypatch, source_kind):
    import ezdxf
    from app_渠系计算前端 import export_utils
    panel = ui[1]()
    panel._inputs = inputs()
    source = tmp_path / ("地形原图.dxf" if source_kind == "terrain" else "原线路轴线.dxf")
    drawing = ezdxf.new()
    if source_kind == "terrain":
        drawing.modelspace().add_3dface([(-30,-30,10),(30,-30,10),(30,30,10)])
        drawing.modelspace().add_3dface([(-30,-30,10),(30,30,10),(-30,30,10)])
    else:
        drawing.modelspace().add_lwpolyline([(100,8),(110,8)])
        asset = panel._inputs["networks"][0]["assets"][0]
        asset.setdefault("alignment", {})["native_axis_path"] = str(source)
    drawing.saveas(source)
    original = source.read_bytes()
    destination = source
    if source_kind == "axis_alias":
        sibling = tmp_path / "临时目录"
        sibling.mkdir()
        destination = sibling / ".." / source.name
    panel._refresh_assets()
    panel.load_terrain_path(source if source_kind == "terrain" else terrain_file)
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    panel.start_calculation()
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert panel._valid, panel.messages.toPlainText()
    monkeypatch.setattr(export_utils, "ask_open_file", lambda *a, **kw: None)
    monkeypatch.setattr(export_utils, "choose_export_path", lambda *a, **kw: (str(destination), ""))
    panel._guard(lambda: panel.choose_result_export("sections"))
    wait_for(ui[0], lambda: not panel.runner.isRunning())
    assert destination.read_bytes() == source.read_bytes() == original
    assert "源文件" in panel.feedback.message_label.text() and panel._valid
