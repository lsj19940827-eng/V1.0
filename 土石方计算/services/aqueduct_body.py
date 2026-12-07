"""渡槽施工图槽身。长度 m，截面横坐标自槽中线、竖坐标自槽内底起算。"""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from itertools import groupby


# 向家坝一期二步槽身模板及其 Rhino 实体参数，以名义跨长布置。
def _template(code, name, flow, span, depths, reference_tie_pitch, large=False):
    p = {
        "Joint": 0.02, "R": 1.2 if large else 0.7, "Wall": 0.15 if large else 0.12,
        "Straight": 0.7 if large else 0.6, "BottomOn": 1, "BottomT": 0.30 if large else 0.20,
        "BottomFlat": 0.60 if large else 0.45, "TopBeamOn": 1, "SideLink": 1,
        "Wing": 0.45 if large else 0.35, "WalkIn": 0.35 if large else 0.45,
        "WalkT": 0.15 if large else 0.12, "LipH1": 0.25 if large else 0.15,
        "LipH2": 0.2 if large else 0.15, "EndLink": 1, "EndOn": 1,
        "EndT": 0.45 if large else 0.40, "EndH1": 1.30 if large else 0.95,
        "EndH2": 1.30 if large else 0.95, "EndBottom": 2.65 if large else 1.90,
        "EndCenter": 1.55 if large else 1.10, "EndChamfer": 0.10, "EndStep": 0.10,
        "HaunchL": 0.3 if large else 0.2, "HaunchT": 0.15 if large else 0.12,
        "TieMode": 0, "TieN": 11, "TieW": 0.15 if large else 0.12,
        "TieH": 0.15 if large else 0.12, "TieEdge": 0.285 if large else 0.27,
        "TieEndEdge": 0.285 if large else 0.27, "TiePitch": 1.44, "TiePositions": "",
    }
    p.update({key + "_R": p[key] for key in _SIDE_KEYS})
    p.update({key + "_2": p[key] for key in _END_KEYS})
    size = "大型" if large else "中小型"
    return dict(id=code, name=name, display_name=f"{size} U 形槽身 · {span:g} m 参考",
                reference_tie_pitch=reference_tie_pitch, design_flow=flow, span=span, radius=p["R"],
                straight=p["Straight"], wall=p["Wall"], design_depth=depths[0],
                increased_depth=depths[1], parameters=p)


_SIDE_KEYS = ("Wing", "WalkIn", "WalkT", "LipH1", "LipH2")
_END_KEYS = ("EndOn", "EndT", "EndH1", "EndH2", "EndBottom", "EndCenter",
             "EndChamfer", "EndStep", "HaunchL", "HaunchT")
BODY_TEMPLATES = {record["id"]: record for record in (
    _template("SZ1", "石寨支渠一流量段", 4.2, 15., (1.308, 1.505), 1.44, large=True),
    _template("SZ3", "石寨支渠三流量段", 1.1, 12., (0.811, 0.938), 1.14),
    _template("DBS4", "大悲寺支渠四流量段", 1.1, 15., (0.837, 0.966), 1.44),
)}
RECT_TEMPLATE = "RECT"
BODY_TYPES = {"aqueduct_u", "aqueduct_rectangular"}
_rect = _template(RECT_TEMPLATE, "标准矩形槽身", 3., 15., (1., 1.2), 1.44, large=True)
_rect.update(display_name="矩形槽身 · 15 m 参考", straight=1.6, radius=1.)
_rect["parameters"].update(B=2., R=1., Straight=1.6, InnerChamfer=.10, ChamferAngle=45.,
                           EndBottom=2.8, EndBottom_2=2.8)
BODY_TEMPLATES[RECT_TEMPLATE] = _rect


def body_height(p):
    return p["Straight"] if "B" in p else p["R"] + p["Straight"]


def rect_source_dimensions(section):
    """Import the net width and height while fitting a rectangular starter rib around them."""
    source = BODY_TEMPLATES[RECT_TEMPLATE]["parameters"]
    width = float(section.get("inner_width") or section.get("bottom_width") or source["B"])
    height = float(section.get("inner_height") or section.get("wall_height") or source["Straight"])
    dims = dict(B=width, Straight=height, InnerChamfer=float(section.get("chamfer_length") or 0),
                ChamferAngle=float(section.get("chamfer_angle") or 45))
    for suffix in ("", "_2"):
        dims["EndBottom"+suffix] = width + .8
        dims["EndH1"+suffix] = height
        dims["EndCenter"+suffix] = min(source["EndCenter"], width*.75)
    for suffix in ("", "_R"):
        dims["WalkIn"+suffix] = min(source["WalkIn"], width/4)
        dims["LipH1"+suffix] = min(source["LipH1"], height/3)
        dims["LipH2"+suffix] = min(source["LipH2"], height/3)
        dims["WalkT"+suffix] = min(source["WalkT"], height/3)
    return dims


