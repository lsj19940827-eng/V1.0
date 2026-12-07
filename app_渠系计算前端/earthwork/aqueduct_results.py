"""Read-only grouping of measured aqueducts, their pits and material schedules."""
from collections import defaultdict
from math import fsum

from 土石方计算.services.section_scheme_bindings import format_station
from 土石方计算.services.special_pipe_materials import _is_concrete


STEEP_PIT_REACH_M = 20.


def is_aqueduct(row):
    return row.get("kind") == "aqueduct" or row.get("section_type") in {"aqueduct_u", "aqueduct_rectangular"}


def owner_key(row):
    return (str(row.get("route_id") or row.get("network_id") or ""), row.get("asset_id"))


def pit_center(row):
    start, end = row.get("parent_station_start"), row.get("parent_station_end")
    return (start + end) / 2 if start is not None and end is not None else None


def pit_position(row, prefixes):
    center = pit_center(row)
    if center is None:
        return None
    station = format_station(center, prefixes.get(str(row.get("parent_route_id") or ""), "K"), fixed_precision=True)
    start, end = row.get("station_start"), row.get("station_end")
    local = f"（顺槽 {start:+.1f}～{end:+.1f} m）" if start is not None and end is not None else ""
    return f"中心 {station}{local}"


def quantity_groups(rows):
    parents = {owner_key(row) for row in rows if is_aqueduct(row)}
    children = defaultdict(list)
    roots = []
    for row in rows:
        key = (str(row.get("parent_route_id") or ""), row.get("parent_asset_id"))
        if row.get("generated_aqueduct_foundation") and key in parents:
            children[key].append(row)
        else:
            roots.append(row)
    for row in roots:
        pits = sorted(children.get(owner_key(row), ()), key=lambda pit: pit_center(pit) or 0.)
        yield row, pits


def centerline_pit_reach(pier):
    """Farthest opening on the longitudinal section through the support centre."""
    return max((abs(x) for contour in pier.get("contours",{}).get("side",())
                if contour["kind"] == "excavation" for x,_ in contour["points"]), default=None)


def steep_pits(pits, piers=()):
    by_pier = {(p.get("route_id"),p.get("asset_id"),p.get("pier_id")):centerline_pit_reach(p) for p in piers}
    flagged = set()
    for pit in pits:
        reach = by_pier.get((pit.get("parent_route_id"),pit.get("parent_asset_id"),pit.get("substructure_pier_id")))
        if reach is None:
            reach = max(abs(pit.get("station_start") or 0.),abs(pit.get("station_end") or 0.))
        if reach > STEEP_PIT_REACH_M:
            flagged.add(pit["asset_id"])
    return flagged


MATERIAL_NAMES = {"concrete":"混凝土", "bedding":"垫层/找平", "mortar":"砂浆", "geomembrane":"防渗膜",
                  "membrane":"防渗膜", "steel":"钢材", "sand":"砂料", "rockfill":"石渣换填",
                  "sand_gravel":"砂砾料", "shotcrete":"喷射混凝土"}
UNIT_NAMES = {"m3":"m³", "m2":"m²", "count":"件"}


def _part_name(item, aqueduct):
    cid, category = item.get("component_id") or "", item.get("scope_category")
    if cid in {"bedding", "substructure_bedding"}:
        return "垫层"
    if cid == "substructure_piles":
        return "灌注桩"
    if cid.startswith("substructure_drill_"):
        return "桩基成孔"
    if aqueduct and cid.startswith("aqueduct_frame_"):
        return "上部排架"
    if category in {"pier", "support", "foundation", "tie_rod", "joint_waterstop"}:
        return {"pier":"上部排架", "support":"支座与垫石", "foundation":"基础", "tie_rod":"槽身拉杆",
                "joint_waterstop":"接缝止水"}[category]
    if aqueduct and (cid == "concrete" or cid.startswith("aqueduct_")):
        return "槽身"
    return item.get("name") or cid or "结构"


