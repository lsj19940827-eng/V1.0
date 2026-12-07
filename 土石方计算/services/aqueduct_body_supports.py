"""Relate the physical span joints of a U-shaped aqueduct to its generated frames."""
from itertools import accumulate
import math

from .aqueduct_body import BODY_TYPES, body_height, body_parameters


_EDGE_TOLERANCE = 1e-6
_MATCH_TOLERANCE = 1e-3


def _source_bounds(asset):
    offset = float(asset.get("station_offset", 0.))
    return asset["station_start"] - offset, asset["station_end"] - offset


def _span_boundaries(asset):
    config = (asset.get("section") or {}).get("aqueduct_body")
    if asset.get("section_type") not in BODY_TYPES or not isinstance(config, dict):
        return []
    try:
        start, end = float(config["station_start"]), float(config["station_end"])
        spans = [float(length) for length in config["spans"]]
    except (KeyError, TypeError, ValueError):
        return []
    if (not spans or not all(math.isfinite(length) and length > 0 for length in spans)
            or not math.isclose(math.fsum(spans), end - start, rel_tol=0., abs_tol=_EDGE_TOLERANCE)):
        return []
    return [start + along for along in accumulate(spans, initial=0.)]


def body_joint_stations(asset):
    """Interior physical joints in the asset's current (possibly shifted) chainage."""
    lo, hi = _source_bounds(asset)
    offset = float(asset.get("station_offset", 0.))
    return [station + offset for station in _span_boundaries(asset)[1:-1]
            if lo + _EDGE_TOLERANCE < station < hi - _EDGE_TOLERANCE]


def body_support_stations(asset, *, include_ends=False):
    """Physical supports on the current slice, in its displayed chainage."""
    stations = body_joint_stations(asset)
    boundaries = _span_boundaries(asset)
    if include_ends and boundaries:
        lo, hi = _source_bounds(asset)
        offset = float(asset.get("station_offset", 0.))
        stations.extend(s + offset for s in (boundaries[0], boundaries[-1])
                        if lo - _EDGE_TOLERANCE <= s <= hi + _EDGE_TOLERANCE)
    return sorted(stations)


def body_support_interfaces(asset):
    """Contact spacing uses both flat feet of the actual end rib polygon."""
    config = (asset.get("section") or {}).get("aqueduct_body")
    if asset.get("section_type") not in BODY_TYPES or not isinstance(config, dict):
        return {}
    try:
        p = body_parameters(config.get("template_id"), config.get("overrides"))
    except (TypeError, ValueError):
        return {}
    ends = {}
    for side, suffix in (("start", ""), ("end", "" if p["EndLink"] else "_2")):
        rib = p["EndOn" + suffix]
        depth = (p["EndH1"+suffix] + p["EndH2"+suffix] - body_height(p)) if rib else (
            p["BottomT"] if p["BottomOn"] else p["Wall"])
        spacing = ((p["EndBottom"+suffix] + p["EndCenter"+suffix]) / 2 + p["EndChamfer"+suffix]) if rib else None
        ends[side] = {"invert_to_rib_bottom_m": depth, "col_spacing_y": spacing}
    return ends


def body_frame_stations(asset):
    """Distinct interior frame centres in original route chainage, including only this slice."""
    frames = (asset.get("section") or {}).get("aqueduct_frame_layout") or {}
    snapshot = frames.get("generated_snapshot") or {}
    columns = snapshot.get("piers" if frames.get("schema_version") == 2 else "columns") or []
    lo, hi = _source_bounds(asset)
    stations = set()
    for column in columns:
        try:
            station = float(column["station"])
        except (KeyError, TypeError, ValueError):
            continue
        if lo + _EDGE_TOLERANCE < station < hi - _EDGE_TOLERANCE:
            stations.add(station)
    return sorted(stations)


def layout_includes_end_supports(asset):
    layout = (asset.get("section") or {}).get("aqueduct_frame_layout") or {}
    if layout.get("schema_version") != 2:
        return False
    if "include_end_supports" in layout:
        return bool(layout["include_end_supports"])
    piers = (layout.get("generated_snapshot") or {}).get("piers") or layout.get("piers", ())
    boundaries = _span_boundaries(asset)
    ends = (boundaries[0], boundaries[-1]) if boundaries else ()
    return any(p.get("preset_id") == "YDS_END_BASE" or p.get("foundation_kind") == "end_abutment"
               or any(abs(float(p["station"])-s) <= _MATCH_TOLERANCE for s in ends)
               for p in piers)


def spans_from_frame_stations(asset, source_start, source_end):
    """Reposition joints within the measured slice while retaining the full span arrangement outside it."""
    stations = [s for s in body_frame_stations(asset) if source_start < s < source_end]
    if not stations:
        layout = (asset.get("section") or {}).get("aqueduct_frame_layout") or {}
        if layout_includes_end_supports(asset):
            ends = [float(p["station"]) for p in (layout.get("generated_snapshot") or {}).get("piers", ())]
            if all(any(abs(p-s) <= _EDGE_TOLERANCE for p in ends) for s in (source_start, source_end)):
                return [source_end-source_start]
        return []
    lo, hi = _source_bounds(asset)
    outside = [s for s in _span_boundaries(asset)[1:-1] if source_start < s < source_end
               and (s <= lo + _EDGE_TOLERANCE or s >= hi - _EDGE_TOLERANCE)]
    bounds = [source_start, *sorted([*outside, *stations]), source_end]
    return [b - a for a, b in zip(bounds, bounds[1:])]


def unmatched_support_stations(asset):
    """Compare deduplicated frame rows with physical joints in this slice, to one millimetre."""
    section = asset.get("section") or {}
    if not isinstance(section.get("aqueduct_frame_layout"), dict) or not _span_boundaries(asset):
        return [], []
    layout = section["aqueduct_frame_layout"]
    with_ends = layout_includes_end_supports(asset)
    joints = body_support_stations(asset, include_ends=with_ends)
    offset = float(asset.get("station_offset", 0.))
    centres = [s + offset for s in body_frame_stations(asset)]
    if with_ends:
        lo, hi = _source_bounds(asset)
        centres = sorted({float(p["station"]) + offset for p in
                          (layout.get("generated_snapshot") or {}).get("piers", ())
                          if lo - _EDGE_TOLERANCE <= float(p["station"]) <= hi + _EDGE_TOLERANCE})
    missing, extra = [], []
    i = j = 0
    while i < len(joints) and j < len(centres):
        difference = joints[i] - centres[j]
        if abs(difference) <= _MATCH_TOLERANCE + 1e-9:
            i += 1
            j += 1
        elif difference < 0:
            missing.append(joints[i])
            i += 1
        else:
            extra.append(centres[j])
            j += 1
    return missing + joints[i:], extra + centres[j:]


def body_support_depths(asset):
    """Return the net-invert-to-structural-bottom reference at each adopted end, in metres."""
    config = (asset.get("section") or {}).get("aqueduct_body")
    if asset.get("section_type") not in BODY_TYPES or not isinstance(config, dict):
        return []
    try:
        p = body_parameters(config.get("template_id"), config.get("overrides"))
    except (TypeError, ValueError):
        return []
    ends = [("", "")] if p["EndLink"] else [("起端", ""), ("末端", "_2")]
    depths = []
    for label, suffix in ends:
        if p["EndOn" + suffix]:
            depth = p["EndH1" + suffix] + p["EndH2" + suffix] - body_height(p)
            depths.append((label + "端肋底至净渠底", depth))
        else:
            depths.append((label + "槽底厚", p["BottomT"] if p["BottomOn"] else p["Wall"]))
    return depths
