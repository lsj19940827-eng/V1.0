"""Construction thicknesses used by the water-profile section summary."""
import math


SECTION_SUMMARY_LINING_DEFAULTS = {
    "rect_channel": {"wall_t": .30},
    "trap_channel": {"wall_t": .30},
    "rect_culvert": {"t0": .40, "t1": .40, "t2": .40},
    "rect_culvert_arch": {"t0": .40, "t": .40},
}

SECTION_SUMMARY_LINING_TYPES = {
    "明渠-矩形": "rect_channel",
    "明渠-梯形": "trap_channel",
    "暗涵-矩形": "rect_culvert",
    "暗涵-圆拱直墙型": "rect_culvert_arch",
}


ROCK_LINING_DEFAULT = {
    "III类": {"t0": .35, "t": .30},
    "IV类": {"t0": .40, "t": .40},
    "V类": {"t0": .50, "t": .50},
}
TUNNEL_LINING_OVERRIDES_VERSION = 1


def lining_number(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def normalize_tunnel_lining_overrides(saved, *, legacy_editor=False):
    """Read manual overrides, removing defaults materialized by the old editor."""
    if not isinstance(saved, dict):
        return {}
    legacy_editor = legacy_editor and all(
        isinstance(saved.get(rock_class), dict) and defaults.keys() <= saved[rock_class].keys()
        for rock_class, defaults in ROCK_LINING_DEFAULT.items()
    )
    overrides = {}
    for rock_class, defaults in ROCK_LINING_DEFAULT.items():
        values = saved.get(rock_class)
        if not isinstance(values, dict):
            continue
        for key, old_default in defaults.items():
            value = lining_number(values.get(key))
            if value is not None and (not legacy_editor or value != old_default):
                overrides.setdefault(rock_class, {})[key] = value
    return overrides


def tunnel_lining_overrides_from_cache(extra_caches):
    if not isinstance(extra_caches, dict):
        return {}
    saved = extra_caches.get("custom_rock_lining")
    structure = extra_caches.get("custom_struct_thickness")
    legacy_editor = (
        extra_caches.get("tunnel_lining_overrides_version") is None
        and isinstance(structure, dict)
        and structure.get("rock_lining") == saved
    )
    return normalize_tunnel_lining_overrides(saved, legacy_editor=legacy_editor)


def tunnel_secondary_lining_defaults(channel_level, design_flow):
    """Return secondary lining thicknesses in metres for an unpressurized tunnel."""
    flow = lining_number(design_flow)
    if flow is None or flow == 0:
        return {}
    if flow < 5:
        return dict.fromkeys(ROCK_LINING_DEFAULT, .40)
    if str(channel_level or "").strip() in {"干渠", "分干渠"}:
        return {"III类": .40, "IV类": .45, "V类": .45}
    return {}


def tunnel_lining_options(channel_level, design_flow, saved=None, *, curved_invert=False):
    """Combine flow-based secondary lining with separately editable construction dimensions."""
    secondary = tunnel_secondary_lining_defaults(channel_level, design_flow)
    saved = saved if isinstance(saved, dict) else {}
    options = {}
    for rock_class, fallback in ROCK_LINING_DEFAULT.items():
        overrides = saved.get(rock_class)
        overrides = overrides if isinstance(overrides, dict) else {}
        thickness = lining_number(overrides.get("t"))
        if thickness is None:
            thickness = secondary.get(rock_class, fallback["t"])
        base = lining_number(overrides.get("t0"))
        if base is None:
            base = thickness if curved_invert and rock_class in secondary else fallback["t0"]
        options[rock_class] = {"t0": base, "t": thickness}
    return options


def section_summary_lining(section_kind, saved=None):
    """Use the saved thicknesses over the defaults shared with the summary table."""
    group = saved.get(section_kind) if isinstance(saved, dict) else None
    group = group if isinstance(group, dict) else {}
    return {key: value if (value := lining_number(group.get(key))) is not None else default
            for key, default in SECTION_SUMMARY_LINING_DEFAULTS.get(section_kind, {}).items()}


def gate_reference_lining(section_kind, saved=None):
    values = section_summary_lining(section_kind, saved)
    wall = next((values[key] for key in ("wall_t", "t1", "t") if key in values), None)
    if wall is None:
        return {}
    return {"base_thickness": values.get("t0", wall), "wall_thickness_left": wall, "wall_thickness_right": wall}
