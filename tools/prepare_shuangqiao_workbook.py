"""Prepare tabular workbook inputs from the actual Shuangqiao section result.

This does not calculate or replace terrain quantities. Numeric section/segment
records remain tied to the supplied result; Excel formulas roll them up.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

VOLUME_KEYS = ("excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume")
LABELS = ("天然开挖", "结构周边回填", "新增填筑", "总填方")


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def text(value):
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value


def source_text(value):
    """Keep source identity readable without exposing local directory details."""
    def clean(item):
        if isinstance(item, str) and (re.match(r"^[A-Za-z]:[\\/]", item) or item.startswith("/")):
            return Path(item).name
        if isinstance(item, dict):
            return {key:clean(entry) for key,entry in item.items()}
        if isinstance(item, (list, tuple)):
            return [clean(entry) for entry in item]
        return item
    return text(clean(value))


def finite(value, context):
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"Missing/non-finite numeric source: {context}: {value!r}")
    return float(value)


def station_text(value):
    number = finite(value, "station")
    km = int(number // 1000)
    return f"K{km}+{number-km*1000:07.3f}"


def range_text(record):
    if isinstance(record, str):
        return record
    if isinstance(record, (tuple, list)):
        start, end = record[:2]
        return f"{station_text(start)}～{station_text(end)}"
    start = record.get("station_start", record.get("start_station"))
    end = record.get("station_end", record.get("end_station"))
    scope = (f"{station_text(start)}～{station_text(end)}" if start is not None and end is not None
        else record.get("scope", record.get("label", "范围待明确")))
    reason = record.get("reason", record.get("note"))
    return f"{scope}：{reason}" if reason else scope


def contiguous_ranges(segments):
    ranges = []
    for segment in sorted(segments, key=lambda item: (item["station_start"], item["station_end"])):
        start, end = segment["station_start"], segment["station_end"]
        if ranges and abs(ranges[-1][1]-start) < 1e-6:
            ranges[-1][1] = end
        else:
            ranges.append([start, end])
    return ranges


def normalize_calculation_context(source, payload, source_path=None):
    """Turn the saved calculation basis into a concise engineering input table."""
    parameters = source["user_construction_parameters"]
    axis = source["axis_source"]
    support_angle = finite(parameters["support_angle_degrees"], "pipe support angle")
    base_depth = finite(parameters["pipe_bedding_base_depth_m"], "pipe bedding base depth")
    width_mode = parameters["pipe_bedding_width_mode"]
    full_working_width = width_mode in ("trench_bottom", "trench_bottom_width", "full_trench_width", "full_working_width", "working_space")
    if width_mode != "support_chord" and not full_working_width:
        raise ValueError(f"Unrecognized actual bedding width mode: {width_mode}")
    if full_working_width:
        for name, width in parameters["derived_bedding_bottom_width_m"].items():
            if not math.isclose(width, parameters["trench_bottom_widths_m"][name], abs_tol=1e-7):
                raise ValueError("Full working-width bedding must match the actual trench bottom width")
    included = math.fsum(segment["station_end"]-segment["station_start"] for segment in payload["segments"])
    if payload.get("status") != "READY" or payload.get("test_only"):
        raise ValueError("Only the current READY result may produce the final workbook")
    if not math.isclose(included, source["included_length_m"], abs_tol=1e-6, rel_tol=1e-12):
        raise ValueError("Calculated coverage differs from the specified included scope")
    excluded = math.fsum(item["station_end"]-item["station_start"] for item in source["excluded_assets"])
    if not math.isclose(included+excluded, source["total_route_length_m"], abs_tol=1e-6, rel_tol=1e-12):
        raise ValueError("Included and excluded ranges do not cover the full source route")
    rows = []
    def row(label, value, unit=None, basis="用户确认", scope="本次有压管道明挖范围", status="已采用"):
        rows.append({"label":label,"value":value,"unit":unit,"basis":basis,"scope":scope,"status":status})
    row("设计纵剖高程基准", "管中心线", basis=axis["profile_reference_basis"])
    row("设计纵剖文件", Path(axis["profile_dwg"]).name, basis=f"SHA256 {axis['profile_sha256']}")
    for pipe_name, diameter in source["outer_diameters_m"].items():
        ranges = [item for item in source["intervals"] if item["source_type"] == "有压管道" and math.isclose(item["outer_diameter_m"],diameter)]
        row(f"{pipe_name}管道外径", diameter, "m", scope="；".join(range_text(item) for item in ranges))
    row("左侧工作面宽", parameters["working_space_left_m"], "m", "用户确认，自管外壁量取")
    row("右侧工作面宽", parameters["working_space_right_m"], "m", "用户确认，自管外壁量取")
    row("左侧开挖边坡（竖:横）", f"1:{parameters['excavation_slope_left']:g}")
    row("右侧开挖边坡（竖:横）", f"1:{parameters['excavation_slope_right']:g}")
    row("管基包角", support_angle, "°")
    row("管基基底低于管外底", base_depth, "m")
    row("管基/垫层宽度模式", "占满槽底整个工作面" if full_working_width else "包角端点弦宽", basis="用户确认")
    row("管基侧边封闭", parameters["pipe_bedding_side_closure"], basis="按确认包角及基底关系封闭")
    for pipe_name, width in parameters["derived_bedding_bottom_width_m"].items():
        row(f"{pipe_name}管基/垫层底宽", width, "m", "槽底全工作面宽，与沟槽底宽一致" if full_working_width else f"管外径×sin({support_angle:g}°/2)，包角端点弦宽", pipe_name, "按确认参数计算")
    for pipe_name, width in parameters["trench_bottom_widths_m"].items():
        row(f"{pipe_name}沟槽底宽", width, "m", "管外径＋左、右各0.8m外壁工作面", pipe_name, "按确认参数计算")
    row("完成面", "恢复原地形", basis="当前计算输入 target_mode=restore_terrain", status="当前计算设置")
    row("开挖底面", "平底沟槽", basis="当前计算输入 excavation_base_mode=flat", status="当前计算设置")
    row("管材工程量", "未计量", basis="仅采用外包轮廓；未将管壁或内径设为设计输入", status="本次不计")
    width_text = "，".join(f"{name} {width:.3f}m" for name,width in parameters["derived_bedding_bottom_width_m"].items())
    notes = [
        f"{support_angle:g}°管基按管外底以下{base_depth:.3f}m确定水平基底；{parameters['pipe_bedding_side_closure']}。",
        (f"管基/垫层占满槽底整个工作面，实际宽度为{width_text}，不采用包角端点弦宽。" if full_working_width else f"管基采用包角端点弦宽，实际宽度为{width_text}。"),
        f"工作面自管外壁量取：左{parameters['working_space_left_m']:g}m、右{parameters['working_space_right_m']:g}m；沟槽底宽按管外径加两侧工作面计算。",
        "只统计天然开挖、结构周边回填、新增填筑及总填方。管基几何参与占位扣除，本表不另列管基或管材工程量。",
        "采用实际管轴、恢复原地形。程序保留的管顶覆土2.5m及渠堤平台、填坡默认值在本次计算模式下未启用。",
        "本次按固定10m平均断面法完成计算，未进行自适应间距收敛复算。",
    ]
    sources = [{"label":"源文件及SHA256", "value":f"{Path(file).name}：{sha}"} for file,sha in source["source_sha256"].items()]
    sources.append({"label":"计算地形及SHA256", "value":f"{Path(source['terrain_cache_path']).name}：{source['terrain_cache_sha256']}"})
    normalized = {"scope_status":"complete", "scope":f"双桥支管全线0～{source['total_route_length_m']:.3f}m中的有压管道明挖范围；定向钻按原清单剔除。",
        "design_elevation_label":"管中心高程 m", "design_parameters":rows,"sources":sources,"notes":notes,"non_excavation_assets":source["excluded_assets"]}
    if source_path:
        normalized["source_context_sha256"] = hashlib.sha256(Path(source_path).read_bytes()).hexdigest()
    return normalized


def prepare(payload_path: Path, output: Path, context_path: Path | None = None):
    p = read(payload_path)
    context = read(context_path) if context_path else {}
    assets = p.get("rows") or p.get("assets") or []
    sections = p.get("sections") or []
    segments = p.get("segments") or []
    pending_ranges = context.get("pending_ranges", p.get("pending_ranges", []))
    partial = (context.get("scope_status", p.get("scope_status")) in ("partial", "incomplete", "未全线")
        or bool(pending_ranges) or p.get("partial") is True or p.get("status") in ("PARTIAL", "INCOMPLETE"))
    if partial and context.get("scope_status") == "complete":
        raise ValueError("Complete scope conflicts with partial or pending source records")
    if partial and not pending_ranges:
        raise ValueError("Partial workbook requires explicit pending_ranges; pending quantities cannot be represented as zero")
    title = "双桥支管挖填量（未全线）" if partial else "双桥支管有压管道挖填量"
    validation = p.get("validation") or {}
    accuracy = p.get("inputs", {}).get("accuracy") or {}
    sampling_mode = validation.get("sampling_mode", accuracy.get("sampling_mode", p.get("sampling_mode", "adaptive")))
    profile_step = finite(accuracy.get("profile_step", validation.get("profile_step", 10)), "requested profile step")
    if not math.isclose(profile_step, 10, abs_tol=1e-9):
        raise ValueError("Actual payload profile_step differs from the requested 10 m")
    fixed_sampling = sampling_mode == "fixed"
    if fixed_sampling:
        sampling_note = "固定间距10m，平均断面法。沿线路统一布置，仅在结构和材料起止处补必要断面，不另剖积分中点。"
        engine_note = next((item.get("message") for item in p.get("diagnostics", [])
            if item.get("code") == "engineering_section_method" and item.get("message")), None)
        if engine_note:
            sampling_note = engine_note + ("不另剖积分中点。" if "中点" not in engine_note else "")
    else:
        sampling_note = "常规断面间距10m，并保留端点、工况变化节点及实际积分中点。"
    segment_volume_columns = "EFG" if fixed_sampling else "FGH"
    if not assets or not sections or not segments:
        raise ValueError("Actual assets, sections and segments are all required")
    ids = {a["asset_id"] for a in assets}
    if len(ids) != len(assets):
        raise ValueError("Duplicate asset IDs")
    section_ids = {s["section_id"] for s in sections}
    if len(section_ids) != len(sections):
        raise ValueError("Duplicate section IDs")
    for s in segments:
        if s["asset_id"] not in ids:
            raise ValueError("Segment references an unknown asset")
        if fixed_sampling and (s.get("mid_section_id") or s.get("integration_rule") != "average_end_sections"):
            raise ValueError("Fixed sampling requires endpoint averaging without midpoint sections")
        for key in ("start_section_id", "mid_section_id", "end_section_id"):
            if s.get(key) and s[key] not in section_ids:
                raise ValueError(f"Unknown segment section: {s[key]}")
        for key in VOLUME_KEYS:
            finite(s.get(key), f"segment {s['asset_id']} {key}")
        interval = finite(s["station_end"], "segment end") - finite(s["station_start"], "segment start")
        if interval <= 0 or interval > 10.000001:
            raise ValueError("Segment interval exceeds the requested 10 m")
        if s.get("length") is not None and not math.isclose(s["length"], interval, abs_tol=1e-7, rel_tol=1e-12):
            raise ValueError("Segment length differs from station interval")
    measured_ids = {s["asset_id"] for s in segments}
    unmeasured_ids = ids-measured_ids
    if unmeasured_ids and not partial:
        raise ValueError(f"Assets without measured segments require a partial scope: {sorted(unmeasured_ids)}")
    assets = [row for row in assets if row["asset_id"] in measured_ids]
    for row in assets:
        for key in VOLUME_KEYS:
            expected = finite(row.get(key), f"asset {row['asset_id']} {key}")
            actual = math.fsum(segment[key] for segment in segments if segment["asset_id"] == row["asset_id"])
            if not math.isclose(actual, expected, abs_tol=1e-6, rel_tol=1e-10):
                raise ValueError(f"Asset total differs from its measured segments: {row['asset_id']} {key}")
    if any(section["asset_id"] not in measured_ids for section in sections):
        raise ValueError("Unmeasured asset sections cannot enter measured section records")
    measured_ranges = contiguous_ranges(segments)
    totals = {key: math.fsum(s[key] for s in segments) for key in VOLUME_KEYS}
    for key in VOLUME_KEYS:
        if key in p and not math.isclose(totals[key], p[key], abs_tol=1e-6, rel_tol=1e-10):
            raise ValueError(f"Source segment sum differs from payload: {key}")
    if not math.isclose(totals["backfill_volume"] + totals["embankment_volume"], totals["total_fill_volume"], abs_tol=1e-6):
        raise ValueError("Source total fill does not reconcile")
    e = len(segments) + 1
    a = len(assets) + 1
    summary = [[None]*4, [title, None, None, None],
        ["计量项目", "数量", "单位", "范围与口径"]]
    for index, label in enumerate(LABELS):
        col = "FGHI"[index]
        summary.append([label, f"=SUM('分项工程量'!{col}2:{col}{a})" if index < 3 else "=SUM(B5:B6)", "m³",
            ("按原地形分开统计天然开挖与填方", "恢复原地面范围内的结构周边回填", "高于原地面的新增填筑", "结构周边回填＋新增填筑")[index]])
    included_length = math.fsum(s["station_end"] - s["station_start"] for s in segments)
    summary.extend([
        ["计量长度", f"=SUM('分项工程量'!E2:E{a})", "m", "仅纳入本次有压管道明挖范围"],
        ["断面间距", profile_step, "m", "沿线路统一布置，仅结构和材料起止处补必要断面" if fixed_sampling else "保留端点、工况变化节点和实际积分中点"],
        ["施工分项", len(assets), "段", None],
        ["断面数量", len(sections), "个", "与本次计算结果的断面明细一致"],
        ["积分段数量", len(segments), "段", None],
        ["排除规则", "遇顶管和定向钻，均不计算挖填量", None, "详见排除清单"],
        ["重算方式", "更改设计、地形或施工参数后，在程序中重新计算", None, "本表断面与积分段为本次计算快照；汇总公式随明细更新"],
        ["范围状态", "已算区间成果，未全线" if partial else "本次指定范围已全部计算", None,
            "待补区间数量未知，未作为0计入汇总。待补区间不是顶管或定向钻排除项。" if partial else None],
        ["已算范围", "；".join(range_text(record) for record in measured_ranges), None, "以原积分段实际覆盖范围为准"],
    ])
    if partial:
        summary.append(["待补范围", "；".join(range_text(record) for record in pending_ranges), None, "未计量，数量待补后重算"])
    details = [["对象编号", "分项名称", "起点 m", "终点 m", "长度 m", *[x+" m³" for x in LABELS]]]
    for i, r in enumerate(assets, 2):
        asset_segments = [segment for segment in segments if segment["asset_id"] == r["asset_id"]]
        start = min(segment["station_start"] for segment in asset_segments)
        end = max(segment["station_end"] for segment in asset_segments)
        length_col = "D" if fixed_sampling else "E"
        details.append([r["asset_id"], r.get("name", r.get("asset_name")), start, end,
            f'=SUMIFS(\'分段积分\'!${length_col}$2:${length_col}${e},\'分段积分\'!$A$2:$A${e},A{i})',
            *[f'=SUMIFS(\'分段积分\'!${col}$2:${col}${e},\'分段积分\'!$A$2:$A${e},A{i})' for col in segment_volume_columns], f"=SUM(G{i}:H{i})"])
    section_rows = [["断面编号", "对象编号", "桩号 m", context.get("design_elevation_label", "设计高程 m"), "天然开挖 m²", "周边回填 m²", "新增填筑 m²", "取值侧"]]
    for s in sections:
        section_rows.append([s["section_id"], s["asset_id"], s["station"], s.get("design_elevation"),
            *[finite(s["roles"][key]["area"], f"{s['section_id']} {key}") for key in ("excavation", "backfill", "embankment")], s.get("side")])
    segment_rows = [["对象编号", "起点 m", *([] if fixed_sampling else ["中点 m"]), "终点 m", "段长 m", *[x+" m³" for x in LABELS], "积分规则", "起点断面", *([] if fixed_sampling else ["中点断面"]), "终点断面"]]
    for i, s in enumerate(segments, 2):
        segment_rows.append([s["asset_id"], s["station_start"], *([] if fixed_sampling else [s.get("mid_station")]), s["station_end"], s.get("length", s["station_end"]-s["station_start"]),
            s["excavation_volume"], s["backfill_volume"], s["embankment_volume"], f"=SUM({'F' if fixed_sampling else 'G'}{i}:{'G' if fixed_sampling else 'H'}{i})",
            {"average_end_sections":"平均端点断面积分", "actual_midpoint_Simpson":"实际中点辛普森积分"}.get(s.get("integration_rule"),s.get("integration_rule")),
            s.get("start_section_id"), *([] if fixed_sampling else [s.get("mid_section_id")]), s.get("end_section_id")])
    excluded_source = context.get("non_excavation_assets", context.get("excluded_assets", p.get("excluded_assets", [])))
    excluded = [["对象编号", "名称/施工方式", "起点 m", "终点 m", "长度 m", "不计范围与依据"]]
    for i, r in enumerate(excluded_source, 2):
        if any(word in text(r) for word in ("计算失败", "待补", "地形缺失", "放坡未接地")):
            raise ValueError("Unmeasured/pending intervals must stay separate from the original trenchless exclusions")
        start = r.get("station_start", r.get("start_station"))
        end = r.get("station_end", r.get("end_station"))
        excluded.append([r.get("asset_id") or r.get("source_identity") or r.get("id"), r.get("name", r.get("construction_method", r.get("type"))), start, end,
            f"=D{i}-C{i}" if isinstance(start, (int, float)) and isinstance(end, (int, float)) else None,
            r.get("reason", "用户规定：顶管和定向钻均不计挖填量")])
    if len(excluded) == 1:
        excluded.append([None, "本次范围中未发现顶管或定向钻对象", None, None, None, "程序仍执行统一排除规则"])
    info = [["项目", "本次取值或处理"],
        ["计算方法", "真实地形逐桩剖切，采用本次程序输出的断面与分段积分；不同对象间不跨越排除区间插值算量。"],
        ["计量范围", context.get("scope", "双桥支管有压管道明挖段；顶管及定向钻不计挖填量。")],
        ["范围状态", "仅为已算区间，未全线。待补区间数量未知，不按0计入汇总。" if partial else "本次指定范围已全部计算。"],
        ["已算范围", "；".join(range_text(record) for record in measured_ranges)],
        ["断面设置", sampling_note],
        ["积分方法", "平均端点断面积分：V＝L×(A起＋A终)/2。" if fixed_sampling else "按本次各段真实积分规则计算，积分中点为实际剖切断面。"],
        ["天然开挖", "开挖施工轮廓与原地形相交范围。"],
        ["结构周边回填", "开挖后、恢复原地形范围内的结构周边回填，扣除管道外包占位及已计管基等材料占位。"],
        ["新增填筑", "按本次完成面高于原地形的部分单独计量；不与周边回填混列。"],
        ["用户排除规则", "顶管、定向钻均排除挖填量。"],
        ["计算来源", context.get("payload_label", payload_path.name)],
        ["计算结果 SHA256", hashlib.sha256(payload_path.read_bytes()).hexdigest()],
        ["计算身份", text(p.get("input_hash"))],
        ["算法规则", text(p.get("calculation_contract"))],
    ]
    for source in context.get("sources", []):
        info.append([source.get("label", "来源"), source_text(source.get("value", source.get("path")))])
    for note in context.get("notes", []):
        info.append(["施工说明", text(note)])
    parameters = context.get("design_parameters", context.get("parameters", context.get("assumptions", [])))
    if not parameters:
        workbench = p.get("inputs", {}).get("workbench", {})
        for key in ("construction_defaults", "construction", "assumptions"):
            if workbench.get(key): info.append([f"计算输入 {key}", source_text(workbench[key])])
    for diagnostic in p.get("diagnostics", []):
        if not diagnostic.get("resolved") and diagnostic.get("code") not in ("engineering_section_method", "explicit_construction_assumptions"):
            info.append([diagnostic.get("code", "计算说明"), diagnostic.get("message", text(diagnostic))])
    info_headers = [1]
    info_formats = {}
    info_previews = [f"A1:B{min(len(info),16)}"]
    if len(info) > 16:
        info_previews.append(f"A17:B{len(info)}")
    if parameters:
        info.append([None, None])
        parameter_header_row = len(info)+1
        info_headers.append(parameter_header_row)
        info.append(["设计或施工参数", "本次参数值/处理", "单位", "依据/来源", "适用区间", "参数状态"])
        for parameter in parameters:
            value = parameter.get("value", parameter.get("effective_value"))
            state = parameter.get("status", parameter.get("state"))
            if value is None and not state:
                state = "待补设计输入"
            if state in ("待补", "待补设计输入", "unavailable") and value == 0:
                raise ValueError("A pending design input cannot be written as numeric zero")
            scope_value = parameter.get("scope", parameter.get("station_ranges"))
            if isinstance(scope_value, list):
                scope_value = "；".join(range_text(record) for record in scope_value)
            info.append([parameter.get("label", parameter.get("field", "施工参数")), text(value), parameter.get("unit"),
                source_text(parameter.get("basis", parameter.get("source"))), text(scope_value), state])
            if isinstance(value, (int, float)):
                info_formats[f"B{len(info)}"] = "0" if parameter.get("unit") in ("°", "deg", "度") else "0.000"
        info_previews.append(f"A{parameter_header_row}:F{len(info)}")
    if partial:
        info.append([None, None])
        pending_header_row = len(info)+1
        info_headers.append(pending_header_row)
        info.append(["待补区间", "未计量原因", "数量状态", "需补充或处理", "来源", "备注"])
        for record in pending_ranges:
            if isinstance(record, dict):
                info.append([range_text({key:value for key,value in record.items() if key not in ("reason", "note")}),
                    text(record.get("reason", record.get("note"))), "未知，未计量", text(record.get("required", record.get("action"))),
                    source_text(record.get("source")), "独立于顶管、定向钻排除清单"])
            else:
                info.append([range_text(record), "待补参数或地形后计算", "未知，未计量", None, None, "独立于顶管、定向钻排除清单"])
        info_previews.append(f"A{pending_header_row}:F{len(info)}")
    specs = [
        {"name":"工程量汇总", "rows":summary,"widths":[40,56,12,58],"headerRows":[3],"titleRows":[2],"totalRows":[7],"freezeRows":0,"wrapColumns":[1,2,4],"rowHeight":26,"rowHeights":{"2":34,"13":42,"14":46},"renderRanges":[f"A1:D{len(summary)}"],"numberFormats":{"B9:B12":"0"}},
        {"name":"分项工程量", "rows":details,"widths":[39,30,16,16,16,22,22,22,22],"wrapColumns":[1,2],"renderRanges":[f"A1:I{min(len(details),12)}"],"freezeColumns":2},
        {"name":"分段积分", "rows":segment_rows,"widths":([39,16,16,16,22,22,22,22,26,44,44] if fixed_sampling else [39,16,16,16,16,22,22,22,22,26,44,44,44]),"wrapColumns":([1,9,10,11] if fixed_sampling else [1,10,11,12,13]),"rowHeight":30,"renderRanges":(["A1:H10","I1:K10"] if fixed_sampling else ["A1:I10","J1:M10"]),"freezeColumns":1},
        {"name":"断面面积", "rows":section_rows,"widths":[44,39,16,20,22,22,22,16],"wrapColumns":[1,2],"rowHeight":30,"renderRanges":["A1:H10"],"freezeColumns":2},
        {"name":"排除清单", "rows":excluded,"widths":[39,36,16,16,16,70],"wrapColumns":[1,2,6],"rowHeight":38,"renderRanges":[f"A1:F{min(len(excluded),12)}"]},
        {"name":"施工依据", "rows":info,"widths":([34,76,18,66,52,28] if parameters or partial else [34,126]),"wrapColumns":[1,2,3,4,5,6],"rowHeight":36,"headerRows":info_headers,"headerEndColumns":{"1":"B"},"renderRanges":info_previews,"numberFormats":info_formats},
    ]
    checks = [{"sheet":"工程量汇总","cell":f"B{4+i}","value":totals[key],"tolerance":1e-6} for i,key in enumerate(VOLUME_KEYS)]
    checks.append({"sheet":"工程量汇总","cell":"B8","value":included_length,"tolerance":1e-6})
    for i, r in enumerate(assets, 2):
        for col, key in zip("FGHI", VOLUME_KEYS):
            checks.append({"sheet":"分项工程量","cell":f"{col}{i}","value":r[key],"tolerance":1e-6})
    first_asset = assets[0]["asset_id"]
    first_segment_row = next(i for i,s in enumerate(segments,2) if s["asset_id"] == first_asset)
    evidence_dir = output.parent / "验收证据" / "工程量表"
    data = {"title":title, "scopeStatus":"partial" if partial else "complete", "sheets":specs,
        "provenance":{"payloadSha256":hashlib.sha256(payload_path.read_bytes()).hexdigest(),"payloadInputHash":p.get("input_hash"),
            "contextSha256":hashlib.sha256(context_path.read_bytes()).hexdigest() if context_path else None,"sourceContextSha256":context.get("source_context_sha256")},
        "evidenceDirectory":str(evidence_dir), "expected":{"sheetCount":len(specs),"checks":checks},
        "recalculationProbes":[{"source":{"sheet":"分段积分","cell":f"{'F' if fixed_sampling else 'G'}{first_segment_row}"},"delta":1,
            "targets":[{"sheet":"分项工程量","cell":"G2","multiplier":1},{"sheet":"工程量汇总","cell":"B5","multiplier":1},{"sheet":"工程量汇总","cell":"B7","multiplier":1}]}]}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, ensure_ascii=False, separators=(",",":")), encoding="utf-8")
    return {"path":str(output),"scope_status":"partial" if partial else "complete","assets":len(assets),"sections":len(sections),"segments":len(segments),"exclusions":len(excluded_source),"totals":totals}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--payload", type=Path, required=True)
    parser.add_argument("--context", type=Path)
    parser.add_argument("--normalized-context", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.normalized_context:
        normalized = normalize_calculation_context(read(args.context), read(args.payload), args.context)
        args.normalized_context.write_text(json.dumps(normalized,ensure_ascii=False,indent=2),encoding="utf-8")
        args.context = args.normalized_context
    print(json.dumps(prepare(args.payload, args.output, args.context), ensure_ascii=False))
