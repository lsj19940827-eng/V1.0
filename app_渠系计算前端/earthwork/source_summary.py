"""Source-card summaries use route stationing and the original terrain faces."""
from collections import Counter, defaultdict

from 土石方计算.adapters.workbench_sources import restore_source_plan_alignment, trenchless_plan_alignment
from 土石方计算.services.earthwork_scope import trenchless_exclusions
from .section_preparation import route_identity


def source_routes(inputs, snapshot):
    groups = {row.route_id: row.route_group or row.route_id for row in snapshot.rows}
    routes = []
    restored = {}
    for network in inputs.get("networks", ()):
        route = route_identity(network)
        group = groups.get(route, route)
        alignment = network.get("alignment")
        if not hasattr(alignment, "elements"):
            continue
        extent = network.get("source_route_extent")
        if extent and group not in restored:
            restored[group] = restore_source_plan_alignment(network)
        plan = restored.get(group) or alignment
        if plan is alignment or not any(previous is plan for _, previous in routes):
            routes.append((group, plan))
    for record in trenchless_exclusions(inputs):
        route = str(record.get("route_id") or record.get("network_id") or "")
        group = groups.get(route, route)
        if restored.get(group):
            continue
        alignment = trenchless_plan_alignment(record)
        if alignment is not None:
            routes.append((group, alignment))
    return routes


def coverage_route_key(routes):
    # A parameter edit can copy every alignment without changing its geometry.
    def geometry(element):
        return (element["kind"], element["station_start"], element["station_end"], element["length"],
                tuple(element["start_xy"]), tuple(element["end_xy"]), element.get("tangent_angle"),
                tuple(element.get("center_xy", ())), element.get("radius"),
                element.get("start_angle"), element.get("sweep_angle"))

    return tuple((group, plan.start_station, tuple(map(geometry, plan.elements))) for group, plan in routes)


def route_length(ranges):
    """Count shared station ranges once within each physical route."""
    groups = defaultdict(list)
    for group, start, end in ranges:
        groups[group].append((start, end))
    length = 0.
    for spans in groups.values():
        previous = float("-inf")
        for start, end in sorted(spans):
            length += max(0., end - max(previous, start))
            previous = max(previous, end)
    return length


def design_summary(routes, rows):
    if not rows:
        return ""
    lines = []
    if routes:
        length = route_length((group, plan.start_station, plan.end_station) for group, plan in routes)
        names = list(dict.fromkeys(row.route_name for row in rows if row.route_name and row.route_id))
        title = names[0] if len(names) == 1 else f"{len({group for group, _ in routes})} 条"
        lines.append(f"线路 {title} · 轴线总长 {length / 1000:,.3f} km")
    counts = Counter("连接段" if row.transition_id else row.structure for row in rows)
    lines.append("对象 " + " · ".join(f"{name} {count}" for name, count in counts.items()))
    return "\n".join(lines)


def terrain_statistics(identity, tin):
    if tin is None and not identity:
        return ""
    bounds = identity.get("bounds")
    parts = []
    if bounds is not None and len(bounds) == 2 and all(len(point) >= 3 for point in bounds):
        parts.append(f"高程 {bounds[0][2]:,.2f} ～ {bounds[1][2]:,.2f} m")
    elif tin is not None and len(tin.points):
        z = tin.points[:, 2]
        parts.append(f"高程 {z.min():,.2f} ～ {z.max():,.2f} m")
    if identity.get("original_point_count") is not None:
        parts.append(f"测点 {identity['original_point_count']:,} 个")
    elif tin is not None or identity.get("vertex_count") is not None:
        count = len(tin.points) if tin is not None else identity["vertex_count"]
        parts.append(f"网格顶点 {count:,} 个")
    return "\n".join(parts)


def terrain_coverage(tin, routes, token):
    from 土石方计算.services.centerline_profile import cut_centerline_profile

    missing = []
    for group, plan in routes:
        token.raise_if_cancelled()
        profile = cut_centerline_profile(tin, {"alignment": plan}, sample_step=max(20., plan.total_length / 1000),
                                         cancelled=lambda: token.is_cancelled)
        missing.extend((group, row["station_start"], row["station_end"]) for row in profile["missing_ranges"])
    return route_length(missing)
