"""Visual roles shared by the section workbench and its editors."""
from __future__ import annotations

PRIMARY = "#1976D2"
PRIMARY_HOVER = "#1565C0"
PRIMARY_PRESSED = "#0D47A1"
TINT = "#EBF3FC"
SUCCESS = "#168267"
WARNING = "#C26A14"
DANGER = "#C62828"
SURFACE = "#F5F7FA"
CARD = "#FFFFFF"
INK = "#1E293B"
MUTED = "#5B6B7F"
BORDER = "#E2E8F0"


def set_state(widget, name, value):
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


def set_role(widget, role):
    set_state(widget, "ewRole", role)
    return widget


WORKBENCH_STYLE = f"""
QWidget#sectionEarthworkWorkbench, QWidget#earthworkObjectRail {{background:{SURFACE};}}
QWidget#workbenchSourceContent, QWidget#workflowStepper {{background:transparent;}}
QWidget#earthworkSectionContent, QWidget[ewRole="embeddedEditor"], QSplitter#sectionConstructionSplitter,
QWidget#pipeProfileWorkspace, QWidget#channelDesignProfilePage, QWidget#pipeConstructionPage, QWidget#pipeSpecialWorkspace {{background:{CARD};}}
QScrollArea {{border:0;background:transparent;}}
QScrollArea[ewRole="editorScroll"], QScrollArea[ewRole="editorScroll"] > QWidget#qt_scrollarea_viewport,
QScrollArea[ewRole="editorScroll"] > QWidget#qt_scrollarea_viewport > QWidget {{background:{CARD};}}
QLabel {{color:{INK};}}
QLabel[ewRole="moduleTitle"] {{font-size:18px;font-weight:600;}}
QLabel[ewRole="objectTitle"] {{font-size:17px;font-weight:600;}}
QLabel[ewRole="subtitle"], QLabel[ewRole="muted"] {{color:{MUTED};font-size:12px;}}
QLabel[ewRole="sectionLabel"] {{background:#F1F5F9;color:{MUTED};font-size:12px;font-weight:600;padding:3px 5px;}}
QLabel[ewRole="chip"], QLabel[ewRole="success"], QLabel[ewRole="warning"], QLabel[ewRole="danger"] {{
    background:#EEF2F6;color:{MUTED};font-size:12px;border-radius:5px;padding:2px 6px;}}
QLabel[ewRole="success"] {{background:#E8F5F1;color:#11644F;}}
QLabel[ewRole="warning"] {{background:#FFF5E6;color:#915012;}}
QLabel[ewRole="danger"] {{background:#FDECEC;color:{DANGER};}}
QFrame[ewRole="sourceCard"] {{background:{CARD};border:1px solid {BORDER};border-radius:6px;}}
QFrame[ewRole="connectionBanner"] {{background:#F0F8F7;border:1px solid #CEE4DF;border-radius:6px;}}
QLabel[ewRole="cardTitle"] {{font-size:14px;font-weight:600;}}
QGroupBox {{background:{CARD};color:{INK};border:1px solid {BORDER};border-radius:6px;
    margin-top:9px;padding:8px 5px 5px;font-size:14px;font-weight:600;}}
QGroupBox::title {{subcontrol-origin:margin;left:10px;padding:0 4px;color:{INK};background:{CARD};}}
QPushButton, QToolButton {{color:{INK};background:{CARD};border:1px solid #CBD5E1;
    border-radius:5px;padding:4px 9px;}}
QToolButton[ewRole="iconButton"] {{padding:0;}}
QPushButton:hover, QToolButton:hover {{background:#F8FAFC;border-color:#94A3B8;}}
QPushButton:checked, QToolButton:checked {{background:{TINT};color:#1557A0;border-color:#B8D4F0;}}
QPushButton[ewRole="primary"]:enabled, QPushButton[primary="true"]:enabled, QPushButton#saveParameters:enabled {{
    background:{PRIMARY};color:white;border-color:{PRIMARY};font-weight:600;}}
QPushButton[ewRole="primary"]:hover:enabled, QPushButton#saveParameters:hover:enabled {{background:{PRIMARY_HOVER};}}
QPushButton[ewRole="primary"]:pressed:enabled, QPushButton#saveParameters:pressed:enabled {{background:{PRIMARY_PRESSED};}}
QPushButton[ewRole="ghostDanger"]:enabled {{color:{DANGER};background:transparent;border:0;}}
QPushButton[ewRole="danger"]:enabled {{color:white;background:{DANGER};border-color:{DANGER};}}
QPushButton[ewRole="success"]:enabled {{background:{SUCCESS};color:white;border-color:{SUCCESS};font-weight:600;}}
QPushButton[ewRole="success"]:hover:enabled {{background:#116B55;}}
QPushButton:disabled, QToolButton:disabled {{background:#F8FAFC;color:#8795A7;border-color:{BORDER};}}
QPushButton[ewRole="step"] {{background:transparent;border:0;border-bottom:2px solid transparent;
    border-radius:0;padding:6px 8px;color:{MUTED};}}
QPushButton[ewRole="step"]:checked {{border-bottom-color:{PRIMARY};color:#1557A0;font-weight:600;}}
QPushButton[ewRole="step"]:hover {{background:{TINT};}}
QPushButton:focus, QToolButton:focus {{border-color:{PRIMARY};}}
QTabWidget::pane {{border:0;border-top:1px solid {BORDER};background:{CARD};}}
QTabBar::tab {{border:0;border-bottom:2px solid transparent;border-radius:0;padding:6px 10px;
    margin:0;color:{MUTED};background:transparent;}}
QTabBar::tab:selected {{color:#1557A0;background:transparent;border-bottom-color:{PRIMARY};font-weight:600;}}
QTabBar::tab:hover:!selected {{background:#F1F5F9;}}
QTabBar[ewRole="segmented"] {{background:#F1F5F9;border-radius:5px;}}
QTabBar[ewRole="segmented"]::tab {{margin:2px;padding:3px 8px;border:1px solid transparent;border-radius:4px;}}
QTabBar[ewRole="segmented"]::tab:selected {{background:white;border-color:{BORDER};color:#1557A0;}}
QTreeView, QTableView {{background:{CARD};border:1px solid {BORDER};alternate-background-color:#F8FAFC;
    gridline-color:{BORDER};selection-background-color:{TINT};selection-color:#1557A0;}}
QHeaderView::section {{background:#F8FAFC;color:{MUTED};border:0;border-bottom:1px solid {BORDER};padding:4px;}}
QHeaderView#aqueductSpanHeader, QHeaderView#aqueductSpanHeader::section {{
    background:#F8FAFC;color:{MUTED};}}
QHeaderView#aqueductSpanHeader::section {{padding:3px;border:0;border-bottom:1px solid {BORDER};}}
QTableWidget#aqueductSpanTable[ewStale="true"] {{
    color:{MUTED};background:#F8FAFC;alternate-background-color:#F1F5F9;selection-color:#385D81;}}
QLineEdit, QAbstractSpinBox {{border:1px solid #CBD5E1;border-radius:4px;padding:3px;background:white;color:{INK};}}
QComboBox {{color:{INK};background:{CARD};border:1px solid #CBD5E1;border-radius:4px;padding:4px 20px 4px 7px;}}
QComboBox::drop-down {{width:18px;border:0;}}
QComboBox::down-arrow {{image:url(:/qfluentwidgets/images/icons/ChevronDown_black.svg);width:10px;height:10px;}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{image:url(:/qfluentwidgets/images/icons/Up_black.svg);width:8px;height:8px;}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{image:url(:/qfluentwidgets/images/icons/Down_black.svg);width:8px;height:8px;}}
QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus {{border-color:{PRIMARY};}}
QComboBox:disabled {{color:#8795A7;background:#F8FAFC;border-color:{BORDER};}}
QLineEdit[ewInvalid="true"] {{border:2px solid #B42318;}}
QLineEdit[ewDirty="true"], QAbstractSpinBox[ewDirty="true"], QComboBox[ewDirty="true"] {{border-left:3px solid {WARNING};}}
QLineEdit[ewRole="danger"], QAbstractSpinBox[ewRole="danger"] {{border:1px solid {DANGER};background:#FDECEC;}}
"""


def style_axes(axes):
    axes.set_facecolor("#FBFCFD")
    axes.set_axisbelow(True)
    axes.spines[["right", "top"]].set_visible(False)
    for side in ("left", "bottom"):
        axes.spines[side].set_color("#CBD5E1")
        axes.spines[side].set_linewidth(.7)
    axes.tick_params(colors=MUTED, labelsize=8, length=3, width=.6)
    axes.grid(True, color=BORDER, linewidth=.65, linestyle="--")
    for axis in (axes.xaxis, axes.yaxis):
        axis.label.set_color(MUTED)
        axis.label.set_fontfamily("Microsoft YaHei")


def style_legend(axes, **kwargs):
    options = dict(framealpha=.92, facecolor=CARD, edgecolor=BORDER,
                   prop={"family": "Microsoft YaHei", "size": 8})
    options.update(kwargs)
    return axes.legend(**options)
