"""Place adopted aqueduct spans on source chainage and report their concrete once."""
from bisect import bisect_left, bisect_right
from copy import deepcopy
from functools import lru_cache
import json
import math

from .contracts import ConstructionInputError, finite_number
from .aqueduct_body import BODY_TYPES, RECT_TEMPLATE, body_height, body_outer_length


POLICY = "xiangjiaba_parametric_body_1"
BODY_PARTS = {
    "shell": "槽身标准段",
    "ribs": "端肋增量",
    "haunches": "加腋增量",
    "ties": "拉杆增量",
}


@lru_cache(maxsize=64)
def _layout(template_id, spans, encoded_overrides):
    from .aqueduct_body import calculate_aqueduct_body

    takeoff = calculate_aqueduct_body(template_id, list(spans), json.loads(encoded_overrides))
    starts = [0.]
    for length in spans:
        starts.append(starts[-1] + length)
    return takeoff, tuple(starts)


@lru_cache(maxsize=128)
def _span_model(template_id, span, encoded_overrides):
    from .aqueduct_body import AqueductBodySpan
    return AqueductBodySpan(template_id, span, json.loads(encoded_overrides))


def _model(asset, span):
    config = asset["section"]["aqueduct_body"]
    return _span_model(config["template_id"], span["span"], json.dumps(config.get("overrides", {}), sort_keys=True))


def adopted_layout(asset):
    section = asset.get("section", {})
    config = section["aqueduct_body"]
    if asset.get("section_type") not in BODY_TYPES or not isinstance(config, dict):
        raise ConstructionInputError("请选择有效的渡槽区段")
    if (asset["section_type"] == "aqueduct_rectangular") != (config.get("template_id") == RECT_TEMPLATE):
        raise ConstructionInputError("槽身模板与渡槽断面类型不一致")
    values = config.get("spans")
    if not isinstance(values, (list, tuple)) or not values:
        raise ConstructionInputError("请填写各跨的实际跨度")
    spans = tuple(finite_number(value, "跨度") for value in values)
    start = finite_number(config.get("station_start"), "槽身布跨起桩")
    end = finite_number(config.get("station_end"), "槽身布跨终桩")
    offset = float(asset.get("station_offset", 0.))
    if not math.isclose(math.fsum(spans), end-start, rel_tol=0., abs_tol=1e-6):
        raise ConstructionInputError("各跨跨度合计与槽身布跨起止桩不符，请核对实际布跨")
    inlet = finite_number(config.get("inlet_inset_m", 0.), "进口内缩")
    outlet = finite_number(config.get("outlet_inset_m", 0.), "出口内缩")
    if min(inlet, outlet) < 0:
        raise ConstructionInputError("进出口内缩长度须非负")
    if asset["station_start"] < start-inlet+offset-1e-6 or asset["station_end"] > end+outlet+offset+1e-6:
        raise ConstructionInputError("槽身布跨范围未覆盖当前计量区段，请核对起止桩")
    overrides = config.get("overrides", {})
    if not isinstance(overrides, dict):
        raise ConstructionInputError("槽身构造参数格式无效")
    template_id = config.get("template_id")
    if not isinstance(template_id, str):
        raise ConstructionInputError("请选择槽身模板")
    try:
        takeoff, offsets = _layout(template_id, spans, json.dumps(overrides, sort_keys=True, allow_nan=False))
    except (ValueError, KeyError, TypeError) as error:
        raise ConstructionInputError(str(error)) from error
    return takeoff, offsets, start + offset


def body_waterstop_stations(asset):
    """Assign each interior expansion joint to the slice beginning at or containing it."""
    config = (asset.get("section") or {}).get("aqueduct_body") or {}
    if not config:
        return []
    _, offsets, start = adopted_layout(asset)
    return [start + s for s in offsets[1:-1]
            if asset["station_start"]-1e-8 <= start+s < asset["station_end"]-1e-8]


def body_waterstop_rule(asset):
    config = (asset.get("section") or {}).get("aqueduct_body") or {}
    settings = config.get("waterstop") or {}
    if not settings.get("enabled"):
        return None
    joints = body_waterstop_stations(asset)
    if not joints:
        return None
    if "joint_waterstop" in (asset["section"].get("quantity_scope_not_applicable") or ()):
        raise ConstructionInputError("接缝止水已标为不适用。请在附属分项与范围核对中恢复适用后计入。")
    length = settings.get("length_per_joint_m")
    if length is None:
        length = body_outer_length(config["template_id"], config.get("overrides"))
    length = finite_number(length, "单缝止水带长度")
    if length <= 0:
        raise ConstructionInputError("单缝止水带长度须为正")
    material = str(settings.get("material") or "").strip()
    if not material:
        raise ConstructionInputError("请填写止水带材质")
    return dict(id="aqueduct_joint_waterstop", name="槽身跨缝止水带", unit="m", material=material,
                scope_category="joint_waterstop", count=len(joints), length_m=length,
                station_start=joints[0], station_end=joints[-1])


