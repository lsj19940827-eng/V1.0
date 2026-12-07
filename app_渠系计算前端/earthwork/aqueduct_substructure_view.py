"""Editable orthographic and longitudinal views of the generated pier solids."""
from math import ceil, isfinite, cos, sin
from zlib import crc32
import numpy as np

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFontMetricsF, QPainter, QPainterPath, QPainterPathStroker, QPen,
                           QPolygonF, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextOption)
from PySide6.QtWidgets import QTextEdit, QWidget

from . import theme
from .aqueduct_results import STEEP_PIT_REACH_M


_COLORS = {
    "cap": "#9AB5CA", "columns": "#CFDCE4", "beams_y": "#9AC5C1", "beams_x": "#9AC5C1",
    "footing": "#B6C7D4", "bedding": "#E0CA95", "tie": "#AFBFCC", "piles": "#AEC3CE",
    "bearing": "#D5AD64", "underfill": "#DECEBA",
}
_LINES = {"ground": "#917753", "bedrock_top": "#566C87", "strong_top": "#A57C53", "weak_top": "#906B78",
          "socket_limit": "#5E8782", "excavation": "#B07D45"}
_TYPES = {"YDS_S1_SPREAD":("小单板基","#578674"),"YDS_S2_SPREAD":("大单板基","#6786A2"),
          "YDS_SP_PILE":("单排双桩","#826891"),"YDS_DP_PILE":("双排四桩","#477D98"),
          "YDS_END_BASE":("端基","#AA8255")}
_SITE_LEGEND = (("ground","地面"), ("bedrock_top","基坑土岩界"), ("strong_top","强风化顶"),
                ("weak_top","弱风化顶"), ("excavation","基坑"), ("socket_limit","嵌岩控制线"))


def _pen(color, width=1., style=Qt.SolidLine):
    return QPen(QColor(color), width, style)


def _preset_style(row):
    key = row.get("preset_id")
    if key in _TYPES:
        return _TYPES[key]
    name = (row.get("preset") or {}).get("name") or key or "项目模板"
    hue = crc32((key or name).encode("utf-8")) % 360
    return name, QColor.fromHsl(hue, 92, 108).name()


def _edge_at_height(shapes, kinds, z, extreme):
    """Find the exposed edge at the measured elevation, including sloping faces."""
    intersections = []
    for shape in shapes:
        if shape["kind"] not in kinds or not shape.get("closed"):
            continue
        points = shape["points"]
        for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
            if abs(z - y1) <= 1e-8:
                intersections.append(x1)
            if min(y1, y2) < z < max(y1, y2):
                intersections.append(x1 + (x2 - x1) * (z - y1) / (y2 - y1))
    return extreme(intersections) if intersections else None


