"""真实 125354 点与 500 个施工区间的原生性能基准；仅准备输入时不启动 Rhino。"""

from __future__ import annotations

import argparse
from copy import deepcopy
import ctypes
from ctypes import wintypes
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

from shapely.geometry import MultiPoint, Polygon
from shapely.ops import unary_union
from 土石方计算.adapters.source_adapters import load_batch_sample
from 土石方计算.services.construction_templates import apply_test_profile, prepare_assets
from 土石方计算.services.contracts import content_hash, validate_snapshot
from 土石方计算.services.impact_planner import plan_incremental_recompute


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def prepare(output):
    terrain_path = ROOT / "integrations/rhino8/test_output/terrain_extract/terrain_source_subset.json"
    source = json.loads(terrain_path.read_text(encoding="utf-8"))
    points = source["points"]
    if len(points) != 125354 or len({tuple(p) for p in points}) != 125354:
        raise ValueError("真实地形点规模或唯一性已改变，不能沿用此基准名")
    audit = json.loads((ROOT / "土石方计算/tests/fixtures/rhino8_source_audit/luojisi_source_audit.json").read_text(encoding="utf-8"))
    excel_path = Path(audit["source_path"])
    dwg_path = ROOT / "联动rhino8的测试文件/罗寂寺支渠（管）地形.dwg"
    if digest(excel_path) != audit["source_sha256"] or digest(dwg_path) != source["source"]["sha256"]:
        raise ValueError("原始 DWG/Excel 与已核对来源摘要不一致")
    imported = load_batch_sample(excel_path)
    records = {r["source_row"]: r for item in imported["assets"] for r in item["original_fields"]["records"]}
    first, last = records[6], records[7]
    length = math.hypot(last["x"] - first["x"], last["y"] - first["y"])
    start = float(first["derived_chord_station"])
    plan = [{"x": p["x"], "y": p["y"], "station": s}
            for p, s in ((first, start), (last, start + length))]
    raw_asset = {"asset_id": "real-performance-500-spans", "name": "真实地形500区间性能TEST样段",
                 "kind": "open_channel", "section_type": "rectangular_channel", "section": {},
                 "construction": {}, "enabled": True,
                 "alignment": {"plan_points": plan, "profile_points": []},
                 "original_fields": {"records": deepcopy([first, last]), "source": deepcopy(imported["source"])}}
    asset = apply_test_profile([raw_asset], profile={"constant_ground_elevation": 410.,
        "open_invert_depth": 1.5, "profile_id": "real_125k_500_spans_performance_v1"})[0]
    design = [{"station": p["station"], "elevation": 408.5} for p in plan]
    asset["alignment"]["profile_points"] = design
    asset["test_overrides"].update(profile_points=deepcopy(design),
        design_elevation_basis="explicit_constant_test_design_not_ground_sample",
        plan_assumption="原表第6至7行两个真实端点间的直线TEST段，均分500施工区间；分点是构造点而非新增实测点")
    z_min, z_max = min(p[2] for p in points), max(p[2] for p in points)
    settings = {"base_z": min(z_min, 405.) - 1., "clip_top_z": max(z_max, 412.) + 1.,
                "section_max_spacing": math.nextafter(length / 500., math.inf), "arc_segments": 64,
                "linear_tolerance": 0.001, "volume_absolute_tolerance": 0.001,
                "section_relative_tolerance": 0.005}
    snapshot = {"schema_version": "1.0", "project_id": "luojisi-real-125k-performance-test",
                "snapshot_id": "real_125354_points_500_spans", "revisions": {"terrain": 1, "design": 1, "construction": 1},
                "coordinate_reference": {"units": "m", "horizontal": "source_plan_coordinates_unverified_CRS",
                    "vertical": "source_DWG_elevation_unverified_datum"},
                "terrain": {"mesh_path": str(output / "terrain_mesh.json"), "source_points_file": str(terrain_path),
                    "source_points_sha256": digest(terrain_path), "source_dwg_sha256": source["source"]["sha256"]},
                "settings": settings, "assets": prepare_assets([asset], settings), "test_only": True,
                "source_notes": {"xlsx_sha256": audit["source_sha256"], "source_rows": [6, 7], "length_m": length,
                    "actual_plan_control_points": 2, "test_construction_intervals": 500,
                    "design": "全部设计高程和施工参数为明确TEST输入；仅真实地形XYZ和原始端点来自工程资料"}}
    sections = snapshot["assets"][0]["geometry_sections"]
    if len(sections) != 501:
        raise ValueError("500区间准备失败，实际断面数：" + str(len(sections)))
    context, recompute = plan_incremental_recompute(snapshot, force_full=True)
    footprint = unary_union([Polygon(r) for r in context["asset_domains"][asset["asset_id"]]["footprints"]])
    source_hull = MultiPoint([p[:2] for p in points]).convex_hull
    if not source_hull.covers(footprint):
        raise ValueError("施工域超出已提取真实点凸包，不得通过补造地形完成性能基准")
    snapshot["input_hash"] = content_hash({key: snapshot[key] for key in ("terrain", "assets", "settings", "coordinate_reference")})
    snapshot.update(reuse_context=context, incremental_plan=recompute)
    if not validate_snapshot(snapshot)["valid"]:
        raise ValueError("性能冻结输入未通过合同检查")
    save_json(output / "snapshot.json", snapshot)
    preparation = {"test_only": True, "status": "PREPARED_NOT_EXECUTED", "input_hash": snapshot["input_hash"],
        "snapshot_sha256": digest(output / "snapshot.json"), "source_points_path": str(terrain_path),
        "source_points_sha256": digest(terrain_path), "source_dwg_path": str(dwg_path), "source_dwg_sha256": digest(dwg_path),
        "source_excel_path": str(excel_path), "source_excel_sha256": digest(excel_path),
        "source_vertex_count": len(points), "source_breakline_count": len(source["breaklines"]),
        "source_height_range": [z_min, z_max], "source_boundary": source.get("boundary"), "source_hole_count": len(source.get("holes", [])),
        "real_endpoint_rows": [6, 7], "actual_control_point_count": 2, "line_length_m": length,
        "construction_interval_count": 500, "construction_section_count": 501,
        "scope_note": "500个连续施工区间，1个建筑物；不冒充500个独立建筑物或桌面交互性能",
        "coverage_precheck": "施工域完全位于真实点凸包内；最终原生网格覆盖仍由正式计算检查",
        "target_total_wall_seconds": 120., "native_executed": False}
    save_json(output / "preparation.json", preparation)
    return snapshot, source, preparation


