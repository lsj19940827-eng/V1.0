"""Calculate Shuangqiao pressure-pipe earthwork from its original design files."""
from __future__ import annotations

from copy import deepcopy
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
import traceback
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf8")
OUT = ROOT / "outputs/双桥支管有压管道挖填_10m_20261016_全工作面垫层"
SOURCE = ROOT / "outputs/双桥支管有压管道挖填_10m_20261016/输入核对"
DELIVERY = OUT / "有压管道成果"
TERRAIN = SOURCE / "双桥原图_测图范围约束地形_r2.npz"
AXIS = SOURCE / "最新轴线_1双桥/最新纵剖轴线.json"
VOLUMES = ("excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, value, *, pretty=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False,
        indent=2 if pretty else None, separators=None if pretty else (",", ":"),
        default=lambda item: item.to_dict()), encoding="utf8")
    temporary.replace(path)


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare():
    from 土石方计算.adapters.workbench_sources import import_workbench_project
    from 土石方计算.services.construction_defaults import apply_assumed_construction
    from 土石方计算.services.design_profiles import normalize_design_profile
    from 土石方计算.services.network_alignment import build_ip_alignment

    raw = read(SOURCE / "双桥原始节点.json")
    nodes = raw["nodes"]
    points = [{"x": n["x"], "y": n["y"], "turn_radius": n["turn_radius"],
               "source_row": n["source_row"]} for n in nodes]
    alignment = build_ip_alignment(points, start_station=0., allow_test_radius_adjustment=False)
    assert math.isclose(alignment.end_station, raw["plan_length"], abs_tol=1e-8)
    noncut = [n for n in nodes if n["source_type"] == "定向钻"]
    assert len(noncut) == 2 and noncut[0]["name"] == noncut[1]["name"] == "遂广"
    excluded_start, excluded_end = [n["station"] for n in noncut]
    transition = next(n for previous, n in zip(nodes, nodes[1:]) if n["diameter"] != previous["diameter"])
    axis = read(AXIS)
    axis_source=Path(axis["source_dwg"])
    assert sha(axis_source)==axis["source_sha256"], "轴线源DWG已变化，请重新提取"
    profile_points = deepcopy(axis["vertices"])
    profile = normalize_design_profile(axis["design_profile"])
    assert profile["reference"] == "pipe_axis"
    terminal_delta=alignment.end_station-profile["elements"][-1]["station_end"]
    if abs(terminal_delta)<=1e-3:
        # Match a shared CAD endpoint within 1 mm coordinate precision only.
        # Preserve the original slope/elevation and record the tiny extension.
        profile["elements"][-1]["station_end"]=alignment.end_station
        profile["station_end"]=alignment.end_station
        profile=normalize_design_profile(profile)
    assert profile["elements"][0]["station_start"] <= alignment.start_station
    assert profile["elements"][-1]["station_end"] >= alignment.end_station
    source_files = [ROOT / "data/双桥支管批量计算用表.xlsx", axis_source,
                    ROOT / "联动rhino8的测试文件/20260723亭子口二期双桥支管(1).dwg", AXIS,
                    SOURCE / "测图范围边界精确裁切恢复证据_r2.json"]
    before = {str(path): sha(path) for path in source_files}
    intervals = [
        ("sq_dn900_before_hdd", "双桥DN900前段", "有压管道", 0., excluded_start, .9),
        ("sq_suiguang_hdd", "遂广定向钻", "定向钻", excluded_start, excluded_end, .9),
        ("sq_dn900_after_hdd", "双桥DN900后段", "有压管道", excluded_end, transition["station"], .9),
        ("sq_dn600", "双桥DN600", "有压管道", transition["station"], alignment.end_station, .6),
    ]
    pipes = {}
    for key, name, source_type, start, end, diameter in intervals:
        pipes[key] = {"name": name, "route_key": "shuangqiao", "structure_type": source_type,
            "start_mc": start, "end_mc": end, "D": diameter, "material_key": "球墨铸铁管",
            "section": {"earthwork_envelope_only": True, "outer_diameter": diameter, "pipe_count": 1},
            "construction": {"burial_mode": "actual_axis", "installation_mode": "buried",
                "working_space_reference": "pipe_outer", "working_space_left": .8,
                "working_space_right": .8, "excavation_slope_left": 1., "excavation_slope_right": 1.,
                "bedding_thickness": 0., "bedding_extension": 0., "target_mode": "restore_terrain",
                "pipe_seat": {"enabled": True, "material_role": "bedding", "support_angle": 120.,
                    "base_thickness": .2, "bottom_width_mode": "trench_bottom"}},
            "original_fields": {"source_workbook": source_files[0].name,
                "source_rows": [n["source_row"] for n in nodes if start <= n["station"] <= end],
                "interval_basis": "定向钻以同名两节点为起止边界；变径以第二流量段首节点为边界",
                "structure_type": source_type}}
    project = {"version": "2.0", "pressure_pipe_manager_data": {
        "routes": {"shuangqiao": {"display_name": "双桥支管", "plan_elements": alignment.elements,
            "design_profile": profile, "raw_profile_polyline": {"vertices": profile_points},
            "profile_reference": "pipe_axis", "source_files": before}}, "pipes": pipes}}
    inputs = import_workbench_project(project)
    for network in inputs["networks"]:
        for asset in network["assets"]:
            # D is retained in the original hydraulic source only. The current
            # earthwork design provides an outside envelope, not a bore.
            for field in ("inner_diameter", "wall_thickness", "lining_thickness"):
                asset["section"].pop(field, None)
    assumptions = apply_assumed_construction(inputs)
    assets = [a for n in inputs["networks"] for a in n["assets"]]
    assert len(assets) == 3 and len(inputs["excluded"]) == 1
    for asset in assets:
        assert asset["section"]["material"] == "球墨铸铁管"
        assert asset["construction"]["burial_mode"] == "actual_axis"
        assert asset["section"]["outer_diameter"] in {.9, .6}
        assert not asset["section"].get("wall_thickness") and asset["section"]["earthwork_envelope_only"]
        for group, keys in (("section", ("outer_diameter", "earthwork_envelope_only")),
                ("construction", ("working_space_reference", "working_space_left", "working_space_right",
                    "excavation_slope_left", "excavation_slope_right", "bedding_thickness", "bedding_extension", "pipe_seat"))):
            for key in keys:
                asset.setdefault("parameter_sources", {})[group + "." + key] = "本次用户明确的双桥施工参数"
        asset["quantity_scope_notes"] = ["仅计有压管道土石方；阀井、镇墩、支护、弃渣运距及管道安装等未计",
            "按用户外径仅算管外包土方；未提供真实管壁厚度，内壁不作设计，管材工程量不计"]
    inputs.update(case_name="双桥支管_有压管道_10m_顶管定向钻不计", test_only=False,
        input_files=[{"path": str(path), "sha256": before[str(path)]} for path in source_files],
        design_source={"workbook": str(source_files[0]), "workbook_sha256": before[str(source_files[0])],
            "profile_dwg": str(source_files[1]), "profile_sha256": before[str(source_files[1])],
            "profile_reference": "pipe_axis", "profile_reference_basis": "用户指定最新"+axis_source.name+"作为管中心线",
            "source_profile_end_station": profile["elements"][-1]["station_end"],
            "original_profile_end_station":axis["design_profile"]["elements"][-1]["station_end"],
            "terminal_coordinate_precision_alignment_m": terminal_delta if abs(terminal_delta)<=1e-3 else 0.,
            "route_end_station": alignment.end_station, "profile_clipping": "按真实路线末端截取，不平移或缩放原轴线"},
        quantity_basis={"design_elevation_source": "original_pressure_pipe_profile_dwg",
            "profile_reference": "pipe_axis", "construction_parameters": "user_specified_earthwork_envelope",
            "label": "双桥原始平面节点及用户确认的纵剖管轴＋原DWG地形；固定10m；仅有压管道；顶管/定向钻不计；外径0.9/0.6m，垫层铺满2.5/2.2m槽底工作面，120度包角垫层基底在管外底以下0.20m，左右工作面从管外壁各0.80m，开挖1:1，回填恢复原地面"})
    inputs["user_confirmed_construction_rules"] = [
        {"rule": "trenchless_no_earthwork_v1", "value": "顶管、定向钻不计算天然开挖、一般回填及新增填筑"},
        {"rule": "section_spacing", "sampling_mode": "fixed", "profile_step_m": 10.}]
    # The imported pressure manager retains the original uncalculated design facts.
    write(OUT / "双桥设计来源.qxproj", project, pretty=False)
    write(OUT / "本次计算输入.json", inputs, pretty=False)
    record = {"source_sha256": before, "terrain_cache_path": str(TERRAIN),
        "terrain_cache_sha256": sha(TERRAIN), "total_route_length_m": alignment.total_length,
        "included_length_m": alignment.total_length - (excluded_end - excluded_start),
        "excluded_length_m": excluded_end - excluded_start, "diameter_change_station_m": transition["station"],
        "excluded_assets": inputs["excluded"], "intervals": [dict(zip(
            ("id", "name", "source_type", "station_start", "station_end", "outer_diameter_m"), row)) for row in intervals],
        "construction_assumptions": assumptions["assumptions"], "profile_reference": "pipe_axis",
        "profile_reference_basis": inputs["design_source"]["profile_reference_basis"],
        "axis_source": deepcopy(inputs["design_source"]), "outer_diameters_m": {"DN900": .9, "DN600": .6},
        "user_construction_parameters": {"pipe_bedding_base_depth_m": .2, "support_angle_degrees": 120.,
            "pipe_bedding_width_mode": "trench_bottom", "pipe_bedding_side_closure": "垫层铺满整个槽底工作面；顶面高程由120°包角点确定，扣除与管外包络重合部分",
            "derived_bedding_bottom_width_m": {"DN900": 2.5, "DN600": 2.2},
            "working_space_left_m": .8, "working_space_right_m": .8,
            "working_space_reference": "pipe_outer", "excavation_slope_left": 1., "excavation_slope_right": 1.,
            "trench_bottom_widths_m": {"DN900": 2.5, "DN600": 2.2}},
        "pipe_wall_quantities_excluded": True,
        "status": "PREPARED", "quantity_status": "按已给设计及施工参数计算土石方"}
    write(OUT / "计算范围与施工依据.json", record)
    return inputs, record


