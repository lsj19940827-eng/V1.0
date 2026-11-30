"""Run Mapeng once at each fixed spacing, sequentially from frozen inputs."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import traceback

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf8")

SOURCE=ROOT/"outputs/马鹏全线断面直接计量_20261016/本次全线计算输入.json"
PREVIOUS=SOURCE.parent/"全线计算摘要.json"
TERRAIN=ROOT/"outputs/section_workbench_terrain_20261014/mapeng_combined_final.npz"
TERRAIN_REPORT=ROOT/"outputs/两算例_水面线成果_覆土2.5m_施工假定_20261015_正式交付_r2/马鹏支渠_水面线成果_覆土2.5m_施工假定/原图导入记录.json"
VOLUMES=(
    ("excavation_volume","天然挖方"),("backfill_volume","结构周边回填"),
    ("embankment_volume","新增填筑"),("total_fill_volume","总填方"),
    ("concrete_volume","结构混凝土"),("bedding_volume","垫层"),
)


def read(path):return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix(path.suffix+".tmp")
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    temporary.replace(path)


def sha(path):
    with Path(path).open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()


def code_identity():
    return {str(p.relative_to(ROOT)):sha(p) for p in sorted((ROOT/"土石方计算").rglob("*.py"))
            if "tests" not in p.parts}


def assets(inputs):return [a for n in inputs["networks"] for a in n["assets"]]


def verify_sources(manifest):
    for path,digest in manifest["source_sha256"].items():
        assert sha(path)==digest,f"计算来源发生变化：{path}"
    assert code_identity()==manifest["code_sha256"],"两次计算期间算法文件发生变化"


def worker(output,step):
    from 土石方计算.io.independent_terrain import load_terrain
    from 土石方计算.io.section_exporter import export_section_result
    from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
    from 土石方计算.services.network_section_calculator import section_result_publishable
    from 土石方计算.services.workbench_calculator import DEFAULT_ACCURACY
    from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT

    manifest=read(output/"共同输入与计时口径.json");verify_sources(manifest)
    inputs=read(output/"共同计算输入.json");frozen=deepcopy(inputs)
    run=output/f"{step:g}m";run.mkdir()
    accuracy={**DEFAULT_ACCURACY,**manifest["base_accuracy"],"sampling_mode":"fixed","profile_step":step}
    loading_start=time.perf_counter()
    tin=load_terrain(TERRAIN,terrain_mode="combined")
    tin.import_report=read(TERRAIN_REPORT)
    assert tin.import_report["source_sha256"]==sha(TERRAIN)
    loading_seconds=time.perf_counter()-loading_start
    gc.collect()
    started=time.perf_counter();cpu_started=time.process_time();last=[0.]

    def progress(phase,fraction,message):
        now=time.perf_counter()
        if now-last[0]<10 and fraction<1:return
        value={"status":"RUNNING","spacing_m":step,"phase":phase,"fraction":fraction,
               "message":message,"calculation_elapsed_seconds":now-started}
        write(run/"运行进度.json",value)
        print(json.dumps(value,ensure_ascii=False),flush=True);last[0]=now

    result,payload=calculate_checked_workbench(tin,inputs,accuracy=accuracy,progress=progress,
        terrain_request={"path":str(TERRAIN),"terrain_mode":"combined","terrain_options":{},
                         "identity":{"path":str(TERRAIN),"sha256":manifest["source_sha256"][str(TERRAIN)]}})
    cpu_seconds=time.process_time()-cpu_started
    elapsed_seconds=time.perf_counter()-started
    assert section_result_publishable(payload)
    assert payload["calculation_contract"]==COMPUTATION_CONTRACT==manifest["calculation_contract"]
    assert payload["inputs"]["workbench"]==frozen,"间距比较期间施工输入被改变"
    assert not payload.get("automatic_construction_resolutions") and not payload.get("excluded_assets")
    assert not payload.get("test_only") and len(payload["rows"])==69
    assert len(payload["convergence_history"])==1
    assert payload["validation"]["sampling_mode"]=="fixed"
    assert payload["validation"]["overlap_policy"]=="independent_sections"
    by_id={a["asset_id"]:a for a in assets(frozen)}
    last_station=max(a["station_end"] for a in by_id.values())
    grid={i*step for i in range(math.floor(last_station/step)+1)}|{last_station}
    expected_records=sum(len({a["station_start"],a["station_end"]}|{s for s in grid if a["station_start"]<s<a["station_end"]}) for a in by_id.values())
    assert len(payload["sections"])==expected_records,"固定间距仍存在未声明的加密断面"
    assert set(by_id)=={r["asset_id"] for r in payload["rows"]}
    for aid,asset in by_id.items():
        segments=sorted((s for s in payload["segments"] if s["asset_id"]==aid),key=lambda s:s["station_start"])
        assert segments and math.isclose(segments[0]["station_start"],asset["station_start"],abs_tol=1e-6)
        assert math.isclose(segments[-1]["station_end"],asset["station_end"],abs_tol=1e-6)
        assert all(math.isclose(a["station_end"],b["station_start"],abs_tol=1e-6) for a,b in zip(segments,segments[1:]))
        assert all(0<s["length"]<=step+1e-7 for s in segments)
    for key,_ in VOLUMES:
        assert math.isclose(math.fsum(r[key] for r in payload["rows"]),payload[key],rel_tol=1e-10,abs_tol=1e-5)
    assert math.isclose(payload["backfill_volume"]+payload["embankment_volume"],payload["total_fill_volume"],abs_tol=1e-6)
    summary={"status":"CALCULATED","spacing_m":step,"sampling_mode":"fixed",
        "calculation_wall_seconds":elapsed_seconds,"calculation_cpu_seconds":cpu_seconds,
        "terrain_loading_seconds_excluded":loading_seconds,"input_hash":payload["input_hash"],
        "source_sha256":manifest["source_sha256"],"calculation_contract":COMPUTATION_CONTRACT,
        "accuracy":payload["inputs"]["accuracy"],"section_count":len(payload["sections"]),
        "unique_asset_station_count":len({(s["asset_id"],s["station"]) for s in payload["sections"]}),
        "unique_route_station_count":len({s["station"] for s in payload["sections"]}),
        "regular_grid_location_count":len(grid),"mandatory_boundary_additional_records":expected_records-len(grid),
        "fixed_sampling_contract":payload["validation"].get("fixed_sampling_contract"),
        "segment_count":len(payload["segments"]),"asset_count":len(payload["rows"]),
        "maximum_actual_interval_m":max(s["length"] for s in payload["segments"]),
        "terrain_point_count":tin.num_points,"terrain_triangle_count":tin.num_triangles,
        "volumes":{key:payload[key] for key,_ in VOLUMES},"rows":payload["rows"],
        "quantity_items":payload.get("quantity_items",[]),"quantity_scope_issues":payload.get("quantity_scope_issues",[]),
        "support_validation":payload.get("support_validation"),"drawing_binding_validation":payload.get("drawing_binding_validation"),
        "convergence_history":payload["convergence_history"],
        "source_inputs_unchanged":True,"whole_route_coverage_verified":True}
    write(run/"计算摘要.json",summary)
    verify_sources(manifest)
    print(json.dumps({k:summary[k] for k in ("status","spacing_m","calculation_wall_seconds","calculation_cpu_seconds","section_count","segment_count","volumes")},ensure_ascii=False),flush=True)
    export_started=time.perf_counter()
    export_section_result(payload,run/"完整计算记录.json")
    summary["saved_record_sha256"]=sha(run/"完整计算记录.json")
    summary["record_export_seconds_excluded"]=time.perf_counter()-export_started
    summary["saved_and_read_back"]=True
    verify_sources(manifest);write(run/"计算摘要.json",summary)
    write(run/"运行进度.json",{"status":"COMPLETE","spacing_m":step,"calculation_elapsed_seconds":elapsed_seconds})


def compare(output):
    manifest=read(output/"共同输入与计时口径.json");verify_sources(manifest)
    fine=read(output/"10m/计算摘要.json");coarse=read(output/"20m/计算摘要.json")
    assert fine["source_sha256"]==coarse["source_sha256"]
    assert {k:v for k,v in fine["accuracy"].items() if k!="profile_step"}=={k:v for k,v in coarse["accuracy"].items() if k!="profile_step"}
    assert all(row["saved_and_read_back"] and row["whole_route_coverage_verified"] for row in (fine,coarse))
    differences=[]
    for key,label in VOLUMES:
        a,b=fine["volumes"][key],coarse["volumes"][key]
        differences.append({"key":key,"label":label,"unit":"m3","10m":a,"20m":b,
                            "delta_20m_minus_10m":b-a,"relative_percent_vs_10m":(b-a)/a*100 if a else None})
    old={r["asset_id"]:r for r in fine["rows"]};rows=[]
    for r in coarse["rows"]:
        a=old[r["asset_id"]]
        rows.append({"asset_id":r["asset_id"],"name":r.get("name"),"station_start":r["station_start"],"station_end":r["station_end"],
                     "differences":{key:{"10m":a[key],"20m":r[key],"delta":r[key]-a[key]} for key,_ in VOLUMES}})
    speedup=fine["calculation_wall_seconds"]/coarse["calculation_wall_seconds"]
    reduction=(1-coarse["calculation_wall_seconds"]/fine["calculation_wall_seconds"])*100
    comparison={"status":"VERIFIED","scope":manifest["scope"],"timing":manifest["timing"],
        "runs":[{k:r[k] for k in ("spacing_m","calculation_wall_seconds","calculation_cpu_seconds","section_count","unique_asset_station_count","segment_count","input_hash")} for r in (fine,coarse)],
        "20m_speedup_vs_10m":speedup,"20m_wall_time_reduction_percent":reduction,
        "quantity_differences":differences,"asset_differences":rows,
        "largest_excavation_changes":sorted(rows,key=lambda r:abs(r["differences"]["excavation_volume"]["delta"]),reverse=True)[:10],
        "source_sha256":manifest["source_sha256"],"same_inputs_and_parameters_except_spacing":True,
        "saved_result_records_verified":True}
    write(output/"10m与20m对比结果.json",comparison)
    lines=["马鹏固定断面间距10m与20m实算对比", "",manifest["scope"],manifest["timing"],
        "同一地形、设计及施工输入，分别串行运行一次；差异百分比以10m结果为基数。", "",
        "项目\t10m\t20m\t20m-10m\t差异%",
        f"算量耗时(s)\t{fine['calculation_wall_seconds']:.3f}\t{coarse['calculation_wall_seconds']:.3f}",
        f"CPU耗时(s)\t{fine['calculation_cpu_seconds']:.3f}\t{coarse['calculation_cpu_seconds']:.3f}",
        f"断面记录数\t{fine['section_count']}\t{coarse['section_count']}",
        f"积分段数\t{fine['segment_count']}\t{coarse['segment_count']}"]
    for d in differences:
        percent=f"{d['relative_percent_vs_10m']:+.4f}" if d["relative_percent_vs_10m"] is not None else "无基数"
        lines.append(f"{d['label']}(m³)\t{d['10m']:.3f}\t{d['20m']:.3f}\t{d['delta_20m_minus_10m']:+.3f}\t{percent}")
    lines.extend(["",f"20m速度为10m的{speedup:.3f}倍，耗时减少{reduction:.2f}%。",
        "沿线路统一间距布置，仅在施工区段及材料实际起止处补必要断面；不再因普通平面或纵断面节点加剖。",
        "两次计算沿用本工程原有施工假定及待补项目；详细输入、完整断面与积分记录另存各自目录。"])
    (output/"对比结果.txt").write_text("\n".join(lines)+"\n",encoding="utf8")
    print(json.dumps({k:v for k,v in comparison.items() if k not in ("asset_differences","largest_excavation_changes","source_sha256")},ensure_ascii=False),flush=True)


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--output",type=Path)
    parser.add_argument("--worker",type=float,choices=(10.,20.));parser.add_argument("--compare-only",action="store_true")
    args=parser.parse_args()
    output=args.output or ROOT/"outputs"/("马鹏固定间距10m与20m对比_"+datetime.now().strftime("%Y%m%d_%H%M%S"))
    output=output.resolve()
    if args.worker is not None:return worker(output,args.worker)
    if args.compare_only:return compare(output)
    from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT
    inputs=read(SOURCE);source_assets=assets(inputs)
    assert len(source_assets)==69 and not inputs.get("excluded") and not inputs.get("test_only")
    spans=sorted((a["station_start"],a["station_end"]) for a in source_assets)
    assert math.isclose(spans[0][0],0.,abs_tol=1e-9) and math.isclose(spans[-1][1],6909.824957911857,abs_tol=1e-7)
    assert all(math.isclose(a[1],b[0],abs_tol=1e-7) for a,b in zip(spans,spans[1:]))
    design=inputs["design_source"]
    assert sha(design["hydraulic_project"])==design["hydraulic_project_sha256"]
    assert sha(design["workbook"])==design["workbook_sha256"]
    sources=[SOURCE,PREVIOUS,TERRAIN,TERRAIN_REPORT,Path(design["hydraulic_project"]),Path(design["workbook"])]
    manifest={"scope":"马鹏全线K0+000～K6+909.825，69个施工区段（62段U形渠、5段圆涵、2段倒虹吸）。",
        "timing":"计时包含当前正式算量入口的断面剖切、工程量积分及校核，不含地形加载和成果文件导出。",
        "source_sha256":{str(p):sha(p) for p in sources},"code_sha256":code_identity(),
        "calculation_contract":COMPUTATION_CONTRACT,"base_accuracy":read(PREVIOUS)["accuracy"],
        "section_types":dict(Counter(a["section_type"] for a in source_assets)),
        "computer":{"platform":platform.platform(),"python":sys.version,"cpu_logical_count":os.cpu_count()},
        "run_order_m":[10,20],"repeat_count_each":1,"timing_clock":"time.perf_counter",
        "fresh_process_each_run":True,"source_inputs_preserved":True}
    output.mkdir(parents=True,exist_ok=False)
    (output/"共同计算输入.json").write_bytes(SOURCE.read_bytes())
    write(output/"共同输入与计时口径.json",manifest)
    print(str(output),flush=True)
    for step in (10,20):
        subprocess.run([sys.executable,"-u",str(Path(__file__).resolve()),"--output",str(output),"--worker",str(step)],cwd=ROOT,check=True)
    compare(output)


if __name__=="__main__":
    try:main()
    except Exception as error:
        print(json.dumps({"status":"FAILED","type":type(error).__name__,"message":str(error),"traceback":traceback.format_exc()},ensure_ascii=False),flush=True)
        raise
