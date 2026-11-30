"""Locate route intervals where the original survey cannot close a section."""
from __future__ import annotations

from bisect import bisect_right
from functools import lru_cache
import math

import numpy as np
import shapely
from shapely.strtree import STRtree

from .unsupported_pipe_ranges import (
    _CLOSED, _Feet, _OriginalTIN, _RangeScanProgress, _angle_stations, _cell_candidates,
    _eligible, _ground_under, _xy, UnsupportedPipeTerrainError,
)

BOUNDARY_TOLERANCE_M = .001
MAX_BOUNDARY_PROBE_SPACING_M = 2.
_SURVEYED_TYPES = _CLOSED | {"trapezoidal_channel", "rectangular_channel", "u_channel", "compound_trapezoidal_channel"}
SURVEY_GAP = "原地形缺测"
SLOPE_OUTSIDE = "边坡放坡超测区"
_DAYLIGHT_MESSAGES = (
    "边坡在有效地形范围内未与地面相交",
    "边坡超出有效地形范围",
    "马道超出有效地形范围",
    "填筑边坡在有效地形内未接地",
    "填筑边坡超出有效地形",
    "基岩边坡在有效地形范围内未与基覆界面或地面相交",
    "覆盖层边坡在有效地形范围内未与地面相交",
    "指定偏距超出有效地形范围",
)

def _gap_reason(error):
    message = str(error)
    if getattr(error, "code", "") == "section_terrain_unavailable" or any(s in message for s in (
            "实际地形缺测", "实际地面线未覆盖结构宽度", "结构、工作面或目标范围存在缺测地形")):
        return SURVEY_GAP
    if any(s in message for s in _DAYLIGHT_MESSAGES):
        return SLOPE_OUTSIDE
    return None


def is_unmeasured_terrain_error(error):
    """Recognize absent terrain and open daylight traces in section evaluation."""
    return _gap_reason(error) is not None


def _check(cancelled):
    if cancelled and cancelled():
        raise InterruptedError("地形覆盖区间检测已取消")


def _cell_bounds(element, lo, hi, width):
    from .network_section_calculator import _part_plan_bounds

    bounds = np.asarray(_part_plan_bounds(element, lo, hi, -width, width))
    rounding = max(1., float(np.max(np.abs(bounds)))) * np.finfo(float).eps * 16
    return bounds + rounding * np.array([-1., -1., 1., 1.])


