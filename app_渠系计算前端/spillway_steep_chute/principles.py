# -*- coding: utf-8 -*-
"""独立计算页和计算书共用的指标、校核及公式。"""

from typing import Any

from .models import normalize_result


def _number(value: Any, unit: str = "", digits: int = 3) -> str:
    if value is None or value == "":
        return ""
    return f"{float(value):.{digits}f}{unit}"


def _join(*parts: str) -> str:
    return "，".join(filter(None, parts))


def _term(label: str, value: Any, unit: str = "", digits: int = 3) -> str:
    number = _number(value, unit, digits)
    return f"{label}={number}" if number else ""


def _jump(result: dict) -> dict:
    return result.get("hydraulic_jump") or result.get("downstream_energy_dissipation") or {}


def _trapezoidal(result: dict) -> bool:
    params = result.get("input_params") or {}
    section = (result.get("hydraulic") or {}).get("section_type") or params.get("section_type")
    if section in ("trapezoidal", "梯形"):
        return True
    if section in ("rectangular", "矩形"):
        return False
    return float(params.get("m") or 0) > 0


def enabled_extensions(result: dict) -> tuple[bool, bool]:
    """旧成果只根据已算出的扩展结果识别，保留合法的零池深。"""
    params = result.get("input_params") or {}
    inlet = result.get("inlet_weir") or {}
    jump = _jump(result)
    inlet_on = params.get("inlet_enabled", inlet.get("capacity_ratio") is not None)
    basin_on = params.get("basin_enabled", jump.get("design_available", jump.get("recommended_pool_depth_m") is not None))
    return bool(inlet_on), bool(basin_on and not _trapezoidal(result))


def flow_case_status(case: dict) -> str:
    if case.get("recommended_pool_depth_m") is not None:
        return "已计算"
    return {
        "missing_tailwater": "缺尾水深", "invalid_tailwater": "尾水深无效",
        "profile_unavailable": "水面线未形成", "not_supercritical": "出口为缓流或临界流",
        "unsupported_pool_geometry": "非同宽矩形池", "invalid_pool_factor": "池深系数超出范围",
    }.get(case.get("status"), "未形成池深")


def flow_boundary_note(result: dict) -> str:
    multi = result.get("multi_flow_control") or {}
    cases = multi.get("cases") or []
    if not cases or not enabled_extensions(result)[1]:
        return ""
    note = ""
    if multi.get("tailwater_assumption") == "constant":
        depth = _jump(result).get("tailwater_depth_m")
        note = "各流量采用同一尾水深" + (" " + _number(depth, " m") if depth is not None else "")
    elif multi.get("tailwater_assumption") == "per_case":
        note = "各流量采用对应的尾水深"
    count = sum(case.get("recommended_pool_depth_m") is not None for case in cases)
    return _join(note, f"已计算 {count}/{len(cases)} 个流量")


def slope_profile_label(result: dict) -> str:
    profile = result.get("profile") or {}
    slope = (result.get("summary") or result.get("result_summary") or {}).get("坡型") or ""
    if profile.get("available") is False:
        return slope
    name = profile.get("water_profile_name") or (result.get("hydraulic") or {}).get("water_profile_name") or ""
    name = name.replace("_1", "₁").replace("_2", "₂").replace("_3", "₃")
    return name if slope in name else " · ".join(filter(None, (slope, name)))


def core_metrics(result: dict) -> dict[str, str]:
    summary = normalize_result(result).summary
    hydraulic = result.get("hydraulic") or {}
    profile = result.get("profile") or {}
    wall = result.get("aeration_and_sidewall") or {}
    metrics = {
        "正常水深": _number(hydraulic.get("normal_depth_m"), " m") or summary.get("正常水深"),
        "临界水深": _number(hydraulic.get("critical_depth_m"), " m") or summary.get("临界水深"),
        "坡型与水面线型": slope_profile_label(result),
    }
    if profile.get("available") is not False:
        case = result.get("case_result") or {}
        if profile.get("mode") in {"LENGTH_BY_TWO_DEPTHS", "FULL_CURVE_TO_NORMAL"}:
            metrics["计算长度"] = _number(profile.get("length_m"), " m")
        else:
            metrics["末端水深"] = _number(profile.get("end_depth_m"), " m") or summary.get("末端水深")
        metrics.update({
            "最大流速": _number(case.get("max_velocity_ms"), " m/s") or summary.get("最大流速"),
            "最大弗劳德数": _number(case.get("max_froude")) or summary.get("最大弗劳德数"),
            "建议侧墙高度": (_number(wall.get("recommended_sidewall_height_m"), " m") or summary.get("建议侧墙高度")) if wall.get("enabled", True) else "",
            "跃后共轭水深": _number(_jump(result).get("conjugate_depth_m"), " m") or summary.get("跃后共轭水深"),
        })
    return {label: str(value) for label, value in metrics.items() if value not in (None, "", "未计算")}


