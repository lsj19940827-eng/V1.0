# -*- coding: utf-8 -*-
"""核对冻结程序集的单位入口保护，并运行一个正常米制原生算例。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run(command, output, name, timeout=120):
    completed = subprocess.run([str(value) for value in command], capture_output=True, timeout=timeout)
    (output / (name + ".stdout.bin")).write_bytes(completed.stdout)
    (output / (name + ".stderr.bin")).write_bytes(completed.stderr)
    (output / (name + ".log")).write_text(
        completed.stdout.decode("utf-8", errors="replace") + completed.stderr.decode("utf-8", errors="replace"),
        encoding="utf-8")
    return completed.returncode


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary-dir", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--rhino-system", default=r"F:\Program Files\Rhino 8\System")
    args = parser.parse_args()
    source = Path(args.binary_dir).resolve()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    binaries = output / "_native_bin"
    binaries.mkdir()
    filenames = ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp", "plugin-manifest.json")
    source_before = {name: digest(source / name) for name in filenames}
    for name in filenames:
        shutil.copy2(source / name, binaries / name)
    frozen = {name: digest(binaries / name) for name in filenames}
    if frozen != source_before:
        raise ValueError("冻结二进制摘要不符")
    manifest = read(binaries / "plugin-manifest.json")
    if manifest["runner_sha256"] != frozen["QxNativeRunner.exe"] or manifest["plugin_sha256"] != frozen["QxEarthwork.Rhino8.rhp"]:
        raise ValueError("构建清单与冻结二进制不符")
    report = {"test_only": True, "desktop_visual_acceptance": False, "performance_benchmark": False,
              "unit_conversion_implemented": False, "binary_source": str(source), "binary_sha256": frozen,
              "entry_probes": [], "metre_native_control": None, "passed": False}
    try:
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        probe_source = ROOT / "tools/rhino_units_probe/RejectUnits.cs"
        shutil.copy2(probe_source, output / "RejectUnits.cs")
        probe = output / "RejectUnits.exe"
        status = run([compiler, "/nologo", "/target:exe", "/platform:x64", "/out:" + str(probe),
                      "/reference:" + str(Path(args.rhino_system) / "Newtonsoft.Json.Rhino.dll"), probe_source], output, "compile")
        report["probe_source_sha256"] = digest(probe_source)
        report["probe_compile_exit_code"] = status
        if status:
            raise ValueError("入口探针编译失败")
        for filename in ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp"):
            result_path = output / (filename + ".entry.json")
            status = run([probe, args.rhino_system, binaries / filename, result_path], output, filename + ".entry")
            result = read(result_path) if result_path.is_file() else {}
            report["entry_probes"].append({"assembly": filename, "exit_code": status,
                "report_path": str(result_path), "report_sha256": digest(result_path) if result_path.is_file() else None,
                "checks": len(result.get("checks", [])), "passed": status == 0 and result.get("passed") is True})
            if not report["entry_probes"][-1]["passed"]:
                raise ValueError("真实 Calculate 入口单位保护未通过：" + filename)

        # 只跑一个原有米制暗涵算例；不修改输入或默认验收矩阵。
        testcase_root = ROOT / "integrations/rhino8/testcases"
        snapshot_source = testcase_root / "rectangular_culvert.json"
        snapshot_path = output / "metres.json"
        shutil.copy2(snapshot_source, snapshot_path)
        reference = next(item for item in read(testcase_root / "manifest.json")["cases"]
                         if item["snapshot"] == "rectangular_culvert.json")
        result_dir = output / "metres-result"
        status = run([binaries / "QxNativeRunner.exe", args.rhino_system, "calculate", snapshot_path,
                      result_dir, testcase_root, "unit-guard-metre-control"], output, "metres-native")
        paths = list(result_dir.glob("result-*.json"))
        models = list(result_dir.glob("earthwork-*.3dm"))
        result = read(paths[0]) if status == 0 and len(paths) == 1 else {}
        expected = reference["expected_totals"]
        deltas = {key: result.get("totals", {}).get(key, float("inf")) - value for key, value in expected.items()}
        volumes_pass = all(abs(deltas[key]) <= max(0.001, 0.0001 * abs(value)) for key, value in expected.items())
        flags = ("closed_solids", "nonnegative_volumes", "topology_valid", "section_check_passed", "overlap_resolved")
        native_pass = (status == 0 and len(paths) == len(models) == 1 and result.get("units") == "m"
                       and result.get("engine_sha256") == frozen["QxNativeRunner.exe"] and volumes_pass
                       and all(result.get("validation", {}).get(key) is True for key in flags))
        report["metre_native_control"] = {"snapshot_path": str(snapshot_path), "snapshot_sha256": digest(snapshot_path),
            "original_snapshot_unchanged": digest(snapshot_path) == digest(snapshot_source), "exit_code": status,
            "result_count": len(paths), "model_count": len(models), "expected_totals": expected,
            "actual_totals": result.get("totals"), "reference_differences": deltas if result else None,
            "validation": result.get("validation"), "result_path": str(paths[0]) if paths else None,
            "passed": native_pass}
        report["source_binary_unchanged"] = source_before == {name: digest(source / name) for name in filenames}
        report["frozen_binary_unchanged"] = frozen == {name: digest(binaries / name) for name in filenames}
        report["passed"] = native_pass and report["source_binary_unchanged"] and report["frozen_binary_unchanged"]
    except Exception as error:
        report["error"] = str(error)
    finally:
        save(output / "unit-guard-report.json", report)
    print(json.dumps({"passed": report["passed"], "report": str(output / "unit-guard-report.json")}, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
