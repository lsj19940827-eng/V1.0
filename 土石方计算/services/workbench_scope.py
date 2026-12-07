"""Track pending objects and station ranges for section calculation."""
from copy import deepcopy
from dataclasses import dataclass

from .quantity_terms import construction_field_label, quantity_message

from .contracts import ConstructionInputError, finite_number


DEFERRED_SCOPE = "partial_assets"
DEFERRED_FIELD = "calculation_deferred"
AUTOMATIC_RANGE_SCHEDULE = "automatic_range_schedule"
RECOVERABLE_CODES = frozenset({
    "missing_terrain", "section_terrain_unavailable",
    "missing_alignment", "missing_station_range", "missing_profile", "missing_construction",
    "missing_pipe_dimensions", "unsupported_section_geometry",
    "unsupported_coupled_pipe_curve", "unsupported_pipe_curvature_radius",
    "whole_object_schedule", AUTOMATIC_RANGE_SCHEDULE,
})


class AssetDataPending(ConstructionInputError):
    """A known data condition whose owning object can be deferred."""

    def __init__(self, message, *, code, diagnostics=None):
        self.code = code
        self.diagnostics = diagnostics or []
        super().__init__(message)


def supports_partial_calculation(inputs):
    """A saved length schedule must identify its groups before it can be partitioned."""
    config = inputs.get("special_pipe_materials")
    return not config or isinstance(config, dict) and isinstance(config.get("groups"), dict)


@dataclass(frozen=True)
class ScheduleScope:
    field: str
    identifier: str
    members: frozenset
    reason: str
    inactive: bool
    partial_selection: bool = False
    unassigned: bool = False
    whole_object: bool = True

    def awaiting(self, pending):
        return self.whole_object and (self.partial_selection or not self.members.isdisjoint(pending))


def schedule_scopes(inputs):
    """Resolve schedule dependencies to the actual (route, part) keys."""
    from .section_scheme_bindings import _root, _route
    config = inputs.get("special_pipe_materials") or {}
    groups = config.get("groups", {}) if isinstance(config, dict) else {}
    if not isinstance(groups, dict):
        groups = {}
    rows = inputs.get("slope_support_rows") or ()
    if not groups and not rows:
        return ()
    assets = list(_assets(inputs))
    scopes = []
    configured_groups = [(key, group) for key, group in groups.items() if isinstance(group, dict)
                         and group.get("mode") in {"station", "length"}]
    if configured_groups:
        from .pipe_construction_objects import pipe_objects_by_scope
        pipes = pipe_objects_by_scope(inputs)
        for key, group in configured_groups:
            owner = str(group.get("route_id")), str(group.get("asset_id"))
            pipe = next((parts for parts in pipes.values() if any(
                (_route(net), _root(part)) == owner for net, part in parts)), ())
            members = ([(_route(net), part) for net, part in pipe] if pipe else
                       [(route, part) for route, part in assets if (route, _root(part)) == owner])
            ids = frozenset((route, part["asset_id"]) for route, part in members
                            if part.get("enabled", True) or _selected_profile_gap(part))
            inactive = bool(members) and not ids
            whole_object = group["mode"] == "length" and bool(group.get("rows"))
            name = next((a.get("base_name") or a.get("name") for r, a in assets
                         if (r, _root(a)) == owner), None) or owner[1]
            partial = bool(ids) and len(ids) < len(members)
            reason = (f"{name}配置了按全线占比或总长度计量的特殊段，"
                      + ("已有区段未纳入，该管道暂缓算量" if partial else "需先补齐该管道缺口"))
            scopes.append(ScheduleScope("special_pipe_materials", key, ids, reason, inactive, partial,
                                        whole_object=whole_object))
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            continue
        route, owner = row.get("route_id"), row.get("asset_id")
        parts = [(r, a) for r, a in assets if (not route or route == r) and
                 (owner in {_root(a), a.get("asset_id")} if owner else
                  a.get("kind") in {"channel", "open_channel"} or a.get("section_type") in
                  {"trapezoidal_channel", "rectangular_channel", "u_channel", "compound_trapezoidal_channel"})]
        members = frozenset((r, a["asset_id"]) for r, a in parts if a.get("enabled", True))
        partial = bool(members) and len(members) < len(parts)
        # Older workbooks may have an independent support schedule with no owner.
        # With multiple possible owners only the schedule needs to wait.
        unassigned = not (route or owner) and len({(r, _root(a)) for r, a in parts}) > 1
        name = f"坡面支护清单「{row.get('name') or row.get('id')}」"
        if unassigned:
            reason = name + "尚未指定所属渠道，部分区段未计，支护长度暂缓计量"
        elif partial:
            reason = name + "按全段长度计量，所属渠道已有区段未纳入"
        else:
            reason = name + "按全段长度计量，需先补齐所属渠道缺口"
        scopes.append(ScheduleScope("slope_support_rows", row.get("id"), members, reason,
                                    bool(parts or route or owner) and not members, partial, unassigned))
    return tuple(scopes)


