"""Editable pier DXF sheets aligned with the Yingdingshan aqueduct CAD standards.

Drafting conventions aligned with 古观（施）5-3-119~122:
- Geometry: 100% LWPOLYLINE (including exact bulged circular arcs) + HATCH; zero LINE entities.
- Layers & ACI palette:
  - 渡槽结构线 (4 Cyan, Continuous; HIDDEN override for piles beneath pile cap)
  - 渡槽中心线 (1 Red, CENTER)
  - 渡槽标注 (3 Green, Continuous — CAD native DIMENSION, section marks, flow arrow, AR-CONC hatch)
  - 渡槽文字 (3 Green, Continuous — ttfs0.7 FangSong titles, underlines, concise elevation/grade notes)
  - 渡槽虚线 (3 Green, ACAD_ISO02W100 — hidden lines & rock-socket control lines)
  - 图框 (9 Light Gray, Continuous)
- Text styles: ttfs0.7 (simfang.ttf width 0.7) and 仿宋 (simfang.ttf width 1.0).
- Dimensions: CAD native DIMENSION using dimstyle YDS_DIM (50j proportions, BYLAYER green,
  dimtxsty=ttfs0.7, fixed extension length dimfxlon=1, dimzin=8).
"""
from __future__ import annotations

from collections import defaultdict
import math


_YDS_TEXT_STYLE = "ttfs0.7"
_YDS_TITLE_STYLE = "仿宋"
_YDS_DIM_STYLE = "YDS_DIM"

_YDS_LAYERS = {
    "渡槽结构线": (4, "Continuous"),
    "渡槽中心线": (1, "CENTER"),
    "渡槽标注": (3, "Continuous"),
    "渡槽文字": (3, "Continuous"),
    "渡槽虚线": (3, "ACAD_ISO02W100"),
    "图框": (9, "Continuous"),
    "原地面": (8, "Continuous"),
    "基坑土岩界": (5, "DASHED"),
    "强风化顶": (8, "DASHED"),
    "弱风化顶": (8, "DASHED"),
    "桩端入岩线": (3, "ACAD_ISO02W100"),
    "基坑坡线": (2, "Continuous"),
}

_KIND_TO_LAYER = {
    "cap": "渡槽结构线",
    "columns": "渡槽结构线",
    "beams_y": "渡槽结构线",
    "beams_x": "渡槽结构线",
    "footing": "渡槽结构线",
    "bedding": "渡槽结构线",
    "tie": "渡槽结构线",
    "piles": "渡槽结构线",
    "bearing": "渡槽结构线",
    "underfill": "渡槽结构线",
    "ground": "原地面",
    "bedrock_top": "基坑土岩界",
    "strong_top": "强风化顶",
    "weak_top": "弱风化顶",
    "socket_limit": "桩端入岩线",
    "excavation": "基坑坡线",
}

_SOLID_KINDS = frozenset({
    "cap", "columns", "beams_y", "beams_x", "footing",
    "bedding", "tie", "piles", "bearing", "underfill",
})
_SITE_KINDS = frozenset({
    "ground", "bedrock_top", "strong_top", "weak_top", "socket_limit", "excavation",
})
_STANDARD_SCALES = (25, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500)


def ensure_yds_standards(doc):
    """Ensure Yingdingshan text styles, linetypes, layers, and native dimstyle exist."""
    for name, desc, pattern in (
        ("CENTER", "Center ____ _ ____ _ ____", [2.4, 1.5, -0.3, 0.3, -0.3]),
        ("HIDDEN", "Hidden __ __ __ __", [0.45, 0.30, -0.15]),
        ("ACAD_ISO02W100", "ISO dash __ __ __", [0.90, 0.60, -0.30]),
        ("DASHED", "Dashed __ __ __", [1.20, 0.80, -0.40]),
    ):
        if name not in doc.linetypes:
            doc.linetypes.new(name, dxfattribs={"description": desc, "pattern": pattern})

    for style_name, width in ((_YDS_TEXT_STYLE, 0.7), (_YDS_TITLE_STYLE, 1.0)):
        if style_name not in doc.styles:
            st = doc.styles.new(style_name, dxfattribs={"font": "simfang.ttf", "bigfont": "", "width": width})
            st.set_extended_font_data("FangSong", italic=False, bold=False)

    for layer_name, (color, linetype) in _YDS_LAYERS.items():
        if layer_name not in doc.layers:
            doc.layers.new(layer_name, dxfattribs={"color": color, "linetype": linetype})
        elif layer_name == "图框":
            doc.layers.get(layer_name).color = color

    if _YDS_DIM_STYLE not in doc.dimstyles:
        doc.dimstyles.new(_YDS_DIM_STYLE, dxfattribs={
            "dimtxsty": _YDS_TEXT_STYLE,
            "dimtxt": 0.25,
            "dimasz": 0.11,
            "dimblk": "",
            "dimclrd": 3,
            "dimclre": 3,
            "dimclrt": 3,
            "dimexe": 0.08,
            "dimexo": 0.08,
            "dimgap": 0.05,
            "dimfxlon": 1,
            "dimfxl": 0.30,
            "dimtad": 1,
            "dimtih": 0,
            "dimtoh": 0,
            "dimtofl": 1,
            "dimtmove": 1,
            "dimtfill": 1,
            "dimzin": 8,
            "dimdec": 3,
            "dimdsep": ord("."),
        })


def _layer(doc, kind):
    ensure_yds_standards(doc)
    return _KIND_TO_LAYER.get(kind, "渡槽结构线")


def _snap_scale(required):
    for s in _STANDARD_SCALES:
        if s >= required - 1e-9:
            return s
    return int(50 * math.ceil(required / 50))


def _circle_lwpolyline(model, cx, cy, radius, dxfattribs):
    """Exact analytical circle using a 2-vertex closed LWPOLYLINE (bulge=1)."""
    return model.add_lwpolyline(
        [(cx - radius, cy, 0.0, 0.0, 1.0), (cx + radius, cy, 0.0, 0.0, 1.0)],
        format="xyseb", close=True, dxfattribs=dxfattribs,
    )