_PARTS = ("shell", "ribs", "haunches", "ties")
_EPS = 1e-10


def format_body_spans(spans):
    """Format consecutive equal spans in chainage order, e.g. 15×3 + 8."""
    terms = []
    for length, group in groupby(map(float, spans)):
        count = sum(1 for _ in group)
        number = f"{length:.12f}".rstrip("0").rstrip(".")
        terms.append(f"{number}×{count}" if count > 1 else number)
    return " + ".join(terms)


def _number(value, key):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{key} 应为有限数值") from exc
    if not math.isfinite(number):
        raise ValueError(f"{key} 应为有限数值")
    return number


def _metres(value):
    """Keep design precision and show at least two decimal places for ordinary dimensions."""
    text = f"{value:.12g}"
    if "e" not in text and len(text.partition(".")[2]) < 2:
        text = f"{value:.2f}"
    return text + " m"


def body_parameters(template_id, overrides=None):
    """Resolve a saved template and normalize its numeric dimensions and switches."""
    if template_id not in BODY_TEMPLATES:
        raise ValueError(f"未知槽身模板 {template_id}")
    p = BODY_TEMPLATES[template_id]["parameters"].copy()
    for key, value in (overrides or {}).items():
        if key not in p:
            raise ValueError(f"未知槽身尺寸 {key}")
        p[key] = value if key == "TiePositions" else _number(value, key)
    if template_id == RECT_TEMPLATE:
        p["R"] = p["B"] / 2  # common half-width used by ties, wings and plan views
        if p["B"] <= 0 or p["Straight"] <= 0:
            raise ValueError("矩形槽净宽与净高须为正")
        if not 0 <= p["InnerChamfer"] < p["R"] or not 0 < p["ChamferAngle"] < 90:
            raise ValueError("矩形槽底倒角宽须小于半净宽，角度须在 0～90° 之间")
        if p["InnerChamfer"] * math.tan(math.radians(p["ChamferAngle"])) >= p["Straight"]:
            raise ValueError("矩形槽底倒角高须小于槽内净高")
    for key in ["BottomOn", "TopBeamOn", "SideLink", "EndLink", "EndOn", "EndOn_2"]:
        if p[key] not in (0, 1):
            raise ValueError(f"{key} 应为 0 或 1")
    if min(p["R"], p["Wall"]) <= 0 or min(p["Joint"], p["Straight"]) < 0:
        raise ValueError("内半径和槽壁厚须为正，接缝和直段高须非负")
    return p


def _tie_positions(p, length):
    mode = p["TieMode"]
    if mode not in range(6):
        raise ValueError("拉杆布置方式应为 0 至 5")
    width = p["TieW"]
    if mode in (0, 4, 5):
        n = int(p["TieN"])
        if n != p["TieN"] or not 0 <= n <= 500:
            raise ValueError("拉杆根数应为 0 至 500 的整数")
        if n == 0:
            return []
        if n == 1:
            centres = [length / 2]
        elif mode == 4:
            centres = [(i + 0.5) * length / n for i in range(n)]
        else:
            first = p["TieEdge"]
            last = length - (first if mode == 5 else p["TieEndEdge"])
            centres = [first + i * (last - first) / (n - 1) for i in range(n)]
    elif mode in (1, 3):
        pitch = p["TiePitch"]
        if pitch <= 0:
            raise ValueError("拉杆间距须为正")
        available = length - (width if mode == 3 else width / 2 + p["TieEdge"])
        n = math.floor((available + _EPS) / pitch) + 1
        if not 1 <= n <= 500:
            raise ValueError("当前拉杆间距和槽长须能布置 1 至 500 根拉杆")
        first = (length - (n - 1) * pitch) / 2 if mode == 3 else p["TieEdge"]
        centres = [first + i * pitch for i in range(n)]
    else:
        values = p["TiePositions"]
        if isinstance(values, str):
            for delim in ("，", ";", "；", "\n"):
                values = values.replace(delim, ",")
            values = [s.strip() for s in values.split(",") if s.strip()]
        if not isinstance(values, (list, tuple)) or len(values) > 500:
            raise ValueError("请提供最多 500 个拉杆中心位置")
        centres = sorted(_number(x, "拉杆位置") for x in values)
    if centres:
        if min(width, p["TieH"]) <= 0 or p["TieH"] > p["Straight"]:
            raise ValueError("拉杆尺寸须为正，拉杆高不能超过直段高")
        if centres[0] < width / 2 - _EPS or centres[-1] > length - width / 2 + _EPS:
            raise ValueError("拉杆边缘超出槽身净长")
        if any(b - a <= width + _EPS for a, b in zip(centres, centres[1:])):
            raise ValueError("拉杆之间须留净距")
    return centres