def schedule_holds(scopes, pending, *, include_selection=True):
    """Overlapping whole-object schedules hold the union of their affected parts."""
    affected = set(pending)
    reasons = {}
    while True:
        previous = len(affected)
        for scope in scopes:
            if scope.whole_object and not scope.unassigned and (not scope.members.isdisjoint(affected)
                                         or include_selection and scope.partial_selection):
                affected.update(scope.members)
                for key in scope.members:
                    reasons.setdefault(key, scope.reason)
        if len(affected) == previous:
            return reasons


def stale_material_owners(inputs, scopes):
    """Identify the pipeline whose saved length allowance no longer fits its specification."""
    active = {scope.identifier: scope for scope in scopes if scope.field == "special_pipe_materials"
              and scope.whole_object and scope.members and not scope.partial_selection}
    if not active:
        return {}
    from .special_pipe_materials import invalid_special_material_groups
    try:
        stale = invalid_special_material_groups(inputs)
    except (ValueError, TypeError, KeyError):
        # Project-wide validation still reports malformed material data.
        return {}
    return {part: row["reason"] for row in stale if row["group_id"] in active
            for part in active[row["group_id"]].members}


def _source_part_id(part):
    origin = part.get("automatic_terrain_gap_origin") or part.get("automatic_unsupported_pipe_origin") or {}
    return origin.get("source_asset_id", part["asset_id"])


def _automatic_schedule_gaps(inputs):
    """Return the original selected parts, including suspensions found on a post-survey split."""
    from .unmeasured_terrain_scope import AUTOMATIC_TERRAIN_GAP_FIELD
    from .unsupported_pipe_scope import AUTOMATIC_UNSUPPORTED_PIPE_FIELD

    gaps = {}
    for field, reason in ((AUTOMATIC_TERRAIN_GAP_FIELD, "地形缺测"), (AUTOMATIC_UNSUPPORTED_PIPE_FIELD, "悬空")):
        state = inputs.get(field) or {}
        originals = {s["source_asset_ref"]: _source_part_id(s["asset"]) for s in state.get("source_assets", ())}
        references = {(row["route_id"], originals[row["source_asset_ref"]]): row["source_asset_ref"]
                      for row in state.get("ranges", ())}
        if references:
            gaps[reason] = references
    return gaps


def measurable_schedules(inputs, *, issues=None, require_complete_owners=False):
    """Project schedules for takeoff while retaining all declarations in the saved inputs."""
    if not inputs.get("special_pipe_materials") and not inputs.get("slope_support_rows"):
        return inputs
    pending = {(r, _source_part_id(a)) for r, a in _assets(inputs) if a.get(DEFERRED_FIELD) or _selected_profile_gap(a)}
    basis = inputs
    gaps = _automatic_schedule_gaps(inputs)
    surviving = {(r, _source_part_id(a)) for r, a in _assets(inputs) if a.get("enabled", True)} if gaps else set()
    if gaps:
        from .workbench_automatic_ranges import restore_workbench_automatic_ranges
        basis = restore_workbench_automatic_ranges(inputs)
        pending.update(*gaps.values())
    source = dict(inputs)
    for scope in schedule_scopes(basis):
        causes = [reason for reason, keys in gaps.items() if not scope.members.isdisjoint(keys)]
        wholly_skipped = bool(causes) and scope.members.isdisjoint(surviving)
        if not scope.inactive and not scope.awaiting(pending) and not wholly_skipped:
            continue
        if (require_complete_owners and scope.partial_selection and not scope.unassigned
                and not scope.members.issubset(pending)):
            raise AssetDataPending(scope.reason, code="whole_object_schedule", diagnostics=[
                {"route_id": route, "asset_id": asset, "code": "whole_object_schedule", "message": scope.reason}
                for route, asset in sorted(scope.members - pending)])
        if scope.unassigned and not scope.inactive and issues is not None:
            issues.append({"asset_id": "slope_support:" + scope.identifier, "name": "未归属的坡面支护",
                           "status": "pending", "message": scope.reason})
        elif wholly_skipped and scope.whole_object and issues is not None:
            source_ref = next(ref for key, ref in gaps[causes[0]].items() if key in scope.members)
            issues.append({"asset_id": scope.identifier, "name": "整段计量清单", "status": "pending",
                           "source_asset_ref": source_ref,
                           "message": "所属对象有" + "、".join(causes) + "区段。" + scope.reason})
        if scope.field == "slope_support_rows":
            source[scope.field] = [r for r in source[scope.field] if r.get("id") != scope.identifier]
        else:
            config = source[scope.field]
            source[scope.field] = {**config, "groups": {key: value for key, value in config["groups"].items()
                                                       if key != scope.identifier}}
            if not source[scope.field]["groups"]:
                source.pop(scope.field)
    return source