def calculate():
    from 土石方计算.io.independent_terrain import load_terrain
    from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench
    from 土石方计算.services.workbench_calculator import DEFAULT_ACCURACY
    from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT
    inputs, record = prepare()
    started = time.monotonic()
    last = [0.]
    def progress(phase, fraction, message):
        value = {"phase": phase, "fraction": fraction, "message": message,
                 "elapsed_seconds": round(time.monotonic() - started, 1)}
        write(OUT / "运行进度.json", value)
        if time.monotonic() - last[0] >= 12 or fraction == 1:
            print(json.dumps(value, ensure_ascii=False), flush=True)
            last[0] = time.monotonic()
    tin = load_terrain(TERRAIN, terrain_mode="combined")
    tin.import_report = read(SOURCE / "测图范围约束地形导入记录_r2.json")
    tin.import_report.update(cache_path=str(TERRAIN), cache_sha256=sha(TERRAIN))
    terrain_request = {"path": str(TERRAIN), "terrain_mode": "combined", "terrain_options": {},
        "identity": {"path": str(TERRAIN), "sha256": sha(TERRAIN)}}
    accuracy = {**DEFAULT_ACCURACY, "sampling_mode": "fixed", "profile_step": 10.}
    code_paths = [ROOT / relative for relative in (
        "土石方计算/services/network_section_calculator.py", "土石方计算/services/section_geometry.py",
        "土石方计算/services/workbench_calculator.py", "土石方计算/services/earthwork_scope.py",
        "土石方计算/services/workbench_identity.py", "土石方计算/adapters/workbench_sources.py")]
    implementation = {str(path.relative_to(ROOT)): sha(path) for path in code_paths}
    try:
        result, payload = calculate_checked_workbench(tin, inputs, accuracy=accuracy,
            terrain_request=terrain_request, progress=progress)
    except Exception as error:
        # Preserve completed physical cuts for reviewing a failed support
        # assumption. This diagnostic is explicitly ineligible for delivery.
        frame = error.__traceback__
        while frame is not None:
            candidate = frame.tb_frame.f_locals.get("payload")
            if frame.tb_frame.f_code.co_name == "_finalize_workbench" and isinstance(candidate, dict):
                diagnostic = deepcopy(candidate)
                diagnostic.update(status="SUPPORT_REVIEW_REQUIRED", publishable=False,
                    support_validation={"passed": False, "diagnostics": getattr(error, "diagnostics", [])},
                    quantity_basis=inputs["quantity_basis"],
                    inputs={"workbench": inputs, "accuracy": accuracy, "calculation_contract": COMPUTATION_CONTRACT},
                    implementation_sha256=implementation,
                    diagnostic_note="实际断面和积分已计算；未通过支承校核，不能作为最终工程量导出")
                write(OUT / "新DWG轴线_待支承复核_实际断面.json", diagnostic, pretty=False)
                break
            frame = frame.tb_next
        raise
    assert all(sha(ROOT / relative) == digest for relative, digest in implementation.items()), "计算期间核心程序有变化，须用当前程序重新计算"
    payload["implementation_sha256"] = implementation
    assert payload["status"] == "READY" and payload["calculation_contract"] == COMPUTATION_CONTRACT
    assert payload["validation"]["sampling_mode"] == "fixed" and not payload.get("test_only")
    assert len(payload["rows"]) == 3 and len(payload["excluded_assets"]) == 1
    cut = payload["excluded_assets"][0]
    assert all(not (s["station_start"] < cut["station_end"] - 1e-7 and
                    s["station_end"] > cut["station_start"] + 1e-7) for s in payload["segments"])
    assert max(s["station_end"] - s["station_start"] for s in payload["segments"]) <= 10. + 1e-7
    assert math.isclose(sum(s["length"] for s in payload["segments"]), record["included_length_m"], abs_tol=1e-6)
    for key in VOLUMES:
        assert math.isclose(sum(s[key] for s in payload["segments"]), payload[key], rel_tol=1e-11, abs_tol=1e-6)
        assert math.isclose(sum(s[key] for s in payload["rows"]), payload[key], rel_tol=1e-11, abs_tol=1e-6)
    assert math.isclose(payload["total_fill_volume"], payload["backfill_volume"] + payload["embankment_volume"], abs_tol=1e-7)
    assert all(sha(path) == digest for path, digest in record["source_sha256"].items())
    write(OUT / "当前计算结果.json", payload, pretty=False)
    summary = {**record, "status": "CALCULATED", "calculation_contract": COMPUTATION_CONTRACT,
        "input_hash": payload["input_hash"], "accuracy": accuracy,
        "section_count": len(payload["sections"]), "segment_count": len(payload["segments"]),
        "volumes": {key: payload[key] for key in VOLUMES}, "rows": payload["rows"],
        "validation": payload["validation"], "support_validation": payload["support_validation"],
        "implementation_sha256": implementation,
        "elapsed_seconds": time.monotonic() - started}
    write(OUT / "计算摘要.json", summary)
    print(json.dumps({k: summary[k] for k in ("status", "volumes", "section_count", "segment_count", "elapsed_seconds")}, ensure_ascii=False), flush=True)