def validate_result_intervals(result, snapshot):
    """按冻结断面逐项核对区间身份，不能用集合去重掩盖重复成果。"""
    assets = snapshot["assets"]
    if len(assets) != 1 or assets[0]["asset_id"] != "real-performance-500-spans":
        raise ValueError("冻结性能输入的单资产身份已改变")
    asset = assets[0]
    asset_id = asset["asset_id"]
    sections = asset["geometry_sections"]
    if len(sections) != 501:
        raise ValueError("冻结性能输入应恰有501个断面")
    rows = result.get("rows")
    if not isinstance(rows, list) or len(rows) != 500:
        raise ValueError("原生成果应恰有500条施工区间记录")
    expected = {asset_id + ":" + str(index): (sections[index]["station"], sections[index + 1]["station"])
                for index in range(500)}
    identifiers = [row.get("segment_id") for row in rows]
    if any(not isinstance(identifier, str) for identifier in identifiers) or len(set(identifiers)) != 500:
        raise ValueError("原生施工区间ID缺失或重复")
    if set(identifiers) != set(expected):
        raise ValueError("原生成果未逐项覆盖500个连续施工区间")
    if result.get("processed_asset_ids") != [asset_id]:
        raise ValueError("原生成果的已计算资产与冻结单资产不一致")
    for row in rows:
        if row.get("asset_id") != asset_id or row.get("participants") != [asset_id]:
            raise ValueError("原生施工区间的资产归属或参与资产不一致")
        stations = expected[row["segment_id"]]
        for key, station in zip(("station_start", "station_end"), stations):
            actual = row.get(key)
            # 仅容纳JSON浮点往返差异；不沿用工程几何容差放宽区间身份。
            if (isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isfinite(actual)
                    or not math.isclose(actual, station, rel_tol=0., abs_tol=1e-9)):
                raise ValueError("原生施工区间桩号与冻结断面不一致：" + row["segment_id"] + "/" + key)
    return {"actual_result_cells": len(rows), "unique_result_cell_ids": len(set(identifiers)),
            "result_asset_ownership_matches": True, "result_stations_match_prepared_sections": True}


class MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
        "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]


