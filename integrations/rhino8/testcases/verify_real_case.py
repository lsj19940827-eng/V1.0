"""固定真实资料、被测原生文件和独立参考，逐建筑物核对四类工程量。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from verify_real_reference import verify


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument("--build", type=Path, help="指定待核验构建，默认使用集成目录下的 build")
    parser.add_argument("--rhino-system", type=Path, default=Path(r"F:\Program Files\Rhino 8\System"))
    args = parser.parse_args()
    cases = Path(__file__).resolve().parent
    root = cases.parents[2]
    output = Path(args.output).resolve()
    if output.exists() and any(output.iterdir()):
        raise RuntimeError("真实算例验收须使用空目录")
    output.mkdir(parents=True, exist_ok=True)
    binaries = output / "native_bin"
    binaries.mkdir()
    source_build = (args.build or cases.parent / "build").resolve()
    for name in ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp", "plugin-manifest.json"):
        shutil.copy2(source_build / name, binaries / name)
    snapshot = cases / "luojisi_first_reach_three_types.json"
    resources = cases.parent / "test_output/terrain_extract"
    mesh = resources / "terrain_first_reach_mesh.json"
    reference = verify(snapshot, mesh, output / "independent_reference.json")
    report = {"test_only": True, "passed": False, "source_build": str(source_build),
              "rhino_system": str(args.rhino_system.resolve()), "snapshot_sha256": digest(snapshot),
              "terrain_sha256": digest(mesh), "runner_sha256": digest(binaries / "QxNativeRunner.exe"),
              "plugin_sha256": digest(binaries / "QxEarthwork.Rhino8.rhp")}
    started = time.perf_counter()
    environment = dict(os.environ)
    environment.pop("QX_GEOMETRY_DIAGNOSTICS", None)
    try:
        with (output / "native.log").open("wb") as log:
            process = subprocess.run([str(binaries / "QxNativeRunner.exe"), str(args.rhino_system.resolve()),
                                      "calculate", str(snapshot), str(output / "result"), str(resources)],
                                     stdout=log, stderr=subprocess.STDOUT, timeout=args.timeout, env=environment)
        report["exit_code"] = process.returncode
        report["native_wall_seconds"] = time.perf_counter() - started
        if process.returncode:
            raise RuntimeError("真实算例原生任务未成功，见 native.log")
        outputs = list((output / "result").glob("result-*.json"))
        if len(outputs) != 1:
            raise RuntimeError("真实算例未返回唯一成果")
        result = json.loads(outputs[0].read_text(encoding="utf-8"))
        checks = []
        for expected in reference["rows"]:
            rows = [row for row in result["rows"] if row["asset_id"] == expected["asset_id"]]
            if not rows:
                raise RuntimeError("真实建筑物量表缺项：" + expected["asset_id"])
            for key in reference["totals"]:
                actual = sum(row[key] for row in rows)
                error = actual - expected[key]
                checks.append({"asset_id": expected["asset_id"], "quantity": key,
                               "actual": actual, "reference": expected[key], "difference": error,
                               "passed": bool(abs(error) <= max(0.001, abs(expected[key]) * 0.0001))})
        for key, expected in reference["totals"].items():
            error = result["totals"][key] - expected
            checks.append({"asset_id": "total", "quantity": key, "actual": result["totals"][key],
                           "reference": expected, "difference": error,
                           "passed": bool(abs(error) <= max(0.001, abs(expected) * 0.0001))})
        valid = all(result["validation"].get(key) is True for key in
                    ("closed_solids", "nonnegative_volumes", "topology_valid", "section_check_passed", "overlap_resolved"))
        report.update(result_path=str(outputs[0]), result_sha256=digest(outputs[0]), checks=checks,
                      totals=result["totals"], validation=result["validation"], performance=result["performance"],
                      passed=valid and result.get("test_only") is True and all(check["passed"] for check in checks))
    except (RuntimeError, subprocess.TimeoutExpired) as error:
        report["error"] = str(error)
        report["native_wall_seconds"] = time.perf_counter() - started
    finally:
        (output / "real-case-acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "seconds": report["native_wall_seconds"],
                      "error": report.get("error")}, ensure_ascii=False), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
