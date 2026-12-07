"""Actual survey modes and independent saved-map restoration in real Qt."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import threading
from types import SimpleNamespace

import ezdxf
import numpy as np
import pytest
from PySide6.QtCore import Qt,QThread
from PySide6.QtTest import QTest

from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
from 土石方计算.io.independent_terrain import file_sha256,load_terrain,save_terrain
from 土石方计算.services.workbench_diagnostics import TerrainSourceChanged
from test_section_workbench_ui import ui,terrain_file,inputs,ready,wait_for


@pytest.fixture
def mode_ui(ui):
    app,create,releases,warnings=ui;panels=[]
    def make(**kw):
        panel=create(**kw);panels.append(panel);return panel
    yield app,make,releases,warnings
    for release in releases:release.set()
    for panel in panels:
        panel.shutdown();assert panel.map_terrain_runner.wait(5000)


@pytest.fixture
def survey_file(tmp_path):
    doc=ezdxf.new("R2013");doc.units=6
    for x,y in ((-30.,-30.),(30.,-30.),(30.,30.),(-30.,30.)):
        doc.modelspace().add_point((x,y,10.),dxfattribs={"layer":"GCD"})
    doc.modelspace().add_polyline3d([(-25.,0.,14.),(0.,0.,14.),(25.,0.,14.)],dxfattribs={"layer":"SQX"})
    path=tmp_path/"真实地形测点与等高线.dxf";doc.saveas(path);return path


OPTIONS={"automatic_boundary":False,"filter_elevation_outliers":False}


@pytest.fixture
def approved_ordinary_terrain(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    source = tmp_path / "terrain.json"
    source.write_text(json.dumps({"points": [[-1, -1, 10], [2, -1, 10], [-1, 2, 10]], "triangles": [[0, 1, 2]]}),
                      encoding="utf-8")
    token = SimpleNamespace(is_cancelled=False, raise_if_cancelled=lambda: None)
    saved = SectionWorkbenchPanel._cache_tin(load_terrain(source), token, {})
    request = {"tin": None, "path": str(source), "mode": "mesh", "options": {},
               "identity": deepcopy(saved.import_report)}
    return token, source, Path(saved.import_report["cache_path"]), request


def test_unscoped_missing_source_uses_verified_cached_mesh(approved_ordinary_terrain):
    token, source, cache, request = approved_ordinary_terrain
    source.unlink()
    restored = SectionWorkbenchPanel._ensure_tin(token, request).import_report
    assert restored["terrain_sha256"] == request["identity"]["terrain_sha256"]
    assert restored["path"] == str(cache)
    assert restored["source_sha256"] == restored["cache_sha256"] == file_sha256(cache)
    assert restored["original_source"] == {"path": str(source), "source_sha256": request["identity"]["source_sha256"]}

    request["identity"].pop("cache_sha256")
    with pytest.raises(ValueError, match="原地形文件及可核对缓存不可用"):
        SectionWorkbenchPanel._ensure_tin(token, request)


@pytest.mark.parametrize("lost", [False, True], ids=["changed_cache", "missing_cache"])
def test_cache_loss_recovers_only_the_approved_grid(approved_ordinary_terrain, lost):
    token, source, cache, request = approved_ordinary_terrain
    if lost:
        cache.unlink()
    else:
        cache.write_bytes(b"unusable cache")
    rebuilt = SectionWorkbenchPanel._ensure_tin(token, request).import_report
    assert rebuilt["path"] == str(source)
    assert rebuilt["source_sha256"] == request["identity"]["source_sha256"]
    assert rebuilt["terrain_sha256"] == request["identity"]["terrain_sha256"]
    assert rebuilt["rebuilt_from_cache_sha256"] == request["identity"]["cache_sha256"]
    repaired_cache = Path(rebuilt["cache_path"])
    assert repaired_cache != cache
    assert file_sha256(repaired_cache) == rebuilt["cache_sha256"]
    assert load_terrain(repaired_cache).import_report["terrain_sha256"] == rebuilt["terrain_sha256"]
    if not lost:
        assert cache.read_bytes() == b"unusable cache"


def test_cache_recovery_does_not_adopt_changed_source_or_mesh(approved_ordinary_terrain):
    token, source, cache, request = approved_ordinary_terrain
    contents = source.read_text(encoding="utf-8")
    source.write_text(contents.replace("10", "12"), encoding="utf-8")
    with pytest.raises(TerrainSourceChanged, match="源地形文件已改变"):
        SectionWorkbenchPanel._ensure_tin(token, request)

    source.write_text(contents, encoding="utf-8")
    cache.unlink()
    request["identity"]["terrain_sha256"] = "0" * 64
    with pytest.raises(TerrainSourceChanged, match="重建网格与工程记录不一致"):
        SectionWorkbenchPanel._ensure_tin(token, request)


def test_scoped_terrain_reopens_then_refreshes_when_the_route_extends_outside(tmp_path,monkeypatch):
    path=tmp_path/"two-corridors.dxf"
    doc=ezdxf.new("R2013");doc.units=6
    for x in (0.,100.):
        for y in (-2.,2.,28.,32.):
            doc.modelspace().add_point((x,y,10.),dxfattribs={"layer":"GCD"})
    doc.saveas(path)
    scope={"paths":[[[0.,0.],[100.,0.]]],"half_width_m":5.,"curve_margin_m":1.}
    options={**OPTIONS,"route_corridor":scope,"export_clean_terrain":False}
    old=load_terrain(path,terrain_options=options)
    cache=tmp_path/"old-scoped.npz"
    save_terrain(old,cache)
    digest=file_sha256(cache)
    identity={**old.import_report,"cache_path":str(cache),"cache_sha256":digest}
    token=SimpleNamespace(is_cancelled=False,raise_if_cancelled=lambda:None)
    monkeypatch.setenv("LOCALAPPDATA",str(tmp_path))

    def request(y):
        route={"elements":[{"kind":"line","start_xy":[0.,y],"end_xy":[100.,y]}]}
        return {"tin":None,"path":str(path),"mode":"combined","options":deepcopy(options),
                "identity":deepcopy(identity),"scope_networks":[{"alignment":route}]}

    reopened=SectionWorkbenchPanel._ensure_tin(token,request(0.))
    assert reopened.import_report["cache_sha256"]==digest
    shifted=request(30.)
    refreshed=SectionWorkbenchPanel._ensure_tin(token,shifted)
    assert set(refreshed.measured_points[:,1])=={28.,32.}
    assert shifted["options"]["route_corridor"]["paths"]==[[[0.,30.],[100.,30.]]]
    assert refreshed.import_report["cache_sha256"]!=digest
    assert file_sha256(cache)==digest

    archived=tmp_path/"archived.dxf"
    path.rename(archived)
    cached=SectionWorkbenchPanel._ensure_tin(token,request(0.))
    assert cached.import_report["path"]==str(cache)
    assert cached.import_report["source_sha256"]==digest
    assert cached.import_report["original_source"]["path"]==str(path)
    with pytest.raises(ValueError,match="超出已保存的计算地形范围。原始地形图不可用"):
        SectionWorkbenchPanel._ensure_tin(token,request(30.))
    relocated={**request(30.),"path":str(archived)}
    relocated["identity"]["original_source"]={"path":str(path),"source_sha256":identity["source_sha256"]}
    assert set(SectionWorkbenchPanel._ensure_tin(token,relocated).measured_points[:,1])=={28.,32.}


def panel_for_survey(mode_ui,survey_file):
    app,create,_,warnings=mode_ui;panel=create();panel._inputs=inputs();panel._refresh_assets()
    panel._terrain_options.update(OPTIONS);panel.load_terrain_path(survey_file)
    wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._tin is not None,panel.messages.toPlainText()
    assert panel.terrain_mode.currentData()=="combined" and panel._tin.constraint_edges
    panel.view_combo.setCurrentIndex(panel.view_combo.findData("section"))
    return panel


@pytest.mark.parametrize("operation",["query","calculate"])
def test_legacy_points_policy_restores_for_query_or_quantity_and_new_import_uses_combined(mode_ui,survey_file,monkeypatch,operation):
    from 土石方计算.services import workbench_calculator as core
    app,_,_,warnings=mode_ui;panel=panel_for_survey(mode_ui,survey_file)
    combined=panel._tin;xyz=combined.points.copy();faces=combined.triangles.copy();edges=deepcopy(combined.constraint_edges)
    contours=deepcopy(combined.source_contours);identities=deepcopy(combined.contour_source_identities)
    cache=Path(panel._terrain_identity["cache_path"]);cache_sha=hashlib.sha256(cache.read_bytes()).hexdigest()
    observed=[]
    name="query_workbench_section" if operation=="query" else "calculate_workbench"
    actual=getattr(core,name)
    def capture(tin,*args,**kwargs):
        observed.append(tin);return actual(tin,*args,**kwargs)
    monkeypatch.setattr(core,name,capture)
    panel._terrain_processing_mode="points";panel._tin=None;panel._invalidate()
    assert panel._tin is None and not panel._valid
    assert panel._terrain_identity["terrain_mode"]=="combined","test must exercise a genuinely stale combined cache"
    def run():
        if operation=="query":panel.station_spin.setValue(105.123);panel.query_station()
        else:panel.start_calculation()
        wait_for(app,lambda:not panel.runner.isRunning())
    run()
    assert observed and observed[-1] is panel._tin,panel.messages.toPlainText()
    point_tin=panel._tin
    assert point_tin.import_report["terrain_mode"]=="points" and not point_tin.constraint_edges
    assert len(point_tin.points)==4 and np.all(point_tin.points[:,2]==10.)
    assert point_tin.source_contours==contours and point_tin.contour_source_identities==identities
    assert point_tin.import_report["mode_rebuild"]["previous_mode"]=="combined"
    if operation=="calculate":point_volume=panel._result["excavation_volume"];assert panel._valid
    panel.load_terrain_path(survey_file);wait_for(app,lambda:not panel.runner.isRunning());run()
    restored=panel._tin
    assert restored.import_report["terrain_mode"]=="combined"
    np.testing.assert_array_equal(restored.points,xyz);np.testing.assert_array_equal(restored.triangles,faces)
    assert restored.constraint_edges==edges and restored.source_contours==contours
    assert restored.contour_source_identities==identities
    if operation=="calculate":assert panel._result["excavation_volume"]>point_volume and panel._valid
    assert hashlib.sha256(cache.read_bytes()).hexdigest()==cache_sha,"mode switch rewrote the original combined cache"
    assert not warnings


@pytest.mark.parametrize("saved_mode",["points","combined",None])
def test_loading_final_npz_synchronizes_actual_saved_mode_or_mesh_without_relabelling(mode_ui,survey_file,tmp_path,saved_mode):
    app,create,_,warnings=mode_ui;path=tmp_path/f"final-{saved_mode}.npz"
    if saved_mode is None:
        points=np.array([[-30.,-30.,10.],[30.,-30.,10.],[30.,30.,10.],[-30.,30.,10.]])
        faces=np.array([[0,1,2],[0,2,3]])
        np.savez(path,points=points,triangles=faces);expected_edges=[]
    else:
        original=load_terrain(survey_file,terrain_mode=saved_mode,terrain_options=OPTIONS)
        points=original.points.copy();faces=original.triangles.copy();expected_edges=original.constraint_edges
        save_terrain(original,path)
    sha=hashlib.sha256(path.read_bytes()).hexdigest();panel=create();panel.load_terrain_path(path)
    wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._tin is not None,panel.messages.toPlainText()
    assert panel._terrain_request()["mode"]==(saved_mode or "mesh")
    assert panel.terrain_mode.currentData()=="combined"
    np.testing.assert_array_equal(panel._tin.points,points);np.testing.assert_array_equal(panel._tin.triangles,faces)
    assert panel._tin.constraint_edges==expected_edges
    assert panel._tin.import_report["load_operation"]=="reuse_existing_mesh"
    assert hashlib.sha256(path.read_bytes()).hexdigest()==sha and not warnings


def saved_result(mode_ui,terrain_file):
    panel=ready(mode_ui,terrain_file)
    panel._navigate_workflow(2)
    data=json.loads(json.dumps(panel.to_project_dict()))
    assert data["result_status"]=="READY"
    return data


def test_reopened_project_with_a_missing_original_terrain_recalculates_and_exports_from_cache(
        mode_ui, terrain_file, tmp_path, monkeypatch):
    from app_渠系计算前端.earthwork.project_resources import prepare_project_resources
    from app_渠系计算前端.project_codec import ProjectCodec
    from atomic_json import atomic_write_json

    app, create, _, warnings = mode_ui
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    state = saved_result(mode_ui, terrain_file)
    original = state["last_result"]
    project = tmp_path / "缺少原地形.qxproj"
    saved = prepare_project_resources({"version": "2.0", "earthwork_panel": state}, project)
    atomic_write_json(project, saved)
    files = saved["earthwork_panel"]["relative_resource_paths"]
    missing_source = project.parent / files["terrain.path"]["path"]
    missing_source.unlink()
    assert (project.parent / files["terrain.cache_path"]["path"]).is_file()
    assert ProjectCodec.read(project)["earthwork_panel"]["resource_issues"]

    panel = create()
    panel.open_input_async(project)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert not panel._valid
    panel._navigate_workflow(0)
    wait_for(app, lambda: panel._tin is not None and not panel.map_terrain_runner.isRunning())
    assert panel._terrain_identity["terrain_sha256"] == original["terrain"]["terrain_sha256"]
    assert panel._terrain_identity["source_sha256"] == panel._terrain_identity["cache_sha256"]
    assert "已从校验通过的工程缓存恢复计算地形" in panel.messages.toPlainText()

    panel.auto_delivery.setChecked(True)
    panel.output_directory.setText(str(tmp_path / "恢复后的成果"))
    panel.start_calculation()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid, panel.messages.toPlainText()
    assert panel._result["excavation_volume"] == original["excavation_volume"]
    assert panel._result["backfill_volume"] == original["backfill_volume"]
    assert panel._result["terrain"]["source_sha256"] == panel._terrain_identity["source_sha256"]
    origin = panel._result["inputs"]["terrain_choice"]["original_source"]
    assert origin["path"] and origin["source_sha256"] == original["terrain"]["source_sha256"]
    assert panel.last_delivery_path, panel.messages.toPlainText()
    delivery = Path(panel.last_delivery_path)
    from 土石方计算.services.workbench_delivery import delivery_project_path
    assert {path.name for path in delivery.iterdir()} == {"工程量.xlsx", "施工断面.dxf", "挖填平面外包络.dxf"}
    assert not ProjectCodec.read(delivery_project_path(delivery))["earthwork_panel"].get("resource_issues")
    assert not warnings


def blocked_maps(mode_ui,monkeypatch,path=None):
    app,_,releases,_=mode_ui;gate=threading.Event();entered=threading.Event();releases.append(gate);calls=[]
    actual=SectionWorkbenchPanel._ensure_tin
    def work(token,request):
        assert QThread.currentThread()!=app.thread()
        calls.append(request["path"])
        if path is None or request["path"]==str(path):entered.set();gate.wait(5)
        return actual(token,request)
    monkeypatch.setattr(SectionWorkbenchPanel,"_ensure_tin",staticmethod(work))
    return gate,entered,calls


def test_terrain_request_keeps_saved_corridor_and_current_route(mode_ui):
    _,create,_,_=mode_ui
    panel=create()
    panel._inputs=inputs()
    scope={"paths":[[[0.,0.],[10.,0.]]],"half_width_m":150.}
    panel._terrain_identity={"terrain_options":{"route_corridor":scope}}
    request=panel._terrain_request()
    assert request["options"]["route_corridor"]==scope
    assert request["scope_networks"][0]["alignment"] is panel._inputs["networks"][0]["alignment"]
    request["options"]["route_corridor"]["paths"].clear()
    assert scope["paths"]


def test_saved_map_restores_on_independent_runner_while_immediate_dxf_export_uses_valid_saved_quantities(mode_ui,terrain_file,tmp_path,monkeypatch):
    from 土石方计算.services import workbench_calculator as core
    app,create,_,warnings=mode_ui;data=saved_result(mode_ui,terrain_file)
    original=deepcopy(data["last_result"]);gate,entered,calls=blocked_maps(mode_ui,monkeypatch)
    monkeypatch.setattr(core,"calculate_workbench",lambda *_a,**_kw:pytest.fail("map restoration recomputed quantities"))
    panel=create();panel.from_project_dict(data)
    assert panel._valid and panel.file_delivery_button.isEnabled() and panel._tin is None
    assert panel.file_delivery_button.text()=="打开成果目录"
    panel._navigate_workflow(0);wait_for(app,entered.is_set)
    assert panel.map_terrain_runner.isRunning() and not panel.runner.isRunning()
    assert panel._valid and panel.file_delivery_button.isEnabled()
    target=tmp_path/"地图恢复同时导出.dxf";panel._drawing_options["all_sections"]=True;panel.export_to(target)
    wait_for(app,lambda:not panel.runner.isRunning())
    assert panel.map_terrain_runner.isRunning() and panel._valid
    assert target.is_file(),panel.messages.toPlainText()
    assert not ezdxf.readfile(target).audit().errors
    assert panel._result==original
    gate.set();wait_for(app,lambda:not panel.map_terrain_runner.isRunning())
    assert panel._tin is not None and panel._valid and panel._result==original
    assert calls==[str(terrain_file)] and not warnings


def test_main_runner_busy_does_not_prevent_saved_map_background_restore(mode_ui,terrain_file,monkeypatch):
    app,create,releases,warnings=mode_ui;data=saved_result(mode_ui,terrain_file);panel=create();panel.from_project_dict(data)
    gate=threading.Event();entered=threading.Event();releases.append(gate)
    def independent_main_job(token):entered.set();gate.wait(5);token.raise_if_cancelled();return "done"
    panel.runner.submit(independent_main_job);wait_for(app,entered.is_set)
    panel._navigate_workflow(0)
    wait_for(app,lambda:not panel.map_terrain_runner.isRunning())
    assert panel.runner.isRunning() and panel._tin is not None
    assert panel._valid and panel._result==data["last_result"]
    gate.set();wait_for(app,lambda:not panel.runner.isRunning())
    assert panel.file_delivery_button.isEnabled() and not warnings


def test_cancel_map_restoration_preserves_valid_saved_result_and_export_permission(mode_ui,terrain_file,monkeypatch):
    app,create,_,warnings=mode_ui;data=saved_result(mode_ui,terrain_file);gate,entered,_=blocked_maps(mode_ui,monkeypatch)
    panel=create();panel.from_project_dict(data);panel._navigate_workflow(0);wait_for(app,entered.is_set)
    assert panel.cancel_button.isEnabled();QTest.mouseClick(panel.cancel_button,Qt.LeftButton)
    gate.set();wait_for(app,lambda:not panel.map_terrain_runner.isRunning())
    assert panel._tin is None and panel._valid and panel.file_delivery_button.isEnabled()
    assert panel.feedback.state_label.text() == "已取消恢复工程地形"
    assert panel._result==data["last_result"] and "已取消" in panel.messages.toPlainText() and not warnings


def test_explicit_map_refresh_after_cancellation_retries_without_invalidating_saved_quantities(mode_ui,terrain_file,monkeypatch):
    app,create,_,warnings=mode_ui;data=saved_result(mode_ui,terrain_file);gate,entered,calls=blocked_maps(mode_ui,monkeypatch)
    panel=create();panel.from_project_dict(data);panel._navigate_workflow(0);wait_for(app,entered.is_set)
    QTest.mouseClick(panel.cancel_button,Qt.LeftButton);gate.set();wait_for(app,lambda:not panel.map_terrain_runner.isRunning())
    QTest.mouseClick(panel.terrain_display_button,Qt.LeftButton);app.processEvents()
    wait_for(app,lambda:not panel.map_terrain_runner.isRunning())
    assert len(calls)==2 and panel._tin is not None,"explicit refresh left cancelled map restoration permanently suppressed"
    assert panel._valid and panel._result==data["last_result"] and not warnings


def test_failed_saved_terrain_restore_retries_same_checked_source_without_staling_quantities(
        mode_ui, terrain_file, monkeypatch):
    app, create, _, warnings = mode_ui
    saved = saved_result(mode_ui, terrain_file)
    saved["ui_state"]["workflow_step"] = 0
    panel = create()
    original = panel._ensure_tin
    attempts = []

    def restore(token, request):
        attempts.append(request["identity"]["source_sha256"])
        if len(attempts) == 1:
            raise OSError("暂时无法读取地形")
        return original(token, request)

    monkeypatch.setattr(panel, "_ensure_tin", restore)
    panel.from_project_dict(saved)
    wait_for(app, lambda: not panel.map_terrain_runner.isRunning())
    assert "暂时无法读取地形" in panel.terrain_import_hint.text()
    assert panel.file_delivery_button.isEnabled()
    assert panel._workbench_readiness().action == "retry_terrain"
    assert not panel._workbench_readiness().can_calculate
    panel.terrain_display_button.click()
    wait_for(app, lambda: not panel.map_terrain_runner.isRunning())
    assert attempts == [saved["terrain"]["source_sha256"]] * 2
    assert panel._tin is not None and panel._workbench_readiness().can_calculate
    assert panel._valid and panel._result == saved["last_result"] and not warnings


def test_late_map_from_previous_project_does_not_apply_and_current_project_restores_automatically(mode_ui,terrain_file,tmp_path,monkeypatch):
    app,create,_,warnings=mode_ui;first=saved_result(mode_ui,terrain_file)
    second_file=tmp_path/"another-terrain.npz"
    with np.load(terrain_file) as raw:points=raw["points"].copy();faces=raw["triangles"].copy()
    points[:,2]=11.;np.savez(second_file,points=points,triangles=faces)
    second=saved_result(mode_ui,second_file);assert second["project_id"]!=first["project_id"]
    gate,entered,calls=blocked_maps(mode_ui,monkeypatch,path=terrain_file)
    panel=create();panel.from_project_dict(first);panel._navigate_workflow(0);wait_for(app,entered.is_set)
    second["ui_state"].pop("result_tab", None)
    second["ui_state"]["view"]="plan";panel.from_project_dict(second)
    assert panel.project_id==second["project_id"] and panel._tin is None
    gate.set();wait_for(app,lambda:not panel.map_terrain_runner.isRunning())
    assert panel._tin is not None,"new project lost its pending map restore while the old worker was being cancelled"
    assert np.all(panel._tin.points[:,2]==11.) and panel.terrain_path.text()==str(second_file)
    assert calls==[str(terrain_file),str(second_file)]
    assert panel._valid and panel._result==second["last_result"] and not warnings


def test_loading_different_terrain_while_saved_map_worker_is_late_does_not_revert_new_tin(mode_ui,terrain_file,tmp_path,monkeypatch):
    app,create,_,warnings=mode_ui;data=saved_result(mode_ui,terrain_file)
    gate,entered,_=blocked_maps(mode_ui,monkeypatch,path=terrain_file)
    panel=create();panel.from_project_dict(data);panel._navigate_workflow(0);wait_for(app,entered.is_set)
    other=tmp_path/"new-source.npz"
    with np.load(terrain_file) as raw:points=raw["points"].copy();faces=raw["triangles"].copy()
    points[:,2]=12.;np.savez(other,points=points,triangles=faces)
    panel.load_terrain_path(other);wait_for(app,lambda:not panel.runner.isRunning())
    new_tin=panel._tin;gate.set();wait_for(app,lambda:not panel.map_terrain_runner.isRunning())
    assert panel._tin is new_tin and np.all(new_tin.points[:,2]==12.)
    assert panel.terrain_path.text()==str(other) and not panel._valid
    assert panel._result==data["last_result"] and not warnings


def test_shutdown_prevents_map_restart_after_cancelled_worker_finishes(mode_ui,terrain_file,monkeypatch):
    app,create,_,warnings=mode_ui;data=saved_result(mode_ui,terrain_file);gate,entered,calls=blocked_maps(mode_ui,monkeypatch)
    panel=create();panel.from_project_dict(data);panel._navigate_workflow(0);wait_for(app,entered.is_set)
    panel.shutdown();panel._draw();gate.set();wait_for(app,lambda:not panel.map_terrain_runner.isRunning())
    app.processEvents()
    assert calls==[str(terrain_file)] and not panel.map_terrain_runner.isRunning()
    assert panel._tin is None and panel._result==data["last_result"] and not warnings
