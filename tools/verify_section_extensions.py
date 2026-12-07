"""Saved-artifact acceptance for support schedules, DN and terrain-derived frames."""
from __future__ import annotations

from copy import deepcopy
import json
import math
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"outputs/section_extensions_20261019/acceptance"
OUT.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
os.environ["LOCALAPPDATA"]=str(OUT/"runtime_cache")

import numpy as np
import ezdxf
from openpyxl import load_workbook
from PySide6.QtGui import QFont,QFontDatabase
from PySide6.QtWidgets import QApplication

from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
from app_渠系计算前端.earthwork.project_resources import prepare_project_resources
from app_渠系计算前端.earthwork.engineering_drawings_dialog import ConstructionSectionWorkspace
from app_渠系计算前端.earthwork.slope_support_dialog import SlopeSupportDialog
from app_渠系计算前端.earthwork.aqueduct_substructure_dialog import AqueductSubstructureDialog
from app_渠系计算前端.project_codec import ProjectCodec
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.aqueduct_frames import generate_aqueduct_frames
from 土石方计算.services.construction_defaults import apply_assumed_construction
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.pipe_dimensions import mark_imported_pipe_diameter
from 土石方计算.services.workbench_calculator import calculate_workbench
from 土石方计算.io.workbench_drawings import save_xlsx,save_dxf
from 土石方计算.io.independent_terrain import save_terrain,load_terrain,file_sha256


def line(start,end):
    return NetworkAlignment([{"kind":"line","station_start":start,"station_end":end,
        "length":end-start,"start_xy":[0.,0.],"end_xy":[end-start,0.],"tangent_angle":0.}],[],start_station=start).to_dict()


def ground():
    p=np.array([[-5.,-10.,0.],[45.,-10.,0.],[45.,10.,0.],[-5.,10.,0.]])
    p[:,2]=2.+.1*p[:,0]+.2*p[:,1]
    return TINModel(p,np.array([[0,1,2],[0,2,3]]))


def source(asset,alignment):
    return {"test_only":True,"project_name":"支护 DN 排架功能验收 TEST",
        "networks":[{"network_id":"test","name":"明确人工测试线","alignment":alignment,"assets":[asset]}],
        "pits":[],"excluded":[],"diagnostics":[]}


def supports():
    def rates(values):
        return [{"component_id":key,"quantity_per_m":value} for key,value in values.items()]
    template={"id":"test_B","type":"B","name":"TEST每米框格梁清单",
        "per_m_items":rates(dict(vegetation=4.,frame_beam=.2,planting_soil=.1,frame_rebar=1.,drain_concrete=.38))}
    return {"slope_support_templates":[template],"slope_support_rows":[
        {"id":"test_A","type":"A","name":"TEST草皮段","length_m":10.,"parameters":{"slope_width_m":3.}},
        {"id":"test_B_row","type":"B","name":"TEST框格梁段","length_m":12.,"template_id":"test_B"},
        {"id":"test_C","type":"C","name":"TEST锚喷双侧","length_m":20.,"side_count":2,
            "parameters":{"slope_width_m":4.},"per_m_items":rates(dict(anchors_3m=6.,pvc_drainage=2.,anchor_grouting=.01))},
        {"id":"test_D","type":"D","name":"TEST挂网锚喷","length_m":8.,"parameters":{"slope_width_m":10.},
            "per_m_items":rates(dict(anchors_3m=4.,anchors_6m=6.,pvc_drainage=.6,anchor_grouting=.01,mesh_lap_loss=.5))}]}


