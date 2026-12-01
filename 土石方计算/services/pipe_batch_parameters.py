"""Apply selected construction fields to explicitly selected buried-pipe objects."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy

from .construction_rules import pipe_seat_support_angle
from .earthwork_scope import trenchless_method
from .pipe_construction_defaults import DEFAULT_MANUAL_BACKFILL_HEIGHT_M, excavation_slope_mode, sand_angle_controls_geometry
from .pipe_special_segments import is_special_pipe_object
from .section_scheme_bindings import _check_constraints, _digest, _get, _root, _route, _set, format_station
from .section_scheme_catalog import fixed_excavation_fields
from .special_pipe_materials import (
    KEY, _binding_scheme, _is_pipe_scope_id, _number, _positioned_material, _special, list_special_material_groups,
    validate_length_material_rows,
)


BATCH_FIELDS = {
    "nominal_mm": ("公称直径 DN（mm）", ("section.nominal_diameter_m",)),
    "wall_mm": ("施工壁厚（mm）", ("section.construction_wall_thickness_m",)),
    "working_space": ("单侧施工工作面宽度（左右各，m）",
                      ("construction.working_space_left", "construction.working_space_right")),
    "bedding_thickness": ("砂垫层基底厚度（m）", ("construction.pipe_seat.base_thickness",)),
    "bedding_angle": ("砂垫层包角（°）", ("construction.pipe_seat.support_angle",)),
    "excavation_slope_left": ("左开挖坡比（1 : n）", ("construction.excavation_slope_left",)),
    "excavation_slope_right": ("右开挖坡比（1 : n）", ("construction.excavation_slope_right",)),
    "manual_backfill_height": ("人工夯实至管顶以上（m）",
                               ("construction.backfill_partition.above_crown_height_m",)),
}

_MATERIAL_KEYS = frozenset({
    "working_space", "bedding_thickness", "bedding_angle",
    "excavation_slope_left", "excavation_slope_right",
})

_LENGTH_ROW_FIELDS = ("working_space", "excavation_slope_left", "excavation_slope_right")
_LENGTH_ROW_PATHS = {path for field in _LENGTH_ROW_FIELDS for path in BATCH_FIELDS[field][1]}


def _read_trench_value(value):
    if value is None:
        return None
    try:
        return _number(value, "施工参数")
    except ValueError:
        return None


def length_material_batch_overrides(inputs, selected, *, groups=None, include_fixed_slopes=False):
    """Read active length-row trench fields, including drawing-fixed slopes for overview readouts."""
    selected = set(selected)
    config = inputs.get(KEY) or {}
    if not selected or not isinstance(config, dict) or not isinstance(config.get("groups"), dict):
        return {}
    candidates = {}
    for identifier, saved in config["groups"].items():
        if not isinstance(saved, dict) or saved.get("mode") != "length":
            continue
        owner = (saved.get("route_id"), saved.get("asset_id"))
        if all(owner) and owner not in selected and not _is_pipe_scope_id(identifier):
            continue
        rows = []
        for row in saved.get("rows") or ():
            if not isinstance(row, dict):
                continue
            overrides = row.get("overrides") or {}
            if not isinstance(overrides, dict):
                continue
            fixed = fixed_excavation_fields(row.get("scheme_id"))
            fields = {path: fixed[path] for path in _LENGTH_ROW_PATHS.intersection(fixed)} if include_fixed_slopes else {}
            for path in _LENGTH_ROW_PATHS.intersection(overrides).difference(fixed):
                value = _read_trench_value(overrides[path])
                if value is not None:
                    fields[path] = value
            if fields:
                rows.append(fields)
        if rows:
            candidates[identifier] = rows
    if not candidates:
        return {}
    if groups is None:
        groups = list_special_material_groups(inputs)
    values = defaultdict(list)
    for group in groups:
        rows = candidates.get(group["group_id"])
        if rows and group["mode"] == "length" and group["configured"]:
            for owner in selected.intersection(part[:2] for part in _spec_parts(group)):
                values[owner].extend(rows)
    return dict(values)


def sand_bedding_seat(asset):
    construction = asset.get("construction") or {}
    for key in ("pipe_seat", "pipe_support"):
        seat = construction.get(key) or {}
        if seat and seat.get("enabled", True) and seat.get("material_role") == "bedding":
            return "construction." + key, seat
    return "", {}


def supports_sand_bedding(part, *, for_angle=False):
    prefix, seat = sand_bedding_seat(part)
    if prefix:
        return not for_angle or sand_angle_controls_geometry(seat)
    from .default_section_schemes import needs_default_section_scheme
    return not _special(part) and needs_default_section_scheme(part)


def has_fixed_excavation_slopes(part):
    binding = part.get("section_scheme_binding") or {}
    scheme_id = _binding_scheme(part).get("scheme_id") or binding.get("scheme_id") or part.get("section_scheme_id")
    return bool(fixed_excavation_fields(scheme_id))


def pipe_batch_field_values(parts, field):
    _, paths = BATCH_FIELDS[field]
    if field in {"nominal_mm", "wall_mm"}:
        from .pipe_dimensions import construction_pipe_dimension_values
        dimension = paths[0].removeprefix("section.")
        return {None if row[dimension] is None else row[dimension] * 1000
                for part in parts for row in construction_pipe_dimension_values(part)}
    if field == "bedding_thickness":
        values = set()
        for part in parts:
            if not supports_sand_bedding(part):
                continue
            prefix, _ = sand_bedding_seat(part)
            depth = _get(part, prefix + ".base_thickness") if prefix else _get(part, "construction.bedding_thickness")
            values.add(_read_trench_value(depth))
        return values
    if field == "bedding_angle":
        values = set()
        for part in parts:
            if not supports_sand_bedding(part, for_angle=True):
                continue
            _, seat = sand_bedding_seat(part)
            values.add(_read_trench_value(pipe_seat_support_angle(seat)))
        return values
    if field in {"excavation_slope_left", "excavation_slope_right"}:
        side = field.rpartition("_")[2]
        return {_read_trench_value(_get(part, paths[0])) for part in parts
                if not has_fixed_excavation_slopes(part) and not excavation_slope_mode(part, side)}
    if field == "manual_backfill_height":
        return {DEFAULT_MANUAL_BACKFILL_HEIGHT_M if (height := _get(part, paths[0])) is None else _read_trench_value(height)
                for part in parts}
    return {_read_trench_value(_get(part, path)) for part in parts for path in paths}


def pipe_batch_objects(inputs):
    objects = {}
    for network in inputs.get("networks", []):
        for part in network.get("assets", []):
            if (not is_special_pipe_object(part) or not part.get("enabled", True)
                    or part.get("pipe_profile_choice") == "pending_gap" or trenchless_method(part)
                    or (part.get("construction") or {}).get("installation_mode", "buried") not in {None, "buried"}):
                continue
            key = (_route(network), _root(part))
            if all(key):
                objects.setdefault(key, (network, []))[1].append(part)
    return objects


def _spec_parts(group):
    scopes = group.get("part_scopes") or [(group["route_id"], group["asset_id"], part["asset_id"])
                                          for part in group["parts"]]
    return {(route, root, part["station_start"], part["station_end"])
            for (route, root, _), part in zip(scopes, group["parts"], strict=True)}


def _merged_settings(old_groups, config, target):
    """Keep each former group's adopted material/earthwork mode when pools merge."""
    active = [g for g in old_groups if g["configured"]]
    if len(old_groups) == 1:
        return deepcopy(config["groups"][active[0]["group_id"]])
    rows, dormant, soil_only = [], [], []
    for group in active:
        prior = config["groups"][group["group_id"]]
        if group["mode"] == "length":
            rows.extend(deepcopy(group["rows"]))
            soil_only.extend([part["station_start"], part["station_end"]] for part in group["parts"]
                             if _special(part) and not _positioned_material(group, part))
        else:
            dormant.extend(deepcopy(group["rows"]))
        config.setdefault("archived_groups", []).append({
            "archive_id": "batch-" + _digest([group["group_id"], prior, target["group_id"]])[:20],
            "old_group_id": group["group_id"], "route_id": group["route_id"], "asset_id": group["asset_id"],
            "reason": "统一施工参数后同规格材料合并", "configuration": deepcopy(prior)})
    mode = "length" if any(g["mode"] == "length" for g in active) else "station"
    retained = rows if mode == "length" else dormant
    seen = set()
    for i, row in enumerate(retained):
        if row["record_id"] in seen:
            row["record_id"] = "merged-" + _digest([target["group_id"], i, row])[:20]
        seen.add(row["record_id"])
    return {"mode": mode, "rows": retained, "keep_positioned_sections": True, "soil_only_ranges": soil_only,
            "length_basis": "actual_pipe_axis_length"}


