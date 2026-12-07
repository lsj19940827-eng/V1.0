"""按目标区段的水力条件、净尺寸及实际布跨，预检施工图槽身构造复制。"""
from copy import deepcopy
from dataclasses import dataclass
import math

from 推求水面线.core.connection_channel import flow_section_key
from .aqueduct_body import BODY_TEMPLATES, BODY_TYPES, body_parameters
from .aqueduct_body_hydraulics import (
    aqueduct_hydraulic_inputs, aqueduct_hydraulic_status, calculate_aqueduct_hydraulics,
    effective_tie_rod_height,
)
from .aqueduct_body_presets import preset_metadata, preset_reference_span, reference_spans
from .aqueduct_body_supports import spans_from_frame_stations
from .aqueduct_body_takeoff import preview_body_range, validate_body_components
from .contracts import finite_number
from .section_scheme_bindings import _root, _route


def body_flow_section(asset):
    section = flow_section_key(asset.get("flow_section"))
    if section:
        return section
    records = (asset.get("original_fields") or {}).get("records") or ()
    sections = {flow_section_key(row.get("raw", row).get("flow_section")) for row in records}
    sections.discard("")
    return sections.pop() if len(sections) == 1 else ""


@dataclass
class BodyCopyTarget:
    route_id: str
    route_name: str
    station_prefix: str
    asset: dict
    flow_section: str
    siblings: tuple

    @property
    def key(self):
        return self.route_id, str(self.asset["asset_id"])


def copy_body_targets(inputs, source_asset, *, source_route_id):
    source_root = str(source_route_id), _root(source_asset)
    family_type = source_asset.get("section_type")
    if family_type not in BODY_TYPES:
        return []
    candidates = []
    for route in inputs.get("networks", ()):
        rid = _route(route)
        if not rid:
            continue
        families = {}
        for asset in route.get("assets", ()):
            if asset.get("section_type") == family_type and asset.get("asset_id"):
                families.setdefault(_root(asset), []).append(asset)
        families = {root: tuple(members) for root, members in families.items()}
        for asset in route.get("assets", ()):
            if asset.get("section_type") != family_type or not asset.get("asset_id"):
                continue
            family = _root(asset)
            if (rid, family) == source_root:
                continue
            candidates.append(BodyCopyTarget(rid, str(route.get("name") or rid),
                                             route.get("station_prefix") or "K", asset, body_flow_section(asset),
                                             families[family]))
    return candidates


@dataclass
class BodyCopyPreview:
    target: BodyCopyTarget
    spans: tuple = ()
    span_source: str = ""
    net_size: str = ""
    hydraulic_status: str = ""
    hydraulic_detail: str = ""
    message: str = ""
    config: dict | None = None
    total_m3: float | None = None


def _source_bounds(asset):
    offset = finite_number(asset.get("station_offset", 0.), "线路桩号偏移")
    start = finite_number(asset.get("station_start"), "起桩") - offset
    end = finite_number(asset.get("station_end"), "终桩") - offset
    if end <= start:
        raise ValueError("目标区段长度须为正")
    return start, end


def _target_spans(target, saved, source_config):
    asset = target.asset
    start, end = _source_bounds(asset)
    if saved.get("spans"):
        spans = [finite_number(v, "目标名义跨度") for v in saved["spans"]]
        length = math.fsum(spans)
        if saved.get("station_start") is not None:
            start = finite_number(saved["station_start"], "已采用布跨起桩")
            end = finite_number(saved.get("station_end", start + length), "已采用布跨终桩")
        elif saved.get("station_end") is not None:
            end = finite_number(saved["station_end"], "已采用布跨终桩")
            start = end - length
        elif not math.isclose(end - start, length, rel_tol=0., abs_tol=1e-6):
            # Earlier whole-asset configurations could be inherited by several station slices.
            bounds = [_source_bounds(part) for part in target.siblings]
            start, end = min(a for a, _ in bounds), max(b for _, b in bounds)
        return start, end, spans, "目标已采用"
    spans = spans_from_frame_stations(asset, start, end)
    if spans:
        return start, end, spans, "按目标排架"
    return start, end, reference_spans(end-start, preset_reference_span(source_config)), "按参考跨度试排"


