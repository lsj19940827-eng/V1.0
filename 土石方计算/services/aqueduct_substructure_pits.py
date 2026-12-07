"""Turn the generated pier solids into independently located four-sided pits."""
from __future__ import annotations

import hashlib
import math
from collections import defaultdict
from copy import deepcopy

import numpy as np

from .contracts import ConstructionInputError
from .layered_excavation import PIT_LAYER_MODE
from .section_geometry import number


SIDES = ("front", "back", "left", "right")
FOUNDATION_NAMES = {"stepped_spread": "板式扩大基础", "pile_cap": "群桩承台",
                    "end_abutment": "端部基础", "pile_tie_beam": "桩顶横系梁"}


def pit_slope_break(ground, start_offset, floor, sign, thickness, rock_slope):
    """First daylight of the lower rock slope on the surveyed rock interface."""
    from ..core.cross_section import CrossSectionCalculator
    from ..adapters.independent_assets import _ground_at
    origin = (start_offset, floor)
    if _ground_at(ground, start_offset)-thickness <= floor:
        return 0., origin
    rock_line = [(u,z-thickness) for u,z in ground]
    hit = CrossSectionCalculator._ray_ground_hit(origin, (sign*rock_slope, 1.), rock_line)
    if hit is None:
        raise ConstructionInputError("基坑岩坡未在测区内与基覆界面相交")
    return hit


def _cap_occupancy(pier, x0, y0):
    # These two profiles are generated from _cap_geometry and are also
    # present in previously adopted v2 designs.
    contours = pier.get("contours", {})
    front = next((s["points"] for s in contours.get("front", ()) if s["kind"] == "cap"), None)
    if front is None:
        return None
    side = next(s["points"] for s in contours["side"] if s["kind"] == "cap")
    transverse = [[y-y0, z] for y, z in front]
    longitudinal = [[x-x0, z] for x, z in side]
    return {"kind": "cap", "local_start": min(x for x, _ in longitudinal),
            "local_end": max(x for x, _ in longitudinal),
            "left": min(y for y, _ in transverse), "right": max(y for y, _ in transverse),
            "bottom_elevation": min(z for _, z in longitudinal), "top_elevation": max(z for _, z in longitudinal),
            "profile_axis": "x", "profile_points": longitudinal, "transverse_profile": transverse}


def _occupancies(pier, x0, y0, tiers, floor, include_piles):
    parts = []
    independent = pier["preset"]["foundation"].get("shared_across_columns") is False
    column_index = 0
    for original in pier["occupancies"]:
        is_column = original["kind"] in ("column", "columns")
        if is_column:
            column_index += 1
        if original["top_elevation"] <= floor:
            continue
        if independent and is_column:
            x = (original["local_start"]+original["local_end"])/2
            y = (original["left"]+original["right"])/2
            if abs(x-x0)>1e-9 or abs(y-y0)>1e-9:
                continue
        item = deepcopy(original)
        if is_column:
            item.update(component_id=f"{pier['pier_id']}-column-{column_index}", column_index=column_index)
        item["local_start"] -= x0
        item["local_end"] -= x0
        item["left"] -= y0
        item["right"] -= y0
        if item.get("profile_axis"):
            origin = x0 if item["profile_axis"] == "x" else y0
            item["profile_points"] = [[u-origin, z] for u, z in item["profile_points"]]
        parts.append(item)
    cap = _cap_occupancy(pier, x0, y0)
    if cap and cap["top_elevation"] > floor:
        parts.append(cap)
    if include_piles:
        for pile in pier["piles"]:
            if pile["top_elevation"] <= floor:
                continue
            radius = pile["diameter"] / 2
            x, y = pile["x_offset"] - x0, pile["y_offset"] - y0
            parts.append({"kind": "pile", "radius": radius, "local_start": x-radius,
                          "local_end": x+radius, "left": y-radius, "right": y+radius,
                          "bottom_elevation": pile["bottom_elevation"], "top_elevation": pile["top_elevation"]})
    if pier.get("underfill_bottom_elevation") is not None:
        tier = tiers[0]
        parts.append({"kind": "underfill", "local_start": -tier["length"]/2, "local_end": tier["length"]/2,
                      "left": -tier["width"]/2, "right": tier["width"]/2,
                      "bottom_elevation": pier["underfill_bottom_elevation"],
                      "top_elevation": pier["underfill_top_elevation"]})
    return parts


