#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""真实山地工程经 Qt 面板和后台任务逐项改参；保存独立证据，不覆盖旧成果。"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import faulthandler
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from app_渠系计算前端.earthwork.independent_panel import IndependentEarthworkPanel
from 土石方计算.services.independent_project import input_hash, terrain_identity
from tools.verify_independent_earthwork import calculation_code_binding, reader_binary_binding


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def code_binding():
    binding = calculation_code_binding()
    for relative in ["app_渠系计算前端/earthwork/independent_panel.py",
                     "app_渠系计算前端/task_runner.py", "土石方计算/adapters/independent_assets.py",
                     "土石方计算/services/construction_templates.py", "tools/verify_independent_parameters.py"]:
        binding[relative] = file_hash(ROOT/relative)
    return binding


def wait_idle(app, panel, timeout=45):
    end = time.monotonic()+timeout
    while panel.runner.isRunning() and time.monotonic() < end:
        app.processEvents()
        # Sleep releases Python's GIL; QTest.qWait can starve the GEOS worker
        # between many short C calls while this offscreen harness pumps events.
        time.sleep(.02)
    app.processEvents()
    if panel.runner.isRunning():
        worker = panel.runner._worker
        print(json.dumps({"timeout_diagnostics": {"task_generation": panel.runner.generation,
                          "native_thread_running": worker.isRunning(),
                          "worker_has_value": worker.value is not None,
                          "worker_error": None if worker.error is None else str(worker.error),
                          "token_cancelled": worker.token.is_cancelled,
                          "token_generation": worker.token.generation,
                          "ui_progress": panel.progress.value(),
                          "ui_result_label": panel.result_label.text()}}, ensure_ascii=False), flush=True)
        faulthandler.dump_traceback()
        raise TimeoutError("真实 Qt 后台任务未在限定时间内完成")