def _target_net_dimensions(asset, saved, config, copy_net, preview):
    p = config["overrides"]
    rectangular = "B" in p
    size = "B" if rectangular else "R"
    manual = "manual_" + size
    inputs = aqueduct_hydraulic_inputs(asset)
    user_fields = set(saved.get("hydraulic_user_input_fields") or ())
    for field in user_fields:
        inputs.pop(field, None)
    inputs.update(saved.get("hydraulics") or {})
    if rectangular:
        inputs.update(section_type="aqueduct_rectangular", chamfer_angle=p["ChamferAngle"], chamfer_length=p["InnerChamfer"])
    inputs["tie_rod_height"] = effective_tie_rod_height(p)
    complete = all(inputs.get(key) is not None for key in ("Q", "n", "slope_inv"))
    height = None
    if copy_net:
        radius, straight = p[size], p["Straight"]
        mode = "fixed"
        user_fields.add(manual)
    elif saved:
        # Sparse legacy configurations adopt their own template's net dimensions.
        existing = {**BODY_TEMPLATES.get(saved.get("template_id"), {}).get("parameters", {}),
                    **(saved.get("overrides") or {})}
        radius, straight = existing.get(size), existing.get("Straight")
        mode = saved.get("hydraulic_mode", "fixed")
    else:
        section = asset.get("section", {})
        radius, straight = inputs.get(manual), section.get("wall_height")
        height = section.get("inner_height")
        mode = "fixed" if radius is not None else "auto"

    if radius is not None:
        size_label = "目标净宽" if rectangular else "目标内半径"
        radius = finite_number(radius, size_label)
        if radius <= 0:
            raise ValueError(size_label + "须为正")
        inputs[manual] = radius
        if height is not None and straight is None:
            straight = round(finite_number(height, "目标槽内总高") - (0. if rectangular else radius), 10)
    if complete:
        try:
            result = calculate_aqueduct_hydraulics(inputs, fixed_radius=radius is not None)
        except ValueError as exc:
            if radius is None or straight is None:
                raise ValueError(f"目标净尺寸待定：{exc}") from exc
            config["hydraulic_refresh_error"] = str(exc)
        else:
            config["hydraulic_result"] = result
            if radius is None:
                radius = result[size]
            if straight is None:
                straight = (round(finite_number(height, "目标槽内总高") - (0. if rectangular else radius), 10)
                            if height is not None else result["f"])
    if radius is None or straight is None:
        raise ValueError("目标净尺寸待定，请补充目标水力参数、净尺寸，或勾选复制净尺寸")
    straight = finite_number(straight, "目标净高" if rectangular else "目标直段高")
    if straight < 0:
        raise ValueError("目标槽内总高小于内半径，请核对净尺寸")
    p.update({size: radius, "Straight": straight})
    if rectangular:
        p["R"] = radius/2
    if mode == "fixed":
        inputs[manual] = radius
    config.update(hydraulic_mode=mode if complete else "manual", hydraulics=inputs)
    if user_fields:
        config["hydraulic_user_input_fields"] = sorted(user_fields)
    preview.net_size = f"净宽 {radius:g} m · 净高 {straight:g} m" if rectangular else f"R {radius:g} m · 直段高 {straight:g} m"
    status, preview.hydraulic_status = aqueduct_hydraulic_status(config)
    if status == "low_straight":
        short = config["hydraulic_result"]["f"] - straight
        preview.hydraulic_status += f" {short:.2f} m"
    if complete:
        preview.hydraulic_detail = (f"Q {inputs['Q']} m³/s · n {inputs['n']} · 水力坡降 1/{inputs['slope_inv']}"
                                    + ("\n" + config["hydraulic_refresh_error"]
                                       if config.get("hydraulic_refresh_error") else ""))


def preview_body_copy(source_asset, target, *, copy_net=False):
    result = BodyCopyPreview(target)
    warning = ""
    try:
        source = source_asset.get("section", {}).get("aqueduct_body") or {}
        template = source.get("template_id")
        params = body_parameters(template, deepcopy(source.get("overrides")))
        asset = target.asset
        saved = asset.get("section", {}).get("aqueduct_body") or {}
        start, end, spans, result.span_source = _target_spans(target, saved, source)
        result.spans = tuple(spans)
        if effective_tie_rod_height(params) and params["TieMode"] in (0, 2, 4, 5):
            old_lengths = {round(float(v), 6) for v in source.get("spans", ())}
            if {round(float(v), 6) for v in spans} != old_lengths:
                rule = "逐根坐标" if params["TieMode"] == 2 else "固定根数"
                warning = f"目标跨长不同，当前按{rule}布置，建议改用控制间距"
        config = preset_metadata(source)
        config.update({key: deepcopy(source[key]) for key in ("material_grade", "waterstop") if key in source})
        config.update({key: saved[key] for key in ("inlet_inset_m", "outlet_inset_m") if key in saved})
        config.update(template_id=template, overrides=params, station_start=start, station_end=end, spans=list(spans))
        _target_net_dimensions(asset, saved, config, copy_net, result)
        quantities = preview_body_range(asset, config)
        validate_body_components({**asset, "section": {**asset.get("section", {}), "aqueduct_body": config}})
        result.config = config
        result.total_m3 = quantities["total_m3"]
        result.message = warning or "可应用"
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        result.message = "；".join(filter(None, (str(exc), warning)))
    return result
