"""Publish the complete Mapeng revision with five circular culverts restored to terrain."""
from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from recalculate_mapeng_circular_restore import OUT, read, write, sha
import deliver_mapeng_full_crown as prior_publisher

PRIOR_OUT = ROOT / "outputs/马鹏全线新规则重算_20261016"
DELIVERY = OUT / "全线成果"
PRIOR_SNAPSHOT = OUT / "准备核查/前版全线数量与几何签名.json"
AUDIT_NAME = "准备核查/马鹏全线路线与缺参集中核查.json"
VKEYS = ("excavation_volume", "backfill_volume", "embankment_volume", "total_fill_volume", "concrete_volume", "bedding_volume")
LABELS = ("天然开挖", "结构周边回填", "新增填筑", "总填方", "结构混凝土", "垫层")
_BASE_WORKBOOK_DATA = prior_publisher.workbook_data


def _asset_rows(inputs):
    return [asset for network in inputs.get("networks", []) for asset in network.get("assets", [])]


def _station_ranges(assets):
    return [[asset["station_start"], asset["station_end"]] for asset in sorted(assets, key=lambda asset: asset["station_start"])]


def prepare_audit(inputs):
    """Carry forward unresolved inputs while removing the now-confirmed culvert rule."""
    source = PRIOR_OUT / AUDIT_NAME
    audit = deepcopy(read(source))
    assets = _asset_rows(inputs)
    assert len(assets) == 69
    by_id = {asset["asset_id"]: asset for asset in assets}
    circular = [asset for asset in assets if asset["section_type"] == "circular_culvert"]
    assert len(circular) == 5
    assert all(asset["construction"]["target_mode"] == "restore_terrain" for asset in circular)
    circular_ids = {asset["asset_id"] for asset in circular}
    effective = []
    inactive = []
    for original in audit.get("effective_assumption_rows", []):
        row = deepcopy(original)
        field = row.get("field")
        row_ids = set(row.get("asset_ids", []))
        if field == "construction.target_mode":
            remaining = row_ids - circular_ids
            if row_ids & circular_ids:
                if not remaining:
                    inactive.append({"field": field, "asset_ids": sorted(row_ids & circular_ids), "reason": "圆涵完成面已由用户确认，改列固定施工规则。"})
                    continue
                selected = [by_id[asset_id] for asset_id in remaining]
                row["asset_ids"] = sorted(remaining)
                row["station_ranges"] = _station_ranges(selected)
        if field == "construction.target_mode" and row.get("effective_value") == "union_terrain":
            row["label"] = "U型明渠施工完成面"
            row["user_needs_to_clarify"] = "U型明渠沿用渠堤与原地面联合完成面；仍需确认渠堤布置及适用范围，5段圆涵恢复原地面已另由用户确认。"
        elif field == "construction.target_mode" and row.get("effective_value") == "restore_terrain":
            row["label"] = "倒虹吸施工完成面"
            row["user_needs_to_clarify"] = "两座倒虹吸沿用恢复原地面与既有连续管轴；专项纵断面和2.5m覆土生成管轴的依据仍待补充。"
        if row_ids & circular_ids and field in {"construction.bank_top_width_left", "construction.bank_top_width_right", "construction.bank_slope_left", "construction.bank_slope_right"}:
            if row_ids <= circular_ids:
                row["label"] = row.get("label", field).replace("渠顶平台宽", "圆涵支承填筑顶宽")
                row["user_needs_to_clarify"] = "圆涵仅在低地形需新增填筑处使用本参数，地下回填仍恢复原地面；确认实际支承填筑顶宽及左右侧适用范围。"
            else:
                row["user_needs_to_clarify"] = row.get("user_needs_to_clarify", "") + "圆涵仅在低地形需新增填筑处使用本参数，地下回填仍恢复原地面。"
        effective.append(row)
    audit["effective_assumption_rows"] = effective
    audit["circular_restore_inactive_prior_assumptions"] = inactive
    confirmation = {
        "label": "5段圆管涵恢复原地面", "field": "construction.target_mode", "value": "restore_terrain",
        "status": "用户已明确确认", "asset_ids": sorted(circular_ids), "station_ranges": _station_ranges(circular),
        "source_structure_label": "明渠-圆形", "user_needs_to_clarify": "无需再次确认完成面；其余有效施工参数见集中清单。",
        "above_terrain_support_fill": "原地面以上保留旧联合完成面必要支承填筑，单列新增填筑，不削减管顶以下回填。",
    }
    audit["fixed_construction_rules"] = [row for row in audit.get("fixed_construction_rules", []) if row.get("label") != confirmation["label"]] + [confirmation]
    audit["circular_restore_confirmation"] = confirmation
    audit["previous_scope_user_steering"] = audit.get("user_steering")
    audit["user_steering"] = "5段圆管涵（程序结构形式明渠-圆形）恢复原地面；马鹏源无渡槽、隧洞时不另设。"
    audit["prior_audit_path"] = str(source)
    audit["prior_audit_sha256"] = sha(source)
    audit["scope"] = "马鹏全线圆管涵恢复原地面修订的有效施工参数与缺参核查"
    input_path = OUT / "本次全线计算输入.json"
    if input_path.exists():
        audit["input_path"], audit["input_sha256"] = str(input_path), sha(input_path)
    write(OUT / AUDIT_NAME, audit)
    return audit


