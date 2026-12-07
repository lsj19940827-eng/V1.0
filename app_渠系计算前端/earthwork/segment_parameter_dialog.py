"""Editors for the construction and material parameters of a special pipe segment."""
from __future__ import annotations

from copy import deepcopy
import math

from app_渠系计算前端.styles import order_dialog_actions


from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from 土石方计算.services.section_scheme_bindings import _get
from 土石方计算.services.section_scheme_catalog import is_selectable_section_scheme, section_scheme_catalog_path
from .engineering_drawings_dialog import _field_label
from .parameter_form import DrawingSharedDimension, EncasementSides, PARAMETER_STYLE, align_form, optional_support_bedding, pair_fields
from .parameter_preview_binding import attach_parameter_preview
from .replacement_parameters import DEPENDENCIES, LEGACY_WIDTH, ReplacementDimension, refresh_replacement_dimensions
from .special_pipe_materials_widget import _NAMES, _label as material_label
from .workbench_parameters import CollapsibleParameterGroup


def _drawing_link(scheme, requested):
    button = QPushButton("查看原图")
    button.setObjectName("viewSchemeDrawing")
    button.setVisible(bool(scheme.get("source_preview")) and is_selectable_section_scheme(scheme))
    button.setToolTip(scheme.get("source_title") or scheme["title"])
    button.clicked.connect(lambda: requested.emit())
    return button


def show_segment_drawing(parent, scheme, input_files, *, library_root=None):
    from .section_scheme_view import SectionSchemeView

    if not scheme.get("source_preview") or not is_selectable_section_scheme(scheme):
        return
    dialog = QDialog(parent)
    dialog.setWindowTitle(scheme.get("source_title") or scheme["title"])
    available = dialog.screen().availableGeometry()
    dialog.resize(min(1120, available.width() - 32), min(740, available.height() - 64))
    layout = QVBoxLayout(dialog)
    controls = QHBoxLayout()
    variants = QComboBox()
    variants.addItem(scheme.get("source_title") or scheme["title"], scheme["source_preview"])
    terrain_labels = {"cut": "全挖", "mixed": "半挖半填", "fill": "全填"}
    for kind, variant in scheme.get("terrain_variants", {}).items():
        reference = variant.get("source_preview")
        if reference and variants.findData(reference) < 0:
            variants.addItem(terrain_labels.get(kind, kind), reference)
    variants.setVisible(variants.count() > 1)
    controls.addWidget(variants)
    controls.addStretch()
    view = SectionSchemeView()
    for title, callback in (("缩小", lambda: view.zoom(1 / 1.2)), ("放大", lambda: view.zoom(1.2)),
                            ("适合窗口", view.fit_to_window)):
        button = QPushButton(title)
        button.clicked.connect(callback)
        controls.addWidget(button)
    layout.addLayout(controls)
    layout.addWidget(view, 1)
    def update():
        view.show_scheme_drawing(scheme, variants.currentData(), library_root or section_scheme_catalog_path().parent, input_files)
    variants.currentIndexChanged.connect(update)
    update()
    dialog.exec()


def parameter_label(path):
    if path.rsplit(".", 1)[-1] in _NAMES:
        return material_label(path)
    return _field_label(path)


def missing_parameters(source, required, scheme=None):
    from 土石方计算.services.section_parameter_decisions import section_parameter_decisions
    rows = section_parameter_decisions(source, scheme, required, resolved_fields={})
    return [path for path, info in rows.items() if info["required"] and info["missing"] and not info["conditional"]]


def _category(path):
    if ".encasement." in path:
        return "混凝土包封"
    if ".pipe_seat." in path:
        return "管座与支承"
    if "foundation_replacement" in path:
        return "基础换填"
    if ".bedding_" in path:
        return "垫层"
    return "沟槽尺寸"


def _control_value(control):
    if isinstance(control, QComboBox):
        return control.currentData()
    if isinstance(control, QCheckBox):
        return control.isChecked()
    return control.text().strip()








