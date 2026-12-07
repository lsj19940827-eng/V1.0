"""单墩解析算量与三视图。平面坐标为墩中心局部米，纵坐标为工程高程。"""
from math import asin, ceil, cos, floor, pi, sin, sqrt

from .aqueduct_substructure_presets import number, resolve_preset


def _grid(count, spacing):
    return [(index - (count-1)/2) * spacing for index in range(int(count))]


def _column_positions(frame):
    if frame["frame_kind"] == "none":
        return []
    return [(x, y) for x in _grid(frame["rows_longitudinal"], frame["col_spacing_x"])
            for y in _grid(frame["cols_transverse"], frame["col_spacing_y"])]


def pile_offsets(preset):
    fd = preset["foundation"]
    if fd["foundation_kind"] not in ("pile_cap", "pile_tie_beam"):
        return []
    xs = _grid(fd.get("pile_rows_x", 1), fd.get("pile_spacing_x", 0.))
    ys = _grid(fd.get("pile_cols_y", fd.get("pile_count_y")), fd["pile_spacing_y"])
    return [(x, y) for x in xs for y in ys]


def _tie_section(fd):
    """Two circular segments, bounded by the tie's end chords inside the shafts."""
    radius, width = fd["pile_diameter"]/2, fd["tie_beam_width_x"]
    distance = sqrt(max(0., radius**2 - (width/2)**2))
    length = fd["pile_spacing_y"] - 2*distance
    segment = radius**2 * asin(width/(2*radius)) - width/2 * distance
    return length, 2*segment*fd["tie_beam_height"]


def _pile_bedding_overlap(pile, tier, extension, thickness):
    """Actual height overlap times the circle clipped to the rectangular bedding."""
    z = tier["bottom_elevation"]
    height = min(z,pile["top_elevation"])-max(z-thickness,pile["bottom_elevation"])
    if height <= 0:
        return 0.
    radius = pile["diameter"]/2
    half_x, half_y = tier["length"]/2+extension, tier["width"]/2+extension
    x0, y0 = tier["offset_x"]-pile["x_offset"], tier["offset_y"]-pile["y_offset"]

    def arc_integral(x):
        return (x*sqrt(max(0.,radius**2-x**2))+radius**2*asin(x/radius))/2

    def quadrant(x,y):
        a,b = min(abs(x),radius),min(abs(y),radius)
        chord = min(a,sqrt(max(0.,radius**2-b**2)))
        area = chord*b+arc_integral(a)-arc_integral(chord)
        return -area if x*y<0 else area

    area = (quadrant(x0+half_x,y0+half_y)-quadrant(x0-half_x,y0+half_y)
            -quadrant(x0+half_x,y0-half_y)+quadrant(x0-half_x,y0-half_y))
    return max(0.,area)*height


def _tier_dimensions(fd):
    kind = fd["foundation_kind"]
    if kind == "stepped_spread" or (kind == "end_abutment" and fd.get("tiers")):
        return [(t["length_x"], t["width_y"], t["thickness"]) for t in fd["tiers"]]
    if kind == "end_abutment":
        return [(fd["length_x"], fd["width_y"], fd["thickness"])]
    if kind == "pile_cap":
        return [(fd["cap_length_x"], fd["cap_width_y"], fd["cap_thickness"])]
    if fd.get("tie_beam_enabled"):
        return [(fd["tie_beam_width_x"], _tie_section(fd)[0], fd["tie_beam_height"])]
    return []


def _foundation_centers(preset):
    fd = preset["foundation"]
    if fd["foundation_kind"] == "stepped_spread" and not fd.get("shared_across_columns", True):
        return _column_positions(preset["frame"])
    return [(0., 0.)]


def foundation_footprint(preset):
    """One footing's TIN footprint. Independent footings are sampled at each column."""
    fd = preset["foundation"]
    dims = _tier_dimensions(fd)
    centers = _foundation_centers(preset)
    if not centers:
        raise ValueError("逐柱独立基础缺少关联柱位")
    if dims:
        length, width, _ = dims[0]
    else:
        length = width = 0.
    if fd["foundation_kind"] == "pile_tie_beam":
        length = max(length, fd["pile_diameter"])
        width = max(width, fd["pile_spacing_y"] + fd["pile_diameter"])
    return length, width


def pit_foundation_footprint(preset):
    """Excavated solid at the base, including the bedding extension on each side."""
    fd = preset["foundation"]
    tiers = _tier_dimensions(fd)
    if not tiers:
        return None
    length, width, _ = tiers[0]
    ext = fd.get("bedding_extension",0.) if fd.get("bedding_thickness") else 0.
    return length+2*ext, width+2*ext