def optional_sections(result: dict) -> dict[str, dict[str, str]]:
    inlet_on, basin_on = enabled_extensions(result)
    sections = {}
    if inlet_on:
        inlet = result.get("inlet_weir") or {}
        ratio = inlet.get("capacity_ratio")
        rows = {
            "入口过流能力": _number(inlet.get("capacity_m3s"), " m³/s"),
            "入口过流能力比": _number(ratio),
        }
        if ratio is not None:
            rows["校核结论"] = "满足" if inlet.get("passed", ratio >= 1) else "过流能力不足"
        sections["入口过流能力校核"] = rows
    if basin_on:
        jump = _jump(result)
        rows = {
            "下游尾水深": _number(jump.get("tailwater_depth_m", jump.get("control_depth_m")), " m"),
            "尾水衔接": jump.get("tailwater_judgement", "") if jump.get("design_available", True) else "",
            "建议消力池长度": _number(jump.get("recommended_pool_length_m"), " m"),
            "建议消力池深度": _number(jump.get("recommended_pool_depth_m"), " m"),
            "建议出口整流段": _number(jump.get("recommended_transition_length_m"), " m"),
        }
        multi = result.get("multi_flow_control") or {}
        if multi.get("control_case"):
            rows["各流量最大池深"] = _number(multi.get("max_pool_depth_m"), " m")
            rows["池深控制流量"] = _number((multi.get("pool_depth_control_case") or {}).get("Q"), " m³/s")
            rows["各流量最大池长"] = _number(multi.get("max_pool_length_m"), " m")
            rows["池长控制流量"] = _number((multi.get("pool_length_control_case") or {}).get("Q"), " m³/s")
        sections["消力池与出口整流初拟"] = rows
    return {title: {k: v for k, v in rows.items() if v} for title, rows in sections.items() if any(rows.values())}


def result_alerts(result: dict) -> list[tuple[str, str]]:
    """从实际校核与求解状态提取异常，并兼容早期保存的计算结果。"""
    if result.get("success") is False:
        errors = result.get("errors") or result.get("risks") or [(result.get("summary") or {}).get("错误") or "输入参数无效"]
        return [("计算失败", message) for message in errors]
    view = normalize_result(result)
    alerts = []
    for check in view.checks:
        name = check.get("name") or check.get("item") or "校核"
        if name == "底坡范围" or check.get("passed") is True or check.get("result") in ("通过", "满足"):
            continue
        alerts.append((name, check.get("message") or check.get("result") or ""))
    profile = result.get("profile") or {}
    wall = result.get("aeration_and_sidewall") or {}
    if profile.get("available") is False:
        message = profile.get("message", "")
        if profile.get("status") == "unavailable_non_steep_slope":
            message = "当前为非陡坡，需按相应坡型求水面线。"
        alerts.append(("沿程水面线", message))
    elif wall.get("enabled") is False:
        alerts.append(("侧墙高度", wall.get("message", "")))
    inlet_on, basin_on = enabled_extensions(result)
    inlet = result.get("inlet_weir") or {}
    if inlet_on and inlet.get("passed") is not True:
        alerts.append(("入口过流能力", inlet.get("message", "")))
    jump = _jump(result)
    if jump.get("status") == "not_supercritical":
        alerts.append(("理论水跃", "出口为缓流或临界流。"))
    elif basin_on and jump.get("design_available") is False and profile.get("available") is not False:
        alerts.append(("消力池初拟", jump.get("message", "")))
    if basin_on and jump.get("tailwater_judgement") in ("尾水不足", "尾水过高"):
        alerts.append(("尾水衔接", _join(jump["tailwater_judgement"], _term("尾水深", jump.get("tailwater_depth_m"), " m"),
                                     _term("跃后水深", jump.get("conjugate_depth_m"), " m"))))
    for message in result.get("warnings") or []:
        if "法向" in message or "坡角" in message:
            alerts.append(("底坡", message))
    return list(dict.fromkeys((name, message) for name, message in alerts if message))


def _step(name: str, formula: str, substitution: str, result: str, source: str) -> dict[str, str]:
    return dict(step=name, formula_text=formula, substitution=substitution, result=result, source=source)