def _rect_lwpolyline(model, x0, y0, x1, y1, dxfattribs):
    return model.add_lwpolyline(
        [(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
        close=True, dxfattribs=dxfattribs,
    )


def _tie_dumbbell_lwpolyline(model, spacing_y, radius, tie_width, dxfattribs):
    """Exact single-pile + tie-beam plan outline (5-3-121 3-3) as one closed LWPOLYLINE."""
    half_b = tie_width / 2.0
    half_s = spacing_y / 2.0
    dc = math.sqrt(max(0.0, radius * radius - half_b * half_b))
    alpha = math.asin(min(1.0, half_b / radius))
    # Major circular arc sweep = 2*pi - 2*alpha -> bulge = tan(sweep / 4)
    bulge = math.tan((2.0 * math.pi - 2.0 * alpha) / 4.0)
    pts = [
        (half_s - dc, -half_b, 0.0, 0.0, bulge),
        (half_s - dc, half_b, 0.0, 0.0, 0.0),
        (-half_s + dc, half_b, 0.0, 0.0, bulge),
        (-half_s + dc, -half_b, 0.0, 0.0, 0.0),
    ]
    return model.add_lwpolyline(pts, format="xyseb", close=True, dxfattribs=dxfattribs)


def _concrete_hatch(model, x0, y0, x1, y1):
    """Green AR-CONC concrete section hatch matching Yingdingshan foundation plans."""
    hatch = model.add_hatch(dxfattribs={"layer": "渡槽标注", "color": 256})
    # AR-CONC's ISO pattern is defined in millimetres. Scale to the model-space
    # column width so even a small section intersects several aggregate strokes.
    scale = min(abs(x1 - x0), abs(y1 - y0)) * 0.004
    hatch.set_pattern_fill("AR-CONC", color=256, scale=scale, angle=0.0)
    hatch.paths.add_polyline_path([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], is_closed=True)
    return hatch


def _clip_polyline_x(points, x_min, x_max):
    """Clip a monotonic or general 2D open polyline to x in [x_min, x_max]."""
    if len(points) < 2:
        return []
    segments = []
    current = []
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        dx = x1 - x0
        if abs(dx) < 1e-12:
            if x_min - 1e-9 <= x0 <= x_max + 1e-9:
                if not current:
                    current.append((x0, y0))
                current.append((x1, y1))
            elif current:
                if len(current) >= 2:
                    segments.append(current)
                current = []
            continue
        t0, t1 = 0.0, 1.0
        for limit, keep_ge in ((x_min, True), (x_max, False)):
            if (dx > 0) == keep_ge:
                t = (limit - x0) / dx
                t0 = max(t0, t)
            else:
                t = (limit - x0) / dx
                t1 = min(t1, t)
        if t0 <= t1 + 1e-12:
            t0, t1 = max(0.0, t0), min(1.0, t1)
            pa = (x0 + t0 * dx, y0 + t0 * (y1 - y0))
            pb = (x0 + t1 * dx, y0 + t1 * (y1 - y0))
            if current and math.hypot(current[-1][0] - pa[0], current[-1][1] - pa[1]) > 1e-7:
                if len(current) >= 2:
                    segments.append(current)
                current = [pa, pb]
            else:
                if not current:
                    current.append(pa)
                if math.hypot(current[-1][0] - pb[0], current[-1][1] - pb[1]) > 1e-7:
                    current.append(pb)
        else:
            if len(current) >= 2:
                segments.append(current)
            current = []
    if len(current) >= 2:
        segments.append(current)
    return segments


def _flow_arrow(model, cx, cy, txt, direction="right"):
    """Draw Yingdingshan-style open-head polyline flow arrow + '槽水流向' label."""
    s = txt * 1.15
    if direction == "right":
        pts = [
            (cx - 1.5 * s, cy + 0.38 * s),
            (cx + 0.3 * s, cy + 0.38 * s),
            (cx + 0.3 * s, cy + 0.78 * s),
            (cx + 1.4 * s, cy),
            (cx + 0.3 * s, cy - 0.78 * s),
            (cx + 0.3 * s, cy - 0.38 * s),
            (cx - 1.5 * s, cy - 0.38 * s),
        ]
        tx, ty, align = cx - 1.85 * s, cy, 6  # Middle Right
    else:  # downward (plan view)
        pts = [
            (cx - 0.38 * s, cy + 1.2 * s),
            (cx + 0.38 * s, cy + 1.2 * s),
            (cx + 0.38 * s, cy - 0.2 * s),
            (cx + 0.78 * s, cy - 0.2 * s),
            (cx, cy - 1.2 * s),
            (cx - 0.78 * s, cy - 0.2 * s),
            (cx - 0.38 * s, cy - 0.2 * s),
        ]
        tx, ty, align = cx, cy + 1.55 * s, 8  # Bottom Center
    arrow = model.add_lwpolyline(pts, close=True, dxfattribs={"layer": "渡槽标注"})
    label = model.add_mtext("槽水流向", dxfattribs={
        "layer": "渡槽文字", "style": _YDS_TEXT_STYLE, "char_height": txt,
        "insert": (tx, ty), "attachment_point": align,
    })
    return [arrow, label]


def _dim_override(txt, *, fixed_ext=True):
    ov = {
        "dimtxsty": _YDS_TEXT_STYLE,
        "dimtxt": txt,
        "dimasz": 0.43 * txt,
        "dimblk": "",
        "dimclrd": 3,
        "dimclre": 3,
        "dimclrt": 3,
        "dimexe": 0.29 * txt,
        "dimexo": 0.29 * txt,
        "dimgap": 0.55 * txt,
        "dimtad": 1,
        "dimtih": 0,
        "dimtoh": 0,
        "dimtofl": 1,
        "dimtmove": 1,
        "dimzin": 8,
        "dimdec": 3,
        "dimdsep": ord("."),
    }
    if fixed_ext:
        ov["dimfxlon"] = 1
        ov["dimfxl"] = 1.15 * txt
    else:
        ov["dimfxlon"] = 0
    return ov


def _fmt_num(val):
    return f"{val:.3f}".rstrip("0").rstrip(".") or "0"


def _add_native_dim(model, p1, p2, base, angle, txt, *, prefix="", fixed_ext=True):
    """Create a CAD native DIMENSION aligned with Yingdingshan 50j style."""
    span = math.dist(p1, p2)
    if span < 1e-6:
        return None
    text_override = f"{prefix}<>" if prefix else "<>"
    override = _dim_override(txt, fixed_ext=fixed_ext)
    if not fixed_ext:
        override["dimexo"] = 0.0
    dim = model.add_linear_dim(
        base=base, p1=p1, p2=p2, angle=angle, text=text_override,
        dimstyle=_YDS_DIM_STYLE, override=override,
        dxfattribs={"layer": "渡槽标注"},
    )
    dim.render()
    return dim.dimension


def _add_dim_chain(model, coords, fixed_coord, lane_coord, vertical, txt, *, labels=None):
    """Create a clean chained row/column of native CAD linear dimensions."""
    made = []
    clean = [coords[0]]
    for c in coords[1:]:
        if c - clean[-1] > 1e-5:
            clean.append(c)
    if len(clean) < 2:
        return made
    for i, (a, b) in enumerate(zip(clean, clean[1:])):
        prefix = (labels[i] if labels and i < len(labels) else "")
        if vertical:
            d = _add_native_dim(model, (fixed_coord, a), (fixed_coord, b),
                                (lane_coord, a), 90, txt, prefix=prefix)
        else:
            d = _add_native_dim(model, (a, fixed_coord), (b, fixed_coord),
                                (a, lane_coord), 0, txt, prefix=prefix)
        if d is not None:
            made.append(d)
    return made


def _grid_positions(count, spacing):
    return [(i - (count - 1) / 2.0) * spacing for i in range(int(count))]


def _solid_bounds(parts):
    pts = [pt for p in parts if p["kind"] in _SOLID_KINDS for pt in p["points"]]
    if not pts:
        pts = [pt for p in parts for pt in p["points"]]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _local_site_limits(parts):
    s_left, _, s_right, _ = _solid_bounds(parts)
    s_width = max(s_right - s_left, 1.5)
    exc_xs = [pt[0] for p in parts if p["kind"] == "excavation" for pt in p["points"]]
    pad = max(1.0, min(2.2, s_width * 0.35))
    max_half = max(s_width * 0.72, 2.8)
    c_left = max(s_left - max_half, min([s_left - pad, *(x - 0.4 for x in exc_xs)]))
    c_right = min(s_right + max_half, max([s_right + pad, *(x + 0.4 for x in exc_xs)]))
    needs_full = any(x < c_left - 1e-8 or x > c_right + 1e-8 for x in exc_xs)
    return c_left, c_right, needs_full


def _frame_chain(pier):
    """Dimension each distinct part and combine identical intermediate beam pitches."""
    frame = pier["preset"]["frame"]
    top, ft = pier["frame_top_elevation"], pier["foundation_top_elevation"]
    depth = frame["cap_center_depth"] if frame.get("cap_enabled") else 0.
    levels = [ft]
    prefixes = []
    count = pier.get("beam_tiers", 0)
    if count:
        clear, height = frame["beam_clear_vertical"], frame["beam_y_height"]
        pitch = clear + height
        highest_bottom = top - depth - pitch
        levels.append(highest_bottom - (count - 1) * pitch)
        prefixes.append("h1 ")
        if count == 2:
            levels.extend((levels[-1] + height, highest_bottom))
            prefixes.extend(("", ""))
        elif count > 2:
            levels.append(highest_bottom)
            prefixes.append(f"{count-1}×{_fmt_num(pitch)}=")
        levels.append(highest_bottom + height)
        prefixes.append("")
    if top - depth > levels[-1] + 1e-6:
        levels.append(top - depth)
        prefixes.append("")
    if top > levels[-1] + 1e-6:
        levels.append(top)
        prefixes.append("")
    return levels, prefixes


def _pile_length_dimension(model, piles, key, lane, txt):
    offset = "y_offset" if key == "front" else "x_offset"
    pile = max(piles, key=lambda p: p[offset] + p["diameter"] / 2)
    edge = pile[offset] + pile["diameter"] / 2
    low, high = pile["bottom_elevation"], pile["top_elevation"]
    return _add_native_dim(model, (edge, low), (edge, high), (lane, low), 90, txt,
                           prefix="L ", fixed_ext=False)


def _draw_elevation_view(doc, model, pier, key, txt):
    """Draw front (1-1) or side (2-2) elevation in Yingdingshan CAD style."""
    parts = pier["contours"][key]
    frame = pier["preset"]["frame"]
    fd = pier["preset"]["foundation"]
    kind = fd["foundation_kind"]
    s_left, s_low, s_right, s_high = _solid_bounds(parts)
    c_left, c_right, clipped_pit = _local_site_limits(parts)

    made = []
    # 1. Site / geology / excavation polylines (clipped cleanly)
    for part in parts:
        if part["kind"] not in _SITE_KINDS:
            continue
        lyr = _layer(doc, part["kind"])
        segments = ([part["points"]] if part["kind"] == "excavation" and not clipped_pit
                    else _clip_polyline_x(part["points"], c_left, c_right))
        for seg in segments:
            made.append(model.add_lwpolyline(seg, close=False, dxfattribs={"layer": lyr}))

    # 2. Structural solid outlines — all on 渡槽结构线 (Cyan) as closed LWPOLYLINE
    for part in parts:
        if part["kind"] not in _SOLID_KINDS:
            continue
        lyr = _layer(doc, part["kind"])
        made.append(model.add_lwpolyline(part["points"], close=part["closed"], dxfattribs={"layer": lyr}))

    # 3. Red CENTER centerlines (渡槽中心线, Color 1)
    ext_z = max(0.35, txt * 1.6)
    z_cl_low = s_low - ext_z
    z_cl_high = s_high + ext_z
    axis_positions = {0.0}
    if frame["frame_kind"] != "none":
        if key == "front":
            axis_positions.update(_grid_positions(frame["cols_transverse"], frame["col_spacing_y"]))
        else:
            axis_positions.update(_grid_positions(frame["rows_longitudinal"], frame["col_spacing_x"]))
    if pier.get("piles"):
        for pile in pier["piles"]:
            axis_positions.add(pile["y_offset"] if key == "front" else pile["x_offset"])
    for ax_u in sorted(axis_positions):
        made.append(model.add_lwpolyline(
            [(ax_u, z_cl_low), (ax_u, z_cl_high)], close=False, dxfattribs={"layer": "渡槽中心线"}
        ))

    top = pier["frame_top_elevation"]
    ft = pier["foundation_top_elevation"]
    fb = pier["foundation_bottom_elevation"]

    # 4. Comprehensive CAD native dimensions (渡槽标注, YDS_DIM, green)
    lane = 2.6 * txt
    by_kind = defaultdict(list)
    for part in parts:
        if part["kind"] in _SOLID_KINDS:
            by_kind[part["kind"]].append(part["points"])

    def span_of(polys):
        us = [u for poly in polys for u, _ in poly]
        vs = [v for poly in polys for _, v in poly]
        return min(us), min(vs), max(us), max(vs)

    outer_left_lane = s_left - 2.0 * txt
    if key == "front":
        # Top: column center spacing + cap beam width
        top_lane = s_high + 1.6 * txt
        if frame["frame_kind"] != "none" and frame["cols_transverse"] > 1:
            ys = _grid_positions(frame["cols_transverse"], frame["col_spacing_y"])
            made.extend(_add_dim_chain(model, ys, top, top_lane, False, txt))
            top_lane += lane
        if by_kind["cap"]:
            ca, _, cc, cd = span_of(by_kind["cap"])
            d = _add_native_dim(model, (ca, cd), (cc, cd), (ca, top_lane), 0, txt)
            if d:
                made.append(d)

        # Left: footing/cap/tie tier thicknesses (inner) + overall frame height H (outer)
        left_lane = s_left - 2.0 * txt
        tier_zs = sorted({z for t in pier.get("foundation_tiers", ()) for z in (t["bottom_elevation"], t["top_elevation"])})
        if pier.get("bedding_thickness", 0.0) >= max(0.18, 0.8 * txt) and tier_zs:
            tier_zs = [tier_zs[0] - pier["bedding_thickness"], *tier_zs]
        if len(tier_zs) >= 2:
            made.extend(_add_dim_chain(model, tier_zs, s_left, left_lane, True, txt))
            left_lane -= lane
        if top > ft + 1e-6:
            col_left = span_of(by_kind["columns"])[0] if by_kind["columns"] else s_left
            d = _add_native_dim(model, (col_left, ft), (col_left, top), (left_lane, ft), 90, txt, prefix="H ")
            if d:
                made.append(d)
            outer_left_lane = left_lane

        # Right: cap depth + vertical beam spacing chain + h1 (inner); pile length L (outer)
        right_lane = s_right + 2.0 * txt
        if frame["frame_kind"] != "none" and top > ft + 1e-6:
            z_ticks, labels = _frame_chain(pier)
            made.extend(_add_dim_chain(model, z_ticks, s_right, right_lane, True, txt, labels=labels))
            right_lane += lane
        if pier.get("piles"):
            d = _pile_length_dimension(model, pier["piles"], key, right_lane, txt)
            if d:
                made.append(d)

        # Bottom: footing widths or twin-pile diameter & clear gap
        bot_lane = s_low - 2.3 * txt
        if kind in ("stepped_spread", "pile_cap", "end_abutment"):
            seen_w = []
            for t in reversed(pier.get("foundation_tiers", ())):
                w = t["width"]
                if not any(abs(w - sw) < 1e-6 for sw in seen_w):
                    seen_w.append(w)
                    d = _add_native_dim(model, (-w / 2.0, s_low), (w / 2.0, s_low),
                                        (-w / 2.0, bot_lane), 0, txt)
                    if d:
                        made.append(d)
                    bot_lane -= lane
        elif kind == "pile_tie_beam" and pier.get("piles"):
            ys = sorted({p["y_offset"] for p in pier["piles"]})
            r = fd["pile_diameter"] / 2.0
            if len(ys) == 2:
                pts_u = [ys[0] - r, ys[0] + r, ys[1] - r, ys[1] + r]
                made.extend(_add_dim_chain(model, pts_u, s_low, bot_lane, False, txt, labels=["Φ", "", "Φ"]))

        # Concise concrete grade note cleanly outside the H dimension line
        frame_grade = (frame.get("concrete_grade") or "").strip()
        if frame_grade and top > ft + 1.5:
            made.append(model.add_mtext(f"{frame_grade}钢筋砼", dxfattribs={
                "layer": "渡槽文字", "style": _YDS_TEXT_STYLE, "char_height": txt,
                "insert": (outer_left_lane - 2.2 * txt, ft + (top - ft) * 0.50), "attachment_point": 6,
            }))

    else:  # side (2-2)
        # Top: cap longitudinal depth (and longitudinal col spacing for double bent)
        top_lane = s_high + 1.6 * txt
        if frame["frame_kind"] != "none" and frame["rows_longitudinal"] > 1:
            xs = _grid_positions(frame["rows_longitudinal"], frame["col_spacing_x"])
            made.extend(_add_dim_chain(model, xs, top, top_lane, False, txt))
            top_lane += lane
        if by_kind["cap"]:
            ca, _, cc, cd = span_of(by_kind["cap"])
            d = _add_native_dim(model, (ca, cd), (cc, cd), (ca, top_lane), 0, txt)
            if d:
                made.append(d)

        # Left: tier thicknesses (inner) + H (outer)
        left_lane = s_left - 2.0 * txt
        tier_zs = sorted({z for t in pier.get("foundation_tiers", ()) for z in (t["bottom_elevation"], t["top_elevation"])})
        if pier.get("bedding_thickness", 0.0) >= max(0.18, 0.8 * txt) and tier_zs:
            tier_zs = [tier_zs[0] - pier["bedding_thickness"], *tier_zs]
        if len(tier_zs) >= 2:
            made.extend(_add_dim_chain(model, tier_zs, s_left, left_lane, True, txt))
            left_lane -= lane
        if top > ft + 1e-6:
            col_left = span_of(by_kind["columns"])[0] if by_kind["columns"] else s_left
            d = _add_native_dim(model, (col_left, ft), (col_left, top), (left_lane, ft), 90, txt, prefix="H ")
            if d:
                made.append(d)
            outer_left_lane = left_lane

        # Right: pile length L
        right_lane = s_right + 2.0 * txt
        if pier.get("piles"):
            d = _pile_length_dimension(model, pier["piles"], key, right_lane, txt)
            if d:
                made.append(d)

        # Bottom: footing longitudinal lengths or tie-beam width & pile diameter
        bot_lane = s_low - 2.3 * txt
        if kind in ("stepped_spread", "pile_cap", "end_abutment"):
            seen_l = []
            for t in reversed(pier.get("foundation_tiers", ())):
                lg = t["length"]
                if not any(abs(lg - sl) < 1e-6 for sl in seen_l):
                    seen_l.append(lg)
                    d = _add_native_dim(model, (-lg / 2.0, s_low), (lg / 2.0, s_low),
                                        (-lg / 2.0, bot_lane), 0, txt)
                    if d:
                        made.append(d)
                    bot_lane -= lane
        elif kind == "pile_tie_beam" and pier.get("piles"):
            r = fd["pile_diameter"] / 2.0
            d = _add_native_dim(model, (-r, s_low), (r, s_low), (-r, bot_lane), 0, txt, prefix="Φ")
            if d:
                made.append(d)
            if fd.get("tie_beam_enabled"):
                bw = fd["tie_beam_width_x"]
                d2 = _add_native_dim(model, (-bw / 2.0, ft), (bw / 2.0, ft),
                                     (-bw / 2.0, bot_lane - lane), 0, txt)
                if d2:
                    made.append(d2)

        # Flow direction arrow cleanly outside the H dimension line
        if top > ft + 1.0:
            arrow_y = ft + (top - ft) * 0.62
            arrow_x = outer_left_lane - 3.6 * txt
            made.extend(_flow_arrow(model, arrow_x, arrow_y, txt, direction="right"))

    return made


def _draw_plan_view(doc, model, pier, txt):
    """Draw clean Yingdingshan foundation plan (transverse U=y horizontal, flow -V downward).

    Matches 5-3-119 (5-5/6-6), 5-3-120 (3-3), 5-3-121 (3-3):
    - Only foundation/cap/tie/piles + hatched column cross-sections + red CENTER axes + flow arrow.
    - Never clutters the plan with overhead cap beam or bearing blocks (except on column-less end bases).
    """
    frame = pier["preset"]["frame"]
    fd = pier["preset"]["foundation"]
    kind = fd["foundation_kind"]
    tiers = pier.get("foundation_tiers") or []
    piles = pier.get("piles") or []
    made = []

    u_vals, v_vals = [0.0], [0.0]

    # 1. Foundation outlines (Cyan 渡槽结构线, 100% LWPOLYLINE)
    if kind == "pile_tie_beam":
        r = fd["pile_diameter"] / 2.0
        sy = fd["pile_spacing_y"]
        if fd.get("tie_beam_enabled"):
            made.append(_tie_dumbbell_lwpolyline(
                model, sy, r, fd["tie_beam_width_x"], dxfattribs={"layer": "渡槽结构线"}
            ))
        else:
            for p in piles:
                made.append(_circle_lwpolyline(model, p["y_offset"], -p["x_offset"], r,
                                               dxfattribs={"layer": "渡槽结构线"}))
        u_vals.extend([-sy / 2.0 - r, sy / 2.0 + r])
        v_vals.extend([-r, r])
    else:
        for t in tiers:
            u0, u1 = t["offset_y"] - t["width"] / 2.0, t["offset_y"] + t["width"] / 2.0
            v0, v1 = -(t["offset_x"] + t["length"] / 2.0), -(t["offset_x"] - t["length"] / 2.0)
            made.append(_rect_lwpolyline(model, u0, v0, u1, v1, dxfattribs={"layer": "渡槽结构线"}))
            u_vals.extend([u0, u1])
            v_vals.extend([v0, v1])
        if pier.get("bedding_thickness", 0.0) > 1e-6 and fd.get("bedding_extension", 0.0) > 1e-6 and tiers:
            ext = fd["bedding_extension"]
            b0 = tiers[0]
            u0, u1 = b0["offset_y"] - b0["width"] / 2.0 - ext, b0["offset_y"] + b0["width"] / 2.0 + ext
            v0, v1 = -(b0["offset_x"] + b0["length"] / 2.0 + ext), -(b0["offset_x"] - b0["length"] / 2.0 - ext)
            made.append(_rect_lwpolyline(model, u0, v0, u1, v1,
                                         dxfattribs={"layer": "渡槽虚线"}))
            u_vals.extend([u0, u1])
            v_vals.extend([v0, v1])
        # Piles beneath pile cap -> Cyan HIDDEN circular LWPOLYLINE (matches 5-3-120 3-3)
        for p in piles:
            r = p["diameter"] / 2.0
            made.append(_circle_lwpolyline(
                model, p["y_offset"], -p["x_offset"], r,
                dxfattribs={"layer": "渡槽结构线", "linetype": "HIDDEN", "ltscale": 6.0},
            ))
            u_vals.extend([p["y_offset"] - r, p["y_offset"] + r])
            v_vals.extend([-p["x_offset"] - r, -p["x_offset"] + r])

    # 2. Column cross-sections with AR-CONC concrete hatch (or bearing pads on end abutment)
    col_u_edges, col_v_edges = [], []
    if frame["frame_kind"] != "none":
        cw, cd = frame["col_width_y"], frame["col_depth_x"]
        xs = _grid_positions(frame["rows_longitudinal"], frame["col_spacing_x"])
        ys = _grid_positions(frame["cols_transverse"], frame["col_spacing_y"])
        for x in xs:
            for y in ys:
                u0, u1 = y - cw / 2.0, y + cw / 2.0
                v0, v1 = -(x + cd / 2.0), -(x - cd / 2.0)
                made.append(_rect_lwpolyline(model, u0, v0, u1, v1, dxfattribs={"layer": "渡槽结构线"}))
                made.append(_concrete_hatch(model, u0, v0, u1, v1))
                col_u_edges.extend([u0, u1])
                col_v_edges.extend([v0, v1])
    else:
        for part in pier["contours"]["plan"]:
            if part["kind"] == "bearing":
                pts = [(y, -x) for x, y in part["points"]]
                made.append(model.add_lwpolyline(pts, close=True, dxfattribs={"layer": "渡槽结构线"}))

    u_min, u_max = min(u_vals), max(u_vals)
    v_min, v_max = min(v_vals), max(v_vals)

    # 3. Red CENTER crosshairs (渡槽中心线, Color 1)
    ext_c = max(0.28, txt * 1.3)
    cl_us = {0.0}
    cl_vs = {0.0}
    if frame["frame_kind"] != "none":
        cl_us.update(_grid_positions(frame["cols_transverse"], frame["col_spacing_y"]))
        cl_vs.update(-x for x in _grid_positions(frame["rows_longitudinal"], frame["col_spacing_x"]))
    for p in piles:
        cl_us.add(p["y_offset"])
        cl_vs.add(-p["x_offset"])
    for u in sorted(cl_us):
        made.append(model.add_lwpolyline([(u, v_min - ext_c), (u, v_max + ext_c)],
                                         close=False, dxfattribs={"layer": "渡槽中心线"}))
    for v in sorted(cl_vs):
        made.append(model.add_lwpolyline([(u_min - ext_c, v), (u_max + ext_c, v)],
                                         close=False, dxfattribs={"layer": "渡槽中心线"}))

    # 4. Complete CAD native dimension chains (渡槽标注, YDS_DIM, green)
    lane = 2.5 * txt
    # Bottom (transverse breakdown + tier total widths)
    bot_lane = v_min - 1.8 * txt
    if kind == "pile_tie_beam":
        if fd.get("tie_beam_enabled"):
            r = fd["pile_diameter"] / 2.0
            hb = fd["tie_beam_width_x"] / 2.0
            dc = math.sqrt(max(0.0, r * r - hb * hb))
            clear_l = fd["pile_spacing_y"] - 2.0 * dc
            d = _add_native_dim(model, (-clear_l / 2.0, -hb), (clear_l / 2.0, -hb),
                                (-clear_l / 2.0, bot_lane), 0, txt)
            if d:
                made.append(d)
            bot_lane -= lane
        u_chain = sorted({u_min, u_max, *col_u_edges})
        made.extend(_add_dim_chain(model, u_chain, v_min, bot_lane, False, txt))
    else:
        u_chain = sorted({u_min, u_max, *col_u_edges})
        if len(u_chain) > 2:
            made.extend(_add_dim_chain(model, u_chain, v_min, bot_lane, False, txt))
            bot_lane -= lane
        seen_w = []
        for t in reversed(tiers):
            w = t["width"]
            if not any(abs(w - sw) < 1e-6 for sw in seen_w):
                seen_w.append(w)
                d = _add_native_dim(model, (-w / 2.0, v_min), (w / 2.0, v_min),
                                    (-w / 2.0, bot_lane), 0, txt)
                if d:
                    made.append(d)
                bot_lane -= lane

    # Left (longitudinal breakdown + tier total lengths)
    left_lane = u_min - 2.0 * txt
    v_chain = sorted({v_min, v_max, *col_v_edges})
    if len(v_chain) > 2:
        made.extend(_add_dim_chain(model, v_chain, u_min, left_lane, True, txt))
        left_lane -= lane
    if kind != "pile_tie_beam":
        seen_l = []
        for t in reversed(tiers):
            lg = t["length"]
            if not any(abs(lg - sl) < 1e-6 for sl in seen_l):
                seen_l.append(lg)
                d = _add_native_dim(model, (u_min, -lg / 2.0), (u_min, lg / 2.0),
                                    (left_lane, -lg / 2.0), 90, txt)
                if d:
                    made.append(d)
                left_lane -= lane

    # Top & Right: pile center grid (for pile_cap) or tie width & pile radius (for pile_tie_beam)
    top_lane = v_max + 1.8 * txt
    if kind == "pile_cap" and piles:
        p_us = sorted({u_min, u_max, *(p["y_offset"] for p in piles)})
        made.extend(_add_dim_chain(model, p_us, v_max, top_lane, False, txt))
        top_lane += lane
        p_vs = sorted({v_min, v_max, *(-p["x_offset"] for p in piles)})
        made.extend(_add_dim_chain(model, p_vs, u_max, u_max + 2.0 * txt, True, txt))
        # Radius label cleanly outside top-right pile circle (matches 5-3-120 R50 style)
        pr = piles[0]["diameter"] / 2.0
        pu = max(p["y_offset"] for p in piles)
        pv = max(-p["x_offset"] for p in piles)
        d_rad = model.add_radius_dim(
            center=(pu, pv), radius=pr, angle=35, dimstyle=_YDS_DIM_STYLE,
            override={**_dim_override(txt, fixed_ext=False), "dimtix": 0, "dimtoh": 1, "dimtofl": 1},
            dxfattribs={"layer": "渡槽标注"},
        )
        d_rad.set_location((pu + pr + 1.8 * txt, pv + pr + 1.2 * txt))
        d_rad.render()
        made.append(d_rad.dimension)
    elif kind == "pile_tie_beam" and piles:
        if fd.get("tie_beam_enabled"):
            hb = fd["tie_beam_width_x"] / 2.0
            d = _add_native_dim(model, (u_max, -hb), (u_max, hb), (u_max + 2.0 * txt, -hb), 90, txt)
            if d:
                made.append(d)
        pr = fd["pile_diameter"] / 2.0
        pu = max(p["y_offset"] for p in piles)
        d_rad = model.add_radius_dim(
            center=(pu, 0.0), radius=pr, angle=45, dimstyle=_YDS_DIM_STYLE,
            override={**_dim_override(txt, fixed_ext=False), "dimtix": 0, "dimtoh": 1, "dimtofl": 1},
            dxfattribs={"layer": "渡槽标注"},
        )
        d_rad.set_location((pu + pr + 1.6 * txt, pr + 1.2 * txt))
        d_rad.render()
        made.append(d_rad.dimension)

    # 5. Flow direction arrow above plan (matching 5-3-120/121 3-3)
    made.extend(_flow_arrow(model, 0.0, top_lane + 1.5 * txt, txt, direction="down"))
    return made


def _view_captions(pier):
    kind = pier["preset"]["frame"]["frame_kind"]
    fkind = pier["foundation_kind"]
    if kind == "none":
        return (("front", "端部基础横槽向立面图 / 1-1剖面"),
                ("side", "端部基础顺槽向侧面图 / 2-2剖面"),
                ("plan", "端部基础俯视图 / 3-3剖面"))
    prefix = "双排架" if kind == "double" else "单排架"
    plan_sec = "3-3剖面" if fkind in ("pile_cap", "pile_tie_beam") else "5-5剖面"
    return (("front", f"{prefix}横槽向结构图 / 1-1剖面"),
            ("side", f"{prefix}顺槽向结构图 / 2-2剖面"),
            ("plan", f"{prefix}基础俯视图 / {plan_sec}"))


def _text_box(text):
    from ezdxf import bbox
    from shapely.geometry import box

    extent = bbox.extents([text])
    return box(extent.extmin.x, extent.extmin.y, extent.extmax.x, extent.extmax.y)


def _dimension_label(dim):
    from ezdxf.entities import get_font_name
    from ezdxf.fonts import fonts

    text = dim.get_geometry_block().query("MTEXT")[0]
    label = text.plain_text()
    if " " in label:
        # Zero-width MTEXT means unbounded in CAD. Specify the measured single
        # line explicitly so the native block and preview also agree at spaces.
        font = fonts.make_font(get_font_name(text), text.dxf.char_height)
        text.dxf.width = font.text_width(label) + .01 * text.dxf.char_height
    text.set_bg_color("canvas", scale=1.08)
    return text


def _label_offsets(outward, txt):
    """Try nearest paper offsets first, favouring the outside of the view."""
    tangent = (0., 1.) if outward[0] else (1., 0.)
    for step in range(1, 17):
        # Enumerate a square ring. At equal distance prefer moving directly
        # away from the object or sliding along the current dimension line.
        positions = {(n, t) for n in range(-step, step + 1) for t in (-step, step)}
        positions.update((n, t) for n in (-step, step) for t in range(-step, step + 1))
        for normal, along in sorted(positions, key=lambda p: (p[0]**2 + p[1]**2, -p[0], p[1])):
            dx = (normal * outward[0] + along * tangent[0]) * txt
            dy = (normal * outward[1] + along * tangent[1]) * txt
            yield dx, dy


def _place_view_notes(members, ink, tolerance, txt):
    """Move material labels and flow symbols as units, clear of site and dimension lines."""
    from shapely.affinity import translate
    from shapely.strtree import STRtree
    from .aqueduct_annotation_geometry import annotation_box, annotation_strokes

    fixed = {e: list(annotation_strokes(e, tolerance)) for e in members
             if e.dxftype() not in ("MTEXT", "DIMENSION")}
    notes = []
    dimension_lines = [g for lines in ink.values() for g in lines]
    for index, note in enumerate(members):
        if note.dxftype() != "MTEXT":
            continue
        arrow = members[index-1] if note.plain_text() == "槽水流向" and index else None
        box = annotation_box(note)
        group = [box, *fixed.get(arrow, [])]
        other = STRtree(notes + dimension_lines + [g for e, lines in fixed.items() if e is not arrow for g in lines])
        if any(len(other.query(g, predicate="intersects")) for g in group):
            outward = (0., 1.) if note.dxf.attachment_point == 8 else (-1., 0.)
            for dx, dy in _label_offsets(outward, txt):
                moved = [translate(g, dx, dy) for g in group]
                if any(len(other.query(g, predicate="intersects")) for g in moved):
                    continue
                note.translate(dx, dy, 0.)
                box = moved[0]
                if arrow is not None:
                    arrow.translate(dx, dy, 0.)
                    fixed[arrow] = moved[1:]
                break
            else:
                raise ValueError(f"图注 {note.plain_text()} 无法避开地形和尺寸线。")
        notes.append(box)
    return [g for lines in fixed.values() for g in lines], notes


def _space_dimension_text(members, txt):
    """Lay out editable labels against the strokes of the complete view."""
    from shapely.affinity import translate
    from shapely.strtree import STRtree
    from .aqueduct_annotation_geometry import annotation_box, annotation_strokes

    dims = [e for e in members if e.dxftype() == "DIMENSION"]
    # The radius label and its sloping pointer move together. Reserve them
    # before fitting linear labels on the surrounding orthogonal chains.
    dims.sort(key=lambda e: e.dimtype != 4)
    tolerance = txt / 250.
    ink = {}
    for dim in dims:
        ink[dim] = [g for e in dim.get_geometry_block() for g in annotation_strokes(e, tolerance)]
    fixed, notes = _place_view_notes(members, ink, tolerance, txt)

    for dim in dims:
        # Include pending dimensions too: moving a label cannot erase its
        # neighbour's arrowheads, extension lines or dimension line.
        others = STRtree(fixed + notes + [g for d, shapes in ink.items() if d is not dim for g in shapes])
        text = _dimension_label(dim)
        bounds = annotation_box(text)
        if len(others.query(bounds, predicate="intersects")) or any(bounds.intersects(g) for g in ink[dim]):
            start = text.dxf.insert.vec2
            native_start = dim.dxf.text_midpoint.vec2
            labels = STRtree(notes)
            if dim.dimtype == 4:
                outward = (0., 1.)
            elif dim.dxf.angle == 90:
                outward = (1. if dim.dxf.defpoint.x > dim.dxf.defpoint2.x else -1., 0.)
            else:
                outward = (0., 1. if dim.dxf.defpoint.y > dim.dxf.defpoint2.y else -1.)
            for dx, dy in _label_offsets(outward, txt):
                target = translate(bounds, dx, dy)
                if len(others.query(target, predicate="intersects")):
                    continue
                override = dim.override()
                if dim.dimtype == 4:
                    override.set_location((native_start.x + dx, native_start.y + dy))
                else:
                    vertical = dim.dxf.angle == 90
                    axis = 1 if vertical else 0
                    extent = target.bounds
                    # A shift along a long dimension can keep its label on the
                    # same line. Give every off-line or narrow label a leader.
                    inner = sorted((dim.dxf.defpoint2[axis], dim.dxf.defpoint3[axis]))
                    same_lane = abs((dx, dy)[1-axis]) < 1e-8
                    fits = extent[axis] >= inner[0] and extent[axis+2] <= inner[1]
                    override.set_location((start.x + dx, start.y + dy), leader=not (same_lane and fits))
                previous = dim.dxf.geometry
                override.render()
                dim.doc.blocks.delete_block(previous, safe=False)
                candidate = annotation_box(_dimension_label(dim))
                strokes = [g for e in dim.get_geometry_block() for g in annotation_strokes(e, tolerance)]
                if (len(others.query(candidate, predicate="intersects"))
                        or any(candidate.intersects(g) for g in strokes)
                        or any(len(labels.query(g, predicate="intersects")) for g in strokes)):
                    continue
                bounds = candidate
                ink[dim] = strokes
                break
            else:
                raise ValueError(f"尺寸 {dim.dxf.text} 无法在本图中避开界线、箭头和结构线。")
        notes.append(bounds)


def _build_detail_views(doc, model, pier, keys, ratio, width_mm, height_mm):
    from .workbench_drawings import _section_entity_bounds

    message = f'{pier["label"]}的{"基础俯视图" if keys == ("plan",) else "结构立面图"}在当前分栏放不下 2.5 mm 标注。请选更大图幅或缩短材料文字。'
    for _ in range(12):
        built = {}
        for key in keys:
            txt = .0025 * ratio
            made = (_draw_plan_view(doc, model, pier, txt) if key == "plan"
                    else _draw_elevation_view(doc, model, pier, key, txt))
            for e in made:
                if e.dxftype() == "MTEXT":
                    x0, y0, x1, y1 = _text_box(e).bounds
                    if (x1-x0)*1000 > width_mm*ratio or (y1-y0)*1000 > height_mm*ratio:
                        raise ValueError(message)
            _space_dimension_text(made, txt)
            built[key] = (made, _section_entity_bounds(made), ratio)
        bounds = [b for _, b, _ in built.values()]
        needed = max(max(b[2]-b[0] for b in bounds) * 1000 / width_mm,
                     (max(b[3] for b in bounds)-min(b[1] for b in bounds)) * 1000 / height_mm)
        if needed <= ratio + 1e-7:
            return built
        for made, _, _ in built.values():
            for element in made:
                block = element.dxf.geometry if element.dxftype() == "DIMENSION" else None
                model.delete_entity(element)
                if block:
                    doc.blocks.delete_block(block, safe=False)
        ratio = _snap_scale(needed)
    # Widening the scale cannot fit an arbitrarily long stack of constant-paper-size labels.
    raise ValueError(message)


def _pit_crests(parts):
    ends = [pt for p in parts if p["kind"] == "excavation" for pt in (p["points"][0], p["points"][-1])]
    return min(ends, key=lambda p: (p[0], -p[1])), max(ends, key=lambda p: (p[0], p[1]))


def _crest_text(side, x, z):
    return f"{side}坡顶  距墩心 {x:+.3f} m\n高程 {z:.3f} m"


def _pit_crest_callout(model, side, crest, txt, obstacles, site_bounds):
    """Place both lines at paper height beside their surveyed crest, with a clear landing."""
    from ezdxf.entities import get_font_name
    from ezdxf.fonts.fonts import make_font
    from shapely.geometry import LineString, Point, box

    x, z = crest
    label = model.add_mtext(_crest_text(side, x, z), dxfattribs={
        "layer": "渡槽文字", "style": _YDS_TEXT_STYLE, "char_height": txt, "attachment_point": 7,
    })
    # With an implicit width the DXF renderer and its bounding-box tool can
    # wrap these words differently. Keep exactly the two surveyed field rows.
    font = make_font(get_font_name(label), txt, 1.)
    label.dxf.width = max(font.text_width(row) for row in label.plain_text().splitlines())+.15*txt
    min_x, min_z, max_x, max_z = _text_box(label).bounds
    width, height = max_x-min_x, max_z-min_z
    left, _, right, top = site_bounds
    inward = 1 if side == "左" else -1
    clear_of_tip = obstacles.difference(Point(crest).buffer(.05*txt))
    choices = []
    for rise in (1.8, 3.5, 5.5, 8., 12., max(16., (top-z)/txt+3.)):
        for sign in (inward, -inward):
            for run in (1.4, 0.35, 3.):
                elbow = (x+sign*run*txt, z+rise*txt)
                landing = (elbow[0]+sign*2.*txt, elbow[1])
                label_left = elbow[0] if sign > 0 else elbow[0]-width
                label_base = elbow[1]+.4*txt
                bounds = box(label_left, label_base, label_left+width, label_base+height)
                leader = LineString([crest, elbow, landing])
                if bounds.buffer(.18*txt).intersects(obstacles):
                    continue
                # Only the tip may meet the slope/terrain at their measured intersection.
                if leader.intersects(clear_of_tip):
                    continue
                extra_width = max(0., left-bounds.bounds[0])+max(0., bounds.bounds[2]-right)
                cost = leader.length + extra_width + max(0., bounds.bounds[3]-top)*.25
                choices.append((cost, (label_left-min_x, label_base-min_z), (elbow, landing)))
    if not choices:
        raise ValueError(f"{side}坡顶标注无法避开地形及结构轮廓")
    _, insert, (elbow, landing) = min(choices, key=lambda item: item[0])
    label.dxf.insert = insert
    leader = model.add_lwpolyline([crest, elbow, landing], dxfattribs={"layer": "渡槽标注"})
    return leader, label


def _build_full_pit(model, pier, key, width_mm, height_mm):
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    from .workbench_drawings import _section_entity_bounds

    parts = pier["contours"][key]
    left, right = _pit_crests(parts)
    pad = max(1., (right[0]-left[0])*.04)
    geometry = []
    for part in parts:
        kind = part["kind"]
        if kind in _SOLID_KINDS or kind == "excavation":
            paths = [part["points"]]
        elif kind in _SITE_KINDS:
            paths = _clip_polyline_x(part["points"], left[0]-pad, right[0]+pad)
        else:
            continue
        for points in paths:
            geometry.append(model.add_lwpolyline(points, close=part["closed"], dxfattribs={"layer": _KIND_TO_LAYER[kind]}))
    site_bounds = _section_entity_bounds(geometry)
    x0, z0, x1, z1 = site_bounds
    lines = unary_union([_pit_polyline(e) for e in geometry])
    at_axis = lines.intersection(LineString([(0.,z0-1.),(0.,z1+1.)]))
    axis_top = at_axis.bounds[3] if not at_axis.is_empty else z1
    ratio = _snap_scale(max(25., (x1-x0)*1000/width_mm, (z1-z0)*1000/height_mm))
    for _ in range(12):
        txt = .0025*ratio
        axis_base = z0-1.6*txt
        axis = model.add_lwpolyline([(0., axis_base), (0., axis_top+1.6*txt)],
                                    dxfattribs={"layer": "渡槽中心线", "ltscale": 3.})
        center = model.add_mtext("墩中心", dxfattribs={"layer": "渡槽文字", "style": _YDS_TEXT_STYLE,
                                "char_height": txt, "insert": (0.,axis_base-.4*txt), "attachment_point": 2})
        annotations = [axis, center]
        obstacles = unary_union([lines, _pit_polyline(axis), _text_box(center)])
        for side, crest in (("左", left), ("右", right)):
            leader, label = _pit_crest_callout(model, side, crest, txt, obstacles, site_bounds)
            annotations.extend((leader, label))
            obstacles = unary_union([obstacles, _pit_polyline(leader), _text_box(label)])
        members = geometry + annotations
        bounds = _section_entity_bounds(members)
        needed = max((bounds[2]-bounds[0])*1000/width_mm, (bounds[3]-bounds[1])*1000/height_mm)
        if needed <= ratio + 1e-7:
            return members, bounds, ratio
        for entity in annotations:
            model.delete_entity(entity)
        ratio = _snap_scale(needed)
    raise ValueError(f'{pier["label"]}的基坑全断面放不下 2.5 mm 坡顶标注，请选更大图幅。')


def _pit_polyline(entity):
    from shapely.geometry import LineString

    points = entity.get_points("xy")
    return LineString([*points, points[0]] if entity.closed else points)


def _audit_full_pit_annotations(members, pier, key, shift, viewport):
    """Read the saved view entities and compare the callout tips and outlines to the source section."""
    from shapely.geometry import LineString, Point, box
    from shapely.ops import unary_union

    name = f'{pier["label"]} {"横槽向" if key == "front" else "顺槽向"}基坑全断面'
    parts = pier["contours"][key]
    visible = box(*viewport.get_modelspace_limits()).buffer(1e-7)
    labels = [e for e in members if e.dxftype() == "MTEXT"]
    polylines = [e for e in members if e.dxftype() == "LWPOLYLINE"]
    axes = [e for e in polylines if e.dxf.layer == "渡槽中心线"]
    leaders = [e for e in polylines if e.dxf.layer == "渡槽标注"]
    if len(labels) != 3 or len(axes) != 1 or len(leaders) != 2:
        raise ValueError(f"{name}缺少墩中心标识或两侧坡顶引注")
    axis = axes[0]
    ends = axis.get_points("xy")
    if (len(ends) != 2 or axis.closed or any(abs(x-shift)>1e-7 for x,_ in ends)
            or max(z for _,z in ends) <= min(z for _,z in ends)
            or axis.dxf.color not in (1, 256) or axis.dxf.linetype.upper() not in ("BYLAYER", "CENTER")):
        raise ValueError(f"{name}中心轴偏离墩心或线型不符")
    centers = [e for e in labels if e.plain_text() == "墩中心"]
    if (len(centers) != 1 or abs(centers[0].dxf.insert.x-shift)>1e-7
            or _text_box(centers[0]).bounds[3] >= min(z for _,z in ends)):
        raise ValueError(f"{name}墩中心文字位置不符")
    solids = [e for e in polylines if e.dxf.layer == "渡槽结构线"]
    site = unary_union([_pit_polyline(e) for e in polylines if e not in axes and e not in leaders])
    _, bottom, _, top = site.bounds
    crossed = site.intersection(LineString([(shift,bottom-1.),(shift,top+1.)]))
    if not crossed.is_empty and not _pit_polyline(axis).buffer(1e-7).covers(crossed):
        raise ValueError(f"{name}墩中心轴未贯通结构与地形")
    unmatched = solids.copy()
    counts = defaultdict(int)
    for part in (p for p in parts if p["kind"] in _SOLID_KINDS):
        path = [(x+shift,z) for x,z in part["points"]]
        expected = LineString(path + [path[0]] if part["closed"] else path)
        match = next((e for e in unmatched if bool(e.closed) == bool(part["closed"])
                      and _pit_polyline(e).equals_exact(expected, 1e-7)), None)
        if match is None:
            raise ValueError(f'{name}缺少对应投影的 {part["kind"]} 轮廓')
        unmatched.remove(match)
        counts[part["kind"]] += 1
    if unmatched:
        raise ValueError(f"{name}出现额外的结构轮廓")

    lines = unary_union([_pit_polyline(e) for e in polylines])
    bounds = [_text_box(e) for e in labels]
    if not visible.covers(lines) or not all(visible.covers(b) for b in bounds):
        raise ValueError(f"{name}的坡线、结构或文字超出视口")
    factor = viewport.dxf.height/viewport.dxf.view_height
    heights = [e.dxf.char_height*factor for e in labels]
    if any(e.dxf.layer != "渡槽文字" or e.dxf.style != _YDS_TEXT_STYLE for e in labels) or min(heights)<2.5-1e-7:
        raise ValueError(f"{name}坡顶或轴线标识的字高或样式不符")
    for i, b in enumerate(bounds):
        if b.intersects(lines) or any(b.intersects(other) for other in bounds[:i]):
            raise ValueError(f"{name}文字与线条或其他文字相交")
    crests = []
    for side, (x,z) in zip(("左", "右"), _pit_crests(parts)):
        texts = [e for e in labels if e.plain_text() == _crest_text(side,x,z)]
        attached = [e for e in leaders if math.dist(e.get_points("xy")[0], (x+shift,z)) < 1e-7]
        if len(texts) != 1 or len(attached) != 1:
            raise ValueError(f"{name}{side}坡顶引线起点或距离、高程有误")
        label = texts[0]
        label_box = _text_box(label)
        txt = label.dxf.char_height
        if label.dxf.width <= 0 or label_box.bounds[3]-label_box.bounds[1] > 3.5*txt:
            raise ValueError(f"{name}{side}坡顶注记的距离或高程发生额外折行")
        leader = _pit_polyline(attached[0])
        if Point(leader.coords[-1]).distance(label_box) > .6*txt:
            raise ValueError(f"{name}{side}坡顶引线与对应的文字脱离")
        other_lines = unary_union([_pit_polyline(e) for e in polylines if e is not attached[0]])
        if leader.intersects(other_lines.difference(Point(x+shift,z).buffer(.05*txt))):
            raise ValueError(f"{name}{side}坡顶引线与其他线条相交")
        crests.append({"side": side, "signed_offset_m": x, "elevation_m": z})
    return {"center_axis_count": 1, "crest_callout_count": len(crests), "crests": crests,
            "column_outline_count": counts["columns"], "cap_outline_count": counts["cap"],
            "minimum_text_height_mm": min(heights)}


def detail_sheets(doc, model, payload, x, pw, ph, viewports):
    from .workbench_drawings import (
        _create_sheet, _paper_cell, _section_entity_bounds,
        _tag, _translate_section_members, _view_tag,
    )
    ensure_yds_standards(doc)
    views = []
    cw, ch = (pw - 30) / 3.0, ph - 44.0

    for index, pier in enumerate(payload.get("aqueduct_substructure_piers", ()), 1):
        title = f'{pier["name"]}  {pier["label"]}  K{pier["station"]:.3f}  {pier["preset"]["name"]}'
        layout = _create_sheet(
            doc, f"下部结构{index:03d}", pw, ph, title, {**payload, "_concise_drawing": True},
            text_style=_YDS_TEXT_STYLE, text_layer="渡槽文字", frame_layer="图框",
        )
        captions = dict(_view_captions(pier))

        # Compute one shared standard CAD scale for front & side elevations so they align in height
        elev_req = 25.0
        for ek in ("front", "side"):
            sl, slo, sr, shi = _solid_bounds(pier["contours"][ek])
            est_w = max((sr - sl) * 1.55, (sr - sl) + 4.8)
            est_h = (shi - slo) + 3.4
            elev_req = max(elev_req, est_w * 1000.0 / (cw - 14.0), est_h * 1000.0 / (ch - 30.0))
        elev_ratio = _snap_scale(elev_req)

        # Compute optimal scale for foundation plan (target crisp 1:50 ~ 1:75 matching 5-3-119~121)
        pl, plo, pr, phi = _solid_bounds(pier["contours"]["plan"])
        plan_w = max(phi - plo, 1.5) * 1.38 + 1.6
        plan_h = max(pr - pl, 1.5) * 1.48 + 2.0
        plan_ratio = _snap_scale(max(25.0, plan_w * 1000.0 / (cw - 12.0), plan_h * 1000.0 / (ch - 30.0)))

        built = _build_detail_views(doc, model, pier, ("front", "side"), elev_ratio, cw-12., ch-45.)
        built.update(_build_detail_views(doc, model, pier, ("plan",), plan_ratio, cw-12., ch-45.))
        clipped = [k for k in ("front", "side") if _local_site_limits(pier["contours"][k])[2]]
        pit_name = f"基坑全断面{index:03d}"
        if clipped:
            pit_layout = _create_sheet(doc, pit_name, pw, ph, title + "  基坑全断面", {**payload, "_concise_drawing": True},
                                       text_style=_YDS_TEXT_STYLE, text_layer="渡槽文字", frame_layer="图框")
            pit_width = (pw-30.) / len(clipped)
            for k in clipped:
                built["pit_" + k] = _build_full_pit(model, pier, k, pit_width-14., ch-40.)

        # Align front & side vertical viewport centers so elevations line up horizontally
        elev_y0 = min(built["front"][1][1], built["side"][1][1])
        elev_y1 = max(built["front"][1][3], built["side"][1][3])
        elev_cy = (elev_y0 + elev_y1) / 2.0

        for col, key in enumerate(built):
            made, bounds, ratio = built[key]
            ident = f'{pier["asset_id"]}:{pier["pier_id"]}:{key}'
            clearance = pw * ratio / 1000.0 + 10.0
            shift = x + clearance - bounds[0]
            _translate_section_members(made, shift, 0.0)
            for entity in made:
                _view_tag(_tag(entity, ident), ident)
            bounds = _section_entity_bounds(made)
            x = bounds[2] + clearance
            view = {
                "view_id": ident, "section_id": ident, "asset_id": pier["asset_id"],
                "station": pier["station"], "scale": ratio, "bounds": bounds,
                "model_offset": [shift, 0.0], "geometry_origin": ("aqueduct_excavation_2.0" if key.startswith("pit_") else "aqueduct_substructure_2.0"),
                "projection": key,
            }
            views.append(view)
            if key.startswith("pit_"):
                direction = "横槽向" if key == "pit_front" else "顺槽向"
                _paper_cell(pit_layout, view, (15.+(col-3)*pit_width, 20., pit_width, ch),
                            (f"{direction}基坑全断面  1:{ratio:g}", []), ratio, viewports,
                            text_style=_YDS_TEXT_STYLE, text_layer="渡槽文字", underline=True)
                continue
            notes = []
            if key == "front":
                notes = [f'排架顶 {pier["frame_top_elevation"]:.3f}   基础顶 {pier["foundation_top_elevation"]:.3f}']
            elif key == "side":
                notes = [f'基底 {pier["foundation_bottom_elevation"]:.3f}']
                if pier["piles"]:
                    notes[0] += f'   桩底 {pier["piles"][0]["bottom_elevation"]:.3f}'
            elif key == "plan":
                fgrade = pier["preset"]["foundation"].get("concrete_grade_cap") or pier["preset"]["foundation"].get("concrete_grade") or ""
                bgrade = pier["preset"]["foundation"].get("bedding_grade") or ""
                parts_note = []
                if fgrade:
                    parts_note.append(f"基础 {fgrade}")
                if pier.get("bedding_thickness", 0.0) > 0:
                    parts_note.append(f"垫层 {bgrade} {pier['bedding_thickness']*100:g}cm".strip())
                if pier["piles"]:
                    p0 = pier["piles"][0]
                    parts_note.append(f"{len(pier['piles'])}×Φ{p0['diameter']:g}m L={p0['length_m']:g}m")
                if parts_note:
                    notes = ["   ".join(parts_note)]
            if key in clipped:
                notes.append(f"完整坡顶见 {pit_name}")
            tile_center = ((bounds[0] + bounds[2]) / 2.0, elev_cy) if key in ("front", "side") else None
            _paper_cell(
                layout, view, (15.0 + col * cw, 20.0, cw, ch),
                (f"{captions[key]}  1:{ratio:g}", notes), ratio, viewports,
                tile=tile_center, reserved_caption_h=30 if key in ("front", "side") else 0,
                text_style=_YDS_TEXT_STYLE, text_layer="渡槽文字", underline=True,
            )
    return views, x


def audit_substructure_dxf(saved, payload, detail_views, viewports):
    """Verify actual saved native dimensions, paper sizes and full pit geometry."""
    piers = payload.get("aqueduct_substructure_piers", ())
    if not piers:
        return {}
    from ezdxf.render.hatching import hatch_entity
    from shapely.geometry import LineString, box
    from .aqueduct_annotation_geometry import PrintedTextClearance, dimension_clearance, verify_pile_length_reference

    views = {v["view_id"]: v for v in detail_views if v.get("geometry_origin") in
             ("aqueduct_substructure_2.0", "aqueduct_excavation_2.0")}
    vp_by_id = {v["view_id"]: saved.entitydb[v["handle"]] for v in viewports if v["view_id"] in views}
    groups = defaultdict(list)
    for e in saved.modelspace():
        if e.has_xdata("QX_DRAWING_VIEW"):
            ident = e.get_xdata("QX_DRAWING_VIEW")[0].value
            if ident in views:
                groups[ident].append(e)
    if any(len(layout.query("LINE")) for layout in saved.layouts):
        raise ValueError("渡槽成品图模型或图纸空间有 LINE 实体")
    for name, (aci, linetype) in _YDS_LAYERS.items():
        if name.startswith("渡槽") or name == "图框":
            layer = saved.layers.get(name)
            if layer.color != aci or layer.dxf.linetype.upper() != linetype.upper():
                raise ValueError(f"渡槽出图图层样式不符：{name}")
    heights = []
    pit_count = hatch_count = chain_count = hidden_pile_count = 0
    pit_annotations = {}
    printed = PrintedTextClearance(saved)
    clearance = {"checked_dimensions": 0, "checked_strokes": 0, "checked_texts": 0,
                 "collision_count": 0}
    pile_references = 0
    for pier in piers:
        prefix = f'{pier["asset_id"]}:{pier["pier_id"]}:'
        elevation_transforms = []
        frame = pier["preset"]["frame"]
        for key in ("front", "side", "plan"):
            ident = prefix + key
            if ident not in vp_by_id or not groups[ident]:
                raise ValueError(f"{ident} 缺少视口或图形")
            vp = vp_by_id[ident]
            scale = 1000 * vp.dxf.view_height / vp.dxf.height
            visible = box(*vp.get_modelspace_limits()).buffer(1e-7)
            if not visible.covers(box(*views[ident]["bounds"])):
                raise ValueError(f"{ident} 视口裁切了逐墩详图")
            if key != "plan":
                elevation_transforms.append((scale, vp.dxf.center.y - vp.dxf.view_center_point.y*1000/scale))

            members = groups[ident]
            dims = [e for e in members if e.dxftype() == "DIMENSION"]
            if not dims:
                raise ValueError(f"{ident} 缺少原生标注")
            counts, collisions = dimension_clearance(members, scale)
            if collisions:
                handle, label, part, other_handle = collisions[0]
                raise ValueError(f"{ident} 文字 {label}（{handle}）与{part}（{other_handle}）相交")
            for name, count in counts.items():
                clearance[name] += count
            printed.check_view(ident, members, scale)
            for dim in dims:
                if dim.dxf.dimstyle != _YDS_DIM_STYLE or dim.dxf.layer != "渡槽标注":
                    raise ValueError(f"{ident} 标注样式或图层不符")
                block = dim.get_geometry_block()
                labels = block.query("MTEXT") if block else []
                if len(labels) != 1 or labels[0].dxf.style != _YDS_TEXT_STYLE:
                    raise ValueError(f"{ident} 缺少仿宋原生标注文字")
                if dim.override().get("dimtfill") != 1 or labels[0].dxf.bg_fill != 3 or not (
                        1.0 <= labels[0].dxf.box_fill_scale <= 1.1):
                    raise ValueError(f"{ident} 尺寸文字缺少随底色变化的紧凑遮罩")
                heights.append(labels[0].dxf.char_height * 1000 / scale)
            if key != "plan" and pier["piles"]:
                verify_pile_length_reference(dims, pier, key, views[ident]["model_offset"][0])
                pile_references += 1
            if key == "front" and frame["frame_kind"] != "none" and pier["frame_height_m"] > 1e-6:
                levels, prefixes = _frame_chain(pier)
                for low, high, label in zip(levels, levels[1:], prefixes):
                    if high-low <= 1e-5:
                        continue
                    if not any(d.dimtype == 0 and abs(d.dxf.angle-90) < 1e-8 and
                               abs(d.dxf.defpoint2.y-low) < 1e-6 and abs(d.dxf.defpoint3.y-high) < 1e-6 and
                               d.dxf.text == label + "<>" for d in dims):
                        raise ValueError(f"{ident} 横梁尺寸链缺少 {low:.3f}～{high:.3f}")
                    chain_count += 1
            if key == "plan":
                hatches = [e for e in members if e.dxftype() == "HATCH"]
                expected = frame["cols_transverse"] * frame["rows_longitudinal"] if frame["frame_kind"] != "none" else 0
                if len(hatches) != expected or any(h.dxf.pattern_name != "AR-CONC" or
                        h.dxf.layer != "渡槽标注" or h.dxf.color not in (3, 256) for h in hatches):
                    raise ValueError(f"{ident} 柱断面填充数量、图案或颜色不符")
                for hatch in hatches:
                    if not any(a.distance(b) > 1e-7 for a,b in hatch_entity(hatch, jiggle_origin=False)):
                        raise ValueError(f"{ident} 柱断面内没有可见的混凝土填充笔画")
                hatch_count += len(hatches)
                if pier["foundation_kind"] == "pile_cap":
                    circles = [e for e in members if e.dxftype() == "LWPOLYLINE" and e.dxf.linetype == "HIDDEN"]
                    pattern = [t.value for t in saved.linetypes.get("HIDDEN").pattern_tags.tags if t.code == 49]
                    if saved.header.get("$PSLTSCALE") != 1 or len(circles) != len(pier["piles"]):
                        raise ValueError(f"{ident} 承台下圆桩数量或纸空间线型比例不符")
                    shift = views[ident]["model_offset"][0]
                    for pile, circle in zip(pier["piles"], circles):
                        r = pile["diameter"]/2
                        cx, cy = shift+pile["y_offset"], -pile["x_offset"]
                        vertices = circle.get_points("xyb")
                        expected = [(cx-r, cy, 1.), (cx+r, cy, 1.)]
                        scale_factor = circle.dxf.ltscale * saved.header.get("$LTSCALE", 1.)
                        paper_pattern = [p*scale_factor for p in pattern]
                        if (not circle.closed or len(vertices) != 2 or circle.dxf.layer != "渡槽结构线"
                                or any(math.dist(a,b) > 1e-7 for a,b in zip(vertices,expected))
                                or len(paper_pattern) != 2 or math.dist(paper_pattern, (1.8, -.9)) > 1e-7):
                            raise ValueError(f"{ident} 承台下桩位、真圆弧或纸面虚线长度不符")
                    hidden_pile_count += len(circles)
                if pier["piles"] and not any(d.dimtype == 4 and abs(d.get_measurement()-pier["piles"][0]["diameter"]/2) < 1e-7 for d in dims):
                    raise ValueError(f"{ident} 缺少桩半径原生标注")
                continue

            parts = pier["contours"][key]
            source_lines = [p["points"] for p in parts if p["kind"] == "excavation"]
            if not source_lines:
                continue
            full_id = ident
            if _local_site_limits(parts)[2]:
                full_id = prefix + "pit_" + key
                if full_id not in vp_by_id or not groups[full_id]:
                    raise ValueError(f"{ident} 缺少基坑全断面")
                pit_annotations[full_id] = _audit_full_pit_annotations(
                    groups[full_id], pier, key, views[full_id]["model_offset"][0], vp_by_id[full_id])
                pit_vp = vp_by_id[full_id]
                printed.check_view(full_id, groups[full_id], 1000 * pit_vp.dxf.view_height / pit_vp.dxf.height)
                pit_count += 1
            shift = views[full_id]["model_offset"][0]
            saved_slopes = [LineString(e.get_points("xy")) for e in groups[full_id]
                            if e.dxftype() == "LWPOLYLINE" and e.dxf.layer == "基坑坡线"]
            full_view = box(*vp_by_id[full_id].get_modelspace_limits()).buffer(1e-7)
            if len(saved_slopes) != len(source_lines) or not all(
                any(LineString([(x+shift, y) for x, y in points]).equals_exact(line, 1e-7) and
                    full_view.covers(line) for line in saved_slopes) for points in source_lines
            ):
                raise ValueError(f"{full_id} 基坑坡线与计量断面或视口范围不符")
        if any(abs(a-b) > 1e-7 for a,b in zip(*elevation_transforms)):
            raise ValueError(f"{prefix} 横顺立面比例或高程对齐不符")
    if min(heights) < 2.5-1e-7:
        raise ValueError("逐墩标注纸面字高不足 2.5 mm")
    return {"dimension_count": len(heights), "minimum_dimension_text_height_mm": min(heights),
            "full_pit_view_count": pit_count, "column_hatch_count": hatch_count,
            "frame_chain_segment_count": chain_count, "masked_dimension_count": len(heights),
            "hidden_pile_circle_count": hidden_pile_count, "dimension_clearance": clearance,
            "pile_length_reference_count": pile_references, "full_pit_annotations": pit_annotations,
            "printed_text_clearance": printed.result()}


def longitudinal_contours(doc, piers):
    from shapely.geometry import LineString
    ensure_yds_standards(doc)
    groups = defaultdict(list)
    extrema = []
    # Preserve semantic series names ("灌注桩" etc.) while drawing on Yingdingshan Cyan layer
    series_names = {
        "piles": "灌注桩",
        "bedding": "基础垫层",
        "bearing": "支座预留",
    }
    for pier in piers:
        for contour in pier["contours"]["side"]:
            if not contour["closed"]:
                continue
            pts = [(pier["station"] + u, z) for u, z in contour["points"]]
            extrema.extend(pts)
            name = series_names.get(contour["kind"], "渡槽结构线")
            groups[name].append(LineString(pts + [pts[0]]))
    return [(name, "渡槽结构线", lines) for name, lines in groups.items()], extrema
