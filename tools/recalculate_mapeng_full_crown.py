"""Full Mapeng recalculation from verified actual design, never a local TEST."""
from __future__ import annotations
from collections import Counter
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import traceback

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
sys.stdout.reconfigure(encoding="utf8")
OUT=ROOT/"outputs/马鹏全线新规则重算_20261016"
ORIGINAL=ROOT/"outputs/真实断面参与算量_20261016/马鹏_参数化真实构造/采用真实构造计算输入.json"
TERRAIN=ROOT/"outputs/section_workbench_terrain_20261014/mapeng_combined_final.npz"


def read(p):return json.loads(Path(p).read_text(encoding="utf-8-sig"))


def write(p,value,*,pretty=True):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+".tmp")
    with tmp.open("w",encoding="utf8") as stream:
        json.dump(value,stream,ensure_ascii=False,allow_nan=False,
                  indent=2 if pretty else None,separators=None if pretty else (",",":"))
    tmp.replace(p)


def sha(p):
    with Path(p).open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()


def main():
    from 土石方计算.io.independent_terrain import load_terrain
    from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench,require_pipe_axis_continuity
    from 土石方计算.services.workbench_calculator import DEFAULT_ACCURACY
    from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT,source_project_hash
    from 土石方计算.services.drawing_bindings import validate_active_bindings
    OUT.mkdir(parents=True,exist_ok=True)
    inputs=read(ORIGINAL)
    project_path=Path(inputs["design_source"]["hydraulic_project"])
    project=read(project_path)
    assert sha(project_path)==inputs["design_source"]["hydraulic_project_sha256"]
    assert sha(inputs["design_source"]["workbook"])==inputs["design_source"]["workbook_sha256"]
    panel=project.get("merged_panel") or project.get("water_profile_panel") or {}
    assert panel.get("calculated_nodes") and panel.get("water_result_current") is not False
    assert panel.get("merged_section",{}).get("sync_ready") is True
    assets=[a for n in inputs["networks"] for a in n["assets"]]
    assert not inputs.get("test_only") and all(a.get("enabled",True) for a in assets)
    assert not inputs.get("excluded")
    assert not any(n.get("test_only") for n in inputs["networks"])
    spans=sorted((a["station_start"],a["station_end"]) for a in assets)
    assert all(abs(a[1]-b[0])<1e-7 for a,b in zip(spans,spans[1:]))
    input_geometry={a["asset_id"]:{"section":deepcopy(a["section"]),
        "design_profile":deepcopy(a.get("design_profile")),"profile_points":deepcopy(a.get("profile_points"))} for a in assets}
    for a in assets:
        a.pop("geometry_sections",None)
    inputs["case_name"]="马鹏支渠全线_渠顶起坡新规则"
    inputs["quantity_basis"]["label"]="马鹏全线新规则重算：实际水面线与原地形＋已列施工假定；待补项目见集中清单"
    inputs["full_line_recalculation"]={"station_start":spans[0][0],"station_end":spans[-1][1],
        "source_asset_count":len(assets),"contract":COMPUTATION_CONTRACT,"local_test":False}
    validate_active_bindings(inputs,raise_on_error=True)
    require_pipe_axis_continuity(inputs)
    before={str(p):sha(p) for p in (ORIGINAL,TERRAIN,project_path,Path(inputs["design_source"]["workbook"]))}
    record={"status":"RUNNING","source_sha256":before,"source_project_hash":source_project_hash(project),
        "contract":COMPUTATION_CONTRACT,"station_start":spans[0][0],"station_end":spans[-1][1],
        "asset_count":len(assets),"types":dict(Counter(a["section_type"] for a in assets)),
        "water_profile_types":dict(Counter(a.get("structure_type") for a in panel["calculated_nodes"])),
        "no_aqueduct_or_tunnel_in_mapeng_source":True,
        "user_scope_note":"用户确认马鹏资料无渡槽隧洞时先不另设，按实际存在类型全线重算。"}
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
        write(OUT/"运行进度.json",value);print(json.dumps(value,ensure_ascii=False),flush=True);last[0]=now
    tin=load_terrain(TERRAIN,terrain_mode="combined")
    terrain_report=read(ROOT/"outputs/两算例_水面线成果_覆土2.5m_施工假定_20261015_正式交付_r2/马鹏支渠_水面线成果_覆土2.5m_施工假定/原图导入记录.json")
    assert terrain_report["source_sha256"]==sha(TERRAIN)
    tin.import_report=deepcopy(terrain_report)
    result,payload=calculate_checked_workbench(tin,inputs,accuracy=accuracy,progress=progress,
        terrain_request={"path":str(TERRAIN),"terrain_mode":"combined","terrain_options":{},
            "identity":{"path":str(TERRAIN),"sha256":sha(TERRAIN)}})
    assert payload["status"]=="READY" and payload["converged"] and not payload.get("test_only")
    assert payload["calculation_contract"]==COMPUTATION_CONTRACT
    assert not payload.get("excluded_assets")
    assert not payload.get("automatic_construction_resolutions"),"本次发生新的自动施工调整，须先复核再交付"
    assert set(a["asset_id"] for a in payload["rows"])==set(input_geometry)
    for a in payload["inputs"]["workbench"]["networks"][0]["assets"]:
        frozen=input_geometry[a["asset_id"]]
        assert a["section"]==frozen["section"] and a.get("design_profile")==frozen["design_profile"]
    assert {str(p):sha(p) for p in before}==before,"原来源在计算期间改变"
    elapsed=time.monotonic()-started
    print("全线复算已通过，正在保存计算快照。",flush=True)
    write(OUT/"全线当前计算结果.json",payload,pretty=False)
    summary={**record,"status":"CALCULATED","input_hash":payload["input_hash"],"accuracy":accuracy,
        "calculation_elapsed_seconds":elapsed,"section_count":len(payload["sections"]),"segment_count":len(payload["segments"]),
        "volumes":{k:payload.get(k) for k in ("excavation_volume","backfill_volume","embankment_volume","total_fill_volume","concrete_volume","all_concrete_volume","bedding_volume")},
        "quantity_items":payload["quantity_items"],"quantity_scope_issues":payload.get("quantity_scope_issues",[]),
        "convergence_history":payload["convergence_history"],"support_validation":payload["support_validation"],
        "drawing_binding_validation":payload["drawing_binding_validation"],"excluded_assets":payload.get("excluded_assets",[])}
    write(OUT/"全线计算摘要.json",summary)
    write(OUT/"运行进度.json",{"status":"CALCULATED","phase":"calculation_complete","fraction":1.,"elapsed_seconds":elapsed})
    print(json.dumps({k:v for k,v in summary.items() if k in ("status","station_start","station_end","asset_count","types","volumes","section_count","segment_count","calculation_elapsed_seconds")},ensure_ascii=False),flush=True)


if __name__=="__main__":
    try:main()
    except Exception as e:
        write(OUT/"本次失败记录.json",{"status":"FAILED","type":type(e).__name__,"message":str(e),
            "diagnostics":getattr(e,"diagnostics",[]),"traceback":traceback.format_exc()})
        raise
