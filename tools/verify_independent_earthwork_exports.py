#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Re-export accepted example calculations and independently reread DXF/XLSX/JSON."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.verify_independent_earthwork import calculation_code_binding, file_hash


def value_by_label(sheet, label):
    """Read a unique A-column label without depending on title-row placement."""
    matches = [row[1] for row in sheet.iter_rows(values_only=True)
               if len(row) > 1 and row[0] == label]
    if len(matches) != 1:
        raise AssertionError(f"XLSX label must occur exactly once: {label}")
    return matches[0]


def table_by_headers(sheet, headers):
    """Find a table by its column names and return its populated data rows."""
    rows = iter(sheet.iter_rows(values_only=True))
    for row in rows:
        if all(row.count(label) == 1 for label in headers):
            columns = [row.index(label) for label in headers]
            result = []
            for data in rows:
                if not any(value is not None for value in data):
                    break
                result.append([data[column] if column < len(data) else None
                               for column in columns])
            return result
    raise AssertionError(f"XLSX table headers missing: {headers}")


def numeric_error(actual, expected, *, label, missing_value=None):
    if expected is None:
        if actual != missing_value:
            raise AssertionError(f"XLSX changed an inapplicable value: {label}")
        return 0.0
    if isinstance(actual, bool) or not isinstance(actual, (int, float)):
        raise AssertionError(f"XLSX numeric value missing: {label}")
    error = abs(float(actual) - float(expected))
    if not np.isfinite(error) or error >= 1e-8:
        raise AssertionError(f"XLSX numeric readback failed: {label}; error={error}")
    return error


def verify_workbench_exports(payload, prefix):
    """Reread the separately frozen workbench XLSX/DXF without resaving them."""
    from openpyxl import load_workbook
    import ezdxf

    workbook = load_workbook(prefix.with_suffix(".xlsx"), read_only=True, data_only=True)
    try:
        sheet = workbook["工程量与计算依据"]
        errors = {key: numeric_error(value_by_label(sheet, label), payload.get(key),
                                    label=label, missing_value="不适用")
                  for label, key in (("天然开挖", "excavation_volume"),
                                     ("结构周边回填", "backfill_volume"),
                                     ("新增填筑", "embankment_volume"),
                                     ("设计面差分填方", "surface_fill_volume"))}
        if (value_by_label(sheet, "地形 SHA256") != payload["terrain"]["source_sha256"]
                or value_by_label(sheet, "输入 SHA256") != payload["input_hash"]):
            raise AssertionError("Frozen workbench XLSX identity mismatch")
        headers = ("桩号 m", "挖方面积 m²", "差分填方面积 m²", "回填面积 m²", "新增填筑面积 m²")
        rows = table_by_headers(workbook["断面面积"], headers)
        if len(rows) != len(payload["areas"]):
            raise AssertionError("Frozen workbench XLSX lost an area record")
        for row, expected in zip(rows, payload["areas"]):
            for actual, label, key in zip(row, headers,
                    ("station", "excavation_area", "surface_fill_area", "backfill_area", "embankment_area")):
                numeric_error(actual, expected.get(key), label=label)
    finally:
        workbook.close()
    document = ezdxf.readfile(prefix.with_suffix(".dxf"))
    if document.units != 6 or document.audit().errors:
        raise AssertionError("Frozen workbench DXF units or audit failed")
    lines = list(document.modelspace().query('LWPOLYLINE[layer=="原地面"]'))
    if len(lines) != len(payload["sections"]):
        raise AssertionError("Frozen workbench DXF lost a ground section")
    for line, section in zip(lines, payload["sections"]):
        actual = np.array(line.get_points("xy"))
        expected = np.array(section["ground_points"])
        if (len(actual) != len(expected)
                or np.max(np.abs(np.diff(actual, axis=0) - np.diff(expected, axis=0))) >= 1e-8):
            raise AssertionError("Frozen workbench DXF changed a terrain fold")
    return {"xlsx_quantity_errors_m3": errors, "xlsx_area_records_verified": len(rows),
            "dxf_audit_errors": 0, "dxf_ground_sections_verified": len(lines)}