def _rebind_materials(before, result, changed, ordinary_edited_parts):
    """The general construction fields are part of a material-pool signature."""
    old_groups = [g for g in list_special_material_groups(before)
                  if any(part[:2] in changed for part in _spec_parts(g))]
    if not any(g["configured"] for g in old_groups):
        return set()
    new_groups = {g["group_id"]: g for g in list_special_material_groups(result, include_pipe_scopes=True)}
    by_part = {(bool(g.get("source_groups")), part): key for key, g in new_groups.items() for part in _spec_parts(g)}
    mapped, station_only = defaultdict(list), defaultdict(list)
    for group in old_groups:
        scoped = bool(group.get("source_groups"))
        parts = _spec_parts(group)
        destinations = {by_part.get((scoped, part)) for part in parts}
        if None in destinations:
            raise ValueError("原规格已分成不同材料规格，请分别核对各规格参数。")
        if len(destinations) == 1:
            mapped[destinations.pop()].append(group)
        elif group["configured"]:
            edited = ({by_part[(scoped, part)] for part in parts & ordinary_edited_parts}
                      if ordinary_edited_parts else set())
            remaining = destinations - edited
            if len(edited) != 1 or not all(new_groups[dest]["has_station_specials"] for dest in remaining):
                raise ValueError("原规格已分成不同材料规格，请分别核对各规格参数。")
            destination = next(iter(edited))
            mapped[destination].append(group)
            for dest in remaining:
                station_only[dest].append(group)
    config = result[KEY]
    replacements = {}
    old_ids = {g["group_id"] for g in old_groups if g["configured"]}
    for key in set(mapped) | set(station_only):
        groups = mapped[key]
        positioned = station_only[key]
        if not positioned and not any(g["configured"] for g in groups):
            continue
        if key in config["groups"] and key not in old_ids:
            raise ValueError("目标规格有历史材料设置，请先在该对象的特殊施工段页核对。")
        target = new_groups[key]
        saved = (_merged_settings(groups, config, target) if any(g["configured"] for g in groups)
                 else {"mode": "station", "rows": [], "length_basis": "actual_pipe_axis_length"})
        if positioned and any(g["mode"] == "length" for g in positioned):
            soil_only = [*saved.get("soil_only_ranges", ())]
            ranges = _spec_parts(target)
            for group in positioned:
                if group["mode"] != "length":
                    continue
                soil_only.extend(
                    [part["station_start"], part["station_end"]] for part in group["parts"]
                    if _special(part) and not _positioned_material(group, part)
                    and (group["route_id"], group["asset_id"], part["station_start"], part["station_end"]) in ranges
                )
            saved.update(mode="length", keep_positioned_sections=True, soil_only_ranges=soil_only)
        saved.update(route_id=target["route_id"], asset_id=target["asset_id"],
                     specification_sha256=_digest(target["specification"]))
        replacements[key] = saved
    for key in old_ids:
        del config["groups"][key]
    config["groups"].update(replacements)
    return set(replacements)