def _prior_snapshot():
    snapshot = read(PRIOR_SNAPSHOT)
    rows = snapshot.get("rows", snapshot.get("assets", []))
    if isinstance(rows, dict):
        rows = list(rows.values())
    assert len(rows) == 69 and len({row["asset_id"] for row in rows}) == 69
    volumes = snapshot.get("quantities") or snapshot.get("volumes") or snapshot.get("summary", {}).get("volumes")
    assert volumes and all(isinstance(volumes[key], (int, float)) for key in VKEYS)
    for key in VKEYS:
        assert math.isclose(sum(row[key] for row in rows), volumes[key], rel_tol=1e-11, abs_tol=1e-6), key
    return snapshot, rows, volumes


def make_comparison(payload):
    prior, old_rows, old_volumes = _prior_snapshot()
    assets = payload.get("rows", payload.get("assets", []))
    assert len(assets) == 69
    new_by_id = {row["asset_id"]: row for row in assets}
    old_by_id = {row["asset_id"]: row for row in old_rows}
    assert set(new_by_id) == set(old_by_id)
    input_assets = _asset_rows(payload["inputs"]["workbench"])
    circular = sorted((asset for asset in input_assets if asset["section_type"] == "circular_culvert"), key=lambda asset: asset["station_start"])
    assert len(circular) == 5
    full_line = []
    for key, label in zip(VKEYS, LABELS):
        old, new = old_volumes[key], payload[key]
        full_line.append({"key": key, "label": label, "old": old, "new": new, "delta": new - old, "unit": "m3"})
    circular_rows = []
    for asset in circular:
        asset_id = asset["asset_id"]
        old, new = old_by_id[asset_id], new_by_id[asset_id]
        assert all(math.isclose(old[field], new[field], abs_tol=1e-7) for field in ("station_start", "station_end"))
        assert asset["construction"]["target_mode"] == "restore_terrain"
        assert new["backfill_volume"] > old["backfill_volume"]
        circular_rows.append({"asset_id": asset_id, "name": new.get("name"), "station_start": new["station_start"], "station_end": new["station_end"],
            "old_backfill_volume": old["backfill_volume"], "new_backfill_volume": new["backfill_volume"],
            "backfill_delta": new["backfill_volume"] - old["backfill_volume"], "target_mode": "restore_terrain",
            "old_embankment_volume": old["embankment_volume"], "new_embankment_volume": new["embankment_volume"],
            "embankment_delta": new["embankment_volume"] - old["embankment_volume"],
            "old_total_fill_volume": old["total_fill_volume"], "new_total_fill_volume": new["total_fill_volume"],
            "total_fill_delta": new["total_fill_volume"] - old["total_fill_volume"],
            "confirmation": "用户已确认恢复原地面；低地形必要支承填筑单列新增填筑"})
    circular_ids = {row["asset_id"] for row in circular_rows}
    for asset_id in new_by_id.keys() - circular_ids:
        assert all(math.isclose(new_by_id[asset_id][key], old_by_id[asset_id][key], rel_tol=1e-11, abs_tol=1e-6) for key in VKEYS), asset_id
    backfill_delta = sum(row["backfill_delta"] for row in circular_rows)
    assert math.isclose(backfill_delta, payload["backfill_volume"] - old_volumes["backfill_volume"], rel_tol=1e-11, abs_tol=1e-6)
    for values in (old_volumes, payload):
        assert math.isclose(values["total_fill_volume"], values["backfill_volume"] + values["embankment_volume"], rel_tol=1e-11, abs_tol=1e-6)
    result = {"status": "VERIFIED", "change": "5段圆管涵（程序结构形式明渠-圆形）已由用户确认恢复原地面；原地面以上必要支承填筑单列新增填筑", "full_line": full_line,
        "circular_culverts": circular_rows, "circular_backfill_delta": backfill_delta,
        "prior_snapshot_path": str(PRIOR_SNAPSHOT), "prior_snapshot_sha256": sha(PRIOR_SNAPSHOT),
        "prior_input_hash": prior.get("input_hash"), "current_input_hash": payload["input_hash"],
        "current_contract": payload["calculation_contract"], "unchanged_other_assets": 64,
        "scope": "全线69个施工分段，保留42条真实图纸绑定及原水面线净尺寸、高程与角度"}
    write(OUT / "圆涵回填修订前后对比.json", result)
    return result