def defer_incomplete_range_schedules(original, scoped):
    """Hold only the owner after both survey coverage and pipe support have been assessed."""
    if not (original.get("special_pipe_materials") or original.get("slope_support_rows")):
        return
    gaps = _automatic_schedule_gaps(scoped)
    if not gaps:
        return
    scopes = schedule_scopes(original)
    holds = {reason: schedule_holds(scopes, keys, include_selection=False) for reason, keys in gaps.items()}
    pending = []
    for route, part in _assets(scoped):
        key = route, _source_part_id(part)
        causes = [reason for reason, held in holds.items() if key in held]
        if causes and part.get("enabled", True) and not part.get(DEFERRED_FIELD):
            pending.append({"route_id": route, "asset_id": part["asset_id"], "code": AUTOMATIC_RANGE_SCHEDULE,
                            "source_asset_id": key[1],
                            "message": "所属对象有" + "、".join(causes) + "区段。" + holds[causes[0]][key]})
    defer_calculation_assets(scoped, pending)


def _selected_profile_gap(asset):
    return (asset.get("pipe_profile_choice") == "pending_gap"
            and (asset.get("pipe_profile_partition") or {}).get("enabled_before_gap", True))


def missing_construction_fields(asset, *, check_tunnel_section):
    from .layered_excavation import validate_layer_asset
    from .construction_rules import effective_construction

    construction = effective_construction(asset)
    layer = validate_layer_asset(asset)
    tunnel = asset.get("kind") == "tunnel" or asset.get("section_type") in {
        "arch_tunnel", "circular_tunnel", "flat_bottom_tunnel", "horseshoe_tunnel"}
    required = ["excavation_clearance"] if tunnel else [
        "working_space_left", "working_space_right", "bedding_thickness", "bedding_extension", "target_mode"]
    if not tunnel and layer is None:
        required.extend("excavation_slope_" + side for side in ("left", "right")
                        if construction.get("excavation_stages_" + side) is None)
    if construction.get("target_mode") in {"union_terrain", "cover_depth", "cover_above_terrain"}:
        required.extend("bank_top_width_" + side for side in ("left", "right"))
        required.extend("bank_slope_" + side for side in ("left", "right")
                        if construction.get("bank_stages_" + side) is None)
    if construction.get("target_mode") in {"cover_depth", "cover_above_terrain"}:
        required.append("final_cover_depth")
    missing = ["construction." + field for field in required if construction.get(field) is None]
    if check_tunnel_section and tunnel:
        section = asset.get("section") or {}
        fields = ["lining_thickness", "shotcrete_thickness"]
        if asset.get("source_tunnel_parameters") and asset.get("section_type") in {"arch_tunnel", "flat_bottom_tunnel"}:
            fields.append("base_thickness")
        missing.extend("section." + field for field in fields if section.get(field) is None)
    return missing


def _assets(inputs):
    for index, network in enumerate(inputs.get("networks", []), 1):
        route = str(network.get("route_id", network.get("network_id", network.get("name", f"route-{index}"))))
        for asset in network.get("assets", []):
            yield route, asset


def clear_calculation_deferrals(inputs):
    """A new run rechecks every selected object against current source data."""
    for _, asset in _assets(inputs):
        asset.pop(DEFERRED_FIELD, None)


def clear_automatic_schedule_deferrals(inputs):
    """Release previous survey/support holds, including siblings outside the last automatic cut."""
    for _, asset in _assets(inputs):
        record = asset.get(DEFERRED_FIELD) or {}
        if (record.get("code") == AUTOMATIC_RANGE_SCHEDULE or
                record.get("code") == "missing_terrain" and str(record.get("reason")).startswith("所属对象有地形缺测区段。")):
            asset.pop(DEFERRED_FIELD, None)


