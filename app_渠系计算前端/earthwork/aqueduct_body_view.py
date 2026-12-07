"""交互式槽身横断面与当前跨布置图。坐标以槽内底为高程零点，单位 m。"""
from dataclasses import dataclass
from bisect import bisect_right
from itertools import accumulate
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from 土石方计算.services.section_scheme_bindings import format_station
from . import theme
from 土石方计算.services.aqueduct_body import body_height


class BodySpanNavigator(QWidget):
    spanRequested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ends = []
        self.current = -1
        self.setMouseTracking(True)
        self.setFixedHeight(28)
        self.setAccessibleName("全槽分跨导航")
        self.setToolTip("点击跨度定位逐跨平面和工程量")
        self.setCursor(Qt.PointingHandCursor)

    def set_spans(self, rows):
        self.ends = list(accumulate(row["station_end"]-row["station_start"] for row in rows))
        self.indices = [row["span_index"] for row in rows]
        self.labels = [f"{row['span_index']}# · {row['span']:.3f}".rstrip("0").rstrip(".")+" m" for row in rows]
        self.update()

    def paintEvent(self, event):
        if not self.ends:
            return
        painter = QPainter(self)
        start = 0.
        for i, end in enumerate(self.ends):
            right = end / self.ends[-1] * self.width()
            rect = QRectF(start, 1, right-start, self.height()-2)
            painter.setBrush(QColor("#326E7C" if i == self.current else "#E6EEF1"))
            painter.setPen(QColor("white"))
            painter.drawRect(rect)
            label = self.labels[i]
            if painter.fontMetrics().horizontalAdvance(label)+3 >= rect.width():
                label = label.replace(" · ", " ").replace(" m", "m")
            if painter.fontMetrics().horizontalAdvance(label)+3 >= rect.width():
                label = f"{self.indices[i]}#"
            if painter.fontMetrics().horizontalAdvance(label)+3 < rect.width():
                painter.setPen(QColor("white" if i == self.current else "#33515D"))
                painter.drawText(rect, Qt.AlignCenter, label)
            start = right

    def mousePressEvent(self, event):
        if self.ends and event.button() == Qt.LeftButton:
            self.spanRequested.emit(self._index_at(event.position().x()))
        super().mousePressEvent(event)

    def _index_at(self, x):
        at = x / max(1, self.width()) * self.ends[-1]
        return min(bisect_right(self.ends, at), len(self.ends)-1)

    def mouseMoveEvent(self, event):
        if self.ends:
            self.setToolTip(self.labels[self._index_at(event.position().x())])
        super().mouseMoveEvent(event)


_SHELL = "#3B6375"
_TIE = "#25756E"
_RIB = "#667D90"
_HAUNCH = "#C78D43"
_JOINT = "#776C7E"
_HIGHLIGHT = theme.WARNING
_HIGHLIGHT_FILL = "#FFF1DB"
_WATER = (
    ("h_design", "设计水位", "#1976D2", Qt.DashLine),
    ("h_increased", "加大水位", "#08798B", Qt.DashDotLine),
)
_CUT_TITLE = {"standard": "标准横断面", "start_rib": "起端端肋横断面", "end_rib": "末端端肋横断面"}


@dataclass
class _Dimension:
    key: str
    caption: str
    a: tuple
    b: tuple
    side: int