def tie_pit_required(foundation, terrain, floor_z):
    maximum = terrain.get("pit_ground_max", terrain["maximum"])
    return (foundation.get("excavate_pit", True) and foundation.get("tie_beam_enabled", True)
            and foundation.get("tie_beam_excavate_if_buried", True) and maximum > floor_z+1e-8)


def _rectangle(left, right, bottom, top):
    return [(left, bottom), (right, bottom), (right, top), (left, top)]


def _cap_cross(frame):
    """施工图横断面，横坐标为横槽向，竖坐标相对垫石底。"""
    width = frame["cap_width_y"]/2
    center = frame["cap_center_depth"]
    straight = frame["cap_outer_straight_h"]
    taper = frame["cap_outer_taper_h"]
    half_centers = (frame["cols_transverse"]-1)*frame["col_spacing_y"]/2
    outer = half_centers+frame["col_width_y"]/2
    inner = half_centers-frame["col_width_y"]/2
    haunch = frame["cap_haunch"]
    top = [(width, 0.), (0., 0.)]
    if frame["keeper_enabled"]:
        seat = frame["cap_seat_clear_y"]/2
        h = frame["keeper_height"]
        top = [(width, h), (width-frame["keeper_top_width"], h),
               (seat, frame["keeper_inner_step_h"]), (seat, 0.)]
    right_lower = [(width, -straight), (outer, -straight-taper)]
    if inner > 0:
        right_lower.extend([(inner, -center-haunch), (max(0., inner-haunch), -center)])
    else:
        right_lower.append((0., -center))
    return ([(-y,z) for y,z in top] + list(reversed(top)) + right_lower
            + [(-y,z) for y,z in reversed(right_lower)])


def _width_at(poly, z):
    hits = []
    for (x0, z0), (x1, z1) in zip(poly, poly[1:]+poly[:1]):
        if min(z0, z1) < z < max(z0, z1):
            hits.append(x0 + (z-z0)/(z1-z0)*(x1-x0))
    hits.sort()
    return sum(b-a for a, b in zip(hits[::2], hits[1::2]))


def _polygon_area(poly):
    return abs(sum(x*y1-x1*y for (x,y),(x1,y1) in zip(poly, poly[1:]+poly[:1]))) / 2


def _cap_geometry(frame):
    cross = _cap_cross(frame)
    depth = frame["cap_depth_x"]
    bottom = min(z for _,z in cross)
    top = max(z for _,z in cross)
    first = -frame["cap_long_straight_h"]
    taper = frame["cap_long_taper_h"]
    if not taper:
        return cross, _rectangle(-depth/2, depth/2, bottom, top), _polygon_area(cross)*depth
    toe = first-taper
    bottom = max(bottom, toe)
    reduced = frame["col_depth_x"] + (frame["rows_longitudinal"]-1)*frame["col_spacing_x"]

    def length(z):
        return depth if z >= first else reduced + (z-toe)/taper*(depth-reduced)

    side = [(depth/2, top), (depth/2, max(first,bottom)), (length(bottom)/2, bottom),
            (-length(bottom)/2, bottom), (-depth/2, max(first,bottom)), (-depth/2, top)]
    # On each open interval W_y is linear, including intervals containing separate keepers.
    # Evaluate its one-sided endpoint limits from two interior samples. Simpson is exact here.
    levels = sorted({bottom,top} | {z for z in [first]+[z for _,z in cross] if bottom < z < top})
    volume = 0.
    for low, high in zip(levels, levels[1:]):
        dz = high-low
        a, b = _width_at(cross, low+dz/4), _width_at(cross, high-dz/4)
        mid = (a+b)/2
        volume += dz/6*((2*a-mid)*length(low)+4*mid*length((low+high)/2)+(2*b-mid)*length(high))
    # Intersect the front silhouette with the longitudinal extrusion's lower plane.
    clipped = []
    for p, q in zip(cross, cross[1:]+cross[:1]):
        if p[1] >= bottom:
            clipped.append(p)
        if (p[1] < bottom < q[1]) or (q[1] < bottom < p[1]):
            clipped.append((p[0]+(bottom-p[1])*(q[0]-p[0])/(q[1]-p[1]), bottom))
    return clipped, side, volume