def run(output, project):
    if (output/"parameter_acceptance.json").exists():
        raise FileExistsError("此验收报告已存在，请选择新的输出目录保留原证据")
    output.mkdir(parents=True, exist_ok=True)
    initial_code, initial_reader = code_binding(), reader_binary_binding()
    source_project_hash = file_hash(project)
    original = json.loads(project.read_text(encoding="utf-8-sig"))
    terrain = Path(original["terrain_path"])
    terrain_hash = file_hash(terrain)
    app = QApplication.instance() or QApplication([])
    font_path = Path(os.environ.get("WINDIR", "C:/Windows"))/"Fonts"/"msyh.ttc"
    if font_path.is_file():
        QFontDatabase.addApplicationFont(str(font_path))
        app.setFont(QFont("Microsoft YaHei", 9))
    panel = IndependentEarthworkPanel()
    panel.resize(1440, 1040)
    panel.show()
    records, checks, screenshots = [], [], []
    report = {"status": "RUNNING", "started_utc": datetime.now(timezone.utc).isoformat(),
              "verification_path": "actual Qt widgets -> start_calculation -> TaskRunner QThread -> calculate_request -> displayed result",
              "qt_platform": os.environ.get("QT_QPA_PLATFORM"),
              "scope": "真实山地地形及160m示例线路的参数接线与界面有效性；示例设计参数不代表正式工程设计，不是安装包验收",
              "project": {"path": str(project.resolve()), "sha256": source_project_hash},
              "terrain": {"path": str(terrain.resolve()), "sha256": terrain_hash},
              "code_sha256": initial_code, "reader_binary_sha256": initial_reader,
              "cases": records, "checks": checks, "screenshots": screenshots}

    def check(name, condition, detail=None):
        record = {"name": name, "passed": bool(condition), "detail": detail}
        checks.append(record)
        if not condition:
            raise AssertionError(name)

    def screenshot(name):
        app.processEvents()
        target = output/f"{name}.png"
        pixmap = panel.grab()
        if pixmap.isNull() or not pixmap.save(str(target)):
            raise IOError(f"界面截图保存失败：{target}")
        screenshots.append({"path": str(target.resolve()), "sha256": file_hash(target),
                            "width": pixmap.width(), "height": pixmap.height()})

    def calculate(name, capture=False):
        before = deepcopy(panel.inputs())
        start = time.perf_counter()
        previous_generation = panel.runner.generation
        panel.start_calculation()
        check(f"{name} 实际提交后台线程", panel.runner.isRunning()
              and panel.runner.generation > previous_generation)
        wait_idle(app, panel)
        check(f"{name} 已发布完整当前结果", panel._result is not None,
              panel.messages.toPlainText().splitlines()[-3:])
        result = panel._result
        check(f"{name} 输入保持且结果绑定当前输入",
              before == panel.inputs() and result["input_hash"] == input_hash(before, terrain_identity(panel._tin.import_report)))
        check(f"{name} 完整收敛且导出可用", result["status"] == "READY"
              and result["converged"] and panel.export_button.isEnabled())
        record = {"name": name, "inputs": before, "input_hash": result["input_hash"],
                  "quantities": {key: result.get(key) for key in
                      ["excavation_volume", "backfill_volume", "embankment_volume", "surface_fill_volume"]},
                  "seconds": round(time.perf_counter()-start, 3),
                  "section_count": result.get("section_count"),
                  "convergence_history": result.get("convergence_history"),
                  "task_generation": panel.runner.generation,
                  "ui": {"section_source": panel.section_source.currentData(),
                         "manual_enabled": panel.manual_parameters.isEnabled(),
                         "height_enabled": panel.section_height.isEnabled(),
                         "inner_left_enabled": panel.inner_left.isEnabled(),
                         "inner_right_enabled": panel.inner_right.isEnabled(),
                         "outer_left_enabled": panel.outer_left.isEnabled(),
                         "outer_right_enabled": panel.outer_right.isEnabled(),
                         "linear_multistage": panel.linear_multistage.isChecked(),
                         "site_multistage": panel.site_multistage.isChecked(),
                         "site_ratio_enabled": panel.site_ratio.isEnabled(),
                         "note": panel.line_note.text(), "result_label": panel.result_label.text()}}
        records.append(record)
        print(json.dumps({"case": name, **record["quantities"], "seconds": record["seconds"]}, ensure_ascii=False), flush=True)
        if capture:
            screenshot(name)
        return record

    def different(a, b, name):
        check(name, not math.isclose(a["quantities"]["excavation_volume"], b["quantities"]["excavation_volume"],
                                     rel_tol=0, abs_tol=1e-6))

    def identical(a, b, name):
        check(name, a["input_hash"] == b["input_hash"] and a["quantities"] == b["quantities"])

    def select_manual(kind="rectangular_trench"):
        panel.mode_tabs.setCurrentIndex(0)
        panel.section_source.setCurrentIndex(panel.section_source.findData("manual"))
        panel.section_type.setCurrentIndex(panel.section_type.findData(kind))
        panel.bottom_width.setValue(8)
        panel.section_height.setValue(1)
        panel.inner_left.setValue(2)
        panel.inner_right.setValue(1.5)
        panel.outer_left.setValue(.5)
        panel.outer_right.setValue(.5)
        panel.search_width.setValue(30)
        panel.linear_multistage.setChecked(False)
        panel._changed()

    try:
        panel.from_project_dict(original)
        panel.load_terrain(terrain)
        check("地形实际提交后台读取", panel.runner.isRunning())
        wait_idle(app, panel)
        check("真实山地地形已读入", panel._tin is not None)
        report["terrain"]["import_report"] = deepcopy(panel._tin.import_report)
        select_manual()
        baseline = calculate("01_矩形底宽8接坡05", True)
        check("矩形不适用参数禁用", not panel.section_height.isEnabled()
              and not panel.inner_left.isEnabled() and not panel.inner_right.isEnabled())
        check("矩形不适用参数不进入计算输入", set(baseline["inputs"]["section"]) == {"section_type", "bottom_width"})
        write_json(output/"修复后矩形独立示例工程.json", panel.to_project_dict())
        panel.export_to(output/"修复后矩形实际后台计算结果.json")
        wait_idle(app, panel)
        result_path = output/"修复后矩形实际后台计算结果.json"
        check("实际后台保存独立结果", result_path.is_file()
              and json.loads(result_path.read_text(encoding="utf-8"))["input_hash"] == baseline["input_hash"])
        panel.section_height.setValue(5)
        panel.inner_left.setValue(4)
        panel.inner_right.setValue(3)
        inactive = calculate("02_矩形不适用参数排除")
        identical(baseline, inactive, "矩形不适用参数不改结果和输入指纹")
        select_manual()
        panel.bottom_width.setValue(10)
        width = calculate("03_矩形底宽10")
        different(baseline, width, "矩形底宽8改10真实改变算量")
        select_manual()
        panel.outer_left.setValue(.25)
        panel.outer_right.setValue(.25)
        slope = calculate("04_矩形接坡025")
        different(baseline, slope, "矩形接坡05改025真实改变算量")
        select_manual("trapezoidal_channel")
        trapezoid = calculate("05_梯形高1左右比2和15", True)
        check("梯形参数全部可用", panel.section_height.isEnabled()
              and panel.inner_left.isEnabled() and panel.inner_right.isEnabled())
        different(baseline, trapezoid, "切梯形实际改变几何与算量")
        panel.search_width.setValue(60)
        trapezoid_wide = calculate("05b_梯形高1搜索范围60")
        search_delta = abs(trapezoid["quantities"]["excavation_volume"]
                           -trapezoid_wide["quantities"]["excavation_volume"])
        check("扩大搜索范围的积分加密差在绝对0.1m3内", search_delta <= .1, search_delta)
        report["trapezoid_search_width_m"] = 60
        report["search_width_reason"] = "高2断面在原30m范围S=7318.665处未接地，已有失败证据保留；梯形变参统一60m搜索，不扩大施工设计尺寸"
        panel.section_height.setValue(2)
        height = calculate("06_梯形高2", True)
        different(trapezoid_wide, height, "梯形高度1改2真实改变算量")
        panel.section_height.setValue(1)
        panel.inner_left.setValue(3)
        left = calculate("07_梯形左坡比3")
        different(trapezoid_wide, left, "梯形左坡比独立生效")
        panel.inner_left.setValue(2)
        panel.inner_right.setValue(2.5)
        right = calculate("08_梯形右坡比25")
        different(trapezoid_wide, right, "梯形右坡比独立生效")
        select_manual()
        panel.linear_grades = {
            "excavation_stages_left": [{"ratio": .15, "height": 3, "berm_width": .5},
                                       {"ratio": .25, "height": None, "berm_width": 0}],
            "excavation_stages_right": [{"ratio": .15, "height": 3, "berm_width": .5},
                                        {"ratio": .25, "height": None, "berm_width": 0}]}
        panel.linear_multistage.setChecked(True)
        layered = calculate("09_线路分级边坡启用", True)
        check("线路分级启用时单坡禁用", not panel.outer_left.isEnabled() and not panel.outer_right.isEnabled())
        different(baseline, layered, "启用线路分级列表真实改变算量")
        panel.linear_multistage.setChecked(False)
        single = calculate("10_线路分级关闭恢复单坡", True)
        identical(baseline, single, "关闭分级后恢复单坡且旧列表不覆盖")
        check("关闭线路分级后单坡可编辑", panel.outer_left.isEnabled() and panel.outer_right.isEnabled())
        rows = original["line_rows"]
        asset = {"asset_id": "parameter-acceptance-example", "name": "参数接线验收矩形涵洞示例",
                 "enabled": True, "is_test": True, "section_type": "rectangular_culvert",
                 "section": {"inner_width": 2, "inner_height": 1.5, "wall_thickness": .2,
                             "base_thickness": .2, "roof_thickness": .2},
                 "construction": {"working_space_left": .5, "working_space_right": .5,
                                  "bedding_thickness": .15, "bedding_extension": .2,
                                  "excavation_slope_left": .5, "excavation_slope_right": .5,
                                  "target_mode": "restore_terrain"},
                 "alignment": {"plan_points": [{"station": s, "x": x, "y": y} for s, x, y, z in rows],
                               "profile_points": [{"station": s, "elevation": z} for s, x, y, z in rows],
                               "elevation_reference": "inner_invert"}, "geometry_sections": []}
        panel.set_assets([asset])
        asset_result = calculate("11_切建筑物施工参数", True)
        check("建筑物来源明确且手工组禁用", asset_result["inputs"]["mode"] == "asset"
              and not panel.manual_parameters.isEnabled() and panel.edit_asset_button.isEnabled())
        select_manual()
        manual_again = calculate("12_已选建筑物切回手工", True)
        identical(baseline, manual_again, "仍选建筑物但切回手工不被其覆盖")
        panel.bottom_width.setValue(10)
        manual_width = calculate("13_已选建筑物手工底宽10")
        identical(width, manual_width, "有建筑物时手工底宽仍真实生效")
        panel.section_source.setCurrentIndex(panel.section_source.findData("asset"))
        asset_again = calculate("14_重新切回建筑物")
        identical(asset_result, asset_again, "重新选建筑物仅用其参数且不受手工尺寸影响")
        panel.mode_tabs.setCurrentIndex(1)
        x, y = rows[0][1:3]
        panel._set_rows(panel.site_table, [[x-2, y-2], [x+2, y-2], [x+2, y+2], [x-2, y+2]])
        panel.bottom_elevation.setValue(rows[0][3])
        panel.site_ratio.setValue(.25)
        panel.site_multistage.setChecked(False)
        site_single = calculate("15_基坑单坡025", True)
        panel.site_grades = [{"ratio": .25, "height": 2, "berm_width": .5},
                            {"ratio": .5, "height": None, "berm_width": 0}]
        panel.site_multistage.setChecked(True)
        site_layered = calculate("16_基坑分级启用", True)
        check("基坑分级启用时单坡禁用", not panel.site_ratio.isEnabled())
        different(site_single, site_layered, "基坑分级启用实际改变算量")
        panel.site_multistage.setChecked(False)
        site_again = calculate("17_基坑分级关闭恢复025")
        identical(site_single, site_again, "基坑关闭分级后恢复单坡且旧列表不覆盖")
        check("关闭基坑分级后单坡可编辑", panel.site_ratio.isEnabled())
        panel.site_ratio.setValue(.5)
        site_changed = calculate("18_基坑单坡05")
        different(site_single, site_changed, "基坑单级坡比实际生效")
        check("验收期间原工程未改变", file_hash(project) == source_project_hash)
        check("验收期间原地形未改变", file_hash(terrain) == terrain_hash)
        check("绑定源码未在运行期间改变", code_binding() == initial_code)
        check("绑定读取器字节未在运行期间改变", reader_binary_binding() == initial_reader)
        report["status"] = "PASSED"
    except Exception as exc:
        report["status"] = "FAILED"
        report["error"] = str(exc)
        raise
    finally:
        report["ended_utc"] = datetime.now(timezone.utc).isoformat()
        log = output/"parameter_task_log.txt"
        log.write_text(panel.messages.toPlainText(), encoding="utf-8")
        report["task_log"] = {"path": str(log.resolve()), "sha256": file_hash(log)}
        write_json(output/"parameter_acceptance.json", report)
        markdown = [f"参数修复验收：{report['status']}", "", report["scope"], "",
                    "全部算量由实际 Qt 面板 start_calculation 提交后台 TaskRunner 完成；地形也通过面板后台读取。",
                    "矩形不适用参数禁用并排除输入指纹；手工/建筑物来源、线路和基坑单坡/分级均显式切换。", "",
                    "| 验收情景 | 挖方 m³ | 回填 m³ | 秒 |", "|---|---:|---:|---:|"]
        for row in records:
            q = row["quantities"]
            fill = "不适用" if q["backfill_volume"] is None else f"{q['backfill_volume']:.3f}"
            markdown.append(f"| {row['name']} | {q['excavation_volume']:.3f} | {fill} | {row['seconds']} |")
        markdown += ["", f"检查：{sum(item['passed'] for item in checks)}/{len(checks)} 通过。",
                     "原工程和原地形 SHA256、源码及读取器字节、每次计算输入指纹、后台日志与截图 SHA256 见 parameter_acceptance.json。",
                     "保存的矩形独立示例工程和后台导出结果均位于本目录，原示例和旧成果保留。"]
        if report.get("error"):
            markdown += ["", f"未完成原因：{report['error']}"]
        (output/"parameter_acceptance.md").write_text("\n".join(markdown)+"\n", encoding="utf-8")
        panel.shutdown()
        panel.runner.wait(5000)
        panel.close()
        app.processEvents()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"outputs/independent_parameter_fix_20261014")
    parser.add_argument("--project", type=Path, default=ROOT/"outputs/independent_earthwork_20261014/山地算法验收工程.json")
    args = parser.parse_args()
    report = run(args.output.resolve(), args.project.resolve())
    print(json.dumps({"status": report["status"], "cases": len(report["cases"]),
                      "checks": len(report["checks"]), "report": str(args.output.resolve()/"parameter_acceptance.json")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