def _section_dimensions(p, cut, has_ties):
    """Each pair of endpoints is in the same local coordinates as body_section_outline."""
    r, f, wall = p["R"], p["Straight"], p["Wall"]
    top = body_height(p)
    dims = []

    def add(key, title, a, b, side):
        dims.append(_Dimension(key, f"{title} {p[key]:g}", a, b, side))

    if "B" in p:
        add("B", "净宽 B", (-r, top), (r, top), -1)
        add("Straight", "净高 H", (r, 0), (r, top), 1)
        if p["InnerChamfer"]:
            add("InnerChamfer", "内倒角宽", (-r, p["InnerChamfer"]*math.tan(math.radians(p["ChamferAngle"]))),
                (-r+p["InnerChamfer"], 0), -1)
    else:
        add("R", "内半径 R", (0, r), (-r / math.sqrt(2), r * (1 - 1 / math.sqrt(2))), -1)
        add("Straight", "直段高", (r, r), (r, top), 1)
    if has_ties:
        add("TieH", "拉杆高", (0, top), (0, top - p["TieH"]), 1)
    end = "_2" if cut == "end_rib" and not p["EndLink"] else ""
    if cut != "standard" and p["EndOn" + end]:
        wing = p["Wing_R" if not p["SideLink"] else "Wing"]
        extra = p["HaunchT" + end] if p["HaunchL" + end] else 0.
        x = r + (wing if p["TopBeamOn"] else wall + extra)
        x_left = -r - (p["Wing"] if p["TopBeamOn"] else wall + extra)
        shoulder = top - p["EndH1" + end]
        base = shoulder - p["EndH2" + end]
        foot = p["EndBottom" + end] / 2
        center = p["EndCenter" + end] / 2
        bevel = p["EndChamfer" + end]
        step = base + p["EndStep" + end]
        add("EndH1" + end, "上直段高", (x_left, top), (x_left, shoulder), -1)
        add("EndH2" + end, "下斜段高", (x, shoulder), (foot, base), 1)
        add("EndBottom" + end, "肋底总宽", (-foot, base), (foot, base), -1)
        add("EndCenter" + end, "肋底中段宽", (-center, step), (center, step), 1)
        add("EndChamfer" + end, "倒角宽", (-center - bevel, base), (-center, step), -1)
        add("EndStep" + end, "台阶高", (center, step), (center + bevel, base), 1)
        return dims

    z_wall = top/2 if "B" in p else r
    add("Wall", "槽壁厚", (r, z_wall), (r + wall, z_wall), 1)
    bottom = "BottomT" if p["BottomOn"] else "Wall"
    add(bottom, "槽底厚", (0, 0), (0, -p[bottom]), -1)
    if p["BottomOn"] and "B" not in p:
        half = p["BottomFlat"] / 2
        add("BottomFlat", "底平段宽", (-half, -p[bottom]), (half, -p[bottom]), 1)
    if p["TopBeamOn"]:
        for side in (-1, 1):
            suffix = "_R" if side == 1 and not p["SideLink"] else ""
            def at(width, drop=0.):
                return side * (r + width), top - drop

            wing, walk, slab, h1, h2 = (p[key + suffix] for key in ("Wing", "WalkIn", "WalkT", "LipH1", "LipH2"))
            # For linked sides spread the five shared dimensions over the two sides.
            if side == -1 or not p["SideLink"]:
                add("Wing" + suffix, "外挑总宽", at(0), at(wing), side)
                add("WalkIn" + suffix, "人行板内挑", at(0), at(-walk), side)
                if walk:
                    add("WalkT" + suffix, "人行板厚", at(-walk), at(-walk, slab), side)
            if side == 1 or not p["SideLink"]:
                add("LipH1" + suffix, "顶梁直边高", at(wing), at(wing, h1), side)
                add("LipH2" + suffix, "顶梁斜边高", at(wing, h1), at(wall, h1 + h2), side)
    return dims


def _tick(painter, point):
    painter.drawLine(point + QPointF(-2.4, 2.4), point + QPointF(2.4, -2.4))


def _pen(color, width=1., style=Qt.SolidLine):
    return QPen(QColor(color), width, style)