def beam_layout(frame, height, override=None):
    if not frame.get("beam_enabled") or frame["cols_transverse"] * frame["rows_longitudinal"] <= 1:
        return 0, 0, height, []
    depth = frame["cap_center_depth"] if frame["cap_enabled"] else 0.
    clear = frame["beam_clear_vertical"]
    beam_h = frame["beam_y_height"]
    step = clear+beam_h
    min_clear = frame["beam_min_bottom_clear"]
    max_clear = frame.get("beam_max_bottom_clear", min_clear+step)
    auto = max(0, floor((height-depth-min_clear)/step + 1e-10)) if height-depth >= max_clear-1e-10 else 0
    count = auto
    if override is not None or frame.get("beam_mode") == "explicit_count":
        count = number(override if override is not None else frame.get("beam_tiers"),
                       "指定横梁层数", minimum=0, integer=True)
    bottom = height-depth-count*step
    if count > 0 and bottom - max(0., frame.get("beam_x_height", 0.)-beam_h) < frame["beam_haunch"]-1e-9:
        raise ValueError("最底层横梁加腋伸入基础，请调整横梁层数")
    warnings = []
    if count != auto or (count and not min_clear-1e-9 <= bottom < max_clear):
        warnings.append(f"横梁实设{count}层，构造建议{auto}层，底层净高{bottom:.3f}m")
    return count, auto, bottom, warnings


def _rock_depths(geology):
    strong = number(geology.get("strong_top_depth_m"), "强风化顶深", minimum=0)
    weak = number(geology.get("strong_bottom_depth_m"), "弱风化顶深", minimum=strong)
    if geology.get("weak_bottom_depth_m") is not None:
        number(geology["weak_bottom_depth_m"], "弱风化底深", minimum=weak)
    return strong, weak


def _spread_base(terrain, geology, bearing_depth):
    rules = geology["bedrock_slope_check"]
    delta = abs(terrain["front"]-terrain["back"])
    if rules.get("enabled", True) and delta > number(rules["slope_diff_threshold_m"], "斜坡高差阈值", minimum=0):
        controls = {
            "斜坡中心入岩": terrain["center"]-bearing_depth-number(rules["slope_center_embedment_m"], "中心入岩", minimum=0),
            "斜坡外边线入岩": terrain["edge_min"]-bearing_depth-number(rules["slope_edge_embedment_m"], "边线入岩", minimum=0),
            "斜坡下坡侧水平覆岩": number(terrain.get("outside"), "下坡外延覆岩地形")-bearing_depth,
        }
    else:
        controls = {"平坡入岩": terrain["minimum"]-bearing_depth-number(rules["flat_embedment_m"], "平坡入岩", minimum=0)}
    governing = min(controls, key=controls.get)
    return controls[governing], dict(rule=governing, controls=controls, flow_difference_m=delta)


def _levels(preset, terrain, geology, mode, overrides, top, thickness):
    fd = preset["foundation"]
    strong, weak = _rock_depths(geology)
    depth = weak if geology.get("bearing_layer") == "weak" else strong
    delta = abs(terrain["front"]-terrain["back"])
    evidence = dict(flow_difference_m=delta)
    if mode == "explicit_height":
        ft = top-number(overrides.get("frame_height_m"), "指定排架高", minimum=0)
        evidence["rule"] = "手定排架高"
    elif mode == "explicit_base_elevation":
        ft = number(overrides.get("foundation_bottom_elevation"), "手定建基面")+thickness
        evidence["rule"] = "手定建基面"
    elif mode == "ground_offset":
        offset = overrides.get("ground_offset_m", overrides.get("foundation_top_offset_m", fd.get("cap_top_offset_m")))
        ft = terrain["center"] + number(offset, "基础顶与地面高差")
        evidence["rule"] = "地面高差"
    elif mode == "weathering":
        if preset["frame"]["frame_kind"] == "none":
            ft = top
            evidence["rule"] = "端部支承接口"
        elif fd["foundation_kind"] in ("pile_cap", "pile_tie_beam"):
            ft = terrain["minimum"] + number(fd.get("cap_top_offset_m"), "桩承台或系梁顶高差")
            evidence["rule"] = "桩基"
        else:
            results = [_spread_base(t, geology, depth) for t in (terrain.get("footprints") or [terrain])]
            base, evidence = min(results, key=lambda item: item[0])
            ft = base+thickness
    else:
        raise ValueError("未知基础取高方式：" + str(mode))
    return ft, ft-thickness, evidence


def _top_interface(invert_elevation, interface):
    invert = number(invert_elevation, "净渠底高程")
    rib = number(interface.get("invert_to_rib_bottom_m"), "槽底至端肋底", minimum=0)
    reserve = number(interface.get("bearing_and_pad_height_m"), "支座垫石预留高", minimum=0)
    return invert, rib, reserve, invert-rib-reserve


def trial_frame_height(preset, *, invert_elevation, terrain, geology, top_interface,
                       elevation_mode, overrides):
    """Choose a height band using only elevation controls for the candidate footing."""
    _, _, _, top = _top_interface(invert_elevation, top_interface)
    thickness = sum(t for _,_,t in _tier_dimensions(preset["foundation"]))
    ft, _, _ = _levels(preset, terrain, geology, elevation_mode, overrides, top, thickness)
    return top-ft


