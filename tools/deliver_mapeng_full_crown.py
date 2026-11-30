"""Publish the recalculated full line with every computed section and openable project."""
from __future__ import annotations
from copy import deepcopy
import gc
import json
import math
from pathlib import Path
import subprocess
import sys
import time
import traceback

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
sys.stdout.reconfigure(encoding="utf8")
from recalculate_mapeng_full_crown import OUT,read,write,sha
NODE=Path("C:/Users/Lenovo/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe")
MARKER=Path("C:/Users/Lenovo/.codex/plugins/cache/openai-primary-runtime/spreadsheets/26.1013.11914/skills/spreadsheets/container_tools/mark_artifact_operation_started.mjs")
DELIVERY=OUT/"全线成果"


def text_value(value):
    if isinstance(value,(dict,list,tuple)):return json.dumps(value,ensure_ascii=False,separators=(",",":"))
    return value


def station(value):
    km,m=divmod(round(float(value)*1000),1000000)
    return f"K{km}+{m/1000:07.3f}"


def ranges(values):
    return "；".join(f"{station(a)}～{station(b)}" for a,b in values)


def missing_scope(row):
    if row.get("source_station_locations"):
        return "节点位置："+"；".join(station(item["station"]) for item in row["source_station_locations"])+"（构造起止范围待补）"
    value=ranges(row.get("station_ranges",[])) or "按明确的专项适用范围补充"
    if row.get("label") in ("接缝处理","止水材料","钢筋","排水沟及附属排水","边坡支护"):
        value="候选涉及区段，实际布置与适用范围待补："+value
    return value


