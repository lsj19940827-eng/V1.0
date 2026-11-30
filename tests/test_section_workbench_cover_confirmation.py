"""Real Qt cover generation, cancellation, input binding and late-worker guards."""
from copy import deepcopy
import json
import threading

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog,QDialogButtonBox,QLabel

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from test_section_workbench_ui import ui,terrain_file,inputs,wait_for,ready
from test_section_workbench_mode_restore import survey_file


def preview_decision(monkeypatch,accepted=True,edit=None):
    def execute(dialog):
        if isinstance(dialog,AssetParameterDialog):
            if edit:edit(dialog)
            dialog.accept();return dialog.result()
        assert dialog.windowTitle()=="管顶埋深生成预览"
        box=dialog.findChildren(QDialogButtonBox)[0]
        assert box.button(QDialogButtonBox.Ok).text() == "采用轴线"
        assert box.button(QDialogButtonBox.Cancel).text() == "取消"
        notes = [label.text() for label in dialog.findChildren(QLabel)]
        assert any("最小覆土" in note for note in notes)
        assert not any("土方断面间距" in note for note in notes)
        button=box.button(QDialogButtonBox.Ok if accepted else QDialogButtonBox.Cancel)
        assert button.isEnabled();button.click();return dialog.result()
    monkeypatch.setattr(QDialog,"exec",execute)
    monkeypatch.setattr(AssetParameterDialog,"exec",execute)


