"""Engineering labels and original-ground references for a single connection."""
import math

from app_渠系计算前端.task_runner import CancellationToken
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.profile_preview_terrain import sample_ground_points

_SECTION_LABELS = {
    "circular_culvert": "圆管涵", "circular_channel": "圆形明渠",
    "circular_siphon": "圆管", "rectangular_channel": "矩形明渠",
    "trapezoidal_channel": "梯形明渠", "rectangular_culvert": "矩形暗涵",
    "u_channel": "U 形明渠", "compound_trapezoidal_channel": "复式梯形明渠",
    "arch_culvert": "圆拱直墙暗涵",
}


def _number(value):
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) else None


def _text(value):
    number = _number(value)
    return "" if number is None else f"{number:.6f}".rstrip("0").rstrip(".")


def side_description(candidate, index, asset, elevation):
    def source(field):
        values = candidate.get(field) or ()
        return values[index] if index < len(values) else None

    raw = source("source_sections") or {}
    section = {**raw, **(asset.get("section") or {})}
    name = asset.get("name") or source("source_names")
    shape = _SECTION_LABELS.get(asset.get("section_type")) or source("source_types") or "断面待补"
    dimensions = []
    pipe = asset.get("kind") in {"pipe", "pressure_pipe", "siphon"} or shape in {"倒虹吸", "有压管道", "顶管", "定向钻", "圆管涵", "圆形明渠"}
    fields = (("inner_diameter", "D", "内径"), ("outer_diameter", "", "外径")) if pipe else (
        ("inner_width", "B", "b="), ("inner_height", "H_total", "h="), ("inner_radius", "R", "R="),
        ("inner_side_slope", "m", "m="), ("wall_height", "H_straight", "墙高 "))
    for key, alias, label in fields:
        if key == "wall_height" and not any(word in shape for word in ("拱", "直墙")):
            continue
        if key == "inner_side_slope" and "梯形" not in shape or key == "inner_radius" and "矩形" in shape:
            continue
        value = section.get(key)
        if value is None:
            value = raw.get(alias)
            if alias == "D":
                label = "D="
        if _number(value) is not None:
            dimensions.append(label + _text(value))
    dn = _number(section.get("nominal_diameter_m"))
    if dn is not None:
        dimensions.insert(0, f"DN{dn * 1000:g}")
    elif not dimensions and _number(raw.get("D")) is not None:
        dimensions.append("D=" + _text(raw["D"]))
    title = " · ".join(dict.fromkeys(v for v in (name, shape) if v and v != "-"))
    invert_label = {0: "起桩内底高程", 1: "终桩内底高程"}.get(index, "内底高程")
    invert_value = _number(elevation)
    bed = f"{invert_label} {invert_value:.3f} m" if invert_value is not None else f"{invert_label} 待补"
    return "\n".join(line for line in (title, "，".join(dimensions), bed) if line)


def midpoint_ground(terrain, candidate):
    try:
        plan = NetworkAlignment.from_dict(candidate["plan_alignment"])
        station = (candidate["station_start"] + candidate["station_end"]) / 2
        xy = plan.get_xy_at_station(station)
        height, = sample_ground_points(terrain, [xy], CancellationToken(0))
    except (KeyError, IndexError, ValueError, TypeError, ZeroDivisionError):
        return None
    return _number(height)


def span_description(candidate, inverts, *, show_ground, ground):
    start, end = candidate["station_start"], candidate["station_end"]
    notes = [f"长度 {end-start:g} m"]
    z0, z1 = _number(inverts.get("start_invert")), _number(inverts.get("end_invert"))
    if z0 is not None and z1 is not None:
        notes.append(f"落差 {z0-z1:+.3f} m")
    if show_ground and ground is None:
        notes.append("中点地形缺测")
    if show_ground and ground is not None and z0 is not None and z1 is not None:
        midpoint = (start + end) / 2
        points = (candidate.get("adopted_profile") or candidate.get("profile") or {}).get("points") or []
        profile = [(start, z0), *((p["station"], p["elevation"]) for p in points[1:-1]), (end, z1)]
        for (a, za), (b, zb) in zip(profile, profile[1:]):
            if a <= midpoint <= b and b > a:
                depth = ground - (za + (zb-za)*(midpoint-a)/(b-a))
                notes.append(f"中点至净内底{'挖深' if depth >= 0 else '填高'}约 {abs(depth):.2f} m")
                break
    return "\n".join(notes)
