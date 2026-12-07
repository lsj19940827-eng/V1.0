"""Paper-clearance geometry for aqueduct annotation placement and DXF readback."""
from collections import Counter
import math

from ezdxf.disassemble import make_primitive
from ezdxf.path import make_path
from shapely.geometry import LineString, Polygon
from shapely.strtree import STRtree


def annotation_box(text, margin_ratio=.16):
    """Reserve the oriented MTEXT rectangle, background and a 0.40 mm paper gap at 2.5 mm height."""
    corners = [(p.x, p.y) for p in make_primitive(text).vertices()]
    return Polygon(corners).buffer(text.dxf.char_height * margin_ratio, join_style="mitre")


def annotation_strokes(entity, tolerance):
    """Yield the visible strokes/fills in model coordinates, with arcs to tolerance."""
    kind = entity.dxftype()
    if kind == "LINE":
        yield LineString([entity.dxf.start.vec2, entity.dxf.end.vec2])
    elif kind == "LWPOLYLINE" and not entity.has_arc:
        points = list(entity.get_points("xy"))
        if len(points) >= 2:
            yield LineString(points + [points[0]] if entity.closed else points)
    elif kind in {"LWPOLYLINE", "ARC", "CIRCLE"}:
        points = [p.vec2 for p in make_path(entity).flattening(tolerance)]
        if len(points) >= 2:
            yield LineString(points)
    elif kind in {"SOLID", "TRACE"}:
        yield Polygon([p.vec2 for p in entity.wcs_vertices()])
    elif kind == "INSERT":
        for part in entity.virtual_entities():
            yield from annotation_strokes(part, tolerance)
    elif kind == "HATCH":
        from ezdxf.render.hatching import hatch_entity
        for a, b in hatch_entity(entity, jiggle_origin=False):
            yield LineString([a.vec2, b.vec2])


def dimension_clearance(members, scale):
    """Check each note and native dimension against the other text and all visible strokes."""
    labels, strokes, owners = [], [], []
    checks = Counter()
    for member in members:
        native = member.dxftype() == "DIMENSION"
        parts = member.get_geometry_block() if native else (member,)
        for part in parts:
            if part.dxftype() == "MTEXT":
                labels.append((member, annotation_box(part), part.plain_text()))
            else:
                for geometry in annotation_strokes(part, scale * .00001):
                    strokes.append(geometry)
                    owners.append(member)

    stroke_index = STRtree(strokes)
    label_index = STRtree([box for _, box, _ in labels])
    conflicts = []
    for i, (owner, box, text) in enumerate(labels):
        if owner.dxftype() == "DIMENSION":
            checks["checked_dimensions"] += 1
        for j in label_index.query(box, predicate="intersects"):
            other = labels[j][0]
            if j > i:
                conflicts.append((owner.dxf.handle, text, "文字", other.dxf.handle))
        for j in stroke_index.query(box, predicate="intersects"):
            other = owners[j]
            role = ("自身尺寸" if other is owner else "相邻尺寸") if other.dxftype() == "DIMENSION" else other.dxf.layer
            conflicts.append((owner.dxf.handle, text, role, other.dxf.handle))
    checks["checked_strokes"] = len(strokes)
    checks["checked_texts"] = len(labels)
    return checks, conflicts