class AqueductBodyView(QWidget):
    parameterRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(330, 265)
        self.setAccessibleName("槽身横断面与当前跨平面")
        self.setMouseTracking(True)
        self._outline = []
        self._parameters = {}
        self._span = {}
        self._hydraulics = {}
        self._cut = "standard"
        self._prefix = "K"
        self._selected = self._hover = None
        self._hits = []
        self._plan_hits = []

    def show_geometry(self, outline, parameters, span, section="standard", hydraulics=None, *, station_prefix="K"):
        self._outline = outline
        self._parameters = parameters
        self._span = span
        self._cut = section
        self._hydraulics = hydraulics or {}
        self._prefix = station_prefix
        self._hits.clear()
        self._plan_hits.clear()
        self._hover = None
        self.unsetCursor()
        self._fit_label_rows()
        self.update()

    def set_highlighted_parameter(self, key):
        if key != self._selected:
            self._selected = key
            self.update()

    def _active(self, key):
        return key == (self._hover or self._selected)

    def _drawing_font(self):
        font = QFont(self.font())
        font.setPixelSize(12)
        return font

    def _fit_label_rows(self):
        if not self._outline:
            self.setMinimumHeight(265)
            return
        metrics = QFontMetrics(self._drawing_font())
        dims = _section_dimensions(self._parameters, self._cut, bool(self._span.get("tie_count")))
        rows = max(sum(d.side == side for d in dims) for side in (-1, 1))
        footer = self._plan_height(metrics) if self._span else 0
        self.setMinimumHeight(max(265, 52 + rows * (metrics.height() + 3) + footer))

    def resizeEvent(self, event):
        if event.size().width() != event.oldSize().width():
            self._fit_label_rows()
        super().resizeEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme.CARD))
        self._hits.clear()
        self._plan_hits.clear()
        if not self._outline:
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(self.rect(), Qt.AlignCenter, "输入截面和布跨参数以查看构造图")
            return
        painter.setFont(self._drawing_font())
        header_bottom = self._paint_header(painter)
        footer_height = self._plan_height(painter.fontMetrics()) if self._span else 0
        section_bottom = self.height() - footer_height
        self._paint_section(painter, header_bottom, section_bottom)
        if self._span:
            self._paint_plan(painter, section_bottom)

    def _levels(self):
        for key, caption, color, style in _WATER:
            level = self._hydraulics.get(key)
            if isinstance(level, (float, int)) and math.isfinite(level) and level > 0:
                yield level, caption, color, style

    def _paint_header(self, painter):
        title = _CUT_TITLE[self._cut] + "（m）"
        painter.setPen(QColor(theme.INK))
        painter.drawText(QPointF(10, 18), title)
        levels = list(self._levels())
        if not levels:
            return 30
        metrics = painter.fontMetrics()
        labels = [f"{caption} {level:.2f} m" for level, caption, _, _ in levels]
        widths = [metrics.horizontalAdvance(label) + 27 for label in labels]
        stacked = self.width() < metrics.horizontalAdvance(title) + sum(widths) + 25
        x = 10 if stacked else self.width() - sum(widths)
        y = 34 if stacked else 14
        for (_, _, color, style), label, width in zip(levels, labels, widths):
            painter.setPen(_pen(color, 1.6, style))
            painter.drawLine(QPointF(x, y), QPointF(x + 12, y))
            painter.setPen(QColor(color))
            painter.drawText(QPointF(x + 16, y + 4), label)
            x += width
        return y + 14

    def _paint_section(self, painter, top, bottom):
        p = self._parameters
        has_ties = bool(self._span.get("tie_count"))
        dims = _section_dimensions(p, self._cut, has_ties)
        metrics = painter.fontMetrics()
        xmin = min(x for x, _ in self._outline)
        xmax = max(x for x, _ in self._outline)
        zmin = min(z for _, z in self._outline)
        zmax = max(max(z for _, z in self._outline), *(level for level, *_ in self._levels()), p["R"])
        sides = [[d for d in dims if d.side == side] for side in (-1, 1)]
        left, right = [max(metrics.horizontalAdvance(d.caption) for d in column) + 23 for column in sides]
        drawing = QRectF(left, top + 12, max(1, self.width() - left - right), max(1, bottom - top - 26))
        scale = min(drawing.width() / (xmax - xmin), drawing.height() / (zmax - zmin))
        center = drawing.center()

        def project(x, z):
            return QPointF(center.x() + (x - (xmin + xmax) / 2) * scale,
                           center.y() - (z - (zmin + zmax) / 2) * scale)

        path = QPainterPath(project(*self._outline[0]))
        for point in self._outline[1:]:
            path.lineTo(project(*point))
        path.closeSubpath()
        painter.setPen(_pen(_SHELL, 1.6))
        painter.setBrush(QColor("#CEE0E3"))
        painter.drawPath(path)
        painter.setPen(_pen("#A6B3BB", .8, Qt.DashDotLine))
        painter.drawLine(project(0, zmax), project(0, zmin))
        r, crest = p["R"], body_height(p)
        if self._active("R"):
            painter.setPen(_pen(_HIGHLIGHT, 2))
            painter.drawArc(QRectF(project(-r, 2 * r), project(r, 0)), 180 * 16, 180 * 16)
        if has_ties:
            # The service subtracts the walkways from the tie cross section.
            tie_rect = QRectF(project(-r, crest), project(r, crest - p["TieH"]))
            tie_path = QPainterPath()
            tie_path.addRect(tie_rect)
            painter.setPen(_pen(_HIGHLIGHT if self._active("TieH") else _TIE, 1))
            painter.setBrush(QColor(_HIGHLIGHT_FILL if self._active("TieH") else "#84B8AE"))
            painter.drawPath(tie_path.subtracted(path))
        for level, _, color, style in self._levels():
            half = math.sqrt(max(0., 2 * r * level - level**2)) if level < r else r
            if "B" in p:
                half = r - max(0., p["InnerChamfer"] - level/math.tan(math.radians(p["ChamferAngle"])))
            left_water, right_water = -half, half
            if p["TopBeamOn"] and level <= crest:
                for sign, suffix in ((-1, ""), (1, "" if p["SideLink"] else "_R")):
                    if level >= crest - p["WalkT" + suffix]:
                        if sign == -1:
                            left_water += p["WalkIn" + suffix]
                        else:
                            right_water -= p["WalkIn" + suffix]
            painter.setPen(_pen(color, 1.6, style))
            painter.drawLine(project(left_water, level), project(right_water, level))

        bounds = QRectF(project(xmin, zmax), project(xmax, zmin))
        for column in sides:
            self._paint_dimensions(painter, column, project, bounds, top, bottom)

    def _paint_dimensions(self, painter, dims, project, bounds, top, bottom):
        """Route the labels outside the concrete silhouette, preserving their vertical order."""
        left = dims[0].side < 0
        metrics = painter.fontMetrics()
        labels = []
        for dim in dims:
            a, b = project(*dim.a), project(*dim.b)
            anchor = b if dim.key == "R" else (a + b) / 2
            if dim.key == "Wall" and not left:
                # Leave a narrow gap below the springline extension of the straight-height dimension.
                anchor = b + QPointF(0, 6)
            labels.append((anchor.y(), dim, anchor, a, b))
        labels.sort(key=lambda label: label[0])
        height = min(metrics.height() + 3, (bottom - top) / len(labels))
        # Lay out from the natural anchor, then sweep backwards to fit the bottom margin.
        centers = []
        for target_y, *_ in labels:
            centers.append(max(target_y, centers[-1] + height if centers else top + height / 2))
        limit = bottom - height / 2 - 2
        for i in reversed(range(len(centers))):
            centers[i] = min(centers[i], limit)
            limit = centers[i] - height
        for lane, ((_, dim, anchor, a, b), y) in enumerate(zip(labels, centers)):
            active = self._active(dim.key)
            color = _HIGHLIGHT if active else "#9AADB5"
            label_width = metrics.horizontalAdvance(dim.caption) + 6
            x = 6 if left else self.width() - label_width - 6
            box = QRectF(x, y - height / 2, label_width, height)
            end = QPointF(box.right() if left else box.left(), y)
            rail_offset = 4 + lane % 3 * 3
            elbow = QPointF(bounds.left() - rail_offset if left else bounds.right() + rail_offset, y)
            if dim.key == "R":
                painter.setPen(_pen(color, 1))
                painter.drawLine(a, b)
                _tick(painter, b)
            else:
                vertical = abs(a.y() - b.y()) > abs(a.x() - b.x())
                if dim.key.startswith(("EndH", "EndStep", "LipH")):
                    vertical = True
                elif dim.key.startswith("EndChamfer"):
                    vertical = False
                springline_wall = dim.key == "Wall" and not left
                if springline_wall:
                    d1, d2 = QPointF(a.x(), anchor.y()), anchor
                elif vertical:
                    d1, d2 = QPointF(elbow.x(), a.y()), QPointF(elbow.x(), b.y())
                else:
                    rail = bounds.top() - rail_offset if anchor.y() < bounds.center().y() else bounds.bottom() + rail_offset
                    d1, d2 = QPointF(a.x(), rail), QPointF(b.x(), rail)
                painter.setPen(_pen(_HIGHLIGHT if active else "#BECAD0", .7, Qt.DotLine))
                painter.drawLine(a, d1)
                painter.drawLine(b, d2)
                painter.setPen(_pen(color, 1.2 if active else .7))
                painter.drawLine(d1, d2)
                _tick(painter, d1)
                _tick(painter, d2)
                if springline_wall:
                    # Lead out from the outer face, keeping the bend below the upper beam dimensions.
                    anchor = d2 + QPointF(4, 0)
                    painter.drawLine(d2, anchor)
                    bend = min(abs(y - anchor.y()), max(4., bounds.right() - anchor.x() - 3))
                    elbow = QPointF(min(end.x(), anchor.x() + bend), y)
                else:
                    anchor = (d1 + d2) / 2
            painter.setPen(_pen(color, 1.5 if active else .75))
            painter.drawLine(anchor, elbow)
            painter.drawLine(elbow, end)
            if active:
                painter.setPen(_pen(_HIGHLIGHT, 2))
                painter.drawLine(a, b)
                painter.fillRect(box, QColor(_HIGHLIGHT_FILL))
            painter.setPen(QColor(_HIGHLIGHT if active else theme.INK))
            painter.drawText(box, Qt.AlignCenter, dim.caption)
            self._hits.append((box, dim.key))

    def _plan_legend(self):
        p = self._parameters
        full = [("Joint", f"单端半缝 {p['Joint'] / 2:g}（每跨接缝 ÷ 2）", _JOINT)]
        for is_end, suffix in ((False, ""), (True, "_2")):
            if is_end and p["EndLink"]:
                continue
            prefix = ("末" if is_end else "起") if not p["EndLink"] else ""
            if p["EndOn" + suffix]:
                full.append(("EndT" + suffix, f"{prefix}肋厚 {p['EndT' + suffix]:g}", _RIB))
            if p["HaunchL" + suffix] and p["HaunchT" + suffix]:
                full.append(("HaunchL" + suffix, f"{prefix}加腋长 {p['HaunchL' + suffix]:g}", _HAUNCH))
                full.append(("HaunchT" + suffix, f"{prefix}加厚 {p['HaunchT' + suffix]:g}", _HAUNCH))
        if self._span.get("tie_count"):
            full.append(("TieW", f"拉杆宽 {p['TieW']:g}", _TIE))
        return full

    def _legend_rows(self, metrics):
        x, line = 10, 0
        for key, label, color in self._plan_legend():
            width = metrics.horizontalAdvance(label) + 22
            if x + width > self.width() - 5 and x > 10:
                x, line = 10, line + 1
            yield key, label, color, x, line, width
            x += width

    def _plan_height(self, metrics):
        rows = 1 + max((line for *_, line, width in self._legend_rows(metrics)), default=-1)
        return 76 + 19 * rows

    def _paint_plan(self, painter, top):
        row, p = self._span, self._parameters
        length = row["net_length"]
        painter.setPen(_pen(theme.BORDER))
        painter.drawLine(QPointF(8, top), QPointF(self.width() - 8, top))
        index = row.get("span_index", 1)
        start = row.get("span_start", row.get("station_start"))
        end = row.get("span_end", row.get("station_end"))
        stations = ""
        if start is not None and end is not None:
            stations = f"  {format_station(start, self._prefix, fixed_precision=True)} ～ {format_station(end, self._prefix, fixed_precision=True)}"
        title = f"第 {index} 跨平面" + stations
        painter.setPen(QColor(theme.INK))
        painter.drawText(QPointF(10, top + 16), title)
        info = f"净长 {length:g} m  ·  拉杆 {row['tie_count']} 根"
        metrics = painter.fontMetrics()
        if metrics.horizontalAdvance(title + info) > self.width() - 32:
            painter.drawText(QPointF(10, top + 32), info)
            plan_top = top + 37
        else:
            painter.drawText(QPointF(self.width() - metrics.horizontalAdvance(info) - 10, top + 16), info)
            plan_top = top + 27
        nominal = QRectF(12, plan_top, self.width() - 24, top + 68 - plan_top)
        joint = row.get("joint", p["Joint"])
        k = nominal.width() / (length + joint)
        half_gap = joint * k / 2
        plan = nominal.adjusted(half_gap, 0, -half_gap, 0)
        painter.setBrush(QColor("#E8F0F1"))
        painter.setPen(_pen(_SHELL))
        painter.drawRect(plan)
        # Top projection of the two walkways, including independent right-side dimensions.
        right_suffix = "" if p["SideLink"] else "_R"
        outer_left, outer_right = (
            p["Wing" + suffix] if p["TopBeamOn"] else p["Wall"] for suffix in ("", right_suffix))
        walk_left, walk_right = (
            p["WalkIn" + suffix] if p["TopBeamOn"] else 0. for suffix in ("", right_suffix))
        transverse_scale = plan.height() / (2 * p["R"] + outer_left + outer_right)
        opening = plan.adjusted(0, (walk_left + outer_left) * transverse_scale,
                                0, -(walk_right + outer_right) * transverse_scale)
        painter.setBrush(QColor("#F9FCFC"))
        painter.setPen(_pen("#90A7B1", .8))
        painter.drawRect(opening)
        for at_end in (False, True):
            suffix = "_2" if at_end and not p["EndLink"] else ""
            sign = -1 if at_end else 1
            edge = plan.right() if at_end else plan.left()
            rib = p["EndT" + suffix] if p["EndOn" + suffix] else 0.
            tip = edge + sign * rib * k
            color = _HIGHLIGHT if self._active("EndT" + suffix) else _RIB
            if rib:
                block = QRectF(QPointF(edge, plan.top()), QPointF(tip, plan.bottom())).normalized()
                painter.fillRect(block, QColor(color))
                under = block.intersected(opening)
                tint = QColor(color)
                tint.setAlpha(65)
                painter.fillRect(under, QColor("#F9FCFC"))
                painter.fillRect(under, tint)
                self._plan_hits.append((block, "EndT" + suffix))
            run, thick = p["HaunchL" + suffix], p["HaunchT" + suffix]
            if run and thick:
                heel = tip + sign * run * k
                gradient = QLinearGradient(tip, plan.center().y(), heel, plan.center().y())
                selected = self._active("HaunchT" + suffix) or self._active("HaunchL" + suffix)
                gradient.setColorAt(0, QColor(_HIGHLIGHT if selected else "#DEA959"))
                gradient.setColorAt(1, QColor(_HIGHLIGHT_FILL if selected else "#F4E6D1"))
                block = QRectF(QPointF(tip, plan.top()), QPointF(heel, plan.bottom())).normalized()
                painter.fillRect(block, gradient)
                painter.fillRect(block.intersected(opening), QColor(255, 255, 255, 150))
                # The outside face at springline tapers back to the ordinary wall.
                painter.setPen(_pen(_HIGHLIGHT if selected else "#8C622E", 1.2))
                for direction, side_width, side_y in ((1, outer_left, plan.top()), (-1, outer_right, plan.bottom())):
                    wall_y = side_y + direction * (side_width - p["Wall"]) * transverse_scale
                    painter.drawLine(QPointF(tip, wall_y - direction * thick * transverse_scale), QPointF(heel, wall_y))
                self._plan_hits.append((block, "HaunchL" + suffix))
        mode = p["TieMode"]
        layout_key = "TiePitch" if mode in (1, 3) else "TiePositions" if mode == 2 else "TieN"
        count = row["tie_count"]
        centers = row["tie_positions"]
        for i, x in enumerate(centers):
            width = max(1., p["TieW"] * k)
            tie = QRectF(plan.left() + x * k - width / 2, opening.top(), width, opening.height())
            selected = (self._active(layout_key) or self._active("TieW") or self._active("TieH")
                        or i == 0 and self._active("TieEdge") or i == count - 1 and self._active("TieEndEdge"))
            painter.fillRect(tie, QColor(_HIGHLIGHT if selected else _TIE))
            self._plan_hits.append((tie, "TieW"))
        if joint:
            color = _HIGHLIGHT if self._active("Joint") else _JOINT
            for side in (-1, 1):
                edge = nominal.left() if side == -1 else nominal.right()
                face = plan.left() if side == -1 else plan.right()
                gap = QRectF(QPointF(edge, plan.top()), QPointF(face, plan.bottom())).normalized()
                painter.fillRect(gap, QColor(_HIGHLIGHT_FILL if self._active("Joint") else "#F1EDF4"))
                painter.setPen(_pen(color, 1, Qt.DashLine))
                painter.drawLine(QPointF(edge, plan.top() - 3), QPointF(edge, plan.bottom() + 3))
                # The station and concrete face may be less than one pixel apart.
                _tick(painter, QPointF((edge + face) / 2, plan.top()))
                self._plan_hits.append((gap.adjusted(-2, 0, 2, 0), "Joint"))
        for key, label, color, x, line, width in self._legend_rows(metrics):
            box = QRectF(x, top + 72 + line * 19, width - 3, 17)
            if self._active(key):
                painter.fillRect(box, QColor(_HIGHLIGHT_FILL))
                color = _HIGHLIGHT
            painter.fillRect(QRectF(x + 2, box.center().y() - 3, 7, 6), QColor(color))
            painter.setPen(QColor(theme.INK))
            painter.drawText(box.adjusted(13, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, label)
            self._hits.append((box, key))

    def _key_at(self, point):
        for rect, key in self._hits:
            if rect.contains(point):
                return key
        for rect, key in reversed(self._plan_hits):
            if rect.contains(point):
                return key
        return None

    def mouseMoveEvent(self, event):
        key = self._key_at(event.position())
        if key != self._hover:
            self._hover = key
            self.setCursor(Qt.PointingHandCursor if key else Qt.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover = None
        self.unsetCursor()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            key = self._key_at(event.position())
            if key:
                self.set_highlighted_parameter(key)
                self.parameterRequested.emit(key)
                event.accept()
                return
        super().mousePressEvent(event)
