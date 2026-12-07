"""Construction objects retain the individual asset keys used by calculation."""
from __future__ import annotations

from collections import defaultdict

from .batch_cover_profiles import is_pressure_cover_asset
from .construction_rules import is_circular_culvert
from .earthwork_scope import (
    _number, trenchless_exclusions, trenchless_intersections, trenchless_method, trenchless_range_covered,
)
from .imported_design_profiles import _route_fingerprint, _route_namespace
from .section_scheme_bindings import _root, _route
from .siphon_axis_choices import is_siphon_axis_asset


_UNNAMED_PIPE = {"", "-", "—", "/", "未命名", "有压管道", "管道"}


def _construction_object(asset, *, include_disabled=False):
    return ((include_disabled or asset.get("enabled", True)) and asset.get("kind") != "tunnel"
            and (is_pressure_cover_asset(asset) or is_circular_culvert(asset))
            and not trenchless_method(asset))


def _pressure_run(asset):
    return is_pressure_cover_asset(asset) and not is_siphon_axis_asset(asset)


def _pressure_name(asset):
    values = (str(asset.get(field) or "").strip() for field in ("base_name", "name"))
    return next((value for value in values if value not in _UNNAMED_PIPE), "")


def _source_route_key(network, route_id):
    namespace = _route_namespace(network)
    fingerprint = _route_fingerprint(network)
    if namespace[0] and fingerprint:
        return namespace, fingerprint, network.get("station_prefix")
    return route_id


def _start(member):
    start = _number(member[1].get("station_start"))
    return start if start is not None else float("inf")


def _linked(previous, following, exclusions):
    owner, before = previous[-1]
    _, after = following[0]
    if not (_pressure_run(before) and _pressure_run(after)):
        return False
    previous_name = next((name for _, asset in reversed(previous) if (name := _pressure_name(asset))), "")
    following_name = next((name for _, asset in following if (name := _pressure_name(asset))), "")
    if previous_name and following_name and previous_name != following_name:
        return False
    return trenchless_range_covered(exclusions, owner, _number(before.get("station_end")),
                                    _number(after.get("station_start")))


def construction_objects(inputs):
    """Map each display key to its source (network, asset) members in station order."""
    return _group_objects(inputs, _construction_object)


def pipe_trenchless_records(inputs, members, exclusions=None):
    """Find the existing bore records fully contained in this pipeline's extent."""
    if not members:
        return []
    exclusions = trenchless_exclusions(inputs) if exclusions is None else exclusions
    if not exclusions:
        return []
    if any(_number(part.get(field)) is None for _, part in members for field in ("station_start", "station_end")):
        return []
    start, end = pipe_station_bounds(inputs.get("networks", ()), members, exclusions)
    from .earthwork_scope import trenchless_edit_key
    matches = {}
    for record in exclusions:
        left, right = _number(record.get("station_start")), _number(record.get("station_end"))
        key = trenchless_edit_key(record, allow_incomplete=True)
        if key is not None and left is not None and right is not None and start <= left < right <= end:
            if any(trenchless_intersections([record], owner, start, end) for owner, _ in members):
                matches[key] = record
    return list(matches.values())


def pipe_station_bounds(networks, members, exclusions):
    """Include adjoining terminal bores unless they connect to an unselected pipe."""
    head_owner, head = min(members, key=lambda member: float(member[1]["station_start"]))
    tail_owner, tail = max(members, key=lambda member: float(member[1]["station_end"]))
    first, last = float(head["station_start"]), float(tail["station_end"])
    if not exclusions:
        return first, last
    bounds = [first, last]
    selected = {(_route(owner), part.get("asset_id")) for owner, part in members}
    for side, (owner, station) in enumerate(((head_owner, first), (tail_owner, last))):
        intervals = trenchless_intersections(exclusions, owner,
                                             float("-inf") if side == 0 else station,
                                             station if side == 0 else float("inf"))
        connected = []
        for left, right in intervals:
            if connected and left <= connected[-1][1] + 1e-7:
                connected[-1] = connected[-1][0], max(connected[-1][1], right)
            else:
                connected.append((left, right))
        boundary = next((pair[side] for pair in connected if pair[0] - 1e-7 <= station <= pair[1] + 1e-7), station)
        if boundary == station:
            continue
        route_key = _source_route_key(owner, _route(owner))

        def joins_other_pipe(network, part):
            if (_route(network), part.get("asset_id")) in selected or not _construction_object(part, include_disabled=True):
                return False
            start, end = _number(part.get("station_start")), _number(part.get("station_end"))
            if start is None or end is None:
                return False
            if side == 0:
                return start < station - 1e-7 and end >= boundary - 1e-7
            return end > station + 1e-7 and start <= boundary + 1e-7

        if not any(joins_other_pipe(network, part) for network in networks
                   if _source_route_key(network, _route(network)) == route_key for part in network.get("assets", ())):
            bounds[side] = boundary
    return tuple(bounds)


def pipe_objects_by_scope(inputs):
    return _group_objects(inputs, lambda asset: is_pressure_cover_asset(asset) and not trenchless_method(asset))


def _group_objects(inputs, include):
    roots = {}
    route_keys = {}
    for network in inputs.get("networks", []):
        route_id = _route(network) or str(network.get("source_identity") or "")
        if not route_id:
            continue
        for asset in network.get("assets", []):
            root = _root(asset)
            if root and include(asset):
                key = route_id, root
                roots.setdefault(key, []).append((network, asset))
                if id(network) not in route_keys:
                    route_keys[id(network)] = _source_route_key(network, route_id)

    by_source_route = defaultdict(list)
    for key, members in roots.items():
        members.sort(key=_start)
        by_source_route[route_keys[id(members[0][0])]].append((key, members))

    exclusions = trenchless_exclusions(inputs)
    objects = {}
    for route_objects in by_source_route.values():
        combined = None
        for key, members in sorted(route_objects, key=lambda item: _start(item[1][0])):
            if combined and _linked(combined, members, exclusions):
                combined.extend(members)
            else:
                combined = members
                objects[key] = combined
    return objects