def _update_length_materials(result, selected, rebound, fields):
    """Update explicit row overrides even when the ordinary section was already at the requested value."""
    config = result[KEY]["groups"]
    row_fields = {path: value for path, (field, value) in fields.items() if field in _LENGTH_ROW_FIELDS}
    if not (rebound or row_fields) or not any(
            saved.get("mode") == "length" and saved.get("rows") for saved in config.values()):
        return False
    changed = False
    for group in list_special_material_groups(result):
        key = group["group_id"]
        if group["mode"] != "length" or not group["rows"]:
            continue
        owners = {part[:2] for part in _spec_parts(group)}
        if not owners.intersection(selected):
            continue
        rows = deepcopy(group["rows"])
        for row in rows:
            overrides = row.setdefault("overrides", {})
            fixed = fixed_excavation_fields(row.get("scheme_id"))
            for path, value in row_fields.items():
                # Length sections inherit ordinary slopes unless individually overridden.
                if path in fixed or (path not in overrides and
                                     (key not in rebound or path not in BATCH_FIELDS["working_space"][1])):
                    continue
                if _read_trench_value(overrides.get(path)) != value:
                    overrides[path] = value
        if rows != group["rows"]:
            if not owners.issubset(selected):
                raise ValueError(f"{group['name']}的特殊长度记录由多个管段共用，请勾选该记录覆盖的全部管段。")
            changed = True
        elif key not in rebound:
            continue
        try:
            config[key]["rows"] = validate_length_material_rows(group, rows)
        except ValueError as error:
            raise ValueError(f"{group['name']}的特殊施工段不适用本次参数：{error}") from error
    return changed