def build_calculation_principles(result: dict) -> list[dict[str, str]]:
    if result.get("success") is False:
        return []
    p = result.get("input_params") or {}
    hydraulic = result.get("hydraulic") or {}
    profile = result.get("profile") or {}
    wall = result.get("aeration_and_sidewall") or {}
    jump = _jump(result)
    inlet = result.get("inlet_weir") or {}
    metrics = core_metrics(result)
    start = (result.get("start_control") or hydraulic.get("start") or {}).get("depth_m")
    jump_formula = "M(h₁)=M(h₂)，M(h)=Q²/(gA)+bh²/2+mh³/3" if _trapezoidal(result) else "h₂=h₁(√(1+8Fr₁²)−1)/2"
    steps = [
        _step(
            "断面水深与坡型",
            "A=(b+mh)h，χ=b+2h√(1+m²)，R=A/χ，B=b+2mh\n"
            "Q=AR^(2/3)√i/n，αₑQ²/g=Aₖ³/Bₖ，iₖ=[nQ/(AₖRₖ^(2/3))]²",
            _join(_term("Q", p.get("Q"), " m³/s"), _term("b", p.get("b"), " m"), _term("m", p.get("m")),
                  _term("n", p.get("n"), digits=4), _term("i", p.get("i"), digits=6),
                  _term("αₑ", hydraulic.get("water_profile_energy_alpha", p.get("alpha_profile")))),
            _join(metrics.get("正常水深") and f"h₀={metrics['正常水深']}", metrics.get("临界水深") and f"hₖ={metrics['临界水深']}",
                  _term("iₖ", hydraulic.get("critical_slope"), digits=6), (result.get("summary") or {}).get("坡型")),
            "曼宁公式、临界流条件",
        ),
        _step(
            "沿程水面线",
            "E=h+αₑv²/(2g)，J=[nQ/(AR^(2/3))]²，Δs=(E₂−E₁)/(i−J̄)",
            _join(_term("起点水深", start, " m"), _term("L", p.get("L"), " m") if profile.get("mode", "END_DEPTH_BY_LENGTH") == "END_DEPTH_BY_LENGTH" else ""),
            _join(_term("计算长度", profile.get("length_m"), " m"), _term("末端水深", profile.get("end_depth_m"), " m"),
                  metrics.get("最大流速") and f"最大流速={metrics['最大流速']}") if profile.get("available") is not False else "",
            "渐变流逐段能量方程",
        ),
        _step(
            "掺气水深与侧墙高度",
            "hb=(1+ζv/100)h，H墙=max(hb+Δh壅水+Fb)",
            _join(_term("ζ", wall.get("aeration_coefficient")), _term("Δh壅水", wall.get("allow_backwater_m"), " m"),
                  _term("Fb", wall.get("freeboard_m"), " m"), _term("控制流量", wall.get("control_flow_m3s"), " m³/s") if wall.get("enabled") else ""),
            _join(_term("最大掺气水深", wall.get("max_aerated_depth_m"), " m"), _term("侧墙高度", wall.get("recommended_sidewall_height_m"), " m")) if wall.get("enabled", True) else "",
            "GB 50288-2018 附录 N",
        ),
        _step(
            "理论水跃", jump_formula,
            _join(_term("h₁", jump.get("pre_jump_depth_m"), " m"), _term("Fr₁", jump.get("pre_jump_froude"))) if profile.get("available") is not False else "",
            _term("h₂", jump.get("conjugate_depth_m"), " m"),
            "《水力学》第五版，同断面水平底床水跃动量方程",
        ),
    ]
    inlet_on, basin_on = enabled_extensions(result)
    if inlet_on:
        formula = "Q过流=εμbc√(2g)H₀^(3/2)"
        coefficient_formula = inlet.get("coefficient_formula")
        if coefficient_formula and coefficient_formula != "手动输入":
            formula += "，μ=" + coefficient_formula.replace("b_c", "bc").replace("H_0", "H₀")
        steps.append(_step(
            "入口过流能力校核", formula,
            _join(inlet.get("connection_type", ""), _term("bc", inlet.get("width_m"), " m"),
                  _term("H₀（堰上总水头，含行近流速水头）", inlet.get("head_m"), " m"),
                  _term("μ", inlet.get("coefficient")), _term("ε", inlet.get("contraction_coefficient"))),
            _join(_term("Q过流", inlet.get("capacity_m3s"), " m³/s"), _term("能力比", inlet.get("capacity_ratio"))),
            "GB 50288-2018 附录 N",
        ))
    if basin_on:
        outlet = jump.get("outlet_rectification") or {}
        steps.append(_step(
            "消力池与出口整流初拟",
            "L池=4.5h₂，d池=max(0, λh₂−hs)\nL渐变=|b池−b下|/(2tanθ)，L整流≥max(L渐变, ηh₂, L最小)，L整流>3hs",
            _join(_term("h₂", jump.get("conjugate_depth_m"), " m"), _term("hs", jump.get("tailwater_depth_m"), " m"),
                  _term("λ", jump.get("pool_depth_factor")), _term("η", outlet.get("length_factor")),
                  _term("θ", outlet.get("transition_angle_deg"), "°"),
                  _term("L渐变", outlet.get("width_transition_length_m"), " m"), _term("L最小", outlet.get("minimum_length_m"), " m")),
            _join(_term("池长", jump.get("recommended_pool_length_m"), " m"),
                  _term("池深", jump.get("recommended_pool_depth_m"), " m"),
                  _term("整流段", jump.get("recommended_transition_length_m"), " m")),
            "GB 50288-2018 N.2.5（同宽矩形池）、第12.2.7条",
        ))
    return steps
