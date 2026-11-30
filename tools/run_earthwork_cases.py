"""Run the two supplied terrain drawings through the production workbench.

The supplied route profiles and construction templates are TEST inputs.  The
original DWG and historical results are preserved.  All new deliverables go in
a distinctly named directory and use the same public calculation/export APIs
as the desktop workbench.
"""
from __future__ import annotations

import argparse
import gc
from datetime import datetime
import json
from pathlib import Path
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from atomic_json import atomic_write_json
from 土石方计算.io.independent_terrain import file_sha256, load_terrain, save_terrain

SOURCE = ROOT / "联动rhino8的测试文件"
INPUTS = SOURCE / "马鹏与罗寂寺_断面法挖填测试_20261014" / "全线测试输入"
CASES = {
    "mapeng": ("马鹏支渠", "马鹏支渠地形图.dwg", "马鹏支渠_全线输入_TEST.json"),
    "luojisi": ("罗寂寺支渠（管）", "罗寂寺支渠（管）地形.dwg", "罗寂寺支渠（管）_全线输入_TEST.json"),
}
TERRAIN_OPTIONS = {
    "conflict_policy": "points_priority", "duplicate_point_policy": "max",
    "contour_crossing_policy": "release_conflicting_segments",
    "automatic_boundary": True, "boundary_gap_factor": 4.,
    "filter_elevation_outliers": True,
}
DRAWING_OPTIONS = {"interval": 20., "all_sections": False, "paper": "A3", "scale": 0,
                   "include_plan": True, "include_profile": True}


def save_new(path, value):
    if path.exists():
        raise ValueError("原成果保留，请换一个输出目录：" + str(path))
    atomic_write_json(str(path), value)


