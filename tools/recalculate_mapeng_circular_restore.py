"""Recalculate the entire Mapeng line after the confirmed circular-culvert rule."""
from __future__ import annotations
from collections import Counter
from copy import deepcopy
import os
from pathlib import Path
import sys
import time
import traceback

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf8")
from recalculate_mapeng_full_crown import read,write,sha,TERRAIN

PRIOR_OUT=ROOT/"outputs/马鹏全线新规则重算_20261016"
OUT=ROOT/"outputs/马鹏全线圆管涵回填修订_20261016"
ORIGINAL=PRIOR_OUT/"本次全线计算输入.json"


def main():
    import json
    from 土石方计算.io.independent_terrain import load_terrain
    from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench,require_pipe_axis_continuity
    from 土石方计算.services.workbench_calculator import DEFAULT_ACCURACY
    from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT,source_project_hash
    from 土石方计算.services.drawing_bindings import validate_active_bindings
    assert COMPUTATION_CONTRACT=="workbench_engineering_sections_4.2_circular_culvert_restore_with_support_fill"
    OUT.mkdir(parents=True,exist_ok=True)
    inputs=read(ORIGINAL)
    project_path=Path(inputs["design_source"]["hydraulic_project"])
    project=read(project_path)
    assert sha(project_path)==inputs["design_source"]["hydraulic_project_sha256"]
    assert sha(inputs["design_source"]["workbook"])==inputs["design_source"]["workbook_sha256"]
    water=project.get("merged_panel") or project.get("water_profile_panel") or {}
    assert water.get("calculated_nodes") and water.get("water_result_current") is not False
    assert water.get("merged_section",{}).get("sync_ready") is True
    assets=[a for n in inputs["networks"] for a in n["assets"]]
    assert len(assets)==69 and len({a["asset_id"] for a in assets})==69
    circles=[a for a in assets if a["section_type"]=="circular_culvert"]
    assert len(circles)==5
    assert Counter(a.get("structure_type") for a in water["calculated_nodes"])["明渠-圆形"]==20
    assert not inputs.get("test_only") and not inputs.get("excluded")
    assert all(a.get("enabled",True) for a in assets)
    spans=sorted((a["station_start"],a["station_end"]) for a in assets)
    assert abs(spans[0][0])<1e-9 and abs(spans[-1][1]-6909.824957911857)<1e-7
    assert all(abs(a[1]-b[0])<1e-7 for a,b in zip(spans,spans[1:]))
    frozen={a["asset_id"]:{key:deepcopy(a.get(key)) for key in
            ("section","construction","design_profile","profile_points")} for a in assets}
    changes=[]
    for a in circles:
        old=a["construction"]["target_mode"]
        assert old=="union_terrain"
        a["construction"]["target_mode"]="restore_terrain"
        changes.append({"asset_id":a["asset_id"],"station_start":a["station_start"],
            "station_end":a["station_end"],"field":"construction.target_mode",
            "previous":old,"current":"restore_terrain","source_structure_type":"明渠-圆形",
            "basis":"用户明确：圆管涵对应程序明渠-圆形，回填至原地面"})
    ids={a["asset_id"] for a in circles}
    inputs["construction_assumptions"]=[row for row in inputs.get("construction_assumptions",[])
        if not (row.get("asset_id") in ids and row.get("field")=="construction.target_mode")]
    inputs["user_confirmed_construction_rules"]=deepcopy(changes)
    for a in assets:a.pop("geometry_sections",None)
    inputs["case_name"]="马鹏支渠全线_明渠圆形按圆管涵回填至原地面"
    inputs["quantity_basis"]["label"]="马鹏全线修订：明渠-圆形按圆管涵恢复原地面，既有原地面以上支承填筑单列；U型渠顶起坡；其余暂用参数与未计项目见集中清单"
    inputs["full_line_recalculation"]={"station_start":spans[0][0],"station_end":spans[-1][1],
        "source_asset_count":len(assets),"contract":COMPUTATION_CONTRACT,"local_test":False,
        "confirmed_circular_culvert_asset_ids":sorted(ids),"previous_delivery":str(PRIOR_OUT/"全线成果")}
    validate_active_bindings(inputs,raise_on_error=True)
    require_pipe_axis_continuity(inputs)
    before={str(p):sha(p) for p in (ORIGINAL,TERRAIN,project_path,Path(inputs["design_source"]["workbook"]))}
    old_manifest=PRIOR_OUT/"全线成果/成果清单.json"
    old_files=read(old_manifest)["files"]
    protected={str(PRIOR_OUT/"全线成果"/row["path"]):row["sha256"] for row in old_files}
    protected[str(old_manifest)]=sha(old_manifest)
    assert all(sha(p)==digest for p,digest in protected.items())
    record={"status":"RUNNING","source_sha256":before,"source_project_hash":source_project_hash(project),
        "contract":COMPUTATION_CONTRACT,"station_start":spans[0][0],"station_end":spans[-1][1],
        "asset_count":len(assets),"types":dict(Counter(a["section_type"] for a in assets)),
        "water_profile_types":dict(Counter(a.get("structure_type") for a in water["calculated_nodes"])),
        "no_aqueduct_or_tunnel_in_mapeng_source":True,
        "user_scope_note":"全线重算；5段明渠-圆形按圆管涵回填至原地面；无渡槽隧洞时不另设",
        "confirmed_input_changes":changes,"previous_deliverable_sha256":protected}
    write(OUT/"本次来源与全线范围.json",record)
    write(OUT/"本次全线计算输入.json",inputs,pretty=False)
    accuracy={**DEFAULT_ACCURACY,"profile_step":5.,"relative_tolerance":.01,
        "absolute_tolerance":10.,"max_refinements":2}
    started=time.monotonic();last=[0.]
    def progress(phase,fraction,message):
        now=time.monotonic()
        if now-last[0]<8 and fraction<1:return
        value={"status":"RUNNING","phase":phase,"fraction":fraction,"message":message,
            "elapsed_seconds":round(now-started,2)}
        write(OUT/"运行进度.json",value)
        print(json.dumps(value,ensure_ascii=False),flush=True);last[0]=now
    tin=load_terrain(TERRAIN,terrain_mode="combined")
    terrain_report=read(ROOT/"outputs/两算例_水面线成果_覆土2.5m_施工假定_20261015_正式交付_r2/马鹏支渠_水面线成果_覆土2.5m_施工假定/原图导入记录.json")
    assert terrain_report["source_sha256"]==sha(TERRAIN)
    tin.import_report=deepcopy(terrain_report)
    result,payload=calculate_checked_workbench(tin,inputs,accuracy=accuracy,progress=progress,
        terrain_request={"path":str(TERRAIN),"terrain_mode":"combined","terrain_options":{},
            "identity":{"path":str(TERRAIN),"sha256":sha(TERRAIN)}})
    assert payload["status"]=="READY" and payload["converged"] and not payload.get("test_only")
    assert payload["calculation_contract"]==COMPUTATION_CONTRACT
    assert not payload.get("excluded_assets") and not payload.get("automatic_construction_resolutions")
    assert {a["asset_id"] for a in payload["rows"]}==set(frozen)
    actual=[a for n in payload["inputs"]["workbench"]["networks"] for a in n["assets"]]
    for a in actual:
        old=frozen[a["asset_id"]]
        for key in ("section","design_profile","profile_points"):assert a.get(key)==old[key],(a["asset_id"],key)
        expected=deepcopy(old["construction"])
        if a["asset_id"] in ids:expected["target_mode"]="restore_terrain"
        assert a["construction"]==expected,(a["asset_id"],"非确认施工参数改变")
    assert all(sha(p)==digest for p,digest in before.items()),"原始设计或地形改变"
    assert all(sha(p)==digest for p,digest in protected.items()),"前版成果改变"
    elapsed=time.monotonic()-started
    print("全线复算已通过，正在保存完整计算快照。",flush=True)
    write(OUT/"全线当前计算结果.json",payload,pretty=False)
    summary={**record,"status":"CALCULATED","input_hash":payload["input_hash"],"accuracy":accuracy,
        "calculation_elapsed_seconds":elapsed,"section_count":len(payload["sections"]),"segment_count":len(payload["segments"]),
        "volumes":{k:payload.get(k) for k in ("excavation_volume","backfill_volume","embankment_volume","total_fill_volume","concrete_volume","all_concrete_volume","bedding_volume")},
        "rows":payload["rows"],"quantity_items":payload["quantity_items"],
        "quantity_scope_issues":payload.get("quantity_scope_issues",[]),
        "convergence_history":payload["convergence_history"],"support_validation":payload["support_validation"],
        "drawing_binding_validation":payload["drawing_binding_validation"],"excluded_assets":payload.get("excluded_assets",[])}
    write(OUT/"全线计算摘要.json",summary)
    write(OUT/"运行进度.json",{"status":"CALCULATED","phase":"calculation_complete","fraction":1.,"elapsed_seconds":elapsed})
    print(json.dumps({k:v for k,v in summary.items() if k in ("status","station_start","station_end","asset_count","types","volumes","section_count","segment_count","calculation_elapsed_seconds")},ensure_ascii=False),flush=True)


if __name__=="__main__":
    try:main()
    except Exception as error:
        write(OUT/"本次失败记录.json",{"status":"FAILED","type":type(error).__name__,"message":str(error),
            "diagnostics":getattr(error,"diagnostics",[]),"traceback":traceback.format_exc()})
        raise
