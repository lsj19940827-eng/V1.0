"""渡槽槽身水力输入与选型。坡降统一用倒数 1/i。"""
from __future__ import annotations

import math
import re
from copy import deepcopy

from calc_渠系计算算法内核.velocity_limits import UNLIMITED_VELOCITY
from .aqueduct_body import BODY_TEMPLATES, RECT_TEMPLATE
from .workbench_hydraulics import channel_calculator_defaults


def _finite(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def aqueduct_source_inputs(nodes, *, settings=None, batch_rows=()):
    """Resolve source parameters within the selected structure and flow section."""
    from 推求水面线.shared.shared_data_manager import normalize_use_increase_flag

    records = []
    extra = {}
    for index, node in enumerate(nodes):
        batch = batch_rows[index] if index < len(batch_rows) else {}
        params = node.get("section_params") or {}
        values = {**batch, **channel_calculator_defaults(node), "flow_section": node.get("flow_section")}
        if not normalize_use_increase_flag(params.get("use_increase", node.get("use_increase"))):
            values["increase_percent"] = 0.
        records.append(values)
        for field, raw in (
            ("manual_R", params.get("R_circle") or params.get("内半径R") or batch.get("manual_R")),
            ("depth_width_ratio", params.get("depth_width_ratio", batch.get("depth_width_ratio"))),
            ("tie_rod_height", params.get("tie_rod_height", batch.get("tie_rod_height"))),
        ):
            number = _finite(raw)
            if number is not None and (number > 0 or field == "tie_rod_height" and number == 0):
                extra.setdefault(field, set()).add(number)
    segment = nodes[0].get("flow_section") if nodes else None
    current = channel_calculator_defaults({"flow_section": segment}, references=records)
    source = channel_calculator_defaults({**current, "flow_section": segment}, settings=settings)
    mapping = {"flow": "Q", "roughness": "n", "slope_inverse": "slope_inv", "minimum_velocity": "v_min",
               "maximum_velocity": "v_max", "increase_percent": "manual_increase_percent"}
    result = {key: source[field] for field, key in mapping.items() if field in source}
    result.update({field: next(iter(values)) for field, values in extra.items() if len(values) == 1})
    return result


def aqueduct_profile_slope(asset):
    from .design_profiles import evaluate_profile, normalize_design_profile
    config = (asset.get("section") or {}).get("aqueduct_body") or {}
    try:
        offset = asset.get("station_offset",0.)
        start = config.get("station_start",asset["station_start"]-offset)-config.get("inlet_inset_m",0.)
        end = config.get("station_end",asset["station_end"]-offset)+config.get("outlet_inset_m",0.)
        profile = normalize_design_profile(asset)
        drop = evaluate_profile(profile,start)[0]-evaluate_profile(profile,end,"left")[0]
        return (end-start)/drop if end>start and drop>0 else None
    except (KeyError,ValueError,TypeError):
        return None


def aqueduct_hydraulic_inputs(asset):
    """Return editable sizing inputs, including assets saved before hydraulic input capture."""
    source = asset.get("aqueduct_source_inputs")
    radius = _finite((asset.get("section") or {}).get("inner_radius"))
    if source is None:
        records = (asset.get("original_fields") or {}).get("records") or ()
        nodes = [record.get("raw", record) for record in records]
        source = aqueduct_source_inputs(nodes)
        if nodes and radius is not None:
            node = nodes[0]
            params = node.get("section_params") or {}
            overrides = {**(asset.get("drawing_user_overrides") or {}), **(asset.get("section_scheme_user_overrides") or {})}
            # Earlier snapshots could have copied the wetted hydraulic radius R into the construction section.
            if (node.get("structure_type") == "渡槽-U形" and not source.get("manual_R")
                    and (node.get("section") or {}).get("inner_radius") is None and "section.inner_radius" not in overrides
                    and radius == _finite(params.get("R"))):
                radius = None
    values = {"v_min": .1}
    for key, raw in source.items():
        number = _finite(raw)
        if key == "v_max" and number == UNLIMITED_VELOCITY:
            continue
        if number is not None and (number > 0 or number == 0 and key in {"v_min", "tie_rod_height", "manual_increase_percent"}):
            values[key] = number
    if "slope_inv" not in values and (slope := aqueduct_profile_slope(asset)) is not None:
        values["slope_inv"] = slope
    if radius is not None and radius > 0:
        values["manual_R"] = radius
    if asset.get("section_type") == "aqueduct_rectangular":
        section = asset.get("section") or {}
        values["section_type"] = "aqueduct_rectangular"
        values.pop("manual_R", None)
        width = _finite(section.get("inner_width") or section.get("bottom_width"))
        if width:
            values["manual_B"] = width
        for key in ("chamfer_angle", "chamfer_length"):
            if section.get(key) is not None:
                values[key] = _finite(section[key])
    return values


def calculate_aqueduct_hydraulics(inputs, *, fixed_radius=False):
    """Size or recheck a U-shaped aqueduct using the same kernel as the hydraulic design panel."""
    from calc_渠系计算算法内核.渡槽设计 import quick_calculate_rect, quick_calculate_u

    def number(key, label, *, optional=False, allow_zero=False):
        raw = inputs.get(key)
        if optional and (raw is None or str(raw).strip() == ""):
            return None
        value = _finite(raw)
        if value is None or value < 0 or value == 0 and not allow_zero:
            raise ValueError(f"{label}须填写{'非负' if allow_zero else '正'}数")
        return value

    inputs = {"v_min": .1, **inputs}
    if inputs.get("v_max") is None or not str(inputs["v_max"]).strip():
        inputs["v_max"] = UNLIMITED_VELOCITY
    common = dict(
        Q=number("Q", "设计流量"), n=number("n", "糙率"), slope_inv=number("slope_inv", "水力坡降 1/N"),
        v_min=number("v_min", "不淤流速", allow_zero=True), v_max=number("v_max", "不冲流速"),
        manual_increase_percent=number("manual_increase_percent", "加大百分比", optional=True, allow_zero=True),
        tie_rod_height=number("tie_rod_height", "拉杆高度", optional=True, allow_zero=True),
    )
    if inputs.get("section_type") == "aqueduct_rectangular":
        result = quick_calculate_rect(**common, manual_B=number("manual_B", "槽身净宽") if fixed_radius else None,
                                      depth_width_ratio=number("depth_width_ratio", "槽身深宽比", optional=True),
                                      chamfer_angle=inputs.get("chamfer_angle") or 0.,
                                      chamfer_length=inputs.get("chamfer_length") or 0.)
        result["f"] = result["H_total"]
    else:
        result = quick_calculate_u(**common, manual_R=number("manual_R", "槽身内半径") if fixed_radius else None,
                                   review_fixed_velocity=fixed_radius)
    if not result["success"]:
        raise ValueError(result["error_message"])
    return result


def aqueduct_hydraulic_status(config):
    """Summarize the check against the dimensions actually adopted for takeoff."""
    if config.get("hydraulic_refresh_error"):
        return "capacity", "水力复核未通过"
    result = config.get("hydraulic_result") or {}
    if not result:
        return "manual", "手工净尺寸"
    template = BODY_TEMPLATES.get(config.get("template_id"), {})
    straight = _finite((config.get("overrides") or {}).get("Straight", template.get("straight")))
    required = _finite(result.get("f"))
    if straight is not None and required is not None and straight < required - 1e-8:
        return "low_straight", "净高偏低" if config.get("template_id") == RECT_TEMPLATE else "直段偏低"
    if result.get("velocity_check_passed") is False:
        return "velocity", "流速超限"
    return "passed", "校核通过"


def _same_value(left, right):
    a, b = _finite(left), _finite(right)
    if a is None or b is None:
        return left == right
    return math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-12)