def workbook_data(payload):
    from 土石方计算.io.workbench_drawings import _QUANTITY_COLUMNS,_quantity_row,_binding_rows
    audit=read(OUT/"准备核查/马鹏全线路线与缺参集中核查.json")
    assets=payload.get("rows",payload["assets"]);items=payload["quantity_items"]
    vkeys=("excavation_volume","backfill_volume","embankment_volume","total_fill_volume","concrete_volume","bedding_volume")
    labels=("天然开挖","结构周边回填","新增填筑","总填方","结构混凝土","垫层")
    last=len(assets)+1
    summary=[["马鹏支渠全线工程量（渠顶起坡新规则）","数量","单位","计量说明"]]
    for i,(key,label) in enumerate(zip(vkeys,labels),2):
        col="EFGHIJ"[i-2]
        formula=f"=SUM('分项工程量'!{col}2:{col}{last})" if key!="total_fill_volume" else "=SUM(B3:B4)"
        summary.append([label,formula,"m³","周边回填与新增填筑分别列示" if key=="total_fill_volume" else None])
    summary.extend([
        ["全线起点",0.,"m",None],["全线终点",audit["route_length_m"],"m",None],
        ["施工分段",len(assets),"段","已保留真实图纸工况切段"],
        ["计算断面",len(payload["sections"]),"个","每个计算断面均导出到DXF"],
        ["积分段",len(payload["segments"]),"段","真实地形剖切及中点积分"],
        ["图纸绑定",len(payload["inputs"]["workbench"].get("drawing_bindings",[])),"条",None],
        ["工程范围","全线K0+000～K6+909.825",None,"U型明渠、圆涵及两座倒虹吸；源无渡槽、隧洞"],
        ["设计与施工依据","当前水面线、实际地形及已列施工暂用值",None,"待补参数和未计项目见集中清单"],
        ["数据更新方式","在主程序修改参数后重新计算",None,"表中为本次计算快照；汇总公式追溯到本表明细"],
    ])
    missing=[["类别","项目或参数","当前采用或处理","需补充或确认","影响桩号/范围","计量状态","用户补充/确认"]]
    for row in audit.get("effective_assumption_rows",[]):
        label=row.get("label",row.get("field"))+(f"（{row['unit']}）" if row.get("unit") else "")
        value=text_value(row.get("effective_value"))
        if isinstance(value,str):
            value={"flat":"平底沟槽","offset":"沿结构外轮廓偏移","union_terrain":"渠堤与原地形联合完成面",
                "restore_terrain":"恢复原地面","cover_depth":"按管顶覆土生成","actual_axis":"采用实际设计管轴",
                "buried":"明挖埋管","concrete":"混凝土","steel":"钢材","same_as_wall":"与管壁同材"}.get(value,value)
        if row.get("field")=="construction.target_mode" and row.get("effective_value")=="union_terrain":
            value="U型渠堤与原地形联合；圆涵管顶以上保留开放切槽（暂用）"
        missing.append([row.get("category"),label,value,
            row.get("user_needs_to_clarify",row.get("basis")),ranges(row.get("station_ranges",[])),"已采用暂用值参与计算",None])
    for row in audit.get("unmeasured_items",[]):
        missing.append([row.get("category"),row.get("label"),row.get("note","未另计"),
            row.get("required_parameters"),missing_scope(row),
            "未独立计量，数量待定；不代表工程量为0",None])
    for row in audit.get("additional_parameter_confirmations",[]):
        missing.append(["图纸适用性待确认",row.get("label"),row.get("current_treatment"),
            row.get("user_needs_to_clarify"),"对应图纸工况分段","沿用本次明确处理，待确认",None])
    for row in audit.get("original_source_missing",[]):
        missing.append([row.get("category"),row.get("item"),row.get("current_treatment"),
            row.get("needed","补充专项实际设计资料及明确尺寸"),missing_scope(row), "沿用已列处理；专项细部待补",None])
    for issue in payload.get("quantity_scope_issues",[]):
        missing.append(["本次算量缺项",issue.get("name") or issue.get("asset_id"),issue.get("message"),"补齐后在主程序重算","对应对象区段","待补",None])
    for issue in payload.get("excluded_assets",[]):
        missing.append(["未计对象",issue.get("name") or issue.get("asset_id"),issue.get("reason"),"补齐设计与施工参数","对应对象区段","未计量",None])
    details=[["对象编号","区段名称","起点 m","终点 m",*[x+" m³" for x in labels]]]
    details.extend([[r["asset_id"],r.get("name"),r["station_start"],r["station_end"],*[r[k] for k in vkeys]] for r in assets])
    areas=[["断面编号","对象编号","桩号 m","设计高程 m","天然开挖 m²","周边回填 m²","新增填筑 m²","混凝土 m²","垫层 m²","取值侧"]]
    areas.extend([[s["section_id"],s["asset_id"],s["station"],s.get("design_elevation"),
        *[s["roles"][key]["area"] for key in ("excavation","backfill","embankment")],
        s.get("material_areas",{}).get("concrete"),s.get("material_areas",{}).get("bedding"),s.get("side")] for s in payload["sections"]])
    segments=[["对象编号","起点 m","中点 m","终点 m","段长 m",*[x+" m³" for x in labels],"积分公式","起点断面","中点断面","终点断面"]]
    segments.extend([[s["asset_id"],s["station_start"],s.get("mid_station"),s["station_end"],s.get("length"),
        *[s[k] for k in vkeys],s.get("integration_rule"),s.get("start_section_id"),s.get("mid_section_id"),s.get("end_section_id")] for s in payload["segments"]])
    material_headers=[label for _,label in _QUANTITY_COLUMNS]
    material_rows=[material_headers,*[_quantity_row(item) for item in items]]
    material_segments=[material_headers,*[_quantity_row(item,{k:segment.get(k) for k in ("asset_id","asset_name","station_start","station_end")})
        for segment in payload["segments"] for item in segment.get("quantity_items",[])]]
    bindings=[["工程身份","线路编号","对象编号","起点 m","终点 m","模板编号","模板版本","图纸编号","图纸/模板名称","原图SHA256",
        "原图实体编号","适用范围","图纸参数快照","保留用户覆盖","缺项及未计分项","警示或冲突","采用状态"],*_binding_rows(payload)]
    info=[["项目","说明"],["计算范围","马鹏支渠全线0～6909.824957912m，69施工分段，未采用局部TEST。"],
        ["开挖规则","U型渠身以下沿结构和附层外轮廓开挖，从渠顶平台外缘接上部边坡；圆涵及倒虹吸按明挖管沟。"],
        ["实际设计","水面线计算工程.qxproj，原始批量表：马鹏支渠批量计算表.xlsx。净空、角度及高程保持原设计成果。"],
        ["原始地形","马鹏真实测点与等高线联合地形，沿用已净化并核对的原始网格。"],
        ["采样与复算","5m起步，关键节点与真实中点加断面；全线分项1%＋10m³，逐对象5%＋100m³。实际加密结果见验收记录。"],
        ["材料计量","体积m³、铺设面积m²分别列示；材料构件是既有汇总量的细分时，不重复相加。"],
        ["未计量不为零","接缝、止水、钢筋、排水、支护、膜搭接及局部渐变细部按集中清单补齐后另计。"],
        ["渡槽及隧洞","本工程原始水面线、原表及全线对象核查均未发现，按用户确认不另行补设。"],
        ["计算身份",payload["input_hash"]],["算法规则",payload["calculation_contract"]],
        ["原地形SHA256",payload["terrain"].get("source_sha256")],
        ["水面线源SHA256",payload["inputs"]["workbench"]["design_source"]["hydraulic_project_sha256"]]]
    for issue in payload.get("diagnostics",[]):
        if not issue.get("resolved"):info.append([issue.get("code","说明"),issue.get("message",text_value(issue))])
    sheets=[
        {"name":"工程量汇总","rows":summary,"widths":[46,40,12,74],"wrapColumns":[1,2,4],"renderRanges":["A1:D16"],"rowHeights":{"1":34,"14":40,"15":40,"16":40},"numberFormats":{"B8:B9":"0.000","B10:B13":"0"}},
        {"name":"缺参数集中清单","rows":missing,"widths":[29,44,64,64,72,36,42],"wrapColumns":[1,2,3,4,5,6,7],"rowHeight":52,"inputRanges":[f"G2:G{len(missing)}"],"renderRanges":["A1:D12"]},
        {"name":"分项工程量","rows":details,"widths":[45,26,18,18,22,22,22,22,22,22],"renderRanges":["A1:J10"]},
        {"name":"断面面积","rows":areas,"widths":[44,44,18,18,22,22,22,22,22,16],"wrapColumns":[1],"renderRanges":["A1:J10"]},
        {"name":"分段积分","rows":segments,"widths":[44,18,18,18,18,22,22,22,22,22,22,38,26,26,26],"renderRanges":["A1:K10"]},
        {"name":"材料构件工程量","rows":material_rows,"widths":[44,26,18,18,30,32,22,22,22,16,48,36,36,28,30,72,40],"wrapColumns":[6,11,12,13,14,15,16,17],"renderRanges":["A1:K10"]},
        {"name":"材料构件分段明细","rows":material_segments,"widths":[44,26,18,18,30,32,22,22,22,16,48,36,36,28,30,72,40],"renderRanges":["A1:K10"]},
        {"name":"图纸绑定依据","rows":bindings,"widths":[40,40,44,18,18,28,20,28,36,72,36,40,86,54,62,62,30],"wrapColumns":[9,10,11,12,13,14,15,16,17],"renderRanges":["A1:I8"]},
        {"name":"计算说明","rows":info,"widths":[34,125],"wrapColumns":[1,2],"rowHeights":{str(i):48 for i in range(2,len(info)+1)},"renderRanges":["A1:B13"]},
    ]
    checks=[{"sheet":"工程量汇总","cell":f"B{i}","value":payload[k],"tolerance":1e-7} for i,k in enumerate(vkeys,2)]
    data={"title":"马鹏支渠全线新规则工程量","sheets":sheets,"expected":{"sheetCount":len(sheets),"checks":checks},
        "evidenceDirectory":str(OUT/"验收证据/工程量表"),"recalculationProbes":[{"source":{"sheet":"分项工程量","cell":"E2"},"delta":1.,"targets":[{"sheet":"工程量汇总","cell":"B2","multiplier":1.}]}]}
    write(OUT/"工作簿数据.json",data,pretty=False)
    write(OUT/"集中参数清单.json",{"rows":missing,"source_audit_sha256":sha(OUT/"准备核查/马鹏全线路线与缺参集中核查.json")})
    return data