def _pile_rows(preset, terrain, geology, top, overrides, warnings):
    offsets = pile_offsets(preset)
    if not offsets:
        return []
    fd = preset["foundation"]
    grounds = terrain.get("pile_grounds") or []
    if len(grounds) != len(offsets):
        raise ValueError("各桩位须分别读取真实地形高程")
    grounds = [number(z, "桩位地面高程") for z in grounds]
    strong, weak = _rock_depths(geology)
    socket = geology["pile_rock_socket"]
    target = number(socket["min_socket_depth_m"], "最小嵌岩深度", minimum=0)
    if overrides.get("pile_length_m") is not None or fd["pile_length_mode"] == "explicit":
        length = number(overrides.get("pile_length_m") if overrides.get("pile_length_m") is not None
                        else fd.get("pile_length_m"), "指定桩长", positive=True)
    elif fd["pile_length_mode"] == "rock_socket":
        step = number(socket["length_round_step_m"], "桩长取整模数", positive=True)
        minimum = number(socket["min_pile_length_m"], "最短桩长", positive=True)
        need = top-min(grounds)+weak+target
        length = ceil(max(need, minimum, target)/step-1e-10)*step
    else:
        raise ValueError("桩长确定方式无效")
    bottom = top-length
    diameter = fd["pile_diameter"]
    rows = []
    for index, ((x,y), ground) in enumerate(zip(offsets,grounds), 1):
        strong_top, weak_top = ground-strong, ground-weak
        drilling = [max(0., min(top, hi)-max(bottom, lo))
                    for hi, lo in ((ground,strong_top), (strong_top,weak_top), (weak_top,bottom))]
        if drilling[2] < target-1e-8:
            warnings.append(f"{index}号桩入弱风化{drilling[2]:.3f}m，要求{target:g}m")
        rows.append(dict(pile_id=str(index), x_offset=x, y_offset=y, diameter=diameter,
                         top_elevation=top, bottom_elevation=bottom, ground_elevation=ground,
                         strong_top_elevation=strong_top, weak_top_elevation=weak_top,
                         socket_depth_m=drilling[2], length_m=length,
                         drill_soil=drilling[0], drill_strong=drilling[1], drill_weak=drilling[2],
                         concrete_volume=pi*diameter**2*length/4,
                         concrete_grade=fd.get("concrete_grade_pile", "")))
    return rows


class _PierViews:
    """Accumulate silhouettes in all three planes directly from the quantity primitives."""

    def __init__(self):
        self.views = {key: [] for key in ("front", "side", "plan")}

    def add(self, view, kind, field, points, closed=True):
        item = dict(kind=kind, field=field, points=[list(p) for p in points], closed=closed)
        if item not in self.views[view]:
            self.views[view].append(item)

    def box(self, kind, field, x, y, length, width, bottom, top):
        self.add("front", kind, field, _rectangle(y-width/2, y+width/2, bottom, top))
        self.add("side", kind, field, _rectangle(x-length/2, x+length/2, bottom, top))
        self.add("plan", kind, field, _rectangle(x-length/2, x+length/2, y-width/2, y+width/2))


def _haunched_profile(left, right, z, height, haunch):
    return [(left,z+haunch), (left+haunch,z), (right-haunch,z), (right,z+haunch),
            (right,z-height-haunch), (right-haunch,z-height),
            (left+haunch,z-height), (left,z-height-haunch)]


