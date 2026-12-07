import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QLineF, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app_渠系计算前端.earthwork.aqueduct_body_view import AqueductBodyView
from 土石方计算.services.aqueduct_body import BODY_TEMPLATES, body_section_outline, calculate_aqueduct_body


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


def test_section_annotations_follow_geometry_and_independent_ends(application):
    view = AqueductBodyView()
    try:
        p = dict(BODY_TEMPLATES["SZ1"]["parameters"], SideLink=0, EndLink=0, TieMode=3)
        row = dict(calculate_aqueduct_body("SZ1", [8], p)["spans"][0],
                   span_index=4, span_start=145., span_end=153.)
        view.show()
        view.resize(620, 355)
        view.activateWindow()
        assert QTest.qWaitForWindowExposed(view)
        levels = {"h_design": 1.31, "h_increased": 1.51}
        view.show_geometry(body_section_outline("SZ1", p), p, row, hydraulics=levels)
        image_with_levels = view.grab().toImage()
        hits = {key: rect for rect, key in view._hits}
        assert {"Wing", "WalkIn", "WalkT", "LipH1", "LipH2", "Wing_R", "WalkIn_R",
                "WalkT_R", "LipH1_R", "LipH2_R", "R", "BottomT", "BottomFlat", "TieH"} <= hits.keys()
        assert {"Joint", "EndT", "EndT_2", "HaunchL", "HaunchL_2", "HaunchT", "HaunchT_2", "TieW"} <= hits.keys()
        assert all(view.rect().contains(box.toAlignedRect()) for box in hits.values())
        assert not any(a.intersects(b) for i, a in enumerate(hits.values()) for b in list(hits.values())[i + 1:])

        # Labels react in both directions, including the independent right walkway.
        selected = []
        view.parameterRequested.connect(selected.append)
        center = hits["WalkIn_R"].center().toPoint()
        # QWidget's move helper uses the shared desktop cursor. The QWindow overload
        # delivers both pointer positions to this view even after another Qt test.
        QTest.mouseMove(view.windowHandle(), QPoint(1, 1))
        QTest.mouseMove(view.windowHandle(), center)
        assert view.cursor().shape() == Qt.PointingHandCursor
        QTest.mouseClick(view, Qt.LeftButton, pos=center)
        assert selected == ["WalkIn_R"]
        joints = [rect for rect, key in view._plan_hits if key == "Joint"]
        assert len(joints) == 2
        QTest.mouseClick(view, Qt.LeftButton, pos=joints[1].center().toPoint())
        assert selected[-1] == "Joint"
        view.set_highlighted_parameter("HaunchT_2")
        assert view._selected == "HaunchT_2"

        view.show_geometry(body_section_outline("SZ1", p), p, row)
        view.set_highlighted_parameter(None)
        assert view.grab().toImage() != image_with_levels
        outline = body_section_outline("SZ1", p, section="end_rib")
        view.show_geometry(outline, p, row, "end_rib", levels)
        view.resize(360, 295)
        view.grab()
        hits = {key: rect for rect, key in view._hits}
        assert {"EndH1_2", "EndH2_2", "EndBottom_2", "EndCenter_2", "EndChamfer_2", "EndStep_2"} <= hits.keys()
        assert "EndH1" not in hits and "LipH1" not in hits
        assert all(view.rect().contains(box.toAlignedRect()) for box in hits.values())
        QTest.mouseClick(view, Qt.LeftButton, pos=hits["EndStep_2"].center().toPoint())
        assert selected[-1] == "EndStep_2"
    finally:
        view.close()


@pytest.mark.parametrize("linked,width,height,bottom", [(1, 728, 508, 1), (0, 620, 355, 1), (0, 330, 340, 0)])
def test_wall_leader_leaves_outer_face_at_springline(application, monkeypatch, linked, width, height, bottom):
    view = AqueductBodyView()
    p = dict(BODY_TEMPLATES["SZ1"]["parameters"], SideLink=linked, Wing_R=.6, BottomOn=bottom)
    traces = {}
    anchors = {}
    draw_dimensions = view._paint_dimensions

    class TracePainter:
        def __init__(self, painter):
            self.painter = painter
            self.lines = []

        def __getattr__(self, name):
            return getattr(self.painter, name)

        def drawLine(self, a, b):
            self.lines.append(QLineF(a, b))
            self.painter.drawLine(a, b)

        def drawText(self, box, flags, caption):
            traces[caption] = self.lines
            self.lines = []
            self.painter.drawText(box, flags, caption)

    def trace(painter, dims, project, bounds, top, bottom_edge):
        anchors["inner"] = project(p["R"], p["R"])
        anchors["outer"] = project(p["R"] + p["Wall"], p["R"])
        draw_dimensions(TracePainter(painter), dims, project, bounds, top, bottom_edge)

    monkeypatch.setattr(view, "_paint_dimensions", trace)
    try:
        view.resize(width, height)
        row = calculate_aqueduct_body("SZ1", [15], p)["spans"][0]
        view.show_geometry(body_section_outline("SZ1", p), p, row, hydraulics={"h_design": 1.31, "h_increased": 1.51})
        view.set_highlighted_parameter("Wall")
        view.show()
        view.grab()
        inner, outer = anchors["inner"], anchors["outer"]
        wall = traces.pop("槽壁厚 0.15")
        assert all(min(line.y1(), line.y2()) >= inner.y() - .01 for line in wall)
        assert any(line.x1() == inner.x() and line.x2() == outer.x() and
                   line.y1() == line.y2() and inner.y() < line.y1() < inner.y() + 9 for line in wall)
        leaders = [line for line in wall if line.x1() >= outer.x() and line.x2() > line.x1()]
        assert any(line.x1() == outer.x() and line.y1() == line.y2() for line in leaders)
        assert all(line.intersects(other)[0] != QLineF.BoundedIntersection
                   for line in leaders for strokes in traces.values() for other in strokes)

        selected = []
        view.parameterRequested.connect(selected.append)
        targets = [bounds for bounds, key in view._hits if key == "Wall"]
        assert len(targets) == (1 if bottom else 2)
        for bounds in targets:
            QTest.mouseClick(view, Qt.LeftButton, pos=bounds.center().toPoint())
            assert selected[-1] == "Wall"
    finally:
        view.close()