def _line(x, z):
    return x, z, 0.


def _area(path):
    # Green 积分：直边取三角形有向面积，圆弧另加其对应的弓形面积。
    twice = 0.
    for (x0, z0, _), (x1, z1, sweep) in zip(path, path[1:]):
        twice += x0 * z1 - x1 * z0
        if sweep:
            twice += (x0*x0 + z0*z0) * (sweep - math.sin(sweep))
    return abs(twice) / 2


def _points(path, radius, segments):
    """仅对画图多边形离散圆弧。按半圆分段数控制，面积计算用精确边界。"""
    points = [(path[0][0], path[0][1] + radius)]
    for (x0, z0, _), (x1, z1, sweep) in zip(path, path[1:]):
        if sweep:
            count = max(2, math.ceil(abs(sweep) / math.pi * max(4, int(segments))))
            angle, r = math.atan2(z0, x0), math.hypot(x0, z0)
            for i in range(1, count):
                a = angle + sweep * i / count
                points.append((r * math.cos(a), r * math.sin(a) + radius))
        points.append((x1, z1 + radius))
    return points


class _CrossSection:
    def __init__(self, p):
        self.r, self.wall, self.f = p["R"], p["Wall"], p["Straight"]
        self.bottom = p["BottomT"] if p["BottomOn"] else self.wall
        self.b = p["BottomFlat"] / 2 if p["BottomOn"] and "B" not in p else 0.
        if self.bottom <= 0 or ("B" not in p and self.bottom < self.wall) or self.b < 0:
            raise ValueError("槽底厚不能小于槽壁厚，底部平段宽须非负")
        rho, d, b = self.r + self.wall, self.r + self.bottom, self.b
        if "B" in p or b == 0 and self.bottom == self.wall:
            self.ny, self.nz = 0., -1.
        else:
            q = b*b + d*d
            v = math.sqrt(max(0., q - rho*rho))
            self.ny, self.nz = (rho*b + d*v)/q, (-rho*d + b*v)/q
            if self.ny*rho <= b or self.nz >= 0:
                raise ValueError("底部加厚尺寸不能与槽壳外圆相切")
        self.sides = []
        for suffix in ("", "" if p["SideLink"] else "_R"):
            wing, walk, slab, h1, h2 = (p[k + suffix] for k in _SIDE_KEYS)
            if not p["TopBeamOn"]:
                wing, walk, slab, h1, h2 = self.wall, 0., 0., 0., 0.
            if not 0 <= walk < self.r or (walk and not 0 < slab <= self.f):
                raise ValueError("请核对人行板宽度、厚度与直段高")
            side = "" if p["SideLink"] else ("右侧" if suffix else "左侧")
            if wing < self.wall:
                raise ValueError(f"{side}顶梁外挑总宽（{_metres(wing)}）不能小于槽壁厚（{_metres(self.wall)}）")
            for label, value in (("直边高", h1), ("斜边高", h2)):
                if value < 0:
                    raise ValueError(f"{side}顶梁{label}（{_metres(value)}）须大于或等于 0 m")
            # A sum of two design dimensions may round up by one float step.
            if h1 + h2 > math.nextafter(self.f, math.inf):
                raise ValueError(f"{side}顶梁总高（{_metres(h1+h2)}）不能大于直段高（{_metres(self.f)}）")
            if wing > self.wall and h1 + h2 <= 0:
                raise ValueError("顶梁外挑时须指定顶梁高度")
            self.sides.append((wing, walk, slab if walk else 0., h1, h2))
        self.beam = bool(p["TopBeamOn"])

    def inner(self):
        r, f = self.r, self.f
        _, left, tl, _, _ = self.sides[0]
        _, right, tr, _, _ = self.sides[1]
        return [_line(-r+left, f), _line(-r+left, f-tl), _line(-r, f-tl),
                _line(-r, 0.), (r, 0., math.pi), _line(r, f-tr),
                _line(r-right, f-tr), _line(r-right, f)]

    def side(self, index, extra):
        wing, _, _, h1, h2 = self.sides[index]
        if not self.beam:
            return self.r + self.wall + extra, self.f, self.f
        out = wing - self.wall
        if extra > out + _EPS:
            raise ValueError("顶梁外挑总宽不足以容纳壁厚与端部加腋")
        top = self.f - h1
        return self.r + wing, top, top - h2 * (1 - extra/out if out else 1)

    def outer(self, extra):
        rad, d = self.r + self.wall + extra, self.r + self.bottom + extra
        b = self.b + (extra * (1 + self.nz) / self.ny if self.ny else 0.)
        y, z, angle = self.ny*rad, self.nz*rad, math.atan2(self.nz, self.ny)
        l, lt, lb = self.side(0, extra)
        r, rt, rb = self.side(1, extra)
        return [_line(r,self.f), _line(r,rt), _line(rad,rb), _line(rad,0.),
                (y,z,angle), _line(b,-d), _line(-b,-d), _line(-y,z),
                (-rad,0.,angle), _line(-rad,lb), _line(-l,lt), _line(-l,self.f)]

    def rib_outer(self, end):
        l = self.side(0, end["HaunchT"])[0]
        r = self.side(1, end["HaunchT"])[0]
        f = self.f
        top = f - end["EndH1"]
        base = top - end["EndH2"]
        b, c = end["EndBottom"]/2, end["EndCenter"]/2
        w, h = end["EndChamfer"], end["EndStep"]
        return [_line(r,f), _line(r,top), _line(b,base), _line(c+w,base),
                _line(c,base+h), _line(-c,base+h), _line(-c-w,base),
                _line(-b,base), _line(-l,top), _line(-l,f)]

    def profile(self, extra=0., end=None):
        inner = self.inner()
        outer = self.rib_outer(end) if end else self.outer(extra)
        return inner + outer + [inner[0]]

    def validate_end(self, end):
        extra = end["HaunchT"]
        outer = self.outer(extra)
        if not end["EndOn"]:
            return
        if min(end["EndT"], end["EndH2"], end["EndBottom"]) <= 0:
            raise ValueError("端肋厚度、下段高、底宽须为正")
        if end["EndCenter"] + 2*end["EndChamfer"] >= end["EndBottom"]:
            raise ValueError("端肋底部须为两侧支承脚留出宽度")
        top = self.f - end["EndH1"]
        base = top - end["EndH2"]
        if base + end["EndStep"] >= -self.r - self.bottom - extra:
            raise ValueError("端肋高度未包住槽壳底部与加腋")
        for index, sign in enumerate((-1, 1)):
            width = self.side(index, extra)[0]
            half_base = end["EndBottom"]/2
            slope = (width - half_base)/end["EndH2"]
            candidates = [(abs(y), z) for y, z, _ in outer if sign*y >= 0]
            critical = -math.atan(slope)
            if math.atan2(self.nz, self.ny) <= critical <= 0:
                rad = self.r + self.wall + extra
                candidates.append((rad * math.cos(critical), rad * math.sin(critical)))
            for y, z in candidates:
                allowance = width if z >= top else half_base + slope*(z-base)
                if y > allowance + _EPS:
                    raise ValueError("端肋侧边未包住槽壳与加腋")


