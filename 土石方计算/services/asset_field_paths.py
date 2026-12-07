"""工程对象字段路径、分段与资源校验。"""
from copy import deepcopy
import hashlib
from pathlib import Path
import re

_EPS = 1e-7
_HYDRAULIC = frozenset({"inner_width", "inner_height", "inner_radius", "inner_diameter",
    "inner_side_slope", "wall_height", "arch_angle_degrees", "outer_diameter",
    "u_arc_angle_degrees", "u_side_angle_degrees", "structural_inner_height", "pipes"})


def _file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def _get(value, path):
    for part in path.split("."):
        match = re.fullmatch(r"([^\[]+)\[(\d+)\]", part)
        if match:
            rows = value.get(match[1]) if isinstance(value, dict) else None
            index = int(match[2])-1
            value = rows[index] if isinstance(rows, list) and 0 <= index < len(rows) else None
        else:
            value = value.get(part) if isinstance(value, dict) else None
    return value

def _set(value, path, item):
    keys = path.split(".")
    for key in keys[:-1]:
        match = re.fullmatch(r"([^\[]+)\[(\d+)\]", key)
        if match:
            rows = value.setdefault(match[1], [])
            index = int(match[2])-1
            if index < 0:
                raise ValueError("逐管来源序号必须从1开始")
            while len(rows) <= index:
                rows.append({})
            value = rows[index]
        else:
            value = value.setdefault(key, {})
    value[keys[-1]] = deepcopy(item)

def _asset_id(asset):
    return asset.get("drawing_root_asset_id") or asset.get("parent_asset_id") or asset.get("asset_id")

def _slice(network, asset, start, end):
    """Reuse the editor's stable parent/range contract and exact profile clip."""
    if abs(start - asset["station_start"]) < _EPS and abs(end - asset["station_end"]) < _EPS:
        return asset
    from .design_profiles import clip_design_profile, evaluate_profile, profile_break_stations
    rows, root, parts, selected = network["assets"], _asset_id(asset), [], None
    for left, right, adopted in ((asset["station_start"], start, False), (start, end, True), (end, asset["station_end"], False)):
        if right <= left + _EPS:
            continue
        part = deepcopy(asset)
        part.update(station_start=left, station_end=right,
                    asset_id=root + f"-{left:.3f}-{right:.3f}", parent_asset_id=root, drawing_root_asset_id=root)
        # The common network alignment remains exact; clipping this profile
        # preserves line and vertical-arc formulas rather than sampled chords.
        if part.get("design_profile"):
            part["design_profile"] = clip_design_profile(part["design_profile"], left, right)
            part["profile_points"] = [{"station": station, "elevation": evaluate_profile(part["design_profile"], station)[0]}
                                      for station in profile_break_stations(part["design_profile"])]
        part["geometry_sections"] = []
        parts.append(part)
        if adopted:
            selected = part
    index = rows.index(asset)
    rows[index:index + 1] = parts
    return selected
