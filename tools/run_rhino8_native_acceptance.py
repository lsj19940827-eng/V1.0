"""使用已安装的 Rhino 内核逐项验收冻结快照，保留真实退出码和独立参考差异。"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import time

VOLUME_KEYS = ("cut_volume", "backfill_volume", "embankment_volume", "fill_volume")
VALIDATION_KEYS = ("closed_solids", "nonnegative_volumes", "topology_valid", "section_check_passed", "overlap_resolved")


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def quantity_tolerance(specification, expected):
    # 独立曲管数值参考的误差约千分之一方；宽泛的相对容差会吞掉垫层交叠漏计。
    if specification.get("reference_kind") == "independent_numerical_convergence_not_zero_error_analytic":
        return 0.005
    return max(0.001, abs(expected) * 0.0001)


def verify_reference_binding(specification, snapshot, cases_directory):
    """有独立参考文件时，核对文件及其输入身份；不能只复制里面的总数。"""
    filename = specification.get("reference_file")
    if not filename:
        return
    directory = Path(cases_directory).resolve()
    path = (directory / filename).resolve()
    if not path.is_relative_to(directory) or not path.is_file():
        raise ValueError("独立参考文件不在案例目录内")
    if hashlib.sha256(path.read_bytes()).hexdigest() != specification.get("reference_sha256"):
        raise ValueError("独立参考文件摘要不符")
    reference = json.loads(path.read_text(encoding="utf-8"))
    if reference.get("no_production_boolean_result_used") is not True or reference["expected_totals"] != specification["expected_totals"]:
        raise ValueError("独立参考来源或工程量不符")
    for name in ("assets", "settings", "terrain"):
        encoded = json.dumps(snapshot[name], ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if hashlib.sha256(encoded).hexdigest() != reference["source"][name + "_content_hash"]:
            raise ValueError("独立参考绑定的冻结输入已改变：" + name)
    alignment = snapshot["assets"][0]["alignment"]
    if (alignment["native_curve_id"] != reference["source"]["native_curve_id"]
            or hashlib.sha256(Path(alignment["native_curve_path"]).read_bytes()).hexdigest() != reference["source"]["native_curve_sha256"]):
        raise ValueError("独立参考绑定的原生空间曲线已改变")


def verify_quantity_contract(result, snapshot, specification, directory):
    """核对独立参考、每行施工定义及分区与全线实体守恒，不相信布尔标志自报。"""
    errors, checks = [], {}
    totals = result.get("totals", {})
    rows = result.get("rows", [])
    if not isinstance(rows, list) or not rows:
        return {"passed": False, "errors": ["成果没有分区明细"], "quantity_checks": {}}
    for key in VOLUME_KEYS:
        expected = specification["expected_totals"][key]
        actual = totals.get(key)
        limit = quantity_tolerance(specification, expected)
        difference = actual - expected if finite_number(actual) else None
        passed = difference is not None and actual >= 0 and abs(difference) <= limit
        checks[key] = {"actual": actual, "expected": expected, "difference": difference,
                       "allowed_difference": limit, "passed": passed}
        if not passed:
            errors.append("独立参考工程量不符：" + key)
        if any(not finite_number(row.get(key)) or row[key] < 0 for row in rows):
            errors.append("分区工程量不是非负有限数：" + key)
        elif finite_number(actual) and abs(math.fsum(row[key] for row in rows) - actual) > 1e-7:
            errors.append("分区累计与总表不符：" + key)
    seen_segments, seen_geometry = set(), set()
    for row in rows:
        name = row.get("segment_id")
        if not isinstance(name, str) or name in seen_segments:
            errors.append("分区标识缺少或重复：" + str(name))
        seen_segments.add(name)
        if row.get("validation_status") != "PASS" or row.get("diagnostics"):
            errors.append("分区校验未通过：" + str(name))
        if row.get("reference_method") != "independent_input_sections_scanline_membership_adaptive_gauss2":
            errors.append("分区缺少施工输入独立断面参考：" + str(name))
        if all(finite_number(row.get(key)) for key in VOLUME_KEYS):
            if abs(row["fill_volume"] - row["backfill_volume"] - row["embankment_volume"]) > 1e-7:
                errors.append("分区填方分项不守恒：" + str(name))
        for key in VOLUME_KEYS:
            reference = row.get("ref_" + key)
            actual = row.get(key)
            if not finite_number(reference) or reference < 0:
                errors.append("分区独立参考无效：" + str(name) + "/" + key)
            elif finite_number(actual):
                settings = snapshot["settings"]
                limit = max(settings.get("volume_absolute_tolerance", .001),
                            settings.get("section_relative_tolerance", .005) * max(reference, actual))
                if abs(actual - reference) > limit:
                    errors.append("分区独立断面差异超限：" + str(name) + "/" + key)
        for identifier in row.get("geometry_ids", []):
            if identifier in seen_geometry:
                errors.append("同一成果几何被重复计入分区：" + identifier)
            seen_geometry.add(identifier)
    draft_path = Path(directory) / "draft_geometry_totals.json"
    if not draft_path.is_file():
        errors.append("缺少分区前全线实体量，无法核对分区守恒")
    else:
        draft = json.loads(draft_path.read_text(encoding="utf-8-sig"))
        for key in VOLUME_KEYS:
            complete, actual = draft.get(key), totals.get(key)
            if not finite_number(complete) or not finite_number(actual) or abs(complete - actual) > max(.001, abs(complete) * 1e-7):
                errors.append("分区与全线实体不守恒：" + key)
    for key in VALIDATION_KEYS:
        if result.get("validation", {}).get(key) is not True:
            errors.append("原生校验未通过：" + key)
    return {"passed": not errors, "errors": errors, "quantity_checks": checks,
            "rows_checked": len(rows), "geometry_ids_checked": len(seen_geometry)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--case", action="append")
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--build", type=Path, help="使用指定隔离构建，默认项目正式构建目录")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    cases = root / "integrations/rhino8/testcases"
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    binary_dir = output / "_native_bin"
    binary_dir.mkdir(parents=True, exist_ok=True)
    for name in ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp", "plugin-manifest.json"):
        shutil.copy2((args.build or root / "integrations/rhino8/build") / name, binary_dir / name)
    runner = binary_dir / "QxNativeRunner.exe"
    manifest = json.loads((cases / "manifest.json").read_text(encoding="utf-8"))
    known = {Path(specification["snapshot"]).stem for specification in manifest["cases"]}
    if args.case and set(args.case) - known:
        parser.error("未找到冻结案例：" + ", ".join(sorted(set(args.case) - known)))
    results = []
    for specification in manifest["cases"]:
        name = Path(specification["snapshot"]).stem
        if args.case and name not in args.case:
            continue
        destination = output / name
        destination.mkdir(parents=True, exist_ok=True)
        if any(destination.glob("result-*.json")):
            raise RuntimeError(f"验收目录已有成果，请使用新目录：{destination}")
        snapshot = cases / specification["snapshot"]
        snapshot_data = json.loads(snapshot.read_text(encoding="utf-8"))
        verify_reference_binding(specification, snapshot_data, cases)
        start = time.perf_counter()
        environment = dict(os.environ)
        environment.pop("QX_GEOMETRY_DIAGNOSTICS", None)
        try:
            process = subprocess.run([str(runner), r"F:\Program Files\Rhino 8\System", "calculate",
                                      str(snapshot), str(destination)], capture_output=True,
                                     timeout=args.timeout, env=environment)
            stdout = process.stdout.decode("utf-8", errors="replace")
            stderr = process.stderr.decode("utf-8", errors="replace")
            (destination / "native.log").write_text(stdout + stderr, encoding="utf-8")
            record = {"case": name, "exit_code": process.returncode,
                      "elapsed_seconds": time.perf_counter() - start,
                      "snapshot_sha256": hashlib.sha256(snapshot.read_bytes()).hexdigest()}
            outputs = sorted(destination.glob("result-*.json"), key=lambda path: path.stat().st_mtime)
            if len(outputs) == 1 and process.returncode == 0:
                result = json.loads(outputs[-1].read_text(encoding="utf-8"))
                differences = {key: result["totals"][key] - expected
                               for key, expected in specification["expected_totals"].items()}
                contract = verify_quantity_contract(result, snapshot_data, specification, destination)
                if result.get("input_hash") != snapshot_data.get("input_hash"):
                    contract["errors"].append("成果输入摘要与本次冻结快照不符")
                if result.get("engine_sha256") != hashlib.sha256(runner.read_bytes()).hexdigest():
                    contract["errors"].append("成果内核摘要与本次计算器不符")
                if result.get("units") != "m":
                    contract["errors"].append("成果单位不是米")
                expected_assets = sorted(asset["asset_id"] for asset in snapshot_data["assets"] if asset.get("enabled") is not False)
                if sorted(result.get("processed_asset_ids", [])) != expected_assets:
                    contract["errors"].append("成果未唯一完整覆盖启用资产")
                model = Path(result.get("model_path", ""))
                if not model.is_absolute():
                    model = destination / model
                model = model.resolve()
                if not model.is_relative_to(destination.resolve()) or not model.is_file():
                    contract["errors"].append("成果3DM不在本次案例目录内")
                elif hashlib.sha256(model.read_bytes()).hexdigest() != result.get("model_sha256") or result.get("geometry_hash") != result.get("model_sha256"):
                    contract["errors"].append("成果3DM摘要不符")
                contract["passed"] = not contract["errors"]
                reference_passed = all(check["passed"] for check in contract["quantity_checks"].values())
                record.update(result_path=str(outputs[-1]), totals=result["totals"],
                              reference_differences=differences, reference_passed=reference_passed,
                              quantity_contract=contract,
                              validation=result["validation"], performance=result["performance"],
                              passed=contract["passed"])
            else:
                record.update(passed=False, error=(stderr or stdout)[-1800:])
        except subprocess.TimeoutExpired:
            record = {"case": name, "passed": False, "timed_out": True,
                      "elapsed_seconds": time.perf_counter() - start}
        except (OSError, ValueError, KeyError, TypeError) as error:
            record = {"case": name, "passed": False, "error": str(error),
                      "elapsed_seconds": time.perf_counter() - start}
        results.append(record)
        report = {"test_only": True, "runner_sha256": hashlib.sha256(runner.read_bytes()).hexdigest(),
                  "cases": results, "passed": all(item["passed"] for item in results)}
        (output / "acceptance-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"case": name, "passed": record["passed"],
                          "seconds": round(record["elapsed_seconds"], 3),
                          "error": record.get("error", "")[:250]}, ensure_ascii=False), flush=True)
    return 0 if results and all(item["passed"] for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
