"""Place adopted substructure designs in source chainage on the surveyed TIN."""
from copy import deepcopy
import math

from .contracts import ConstructionInputError, content_hash, finite_number


CONTRACT = "aqueduct_substructure_2.0"


def project_preset(preset_id, config):
    from .aqueduct_substructure_presets import get_preset
    adopted = config.get("preset_snapshots") or {}
    if preset_id in adopted:
        return deepcopy(adopted[preset_id])
    return get_preset(preset_id, config.get("custom_presets"))


def canonical_layout(asset, raw):
    config = deepcopy({key: value for key, value in raw.items() if key != "generated_snapshot"})
    if config.get("schema_version") != 2 or config.get("contract", CONTRACT) != CONTRACT:
        raise ConstructionInputError("渡槽下部结构配置版本无效")
    previous = (asset.get("section") or {}).get("aqueduct_frame_layout") or {}
    identity = asset.get("source_identity") or asset.get("asset_id")
    if not identity:
        raise ConstructionInputError("渡槽缺少来源编号")
    layout_id = config.get("layout_id") or previous.get("layout_id") or "aqueduct-frames-" + content_hash(identity)[:16]
    if not isinstance(layout_id, str) or not layout_id.strip() or previous.get("layout_id", layout_id) != layout_id:
        raise ConstructionInputError("排架布置编号无效或已更改")
    config.update(layout_id=layout_id, contract=CONTRACT)
    rows = config.get("piers") or []
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ConstructionInputError("请按行填写逐墩设计")
    if config.get("mode", "explicit") == "interval":
        start = finite_number(config.get("station_start"), "支承首桩")
        end = finite_number(config.get("station_end"), "支承末桩")
        step = finite_number(config.get("spacing"), "支承间距")
        if step <= 0 or end < start or (end-start)/step >= 10000:
            raise ConstructionInputError("支承间距须为正，支承数量须在 1 至 10000 之间")
        stations = [start+i*step for i in range(math.floor((end-start)/step+1e-10)+1)]
    elif config.get("mode", "explicit") == "explicit":
        stations = config.get("stations") or [row.get("station") for row in rows]
    else:
        raise ConstructionInputError("支承定位方式须为指定桩号或等间距")
    stations = [finite_number(s, "支承桩号") for s in stations]
    if not stations or len(stations) > 10000 or len(set(stations)) != len(stations):
        raise ConstructionInputError("支承桩号须有 1 至 10000 处且互不重复")
    by_station = {finite_number(row.get("station"), "逐墩桩号"): row for row in rows}
    if len(by_station) != len(rows) or set(by_station) - set(stations):
        raise ConstructionInputError("逐墩明细与支承桩号不一致")
    config["stations"] = sorted(stations)
    piers, ids = [], set()
    for number, station in enumerate(config["stations"], 1):
        row = by_station.get(station, {})
        pier_id = row.get("pier_id") or f"pier-{station:.12g}"
        if not isinstance(pier_id, str) or not pier_id.strip() or pier_id in ids:
            raise ConstructionInputError("墩号标识须唯一")
        ids.add(pier_id)
        piers.append(dict(row, station=station, pier_id=pier_id, label=row.get("label") or f"{number}#"))
    config["piers"] = piers
    from .aqueduct_substructure_presets import builtin_presets
    references = {r.get("preset_id") for r in piers}
    rules = config.get("auto_selection_rules") or {}
    if references.intersection({None, "auto"}):
        references.add(rules.get("uniform_preset"))
        for band in rules.get("bands", ()):
            references.update((band.get("spread_preset"), band.get("pile_preset")))
    # Keep the original drawing dimensions with the adopted layout. An
    # application update can subsequently add or revise a catalogue entry.
    saved = config.get("preset_snapshots") or {}
    catalog = {**builtin_presets(),**saved}
    config["preset_snapshots"] = {k: catalog[k] for k in sorted(references & catalog.keys())}
    return config