class _RectCrossSection(_CrossSection):
    def __init__(self, p):
        super().__init__(p)
        self.chamfer = p["InnerChamfer"]
        self.bevel_height = self.chamfer * math.tan(math.radians(p["ChamferAngle"]))
        if any(walk and self.bevel_height > self.f-slab for _, walk, slab, _, _ in self.sides):
            raise ValueError("矩形槽内倒角顶高超过人行板底")

    def inner(self):
        r, c, h = self.r, self.chamfer, self.bevel_height
        _, left, tl, _, _ = self.sides[0]
        _, right, tr, _, _ = self.sides[1]
        return [_line(-r+left, self.f), _line(-r+left, self.f-tl), _line(-r, self.f-tl),
                _line(-r, h), _line(-r+c, 0.), _line(r-c, 0.), _line(r, h),
                _line(r, self.f-tr), _line(r-right, self.f-tr), _line(r-right, self.f)]

    def outer(self, extra):
        left, lt, lb = self.side(0, extra)
        right, rt, rb = self.side(1, extra)
        width, floor = self.r+self.wall+extra, -self.bottom-extra
        return [_line(right, self.f), _line(right, rt), _line(width, rb), _line(width, floor),
                _line(-width, floor), _line(-width, lb), _line(-left, lt), _line(-left, self.f)]

    def validate_end(self, end):
        outer = self.outer(end["HaunchT"])
        if not end["EndOn"]:
            return
        if min(end["EndT"], end["EndH2"], end["EndBottom"]) <= 0:
            raise ValueError("端肋厚度、下段高、底宽须为正")
        if end["EndCenter"] + 2*end["EndChamfer"] >= end["EndBottom"]:
            raise ValueError("端肋底部须为两侧支承脚留出宽度")
        from shapely.geometry import Polygon
        def polygon(path):
            return Polygon([(x, y) for x, y, _ in path])
        if not polygon(self.rib_outer(end)).buffer(_EPS).covers(polygon(outer)):
            raise ValueError("矩形槽身端肋须包住槽底、侧壁与加腋")