def _set_batch_field(part, path, value):
    if _read_trench_value(_get(part, path)) == value:
        return False
    _set(part, path, value)
    part.setdefault("drawing_user_overrides", {})[path] = value
    if path in (part.get("section_scheme_user_overrides") or {}):
        part["section_scheme_user_overrides"][path] = value
    part.setdefault("parameter_sources", {})[path] = "用户覆盖：批量施工参数设置"
    return True


def _ensure_unbound_sand_seat(part, *, keep_existing_thickness):
    construction = part.setdefault("construction", {})
    existing_depth = _get(part, "construction.bedding_thickness")
    seat = construction.setdefault("pipe_seat", {})
    seat.setdefault("enabled", True)
    seat.setdefault("material_role", "bedding")
    seat.setdefault("material", "sand")
    seat.setdefault("name", "砂垫层")
    seat.setdefault("bottom_width_mode", "trench_bottom")
    seat.setdefault("side_boundary_mode", "excavation")
    if keep_existing_thickness and seat.get("base_thickness") is None:
        if existing_depth is not None:
            seat["base_thickness"] = existing_depth
        else:
            from .pipe_construction_defaults import pipe_construction_recommendations, pipe_outer_diameter
            recommended = pipe_construction_recommendations(pipe_outer_diameter(part)).get("sand_bedding_thickness_m")
            if recommended is not None:
                seat["base_thickness"] = recommended
    # While the base depth is pending, the default section still reads this legacy flat depth.
    if not keep_existing_thickness or seat.get("base_thickness") is not None:
        construction["bedding_thickness"] = 0.0
    construction.setdefault("bedding_extension", 0.0)
    (part.get("drawing_user_overrides") or {}).pop("construction.bedding_thickness", None)
    return "construction.pipe_seat", seat