class _SurveyBoundary:
    def __init__(self, tin):
        faces = np.asarray(tin.triangles)
        edges = faces[:, ((0, 1), (1, 2), (2, 0))].reshape(-1, 2)
        edges.sort(axis=1)
        ids, degree = np.unique(edges, axis=0, return_counts=True)
        points = np.asarray(tin.points)
        self.origin = points[0, :2]
        self.edges = points[ids[degree == 1], :2] - self.origin
        self.tree = STRtree(shapely.linestrings(self.edges))
        self.low = float(points[:, 2].min())
        self.high = float(points[:, 2].max())
        self.extent = points[:, :2].min(axis=0), points[:, :2].max(axis=0)

    def full_width(self, element, lo, hi):
        a, b = self.extent
        corners = np.array([(a[0], a[1]), (a[0], b[1]), (b[0], a[1]), (b[0], b[1])])
        if element["kind"] == "arc":
            return float(np.linalg.norm(corners-element["center_xy"], axis=1).max()) + element["radius"] + 1.
        return float(np.linalg.norm(corners-_xy(element, (lo+hi)/2), axis=1).max()) + 1.

    def matching_edges(self, bounds):
        return self.tree.query(shapely.box(*(bounds - np.tile(self.origin, 2))))

    def spans(self, element, lo, hi, width, fixed_offsets):
        """Return projected naked-edge intervals and topology events."""
        chosen = self.matching_edges(_cell_bounds(element, lo, hi, width))
        if not len(chosen):
            return [], []
        if element["kind"] == "line":
            theta = element["tangent_angle"]
            tangent = np.array([math.cos(theta), math.sin(theta)])
            normal = np.array([tangent[1], -tangent[0]])
            points = self.edges[chosen] - (np.asarray(_xy(element, lo)) - self.origin)
            lateral = points @ normal
            length = points @ tangent
            u = lateral[:, 0]
            du = lateral[:, 1] - u
            nonzero = np.abs(du) > 1e-15
            with np.errstate(divide="ignore", invalid="ignore"):
                left = np.where(nonzero, (-width-u)/du, -np.inf)
                right = np.where(nonzero, (width-u)/du, np.inf)
            starts = np.maximum(0., np.minimum(left, right))
            ends = np.minimum(1., np.maximum(left, right))
            hits = (starts <= ends) & (nonzero | (np.abs(u) <= width))
            x = length[hits, 0]
            dx = length[hits, 1] - x
            a = x + starts[hits]*dx
            b = x + ends[hits]*dx
            first = np.maximum(lo, lo + np.minimum(a, b))
            last = np.minimum(hi, lo + np.maximum(a, b))
            spans = [(float(a), float(b)) for a, b in zip(first, last) if b >= a]
            events = [s for span in spans for s in span]
            for offset in fixed_offsets:
                with np.errstate(divide="ignore", invalid="ignore"):
                    ratio = (offset-u)/du
                cross = (0. <= ratio) & (ratio <= 1.)
                distances = lo + length[cross, 0] + ratio[cross]*np.diff(length[cross], axis=1)[:, 0]
                events.extend(float(s) for s in distances if lo <= s <= hi)
            return spans, events

        center = np.asarray(element["center_xy"]) - self.origin
        outer = element["radius"] + width
        inner = max(0., element["radius"] - width)
        points = self.edges[chosen] - center
        vertices = points.reshape(-1, 2)
        u = points[:, 0]
        d = points[:, 1] - u
        a, b = np.sum(d*d, axis=1), 2*np.sum(u*d, axis=1)
        turn_sign = math.copysign(1., element["sweep_angle"])
        radii = {inner, outer, *(abs(element["radius"]+turn_sign*u) for u in fixed_offsets)}
        for radius in radii:
            c = np.sum(u*u, axis=1) - radius*radius
            discriminant = b*b - 4*a*c
            good = (a > 0.) & (discriminant >= 0.)
            for sign in (-1, 1):
                root = (-b[good] + sign*np.sqrt(discriminant[good])) / (2*a[good])
                valid = (0. <= root) & (root <= 1.)
                vertices = np.vstack((vertices, u[good][valid] + d[good][valid]*root[valid, None]))
        angles = np.arctan2(vertices[:, 1], vertices[:, 0])
        if width >= element["radius"]:
            angles = np.r_[angles, angles+math.pi]
        events = [s for a in angles for s in _angle_stations(element, float(a)) if lo <= s <= hi]
        # Arcs are short. Probe the entire curved cell if a naked edge is
        # near it, including edges spanning the cell's entire angular range.
        return [(lo, hi)], events


