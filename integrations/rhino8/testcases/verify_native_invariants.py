"""A06/A09/A17 有限原生不变量验收；使用既有冻结执行器，保留输入与失败记录。"""

from __future__ import annotations

import argparse
from collections import defaultdict
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from 土石方计算.services.construction_templates import prepare_assets
from 土石方计算.services.contracts import content_hash, validate_snapshot


VOLUME_KEYS = ("cut_volume", "backfill_volume", "embankment_volume", "fill_volume")
VALIDATION_KEYS = ("closed_solids", "nonnegative_volumes", "topology_valid",
                   "section_check_passed", "overlap_resolved")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def decode(raw):
    # Rhino 启动后可能恢复 Windows 控制台编码，同时保留原始字节供复核。
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def ownership(result):
    groups = defaultdict(lambda: dict.fromkeys(VOLUME_KEYS, 0.0))
    for row in result["rows"]:
        key = "|".join(sorted(set(row["participants"])))
        for role in VOLUME_KEYS:
            groups[key][role] += row[role]
    return dict(sorted(groups.items()))


def compare_volumes(actual, expected):
    differences = {key: actual[key] - expected[key] for key in VOLUME_KEYS}
    passed = all(math.isfinite(actual[key]) and
                 abs(differences[key]) <= max(0.001, abs(expected[key]) * 1e-7)
                 for key in VOLUME_KEYS)
    return {"passed": passed, "differences": differences}