def attach_net_excavation_note(data):
    """Add the independent overlap proof without changing any quantity or formula."""
    proof_path = OUT / "准备核查/圆涵开挖净量微差独立几何积分证明.json"
    proof = read(proof_path)
    assert proof["status"] == "PASS"
    assert proof["physical_raw_excavation_unchanged"] and proof["changed_net_sections_all_actual_overlap"]
    assert proof["full_line_gross_excavation_m3"]["difference"] == 0
    assert abs(proof["net_change_plus_correction_change_m3"]) < 1e-10
    sheets = {sheet["name"]: sheet for sheet in data["sheets"]}
    comparison = sheets["修订前后对比"]
    assert comparison["rows"][1][0] == "天然开挖"
    comparison["rows"][1][6] = "净开挖微差来自重叠扣重分区；毛开挖相同"
    comparison["rows"][1][7] = "前版全线数量快照；微差独立几何积分证明见计算说明"
    comparison.setdefault("rowHeights", {})["2"] = 52
    info = sheets["计算说明"]
    labels = {"净开挖微差", "微差独立几何核验", "微差核验证据"}
    info["rows"] = [row for row in info["rows"] if row[0] not in labels]
    gross = proof["full_line_gross_excavation_m3"]
    overlap = proof["full_line_overlap_correction_m3"]
    net = proof["full_line_net_excavation_m3"]
    notes = [
        ["净开挖微差", f"两版毛开挖同为{gross['new']:,.3f} m³，物理开挖范围未变；扣重由{overlap['old']:,.3f}降至{overlap['new']:,.3f} m³，净开挖增加{net['difference']:.3f} m³。微差来自回填轮廓改变横向共享条带的重叠扣重分区。"],
        ["微差独立几何核验", f"{proof['circular_section_count']}个圆涵断面的原土与毛开挖几何均未改变；{proof.get('quantity_affecting_changed_section_count', proof['changed_section_count'])}个加权面积变化断面均位于真实接头重叠区。净几何或一阶矩变化共{proof['changed_section_count']}个断面。独立加权面积与辛普森积分误差分别不大于{proof['max_net_geometry_metric_error_m2']:.2e} m²、{proof['max_segment_integral_error_m3']:.2e} m³。"],
        ["微差核验证据", f"圆涵开挖净量微差独立几何积分证明.json；SHA256：{sha(proof_path)}"],
    ]
    insertion = next((i + 1 for i, row in enumerate(info["rows"]) if row[0] == "圆管涵确认规则"), 2)
    info["rows"][insertion:insertion] = notes
    info["rowHeights"] = {str(i): 48 for i in range(2, len(info["rows"]) + 1)}
    info["rowHeights"].update({str(insertion + i + 1): 80 for i in range(len(notes))})
    data["netExcavationDifferenceEvidence"] = {"path": str(proof_path), "sha256": sha(proof_path),
        "net_excavation_delta_m3": net["difference"], "gross_excavation_delta_m3": gross["difference"]}
    return data