def _frame_parts(frame, ft, top, count, views, quantities):
    occ = []
    if frame["frame_kind"] == "none":
        return occ
    cap = frame["cap_enabled"]
    col_top = top-(frame["cap_col_join_depth"] if cap else 0.)
    if col_top <= ft:
        raise ValueError("排架柱净高须大于0")
    if cap:
        cross, side, volume = _cap_geometry(frame)
        quantities["cap"] = volume
        views.add("front", "cap", "frame.cap_width_y", [(u,top+v) for u,v in cross])
        views.add("side", "cap", "frame.cap_depth_x", [(u,top+v) for u,v in side])
        views.add("plan", "cap", "frame.cap_width_y",
                  _rectangle(-frame["cap_depth_x"]/2,frame["cap_depth_x"]/2,
                             -frame["cap_width_y"]/2,frame["cap_width_y"]/2))
    cw, cd = frame["col_width_y"], frame["col_depth_x"]
    for x,y in _column_positions(frame):
        views.box("columns", "frame.col_width_y", x, y, cd, cw, ft, col_top)
        quantities["columns"] += (col_top-ft)*cw*cd
        occ.append(dict(kind="columns", local_start=x-cd/2, local_end=x+cd/2,
                        left=y-cw/2, right=y+cw/2, bottom_elevation=ft, top_elevation=col_top))
    if not count:
        return occ
    xs = _grid(frame["rows_longitudinal"], frame["col_spacing_x"])
    ys = _grid(frame["cols_transverse"], frame["col_spacing_y"])
    haunch = frame["beam_haunch"]
    clear = frame["beam_clear_vertical"]
    highest = top-(frame["cap_center_depth"] if cap else 0.)-clear
    for level in range(count):
        beam_top = highest-level*(clear+frame["beam_y_height"])
        for axis, along, across, col in (("y",ys,xs,cw), ("x",xs,ys,cd)):
            field = "beam_y_width_x" if axis == "y" else "beam_x_width_y"
            width = frame[field]
            height = frame["beam_"+axis+"_height"]
            kind = "beams_"+axis
            for a,b in zip(along,along[1:]):
                left, right = a+col/2, b-col/2
                profile = _haunched_profile(left,right,beam_top,height,haunch)
                for shift in across:
                    low, high = shift-width/2, shift+width/2
                    if axis == "y":
                        x0, x1, y0, y1 = low, high, left, right
                        face, end = "front", "side"
                    else:
                        x0, x1, y0, y1 = left, right, low, high
                        face, end = "side", "front"
                    top_edge, bottom_edge = beam_top+haunch, beam_top-height-haunch
                    views.add(face,kind,"frame."+field,profile)
                    views.add(end,kind,"frame."+field,_rectangle(low,high,bottom_edge,top_edge))
                    views.add("plan",kind,"frame."+field,_rectangle(x0,x1,y0,y1))
                    quantities[kind] += ((right-left)*height+2*haunch**2)*width
                    occ.append(dict(kind=kind,local_start=x0,local_end=x1,left=y0,right=y1,
                                    bottom_elevation=bottom_edge,top_elevation=top_edge,
                                    profile_axis=axis,profile_points=[list(p) for p in profile]))
    return occ


def _foundation_parts(preset, bottom, bed, underfill, views, q):
    dims = _tier_dimensions(preset["foundation"])
    fd = preset["foundation"]
    kind = fd["foundation_kind"]
    tiers = []
    for x,y in _foundation_centers(preset):
        z = bottom
        for length, width, height in dims:
            tier = dict(length=length,width=width,height=height,offset_x=x,offset_y=y,
                        bottom_elevation=z,top_elevation=z+height)
            tiers.append(tier)
            if kind == "pile_tie_beam":
                views.box("tie", "foundation.tie_beam_width_x", x,y,length,width,z,z+height)
                q["tie_gross"] = length*width*height
                overlap = _tie_section(fd)[1] if fd["tie_beam_overlap_deduction"] else 0.
                q["tie_net"] = q["tie_gross"]-overlap
            else:
                field = {"stepped_spread":"tiers", "end_abutment":"width_y", "pile_cap":"cap_width_y"}[kind]
                views.box("footing", "foundation."+field, x,y,length,width,z,z+height)
                q["footing"] += length*width*height
            z += height
        if dims:
            ext = fd.get("bedding_extension", 0.)
            length, width, _ = dims[0]
            if bed:
                q["bedding"] += (length+2*ext)*(width+2*ext)*bed
                views.box("bedding","foundation.bedding_thickness",x,y,
                          length+2*ext,width+2*ext,bottom-bed,bottom)
            if underfill:
                q["underfill"] += length*width*underfill
                views.box("underfill","foundation.underfill_enabled",x,y,
                          length,width,bottom-bed-underfill,bottom-bed)
    return tiers


def _validate_foundation_fit(preset, tiers):
    frame, fd = preset["frame"], preset["foundation"]
    if not tiers or frame["frame_kind"] == "none":
        return
    if fd["foundation_kind"] == "pile_tie_beam":
        return  # Columns bear on the full circular pile heads.
    l,w,_ = tiers[-1]
    independent = not fd.get("shared_across_columns", True)
    xs, ys = zip(*_column_positions(frame))
    required_l = frame["col_depth_x"] + (0. if independent else max(xs)-min(xs))
    required_w = frame["col_width_y"] + (0. if independent else max(ys)-min(ys))
    if required_w > w+1e-9 or required_l > l+1e-9:
        raise ValueError("基础顶面长宽小于关联柱截面外包")
    if independent:
        l0,w0,_ = tiers[0]
        ext = fd.get("bedding_extension", 0.) if fd.get("bedding_thickness") else 0.
        if ((len(set(xs)) > 1 and l0+2*ext > frame["col_spacing_x"]+1e-9) or
                (len(set(ys)) > 1 and w0+2*ext > frame["col_spacing_y"]+1e-9)):
            raise ValueError("逐柱独立基础相交，请调整尺寸或采用整体基础")
    if fd["foundation_kind"] == "pile_cap":
        for x,y in pile_offsets(preset):
            if 2*abs(x)+fd["pile_diameter"] > l+1e-9 or 2*abs(y)+fd["pile_diameter"] > w+1e-9:
                raise ValueError("群桩外缘超出承台")