def variants(originals):
    result = []
    for count in (2, 3):
        case = f"partial_overlap_{count}_channels"
        reverse = deepcopy(originals[case])
        reverse["assets"].reverse()
        result.append((f"a09_{count}_channels_reversed", case, reverse, False,
                       {"change": "reverse_asset_order"}))
        dense = deepcopy(originals[case])
        dense["settings"]["section_max_spacing"] = 2.5
        dense["assets"] = prepare_assets(dense["assets"], dense["settings"])
        for before, after in zip(originals[case]["assets"], dense["assets"]):
            # 本例为等断面直线；原断面逐字段不变，新增断面才构成加密。
            by_station = {section["station"]: section for section in after["geometry_sections"]}
            for section in before["geometry_sections"]:
                if section != by_station[section["station"]]:
                    raise ValueError("分段加密改变既有断面，不能作为不变量输入")
        result.append((f"a09_{count}_channels_densified", case, dense, False,
                       {"change": "section_spacing_5m_to_2.5m"}))
    for case in ("rectangular_channel", "cross_slope_channel"):
        lower = deepcopy(originals[case])
        old_z = lower["settings"]["base_z"]
        new_z = old_z - 20.0
        lower["settings"]["base_z"] = new_z
        # 仅下移辅助底面，保持原施工范围的水平宽度和全部计量断面。
        for asset in lower["assets"]:
            for section in asset["geometry_sections"]:
                for ring in section["domain"]:
                    for point in ring:
                        if abs(point[1] - old_z) < 1e-12:
                            point[1] = new_z
        result.append(("a17_" + case + "_lower_base", case, lower, False,
                       {"change": "auxiliary_base_down_20m", "old_base_z": old_z,
                        "new_base_z": new_z, "horizontal_domain_unchanged": True}))
    outside = deepcopy(originals["rectangular_channel"])
    for point in outside["terrain"]["vertices"]:
        if point[0] > 10.0:
            point[0] = 10.0
    outside["terrain"]["source"] = "A06 valid flat TIN ends at x=10; construction continues to x=20"
    result.append(("a06_outside_terrain", "rectangular_channel", outside, True,
                   {"change": "terrain_x_max_25_to_10", "expected_error": "TERRAIN_MISSING"}))
    hole = deepcopy(originals["rectangular_channel"])
    xs, ys = (-5.0, 8.0, 12.0, 25.0), (-60.0, -2.0, 2.0, 60.0)
    points = [[x, y, 100.0] for y in ys for x in xs]
    faces = []
    for j in range(3):
        for i in range(3):
            if (i, j) == (1, 1):
                continue
            a, b, c, d = j * 4 + i, j * 4 + i + 1, (j + 1) * 4 + i + 1, (j + 1) * 4 + i
            faces.extend(([a, b, c], [a, c, d]))
    hole["terrain"] = {"vertices": points, "faces": faces,
                       "source": "A06 flat TIN with open hole x=[8,12], y=[-2,2]"}
    result.append(("a06_terrain_hole", "rectangular_channel", hole, True,
                   {"change": "remove_4m_by_4m_terrain_patch_inside_construction",
                    "expected_error": "TERRAIN_MISSING", "hole_area_m2": 16.0}))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--rhino-system", default=r"F:\Program Files\Rhino 8\System")
    parser.add_argument("--timeout", type=float, default=180.0)
    args = parser.parse_args()
    output, baseline = Path(args.output).resolve(), Path(args.baseline).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("不变量验收必须使用新的空目录，原始资料不覆盖")
    output.mkdir(parents=True, exist_ok=True)
    binaries = output / "_native_bin"
    binaries.mkdir()
    for name in ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp", "plugin-manifest.json"):
        shutil.copy2(baseline / "_native_bin" / name, binaries / name)
    runner = binaries / "QxNativeRunner.exe"
    binary_hashes = {path.name: digest(path) for path in binaries.iterdir()}
    manifest = read_json(binaries / "plugin-manifest.json")
    if manifest["runner_sha256"] != binary_hashes[runner.name] or manifest["plugin_sha256"] != binary_hashes["QxEarthwork.Rhino8.rhp"]:
        raise ValueError("冻结二进制与构建清单不一致")
    baseline_report = read_json(baseline / "acceptance-report.json")
    if baseline_report["runner_sha256"] != binary_hashes[runner.name]:
        raise ValueError("基准验收并非当前冻结执行器")
    baseline_records = {row["case"]: row for row in baseline_report["cases"]}
    originals, references = {}, {}
    for case in ("partial_overlap_2_channels", "partial_overlap_3_channels", "rectangular_channel", "cross_slope_channel"):
        path = Path(__file__).resolve().parent / (case + ".json")
        record = baseline_records[case]
        if not record["passed"] or digest(path) != record["snapshot_sha256"]:
            raise ValueError("基准案例未通过或输入已变化：" + case)
        originals[case] = read_json(path)
        references[case] = read_json(record["result_path"])
    report = {"test_only": True, "desktop_visual_acceptance": False,
              "scope": "two/three straight constant-section overlap cases; two lower-base cases; two terrain rejection cases",
              "baseline_report": str(baseline / "acceptance-report.json"),
              "baseline_report_sha256": digest(baseline / "acceptance-report.json"),
              "binary_sha256": binary_hashes, "steps": [], "passed": False}
    for name, base_case, snapshot, expected_failure, changes in variants(originals):
        snapshot["snapshot_id"] = name
        snapshot["input_hash"] = content_hash({key: snapshot[key] for key in ("terrain", "assets", "settings", "coordinate_reference")})
        validation = validate_snapshot(snapshot)
        if not validation["valid"]:
            raise ValueError("测试快照无效：" + repr(validation))
        path, destination = output / name / "snapshot.json", output / name / "result"
        save_json(path, snapshot)
        if any(digest(binaries / filename) != value for filename, value in binary_hashes.items()):
            raise ValueError("验收期间固定二进制发生变化")
        record = {"name": name, "baseline_case": base_case, "changes": changes,
                  "snapshot_path": str(path), "snapshot_sha256": digest(path),
                  "input_hash": snapshot["input_hash"], "expected_failure": expected_failure,
                  "baseline_snapshot_sha256": baseline_records[base_case]["snapshot_sha256"],
                  "baseline_result_sha256": digest(baseline_records[base_case]["result_path"]),
                  "section_counts": {a["asset_id"]: len(a["geometry_sections"]) for a in snapshot["assets"]}}
        started = time.perf_counter()
        environment = dict(os.environ)
        environment.pop("QX_GEOMETRY_DIAGNOSTICS", None)
        try:
            process = subprocess.run([str(runner), args.rhino_system, "calculate", str(path), str(destination),
                                      str(output), "native-invariants-document"], capture_output=True,
                                     timeout=args.timeout, env=environment)
            record["exit_code"] = process.returncode
            (path.parent / "stdout.bin").write_bytes(process.stdout)
            (path.parent / "stderr.bin").write_bytes(process.stderr)
            native_log = decode(process.stdout) + decode(process.stderr)
            (path.parent / "native.log").write_text(native_log, encoding="utf-8")
            result_paths = list(destination.glob("result-*.json"))
            model_paths = list(destination.glob("earthwork-*.3dm"))
            record.update(result_file_count=len(result_paths), model_file_count=len(model_paths))
            if expected_failure:
                record.update(error=native_log[-2400:],
                              no_result_or_model=not result_paths and not model_paths,
                              passed=process.returncode != 0 and "TERRAIN_MISSING" in native_log
                                     and not result_paths and not model_paths)
            elif process.returncode == 0 and len(result_paths) == 1:
                result = read_json(result_paths[0])
                totals = compare_volumes(result["totals"], references[base_case]["totals"])
                groups, baseline_groups = ownership(result), ownership(references[base_case])
                group_checks = {key: compare_volumes(groups[key], baseline_groups[key])
                                for key in groups.keys() & baseline_groups.keys()}
                groups_passed = groups.keys() == baseline_groups.keys() and all(check["passed"] for check in group_checks.values())
                native_valid = all(result["validation"].get(key) is True for key in VALIDATION_KEYS)
                identity_valid = result["input_hash"] == snapshot["input_hash"] and result["engine_sha256"] == binary_hashes[runner.name]
                model_valid = len(model_paths) == 1 and digest(model_paths[0]) == result["model_sha256"]
                record.update(totals=result["totals"], total_comparison=totals,
                              ownership=groups, baseline_ownership=baseline_groups,
                              ownership_comparison=group_checks, ownership_passed=groups_passed,
                              native_validation=result["validation"], identity_passed=identity_valid,
                              model_hash_passed=model_valid, row_count=len(result["rows"]),
                              baseline_row_count=len(references[base_case]["rows"]),
                              result_path=str(result_paths[0]), result_sha256=digest(result_paths[0]),
                              passed=totals["passed"] and groups_passed and native_valid and identity_valid and model_valid)
            else:
                record.update(passed=False, error=native_log[-2400:])
        except subprocess.TimeoutExpired as error:
            record.update(passed=False, timed_out=True, error="Native process timed out")
            (path.parent / "native.log").write_text(decode(error.stdout or b"") + decode(error.stderr or b""), encoding="utf-8")
        record["elapsed_seconds"] = time.perf_counter() - started
        report["steps"].append(record)
        report["passed"] = all(step["passed"] for step in report["steps"])
        save_json(output / "invariants-report.json", report)
        print(json.dumps({"name": name, "passed": record["passed"], "exit_code": record.get("exit_code"),
                          "seconds": round(record["elapsed_seconds"], 3),
                          "error": record.get("error", "")[:300]}, ensure_ascii=False), flush=True)
    report["complete"] = len(report["steps"]) == 8
    report["passed"] = report["complete"] and all(step["passed"] for step in report["steps"])
    save_json(output / "invariants-report.json", report)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