class AqueductSubstructureView(QWidget):
    parameterRequested = Signal(str)
    pierRequested = Signal(int)
    pierActivated = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 215)
        self.setAccessibleName("排架与基础矢量工程图")
        self.setMouseTracking(True)
        self.piers = []
        self.selected = -1
        self.profile = False
        self.mode = "pier"
        self.site_profile, self.q4_zones, self.body_outline, self.body_bounds = [],[],[],None
        self.end_outline = []
        self.span_bounds = []
        self.highlight = self._hover = None
        self.hits = []
        self.dimension_hits = []
        self._profile_hits = []
        self.legend = QTextEdit(self)
        self.legend.setReadOnly(True)
        self.legend.setAccessibleName("工程图图例")
        self.legend.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.legend.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.legend.setStyleSheet(f"QTextEdit {{ color: {theme.MUTED}; background: {theme.CARD}; padding: 0; border: 0; }}")
        font = self.font()
        font.setPixelSize(12)
        self.legend.setFont(font)
        self.legend.document().setDocumentMargin(2)
        self._legend_entries = ()
        self.legend.hide()

    def set_piers(self, piers, selected=0):
        self.piers, self.selected = piers, selected
        self._hover = None
        self._update_legend()
        self.update()

    def set_profile(self, enabled):
        self.set_mode("profile" if enabled else "pier")

    def set_mode(self, mode):
        if mode not in ("profile","pier","pit"):
            raise ValueError("未知渡槽视图")
        self.mode, self.profile = mode, mode=="profile"
        self._update_legend()
        self.update()

    def set_zones(self,zones):
        self.q4_zones = zones
        self._update_legend()
        self.update()

    def set_site(self,asset,tin=None,alignment=None):
        from 土石方计算.services.aqueduct_frames import _alignment, _frame_source_asset
        from 土石方计算.services.design_profiles import normalize_design_profile, evaluate_profile
        from 土石方计算.core.tin_interpolator import TINInterpolator
        from 土石方计算.services.aqueduct_body import body_section_outline
        from 土石方计算.services.aqueduct_body_supports import body_support_stations
        from 土石方计算.services.section_geometry import section_structure
        self.site_profile, self.body_outline, self.body_bounds, self.span_bounds = [],[],None,[]
        self.end_outline = []
        self.q4_zones = []
        if asset:
            source = _frame_source_asset(asset)
            section = source.get("section") or {}
            body = section.get("aqueduct_body") or {}
            self.q4_zones = (section.get("aqueduct_frame_layout") or {}).get("auto_selection_rules",{}).get("q4_zones",[])
            try:
                self.body_outline = body_section_outline(body["template_id"],body.get("overrides"),section="start_rib")
                self.end_outline = body_section_outline(body["template_id"],body.get("overrides"),section="end_rib")
                self.body_bounds = (body["station_start"],body["station_end"])
                self.span_bounds = body_support_stations(source,include_ends=True)
            except (KeyError,TypeError,ValueError):
                typ = "u_channel" if source.get("section_type")=="aqueduct_u" else "rectangular_channel"
                simple = {k:v for k,v in section.items() if k not in
                          ("component_specs","discrete_components","aqueduct_frame_layout","aqueduct_body")}
                try:
                    model = section_structure({"section_type":typ,"section":simple})
                    shell = model["materials"]["concrete"]
                    if shell.is_empty:
                        shell = model["net_void"]
                    if shell.geom_type=="Polygon":
                        self.body_outline = list(shell.exterior.coords)
                except (KeyError,TypeError,ValueError):
                    pass
            try:
                profile = normalize_design_profile(source)
                start,end = source["station_start"],source["station_end"]
                if not self.body_bounds:
                    self.body_bounds = (start,end)
                stations = {start,end,*self.span_bounds,*(p["station"] for p in source.get("profile_points",())
                                                         if start<=p["station"]<=end)}
                ground_by_station = {}
                if tin is not None and not tin.is_empty:
                    self.site_profile = [(s,evaluate_profile(profile,s)[0],None) for s in sorted(stations)]
                    line = _alignment(source,alignment)
                    terrain = TINInterpolator(tin)
                    for element in line.elements:
                        lo,hi = max(start,element["station_start"]),min(end,element["station_end"])
                        if hi<=lo:
                            continue
                        if element["kind"]=="line":
                            angle = element["tangent_angle"]
                            ground_by_station.update((lo+offset,z) for offset,z in terrain.section_line(
                                line.get_xy_at_station(lo),(cos(angle),sin(angle)),0.,hi-lo))
                        else:
                            stations.update(np.linspace(lo,hi,min(1025,max(2,ceil(hi-lo)+1))))
                    sample = sorted(stations-ground_by_station.keys())
                    if sample:
                        ground_by_station.update(zip(sample,terrain.query_batch(np.asarray([line.get_xy_at_station(s) for s in sample]))))
                measured = []
                for st in sorted(stations | ground_by_station.keys()):
                    z,_ = evaluate_profile(profile,st)
                    ground = ground_by_station.get(st)
                    measured.append((st,z,ground if ground is not None and isfinite(ground) else None))
                self.site_profile = measured
            except (KeyError,TypeError,ValueError):
                pass
        self._update_legend()
        self.update()

    def set_highlight(self, field):
        self.highlight = field
        self.update()

    def _update_legend(self):
        if self.profile:
            types = {r.get("preset_id"): _preset_style(r) for r in self.piers}
            entries = tuple((name, color, "■") for name, color in types.values())
            if self.site_profile and (self.piers or any(z is not None for _, _, z in self.site_profile)):
                entries += (("槽身","#59879B","━"),)
                measured = any(z is not None for _,_,z in self.site_profile)
                if measured:
                    entries += (("原地面",_LINES["ground"],"━"),)
                if measured and any(r.get("geology") for r in self.piers):
                    entries += (("强风化顶",_LINES["strong_top"],"┄"),("弱风化顶",_LINES["weak_top"],"┄"))
                if self.q4_zones:
                    entries += (("Q4 区段","#D9CFB8","■"),)
        elif 0 <= self.selected < len(self.piers):
            visible = {s["kind"] for s in self.piers[self.selected].get("contours", {}).get("front", [])}
            if self.mode=="pit":
                visible.discard("socket_limit")
            entries = tuple((name, _LINES[key], "━" if key == "ground" else "┄")
                            for key, name in _SITE_LEGEND if key in visible)
        else:
            entries = ()
        if entries != self._legend_entries:
            self._legend_entries = entries
            self._layout_legend()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_legend()

    def _layout_legend(self):
        if not self._legend_entries:
            self.legend.hide()
            return
        width = self.width() - 16
        max_height = self.height() // 3
        position = self.legend.verticalScrollBar().value()
        height = self._fill_legend(width)
        if height > max_height:
            self._fill_legend(width - self.legend.verticalScrollBar().sizeHint().width())
            height = max_height
        self.legend.setGeometry(8, self.height() - height - 2, width, height)
        self.legend.show()
        self.legend.verticalScrollBar().setValue(position)

    def _fill_legend(self, width):
        doc = self.legend.document()
        doc.clear()
        doc.setTextWidth(width)
        available = width - 2 * doc.documentMargin()
        metrics = QFontMetricsF(doc.defaultFont(), self.legend.viewport())
        separator = "\u2002"
        caption_format = QTextCharFormat()
        caption_format.setForeground(QColor(theme.MUTED))
        cursor = QTextCursor(doc)
        used = 0.0
        for name, color, mark in self._legend_entries:
            swatch = mark + "\u00a0"
            item_width = metrics.horizontalAdvance(swatch) + metrics.horizontalAdvance(name)
            if used and used + metrics.horizontalAdvance(separator) + item_width <= available:
                cursor.insertText(separator, caption_format)
                used += metrics.horizontalAdvance(separator)
            else:
                # Qt may break even CJK spans marked nowrap. Keep each fitted row in
                # a native nonbreakable block; only oversized individual names wrap.
                block = QTextBlockFormat()
                block.setNonBreakableLines(item_width <= available)
                if cursor.position():
                    cursor.insertBlock(block)
                else:
                    cursor.setBlockFormat(block)
                used = 0.0
            swatch_format = QTextCharFormat()
            swatch_format.setForeground(QColor(color))
            cursor.insertText(swatch, swatch_format)
            cursor.insertText(name, caption_format)
            used += item_width
        return ceil(doc.size().height()) + 2

    def _plot_height(self):
        return self.legend.y() if self._legend_entries else self.height()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.CARD))
        font = p.font()
        font.setPixelSize(12)
        p.setFont(font)
        self.hits.clear()
        self.dimension_hits.clear()
        self._profile_hits.clear()
        if self.profile and (self.piers or any(z is not None for _,_,z in self.site_profile)):
            self._draw_profile(p)
        elif not self.piers:
            p.setPen(QColor(theme.MUTED))
            p.drawText(self.rect(), Qt.AlignCenter, "配置排架与基础后显示工程图")
        elif self.mode=="pit" and 0 <= self.selected < len(self.piers):
            self._draw_pit(p,self.piers[self.selected])
        elif 0 <= self.selected < len(self.piers):
            pier = self.piers[self.selected]
            width = self.width() / 3.
            for i, (key, title) in enumerate((("front", "横槽向立面"), ("side", "顺槽向立面"), ("plan", "基础平面"))):
                area = QRectF(i * width, 0, width, self._plot_height())
                self._draw_projection(p, area, key, title, pier)
                if i:
                    p.setPen(_pen(theme.BORDER))
                    p.drawLine(area.topLeft(), area.bottomLeft())
        p.end()

    @staticmethod
    def _section_shapes(shapes, face):
        for shape in shapes:
            key = shape.get("field") or ""
            points = shape.get("points") or []
            if key.startswith("pit_defaults.working_space.") and len(points) == 2 and face in ("front","side"):
                left, right = sorted(points)
                middle = [(a+b)/2 for a,b in zip(left,right)]
                sides = ("left","right") if face == "front" else ("back","front")
                yield {**shape,"points":[left,middle],"field":"pit_defaults.working_space."+sides[0]}
                yield {**shape,"points":[middle,right],"field":"pit_defaults.working_space."+sides[1]}
            else:
                yield shape

    def _draw_pit(self,p,row):
        for i,(face,title) in enumerate((("front","横槽向基坑剖面"),("side","顺槽向基坑剖面"))):
            area = QRectF(i*self.width()/2,0,self.width()/2,self._plot_height())
            p.setPen(QColor(theme.INK))
            p.drawText(area.adjusted(2,6,-2,0),Qt.AlignHCenter|Qt.AlignTop,title)
            shapes = [s for s in row.get("contours",{}).get(face,()) if s["kind"] in
                      (*_LINES,"bedding","footing","tie","underfill") and s["kind"] != "socket_limit" and s.get("points")]
            edges = [s for s in shapes if s["kind"]=="excavation"]
            if not edges:
                p.drawText(area,Qt.AlignCenter,"当前墩无基坑开挖剖面")
                continue
            points = [point for shape in shapes for point in shape["points"]]
            xs,zs = zip(*points)
            pit = row.get("pit_defaults") or {}
            sides = ("left", "right") if face == "front" else ("back", "front")
            def pair(key):
                return " / ".join(f"{value:g}" if isinstance(value, (float, int)) else "—"
                                  for value in ((pit.get(key) or {}).get(side) for side in sides))
            depth = max(z for e in edges for _, z in e["points"]) - min(z for e in edges for _, z in e["points"])
            cover = (row.get("geology") or {}).get("overburden_thickness_m")
            boundary = f"{cover:.3f} m" if cover is not None else "待补"
            p.drawText(area.adjusted(2, 24, -2, 0), Qt.AlignHCenter | Qt.AlignTop,
                       f"工作面 {pair('working_space')} m　·　坑深 {depth:.3f} m")
            p.drawText(area.adjusted(2, 43, -2, 0), Qt.AlignHCenter | Qt.AlignTop,
                       f"基覆界深 {boundary}　·　覆盖层坡比 1:{pair('overburden_slope')}　基岩 1:{pair('rock_slope')}")
            plot = area.adjusted(14,68,-14,-30)
            left,right,bottom,top = min(xs),max(xs),min(zs),max(zs)
            xmid,zmid = (left+right)/2,(bottom+top)/2
            scale = min(plot.width()/max(.1,right-left),plot.height()/max(.1,top-bottom))
            def xy(x,z):
                return plot.center()+QPointF((x-xmid)*scale,(zmid-z)*scale)
            for shape in self._section_shapes(shapes, face):
                kind = shape["kind"]
                field = shape.get("field")
                active = field and field == (self._hover or self.highlight)
                amber = kind=="excavation" and any(abs(x)>STEEP_PIT_REACH_M for x,_ in shape["points"])
                color = "#C26A0C" if amber else _LINES.get(kind,"#607787")
                p.setPen(_pen(theme.WARNING if active else color, 3 if active else 2 if kind=="excavation" else 1,Qt.DashLine if kind in _LINES and kind not in ("ground","excavation") else Qt.SolidLine))
                polygon = QPolygonF([xy(x,z) for x,z in shape["points"]])
                if shape.get("closed"):
                    p.setBrush(QColor(_COLORS.get(kind,"#CFDCE4")))
                    p.drawPolygon(polygon)
                else:
                    p.drawPolyline(polygon)
                if field and not field.endswith(".") and not self.property("readOnly"):
                    path = QPainterPath(polygon[0])
                    for point in list(polygon)[1:]:
                        path.lineTo(point)
                    if shape.get("closed"):
                        path.closeSubpath()
                    else:
                        stroker = QPainterPathStroker()
                        stroker.setWidth(7)
                        path = stroker.createStroke(path)
                    self.hits.append((field,path))
                    if field.startswith("pit_defaults.working_space."):
                        self.dimension_hits.append((field,path))
            xmin,xmax = min(x for e in edges for x,_ in e["points"]),max(x for e in edges for x,_ in e["points"])
            long = max(abs(xmin),abs(xmax))>STEEP_PIT_REACH_M
            p.setPen(QColor("#AD620F" if long else theme.MUTED))
            p.drawText(area.adjusted(0,0,0,-6),Qt.AlignHCenter|Qt.AlignBottom,
                       f"中心剖面 {xmin:+.2f} ～ {xmax:+.2f} m"+("　· 长边坡" if long else ""))

    def _draw_projection(self, p, area, key, title, pier):
        title_box = QRectF(area.x(), 6, area.width(), 21)
        p.setPen(QColor(theme.INK))
        p.drawText(title_box, Qt.AlignCenter, title)
        shapes = [s for s in self._section_shapes(pier.get("contours", {}).get(key, []), key) if s.get("points")]
        if not shapes:
            return
        solid_pts = [pt for s in shapes if s.get("closed") for pt in s["points"]]
        points = list(solid_pts) or [pt for s in shapes for pt in s["points"]]
        outline = []
        if key=="front" and self.body_outline and (self.body_bounds is None or
                self.body_bounds[0]-1e-6 <= pier["station"] <= self.body_bounds[1]+1e-6):
            shape = self.body_outline
            if self.end_outline and self.body_bounds:
                if abs(pier["station"]-self.body_bounds[1]) < 1e-6:
                    shape = self.end_outline
                elif abs(pier["station"]-self.body_bounds[0]) > 1e-6:
                    shape = min((shape,self.end_outline),key=lambda pts:min(z for _,z in pts))
            outline = [(x,z+pier["invert_elevation"]) for x,z in shape]
            points += outline
        xmin, xmax = min(pt[0] for pt in points), max(pt[0] for pt in points)
        ymin, ymax = min(pt[1] for pt in points), max(pt[1] for pt in points)
        drawing = area.adjusted(26, 48, -26, -42)
        scale = min(drawing.width() / max(xmax-xmin, .1), drawing.height() / max(ymax-ymin, .1))
        def xy(x, y):
            return drawing.center() + QPointF((x-(xmin+xmax)/2)*scale, ((ymin+ymax)/2-y)*scale)
        solid_pts = solid_pts or points
        sxmin = min(pt[0] for pt in solid_pts); sxmax = max(pt[0] for pt in solid_pts)
        symin = min(pt[1] for pt in solid_pts); symax = max(pt[1] for pt in solid_pts)
        if key=="plan":
            order = ("underfill","bedding","footing","tie","piles","cap","beams_x","beams_y","columns","bearing")
            shapes = sorted(shapes,key=lambda s: order.index(s["kind"]) if s["kind"] in order else -1)
        p.save()
        self._label_area = area.adjusted(2,28,-2,-4)
        visible = QPainterPath()
        visible.addRect(self._label_area)
        p.setClipRect(self._label_area)
        self._drawing_paths = []
        for shape in shapes:
            kind, field = shape["kind"], shape.get("field")
            vertices = QPolygonF([xy(u, v) for u, v in shape["points"]])
            path = QPainterPath(vertices[0])
            for point in list(vertices)[1:]:
                path.lineTo(point)
            if shape.get("closed"):
                path.closeSubpath()
            self._drawing_paths.append(path)
            active = field and field == (self._hover or self.highlight)
            color = theme.WARNING if active else _LINES.get(kind, "#4D6778")
            p.setPen(_pen(color, 2.2 if active else 1.1, Qt.DashLine if kind in _LINES and kind != "ground" else Qt.SolidLine))
            if shape.get("closed"):
                fill = QColor("#FFE5B7" if active else _COLORS.get(kind, "#BFCDD6"))
                if key=="plan" and kind not in ("footing","bedding","piles","underfill"):
                    fill.setAlpha(110)
                p.setBrush(fill)
                p.drawPolygon(vertices)
                if field:
                    path = QPainterPath()
                    path.addPolygon(vertices)
                    self.hits.append((field,path.intersected(visible)))
            else:
                p.setBrush(Qt.NoBrush)
                p.drawPolyline(vertices)
                if field and not field.endswith("."):
                    path = QPainterPath(vertices[0])
                    for point in list(vertices)[1:]:
                        path.lineTo(point)
                    stroke = QPainterPathStroker()
                    stroke.setWidth(5)
                    self.hits.append((field,stroke.createStroke(path).intersected(visible)))
        p.restore()
        p.setBrush(Qt.NoBrush)
        if outline:
            p.setPen(_pen("#75909D",1.2,Qt.DashLine))
            p.drawPolyline(QPolygonF([xy(x,z) for x,z in outline]))
            seats = pier.get("top_interface",{})
            spacing = pier["preset"]["frame"].get("col_spacing_y") or pier["preset"]["foundation"].get("bearing_spacing_y")
            if spacing and seats.get("bearing_and_pad_height_m") and seats.get("bearing_pad_width_m"):
                for x in (-spacing/2,spacing/2):
                    z,half = pier["frame_top_elevation"],seats["bearing_pad_width_m"]/2
                    p.drawRect(QRectF(xy(x-half,z+seats["bearing_and_pad_height_m"]),xy(x+half,z)).normalized())
        if key=="plan":
            p.setPen(_pen(theme.MUTED))
            p.drawText(area.adjusted(0,25,-8,0),Qt.AlignRight|Qt.AlignTop,"水流 → 顺槽")
        self._label_boxes = []
        if key in ("front","side"):
            self._member_dimensions(p,area,shapes,xy,pier,key)
        if key == "front" and pier.get("frame_height_m", 0) > 0:
            bottom, top = pier["foundation_top_elevation"], pier["frame_top_elevation"]
            support = ("footing", "tie", "piles", "columns")
            left = _edge_at_height(shapes, support, bottom, min)
            cap = _edge_at_height(shapes, ("cap", "columns"), top, min)
            if left is not None and cap is not None:
                left_x = max(area.left() + 14, xy(sxmin, bottom).x() - 16)
                self._dimension(p, "frame_height_m", f"H {top-bottom:.2f}", xy(left, bottom), xy(cap, top),
                                left_x, vertical=True)
            clear = pier.get("bottom_clearance_m")
            if clear is not None and pier.get("beam_tiers"):
                right = _edge_at_height(shapes, support, bottom, max)
                beam = _edge_at_height(shapes, ("beams_y", "beams_x"), bottom + clear, max)
                if right is not None and beam is not None:
                    right_x = min(area.right() - 14, xy(sxmax, bottom).x() + 16)
                    self._dimension(p, "lowest_clear_height", f"底层净高 {clear:.2f}", xy(right, bottom), xy(beam, bottom + clear),
                                    right_x, vertical=True)
        if key == "side":
            cap = next((s for s in shapes if s["kind"] == "cap"), None)
            if cap:
                points = cap["points"]
                left = min(points, key=lambda pt: (pt[0], -pt[1]))
                right = max(points, key=lambda pt: (pt[0], pt[1]))
                top_y = max(32.0, xy(0, symax).y() - 14)
                self._dimension(p, "frame.cap_depth_x", f"{right[0]-left[0]:.2f} m", xy(*left), xy(*right), top_y)
            if pier.get("piles"):
                pile = max(pier["piles"], key=lambda row: (row["x_offset"] + row["diameter"] / 2, row["length_m"]))
                edge = pile["x_offset"] + pile["diameter"] / 2
                right_x = min(area.right() - 14, xy(sxmax, pile["bottom_elevation"]).x() + 16)
                self._dimension(p, "pile_length_m", f"桩长 {pile['length_m']:.2f}", xy(edge, pile["bottom_elevation"]),
                                xy(edge, pile["top_elevation"]), right_x, vertical=True)
        if key == "plan":
            foundation = pier.get("preset", {}).get("foundation", {})
            footings = [s for s in shapes if s["kind"] == "footing"]
            if footings or pier.get("piles"):
                if footings:
                    points = min((s["points"] for s in footings),
                                 key=lambda pts: (min(y for _, y in pts), min(x for x, _ in pts)))
                    left, right = min(x for x, _ in points), max(x for x, _ in points)
                    y = min(y for _, y in points)
                    field = ("foundation.tiers" if foundation.get("tiers") else "foundation.cap_length_x"
                             if "cap_length_x" in foundation else "foundation.length_x")
                else:
                    pile = min(pier["piles"], key=lambda row: (row["y_offset"], row["x_offset"]))
                    x, y = pile["x_offset"], pile["y_offset"]
                    left, right = x - pile["diameter"]/2, x + pile["diameter"]/2
                    field = "foundation.pile_diameter"
                bot_y = min(area.bottom() - 14, xy(0, symin).y() + 16)
                label = {"foundation.cap_length_x":"承台顺长", "foundation.tiers":"板基顺长",
                         "foundation.length_x":"基础顺长","foundation.pile_diameter":"桩径"}[field]
                self._dimension(p, field, f"{label} {right-left:.2f} m", xy(left, y), xy(right, y), bot_y)
            if footings and pier.get("piles"):
                pile = min(pier["piles"],key=lambda row:(row["y_offset"],row["x_offset"]))
                x,y,d = pile["x_offset"],pile["y_offset"],pile["diameter"]
                self._dimension(p,"foundation.pile_diameter",f"桩径 {d:.2f}",xy(x-d/2,y),xy(x+d/2,y),
                                max(area.top()+41,xy(x,y).y()-12))

    def _member_dimensions(self,p,area,shapes,xy,pier,view):
        groups = [(s["kind"], s["points"]) for s in shapes if s.get("closed")]
        def bounds(points):
            xs,zs = zip(*points)
            return min(xs),max(xs),min(zs),max(zs)
        front = view=="front"
        axis = "y" if front else "x"
        columns = sorted({bounds(pts) for k,pts in groups if k=="columns"})
        def width(field, label, left, right, z, dy):
            if right>left:
                self._dimension(p,field,f"{label} {right-left:.2f}",xy(left,z),xy(right,z),
                                max(area.top()+31,min(area.bottom()-10,xy(left,z).y()+dy)))
        if columns:
            a,b,_,top = columns[0]
            width("frame.col_width_y" if front else "frame.col_depth_x","单柱横宽" if front else "单柱顺厚",a,b,top,12)
            if len(columns)>1:
                c,d,_,_ = columns[1]
                width("frame.col_spacing_"+axis,"横槽柱中心距" if front else "顺槽柱中心距",(a+b)/2,(c+d)/2,top,30)
        tiers = sorted({bounds(pts)[2] for kind,pts in groups if kind=="footing"})
        for kind,pts in groups:
            a,b,z,top = bounds(pts)
            if kind=="cap" and front:
                width("frame.cap_width_y","盖梁横宽",a,b,top,-10)
            elif kind=="footing":
                foundation = pier["preset"]["foundation"]
                tiered = bool(foundation.get("tiers"))
                dim = "width_y" if front else "length_x"
                if tiered:
                    n = tiers.index(z)
                    field = f"foundation.tiers.{n}.{dim}"
                    thick = f"foundation.tiers.{n}.thickness"
                    label = f"{n+1}阶"
                else:
                    cap = foundation["foundation_kind"]=="pile_cap"
                    field = "foundation."+("cap_" if cap else "")+dim
                    thick = "foundation."+("cap_" if cap else "")+"thickness"
                    label = "承台" if cap else "基础"
                if front or tiered:
                    width(field,label,a,b,z,12)
                if front:
                    self._dimension(p,thick,f"{top-z:.2f}",xy(b,z),xy(b,top),min(area.right()-12,xy(b,z).x()+12),True)
        piles = sorted({v[axis+"_offset"] for v in pier.get("piles",())})
        if len(piles)>1:
            width("foundation.pile_spacing_"+axis,"桩距",piles[0],piles[1],pier["piles"][0]["bottom_elevation"],12)

    def _dimension(self, p, field, text, a, b, offset, vertical=False):
        active = field == (self._hover or self.highlight)
        p.setPen(_pen(theme.WARNING if active else "#4C7186", 1.6 if active else .8))
        start, end = ((QPointF(offset,a.y()), QPointF(offset,b.y())) if vertical else
                      (QPointF(a.x(),offset), QPointF(b.x(),offset)))
        for tip, origin in ((start,a), (end,b)):
            p.drawLine(origin, tip)
            p.drawLine(tip+QPointF(-2,2), tip+QPointF(2,-2))
        p.drawLine(start, end)
        width = p.fontMetrics().horizontalAdvance(text)+7
        centre = (start+end)*.5
        boxes = getattr(self,"_label_boxes",[])
        rect_width, rect_height = (16,width) if vertical else (width,16)
        initial = QRectF(centre.x()-rect_width/2,centre.y()-rect_height/2,rect_width,rect_height)
        positions = [(along,cross) for cross in (0,18,-18,36,-36,54,-54)
                     for along in (0,16,-16,32,-32,48,-48)]
        candidates = [initial.translated(*( (cross,along) if vertical else (along,cross) ))
                      for along,cross in positions]
        # Extend the leader into the margins for a crowded column or pile view.
        for y in range(int(self._label_area.top()), int(self._label_area.bottom()-rect_height)+1, 12):
            for x in (self._label_area.left(), self._label_area.right()-rect_width):
                candidates.append(QRectF(x,y,rect_width,rect_height))
        inside = [r for r in candidates if self._label_area.contains(r)]
        if inside:
            def collisions(r):
                return (sum(r.intersects(label) for label in boxes),
                        sum(path.intersects(r) for path in self._drawing_paths))
            shifted = min(inside,key=collisions).center()
            if shifted != centre:
                p.drawLine(centre,shifted)
            centre = shifted
        boxes.append(QRectF(centre.x()-rect_width/2,centre.y()-rect_height/2,rect_width,rect_height))
        if vertical:
            p.save()
            p.translate(centre)
            p.rotate(-90)
            rect = QRectF(-width/2, -8, width, 16)
            hit = p.transform().mapRect(rect)
        else:
            rect = QRectF(centre.x()-width/2, centre.y()-8, width, 16)
            hit = rect
        p.fillRect(rect,QColor(theme.CARD))
        p.drawText(rect,Qt.AlignCenter,text)
        if vertical:
            p.restore()
        path = QPainterPath()
        path.addRect(hit)
        self.hits.append((field,path))
        self.dimension_hits.append((field,path))

    def _draw_profile(self, p):
        entries = sorted(enumerate(self.piers), key=lambda item: item[1]["station"])
        samples = self.site_profile or [(r["station"],r.get("invert_elevation",r["frame_top_elevation"]),r["ground_elevation"]) for _,r in entries]
        x0, x1 = samples[0][0], samples[-1][0]
        zs = [z for _,row in entries for z in (row["frame_top_elevation"],row["foundation_bottom_elevation"],
              *(pile["bottom_elevation"] for pile in row.get("piles", [])))]
        zs += [z for _,invert,ground in samples for z in (invert,ground) if z is not None]
        depth = max((r.get("geology",{}).get("strong_bottom_depth_m") or 0 for _,r in entries),default=0)
        zs.extend(z-depth for _,_,z in samples if z is not None)
        if self.body_outline:
            zs.append(max(inv for _,inv,_ in samples)+max(z for _,z in self.body_outline))
        z0, z1 = min(zs), max(zs)
        margin = min(25, self.width() * .05)
        area = QRectF(0, 0, self.width(), self._plot_height()).adjusted(max(margin, 70) if self.width() > 520 else margin, 38, -margin, -26)
        def page_x(st):
            fraction = (st-x0)/(x1-x0) if x1>x0 else .5
            return area.left() + fraction * area.width()
        labels = self._profile_labels(entries, page_x, p.fontMetrics())
        line_height = p.fontMetrics().height() + 2
        if any(lane == 1 for _, _, _, lane in labels):
            area.adjust(0, 0, 0, -line_height)
        def xy(st, z):
            return QPointF(page_x(st), area.bottom()-(z-z0)/max(z1-z0,.2)*area.height())
        for zone in self.q4_zones:
            a,b = max(x0,zone["station_start"]),min(x1,zone["station_end"])
            if a<b:
                p.fillRect(QRectF(xy(a,z1),xy(b,z0)),QColor("#F4F0E7"))
        geology = [(r["station"],r["geology"]) for _,r in entries if r.get("geology")]
        for kind,key in (("ground",None),("strong_top","strong_top_depth_m"),("weak_top","strong_bottom_depth_m")):
            if key and not geology:
                continue
            p.setPen(_pen(_LINES[kind],1.3 if key is None else 1,Qt.DashLine if key else Qt.SolidLine))
            trace = QPolygonF()
            depths = (np.interp([s for s,_,_ in samples],[s for s,_ in geology],[g.get(key) or 0 for _,g in geology])
                      if key else np.zeros(len(samples)))
            for (st,_,ground),dz in zip(samples,depths):
                if ground is None:
                    if trace.size()>1:
                        p.drawPolyline(trace)
                    trace = QPolygonF()
                    continue
                trace.append(xy(st,ground-dz))
            if trace.size()>1:
                p.drawPolyline(trace)
        body = [(st,z) for st,z,_ in samples if not self.body_bounds or self.body_bounds[0]-1e-6<=st<=self.body_bounds[1]+1e-6]
        p.setPen(_pen("#608396",1.3))
        if self.body_outline and body:
            lower,upper = min(z for _,z in self.body_outline),max(z for _,z in self.body_outline)
            p.setBrush(QColor("#D7E8EC"))
            p.drawPolygon(QPolygonF([xy(s,z+upper) for s,z in body]+[xy(s,z+lower) for s,z in reversed(body)]))
            p.setBrush(Qt.NoBrush)
        else:
            p.drawPolyline(QPolygonF([xy(st,z) for st,z in body]))
        for a,b in zip(self.span_bounds,self.span_bounds[1:]):
            cap = QRectF(page_x(a),20,page_x(b)-page_x(a),18)
            caption = f"{b-a:.1f} m"
            if cap.width()>p.fontMetrics().horizontalAdvance(caption)+4:
                p.drawText(cap,Qt.AlignCenter,caption)
        for z in np.linspace(z0,z1,4):
            y = xy(x0,z).y()
            if self.width()>520:
                p.setPen(_pen(theme.MUTED,.7))
                p.drawLine(QPointF(2,y),QPointF(8,y))
                p.drawText(QRectF(1,y-17,62,16),Qt.AlignLeft,f"{z:.1f} m")
        for i, row in entries:
            x = row["station"]
            top = xy(x,row["frame_top_elevation"])
            _,color = _preset_style(row)
            p.setBrush(QColor(color))
            p.setPen(_pen(theme.PRIMARY if i==self.selected else color, 1.4 if i==self.selected else .7))
            for shape in row.get("contours",{}).get("side",[]):
                if shape.get("closed"):
                    polygon = QPolygonF([xy(x+offset,z) for offset,z in shape["points"]])
                    bounds = polygon.boundingRect()
                    if bounds.width()<1.7 and bounds.height()>1.7:
                        p.drawRect(QRectF(bounds.center().x()-.85,bounds.top(),1.7,bounds.height()))
                    else:
                        p.drawPolygon(polygon)
            self._profile_hits.append((i,top.x()))
        for i, text, rect, lane in labels:
            p.setPen(QColor(theme.PRIMARY if i == self.selected else theme.INK))
            p.drawText(rect.translated(0, area.bottom() + 4 + lane * line_height), Qt.AlignCenter, text)
        p.setPen(QColor(theme.INK))
        p.drawText(QRectF(0,2,self.width(),21),Qt.AlignCenter,"全线纵剖总装图" if entries else "槽底高程与原地面纵剖")

    def _profile_labels(self, entries, page_x, metrics):
        # Give the selected pier and its neighbours the first choice of rows.
        # All piers remain selectable at their stations.
        bounds = []
        for i, row in entries:
            text = metrics.elidedText(str(row.get("label", i + 1)), Qt.ElideRight, self.width() - 12)
            width = metrics.horizontalAdvance(text) + 2
            left = min(max(4.0, page_x(row["station"]) - width / 2), self.width() - 4.0 - width)
            bounds.append((i, text, QRectF(left, 0, width, metrics.height())))
        if 0 <= self.selected < len(self.piers):
            selected_x = page_x(self.piers[self.selected]["station"])
            bounds.sort(key=lambda item: (item[0] != self.selected, abs(item[2].center().x() - selected_x)))
        gap = 4
        occupied = [[], []]
        labels = []
        for i, text, rect in bounds:
            for lane, used in enumerate(occupied):
                if any(rect.intersects(previous) for previous in used):
                    continue
                labels.append((i, text, rect, lane))
                used.append(rect.adjusted(-gap, 0, gap, 0))
                break
        return labels

    def _hit(self, point):
        if self.property("readOnly"):
            return None
        for field,path in reversed(self.dimension_hits):
            if path.contains(point):
                return field
        return next((key for key, path in reversed(self.hits) if path.contains(point)), None)

    def _pier_at(self, point):
        if self._profile_hits and 30 <= point.y() < self._plot_height():
            idx, px = min(self._profile_hits, key=lambda item: abs(item[1]-point.x()))
            if abs(point.x()-px) <= 15:
                return idx
        return None

    def mouseMoveEvent(self, event):
        self._hover = self._hit(event.position())
        pier = self._pier_at(event.position())
        selectable = self._hover or pier is not None
        self.setCursor(Qt.PointingHandCursor if selectable else Qt.ArrowCursor)
        if self.property("readOnly"):
            self.setToolTip("单击切换查看墩，双击编辑排架与基础" if pier is not None else "")
        self.update()

    def leaveEvent(self, event):
        self._hover = None
        self.unsetCursor()
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            field = self._hit(event.position())
            index = self._pier_at(event.position())
            if field:
                self.parameterRequested.emit(field)
            elif index is not None:
                self.pierRequested.emit(index)

    def mouseDoubleClickEvent(self,event):
        if event.button()==Qt.LeftButton:
            index = self._pier_at(event.position())
            if index is not None:
                self.pierActivated.emit(index)
                return
        super().mouseDoubleClickEvent(event)