def main():
    from 土石方计算.services.workbench_delivery import delivery_support_directory, save_workbench_delivery
    from 土石方计算.io import workbench_drawings
    from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT,source_project_hash
    payload=read(OUT/"全线当前计算结果.json")
    source_record=read(OUT/"本次来源与全线范围.json")
    assert payload["status"]=="READY" and payload["converged"] and not payload.get("test_only")
    assert payload["calculation_contract"]==COMPUTATION_CONTRACT
    for file,digest in source_record["source_sha256"].items():assert sha(file)==digest
    data=workbook_data(payload)
    original_writer=workbench_drawings.save_xlsx
    def artifact_writer(current,path):
        marker_record=OUT/"表格作者操作登记.json"
        if not marker_record.exists():
            proc=subprocess.run([str(NODE),str(MARKER),"--operation-kind","create","--expected-output-count","1","--output-format","xlsx"],capture_output=True,text=True,encoding="utf8")
            if proc.returncode:raise RuntimeError(proc.stdout+proc.stderr)
            write(marker_record,{"completed":True,"output":proc.stdout})
        proc=subprocess.run([str(NODE),str(ROOT/"tools/build_mapeng_full_workbook.mjs"),str(OUT/"工作簿数据.json"),str(path)],capture_output=True,text=True,encoding="utf8")
        print(proc.stdout,flush=True)
        if proc.returncode:raise RuntimeError(proc.stderr[-12000:])
        from openpyxl import load_workbook
        saved=load_workbook(path,read_only=True,data_only=True)
        try:
            for check in data["expected"]["checks"]:
                value=saved[check["sheet"]][check["cell"]].value
                assert isinstance(value,(int,float)) and math.isclose(value,check["value"],rel_tol=1e-12,abs_tol=1e-7),(check,value)
            for spec in data["sheets"]:
                if saved[spec["name"]].max_row is None:
                    saved[spec["name"]].calculate_dimension(force=True)
                assert saved[spec["name"]].max_row==len(spec["rows"]),(spec["name"],saved[spec["name"]].max_row,len(spec["rows"]))
            assert [r[0] for r in saved["断面面积"].iter_rows(min_row=2,values_only=True)]==[s["section_id"] for s in current["sections"]]
        finally:saved.close()
        return {"saved_reopened":True,"numeric_quantities_verified":True,"section_count":len(current["sections"]),
            "segment_count":len(current["segments"]),"quantity_item_count":len(current["quantity_items"]),
            "component_units_sources_verified":True,"workbook_writer":"artifact_tool","central_parameter_list":True}
    workbench_drawings.save_xlsx=artifact_writer
    project=read(payload["inputs"]["workbench"]["design_source"]["hydraulic_project"])
    assert source_project_hash(project)==source_record["source_project_hash"]
    started=time.monotonic()
    def progress(phase,fraction,message):
        write(OUT/"交付进度.json",{"status":"RUNNING","phase":phase,"fraction":fraction,"message":message,"elapsed_seconds":time.monotonic()-started})
        print(json.dumps({"phase":phase,"fraction":fraction,"message":message},ensure_ascii=False),flush=True)
    try:
        save_workbench_delivery(payload,DELIVERY,project_snapshot=project,
            drawing_options={"interval":5.,"all_sections":True,"paper":"A1","scale":0},progress=progress)
    finally:workbench_drawings.save_xlsx=original_writer
    drawing_audit=read(delivery_support_directory(DELIVERY)/"施工断面.dxf.audit.json")
    assert drawing_audit["all_sections"] is True
    assert drawing_audit["display_section_count"]==drawing_audit["complete_section_count"]==len(payload["sections"])
    assert {s["section_id"] for s in drawing_audit["sections"]}=={s["section_id"] for s in payload["sections"]}
    assert drawing_audit["audit_errors"]==0
    for file,digest in source_record["source_sha256"].items():assert sha(file)==digest
    summary=read(OUT/"全线计算摘要.json")
    record={"status":"SAVED","delivery":str(DELIVERY),"input_hash":payload["input_hash"],"test_only":False,
        "section_count":len(payload["sections"]),"segment_count":len(payload["segments"]),"dxf_all_sections_exact":True,
        "dxf_audit_errors":0,"workbook_sheet_count":len(data["sheets"]),"volumes":summary["volumes"],
        "source_sha256_unchanged":source_record["source_sha256"],"elapsed_seconds":time.monotonic()-started}
    write(OUT/"全线成果保存核对.json",record)
    print(json.dumps(record,ensure_ascii=False),flush=True)


if __name__=="__main__":
    try:main()
    except Exception as e:
        write(OUT/"本次交付失败记录.json",{"status":"FAILED","error_type":type(e).__name__,"message":str(e),"traceback":traceback.format_exc()})
        raise