def source_basis(asset, config, line, profile, terrain_basis):
    from .aqueduct_body_supports import body_support_depths, body_support_stations, body_support_interfaces
    return {"contract": CONTRACT, "layout_sha256": content_hash(config),
            "asset_range": [asset["station_start"], asset["station_end"]],
            "profile_sha256": content_hash(profile), "alignment_sha256": content_hash(line.to_dict()),
            "terrain": terrain_basis, "body_supports_sha256": content_hash([
                body_support_depths(asset), body_support_stations(asset, include_ends=True),
                body_support_interfaces(asset)])}


def _terrain_evidence(preset, center, angle, interp, surface, geology, *, trial=False):
    import numpy as np
    from ..adapters.independent_assets import _ground_component
    from .aqueduct_substructure import foundation_footprint, pile_offsets, pit_foundation_footprint
    length, width = foundation_footprint(preset)
    dx, dy = math.cos(angle), math.sin(angle)

    def xy(along, across):
        return center[0] + dx*along + dy*across, center[1] + dy*along - dx*across

    def sample(along, across):
        x, y = xy(along, across)
        z = interp.query(x, y)
        if z is None or not math.isfinite(z):
            raise ConstructionInputError(f"基础地形缺测（X={x:.3f}, Y={y:.3f}）")
        return float(z)

    def footprint_at(x0, y0):
        proof = surface.footprint(xy(x0, y0), angle, length, width)
        # Exact extrema on the four edges include every TIN/edge intersection.
        edge = []
        for x, y, z in proof["sample_points_xyz"]:
            ux, uy = x-center[0], y-center[1]
            if (abs(abs(ux*dx + uy*dy - x0) - length/2) < 1e-7 or
                    abs(abs(ux*dy - uy*dx - y0) - width/2) < 1e-7):
                edge.append(z)
        front, back = sample(x0+length/2, y0), sample(x0-length/2, y0)
        check = geology.get("bedrock_slope_check") or {}
        outside, cover_section = None, []
        if (preset["foundation"]["foundation_kind"] == "stepped_spread" and check.get("enabled", True)
                and abs(front-back) > check.get("slope_diff_threshold_m", 1.)):
            sign = 1 if front < back else -1
            origin = xy(x0 + sign*(length/2+check["slope_horizontal_cover_m"]), y0)
            cover_section = interp.section_line(origin, (dy,-dx), -width/2, width/2)
            if not cover_section or any(not math.isfinite(z) for _,z in cover_section):
                raise ConstructionInputError("基础下坡侧水平覆岩校核边线地形缺测")
            outside = min(z for _,z in cover_section)
        center_xy = np.asarray(xy(x0,y0))
        # The calculation trims these two continuous TIN intersections at the
        # actual pit openings before storing geometry or drawing it.
        profiles = {} if trial else {
            "front": _ground_component(interp, center_xy, np.asarray((dy,-dx)), (-width/2,width/2)),
            "side": _ground_component(interp, center_xy, np.asarray((dx,dy)), (-length/2,length/2)),
        }
        pit_size = pit_foundation_footprint(preset)
        pit_max = proof["terrain_max_elevation"]
        if not trial and pit_size and pit_size != (length,width):
            pit_max = surface.footprint(center_xy,angle,*pit_size)["terrain_max_elevation"]
        return {"center": sample(x0, y0), "center_xy": list(xy(x0,y0)), "minimum": proof["terrain_min_elevation"],
                "maximum": proof["terrain_max_elevation"], "edge_min": min(edge),
                "front": front, "back": back, "left": sample(x0, y0-width/2),
                "right": sample(x0, y0+width/2), "outside": outside,
                "outside_section": [[float(u),float(z)] for u,z in cover_section], "footprint": proof,
                "view_profiles": profiles,"pit_ground_max":pit_max}

    offsets = [(0., 0.)]
    foundation, frame = preset["foundation"], preset["frame"]
    if foundation.get("shared_across_columns") is False:
        nx, ny = frame["rows_longitudinal"], frame["cols_transverse"]
        offsets = [((i-(nx-1)/2)*frame["col_spacing_x"], (j-(ny-1)/2)*frame["col_spacing_y"])
                   for i in range(nx) for j in range(ny)]
    records = [footprint_at(x, y) for x, y in offsets]
    terrain = dict(records[0], center=sample(0., 0.),
                   pile_grounds=[] if trial else [sample(x, y) for x, y in pile_offsets(preset)])
    if len(records) > 1:
        terrain.update(footprints=records, minimum=min(r["minimum"] for r in records),
                       maximum=max(r["maximum"] for r in records), edge_min=min(r["edge_min"] for r in records),
                       pit_ground_max=max(r["pit_ground_max"] for r in records))
    return terrain


