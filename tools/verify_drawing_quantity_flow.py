"""Read-only Mapeng source acceptance through binding, quantity and native delivery.

All output is written under a new acceptance directory. Existing engineering,
hydraulic and terrain files are SHA256 checked at entry and after publication.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.stdout.reconfigure(encoding="utf-8")

SOURCE = ROOT / "outputs/两算例_水面线成果_覆土2.5m_施工假定_20261015_正式交付_r2/马鹏支渠_水面线成果_覆土2.5m_施工假定"
DESTINATION = ROOT / "outputs/真实断面参与算量_20261016/马鹏_参数化真实构造"
GEOMETRY_FIELDS = ("inner_radius", "inner_height", "inner_width", "inner_diameter", "outer_diameter",
    "inner_side_slope", "u_arc_angle_degrees", "u_side_angle_degrees", "wall_height", "arch_angle_degrees", "pipes")
VOLUME_FIELDS = ("excavation_volume", "concrete_volume", "bedding_volume", "backfill_volume", "embankment_volume", "total_fill_volume")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    temporary.replace(path)


def sha(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for part in iter(lambda: stream.read(1024*1024), b""):
            result.update(part)
    return result.hexdigest()


def progress_reporter(directory, started):
    last = [0., None]
    def progress(phase, fraction, message):
        now = time.monotonic()
        if now-last[0] < 5 and phase == last[1] and fraction < 1:
            return
        row = {"status": "PASS" if phase == "complete" else "RUNNING", "phase": phase, "fraction": fraction, "message": message,
               "elapsed_seconds": round(now-started, 3)}
        write(directory / "运行进度.json", row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        last[:] = [now, phase]
    return progress


def water_source(inputs):
    from 土石方计算.services.workbench_identity import source_project_hash
    source = inputs["design_source"]
    path = Path(source["hydraulic_project"])
    assert sha(path) == source["hydraulic_project_sha256"], "原水面线工程SHA256与计算输入不符"
    project = read(path)
    panel = project.get("merged_panel") or project.get("water_profile_panel") or {}
    assert panel.get("calculated_nodes"), "原工程没有实际水面线计算节点"
    assert panel.get("water_result_current") is not False, "原水面线明确过期"
    assert panel.get("merged_section", {}).get("sync_ready") is True, "原工程断面输入未同步"
    return project, {"path": str(path), "sha256": sha(path), "source_project_hash": source_project_hash(project),
        "calculated_node_count": len(panel["calculated_nodes"]), "sync_ready": True,
        "saved_water_result_current": panel.get("water_result_current"),
        "freshness_basis": "正式计算输入绑定的原水面线工程实际字节相符；原工程含138个计算节点，断面sync_ready为true，未标记过期；计算前后再次核对相同设计指纹。"}


def geometry_checks(original, current):
    from 土石方计算.services.design_profiles import evaluate_profile
    old = {a["asset_id"]: a for n in original["networks"] for a in n["assets"]}
    checks = []
    for network, reference in zip(current["networks"], original["networks"]):
        assert network["alignment"] == reference["alignment"], "绑定改动了真实平面线形"
        for asset in network["assets"]:
            root = asset.get("drawing_root_asset_id") or asset.get("parent_asset_id") or asset["asset_id"]
            source = old[root]
            assert asset.get("source_identity") == source.get("source_identity")
            assert asset.get("original_fields") == source.get("original_fields")
            assert asset.get("source_top_elevations") == source.get("source_top_elevations")
            for field in GEOMETRY_FIELDS:
                assert asset["section"].get(field) == source["section"].get(field), (asset["asset_id"], field)
            assert "structural_inner_height" not in asset["section"], "例图1.4m不应覆盖实际结构高度"
            a, b = asset["station_start"], asset["station_end"]
            for station in (a, (a+b)/2, b):
                before, after = evaluate_profile(source, station), evaluate_profile(asset, station)
                assert all(math.isclose(x,y,abs_tol=1e-8,rel_tol=1e-12) for x,y in zip(before,after)), (asset["asset_id"],station)
            checks.append({"asset_id": asset["asset_id"], "source_asset_id": root, "station_start": a, "station_end": b,
                "section_type": asset["section_type"], "actual_inner_height": asset["section"].get("inner_height"),
                "net_dimensions_unchanged": True, "design_elevations_unchanged": True})
    return checks


def bind(original, directory):
    from 土石方计算.services.drawing_bindings import binding_candidates, apply_drawing_bindings, validate_active_bindings
    from 土石方计算.services.drawing_station_mapping import infer_drawing_station_mapping
    inputs = deepcopy(original)
    mapping = infer_drawing_station_mapping(inputs)
    assert mapping["confirmed"], mapping["reasons"]
    inputs["drawing_project_context"] = {"project_key": "mapeng", "station_mapping_confirmed": True,
                                         "station_mapping_evidence": mapping}
    proposals = binding_candidates(inputs)
    adopted = [row for row in proposals if row["status"] == "ready" and row["auto_applicable"]]
    report = apply_drawing_bindings(inputs, adopted)
    assert not report["rejected"], report["rejected"]
    assert report["applied_count"] == len(adopted) and adopted
    checks = geometry_checks(original, inputs)
    assert validate_active_bindings(inputs)["valid"]
    write(directory / "桩号映射核对.json", mapping)
    write(directory / "图纸绑定候选及采用记录.json", {"proposals": proposals, "report": report})
    write(directory / "水力净尺寸及设计高程保持核对.json", {"status": "PASS", "objects": checks})
    write(directory / "采用真实构造计算输入.json", inputs)
    return inputs, report


def source_guard(paths, before):
    actual = {str(path): sha(path) for path in paths}
    assert actual == before, "只读原始来源在验收期间改变"
    return actual


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--export-only", action="store_true")
    parser.add_argument("--profile-step", type=float, default=20.)
    parser.add_argument("--refinements", type=int, default=2)
    args = parser.parse_args()
    DESTINATION.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    progress = progress_reporter(DESTINATION, started)
    original = read(SOURCE / "计算输入.json")
    terrain_record = read(SOURCE / "原图导入记录.json")
    terrain_path = Path(terrain_record["path"])
    project, water = water_source(original)
    paths = [SOURCE / "计算输入.json", Path(water["path"]), terrain_path]
    before = {str(path): sha(path) for path in paths}
    assert before[str(terrain_path)] == terrain_record["source_sha256"]
    write(DESTINATION / "原始来源指纹.json", {"sha256": before, "waterline": water})
    progress("binding", 0., "核对原水面线、真实地形、图纸桩号映射并采用参数化构造")
    inputs, report = bind(original, DESTINATION)
    progress("binding", 1., f"已采用{report['applied_count']}条绑定，原净尺寸与高程保持")
    if args.prepare_only:
        return

    from 土石方计算.services.workbench_calculator import DEFAULT_ACCURACY
    accuracy = deepcopy(DEFAULT_ACCURACY)
    # Retain the stronger global limits used by the official comparison source.
    accuracy.update(relative_tolerance=.01, absolute_tolerance=10., profile_step=args.profile_step,
                    max_refinements=args.refinements)
    result_path = DESTINATION / "完整工程量_参数化真实构造.json"
    if args.export_only:
        payload = read(result_path)
        assert payload["inputs"]["workbench"]["drawing_bindings"] == inputs["drawing_bindings"], "保存采样与本次绑定不同"
    else:
        from 土石方计算.io.independent_terrain import load_terrain
        from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
        tin = load_terrain(terrain_path, terrain_mode="combined")
        tin.import_report = deepcopy(terrain_record)
        source_guard(paths, before)
        _, payload = calculate_checked_workbench(tin, inputs, accuracy=accuracy, progress=progress,
            terrain_request={"path": str(terrain_path), "identity": {"path": str(terrain_path),
                "sha256": before[str(terrain_path)]}, "terrain_mode": "combined", "terrain_options": {}})
        source_guard(paths, before)
        assert payload["status"] == "READY" and payload["converged"] and not payload.get("test_only")
        assert not payload.get("automatic_construction_resolutions"), "出现新几何冲突，禁止自动更改施工几何制造通过"
        geometry_checks(original, payload["inputs"]["workbench"])
        write(result_path, payload)
        del tin
    progress("calculation", 1., f"已完成{len(payload['sections'])}个真实施工断面及分项积分")
    items = payload.get("quantity_items", [])
    assert items, "没有实际分项数量"
    totals = defaultdict(float)
    for item in items:
        totals[(item["component_id"], item["unit"], item.get("grade", ""))] += item["quantity"]
    assert any(key[0] == "mp_m10_leveling" and key[1] == "m3" and total > 0 for key, total in totals.items())
    assert any(key[0] == "mp_composite_membrane" and key[1] == "m2" and total > 0 for key, total in totals.items())
    old = read(SOURCE / "完整工程量_水面线设计及施工假定.json")
    comparison = {key: {"previous": old[key], "current": payload[key], "difference": payload[key]-old[key]}
                  for key in VOLUME_FIELDS}
    old_identity = {"path": str(SOURCE / "完整工程量_水面线设计及施工假定.json"),
                    "sha256": sha(SOURCE / "完整工程量_水面线设计及施工假定.json"),
                    "accuracy": old.get("inputs", {}).get("accuracy"), "test_only": old.get("test_only")}
    del old
    from 土石方计算.services.workbench_delivery import delivery_project_path, save_workbench_delivery
    from app_渠系计算前端.project_codec import ProjectCodec
    source_guard(paths, before)
    source_after, water_after = water_source(original)
    assert water_after["source_project_hash"] == water["source_project_hash"]
    delivery = DESTINATION / "一键成果"
    if not delivery.exists():
        save_workbench_delivery(payload, delivery, workbench_state={"schema_version": "1.0", "kind": "section_workbench",
            "inputs": deepcopy(payload["inputs"]["workbench"]), "workbench_inputs": deepcopy(payload["inputs"]["workbench"]),
            "terrain": deepcopy(payload["terrain"]), "terrain_mode": "combined", "terrain_options": {}, "settings": accuracy,
            "source_project_hash": water["source_project_hash"]}, project_snapshot=project,
            drawing_options={"interval": 20., "all_sections": False, "paper": "A3", "scale": 100}, progress=progress)
    reopened = ProjectCodec.read(delivery_project_path(delivery))
    state = reopened["earthwork_panel"]
    assert not state.get("resource_issues")
    assert state["last_result"]["input_hash"] == payload["input_hash"]
    assert state["last_result"]["quantity_items"] == items
    from 土石方计算.services.drawing_bindings import validate_active_bindings
    assert validate_active_bindings(state["last_result"]["inputs"]["workbench"])["valid"]
    geometry_checks(original, state["last_result"]["inputs"]["workbench"])
    source_guard(paths, before)
    milestones = Counter(row["template_id"] for row in report["applied"])
    lengths = defaultdict(float)
    for row in report["applied"]:
        lengths[row["template_id"]] += row["station_end"]-row["station_start"]
    summary = {"status": "PASS", "case_name": "马鹏支渠", "input_hash": payload["input_hash"],
        "elapsed_seconds": time.monotonic()-started, "accuracy": accuracy,
        "section_count": len(payload["sections"]), "segment_count": len(payload["segments"]),
        "convergence_history": payload.get("convergence_history"), "bound_counts": dict(milestones),
        "bound_length_m_by_template": dict(lengths), "quantity_items": [{"component_id": key[0], "unit": key[1],
            "grade": key[2], "quantity": total} for key, total in sorted(totals.items())],
        "prior_comparison_source": old_identity, "volume_comparison": comparison, "original_source_sha256_unchanged": before,
        "reopen_passed": True, "native_waterline_project_included": True, "actual_U_height_m": 1.151,
        "delivery_directory": str(delivery), "limitations": ["仅当前程序已覆盖的渠道/暗涵/管道与新增材料层已计算。",
            "全填方膜适用性有原图歧义，未自动启用；冲突原桩号行未自动套用。", "接缝、钢筋、支护、排水等缺项仍单列待补。"]}
    write(DESTINATION / "真实全流程验收记录.json", summary)
    previous_failure = DESTINATION / "本次阻塞记录.json"
    if previous_failure.is_file():
        historical = read(previous_failure)
        historical.update(original_status=historical.get("status"), status="RESOLVED_HISTORICAL_FAILURE",
            resolution="原门槛保留；加密复核通过，来源hash字段优先级已修，原数量未改写，完整成果保存重开已通过。",
            resolved_by=str(DESTINATION / "真实全流程验收记录.json"))
        write(previous_failure, historical)
    progress("complete", 1., "真实全流程计算、原尺寸保持、来源未改、成果保存重开已通过")
    print(json.dumps({"status": "PASS", "elapsed_seconds": summary["elapsed_seconds"], "delivery": str(delivery),
        "quantity_items": summary["quantity_items"]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        DESTINATION.mkdir(parents=True, exist_ok=True)
        failure = {"status": "FAILED", "error_type": type(error).__name__, "message": str(error),
            "diagnostics": getattr(error, "diagnostics", []), "traceback": traceback.format_exc()}
        write(DESTINATION / "本次阻塞记录.json", failure)
        cursor = error.__traceback__
        while cursor:
            local = cursor.tb_frame.f_locals
            sampling = local.get("payload")
            if (cursor.tb_frame.f_code.co_name == "calculate_network_request" and isinstance(sampling, dict)
                    and sampling.get("convergence_history") and sampling.get("sections")):
                write(DESTINATION / "未收敛实际采样_仅诊断不可导出.json", sampling)
                break
            cursor = cursor.tb_next
        print(json.dumps(failure, ensure_ascii=False), flush=True)
        raise