def recorded_calculation_deferrals(inputs):
    return ([asset[DEFERRED_FIELD] for _, asset in _assets(inputs)
             if asset.get("enabled", True) and asset.get(DEFERRED_FIELD)]
            + tunnel_deferrals(inputs.get("excluded", [])))


def tunnel_deferrals(excluded):
    return [row for row in excluded if row.get("code") == "tunnel_exposed"
            and row.get("scope_status") == "automatic_excluded_interval"]


def calculation_asset_data_issue(network, asset, *, require_profile):
    """Identify missing route and design facts for an in-scope object."""
    from .pipe_profile_partitions import awaiting_water_profile_parts
    if awaiting_water_profile_parts(asset):
        return "missing_profile", "水面线纵断面分段待确认"
    if asset.get("pipe_profile_choice") == "pending_gap":
        return "missing_profile", "设计纵断面缺口待补，补齐后可纳入本次计算"
    alignment = network.get("alignment")
    if alignment is None:
        return "missing_alignment", "缺少实际平面轴线"
    if asset.get("station_start") is None or asset.get("station_end") is None:
        return "missing_station_range", "缺少施工区段起止桩号"
    try:
        start = finite_number(asset["station_start"], "施工起桩")
        end = finite_number(asset["station_end"], "施工终桩")
    except ConstructionInputError as error:
        return "missing_station_range", str(error)
    if isinstance(asset["station_start"], str) or isinstance(asset["station_end"], str):
        return "missing_station_range", "施工区段起止桩号需要数值格式"
    if start >= end:
        return "missing_station_range", "施工终桩应大于起桩"
    if isinstance(alignment, dict):
        elements = alignment.get("elements") or []
        bounds = (alignment.get("start_station"), elements[-1].get("station_end")) if elements else ()
    else:
        bounds = (alignment.start_station, alignment.end_station)
    if bounds and all(value is not None for value in bounds):
        first, last = map(float, bounds)
        if start < first - 1e-7 or end > last + 1e-7:
            from .section_scheme_bindings import format_station
            return "missing_alignment", f"施工区段超出实际平面轴线 {format_station(first, fixed_precision=True)}～{format_station(last, fixed_precision=True)}，待补轴线或核对桩号"
    siphon = asset.get("siphon_axis_choice") or {}
    if siphon.get("status") in {"pending", "mismatch"}:
        return "missing_profile", siphon.get("message") or "倒虹吸纵断面待补"
    if require_profile:
        design = asset.get("design_profile")
        profile = asset.get("profile_points") or (asset.get("alignment") or {}).get("profile_points")
        if not design and len(profile or []) < 2:
            return "missing_profile", "缺少完整设计纵断面"
        if isinstance(design, dict) and design.get("elements"):
            first = design["elements"][0].get("station_start")
            last = design["elements"][-1].get("station_end")
        elif not design:
            first, last = profile[0].get("station"), profile[-1].get("station")
        else:
            first = last = None
        first, last = _record_station(first), _record_station(last)
        if first is not None and last is not None and (start < first - 1e-7 or end > last + 1e-7):
            from .section_scheme_bindings import format_station
            return "missing_profile", f"实际纵断面现有 {format_station(first, fixed_precision=True)}～{format_station(last, fixed_precision=True)}，待补施工范围内的设计高程"
    return None


def preflight_calculation_assets(inputs, *, require_profile):
    from .pipe_axis_continuity import is_in_calculation_scope
    from .section_scheme_bindings import missing_scheme_parameters

    pending = []
    gaps = {(route, asset["asset_id"]) for route, asset in _assets(inputs) if _selected_profile_gap(asset)}
    scopes = schedule_scopes(inputs)
    holds = schedule_holds(scopes, gaps)
    stale = stale_material_owners(inputs, scopes)
    for index, network in enumerate(inputs.get("networks", []), 1):
        route = str(network.get("route_id", network.get("network_id", network.get("name", f"route-{index}"))))
        for asset in network.get("assets", []):
            if not is_in_calculation_scope(asset):
                continue
            network.setdefault("alignment", None)
            issue = calculation_asset_data_issue(network, asset, require_profile=require_profile)
            scheme = (asset.get("section_scheme_binding") or {}).get("scheme_snapshot")
            if not issue and scheme and (missing := missing_scheme_parameters(asset, scheme)):
                issue = "missing_construction", "需先补全参数：" + "、".join(dict.fromkeys(map(construction_field_label, missing)))
            if not issue and (route, asset["asset_id"]) in stale:
                issue = "whole_object_schedule", stale[route, asset["asset_id"]]
            if not issue and (route, asset["asset_id"]) in holds:
                issue = "whole_object_schedule", holds[route, asset["asset_id"]]
            if issue:
                pending.append({"route_id": route, "asset_id": asset["asset_id"],
                                "code": issue[0],"message": issue[1]})
    return defer_calculation_assets(inputs, pending)