def _pier_record(asset, row, config, line, profile, interp, surface):
    from .aqueduct_substructure import calculate_pier, foundation_footprint, trial_frame_height
    from .aqueduct_substructure_presets import apply_pier_overrides, resolve_preset, select_preset
    from .aqueduct_body_supports import body_support_interfaces
    from .design_profiles import evaluate_profile
    station = row["station"]
    lower, upper = asset["station_start"], asset["station_end"]
    if not lower <= station <= upper:
        raise ConstructionInputError("支承中心超出当前渡槽区段")
    invert, _ = evaluate_profile(profile, station)
    center, angle = line.get_xy_at_station(station), line.get_tangent_angle_at_station(station)
    ground = finite_number(interp.query(*center), "支承中心地形高程")
    overrides = deepcopy(row.get("overrides") or {})
    interface = dict(config["top_interface"], **(overrides.get("top_interface") or {}))
    if interface.get("sync_from_body") and (asset.get("section") or {}).get("aqueduct_body"):
        ends = body_support_interfaces(asset)
        body = asset["section"]["aqueduct_body"]
        bounds = [body["station_start"], body["station_end"]]
        if ends:
            if math.isclose(station, bounds[0], abs_tol=1e-6, rel_tol=0):
                end = ends["start"]
            elif math.isclose(station, bounds[-1], abs_tol=1e-6, rel_tol=0):
                end = ends["end"]
            else:
                end = max(ends.values(), key=lambda e: e["invert_to_rib_bottom_m"])
            interface["invert_to_rib_bottom_m"] = end["invert_to_rib_bottom_m"]
            if end.get("col_spacing_y") is not None:
                overrides.setdefault("frame", {}).setdefault("col_spacing_y", end["col_spacing_y"])
    interface.update(overrides.get("top_interface") or {})
    geology = dict(config["geology"], **(overrides.get("geology") or {}))
    pit_defaults = deepcopy(config["pit_defaults"])
    for key, value in (overrides.get("pit_defaults") or {}).items():
        if isinstance(value, dict):
            pit_defaults[key] = {**pit_defaults.get(key, {}), **value}
        else:
            pit_defaults[key] = value
    rules = config.get("auto_selection_rules") or {}
    preset_id = row.get("preset_id") or "auto"
    automatic = preset_id == "auto"
    overburden = geology.get("overburden_thickness_m", geology.get("strong_top_depth_m"))
    for zone in rules.get("q4_zones", []):
        if zone["station_start"] <= station <= zone["station_end"]:
            overburden = max(overburden, rules["pile_switch_overburden_m"])
    if automatic:
        if rules.get("enabled"):
            trial = overrides.get("frame_height_m")
            if trial is None:
                trial = invert-interface["invert_to_rib_bottom_m"]-interface["bearing_and_pad_height_m"]-ground
            preset_id = select_preset(trial, overburden, rules)
        else:
            preset_id = rules.get("uniform_preset") or config.get("preset_id")
            if not preset_id:
                raise ConstructionInputError("请选择当前墩型式或开启自动分档")
    mode = row.get("elevation_mode", "weathering")
    adaptive = automatic and rules.get("enabled")
    if adaptive and mode != "explicit_height":
        probe = apply_pier_overrides(project_preset(preset_id,config),overrides)
        probe_terrain = _terrain_evidence(probe,center,angle,interp,surface,geology,trial=True)
        height = trial_frame_height(probe,invert_elevation=invert,terrain=probe_terrain,geology=geology,
                                    top_interface=interface,elevation_mode=mode,overrides=overrides)
        preset_id = select_preset(height,overburden,rules)
    preset = resolve_preset(project_preset(preset_id, config), overrides)
    terrain = _terrain_evidence(preset, center, angle, interp, surface, geology)
    result = calculate_pier(preset, invert_elevation=invert, terrain=terrain, geology=geology,
                            top_interface=interface, elevation_mode=mode, overrides=overrides,
                            pit_defaults=pit_defaults)
    if adaptive and select_preset(result["frame_height_m"],overburden,rules) != preset_id:
        result["warnings"].append("基础型式复算后跨越高度分档边界，请核定本墩型式")
    length, _ = foundation_footprint(preset)
    x_span = (preset["frame"].get("rows_longitudinal", 0)-1)*preset["frame"].get("col_spacing_x", 0.)
    if preset["foundation"].get("shared_across_columns") is False:
        length += x_span
    overhang = station-length/2 < lower-1e-8 or station+length/2 > upper+1e-8
    if overhang and not preset["foundation"].get("allow_boundary_overhang"):
        raise ConstructionInputError("基础沿线范围超出渡槽区段")
    for index, member in enumerate(result["occupancies"],1):
        member["component_id"] = f'{row["pier_id"]}-{member["kind"]}-{index}'
    return dict(result, pier_id=row["pier_id"], label=row["label"], station=station,
                preset_id=preset_id, x=float(center[0]), y=float(center[1]), angle=angle,
                invert_elevation=invert, ground_elevation=ground, geology=geology,
                foundation_footprint=terrain["footprint"], pit_defaults=pit_defaults,
                top_interface=interface, elevation_mode=mode, boundary_overhang=overhang)


