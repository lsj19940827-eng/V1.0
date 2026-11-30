"""Recalculate the complete Mapeng delivery without cross-section overlap deductions.

The prior design, terrain, construction assumptions and delivery remain intact.
The only engineering change is the user's confirmed independent-section policy.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf8")

from recalculate_mapeng_full_crown import TERRAIN, read, write, sha

PRIOR = ROOT / "outputs/马鹏全线圆管涵回填修订_20261016"
OUT = ROOT / "outputs/马鹏全线断面直接计量_20261016"
DELIVERY = OUT / "全线成果"
ORIGINAL = PRIOR / "本次全线计算输入.json"
POLICY = "independent_sections"
VOLUMES = (
    "excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume",
    "concrete_volume", "all_concrete_volume", "bedding_volume",
)
LABELS = ("天然开挖", "结构周边回填", "新增填筑", "总填方", "结构混凝土", "全部混凝土", "垫层")
BASIS = (
    "马鹏全线断面直接计量：各施工分段按实际剖出完整断面分别积分，"
    "相邻区段接头、前后段占用及自交区域均不作空间重叠扣除。"
    "圆管涵恢复原地面，原地面以上必要支承填筑单列新增填筑；"
    "U型渠顶起坡；原设计、地形及施工参数不变，暂用参数和未计项目沿用原清单。"
)


def assets(inputs):
    return [asset for network in inputs.get("networks", []) for asset in network.get("assets", [])]


def _check_hashes(mapping, message):
    for path, digest in mapping.items():
        assert sha(path) == digest, f"{message}：{path}"


def calculate():
    from 土石方计算.io.independent_terrain import load_terrain
    from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench, require_pipe_axis_continuity
    from 土石方计算.services.workbench_calculator import DEFAULT_ACCURACY
    from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT, source_project_hash
    from 土石方计算.services.drawing_bindings import validate_active_bindings

    assert "4.4" in COMPUTATION_CONTRACT and "independent" in COMPUTATION_CONTRACT, COMPUTATION_CONTRACT
    assert not (OUT / "全线当前计算结果.json").exists(), "完整计算快照已存在，请用 --deliver-only 继续交付。"
    OUT.mkdir(parents=True, exist_ok=True)
    inputs = read(ORIGINAL)
    original_inputs = deepcopy(inputs)
    previous = read(PRIOR / "全线计算摘要.json")
    project_path = Path(inputs["design_source"]["hydraulic_project"])
    project = read(project_path)
    assert sha(project_path) == inputs["design_source"]["hydraulic_project_sha256"]
    assert sha(inputs["design_source"]["workbook"]) == inputs["design_source"]["workbook_sha256"]
    water = project.get("merged_panel") or project.get("water_profile_panel") or {}
    assert water.get("calculated_nodes") and water.get("water_result_current") is not False
    assert water.get("merged_section", {}).get("sync_ready") is True
    all_assets = assets(inputs)
    assert len(all_assets) == 69 and len({a["asset_id"] for a in all_assets}) == 69
    assert not inputs.get("test_only") and not inputs.get("excluded")
    assert all(a.get("enabled", True) for a in all_assets)
    spans = sorted((a["station_start"], a["station_end"]) for a in all_assets)
    assert abs(spans[0][0]) < 1e-9 and abs(spans[-1][1] - 6909.824957911857) < 1e-7
    assert all(abs(a[1] - b[0]) < 1e-7 for a, b in zip(spans, spans[1:]))
    frozen = {a["asset_id"]: deepcopy(a) for a in all_assets}
    protected = {}
    prior_files = [path for path in sorted(PRIOR.rglob("*"))
                   if "node_modules" not in path.parts and path.is_file()]
    for index, path in enumerate(prior_files):
        protected[str(path)] = sha(path)
        if index % 20 == 0 or index + 1 == len(prior_files):
            preparation = {"status": "PREPARING", "phase": "preserve_previous_delivery",
                           "files_completed": index + 1, "files_total": len(prior_files),
                           "message": "正在记录旧成果文件保护哈希，尚未开始工程量计算。"}
            write(OUT / "运行进度.json", preparation)
            print(json.dumps(preparation, ensure_ascii=False), flush=True)
    source_files = [ORIGINAL, TERRAIN, project_path, Path(inputs["design_source"]["workbook"])]
    sources = {str(path): sha(path) for path in source_files}
    inputs["case_name"] = "马鹏支渠全线_完整断面分别计量_不扣重叠"
    inputs["overlap_policy"] = POLICY
    inputs["quantity_basis"]["label"] = BASIS
    inputs["quantity_basis"]["overlap_policy"] = POLICY
    inputs["quantity_basis"]["cross_section_overlap_deduction"] = False
    inputs["quantity_basis"]["overlap_policy_source"] = "用户明确：剖出来是多少全部计算，不扣前段占用、开挖等重叠区域。"
    inputs["full_line_recalculation"] = {
        "station_start": spans[0][0], "station_end": spans[-1][1],
        "source_asset_count": 69, "contract": COMPUTATION_CONTRACT,
        "local_test": False, "overlap_policy": POLICY,
        "previous_delivery": str(PRIOR / "全线成果"),
    }
    assert assets(inputs) == assets(original_inputs), "设计或施工参数发生改变"
    assert inputs.get("construction_assumptions") == original_inputs.get("construction_assumptions")
    validate_active_bindings(inputs, raise_on_error=True)
    require_pipe_axis_continuity(inputs)
    accuracy = {**DEFAULT_ACCURACY, **previous["accuracy"],
                "sampling_mode": "adaptive", "overlap_policy": POLICY}
    record = {
        "status": "RUNNING", "source_sha256": sources,
        "source_project_hash": source_project_hash(project), "contract": COMPUTATION_CONTRACT,
        "station_start": spans[0][0], "station_end": spans[-1][1], "asset_count": 69,
        "types": dict(Counter(a["section_type"] for a in all_assets)),
        "overlap_policy": POLICY, "quantity_basis": deepcopy(inputs["quantity_basis"]),
        "confirmed_input_changes": [{"field": "overlap_policy", "previous": "spatial_union", "current": POLICY}],
        "previous_files_sha256": protected,
        "design_terrain_construction_parameters_unchanged": True,
        "accuracy": accuracy,
    }
    write(OUT / "本次来源与全线范围.json", record)
    write(OUT / "本次全线计算输入.json", inputs, pretty=False)
    # Keep the prior concentrated assumptions and missing-item schedule beside
    # the new snapshot, with the new policy explicit and the old file unchanged.
    prior_audit = PRIOR / "准备核查/马鹏全线路线与缺参集中核查.json"
    if prior_audit.exists():
        audit = read(prior_audit)
        audit.update(overlap_policy=POLICY, quantity_basis=BASIS,
                     source_audit_path=str(prior_audit), source_audit_sha256=sha(prior_audit))
        write(OUT / "准备核查/马鹏全线路线与缺参集中核查.json", audit)
    started = time.monotonic()
    last = [0.]

    def progress(phase, fraction, message):
        now = time.monotonic()
        if now - last[0] < 8 and fraction < 1:
            return
        value = {"status": "RUNNING", "phase": phase, "fraction": fraction,
                 "message": message, "elapsed_seconds": round(now - started, 2)}
        write(OUT / "运行进度.json", value)
        print(json.dumps(value, ensure_ascii=False), flush=True)
        last[0] = now

    tin = load_terrain(TERRAIN, terrain_mode="combined")
    terrain_report = read(ROOT / "outputs/两算例_水面线成果_覆土2.5m_施工假定_20261015_正式交付_r2/马鹏支渠_水面线成果_覆土2.5m_施工假定/原图导入记录.json")
    assert terrain_report["source_sha256"] == sha(TERRAIN)
    tin.import_report = deepcopy(terrain_report)
    _, payload = calculate_checked_workbench(
        tin, inputs, accuracy=accuracy, progress=progress,
        terrain_request={"path": str(TERRAIN), "terrain_mode": "combined", "terrain_options": {},
                         "identity": {"path": str(TERRAIN), "sha256": sha(TERRAIN)}},
    )
    assert payload["status"] == "READY" and payload["converged"] and not payload.get("test_only")
    assert payload["calculation_contract"] == COMPUTATION_CONTRACT
    assert not payload.get("excluded_assets") and not payload.get("automatic_construction_resolutions")
    assert {row["asset_id"] for row in payload["rows"]} == set(frozen)
    calculated_inputs = payload["inputs"]["workbench"]
    assert calculated_inputs.get("overlap_policy") == POLICY
    for asset in assets(calculated_inputs):
        for key in ("section", "construction", "design_profile", "profile_points", "alignment", "drawing_bindings"):
            assert asset.get(key) == frozen[asset["asset_id"]].get(key), (asset["asset_id"], key)
    _check_hashes(sources, "原始输入或地形改变")
    _check_hashes(protected, "前版成果改变")
    for key in VOLUMES:
        if not all(key in row for row in payload["rows"]):
            continue
        assert math.isclose(sum(row[key] for row in payload["rows"]), payload[key], rel_tol=1e-10, abs_tol=1e-5), key
    write(OUT / "全线当前计算结果.json", payload, pretty=False)
    comparison = {
        "status": "CALCULATED", "previous_input_hash": previous["input_hash"], "current_input_hash": payload["input_hash"],
        "overlap_policy": POLICY, "basis": BASIS,
        "volumes": [{"key": key, "label": label, "previous": previous["volumes"][key], "current": payload[key],
                     "delta": payload[key] - previous["volumes"][key], "unit": "m3"} for key, label in zip(VOLUMES, LABELS)],
        "rows": [{"asset_id": row["asset_id"], "station_start": row["station_start"], "station_end": row["station_end"],
                  "quantities": {key: {"previous": next(old for old in previous["rows"] if old["asset_id"] == row["asset_id"])[key],
                                        "current": row[key]} for key in VOLUMES if key in row}} for row in payload["rows"]],
    }
    write(OUT / "取消重叠扣重前后对比.json", comparison)
    summary = {
        **record, "status": "CALCULATED", "input_hash": payload["input_hash"],
        "calculation_elapsed_seconds": time.monotonic() - started,
        "section_count": len(payload["sections"]), "segment_count": len(payload["segments"]),
        "volumes": {key: payload[key] for key in VOLUMES}, "rows": payload["rows"],
        "quantity_scope_issues": payload.get("quantity_scope_issues", []),
        "convergence_history": payload["convergence_history"],
        "support_validation": payload["support_validation"],
        "drawing_binding_validation": payload["drawing_binding_validation"],
        "excluded_assets": payload.get("excluded_assets", []),
    }
    write(OUT / "全线计算摘要.json", summary)
    write(OUT / "运行进度.json", {"status": "CALCULATED", "phase": "calculation_complete", "fraction": 1.,
          "elapsed_seconds": summary["calculation_elapsed_seconds"]})
    print(json.dumps({key: summary[key] for key in ("status", "section_count", "segment_count", "volumes", "calculation_elapsed_seconds")}, ensure_ascii=False), flush=True)
    return payload


def deliver(payload=None):
    from 土石方计算.services.workbench_delivery import delivery_support_directory, read_delivery_manifest, save_workbench_delivery
    from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT, source_project_hash
    from 土石方计算.io import workbench_drawings

    payload = payload or read(OUT / "全线当前计算结果.json")
    record = read(OUT / "本次来源与全线范围.json")
    _check_hashes(record["source_sha256"], "原始输入或地形改变")
    _check_hashes(record["previous_files_sha256"], "前版成果改变")
    assert payload["calculation_contract"] == COMPUTATION_CONTRACT
    assert payload["inputs"]["workbench"]["overlap_policy"] == POLICY
    critical_proof = _critical_section_proof(payload)
    project = read(payload["inputs"]["workbench"]["design_source"]["hydraulic_project"])
    assert source_project_hash(project) == record["source_project_hash"]
    started = time.monotonic()

    def progress(phase, fraction, message):
        value = {"status": "RUNNING", "phase": phase, "fraction": fraction,
                 "message": message, "elapsed_seconds": round(time.monotonic() - started, 2)}
        write(OUT / "交付进度.json", value)
        print(json.dumps(value, ensure_ascii=False), flush=True)

    original_writer = workbench_drawings.save_xlsx
    workbench_drawings.save_xlsx = _artifact_writer
    try:
        save_workbench_delivery(payload, DELIVERY, project_snapshot=project,
                                drawing_options={"interval": 5., "all_sections": True, "paper": "A1", "scale": 0},
                                progress=progress)
    finally:
        workbench_drawings.save_xlsx = original_writer
    drawing_audit = read(delivery_support_directory(DELIVERY) / "施工断面.dxf.audit.json")
    assert drawing_audit["all_sections"] and drawing_audit["audit_errors"] == 0
    assert drawing_audit["display_section_count"] == drawing_audit["complete_section_count"] == len(payload["sections"])
    assert {s["section_id"] for s in drawing_audit["sections"]} == {s["section_id"] for s in payload["sections"]}
    manifest = read_delivery_manifest(DELIVERY)
    assert manifest["input_hash"] == payload["input_hash"]
    _check_hashes(record["source_sha256"], "原始输入或地形改变")
    _check_hashes(record["previous_files_sha256"], "前版成果改变")
    saved = {
        "status": "SAVED", "delivery": str(DELIVERY), "input_hash": payload["input_hash"],
        "overlap_policy": POLICY, "test_only": False, "asset_count": 69,
        "section_count": len(payload["sections"]), "segment_count": len(payload["segments"]),
        "dxf_all_sections_exact": True, "dxf_audit_errors": 0,
        "project_saved_and_reopened": True, "design_snapshot_included": True,
        "previous_all_files_sha256_unchanged": True, "source_sha256_unchanged": True,
        "critical_sections": critical_proof["sections"],
        "all_section_overlap_bands_zero": critical_proof["all_section_overlap_bands_zero"],
        "volumes": {key: payload[key] for key in VOLUMES},
        "elapsed_seconds": time.monotonic() - started,
    }
    write(OUT / "全线成果保存核对.json", saved)
    print(json.dumps(saved, ensure_ascii=False), flush=True)
    return saved


def _critical_section_proof(payload):
    """Match the start-side record of each requested asset, never a neighbour."""
    baseline = read(OUT / "关键断面旧值快照.json")
    selected = []
    max_gross_net_error = 0.
    nonzero_bands = []
    for section in payload["sections"]:
        bands = (section.get("overlap_diagnostics") or {}).get("overlap_bands", 0)
        if bands:
            nonzero_bands.append(section["section_id"])
        for role, gross in section.get("gross_weighted_areas", {}).items():
            current = (section.get("roles", {}).get(role) or {}).get("weighted_area")
            if current is not None:
                max_gross_net_error = max(max_gross_net_error, abs(current - gross))
    assert not nonzero_bands, nonzero_bands[:10]
    assert max_gross_net_error < 1e-8, max_gross_net_error
    for original in baseline:
        current = next(section for section in payload["sections"]
                       if section["asset_id"] == original["asset_id"]
                       and abs(section["station"] - original["station_start"]) < 1e-8
                       and section.get("side") == original["section"].get("side"))
        old = original["section"]
        old_gross = old["gross_weighted_areas"]
        gross = current["gross_weighted_areas"]
        new_areas = {key: role["area"] for key, role in current["roles"].items()}
        new_weighted_areas = {key: role["weighted_area"] for key, role in current["roles"].items()}
        for role in ("excavation", "backfill", "embankment"):
            assert math.isclose(old_gross[role], gross[role], rel_tol=1e-11, abs_tol=1e-8), (original["asset_id"], role)
            assert math.isclose(new_weighted_areas[role], gross[role], rel_tol=1e-11, abs_tol=1e-8), (original["asset_id"], role)
        assert (current.get("overlap_diagnostics") or {}).get("overlap_bands", 0) == 0
        selected.append({
            "asset_id": original["asset_id"], "station": original["station_start"], "side": current.get("side"),
            "old_section_id": old["section_id"], "new_section_id": current["section_id"],
            "previous_areas_m2": {key: role["area"] for key, role in old["roles"].items()},
            "previous_weighted_areas_m2": {key: role["weighted_area"] for key, role in old["roles"].items()},
            "previous_gross_areas_m2": old_gross, "current_areas_m2": new_areas,
            "current_weighted_areas_m2": new_weighted_areas,
            "current_gross_areas_m2": gross, "previous_diagnostics": old["overlap_diagnostics"],
            "current_diagnostics": current["overlap_diagnostics"],
            "previous_gross_geometry_unchanged": True,
            "current_net_equals_complete_section": True,
        })
    proof = {"status": "PASS", "overlap_policy": POLICY,
             "section_count": len(payload["sections"]), "all_section_overlap_bands_zero": True,
             "maximum_gross_net_area_error_m2": max_gross_net_error, "sections": selected}
    write(OUT / "关键断面取消扣重核对.json", proof)
    write(OUT / "关键断面新值快照.json", [section for section in payload["sections"]
          if any(section["asset_id"] == original["asset_id"] and abs(section["station"] - original["station_start"]) < 1e-8
                 and section.get("side") == original["section"].get("side") for original in baseline)])
    return proof


def _artifact_writer(payload, path):
    """Reuse the established engineering tables with the bundled artifact writer."""
    import deliver_mapeng_full_crown as workbook_source
    from 土石方计算.io.quantity_policy import overlap_policy_note
    from openpyxl import load_workbook

    workbook_source.OUT, workbook_source.DELIVERY = OUT, DELIVERY
    data = workbook_source.workbook_data(payload)
    data["title"] = "马鹏支渠全线完整断面直接计量工程量"
    tables = {spec["name"]: spec for spec in data["sheets"]}
    summary = tables["工程量汇总"]
    summary["rows"][0][0] = "马鹏支渠全线工程量（完整断面分别计量）"
    summary["rows"].append(["重叠计量规则", "各断面分别计量，不扣相邻及自交重叠", None, "剖出完整断面直接积分"])
    summary["renderRanges"] = ["A1:D17"]
    summary["rowHeights"]["1"] = 48
    summary["rowHeights"]["17"] = 48
    missing = tables["缺参数集中清单"]
    for row in missing["rows"][1:]:
        if "开放切槽" in str(row[2]):
            row[2] = "U型渠堤与原地形联合完成面；圆管涵恢复原地面"
    explanation = tables["计算说明"]
    explanation["rows"].insert(2, ["断面计量规则", overlap_policy_note(payload)])
    explanation["rows"].insert(3, ["圆管涵回填", "5段圆管涵恢复原地面；原地面以上必要支承填筑单列新增填筑。"])
    explanation["rows"].append(["本次变更范围", "仅取消区段接头及自交空间重叠扣除，原水面线、地形、设计和施工参数全部沿用前版。"])
    explanation["rowHeights"] = {str(i): 48 for i in range(2, len(explanation["rows"]) + 1)}
    explanation["renderRanges"] = ["A1:B15"]
    write(OUT / "工作簿数据.json", data, pretty=False)
    write(OUT / "集中参数清单.json", {"rows": missing["rows"], "overlap_policy": POLICY,
          "source_audit_sha256": sha(OUT / "准备核查/马鹏全线路线与缺参集中核查.json")})

    node = Path("C:/Users/Lenovo/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe")
    marker = Path("C:/Users/Lenovo/.codex/plugins/cache/openai-primary-runtime/spreadsheets/26.1013.11914/skills/spreadsheets/container_tools/mark_artifact_operation_started.mjs")
    marker_record = OUT / "表格作者操作登记.json"
    if not marker_record.exists():
        completed = subprocess.run([str(node), str(marker), "--operation-kind", "create", "--expected-output-count", "1", "--output-format", "xlsx"],
                                   capture_output=True, text=True, encoding="utf8")
        if completed.returncode:
            raise RuntimeError(completed.stdout + completed.stderr)
        write(marker_record, {"completed": True, "output": completed.stdout})
    completed = subprocess.run([str(node), str(ROOT / "tools/build_mapeng_full_workbook.mjs"), str(OUT / "工作簿数据.json"), str(path)],
                               capture_output=True, text=True, encoding="utf8")
    print(completed.stdout, flush=True)
    if completed.returncode:
        raise RuntimeError(completed.stderr[-12000:])
    saved = load_workbook(path, read_only=True, data_only=True)
    try:
        for check in data["expected"]["checks"]:
            value = saved[check["sheet"]][check["cell"]].value
            assert isinstance(value, (int, float)) and math.isclose(value, check["value"], rel_tol=1e-12, abs_tol=1e-7), (check, value)
        for spec in data["sheets"]:
            if saved[spec["name"]].max_row is None:
                saved[spec["name"]].calculate_dimension(force=True)
            assert saved[spec["name"]].max_row == len(spec["rows"]), spec["name"]
        assert [r[0] for r in saved["断面面积"].iter_rows(min_row=2, values_only=True)] == [s["section_id"] for s in payload["sections"]]
    finally:
        saved.close()
    return {"saved_reopened": True, "numeric_quantities_verified": True,
            "section_count": len(payload["sections"]), "segment_count": len(payload["segments"]),
            "quantity_item_count": len(payload.get("quantity_items", [])),
            "component_units_sources_verified": True, "workbook_writer": "artifact_tool",
            "overlap_policy": POLICY, "central_parameter_list": True}


def final_audit():
    """Bind the saved artifacts to preserved inputs and prior complete quantities."""
    from 土石方计算.services.workbench_delivery import delivery_project_path, delivery_support_directory, read_delivery_manifest

    summary = read(OUT / "全线计算摘要.json")
    previous = read(PRIOR / "全线计算摘要.json")
    saved = read(OUT / "全线成果保存核对.json")
    critical = read(OUT / "关键断面取消扣重核对.json")
    manifest = read_delivery_manifest(DELIVERY)
    record = read(OUT / "本次来源与全线范围.json")
    old_gross = previous["convergence_history"][-1]["gross_volumes"]
    differences = {key: {"previous_complete_volume_m3": old_gross[key],
                        "current_volume_m3": summary["volumes"][key],
                        "difference_m3": summary["volumes"][key] - old_gross[key]}
                   for key in VOLUMES if key in old_gross}
    assert all(abs(row["difference_m3"]) < 1e-7 for row in differences.values()), differences
    assert len(summary["rows"]) == 69
    assert saved["status"] == "SAVED" and critical["status"] == "PASS"
    assert manifest["section_count"] == summary["section_count"] == previous["section_count"]
    assert manifest["segment_count"] == summary["segment_count"] == previous["segment_count"]
    for item in manifest["files"]:
        assert sha(DELIVERY / item["path"]) == item["sha256"], item["path"]
    _check_hashes(record["source_sha256"], "原始输入或地形改变")
    _check_hashes(record["previous_files_sha256"], "前版成果改变")
    data = read(OUT / "工作簿数据.json")
    missing = next(sheet for sheet in data["sheets"] if sheet["name"] == "缺参数集中清单")
    write(OUT / "集中参数清单.json", {"rows": missing["rows"], "overlap_policy": POLICY,
          "source_audit_sha256": sha(OUT / "准备核查/马鹏全线路线与缺参集中核查.json")})
    proof = {
        "status": "PASS", "input_hash": summary["input_hash"], "overlap_policy": POLICY,
        "source_design_terrain_construction_unchanged": True, "asset_count": 69,
        "section_count": summary["section_count"], "segment_count": summary["segment_count"],
        "new_volumes_equal_prior_complete_volumes": True, "volume_differences": differences,
        "all_sections_have_zero_overlap_bands": critical["all_section_overlap_bands_zero"],
        "maximum_gross_net_weighted_area_error_m2": critical["maximum_gross_net_area_error_m2"],
        "critical_sections": critical["sections"], "prior_actual_file_count": len(record["previous_files_sha256"]),
        "prior_actual_files_sha256_unchanged": True, "source_sha256_unchanged": True,
        "delivery_manifest_sha256": sha(delivery_support_directory(DELIVERY) / "成果清单.json"),
        "artifact_sha256": {path.name: sha(path) for path in (delivery_project_path(DELIVERY),
                            DELIVERY / "工程量.xlsx", DELIVERY / "施工断面.dxf")},
        "native_ui_validation": "由主代理在成果保存进程退出后打开新版工程并验收。",
    }
    write(OUT / "验收证据/全线断面直接计量验收.json", proof)
    write(OUT / "运行进度.json", {"status": "SAVED", "phase": "complete", "fraction": 1.,
          "delivery": str(DELIVERY), "input_hash": summary["input_hash"]})
    write(OUT / "交付进度.json", {"status": "SAVED", "phase": "complete", "fraction": 1.,
          "message": "全线成果已保存并完成回读、清单及完整断面数量核对。", "delivery": str(DELIVERY)})
    print(json.dumps({key: proof[key] for key in ("status", "asset_count", "section_count", "segment_count", "volume_differences")}, ensure_ascii=False), flush=True)
    return proof


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--calculate-only", action="store_true")
    parser.add_argument("--deliver-only", action="store_true")
    parser.add_argument("--final-audit-only", action="store_true")
    args = parser.parse_args()
    assert sum((args.calculate_only, args.deliver_only, args.final_audit_only)) <= 1
    if args.final_audit_only:
        final_audit()
        return
    payload = None if args.deliver_only else calculate()
    if not args.calculate_only:
        deliver(payload)
        final_audit()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        write(OUT / "本次失败记录.json", {"status": "FAILED", "error_type": type(error).__name__,
              "message": str(error), "diagnostics": getattr(error, "diagnostics", []), "traceback": traceback.format_exc()})
        raise
