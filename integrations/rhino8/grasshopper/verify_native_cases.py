"""用指定构建有界核验常规冻结案例，不修改输入或共享构建。"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tools.run_rhino8_native_acceptance import quantity_tolerance, verify_quantity_contract, verify_reference_binding


TESTCASES = Path(__file__).resolve().parents[1] / "testcases"
DEFAULT_CASES = (
    "rectangular_channel",
    "rectangular_culvert",
    "circular_siphon",
    "staged_asymmetric_cut",
    "partial_overlap_2_channels",
)
VOLUME_KEYS = ("cut_volume", "backfill_volume", "embankment_volume", "fill_volume")
VALIDATION_KEYS = (
    "closed_solids",
    "nonnegative_volumes",
    "topology_valid",
    "section_check_passed",
    "overlap_resolved",
)


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_report(path: Path, report: dict) -> None:
    # 每例结束即原子保存，后续失败仍保留已经得到的真实结果与诊断。
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def finite_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def verify_result(result: dict, snapshot: dict, reference: dict, directory: Path,
                  runner_hash: str, document_id: str, record: dict) -> list[str]:
    errors = []
    record["result_id"] = result.get("result_id")
    # 失败也记录原始量值；不填零、不把无成果解释为零工程量。
    record["actual_totals"] = result.get("totals")
    record["validation"] = result.get("validation")
    record["processed_asset_ids"] = result.get("processed_asset_ids")
    if not result.get("result_id"):
        errors.append("成果缺少 result_id")
    if result.get("input_hash") != snapshot.get("input_hash"):
        errors.append("成果 input_hash 与冻结快照不一致")
    if result.get("document_id") != document_id:
        errors.append("成果 document_id 与本次任务不一致")
    if result.get("engine_sha256") != runner_hash:
        errors.append("成果 engine_sha256 与指定计算器不一致")
    if result.get("units") != "m":
        errors.append("成果单位不是米")
    validation = result.get("validation")
    for key in VALIDATION_KEYS:
        if not isinstance(validation, dict) or validation.get(key) is not True:
            errors.append("原生校验未通过：" + key)

    expected_assets = sorted(asset["asset_id"] for asset in snapshot["assets"] if asset.get("enabled") is not False)
    record["expected_asset_ids"] = expected_assets
    processed = result.get("processed_asset_ids")
    if (not isinstance(processed, list) or not all(isinstance(item, str) for item in processed)
            or len(set(processed)) != len(processed) or sorted(processed) != expected_assets):
        errors.append("processed_asset_ids 未完整且唯一覆盖启用资产")

    record["quantity_checks"] = {}
    for key in VOLUME_KEYS:
        expected = reference["expected_totals"][key]
        actual = result.get("totals", {}).get(key)
        limit = quantity_tolerance(reference, expected)
        error = abs(actual - expected) if finite_number(actual) else None
        passed = error is not None and actual >= 0 and error <= limit
        record["quantity_checks"][key] = {
            "expected": expected, "actual": actual, "absolute_difference": error,
            "allowed_difference": limit, "passed": passed,
        }
        if not passed:
            errors.append("工程量未通过独立参考：" + key)

    record["quantity_contract"] = verify_quantity_contract(result, snapshot, reference, directory)
    errors.extend(record["quantity_contract"]["errors"])

    model_value = result.get("model_path")
    if not isinstance(model_value, str) or not model_value:
        errors.append("成果缺少 3DM 路径")
    else:
        model = Path(model_value)
        if not model.is_absolute():
            model = directory / model
        model = model.resolve()
        record["model_path"] = str(model)
        if not model.is_relative_to(directory.resolve()):
            errors.append("3DM 不在本案例成果目录内")
        elif model.suffix.lower() != ".3dm" or not model.is_file():
            errors.append("3DM 文件不存在")
        else:
            record["model_sha256"] = digest(model)
            if (record["model_sha256"] != result.get("model_sha256")
                    or record["model_sha256"] != result.get("geometry_hash")):
                errors.append("3DM 文件摘要与成果记录不一致")
    return errors


def run_case(name: str, reference: dict, runner: Path, runner_hash: str,
             rhino_system: Path, output: Path, timeout: int) -> dict:
    snapshot_path = (TESTCASES / reference["snapshot"]).resolve()
    directory = output / name
    directory.mkdir()
    record = {
        "case": name, "snapshot_path": str(snapshot_path),
        "snapshot_sha256": digest(snapshot_path), "runner_sha256": runner_hash,
        "reference_method": reference.get("reference_method"),
        "expected_totals": reference["expected_totals"],
        "timeout_seconds": timeout, "passed": False, "errors": [],
    }
    started = time.perf_counter()
    try:
        snapshot = read_json(snapshot_path)
        verify_reference_binding(reference, snapshot, TESTCASES)
        document_id = "gh-native-" + name
        # resourceRoot 必须是冻结案例资源目录，不能误传仓库根目录或输出目录。
        command = [str(runner), str(rhino_system), "calculate", str(snapshot_path),
                   str(directory), str(TESTCASES), document_id]
        record["command"] = command
        with (directory / "stdout.log").open("wb") as stdout, (directory / "stderr.log").open("wb") as stderr:
            try:
                process = subprocess.run(command, stdout=stdout, stderr=stderr, timeout=timeout,
                                         creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                                         check=False)
                record["returncode"] = process.returncode
                record["timed_out"] = False
                if process.returncode != 0:
                    record["errors"].append("原生进程返回非零退出码：" + str(process.returncode))
            except subprocess.TimeoutExpired:
                # subprocess.run 已结束超时子进程；日志与部分诊断文件原样保留。
                record["timed_out"] = True
                record["returncode"] = None
                record["errors"].append("原生进程超时")

        results = sorted(directory.glob("result-*.json"))
        record["result_files"] = [str(path) for path in results]
        if len(results) != 1:
            record["errors"].append("原生任务没有返回唯一正式成果")
        else:
            record["result_sha256"] = digest(results[0])
            result = read_json(results[0])
            record["errors"].extend(verify_result(result, snapshot, reference, directory,
                                                   runner_hash, document_id, record))
    except Exception as error:
        record["errors"].append(type(error).__name__ + ": " + str(error))
    finally:
        record["elapsed_seconds"] = time.perf_counter() - started
        record["snapshot_sha256_after"] = digest(snapshot_path)
        record["runner_sha256_after"] = digest(runner)
        if record["snapshot_sha256_after"] != record["snapshot_sha256"]:
            record["errors"].append("冻结输入在执行期间发生变化")
        if record["runner_sha256_after"] != runner_hash:
            record["errors"].append("计算器在执行期间发生变化")
        record["passed"] = not record["errors"]
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True, help="待核验的独立构建目录")
    parser.add_argument("--output", type=Path, required=True, help="本次独立成果目录，不覆盖已有成果")
    parser.add_argument("--case", action="append", dest="cases", help="manifest 中的案例名，可重复指定")
    parser.add_argument("--rhino-system", type=Path, default=Path(r"F:\Program Files\Rhino 8\System"))
    parser.add_argument("--timeout", type=int, choices=(60, 90), default=60, help="每例原生计算时限，默认60秒")
    args = parser.parse_args()

    build = args.build.resolve()
    runner = build / "QxNativeRunner.exe"
    output = args.output.resolve()
    manifest_path = TESTCASES / "manifest.json"
    manifest = read_json(manifest_path)
    references = {Path(item["snapshot"]).stem: item for item in manifest["cases"]}
    selected = list(dict.fromkeys(args.cases or DEFAULT_CASES))
    unknown = [name for name in selected if name not in references]
    if unknown:
        parser.error("案例不在冻结 manifest 中：" + ", ".join(unknown))
    if not runner.is_file():
        parser.error("找不到指定构建的 QxNativeRunner.exe：" + str(runner))
    if not (args.rhino_system / "RhinoCommon.dll").is_file():
        parser.error("Rhino System 目录缺少 RhinoCommon.dll")
    if output.exists() and any(output.iterdir()):
        parser.error("输出目录已有内容，请提供新的空目录以保留历史成果")
    for name in selected:
        reference = references[name]
        snapshot = (TESTCASES / reference["snapshot"]).resolve()
        if not snapshot.is_relative_to(TESTCASES.resolve()) or not snapshot.is_file():
            parser.error("冻结输入路径无效：" + name)
        if not all(finite_number(reference.get("expected_totals", {}).get(key)) for key in VOLUME_KEYS):
            parser.error("案例没有完整独立参考工程量：" + name)

    output.mkdir(parents=True, exist_ok=True)
    runner_hash = digest(runner)
    report = {
        "schema_version": "1.0", "test_only": True,
        "verification_scope": "frozen_routine_native_cases_not_grasshopper_ui_or_desktop_acceptance",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "build": str(build), "runner_sha256": runner_hash,
        "manifest_path": str(manifest_path), "manifest_sha256": digest(manifest_path),
        "resource_root": str(TESTCASES), "selected_cases": selected,
        "cases": [], "passed": False, "complete": False,
    }
    report_path = output / "native-cases-report.json"
    write_report(report_path, report)
    for name in selected:
        record = run_case(name, references[name], runner, runner_hash, args.rhino_system.resolve(), output, args.timeout)
        report["cases"].append(record)
        write_report(report_path, report)
        print(("PASS " if record["passed"] else "FAILED ") + name, flush=True)
    report["manifest_sha256_after"] = digest(manifest_path)
    report["runner_sha256_after"] = digest(runner)
    report["complete"] = True
    report["passed"] = (all(item["passed"] for item in report["cases"])
                        and report["manifest_sha256_after"] == report["manifest_sha256"]
                        and report["runner_sha256_after"] == runner_hash)
    report["passed_count"] = sum(item["passed"] for item in report["cases"])
    report["case_count"] = len(report["cases"])
    write_report(report_path, report)
    print(str(report_path), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