def verify_pile_length_reference(dims, pier, key, shift):
    """Read back the outer pile contact points and the two visible witness lines."""
    axis = "y_offset" if key == "front" else "x_offset"
    pile = max(pier["piles"], key=lambda p: p[axis] + .5 * p["diameter"])
    edge = shift + pile[axis] + .5 * pile["diameter"]
    length_dims = [d for d in dims if d.dxf.text == "L <>"]
    name = f'{pier["label"]} {key}'
    if len(length_dims) != 1:
        raise ValueError(f"{name} 缺少唯一的桩长尺寸")
    dim = length_dims[0]
    endpoints = sorted((dim.dxf.defpoint2, dim.dxf.defpoint3), key=lambda p: p.y)
    for endpoint, z in zip(endpoints, (pile["bottom_elevation"], pile["top_elevation"])):
        if math.dist((endpoint.x, endpoint.y), (edge, z)) > 1e-7:
            raise ValueError(f"{name} 桩长定义点不在最外侧桩边")
        # DIMEXO is the clearance intentionally left at the measured object.
        gap = abs(dim.override().get("dimexo")) + 1e-7
        if not any(abs(line.dxf.start.y - z) < 1e-7 and abs(line.dxf.end.y - z) < 1e-7 and
                   min(line.dxf.start.x, line.dxf.end.x) <= edge + gap and
                   max(line.dxf.start.x, line.dxf.end.x) >= dim.dxf.defpoint.x - 1e-7
                   for line in dim.get_geometry_block().query("LINE")):
            raise ValueError(f"{name} 桩长界线未从桩边引出")


class PrintedTextClearance:
    """Measure the saved font outlines against strokes at their plotted pen widths."""

    def __init__(self, doc):
        from ezdxf.addons.drawing import Frontend, RenderContext
        from ezdxf.addons.drawing.recorder import Recorder

        self.context = RenderContext(doc)
        self.recorder = Recorder()
        self.frontend = Frontend(self.context, self.recorder)
        self.count = 0
        self.view_count = 0
        self.stroke_gap = self.text_gap = math.inf

    def _glyphs(self, label, tolerance):
        from ezdxf.addons.drawing.recorder import FilledPathsRecord
        from shapely import make_valid
        from shapely.ops import unary_union

        self.recorder.records.clear()
        self.frontend.draw_entities([label])
        glyphs = []
        for record in self.recorder.records:
            if isinstance(record, FilledPathsRecord):
                ink = Polygon()
                for path in record.paths:
                    for ring in path.sub_paths():
                        points = list(ring.flattening(tolerance))
                        if len(points) >= 3:
                            ink = ink.symmetric_difference(make_valid(Polygon(points)))
                if not ink.is_empty:
                    glyphs.append(ink)
        if not glyphs:
            raise ValueError(f"无法读取文字 {label.plain_text()} 的实际字形")
        return unary_union(glyphs)

    def check_view(self, ident, members, scale):
        paper_mm = scale / 1000
        labels, strokes = [], []
        for member in members:
            parts = member.get_geometry_block() if member.dxftype() == "DIMENSION" else (member,)
            for part in parts:
                if part.dxftype() == "MTEXT":
                    labels.append((part, self._glyphs(part, .001 * paper_mm)))
                else:
                    half_width = .5 * self.context.resolve_lineweight(part) * paper_mm
                    for stroke in annotation_strokes(part, .005 * paper_mm):
                        # Dashed centerlines and pile circles also need clearance
                        # when changing their dash phase or linetype in the CAD editor.
                        strokes.append(stroke.buffer(half_width) if half_width > 0 and
                                       stroke.geom_type == "LineString" else stroke)
        index = STRtree(strokes)
        for i, (label, ink) in enumerate(labels):
            distance = ink.distance(strokes[index.nearest(ink)]) / paper_mm
            other = min((ink.distance(geometry) / paper_mm for _, geometry in labels[:i]), default=math.inf)
            if min(distance, other) <= 1e-6:
                raise ValueError(f"{ident} 文字 {label.plain_text()} 的打印字形与笔画或其他文字相交")
            self.stroke_gap = min(self.stroke_gap, distance)
            self.text_gap = min(self.text_gap, other)
        self.view_count += 1
        self.count += len(labels)

    def result(self):
        return {"checked_views": self.view_count, "checked_texts": self.count, "collision_count": 0,
                "minimum_text_to_stroke_mm": self.stroke_gap,
                "minimum_text_to_text_mm": self.text_gap if math.isfinite(self.text_gap) else None}