def _cross_section(p):
    return _RectCrossSection(p) if "B" in p else _CrossSection(p)


def fit_u_starter(template_id, overrides):
    """Adapt only a newly offered construction preset to the imported net opening."""
    p = body_parameters(template_id, overrides)
    r, straight = p["R"], p["Straight"]
    for suffix in ("", "_R"):
        walk = p["WalkIn"+suffix]
        p["WalkIn"+suffix] = (walk if walk < r else r/2) if straight else 0.
        p["WalkT"+suffix] = min(p["WalkT"+suffix], straight)
        h1, h2 = p["LipH1"+suffix], p["LipH2"+suffix]
        if h1 + h2 > straight:
            p["LipH1"+suffix] = straight * h1 / (h1 + h2)
            p["LipH2"+suffix] = straight - p["LipH1"+suffix]
    p["BottomFlat"] = min(p["BottomFlat"], 2*r)
    if not straight:
        p.update(TopBeamOn=0, TieMode=0, TieN=0)
    else:
        p["TieH"] = min(p["TieH"], straight)
    # Keep valid reference ribs unchanged. Outside their size range, enclose
    # the complete haunched shell with a vertical-sided starter rib.
    section = _cross_section(p)
    for suffix, end in zip(("", "_2"), _ends(p)):
        try:
            section.validate_end(end)
        except ValueError:
            p["EndBottom"+suffix] = 2 * max(section.side(i, end["HaunchT"])[0] for i in (0, 1))
            p["EndCenter"+suffix] = min(end["EndCenter"], p["EndBottom"+suffix]/2)
            depth = straight + r + section.bottom + end["HaunchT"] + end["EndStep"]
            p["EndH2"+suffix] = max(end["EndH2"], depth-end["EndH1"]+.1)
    changed = {key:value for key,value in p.items() if value != BODY_TEMPLATES[template_id]["parameters"][key]}
    if not straight:
        changed["TieMode"] = 0
    return changed


def body_outer_length(template_id, overrides=None):
    """Developed length along the two outer sides and soffit of the standard section."""
    shape = _cross_section(body_parameters(template_id, overrides))
    edge = shape.outer(0.)
    return math.fsum(abs(turn)*math.hypot(x, z) if turn else math.hypot(x2-x, z2-z)
                     for (x, z, _), (x2, z2, turn) in zip(edge, edge[1:]))


def _ends(p):
    ends = []
    for suffix in ("", "" if p["EndLink"] else "_2"):
        e = {key: p[key + suffix] for key in _END_KEYS}
        if min(e.values()) < 0:
            raise ValueError("端肋与加腋尺寸须非负")
        if not e["EndOn"]:
            e["EndT"] = 0.
        if not (e["HaunchL"] and e["HaunchT"]):
            e["HaunchL"] = e["HaunchT"] = 0.
        ends.append(e)
    return ends