def save_engineering():
    from app_渠系计算前端.earthwork.project_resources import prepare_project_resources
    from app_渠系计算前端.project_codec import ProjectCodec
    from 土石方计算.io.section_exporter import export_section_result
    from 土石方计算.services.network_section_calculator import section_result_publishable
    payload = read(OUT / "当前计算结果.json")
    assert section_result_publishable(payload)
    DELIVERY.mkdir(parents=True, exist_ok=True)
    drawing_options = {"interval": 10., "all_sections": True, "paper": "A1", "scale": 0,
        "include_plan": True, "include_profile": True}
    drawing = DELIVERY / "施工断面.dxf"
    export_section_result(payload, drawing, drawing_options=drawing_options)
    state = {"schema_version": "1.0", "kind": "section_workbench", "project_id": str(uuid.uuid4()),
        "workbench_inputs": deepcopy(payload["inputs"]["workbench"]), "terrain": deepcopy(payload["terrain"]),
        "terrain_mode": "combined", "terrain_options": deepcopy(payload["terrain"].get("terrain_options", {})),
        "settings": deepcopy(payload["inputs"]["accuracy"]), "last_result": payload, "result_status": "READY",
        "source_project_hash": None, "drawing_options": drawing_options, "last_delivery_path": str(DELIVERY),
        "output_directory": str(OUT)}
    project = DELIVERY / "算量工程.qxproj"
    saved = prepare_project_resources({"version": "2.0", "earthwork_panel": state}, project)
    write(project, saved, pretty=False)
    reopened = ProjectCodec.read(str(project))["earthwork_panel"]
    assert reopened["result_status"] == "READY" and not reopened.get("resource_issues")
    assert reopened["last_result"]["input_hash"] == payload["input_hash"]
    assert reopened["settings"]["profile_step"] == 10. and reopened["settings"]["sampling_mode"] == "fixed"
    for key in VOLUMES:
        assert reopened["last_result"][key] == payload[key]
    write(OUT / "工程图纸保存核对.json", {"status": "SAVED", "input_hash": payload["input_hash"],
        "project_readback": True, "source_resources_complete": True, "fixed_spacing_m": 10.,
        "project_sha256": sha(project), "drawing_sha256": sha(drawing),
        "dxf_audit": read(drawing.with_suffix(".dxf.audit.json"))})
    print("施工图和可重开工程已保存，固定10m设置、全部数量及关联资源回读一致。", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save-engineering", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    try:
        if args.save_engineering:
            save_engineering()
        elif args.prepare_only:
            prepare()
            print("本次来源、计量范围和用户施工参数已准备。", flush=True)
        else:
            calculate()
    except Exception as error:
        write(OUT / "失败记录.json", {"status": "FAILED", "type": type(error).__name__, "message": str(error),
            "diagnostics": getattr(error, "diagnostics", []), "traceback": traceback.format_exc()})
        raise
