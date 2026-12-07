"""Edit a gate chamber in the construction workbench."""
from __future__ import annotations

import copy
import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QSplitter, QToolButton, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from 土石方计算.io.network_exporter import SECTION_NAMES
from 土石方计算.adapters.workbench_sources import gate_user_override_paths
from 土石方计算.services.section_scheme_bindings import format_station
from 土石方计算.services.sluice_gate import (
    DEFAULT_GATE_LINING_MULTIPLIER, gate_missing_fields, gate_quantity_items, gate_station_range,
    reference_gate_dimensions, reference_gate_lining, resolve_gate_section,
)

from .object_workspace_header import ObjectWorkspaceHeader
from .theme import set_role, set_state
from .channel_size_calculator import RectangularChannelCalculator
from .section_preparation import construction_field_label, flow_section_label
from .parameter_section_view import ParameterSectionView


_FIELDS = (
    ("construction.gate_length", "闸长（m）"),
    ("section.inner_width", "闸室净宽（m）"),
    ("section.inner_height", "边墙净高（m）"),
    ("construction.gate_lining_multiplier", "衬砌厚度倍率"),
    ("section.concrete_grade", "混凝土等级"),
    ("section.base_thickness", "底板厚度（m）"),
    ("section.wall_thickness_left", "左边墙厚度（m）"),
    ("section.wall_thickness_right", "右边墙厚度（m）"),
)


