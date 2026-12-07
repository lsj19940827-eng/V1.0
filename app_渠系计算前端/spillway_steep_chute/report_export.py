# -*- coding: utf-8 -*-
"""泄水渠与陡坡 Word 计算书和 Excel 成果表。"""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from version import APP_VERSION
from app_渠系计算前端.export_utils import create_engineering_report_doc, doc_apply_plain_table_style
from app_渠系计算前端.report_meta import load_meta

from .models import normalize_result
from .principles import (
    build_calculation_principles, core_metrics, enabled_extensions, flow_boundary_note, flow_case_status,
    optional_sections, result_alerts,
)


PROFILE_HEADERS = ["桩号 (m)", "渠底高程 (m)", "水位 (m)", "水深 (m)", "流速 (m/s)", "Fr", "掺气水深 (m)", "侧墙顶高程 (m)"]
FLOW_FIELDS = [
    ("分级工况", "name"), ("流量 (m³/s)", "Q"), ("跃前水深 (m)", "pre_jump_depth_m"),
    ("跃后共轭水深 (m)", "conjugate_depth_m"), ("尾水深 (m)", "control_depth_m"),
    ("跃后水深与尾水深之差 (m)", "control_depth_deficit_m"), ("池长 (m)", "recommended_pool_length_m"),
    ("池深 (m)", "recommended_pool_depth_m"),
]
FORMULA_HEADERS = ["计算项目", "公式或校核说明", "本次代入", "计算结果", "依据"]


def _word_meta(meta: Any = None) -> Any:
    source = meta if meta is not None else load_meta()
    defaults = {
        "project_name": "", "design_stage": "施工详图设计", "product_level": "三级", "record_number": "",
        "specialty": "水工", "calculator": "", "checker": "", "reviewer": "", "approver": "",
        "volume_current": "", "volume_total": "", "basic_info": "", "mandatory_clause": "无", "extra_references": [],
    }
    return SimpleNamespace(**{key: getattr(source, key, default) for key, default in defaults.items()})


def _mapping(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    return vars(value) if hasattr(value, "__dict__") else {}


def _result_cases(result: Any) -> list[tuple[str, dict]]:
    result = _mapping(result)
    cases = []
    entries = result.get("export_cases") or [{"result": result}]
    if not isinstance(entries, (tuple, list)):
        entries = [entries]
    for index, entry in enumerate(entries, 1):
        entry = _mapping(entry)
        data = _mapping(entry.get("result") or entry.get("data") or entry)
        label = entry.get("label") or data.get("case_label") or normalize_result(data).summary.get("工程名称") or f"工况{index}"
        cases.append((label, data))
    return cases


def _summary_rows(data: dict) -> list[list]:
    summary = normalize_result(data).summary
    rows = [["工程名称", summary["工程名称"]]] if summary.get("工程名称") else []
    if data.get("success") is False:
        return rows + [["计算状态", "失败"]] + [["原因", message] for _, message in result_alerts(data)]
    if summary.get("设计流量"):
        rows.append(["设计流量", summary["设计流量"]])
    rows.extend([name, value] for name, value in core_metrics(data).items())
    for title, items in optional_sections(data).items():
        rows.extend([title if name == "校核结论" else name, value] for name, value in items.items())
    return rows


def _profile_rows(data: dict) -> list[list]:
    keys = (
        ("station_m", "x", "distance_m", "distance", "L"), ("bed_elevation_m", "bed_elevation", "渠底高程", "z_bed"),
        ("water_elevation_m", "water_elevation", "水面高程", "z_water"), ("depth_m", "depth", "水深", "h"),
        ("velocity_ms", "流速"), ("froude", "弗劳德数"), ("aerated_depth_m", "掺气水深"), ("sidewall_top_elevation_m", "侧墙顶高程"),
    )
    return [[next((p[k] for k in aliases if p.get(k) not in (None, "")), None) for aliases in keys]
            for p in normalize_result(data).profile_points]


def _flow_rows(data: dict) -> list[list]:
    if not enabled_extensions(data)[1]:
        return []
    cases = (data.get("multi_flow_control") or {}).get("cases") or []
    rows = []
    for case in cases:
        values = dict(case)
        if case.get("tailwater_depth_m") is not None:
            values["control_depth_m"] = case["tailwater_depth_m"]
        if case.get("control_depth_difference_m") is not None:
            values["control_depth_deficit_m"] = case["control_depth_difference_m"]
        rows.append([values.get(key) for _, key in FLOW_FIELDS] + [flow_case_status(case)])
    return rows


def _formula_rows(data: dict) -> list[list]:
    rows = [[step[k] for k in ("step", "formula_text", "substitution", "result", "source")]
            for step in build_calculation_principles(data)]
    rows.extend([name, message, "", "", ""] for name, message in result_alerts(data))
    return rows


def _format_summary_value(cell, label: str) -> None:
    """供 Excel 继续引用和运算，单位由显示格式承载。"""
    if not isinstance(cell.value, str) or label == "工程名称":
        return
    amount, _, unit = cell.value.partition(" ")
    if not unit and label not in {"最大弗劳德数", "入口过流能力比"}:
        return
    if unit not in {"", "m", "m/s", "m³/s", "米", "米/秒", "立方米/秒"}:
        return
    try:
        cell.value = float(amount)
    except ValueError:
        return
    cell.number_format = f'0.000" {unit}"' if unit else "0.000"


def export_spillway_steep_chute_excel(path: str | Path, result: Any) -> Path:
    output = Path(path)
    cases = _result_cases(result)
    multiple = len(cases) > 1
    workbook = Workbook()
    workbook.remove(workbook.active)
    sheets = [
        ("结果汇总", ["项目", "结果"], _summary_rows, [30, 44]),
        ("沿程水面线", PROFILE_HEADERS, _profile_rows, [18] * len(PROFILE_HEADERS)),
        ("计算校核与公式", FORMULA_HEADERS, _formula_rows, [25, 52, 54, 45, 34]),
        ("多流量消能比选", [label for label, _ in FLOW_FIELDS] + ["状态"], _flow_rows, [22, 16, 18, 18, 16, 25, 15, 15, 22]),
    ]
    for title, headers, build_rows, widths in sheets:
        rows = [(label, row) for label, data in cases for row in build_rows(data)]
        if title == "多流量消能比选" and not rows:
            continue
        sheet = workbook.create_sheet(title)
        header_row = 1
        if title == "多流量消能比选":
            for label, data in cases:
                note = flow_boundary_note(data)
                if note:
                    sheet.append([f"{label}　{note}" if multiple else note])
                    sheet.merge_cells(start_row=header_row, start_column=1, end_row=header_row, end_column=len(headers) + multiple)
                    header_row += 1
        sheet.append((["工况"] if multiple else []) + headers)
        for label, row in rows:
            sheet.append(([label] if multiple else []) + row)
        for cell in sheet[header_row]:
            cell.font = Font(bold=True)
        for idx, width in enumerate(([26] if multiple else []) + widths, 1):
            sheet.column_dimensions[get_column_letter(idx)].width = width
        for row in sheet.iter_rows(min_row=header_row + 1):
            if title == "结果汇总":
                _format_summary_value(row[-1], row[-2].value)
                continue
            for cell in row:
                if isinstance(cell.value, (float, int)):
                    cell.number_format = "0.000"
                elif title == "计算校核与公式":
                    cell.alignment = Alignment(wrap_text=True, vertical="center")
        sheet.freeze_panes = f"A{header_row + 1}"
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)
    return output