def _search_width(boundary, evaluator, asset, part, element, profile_element, lo, hi):
    """Bound all ordinary cut/fill toes by geometry and surveyed elevation limits."""
    from .section_geometry import add_foundation_materials, construction_floor_steps, section_structure, slope_grades
    from .construction_rules import effective_construction
    from .layered_excavation import layer_config

    construction = effective_construction(asset)
    section = asset.get("section") or {}
    if (profile_element is not None and profile_element["kind"] != "line"
            or asset.get("section_scheme_terrain_variants") or asset.get("section_scheme_selectors")
            or section.get("discrete_components") or construction.get("excavation_base_mode") == "offset"
            or layer_config(construction) is not None
            or construction.get("target_mode") == "finished_profile"):
        return boundary.full_width(element, lo, hi), (0.,), False
    mid = (lo + hi)/2
    _, _, curvature = evaluator.frame(part, mid)
    z, slope = evaluator.profile_at(part["asset_index"], mid)
    structure = section_structure(asset, elevation=z, slope=slope, arc_segments=evaluator.arc_segments,
                                  station=mid, plan_curvature=curvature)
    if structure.get("dedicated_construction") or "retaining_wall" in structure.get("component_regions", {}):
        return boundary.full_width(element, lo, hi), (0.,), False
    structure = add_foundation_materials(structure, construction, arc_segments=evaluator.arc_segments)
    x0, z0, x1, z1 = structure["occupancy"].bounds
    seat = construction.get("pipe_seat") or construction.get("pipe_support") or {}
    pipe_outer = construction.get("working_space_reference") == "pipe_outer" or (
        seat.get("enabled", True) and seat.get("bottom_width_mode") == "trench_bottom"
    )
    left, _, right, _ = structure["outer"].bounds if pipe_outer and structure.get("pipes") else (x0, z0, x1, z1)
    offsets = {0.}
    offsets.update(p.get("outer_bottom_offset", p["offset"]) for p in structure.get("pipes", []))
    clearance = float(construction.get("excavation_clearance") or 0.)
    limit = max(abs(x0), abs(x1)) + clearance
    rises = [z0-clearance, z1+float(construction.get("final_cover_depth") or 0.)]
    if clearance and asset.get("section_type") in {"u_channel", "trapezoidal_channel"}:
        from .section_geometry import channel_crown_excavation_path
        # A normal offset on a sloping wall can move the two crown edges
        # horizontally by more than the entered perpendicular clearance.
        crown_path = channel_crown_excavation_path(asset, structure)
        for x, height in (crown_path[0], crown_path[-1]):
            offsets.add(x)
            limit = max(limit, abs(x))
            rises.append(height)
    for x, h in construction_floor_steps(construction, structure) or []:
        limit = max(abs(x), limit)
        offsets.add(x)
        rises.append(h)
    variation = abs(slope)*(hi-lo)/2
    low, high = min(rises)-variation, max(rises)+variation
    sides = []
    for side, edge, direction in (("left", left, -1), ("right", right, 1)):
        margin = float(construction.get("working_space_"+side) or 0.) + float(
            construction.get("bank_top_width_"+side) or 0.
        )
        offsets.add(edge+direction*margin)
        excavation = slope_grades(construction, side)
        embankment = (slope_grades(construction, side, filling=True)
                      if construction.get("bank_slope_"+side) is not None
                      or construction.get("bank_stages_"+side) else [])
        sides.append((margin, excavation, embankment))

    def width_for_terrain(terrain_low, terrain_high):
        def reach(grades, relief):
            return max((grade.ratio for grade in grades), default=0.)*max(0., relief) + sum(
                grade.berm_width for grade in grades
            )
        return limit + max(margin + max(reach(cut, terrain_high-low), reach(fill, high-terrain_low))
                           for margin, cut, fill in sides) + .05

    width = width_for_terrain(boundary.low, boundary.high)
    window = _cell_bounds(element, lo, hi, width)
    if len(boundary.matching_edges(window)):
        extrema = evaluator.interp.plan_elevation_bounds(window)
        if extrema is not None:
            width = min(width, width_for_terrain(*extrema))
    return width, offsets, True


def _probe_stations(lo, hi, spans, events):
    """Include the topology events and constrain spacing near their influence."""
    merged = []
    for left, right in sorted(spans):
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    stations = {lo, hi, *events}
    for a, b in merged:
        count = max(1, math.ceil((b-a)/MAX_BOUNDARY_PROBE_SPACING_M))
        stations.update(a + (b-a)*i/count for i in range(1, count))
    ordered = sorted(float(s) for s in stations)
    stations.update(a + (b-a)/2 for a, b in zip(ordered, ordered[1:]))
    return sorted(stations)


def _classified_intervals(stations, reason_at):
    """Keep adjacent missing-survey and failed-daylight intervals distinct."""
    def divide(left, right, before, after):
        if before == after:
            return [(left, right, before)]
        if right-left <= BOUNDARY_TOLERANCE_M/2:
            # Retain the surveyed side of a located boundary for the actual end cut.
            roundoff = max(1.e-12, 16*max(math.ulp(left), math.ulp(right)))
            split = (max(stations[0], left-roundoff) if before is None else
                     min(stations[-1], right+roundoff) if after is None else (left+right)/2)
            return [(left, split, before), (split, right, after)]
        middle = (left+right)/2
        center = reason_at(middle)
        return divide(left, middle, before, center) + divide(middle, right, center, after)

    reasons = [reason_at(station) for station in stations]
    for left, right, before, after in zip(stations, stations[1:], reasons, reasons[1:]):
        for a, b, reason in divide(left, right, before, after):
            if reason and b > a:
                yield a, b, reason