class GateSectionPage(QWidget):
    applied = Signal(object, object)
    draft_changed = Signal()
    batch_requested = Signal(object)
    exclude_requested = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._key = None
        self._asset = None
        self._reference = None
        self._prefix = "K"
        self._drafts = {}
        self._calculator_values = {}
        self._calculator_defaults = {}
        self._suggested_dimensions = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 9, 6)

        self.header = ObjectWorkspaceHeader()
        self.title, self.span = self.header.title, self.header.meta
        self.batch_button = self.header.add_action("应用到同类…", lambda: self.batch_requested.emit(self._asset))
        self.exclude_button = self.header.add_action("本次不计", lambda: self.exclude_requested.emit(self._asset_enabled()))
        layout.addWidget(self.header)

        body = QSplitter(Qt.Horizontal)
        body.setChildrenCollapsible(False)
        layout.addWidget(body, 1)
        left_pane = QWidget()
        left_layout = QVBoxLayout(left_pane)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(4)
        view_bar = QHBoxLayout()
        view_bar.addStretch(1)
        self.preview = ParameterSectionView()
        self.preview.setMinimumWidth(300)
        self.preview.setAccessibleName("闸室参数化断面")
        self.zoom_buttons = []
        for label, callback in (("−", lambda: self.preview.zoom(1 / 1.2)),
                                ("＋", lambda: self.preview.zoom(1.2)),
                                ("适合窗口", self.preview.fit_to_window)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            self.zoom_buttons.append(button)
            view_bar.addWidget(button)
        left_layout.addLayout(view_bar)
        left_layout.addWidget(self.preview, 1)
        body.addWidget(left_pane)
        self.parameter_scroll = set_role(QScrollArea(), "editorScroll")
        self.parameter_scroll.setFrameShape(QScrollArea.NoFrame)
        self.parameter_scroll.setWidgetResizable(True)
        self.parameter_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.parameter_scroll.setMinimumWidth(240)
        body.setStretchFactor(0, 1)
        side = QWidget()
        self.parameter_scroll.setWidget(side)
        right = QVBoxLayout(side)
        right.setContentsMargins(0, 0, 4, 0)
        body.addWidget(self.parameter_scroll)
        parameters = QGroupBox("闸室结构参数")
        right.addWidget(parameters)
        form = QFormLayout(parameters)
        self.reference_label = QLabel()
        self.reference_label.setTextFormat(Qt.PlainText)
        self.reference_label.setWordWrap(True)
        form.addRow(self.reference_label)
        self.edits = {}
        self.field_labels = {}
        for path, title in _FIELDS:
            edit = QLineEdit()
            edit.setAccessibleName(title)
            edit.setMaximumWidth(140)
            edit.textEdited.connect(lambda value, field=path: self._edit_changed(field, value))
            edit.editingFinished.connect(self._refresh_preview)
            self.edits[path] = edit
            self.field_labels[path] = QLabel(title)
            form.addRow(self.field_labels[path], edit)
        def focus_gate_field(path):
            if path == "section.wall_thickness_right" and self.same_walls.isChecked():
                path = "section.wall_thickness_left"
            if path in self.edits:
                self.edits[path].setFocus()
        self.preview.parameterRequested.connect(focus_gate_field)
        self.same_walls = QCheckBox("左右边墙同厚")
        form.addRow(self.same_walls)
        def symmetric(enabled):
            form.setRowVisible(self.edits["section.wall_thickness_right"], not enabled)
            if enabled:
                self._edit_changed("section.wall_thickness_left", self.edits["section.wall_thickness_left"].text())
            else:
                self._refresh_preview()
        self.same_walls.toggled.connect(symmetric)
        restore = self.restore_button = QPushButton("恢复参考值")
        restore.clicked.connect(self._restore_reference)
        form.addRow(restore)
        self.calculator_toggle = QToolButton()
        self.calculator_toggle.setText("水力复核计算器")
        self.calculator_toggle.setCheckable(True)
        right.addWidget(self.calculator_toggle)
        self.calculator = RectangularChannelCalculator(compact=True)
        self.calculator.dimensions_applied.connect(self._use_channel_dimensions)
        self.calculator.inputs_edited.connect(self._calculator_edited)
        right.addWidget(self.calculator)
        self.calculator_toggle.toggled.connect(self.calculator.setVisible)
        right.addStretch(1)

        self.quantity_label = QLabel()
        self.quantity_label.setWordWrap(True)
        layout.addWidget(self.quantity_label)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.discard_button = QPushButton("放弃修改")
        self.discard_button.clicked.connect(self._discard)
        set_role(self.discard_button, "ghostDanger")
        actions.addWidget(self.discard_button)
        actions.addWidget(self.status, 1)
        self.apply_button = QPushButton("应用修改")
        set_role(self.apply_button, "primary")
        self.apply_button.clicked.connect(self._apply)
        actions.addWidget(self.apply_button)

    def bind(self, key, owner, asset, reference):
        changed = key != self._key
        if changed and self._key is not None:
            self._calculator_values[self._key] = self.calculator.values()
        self._key, self._asset, self._reference = key, asset, reference
        self._prefix = owner.get("station_prefix") or "K"
        self.title.setText(str(asset.get("name") or "闸"))
        self._route_label = (owner or {}).get("name") or (owner or {}).get("route_name")
        self.exclude_button.setText("本次不计" if self._asset_enabled() else "恢复计入")
        name = (reference or {}).get("name") or SECTION_NAMES.get((reference or {}).get("section_type"), "")
        flow = flow_section_label((reference or {}).get("flow_section"))
        if reference:
            caption = "参考断面  " + (" · ".join(filter(None, (name, flow))) or "相邻渠道")
        else:
            caption = "净宽和边墙净高可用明渠水力计算预填。"
        if reference_gate_lining(asset, reference):
            caption += "\n厚度按水面线衬砌厚度 × 倍率预填。"
        self.reference_label.setText(caption)
        dimensions = reference_gate_dimensions(reference)
        needs_calculator = len(dimensions) < 2
        calculator_changed = changed
        if changed:
            self.calculator_toggle.setChecked(needs_calculator)
            self.calculator.setVisible(needs_calculator)
        defaults = {"flow": asset.get("gate_design_flow"), **(asset.get("gate_channel_inputs") or {})}
        width = (asset.get("gate_source_parameters") or {}).get("section.inner_width") or dimensions.get("inner_width")
        if width is not None:
            defaults["bottom_width"] = width
        if changed or calculator_changed or defaults != self._calculator_defaults:
            overrides = self._calculator_values.get(key, {}) if changed else self.calculator.values()
            self._calculator_defaults = defaults
            self.calculator.set_values(overrides, defaults=defaults)
            suggested = self.calculator.suggest_dimensions() if needs_calculator else None
            self._suggested_dimensions = dict(zip(("inner_width", "inner_height"), suggested)) if suggested else {}
        elif not needs_calculator:
            self._suggested_dimensions = {}
        self._load()
        self._sync_same_walls()

    def _asset_enabled(self):
        return bool((self._asset or {}).get("enabled", True))

    def _sync_same_walls(self):
        left = self.edits["section.wall_thickness_left"].text()
        right = self.edits["section.wall_thickness_right"].text()
        same = left == right
        previous = self.same_walls.blockSignals(True)
        self.same_walls.setChecked(same)
        self.same_walls.blockSignals(previous)
        self.same_walls.parentWidget().layout().setRowVisible(self.edits["section.wall_thickness_right"], not same)
        self._refresh_preview()

    def reset_context(self):
        self._key = self._asset = self._reference = None
        self._drafts.clear()
        self._calculator_values.clear()
        self._calculator_defaults = {}
        self._suggested_dimensions = {}

    def export_drafts(self):
        calculator_values = {**self._calculator_values}
        if self._key is not None:
            calculator_values[self._key] = self.calculator.values()
        return [{"key": list(key), "fields": dict(self._drafts.get(key, {})),
                 "calculator": dict(calculator_values.get(key, {}))}
                for key in dict.fromkeys((*self._drafts, *calculator_values))
                if self._drafts.get(key) or calculator_values.get(key)]

    def restore_drafts(self, drafts):
        self._drafts.clear()
        self._calculator_values.clear()
        for draft in drafts:
            key = draft.get("key") if isinstance(draft, dict) else None
            if not isinstance(key, (list, tuple)) or len(key) != 2 or not all(isinstance(part, str) for part in key):
                continue
            fields = draft.get("fields")
            if isinstance(fields, dict):
                self._drafts[tuple(key)] = {path: value for path, value in fields.items()
                                           if path in self.edits and (isinstance(value, str) or value is None)}
            if isinstance(calculator := draft.get("calculator"), dict):
                self._calculator_values[tuple(key)] = dict(calculator)

    def retain_drafts(self, keys):
        self._drafts = {key: fields for key, fields in self._drafts.items() if key in keys and fields}
        self._calculator_values = {key: values for key, values in self._calculator_values.items() if key in keys and values}

    def first_draft(self):
        return next(iter(self._drafts), None)

    def accept(self, key):
        self._drafts.pop(key, None)

    def _stored_text(self, path):
        group, field = path.split(".")
        value = (self._asset.get(group) or {}).get(field)
        if value is None and field == "gate_lining_multiplier":
            value = DEFAULT_GATE_LINING_MULTIPLIER
        return "" if value is None else str(value)

    def _load(self):
        draft = self._drafts.get(self._key, {})
        for path, edit in self.edits.items():
            edit.setText(draft.get(path, self._stored_text(path)) or "")
        self._refresh_preview()

    def _set_override(self, path, value):
        fields = self._drafts.setdefault(self._key, {})
        if value.strip() and value.strip() == self._stored_text(path):
            fields.pop(path, None)
        else:
            fields[path] = value
        if not fields:
            self._drafts.pop(self._key)

    def _edit_changed(self, path, value):
        if self._key is None:
            return
        self._set_override(path, value)
        if path == "section.wall_thickness_left" and self.same_walls.isChecked():
            self._set_override("section.wall_thickness_right", value)
        self._refresh_preview(editing=path)
        self.draft_changed.emit()

    def _use_channel_dimensions(self, width, height):
        self._set_override("section.inner_width", f"{width:.12g}")
        self._set_override("section.inner_height", f"{height:.12g}")
        self._load()
        self.draft_changed.emit()

    def _restore_reference(self):
        if not self._asset:
            return
        for field in ("inner_width", "inner_height", "base_thickness", "wall_thickness_left", "wall_thickness_right"):
            path = "section." + field
            fields = self._drafts.setdefault(self._key, {})
            if path in gate_user_override_paths(self._asset):
                fields[path] = None
            else:
                fields.pop(path, None)
        if not self._drafts.get(self._key):
            self._drafts.pop(self._key, None)
        self._load()
        self._sync_same_walls()
        self.draft_changed.emit()

    def _candidate(self):
        candidate = copy.deepcopy(self._asset)
        draft = self._drafts.get(self._key, {})
        source = candidate.get("gate_source_parameters") or {}
        overrides = gate_user_override_paths(candidate)
        candidate.setdefault("construction", {}).pop("gate_lining_basis", None)
        overrides.discard("construction.gate_lining_basis")
        for path, label in _FIELDS:
            if path not in draft:
                continue
            group, field = path.split(".")
            target = candidate.setdefault(group, {})
            text = draft[path]
            if text is None:
                if path in source:
                    target[field] = source[path]
                else:
                    target.pop(field, None)
                overrides.discard(path)
                continue
            text = text.strip()
            if not text:
                raise ValueError(f"请填写{label}，或恢复参考值。")
            if field == "concrete_grade":
                target[field] = text
                overrides.add(path)
                continue
            try:
                value = float(text)
            except ValueError:
                value = math.nan
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{label}须填写大于零的数值。")
            target[field] = value
            overrides.add(path)
        if overrides or "gate_user_overrides" in candidate:
            candidate["gate_user_overrides"] = sorted(overrides)
        return candidate

    def _refresh_preview(self, *, editing=None):
        if self._asset is None:
            return
        dirty = self._key in self._drafts or bool(self.calculator.values())
        self.discard_button.setVisible(dirty)
        self.discard_button.setEnabled(dirty)
        self.apply_button.setEnabled(False)
        self.quantity_label.clear()
        captions = [self._route_label, flow_section_label(self._asset.get("flow_section"))]
        for path, edit in self.edits.items():
            set_state(edit, "ewDirty", path in self._drafts.get(self._key, {}))
        station = self._asset.get("gate_station")
        if station is not None:
            captions.append(f"中心桩号 {format_station(station, self._prefix, fixed_precision=True)}")
        try:
            candidate = self._candidate()
        except ValueError as error:
            self.span.setText(" · ".join(filter(None, captions)))
            self.status.setText(str(error))
            self.header.set_status("待补", "warning")
            return
        start, end = gate_station_range(candidate)
        if start is not None and end is not None:
            captions.append(f"{format_station(start, self._prefix, fixed_precision=True)} ～ {format_station(end, self._prefix, fixed_precision=True)}")
        self.span.setText(" · ".join(filter(None, captions)))
        section = resolve_gate_section(candidate, self._reference)
        for path, edit in self.edits.items():
            value = section.get(path.split(".")[-1]) if path.startswith("section.") else None
            edit.setPlaceholderText(str(value) if isinstance(value, str) else f"{value:.6g}" if value is not None else
                f"{DEFAULT_GATE_LINING_MULTIPLIER:g}" if path.endswith("gate_lining_multiplier") else "")
            if editing != path:
                text = self._drafts.get(self._key, {}).get(path, self._stored_text(path))
                if text is None or (not text and path not in self._drafts.get(self._key, {})):
                    group, field = path.split(".")
                    value = value if group == "section" else (candidate.get(group) or {}).get(field)
                    if value is None and field == "gate_lining_multiplier":
                        value = DEFAULT_GATE_LINING_MULTIPLIER
                    text = str(value) if isinstance(value, str) else f"{float(value):.12g}" if value is not None else ""
                edit.setText(text)
        from .field_applicability import parameter_badge
        saved_section = resolve_gate_section(self._asset, self._reference)
        same_walls = self.same_walls.isChecked()
        for path, title in _FIELDS:
            group, field = path.split(".")
            stored = saved_section.get(field) if group == "section" else (self._asset.get(group) or {}).get(field)
            if stored is None and field == "gate_lining_multiplier":
                stored = DEFAULT_GATE_LINING_MULTIPLIER
            if path == "section.concrete_grade" and stored in (None, ""):
                badge, color = "可选", "#687582"
            else:
                badge, color = parameter_badge(self._asset, path, stored)
                if path in gate_user_override_paths(self._asset):
                    badge, color = "已核", "#29734A"
            display_title = "边墙厚度（m）" if same_walls and path == "section.wall_thickness_left" else title
            self.field_labels[path].setText(display_title + "  " + badge)
            self.field_labels[path].setStyleSheet(f"color:{color}")
        self.preview.set_gate_section(section)
        try:
            items = gate_quantity_items(candidate, self._reference)
        except ValueError as error:
            self.status.setText(str(error))
            self.header.set_status("待补", "warning")
            return
        if items:
            details = [f"{item['name']} {item['quantity']:.3f} m³" for item in items]
            details.append(f"合计 {math.fsum(item['quantity'] for item in items):.3f} m³")
            self.quantity_label.setText("  ·  ".join(details))
        missing = gate_missing_fields(candidate, self._reference)
        self.header.set_status("待补" if missing else "可算", "warning" if missing else "success")
        self.status.setText("待补 " + "、".join(construction_field_label(path) for path in missing) if missing else "")
        changed = any(candidate.get(key, {}) != self._asset.get(key, {}) for key in ("section", "construction"))
        self.apply_button.setEnabled(not missing and (self._key in self._drafts or changed))

    def _calculator_edited(self):
        self.discard_button.setEnabled(True)
        self.discard_button.show()
        self.draft_changed.emit()

    def _discard(self):
        self._drafts.pop(self._key, None)
        self._calculator_values.pop(self._key, None)
        self.calculator.set_values({}, defaults=self._calculator_defaults)
        suggested = self.calculator.suggest_dimensions() if not self.calculator.isHidden() else None
        self._suggested_dimensions = dict(zip(("inner_width", "inner_height"), suggested)) if suggested else {}
        self._load()
        self._sync_same_walls()
        self.draft_changed.emit()

    def _apply(self):
        if self.apply_button.isEnabled():
            self.applied.emit(self._key, self._candidate())