def retain_calculation(error, target):
    """Keep actual finished sampling if a practical check needs explanation."""
    frame = error.__traceback__
    while frame is not None:
        result = frame.tb_frame.f_locals.get("result")
        if type(result).__name__ == "NetworkSectionCalculationResult":
            record = {"status": "NOT_CONVERGED", "publishable": False,
                      "quantities": result.quantities, "assets": result.assets,
                      "sections": result.sections, "segments": result.segments,
                      "convergence_history": result.convergence_history,
                      "validation": result.validation, "diagnostics": result.diagnostics}
            path = target / "实际采样复核记录.json"
            with path.open("w", encoding="utf8") as stream:
                json.dump(record, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            return str(path)
        frame = frame.tb_next
    return None


def prepare_inputs(key):
    """Read the compact original scenario, not its large historical result."""
    label, drawing_name, input_name = CASES[key]
    original = INPUTS / input_name
    network = json.loads(original.read_text(encoding="utf-8-sig"))
    assumptions = []
    for asset in network["assets"]:
        if asset["section_type"].startswith("circular"):
            section = asset["section"]
            for index, pipe in enumerate(section.get("pipes") or [section], 1):
                if not pipe.get("material") and not section.get("material"):
                    pipe["material"] = "concrete"
                    pipe["material_source"] = "explicit_TEST_case_template"
                    assumptions.append({"asset_id": asset["asset_id"], "field": f"section.pipe[{index}].material",
                                        "value": "concrete", "reason": "沿用既有算例口径；原输入未列管材，本算例显式按混凝土管计算。"})
    network["test_only"] = True
    return {
        "networks": [network], "pits": [], "excluded": [], "diagnostics": [], "test_only": True,
        "test_assumptions": assumptions,
        "input_files": [{"path": str(original.resolve()), "sha256": file_sha256(original)},
                        {"path": str((SOURCE / drawing_name).resolve()), "sha256": file_sha256(SOURCE / drawing_name)}],
        "acceptance_scope": "真实原始地形及全线既有TEST线路、纵断面与施工模板；首版闸基和独立基坑延期，原资料保留。",
        "case_name": label,
    }, SOURCE / drawing_name


def verify_project(path, expected):
    """Reopen the actual portable project, checking every copied resource."""
    from app_渠系计算前端.project_codec import ProjectCodec
    from 土石方计算.services.pipe_axis_continuity import require_result_pipe_axis_continuity
    data = ProjectCodec.read(str(path))
    state = data["earthwork_panel"]
    if state.get("resource_issues") or state["result_status"] != "READY":
        raise ValueError("保存工程的关联资料回读失败")
    payload = state["last_result"]
    require_result_pipe_axis_continuity(payload, current_inputs=state["workbench_inputs"])
    if payload["input_hash"] != expected["input_hash"] or payload["quantities"] != expected["quantities"]:
        raise ValueError("工程回读数量或输入身份变化")
    if len(payload["sections"]) != len(expected["sections"]) or len(payload["segments"]) != len(expected["segments"]):
        raise ValueError("工程回读断面或积分段遗漏")
    return {"saved_reopened": True, "quantities_exact": True, "resources_verified": True,
            "section_count": len(payload["sections"]), "segment_count": len(payload["segments"])}


def run_case(key, output, *, prepare_only=False, terrain_only=False, terrain_cache_dir=None, resume_sampling=None):
    from 土石方计算.services.workbench_calculator import DEFAULT_ACCURACY
    label = CASES[key][0]
    target = output / (label + "_原图自动净化_断面法TEST")
    target.mkdir(parents=True, exist_ok=True)
    prior_record = target / "算例输入记录.json"
    prior = json.loads(prior_record.read_text(encoding="utf8")) if resume_sampling and prior_record.is_file() else {}
    sampling_accuracy = prior.get("sampling_accuracy", prior.get("accuracy"))
    prior_terrain_path = target / "原图导入记录.json"
    prior_terrain = json.loads(prior_terrain_path.read_text(encoding="utf8")) if resume_sampling and prior_terrain_path.is_file() else {}
    sampling_binding = {"path": str(resume_sampling), "sha256": file_sha256(resume_sampling),
        "input_path": prior.get("input_path"), "input_sha256": prior.get("input_sha256"),
        "terrain_sha256": (prior_terrain.get("import_report") or {}).get("source_sha256")} if resume_sampling else None
    inputs, drawing = prepare_inputs(key)
    input_path = target / "可编辑施工输入_TEST.json"
    if not input_path.exists():
        save_new(input_path, inputs)
    elif json.loads(input_path.read_text(encoding="utf8")) != inputs:
        raise ValueError("本目录输入已变化，请使用新目录保留原成果")
    prepared = {"case": key, "name": label, "source_drawing": str(drawing), "source_sha256": file_sha256(drawing),
                "input_path": str(input_path), "input_sha256": file_sha256(input_path),
                "accuracy": dict(DEFAULT_ACCURACY), "output_dir": str(target)}
    if resume_sampling:
        prepared["sampling_accuracy"] = sampling_accuracy
        prepared["sampling_identity"] = sampling_binding
    atomic_write_json(str(target / "算例输入记录.json"), prepared)
    if prepare_only:
        return {**prepared, "status": "PREPARED"}
    if (target / "交付验收记录.json").exists():
        raise ValueError("本目录已有完整成果，请另选输出目录保留原成果")
    started = time.perf_counter()
    last_print = [None, 0.]

    def progress(stage, fraction, message):
        elapsed = time.perf_counter() - started
        record = {"case": key, "stage": stage, "fraction": fraction, "message": message, "elapsed_seconds": elapsed}
        atomic_write_json(str(target / "运行进度.json"), record)
        if stage != last_print[0] or elapsed-last_print[1] >= 30:
            print(json.dumps(record, ensure_ascii=False), flush=True)
            last_print[:] = [stage, elapsed]

    try:
        progress("terrain", 0., "核对当前原图字节并复用同源地形缓存" if terrain_cache_dir else "读取原始地形图，自动识别测点、等高线并清理其余图形")
        terrain_cache = target / "实际计算地形.npz"
        terrain_record = target / "原图导入记录.json"
        if terrain_cache_dir is not None:
            approved_cache = terrain_cache_dir / (key + "_combined_final.npz")
            tin = load_terrain(approved_cache)
            original = tin.import_report.get("original_source") or {}
            if original.get("source_sha256") != file_sha256(drawing):
                raise ValueError("缓存所绑定的原地形图与当前原图不同，不能复用")
            tin.import_report["cache_reuse"] = {"raw_source_path": str(drawing),
                "raw_source_sha256": file_sha256(drawing), "verified_raw_source_unchanged": True,
                "cache_path": str(approved_cache), "cache_sha256": file_sha256(approved_cache),
                "mesh_rebuilt": False}
            atomic_write_json(str(terrain_record), {"raw_source_sha256": file_sha256(drawing),
                "cache_sha256": file_sha256(approved_cache), "import_report": tin.import_report})
        elif terrain_cache.exists() and terrain_record.exists():
            prior = json.loads(terrain_record.read_text(encoding="utf8"))
            if prior.get("raw_source_sha256") != file_sha256(drawing) or prior.get("cache_sha256") != file_sha256(terrain_cache):
                raise ValueError("本目录已有地形与本次原图不符，请使用新目录")
            tin = load_terrain(terrain_cache)
            # Keep the original DWG identity used by the public raw-file route.
            tin.import_report = prior["import_report"]
        else:
            options = {**TERRAIN_OPTIONS, "clean_output_dir": str(target / "地形自动净化")}
            tin = load_terrain(drawing, terrain_mode="combined", terrain_options=options)
            save_terrain(tin, terrain_cache)
            tin.import_report.update(cache_path=str(terrain_cache), cache_sha256=file_sha256(terrain_cache))
            atomic_write_json(str(terrain_record), {"raw_source_sha256": file_sha256(drawing),
                "cache_sha256": file_sha256(terrain_cache), "import_report": tin.import_report})
        progress("terrain", 1., f"已自动建网：{len(tin.points):,} 顶点，{len(tin.triangles):,} 三角形")
        if terrain_only:
            return {**prepared, "status": "TERRAIN_READY", "terrain": tin.import_report}
        if not tin.import_report.get("clean_terrain"):
            from 土石方计算.io.independent_terrain import export_cached_clean_terrain
            progress("terrain_export", 0., "从已验证原图来源缓存生成干净地形图")
            export_cached_clean_terrain(tin, target / "地形自动净化", source_path=drawing)
        # The complete originals remain in the verified portable NPZ and the
        # clean drawing.  Quantity calculation needs the unchanged TIN arrays,
        # not another in-memory copy of millions of source-curve coordinates.
        tin.source_contours = []
        tin.point_source_identities = []
        tin.contour_source_identities = []
        gc.collect()
        from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
        from 土石方计算.io.section_exporter import export_section_result
        settings = dict(DEFAULT_ACCURACY)
        if resume_sampling:
            from 土石方计算.services.workbench_calculator import reassess_workbench_sampling
            if not sampling_accuracy:
                raise ValueError("已有采样缺少原始精度记录，不能按当前设置冒用")
            progress("sampling_review", 0., "按常规工程口径复核已保存的实际采样；保留全部数量与断面")
            sampled = json.loads(resume_sampling.read_text(encoding="utf8"))
            result, payload = reassess_workbench_sampling(tin, inputs, sampled,
                sampling_accuracy=sampling_accuracy,
                sampling_identity=sampling_binding,
                progress=progress)
            del sampled
        else:
            result, payload = calculate_checked_workbench(tin, inputs, progress=progress)
        settings = dict(payload["inputs"]["accuracy"])
        payload.update(test_only=True, test_assumptions=inputs["test_assumptions"], acceptance_scope=inputs["acceptance_scope"])
        if not payload["terrain"].get("clean_terrain"):
            from 土石方计算.io.independent_terrain import export_cached_clean_terrain
            progress("terrain_export", 0., "从已验证原图来源缓存生成干净地形图")
            payload["terrain"]["clean_terrain"] = export_cached_clean_terrain(
                tin, target / "地形自动净化", source_path=drawing)
        terrain_report = payload["terrain"]
        # The saved sections contain everything needed for the exports. Release
        # the large TIN and calculation evaluator before building the documents.
        del result, tin
        gc.collect()
        from 土石方计算.services.workbench_delivery import delivery_project_path, save_workbench_delivery

        package = target / "一键成果"
        paths = {"result": target / (label + "_工程量_TEST.json"),
                 "xlsx": package / "工程量.xlsx", "dxf": package / "施工断面.dxf"}
        progress("export", 0., "保存全部计算记录")
        if paths["result"].exists():
            raise ValueError("已有成果保留，请使用新目录：" + str(paths["result"]))
        export_section_result(payload, paths["result"])
        # This is the same production service called by the desktop's ordinary
        # one-click button, including its staged export and resource readback.
        save_workbench_delivery(payload, package, drawing_options=DRAWING_OPTIONS, progress=progress)
        paths["project"] = delivery_project_path(package)
        project_check = verify_project(paths["project"], payload)
        delivery = {**prepared, "status": "READY", "elapsed_seconds": time.perf_counter()-started,
                    "quantities": payload["quantities"], "sections": len(payload["sections"]),
                    "segments": len(payload["segments"]), "excluded_assets": payload["excluded_assets"],
                    "input_hash": payload["input_hash"], "accuracy": settings,
                    "convergence_history": [{k: h.get(k) for k in ("refinement", "profile_step", "section_count", "segment_count", "passed", "elapsed_seconds")} for h in payload.get("convergence_history", [])],
                    "project_readback": project_check, "delivery_service": "save_workbench_delivery",
                    "terrain": terrain_report,
                    "outputs": {k: {"path": str(p), "sha256": file_sha256(p), "bytes": p.stat().st_size} for k, p in paths.items()}}
        save_new(target / "交付验收记录.json", delivery)
        progress("complete", 1., "真实算例计算、图表及工程保存回读完成")
        return delivery
    except Exception as error:
        atomic_write_json(str(target / "本次未完成记录.json"), {"status": "FAILED", "error": str(error),
            "elapsed_seconds": time.perf_counter()-started, "diagnostics": getattr(error, "diagnostics", []),
            "actual_sampling_path": retain_calculation(error, target),
            "import_report": getattr(error, "import_report", {}), "traceback": traceback.format_exc()})
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("both", *CASES), default="both")
    parser.add_argument("--output-dir", type=Path, default=SOURCE / ("两算例_一键算量_" + datetime.now().strftime("%Y%m%d_%H%M%S")))
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--terrain-only", action="store_true")
    parser.add_argument("--terrain-cache-dir", type=Path, help="复用与当前原DWG SHA256一致的combined_final.npz地形")
    parser.add_argument("--resume-sampling", type=Path, help="复核已经保存的实际采样并出成果，不再重新算量")
    args = parser.parse_args()
    output = args.output_dir.resolve()
    if not output.is_relative_to(ROOT):
        parser.error("输出目录须在本工作区内")
    output.mkdir(parents=True, exist_ok=True)
    keys = list(CASES) if args.case == "both" else [args.case]
    if args.resume_sampling and args.case == "both":
        parser.error("恢复实际采样时须明确 --case")
    records = [run_case(key, output, prepare_only=args.prepare_only, terrain_only=args.terrain_only,
                        terrain_cache_dir=args.terrain_cache_dir.resolve() if args.terrain_cache_dir else None,
                        resume_sampling=args.resume_sampling.resolve() if args.resume_sampling else None) for key in keys]
    if not args.prepare_only and not args.terrain_only:
        records = [json.loads(path.read_text(encoding="utf8")) for key in CASES
                   if (path := output / (CASES[key][0] + "_原图自动净化_断面法TEST") / "交付验收记录.json").is_file()]
    atomic_write_json(str(output / ("准备记录.json" if args.prepare_only else "两算例交付记录.json")), records)
    print(json.dumps({"output_dir": str(output), "cases": [{"case": r["case"], "status": r["status"], "quantities": r.get("quantities")} for r in records]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
