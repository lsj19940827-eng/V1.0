"""Saved-artifact acceptance of source schemes on explicitly synthetic projects."""
from __future__ import annotations
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
OUT=ROOT/"outputs/section_board_redesign_20261018/end_to_end"
OUT.mkdir(parents=True,exist_ok=True)
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
os.environ["LOCALAPPDATA"]=str(OUT/"reopen_cache")

import numpy as np
import ezdxf
from PySide6.QtWidgets import QApplication
from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
from app_渠系计算前端.earthwork.project_resources import prepare_project_resources
from app_渠系计算前端.project_codec import ProjectCodec
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.section_scheme_catalog import load_section_schemes
from 土石方计算.services.section_scheme_bindings import apply_section_scheme,validate_section_scheme_bindings
from 土石方计算.services.workbench_calculator import calculate_workbench,query_workbench_section
from 土石方计算.io.independent_terrain import save_terrain,load_terrain,file_sha256
from 土石方计算.io.workbench_drawings import save_xlsx,save_dxf


def source(typ,section,length,elevation,kind):
    return {"test_only":True,"project_name":"断面看板功能验收（人工测试地形）",
        "networks":[{"network_id":"test-route","name":"功能验收测试线",
            "alignment":build_ip_alignment([{"x":0.,"y":0.},{"x":length,"y":0.}]),
            "assets":[{"asset_id":"test-asset","name":"功能验收断面","kind":kind,"section_type":typ,
                "station_start":0.,"station_end":length,"section":section,
                "profile_points":[{"station":0.,"elevation":elevation},{"station":length,"elevation":elevation}],
                "construction":{"installation_mode":"buried","burial_mode":"actual_axis",
                    "working_space_left":.5,"working_space_right":.5,"excavation_slope_left":1.,"excavation_slope_right":1.,
                    "bedding_thickness":0.,"bedding_extension":0.,"bank_top_width_left":.5,"bank_top_width_right":.5,
                    "bank_slope_left":1.5,"bank_slope_right":1.5,"target_mode":"union_terrain" if kind=="open_channel" else "restore_terrain"}}]}],
        "pits":[],"excluded":[],"diagnostics":[]}


def plane(length,base,slope=0.):
    points=np.array([[-50.,-50.,base+50*slope],[length+50.,-50.,base-(length+50)*slope],
        [length+50.,50.,base-(length+50)*slope],[-50.,50.,base+50*slope]])
    return TINModel(points,np.array([[0,1,2],[0,2,3]]))


def adopt(data,chosen,start,end,overrides=None):
    return apply_section_scheme(data,route_id="test-route",asset_id="test-asset",scheme=chosen,
        station_start=start,station_end=end,overrides=overrides)


