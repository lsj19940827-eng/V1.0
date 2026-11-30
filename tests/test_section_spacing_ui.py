"""Configurable spacing through calculation, saved delivery and reopening."""
from copy import deepcopy
import json

import numpy as np
import pytest
from scipy.spatial import Delaunay

from test_section_workbench_ui import ui, inputs, wait_for
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.design_profiles import normalize_design_profile


@pytest.fixture
def rolling_terrain(tmp_path):
    x,y=np.meshgrid(np.arange(-40.,141.,10.),[-40.,0.,40.])
    points=np.column_stack((x.ravel(),y.ravel(),10.+.4*np.sin(x.ravel()/15.)+.01*y.ravel()))
    path=tmp_path/"rolling-terrain.npz"
    np.savez(path,points=points,triangles=Delaunay(points[:,:2]).simplices)
    return path


def long_inputs():
    source=inputs();network=source["networks"][0]
    network["alignment"]=NetworkAlignment([{"kind":"line","station_start":100.,"station_end":200.,"length":100.,
        "start_xy":[0.,0.],"end_xy":[100.,0.],"tangent_angle":0.}],[],start_station=100.)
    asset=network["assets"][0];asset["station_end"]=200.
    asset["design_profile"]=normalize_design_profile([{"station":100.,"elevation":8.},{"station":200.,"elevation":8.}],reference="inner_invert")
    return source


def calculate(panel,app):
    panel.start_calculation();wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._valid,panel.messages.toPlainText()
    return deepcopy(panel._result)


def legacy_result(panel,*,declared=True):
    from 土石方计算.services.workbench_calculator import DEFAULT_ACCURACY,prepare_workbench_inputs,_finalize_workbench
    from 土石方计算.services.network_section_calculator import calculate_network_sections
    source,network,excluded=prepare_workbench_inputs(panel._tin,panel._inputs)
    settings={**DEFAULT_ACCURACY,"sampling_mode":"adaptive","max_refinements":2,"lateral_refinement":True}
    result=calculate_network_sections(panel._tin,network,keep_sections=True,**settings)
    _,payload=_finalize_workbench(panel._tin,source,network,excluded,result,settings)
    if not declared:
        payload.pop("sampling_mode",None)
        payload["inputs"]["accuracy"].pop("sampling_mode",None)
        payload["validation"].pop("sampling_mode",None)
    return payload


def test_fixed_spacing_is_visible_and_changes_actual_sections_and_saved_delivery(ui,rolling_terrain,tmp_path):
    from app_渠系计算前端.project_codec import ProjectCodec
    from 土石方计算.services.workbench_delivery import delivery_project_path, save_workbench_delivery
    app,create,_,warnings=ui
    panel=create();panel.auto_delivery.setChecked(False);panel.show();panel._navigate_workflow(2);app.processEvents()
    assert panel._accuracy()["sampling_mode"]=="fixed"
    assert not panel.step.isVisible() and panel.step.value()==20.
    assert "最大间距 20 m" in panel.results_settings_note.text()
    panel.results_interval_button.click()
    assert panel.step.isVisible()
    assert not hasattr(panel,"sampling_mode") and not hasattr(panel,"refinements")
    assert not hasattr(panel,"settings")
    assert not hasattr(panel,"more_button")
    assert panel.workflow_stack.currentIndex()==2 and panel.sampling_controls.isVisible()
    panel._inputs=long_inputs();panel._refresh_assets();panel.load_terrain_path(rolling_terrain)
    wait_for(app,lambda:not panel.runner.isRunning())
    coarse=calculate(panel,app)
    assert sorted({s["station"] for s in coarse["sections"]})==pytest.approx([100.,120.,140.,160.,180.,200.])
    assert len(coarse["convergence_history"])==1 and not coarse["converged"]
    assert "常规最大间距20m，弯道自动加密，平均断面法" in panel.sampling_note.text()
    assert "常规最大间距20m，弯道自动加密，平均断面法" in panel.messages.toPlainText()
    assert "未做加密复核" not in panel.summary.text()
    assert "新增断面参与算量和包络" in panel.sampling_note.text()
    panel.step.setValue(10.);app.processEvents()
    assert not panel._valid and not panel.file_delivery_button.isEnabled()
    assert panel._result==coarse
    fine=calculate(panel,app)
    assert sorted({s["station"] for s in fine["sections"]})==pytest.approx(list(np.arange(100.,201.,10.)))
    assert len(fine["sections"])>len(coarse["sections"]) and fine["input_hash"]!=coarse["input_hash"]

    directory=tmp_path/"fixed-delivery"
    save_workbench_delivery(fine,directory,workbench_state=panel.to_project_dict(include_result=False))
    saved=ProjectCodec.read(delivery_project_path(directory))["earthwork_panel"]
    reopened=create();reopened.from_project_dict(saved)
    assert reopened._valid and reopened.file_delivery_button.isEnabled()
    assert reopened.file_delivery_button.text()=="打开成果目录"
    assert reopened.step.value()==10. and reopened._accuracy()["sampling_mode"]=="fixed"
    assert reopened._result["sections"]==json.loads(json.dumps(fine["sections"]))
    assert (directory/"工程量.xlsx").is_file() and (directory/"施工断面.dxf").is_file()
    direct=create();direct.load_result(json.loads(json.dumps(fine)))
    assert direct._valid and direct.step.value()==10. and direct._accuracy()["sampling_mode"]=="fixed"
    assert not warnings


