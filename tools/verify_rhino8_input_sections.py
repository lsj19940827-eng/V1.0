"""隔离构建施工输入断面核验器，检查五类基线及曲管历史漏扣反例。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(command, stdout, stderr, timeout):
    with stdout.open("wb") as out, stderr.open("wb") as err:
        try:
            process = subprocess.run(command, stdout=out, stderr=err, timeout=timeout,
                                     creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            return {"exit_code": process.returncode, "timed_out": False}
        except subprocess.TimeoutExpired:
            return {"exit_code": None, "timed_out": True}


def run_fault_probe(output, root, rhino_system):
    """只在隔离源码副本中故意漏扣管体，验证正式计算路径会标记独立剖切失败。"""
    output, root, rhino_system = Path(output), Path(root), Path(rhino_system)
    fault = output / "fault_probe"
    if fault.exists():
        raise ValueError("反例目录已存在，禁止覆盖")
    shutil.copytree(output / "frozen", fault / "frozen")
    engine = fault / "frozen/src/CalculationEngine.cs"
    original = "var refillEnvelope=Geometry.Difference(Geometry.Difference(Geometry.Union(allE),material),permanent);"
    changed = "var refillEnvelope=Geometry.Difference(Geometry.Union(allE),material);"
    source = engine.read_text(encoding="utf-8-sig")
    if source.count(original) != 1:
        raise ValueError("故障注入锚点不唯一，未修改生产源码")
    # 反例副本显式保留 Unicode 标记，防止系统编译器按本地代码页读取中文诊断。
    engine.write_text(source.replace(original, changed), encoding="utf-8-sig")
    build = fault / "bin"
    command = [shutil.which("pwsh") or "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(fault / "frozen/build.ps1"),
               "-OutputDirectory", str(build), "-RhinoSystem", str(rhino_system)]
    report = {"test_only": True, "fault": "isolated_copy_skips_permanent_pipe_only_in_backfill_boolean",
              "production_source_modified": False, "injected_source_sha256": digest(engine), "passed": False}
    report["build"] = run(command, fault / "build.stdout.log", fault / "build.stderr.log", 60)
    if report["build"]["exit_code"] == 0:
        cases = root / "integrations/rhino8/testcases"
        result_dir = fault / "result"
        command = [str(build / "QxNativeRunner.exe"), str(rhino_system), "calculate", str(cases / "circular_siphon.json"),
                   str(result_dir), str(cases), "input-section-deliberate-omission-TEST"]
        report["native"] = run(command, fault / "native.stdout.log", fault / "native.stderr.log", 90)
        results = list(result_dir.glob("result-*.json"))
        if len(results) == 1:
            result = json.loads(results[0].read_text(encoding="utf-8"))
            report["validation"] = result["validation"]
            report["actual_backfill"] = result["totals"]["backfill_volume"]
            report["source_reference_backfill"] = sum(row["ref_backfill_volume"] for row in result["rows"])
            report["failed_rows"] = sum(row["validation_status"] == "FAILED" for row in result["rows"])
            report["passed"] = (report["native"]["exit_code"] == 3 and result["validation"]["section_check_passed"] is False
                                and report["failed_rows"] == len(result["rows"])
                                and report["actual_backfill"] - report["source_reference_backfill"] > 50)
    (fault / "fault-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--rhino-system", type=Path, default=Path(r"F:\Program Files\Rhino 8\System"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    integration = root / "integrations/rhino8"
    cases = integration / "testcases"
    output = args.output.resolve()
    if output.exists() and any(output.iterdir()):
        parser.error("请提供新的空成果目录")
    source = output / "frozen/src"
    source.mkdir(parents=True)
    for path in (integration / "src").glob("*.cs"):
        shutil.copy2(path, source / path.name)
    # 带 BOM 的副本兼容 Windows PowerShell 5 的中文脚本读取，不修改项目脚本。
    (source.parent / "build.ps1").write_text((integration / "build.ps1").read_text(encoding="utf-8-sig"), encoding="utf-8-sig")
    shutil.copy2(root / "tools/curved_pipe_reference/VerifyInputSections.cs", source.parent / "VerifyInputSections.cs")
    started = time.perf_counter()
    build = output / "bin"
    report = {"test_only": True, "scope": "independent_input_sections_and_five_native_baselines_not_desktop_acceptance",
              "source_sha256": {path.name: digest(path) for path in source.glob("*.cs")}, "passed": False}
    build_command = [shutil.which("pwsh") or "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(source.parent / "build.ps1"),
                     "-OutputDirectory", str(build), "-RhinoSystem", str(args.rhino_system)]
    report["build"] = run(build_command, output / "build.stdout.log", output / "build.stderr.log", 60)
    if report["build"]["exit_code"] == 0:
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        program = build / "VerifyInputSections.exe"
        sources = [str(path) for path in source.glob("*.cs") if path.name not in {"NativeProbe.cs", "NativeRunner.cs"}]
        command = [str(compiler), "/nologo", "/codepage:65001", "/target:exe", "/platform:x64", "/main:VerifyInputSections", "/out:" + str(program),
                   "/reference:" + str(args.rhino_system / "RhinoCommon.dll"),
                   "/reference:" + str(args.rhino_system / "Newtonsoft.Json.Rhino.dll"),
                   "/reference:System.Drawing.dll", "/reference:System.Windows.Forms.dll", *sources, str(source.parent / "VerifyInputSections.cs")]
        report["probe_build"] = run(command, output / "probe-build.stdout.log", output / "probe-build.stderr.log", 60)
        if report["probe_build"]["exit_code"] == 0:
            reference_path = output / "curve-source-reference.json"
            command = [str(program), str(args.rhino_system), str(cases / "native_curved_siphon.json"),
                       str(cases / "references/native_curved_siphon.reference.json"),
                       str(integration / "grasshopper/acceptance/native_boolean_probe_v1/probe-report.json"), str(reference_path)]
            report["curve"] = run(command, output / "curve.stdout.log", output / "curve.stderr.log", args.timeout)
            if reference_path.is_file():
                report["curve_reference"] = json.loads(reference_path.read_text(encoding="utf-8"))
            command = [sys.executable, str(integration / "grasshopper/verify_native_cases.py"), "--build", str(build),
                       "--output", str(output / "baselines")]
            report["baselines"] = run(command, output / "baselines.stdout.log", output / "baselines.stderr.log", 360)
            report["deliberate_pipe_omission"] = run_fault_probe(output, root, args.rhino_system)
            report["passed"] = (report["curve"]["exit_code"] == 0 and report["curve_reference"].get("passed") is True
                                and report["baselines"]["exit_code"] == 0 and report["deliberate_pipe_omission"]["passed"])
    report["elapsed_seconds"] = time.perf_counter() - started
    (output / "input-section-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