def _site_lines(views, preset, terrain, geology, pit_defaults, floor_z):
    from ..adapters.independent_assets import _ground_at
    from ..core.cross_section import CrossSectionCalculator
    from .aqueduct_substructure_pits import pit_slope_break

    fd = preset["foundation"]
    kind = fd["foundation_kind"]
    dims = _tier_dimensions(fd)
    length, width = dims[0][:2] if dims else foundation_footprint(preset)
    ext = fd.get("bedding_extension", 0.) if fd.get("bedding_thickness") else 0.
    is_pit = bool(dims and pit_defaults and fd.get("excavate_pit", True))
    is_pit = is_pit and terrain.get("pit_ground_max",terrain["maximum"]) > floor_z+1e-8
    if kind == "pile_tie_beam":
        is_pit = is_pit and tie_pit_required(fd, terrain, floor_z)
    strong, weak = _rock_depths(geology)
    strata = [("ground",0.,""), ("strong_top",strong,"strong_top_depth_m"),
              ("weak_top",weak,"strong_bottom_depth_m")]
    cover_depth = number(geology.get("overburden_thickness_m"),"基坑覆盖层厚",minimum=0)
    if is_pit and all(abs(cover_depth-depth)>1e-8 for _,depth,_ in strata):
        strata.append(("bedrock_top",cover_depth,"overburden_thickness_m"))
    if kind in ("pile_tie_beam","pile_cap"):
        strata.append(("socket_limit",weak+geology["pile_rock_socket"]["min_socket_depth_m"],
                       "pile_rock_socket.min_socket_depth_m"))
    centers = _foundation_centers(preset)
    sites = [dict(site) for site in terrain.get("footprints",())] or [terrain]
    if len(sites) != len(centers):
        # Pure geometry callers may provide one terrain record for a flat, uniform site.
        sites = [dict(terrain) for _ in centers]
    for (x, y), site in zip(centers,sites):
        clipped_profiles = {}
        for view, span, shift, sides in (("front",width,y,("left","right")), ("side",length,x,("back","front"))):
            profile = site.get("view_profiles",{}).get(view)
            if not profile:
                profile = [(-span/2,site.get(sides[0],site["center"])), (span/2,site.get(sides[1],site["center"]))]
            limits = [-span/2, span/2]
            if is_pit and site.get("view_profiles"):
                toes = []
                for i, (sign, side) in enumerate(zip((-1,1), sides)):
                    start = sign*(span/2 + ext + pit_defaults["working_space"][side])
                    toes.append((start+shift,floor_z))
                    limits[i] = start
                    if _ground_at(profile,start) <= floor_z:
                        continue
                    height, middle = pit_slope_break(profile,start,floor_z,sign,
                                                     geology["overburden_thickness_m"],pit_defaults["rock_slope"][side])
                    points = [(start+shift,floor_z)]
                    if height > 0:
                        points.append((middle[0]+shift,middle[1]))
                    if _ground_at(profile,middle[0])-middle[1] <= 1e-8:
                        end = middle
                    else:
                        hit = CrossSectionCalculator._ray_ground_hit(
                            middle,(sign*pit_defaults["overburden_slope"][side],1.),profile)
                        if hit is None:
                            raise ValueError(f"基坑{side}侧开挖坡超出实测地形")
                        end = hit[1]
                        points.append((end[0]+shift,end[1]))
                    limits[i] = end[0]
                    views.add(view,"excavation","pit_defaults.rock_slope."+side,points,False)
                if any(_ground_at(profile,t[0]-shift) > floor_z for t in toes):
                    views.add(view,"excavation","pit_defaults.working_space."+sides[0],toes,False)
            margin = (limits[1]-limits[0])*.12
            low,high = max(profile[0][0],limits[0]-margin), min(profile[-1][0],limits[1]+margin)
            local = [(low,_ground_at(profile,low))] + [(u,z) for u,z in profile if low<u<high]
            local.append((high,_ground_at(profile,high)))
            clipped_profiles[view] = [[float(u),float(z)] for u,z in local]
            for key, depth, field in strata:
                views.add(view,key,"geology."+field,[(shift+u,z-depth) for u,z in local],False)
        if site.get("view_profiles"):
            site["view_profiles"] = clipped_profiles
    if len(sites)>1:
        terrain["footprints"] = sites
        terrain.pop("view_profiles",None)