def _record_station(value):
    try:
        return finite_number(value, "桩号")
    except ConstructionInputError:
        return None


def defer_calculation_assets(inputs, diagnostics):
    """Record a known missing input only when every supplied owner is unambiguous."""
    if not diagnostics:return []
    by_id = {}
    for route, asset in _assets(inputs):
        if asset.get("enabled", True) and not asset.get(DEFERRED_FIELD):
            by_id.setdefault(asset.get("asset_id"), []).append((route, asset))
    matches = []
    for row in diagnostics:
        if row.get("code") not in RECOVERABLE_CODES or not row.get("asset_id"):
            return []
        identities = {row.get("asset_id"), row.get("original_asset_id")}-{None}
        route = row.get("route_id")
        owners = [(key, asset) for identity in identities for key, asset in by_id.get(identity, [])
                  if route is None or key == str(route)]
        if len(owners) != 1:
            return []
        key, asset = owners[0]
        if any(previous is asset for previous, _ in matches):
            continue
        start = _record_station(asset.get("station_start"))
        end = _record_station(asset.get("station_end"))
        if start is not None and end is not None and end <= start:
            start = end = None
        record = {"asset_id": asset["asset_id"], "route_id": key,
                  "name": asset.get("name") or asset["asset_id"], "section_type": asset.get("section_type"),
                  "source_type": asset.get("source_type"), "station_start": start,
                  "station_end": end, "station": _record_station(row.get("station")),
                  "code": row["code"], "reason": quantity_message(row.get("message") or "施工资料待核"),
                  "scope_status": "automatic_deferred"}
        if row.get("source_asset_id"):
            record["source_asset_id"] = row["source_asset_id"]
        matches.append((asset, record))
    owners = {(rec["route_id"], rec["asset_id"]): rec for _, rec in matches}
    holds = schedule_holds(schedule_scopes(inputs), owners)
    for route, asset in _assets(inputs):
        key = route, asset.get("asset_id")
        if key not in holds or asset.get(DEFERRED_FIELD):
            continue
        if key in owners:
            if holds[key] not in owners[key]["reason"]:
                owners[key]["reason"] += "。" + holds[key]
            continue
        record = {"asset_id": key[1], "route_id": route, "name": asset.get("name") or key[1],
                  "section_type": asset.get("section_type"), "source_type": asset.get("source_type"),
                  "station_start": _record_station(asset.get("station_start")),
                  "station_end": _record_station(asset.get("station_end")), "station": None,
                  "code": "whole_object_schedule", "reason": holds[key], "scope_status": "automatic_deferred"}
        matches.append((asset, record))
    for asset, record in matches:
        asset[DEFERRED_FIELD] = record
    return [deepcopy(record) for _, record in matches]


def deferred_scope_note(payload):
    rows = payload.get("calculation_deferred_assets") or []
    spans = tunnel_deferrals(rows)
    objects = len(rows)-len(spans)
    notes = [f"{objects} 个对象待补"] if objects else []
    if spans:
        notes.append(f"{len(spans)} 处隧洞待计，共 {sum(row['length_m'] for row in spans):.3f} m")
    prefix = "本次无已计断面" if (payload.get("validation") or {}).get("automatic_tunnel_exposed_only") else "部分计量"
    return "，".join([prefix, *notes]) if notes else ""


def deferred_scope_metadata(payload):
    records = payload.get("calculation_deferred_assets") or []
    if not records:
        return {}
    return {"calculation_scope": DEFERRED_SCOPE, "deferred_asset_count": len(records),
            "calculation_deferred_assets": deepcopy(records)}


def deferred_scope_matches_snapshot(payload, inputs):
    expected = recorded_calculation_deferrals(inputs)
    records = payload.get("calculation_deferred_assets") or []
    exclusions = payload.get("excluded_assets", [])
    excluded = [row for row in exclusions if row.get("scope_status") == "automatic_deferred"] + tunnel_deferrals(exclusions)
    if not expected:
        return not records and not excluded and payload.get("calculation_scope") != DEFERRED_SCOPE
    return (payload.get("calculation_scope") == DEFERRED_SCOPE
            and len(expected) == len(records) == len(excluded)
            and all(row in records and row in excluded for row in expected))