def workbook_data(payload):
    prior_publisher.OUT, prior_publisher.DELIVERY = OUT, DELIVERY
    audit = prepare_audit(payload["inputs"]["workbench"])
    comparison = make_comparison(payload)
    data = _BASE_WORKBOOK_DATA(payload)
    sheets = {sheet["name"]: sheet for sheet in data["sheets"]}
    summary = sheets["工程量汇总"]
    summary["rows"][0][0] = "马鹏支渠全线工程量（圆管涵恢复原地面修订）"
    summary["rows"].extend([
        ["圆管涵完成面", "恢复原地面（用户已确认）", None, "5段圆涵已按确认口径重算；U型明渠仍采用原渠顶起坡规则"],
        ["前后量差", "全线6项及5段圆涵回填", None, "见修订前后对比；旧值为前版实际计算快照，新值关联本次分项"],
    ])
    summary["renderRanges"] = ["A1:D18"]
    summary["rowHeights"].update({"1": 48, "17": 48, "18": 48})
    summary["rows"][-2][3] = "5段圆涵地下全回填至原地面；低地形必要支承填筑保留，单列新增填筑"
    missing = sheets["缺参数集中清单"]["rows"]
    for row in missing[1:]:
        if "U型明渠施工完成面" in str(row[1]):
            row[2] = "U型渠堤与原地形联合完成面（沿用现行暂用值）"
    assert not any("开放切槽" in str(cell) for row in missing for cell in row)
    rows = [["项目/对象", "起点 m", "终点 m", "旧版数量 m³", "本次数量 m³", "增加量 m³", "本次口径", "旧值来源"]]
    checks = data["expected"]["checks"]
    for index, item in enumerate(comparison["full_line"], 2):
        rows.append([item["label"], None, None, item["old"], f"='工程量汇总'!B{index}", f"=IF(ABS(E{index}-D{index})<1E-7,0,E{index}-D{index})", "圆涵恢复原地面；必要支承填筑另列", "前版全线数量与几何签名快照"])
        checks.extend({"sheet": "修订前后对比", "cell": f"{col}{index}", "value": item[key], "tolerance": 1e-6} for col, key in (("D", "old"), ("E", "new"), ("F", "delta")))
    rows.append(["5段圆涵回填合计", None, None, "=SUM(D10:D14)", "=SUM(E10:E14)", "=SUM(F10:F14)", "5段均恢复原地面", "前版同资产、同桩段快照"])
    rows.append(["圆涵对象编号", "起点 m", "终点 m", "旧版回填 m³", "本次回填 m³", "回填增加 m³", "本次完成面", "旧值来源"])
    detail_row = {row[0]: index for index, row in enumerate(sheets["分项工程量"]["rows"][1:], 2)}
    for index, item in enumerate(comparison["circular_culverts"], 10):
        rows.append([item["asset_id"], item["station_start"], item["station_end"], item["old_backfill_volume"],
            f"='分项工程量'!F{detail_row[item['asset_id']]}", f"=E{index}-D{index}", "恢复原地面；必要支承填筑另列", "前版同资产、同桩段快照"])
        checks.extend({"sheet": "修订前后对比", "cell": f"{col}{index}", "value": item[key], "tolerance": 1e-6} for col, key in (("D", "old_backfill_volume"), ("E", "new_backfill_volume"), ("F", "backfill_delta")))
    checks.extend({"sheet": "修订前后对比", "cell": f"{col}8", "value": sum(item[key] for item in comparison["circular_culverts"]), "tolerance": 1e-6}
        for col, key in (("D", "old_backfill_volume"), ("E", "new_backfill_volume"), ("F", "backfill_delta")))
    data["sheets"].insert(1, {"name": "修订前后对比", "rows": rows, "widths": [48, 18, 18, 24, 24, 24, 45, 48],
        "headerRows": [1, 9], "totalRows": [8], "wrapColumns": [1, 7, 8], "renderRanges": ["A1:H14"],
        "numberFormats": {"B10:C14": "0.000"}, "freezeRows": 1})
    info = sheets["计算说明"]
    info["rows"][1][1] = f"马鹏支渠全线K0+000～K6+909.825，69个施工分段；全部真实地形断面与积分段重新计算。"
    info["rows"].insert(3, ["圆管涵确认规则", "5段圆管涵（程序结构形式明渠-圆形）地下回填至原地面；低地形处保留原地面以上必要支承填筑，并单列新增填筑。完成面已由用户确认。"])
    info["rows"].extend([
        ["前版数量来源", "修订前后对比的旧值取前版全线数量与几何签名快照，按同资产编号与同起止桩号逐一核对。"],
        ["有效施工暂用参数", f"仍有{len(audit['effective_assumption_rows'])}组有效施工暂用参数及已列专项资料待补；倒虹吸沿用按管顶覆土2.5m生成的暂定连续管轴。"],
    ])
    info["rowHeights"] = {str(i): 48 for i in range(2, len(info["rows"]) + 1)}
    info["renderRanges"] = ["A1:B14"]
    data["title"] = "马鹏支渠全线圆管涵恢复原地面修订工程量"
    data["expected"]["sheetCount"] = 10
    data["recalculationProbes"][0]["targets"].extend([
        {"sheet": "修订前后对比", "cell": "E2", "multiplier": 1.0},
        {"sheet": "修订前后对比", "cell": "F2", "multiplier": 1.0},
    ])
    if (OUT / "准备核查/圆涵开挖净量微差独立几何积分证明.json").exists():
        attach_net_excavation_note(data)
    write(OUT / "工作簿数据.json", data, pretty=False)
    write(OUT / "集中参数清单.json", {"rows": missing, "source_audit_sha256": sha(OUT / AUDIT_NAME),
        "circular_target_confirmed": True, "effective_assumption_group_count": len(audit["effective_assumption_rows"])})
    return data


def main():
    prior_publisher.OUT, prior_publisher.DELIVERY = OUT, DELIVERY
    prior_publisher.workbook_data = workbook_data
    prior_publisher.main()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        write(OUT / "本次交付失败记录.json", {"status": "FAILED", "error_type": type(exc).__name__, "message": str(exc), "traceback": traceback.format_exc()})
        raise