def _pit_construction(pier, foundation, base, center, direction, normal, interpolator):
    from ..adapters.independent_assets import _ground_component
    defaults = pier["pit_defaults"]
    space = {side: number(defaults["working_space"], side) for side in SIDES}
    bed = number(foundation, "bedding_thickness", 0)
    extension = number(foundation, "bedding_extension", 0) if bed else 0.
    floor = base["bottom_elevation"] - bed
    if pier.get("underfill_bottom_elevation") is not None:
        floor = min(floor, pier["underfill_bottom_elevation"])
    c = {"target_mode": "restore_terrain", "excavation_base_mode": "flat",
         "bedding_thickness": bed, "bedding_extension": extension, "bedding_grade": foundation.get("bedding_grade", ""),
         "bedding_material": "concrete",
         "backfill_max_elevation": pier["frame_top_elevation"] - number(defaults, "backfill_top_clearance_below_frame_top_m"),
         "excavation_layer_mode": PIT_LAYER_MODE,
         "overburden_thickness": number(pier["geology"], "overburden_thickness_m")}
    extents = {}
    for side, axis, dimension in (("front", direction, "length"), ("back", -direction, "length"),
                                  ("right", normal, "width"), ("left", -normal, "width")):
        half = base[dimension]/2 + extension + space[side]
        extents[side] = half
        if interpolator is None:
            raise ConstructionInputError("分层基坑须按当前天然地形读取四侧岩面")
        ground = _ground_component(interpolator, center, axis, (0., half))
        rock = number(defaults["rock_slope"], side)
        cover = number(defaults["overburden_slope"], side)
        rock_height, _ = pit_slope_break(ground, half, floor, 1, c["overburden_thickness"], rock)
        stages = [{"height": rock_height, "slope": rock, "berm_width": 0.}] if rock_height > 0 else []
        stages.append({"height": None, "slope": cover, "berm_width": 0.})
        c.update({f"working_space_{side}": space[side], f"overburden_slope_{side}": cover,
                  f"bedrock_slope_{side}": rock, f"excavation_stages_{side}": stages})
    return c, floor, extents


def substructure_pits(asset, alignment, *, route_id, parent_asset_id, tin, cancelled=None, pier_records=None, interpolator=None):
    layout = asset["section"].get("aqueduct_frame_layout") or {}
    if layout.get("schema_version") != 2:
        return []
    from ..core.tin_interpolator import TINInterpolator
    if interpolator is None and tin is not None:
        interpolator = TINInterpolator(tin)
    result = []
    for pier in layout["generated_snapshot"]["piers"] if pier_records is None else pier_records:
        if cancelled is not None and cancelled():
            break
        foundation = pier["preset"]["foundation"]
        kind = foundation["foundation_kind"]
        if not foundation.get("excavate_pit", True):
            continue
        if kind == "pile_tie_beam":
            from .aqueduct_substructure import tie_pit_required
            if not tie_pit_required(foundation, pier["terrain"], pier["pit_floor_elevation"]):
                continue
        elif kind == "end_abutment" and pier.get("terrain"):
            terrain = pier["terrain"]
            if pier["pit_floor_elevation"] >= terrain.get("pit_ground_max", terrain["maximum"]):
                continue
        grouped = defaultdict(list)
        for tier in pier["foundation_tiers"]:
            grouped[(tier.get("offset_x", 0.), tier.get("offset_y", 0.))].append(tier)
        station = pier["station"]
        angle = alignment.get_tangent_angle_at_station(station)
        direction = np.array([math.cos(angle), math.sin(angle)])
        normal = np.array([direction[1], -direction[0]])
        origin = np.asarray(alignment.get_xy_at_station(station))
        for index, ((x0, y0), tiers) in enumerate(grouped.items(), 1):
            center = origin + x0*direction + y0*normal
            base = tiers[0]
            construction, floor, extents = _pit_construction(pier, foundation, base, center, direction, normal, interpolator)
            length, width = base["length"], base["width"]
            start, end = station + x0 - length/2, station + x0 + length/2
            overhang = start < asset["station_start"] or end > asset["station_end"]
            if overhang and not (kind == "end_abutment" and foundation.get("allow_boundary_overhang")):
                raise ConstructionInputError(f"{pier['label']}基础实体桩号越出渡槽范围")
            component = "substructure-" + pier["pier_id"]
            if len(grouped) > 1:
                component += f"-{index}"
            ident = hashlib.sha256((route_id + ":" + asset["asset_id"] + ":" + component).encode()).hexdigest()[:16]
            grade = foundation.get("concrete_grade_cap" if kind == "pile_cap" else
                                   "concrete_grade_tie" if kind == "pile_tie_beam" else "concrete_grade", "")
            name = f"{pier['label']} {FOUNDATION_NAMES[kind]}"
            if len(grouped) > 1:
                name += f" {index}"
            result.append({
                "asset_id": "aqueduct-foundation-"+ident, "name": asset.get("name", asset["asset_id"])+" · "+name,
                "kind": "pit", "section_type": "rectangular_pit", "enabled": True, "generated_aqueduct_foundation": True,
                "parent_asset_id": parent_asset_id or asset["asset_id"], "parent_original_asset_id": asset["asset_id"],
                "parent_route_id": route_id, "parent_component_id": component,
                "parent_station_start": start, "parent_station_end": end,
                "substructure_pier_id": pier["pier_id"], "foundation_kind": kind, "boundary_overhang": overhang,
                "placement": {"center_xy": center.tolist(), "direction": direction.tolist()}, "construction": construction,
                "section": {"bottom_length": extents["front"]+extents["back"], "bottom_width": extents["left"]+extents["right"],
                            "bottom_extents": extents, "foundation_length": length, "foundation_width": width,
                            "foundation_height": sum(t["height"] for t in tiers), "floor_elevation": floor,
                            "bedding_bottom_elevation": base["bottom_elevation"]-construction["bedding_thickness"],
                            "foundation_tiers": deepcopy(tiers), "material_grade": grade,
                            "foundation_quantity_analytical": kind == "pile_tie_beam",
                            "material_specs": {"concrete": {"material": "concrete", "grade": grade, "name": name}}},
                "associated_pier_occupancy": _occupancies(pier, x0, y0, tiers, floor, kind in ("pile_tie_beam","pile_cap")),
                "source_identity": asset.get("source_identity"),
                **({"flow_section": asset["flow_section"]} if asset.get("flow_section") else {})})
    return result
