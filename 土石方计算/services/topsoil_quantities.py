"""Surface stripping quantities for open-cut buried pipelines."""

from __future__ import annotations

import math

from .contracts import ConstructionInputError, finite_number
from .earthwork_scope import trenchless_method


DEFAULT_TOPSOIL_STRIPPING_THICKNESS_M = 0.40
TOPSOIL_STRIPPING_THICKNESS_KEY = "topsoil_stripping_thickness_m"
TOPSOIL_ROLES = ("topsoil_stripping", "ordinary_excavation", "topsoil_backfill_deduction", "backfill_before_topsoil")
TOPSOIL_STRIPPING_POLICY = "open_cut_pipe_surface_layer_v1"


def topsoil_stripping_applicable(asset, construction=None):
    construction = (asset.get("construction") or {}) if construction is None else construction
    section_type = asset.get("section_type")
    return (section_type in {"circular_channel", "circular_culvert", "circular_siphon"}
            and (section_type == "circular_siphon" or asset.get("kind") in {"pipe", "pressure_pipe", "siphon"})
            and construction.get("installation_mode") in {None, "buried"}
            and trenchless_method(asset) is None)


def topsoil_stripping_thickness(asset, construction=None):
    if not topsoil_stripping_applicable(asset, construction):
        return None
    construction = (asset.get("construction") or {}) if construction is None else construction
    thickness = finite_number(construction.get(TOPSOIL_STRIPPING_THICKNESS_KEY,
                                                DEFAULT_TOPSOIL_STRIPPING_THICKNESS_M), "表土剥离厚度")
    if thickness < 0.:
        raise ConstructionInputError("表土剥离厚度须大于等于 0 m")
    return thickness


def topsoil_stripping_depth(thickness, construction):
    """Limit the surface layer to known soil above the bedrock interface."""
    if not thickness:
        return thickness
    from .layered_excavation import layer_config
    geology = layer_config(construction)
    return min(thickness, geology.overburden_thickness) if geology else thickness


def topsoil_stripping_ranges(segments, assets, line_names):
    """Merge consecutive measured integration spans within a construction segment."""
    owners = {asset["asset_id"]: asset for asset in assets}
    ranges = []
    for segment in segments:
        volume = segment.get("topsoil_stripping_volume", 0.)
        if volume <= 0.:
            continue
        asset_id = segment["asset_id"]
        thickness = segment[TOPSOIL_STRIPPING_THICKNESS_KEY]
        start, end = segment["station_start"], segment["station_end"]
        previous = ranges[-1] if ranges else None
        if (previous and previous["asset_id"] == asset_id
                and previous[TOPSOIL_STRIPPING_THICKNESS_KEY] == thickness
                and math.isclose(previous["end_station"], start, abs_tol=1e-8, rel_tol=0.)):
            previous["end_station"] = end
            previous["length_m"] += segment["length"]
            previous["topsoil_stripping_volume"] += volume
            continue
        asset = owners[asset_id]
        route_id = asset["route_id"]
        ranges.append({"line_name": line_names.get(route_id, route_id), "asset_id": asset_id,
                       "asset_name": asset.get("name", asset_id), "start_station": start, "end_station": end,
                       "length_m": segment["length"], "topsoil_stripping_volume": volume,
                       TOPSOIL_STRIPPING_THICKNESS_KEY: thickness})
    return ranges