class AqueductBodySpan:
    """单个名义跨度；两端各留半个接缝，横截面与分项积分共用同一套轮廓。"""
    def __init__(self, template_id, span, overrides=None):
        self.p = p = body_parameters(template_id, overrides)
        self.span = _number(span, "名义跨长")
        self.joint = p["Joint"]
        self.net_length = self.span - self.joint
        self.start, self.end = self.joint/2, self.span-self.joint/2
        self.section = section = _cross_section(p)
        self.ends = _ends(p)
        if self.net_length <= sum(e["EndT"] + e["HaunchL"] for e in self.ends):
            raise ValueError("槽身净长须大于两端端肋与加腋长度之和")
        self.standard_area_m2 = _area(section.profile())
        self.rib_areas = []
        self.haunch_coefficients = []
        self.tip = []
        self.heel = []
        bounds = {0., self.span, self.start, self.end}
        for i, e in enumerate(self.ends):
            section.validate_end(e)
            self.rib_areas.append(_area(section.profile(end=e))-self.standard_area_m2 if e["EndOn"] else 0.)
            # 直纹放样的对应轮廓点随距离线性变化，转角恒定，截面面积是二次式。
            full = _area(section.profile(e["HaunchT"])) - self.standard_area_m2
            mid = _area(section.profile(e["HaunchT"]/2)) - self.standard_area_m2
            self.haunch_coefficients.append((4*mid-full, 2*full-4*mid))
            direction, edge = (1, self.start) if i == 0 else (-1, self.end)
            tip = edge + direction*e["EndT"]
            heel = tip + direction*e["HaunchL"]
            self.tip.append(tip)
            self.heel.append(heel)
            bounds.update((tip, heel))
        self.tie_positions = _tie_positions(p, self.net_length)
        self.tie_left = [self.start + x - p["TieW"]/2 for x in self.tie_positions]
        self.tie_right = [self.start + x + p["TieW"]/2 for x in self.tie_positions]
        self.tie_area = 2 * section.r * p["TieH"] - sum(
            walk * min(slab, p["TieH"]) for _, walk, slab, _, _ in section.sides)
        if "B" in p and section.bevel_height > 0 and self.tie_positions:
            # Subtract the two triangular chamfer tips above the tie soffit.
            overlap = max(0., section.bevel_height - (section.f-p["TieH"]))
            self.tie_area -= section.chamfer / section.bevel_height * overlap**2
        bounds.update(self.tie_left + self.tie_right)
        self.break_offsets = tuple(sorted(bounds))

    def _slice(self, x, side):
        if side not in ("left", "right"):
            raise ValueError("断面方向应为 left 或 right")
        # 在构件边界取指定侧极限。区间查找同时避免在多个相接构件间重复计量。
        x = _number(x, "剖切位置")
        j = bisect_left(self.break_offsets, x)
        near = self.break_offsets[max(0, j-1):j+1]
        x = min(near, key=lambda b: abs(x-b)) if any(abs(x-b) < _EPS for b in near) else x
        probe = math.nextafter(x, math.inf if side == "right" else -math.inf)
        if not self.start <= probe <= self.end:
            return False, None, None, 0., False
        rib = 0 if probe < self.tip[0] else 1 if probe > self.tip[1] else None
        h = 0 if self.tip[0] <= probe < self.heel[0] else 1 if self.heel[1] < probe <= self.tip[1] else None
        t = (x-self.heel[h])/(self.tip[h]-self.heel[h]) if h is not None else 0.
        tie = bisect_right(self.tie_left, probe) > bisect_right(self.tie_right, probe)
        return True, rib, h, t, tie

    def cut_areas(self, x, side="right"):
        shell, rib, h, t, tie = self._slice(x, side)
        a, b = self.haunch_coefficients[h] if h is not None else (0., 0.)
        return dict(shell=self.standard_area_m2 if shell else 0.,
                    ribs=self.rib_areas[rib] if rib is not None else 0.,
                    haunches=a*t+b*t*t, ties=self.tie_area if tie else 0.)

    def interval_quantities(self, x0, x1):
        x0, x1 = _number(x0, "起点"), _number(x1, "终点")
        if x1 < x0:
            raise ValueError("终点须大于或等于起点")
        a, b = max(x0, self.start), min(x1, self.end)
        def overlap(left, right):
            return max(0., min(b, right) - max(a, left))
        shell = max(0., b-a)*self.standard_area_m2
        ribs = self.rib_areas[0]*overlap(self.start, self.tip[0])
        ribs += self.rib_areas[1]*overlap(self.tip[1], self.end)
        haunches = 0.
        for tip, heel, (linear, quadratic) in zip(self.tip, self.heel, self.haunch_coefficients):
            left, right = max(min(tip, heel), a), min(max(tip, heel), b)
            if left < right:
                t0, t1 = (left-heel)/(tip-heel), (right-heel)/(tip-heel)
                haunches += (right-left)*(linear*(t0+t1)/2 + quadratic*(t0*t0+t0*t1+t1*t1)/3)
        ties = self.tie_area * sum(overlap(l, r) for l, r in zip(self.tie_left, self.tie_right))
        return dict(shell_m3=shell, ribs_m3=ribs, haunches_m3=haunches,
                    ties_m3=ties, total_m3=shell+ribs+haunches+ties)

    def structure_cut(self, x, side="right", arc_segments=64):
        """Draw the actual exterior directly, including haunches without boolean seams."""
        from shapely.geometry import Polygon, box
        shell, rib, h, t, tie = self._slice(x, side)
        if not shell:
            return Polygon(), Polygon(), Polygon()
        section = self.section
        shift = 0. if "B" in self.p else section.r
        outer = (section.rib_outer(self.ends[rib]) if rib is not None else
                 section.outer(t*self.ends[h]["HaunchT"] if h is not None else 0.))
        outline = Polygon(_points(outer, shift, arc_segments))
        void = Polygon(_points(section.inner(), shift, arc_segments))
        if tie:
            top = body_height(self.p)
            void = void.difference(box(-section.r, top-self.p["TieH"], section.r, top))
        return outline, void, outline.difference(void)

    def cut(self, x, side="right", arc_segments=64):
        from shapely.geometry import Polygon, box
        shell, rib, h, t, tie = self._slice(x, side)
        result = {k: Polygon() for k in (*_PARTS, "void")}
        if not shell:
            return result
        section = self.section
        def polygon(path):
            return Polygon(_points(path, 0. if "B" in self.p else section.r, arc_segments))
        body = result["shell"] = polygon(section.profile())
        if rib is not None:
            result["ribs"] = polygon(section.profile(end=self.ends[rib])).difference(body)
        if h is not None and t > 0:
            result["haunches"] = polygon(section.profile(t*self.ends[h]["HaunchT"])).difference(body)
        inner = section.inner()
        void = polygon(inner + [inner[0]])
        if tie:
            top = body_height(self.p)
            result["ties"] = void.intersection(box(-section.r, top-self.p["TieH"], section.r, top))
            void = void.difference(result["ties"])
        result["void"] = void
        return result