def _design_slope_guides(asset, structure, evaluator):
    """Draw design grades from the same construction feet as the quantity cut."""
    from .construction_rules import effective_construction
    from .section_geometry import add_foundation_materials, construction_on_ground, slope_grades
    if (asset["section_type"] not in _SURVEYED_TYPES - _CLOSED or structure.get("dedicated_construction")
            or "retaining_wall" in structure.get("component_regions", {})
            or asset.get("section_scheme_terrain_variants") or asset.get("section_scheme_selectors")):
        return []
    construction = effective_construction(asset)
    structure = add_foundation_materials(structure, construction, arc_segments=evaluator.arc_segments)
    _, floor, _, crest = structure["occupancy"].bounds
    footprint = construction_on_ground(asset, structure, (), bottom=min(evaluator.zmin, floor)-2.,
                                       top=max(evaluator.zmax, crest)+2., review_footprint=True)
    guides = []
    for filling, kind, feet in ((False, "cut", footprint["floor_path"]), (True, "fill", footprint["crowns"])):
        if not feet or not filling and construction.get("excavation_layer_mode") == "surface_thickness":
            continue
        for side, direction, start in (("left", -1., feet[0]), ("right", 1., feet[-1])):
            if filling and not (construction.get("bank_stages_"+side) or construction.get("bank_slope_"+side) is not None):
                continue
            path = [list(start)]
            # These are design guides without a surveyed intersection. Display
            # one section height of the grade without defining a fictitious toe.
            remaining = max(1., crest-floor)
            for grade in slope_grades(construction, side, filling=filling):
                height = min(grade.height, remaining)
                x, z = path[-1]
                path.append([x + direction*grade.ratio*height, z + (-height if filling else height)])
                remaining -= height
                if remaining <= 0:
                    break
                if grade.berm_width:
                    path.append([path[-1][0]+direction*grade.berm_width, path[-1][1]])
            guides.append({"kind": kind, "points": path})
    return guides


def review_unmeasured_section(evaluator, catalog, asset, mid, side="right"):
    """Freeze one measured cross-cut, including finite rays that stop at a survey edge."""
    part = catalog.parts[catalog.part_at(asset["asset_id"], mid, side)]
    center, tangent, curvature = evaluator.frame(part, mid)
    normal = np.array([tangent[1], -tangent[0]])
    trace = []
    try:
        evaluator.exact(part, mid, side)
    except ValueError as error:
        if not is_unmeasured_terrain_error(error):
            raise
        trace = getattr(error.__cause__, "slope_trace", [])
    from .section_geometry import section_structure
    z, slope = evaluator.profile_at(part["asset_index"], mid, side)
    structure = section_structure(asset, elevation=z, slope=slope, arc_segments=evaluator.arc_segments,
                                  station=mid, side=side, plan_curvature=curvature)
    lining = structure["materials"].get("concrete")
    outline = lining if lining is not None and not lining.is_empty else structure["outer"]
    polygons = [outline] if outline.geom_type == "Polygon" else list(outline.geoms)
    wall = structure.get("component_regions", {}).get("retaining_wall")
    if wall:
        geometry = wall["geometry"]
        polygons.extend([geometry] if geometry.geom_type == "Polygon" else geometry.geoms)
    profiles = [[list(p) for p in ring.coords] for polygon in polygons
                for ring in (polygon.exterior, *polygon.interiors)]
    left, _, right, _ = structure["outer"].bounds
    guides = [] if trace else _design_slope_guides(asset, structure, evaluator)
    offsets = [left, right, *(x for profile in profiles for x,_ in profile), *(x for x, _ in trace),
               *(x for guide in guides for x,_ in guide["points"])]
    padding = max(3., (max(offsets)-min(offsets))/2)
    x_min, x_max = min(offsets)-padding, max(offsets)+padding
    world = center + catalog.origin_xy
    samples = evaluator.interp.section_line(world, normal, x_min, x_max)
    if not any(math.isfinite(h) for _, h in samples):
        x0, y0, x1, y1 = evaluator._terrain_bbox
        limits = (np.array([(x0,y0),(x0,y1),(x1,y0),(x1,y1)])-world) @ normal
        line = evaluator.interp.section_line(world, normal, min(x_min, limits.min()-padding),
                                             max(x_max, limits.max()+padding))
        measured = [x for x, h in line if math.isfinite(h)]
        if measured:
            # Show the nearest surveyed edge and a short stretch of adjacent ground.
            nearest = min(measured, key=lambda x: max(x_min-x, x-x_max, 0.))
            x_min, x_max = min(x_min, nearest-padding), max(x_max, nearest+padding)
            samples = evaluator.interp.section_line(world, normal, x_min, x_max)
    ground = [[float(x), float(h) if math.isfinite(h) else None] for x, h in samples]
    survey_edges = [point for i, point in enumerate(ground)
                    if point[1] is not None and x_min+1e-8 < point[0] < x_max-1e-8
                    and (i == 0 or i == len(ground)-1 or ground[i-1][1] is None or ground[i+1][1] is None)]
    return {"station": mid-asset["station_offset"], "side": side, "design_elevation": z,
            "ground_points": ground, "survey_edges": survey_edges,
            "structure_profiles": profiles, "design_slope_guides": guides,
            "slope_trace": [[float(x), float(h)] for x, h in trace]}