def monitor_native(arguments, log_path, timeout):
    """仅查询本任务进程内存，不使用桌面、窗口、键鼠或截图接口。"""
    kernel, psapi = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("psapi", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD]
    peak_working, peak_commit = 0, 0
    started = time.perf_counter()
    environment = dict(os.environ)
    environment.pop("QX_GEOMETRY_DIAGNOSTICS", None)
    with Path(log_path).open("wb") as log:
        process = subprocess.Popen(arguments, stdout=log, stderr=subprocess.STDOUT, env=environment,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        handle = kernel.OpenProcess(0x0400 | 0x0010, False, process.pid)
        if not handle:
            process.kill()
            process.wait()
            raise OSError("无法读取本任务的进程内存计数")
        timed_out = False
        try:
            while True:
                counter = MemoryCounters()
                counter.cb = ctypes.sizeof(counter)
                if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counter), counter.cb):
                    peak_working = max(peak_working, counter.PeakWorkingSetSize)
                    peak_commit = max(peak_commit, counter.PeakPagefileUsage)
                if process.poll() is not None:
                    break
                if time.perf_counter() - started > timeout:
                    timed_out = True
                    process.kill()
                    process.wait()
                    break
                time.sleep(0.1)
        finally:
            kernel.CloseHandle(handle)
            if process.poll() is None:
                process.kill()
                process.wait()
    return {"exit_code": process.returncode, "wall_seconds": time.perf_counter() - started,
            "peak_working_set_bytes": peak_working, "peak_commit_bytes": peak_commit, "timed_out": timed_out}


