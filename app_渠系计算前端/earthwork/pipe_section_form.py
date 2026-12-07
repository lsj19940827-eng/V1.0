"""Shared form and enlarged view for construction section parameters."""
from __future__ import annotations

import math

from app_渠系计算前端.styles import order_dialog_actions

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from 土石方计算.services.pipe_construction_defaults import excavation_slope_mode

from .theme import WORKBENCH_STYLE, set_role
from .parameter_section_view import ParameterSectionView


OUTER = "section.outer_diameter"
NOMINAL = "section.nominal_diameter_m"
LEFT = "construction.working_space_left"
RIGHT = "construction.working_space_right"
SLOPES = {"construction.excavation_slope_left": "左开挖坡比",
          "construction.excavation_slope_right": "右开挖坡比"}


def construction_value_text(value):
    if value is None:
        return "—"
    try:
        return f"{float(value):g}"
    except (ValueError, TypeError):
        return str(value)


def paired_values(construction, field):
    return " / ".join(construction_value_text(construction.get(field + "_" + side)) for side in ("left", "right"))


def excavation_side_text(part, side):
    construction = part.get("construction") or {}
    mode = excavation_slope_mode(part, side)
    if mode == "分层放坡":
        cover = construction_value_text(construction.get("overburden_slope_" + side))
        rock = construction_value_text(construction.get("bedrock_slope_" + side))
        return f"{mode}（覆盖层 {cover}，基岩 {rock}）"
    if mode == "分级放坡":
        stages = construction.get("excavation_stages_" + side) or []
        grades = "、".join(construction_value_text(stage.get("slope")) for stage in stages if isinstance(stage, dict))
        return mode + " " + (grades or "—")
    return construction_value_text(construction.get("excavation_slope_" + side))


def excavation_slope_text(part):
    construction = part.get("construction") or {}
    if excavation_slope_mode(part, "left") == "分层放坡":
        return (f"分层放坡　覆盖层 {paired_values(construction, 'overburden_slope')}，"
                f"基岩 {paired_values(construction, 'bedrock_slope')}")
    return " / ".join(excavation_side_text(part, side) for side in ("left", "right"))


def nominal_text(part):
    section = part.get("section") or {}
    pipes = section.get("pipes") or [section]
    values = (pipe.get("nominal_diameter_m", section.get("nominal_diameter_m")) for pipe in pipes)
    return " / ".join(f"DN{value * 1000:g}" if isinstance(value, (int, float)) and math.isfinite(value) else "—"
                      for value in values)


def add_form_value(form, label, text):
    value = QLabel(text)
    value.setTextFormat(Qt.PlainText)
    value.setWordWrap(True)
    form.addRow(label, value)
    return value


def parameter_unit(path):
    if path == "section.pipe_count":
        return "（根）"
    if path.endswith((".nominal_diameter_m", ".construction_wall_thickness_m")):
        return "（mm）"
    if path.endswith(".support_angle"):
        return "（°）"
    if path in SLOPES or path.endswith((".side_slope", ".bank_slope_left", ".bank_slope_right")):
        return "（1:m）"
    return "（m）"


def add_numeric_parameter(form, path, label, value):
    edit = QLineEdit("" if value is None else str(value))
    edit.setAccessibleName(label)
    edit.setProperty("parameter_path", path)
    edit.setMaximumWidth(104)
    form.addRow(label + parameter_unit(path), edit)
    if parameter_unit(path) == "（1:m）":
        edit.setToolTip("1:m（高:宽），例如 1:1.5 填 1.5。")
    if path.endswith(".nominal_diameter_m"):
        form.addRow(watch_nominal_mm(edit))
    elif path.endswith((".outer_diameter", ".construction_wall_thickness_m")):
        wall = path.endswith(".construction_wall_thickness_m")
        warning = set_role(QLabel("壁厚小于 1 mm，请核对单位。" if wall else "施工外径大于 20 m，请核对单位。"), "warning")
        warning.setWordWrap(True)
        form.addRow(warning)
        def check(text):
            try:
                value = float(text)
            except ValueError:
                value = 0
            warning.setVisible(0 < value < 1 if wall else value > 20)
        edit.textChanged.connect(check)
        check(edit.text())
    return edit


def section_label(text):
    label = QLabel(text)
    set_role(label, "sectionLabel")
    return label