def test_legacy_settings_use_fixed_and_changed_saved_spacing_is_stale(ui,rolling_terrain):
    app,create,_,_=ui
    panel=create();panel.auto_delivery.setChecked(False)
    panel._inputs=long_inputs();panel._refresh_assets();panel.load_terrain_path(rolling_terrain)
    wait_for(app,lambda:not panel.runner.isRunning());calculate(panel,app)
    saved=panel.to_project_dict();saved["settings"]["profile_step"]=10.
    reopened=create();reopened.from_project_dict(saved)
    assert not reopened._valid and not reopened.file_delivery_button.isEnabled()
    legacy=deepcopy(saved);legacy["last_result"]=None;legacy["settings"].pop("sampling_mode")
    reopened.from_project_dict(legacy)
    assert reopened._accuracy()=={"sampling_mode":"fixed","profile_step":10.}


@pytest.mark.parametrize("declared",[True,False])
def test_legacy_results_stay_historical_and_recalculation_uses_fixed(ui,rolling_terrain,declared):
    app,create,_,warnings=ui
    panel=create();panel.auto_delivery.setChecked(False)
    panel._inputs=long_inputs();panel._refresh_assets();panel.load_terrain_path(rolling_terrain)
    wait_for(app,lambda:not panel.runner.isRunning())
    payload=legacy_result(panel,declared=declared)
    assert payload["converged"] and len(payload["convergence_history"])>1
    original=deepcopy(payload)
    direct=create();direct.load_result(payload)
    assert not direct._valid and not direct.file_delivery_button.isEnabled() and direct._records
    assert direct._result==original
    saved=direct.to_project_dict();saved["result_status"]="READY"
    saved["settings"]=deepcopy(original["inputs"]["accuracy"])
    reopened=create();reopened.from_project_dict(json.loads(json.dumps(saved)))
    assert not reopened._valid and not reopened.file_delivery_button.isEnabled() and reopened._records
    assert reopened._accuracy()=={"sampling_mode":"fixed","profile_step":20.}
    assert reopened._result==json.loads(json.dumps(original))
    assert reopened.to_project_dict()["last_result"]==reopened._result
    reopened.auto_delivery.setChecked(False)
    fresh=calculate(reopened,app)
    assert fresh["inputs"]["accuracy"]["sampling_mode"]=="fixed"
    assert len(fresh["convergence_history"])==1
    assert fresh["input_hash"]!=original["input_hash"]
    assert original["converged"] and not warnings