def calculate_pier(preset, *, invert_elevation, terrain, geology, top_interface,
                   elevation_mode="weathering", overrides=None, pit_defaults=None):
    """Resolve one support once from its current route/TIN samples; JSON-only result."""
    overrides = overrides or {}
    preset = resolve_preset(preset, overrides)
    frame, fd = preset["frame"], preset["foundation"]
    terrain = dict(terrain)
    for key, label in (("center","中心高程"),("minimum","最低高程"),("maximum","最高高程"),
                       ("front","前缘高程"),("back","后缘高程"),("edge_min","边缘最低高程")):
        terrain[key] = number(terrain.get(key), "基础地形"+label)
    invert, rib, reserve, top = _top_interface(invert_elevation,top_interface)
    dims = _tier_dimensions(fd)
    _validate_foundation_fit(preset, dims)
    thickness = sum(t for _,_,t in dims)
    ft, bottom, evidence = _levels(preset, terrain, geology, elevation_mode, overrides, top, thickness)
    h = top-ft
    if frame["frame_kind"] == "none" and abs(h)>1e-7:
        raise ValueError("无柱端基顶面须与支座预留底高程一致")
    count, auto, clearance, warnings = beam_layout(frame, h, overrides.get("beam_tiers"))
    if overrides.get("foundation_bottom_elevation") is not None:
        error = bottom-number(overrides["foundation_bottom_elevation"],"表列建基面")
        evidence["closure_error_m"] = error
        if abs(error) > 1e-6:
            warnings.append(f"表列建基面与计算值相差{error:+.3f}m")
    if overrides.get("frame_height_m") is not None and elevation_mode != "explicit_height":
        error = h-number(overrides["frame_height_m"],"表列排架高")
        evidence["height_closure_error_m"] = error
        if abs(error)>1e-6:
            warnings.append(f"表列排架高与计算值相差{error:+.3f}m")
    if elevation_mode != "weathering" and fd["foundation_kind"] == "stepped_spread":
        strong,weak = _rock_depths(geology)
        rock_depth = weak if geology.get("bearing_layer") == "weak" else strong
        limit, check = _spread_base(terrain,geology,rock_depth)
        evidence.update(rock_check=check, suggested_base_elevation=limit)
        if bottom > limit+1e-8:
            warnings.append(f"基底高于{check['rule']}控制高程{bottom-limit:.3f}m")
    views = _PierViews()
    quantities = dict.fromkeys(("cap","columns","beams_y","beams_x","footing","bedding","tie_gross",
                                "tie_net","piles","underfill","bearing_pad","drill_soil","drill_strong","drill_weak"),0.)
    occupancies = _frame_parts(frame,ft,top,count,views,quantities)
    bed = fd.get("bedding_thickness",0.)
    underfill = 0.
    if fd["foundation_kind"] == "end_abutment" and fd.get("underfill_enabled"):
        rock_top = terrain["minimum"]-_rock_depths(geology)[0]
        underfill = max(0.,bottom-bed-rock_top)
    tiers = _foundation_parts(preset,bottom,bed,underfill,views,quantities)
    pile_top = bottom if fd["foundation_kind"] == "pile_cap" else ft
    piles = _pile_rows(preset,terrain,geology,pile_top,overrides,warnings)
    if fd["foundation_kind"] == "pile_tie_beam" and dims and piles[0]["length_m"] < thickness:
        raise ValueError("灌注桩长须覆盖横系梁高度")
    for pile in piles:
        radius = pile["diameter"]/2
        x,y = pile["x_offset"],pile["y_offset"]
        for view,shift in (("front",y),("side",x)):
            views.add(view,"piles","foundation.pile_length_m",
                      _rectangle(shift-radius,shift+radius,pile["bottom_elevation"],pile_top))
        views.add("plan","piles","foundation.pile_diameter",
                  [(x+radius*cos(i*pi/32),y+radius*sin(i*pi/32)) for i in range(64)])
        quantities["piles"] += pile["concrete_volume"]
        if bed and tiers:
            quantities["bedding"] -= _pile_bedding_overlap(pile,tiers[0],fd.get("bedding_extension",0.),bed)
        for key in ("drill_soil","drill_strong","drill_weak"):
            quantities[key] += pile[key]
    pads = number(top_interface.get("bearing_pad_count"),"支座套数",minimum=0,integer=True)
    if pads > 1000:
        raise ValueError("单墩支座数量超过1000")
    quantities["bearing_count"] = pads
    pad_h = 0.
    if pads:
        length = number(top_interface.get("bearing_pad_length_m"),"垫石长",positive=True)
        width = number(top_interface.get("bearing_pad_width_m"),"垫石宽",positive=True)
        spacing = top_interface.get("bearing_spacing_y",frame.get("col_spacing_y",fd.get("bearing_spacing_y")))
        if pads == 1:
            centers = [0.]
        elif spacing is not None:
            centers = _grid(pads,number(spacing,"支座中心距",positive=True))
        else:
            centers = []  # 端基未指定支座横距时仅计套数。
        for y in centers:
            views.box("bearing","top_interface.bearing_and_pad_height_m",0.,y,length,width,top,top+reserve)
        bearing = top_interface.get("bearing_height_m")
        if bearing is not None:
            pad_h = reserve-number(bearing,"厂家支座高",minimum=0)
            if pad_h < 0:
                raise ValueError("支座高度超过顶部预留高")
        if top_interface.get("bearing_pad_include_in_concrete"):
            if bearing is None:
                raise ValueError("单列垫石混凝土须填写实际支座高度")
            quantities["bearing_pad"] = pads*length*width*pad_h
    grade_fields = [(fd,"concrete_grade","基础")]
    if frame["frame_kind"] != "none":
        grade_fields.append((frame,"concrete_grade","排架"))
    if bed:
        grade_fields.append((fd,"bedding_grade","垫层"))
    if piles:
        grade_fields.append((fd,"concrete_grade_pile","桩身"))
    if quantities["bearing_pad"]:
        grade_fields.append((top_interface,"bearing_pad_grade","垫石"))
    warnings.extend(f"{name}混凝土等级待填写" for group,key,name in grade_fields if not group.get(key))
    upper = sum(quantities[k] for k in ("cap","columns","beams_y","beams_x"))
    lower = sum(quantities[k] for k in ("footing","bedding","tie_net","piles","underfill"))
    quantities.update(frame_total=upper,foundation_total=lower,total_net=upper+lower,
                      total_gross=upper+lower+quantities["tie_gross"]-quantities["tie_net"])
    _site_lines(views,preset,terrain,geology,pit_defaults,bottom-bed-underfill)
    return dict(preset=preset,preset_id=preset["preset_id"],foundation_kind=fd["foundation_kind"],
                invert_elevation=invert, invert_to_rib_bottom_m=rib, bearing_and_pad_height_m=reserve,
                bearing_pad_height_m=pad_h, frame_top_elevation=top,foundation_top_elevation=ft,
                foundation_bottom_elevation=bottom,pit_floor_elevation=bottom-bed-underfill,
                frame_height_m=h,bedding_thickness=bed, foundation_tiers=tiers,beam_tiers=count,
                underfill_bottom_elevation=bottom-bed-underfill if underfill else None,
                underfill_top_elevation=bottom-bed if underfill else None, rule_beam_tiers=auto,
                bottom_clearance_m=clearance,pile_length_m=piles[0]["length_m"] if piles else None,
                terrain=terrain,geology=geology,ground_elevation=terrain["center"],
                foundation_evidence=evidence,quantities=quantities,piles=piles,occupancies=occupancies,
                contours=views.views,warnings=warnings,formulas={
                    "cap":"按横断面封闭轮廓与顺向削坡折点逐层 Simpson 积分",
                    "columns":"柱数 × 柱截面积 ×（H − 柱顶分界深）",
                    "beams_y":"横槽各道（横向柱净距 × 梁高 + 2 × 加腋边长²）× 梁宽",
                    "beams_x":"顺槽各道（顺向柱净距 × 梁高 + 2 × 加腋边长²）× 梁宽",
                    "footing":"Σ 各阶长 × 宽 × 厚",
                    "bedding":"（基础底长 + 2 × 外伸）×（基础底宽 + 2 × 外伸）× 垫层厚"
                              + (" − Σ 桩身与垫层交叠量" if bed and piles else ""),
                    "tie_gross":"系梁高 × 弦宽 ×（桩距 − 2 √(R² − b²/4)）",
                    "tie_net":"毛量 − 2 × 系梁高 × [R² asin(b/2R) − b/2 √(R² − b²/4)]"
                              if fd.get("tie_beam_overlap_deduction",True) else "采用系梁毛量",
                    "piles":"Σ πD²L/4",
                    "underfill":"底阶面积 ×（垫层底高程 − 基岩面高程）",
                    "bearing_count":"顶部接口指定套数",
                    "bearing_pad":"套数 × 垫石长 × 宽 ×（总预留高 − 实际支座高）",
                    "drill_soil":"Σ 桩身高程范围与地面至强风化顶区间交长",
                    "drill_strong":"Σ 桩身高程范围与强风化顶至弱风化顶区间交长",
                    "drill_weak":"Σ 桩身高程范围在弱风化顶以下长度"})