def detect_unmeasured_terrain_ranges(tin, inputs, *, accuracy=None, cancelled=None, progress=None,
                                     collect_deferrals=False):
    """Probe channels and closed conduits using their actual construction section."""
    from .dedicated_structure_geometry import dedicated_break_stations
    from .network_section_calculator import _Sections, _curve_cut_stations, _profile
    from .network_section_projection import Catalog
    from .workbench_calculator import DEFAULT_ACCURACY, prepare_workbench_inputs

    if tin is None:
        return []
    networks = inputs.get("networks", [inputs])
    if not any(a.get("enabled", True) and a.get("section_type") in _SURVEYED_TYPES
               for n in networks for a in n.get("assets", [])):
        return []
    _check(cancelled)
    _, normalized, _ = prepare_workbench_inputs(tin, inputs, collect_deferrals=collect_deferrals)
    assets = normalized["assets"]
    eligible = [a for a in assets if a["section_type"] in _SURVEYED_TYPES]
    if not eligible:
        return []
    feedback = _RangeScanProgress(progress, "terrain_coverage", "检查地形覆盖区间", len(eligible))
    settings = {**DEFAULT_ACCURACY, **(accuracy or {})}
    alignment = normalized["alignment"]
    catalog = Catalog(alignment, eligible, alignment.get_xy_at_station(alignment.start_station),
                      dict.fromkeys((a["asset_id"] for a in eligible), 0.))
    evaluator = _Sections(tin, alignment, eligible, [_profile(a, normalized) for a in eligible],
                          settings["arc_segments"])
    evaluator.catalog = catalog
    _check(cancelled)
    boundary = _SurveyBoundary(tin)
    support_index = None
    found = []
    for asset_index, asset in enumerate(eligible):
        _check(cancelled)
        asset_id = asset["asset_id"]
        offset = asset["station_offset"]
        feedback.select_object(asset_index, asset)
        feedback.checkpoint(asset["station_start"] - offset)
        step = float(settings["profile_step"])
        construction_breaks = dedicated_break_stations(asset)
        profile = asset.get("design_profile")
        if profile:
            from .design_profiles import normalize_design_profile
            profile = normalize_design_profile(profile)
        feet_model = _Feet(asset, profile) if profile and _eligible(asset) else None
        intervals = []
        for part in catalog._parts_by_asset[asset_id]:
            element = alignment.elements[part["primitive_id"]]
            lower, upper = part["station_start"], part["station_end"]
            positions = sorted({lower, upper, *(s for s in (*evaluator.profile_knots[asset_id], *construction_breaks)
                                                 if lower < s < upper)})
            curve_stations = ([s for s, _ in _curve_cut_stations(element, step) if lower < s < upper]
                              if element["kind"] == "arc" else [])
            for lo, hi in zip(positions, positions[1:]):
                _check(cancelled)
                mid = (lo+hi)/2
                feedback.checkpoint(mid - offset)
                ve = profile["elements"][bisect_right(profile.starts, mid)-1] if profile else None
                width, offsets, bounded = _search_width(boundary, evaluator, asset, part, element, ve, lo, hi)
                risk, events = boundary.spans(element, lo, hi, width, offsets)
                if not risk and bounded:
                    # With no naked edge in the swept envelope, its middle
                    # identifies the entire cell as surveyed or uncovered.
                    if not evaluator.interp.covers_plan_point(_xy(element, mid)):
                        intervals.append((lo, hi, SURVEY_GAP))
                    continue

                @lru_cache(maxsize=4096)
                def known(station):
                    nonlocal support_index
                    _check(cancelled)
                    feedback.checkpoint(station - offset)
                    side = "left" if station == hi else "right"
                    try:
                        evaluator.exact(part, station, side)
                        return None
                    except ValueError as error:
                        reason = _gap_reason(error)
                        if reason is None:
                            raise
                    if feet_model is not None:
                        if support_index is None:
                            support_index = _OriginalTIN(tin, cancelled)
                        feet = feet_model.at(station, side, element, ve)
                        faces = _cell_candidates(support_index, element, station, station, feet)
                        try:
                            ground = [_ground_under(support_index, element, station, foot, faces)[0]
                                      for foot in feet]
                        except UnsupportedPipeTerrainError:
                            return SURVEY_GAP
                        # A known positive support gap belongs to the original
                        # suspension detector, even if a fill toe also escapes.
                        if any(foot["bottom"] - height > 256*max(math.ulp(height), math.ulp(foot["bottom"]),
                                                                  math.ulp(1.))
                               for height, foot in zip(ground, feet)):
                            return None
                    return reason

                first, last = math.ceil((lo-offset)/step), math.floor((hi-offset)/step)
                production_grid = (offset+i*step for i in range(first, last+1))
                events.extend(s for s in (*production_grid, *curve_stations) if lo < s < hi)
                stations = _probe_stations(lo, hi, risk, events)
                intervals.extend(_classified_intervals(stations, known))
        merged = []
        for a, b, reason in sorted(intervals):
            if merged and reason == merged[-1][2] and a <= merged[-1][1]+1e-9:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b), reason)
            else:
                merged.append((a, b, reason))
        # A route moved entirely outside a preselected terrain corridor needs
        # that corridor rebuilt. Only its original survey can establish a gap.
        if (getattr(tin, "import_report", {}).get("corridor_preparation") and
            all(reason == SURVEY_GAP for _, _, reason in merged) and
            abs(math.fsum(b-a for a,b,_ in merged) - (asset["station_end"]-asset["station_start"])) < 1.e-8):
            x0, y0, x1, y1 = tin.get_bbox()
            axis_bounds = [_cell_bounds(alignment.elements[p["primitive_id"]], p["station_start"], p["station_end"], 0.)
                           for p in catalog._parts_by_asset[asset_id]]
            if all(hi_x < x0 or hi_y < y0 or lo_x > x1 or lo_y > y1
                   for lo_x, lo_y, hi_x, hi_y in axis_bounds):
                continue
        found.extend({
            "network_id": asset["route_id"], "asset_id": asset["original_asset_id"],
            "name": asset.get("name", ""), "station_start": a-offset, "station_end": b-offset,
            "length_m": b-a, "reason": reason, "review_section": review_unmeasured_section(evaluator, catalog, asset, (a+b)/2),
            "station_boundary_tolerance_m": BOUNDARY_TOLERANCE_M,
        } for a, b, reason in merged)
    _check(cancelled)
    feedback.finish()
    return found
