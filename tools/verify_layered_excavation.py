"""Reproduce a bounded TEST on real Mapeng terrain and native workbench state."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
sys.stdout.reconfigure(encoding="utf8")

import numpy as np

SOURCE=ROOT/"outputs/马鹏全线新规则重算_20261016/本次全线计算输入.json"
TERRAIN=ROOT/"outputs/section_workbench_terrain_20261014/mapeng_combined_final.npz"
DIRECTORY=ROOT/"outputs/覆盖层基岩分层放坡_20261016"
ASSET_ID="design-dec277d27a016cff-4572.922-4620.710"
START,END=4575.,4600.
ASSUMPTION="TEST：仅马鹏普通明挖结构真实地形短段验收；覆盖层竖直厚度2m、覆盖层坡1:1、基岩坡1:0.5均为验收假定；不得作为正式全线工程量。"
ACCURACY={"profile_step":5.,"relative_tolerance":.01,"absolute_tolerance":1.,
          "per_asset_relative_tolerance":.01,"per_asset_absolute_tolerance":1.,
          "max_refinements":3,"arc_segments":128,"lateral_step":.5,"chord_tolerance":.02,
          "terrain_event_policy":"regular","material_joint_policy":"section_union","lateral_refinement":False}
LAYERS={"excavation_layer_mode":"surface_thickness","overburden_thickness":2.,
        "overburden_slope_left":1.,"overburden_slope_right":1.,
        "bedrock_slope_left":.5,"bedrock_slope_right":.5}
SOURCE_MODULES=("土石方计算/services/contracts.py","土石方计算/services/construction_rules.py",
    "土石方计算/services/layered_excavation.py","土石方计算/services/section_geometry.py",
    "土石方计算/services/network_section_calculator.py","土石方计算/services/workbench_calculator.py",
    "土石方计算/services/workbench_identity.py","土石方计算/io/workbench_drawings.py",
    "土石方计算/io/network_exporter.py","土石方计算/io/section_exporter.py",
    "app_渠系计算前端/earthwork/workbench_parameters.py","app_渠系计算前端/earthwork/workbench_panel.py")


def sha(path):
    with Path(path).open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()


def write_json(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")


def crop_inputs():
    from 土石方计算.services.design_profiles import clip_alignment,clip_design_profile,evaluate_profile,profile_break_stations
    from 土石方计算.services.network_alignment import NetworkAlignment
    original=json.loads(SOURCE.read_text(encoding="utf8"));source=deepcopy(original)
    network=deepcopy(original["networks"][0])
    asset=deepcopy(next(a for a in network["assets"] if a["asset_id"]==ASSET_ID))
    assert not any(asset.get("construction",{}).get("excavation_stages_"+side) for side in ("left","right")),"Choose another asset: source stages must be preserved."
    alignment=clip_alignment(NetworkAlignment.from_dict(network["alignment"]),START,END)
    profile=clip_design_profile(asset,START,END)
    stations=sorted({START,END,*profile_break_stations(profile)})
    points=[{"station":s,"elevation":evaluate_profile(profile,s)[0]} for s in stations]
    asset.update(name=f"马鹏{END-START:g}m分层验收_TEST",station_start=START,station_end=END,
                 alignment={**alignment.to_dict(),"profile_points":points,"elevation_reference":profile["reference"]},
                 design_profile=profile,profile_points=points,is_test=True)
    asset.setdefault("construction",{}).update(LAYERS)
    for key in LAYERS:asset.setdefault("parameter_sources",{})["construction."+key]="用户验收假定："+ASSUMPTION
    for binding in asset.get("drawing_bindings",[]):binding.update(station_start=START,station_end=END)
    root_id=asset.get("drawing_root_asset_id",ASSET_ID)
    bindings=[deepcopy(b) for b in original.get("drawing_bindings",[]) if b.get("asset_id") in (ASSET_ID,root_id)
              and b.get("station_start",END)<END and b.get("station_end",START)>START]
    for binding in bindings:binding.update(station_start=START,station_end=END)
    network.update(name=f"马鹏原线形{END-START:g}m分层验收_TEST",alignment=alignment.to_dict(),assets=[asset],test_only=True)
    source.update(networks=[network],pits=[],excluded=[],diagnostics=[],drawing_bindings=bindings,
                  construction_assumptions=[a for a in original.get("construction_assumptions",[]) if a.get("asset_id")==ASSET_ID],
                  test_only=True,case_name="覆盖层基岩分层放坡短段_TEST")
    source.pop("full_line_recalculation",None)
    source["quantity_basis"]={**source.get("quantity_basis",{}),"label":ASSUMPTION,
                              "construction_parameters":"assumed_for_acceptance_only","drawing_binding_count":len(bindings)}
    source["acceptance_crop"]={"source_input_path":str(SOURCE),"source_input_sha256":sha(SOURCE),
        "source_asset_id":ASSET_ID,"original_asset_range":[next(a for a in original["networks"][0]["assets"] if a["asset_id"]==ASSET_ID)[k] for k in ("station_start","station_end")],
        "test_range":[START,END],"retained_exact_plan_elements":len(alignment.elements),
        "other_source_assets_not_calculated":len(original["networks"][0]["assets"])-1,"assumption":ASSUMPTION}
    return source


def verify_payload(payload):
    from 土石方计算.io.workbench_drawings import longitudinal_values
    assert payload["status"]=="READY" and payload["converged"] and payload["test_only"]
    assert payload["overburden_volume"]>0 and payload["bedrock_volume"]>0
    assert abs(payload["overburden_volume"]+payload["bedrock_volume"]-payload["excavation_volume"])<1e-6
    max_area_error=0.;max_interface_error=0.;centers=[]
    for section in payload["sections"]:
        geology=section["geology"];assert geology["mode"]=="surface_thickness" and geology["thickness"]==2.
        roles=section["roles"]
        max_area_error=max(max_area_error,abs(roles["overburden"]["area"]+roles["bedrock"]["area"]-roles["excavation"]["area"]))
        ground=np.asarray(section["ground_points"],float);interface=np.asarray(geology["interface_points"],float)
        assert ground.shape==interface.shape and np.allclose(ground[:,0],interface[:,0],equal_nan=True,atol=0,rtol=0)
        max_interface_error=max(max_interface_error,float(np.nanmax(np.abs(ground[:,1]-interface[:,1]-2.))))
        level=longitudinal_values(section)["ground"]
        if level is not None:centers.append(level)
    assert max_area_error<1e-6 and max_interface_error<1e-9
    assert np.ptp(centers)>.5,"Real terrain must show material variation."
    return {"section_count":len(payload["sections"]),"segment_count":len(payload["segments"]),
            "ground_center_range_m":[min(centers),max(centers)],"ground_center_relief_m":float(np.ptp(centers)),
            "maximum_layer_area_sum_error_m2":max_area_error,"maximum_vertical_interface_error_m":max_interface_error,
            **{k:payload[k] for k in ("excavation_volume","overburden_volume","bedrock_volume","backfill_volume","embankment_volume","total_fill_volume")}}


def native_roundtrip(payload):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont,QFontDatabase
    from PySide6.QtWidgets import QApplication,QMessageBox,QScrollArea
    from matplotlib import font_manager,rcParams
    from app_渠系计算前端.project_codec import ProjectCodec
    from app_渠系计算前端.earthwork.project_resources import prepare_project_resources
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
    from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
    app=QApplication.instance() or QApplication([])
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc");app.setFont(QFont("Microsoft YaHei",9))
    font_manager.fontManager.addfont("C:/Windows/Fonts/msyh.ttc");rcParams["font.sans-serif"]=["Microsoft YaHei"];rcParams["axes.unicode_minus"]=False
    warnings=[];QMessageBox.warning=lambda *args:warnings.append(str(args[-1]))
    panel=SectionWorkbenchPanel();panel.resize(1680,1080)
    try:
        panel.step.setValue(ACCURACY["profile_step"])
        panel.output_directory.setText(str(DIRECTORY));panel.auto_delivery.setChecked(False)
        panel.load_result(deepcopy(payload),enriched=True)
        panel.table.selectRow(0)
        representative=max(range(len(panel._records)),key=lambda i:panel._records[i]["roles"]["bedrock"]["area"])
        panel.slider.setValue(representative);panel.show();app.processEvents();panel.canvas.draw();app.processEvents()
        assert panel._valid and panel.export_button.isEnabled()
        assert panel.grab().save(str(DIRECTORY/"01_原生工作台_真实起伏横断面_TEST.png"))
        _,asset=panel.selected_asset();dialog=AssetParameterDialog(asset,panel);dialog.resize(1000,1050)
        dialog.setWindowTitle(dialog.windowTitle()+"（仅TEST验收假定）")
        construction_index=next(i for i in range(dialog.tabs.count()) if "施工" in dialog.tabs.tabText(i))
        dialog.tabs.setCurrentIndex(construction_index);dialog.show();app.processEvents()
        scroll=dialog.tabs.currentWidget()
        assert isinstance(scroll,QScrollArea)
        scroll.ensureWidgetVisible(dialog.layer_mode,0,160);app.processEvents()
        assert all(dialog.fields["construction."+key].isEnabled() for key in LAYERS if key!="excavation_layer_mode")
        assert dialog.grab().save(str(DIRECTORY/"02_原生施工参数_竖直厚度与两层坡比_TEST.png"))
        for key,value in LAYERS.items():assert asset["construction"][key]==value
        dialog.reject();dialog.close();dialog.deleteLater();app.processEvents()
        state=panel.to_project_dict();assert state["result_status"]=="READY"
        project_path=DIRECTORY/"分层放坡短段_TEST.qxproj"
        saved=prepare_project_resources({"version":"2.0","earthwork_panel":state},project_path)
        write_json(project_path,saved)
        panel.shutdown();panel.close();panel.deleteLater();app.processEvents();panel=None
        reopened=ProjectCodec.read(str(project_path));state2=reopened["earthwork_panel"]
        assert not state2.get("resource_issues"),state2.get("resource_issues")
        restored=SectionWorkbenchPanel(project_provider=lambda:reopened);restored.resize(1680,1080)
        try:
            restored.from_project_dict(state2);restored.show();app.processEvents();restored.canvas.draw();app.processEvents()
            assert restored._valid and restored.export_button.isEnabled()
            _,reopened_asset=restored.selected_asset()
            assert all(reopened_asset["construction"][key]==value for key,value in LAYERS.items())
            # JSON saves tuples as arrays; compare every saved value without
            # treating this transport-only tuple/list conversion as drift.
            canonical=lambda value:json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
            assert canonical(restored._result["sections"])==canonical(payload["sections"])
            for key in ("excavation_volume","overburden_volume","bedrock_volume"):
                assert restored._result[key]==payload[key]
            assert restored.grab().save(str(DIRECTORY/"03_原生工程关闭重开_分层结果_TEST.png"))
            assert not warnings,warnings
            return {"project_path":str(project_path),"project_sha256":sha(project_path),"native_panel_saved":True,
                    "project_codec_reopened":True,"native_panel_restored_valid":restored._valid,
                    "export_enabled":restored.export_button.isEnabled(),"construction_fields_exact":True,
                    "section_snapshot_exact":True,"layer_volumes_exact":True,"resource_issues":state2.get("resource_issues",[]),"warnings":warnings,
                    "representative_section_id":restored._records[restored.slider.value()]["section_id"],
                    "representative_station_m":restored._records[restored.slider.value()]["station"]}
        finally:restored.shutdown();restored.close();restored.deleteLater();app.processEvents()
    finally:
        if panel is not None:panel.shutdown();panel.close();panel.deleteLater();app.processEvents()


def main():
    parser=argparse.ArgumentParser();group=parser.add_mutually_exclusive_group()
    group.add_argument("--reuse-result",action="store_true");group.add_argument("--recalculate",action="store_true");args=parser.parse_args()
    DIRECTORY.mkdir(parents=True,exist_ok=True)
    input_path=DIRECTORY/"显式TEST短段输入.json";result_path=DIRECTORY/"分层放坡短段_TEST.json"
    from 土石方计算.io.section_exporter import export_section_result
    if args.reuse_result:
        payload=json.loads(result_path.read_text(encoding="utf8"));source=json.loads(input_path.read_text(encoding="utf8"))
    else:
        if result_path.exists() and args.recalculate:
            old=json.loads(result_path.read_text(encoding="utf8"));contract=str(old.get("calculation_contract","unknown"))
            archive=DIRECTORY/("旧计算合同_"+contract+"_非最终证据");archive.mkdir(exist_ok=True)
            for path in (result_path,result_path.with_suffix(".json.audit.json"),DIRECTORY/"分层放坡真实地形验收_TEST.json"):
                if path.exists():shutil.copy2(path,archive/path.name)
            (archive/"已替代说明.txt").write_text("本目录保留升级计算合同前的历史证据；当前正式验收证据位于上级目录，旧结果不代表最新合同。",encoding="utf8")
        else:assert not result_path.exists(),"Existing result is preserved; use --reuse-result or --recalculate."
        source=crop_inputs();write_json(input_path,source)
        print(json.dumps({"stage":"calculate","range":[START,END],"length_m":END-START,"test_only":True},ensure_ascii=False),flush=True)
        from 土石方计算.io.independent_terrain import load_terrain
        from 土石方计算.services.workbench_calculator import calculate_workbench
        tin=load_terrain(TERRAIN)
        def progress(*args):
            text=str(args[-1]) if args else ""
            if "复" in text or "完成" in text:print(json.dumps({"stage":"calculation_progress","message":text[:200]},ensure_ascii=False),flush=True)
        try:
            _,payload=calculate_workbench(tin,source,accuracy=ACCURACY,progress=progress)
        except Exception as error:
            failures=DIRECTORY/"不适用段诊断";failures.mkdir(exist_ok=True)
            stem=f"K{START:g}_{END:g}"
            write_json(failures/(stem+"_TEST输入.json"),source)
            write_json(failures/(stem+"_计算拒绝.json"),{"status":"REJECTED","message":str(error),"exception_type":type(error).__name__,
                "diagnostics":getattr(error,"diagnostics",[]),"range_m":[START,END],"assumption":ASSUMPTION})
            raise
        export_section_result(payload,result_path)
        del tin
    metrics=verify_payload(payload);print(json.dumps({"stage":"calculated",**metrics},ensure_ascii=False),flush=True)
    for name in ("分层工程量_TEST.xlsx","分层施工断面_TEST.dxf"):
        options={"drawing_options":{"paper":"A3","interval":10.,"include_plan":True,"include_profile":True}} if name.endswith("dxf") else {}
        export_section_result(payload,DIRECTORY/name,**options)
    for table in ("assets","sections","segments"):export_section_result(payload,DIRECTORY/(table+"_TEST.csv"),table=table)
    audits=[]
    for path in DIRECTORY.glob("*.audit.json"):
        audit=json.loads(path.read_text(encoding="utf8"));artifact=Path(audit["path"])
        assert sha(artifact)==audit["sha256"]
        assert not audit.get("audit_errors",0)
        audits.append({"artifact":artifact.name,"sha256":audit["sha256"],"saved_reopened":audit.get("saved_reopened"),"record_count":audit.get("record_count")})
    print(json.dumps({"stage":"exports_verified","artifact_count":len(audits)},ensure_ascii=False),flush=True)
    native=native_roundtrip(payload)
    readme=ASSUMPTION+f"\n\n验收范围K{START:.3f}～K{END:.3f}，{END-START:g}m；原始输入、原始地形及原成果均保留。\n基覆界面Z=各位置原地面Z-2m，不代表实测地质界面；分层挖方为天然开挖子项，不另行重复累加。\n原平面线形和设计纵坡均经现有裁切API保留。\n地面沿轴线实际起伏{metrics['ground_center_relief_m']:.3f}m；已核对断面面积、分层体积、可编辑DXF/Excel回读和原生工作台工程关闭重开。\n"
    (DIRECTORY/"验收范围与假定_TEST.txt").write_text(readme,encoding="utf8")
    report={"status":"PASS","test_only":True,"assumption":ASSUMPTION,"source_input_path":str(SOURCE),"source_input_sha256":sha(SOURCE),
            "terrain_path":str(TERRAIN),"terrain_sha256":sha(TERRAIN),"cropped_input_sha256":sha(input_path),"result_sha256":sha(result_path),
            "range_m":[START,END],"metrics":metrics,"exports":audits,"native_roundtrip":native,
            "screenshots":[p.name for p in DIRECTORY.glob("*.png")],"driver_sha256":sha(__file__),
            "related_regression_note":"相关124项通过，扩大回归6项旧行为不一致未作本次修正，分层关闭隔离仍复现"}
    report["calculation_contract"]=payload["calculation_contract"]
    report["source_module_sha256"]={name:sha(ROOT/name) for name in SOURCE_MODULES}
    report["rejected_crop_evidence"]=[str(p.relative_to(DIRECTORY)) for p in (DIRECTORY/"不适用段诊断").glob("*_计算拒绝.json")]
    report["visual_qa"]={"status":"REQUIRES_REVIEW_AFTER_REGENERATION","native_Qt_widget_capture":True,
        "files":[{"path":p.name,"sha256":sha(p)} for p in DIRECTORY.glob("*.png")]}
    write_json(DIRECTORY/"分层放坡真实地形验收_TEST.json",report)
    print(json.dumps({"stage":"complete","status":"PASS","directory":str(DIRECTORY),"metrics":metrics,"native_saved_reopened":True},ensure_ascii=False),flush=True)


if __name__=="__main__":main()
