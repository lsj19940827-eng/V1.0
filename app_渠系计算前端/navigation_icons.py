"""Small engineering symbols for the application's collapsed navigation rail."""
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF


# Polylines use a 24 × 24 drawing space and remain legible at an 18 px icon size.
_SYMBOLS = {
    "open_channel": (
        ((2, 5), (5, 5), (9, 18), (15, 18), (19, 5), (22, 5)),
        ((7, 11), (17, 11)),
    ),
    "aqueduct": (
        ((2, 4), (4, 10), (20, 10), (22, 4)), ((3, 7), (21, 7)),
        ((7, 11), (7, 20)), ((17, 11), (17, 20)), ((4, 20), (10, 20)), ((14, 20), (20, 20)),
    ),
    "tunnel": (
        ((3, 20), (3, 12), (4, 8), (7, 5), (10, 4), (14, 4),
         (17, 5), (20, 8), (21, 12), (21, 20), (3, 20)),
        ((7, 19), (7, 12), (8, 9), (11, 8), (13, 8), (16, 9), (17, 12), (17, 19)),
    ),
    "culvert": (
        ((2, 5), (22, 5), (22, 19), (2, 19), (2, 5)),
        ((5, 8), (19, 8), (19, 16), (5, 16), (5, 8)), ((12, 8), (12, 16)),
    ),
    "siphon": (
        ((2, 5), (5, 5), (9, 15), (15, 15), (19, 5), (22, 5)),
        ((2, 9), (3, 9), (7, 19), (17, 19), (21, 9), (22, 9)),
    ),
    "pressure_pipe": (
        ((2, 6), (5, 6), (5, 18), (2, 18), (2, 6)),
        ((19, 6), (22, 6), (22, 18), (19, 18), (19, 6)),
        ((5, 9), (19, 9)), ((5, 15), (19, 15)),
    ),
    "water_profile": (
        ((3, 3), (3, 20), (22, 20)), ((5, 7), (10, 8), (14, 12), (20, 13)),
        ((5, 12), (10, 13), (14, 16), (20, 17)),
    ),
    "spillway_steep_chute": (
        ((2, 3), (8, 3), (17, 13), (22, 13)),
        ((2, 7), (7, 7), (7, 11), (11, 11), (11, 15), (15, 15), (15, 19), (22, 19)),
    ),
    "earthwork": (
        ((2, 7), (5, 7), (10, 17), (15, 17), (20, 7), (22, 7)),
        ((2, 12), (7, 12)), ((10, 12), (14, 12)), ((18, 12), (22, 12)),
        ((3, 19), (6, 16)), ((18, 19), (21, 16)),
    ),
}


def module_icon(key, color):
    symbol = _SYMBOLS.get(key)
    if not symbol:
        return QIcon()
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(2, 2)
        painter.setPen(QPen(QColor(color), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for stroke in symbol:
            painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in stroke]))
    return QIcon(pixmap)