def apply_pipe_batch_parameters(inputs, selected, values):
    """Return a detached candidate or None for an unchanged selection."""
    if not values:
        return None
    selected = set(selected)
    if not selected:
        raise ValueError("请勾选要应用施工参数的对象。")
    from .pipe_dimensions import construction_pipe_dimension_values
    from .pipe_general_section import edited_general_section, _validate_update

    fields, dimensions, sand_fields = {}, {}, {}
    for key, value in values.items():
        if key not in BATCH_FIELDS:
            raise ValueError("请选择表内的施工参数。")
        label, paths = BATCH_FIELDS[key]
        numeric = _number(value, label, positive=key in {"nominal_mm", "bedding_angle"})
        if key == "bedding_angle" and numeric > 360:
            raise ValueError(f"{label}不能超过 360°。")
        if key in {"nominal_mm", "wall_mm"}:
            dimensions[paths[0].removeprefix("section.")] = numeric / 1000
        elif key in {"bedding_thickness", "bedding_angle"}:
            sand_fields[key] = numeric
        else:
            fields.update({path: (key, numeric) for path in paths})
    result = deepcopy(inputs)
    objects = pipe_batch_objects(result)
    if not selected.issubset(objects):
        raise ValueError("工程对象的埋管范围已变化，请重新选择。")
    slope_fields = {"excavation_slope_left", "excavation_slope_right"}.intersection(values)
    if slope_fields and all(has_fixed_excavation_slopes(part) for key in selected for part in objects[key][1]):
        raise ValueError("所选管段均为跨水田直挖区间，开挖坡比按原图保留。")
    changed, material_changed, ordinary_edited_parts = set(), set(), set()
    sand_thickness_applicable = 0
    sand_angle_applicable = 0
    for key in selected:
        for part in objects[key][1]:
            part_spec_key = (key[0], key[1], part.get("station_start"), part.get("station_end"))
            part_changed = False
            if dimensions:
                rows = (part.get("section") or {}).get("pipes") or []
                edits = {}
                for index, sizes in enumerate(construction_pipe_dimension_values(part), 1):
                    prefix = f"section.pipes[{index}]." if rows else "section."
                    edits.update({prefix + name: value for name, value in dimensions.items()
                                  if sizes[name] != value or (sizes["has_legacy_outer_diameter"]
                                                              and name == "construction_wall_thickness_m")})
                if edits:
                    updated = edited_general_section(part, edits)
                    _validate_update(updated, edits)
                    updated["geometry_sections"] = []
                    part.clear()
                    part.update(updated)
                    changed.add(key)
                    material_changed.add(key)
                    part_changed = True
            for path, (field_key, value) in fields.items():
                if field_key in {"excavation_slope_left", "excavation_slope_right"}:
                    if has_fixed_excavation_slopes(part):
                        continue
                    side = field_key.rpartition("_")[2]
                    mode = excavation_slope_mode(part, side)
                    if mode:
                        raise ValueError(f"{BATCH_FIELDS[field_key][0]}：所选对象包含{mode}，请在该对象的断面页分别调整。")
                if not _set_batch_field(part, path, value):
                    continue
                changed.add(key)
                part_changed = True
                if field_key in _MATERIAL_KEYS:
                    material_changed.add(key)
            if sand_fields:
                can_thickness = supports_sand_bedding(part)
                can_angle = supports_sand_bedding(part, for_angle=True)
                if "bedding_thickness" in sand_fields and can_thickness:
                    sand_thickness_applicable += 1
                if "bedding_angle" in sand_fields and can_angle:
                    sand_angle_applicable += 1
                prefix, seat = sand_bedding_seat(part)
                if "bedding_angle" in sand_fields and can_angle:
                    angle = sand_fields["bedding_angle"]
                    if not prefix:
                        prefix, seat = _ensure_unbound_sand_seat(
                            part, keep_existing_thickness="bedding_thickness" not in sand_fields)
                    if seat.get("bottom_width_mode") in {"support_chord", "support_chord_plus_sides"} and angle >= 180:
                        raise ValueError(f"{BATCH_FIELDS['bedding_angle'][0]}：按包角弦宽封闭的砂垫层包角须小于 180°。")
                    if _set_batch_field(part, prefix + ".support_angle", angle):
                        changed.add(key)
                        material_changed.add(key)
                        part_changed = True
                if "bedding_thickness" in sand_fields and can_thickness:
                    thickness = sand_fields["bedding_thickness"]
                    if not prefix and _get(part, "construction.bedding_thickness") == thickness:
                        pass
                    else:
                        if not prefix:
                            prefix, seat = _ensure_unbound_sand_seat(part, keep_existing_thickness=False)
                        if _set_batch_field(part, prefix + ".base_thickness", thickness):
                            changed.add(key)
                            material_changed.add(key)
                            part_changed = True
            if part_changed:
                if "geometry_sections" in part:
                    part["geometry_sections"] = []
                if _special(part):
                    scheme = _binding_scheme(part)
                    try:
                        _check_constraints(part, scheme)
                    except ValueError as error:
                        network = objects[key][0]
                        prefix = network.get("station_prefix") or "K"
                        start = format_station(part["station_start"], prefix)
                        end = format_station(part["station_end"], prefix)
                        name = part.get("base_name") or part.get("name") or key[1]
                        raise ValueError(f"{network.get('name') or key[0]} / {name} {start}～{end}"
                                         f"（{scheme.get('title') or scheme['scheme_id']}）：{error}") from error
                else:
                    ordinary_edited_parts.add(part_spec_key)
    if "bedding_thickness" in sand_fields and not sand_thickness_applicable:
        raise ValueError(f"{BATCH_FIELDS['bedding_thickness'][0]}：所选对象未采用砂垫层支承，无法批量设置。")
    if "bedding_angle" in sand_fields and not sand_angle_applicable:
        raise ValueError(f"{BATCH_FIELDS['bedding_angle'][0]}：所选对象未采用可调包角的砂垫层支承，无法批量设置。")
    rows_changed = False
    if result.get(KEY):
        rebound = (_rebind_materials(inputs, result, material_changed, ordinary_edited_parts)
                   if material_changed else set())
        rows_changed = _update_length_materials(result, selected, rebound, fields)
    return result if changed or rows_changed else None