def effective_tie_rod_height(parameters):
    """Height above the hydraulic clearance line for the selected tie-rod layout (m)."""
    mode = _finite(parameters.get("TieMode", 0))
    if mode not in range(6):
        raise ValueError("拉杆布置方式应为 0 至 5")
    if mode in (0, 4, 5):
        count = _finite(parameters.get("TieN"))
        if count is None or not count.is_integer() or not 0 <= count <= 500:
            raise ValueError("拉杆根数应为 0 至 500 的整数")
        if count == 0:
            return 0.
    if mode == 2:
        positions = parameters.get("TiePositions", "")
        if isinstance(positions, str):
            positions = [p.strip() for p in re.split(r"[,，;；\n]", positions) if p.strip()]
        if not isinstance(positions, (list, tuple)) or len(positions) > 500 or any(_finite(p) is None for p in positions):
            raise ValueError("请填写不超过 500 个拉杆中心位置")
        if not positions:
            return 0.
    height = _finite(parameters.get("TieH"))
    if height is None or height <= 0:
        raise ValueError("已布置的拉杆须填写正的拉杆高度")
    return height


def refresh_aqueduct_body_hydraulics(previous, current):
    """Replay the adopted construction and update its source-dependent waterway dimensions."""
    config = deepcopy(previous["section"]["aqueduct_body"])
    before = aqueduct_hydraulic_inputs(previous)
    after = aqueduct_hydraulic_inputs(current)
    saved = config.get("hydraulics") or {}
    # Fields explicitly edited in the sizing dialog take precedence over a new import.
    inputs = dict(after)
    user_fields = set(config.get("hydraulic_user_input_fields") or ())
    for key in user_fields - saved.keys():
        inputs.pop(key, None)
    for key, value in saved.items():
        if key in user_fields or not _same_value(value, before.get(key)):
            inputs[key] = value
            user_fields.add(key)
    if user_fields:
        config["hydraulic_user_input_fields"] = sorted(user_fields)
    template = BODY_TEMPLATES.get(config.get("template_id"), {})
    construction = {**template.get("parameters", {}), **(config.get("overrides") or {})}
    rectangular = "B" in construction
    size_key = "B" if rectangular else "R"
    manual = "manual_" + size_key
    if rectangular:
        inputs.update(section_type="aqueduct_rectangular", chamfer_length=construction["InnerChamfer"],
                      chamfer_angle=construction["ChamferAngle"])
    config["hydraulics"] = inputs
    if "TieH" in construction:
        try:
            inputs["tie_rod_height"] = effective_tie_rod_height(construction)
        except ValueError as error:
            config["hydraulic_refresh_error"] = str(error)
            config["hydraulic_result"] = None
            return config
    mode = config.get("hydraulic_mode", "manual")
    if mode == "manual":
        config.pop("hydraulic_refresh_error", None)
        config["hydraulic_result"] = None
        def source_height(asset):
            return _finite((asset.get("section") or {}).get("inner_height"))

        if (not _same_value(before.get(manual), after.get(manual))
                or not _same_value(source_height(previous), source_height(current))):
            new_size = [f"{label} {value:g} m" for label, value in
                        (("净宽" if rectangular else "内半径", after.get(manual)), ("槽高", source_height(current))) if value is not None]
            if new_size:
                config["hydraulic_refresh_note"] = "当前水面线" + "、".join(new_size) + "，槽身沿用已采用的手工尺寸。"
        elif any(not _same_value(before.get(k), after.get(k)) for k in ("Q", "n", "slope_inv")):
            config["hydraulic_refresh_note"] = "来源水力条件已更新，槽身沿用已采用的手工尺寸。"
        return config
    if any(key not in inputs for key in ("Q", "n", "slope_inv")):
        config.pop("hydraulic_refresh_error", None)
        config["hydraulic_result"] = None
        config["hydraulic_refresh_note"] = "来源水力参数未填全，槽身沿用已采用的净尺寸。"
        return config
    config.pop("hydraulic_refresh_note", None)
    if config.get("hydraulic_result") and not config.get("hydraulic_refresh_error") and all(
            _same_value(inputs.get(k), saved.get(k)) for k in inputs.keys() | saved.keys()):
        return config
    adopted = config.setdefault("overrides", {})
    prior_result = config.get("hydraulic_result") or {}
    try:
        result = calculate_aqueduct_hydraulics(inputs, fixed_radius=mode == "fixed")
    except ValueError as error:
        config["hydraulic_refresh_error"] = str(error)
        config["hydraulic_result"] = None
        return config
    previous_straight = _finite(adopted.get("Straight"))
    previous_required = _finite(prior_result.get("f"))
    straight = result["f"]
    if previous_straight is not None and (previous_required is None or previous_straight > previous_required + 1e-8):
        straight = max(straight, previous_straight)
    # A designer who fixed the net radius also adopted the drawn straight height.
    # Legacy layouts following an imported radius retain their sizing behaviour.
    if mode == "fixed" and manual in user_fields:
        adopted[size_key] = result[size_key]
    else:
        adopted.update({size_key: result[size_key], "Straight": straight})
    if rectangular:
        adopted["R"] = adopted["B"]/2
    config["hydraulic_result"] = result
    config.pop("hydraulic_refresh_error", None)
    return config
