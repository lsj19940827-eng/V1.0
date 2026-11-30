"""Deliver the two real workbooks through water-profile and earthwork services.

Inputs are freshly calculated main-program project snapshots.  This runner
never opens the historical TEST alignments, profiles, or connector channels.
Construction details are recorded assumptions; pressure/siphon elevations are
generated from the verified terrain and the user's 2.5 m pipe-top cover.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime
import gc
import json
from pathlib import Path
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from atomic_json import atomic_write_json
from 土石方计算.io.independent_terrain import file_sha256
from run_earthwork_cases import verify_project, retain_calculation, DRAWING_OPTIONS

SOURCE = ROOT / "联动rhino8的测试文件"
HYDRAULIC_ROOT = ROOT / "outputs" / "两算例_水力成果_20261015"
CASES = {
    "mapeng": {"name": "马鹏支渠", "drawing": "马鹏支渠地形图.dwg", "workbook": "马鹏支渠批量计算表.xlsx"},
    "luojisi": {"name": "罗寂寺支渠（管）", "drawing": "罗寂寺支渠（管）地形.dwg", "workbook": "1  罗寂寺支渠批量计算用表.xlsx"},
}
QUANTITY_BASIS = {"design_elevation_source": "water_profile_calculation",
                  "construction_parameters": "assumed", "pipe_cover_depth_m": 2.5,
                  "label": "水面线设计高程＋施工参数假定（管顶覆土2.5m）"}


def compatible_quantity_basis(value):
    return all(value.get(key) == QUANTITY_BASIS[key]
               for key in ("design_elevation_source", "construction_parameters", "pipe_cover_depth_m"))


def serialized_inputs(value):
    result = deepcopy(value)
    for network in result.get("networks", []):
        alignment = network.get("alignment")
        if hasattr(alignment, "to_dict"):
            network["alignment"] = alignment.to_dict()
    return result


def verify_hydraulic_retention(project_path, expected_project):
    """Read the saved hydraulic block without loading the large earthwork body."""
    with Path(project_path).open("r", encoding="utf8") as stream:
        prefix = stream.read(8*1024*1024)
    marker = '"merged_panel":'
    position = prefix.find(marker)
    if position < 0:
        raise ValueError("已保存工程未保留主程序水面线资料")
    panel, _ = json.JSONDecoder().raw_decode(prefix, position+len(marker))
    expected = expected_project.get("merged_panel") or {}
    if panel != expected:
        raise ValueError("已保存工程的水面线/批量表快照与设计来源不同")
    return {"hydraulic_snapshot_exact": True,
            "calculated_node_count": len(panel.get("calculated_nodes") or []),
            "batch_input_row_count": len((panel.get("batch_panel_compat") or {}).get("input_rows") or [])}


def assume_construction(inputs):
    """Use the same missing-value defaults as the main program."""
    from 土石方计算.services.construction_defaults import apply_assumed_construction
    report = apply_assumed_construction(inputs, cover_depth=2.5)
    for network in inputs.get("networks", []):
        network["test_only"] = False
    inputs.update(test_only=False, quantity_basis=deepcopy(QUANTITY_BASIS))
    inputs.setdefault("diagnostics", []).extend([
        {"code": "hydraulic_design_elevation_source", "severity": "info", "message": "明渠和暗涵渠底、渠顶高程读取本轮批量Excel经主程序水面线模块计算的成果。"},
        {"code": "pipe_cover_assumption", "severity": "info", "message": "有压管道、倒虹吸按原地形和用户指定管顶覆土2.5m生成纵断面；原水面线水力成果保留。"},
    ])
    return report["assumptions"], report["construction_rule_changes"]


def prepare_case(key, project_path, target):
    from 土石方计算.adapters.workbench_sources import import_workbench_project
    raw = project_path.read_bytes()
    project = json.loads(raw.decode("utf-8-sig"))
    panel = project.get("merged_panel") or project.get("water_profile_panel") or {}
    nodes = panel.get("calculated_nodes") or []
    if not nodes:
        raise ValueError("必须先由主程序水面线模块完成计算，不能用未算节点或旧TEST高程替代")
    inputs = import_workbench_project(project)
    atomic_write_json(str(target / "官方设计输入.json"), serialized_inputs(inputs))
    assumptions, migrations = assume_construction(inputs)
    case = CASES[key]
    files = [project_path, SOURCE / case["workbook"], SOURCE / case["drawing"]]
    inputs["input_files"] = [{"path": str(p.resolve()), "sha256": file_sha256(p)} for p in files]
    inputs["case_name"] = case["name"]
    inputs["design_source"] = {"hydraulic_project": str(project_path), "hydraulic_project_sha256": file_sha256(project_path),
        "workbook": str(SOURCE / case["workbook"]), "workbook_sha256": file_sha256(SOURCE / case["workbook"]),
        "calculated_node_count": len(nodes), "water_profile_provenance": deepcopy(project.get("water_profile_provenance", {}))}
    atomic_write_json(str(target / "施工假定输入_待覆土.json"), serialized_inputs(inputs))
    atomic_write_json(str(target / "设计来源及施工假定.json"), {"quantity_basis": QUANTITY_BASIS,
        "design_source": inputs["design_source"], "construction_assumptions": assumptions, "construction_rule_changes": migrations})
    return project, inputs


def require_design_ready(inputs):
    from 土石方计算.services.batch_cover_profiles import is_pressure_cover_asset
    problems = []
    for network in inputs.get("networks", []):
        if network.get("alignment") is None:
            problems.append(network.get("name", "路线")+"：缺少可用平面路线")
        for asset in network.get("assets", []):
            a, b = asset.get("station_start"), asset.get("station_end")
            if a is None or b is None or b <= a:
                problems.append(asset.get("name", asset["asset_id"])+"：施工起止桩号未形成")
            if not is_pressure_cover_asset(asset) and not asset.get("design_profile"):
                problems.append(asset.get("name", asset["asset_id"])+"：未形成水面线设计渠底纵断面")
    if problems:
        raise ValueError("；".join(problems[:10]))


def complete_delivery(payload, project, target, record, started, progress):
    """Export one complete calculation through the production service."""
    terrain = payload["terrain"]
    cover_report = payload["cover_generation"]
    record = {**record, "quantity_basis": deepcopy(payload["quantity_basis"])}
    result_path = target / "完整工程量_水面线设计及施工假定.json"
    from 土石方计算.services.workbench_delivery import delivery_project_path, save_workbench_delivery
    package = target / "一键成果"
    save_workbench_delivery(payload, package, drawing_options=DRAWING_OPTIONS,
                            project_snapshot=project, progress=progress)
    project_path = delivery_project_path(package)
    project_check = verify_project(project_path, payload)
    project_check.update(verify_hydraulic_retention(project_path, project))
    delivery = {**record, "status": "READY", "elapsed_seconds": time.perf_counter()-started,
        "quantities": payload["quantities"], "sections": len(payload["sections"]), "segments": len(payload["segments"]),
        "accuracy": payload["inputs"]["accuracy"], "excluded_assets": payload.get("excluded_assets", []),
        "input_hash": payload["input_hash"], "terrain": terrain, "cover_generation": cover_report,
        "project_readback": project_check,
        "outputs": {kind: {"path": str(path), "sha256": file_sha256(path), "bytes": path.stat().st_size}
                    for kind, path in {"xlsx": package / "工程量.xlsx", "dxf": package / "施工断面.dxf",
                                       "project": project_path, "result": result_path}.items()}}
    atomic_write_json(str(target / "交付验收记录.json"), delivery)
    progress("complete", 1., "水面线设计来源、覆土纵断面、工程量及一键成果已全部保存并回读")
    return delivery


def deliver_existing_case(key, project_path, output):
    """Reuse the exact saved final result after an interrupted export."""
    target = output / (CASES[key]["name"] + "_水面线成果_覆土2.5m_施工假定")
    if (target / "一键成果").exists():
        raise ValueError("已有成果保留，请使用新的成果目录")
    started = time.perf_counter()
    result_path = target / "完整工程量_水面线设计及施工假定.json"
    payload = json.loads(result_path.read_text(encoding="utf8"))
    project = json.loads(project_path.read_text(encoding="utf-8-sig"))
    if payload["design_source"]["hydraulic_project_sha256"] != file_sha256(project_path):
        raise ValueError("水面线原工程已改变，不能复用计算结果")
    source_inputs = payload["inputs"]["workbench"]
    for source in source_inputs.get("input_files", []):
        if file_sha256(source["path"]) != source["sha256"]:
            raise ValueError("计算来源文件已改变：" + source["path"])
    terrain = payload["terrain"]
    if file_sha256(terrain["cache_path"]) != terrain["cache_sha256"]:
        raise ValueError("计算使用的地形缓存已改变")
    if not compatible_quantity_basis(payload.get("quantity_basis", {})) or payload.get("test_only"):
        raise ValueError("结果设计来源与本次真实水面线任务不符")
    record = json.loads((target / "算例输入记录.json").read_text(encoding="utf8"))
    record.update(calculation_reused=True, reused_result_sha256=file_sha256(result_path))
    def progress(stage, fraction, message):
        value = {"case": key, "stage": stage, "fraction": fraction, "message": message,
                 "elapsed_seconds": time.perf_counter()-started, "calculation_reused": True}
        atomic_write_json(str(target / "运行进度.json"), value)
        print(json.dumps(value,ensure_ascii=False), flush=True)
    progress("delivery", 0., "复用完整已通过的计算记录，仅重试成果保存")
    return complete_delivery(payload, project, target, record, started, progress)


def run_case(key, project_path, output, terrain_cache_dir, *, prepare_only=False, resume_prepared=False,
             supported_trench=False, resume_sampling=False):
    from 土石方计算.services.workbench_calculator import DEFAULT_ACCURACY
    case = CASES[key]
    target = output / (case["name"] + "_水面线成果_覆土2.5m_施工假定")
    target.mkdir(parents=True, exist_ok=True)
    if (target / "一键成果").exists():
        raise ValueError("已有成果保留，请使用新的输出目录：" + str(target))
    resume_prepared = (resume_prepared or resume_sampling) and (target / "计算输入.json").is_file()
    sampling_binding = sampling_accuracy = None
    if resume_sampling:
        if not resume_prepared:
            raise ValueError("实际采样复核必须保留本轮原始计算输入")
        original_run = json.loads((target / "恢复已有输入记录.json").read_text(encoding="utf8"))
        input_path = target / "计算输入.json"
        if original_run["sha256"] != file_sha256(input_path):
            raise ValueError("实际采样运行绑定的计算输入已改变")
        sampling_path = target / "实际采样复核记录.json"
        sampling_accuracy = json.loads((target / "算例输入记录.json").read_text(encoding="utf8"))["accuracy"]
        terrain_identity = json.loads((target / "原图导入记录.json").read_text(encoding="utf8"))
        sampling_binding = {"path": str(sampling_path), "sha256": file_sha256(sampling_path),
            "input_path": str(input_path), "input_sha256": original_run["sha256"],
            "terrain_sha256": terrain_identity["source_sha256"]}
    if resume_prepared:
        from 土石方计算.services.network_alignment import NetworkAlignment
        inputs = json.loads((target / "计算输入.json").read_text(encoding="utf8"))
        project = json.loads(project_path.read_text(encoding="utf-8-sig"))
        if inputs.get("design_source", {}).get("hydraulic_project_sha256") != file_sha256(project_path):
            raise ValueError("水面线设计来源已改变，不能复用已生成的覆土输入")
        for source in inputs.get("input_files", []):
            if file_sha256(source["path"]) != source["sha256"]:
                raise ValueError("原始输入文件已改变，不能复用：" + source["path"])
        if not compatible_quantity_basis(inputs.get("quantity_basis", {})):
            raise ValueError("已保存输入的设计来源或覆土参数与本次任务不符")
        for network in inputs["networks"]:
            network["alignment"] = NetworkAlignment.from_dict(network["alignment"])
        atomic_write_json(str(target / ("恢复实际采样记录.json" if resume_sampling else "恢复已有输入记录.json")), {
            "source": str(target / "计算输入.json"), "sha256": file_sha256(target / "计算输入.json"),
            "hydraulic_project_sha256": file_sha256(project_path), "resumed_at": datetime.now().isoformat(),
            "reason": "保留已生成的真实覆土轴线和全部原输入，仅以当前工程连接校核继续量算"})
    else:
        project, inputs = prepare_case(key, project_path, target)
    record = {"case": key, "name": case["name"], "quantity_basis": QUANTITY_BASIS,
              "design_source": inputs["design_source"], "output_dir": str(target), "accuracy": dict(DEFAULT_ACCURACY)}
    if not resume_prepared:
        atomic_write_json(str(target / "算例输入记录.json"), record)
    if prepare_only:
        return {**record, "status": "PREPARED", "diagnostics": inputs.get("diagnostics", [])}
    started = time.perf_counter()
    last = [None, 0.]

    def progress(stage, fraction, message):
        elapsed = time.perf_counter()-started
        value = {"case": key, "stage": stage, "fraction": fraction, "message": message, "elapsed_seconds": elapsed}
        atomic_write_json(str(target / "运行进度.json"), value)
        if stage != last[0] or elapsed-last[1] >= 30:
            print(json.dumps(value, ensure_ascii=False), flush=True)
            last[:] = [stage, elapsed]

    try:
        require_design_ready(inputs)
        from 土石方计算.io.independent_terrain import load_terrain, export_cached_clean_terrain
        from 土石方计算.services.batch_cover_profiles import prepare_batch_cover_profiles
        cache = terrain_cache_dir / (key + "_combined_final.npz")
        progress("terrain", 0., "核对原始地形图，读取同源测点与等高线地形缓存")
        tin = load_terrain(cache)
        original = tin.import_report.get("original_source") or {}
        if original.get("source_sha256") != file_sha256(SOURCE / case["drawing"]):
            raise ValueError("原地形图与缓存来源不一致，请重新导入原图")
        tin.import_report.update(cache_path=str(cache), cache_sha256=file_sha256(cache))
        if resume_prepared:
            prior = json.loads((target / "原图导入记录.json").read_text(encoding="utf8"))
            if (prior.get("cache_sha256") != tin.import_report["cache_sha256"]
                    or prior.get("source_sha256") != tin.import_report.get("source_sha256")):
                raise ValueError("已保存的覆土纵断面对应地形与当前地形缓存不一致")
            tin.import_report = prior
        else:
            export_cached_clean_terrain(tin, target / "地形自动净化", source_path=SOURCE / case["drawing"])
            atomic_write_json(str(target / "原图导入记录.json"), tin.import_report)
        request = {"tin": tin, "path": str(cache), "mode": "combined", "options": deepcopy(tin.import_report.get("terrain_options") or {}),
                   "identity": deepcopy(tin.import_report), "cover_sample_step": 10.}
        if supported_trench:
            if key != "luojisi" or not resume_prepared:
                raise ValueError("本次局部支护假定只对已保存真实覆土输入的罗寂寺指定源段应用")
            from 土石方计算.services.assumed_pipe_trench import apply_assumed_supported_trench
            source_input = target / "计算输入.json"
            original_input = target / "计算输入_局部支护前原1比1假定.json"
            if not original_input.exists():
                original_input.write_bytes(source_input.read_bytes())
            inputs, support_report = apply_assumed_supported_trench(inputs,
                "design-3fd5c776d170f360", 16868.879174882302, 16966.348425676733,
                reason="完整原TIN实测断面K16920.837516原1:1左坡超测区，左右工作面有地形；局部支护直槽原TIN核对可闭合。",
                terrain_request=request, tin=tin)
            atomic_write_json(str(target / "局部支护直槽施工假定.json"), support_report)
            atomic_write_json(str(source_input), serialized_inputs(inputs))
            record["quantity_basis"] = deepcopy(inputs["quantity_basis"])
        if resume_prepared:
            from 土石方计算.services.batch_cover_profiles import cover_confirmed, is_pressure_cover_asset
            for network in inputs["networks"]:
                for asset in network["assets"]:
                    if is_pressure_cover_asset(asset) and not cover_confirmed(asset, network, request, tin):
                        raise ValueError("覆土纵断面与当前参数或地形不一致：" + asset.get("name", asset["asset_id"]))
            cover_report = json.loads((target / "管顶覆土2.5m生成记录.json").read_text(encoding="utf8"))
        else:
            inputs, cover_report = prepare_batch_cover_profiles(tin, inputs, cover_depth=2.5, sample_step=10.,
                terrain_request=request, only_pending=False, preserve_actual_design=False, confirmed=True, progress=progress,
                generation_options={'sampling_policy': 'engineering'})
            atomic_write_json(str(target / "管顶覆土2.5m生成记录.json"), cover_report)
        for issue in inputs.get("diagnostics", []):
            if issue.get("code") == "missing_design_profile" and issue.get("asset_id") in {v["asset_id"] for v in cover_report["completed"]}:
                issue.update(resolved=True, resolution="terrain_and_user_cover_depth_2.5m")
        if not resume_prepared:
            atomic_write_json(str(target / "计算输入.json"), serialized_inputs(inputs))
        tin.source_contours = []
        tin.point_source_identities = []
        tin.contour_source_identities = []
        gc.collect()
        from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
        if resume_sampling:
            from 土石方计算.services.workbench_calculator import reassess_workbench_sampling
            progress("sampling_review", 0., "保留三轮实际数量与断面，按全线3%＋50m³、逐对象5%＋100m³复核")
            sampled = json.loads(Path(sampling_binding["path"]).read_text(encoding="utf8"))
            review_inputs = json.loads(Path(sampling_binding["input_path"]).read_text(encoding="utf8"))
            result, payload = reassess_workbench_sampling(tin, review_inputs, sampled,
                sampling_accuracy=sampling_accuracy, sampling_identity=sampling_binding,
                accuracy={"relative_tolerance": .03, "absolute_tolerance": 50.,
                          "per_asset_relative_tolerance": .05, "per_asset_absolute_tolerance": 100.},
                progress=progress)
            if payload["quantities"] != sampled["quantities"]:
                raise ValueError("实际采样复核不得改变任何工程量")
            record["sampling_review"] = {"identity": sampling_binding, "original_accuracy": sampling_accuracy,
                "adopted_accuracy": payload["inputs"]["accuracy"], "quantities_exactly_retained": True}
            atomic_write_json(str(target / "实际采样工程容差复核.json"), record["sampling_review"])
            del sampled
        else:
            result, payload = calculate_checked_workbench(tin, inputs, terrain_request=request, progress=progress)
        actual_inputs = payload.get("inputs", {}).get("workbench") or inputs
        payload["quantity_basis"] = deepcopy(actual_inputs["quantity_basis"])
        payload["test_only"] = False
        payload["construction_assumptions"] = actual_inputs["construction_assumptions"]
        payload["design_source"] = actual_inputs["design_source"]
        payload["cover_generation"] = cover_report
        terrain = payload["terrain"]
        del result, tin
        gc.collect()
        result_path = target / "完整工程量_水面线设计及施工假定.json"
        progress("export", 0., "保存本轮完整计算记录")
        with result_path.open("w", encoding="utf8") as stream:
            json.dump(payload, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        return complete_delivery(payload, project, target, record, started, progress)
    except Exception as error:
        failed_path = target / "本次未完成记录.json"
        if failed_path.exists():
            failed_path = target / ("本次未完成记录_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".json")
        atomic_write_json(str(failed_path), {"status": "FAILED", "error": str(error),
            "elapsed_seconds": time.perf_counter()-started, "diagnostics": getattr(error, "diagnostics", []),
            "cover_report": getattr(error, "report", None),
            "actual_sampling_path": sampling_binding["path"] if resume_sampling else retain_calculation(error, target),
            "traceback": traceback.format_exc()})
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("both", *CASES), default="both")
    parser.add_argument("--hydraulic-root", type=Path, default=HYDRAULIC_ROOT)
    parser.add_argument("--mapeng-project", type=Path)
    parser.add_argument("--luojisi-project", type=Path)
    parser.add_argument("--terrain-cache-dir", type=Path, default=ROOT / "outputs" / "section_workbench_terrain_20261014")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs" / "两算例_水面线成果_覆土2.5m_施工假定_20261015")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--resume-prepared", action="store_true", help="核对原文件与地形身份后复用已保存覆土输入；未准备的算例正常生成")
    parser.add_argument("--resume-result", action="store_true", help="核对原来源身份后仅重试完整结果的成果保存，不重算已有数量")
    parser.add_argument("--resume-sampling", action="store_true", help="绑定原输入及地形身份，以工程容差复核完整实际采样并保存，绝不追加采样轮次")
    parser.add_argument("--supported-trench", action="store_true", help="对已核对的罗寂寺97.47m源段显式采用局部支护直槽假定")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    keys = list(CASES) if args.case == "both" else [args.case]
    records = []
    for key in keys:
        project = getattr(args, key+"_project") or args.hydraulic_root / ("luojisi_正式逐段回写" if key == "luojisi" else key) / "水面线计算工程.qxproj"
        result_path = output / (CASES[key]["name"] + "_水面线成果_覆土2.5m_施工假定") / "完整工程量_水面线设计及施工假定.json"
        if args.resume_result and result_path.is_file():
            records.append(deliver_existing_case(key, project.resolve(), output))
        else:
            records.append(run_case(key, project.resolve(), output, args.terrain_cache_dir.resolve(),
                                    prepare_only=args.prepare_only, resume_prepared=args.resume_prepared,
                                    supported_trench=args.supported_trench, resume_sampling=args.resume_sampling))
    if not args.prepare_only:
        records = [json.loads(path.read_text(encoding="utf8")) for path in sorted(output.glob("*/交付验收记录.json"))]
    atomic_write_json(str(output / ("准备记录.json" if args.prepare_only else "两算例交付记录.json")), records)
    if not args.prepare_only:
        lines = ["土石方一键算量——水面线设计高程＋施工参数假定", "",
                 "在算量工作台打开各算例的一键成果/工程量.xlsx，可继续修改水面线、施工参数和断面。",
                 "成果包括工程量表、施工断面和分图层的挖填平面外包络。", "",
                 "设计渠底、渠顶来自本次真实批量表的水面线计算。有压管道和倒虹吸按原地形＋管顶覆土2.5m生成连续纵断面。",
                 "结构厚度、材质及施工工作面/放坡等缺失参数已按可编辑假定补齐；U形明渠永久不设垫层。",
                 "断面法采用常规工程采样；相邻区段接头混凝土优先、垫层扣重，具体参数、假定及范围见工程量表计算说明。", ""]
        titles = {"excavation_volume": "挖方", "backfill_volume": "结构周边回填", "embankment_volume": "新增填筑",
                  "total_fill_volume": "填方合计", "concrete_volume": "混凝土", "bedding_volume": "垫层"}
        for record in records:
            lines.extend([record["name"], "成果位置："+str(Path(record["output_dir"]) / "一键成果")])
            if record.get("quantity_basis", {}).get("local_construction_note"):
                lines.append("局部施工假定："+record["quantity_basis"]["local_construction_note"])
            lines.extend(f"{title}：{record['quantities'][key]:,.2f} m³" for key, title in titles.items())
            excluded = record.get("excluded_assets", [])
            lines.append("已明确未计对象：" + ("、".join(str(a.get("name") or a["asset_id"]) for a in excluded) if excluded else "无"))
            lines.append("")
        (output / "先读_两算例成果.txt").write_text("\n".join(lines), encoding="utf8")
    print(json.dumps({"output_dir": str(output), "cases": [{"case": r["case"], "status": r["status"], "quantities": r.get("quantities")} for r in records]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