def hardware():
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
        cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [(n, ctypes.c_ulonglong) for n in
            ("total_physical", "available_physical", "total_pagefile", "available_pagefile", "total_virtual", "available_virtual", "extended_virtual")]
    memory = MemoryStatus()
    memory.length = ctypes.sizeof(memory)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory))
    return {"cpu": cpu, "logical_processors": os.cpu_count(), "physical_memory_bytes": memory.total_physical,
            "windows_version": list(sys.getwindowsversion()[:3])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--rhino-system", default=r"F:\Program Files\Rhino 8\System")
    parser.add_argument("--timeout", type=float, default=180., help="单个原生进程终止上限；不会改变120秒通过阈值")
    args = parser.parse_args()
    if os.name != "nt":
        raise ValueError("本基准记录 Windows 本机 Rhino 运行环境")
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    if (output / "terrain_mesh.json").exists() or (output / "result").exists():
        raise ValueError("已有原生执行成果，请使用新的性能验收目录")
    start = time.perf_counter()
    snapshot, source, prepared = prepare(output)
    if args.prepare_only:
        print(json.dumps(prepared, ensure_ascii=False, indent=2))
        return 0
    binaries = output / "_native_bin"
    binaries.mkdir(exist_ok=True)
    for name in ("QxNativeRunner.exe", "QxEarthwork.Rhino8.rhp", "plugin-manifest.json"):
        shutil.copy2(ROOT / "integrations/rhino8/build" / name, binaries / name)
    runner = binaries / "QxNativeRunner.exe"
    manifest = json.loads((binaries / "plugin-manifest.json").read_text(encoding="utf-8-sig"))
    runner_hash = digest(runner)
    plugin_hash = digest(binaries / "QxEarthwork.Rhino8.rhp")
    if runner_hash != manifest["runner_sha256"] or plugin_hash != manifest["plugin_sha256"]:
        raise ValueError("冻结原生执行器或插件与构建清单不符")
    report = {**prepared, "native_executed": True, "status": "RUNNING", "runner_sha256": runner_hash,
              "plugin_sha256": plugin_hash, "build_manifest_sha256": digest(binaries / "plugin-manifest.json"),
              "hardware": hardware(), "rhino_build_version": manifest["rhino_version"],
              "desktop_visual_acceptance": False, "native_calculation_passed": False, "performance_passed": False,
              "total_wall_time_scope": "从输入准备开始，包含冻结输入、复制内核、两次原生进程冷启动、建网、500区间计算及主要成果检查；不含末尾来源/内核摘要复核及报告写盘",
              "native_process_time_scope": "terrain_process与calculation_process分别从进程创建前计时至退出清理后，包含各自Rhino冷启动及最多0.1秒轮询延迟",
              "memory_scope": "分别记录建网与计算两个原生进程的系统峰值工作集和峰值提交量，0.1秒轮询；不包含Python父进程，也不是整机总峰值或两个峰值之和",
              "fixed_edge_check_scope": "本冻结真实地形要求125009条源约束直接成网格边；此项不替代通用地形对合法共线分裂链的验收"}
    try:
        report["terrain_process"] = monitor_native([str(runner), args.rhino_system, "terrain-json", prepared["source_points_path"],
            str(output / "terrain_mesh.json")], output / "terrain-native.log", args.timeout)
        if report["terrain_process"]["exit_code"] != 0:
            raise RuntimeError("全体真实高程点的原生建网失败或超时")
        mesh = json.loads((output / "terrain_mesh.json").read_text(encoding="utf-8"))
        vertices = [tuple(p) for p in mesh["vertices"]]
        source_constraints = {tuple(sorted((tuple(a), tuple(b)))) for line in source["breaklines"]
                              for a, b in zip(line, line[1:])}
        report.update(terrain_vertex_count=len(vertices), terrain_face_count=len(mesh["faces"]),
                      terrain_used_vertex_count=len({index for face in mesh["faces"] for index in face}),
                      fixed_edge_count=len(source_constraints), exact_xyz_preserved=False, missing_fixed_edges=None,
                      native_terrain_seconds=mesh.get("native_seconds"), native_rhino_version=mesh.get("native_version"))
        if len(source_constraints) != 125009:
            raise ValueError("冻结真实来源的125009条约束边规模已改变")
        lookup = {p: i for i, p in enumerate(vertices)}
        if len(vertices) != len(source["points"]) or set(vertices) != {tuple(p) for p in source["points"]}:
            raise ValueError("原生地形未逐点保留全部真实 XYZ")
        report["exact_xyz_preserved"] = True
        constraints = {tuple(sorted((lookup[tuple(a)], lookup[tuple(b)]))) for line in source["breaklines"]
                       for a, b in zip(line, line[1:])}
        edges = {tuple(sorted((face[i], face[(i + 1) % 3]))) for face in mesh["faces"] for i in range(3)}
        report["missing_fixed_edges"] = len(constraints - edges)
        if report["missing_fixed_edges"]:
            raise ValueError("原生地形遗漏真实特征约束边")
        snapshot["terrain"]["mesh_sha256"] = digest(output / "terrain_mesh.json")
        snapshot["input_hash"] = content_hash({key: snapshot[key] for key in ("terrain", "assets", "settings", "coordinate_reference")})
        snapshot["reuse_context"], snapshot["incremental_plan"] = plan_incremental_recompute(snapshot, force_full=True)
        save_json(output / "snapshot.json", snapshot)
        report["final_input_hash"] = snapshot["input_hash"]
        if digest(runner) != runner_hash:
            raise ValueError("固定执行器在基准期间改变")
        report["calculation_process"] = monitor_native([str(runner), args.rhino_system, "calculate", str(output / "snapshot.json"),
            str(output / "result"), str(output), "real-performance-document"], output / "calculation-native.log", args.timeout)
        if report["calculation_process"]["exit_code"] != 0:
            raise RuntimeError("500区间完整原生计算失败或超时")
        results = list((output / "result").glob("result-*.json"))
        if len(results) != 1:
            raise ValueError("没有唯一的完整性能计算结果")
        result = json.loads(results[0].read_text(encoding="utf-8"))
        if result.get("engine_sha256") != runner_hash or result.get("test_only") is not True:
            raise ValueError("原生身份或 TEST 标识不一致")
        if result.get("input_hash") != snapshot["input_hash"]:
            raise ValueError("原生成果未绑定最终冻结输入")
        if digest(result["model_path"]) != result["model_sha256"]:
            raise ValueError("性能算例3DM摘要不一致")
        if not all(result["validation"].get(key) is True for key in (
                "closed_solids", "nonnegative_volumes", "topology_valid", "section_check_passed", "overlap_resolved")):
            raise ValueError("500区间原生结果校验未全部通过")
        report["actual_result_cells"] = len(result.get("rows", []))
        report.update(validate_result_intervals(result, snapshot))
        report.update(native_calculation_passed=True, result_path=str(results[0]), result_sha256=digest(results[0]),
                      model_sha256=result["model_sha256"], final_snapshot_sha256=digest(output / "snapshot.json"),
                      totals=result["totals"], runtime_performance=result["performance"], actual_result_cells=len(result["rows"]))
        report["status"] = "COMPLETED"
    except Exception as error:
        report.update(status="FAILED", error=str(error))
        raise
    finally:
        report["total_wall_seconds"] = time.perf_counter() - start
        report["performance_passed"] = report["native_calculation_passed"] and report["total_wall_seconds"] <= 120.
        report["source_hashes_unchanged"] = (digest(prepared["source_dwg_path"]) == prepared["source_dwg_sha256"]
            and digest(prepared["source_excel_path"]) == prepared["source_excel_sha256"]
            and digest(prepared["source_points_path"]) == prepared["source_points_sha256"])
        report["fixed_binaries_unchanged"] = (digest(runner) == runner_hash
            and digest(binaries / "QxEarthwork.Rhino8.rhp") == plugin_hash)
        report["passed"] = (report["native_calculation_passed"] and report["performance_passed"]
            and report["source_hashes_unchanged"] and report["fixed_binaries_unchanged"])
        save_json(output / "performance-acceptance.json", report)
        print(json.dumps({key: report[key] for key in ("status", "native_calculation_passed", "performance_passed", "total_wall_seconds", "passed")}, ensure_ascii=False))
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
