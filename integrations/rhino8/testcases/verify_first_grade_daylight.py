# -*- coding: utf-8 -*-
"""A10 独立补充：有限第一级坡在到达平台前遇地面，不修改原案例或默认矩阵。"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from 土石方计算.services.construction_templates import prepare_assets
from 土石方计算.services.contracts import content_hash, validate_snapshot


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def prepare():
    source = Path(__file__).with_name("staged_asymmetric_cut.json")
    snapshot = read(source)
    asset = snapshot["assets"][0]
    asset["construction"]["excavation_stages_left"][0]["height"] = 4.0
    asset["test_overrides"]["construction"]["excavation_stages_left"][0]["height"] = 4.0
    asset["name"] = "TEST A10：有限一级坡提前遇地面"
    asset["geometry_sections"] = []
    snapshot["assets"] = prepare_assets(snapshot["assets"], snapshot["settings"])
    snapshot["snapshot_id"] = "a10_first_finite_grade_daylight"
    snapshot["input_hash"] = content_hash({key: snapshot[key] for key in
        ("terrain", "assets", "settings", "coordinate_reference")})
    validation = validate_snapshot(snapshot)
    if not validation["valid"]:
        raise ValueError("生产模板输入准备失败：" + repr(validation))

    # 独立手算只读物理尺寸，未从生成多边形或生产布尔结果求参考体积。
    asset = snapshot["assets"][0]
    section, construction = asset["section"], asset["construction"]
    ground_heights = {v[2] for v in snapshot["terrain"]["vertices"]}
    profile_heights = {point["elevation"] for point in asset["alignment"]["profile_points"]}
    if len(ground_heights) != 1 or len(profile_heights) != 1:
        raise ValueError("本补充参考仅适用于平地、水平直线等断面")
    ground, invert = next(iter(ground_heights)), next(iter(profile_heights))
    plan = asset["alignment"]["plan_points"]
    if (len(plan) != 2 or asset["alignment"].get("curves_require_resolution")
            or construction["target_mode"] != "restore_terrain"
            or construction.get("excavation_stages_right")):
        raise ValueError("本补充仅验水平直线、左分级右单坡及恢复原地面")
    length = math.hypot(plan[-1]["x"]-plan[0]["x"], plan[-1]["y"]-plan[0]["y"])
    if not math.isclose(plan[-1]["station"]-plan[0]["station"], length, rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError("连续桩号差必须等于直线实体长度")
    outer_width = section["inner_width"] + 2*section["wall_thickness"]
    outer_height = section["inner_height"] + section["base_thickness"] + section["roof_thickness"]
    bedding, extension = construction["bedding_thickness"], construction["bedding_extension"]
    floor = invert-section["base_thickness"]-bedding
    left = -outer_width/2-extension-construction["working_space_left"]
    right = outer_width/2+extension+construction["working_space_right"]
    depth = ground-floor
    first = construction["excavation_stages_left"][0]
    left_slope, right_slope = first["slope"], construction["excavation_slope_right"]
    if not (0 < depth < first["height"] and invert+section["inner_height"]+section["roof_thickness"] < ground):
        raise ValueError("地面必须先于有限一级坡顶，且完整结构埋于槽内")
    area = (right-left)*depth + (left_slope+right_slope)*depth**2/2
    permanent = outer_width*outer_height*length
    material = (outer_width+2*extension)*bedding*length
    cut = area*length
    reference = {"method": "independent_first_grade_trapezoid_area_times_straight_length_minus_rectangular_occupancies",
        "length_m": length, "ground_z_m": ground, "floor_z_m": floor, "depth_m": depth,
        "first_grade_height_m": first["height"], "first_grade_top_z_m": floor+first["height"],
        "berm_above_ground_m": first["height"]-depth,
        "daylight_offsets_m": [left-left_slope*depth, right+right_slope*depth],
        "cut_section_area_m2": area, "complete_structure_volume_m3": permanent, "material_volume_m3": material,
        "expected_totals": {"cut_volume": cut, "backfill_volume": cut-permanent-material,
                            "embankment_volume": 0.0, "fill_volume": cut-permanent-material}}
    return snapshot, reference


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--binary-dir")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--rhino-system", default=r"F:\Program Files\Rhino 8\System")
    args = parser.parse_args()
    if not args.prepare_only and not args.binary_dir:
        parser.error("执行原生验收时必须指定 --binary-dir")
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    protected = [Path(__file__).with_name(name) for name in ("staged_asymmetric_cut.json", "manifest.json")]
    protected_before = {str(path): digest(path) for path in protected}
    snapshot, reference = prepare()
    save(output / "snapshot.json", snapshot)
    report = {"test_only": True, "desktop_visual_acceptance": False, "performance_benchmark": False,
        "default_matrix_modified": False, "source_input_modified": False,
        "changed_physical_parameter": "excavation_stages_left[0].height: 1 m -> 4 m",
        "reference": reference, "snapshot_sha256": digest(output / "snapshot.json"),
        "protected_files_before": protected_before, "native_executed": False, "passed": None}
    try:
        if not args.prepare_only:
            binaries = output / "_native_bin"
            binaries.mkdir()
            source = Path(args.binary_dir).resolve()
            files = ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp", "plugin-manifest.json")
            before = {name: digest(source / name) for name in files}
            for name in files:
                shutil.copy2(source / name, binaries / name)
            manifest = read(binaries / "plugin-manifest.json")
            if (before != {name: digest(binaries / name) for name in files}
                    or manifest["runner_sha256"] != before["QxNativeRunner.exe"]
                    or manifest["plugin_sha256"] != before["QxEarthwork.Rhino8.rhp"]):
                raise ValueError("冻结二进制与清单不符")
            report["binary_sha256"] = before
            destination = output / "result"
            process = subprocess.run([str(binaries / "QxNativeRunner.exe"), args.rhino_system, "calculate",
                str(output / "snapshot.json"), str(destination), str(output), "a10-first-grade-document"],
                capture_output=True, timeout=120)
            (output / "stdout.bin").write_bytes(process.stdout)
            (output / "stderr.bin").write_bytes(process.stderr)
            (output / "native.log").write_text(process.stdout.decode("utf-8", errors="replace")
                + process.stderr.decode("utf-8", errors="replace"), encoding="utf-8")
            paths = list(destination.glob("result-*.json"))
            models = list(destination.glob("earthwork-*.3dm"))
            result = read(paths[0]) if process.returncode == 0 and len(paths) == 1 else {}
            expected = reference["expected_totals"]
            comparisons = {key: {"expected": value, "actual": result.get("totals", {}).get(key),
                "passed": key in result.get("totals", {}) and abs(result["totals"][key]-value)
                <= max(0.001, 0.0001*abs(value))} for key, value in expected.items()}
            flags = ("closed_solids", "nonnegative_volumes", "topology_valid", "section_check_passed", "overlap_resolved")
            row_references = all(row.get("validation_status") == "PASS" and
                row.get("reference_method") == "native_parallel_solid_sections_adaptive_gauss2" and
                all(abs(row["ref_"+key]-expected[key]*(row["station_end"]-row["station_start"])/reference["length_m"])
                    <= max(0.001, 0.0001*abs(row["ref_"+key])) for key in expected) for row in result.get("rows", []))
            unchanged = before == {name: digest(binaries / name) for name in files} == {name: digest(source / name) for name in files}
            report.update(native_executed=True, exit_code=process.returncode, result_count=len(paths), model_count=len(models),
                result_path=str(paths[0]) if paths else None, actual_totals=result.get("totals"), comparisons=comparisons,
                native_validation=result.get("validation"), section_references_match_analytic=row_references,
                binary_unchanged=unchanged)
            report["passed"] = (process.returncode == 0 and len(paths) == len(models) == 1 and bool(result.get("rows"))
                and result.get("engine_sha256") == before["QxNativeRunner.exe"] and result.get("units") == "m"
                and all(item["passed"] for item in comparisons.values()) and row_references and unchanged
                and all(result.get("validation", {}).get(key) is True for key in flags))
    except Exception as error:
        report.update(passed=False, error=str(error))
    finally:
        report["protected_files_after"] = {str(path): digest(path) for path in protected}
        report["protected_files_unchanged"] = report["protected_files_after"] == protected_before
        if not report["protected_files_unchanged"]:
            report["passed"] = False
        save(output / "first-grade-report.json", report)
    print(json.dumps({"native_executed": report["native_executed"], "passed": report["passed"],
        "report": str(output / "first-grade-report.json")}, ensure_ascii=False))
    return 0 if report["passed"] is True or (args.prepare_only and report["passed"] is None) else 1


if __name__ == "__main__":
    sys.exit(main())