def verify_exports(output, export_directory=None):
    from openpyxl import load_workbook
    import ezdxf
    from 土石方计算.io.independent_exporter import export_result

    output = Path(output)
    export_directory = output if export_directory is None else Path(export_directory)
    export_directory.mkdir(parents=True, exist_ok=True)
    acceptance = json.loads((output / "acceptance.json").read_text(encoding="utf-8"))
    if not acceptance["passed"] or not acceptance["test_only"]:
        raise ValueError("This tool exports algorithm-validation examples only")
    if acceptance["code_sha256"] != calculation_code_binding():
        raise ValueError("Accepted calculation code changed; rerun calculations")
    exporter = ROOT / "土石方计算/io/independent_exporter.py"
    code_hash = file_hash(exporter)
    verifier_hash = file_hash(Path(__file__))
    records = []
    for name in ("linear", "site", "sloped_linear"):
        source = output / f"{name}.json"
        if file_hash(source) != acceptance["output_sha256"][source.name]:
            raise ValueError("Accepted calculation output bytes changed; rerun calculations")
        payload = json.loads(source.read_text(encoding="utf-8"))
        if not payload["converged"]:
            raise ValueError("Cannot export a nonconverged example")
        from 土石方计算.services.independent_project import input_hash, terrain_identity
        terrain_metadata = {"path": acceptance["terrain"]["path"],
                            "source_sha256": acceptance["terrain"]["sha256"],
                            "units": acceptance["terrain"]["units"]}
        example_input = {"test_only": True, "example_design": acceptance["example_design"],
                         "reach": acceptance["reach"], "kind": payload["kind"]}
        payload.update(status="READY", test_only=True, formal_design_quantity=False,
                       purpose=acceptance["purpose"], example_design=acceptance["example_design"],
                       terrain=terrain_metadata,
                       input_hash=input_hash(example_input, terrain_identity(terrain_metadata)))
        prefix = export_directory / f"算法验收示例_{name}"
        paths = [prefix.with_suffix(suffix) for suffix in (".json", ".xlsx", ".dxf")]
        for path in paths:
            export_result(payload, path)
        workbook = load_workbook(prefix.with_suffix(".xlsx"), read_only=True, data_only=True)
        try:
            sheet = workbook["工程量与计算依据"]
            quantity_errors = {
                key: numeric_error(value_by_label(sheet, label), payload.get(key),
                                   label=label, missing_value="不适用")
                for label, key in (("天然开挖", "excavation_volume"),
                                   ("结构周边回填", "backfill_volume"),
                                   ("新增填筑", "embankment_volume"),
                                   ("设计面差分填方", "surface_fill_volume"))}
            if (value_by_label(sheet, "地形 SHA256") != acceptance["terrain"]["sha256"]
                    or value_by_label(sheet, "输入 SHA256") != payload["input_hash"]
                    or value_by_label(sheet, "计算方法") != payload["integration_method"]
                    or value_by_label(sheet, "用途") != "算法验收示例；示例设计参数不代表正式施工设计"):
                raise AssertionError("XLSX source fingerprint or calculation basis readback failed")
            area_count = 0
            if name != "site":
                headers = ("桩号 m", "挖方面积 m²", "差分填方面积 m²",
                           "回填面积 m²", "新增填筑面积 m²")
                area_rows = table_by_headers(workbook["断面面积"], headers)
                if len(area_rows) != len(payload["areas"]):
                    raise AssertionError("XLSX lost an area record")
                for saved, expected in zip(area_rows, payload["areas"]):
                    for actual, label, key in zip(saved, headers,
                            ("station", "excavation_area", "surface_fill_area",
                             "backfill_area", "embankment_area")):
                        numeric_error(actual, expected.get(key), label=label)
                area_count = len(area_rows)
        finally:
            workbook.close()
        excel_error = quantity_errors["excavation_volume"]
        document = ezdxf.readfile(prefix.with_suffix(".dxf"))
        if document.units != 6 or document.audit().errors:
            raise AssertionError("Saved DXF units or audit failed")
        if name == "site":
            rings = list(document.modelspace().query('LWPOLYLINE[layer=="坑底边界"]'))
            if len(rings) != 1:
                raise AssertionError("DXF lost the example bottom boundary")
            actual = np.array(rings[0].get_points("xy"))
            expected = np.array(payload["bottom_boundary"]["coordinates"][0])
            if actual.shape != expected.shape or np.max(np.abs(actual - expected)) >= 1e-8:
                raise AssertionError("DXF changed survey boundary coordinates")
        else:
            lines = list(document.modelspace().query('LWPOLYLINE[layer=="原地面"]'))
            if len(lines) != len(payload["sections"]):
                raise AssertionError("DXF lost a ground section")
            for line, section in zip(lines, payload["sections"]):
                actual = np.array(line.get_points("xy"))
                ground = np.array(section["ground_points"])
                if len(actual) != len(ground):
                    raise AssertionError("DXF dropped a terrain fold")
                if np.max(np.abs(np.diff(actual, axis=0) - np.diff(ground, axis=0))) >= 1e-8:
                    raise AssertionError("DXF changed relative ground-section geometry")
        if json.loads(prefix.with_suffix(".json").read_text(encoding="utf-8")) != payload:
            raise AssertionError("JSON full calculation readback failed")
        records.append({"case": name, "quantity_m3": payload["excavation_volume"],
                        "xlsx_numeric_error_m3": excel_error, "dxf_audit_errors": 0,
                        "xlsx_quantity_errors_m3": quantity_errors,
                        "xlsx_area_records_verified": area_count,
                        "json_full_readback": True, "test_only": True,
                        "files": {path.name: file_hash(path) for path in paths}})
    if code_hash != file_hash(exporter) or verifier_hash != file_hash(Path(__file__)):
        raise RuntimeError("Exporter or verification code changed during verification; rerun")
    report = {"passed": True, "formal_design_quantity": False, "exporter_sha256": code_hash,
              "verifier_sha256": verifier_hash, "examples": records,
              "calculation_acceptance_sha256": file_hash(output / "acceptance.json"),
              "export_directory": str(export_directory.resolve()),
              "native_CAD_display_checked": False}
    (output / "export_readback_acceptance.json").write_text(json.dumps(report, ensure_ascii=False,
                                                                   indent=2), encoding="utf-8")
    return report


