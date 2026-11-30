"""通过生产模板准备 PRD A07/A08/A09 的精确尺寸，并独立核验原生量与公共归属。"""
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
from shapely.geometry import Polygon, box
from 土石方计算.services.construction_templates import apply_test_profile, prepare_assets
from 土石方计算.services.contracts import content_hash, validate_snapshot

VOLUME_KEYS = ("cut_volume", "backfill_volume", "embankment_volume", "fill_volume")
VALIDATION_KEYS = ("closed_solids", "nonnegative_volumes", "topology_valid", "section_check_passed", "overlap_resolved")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def close(actual, expected, message, tolerance=1e-9):
    require(isinstance(actual, (int, float)) and math.isfinite(actual)
            and abs(actual - expected) <= tolerance, f"{message}：{actual!r} / {expected!r}")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def quantity(cut, backfill):
    return dict(zip(VOLUME_KEYS, (cut, backfill, 0., backfill)))


def raw_asset(identifier, section_type, start):
    return {"asset_id": identifier, "name": "PRD 精确尺寸 TEST " + identifier,
            "kind": "open_channel" if section_type.endswith("channel") else "culvert",
            "section_type": section_type, "section": {}, "construction": {}, "enabled": True,
            "alignment": {"plan_points": [{"x": start, "y": 0., "station": start},
                                           {"x": start + 10., "y": 0., "station": start + 10.}],
                          "profile_points": []},
            "original_fields": {"source": "PRD A07 A08 A09 explicit synthetic dimensions"}}


def interval_reference(assets, area=12.):
    """独立以端点分割一维区间，按参与对象集合计算独有和公共槽体积。"""
    intervals = [(asset["asset_id"], float(asset["alignment"]["plan_points"][0]["x"]),
                  float(asset["alignment"]["plan_points"][-1]["x"])) for asset in assets]
    points = sorted({point for _, first, last in intervals for point in (first, last)})
    groups = defaultdict(float)
    for first, last in zip(points, points[1:]):
        middle = (first + last) / 2
        participants = tuple(sorted(identifier for identifier, start, end in intervals if start < middle < end))
        if participants:
            groups["|".join(participants)] += area * (last - first)
    unique = {identifier: groups.get(identifier, 0.) for identifier, _, _ in intervals}
    participating = {identifier: math.fsum(volume for key, volume in groups.items()
                                          if identifier in key.split("|") and len(key.split("|")) > 1)
                     for identifier, _, _ in intervals}
    gross = {identifier: area * (last - first) for identifier, first, last in intervals}
    common = math.fsum(volume for key, volume in groups.items() if "|" in key)
    for identifier in gross:
        close(unique[identifier] + participating[identifier], gross[identifier], "独有加参与公共量应等于毛量")
    return {"group_quantities": {key: quantity(value, 0.) for key, value in sorted(groups.items())},
            "gross_cut_by_asset": gross, "unique_cut_by_asset": unique,
            "participating_common_cut_by_asset": participating, "common_cut_once": common,
            "totals": quantity(math.fsum(groups.values()), 0.)}