def save_case(name,data,tin,step):
    folder=OUT/name;folder.mkdir(exist_ok=True)
    terrain_path=folder/"人工测试地形.npz"
    save_terrain(tin,terrain_path);tin=load_terrain(terrain_path)
    _,payload=calculate_workbench(tin,data,accuracy={"profile_step":step,"arc_segments":128})
    payload["test_only"]=True
    assert payload["inputs"]["accuracy"]["overlap_policy"]=="independent_sections"
    assert payload["inputs"]["accuracy"]["sampling_mode"]=="fixed"
    assert payload["section_scheme_binding_validation"]["valid"]
    assert payload["quantity_scope_complete"] is False
    result_path=folder/"测试算量快照.json"
    result_path.write_text(json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    saved=json.loads(result_path.read_text(encoding="utf8"))
    assert saved["input_hash"]==payload["input_hash"] and saved["quantity_items"]==payload["quantity_items"]
    save_xlsx(saved,folder/"测试工程量.xlsx")
    save_dxf(saved,folder/"测试断面.dxf",all_sections=True,include_plan=True,include_profile=True)
    drawing=ezdxf.readfile(folder/"测试断面.dxf")
    assert not drawing.audit().has_errors
    assert len(drawing.modelspace())>0
    panel=SectionWorkbenchPanel()
    panel.load_result(payload)
    project={"version":"2.0","earthwork_panel":panel.to_project_dict()}
    target=folder/"测试工程.qxproj"
    packed=prepare_project_resources(project,target)
    target.write_text(json.dumps(packed,ensure_ascii=False,allow_nan=False),encoding="utf8")
    reopened=ProjectCodec.read(str(target))["earthwork_panel"]
    assert validate_section_scheme_bindings(reopened["workbench_inputs"])["valid"]
    assert reopened["last_result"]["input_hash"]==payload["input_hash"]
    assert reopened["last_result"]["quantity_items"]==payload["quantity_items"]
    second=SectionWorkbenchPanel();second.from_project_dict(reopened)
    assert second._result["quantity_items"]==payload["quantity_items"]
    assert len(second._inputs["section_scheme_bindings"])==len(data["section_scheme_bindings"])
    for widget in (panel,second):
        widget.shutdown();widget.close();widget.deleteLater()
    QApplication.processEvents()
    return payload,{"test_case":name,"test_only":True,"input_hash":payload["input_hash"],
        "sections":len(payload["sections"]),"bindings":len(data["section_scheme_bindings"]),
        "terrain_cases":sorted({r.get("terrain_case",{}).get("code","") for r in payload["sections"]}),
        "save_reopen":True,"xlsx_readback":True,"dxf_audit_errors":0,
        "files":[{"path":str(p.relative_to(OUT)),"sha256":file_sha256(p)} for p in folder.iterdir() if p.is_file()]}


def main():
    app=QApplication.instance() or QApplication([])
    schemes={s["scheme_id"]:s for s in load_section_schemes()}
    channel=source("u_channel",{"inner_radius":.5,"inner_height":1.5,"u_arc_angle_degrees":152.,
        "u_side_angle_degrees":14.,"base_thickness":.08,"wall_thickness_left":.08,"wall_thickness_right":.08},20.,8.,"open_channel")
    channel=adopt(channel,schemes["mp_u_family"],0,20,{"section.fill_membrane_confirmed":True,"section.fill_membrane_mode":"with_membrane"})
    p,channel_report=save_case("U形渠地形自动变化_TEST",channel,plane(20,10.3,.17),5)
    assert {s["terrain_case"]["code"] for s in p["sections"]}=={"cut","mixed","fill"}
    assert sorted({s["station"] for s in p["sections"]})==[0,5,10,15,20]
    pipe=source("circular_siphon",{"inner_diameter":.5,"outer_diameter":.56,"wall_thickness":.03,"material":"steel"},300.,5.,"pressure_pipe")
    pipe=adopt(pipe,schemes["tzk_pipe_a"],0,300)
    pipe=adopt(pipe,schemes["tzk_pipe_paddy"],120,180,{"construction.foundation_replacement_width":2.,"construction.foundation_replacement.side_slope":.5})
    pipe=adopt(pipe,schemes["tzk_pipe_d"],180,220)
    p,pipe_report=save_case("管道道路水田分段_TEST",pipe,plane(300,8.),20)
    assert [(a["station_start"],a["station_end"]) for a in pipe["networks"][0]["assets"]]==[(0,120),(120,180),(180,220),(220,300)]
    assert any(item["component_id"].startswith("pipe_wall_") and item["quantity"]>0 for item in p["quantity_items"])
    actual=query_workbench_section(plane(300,8.),pipe,"test-asset",180,"right")
    stored=next(s for s in p["sections"] if s["station"]==180 and s["side"]=="right")
    assert abs(actual["roles"]["excavation"]["area"]-stored["roles"]["excavation"]["area"])<1e-7
    report={"status":"passed","notice":"人工测试工程；用于核验软件流程，不代表现场工程设计成果",
        "cases":[channel_report,pipe_report],"source_catalog_sha256":file_sha256(ROOT/"土石方计算/resources/engineering_drawings/section_schemes.json")}
    (OUT/"验收回读.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0


if __name__=="__main__":raise SystemExit(main())
