"""Read the saved Mapeng delivery in isolated, bounded-memory acceptance stages.

This tool never waits for calculation/publication and never rewrites a delivery
artifact.  The only writes are acceptance evidence and a relocation copy.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf8")
from recalculate_mapeng_full_crown import OUT, read, write, sha

DELIVERY = OUT / "全线成果"
EVIDENCE = OUT / "验收证据"
PROJECT = DELIVERY / "算量工程.qxproj"
RELOCATED = EVIDENCE / "搬移后重开" / PROJECT.name
CONTRACT = "workbench_engineering_sections_4.1_crown_aqueduct_tunnel"
END_STATION = 6909.824957912
VOLUME_KEYS = ("excavation_volume", "backfill_volume", "embankment_volume",
               "total_fill_volume", "concrete_volume", "bedding_volume")
STAGES = ("project", "portable", "panel", "native_excel")


def ensure(condition, message):
    if not condition:
        raise AssertionError(message)


def close(actual, expected, context):
    if actual in (None, "") and expected in (None, ""):
        return
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        ensure(isinstance(actual, (int, float)) and not isinstance(actual, bool)
               and math.isclose(float(actual), float(expected), rel_tol=1e-11, abs_tol=1e-7),
               f"{context}: {actual!r} != {expected!r}")
    else:
        ensure(actual == expected, f"{context}: {actual!r} != {expected!r}")


def sequence_sha(values):
    return hashlib.sha256(json.dumps(list(values), ensure_ascii=False,
                                    separators=(",", ":")).encode("utf8")).hexdigest()


def safe_files(directory):
    """Never follow junctions, symbolic links or other Windows reparse points."""
    directory = Path(directory)
    for entry in sorted(os.scandir(directory), key=lambda value: value.name):
        attributes = entry.stat(follow_symlinks=False)
        ensure(not entry.is_symlink() and not
               (getattr(attributes, "st_file_attributes", 0)
                & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)),
               "验收目录含链接或重解析点，未进入：" + entry.path)
        if entry.is_dir(follow_symlinks=False):
            yield from safe_files(entry.path)
        elif entry.is_file(follow_symlinks=False):
            yield Path(entry.path)


def manifest(directory):
    directory = Path(directory)
    return [{"path": path.relative_to(directory).as_posix(),
             "size": path.stat().st_size, "sha256": sha(path)}
            for path in safe_files(directory)]


def ready_files():
    needed = (PROJECT, DELIVERY / "工程量.xlsx", DELIVERY / "施工断面.dxf",
              DELIVERY / "施工断面.dxf.audit.json", DELIVERY / "成果清单.json")
    missing = [str(path) for path in needed if not path.is_file()]
    ensure(not missing, "正式成果尚未就绪；请在交付完成后调用验收：" + "、".join(missing))
    ensure(PROJECT.with_name(PROJECT.name + ".resources").is_dir(), "工程资源目录尚未就绪")


def result_summary(project):
    state = project["earthwork_panel"]
    payload = state["last_result"]
    ensure(not state.get("resource_issues"), "工程重开后关联资源缺失")
    ensure(state.get("result_status") == "READY", "保存工程未标记READY")
    ensure(payload.get("status") == "READY" and payload.get("converged") is True,
           "保存工程的计算结果未完成收敛")
    ensure(not payload.get("test_only") and not payload.get("defined_scope"), "保存结果是TEST或局部范围")
    ensure(payload.get("calculation_contract") == CONTRACT and
           payload.get("inputs", {}).get("calculation_contract") == CONTRACT,
           "保存结果并非4.1渠顶起坡规则")
    ensure(not payload.get("excluded_assets"), "全线成果仍含未纳入对象")
    inputs = payload["inputs"]["workbench"]
    assets = [asset for network in inputs["networks"] for asset in network["assets"]]
    ensure(len(assets) == 69 and len({a["asset_id"] for a in assets}) == 69, "全线69施工分段不完整")
    ensure(not inputs.get("test_only") and not inputs.get("excluded") and
           all(not n.get("test_only") for n in inputs["networks"]), "输入不是正式全线范围")
    spans = sorted((a["station_start"], a["station_end"]) for a in assets)
    close(spans[0][0], 0., "全线起点")
    close(spans[-1][1], END_STATION, "全线终点")
    ensure(all(abs(a[1] - b[0]) < 1e-7 for a, b in zip(spans, spans[1:])), "全线区间有遗漏或重叠")
    rows = payload.get("rows", payload["assets"])
    ensure(len(rows) == 69 and {r["asset_id"] for r in rows} == {a["asset_id"] for a in assets},
           "计算数量未覆盖全部69分段")
    sections = payload["sections"]
    ensure(len({s["section_id"] for s in sections}) == len(sections), "保存断面ID重复")
    by_asset = defaultdict(list)
    for section in sections:
        by_asset[section["asset_id"]].append(section["station"])
    for asset in assets:
        stations = by_asset[asset["asset_id"]]
        ensure(stations, asset["asset_id"] + "没有计算断面")
        close(min(stations), asset["station_start"], asset["asset_id"] + "断面起点")
        close(max(stations), asset["station_end"], asset["asset_id"] + "断面终点")
    section_ids = {s["section_id"] for s in sections}
    for segment in payload["segments"]:
        for key in ("start_section_id", "mid_section_id", "end_section_id"):
            ensure(segment.get(key) in section_ids, "积分段引用了缺失断面：" + str(segment.get(key)))
    for key in VOLUME_KEYS:
        close(math.fsum(float(r[key]) for r in rows), payload[key], "全线分段汇总 " + key)
    close(payload["total_fill_volume"], payload["backfill_volume"] + payload["embankment_volume"], "总填方")
    return {"input_hash": payload["input_hash"], "contract": CONTRACT,
            "coverage": {"asset_count": len(assets), "station_start": spans[0][0],
                         "station_end": spans[-1][1], "continuous_full_line": True,
                         "types": dict(Counter(a["section_type"] for a in assets))},
            "section_count": len(sections), "segment_count": len(payload["segments"]),
            "asset_ids_sha256": sequence_sha(sorted(a["asset_id"] for a in assets)),
            "section_ids_sha256": sequence_sha(sorted(section_ids)),
            "quantity_items_sha256": sequence_sha(payload["quantity_items"]),
            "quantities": {key: payload[key] for key in VOLUME_KEYS},
            "quantity_scope_issue_count": len(payload.get("quantity_scope_issues", [])),
            "test_only": False, "resource_issues": [], "saved_result_current": True}


def verify_workbook(payload):
    from openpyxl import load_workbook
    from 土石方计算.io.workbench_drawings import _quantity_row, _binding_rows
    saved = load_workbook(DELIVERY / "工程量.xlsx", read_only=True, data_only=True)
    checked = {}

    def table(name, expected):
        sheet = saved[name]
        if sheet.max_row is None:
            sheet.calculate_dimension(force=True)
        ensure(sheet.max_row == len(expected) + 1, name + "保存记录数改变")
        for row_number, (actual, wanted) in enumerate(zip(
                sheet.iter_rows(min_row=2, max_col=len(expected[0]) if expected else sheet.max_column,
                                values_only=True), expected), 2):
            for column, (value, reference) in enumerate(zip(actual, wanted), 1):
                close(value, reference, f"{name}!R{row_number}C{column}")
        checked[name] = len(expected)

    try:
        ensure(len(saved.sheetnames) == 9 and "缺参数集中清单" in saved.sheetnames, "工程量表缺少集中参数清单或完整数据页")
        for number, key in enumerate(VOLUME_KEYS, 2):
            close(saved["工程量汇总"].cell(number, 2).value, payload[key], "汇总 " + key)
        rows = payload.get("rows", payload["assets"])
        table("分项工程量", [[r["asset_id"], r.get("name"), r["station_start"], r["station_end"],
                           *[r[key] for key in VOLUME_KEYS]] for r in rows])
        table("断面面积", [[s["section_id"], s["asset_id"], s["station"], s.get("design_elevation"),
                          *[s["roles"][key]["area"] for key in ("excavation", "backfill", "embankment")],
                          s.get("material_areas", {}).get("concrete"), s.get("material_areas", {}).get("bedding"),
                          s.get("side")] for s in payload["sections"]])
        table("分段积分", [[s["asset_id"], s["station_start"], s.get("mid_station"), s["station_end"], s.get("length"),
                          *[s[key] for key in VOLUME_KEYS], s.get("integration_rule"),
                          s.get("start_section_id"), s.get("mid_section_id"), s.get("end_section_id")]
                         for s in payload["segments"]])
        table("材料构件工程量", [_quantity_row(item) for item in payload["quantity_items"]])
        table("材料构件分段明细", [_quantity_row(item, {key: segment.get(key) for key in
              ("asset_id", "asset_name", "station_start", "station_end")})
              for segment in payload["segments"] for item in segment.get("quantity_items", [])])
        table("图纸绑定依据", _binding_rows(payload))
        missing = read(OUT / "集中参数清单.json")["rows"]
        ensure(len(missing) > 1, "集中参数清单为空")
        table("缺参数集中清单", missing[1:])
        for number, expected in ((8, 0.), (9, END_STATION), (10, 69),
                                 (11, len(payload["sections"])), (12, len(payload["segments"])),
                                 (13, len(payload["inputs"]["workbench"].get("drawing_bindings", [])))):
            close(saved["工程量汇总"].cell(number, 2).value, expected, "汇总范围/计数 B" + str(number))
        actual_groups = defaultdict(float)
        for row in saved["材料构件工程量"].iter_rows(min_row=2, values_only=True):
            actual_groups[(row[4], row[6], row[7] or "", row[9])] += float(row[8])
        expected_groups = defaultdict(float)
        for item in payload["quantity_items"]:
            expected_groups[(item["component_id"], item.get("material"), item.get("grade") or "", item["unit"])] += item["quantity"]
        ensure(set(actual_groups) == set(expected_groups), "材料分项分类改变")
        for key, expected in expected_groups.items():
            close(actual_groups[key], expected, "材料分项合计 " + str(key))
    finally:
        saved.close()
    formulas = load_workbook(DELIVERY / "工程量.xlsx", read_only=True, data_only=False)
    try:
        ensure(all(formulas["工程量汇总"].cell(i, 2).data_type == "f" for i in range(2, 8)), "汇总公式丢失")
        summary_formulas = [formulas["工程量汇总"].cell(i, 2).value for i in range(2, 8)]
    finally:
        formulas.close()
    return {"status": "PASS", "checked_numeric_tables": checked, "all_section_ids_exact": True,
            "all_segment_references_exact": True, "component_unit_totals_exact": True,
            "summary_formulas": summary_formulas, "missing_parameter_rows": len(missing) - 1}


def stage_project():
    from app_渠系计算前端.project_codec import ProjectCodec
    from 土石方计算.services.workbench_identity import source_project_hash
    project = ProjectCodec.read(str(PROJECT))
    summary = result_summary(project)
    source = read(OUT / "本次来源与全线范围.json")
    ensure(source_project_hash(project) == source["source_project_hash"], "保存工程的水面线设计身份发生改变")
    for path, digest in source["source_sha256"].items():
        ensure(sha(path) == digest, "原始设计/地形已改变：" + path)
    payload = project["earthwork_panel"]["last_result"]
    audit = read(DELIVERY / "施工断面.dxf.audit.json")
    ensure(audit.get("all_sections") is True, "DXF只导出代表断面")
    ensure(audit["display_section_count"] == audit["complete_section_count"] == len(payload["sections"]), "DXF断面数量不完整")
    ensure({r["section_id"] for r in audit["sections"]} == {r["section_id"] for r in payload["sections"]}, "DXF断面ID不完整")
    ensure(audit.get("audit_errors") == 0 and audit.get("saved_reopened") is True
           and audit.get("saved_viewport_group_isolation_verified") is True, "DXF保存回读审计未通过")
    ensure(audit.get("sha256") == sha(DELIVERY / "施工断面.dxf"), "最终DXF字节与保存审计不一致")
    summary.update(status="PASS", source_sha256_unchanged=source["source_sha256"],
                   source_project_hash=source["source_project_hash"],
                   drawing={"all_sections": True, "section_count": audit["display_section_count"],
                            "section_ids_exact": True, "audit_errors": 0,
                            "layout_count": audit.get("layout_count"), "sha256": audit["sha256"]},
                   workbook=verify_workbook(payload))
    write(EVIDENCE / "保存工程与量表图纸核对.json", summary, pretty=False)


def stage_portable():
    from app_渠系计算前端.project_codec import ProjectCodec
    RELOCATED.parent.mkdir(parents=True, exist_ok=True)
    original_resources = PROJECT.with_name(PROJECT.name + ".resources")
    relocated_resources = RELOCATED.with_name(RELOCATED.name + ".resources")
    shutil.copy2(PROJECT, RELOCATED)
    count = 0
    for source in safe_files(original_resources):
        target = relocated_resources / source.relative_to(original_resources)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        ensure(sha(source) == sha(target), "搬移资源字节发生改变")
        count += 1
    ensure(sha(PROJECT) == sha(RELOCATED), "搬移工程字节发生改变")
    project = ProjectCodec.read(str(RELOCATED))
    summary = result_summary(project)
    original = read(EVIDENCE / "保存工程与量表图纸核对.json")
    for key in ("input_hash", "coverage", "section_count", "segment_count", "asset_ids_sha256",
                "section_ids_sha256", "quantity_items_sha256", "quantities"):
        ensure(summary[key] == original[key], "搬移重开后数据改变：" + key)
    summary.update(status="PASS", project_path=str(RELOCATED), project_sha256=sha(RELOCATED),
                   copied_resource_file_count=count, original_source_not_required_for_resource_restore=True)
    write(EVIDENCE / "搬移后重开验收.json", summary, pretty=False)


def stage_panel():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFont, QFontDatabase
    from matplotlib import rcParams
    from app_渠系计算前端.project_codec import ProjectCodec
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
    rcParams["font.sans-serif"] = ["Microsoft YaHei"]
    rcParams["axes.unicode_minus"] = False
    app = QApplication.instance() or QApplication([])
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    app.setFont(QFont("Microsoft YaHei", 9))
    project = ProjectCodec.read(str(RELOCATED))
    expected = read(EVIDENCE / "保存工程与量表图纸核对.json")
    panel = SectionWorkbenchPanel()
    screenshots = []
    try:
        panel.resize(1800, 1120)
        panel.from_project_dict(project["earthwork_panel"])
        del project
        gc.collect()
        panel.show()
        app.processEvents()
        ensure(panel._valid and panel.export_button.isEnabled(), "真实工作台未将保存成果恢复为当前可导出结果")
        ensure(panel._result["input_hash"] == expected["input_hash"], "界面结果身份不同")
        ensure(len(panel._result["sections"]) == expected["section_count"], "界面未加载全部断面")
        all_assets = panel._all_assets()
        for number, (typ, label) in enumerate((("u_channel", "U型明渠"),
                                             ("circular_siphon", "倒虹吸"),
                                             ("circular_culvert", "圆涵")), 1):
            candidates = [(row, asset) for row, (_, asset) in enumerate(all_assets) if asset["section_type"] == typ]
            ensure(candidates, "工作台缺少类型：" + typ)
            row, asset = candidates[len(candidates) // 2]
            panel.table.selectRow(row)
            app.processEvents()
            ensure(panel.selected_asset()[1]["asset_id"] == asset["asset_id"], "未能选择保存对象")
            ensure(panel._records, "选中对象没有断面")
            panel.slider.setValue(len(panel._records) // 2)
            panel.canvas.draw()
            app.processEvents()
            section = panel._records[panel.slider.value()]
            image = EVIDENCE / f"工作台重开_{number:02d}_{label}.png"
            ensure(panel.grab().save(str(image)), "工作台截图保存失败")
            screenshots.append({"file": str(image), "asset_id": asset["asset_id"],
                                "section_type": typ, "section_id": section["section_id"],
                                "station": section["station"], "asset_section_count": len(panel._records)})
        report = {"status": "PASS", "project_path": str(RELOCATED), "input_hash": panel._result["input_hash"],
                  "real_section_workbench_loaded": True, "main_program_result_current": panel._valid,
                  "export_enabled": panel.export_button.isEnabled(), "section_count": len(panel._result["sections"]),
                  "asset_count": len(all_assets), "screenshots": screenshots}
        write(EVIDENCE / "真实工作台重开验收.json", report, pretty=False)
    finally:
        panel.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()


def stage_native_excel():
    import pythoncom
    import win32com.client
    expected = read(EVIDENCE / "保存工程与量表图纸核对.json")
    path = DELIVERY / "工程量.xlsx"
    before = sha(path)
    excel = workbook = None
    pythoncom.CoInitialize()
    try:
        # DispatchEx creates an independent instance; existing user workbooks
        # and their application settings are never touched.
        excel = win32com.client.DispatchEx("Excel.Application")
        excel.Visible = False
        excel.DisplayAlerts = False
        excel.EnableEvents = False
        excel.AskToUpdateLinks = False
        excel.AutomationSecurity = 3
        workbook = excel.Workbooks.Open(str(path.resolve()), UpdateLinks=0, ReadOnly=True,
                                        IgnoreReadOnlyRecommended=True, AddToMru=False)
        ensure(bool(workbook.ReadOnly), "原生Excel未按只读方式打开")
        excel.CalculateFullRebuild()
        ensure(excel.CalculationState == 0, "原生Excel重算尚未完成")
        sheet = workbook.Worksheets("工程量汇总")
        values = [row[0] for row in sheet.Range("B2:B7").Value]
        for value, key in zip(values, VOLUME_KEYS):
            close(value, expected["quantities"][key], "原生Excel重算 " + key)
        report = {"status": "PASS", "application": "Microsoft Excel", "version": str(excel.Version),
                  "separate_hidden_instance": True, "read_only": bool(workbook.ReadOnly),
                  "full_rebuild_completed": True, "summary_values": dict(zip(VOLUME_KEYS, values)),
                  "worksheet_count": int(workbook.Worksheets.Count), "saved": False}
    except Exception as error:
        write(EVIDENCE / "原生Excel只读重算验收.json", {"status": "FAILED", "verified": False,
              "message": "原生Excel不可用或验收失败，不能视为通过：" + str(error)}, pretty=False)
        raise
    finally:
        if workbook is not None:
            workbook.Close(SaveChanges=False)
        if excel is not None:
            excel.Quit()
        workbook = excel = None
        pythoncom.CoUninitialize()
    ensure(sha(path) == before, "原生Excel验收改变了最终工作簿字节")
    report["final_workbook_sha256_unchanged"] = before
    write(EVIDENCE / "原生Excel只读重算验收.json", report, pretty=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("all", *STAGES), default="all")
    args = parser.parse_args()
    ready_files()
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    if args.stage != "all":
        globals()["stage_" + args.stage]()
        print(json.dumps({"status": "PASS", "stage": args.stage}, ensure_ascii=False), flush=True)
        return
    started = time.monotonic()
    original_files = manifest(DELIVERY)
    for stage in STAGES:
        print("正在验收：" + stage, flush=True)
        process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--stage", stage],
                                 cwd=str(ROOT), text=True, encoding="utf8")
        ensure(process.returncode == 0, "验收阶段失败：" + stage)
        gc.collect()
    ensure(manifest(DELIVERY) == original_files, "独立验收期间最终交付文件发生改变")
    project = read(EVIDENCE / "保存工程与量表图纸核对.json")
    portable = read(EVIDENCE / "搬移后重开验收.json")
    panel = read(EVIDENCE / "真实工作台重开验收.json")
    native_excel = read(EVIDENCE / "原生Excel只读重算验收.json")
    old_project = ROOT / "outputs/真实断面参与算量_20261016/马鹏_参数化真实构造/一键成果/算量工程.qxproj"
    ensure(old_project.is_file(), "旧工程未保留")
    final = {"status": "PASS", "delivery": str(DELIVERY), "input_hash": project["input_hash"],
             "contract": project["contract"], "test_only": False, "coverage": project["coverage"],
             "section_count": project["section_count"], "segment_count": project["segment_count"],
             "quantities": project["quantities"], "drawing": project["drawing"], "workbook": project["workbook"],
             "native_excel": native_excel, "real_workbench": panel,
             "relocated_project": portable["project_path"], "relocated_project_sha256": portable["project_sha256"],
             "source_sha256_unchanged": project["source_sha256_unchanged"], "final_files": original_files,
             "final_artifact_bytes_unchanged_by_acceptance": True,
             "old_results_preserved": {"project": str(old_project), "exists": True, "size": old_project.stat().st_size},
             "elapsed_seconds": round(time.monotonic() - started, 3)}
    write(OUT / "全线交付最终验收.json", final, pretty=False)
    print(json.dumps({"status": "PASS", "section_count": final["section_count"],
                      "asset_count": final["coverage"]["asset_count"], "report": str(OUT / "全线交付最终验收.json")},
                     ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        write(EVIDENCE / "独立交付验收失败.json", {"status": "FAILED", "type": type(error).__name__,
              "message": str(error), "traceback": traceback.format_exc()}, pretty=False)
        raise