def material_subtotals(payload):
    """Keep routes, parent structures, material grades and unlike units separate."""
    rows = payload.get("assets") or payload.get("rows") or ()
    by_owner = {owner_key(row): row for row in rows}
    grouped, concrete = defaultdict(list), defaultdict(list)
    for item in payload.get("quantity_items") or ():
        quantity = item.get("quantity")
        if quantity is None:
            continue
        key = (str(item.get("parent_route_id") or item.get("route_id") or ""),
               item.get("parent_asset_id") or item.get("asset_id"))
        owner = by_owner.get(key, {})
        name = owner.get("name") or item.get("asset_name") or key[1] or "工程"
        grade = str(item.get("grade") or "").strip() or "未指定"
        part = _part_name(item, is_aqueduct(owner))
        material = item.get("material") or "未指定"
        amount = float(quantity)
        if amount == 0.:
            continue
        grouped[key, name, part, material, grade, item.get("unit") or ""].append(amount)
        if _is_concrete(item):
            concrete[grade].append(amount)
    source = (payload.get("inputs") or {}).get("workbench") or {}
    lines = {str(n.get("route_id") or n.get("network_id") or n.get("name") or ""):n.get("name")
             for n in source.get("networks") or ()}
    by_part = [(lines.get(key[0]) or key[0] or "—", name, part, MATERIAL_NAMES.get(material, material), grade,
                (f"{fsum(values):,.0f}" if unit == "count" and fsum(values).is_integer()
                 else f"{fsum(values):,.3f}"), UNIT_NAMES.get(unit, unit))
               for (key, name, part, material, grade, unit), values in grouped.items()]
    by_part.sort(key=lambda row: row[:5])
    by_grade = [(grade, f"{fsum(values):,.3f}") for grade, values in sorted(concrete.items())]
    return by_part, by_grade


def draw_body_review(axes, section, piers, *, ground, structure, prefix="K"):
    import numpy as np
    from shapely.geometry import LineString
    from 土石方计算.io.workbench_drawings import ground_parts, polygons

    geometry = section.get("structure_geometry") or {}
    bodies = polygons((geometry.get("materials") or {}).get("concrete")) or polygons(geometry.get("outer"))
    ground_z = None
    if ground:
        for i, points in enumerate(ground_parts(section)):
            axes.plot(*points.T, color="#674C33", lw=1.6, label="实测原地面" if i == 0 else None)
            if points[0, 0] <= 0. <= points[-1, 0]:
                ground_z = float(np.interp(0., points[:, 0], points[:, 1]))
    floor = None
    if structure:
        for i, poly in enumerate(bodies):
            for j, ring in enumerate((poly.exterior, *poly.interiors)):
                axes.plot(*ring.xy, color="#365D70", lw=1.5, label="槽身" if i == j == 0 else None)
            _, low, _, high = poly.bounds
            cut = poly.intersection(LineString([(0., low - 1.), (0., high + 1.)]))
            if not cut.is_empty:
                floor = min(cut.bounds[1], floor) if floor is not None else cut.bounds[1]
        pier = next((p for p in piers if abs(p["station"] - section["station"]) < .0005), None)
        if pier:
            first = True
            for contour in pier.get("contours", {}).get("front", ()):
                if contour.get("closed") and contour.get("points"):
                    points = np.asarray(contour["points"])
                    axes.fill(*points.T, facecolor="#E1EAF0", edgecolor="#728D9B",
                              label=pier["label"] + " 排架与基础" if first else None)
                    first = False
    if ground_z is not None and floor is not None:
        clearance = floor - ground_z
        label = f"轴线处槽底净高 {clearance:.3f} m" if clearance >= 0 else f"轴线处槽底低于地面 {-clearance:.3f} m"
        axes.annotate("", (0., floor), (0., ground_z),
                      arrowprops={"arrowstyle":"<->", "color":"#59766E"})
        axes.annotate(label, (0., (ground_z + floor) / 2), xytext=(8, 2), textcoords="offset points",
                      fontfamily="Microsoft YaHei", fontsize=9,
                      bbox={"facecolor":"white", "edgecolor":"none", "alpha":.85})
    axes.set_title(f"渡槽横断面 · {format_station(section['station'], prefix, fixed_precision=True)}", fontfamily="Microsoft YaHei")
    axes.set_xlabel("横向偏距（m）", fontfamily="Microsoft YaHei")
    axes.set_ylabel("高程（m）", fontfamily="Microsoft YaHei")
    axes.set_aspect("equal", adjustable="datalim")
    axes.ticklabel_format(style="plain", useOffset=False)