def validate_body_components(asset):
    section = asset["section"]
    reserved = {"aqueduct_" + key for key in BODY_PARTS}
    waterstop = body_waterstop_rule(asset)
    if waterstop:
        reserved.add(waterstop["id"])
    for field in ("discrete_components", "quantity_rules", "component_specs"):
        for item in section.get(field, []):
            cid = item.get("component_id", item.get("id"))
            if cid in reserved:
                raise ConstructionInputError("已有构件编号与参数化槽身分项冲突：" + cid)
            if waterstop and item.get("enabled", True) and item.get("scope_category") == "joint_waterstop":
                raise ConstructionInputError("已有手工接缝止水分项，请核对后选择一种计量方式")
            if (item.get("scope_category") == "tie_rod" and item.get("enabled", True)
                    and item.get("unit", "m3") == "m3"
                    and ("concrete" in str(item.get("material", "")).lower()
                         or "混凝土" in str(item.get("material", "")))
                    and preview_body_range(asset)["ties_m3"] > 0):
                raise ConstructionInputError("槽身模板已计拉杆混凝土，请移除或停用重复的手工拉杆混凝土分项")


def locate_span(offsets, distance, side):
    # Cancelling a source-chainage offset can move an interface by a few ulps.
    nearby = bisect_left(offsets, distance)
    for position in offsets[max(0, nearby-1):nearby+1]:
        if abs(position-distance) < 1e-8:
            distance = position
            break
    index = (bisect_left if side == "left" else bisect_right)(offsets, distance)-1
    index = max(0, min(index, len(offsets)-2))
    return index, min(offsets[index+1]-offsets[index], max(0., distance-offsets[index]))


def _interval(asset, span, left, right):
    return _model(asset, span).interval_quantities(max(0., left), min(span["span"], right))


def body_stations(asset):
    takeoff, offsets, origin = adopted_layout(asset)
    for i, span in enumerate(takeoff["spans"]):
        for x in _model(asset, span).break_offsets:
            yield origin+offsets[i]+x


def body_structure(asset, body_asset, station, side, elevation, arc_segments):
    from shapely import affinity
    from shapely.geometry import LineString, Polygon
    from .section_geometry import _add_section_components

    takeoff, offsets, origin = adopted_layout(asset)
    distance = station-origin if station is not None else offsets[1]/2
    index, x = locate_span(offsets, distance, side)
    if distance < -1e-8 or distance > offsets[-1]+1e-8:
        x = -1.
    model = _model(asset, takeoff["spans"][index])
    outline, void, concrete = model.structure_cut(x, side=side, arc_segments=arc_segments)
    result = {"outer": affinity.translate(outline, yoff=elevation),
              "net_void": affinity.translate(void, yoff=elevation),
              "materials": {"concrete": affinity.translate(concrete, yoff=elevation)},
              "reference": "inner_invert", "aqueduct_body_rates": model.cut_areas(x, side=side)}
    # Additional registered layers follow the actual outer boundary at this cut.
    body_asset["section_type"] = "parametric_aqueduct_channel"
    half_width = model.p["B"]/2 if "B" in model.p else model.p["R"]
    height = body_height(model.p)
    body_asset["section"]["inner_height"] = height
    if outline.is_empty:
        result["aqueduct_joint_bounds"] = (-half_width, elevation, half_width, elevation+height)
        result["component_regions"] = {s["component_id"]: {**s, "geometry": Polygon(), "section_measure": 0.}
                                       for s in body_asset["section"]["component_specs"] if s.get("unit") == "m3" and s.get("enabled", True)}
        result["component_surfaces"] = {s["component_id"]: {**s, "geometry": LineString(), "section_measure": 0.}
                                       for s in body_asset["section"]["component_specs"] if s.get("unit") == "m2" and s.get("enabled", True)}
        return result
    return _add_section_components(result, body_asset, elevation=elevation, arc_segments=arc_segments)


def preview_body_range(asset, config=None):
    """Calculate only the part of each placed span inside this asset's station range."""
    if config is not None:
        asset = {**asset, "section": {**asset.get("section", {}), "aqueduct_body": config}}
    takeoff, offsets, origin = adopted_layout(asset)
    rows = []
    for index, span in enumerate(takeoff["spans"]):
        span_start, span_end = origin+offsets[index], origin+offsets[index+1]
        left, right = max(asset["station_start"], span_start), min(asset["station_end"], span_end)
        if right-left <= 1e-9:
            continue
        row = {**deepcopy(span), "span_index": index+1, "station_start": left, "station_end": right,
               "span_start": span_start, "span_end": span_end}
        if abs(left-span_start) > 1e-8 or abs(right-span_end) > 1e-8:
            row.update(_interval(asset, span, left-span_start, right-span_start))
        rows.append(row)
    result = dict(takeoff, spans=rows)
    for field in (*BODY_PARTS, "total"):
        key = field+"_m3"
        result[key] = math.fsum(row[key] for row in rows)
    return result