def body_section_outline(template_id, overrides=None, *, section="standard", arc_segments=64):
    p = body_parameters(template_id, overrides)
    shape = _cross_section(p)
    if section not in ("standard", "start_rib", "end_rib"):
        raise ValueError("未知槽身截面位置")
    end = None
    if section != "standard":
        e = _ends(p)[0 if section == "start_rib" else 1]
        shape.validate_end(e)
        end = e if e["EndOn"] else None
    return _points(shape.profile(end=end), 0. if "B" in p else shape.r, arc_segments)


def calculate_aqueduct_body(template_id, spans, overrides=None):
    """按各跨实际名义长度和同组构件尺寸计算，结果与各跨的净长、局部构件位置配套。"""
    rows = []
    by_length = {}
    for length in spans:
        length = _number(length, "名义跨长")
        if length not in by_length:
            model = AqueductBodySpan(template_id, length, overrides)
            by_length[length] = model, model.interval_quantities(0., length)
        model, quantities = by_length[length]
        rows.append(dict(span=model.span, net_length=model.net_length, joint=model.joint,
                         tie_count=len(model.tie_positions), tie_positions=list(model.tie_positions),
                         tie_centres=list(model.tie_positions),
                         **quantities))
    if not rows:
        raise ValueError("请提供至少一跨的实际跨长")
    totals = {key: sum(row[key] for row in rows)
              for key in ("shell_m3", "ribs_m3", "haunches_m3", "ties_m3",
                          "total_m3", "tie_count", "net_length")}
    return dict(template_id=template_id, spans=rows, standard_area_m2=model.standard_area_m2, **totals)