def audit_geometry(snapshot, kind):
    """回读生产模板的全部断面，拒绝只改期望量而未形成 PRD 实际尺寸。"""
    records = []
    for asset in snapshot["assets"]:
        sections = asset["geometry_sections"]
        first, last = sections[0], sections[-1]
        close(last["origin"][0] - first["origin"][0], 10., "实际轴线长度")
        close(last["station"] - first["station"], 10., "实际桩距")
        for section in sections:
            require(section["measured"] == [] and section["measured_envelope"] == [], "不得存在另计垫层或基础")
            close(section["trench_floor_z"], 97., "实际槽底")
            require(len(section["excavation"]) == 1, "必须生成唯一竖直施工槽")
            excavation = Polygon(section["excavation"][0]).intersection(box(-100., 90., 100., 100.))
            for actual, expected in zip(excavation.bounds, (-2., 97., 2., 100.)):
                close(actual, expected, "实际挖方断面边界")
            close(excavation.area, 12., "实际挖方断面面积")
            require(section["target_mode"] == "restore_terrain", "必须恢复原地面")
            require(section["target"] == [], "不得额外构造填筑目标")
            require(len(section["permanent"]) == 1, "永久占位必须有唯一外包")
            permanent = Polygon(section["permanent"][0])
            if kind == "a07":
                for actual, expected in zip(permanent.bounds, (-1.5, 97., 1.5, 99.)):
                    close(actual, expected, "暗涵实际外包边界")
                close(permanent.area, 6., "暗涵外包面积，包含空腔")
                require(section["open_air"] == [] and asset["permanent_mode"] == "loft_sections", "暗涵占位模式错误")
            elif kind == "a08":
                close(asset["outer_diameter"], 2., "管外径")
                close(section["origin"][2], 98., "水平管轴高程")
                require(asset["permanent_mode"] == "native_pipe", "圆管必须走原生管外包入口")
                require(len(asset["pipe_axes"]) == 1 and section["open_air"] == [], "必须是水平单管")
                for offset, elevation in section["permanent"][0]:
                    close(math.hypot(offset, elevation - 98.), 1., "显示用管断面半径")
                for point in asset["pipe_axes"][0]:
                    close(point[1], 0., "真实管轴横坐标")
                    close(point[2], 98., "真实管轴高程")
            else:
                close(permanent.area, 12., "无衬砌明渠的永久开敞空间面积")
                require(section["open_air"], "明渠墙顶以上必须继续保留开敞空间")
                close(asset["section"]["wall_thickness"], 0., "竖槽不引入侧墙厚度")
                close(asset["section"]["base_thickness"], 0., "竖槽不引入底板厚度")
        records.append({"asset_id": asset["asset_id"], "section_count": len(sections),
                        "length_m": 10., "trench_width_m": 4., "trench_depth_m": 3.,
                        "trench_section_area_m2": 12., "measured_empty_at_all_sections": True,
                        "permanent_mode": asset["permanent_mode"]})
    return records


def make_case(kind, *, count=1, reverse=False, dense=False):
    settings = {"base_z": 90., "clip_top_z": 110., "section_max_spacing": 2.5 if dense else 5.,
                "arc_segments": 64, "linear_tolerance": .001,
                "volume_absolute_tolerance": .001, "section_relative_tolerance": .005}
    construction = {"excavation_slope_left": 0., "excavation_slope_right": 0.,
                    "bedding_thickness": 0., "bedding_extension": 0., "target_mode": "restore_terrain"}
    profile = {"profile_id": "PRD_" + kind + "_exact_dimensions", "constant_ground_elevation": 100.,
               "cover_depth": 1., "construction": construction}
    if kind == "a07":
        section_type = "rectangular_culvert"
        profile["section"] = {"inner_width": 2.6, "inner_height": 1.6,
                              "wall_thickness": .2, "base_thickness": .2, "roof_thickness": .2}
        construction.update(working_space_left=.5, working_space_right=.5)
    elif kind == "a08":
        section_type = "circular_culvert"
        profile["section"] = {"inner_diameter": 1.6, "wall_thickness": .2, "pipe_count": 1}
        construction.update(working_space_left=1., working_space_right=1.)
    else:
        section_type = "rectangular_channel"
        profile["section"] = {"inner_width": 4., "inner_height": 3., "wall_thickness": 0., "base_thickness": 0.}
        profile["open_invert_depth"] = 3.
        construction.update(working_space_left=0., working_space_right=0.)
    starts = [0.] if count == 1 else [5. * index / (count - 1) for index in range(count)]
    assets = [raw_asset("asset-" + chr(65 + index), section_type, start) for index, start in enumerate(starts)]
    assets = prepare_assets(apply_test_profile(assets, profile=profile), settings)
    if reverse:
        assets.reverse()
    name = kind + (f"_{count}_trenches" if kind == "a09" else "") + ("_reversed" if reverse else "_densified" if dense else "")
    snapshot = {"schema_version": "1.0", "project_id": "prd-exact-native-acceptance", "snapshot_id": name,
                "revisions": {"terrain": 1, "alignment": 1, "section": 1, "construction": 1},
                "coordinate_reference": {"units": "m", "horizontal": "synthetic_local", "vertical": "synthetic_local"},
                "terrain": {"vertices": [[-5., -10., 100.], [20., -10., 100.], [20., 10., 100.], [-5., 10., 100.]],
                            "faces": [[0, 1, 2], [0, 2, 3]], "source": "PRD explicit flat ground TEST"},
                "assets": assets, "settings": settings, "test_only": True}
    snapshot["input_hash"] = content_hash({key: snapshot[key] for key in ("terrain", "assets", "settings", "coordinate_reference")})
    contract = validate_snapshot(snapshot)
    require(contract["valid"], "模板快照未通过合同校验：" + repr(contract))
    dimensions = audit_geometry(snapshot, kind)
    if kind == "a09":
        reference = interval_reference(assets)
        close(reference["totals"]["cut_volume"], 180., "PRD 双槽和三槽并集总量")
    else:
        totals = quantity(120., 60. if kind == "a07" else 120. - 10. * math.pi)
        reference = {"totals": totals, "group_quantities": {assets[0]["asset_id"]: totals}}
    return name, snapshot, {"dimensions": dimensions, "reference": reference,
                            "reference_method": "independent_exact_interval_partition_and_prism_or_analytic_pi_volume"}