def save_case(name,data,tin):
    folder=OUT/name;folder.mkdir(exist_ok=True)
    terrain_path=folder/"人工测试地形.npz";save_terrain(tin,terrain_path);tin=load_terrain(terrain_path)
    _,payload=calculate_workbench(tin,data,accuracy={"profile_step":10.,"arc_segments":128})
    payload["test_only"]=True
    assert payload["inputs"]["accuracy"]["overlap_policy"]=="independent_sections"
    (folder/"已计算输入与结果.json").write_text(json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    xlsx=folder/"测试工程量.xlsx";dxf=folder/"测试施工断面.dxf"
    excel_audit=save_xlsx(payload,xlsx)
    dxf_audit=save_dxf(payload,dxf,all_sections=True)
    assert dxf_audit["supplementary_quantities"]["saved_texts_exact"]
    assert not ezdxf.readfile(dxf).audit().has_errors
    saved=load_workbook(xlsx,read_only=True,data_only=True)
    assert "管道直径依据" in saved.sheetnames if "DN" in name else "渡槽排架柱高" in saved.sheetnames
    if data.get("slope_support_rows"):
        assert saved["支护计量设置"].max_row==5
        headers=[c.value for c in saved["材料构件工程量"][1]]
        formula_index=headers.index("计量公式")
        records=list(saved["材料构件工程量"].iter_rows(min_row=2,values_only=True))
        assert any(r[formula_index] and "length_m" in str(r[formula_index]) for r in records)
    saved.close()
    panel=SectionWorkbenchPanel();panel.load_result(payload)
    packed={"version":"2.0","earthwork_panel":panel.to_project_dict()}
    target=folder/"测试工程.qxproj";packed=prepare_project_resources(packed,target)
    target.write_text(json.dumps(packed,ensure_ascii=False,allow_nan=False),encoding="utf8")
    restored=ProjectCodec.read(str(target))["earthwork_panel"]
    assert restored["last_result"]["quantity_items"]==payload["quantity_items"]
    second=SectionWorkbenchPanel();second.from_project_dict(restored)
    assert second._valid and second.export_button.isEnabled()
    assert second.to_project_dict()["workbench_inputs"]==restored["workbench_inputs"]
    # Reopened generated frames must pass current source/TIN validation and
    # reproduce quantities, rather than merely keeping old columns on screen.
    _,again=calculate_workbench(tin,second._inputs,accuracy={"profile_step":10.,"arc_segments":128})
    assert again["quantity_items"]==payload["quantity_items"]
    second.resize(1420,900);second.show();QApplication.processEvents()
    assert second.grab().save(str(folder/"工作台保存重开.png"))
    for widget in (panel,second): widget.shutdown();widget.close();widget.deleteLater()
    QApplication.processEvents()
    return payload,{"test_only":True,"project":str(target),"input_hash":payload["input_hash"],
        "quantity_items":len(payload["quantity_items"]),"sections":len(payload["sections"]),
        "save_reopen_and_recalculate":True,"excel":excel_audit,"dxf":dxf_audit,
        "files":[{"name":p.name,"sha256":file_sha256(p)} for p in folder.iterdir() if p.is_file()]}


def main():
    app=QApplication.instance() or QApplication([])
    for font in ("msyh.ttc","arial.ttf","simhei.ttf"):
        path=Path("C:/Windows/Fonts")/font
        if path.is_file():QFontDatabase.addApplicationFont(str(path))
    app.setFont(QFont("Microsoft YaHei",9))
    pipe={"asset_id":"test_pipe","name":"TEST DN1400埋管","kind":"pipe","section_type":"circular_culvert",
        "station_start":0.,"station_end":10.,"section":{"inner_diameter":1.4},
        "alignment":{"elevation_reference":"pipe_axis"},"profile_points":[{"station":0.,"elevation":.5},{"station":10.,"elevation":.5}],
        "construction":{"installation_mode":"buried","burial_mode":"actual_axis","bedding_thickness":0.,"bedding_extension":0.}}
    mark_imported_pipe_diameter(pipe)
    data=source(pipe,line(0.,10.));data.update(supports());apply_assumed_construction(data)
    p,pipe_audit=save_case("DN与四型支护_TEST",data,ground())
    assert p["slope_support"]["scope_complete"]
    support_concrete=sum(x["quantity"] for x in p["quantity_items"] if x.get("support_row_id") and x["unit"]=="m3" and x["material"] in {"concrete","shotcrete"})
    assert math.isclose(support_concrete,57.,abs_tol=1e-8)
    assert math.isclose(p["all_concrete_volume"],57.,abs_tol=1e-8)
    assert not any(x["component_id"].startswith("pipe_wall") for x in p["quantity_items"])
    assert p["concrete_volume"]==0.
    editor=SlopeSupportDialog(data);editor.resize(1160,810);editor.show();editor._select_row(2)
    app.processEvents();assert editor.grab().save(str(OUT/"支护按长度与每米清单.png"));editor.reject()
    aqueduct={"asset_id":"test_aqueduct","name":"TEST双柱排架渡槽","kind":"aqueduct","section_type":"aqueduct_rectangular",
        "station_start":100.,"station_end":140.,"profile_points":[{"station":100.,"elevation":10.},{"station":140.,"elevation":10.4}],
        "section":{"inner_width":2.,"inner_height":2.,"base_thickness":.3,"wall_thickness_left":.3,"wall_thickness_right":.3},
        "construction":{"working_space_left":0.,"working_space_right":0.,"bedding_thickness":0.,"bedding_extension":0.,
            "target_mode":"restore_terrain","excavation_slope_left":0.,"excavation_slope_right":0.}}
    layout={"mode":"explicit","stations":[110.,130.],"invert_to_column_top_m":.6,"foundation_top_offset_m":.2,
        "columns":[{"column_id":"left","name":"左柱","offset":-2.,"width":.4,"length":.5,"material":"concrete","grade":"C30"},
            {"column_id":"right","name":"右柱","offset":2.,"width":.4,"length":.5,"material":"concrete","grade":"C30"}]}
    aqueduct=generate_aqueduct_frames(aqueduct,ground(),layout=layout,alignment=line(100.,140.))
    frame_data=source(aqueduct,line(100.,140.))
    p,frame_audit=save_case("渡槽逐柱取高_TEST",frame_data,ground())
    expected=sum(m["width"]*(m["station_end"]-m["station_start"])*(m["top_elevation"]-m["bottom_elevation"])
        for m in aqueduct["section"]["discrete_components"])
    actual=sum(x["quantity"] for x in p["quantity_items"] if x["component_id"].startswith("aqueduct_frame_"))
    assert math.isclose(actual,expected,abs_tol=1e-8)
    editor=AqueductSubstructureDialog(aqueduct,ground(),alignment=line(100.,140.));editor.show();assert editor.preview()
    app.processEvents();assert editor.grab().save(str(OUT/"渡槽逐柱高程预览.png"));editor.reject()
    board=ConstructionSectionWorkspace(inputs=frame_data,terrain=ground());board.show();app.processEvents()
    assert board.support_button.isEnabled()
    board.aqueduct_component_choice.setCurrentIndex(board.aqueduct_component_choice.findData("columns"))
    assert board.frame_button.isEnabled() and board.frame_button.isVisibleTo(board)
    assert board.grab().save(str(OUT/"看板新增入口.png"));board.close();board.runner.wait(3000)
    report={"status":"passed","notice":"软件流程验收；人工测试地形及显式测试构造，不代表工程设计核定或全线数量验收",
        "support_concrete_m3":support_concrete,"frame_column_concrete_m3":actual,"cases":[pipe_audit,frame_audit]}
    (OUT/"验收回读.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps({"status":"passed","support_concrete_m3":support_concrete,"frame_column_concrete_m3":actual,
        "projects":[pipe_audit["project"],frame_audit["project"]]},ensure_ascii=False))


if __name__=="__main__":main()