def integration_items(asset, start, end, items):
    """Integrate local body solids between two cuts using their actual station positions."""
    takeoff, offsets, origin = adopted_layout(asset)
    index, _ = locate_span(offsets, (start+end)/2-origin, "right")
    base = origin+offsets[index]
    if end <= origin+1e-9 or start >= origin+offsets[-1]-1e-9:
        values = {key+"_m3": 0. for key in (*BODY_PARTS, "total")}
    else:
        values = _interval(asset, takeoff["spans"][index], start-base, end-base)
    prefix = "aqueduct_"
    for item in items:
        key = item["component_id"].removeprefix(prefix)
        if item["component_id"].startswith(prefix) and key in BODY_PARTS:
            item["quantity"] = values[key+"_m3"]
            item["method"] = POLICY
    return values["total_m3"]


def attach_body_schedule(payload, assets):
    """Roll measured segment quantities into the source spans for the workbook."""
    owners = [asset for asset in assets if asset.get("section", {}).get("aqueduct_body") is not None]
    if not owners:
        return False
    owner_ids = {asset["asset_id"] for asset in owners}
    groups = {}
    for segment in payload.get("segments", []):
        if segment["asset_id"] in owner_ids:
            groups.setdefault(segment["asset_id"], []).append(segment)
    records = []
    for asset in owners:
        config = asset["section"]["aqueduct_body"]
        takeoff, offsets, origin = adopted_layout({**asset, "station_offset": 0.})
        aid = asset["asset_id"]
        spans = {}
        for segment in groups.get(aid, []):
            start, end = segment["station_start"], segment["station_end"]
            body_items = {item["component_id"]: item for item in segment["quantity_items"]}
            if (segment.get("concrete_integration_rule") != POLICY or
                    any("aqueduct_"+key not in body_items for key in BODY_PARTS)):
                raise ConstructionInputError("本次槽身布跨须重新剖切计算")
            if end <= origin+1e-8 or start >= origin+offsets[-1]-1e-8:
                if any(abs(body_items["aqueduct_"+key]["quantity"]) > 1e-8 for key in BODY_PARTS):
                    raise ConstructionInputError("进出口内缩区段含旧槽身工程量，请重新剖切计算")
                continue
            index, _ = locate_span(offsets, (start+end)/2-origin, "right")
            quantities = spans.setdefault(index, {key: 0. for key in BODY_PARTS})
            if start < origin+offsets[index]-1e-6 or end > origin+offsets[index+1]+1e-6:
                raise ConstructionInputError("槽身积分段跨越布跨分界")
            for key in BODY_PARTS:
                quantities[key] += body_items["aqueduct_"+key]["quantity"]
        for index, measured in sorted(spans.items()):
            row = takeoff["spans"][index]
            parameters = _model(asset, row).p
            hydraulics = config.get("hydraulics") or {}
            span_start, span_end = origin+offsets[index], origin+offsets[index+1]
            start, end = max(span_start, asset["station_start"]), min(span_end, asset["station_end"])
            grade = (config.get("material_grade") or
                     ((asset["section"].get("material_specs") or {}).get("concrete") or {}).get("grade") or
                     asset["section"].get("material_grade", ""))
            records.append({"route_id": asset.get("route_id"), "asset_id": aid, "name": asset.get("name", aid),
                "template_id": config["template_id"], "span_index": index+1, "span": row["span"],
                "net_length": row["net_length"], "tie_count": row["tie_count"],
                "section_type": asset["section_type"], "inner_height_m": body_height(parameters),
                "base_thickness_m": parameters["BottomT"] if parameters["BottomOn"] else parameters["Wall"],
                "inner_chamfer_m": parameters.get("InnerChamfer"), "chamfer_angle_deg": parameters.get("ChamferAngle"),
                "material_grade": grade,
                "inner_radius_m": parameters["R"] if "B" not in parameters else None,
                "inner_width_m": parameters.get("B"), "straight_height_m": parameters["Straight"],
                "wall_thickness_m": parameters["Wall"], "design_flow": hydraulics.get("Q"),
                "roughness": hydraulics.get("n"), "slope_inverse": hydraulics.get("slope_inv"),
                "span_start": span_start, "span_end": span_end, "station_start": start, "station_end": end,
                **{key+"_m3": value for key, value in measured.items()}, "total_m3": math.fsum(measured.values()),
                "hydraulics": deepcopy(hydraulics)})
    payload["aqueduct_body_spans"] = records
    return True
