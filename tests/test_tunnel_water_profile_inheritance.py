"""Tunnel construction follows the current hydraulic source and selected rock class."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.construction_defaults import apply_assumed_construction
from 土石方计算.services.section_geometry import section_structure
from 土石方计算.services.tunnel_source_parameters import apply_tunnel_lining_option, refresh_tunnel_source_parameters
from 土石方计算.services.workbench_calculator import calculate_workbench


def source(*, selected=None, explicit=False):
    params={"B":4.,"H_total":3.,"H_straight":1.,"theta_deg":180.}
    if selected:params["rock_class"]=selected
    if explicit:params.update(t0=.5,t=.3,shotcrete_thickness=0.,excavation_clearance=0.)
    return {"merged_panel":{"calculated_nodes":[{"profile_row_id":f"tunnel-{i}","name":"实际洞段",
        "structure_type":"隧洞-圆拱直墙型","x":float(i*10),"y":0.,"station_MC":float(i*10),
        "bottom_elevation":5.,"structure_height":3.,"top_elevation":8.,"section_params":deepcopy(params)}
        for i in (0,1)],"extra_caches":{"custom_rock_lining":{"III类":{"t0":.5,"t":.3},"IV类":{"t0":.7,"t":.4}}}}}


def imported(**kwargs):
    data=import_workbench_project(source(**kwargs))
    return data,data["networks"][0]["assets"][0]


def test_missing_tunnel_layers_use_confirmed_defaults_without_selecting_rock_class():
    data,asset=imported()
    apply_assumed_construction(data)
    assert asset["section"]["inner_height"]==3.
    assert asset["section"]["inner_width"]==4.
    assert asset["section"]["lining_thickness"] == .3
    assert asset["section"]["base_thickness"] == .3
    assert asset["section"]["shotcrete_thickness"] == 0.
    assert asset["construction"]["excavation_clearance"] == 0.
    assert asset["source_tunnel_lining_selection_required"] is False
    assert "section.rock_class" not in asset["missing_fields"]
    assert "rock_class" not in asset["section"]


def test_selected_source_layers_survive_confirmed_tunnel_defaults():
    data, asset = imported(selected="IV类")
    apply_assumed_construction(data)
    assert asset["section"]["base_thickness"] == .7
    assert asset["section"]["lining_thickness"] == .4
    assert asset["section"]["shotcrete_thickness"] == 0.
    assert asset["construction"]["excavation_clearance"] == 0.


def test_explicit_source_fields_and_zero_allowances_survive_import_and_defaults():
    raw=source(explicit=True)
    before=deepcopy(raw)
    data=import_workbench_project(raw)
    apply_assumed_construction(data)
    asset=data["networks"][0]["assets"][0]
    assert raw==before
    assert asset["section"]["base_thickness"]==.5
    assert asset["section"]["lining_thickness"]==.3
    assert asset["section"]["shotcrete_thickness"]==0.
    assert asset["construction"]["excavation_clearance"]==0.
    assert not asset["source_tunnel_lining_selection_required"]


def test_selected_class_reads_current_library_after_source_change():
    _,old=imported(selected="III类")
    assert old["section"]["base_thickness"]==.5
    assert old["section"]["lining_thickness"]==.3
    raw=source()
    raw["merged_panel"]["extra_caches"]["custom_rock_lining"]["III类"]={"t0":.6,"t":.45}
    new=import_workbench_project(raw)["networks"][0]["assets"][0]
    refresh_tunnel_source_parameters(new,old)
    assert new["section"]["base_thickness"]==.6
    assert new["section"]["lining_thickness"]==.45
    assert new["section"]["rock_class"]=="III类"
    assert not new["source_tunnel_lining_selection_required"]
    assert {"section.base_thickness","section.lining_thickness"}<=set(new["source_tunnel_parameter_paths"])
    for row in raw["merged_panel"]["calculated_nodes"]:row["section_params"]["t0"]=.8
    explicit=import_workbench_project(raw)["networks"][0]["assets"][0]
    refresh_tunnel_source_parameters(explicit,old)
    assert explicit["section"]["base_thickness"]==.8
    assert explicit["section"]["lining_thickness"]==.45


def test_old_program_defaults_do_not_resolve_an_unselected_source_library():
    _,new=imported()
    refresh_tunnel_source_parameters(new,{"section":{"lining_thickness":.3,"base_thickness":.3}})
    assert new["source_tunnel_lining_selection_required"]
    assert "lining_thickness" not in new["section"]
    assert {"section.base_thickness","section.lining_thickness"}<=set(new["source_tunnel_parameter_paths"])


def test_removed_class_stays_pending_and_manual_values_survive_missing_source_thickness():
    _,old=imported(selected="III类")
    raw=source()
    raw["merged_panel"]["extra_caches"]["custom_rock_lining"].pop("III类")
    new=import_workbench_project(raw)["networks"][0]["assets"][0]
    refresh_tunnel_source_parameters(new,old)
    assert new["source_tunnel_lining_selection_required"]
    assert new["tunnel_lining_selection_mode"]=="pending"
    assert "lining_thickness" not in new["section"]
    assert {"section.base_thickness","section.lining_thickness"}<=set(new["source_tunnel_parameter_paths"])
    old["tunnel_lining_selection_mode"]="manual"
    old["section"].update(base_thickness=.66,lining_thickness=.36)
    refresh_tunnel_source_parameters(new,old)
    assert not new["source_tunnel_lining_selection_required"]
    assert new["tunnel_lining_selection_mode"]=="manual"
    assert new["section"]["base_thickness"]==.66
    assert new["section"]["lining_thickness"]==.36


def test_source_project_save_reopen_keeps_library_and_explicit_node_parameters(tmp_path):
    from app_渠系计算前端.project_codec import ProjectCodec
    from 推求水面线.models.data_models import ChannelNode
    raw=source(selected="IV类",explicit=True)
    row=raw["merged_panel"]["calculated_nodes"][0]
    node=ChannelNode.from_project_dict(row)
    assert node.to_project_dict()["section_params"]["t0"]==.5
    target=tmp_path/"current_water.qxproj"
    target.write_text(json.dumps(ProjectCodec.normalize(raw)),encoding="utf8")
    restored=ProjectCodec.read(target)
    assert restored["merged_panel"]["extra_caches"]==raw["merged_panel"]["extra_caches"]
    asset=import_workbench_project(restored)["networks"][0]["assets"][0]
    assert asset["section"]["base_thickness"]==.5
    assert asset["section"]["lining_thickness"]==.3
    assert asset["section"]["rock_class"]=="IV类"


def test_arch_floor_and_wall_arch_lining_have_independent_analytical_areas():
    _,asset=imported(explicit=True)
    geometry=section_structure(asset,arc_segments=4096)
    expected=math.pi/2*((2.+.3)**2-2.**2)+2*.3*1.+(4.+2*.3)*.5
    assert geometry["outer"].bounds[1]==pytest.approx(-.5)
    assert geometry["outer"].bounds[3]==pytest.approx(3.3)
    assert geometry["materials"]["concrete"].area==pytest.approx(expected,rel=1e-6)
    assert geometry["materials"]["concrete"].intersection(geometry["net_void"]).area<1e-10


def test_curved_invert_unequal_thickness_and_independent_wall_changes_stay_explicit():
    _,asset=imported(explicit=True)
    asset["section"].update(wall_thickness_left=.4)
    with pytest.raises(ValueError,match="连接构造"):
        section_structure(asset)
    asset["section_type"]="circular_tunnel"
    asset["section"]={"inner_diameter":3.,"base_thickness":.5,"lining_thickness":.3,"shotcrete_thickness":0.}
    with pytest.raises(ValueError,match="底弧变厚连接构造"):
        section_structure(asset)


@pytest.fixture
def editor(monkeypatch):
    app=QApplication.instance() or QApplication([])
    warnings=[]
    monkeypatch.setattr("app_渠系计算前端.earthwork.workbench_parameters.input_warning",
                        lambda parent, title, message, field: warnings.append(message))
    yield app,warnings
    app.processEvents()


def test_workbench_class_choice_and_manual_thickness_roundtrip(editor):
    app,warnings=editor
    _,asset=imported()
    dialog=AssetParameterDialog(asset)
    try:
        dialog.accept()
        assert dialog.result()!=QDialog.Accepted and warnings
        dialog.tunnel_lining_choice.setCurrentIndex(dialog.tunnel_lining_choice.findData("IV类"))
        assert dialog.fields["section.base_thickness"].text()=="0.7"
        assert dialog.fields["section.lining_thickness"].text()=="0.4"
        dialog.fields["section.shotcrete_thickness"].setText("0")
        dialog.fields["construction.excavation_clearance"].setText("0")
        dialog.accept()
        assert dialog.result()==QDialog.Accepted
        saved=json.loads(json.dumps(dialog.asset))
        assert saved["tunnel_lining_selection_mode"]=="source_library"
        reopened=AssetParameterDialog(saved)
        try:
            assert reopened.tunnel_lining_choice.currentData()=="IV类"
            reopened.tunnel_lining_choice.setCurrentIndex(reopened.tunnel_lining_choice.findData("manual"))
            reopened.fields["section.base_thickness"].setText("0.62")
            reopened.fields["section.lining_thickness"].setText("0.36")
            reopened.accept()
            assert reopened.result()==QDialog.Accepted
            assert reopened.asset["tunnel_lining_selection_mode"]=="manual"
            assert reopened.asset["section"]["base_thickness"]==.62
            assert "rock_class" not in reopened.asset["section"]
        finally:reopened.close()
    finally:dialog.close();app.processEvents()


def test_water_profile_lining_editor_reopens_current_saved_values(editor):
    from types import SimpleNamespace
    from app_渠系计算前端.water_profile.cad_tools import SectionSummaryDialog
    app,_=editor
    panel=SimpleNamespace(_custom_rock_lining={"III类":{"t0":.63,"t":.42}})
    dialog=SectionSummaryDialog(None,[],None,panel=panel,config_only=True)
    try:
        bottom,wall=dialog._lining_edits["III类"]
        assert bottom.text()=="0.63"
        assert wall.text()=="0.42"
        assert dialog._read_rock_lining()["III类"]=={"t0":.63,"t":.42}
    finally:dialog.close();app.processEvents()


def test_regular_section_calculation_and_saved_export_follow_selected_thickness(tmp_path):
    from 土石方计算.io.section_exporter import export_section_result
    from openpyxl import load_workbook
    data,asset=imported(explicit=True)
    asset["construction"].update(bedding_thickness=0.,bedding_extension=0.,target_mode="restore_terrain")
    terrain=TINModel(np.array([[-20.,-20.,20.],[30.,-20.,20.],[30.,20.,20.],[-20.,20.,20.]]),np.array([[0,1,2],[0,2,3]]))
    accuracy={"profile_step":5.,"arc_segments":512,"sampling_mode":"fixed"}
    _,before=calculate_workbench(terrain,data,accuracy=accuracy)
    apply_tunnel_lining_option(asset,"IV类")
    _,after=calculate_workbench(terrain,data,accuracy=accuracy)
    assert after["tunnel_lining_geometry_policy"]=="tunnel_source_t0_t_v1"
    assert after["inputs"]["tunnel_lining_geometry_policy"]==after["tunnel_lining_geometry_policy"]
    assert after["concrete_volume"]>before["concrete_volume"]
    assert after["excavation_volume"]>before["excavation_volume"]
    target=tmp_path/"tunnel.json"
    export_section_result(after,target)
    reopened=json.loads(target.read_text(encoding="utf8"))
    assert reopened["concrete_volume"]==after["concrete_volume"]
    assert reopened["inputs"]["workbench"]["networks"][0]["assets"][0]["section"]["base_thickness"]==.7
    exported=[]
    for name,payload in (("before",before),("after",after)):
        target=tmp_path/(name+".xlsx")
        export_section_result(payload,target)
        workbook=load_workbook(target,read_only=True,data_only=True)
        try:
            rows=list(workbook["结构形式汇总"].iter_rows(min_row=2, values_only=True))
            exported.append(sum(quantity for structure,item,unit,quantity in rows
                                if "隧洞" in structure and item=="结构混凝土" and unit=="m³"))
            assert exported[-1]==pytest.approx(payload["concrete_volume"])
            assert "分建筑物工程量" in workbook.sheetnames
        finally:workbook.close()
    assert exported[1]>exported[0]