def covered(ui,path,monkeypatch,*,multi=False,explicit=False):
    app,create,_,warnings=ui;panel=create();panel._inputs=inputs(True)
    asset=panel._inputs["networks"][0]["assets"][0]
    asset["construction"].update(burial_mode="cover_depth",cover_depth=3.)
    if multi:
        asset["section"].update(pipe_count=2,pipe_spacing=.5,
            pipes=[{"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"material":"steel"},
                   {"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"material":"steel"}])
        if explicit:
            for p,u in zip(asset["section"]["pipes"],(3.,4.7)):p["offset"]=u
    panel._refresh_assets();panel.load_terrain_path(path);wait_for(app,lambda:not panel.runner.isRunning())
    preview_decision(monkeypatch);panel.generate_cover();wait_for(app,lambda:not panel.runner.isRunning())
    network,asset=panel.selected_asset()
    assert panel._cover_confirmed(asset,network,panel._cover_request()),panel.messages.toPlainText()
    assert not warnings
    return panel


def test_changed_depth_keeps_old_quantity_until_recalculation_generates_current_cover(ui,terrain_file,monkeypatch):
    app,_,_,_=ui;panel=covered(ui,terrain_file,monkeypatch)
    QTest.mouseClick(panel.calculate_button,Qt.LeftButton);wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._valid;result=deepcopy(panel._result)
    assert panel._show_pipe_source("N", "A")
    editor = panel.pipe_profile_editor
    editor.source.setCurrentIndex(editor.source.findData("cover"))
    editor.depth.setValue(2.)
    assert editor.apply.isEnabled()
    editor.apply.click()
    wait_for(app,lambda:not panel.runner.isRunning())
    _,asset=panel.selected_asset()
    assert asset["construction"]["cover_depth"]==2.
    assert panel._cover_confirmed(asset,panel.selected_asset()[0],panel._cover_request())
    assert not panel._valid and panel._result==result
    panel.auto_delivery.setChecked(False)
    panel.start_calculation();wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._valid and panel._result["status"]=="READY"
    n,asset=panel.selected_asset()
    assert panel._cover_confirmed(asset,n,panel._cover_request())
    assert asset["cover_actual_cover_summary"]["minimum_sampled_actual_cover_m"]==pytest.approx(2.01)


@pytest.mark.parametrize("change",["diameter","spacing","count","range","segments"])
def test_height_or_layout_changes_cannot_reuse_old_confirmation(ui,terrain_file,monkeypatch,change):
    app,_,_,_=ui;panel=covered(ui,terrain_file,monkeypatch,multi=change in {"spacing","count"})
    def edit(d):
        if change=="diameter":d.pipe_table.item(0,1).setText("1.1");d.pipe_table.item(0,2).setText("50")
        elif change=="spacing":d.fields["section.pipe_spacing"].setText("2")
        elif change=="count":
            d.add_pipe_row()
            from PySide6.QtWidgets import QTableWidgetItem
            for i,v in enumerate((1.,1.2,100)):d.pipe_table.setItem(2,i,QTableWidgetItem(str(v)))
        elif change=="range":d.start.setText("102");d.end.setText("108")
        else:d.asset["construction"]["cover_segments"]=[{"station_start":100.,"station_end":110.,"cover_depth":2.}]
    preview_decision(monkeypatch,False,edit=edit);panel.edit_parameters();wait_for(app,lambda:not panel.runner.isRunning())
    n,a=panel.selected_asset();assert not panel._cover_confirmed(a,n,panel._cover_request())
    if change=="range":assert (a["station_start"],a["station_end"])==(102.,108.)
    if change=="count":assert a["section"]["pipe_count"] == 3
    panel.auto_delivery.setChecked(False)
    panel.start_calculation();wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._valid, panel.messages.toPlainText()
    active = [item for route in panel._inputs["networks"] for item in route["assets"]]
    assert any(item.get("cover_confirmation",{}).get("confirmation_source") == "user_parameter_batch" for item in active)


def test_auto_offsets_follow_new_spacing_and_actual_offsets_never_silently_move(ui,terrain_file,monkeypatch):
    app,_,_,_=ui;panel=covered(ui,terrain_file,monkeypatch,multi=True);_,asset=panel.selected_asset()
    assert asset["cover_pipe_layout_mode"]=="spacing"
    preview_decision(monkeypatch,True,edit=lambda d:d.fields["section.pipe_spacing"].setText("2"))
    panel.edit_parameters();wait_for(app,lambda:not panel.runner.isRunning());n,a=panel.selected_asset()
    assert [p["offset"] for p in a["section"]["pipes"]]==pytest.approx([-1.6,1.6])
    assert not panel._cover_confirmed(a,n,panel._cover_request())
    panel.auto_delivery.setChecked(False)
    panel.start_calculation();wait_for(app,lambda:not panel.runner.isRunning());n,a=panel.selected_asset()
    assert panel._valid,panel.messages.toPlainText()
    assert [p["offset"] for p in a["section"]["pipes"]]==pytest.approx([-1.6,1.6])
    assert panel._cover_confirmed(a,n,panel._cover_request())
    actual=covered(ui,terrain_file,monkeypatch,multi=True,explicit=True);n,a=actual.selected_asset()
    assert a["cover_pipe_layout_mode"]=="explicit_offsets"
    a["section"]["pipe_spacing"]=2.
    with pytest.raises(ValueError,match="真实逐管横向偏距"):actual.generate_cover()
    assert [p["offset"] for p in a["section"]["pipes"]]==[3.,4.7]


def test_material_and_slope_edit_preserve_valid_confirmation_without_new_preview(ui,terrain_file,monkeypatch):
    app,_,_,_=ui;panel=covered(ui,terrain_file,monkeypatch)
    binding=deepcopy(panel.selected_asset()[1]["cover_confirmation"])
    def edit(d):
        d.fields["construction.excavation_slope_left"].setText("1.2")
        box=d.pipe_table.cellWidget(0,3);box.setCurrentIndex(box.findData("concrete"))
    preview_decision(monkeypatch,False,edit=edit)
    monkeypatch.setattr(panel,"generate_cover",lambda:pytest.fail("non-height edit forced cover reconfirmation"))
    panel.edit_parameters();wait_for(app,lambda:not panel.runner.isRunning());n,a=panel.selected_asset()
    assert a["cover_confirmation"]==binding and panel._cover_confirmed(a,n,panel._cover_request())


def test_confirmation_survives_saved_reopen_with_same_resource_bytes_and_no_tin(ui,terrain_file,monkeypatch):
    app,create,_,_=ui;panel=covered(ui,terrain_file,monkeypatch);saved=panel.to_project_dict()
    restored=create();restored.from_project_dict(json.loads(json.dumps(saved,default=str)))
    assert restored._tin is None
    n,a=restored.selected_asset();assert restored._cover_confirmed(a,n,restored._cover_request())
    QTest.mouseClick(restored.calculate_button,Qt.LeftButton);wait_for(app,lambda:not restored.runner.isRunning())
    assert restored._valid,restored.messages.toPlainText()


def test_algorithm_update_rebuilds_cover_without_overwriting_previous_axis_before_run(ui,terrain_file,monkeypatch):
    from 土石方计算.services import workbench_identity
    panel=covered(ui,terrain_file,monkeypatch)
    network,asset=panel.selected_asset();axis=deepcopy(asset["design_profile"])
    monkeypatch.setattr(workbench_identity,"COMPUTATION_CONTRACT","future_corrected_pipe_sections")
    monkeypatch.setattr(workbench_identity, "_CURRENT_COMPATIBLE_CONTRACTS",
                        {*workbench_identity._CURRENT_COMPATIBLE_CONTRACTS, workbench_identity.COMPUTATION_CONTRACT})
    assert not panel._cover_confirmed(asset,network,panel._cover_request())
    assert asset["design_profile"]==axis
    panel.auto_delivery.setChecked(False)
    panel.start_calculation();wait_for(ui[0],lambda:not panel.runner.isRunning())
    assert panel._valid,panel.messages.toPlainText()
    network,updated=panel.selected_asset()
    assert updated["cover_confirmation"]["confirmation_source"]=="user_parameter_batch"
    assert panel._cover_confirmed(updated,network,panel._cover_request())


def test_changed_terrain_reimport_invalidates_previous_confirmation(ui,terrain_file,tmp_path,monkeypatch):
    app,_,_,_=ui;panel=covered(ui,terrain_file,monkeypatch)
    n,a=panel.selected_asset();assert panel._cover_confirmed(a,n,panel._cover_request())
    other=tmp_path/"changed.npz"
    with np.load(terrain_file) as raw:points=raw["points"].copy();faces=raw["triangles"].copy()
    points[:,2]=11.;np.savez(other,points=points,triangles=faces)
    panel.load_terrain_path(other);wait_for(app,lambda:not panel.runner.isRunning())
    assert not panel._cover_confirmed(a,n,panel._cover_request())


def test_worker_checks_actual_ensured_terrain_before_any_quantity_calculation(ui,terrain_file,monkeypatch):
    from 土石方计算.services import workbench_calculator as core
    app,_,_,_=ui;panel=covered(ui,terrain_file,monkeypatch)
    actual=panel._ensure_tin
    def different(token,request):
        tin=deepcopy(actual(token,request));tin.import_report["cache_sha256"]="f"*64;return tin
    monkeypatch.setattr(panel,"_ensure_tin",different)
    seen=[]
    calculate=core.calculate_workbench
    request=panel._cover_request()
    def checked(tin, prepared, **kwargs):
        owner=prepared["networks"][0]
        candidate=owner["assets"][0]
        assert candidate["cover_confirmation"]["confirmation_source"]=="user_parameter_batch"
        seen.append(panel._cover_confirmed(candidate,owner,request,tin))
        return calculate(tin,prepared,**kwargs)
    monkeypatch.setattr(core,"calculate_workbench",checked)
    panel.auto_delivery.setChecked(False)
    panel.start_calculation();wait_for(app,lambda:not panel.runner.isRunning())
    assert seen==[True] and panel._valid,panel.messages.toPlainText()


@pytest.mark.parametrize("changed",["project","parameters","terrain"])
def test_late_cover_generation_cannot_apply_to_new_context(ui,terrain_file,monkeypatch,changed):
    from 土石方计算.services import design_profiles as profiles
    app,_,releases,_=ui;panel=covered(ui,terrain_file,monkeypatch);n,a=panel.selected_asset();old=deepcopy(a["design_profile"])
    entered=threading.Event();gate=threading.Event();releases.append(gate);actual=profiles.generate_cover_profile
    def blocked(*args,**kwargs):entered.set();gate.wait(5);return actual(*args,**kwargs)
    monkeypatch.setattr(profiles,"generate_cover_profile",blocked);panel.generate_cover();wait_for(app,entered.is_set)
    if changed=="project":panel.project_id="new-project"
    elif changed=="parameters":a["construction"]["cover_depth"]=2.
    else:panel._terrain_identity["cache_sha256"]="e"*64
    gate.set();wait_for(app,lambda:not panel.runner.isRunning())
    assert a["design_profile"]==old and "迟到预览" in panel.messages.toPlainText()


def test_explicit_query_after_parameter_change_does_not_reuse_old_exact_section(ui,terrain_file,monkeypatch):
    app,_,_,_=ui;panel=ready(ui,terrain_file);_,a=panel.selected_asset()
    old=deepcopy(panel._section_groups[a["asset_id"]]);station=old[0]["station"]
    preview_decision(monkeypatch,True,edit=lambda d:d.fields["section.wall_thickness_left"].setText(".4"))
    panel.station_spin.setValue(station);panel.edit_parameters();wait_for(app,lambda:not panel.runner.isRunning())
    assert not panel._valid and panel._section_groups[a["asset_id"]]==old
    assert panel._records[0]["structure_geometry"]["outer"]!=old[0]["structure_geometry"]["outer"]
    assert "未加入积分" in panel.section_label.text()
