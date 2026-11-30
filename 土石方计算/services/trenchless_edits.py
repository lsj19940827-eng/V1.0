"""Carry confirmed non-open-cut construction settings onto refreshed source data."""

from copy import deepcopy
from dataclasses import dataclass
from math import isclose

from .earthwork_scope import (
    TRENCHLESS_SECTION_OVERRIDE, is_trenchless_exclusion, trenchless_edit_key,
    trenchless_exclusion, trenchless_live_route_id,
)
from .network_alignment import NetworkAlignment

_PLAN_TOLERANCE_M = 1e-5


@dataclass(frozen=True)
class _BoreLocation:
    network_index: int | None
    item_index: int
    item: dict
    record: dict
    alignment: NetworkAlignment | dict | None = None


def _bore_locations(inputs, *, include_incomplete=False):
    """Use the same precedence as quantity calculation for duplicate identities."""
    locations = {}
    for index, record in enumerate(inputs.get("excluded", ())):
        if is_trenchless_exclusion(record) and (key := trenchless_edit_key(record, allow_incomplete=include_incomplete)) is not None:
            locations[key] = _BoreLocation(None, index, record, record)
    for network_index, network in enumerate(inputs.get("networks", ())):
        owner = trenchless_live_route_id(network)
        for index, asset in enumerate(network.get("assets", ())):
            if not asset.get("enabled", True):
                continue
            record = trenchless_exclusion(asset, route_id=owner)
            if record is not None and (key := trenchless_edit_key(record, allow_incomplete=include_incomplete)) is not None:
                locations[key] = _BoreLocation(network_index, index, asset, record, network.get("alignment"))
    return locations


def _plan_positions(location):
    from ..adapters.workbench_sources import trenchless_plan_alignment

    alignment = location.alignment
    try:
        if isinstance(alignment, dict):
            alignment = NetworkAlignment.from_dict(alignment)
        plan = trenchless_plan_alignment(location.record, alignment)
        if plan is not None:
            return tuple(coordinate for factor in (0., .25, .5, .75, 1.)
                         for coordinate in plan.get_xy_at_station(plan.start_station + plan.total_length * factor))
    except (AttributeError, TypeError, ValueError, KeyError, IndexError):
        return None
    return None


def _same_bore_source(current, previous):
    # A specialist crossing may replace the water-profile exclusion. Its names,
    # indices and source IDs are not interchangeable without the plan evidence.
    prefixes = {key[1].partition(":")[0] for key in (current, previous)}
    source_link = current[1] == previous[1] or prefixes == {"water_profile", "pressure"}
    return source_link and current[2] == previous[2] and all(
        isclose(a, b, abs_tol=_PLAN_TOLERANCE_M, rel_tol=0.)
        for a, b in zip(current[3:], previous[3:]))


def _bore_edits(record):
    fields = {}
    if options := record.get(TRENCHLESS_SECTION_OVERRIDE):
        fields[TRENCHLESS_SECTION_OVERRIDE] = options
    if record.get("trenchless_route_profile"):
        original = record.get("original_asset_snapshot") or {}
        mapping = record.get("profile_import_mapping") or original.get("profile_import_mapping")
        file = record.get("profile_source_file")
        if mapping or file or original.get("axis_source") == "supplied_profile_dxf":
            fields["trenchless_route_profile"] = record["trenchless_route_profile"]
            fields["profile_import_mapping"] = mapping or file or {"kind": "quantity_dxf"}
            if file:
                fields["profile_source_file"] = file
    return fields


def replay_trenchless_section_overrides(inputs, previous_inputs, *, same_project=False):
    """Keep explicitly adopted dimensions, chainages and DXF axes on matched crossings."""
    current_name, previous_name = inputs.get("project_name"), previous_inputs.get("project_name")
    if not same_project and current_name and previous_name and current_name != previous_name:
        return inputs
    previous = _bore_locations(previous_inputs)
    edits = {key: changes for key, location in previous.items() if (changes := _bore_edits(location.item))}
    if not edits:
        return inputs

    if same_project:
        # A manually completed range has a different key from the fresh source with missing chainage.
        from .earthwork_scope import update_trenchless_section
        incomplete = _bore_locations(inputs, include_incomplete=True)
        for old, changes in edits.items():
            settings = changes.get(TRENCHLESS_SECTION_OVERRIDE, {})
            original = settings.get("source_station_range")
            if isinstance(original, (tuple, list)) and len(original) == 2:
                raw = (*old[:3], *original)
                if raw in incomplete and old not in incomplete:
                    inputs = update_trenchless_section(inputs, raw, station_range=old[3:],
                        nominal_override_m=settings.get("nominal_diameter_m"),
                        radial_clearance_m=settings.get("radial_clearance_m"),
                        bore_diameter_override_m=settings.get("bore_diameter_override_m"))
    current = _bore_locations(inputs)
    exact = current.keys() & previous.keys() if same_project else set()
    matches = {key: [key] for key in exact}
    remaining = {key: _plan_positions(location) for key, location in previous.items() if key not in exact}
    for key in current.keys() - exact:
        candidates = [(other, points) for other, points in remaining.items()
                      if points and _same_bore_source(key, other)]
        if not candidates or not (points := _plan_positions(current[key])):
            continue
        matches[key] = [other for other, prior in candidates
                        if all(isclose(a, b, abs_tol=_PLAN_TOLERANCE_M, rel_tol=0.) for a, b in zip(points, prior))]

    counts = {}
    for candidates in matches.values():
        for key in candidates:
            counts[key] = counts.get(key, 0) + 1
    updates = {}
    for key, candidates in matches.items():
        if len(candidates) != 1:
            continue
        other, = candidates
        if counts[other] == 1 and other in edits:
            adopted = edits[other]
            if key in exact and "trenchless_route_profile" in adopted:
                before, after = _plan_positions(previous[other]), _plan_positions(current[key])
                if before and after and not all(isclose(a, b, abs_tol=_PLAN_TOLERANCE_M, rel_tol=0.)
                                                for a, b in zip(before, after)):
                    adopted = {k: v for k, v in adopted.items() if k == TRENCHLESS_SECTION_OVERRIDE}
            fields = {k: v for k, v in adopted.items() if current[key].item.get(k) != v}
            if fields:
                updates[key] = fields
    if not updates:
        return inputs

    result = deepcopy(inputs)
    retained_paths = set()
    for key, fields in updates.items():
        location = current[key]
        items = (result["excluded"] if location.network_index is None
                 else result["networks"][location.network_index]["assets"])
        items[location.item_index].update(deepcopy(fields))
        mapping = items[location.item_index].get("profile_import_mapping") or {}
        retained_paths.update(row["path"] for row in (mapping, *(mapping.get("curves") or []))
                              if row.get("path"))
    known = {row.get("path") for row in result.get("input_files", [])}
    for row in previous_inputs.get("input_files", []):
        if row.get("path") in retained_paths - known:
            result.setdefault("input_files", []).append(deepcopy(row))
            known.add(row["path"])
    return result