def watch_nominal_mm(edit, enabled_signal=None):
    warning = QLabel("公称直径小于 20 mm，请核对录入单位。", edit)
    warning.setObjectName("nominalUnitWarning")
    warning.setWordWrap(True)
    set_role(warning, "warning")

    def check_unit(*_):
        try:
            small = 0 < float(edit.text()) < 20
        except ValueError:
            small = False
        warning.setVisible(small and edit.isEnabled())

    if enabled_signal is not None:
        enabled_signal.connect(check_unit)
    edit.textChanged.connect(check_unit)
    check_unit()
    return warning


def focus_parameter(fields, path):
    first_outer = "section.pipes[1].outer_diameter"
    first_nominal = "section.pipes[1].nominal_diameter_m"
    if isinstance(path, str) and path.endswith(".outer_diameter") and path not in fields:
        nominal = path.removesuffix("outer_diameter") + "nominal_diameter_m"
        alternatives = (first_outer, OUTER, first_nominal, NOMINAL) if path in (OUTER, first_outer) else (nominal,)
        path = next((key for key in alternatives if key in fields), path)
    elif path in (NOMINAL, first_nominal) and path not in fields:
        alternatives = (NOMINAL, first_nominal)
        path = next((key for key in alternatives if key in fields), path)
    edit = fields.get(path)
    if edit is None:
        return False
    parent = edit.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea):
            parent.ensureWidgetVisible(edit)
            break
        parent = parent.parentWidget()
    edit.setFocus()
    if isinstance(edit, QLineEdit):
        edit.selectAll()
    return True


class PipeSectionEditorDialog(QDialog):
    def __init__(self, parent, *, object_name, title, terrain_case=None, view=None):
        super().__init__(parent, Qt.SubWindow if view is not None else
                         Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.setObjectName(object_name)
        self.setWindowTitle(title)
        if view is None:
            self.setStyleSheet(WORKBENCH_STYLE)
        outer = QVBoxLayout(self)
        side = QWidget()
        form = QVBoxLayout(side)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(6)
        heading = QLabel("施工参数")
        heading.setStyleSheet("font-weight:600;")
        form.addWidget(heading)
        self.form = QFormLayout()
        self.form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.form.setFormAlignment(Qt.AlignTop)
        self.form.setVerticalSpacing(4)
        form.addLayout(self.form)
        form.addStretch(1)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.PlainText)
        self.message.setStyleSheet("color:#A32632;")
        self.message.hide()
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        order_dialog_actions(self.buttons, "应用修改")
        self.save_parameters = self.buttons.button(QDialogButtonBox.Save)
        self.save_parameters.setText("应用修改")
        self.save_parameters.setObjectName("saveParameters")
        set_role(self.save_parameters, "primary")
        self.cancel_parameters = self.buttons.button(QDialogButtonBox.Cancel)
        self.cancel_parameters.setText("放弃修改")
        self.buttons.rejected.connect(self.reject)

        if view is not None:
            set_role(self, "embeddedEditor")
            self.view = view
            outer.setContentsMargins(8, 4, 0, 0)
            outer.addWidget(side, 1)
            self.setMaximumWidth(330)
        else:
            self.setAttribute(Qt.WA_DeleteOnClose)
            self.view = ParameterSectionView(self, show_pipe_trench=True)
            self.view.setAccessibleName("参数化断面")
            self.view.setMinimumSize(300, 220)
            self.view.set_pipe_terrain_case(terrain_case)
            plot = QVBoxLayout()
            fit = QPushButton("适合窗口")
            fit.setAutoDefault(False)
            fit.clicked.connect(self.view.fit_to_window)
            plot.addWidget(fit, alignment=Qt.AlignRight)
            plot.addWidget(self.view, 1)
            scroll = set_role(QScrollArea(), "editorScroll")
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setMinimumWidth(275)
            scroll.setMaximumWidth(330)
            scroll.setWidget(side)
            pair = QHBoxLayout()
            pair.addLayout(plot, 1)
            pair.addWidget(scroll)
            outer.addLayout(pair, 1)
            available = self.screen().availableGeometry()
            self.resize(min(1100, available.width() - 40), min(650, available.height() - 50))
        outer.addWidget(self.message)
        outer.addWidget(self.buttons)

    def reject(self):
        check = getattr(self, "dirty_check", None)
        if check is not None and self.isVisible() and check():
            from app_渠系计算前端.styles import file_action_prompt
            if not file_action_prompt(self, "施工参数有未应用修改", "关闭后将放弃本窗口中的修改。", "放弃修改", "继续编辑").exec():
                return
        super().reject()
