"""Workbook details built from the measured supports and their independent pits."""
from ..services.aqueduct_substructure_takeoff import FOUNDATIONS
from .structure_quantity_tables import _route_name


NOTE = "已计入总工程量汇总，不另相加"


def pier_tables(payload):
    supports, piles = [], []
    for row in payload.get("aqueduct_substructure_piers", ()):
        q, interface = row["quantities"], row["top_interface"]
        prefix = [_route_name(payload, row), row["name"], row["label"], row["station"]]
        frame = row["preset"]["frame"]
        supports.append([*prefix, row["x"], row["y"], row["preset"]["name"], row["invert_elevation"],
                         interface["invert_to_rib_bottom_m"], interface["bearing_and_pad_height_m"],
                         row["frame_top_elevation"], row["foundation_top_elevation"], row["frame_height_m"],
                         row["beam_tiers"], row["rule_beam_tiers"], row["bottom_clearance_m"],
                         q["cap"], q["columns"], q["beams_y"], q["beams_x"],
                         sum(q[k] for k in ("cap", "columns", "beams_y", "beams_x")),
                         frame.get("concrete_grade"), q["bearing_count"], q["bearing_pad"],
                         interface.get("bearing_pad_grade"), "；".join(row["warnings"]) or "通过", NOTE])
        for pile in row["piles"]:
            piles.append([*prefix, *(pile[key] for key in (
                "pile_id", "diameter", "top_elevation", "bottom_elevation", "ground_elevation", "strong_top_elevation",
                "weak_top_elevation", "socket_depth_m", "length_m", "drill_soil", "drill_strong",
                "drill_weak", "concrete_volume", "concrete_grade")), NOTE])
    if supports:
        yield ("渡槽下部结构逐墩明细", ["线路","渡槽","墩号","中心源桩号m","坐标X","坐标Y","结构型式","槽内底m",
               "端肋底竖距m","支座垫石预留m","排架顶m","基础顶m","排架高H m","实用横梁层数","规则横梁层数",
               "底层净高h1 m","盖梁挡块m³","排架柱m³","横槽向横梁m³","顺槽向横梁m³","上部排架合计m³",
               "排架等级","支座预留套数","垫石混凝土m³","垫石等级","校核状态","归属分项"], supports)
    if piles:
        yield ("灌注桩成孔明细", ["线路","渡槽","墩号","中心源桩号m","桩位编号","桩径m","桩顶高程m","桩底高程m",
               "地面高程m","强风化顶m","弱风化顶m","实入弱风化m","桩长m","覆盖层成孔m","强风化成孔m",
               "弱风化嵌岩成孔m","桩身混凝土m³","混凝土等级","归属分项"], piles)


