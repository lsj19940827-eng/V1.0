"""Saved, reopened engineering samples for the crown/dedicated-structure change."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
sys.stdout.reconfigure(encoding="utf8")

from 土石方计算.io.independent_terrain import load_terrain,save_terrain
from 土石方计算.services.workbench_calculator import calculate_workbench
from 土石方计算.services.workbench_delivery import delivery_project_path, delivery_support_directory, save_workbench_delivery
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.adapters.workbench_sources import clip_plan_alignment
from app_渠系计算前端.project_codec import ProjectCodec

DEST=ROOT/"outputs/渠顶起坡与渡槽隧洞修订_20261016/最终验收_r2"


def read(path):return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def sha(path):
    with Path(path).open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()


def main():
    DEST.mkdir(parents=True,exist_ok=True)
    source=ROOT/"outputs/真实断面参与算量_20261016/马鹏_参数化真实构造/采用真实构造计算输入.json"
    original=read(source)
    route=original["networks"][0]
    selected=deepcopy(next(a for a in route["assets"] if a["section_type"]=="u_channel"
        and a["section"].get("component_specs") and a["station_end"]-a["station_start"]<150.))
    network={"network_id":"mapeng-real-crown","name":"马鹏真实地形局部核对",
        "alignment":clip_plan_alignment(NetworkAlignment.from_dict(route["alignment"]),
            selected["station_start"],selected["station_end"]),"assets":[selected],"test_only":True}
    actual={"networks":[network],"excluded":[],"pits":[],"test_only":True,
        "quantity_basis":{"label":"真实水面线与原地形局部验收，非全线更新成果"},
        "verification_source":{"path":str(source),"sha256":sha(source),
            "design_source":original.get("design_source"),"asset_id":selected["asset_id"]}}
    terrain_path=ROOT/"outputs/section_workbench_terrain_20261014/mapeng_combined_final.npz"
    tin=load_terrain(terrain_path,terrain_mode="combined")
    cases=[("马鹏真实U形局部",tin,actual)]

    # Independent analytical cases; these sizes are TEST input, not defaults.
    from 土石方计算.models.terrain import TINModel
    import numpy as np
    ground=TINModel(np.array([[-5.,-30.,6.],[15.,-30.,6.],[15.,30.,6.],[-5.,30.,6.]]),
                    np.array([[0,1,2],[0,2,3]]))
    demo_terrain=DEST/"解析TEST地形.npz";save_terrain(ground,demo_terrain)
    for typ,section,z,kind in (
        ("circular_tunnel",{"inner_diameter":3.,"lining_thickness":.3,"shotcrete_thickness":.1},0.,"tunnel"),
        ("aqueduct_rectangular",{"inner_width":2.,"inner_height":2.,"base_thickness":.2,
            "wall_thickness_left":.2,"wall_thickness_right":.2,
            "discrete_components":[{"component_id":"footing","name":"TEST基础","material":"concrete","grade":"C25",
                "station_start":4.,"station_end":6.,"offset":0.,"width":4.,"bottom_elevation":4.,"top_elevation":5.,"excavate":True},
                {"component_id":"pier","name":"TEST墩身","material":"concrete","grade":"C25",
                "station_start":4.5,"station_end":5.5,"offset":0.,"width":1.,"bottom_elevation":5.,"top_elevation":9.8,"excavate":False}]},10.,"aqueduct")):
        section["quantity_rules"]=[{"id":"drain_test" if kind=="tunnel" else "bearing_test",
            "name":"TEST排水孔" if kind=="tunnel" else "TEST支座","material":"other",
            "unit":"m" if kind=="tunnel" else "count","length_m":3.,"count":4}]
        asset={"asset_id":typ,"name":"解析TEST_"+typ,"section_type":typ,"kind":kind,
            "station_start":0.,"station_end":10.,"section":section,
            "profile_points":[{"station":0.,"elevation":z},{"station":10.,"elevation":z}],
            "construction":{"excavation_clearance":.1,"bedding_thickness":0.,"bedding_extension":0.,
                "working_space_left":0.,"working_space_right":0.,"excavation_slope_left":0.,"excavation_slope_right":0.,
                "working_space_front":0.,"working_space_back":0.,"excavation_slope_front":0.,"excavation_slope_back":0.,
                "target_mode":"restore_terrain"}}
        alignment=NetworkAlignment([{"kind":"line","station_start":0.,"station_end":10.,"length":10.,
            "start_xy":[0.,0.],"end_xy":[10.,0.],"tangent_angle":0.}],[])
        inputs={"networks":[{"network_id":typ,"name":"解析TEST","alignment":alignment,"assets":[asset],"test_only":True}],
            "test_only":True,"quantity_basis":{"label":"参数化结构解析TEST，非实际工程数量"}}
        cases.append((typ,load_terrain(demo_terrain),inputs))

    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFont,QFontDatabase
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
    from matplotlib import rcParams
    rcParams["font.sans-serif"]=["Microsoft YaHei"]
    app=QApplication.instance() or QApplication([])
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    app.setFont(QFont("Microsoft YaHei",9))
    audits=[]
    for name,terrain,inputs in cases:
        print("正在计算与保存："+name,flush=True)
        result,payload=calculate_workbench(terrain,inputs,accuracy={"arc_segments":256,
            "profile_step":10.,"relative_tolerance":.03,"absolute_tolerance":1.,"max_refinements":3})
        directory=DEST/name
        save_workbench_delivery(payload,directory,drawing_options={"interval":10.,"all_sections":False,"paper":"A3","scale":100})
        state=ProjectCodec.read(delivery_project_path(directory))["earthwork_panel"]
        assert not state.get("resource_issues")
        assert state["last_result"]["quantity_items"]==payload["quantity_items"]
        panel=SectionWorkbenchPanel()
        try:
            panel.resize(1660,1040);panel.from_project_dict(state);panel.show();app.processEvents()
            assert panel._valid and panel.export_button.isEnabled()
            panel.slider.setValue(len(panel._records)//2);panel.canvas.draw();app.processEvents()
            assert panel.grab().save(str(DEST/f"{name}_保存重开断面.png"))
        finally:panel.shutdown();panel.close();panel.deleteLater();app.processEvents()
        audits.append({"name":name,"status":"PASS","scope":inputs["quantity_basis"]["label"],
            "input_hash":payload["input_hash"],"sections":len(payload["sections"]),
            "volumes":{k:payload[k] for k in ("excavation_volume","backfill_volume","concrete_volume","all_concrete_volume")},
            "quantity_item_count":len(payload["quantity_items"]),"project_saved_reopened":True,
            "main_program_current":True,"source_sha256":sha(source) if name.startswith("马鹏") else None,
            "drawing_audit":read(delivery_support_directory(directory)/"施工断面.dxf.audit.json")})
    backend_files=["土石方计算/services/section_geometry.py","土石方计算/services/dedicated_structure_geometry.py",
        "土石方计算/services/workbench_calculator.py","土石方计算/services/network_section_calculator.py",
        "土石方计算/services/aqueduct_components.py","土石方计算/services/workbench_identity.py",
        "app_渠系计算前端/earthwork/workbench_parameters.py","app_渠系计算前端/earthwork/workbench_panel.py",
        "土石方计算/io/workbench_drawings.py"]
    (DEST/"保存重开验收.json").write_text(json.dumps({"status":"PASS","cases":audits,
        "backend_sha256":{p:sha(ROOT/p) for p in backend_files}},ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps([{k:v for k,v in a.items() if k!="drawing_audit"} for a in audits],ensure_ascii=False),flush=True)


if __name__=="__main__":main()