def summarize_acceptance(output, *, workbench_result=None, workbench_export_prefix=None):
    """Bind the final code and independently reread saved workbench artifacts."""
    output = Path(output)
    bound_code = calculation_code_binding()
    exporter = ROOT / "土石方计算/io/independent_exporter.py"
    verifier_hash = file_hash(Path(__file__))
    cases = []
    bound_files = {}

    def bind(path, expected=None):
        path = Path(path)
        actual = file_hash(path)
        if expected is not None and actual != expected:
            raise AssertionError(f"Final evidence bytes changed: {path}")
        bound_files[str(path.resolve())] = actual
        return actual

    for label, directory in (("GCD", output), ("GCD加等高线", output / "combined")):
        acceptance_path = directory / "acceptance.json"
        exports_path = directory / "export_readback_acceptance.json"
        acceptance = json.loads(acceptance_path.read_text(encoding="utf-8"))
        exports = json.loads(exports_path.read_text(encoding="utf-8"))
        if (not acceptance["passed"] or not acceptance["test_only"]
                or acceptance["formal_design_quantity"] or not exports["passed"]
                or acceptance["code_sha256"] != bound_code):
            raise AssertionError(f"Final calculation evidence is stale or not passed: {label}")
        bind(acceptance_path, exports["calculation_acceptance_sha256"])
        bind(exports_path)
        bind(acceptance["terrain"]["path"], acceptance["terrain"]["sha256"])
        bind(acceptance["route"]["path"], acceptance["route"]["sha256"])
        for name, expected in acceptance["output_sha256"].items():
            bind(directory / name, expected)
        if (exports["verifier_sha256"] != verifier_hash
                or exports["exporter_sha256"] != file_hash(exporter)):
            raise AssertionError(f"Final export code bytes changed: {label}")
        for example in exports["examples"]:
            for name, expected in example["files"].items():
                bind(Path(exports["export_directory"]) / name, expected)
        cases.append({"label": label, "terrain": acceptance["terrain"],
                      "reach_length_m": acceptance["reach"]["end_station"]
                                        - acceptance["reach"]["start_station"],
                      "volume_checks": acceptance["volume_checks"],
                      "profile_checks": acceptance["profile_checks"],
                      "sloped_daylight": acceptance["sloped_case"]["daylight"],
                      "saved_export_cases": exports["examples"],
                      "export_directory": exports["export_directory"],
                      "native_CAD_display_checked": exports["native_CAD_display_checked"]})

    result_path = (output / "山地工作台实际调用结果.json"
                   if workbench_result is None else Path(workbench_result))
    workbench_prefix = (output / "山地工作台实际调用成果"
                        if workbench_export_prefix is None else Path(workbench_export_prefix))
    bind(result_path)
    result = json.loads(result_path.read_text(encoding="utf-8"))
    from 土石方计算.services.independent_project import input_hash, terrain_identity
    terrain_hash = result["terrain"]["source_sha256"]
    if (terrain_hash != cases[0]["terrain"]["sha256"]
            or result["input_hash"] != input_hash(result["inputs"], terrain_identity(result["terrain"]))
            or result["status"] != "READY" or not result["converged"] or not result["test_only"]):
        raise AssertionError("Workbench result identity does not match the accepted terrain and design inputs")
    for suffix in (".xlsx", ".dxf"):
        bind(workbench_prefix.with_suffix(suffix))
    workbench_tables = verify_workbench_exports(result, workbench_prefix)
    workbench = {"calculation_result_path": str(result_path.resolve()),
                 "source_sha256": terrain_hash, "input_hash": result["input_hash"],
                 "saved_tables_and_dxf": workbench_tables}
    tests_path = output / "final-tests.xml"
    tests_root = ET.parse(tests_path).getroot()
    suites = list(tests_root.iter("testsuite"))
    totals = {key: sum(int(suite.get(key, 0)) for suite in suites)
              for key in ("tests", "failures", "errors", "skipped")}
    if totals["failures"] or totals["errors"] or not totals["tests"]:
        raise AssertionError("Final production regression tests failed or are incomplete")
    totals["passed"] = totals["tests"] - totals["skipped"]
    bind(tests_path)
    bind(ROOT / "app_渠系计算前端/earthwork/independent_panel.py")
    if bound_code != calculation_code_binding() or verifier_hash != file_hash(Path(__file__)):
        raise RuntimeError("Code changed during final evidence summary")
    for path, expected in bound_files.items():
        if file_hash(Path(path)) != expected:
            raise RuntimeError(f"Artifact changed during final evidence summary: {path}")
    summary = {"passed": True, "created_at_utc": datetime.now(timezone.utc).isoformat(),
               "test_only": True, "formal_design_quantity": False,
               "purpose": "使用实际地形核对算量算法",
               "code_sha256": bound_code,
               "exporter_sha256": file_hash(exporter), "verifier_sha256": verifier_hash,
               "cases": cases, "workbench": workbench, "regression_tests": totals,
               "evidence_sha256": bound_files}
    (output / "final_acceptance_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    lines = ["独立土石方计算最终验收记录", "",
             "本记录采用实际地形、实际路线及验收设置的底高程、宽度与坡比。",
             "", "| 地形 | 原始顶点 / 三角面 | 实际校核长度 m | 局部三角面 | 线性法参考误差 m³ | 区域法参考误差 m³ |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for case in cases:
        terrain = case["terrain"]
        checks = case["volume_checks"]
        lines.append(f"| {case['label']} | {terrain['point_count']:,} / {terrain['triangle_count']:,} | "
                     f"{case['reach_length_m']:.3f} | {terrain['local_triangle_count']:,} | "
                     f"{checks[0]['absolute_error_m3']:.10g} | {checks[1]['absolute_error_m3']:.10g} |")
    lines += ["", "两套计算均收敛。每套按原三角网独立核对 5 条完整断面，放坡端点与原地面逐点核对。未重建或简化地形网格。",
              "", "每套最终导出 3 组 JSON、XLSX、DXF，共 9 个文件。按表格名称核查 4 项工程量、来源指纹与断面数据；DXF 单位及审计通过，断面地形折点保留。",
              "", f"工作台 JSON、XLSX 和 DXF 成果已核对。已回读表格 {workbench_tables['xlsx_area_records_verified']:,} 行断面和 DXF {workbench_tables['dxf_ground_sections_verified']:,} 条地形断面。回归测试通过 {totals['passed']} 项。",
              "", "源码、输入与输出的 SHA256 见同目录 final_acceptance_summary.json。"]
    (output / "final_acceptance_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"passed": True, "case_count": len(cases), "bound_file_count": len(bound_files),
            "workbench_exports_verified": True, "summary": str((output / "final_acceptance_summary.json").resolve())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/independent_earthwork_20261014")
    parser.add_argument("--export-directory", type=Path,
                        help="Save reread artifacts separately from drawings open in CAD")
    parser.add_argument("--summarize", action="store_true",
                        help="Bind final terrain acceptance and workbench export evidence")
    parser.add_argument("--workbench-result", type=Path,
                        help="Actual saved workbench calculation JSON, including a separately frozen result")
    parser.add_argument("--workbench-export-prefix", type=Path,
                        help="Common path stem of the saved workbench XLSX and DXF files")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    report = (summarize_acceptance(args.output, workbench_result=args.workbench_result,
                                  workbench_export_prefix=args.workbench_export_prefix) if args.summarize
              else verify_exports(args.output, args.export_directory))
    print(json.dumps(report, ensure_ascii=False))
