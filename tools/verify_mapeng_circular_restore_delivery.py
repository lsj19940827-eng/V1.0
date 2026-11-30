"""Independent acceptance for Mapeng circular culverts restored to original ground.

The previous compact result is read in its own baseline process.  Saved-project,
relocation, widget and native Excel checks then run in separate processes.  No
calculation, publication, delivery rewrite or long readiness wait occurs here.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gc
import hashlib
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
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf8")
import verify_mapeng_full_delivery as base

OUT = ROOT / "outputs/马鹏全线圆管涵回填修订_20261016"
PREVIOUS = ROOT / "outputs/马鹏全线新规则重算_20261016"
DELIVERY = OUT / "全线成果"
EVIDENCE = OUT / "验收证据"
PROJECT = DELIVERY / "算量工程.qxproj"
CONTRACT = "workbench_engineering_sections_4.2_circular_culvert_restore_with_support_fill"
BASELINE = OUT / "准备核查/前版全线数量与几何签名.json"
VOLUME_KEYS = base.VOLUME_KEYS
INVARIANT_VOLUMES = ("concrete_volume", "bedding_volume", "embankment_volume")
EXCAVATION_PROOF = OUT / "准备核查/圆涵开挖净量微差独立几何积分证明.json"
read, write, sha, ensure, close = base.read, base.write, base.sha, base.ensure, base.close


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode("utf8")).hexdigest()


def metrics(section, role):
    value = section.get("roles", {}).get(role, {})
    return {key: value.get(key, 0.) for key in ("area", "first_moment_u", "weighted_area")}


def weighted_area(region, curvature_right):
    """Integrate the absolute curved-section Jacobian, including tight bends."""
    from shapely.geometry import box
    if region.is_empty:
        return 0.
    curvature = -float(curvature_right)
    if curvature == 0.:
        return region.area
    left, bottom, right, top = region.bounds
    singular = -1. / curvature
    parts = [region]
    if left < singular < right:
        parts = [region.intersection(box(left - 1., bottom - 1., singular, top + 1.)),
                 region.intersection(box(singular, bottom - 1., right + 1., top + 1.))]
    return math.fsum(abs(part.area + curvature * part.area * part.centroid.x)
                     for part in parts if not part.is_empty)


def section_signature(section):
    return {"section_id": section["section_id"], "asset_id": section["asset_id"],
            "station": section["station"], "side": section.get("side"),
            "metrics": {role: metrics(section, role) for role in
                        ("excavation", "backfill", "embankment", "concrete", "bedding")},
            "structure_sha256": digest(section.get("structure_geometry")),
            "construction_floor_sha256": digest(section.get("construction_floor")),
            "ground_points_sha256": digest(section.get("ground_points")),
            "center_tangent_sha256": digest([section.get("center_xy"), section.get("tangent")]),
            "role_geometry_sha256": {role: digest(section.get("roles", {}).get(role, {}).get("geometry"))
                                     for role in ("excavation", "backfill", "embankment")},
            "construction_geometry_sha256": {role: digest(value) for role, value in
                                             section.get("construction_geometry", {}).items()}}


def support_geometry_signatures(payload, circle_ids):
    from shapely.geometry import Polygon, shape, mapping
    shapes = {}
    for section in payload["sections"]:
        if section["asset_id"] not in circle_ids:
            continue
        ground = section["ground_points"]
        bottom = shape(section["domain"]).bounds[1]
        soil = Polygon([(ground[0][0], bottom), (ground[-1][0], bottom), *reversed(ground)])
        target = shape(section["construction_geometry"]["target"])
        shapes[section["section_id"]] = {
            "asset_id": section["asset_id"], "station": section["station"],
            "original_target_above_ground": mapping(target.difference(soil)),
            "original_net_embankment": section["roles"]["embankment"]["geometry"]}
    return shapes


def stage_baseline():
    source = PREVIOUS / "全线当前计算结果.json"
    ensure(source.is_file(), "前版紧凑计算结果不存在")
    source_sha = sha(source)
    if BASELINE.exists():
        cached = read(BASELINE)
        ensure(cached.get("source_sha256") == source_sha, "已提取的前版签名与前版字节不符")
        if "circular_support_geometries" in cached:
            print("前版轻量签名及支承几何已存在，来源字节核对通过。", flush=True)
            return
        # The support issue was discovered after the original thin extract.
        # Add exact prior above-ground shapes in one isolated read, so every
        # later acceptance process can avoid opening the large prior result.
        payload = read(source)
        circle_ids = set(cached["circular_culvert_asset_ids"])
        shapes = support_geometry_signatures(payload, circle_ids)
        cached["circular_support_geometries"] = shapes
        del payload
        gc.collect()
        write(BASELINE, cached, pretty=False)
        print(json.dumps({"status": "PASS", "baseline": str(BASELINE),
                          "support_geometry_section_count": len(shapes), "size": BASELINE.stat().st_size},
                         ensure_ascii=False), flush=True)
        return
    payload = read(source)
    assets = [a for n in payload["inputs"]["workbench"]["networks"] for a in n["assets"]]
    circles = [a for a in assets if a["section_type"] == "circular_culvert"]
    ensure(len(assets) == 69 and len(circles) == 5 and not payload.get("test_only"), "前版全线范围异常")
    rows = payload.get("rows", payload["assets"])
    asset_lookup = {a["asset_id"]: a for a in assets}
    record = {"schema": "mapeng_previous_quantity_geometry_signatures_1.0", "status": "PASS",
              "source_path": str(source), "source_sha256": source_sha,
              "input_hash": payload["input_hash"], "contract": payload["calculation_contract"],
              "asset_count": len(assets), "section_count": len(payload["sections"]),
              "segment_count": len(payload["segments"]),
              "quantities": {key: payload[key] for key in VOLUME_KEYS},
              "rows": [{"asset_id": row["asset_id"], "name": row.get("name"),
                        "section_type": asset_lookup[row["asset_id"]]["section_type"],
                        "station_start": row["station_start"], "station_end": row["station_end"],
                        **{key: row[key] for key in VOLUME_KEYS}} for row in rows],
              "circular_culvert_asset_ids": [a["asset_id"] for a in sorted(circles, key=lambda x: x["station_start"])],
              "asset_geometry_sha256": {a["asset_id"]: digest({key: a.get(key) for key in
                  ("section", "design_profile", "profile_points", "source_identity", "original_fields")}) for a in assets},
              "sections": {s["section_id"]: section_signature(s) for s in payload["sections"]},
              "segment_references_sha256": digest([{key: s.get(key) for key in
                  ("asset_id", "station_start", "station_end", "mid_station", "start_section_id",
                   "mid_section_id", "end_section_id")} for s in payload["segments"]]),
              "previous_delivery_files": base.manifest(PREVIOUS / "全线成果")}
    record["circular_support_geometries"] = support_geometry_signatures(payload, {a["asset_id"] for a in circles})
    del payload, assets, rows, circles, asset_lookup
    gc.collect()
    write(BASELINE, record, pretty=False)
    print(json.dumps({"status": "PASS", "baseline": str(BASELINE),
                      "asset_count": record["asset_count"], "section_count": record["section_count"],
                      "size": BASELINE.stat().st_size}, ensure_ascii=False), flush=True)


_basic_result_summary = base.result_summary


def restored_summary(project):
    """Check full scope plus the changed construction rule, without recomputing."""
    from shapely.geometry import Polygon, shape, box
    from shapely.ops import unary_union
    from 土石方计算.services.workbench_identity import COMPUTATION_CONTRACT
    ensure(COMPUTATION_CONTRACT == CONTRACT, "当前主程序不是本次4.2圆涵恢复地面规则")
    ensure(project["earthwork_panel"]["last_result"].get("calculation_contract") == CONTRACT,
           "保存结果不是本次4.2圆涵恢复地面规则")
    summary = _basic_result_summary(project)
    previous = read(BASELINE)
    payload = project["earthwork_panel"]["last_result"]
    ensure(EXCAVATION_PROOF.is_file(), "本次实际接头净开挖微差缺少独立几何积分证明")
    excavation_proof = read(EXCAVATION_PROOF)
    ensure(excavation_proof.get("status") == "PASS" and
           excavation_proof.get("physical_raw_excavation_unchanged") is True and
           excavation_proof.get("changed_net_sections_all_actual_overlap") is True,
           "净开挖差异未通过物理毛几何及实际重叠来源核对")
    ensure(excavation_proof["new_input_hash"] == payload["input_hash"], "净开挖证明不属于本次输入")
    ensure(sha(OUT / "全线计算摘要.json") == excavation_proof["sources"]["new_summary_sha256"], "净开挖证明对应摘要已改变")
    ensure(sha(OUT / "全线当前计算结果.json") == excavation_proof["sources"]["new_payload_sha256"], "净开挖证明对应计算快照已改变")
    old_exact_path = OUT / "准备核查/前版圆涵开挖几何专用.json"
    ensure(sha(old_exact_path) == excavation_proof["sources"]["old_exact_sections_sha256"], "前版毛开挖精确几何已改变")
    old_exact = read(old_exact_path)["sections"]
    approved_excavation_changes = {r["section_id"]: r for r in excavation_proof["changed_sections"]}
    support = payload.get("support_validation", {})
    ensure(support.get("passed") is True and support.get("axis_and_original_terrain_unchanged") is True,
           "全线真实埋管/暗涵支承门槛未通过")
    ensure(support.get("supported_by_counted_embankment_contacts", 0) > 0,
           "低地形圆涵的实际填筑支承未被记录")
    ensure(isinstance(support.get("minimum_ground_above_support_m"), (int, float)) and
           support["minimum_ground_above_support_m"] < 0., "低地形真实负支承高差未保留")
    assets = [a for n in payload["inputs"]["workbench"]["networks"] for a in n["assets"]]
    asset_lookup = {a["asset_id"]: a for a in assets}
    circles = [a for a in assets if a["section_type"] == "circular_culvert"]
    circle_ids = {a["asset_id"] for a in circles}
    ensure(len(circles) == 5 and circle_ids == set(previous["circular_culvert_asset_ids"]), "本次5段圆涵范围改变")
    ensure(len(payload["sections"]) == previous["section_count"] == 7292, "本次未保留全部7292计算断面")
    ensure(len(payload["segments"]) == previous["segment_count"], "本次积分段引用结构改变")
    mapping = []
    for asset in circles:
        ensure(asset.get("construction", {}).get("target_mode") == "restore_terrain", "圆涵仍留有管顶开放切槽：" + asset["asset_id"])
        records = asset.get("original_fields", {}).get("records", [])
        source_types = sorted({r.get("structure_type") for r in records if r.get("structure_type")})
        ensure("明渠-圆形" in source_types, "圆涵未能追溯到程序明渠-圆形来源")
        mapping.append({"asset_id": asset["asset_id"], "station_start": asset["station_start"],
                        "station_end": asset["station_end"], "source_identity": asset.get("source_identity"),
                        "source_types": source_types, "calculation_type": "circular_culvert",
                        "target_mode": "restore_terrain", "bank_parameters": {
                            key: asset["construction"].get(key) for key in
                            ("bank_top_width_left", "bank_top_width_right", "bank_slope_left", "bank_slope_right")}})
        ensure(all(mapping[-1]["bank_parameters"][key] is not None for key in mapping[-1]["bank_parameters"]),
               "圆涵上部填筑缺少已声明平台和边坡参数")
    for asset in assets:
        frozen = {key: asset.get(key) for key in
                  ("section", "design_profile", "profile_points", "source_identity", "original_fields")}
        ensure(digest(frozen) == previous["asset_geometry_sha256"][asset["asset_id"]],
               "修订改变了水力尺寸/高程/来源：" + asset["asset_id"])
    old_sections = previous["sections"]
    ensure(set(old_sections) == {s["section_id"] for s in payload["sections"]}, "新旧全部断面ID不一致")
    signatures = [{key: s.get(key) for key in ("asset_id", "station_start", "station_end", "mid_station",
                  "start_section_id", "mid_section_id", "end_section_id")} for s in payload["segments"]]
    ensure(digest(signatures) == previous["segment_references_sha256"], "新旧积分段的断面引用改变")
    circle_counts = Counter()
    largest_closure_error = 0.
    largest_target_error = 0.
    largest_upper_fill_error = 0.
    largest_support_gap = 0.
    above_ground_support_sections = []
    joint_closures = []
    joint_changes = []
    changed_non_circle_ids = set()
    current_net_excavation_weighted = {}
    current_raw_excavation_weighted = {}
    for section in payload["sections"]:
        sid, aid = section["section_id"], section["asset_id"]
        old, current = old_sections[sid], section_signature(section)
        close(section["station"], old["station"], sid + "原桩号")
        for key in ("structure_sha256", "construction_floor_sha256", "ground_points_sha256", "center_tangent_sha256"):
            ensure(current[key] == old[key], "修订改变了不应变化的断面几何 " + key + ": " + sid)
        for role in ("concrete", "bedding", "embankment"):
            for key, value in current["metrics"][role].items():
                close(value, old["metrics"][role][key], sid + "不变量 " + role + "." + key)
        if aid not in circle_ids:
            for key, value in current["metrics"]["excavation"].items():
                close(value, old["metrics"]["excavation"][key], sid + "非圆涵天然开挖不变量 " + key)
        elif sid in approved_excavation_changes:
            accepted = approved_excavation_changes[sid]
            ensure(current["role_geometry_sha256"]["excavation"] == accepted["new_net_geometry_sha256"],
                   "净开挖几何与独立证明实际字节不符：" + sid)
            for key, value in current["metrics"]["excavation"].items():
                close(value, accepted["new_metrics"][key], sid + "已证明实际接头净开挖 " + key)
            ensure(section.get("overlap_diagnostics", {}).get("candidate_parts", 0) > 1 and
                   section.get("overlap_diagnostics", {}).get("overlap_bands", 0) > 0,
                   "净开挖变化不在实际重叠扣重断面：" + sid)
        else:
            for key, value in current["metrics"]["excavation"].items():
                close(value, old["metrics"]["excavation"][key], sid + "其余圆涵天然开挖不变量 " + key)
        changed = any(not math.isclose(current["metrics"][role]["weighted_area"], old["metrics"][role]["weighted_area"],
                                      abs_tol=1e-7, rel_tol=1e-11) for role in ("backfill", "embankment"))
        diagnostic = section.get("overlap_diagnostics", {})
        joint = diagnostic.get("candidate_parts", 0) > 1 and diagnostic.get("overlap_bands", 0) > 0
        if aid not in circle_ids and changed:
            asset = asset_lookup[aid]
            touching = [a["asset_id"] for a in circles if
                        abs(a["station_end"] - asset["station_start"]) < 1e-6 or
                        abs(asset["station_end"] - a["station_start"]) < 1e-6]
            ensure(joint and touching, "5段圆涵之外发生了未说明的回填/填筑改变：" + sid)
            changed_non_circle_ids.add(aid)
            joint_changes.append({"section_id": sid, "asset_id": aid, "station": section["station"],
                                  "touching_circular_culvert_ids": touching, "overlap_diagnostics": diagnostic,
                                  "backfill_weighted_area_delta": current["metrics"]["backfill"]["weighted_area"] - old["metrics"]["backfill"]["weighted_area"],
                                  "embankment_weighted_area_delta": current["metrics"]["embankment"]["weighted_area"] - old["metrics"]["embankment"]["weighted_area"]})
        if aid not in circle_ids:
            continue
        circle_counts[aid] += 1
        construction = section["construction_geometry"]
        empty = {"type": "Polygon", "coordinates": []}
        ensure(shape(construction.get("removal", empty)).is_empty, "圆涵仍保留管顶以上永久挖除区：" + sid)
        ensure(not section.get("finished_profile"), "圆涵仍保留管顶V形完成面：" + sid)
        ensure(shape(construction.get("open_air", empty)).is_empty, "圆涵仍有明渠开放空间：" + sid)
        ground = section["ground_points"]
        ensure(len(ground) >= 2 and all(z is not None and math.isfinite(z) for _, z in ground), "圆涵原地面线不完整")
        domain = shape(section["domain"])
        bottom = domain.bounds[1]
        original_soil = Polygon([(ground[0][0], bottom), (ground[-1][0], bottom), *reversed(ground)])
        target = shape(construction["target"])
        support_geometry = previous["circular_support_geometries"][sid]
        old_upper_envelope = shape(support_geometry["original_target_above_ground"])
        expected_target = original_soil.union(old_upper_envelope)
        target_error = expected_target.symmetric_difference(target).area
        largest_target_error = max(largest_target_error, target_error)
        ensure(target_error <= 1e-6, "圆涵目标不是原土与已声明原上部填筑包络的并集：" + sid)
        ensure(original_soil.difference(target).area <= 1e-6, "圆涵仍挖除了应恢复的原地面以下土体：" + sid)
        # Gross construction is checked before shared-joint ownership.  Net
        # section roles may legitimately allocate a shared excavation to the
        # first physical owner, while gross_weighted_areas retains its basis.
        excavation = original_soil.intersection(shape(construction["excavation"]))
        old_section = old_exact[sid]
        old_ground = old_section["ground_points"]
        old_bottom = shape(old_section["domain"]).bounds[1]
        old_soil = Polygon([(old_ground[0][0], old_bottom), (old_ground[-1][0], old_bottom), *reversed(old_ground)])
        old_raw_excavation = old_soil.intersection(shape(old_section["construction_geometry"]["excavation"]))
        ensure(old_raw_excavation.symmetric_difference(excavation).area <= 1e-7,
               "圆涵物理毛开挖几何改变：" + sid)
        net_excavation = shape(section["roles"]["excavation"]["geometry"])
        ensure(net_excavation.difference(excavation).area <= 1e-7, "圆涵净开挖超出物理毛开挖：" + sid)
        current_net_excavation_weighted[sid] = weighted_area(net_excavation, section.get("curvature_right", 0.))
        current_raw_excavation_weighted[sid] = weighted_area(excavation, section.get("curvature_right", 0.))
        close(current_net_excavation_weighted[sid], section["roles"]["excavation"]["weighted_area"],
              sid + "净开挖多边形独立曲线Jacobian积分")
        occupancy = unary_union([shape(construction["permanent"]), shape(construction.get("measured", empty))])
        expected_backfill = excavation.difference(occupancy)
        actual_backfill = shape(section["roles"]["backfill"]["geometry"])
        expected_weighted = weighted_area(expected_backfill, section.get("curvature_right", 0.))
        close(section["gross_weighted_areas"]["backfill"], expected_weighted, sid + "恢复原地面后毛回填闭合")
        closure_error = expected_backfill.symmetric_difference(actual_backfill).area
        largest_closure_error = max(largest_closure_error, closure_error)
        if closure_error > 1e-6:
            ensure(joint and actual_backfill.difference(expected_backfill).area <= 1e-6,
                   "圆涵回填+结构占位不能闭合开挖：" + sid)
            joint_closures.append({"section_id": sid, "asset_id": aid, "station": section["station"],
                                   "adjacent_ownership_area_m2": closure_error, "overlap_diagnostics": diagnostic})
        actual_embankment = shape(section["roles"]["embankment"]["geometry"])
        old_embankment = shape(support_geometry["original_net_embankment"])
        upper_fill_error = old_embankment.symmetric_difference(actual_embankment).area
        largest_upper_fill_error = max(largest_upper_fill_error, upper_fill_error)
        ensure(upper_fill_error <= 1e-6, "圆涵原必要地面以上净填筑发生了非预期改变：" + sid)
        ensure(actual_embankment.intersection(original_soil).area <= 1e-6,
               "地面以下回填被并入新增填筑：" + sid)
        expected_upper_fill = target.difference(original_soil).difference(occupancy)
        close(section["gross_weighted_areas"]["embankment"],
              weighted_area(expected_upper_fill, section.get("curvature_right", 0.)), sid + "原地面以上毛填筑闭合")
        # All five actual circular culverts use flat bedding.  Test its whole
        # footprint below its real bottom, rather than only selected contact
        # points; a narrow internal void must not pass as continuous support.
        bedding = shape(section["structure_geometry"]["materials"]["bedding"])
        if not bedding.is_empty:
            bl, bb, br, _ = bedding.bounds
            required_support = box(bl, bottom, br, bb).difference(original_soil)
            gap = required_support.difference(target).area
            largest_support_gap = max(largest_support_gap, gap)
            rounding_bound = 256 * max(math.ulp(bb), math.ulp(bottom), math.ulp(1.))
            ensure(gap <= 1e-7 and (required_support.is_empty or
                   target.buffer(rounding_bound).covers(required_support)), "圆涵垫层底下的新增填筑支承条带不连续：" + sid)
            if required_support.area > 1e-7:
                above_ground_support_sections.append({"section_id": sid, "asset_id": aid,
                    "station": section["station"], "bedding_bottom_elevation": bb,
                    "necessary_support_strip_area_m2": required_support.area,
                    "embankment_area_m2": actual_embankment.area,
                    "bank_parameters": {key: asset_lookup[aid]["construction"].get(key) for key in
                     ("bank_top_width_left", "bank_top_width_right", "bank_slope_left", "bank_slope_right")}})
    ensure(set(circle_counts) == circle_ids, "5段圆涵未全部逐断面验收")
    independent_circle_excavation = defaultdict(float)
    independent_circle_raw = 0.
    for segment in payload["segments"]:
        if segment["asset_id"] not in circle_ids:
            continue
        ids = [segment[key] for key in ("start_section_id", "mid_section_id", "end_section_id")]
        factor = (segment["station_end"] - segment["station_start"]) / 6.
        net_volume = factor * math.fsum(coefficient * current_net_excavation_weighted[sid]
                                       for coefficient, sid in zip((1, 4, 1), ids))
        raw_volume = factor * math.fsum(coefficient * current_raw_excavation_weighted[sid]
                                       for coefficient, sid in zip((1, 4, 1), ids))
        close(net_volume, segment["excavation_volume"], "圆涵净开挖真实起中终断面独立辛普森积分")
        independent_circle_excavation[segment["asset_id"]] += net_volume
        independent_circle_raw += raw_volume
    close(independent_circle_raw, excavation_proof["independent_geometry_integrals"]["old"]["raw_from_geometry_simpson_m3"],
          "全部圆涵物理毛开挖积分不变")
    previous_rows = {r["asset_id"]: r for r in previous["rows"]}
    changed_rows = []
    for row in payload.get("rows", payload["assets"]):
        old = previous_rows[row["asset_id"]]
        delta = {key: row[key] - old[key] for key in VOLUME_KEYS}
        for key in INVARIANT_VOLUMES:
            close(row[key], old[key], row["asset_id"] + "对象不变量 " + key)
        if row["asset_id"] in circle_ids:
            close(row["excavation_volume"], independent_circle_excavation[row["asset_id"]],
                  row["asset_id"] + "圆涵实际净开挖独立积分")
        else:
            close(row["excavation_volume"], old["excavation_volume"], row["asset_id"] + "非圆涵净开挖保持")
        if row["asset_id"] not in circle_ids and row["asset_id"] not in changed_non_circle_ids:
            for key in VOLUME_KEYS:
                close(row[key], old[key], row["asset_id"] + "未受影响对象数量")
        if any(abs(value) > 1e-7 for value in delta.values()):
            changed_rows.append({"asset_id": row["asset_id"], "section_type": asset_lookup[row["asset_id"]]["section_type"],
                                 "station_start": row["station_start"], "station_end": row["station_end"], "deltas": delta,
                                 "change_reason": "圆涵恢复原地面" if row["asset_id"] in circle_ids else "实际相邻接头的净量归属影响"})
    for key in INVARIANT_VOLUMES:
        close(payload[key], previous["quantities"][key], "全线不变量 " + key)
    convergence = payload["convergence_history"][-1]
    close(convergence["gross_volumes"]["excavation_volume"],
          excavation_proof["full_line_gross_excavation_m3"]["old"], "全线物理毛开挖不变")
    net_excavation_delta = payload["excavation_volume"] - previous["quantities"]["excavation_volume"]
    correction_delta = (convergence["overlap_correction_volumes"]["excavation_volume"] -
                        excavation_proof["full_line_overlap_correction_m3"]["old"])
    close(net_excavation_delta + correction_delta, 0., "净开挖微差与真实接头扣重微差精确闭合")
    close(payload["excavation_volume"], excavation_proof["full_line_net_excavation_m3"]["new"],
          "全线净开挖与绑定独立证明一致")
    changes = {key: {"previous": previous["quantities"][key], "current": payload[key],
                     "difference": payload[key] - previous["quantities"][key]} for key in VOLUME_KEYS}
    summary.update(circular_culvert_restore={"status": "PASS", "asset_count": 5,
        "source_mapping": sorted(mapping, key=lambda x: x["station_start"]),
        "checked_sections_by_asset": dict(circle_counts), "upper_open_cut_remaining": False,
        "target_matches_original_soil_union_declared_upper_fill": True,
        "maximum_target_area_error_m2": largest_target_error,
        "previous_upper_fill_geometry_preserved": True,
        "maximum_upper_fill_geometry_error_m2": largest_upper_fill_error,
        "maximum_bedding_support_strip_gap_area_m2": largest_support_gap,
        "saved_support_validation": support,
        "above_ground_bedding_support_sections": above_ground_support_sections,
        "maximum_net_backfill_closure_error_m2": largest_closure_error,
        "gross_backfill_plus_occupancy_closed": True, "adjacent_ownership_exceptions": joint_closures},
        revision_comparison={"previous_input_hash": previous["input_hash"], "previous_contract": previous["contract"],
          "previous_source_sha256": previous["source_sha256"], "global_changes": changes,
          "changed_rows": changed_rows, "non_circular_joint_changes": joint_changes,
          "physical_gross_excavation_concrete_bedding_embankment_unchanged": True,
          "net_excavation_change_proof": {"path": str(EXCAVATION_PROOF), "sha256": sha(EXCAVATION_PROOF),
              "changed_actual_overlap_section_count": len(approved_excavation_changes),
              "net_excavation_delta_m3": net_excavation_delta,
              "overlap_correction_delta_m3": correction_delta,
              "independent_net_excavation_by_circular_culvert_m3": dict(independent_circle_excavation)},
          "all_7292_section_ids_preserved": True})
    return summary


def verify_workbook(payload):
    from openpyxl import load_workbook
    from 土石方计算.io.workbench_drawings import _quantity_row, _binding_rows
    saved = load_workbook(DELIVERY / "工程量.xlsx", read_only=True, data_only=True)
    checked = {}

    def table(name, expected):
        sheet = saved[name]
        if sheet.max_row is None:
            sheet.calculate_dimension(force=True)
        ensure(sheet.max_row == len(expected) + 1, name + "保存记录数改变")
        for number, (actual, wanted) in enumerate(zip(sheet.iter_rows(min_row=2,
                max_col=len(expected[0]) if expected else sheet.max_column, values_only=True), expected), 2):
            for column, (value, reference) in enumerate(zip(actual, wanted), 1):
                close(value, reference, f"{name}!R{number}C{column}")
        checked[name] = len(expected)

    try:
        ensure(len(saved.sheetnames) == 10 and "修订前后对比" in saved.sheetnames, "新版10页工作簿不完整")
        for number, key in enumerate(VOLUME_KEYS, 2):
            close(saved["工程量汇总"].cell(number, 2).value, payload[key], "汇总 " + key)
        rows = payload.get("rows", payload["assets"])
        table("分项工程量", [[r["asset_id"], r.get("name"), r["station_start"], r["station_end"],
                            *[r[key] for key in VOLUME_KEYS]] for r in rows])
        table("断面面积", [[s["section_id"], s["asset_id"], s["station"], s.get("design_elevation"),
                           *[s["roles"][key]["area"] for key in ("excavation", "backfill", "embankment")],
                           s.get("material_areas", {}).get("concrete"), s.get("material_areas", {}).get("bedding"),
                           s.get("side")] for s in payload["sections"]])
        table("分段积分", [[s["asset_id"], s["station_start"], s.get("mid_station"), s["station_end"], s.get("length"),
                           *[s[key] for key in VOLUME_KEYS], s.get("integration_rule"),
                           s.get("start_section_id"), s.get("mid_section_id"), s.get("end_section_id")]
                          for s in payload["segments"]])
        table("材料构件工程量", [_quantity_row(item) for item in payload["quantity_items"]])
        table("材料构件分段明细", [_quantity_row(item, {key: segment.get(key) for key in
              ("asset_id", "asset_name", "station_start", "station_end")})
              for segment in payload["segments"] for item in segment.get("quantity_items", [])])
        table("图纸绑定依据", _binding_rows(payload))
        missing = read(OUT / "集中参数清单.json")["rows"]
        ensure(len(missing) > 1, "集中参数清单为空")
        table("缺参数集中清单", missing[1:])
        for number, expected in ((8, 0.), (9, base.END_STATION), (10, 69), (11, 7292),
                                 (12, len(payload["segments"])),
                                 (13, len(payload["inputs"]["workbench"].get("drawing_bindings", [])))):
            close(saved["工程量汇总"].cell(number, 2).value, expected, "汇总范围/计数 B" + str(number))
        previous = read(BASELINE)
        comparison = saved["修订前后对比"]
        if comparison.max_row is None:
            comparison.calculate_dimension(force=True)
        ensure(comparison.max_row == 14, "修订对比页未列全6项及5圆涵")
        for number, key in enumerate(VOLUME_KEYS, 2):
            for column, value in ((4, previous["quantities"][key]), (5, payload[key]),
                                   (6, payload[key] - previous["quantities"][key])):
                close(comparison.cell(number, column).value, value, "修订对比全线 " + key)
        old_rows = {r["asset_id"]: r for r in previous["rows"]}
        new_rows = {r["asset_id"]: r for r in rows}
        circle_ids = previous["circular_culvert_asset_ids"]
        for number, aid in enumerate(circle_ids, 10):
            old, current = old_rows[aid], new_rows[aid]
            for column, value in ((2, current["station_start"]), (3, current["station_end"]),
                                  (4, old["backfill_volume"]), (5, current["backfill_volume"]),
                                  (6, current["backfill_volume"] - old["backfill_volume"])):
                close(comparison.cell(number, column).value, value, "修订对比5圆涵 " + aid)
        for column, value in ((4, math.fsum(old_rows[a]["backfill_volume"] for a in circle_ids)),
                              (5, math.fsum(new_rows[a]["backfill_volume"] for a in circle_ids)),
                              (6, math.fsum(new_rows[a]["backfill_volume"] - old_rows[a]["backfill_volume"] for a in circle_ids))):
            close(comparison.cell(8, column).value, value, "5圆涵回填合计")
        actual_groups, expected_groups = defaultdict(float), defaultdict(float)
        for row in saved["材料构件工程量"].iter_rows(min_row=2, values_only=True):
            actual_groups[(row[4], row[6], row[7] or "", row[9])] += float(row[8])
        for item in payload["quantity_items"]:
            expected_groups[(item["component_id"], item.get("material"), item.get("grade") or "", item["unit"])] += item["quantity"]
        ensure(set(actual_groups) == set(expected_groups), "材料分项分类改变")
        for key, value in expected_groups.items():
            close(actual_groups[key], value, "材料分项合计 " + str(key))
    finally:
        saved.close()
    formulas = load_workbook(DELIVERY / "工程量.xlsx", read_only=True, data_only=False)
    try:
        ensure(all(formulas["工程量汇总"].cell(i, 2).data_type == "f" for i in range(2, 8)), "汇总公式丢失")
        ensure(all(formulas["修订前后对比"].cell(i, 5).data_type == "f" and
                   formulas["修订前后对比"].cell(i, 6).data_type == "f"
                   for i in (*range(2, 9), *range(10, 15))), "修订对比公式丢失")
        summary_formulas = [formulas["工程量汇总"].cell(i, 2).value for i in range(2, 8)]
    finally:
        formulas.close()
    return {"status": "PASS", "worksheet_count": 10, "checked_numeric_tables": checked,
            "all_section_ids_exact": True, "all_segment_references_exact": True,
            "component_unit_totals_exact": True, "summary_formulas": summary_formulas,
            "missing_parameter_rows": len(missing) - 1, "previous_current_delta_all_six_items_and_five_culverts_exact": True}


def stage_panel():
    """Browse four actual saved sections during one widget/project load."""
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFont, QFontDatabase
    from matplotlib import rcParams
    from shapely.geometry import shape
    from app_渠系计算前端.project_codec import ProjectCodec
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
    rcParams["font.sans-serif"] = ["Microsoft YaHei"]
    rcParams["axes.unicode_minus"] = False
    app = QApplication.instance() or QApplication([])
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    app.setFont(QFont("Microsoft YaHei", 9))
    project = ProjectCodec.read(str(base.RELOCATED))
    expected = read(EVIDENCE / "保存工程与量表图纸核对.json")
    panel = SectionWorkbenchPanel()
    screenshots = []
    requested = (
        ("01_U型明渠", "design-04df08800e188e60-4043.617-4159.220", 4074.262397557616),
        ("02_倒虹吸", "design-17d2c81f58865bbc", 4477.645662487625),
        ("03_圆涵", "design-d11a9ca905563988", 3953.5470022280283),
        ("04_圆涵低地形支承填筑", "design-d11a9ca905563988", 4024.8455920633146),
    )
    try:
        panel.resize(1800, 1120)
        panel.from_project_dict(project["earthwork_panel"])
        del project
        gc.collect()
        panel.show()
        app.processEvents()
        ensure(panel._valid and panel.export_button.isEnabled(), "真实工作台未恢复当前可导出结果")
        ensure(panel._result["input_hash"] == expected["input_hash"] and
               len(panel._result["sections"]) == 7292, "工作台结果身份或完整断面数不同")
        all_assets = panel._all_assets()
        for label, aid, station in requested:
            row, asset = next((row, asset) for row, (_, asset) in enumerate(all_assets) if asset["asset_id"] == aid)
            panel.table.selectRow(row)
            app.processEvents()
            ensure(panel.selected_asset()[1]["asset_id"] == aid and panel._records, "工作台未选择指定保存对象")
            selected = min(range(len(panel._records)), key=lambda i: abs(panel._records[i]["station"] - station))
            close(panel._records[selected]["station"], station, "指定工程核对桩号")
            panel.slider.setValue(selected)
            panel.canvas.draw()
            app.processEvents()
            section = panel._records[panel.slider.value()]
            void = shape(section["structure_geometry"]["net_void"])
            fill_overlap = sum(shape(section["roles"][role]["geometry"]).intersection(void).area
                               for role in ("backfill", "embankment"))
            ensure(fill_overlap <= 1e-8, "物理回填或新增填筑进入圆管/渠道净空")
            image = EVIDENCE / ("工作台重开_" + label + ".png")
            ensure(panel.grab().save(str(image)), "工作台截图保存失败")
            screenshots.append({"file": str(image), "asset_id": aid, "section_type": asset["section_type"],
                "section_id": section["section_id"], "station": section["station"],
                "asset_section_count": len(panel._records), "fill_void_overlap_area_m2": fill_overlap,
                "excavation_area_m2": section["roles"]["excavation"]["area"],
                "backfill_area_m2": section["roles"]["backfill"]["area"],
                "embankment_area_m2": section["roles"]["embankment"]["area"],
                "target_mode": asset.get("construction", {}).get("target_mode"),
                "bank_parameters": {key: asset.get("construction", {}).get(key) for key in
                 ("bank_top_width_left", "bank_top_width_right", "bank_slope_left", "bank_slope_right")}})
        ensure(screenshots[2]["backfill_area_m2"] > 0. and screenshots[3]["embankment_area_m2"] > 0.,
               "深埋回填及低地形支承填筑的代表断面未显示相应实物区域")
        write(EVIDENCE / "真实工作台重开验收.json", {"status": "PASS", "project_path": str(base.RELOCATED),
            "input_hash": panel._result["input_hash"], "real_section_workbench_loaded": True,
            "main_program_result_current": panel._valid, "export_enabled": panel.export_button.isEnabled(),
            "section_count": len(panel._result["sections"]), "asset_count": len(all_assets),
            "single_project_and_widget_load": True, "screenshots": screenshots}, pretty=False)
    finally:
        panel.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()


def configure_base():
    base.OUT = OUT
    base.DELIVERY = DELIVERY
    base.EVIDENCE = EVIDENCE
    base.PROJECT = PROJECT
    base.RELOCATED = EVIDENCE / "搬移后重开" / PROJECT.name
    base.CONTRACT = CONTRACT
    base.result_summary = restored_summary
    base.verify_workbook = verify_workbook
    base.stage_panel = stage_panel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("all", "baseline", "project", "portable", "panel", "native_excel"), default="all")
    args = parser.parse_args()
    if args.stage == "baseline":
        stage_baseline()
        return
    configure_base()
    base.ready_files()
    ensure(BASELINE.is_file(), "请先运行 --stage baseline 提取前版轻量签名")
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    if args.stage != "all":
        getattr(base, "stage_" + args.stage)()
        print(json.dumps({"status": "PASS", "stage": args.stage}, ensure_ascii=False), flush=True)
        return
    previous = read(BASELINE)
    ensure(sha(previous["source_path"]) == previous["source_sha256"], "前版计算快照已改变")
    ensure(base.manifest(PREVIOUS / "全线成果") == previous["previous_delivery_files"], "前版交付文件已改变")
    started = time.monotonic()
    final_files = base.manifest(DELIVERY)
    for stage in base.STAGES:
        print("正在独立验收圆涵恢复地面修订：" + stage, flush=True)
        process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--stage", stage],
                                 cwd=str(ROOT), text=True, encoding="utf8")
        ensure(process.returncode == 0, "本次修订验收阶段失败：" + stage)
        gc.collect()
    ensure(base.manifest(DELIVERY) == final_files, "独立验收期间最终成果字节改变")
    ensure(base.manifest(PREVIOUS / "全线成果") == previous["previous_delivery_files"], "旧成果在本次验收期间改变")
    checked = read(EVIDENCE / "保存工程与量表图纸核对.json")
    portable = read(EVIDENCE / "搬移后重开验收.json")
    report = {"status": "PASS", "delivery": str(DELIVERY), "contract": CONTRACT,
              "input_hash": checked["input_hash"], "test_only": False,
              "coverage": checked["coverage"], "section_count": checked["section_count"],
              "segment_count": checked["segment_count"], "quantities": checked["quantities"],
              "circular_culvert_restore": checked["circular_culvert_restore"],
              "revision_comparison": checked["revision_comparison"], "drawing": checked["drawing"],
              "workbook": checked["workbook"], "native_excel": read(EVIDENCE / "原生Excel只读重算验收.json"),
              "real_workbench": read(EVIDENCE / "真实工作台重开验收.json"),
              "relocated_project": portable["project_path"], "relocated_project_sha256": portable["project_sha256"],
              "source_sha256_unchanged": checked["source_sha256_unchanged"], "final_files": final_files,
              "final_artifact_bytes_unchanged_by_acceptance": True,
              "old_results_preserved": {"delivery": str(PREVIOUS / "全线成果"), "all_file_sha256_unchanged": True,
                                         "compact_result_sha256": previous["source_sha256"]},
              "elapsed_seconds": round(time.monotonic() - started, 3)}
    write(OUT / "全线交付最终验收.json", report, pretty=False)
    print(json.dumps({"status": "PASS", "report": str(OUT / "全线交付最终验收.json"),
                      "circular_culvert_count": 5, "section_count": report["section_count"]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        write(EVIDENCE / "独立交付验收失败.json", {"status": "FAILED", "type": type(error).__name__,
              "message": str(error), "traceback": traceback.format_exc()}, pretty=False)
        raise
