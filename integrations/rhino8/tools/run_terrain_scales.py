"""依次运行真实 Rhino 点云建网，保存逐级原生终态与耗时。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(manifest, probe, runtime, destination):
    parts = json.loads(manifest.read_text(encoding="utf-8"))["parts"]
    destination.mkdir(parents=True, exist_ok=True)
    plugin = probe.with_name("QxEarthwork.Rhino8.rhp")
    summary = {"plugin_path": str(plugin), "plugin_sha256": digest(plugin),
               "probe_sha256": digest(probe), "method": "meshpatch_points",
               "per_trial_timeout_seconds": 180, "results": []}
    environment = dict(os.environ, QX_TERRAIN_TIMING="1")
    for number, part in enumerate(parts, 1):
        for group, field in (("gcd_only", "gcd_only_path"), ("combined", "native_path")):
            case = destination / f"{number:02d}_{part['side_m']:g}m_{group}"
            case.mkdir()
            source = Path(part[field])
            result = {"side_m": part["side_m"], "group": group,
                      "source_point_count": part["gcd_count"] if group == "gcd_only" else part["point_count"],
                      "source_path": str(source), "source_sha256": digest(source), "output": str(case)}
            print(f"CASE_STARTED {result['side_m']:g}m {group} {result['source_point_count']}points", flush=True)
            (destination / "running-case.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
            started = time.monotonic()
            with (case / "native.log").open("w", encoding="utf-8") as log:
                process = subprocess.Popen([str(probe), runtime, str(plugin), str(source), str(case), "gcd_max", "meshpatch_points"],
                    stdout=log, stderr=subprocess.STDOUT, env=environment,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                try:
                    result["exit_code"] = process.wait(timeout=summary["per_trial_timeout_seconds"])
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    result["diagnostic_timeout"] = True
            result["wall_seconds"] = time.monotonic() - started
            report = case / "terrain-native-report.json"
            if report.is_file():
                result["native_report"] = json.loads(report.read_text(encoding="utf-8-sig"))
                result["passed"] = result["exit_code"] == 0 and result["native_report"].get("passed") is True
            else:
                result["passed"] = False
            summary["results"].append(result)
            (destination / "scale-comparison.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            native = result.get("native_report", {})
            print(f"CASE_TERMINAL {result['side_m']:g}m {group} passed={result['passed']} "
                  f"vertices={native.get('vertex_count')} faces={native.get('face_count')} "
                  f"mesh_seconds={native.get('meshing_seconds')} wall_seconds={result['wall_seconds']:.3f}", flush=True)
    (destination / "running-case.json").unlink()
    print("SCALE_MATRIX_COMPLETED", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("probe", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--runtime", default=r"F:\Program Files\Rhino 8\System")
    args = parser.parse_args()
    run(args.manifest, args.probe, args.runtime, args.destination)