class MaterialSegmentParameters(QDialog):
    """The unlocated length workflow edits only the chosen support's dimensions."""

    drawing_requested = Signal()
    EditByStation = 2

    def __init__(self, source, scheme, paths, required, overrides, parent, *,
                 general=None, view=None, show_pipe_trench=False):
        super().__init__(parent, Qt.SubWindow if view is not None else Qt.Dialog)
        self.setObjectName("assetParameterEditor")
        self.setStyleSheet(PARAMETER_STYLE)
        self.setWindowTitle("特殊段材料参数")
        self.resize(560, 455)
        self.values = deepcopy(overrides)
        self._source = source
        self._required = required
        self.edits = {}
        self.replacement_dimensions = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)
        if view is None:
            title = QLabel(scheme["title"])
            title.setObjectName("structureTypeLabel")
            title.setWordWrap(True)
            heading = QHBoxLayout()
            heading.addWidget(title, 1)
            heading.addWidget(_drawing_link(scheme, self.drawing_requested))
            outer.addLayout(heading)
        from 土石方计算.services.section_scheme_bindings import hydraulic_dimensions
        from 土石方计算.services.section_scheme_catalog import match_section_scheme_size
        from .drawing_material_details import size_match_description
        match = (size_match_description(match_section_scheme_size(scheme, hydraulic_dimensions(source)))
                 if scheme.get("dimension_schedules") else "")
        basis = QLabel("　·　".join(filter(None, (scheme.get("source_title"), match))))
        basis.setWordWrap(True)
        basis.setTextFormat(Qt.PlainText)
        outer.addWidget(basis)
        basis.setVisible(view is None and bool(basis.text()))
        positioned = [path for path in missing_parameters(source, required, scheme)
                      if path.startswith("section.") or path == "construction.floor_steps"]
        if positioned:
            self.message = None
            editor = QWidget()
            pane = QVBoxLayout(editor)
            pane.setAlignment(Qt.AlignTop)
            notice = QLabel("该型号需要按桩号补充" + "、".join(parameter_label(path) for path in positioned) + "。")
            notice.setWordWrap(True)
            pane.addWidget(notice)
            outer.addWidget(editor, 1)
            buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
            order_dialog_actions(buttons, "应用修改")
            buttons.button(QDialogButtonBox.Cancel).setText("取消")
            switch = buttons.addButton("按起止桩号设置", QDialogButtonBox.ActionRole)
            switch.clicked.connect(lambda: self.done(self.EditByStation))
            buttons.rejected.connect(self.reject)
            outer.addWidget(buttons)
            preview = attach_parameter_preview(self, editor, source, scheme, required=required,
                                               geometry_buttons={path: switch for path in positioned}, material=True,
                                               view=view, show_pipe_trench=show_pipe_trench)
            if preview.size_input:
                notice.setText("先按起止桩号填写公称 DN，程序会带入该型号对应的图纸尺寸。")
                preview.focus_parameter(preview.size_input)
            return
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        page = QWidget()
        page.setObjectName("materialParameterPage")
        page.setStyleSheet("QWidget#materialParameterPage {background:#f4f7fa;}")
        content = QVBoxLayout(page)
        content.setAlignment(Qt.AlignTop)
        content.setContentsMargins(0, 0, 4, 0)
        forms = {}
        enclosure = source["construction"].get("encasement") or {}
        support = source["construction"].get("pipe_seat") or {}
        width_mode = support.get("bottom_width_mode", "explicit")
        replacement = source["construction"].get("foundation_replacement") or {}
        needs_workspace = width_mode == "trench_bottom" or (
            source["construction"].get("foundation_replacement_thickness") and
            replacement.get("width", source["construction"].get("foundation_replacement_width")) is None)
        paths = {path for path in paths
                 if path.startswith(("construction.encasement.", "construction.pipe_seat.",
                                     "construction.foundation_replacement", "construction.bedding_"))
                 or path in required and (_get(source, path) is None or needs_workspace)}
        if width_mode != "explicit":
            paths.discard("construction.pipe_seat.bottom_width")
        if width_mode in {"trench_bottom", "support_chord"}:
            paths.discard("construction.pipe_seat.extension")
        if width_mode == "trench_bottom":
            paths.discard("construction.pipe_seat.height")
        from 土石方计算.services.replacement_geometry import replacement_geometry_paths
        derived_paths = set(replacement_geometry_paths(scheme))
        if derived_paths:
            paths.discard(LEGACY_WIDTH)
        side_keys = {"side_thickness", "left_thickness", "right_thickness"}
        order = ("基础换填", "混凝土包封", "管座与支承", "垫层", "沟槽尺寸")
        for path in sorted(paths, key=lambda p: (order.index(_category(p)), p)):
            name = _category(path)
            if name not in forms:
                grade = {"混凝土包封": enclosure, "管座与支承": support, "基础换填": replacement}.get(name, {}).get("grade")
                if name == "垫层" and optional_support_bedding(scheme):
                    group = CollapsibleParameterGroup("支承底部独立垫层（可选）",
                                                      expanded=bool(source["construction"].get("bedding_thickness")))
                    form = group.form
                else:
                    group = QGroupBox(f"{name} · {grade}" if grade else name)
                    form = QFormLayout(group)
                align_form(form)
                form.setContentsMargins(12, 14, 12, 10)
                content.addWidget(group)
                forms[name] = form
            if path in derived_paths:
                row = ReplacementDimension(path, source, scheme=scheme)
                self.replacement_dimensions[path] = row
                self.edits[path] = row.edit
                forms[name].addRow(parameter_label(path), row)
                continue
            if path.startswith("construction.encasement.") and path.rsplit(".", 1)[-1] in side_keys:
                if not hasattr(self, "encasement_sides"):
                    self.encasement_sides = EncasementSides(enclosure)
                    forms[name].addRow(self.encasement_sides)
                    for key, field in self.encasement_sides.fields.items():
                        field.setProperty("parameter_path", "construction.encasement." + key)
                continue
            value = _get(source, path)
            edit = QLineEdit("" if value is None else str(value))
            edit.setProperty("parameter_path", path)
            edit.setAccessibleName(parameter_label(path))
            edit.setPlaceholderText("填写设计值")
            self.edits[path] = edit
            forms[name].addRow(parameter_label(path), edit)
        if self.replacement_dimensions:
            def refresh_dimensions(*_args):
                refresh_replacement_dimensions(self.replacement_dimensions, source, scheme, self.edits)
            for path in DEPENDENCIES:
                if path in self.edits:
                    self.edits[path].textChanged.connect(refresh_dimensions)
            refresh_dimensions()
        for first, second in (("construction.encasement.top_thickness", "construction.encasement.bottom_thickness"),
                              ("construction.working_space_left", "construction.working_space_right")):
            if first in self.edits and second in self.edits:
                form = forms[_category(first)]
                pair = pair_fields(form, self.edits[first], self.edits[second])
                from 土石方计算.services.section_scheme_catalog import encasement_uniform_dimension, drawing_workspace_dimension
                if (first == "construction.encasement.top_thickness" and encasement_uniform_dimension(scheme)
                        and hasattr(self, "encasement_sides")):
                    sides = self.encasement_sides
                    self.encasement_thickness = DrawingSharedDimension(form, (pair, sides),
                        (sides.fields["side_thickness"], self.edits[first], self.edits[second]),
                        f"四面包封厚度 {encasement_uniform_dimension(scheme)}（m）", "分别设置各面厚度", sides=sides)
                elif first == "construction.working_space_left" and drawing_workspace_dimension(scheme):
                    self.drawing_workspace = DrawingSharedDimension(form, (pair,), (self.edits[first], self.edits[second]),
                        f"每侧施工工作面 {drawing_workspace_dimension(scheme)}（m）", "分别设置左右工作面")
        scroll.setWidget(page)
        outer.addWidget(scroll, 1)
        self.message = QLabel()
        self.message.setStyleSheet("color:#9A3C1E;")
        self.message.hide()
        outer.addWidget(self.message)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        order_dialog_actions(buttons, "应用修改")
        buttons.button(QDialogButtonBox.Save).setText("应用修改")
        buttons.button(QDialogButtonBox.Save).setObjectName("saveParameters")
        buttons.button(QDialogButtonBox.Cancel).setText("放弃修改")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        controls = dict(self.edits)
        if hasattr(self, "encasement_sides"):
            controls.update({"construction.encasement." + key: edit for key, edit in self.encasement_sides.fields.items()})
        preview = attach_parameter_preview(self, scroll, source, scheme, required=required, controls=controls,
                                           material=True, view=view, show_pipe_trench=show_pipe_trench)
        if preview.first_missing:
            preview.focus_parameter(preview.first_missing)

    def accept(self):
        if self.message is None:
            return
        values = deepcopy(self.values)
        if hasattr(self, "encasement_sides"):
            try:
                sides = self.encasement_sides.values()
                for key, value in sides.items():
                    path = "construction.encasement." + key
                    if path in self._required and value is None:
                        raise ValueError("请填写" + parameter_label(path))
                    if value != _get(self._source, path):
                        values[path] = value
            except ValueError:
                self.message.setText("请填写有效的包封侧厚（m）")
                self.message.show()
                return
        for path, field in self.edits.items():
            if path in self.replacement_dimensions:
                row = self.replacement_dimensions[path]
                try:
                    changes = row.changes()
                    if path in self._required and not field.text().strip():
                        raise ValueError(row.basis.text())
                    values.update(changes)
                except ValueError as exc:
                    self.message.setText(str(exc)); self.message.show()
                    (row.action if row.edit.isReadOnly() else row.edit).setFocus()
                    return
                continue
            raw = field.text().strip()
            if not raw and path not in self._required:
                values.pop(path, None)
                continue
            try:
                value = float(raw)
                if not math.isfinite(value) or value < 0:
                    raise ValueError
            except ValueError:
                self.message.setText(parameter_label(path) + "须填写有限的非负数值")
                self.message.show()
                field.setFocus()
                return
            if value != _get(self._source, path):
                values[path] = value
        self.values = values
        super().accept()