def cases():
    entries = [make_case("a07"), make_case("a08")]
    for count in (2, 3):
        baseline = make_case("a09", count=count)
        entries.append(baseline)
        entries.append(make_case("a09", count=count, reverse=True))
        dense = make_case("a09", count=count, dense=True)
        by_id = {asset["asset_id"]: asset for asset in dense[1]["assets"]}
        for asset in baseline[1]["assets"]:
            stations = {section["station"]: section for section in by_id[asset["asset_id"]]["geometry_sections"]}
            require(all(section == stations[section["station"]] for section in asset["geometry_sections"]),
                    "加密改变了已有断面，不再属于分段不变量测试")
        entries.append(dense)
    return entries


def decode(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("gb18030", errors="replace")


def compare_result(result, snapshot, expected, runner_hash):
    comparisons = {}
    for key in VOLUME_KEYS:
        close(result["totals"][key], expected["totals"][key], "全线数量 " + key, .001)
        comparisons[key] = result["totals"][key] - expected["totals"][key]
    require(all(result["validation"].get(key) is True for key in VALIDATION_KEYS), "原生几何/断面校验未全部通过")
    require(result["input_hash"] == snapshot["input_hash"] and result["engine_sha256"] == runner_hash, "结果输入或执行器身份不一致")
    require(result.get("test_only") is True, "PRD 合成验收成果丢失 TEST 标签")
    groups = defaultdict(lambda: defaultdict(list))
    valid_ids = {asset["asset_id"] for asset in snapshot["assets"]}
    for row in result["rows"]:
        participants = row["participants"]
        require(participants and len(set(participants)) == len(participants) and set(participants) <= valid_ids, "参与对象集合错误")
        require(row["validation_status"] == "PASS", "明细行未通过原生复核")
        require(row["asset_id"] == (participants[0] if len(participants) == 1 else "__common__"), "独有/公共单元归属字段错误")
        group = "|".join(sorted(participants))
        for key in VOLUME_KEYS:
            require(math.isfinite(row[key]) and row[key] >= -.000001, "明细数量无效或为负")
            groups[group][key].append(row[key])
    actual_groups = {group: {key: math.fsum(values[key]) for key in VOLUME_KEYS} for group, values in groups.items()}
    require(actual_groups.keys() == expected["group_quantities"].keys(), "独有/公共参与集合与独立区间剖分不符")
    for group, amounts in expected["group_quantities"].items():
        for key in VOLUME_KEYS:
            close(actual_groups[group][key], amounts[key], "归属 " + group + " " + key, .001)
    for key in VOLUME_KEYS:
        close(math.fsum(amounts[key] for amounts in actual_groups.values()), result["totals"][key], "公共量只累计一次 " + key, .001)
    unique = {asset: actual_groups.get(asset, {}).get("cut_volume", 0.) for asset in valid_ids}
    common = math.fsum(amounts["cut_volume"] for group, amounts in actual_groups.items() if "|" in group)
    return {"total_differences": comparisons, "actual_group_quantities": actual_groups,
            "unique_cut_by_asset": unique, "common_cut_once": common,
            "native_validation": result["validation"], "rows": len(result["rows"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare-only", action="store_true")
    mode.add_argument("--run-native", action="store_true")
    parser.add_argument("--runner", default=str(ROOT / "integrations/rhino8/build/QxNativeRunner.exe"))
    parser.add_argument("--rhino-system", default=r"F:\Program Files\Rhino 8\System")
    parser.add_argument("--timeout", type=float, default=120.)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    require(not output.exists() or not any(output.iterdir()), "使用全新空目录，不能复用旧验收文件")
    output.mkdir(parents=True, exist_ok=True)
    entries = cases()
    report = {"test_only": True, "desktop_visual_acceptance": False, "performance_benchmark": False,
              "native_started": False, "prepared": True, "expected_cases": len(entries), "steps": [], "passed": None}
    preparation = []
    for name, snapshot, metadata in entries:
        target = output / name / "snapshot.json"
        save(target, snapshot)
        preparation.append({"case": name, "snapshot_path": str(target), "snapshot_sha256": digest(target), **metadata})
    report["prepared_cases"] = preparation
    save(output / "prd-exact-report.json", report)
    if args.prepare_only:
        print(json.dumps({"prepared": True, "case_count": len(entries), "native_started": False}, ensure_ascii=False))
        return 0
    runtime = output / "_native_bin"
    runtime.mkdir()
    source = Path(args.runner).resolve().parent
    for name in ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp", "plugin-manifest.json"):
        shutil.copy2(source / name, runtime / name)
    binary_hashes = {item.name: digest(item) for item in runtime.iterdir()}
    build = json.loads((runtime / "plugin-manifest.json").read_text(encoding="utf-8"))
    require(build["runner_sha256"] == binary_hashes["QxNativeRunner.exe"]
            and build["plugin_sha256"] == binary_hashes["QxEarthwork.Rhino8.rhp"], "固定二进制与构建清单不符")
    report.update(native_started=True, binary_sha256=binary_hashes)
    runner = runtime / "QxNativeRunner.exe"
    for (name, snapshot, metadata), prepared in zip(entries, preparation):
        record = {"case": name, "snapshot_sha256": prepared["snapshot_sha256"], "passed": False}
        directory = output / name
        started = time.perf_counter()
        environment = dict(os.environ)
        environment.pop("QX_GEOMETRY_DIAGNOSTICS", None)
        try:
            require(all(digest(runtime / name) == value for name, value in binary_hashes.items()), "运行期间二进制发生变化")
            process = subprocess.run([str(runner), args.rhino_system, "calculate", str(directory / "snapshot.json"),
                                      str(directory / "result"), str(output), "prd-exact-document"],
                                     capture_output=True, timeout=args.timeout, env=environment)
            record["exit_code"] = process.returncode
            (directory / "stdout.bin").write_bytes(process.stdout)
            (directory / "stderr.bin").write_bytes(process.stderr)
            log = decode(process.stdout) + decode(process.stderr)
            (directory / "native.log").write_text(log, encoding="utf-8")
            require(process.returncode == 0, "原生执行失败：" + log[-2000:])
            outputs = list((directory / "result").glob("result-*.json"))
            require(len(outputs) == 1, "原生运行须生成唯一结果文件")
            result = json.loads(outputs[0].read_text(encoding="utf-8"))
            model = Path(result["model_path"])
            require(model.is_relative_to(directory / "result") and model.is_file()
                    and digest(model) == result["model_sha256"], "原生模型文件或哈希不一致")
            record.update(compare_result(result, snapshot, metadata["reference"], binary_hashes[runner.name]))
            record.update(passed=True, result_path=str(outputs[0]), result_sha256=digest(outputs[0]), model_sha256=digest(model))
        except subprocess.TimeoutExpired as error:
            record.update(timed_out=True, error="原生计算超时")
            (directory / "native.log").write_text(decode(error.stdout or b"") + decode(error.stderr or b""), encoding="utf-8")
        except (AssertionError, KeyError, ValueError, OSError) as error:
            record["error"] = str(error)
        record["elapsed_seconds"] = time.perf_counter() - started
        report["steps"].append(record)
        report["complete"] = len(report["steps"]) == len(entries)
        report["passed"] = report["complete"] and all(item["passed"] for item in report["steps"])
        save(output / "prd-exact-report.json", report)
        print(json.dumps({"case": name, "passed": record["passed"], "exit_code": record.get("exit_code"),
                          "error": record.get("error", "")[:300]}, ensure_ascii=False), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
