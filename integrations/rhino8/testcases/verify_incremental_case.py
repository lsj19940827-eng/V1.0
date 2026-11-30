"""A-18 原生实测：固定执行器，初算后编辑相交区段，再比较局部与全量成果。"""

from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from generate_synthetic_cases import build_case
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from 土石方计算.services.construction_templates import prepare_assets
from 土石方计算.services.contracts import content_hash
from 土石方计算.services.impact_planner import plan_incremental_recompute


VOLUME_KEYS = ("cut_volume", "backfill_volume", "embankment_volume", "fill_volume")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save_json(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def initial_snapshot():
    snapshot, _reference = build_case("rectangular_channel")
    template = snapshot["assets"][0]
    assets = []
    for identifier, shift in (("a", 0), ("b", 10), ("c", 80)):
        item = deepcopy(template)
        item.update(asset_id=identifier, name="A-18 测试施工段 " + identifier)
        for point in item["alignment"]["plan_points"]:
            point["x"] += shift
            point["station"] += shift
        for point in item["alignment"]["profile_points"]:
            point["station"] += shift
        assets.append(item)
    snapshot["terrain"]["vertices"] = [[-5, -60, 100], [110, -60, 100], [110, 60, 100], [-5, 60, 100]]
    snapshot["settings"]["emit_geometry_manifest"] = True
    snapshot["assets"] = prepare_assets(assets, snapshot["settings"])
    snapshot["project_id"] = "a18-partial-native-acceptance"
    return snapshot


def independent_totals(snapshot):
    """本算例均为平地直线等断面，对各纵向常值区间独立求施工多边形集合。"""
    assets = snapshot["assets"]
    stations = sorted({float(a[field]) for a in assets for field in ("station_start", "station_end")})
    totals = dict.fromkeys(VOLUME_KEYS, 0.)
    for start, end in zip(stations, stations[1:]):
        middle = (start + end) / 2
        selected = [a["geometry_sections"][0] for a in assets if a["station_start"] <= middle <= a["station_end"]]
        if not selected:
            continue
        region = lambda role: unary_union([Polygon(r) for s in selected for r in s.get(role, [])])
        original = region("domain").intersection(box(-1000, 80, 1000, 100))
        excavation = original.intersection(region("excavation"))
        retained = original.difference(excavation)
        target = original.union(region("target"))
        fill = target.difference(region("permanent").union(region("open_air"))).difference(region("measured")).difference(retained)
        amounts = (excavation.area, fill.intersection(excavation).area, fill.difference(excavation).area, fill.area)
        for key, area in zip(VOLUME_KEYS, amounts):
            totals[key] += area * (end - start)
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--rhino-system", default=r"F:\Program Files\Rhino 8\System")
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("A-18 验收必须使用新的空目录")
    output.mkdir(parents=True, exist_ok=True)
    binaries = output / "_native_bin"
    binaries.mkdir()
    for name in ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp", "plugin-manifest.json"):
        shutil.copy2(ROOT / "integrations/rhino8/build" / name, binaries / name)
    runner = binaries / "QxNativeRunner.exe"
    runner_hash = digest(runner)
    manifest = json.loads((binaries / "plugin-manifest.json").read_text(encoding="utf-8-sig"))
    if manifest["runner_sha256"] != runner_hash:
        raise ValueError("执行器与构建清单不一致")
    report = {"test_only": True, "desktop_visual_acceptance": False, "runner_sha256": runner_hash,
              "steps": [], "checks": {}, "passed": False}

    def calculate(name, snapshot, previous=None, force_full=False):
        snapshot = deepcopy(snapshot)
        snapshot["snapshot_id"] = "a18-" + name
        snapshot["input_hash"] = content_hash({key: snapshot[key] for key in ("assets", "terrain", "settings", "coordinate_reference")})
        context, plan = plan_incremental_recompute(snapshot, previous, force_full=force_full)
        if plan["mode"] == "incremental":
            old_path = output / name / "previous-result.json"
            save_json(old_path, previous)
            plan.update(previous_result_path=str(old_path), previous_result_sha256=digest(old_path))
        snapshot.update(reuse_context=context, incremental_plan=plan)
        snapshot_path = output / name / "snapshot.json"
        destination = output / name / "result"
        save_json(snapshot_path, snapshot)
        if digest(runner) != runner_hash:
            raise ValueError("验收期间固定执行器被改变")
        start = time.perf_counter()
        environment = dict(os.environ)
        environment.pop("QX_GEOMETRY_DIAGNOSTICS", None)
        process = subprocess.run([str(runner), args.rhino_system, "calculate", str(snapshot_path), str(destination),
                                  str(output), "a18-document"], capture_output=True, timeout=args.timeout, env=environment)
        (output / name / "native.log").write_bytes(process.stdout + process.stderr)
        record = {"name": name, "exit_code": process.returncode, "elapsed_seconds": time.perf_counter() - start,
                  "snapshot_sha256": digest(snapshot_path), "planned_mode": plan["mode"]}
        report["steps"].append(record)
        if process.returncode != 0:
            raise RuntimeError(name + " 原生计算失败，详见该目录 native.log")
        results = list(destination.glob("result-*.json"))
        if len(results) != 1:
            raise RuntimeError("原生成果文件不是唯一完整结果")
        result = json.loads(results[0].read_text(encoding="utf-8"))
        if result.get("engine_sha256") != runner_hash:
            raise ValueError("结果内核身份不是实际固定运行文件")
        if result.get("test_only") is not True or result["reuse_context"] != context:
            raise ValueError("测试标识或冻结复用上下文不一致")
        if digest(result["model_path"]) != result["model_sha256"]:
            raise ValueError("3DM 成果摘要不符")
        for key in ("closed_solids", "nonnegative_volumes", "topology_valid", "section_check_passed", "overlap_resolved"):
            if result["validation"].get(key) is not True:
                raise ValueError("原生验收项失败：" + key)
        expected = independent_totals(snapshot)
        differences = {key: result["totals"][key] - expected[key] for key in VOLUME_KEYS}
        if any(abs(differences[key]) > max(0.001, abs(expected[key]) * 0.0001) for key in VOLUME_KEYS):
            raise ValueError("A-18 成果与独立分段常值棱柱量不一致")
        record.update(result_path=str(results[0]), result_sha256=digest(results[0]), model_sha256=result["model_sha256"],
                      effective_recompute=result["recompute"], totals=result["totals"], independent_differences=differences)
        print(name + ": PASS " + str(result["recompute"]), flush=True)
        return result

    try:
        baseline = initial_snapshot()
        first = calculate("initial", baseline)
        modified = deepcopy(baseline)
        modified["assets"][0]["section"]["inner_width"] += 0.4
        modified["assets"] = prepare_assets(modified["assets"], modified["settings"])
        incremental = calculate("incremental", modified, first)
        if incremental["recompute"]["mode"] != "incremental":
            raise ValueError("本验收必须实际执行局部复用，不能用全算退回代替通过")
        assert incremental["recompute"]["affected_asset_ids"] == ["a", "b"]
        assert incremental["recompute"]["reused_asset_ids"] == ["c"]
        full = calculate("full_comparison", modified, first, force_full=True)
        by_id = lambda result: {row["segment_id"]: row for row in result["rows"]}
        partial_rows, full_rows = by_id(incremental), by_id(full)
        assert partial_rows.keys() == full_rows.keys()
        for identifier, row in partial_rows.items():
            expected = full_rows[identifier]
            assert row["asset_id"] == expected["asset_id"]
            assert sorted(row["participants"]) == sorted(expected["participants"])
            for key in VOLUME_KEYS:
                assert abs(row[key] - expected[key]) <= max(0.001, abs(expected[key]) * 0.0001)
        roles = lambda result: Counter((o["role"], o["asset_id"], o["segment_id"], o["participants"])
                                        for o in result["geometry_manifest"])
        assert roles(incremental) == roles(full)
        kept = lambda result: {o["object_id"]: o for o in result["geometry_manifest"] if o["asset_id"] == "c"}
        old_objects, new_objects = kept(first), kept(incremental)
        assert len(old_objects) == len(new_objects) > 0
        assert not old_objects.keys() & new_objects.keys()
        for obj in new_objects.values():
            origin = old_objects[obj["reused_from_object"]]
            assert obj["geometry_crc"] == origin["geometry_crc"]
            assert (obj["role"], obj["segment_id"], obj["participants"]) == (origin["role"], origin["segment_id"], origin["participants"])
        for obj in incremental["geometry_manifest"]:
            assert obj["input_hash"] == incremental["input_hash"] and obj["result_id"] == incremental["result_id"]
        report["checks"] = {"overlap_neighbor_recomputed": True, "distant_asset_reused": True,
                            "all_rows_and_participants_equal_full": True, "all_volume_categories_equal_full": True,
                            "saved_3dm_role_counts_equal_full": True, "unchanged_geometry_crc_preserved": True,
                            "all_reused_objects_have_new_ids": True, "current_result_input_identity_stamped": True}
        report["passed"] = True
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        save_json(output / "a18-acceptance.json", report)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
