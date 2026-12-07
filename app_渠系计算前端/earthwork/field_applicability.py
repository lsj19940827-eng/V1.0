"""施工断面编辑器共用的可编辑字段适用范围。"""
from 土石方计算.services.construction_rules import bedding_applicable


_RECT = {"inner_width", "inner_height"}
_U = {"inner_height", "inner_radius", "bottom_radius", "u_angle",
      "u_arc_angle_degrees", "u_side_angle_degrees"}
_ARCH = _RECT | {"wall_height", "arch_angle_degrees"}
_ROUND = {"inner_diameter"}
_GEOMETRY = {
    "rectangular_channel": _RECT, "rectangular_culvert": _RECT,
    "aqueduct_rectangular": _RECT, "aqueduct_u": _U, "u_channel": _U,
    "trapezoidal_channel": _RECT | {"side_slope", "inner_side_slope"},
    "compound_trapezoidal_channel": _RECT | {"compound_lower_height", "compound_bench_width",
        "compound_lower_slope", "compound_upper_slope", "compound_right_slope"},
    "circular_channel": _ROUND, "circular_culvert": _ROUND, "circular_siphon": _ROUND,
    "circular_tunnel": _ROUND, "flat_bottom_tunnel": _ROUND | {"bottom_width"},
    "arch_culvert": _ARCH, "arch_tunnel": _ARCH, "horseshoe_tunnel": {"inner_radius"},
    "box_foundation": {"foundation_width", "foundation_height"},
}
_DIMENSIONS = set().union(*_GEOMETRY.values())


def field_applies(path, section_type, target_mode=None, excavation_layer_mode=None):
    """Return whether editing a field can affect the chosen construction section."""
    group, _, field = path.partition(".")
    if group == "section":
        if field in _DIMENSIONS and section_type in _GEOMETRY:
            return field in _GEOMETRY[section_type]
        if field in {"pipe_count", "pipe_spacing"}:
            return section_type in {"circular_channel", "circular_siphon", "circular_culvert", "circular_pipe"}
        if field == "roof_thickness":
            return section_type in {"rectangular_culvert", "arch_culvert"} or section_type not in _GEOMETRY
        if field == "base_thickness":
            return section_type not in {"box_foundation", "circular_channel", "circular_culvert", "circular_siphon"}
        if field == "wall_thickness":
            return section_type != "box_foundation"
    if group == "construction":
        if str(section_type).endswith("_tunnel") and field.startswith((
                "working_space_", "excavation_slope_", "excavation_stages_", "bank_",
                "overburden_", "bedrock_")):
            return False
        if field in {"working_space_left", "working_space_right"}:
            return section_type not in {"u_channel", "trapezoidal_channel", "compound_trapezoidal_channel"}
        if field in {"bedding_thickness", "bedding_extension"}:
            return bedding_applicable(section_type) and not str(section_type).endswith("_tunnel")
        if field.startswith("bank_") or field == "final_cover_depth":
            if target_mode == "restore_terrain":
                return False
        if field.startswith(("excavation_slope_", "excavation_stages_")):
            return excavation_layer_mode != "surface_thickness"
        if field.startswith(("overburden_", "bedrock_")):
            return excavation_layer_mode == "surface_thickness"
    return True

def parameter_badge(asset, path, value, *, hydraulic=False):
    sources = asset.get("parameter_sources") or {}
    source = str(sources.get(path) or "")
    if value in (None, ""):
        return "待补", "#B5473A"
    if path in (asset.get("drawing_user_overrides") or {}) or "用户" in source or source == "user_confirmed":
        return "已核", "#29734A"
    if path in (asset.get("drawing_parameter_sources") or {}) or "图纸" in source:
        return "图纸", "#3578A5"
    if hydraulic or "水面线" in source or path in (asset.get("gate_source_parameters") or {}):
        return "水面线", "#3578A5"
    return "默认", "#687582"
