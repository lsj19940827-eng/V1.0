"""Compare the saved Mapeng route-grid runs with the unchanged dense baseline."""
from pathlib import Path
import json
import math
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"tools"))
from benchmark_mapeng_section_spacing import VOLUMES,read,write,sha

OUT=ROOT/"outputs/马鹏统一间距复核_20261016"
NEW=OUT/"统一间距10m与20m_性能优化"
OLD=ROOT/"outputs/马鹏固定间距10m与20m对比_20261016"
BASE=ROOT/"outputs/马鹏全线断面直接计量_20261016/全线计算摘要.json"


def main():
    baseline=read(BASE);manifest=read(NEW/"共同输入与计时口径.json")
    source=NEW/"共同计算输入.json"
    assert sha(source)==sha(OLD/"共同计算输入.json")
    historical=read(OUT/"历史对比/7292与前轮固定间距历史比较.json")
    labels=[("原7292条",baseline)]+[(f"前轮{step}m",read(OLD/f"{step}m/计算摘要.json")) for step in (10,20)]
    labels += [(f"新{step}m统一间距",read(NEW/f"{step}m/计算摘要.json")) for step in (10,20)]
    for step in (10,20):
        initial=read(OUT/f"统一间距10m与20m/{step}m/计算摘要.json")
        current=read(NEW/f"{step}m/计算摘要.json")
        assert initial["input_hash"]==current["input_hash"]
        assert initial["volumes"]==current["volumes"] and initial["rows"]==current["rows"],"性能优化改变了数量结果"
    rows=[]
    for label,data in labels:
        differences=[]
        for key,name in VOLUMES:
            a,b=baseline["volumes"][key],data["volumes"][key]
            differences.append({"key":key,"label":name,"baseline":a,"current":b,"delta":b-a,
                                "percent":(b-a)/a*100 if a else None})
        row={"scheme":label,"section_count":data["section_count"],"segment_count":data["segment_count"],
             "volumes":data["volumes"],"differences_vs_7292":differences}
        if label=="原7292条":row.update(reported_elapsed_seconds=data["calculation_elapsed_seconds"],timing_basis="包含地形加载、来源哈希复核和完整记录保存，仅供参考")
        else:row.update(calculation_wall_seconds=data["calculation_wall_seconds"],calculation_cpu_seconds=data["calculation_cpu_seconds"],timing_basis=manifest["timing"])
        if label.startswith("新"):
            row.update(regular_grid_location_count=data["regular_grid_location_count"],
                       unique_route_station_count=data["unique_route_station_count"],
                       mandatory_boundary_additional_records=data["mandatory_boundary_additional_records"])
        rows.append(row)
    for row in rows:
        assert math.isclose(row["volumes"]["total_fill_volume"],row["volumes"]["backfill_volume"]+row["volumes"]["embankment_volume"],abs_tol=1e-6)
    speed=[]
    for i,step in enumerate((10,20)):
        previous,current=rows[i+1],rows[i+3]
        speed.append({"spacing_m":step,"before_seconds":previous["calculation_wall_seconds"],
                      "after_seconds":current["calculation_wall_seconds"],
                      "time_reduction_percent":(1-current["calculation_wall_seconds"]/previous["calculation_wall_seconds"])*100,
                      "speedup":previous["calculation_wall_seconds"]/current["calculation_wall_seconds"]})
    result={"status":"VERIFIED","scope":manifest["scope"],"source_inputs_byte_identical":True,
        "source_inputs_sha256":sha(source),"historical_analysis_sha256":sha(OUT/"历史对比/7292与前轮固定间距历史比较.json"),
        "baseline_path":str(BASE),"baseline_sha256":sha(BASE),"schemes":rows,"speed_vs_previous_fixed":speed,
        "count_explanation":"20m常规网格347点；加68个非网格施工交界后共415个物理桩号；交界两侧各按本区段结构剖切，形成483条断面记录。10m同理为692个常规网格点、760个物理桩号、828条记录。",
        "difference_basis":"百分比均以原7292条结果为基数，不将密集断面近似值作为实测真值。",
        "retained_geometry":"原平面241线元和558个纵断面节点全部保留用于定位与求高程，仅不再强制在每个节点剖切。"}
    write(OUT/"7292条与统一间距实算对比.json",result)
    lines=["马鹏全线：原7292条与统一断面间距实算对比", "",result["scope"],
           "同一设计、地形、施工参数和独立断面计量口径。", "",
           "方案\t断面记录\t积分段\t纯算量秒\t挖方m³\t周边回填m³\t新增填筑m³\t总填方m³\t混凝土m³\t垫层m³"]
    for r in rows:
        seconds=f"{r['calculation_wall_seconds']:.3f}" if "calculation_wall_seconds" in r else "原记录259.073，口径不同"
        lines.append("\t".join([r["scheme"],str(r["section_count"]),str(r["segment_count"]),seconds,
                                *[f"{r['volumes'][key]:.3f}" for key,_ in VOLUMES]]))
    lines.extend(["","相对原7292条的变化："])
    for r in rows[1:]:
        lines.append(r["scheme"]+"："+"；".join(f"{d['label']}{d['delta']:+.3f}m³（{d['percent']:+.4f}%）" for d in r["differences_vs_7292"]))
    lines.extend(["",result["count_explanation"],result["retained_geometry"],"",manifest["timing"],
        "旧7292条的259.073秒包含地形加载、保护文件哈希复核及完整记录保存，不直接据此计算提速倍数。",
        "本次各间距串行计算一次；前轮固定间距与本次使用相同纯算量计时边界。"])
    for r in speed:
        change=(f"耗时减少{r['time_reduction_percent']:.2f}%" if r['time_reduction_percent']>=0 else f"耗时增加{-r['time_reduction_percent']:.2f}%")
        lines.append(f"{r['spacing_m']}m优化前{r['before_seconds']:.3f}秒，优化后{r['after_seconds']:.3f}秒，{change}，速度为原来的{r['speedup']:.2f}倍。")
    lines.extend(["", "各方案原有施工假定和待补项目保持一致；原成果保留，新的完整断面、分段积分和来源校验记录另存于本目录。"])
    (OUT/"对比结果.txt").write_text("\n".join(lines)+"\n",encoding="utf8")
    print(json.dumps({"schemes":rows,"speed":speed},ensure_ascii=False),flush=True)


if __name__=="__main__":main()