def extended_foundation_table(payload, columns, old_rows):
    piers = payload["aqueduct_substructure_piers"]
    by_pit = {ident: pier for pier in piers for ident in pier["pit_ids"]}
    measured = {r["asset_id"]: r for r in payload.get("rows", ())}
    settings = {p["asset_id"]: p for p in payload["inputs"]["workbench"].get("pits", ())}
    extra = ["墩号","基础型式","各阶尺寸（横×顺×厚）m","建基判据","顺水流地形高差m","基础砼m³",
             "垫层砼m³","桩顶系梁毛砼m³","桩顶系梁净砼m³","覆盖层开挖m³","基岩开挖m³","基坑回填m³",
             "基坑分级坡比","桩身砼m³","基底换填砼m³","系梁与桩身交叠m³","系梁计算式"]

    def values(pier, pit):
        f, q = pier["preset"]["foundation"], pier["quantities"]
        t, slopes = pier["terrain"], pier["pit_defaults"]
        tiers = " / ".join(f'{r["width_y"]:g}×{r["length_x"]:g}×{r["thickness"]:g}' for r in f.get("tiers", ()))
        kind = f["foundation_kind"]
        if not tiers and kind == "pile_cap":
            tiers = f'{f["cap_width_y"]:g}×{f["cap_length_x"]:g}×{f["cap_thickness"]:g}'
        if not tiers and kind == "end_abutment":
            tiers = f'{f["width_y"]:g}×{f["length_x"]:g}×{f["thickness"]:g}'
        rule = pier["foundation_evidence"]["rule"]
        diff = pier["foundation_evidence"].get("flow_difference_m", abs(t["front"]-t["back"]))
        if not tiers and kind == "pile_tie_beam" and pier["foundation_tiers"]:
            tier = pier["foundation_tiers"][0]
            tiers = f'{tier["width"]:g}×{tier["length"]:g}×{tier["height"]:g}'
        slope_labels = []
        for key,label in (("overburden_slope","覆盖层"),("rock_slope","岩石")):
            ratios = slopes[key]
            if len(set(ratios.values())) == 1:
                slope_labels.append(f"{label} 1:{ratios['left']:g}")
            else:
                sides = (("left","左"),("right","右"),("front","前"),("back","后"))
                slope_labels.append(label+" "+"、".join(f"{name}1:{ratios[s]:g}" for s,name in sides))
        return [pier["label"], FOUNDATIONS[kind], tiers, rule, diff,
                pit.get("concrete_volume", q["footing"]), pit.get("bedding_volume", q["bedding"]),
                q["tie_gross"], q["tie_net"], pit.get("overburden_volume", 0.), pit.get("bedrock_volume", 0.),
                pit.get("backfill_volume", 0.), " / ".join(slope_labels),
                q["piles"], q["underfill"], q["tie_gross"]-q["tie_net"],
                pier["formulas"]["tie_net"] if q["tie_gross"] else None]

    rows = []
    for base in old_rows:
        pit_id = base[2]
        pier = by_pit.get(pit_id)
        if pier:
            base = list(base)
            pit = settings[pit_id]
            section = pit["section"]
            tiers = section["foundation_tiers"]
            fp = pier["foundation_footprint"]
            for foot in pier["terrain"].get("footprints", ()):
                if foot.get("center_xy") == pit["placement"]["center_xy"]:
                    fp = foot["footprint"]
                    break
            columns_on_foundation = [m for m in pit["associated_pier_occupancy"]
                                     if m.get("kind") in {"column", "columns"}]
            base[4] = "、".join(m["component_id"] for m in columns_on_foundation if m.get("component_id"))
            base[5] = "、".join(str(m["column_index"]) for m in columns_on_foundation if m.get("column_index"))
            base[6:8] = [pier["station"], pier["name"]]
            base[8:15] = [section["foundation_length"],section["foundation_width"],section["foundation_height"],
                          "concrete",section["material_grade"],tiers[0]["bottom_elevation"],tiers[-1]["top_elevation"]]
            base[15:20] = [fp["terrain_min_elevation"],fp["terrain_max_elevation"],fp["footprint_area_m2"],
                           fp["coverage_area_m2"],{"strong":"强风化","weak":"弱风化"}.get(pier["geology"].get("bearing_layer"))]
            geology = pier["geology"]
            weak = geology.get("bearing_layer") == "weak"
            top_depth = geology["strong_bottom_depth_m" if weak else "strong_top_depth_m"]
            bottom_depth = geology.get("weak_bottom_depth_m" if weak else "strong_bottom_depth_m")
            base[20] = pier["ground_elevation"]-top_depth
            base[21] = None if bottom_depth is None else pier["ground_elevation"]-bottom_depth
            base[22] = base[20]-base[13]
            c = pit["construction"]
            base[27] = "  ".join(f'{name} {c["working_space_"+side]:g}m' for side,name in
                                 (("left","左"),("right","右"),("front","前"),("back","后")))
            base[28] = (f'TIN {fp["intersected_triangle_count"]} 面，完整覆盖 {fp["coverage_area_m2"]:.3f} m²。'
                        f'控制条件：{pier["foundation_evidence"]["rule"]}')
            base[29] = NOTE
        rows.append(base + (values(pier, measured[pit_id]) if pier else [None]*len(extra)))
    for pier in piers:
        if pier["pit_ids"]:
            continue
        base = [None]*len(columns)
        base[:8] = [_route_name(payload, pier), pier["asset_id"], None, None, None, None, pier["station"], pier["name"]]
        base[13:17] = [pier["foundation_bottom_elevation"], pier["foundation_top_elevation"],
                       pier["terrain"]["minimum"], pier["terrain"]["maximum"]]
        base[29] = NOTE
        rows.append(base + values(pier, {}))
    return "排架基础与基坑", [*columns, *extra], rows