def _append_word_table(document: Document, headers: list[str], rows: list[list]) -> None:
    table = document.add_table(rows=1, cols=len(headers))
    for cell, label in zip(table.rows[0].cells, headers):
        cell.text = label
    for row in rows:
        for cell, value in zip(table.add_row().cells, row):
            if value is not None:
                cell.text = f"{value:.3f}" if isinstance(value, (float, int)) else str(value)
    doc_apply_plain_table_style(table, repeat_header=True)


def _append_result_sections(document: Document, label: str, result: dict, multiple: bool) -> None:
    if multiple:
        document.add_heading(label, level=2)
    level = 3 if multiple else 2
    document.add_heading("结果汇总", level=level)
    _append_word_table(document, ["项目", "结果"], _summary_rows(result))
    if result.get("success") is False:
        return
    alerts = result_alerts(result)
    if alerts:
        document.add_heading("计算校核", level=level)
        _append_word_table(document, ["校核项目", "说明"], alerts)
    profile = _profile_rows(result)
    if profile:
        document.add_heading("沿程水面线", level=level)
        _append_word_table(document, PROFILE_HEADERS, profile)
    flows = _flow_rows(result)
    if flows:
        document.add_heading("多流量消能比选", level=level)
        document.add_paragraph(flow_boundary_note(result))
        _append_word_table(document, [text for text, _ in FLOW_FIELDS] + ["状态"], flows)
    document.add_heading("计算公式与依据", level=level)
    steps = build_calculation_principles(result)
    _append_word_table(document, ["计算项目", "公式、代入及结果", "依据"], [
        [step["step"], "\n".join(filter(None, (step["formula_text"], step["substitution"], step["result"]))), step["source"]]
        for step in steps
    ])


def export_spillway_steep_chute_word(
    path: str | Path, result: Any, *, meta: Any = None, calc_purpose: str = "", references: list[str] | None = None,
) -> Path:
    output = Path(path)
    cases = _result_cases(result)
    content_desc = "泄水渠与陡坡水力设计计算"
    if len(cases) > 1:
        content_desc += f"（{len(cases)}个工况）"
    document = create_engineering_report_doc(
        meta=_word_meta(meta), calc_title="泄水渠与陡坡计算书", calc_content_desc=content_desc,
        calc_purpose=calc_purpose, references=list(references or []),
        calc_program_text=f"渠系建筑物水力计算系统 V{APP_VERSION}\n{content_desc}",
    )
    document.add_page_break()
    for label, data in cases:
        _append_result_sections(document, label, data, len(cases) > 1)
    output.parent.mkdir(parents=True, exist_ok=True)
    document.save(output)
    return output