def test_dense_axis_and_profile_nodes_do_not_override_fixed_interval_in_ui(ui,rolling_terrain):
    app,create,_,_=ui
    source=long_inputs();network=source["networks"][0]
    network["alignment"]=NetworkAlignment([
        {"kind":"line","station_start":100.+x,"station_end":105.+x,"length":5.,
         "start_xy":[x,0.],"end_xy":[x+5.,0.],"tangent_angle":0.}
        for x in np.arange(0.,100.,5.)],[],start_station=100.)
    asset=network["assets"][0]
    asset["design_profile"]=normalize_design_profile(
        [{"station":100.+x,"elevation":8.+.1*np.sin(x/9.)} for x in np.arange(0.,101.,5.)],reference="inner_invert")
    expected_axis=deepcopy(network["alignment"].to_dict());expected_profile=deepcopy(asset["design_profile"])
    panel=create();panel.auto_delivery.setChecked(False);panel._inputs=source;panel._refresh_assets()
    panel.load_terrain_path(rolling_terrain);wait_for(app,lambda:not panel.runner.isRunning())
    payload=calculate(panel,app)
    assert len(payload["sections"])==6
    assert [s["station"] for s in payload["sections"]]==pytest.approx([100.,120.,140.,160.,180.,200.])
    saved_network=payload["inputs"]["workbench"]["networks"][0]
    assert saved_network["alignment"]==expected_axis and saved_network["assets"][0]["design_profile"]==expected_profile
    assert any(s.get("start_primitive_id")!=s.get("end_primitive_id") for s in payload["segments"])
    assert payload["inputs"]["fixed_sampling_contract"]==payload["validation"]["fixed_sampling_contract"]
    reopened=create();reopened.from_project_dict(panel.to_project_dict())
    assert reopened._valid and reopened._result["sections"]==payload["sections"]


def test_curved_sections_keep_sampling_basis_after_saved_project_and_direct_reload(ui,rolling_terrain):
    from 土石方计算.services.network_alignment import build_ip_alignment
    app,create,_,warnings=ui
    source=long_inputs();network=source["networks"][0]
    alignment=build_ip_alignment([{"x":0.,"y":0.},{"x":50.,"y":0.,"turn_radius":15.},
                                  {"x":50.,"y":20.}],start_station=100.)
    network["alignment"]=alignment
    asset=network["assets"][0];asset["station_end"]=alignment.end_station
    asset["design_profile"]=normalize_design_profile([
        {"station":100.,"elevation":8.},{"station":alignment.end_station,"elevation":8.}],reference="inner_invert")
    panel=create();panel.auto_delivery.setChecked(False);panel._inputs=source;panel._refresh_assets()
    panel.load_terrain_path(rolling_terrain);wait_for(app,lambda:not panel.runner.isRunning())
    payload=calculate(panel,app)
    assert payload["validation"]["fixed_sampling_contract"]=="route_grid_curves_2"
    added=[s for s in payload["sections"] if s["curve_added"]]
    assert added and len(added)==payload["validation"]["curve_sampling"]["added_section_count"]
    assert all(section["sampling_reasons"] for section in added)
    assert "常规最大间距20m，弯道自动加密，平均断面法" in panel.sampling_note.text()
    assert "常规最大间距20m，弯道自动加密，平均断面法" in panel.messages.toPlainText()
    saved=json.loads(json.dumps(panel.to_project_dict()))
    reopened=create();reopened.from_project_dict(saved)
    direct=create();direct.load_result(json.loads(json.dumps(payload)))
    for loaded in (reopened,direct):
        assert loaded._valid and loaded.step.value()==20.
        assert loaded._result["sections"]==json.loads(json.dumps(payload["sections"]))
        assert "弯道自动加密" in loaded.sampling_note.text()
        assert "弯道自动加密" in loaded.messages.toPlainText()
    assert not warnings


def test_old_fixed_grid_result_keeps_original_note_and_stays_historical(ui,rolling_terrain):
    app,create,_,_=ui
    panel=create();panel.auto_delivery.setChecked(False)
    panel._inputs=long_inputs();panel._refresh_assets();panel.load_terrain_path(rolling_terrain)
    wait_for(app,lambda:not panel.runner.isRunning())
    old=calculate(panel,app)
    for data in (old["inputs"],old["validation"],old["convergence_history"][0]):
        data["fixed_sampling_contract"]="route_grid_1"
        data.pop("curve_sampling",None)
    old["sampling_policy"]="fixed_route_grid"
    for section in old["sections"]:
        section.pop("sampling_reasons",None);section.pop("curve_added",None)
    original=deepcopy(old)
    direct=create();direct.load_result(old)
    assert not direct._valid and not direct.file_delivery_button.isEnabled()
    assert "固定间距20m" in direct.messages.toPlainText() and "弯道自动加密" not in direct.messages.toPlainText()
    assert direct._result==original
    reopened=create();reopened.from_project_dict(json.loads(json.dumps(direct.to_project_dict())))
    assert not reopened._valid and not reopened.file_delivery_button.isEnabled()
    assert reopened._result==json.loads(json.dumps(original))
    assert "固定间距20m" in reopened.messages.toPlainText() and "弯道自动加密" not in reopened.messages.toPlainText()