def generate(asset, tin, raw, alignment):
    from .aqueduct_frames import _alignment, _height_terrain_basis, _FoundationTerrain, _is_generated
    from ..core.tin_interpolator import TINInterpolator
    from .construction_defaults import refresh_aqueduct_component_note
    from .design_profiles import normalize_design_profile
    from .workbench_identity import terrain_choice
    config = canonical_layout(asset, raw)
    line, profile = _alignment(asset, alignment), normalize_design_profile(asset)
    if profile["reference"] != "inner_invert":
        raise ConstructionInputError("渡槽排架须采用水面线净渠底高程")
    interp, surface = TINInterpolator(tin), _FoundationTerrain(tin)
    records = []
    for row in config["piers"]:
        try:
            records.append(_pier_record(asset, row, config, line, profile, interp, surface))
        except (ValueError, KeyError, TypeError) as error:
            from .section_scheme_bindings import format_station
            raise ConstructionInputError(f'{row["label"]} {format_station(row["station"], fixed_precision=True)}：{error}') from error
    basis = source_basis(asset, config, line, profile, _height_terrain_basis(tin))
    config["generated_snapshot"] = {"contract": CONTRACT, "piers": records, "source_basis": basis,
        "profile_snapshot": profile, "alignment_snapshot": line.to_dict(), "terrain_file_provenance": terrain_choice(tin)}
    result = deepcopy(asset)
    section = result["section"]
    # An explicit v1 upgrade replaces only the earlier generated members.
    obsolete = {m["component_id"] for m in section.get("discrete_components", ())
                if _is_generated(m) and m.get("aqueduct_frame_layout_id") == config["layout_id"]}
    for key in ("discrete_components", "component_specs"):
        if key in section:
            section[key] = [m for m in section[key] if m.get("component_id") not in obsolete]
    section["aqueduct_frame_layout"] = config
    refresh_aqueduct_component_note(result)
    return result
