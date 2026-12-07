"""General buried sections in the pipe construction workspace."""
from __future__ import annotations

import math
from copy import deepcopy

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from 土石方计算.services.construction_rules import pipe_seat_support_angle
from 土石方计算.services.pipe_batch_parameters import sand_bedding_seat
from 土石方计算.services.pipe_construction_defaults import (
    DEFAULT_MANUAL_BACKFILL_HEIGHT_M, PIPE_BACKFILL_HEIGHT_PATH, excavation_slope_mode, sand_angle_controls_geometry,
)
from 土石方计算.services.pipe_dimensions import construction_pipe_dimension_values
from 土石方计算.services.pipe_general_section import (
    apply_general_section, edited_general_section, general_section_groups,
)
from 土石方计算.services.section_parameter_decisions import section_parameter_decisions
from 土石方计算.services.section_scheme_bindings import _digest, _get, _same, format_station
from 土石方计算.services.special_pipe_materials import _number

from .pipe_section_comparison import PipeSectionComparison
from .theme import set_role, set_state
from .pipe_section_form import (
    LEFT as _LEFT, RIGHT as _RIGHT, SLOPES as _SLOPES,
    PipeSectionEditorDialog, add_form_value, add_numeric_parameter, excavation_slope_text, focus_parameter,
    parameter_unit, section_label,
)


_CHANGED_SCOPE = "一般施工范围已更新，请重新打开断面图。"
_DN = ".nominal_diameter_m"
_WALL = ".construction_wall_thickness_m"
_OD = ".outer_diameter"
_PIPE_SIZES = (_DN, _WALL)
_COUNT = "section.pipe_count"
_SPACING = "section.pipe_spacing"
_FINISH = "construction.target_mode"
_FINISH_DEPTH = "construction.final_cover_depth"
_FINISH_FIELDS = {
    _FINISH_DEPTH: "管外顶至完成面高度",
    "construction.bank_top_width_left": "左侧平台宽度",
    "construction.bank_top_width_right": "右侧平台宽度",
    "construction.bank_slope_left": "左填筑坡比",
    "construction.bank_slope_right": "右填筑坡比",
}
_COVER_MODES = {"cover_depth", "cover_above_terrain"}


def _scheme_title(scheme):
    title = scheme.get("title")
    scheme_id = scheme.get("scheme_id", "")
    if scheme_id.startswith(("tzk_pipe_", "tzk_siphon_")) and scheme_id[-2:-1] == "_":
        label = scheme_id[-1:].upper() + "型"
        if not title:
            return label
        if not title.startswith(label):
            return label + " · " + title
    return title or "已采用施工断面"


def _scope_label(group):
    spans = []
    for key, _, prefix in group["spans"]:
        start, end = key[2:]
        if spans and spans[-1][0] == prefix and math.isclose(start, spans[-1][2], rel_tol=0., abs_tol=1e-7):
            spans[-1] = prefix, spans[-1][1], end
        else:
            spans.append((prefix, start, end))
    return "、".join(f"{format_station(start, prefix, fixed_precision=True)} ～ {format_station(end, prefix, fixed_precision=True)}" for prefix, start, end in spans)


def _draft_key(members, group):
    return _digest([members, [span[0] for span in group["spans"]]])


def _valid_member(member):
    return isinstance(member, (list, tuple)) and len(member) == 2 and all(isinstance(value, str) and value for value in member)


def _pipe_fields(part):
    pipes = (part.get("section") or {}).get("pipes") or []
    if not pipes:
        return [("section", "")]
    return [(f"section.pipes[{i}]", f"（第 {i} 根）" if len(pipes) > 1 else "")
            for i in range(1, len(pipes) + 1)]


def _editable_fields(part):
    fields = {}
    for prefix, suffix in _pipe_fields(part):
        fields[prefix + _DN] = "公称直径" + suffix
        fields[prefix + _WALL] = "壁厚" + suffix
        fields[prefix + _OD] = "施工外径" + suffix
    fields.update({_LEFT: "左工作面宽度", _RIGHT: "右工作面宽度"})
    seat_prefix, seat = sand_bedding_seat(part)
    if seat_prefix:
        fields[seat_prefix + ".base_thickness"] = "砂垫层基底厚度"
        if sand_angle_controls_geometry(seat):
            fields[seat_prefix + ".support_angle"] = "砂垫层包角"
    for path, label in _SLOPES.items():
        side = path.rpartition("_")[2]
        if not excavation_slope_mode(part, side):
            fields[path] = label
    fields[PIPE_BACKFILL_HEIGHT_PATH] = "人工夯实至管顶以上"
    fields.update({_COUNT: "管数", _SPACING: "管间净距", _FINISH: "完成面方式"})
    fields.update((path, label) for path, label in _FINISH_FIELDS.items()
                  if ".bank_slope_" not in path or not _get(part, path.replace("bank_slope_", "bank_stages_")))
    return fields


def _dimension_text(value):
    if value is None:
        return "—"
    text = f"{value:.9f}".rstrip("0")
    text += "0" * max(0, 3 - len(text.partition(".")[2]))
    return text


class PipeGeneralSectionWidget(QWidget):
    inputs_applied = Signal(object)
    draft_changed = Signal()
    conflicting_draft_requested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("pipeGeneralSection")
        self._inputs = {}
        self._live_inputs = self._inputs
        self._live_member_sets = None
        self._members = ()
        self._groups = []
        self._drafts = {}
        self.edits = {}
        self._edit_labels = {}
        self._original_values = {}
        self._diameters = {}
        self._build_ui()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("pipeGeneralSectionCard")
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 11, 18, 11)
        layout.setSpacing(8)
        top = QHBoxLayout()
        self.scope_label = QLabel("一般段范围")
        self.scope = QComboBox()
        self.scope.setAccessibleName("一般段的规格及范围")
        self.scope.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.scope.setMinimumContentsLength(20)
        self.scope.currentIndexChanged.connect(self._select_group)
        self.scope_summary = QLabel()
        self.scope_summary.setTextFormat(Qt.PlainText)
        self.scope_summary.setWordWrap(True)
        self.scope_summary.hide()
        top.addWidget(self.scope_label)
        top.addWidget(self.scope, 1)
        top.addWidget(self.scope_summary, 2)
        top.addStretch(1)
        layout.addLayout(top)
        self.empty = QLabel("当前对象暂无一般段。")
        layout.addWidget(self.empty)
        self.body = QWidget()
        row = QHBoxLayout(self.body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        self.comparison = PipeSectionComparison()
        self.comparison.setMinimumHeight(285)
        self.comparison.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.comparison.model.parameterRequested.connect(self.focus_parameter)
        self.comparison.model_enlargement_requested.connect(self._open_model_editor)
        row.addWidget(self.comparison, 1)

        side = QWidget()
        self.parameter_scroll = set_role(QScrollArea(), "editorScroll")
        self.parameter_scroll.setFrameShape(QFrame.NoFrame)
        self.parameter_scroll.setWidgetResizable(True)
        self.parameter_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.parameter_scroll.setMinimumWidth(230)
        self.parameter_scroll.setMaximumWidth(285)
        self.parameter_scroll.setWidget(side)
        side.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        details = QVBoxLayout(side)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(5)
        self.edit_form = QFormLayout()
        self.edit_form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.edit_form.setVerticalSpacing(4)
        details.addLayout(self.edit_form)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setTextFormat(Qt.PlainText)
        self.error.setStyleSheet("color:#A32632;")
        self.error.hide()
        details.addWidget(self.error)
        self.quantity_estimate = self.comparison.quantity_estimate
        actions = QHBoxLayout()
        self.cancel_button = QPushButton("放弃修改")
        self.cancel_button.clicked.connect(self._cancel)
        self.save_button = QPushButton("应用修改")
        set_role(self.save_button, "primary")
        self.save_button.setToolTip("将修改应用到所列一般施工段范围。")
        self.save_button.clicked.connect(self._save)
        set_role(self.cancel_button, "ghostDanger")
        actions.addWidget(self.cancel_button)
        actions.addStretch(1)
        actions.addWidget(self.save_button)
        details.addStretch(1)
        row.addWidget(self.parameter_scroll)
        layout.addWidget(self.body, 1)
        layout.addLayout(actions)
        self.body.hide()

    def set_live_inputs(self, inputs, *, member_sets=None):
        self._live_inputs = inputs
        self._live_member_sets = {tuple(sorted(set(members))) for members in member_sets} if member_sets is not None else None

    def set_context(self, inputs, member_identities, *, preferred_asset_id=None):
        self._inputs = inputs
        self._live_inputs = inputs
        members = tuple(sorted(set(map(tuple, member_identities))))
        old_group = self._group()
        previous_spans = {span[0] for span in old_group["spans"]} if old_group and members == self._members else set()
        self._members = members
        self._groups = general_section_groups(inputs, members)
        selected, selected_priority = -1, -1
        with QSignalBlocker(self.scope):
            self.scope.clear()
            for index, group in enumerate(self._groups):
                label = _scope_label(group)
                self.scope.addItem(label, group["id"])
                self.scope.setItemData(index, label, Qt.ToolTipRole)
                priority = 0
                if any(span[0] in previous_spans for span in group["spans"]):
                    priority = 1
                if preferred_asset_id and any(preferred_asset_id in (span[0][1], span[1]) for span in group["spans"]):
                    priority += 2
                if self._active_draft(group):
                    priority += 1
                if priority > selected_priority:
                    selected, selected_priority = index, priority
            self.scope.setCurrentIndex(selected)
        multiple = len(self._groups) > 1
        shared_scope = len(self._groups) == 1 and len(self._groups[0]["spans"]) > 1
        self.scope.setVisible(multiple)
        self.scope_summary.setText(_scope_label(self._groups[0]) if shared_scope else "")
        self.scope_summary.setVisible(shared_scope)
        self.scope_label.setVisible(multiple or shared_scope)
        self._select_group()

    def _group(self):
        index = self.scope.currentIndex()
        return self._groups[index] if 0 <= index < len(self._groups) else None

    def _key(self, group):
        return _draft_key(self._members, group)

    def _active_draft(self, group):
        draft = self._drafts.get(self._key(group), {}).get("values", {})
        return bool(draft.keys() & _editable_fields(group["asset"]).keys())

    def _select_group(self, *_):
        group = self._group()
        self.error.hide()
        self.empty.setVisible(group is None)
        self.body.setVisible(group is not None)
        self.save_button.setVisible(group is not None)
        self.cancel_button.hide()
        if group is None:
            return
        self.comparison.set_source(group["scheme"], self._inputs.get("input_files", ()))
        self._load_fields(group)

    def _render(self, updates=None, *, view=None, diameters=None):
        group = self._group()
        if group is None:
            return
        part = edited_general_section(group["asset"], updates) if updates else group["asset"]
        if diameters is None:
            diameters = self._diameters
        for edit, dimension in zip(diameters.values(), construction_pipe_dimension_values(part)):
            self._update_diameter_label(edit, dimension["outer_diameter"])
        scheme = group["scheme"]
        pending = [path for path, decision in section_parameter_decisions(part, scheme).items()
                   if decision["required"] and decision["missing"]]
        render = self.comparison.set_model if view is None else view.set_section_parameters
        render(part, scheme, pending)

    def _load_fields(self, group):
        while self.edit_form.rowCount():
            self.edit_form.removeRow(0)
        part = group["asset"]
        draft = self._drafts.get(self._key(group), {}).get("values", {})
        self._edit_labels = _editable_fields(part)
        self._original_values = {path: self._original_value(part, path) for path in self._edit_labels}
        for (prefix, _), dimension in zip(_pipe_fields(part), construction_pipe_dimension_values(part)):
            for field in _PIPE_SIZES:
                self._original_values[prefix + field] = dimension[field[1:]]
            outside = prefix + _OD
            manual = _get(part, prefix + ".manual_construction_outer_m") is not None or (
                dimension["has_legacy_outer_diameter"] and dimension["material_outer_diameter_m"] is None
            ) or any(
                (part.get(key) or {}).get(outside) is not None
                for key in ("drawing_user_overrides", "section_scheme_user_overrides")
            ) and _get(part, prefix + _WALL) is None
            self._original_values[outside] = dimension["outer_diameter"] if manual else None
        self.edits, self._diameters = self._build_parameter_fields(self.edit_form, group, draft)
        self._watch_form(self.edits, self._on_edit)
        self._on_edit(publish=False)

    def _build_parameter_fields(self, form, group, values):
        part = group["asset"]
        add_form_value(form, "断面方案", _scheme_title(group["scheme"]))
        fields = {}
        diameters = {}
        form.addRow(section_label("管径尺寸"))
        for path, label in self._edit_labels.items():
            if path in {_COUNT, _SPACING, _FINISH} or path in _FINISH_FIELDS:
                continue
            if path == _LEFT:
                form.addRow(section_label("沟槽与构造"))
            fields[path] = add_numeric_parameter(form, path, label, values.get(path, self._original_text(path)))
            fields[path].installEventFilter(self)
            if path.endswith(_OD):
                outside = fields[path]
                outside_caption = form.labelForField(outside)
                outside_caption.setProperty("baseCaption", outside_caption.text())
                outside.setProperty("caption", outside_caption)
                toggle = QCheckBox("手动指定外径")
                toggle.setChecked(bool(outside.text()))
                outside.setReadOnly(not toggle.isChecked())
                outside.setToolTip("自动外径 = 公称直径 + 2 × 施工壁厚。取消手动指定可恢复推算。")
                form.addRow(toggle)
                def set_manual(checked, edit=outside):
                    edit.setReadOnly(not checked)
                    if checked:
                        edit.setText(edit.placeholderText().replace("—", ""))
                        edit.setFocus()
                        edit.selectAll()
                    else:
                        edit.clear()
                toggle.toggled.connect(set_manual)
                diameters[path.removesuffix(_OD)] = outside

        if any(excavation_slope_mode(part, side) for side in ("left", "right")):
            add_form_value(form, "开挖坡比（左 / 右）", excavation_slope_text(part))
        multi = QCheckBox("多管并行")
        form.addRow(multi)
        for path in (_COUNT, _SPACING):
            fields[path] = add_numeric_parameter(form, path, self._edit_labels[path],
                                                 values.get(path, self._original_text(path)))
        count, spacing = fields[_COUNT], fields[_SPACING]
        spacing.setToolTip("填写相邻两根管外壁之间的净距。不同净距可按从左至右以逗号分隔。")
        multi.setChecked(count.text() != "1")

        def show_multi(active):
            form.setRowVisible(count, active)
            form.setRowVisible(spacing, active)

        def set_multi(active):
            show_multi(active)
            if not active:
                count.setText("1")
            elif count.text() == "1":
                count.setText("2")

        multi.toggled.connect(set_multi)
        show_multi(multi.isChecked())

        form.addRow(section_label("回填完成面"))
        finish = fields[_FINISH] = QComboBox()
        finish.setAccessibleName(self._edit_labels[_FINISH])
        finish.setToolTip("按指定完成面整形时，以完成面和实际地形计算挖填。")
        finish.addItem("恢复原地面", "restore_terrain")
        finish.addItem("按指定完成面整形", "cover_depth")
        existing = self._original_values[_FINISH]
        if finish.findData(existing) < 0:
            finish.addItem("仅补填至指定完成面" if existing == "cover_above_terrain" else "沿用当前完成面", existing)
        finish.setCurrentIndex(max(0, finish.findData(values.get(_FINISH, existing))))
        form.addRow(self._edit_labels[_FINISH], finish)
        terrain_note = QLabel("机械夯填厚度随地形计算")
        terrain_note.setWordWrap(True)
        form.addRow(terrain_note)
        finish_fields = [path for path in _FINISH_FIELDS if path in self._edit_labels]
        for path in finish_fields:
            field = fields[path] = add_numeric_parameter(form, path, self._edit_labels[path],
                                                         values.get(path, self._original_text(path)))
            if path == _FINISH_DEPTH:
                field.setMinimumWidth(64)
                field.setPlaceholderText("输入高度")
                field.setToolTip("从管外顶量至回填完成面的竖向高度。")
                field.installEventFilter(self)
            elif ".bank_top_width_" in path:
                field.setToolTip("从该侧管道外缘到填筑平台边缘的水平宽度。")
        staged_sides = "、".join(label for side, label in (("left", "左侧"), ("right", "右侧"))
                               if _get(part, "construction.bank_stages_" + side))
        staged = QLabel(f"{staged_sides}沿用已设填筑分级。") if staged_sides else None
        if staged is not None:
            staged.setWordWrap(True)
            form.addRow(staged)

        pairs = [(path, path[:-4] + "right") for path in fields
                 if path.endswith("_left") and path[:-4] + "right" in fields]
        symmetric = QCheckBox("左右对称")
        symmetric.setChecked(all(fields[left].text() == fields[right].text() for left, right in pairs))
        if pairs:
            form.insertRow(form.getWidgetPosition(fields[pairs[0][0]])[0], symmetric)
        for left, right in pairs:
            fields[left].textEdited.connect(lambda text, dest=right: fields[dest].setText(text) if symmetric.isChecked() else None)

        def show_finish(*_):
            mode = finish.currentData()
            form.setRowVisible(terrain_note, mode == "restore_terrain")
            details = mode in _COVER_MODES
            for path in finish_fields:
                form.setRowVisible(fields[path], details and not (symmetric.isChecked() and path.endswith("_right")))
            if staged is not None:
                form.setRowVisible(staged, details)

            for left, right in pairs:
                if right not in finish_fields:
                    form.setRowVisible(fields[right], not symmetric.isChecked())
                label = form.labelForField(fields[left])
                if isinstance(label, QLabel):
                    title = self._edit_labels[left] + parameter_unit(left)
                    label.setText((title.replace("左侧", "每侧").replace("左", "") if symmetric.isChecked() else title) + "  " + str(label.property("sourceBadge") or ""))
        def toggle_symmetry(enabled):
            if enabled:
                for left, right in pairs:
                    fields[right].setText(fields[left].text())
            show_finish()
        from .field_applicability import parameter_badge
        for path, field in fields.items():
            caption = form.labelForField(field)
            if path != _FINISH_DEPTH and isinstance(caption, QLabel):
                badge, color = parameter_badge(part, path, self._original_values.get(path))
                caption.setProperty("sourceBadge", badge)
                caption.setProperty("sourceColor", color)
                caption.setText(caption.text() + "  " + badge)
                caption.setStyleSheet(f"color:{color}")
        symmetric.toggled.connect(toggle_symmetry)

        finish.currentIndexChanged.connect(show_finish)
        show_finish()
        return fields, diameters

    @staticmethod
    def _original_value(part, path):
        value = _get(part, path)
        if path == _COUNT:
            explicit = _get(part, "section.pipes")
            if explicit:
                return len(explicit)
            if value is None:
                return 1
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                return value
            return int(numeric) if numeric.is_integer() else value
        if path == _FINISH:
            return value or "restore_terrain"
        if path in ("construction.bank_top_width_left", "construction.bank_top_width_right") and value is None:
            return 0
        if value is None and path.endswith(".support_angle"):
            value = pipe_seat_support_angle(sand_bedding_seat(part)[1])
        if value is None and path == PIPE_BACKFILL_HEIGHT_PATH:
            value = DEFAULT_MANUAL_BACKFILL_HEIGHT_M
        return value

    def _original_text(self, path):
        value = self._original_values[path]
        if value is not None and path.endswith(_PIPE_SIZES):
            return f"{value * 1000:.12g}"
        if isinstance(value, (list, tuple)):
            return "，".join(f"{item:g}" for item in value)
        return "" if value is None else str(value)

    def _raw_changes(self, edits=None):
        fields = self.edits if edits is None else edits
        values = {path: str(edit.currentData()) if isinstance(edit, QComboBox) else edit.text().strip()
                  for path, edit in fields.items()}
        if values[_FINISH] not in _COVER_MODES:
            for path in _FINISH_FIELDS:
                values.pop(path, None)
        if values[_COUNT] == "1":
            values.pop(_SPACING)
        changed = {path: value for path, value in values.items() if value != self._original_text(path)}
        for path, edit in fields.items():
            if not path.endswith(_OD) or edit.isReadOnly():
                continue
            prefix = path.removesuffix(_OD)
            if any(prefix + size in changed for size in _PIPE_SIZES):
                changed[path] = values[path]
        return changed

    def _changes(self, raw):
        if raw.get(_FINISH) == "cover_depth" and raw.get(_FINISH_DEPTH, self._original_values[_FINISH_DEPTH]) is None:
            raise ValueError(f"请输入{self._edit_labels[_FINISH_DEPTH]}。")
        values = {}
        for path, value in raw.items():
            if path == _FINISH:
                parsed = value
            elif path.endswith(_OD) and not value:
                parsed = None
            elif path == _SPACING and ("," in value or "，" in value):
                parsed = [_number(item.strip(), self._edit_labels[path]) for item in value.replace("，", ",").split(",")]
            else:
                parsed = _number(value, self._edit_labels[path], positive=path.endswith((_DN, _OD, ".support_angle")))
                if path.endswith(_PIPE_SIZES):
                    parsed /= 1000
            if not _same(parsed, self._original_values[path]) or (path.endswith(_OD) and value and
                    any(path.removesuffix(_OD) + size in raw for size in _PIPE_SIZES)):
                values[path] = parsed
        return values

    @staticmethod
    def _watch_form(fields, callback):
        for edit in fields.values():
            signal = edit.currentIndexChanged if isinstance(edit, QComboBox) else edit.textChanged
            signal.connect(callback)

    @staticmethod
    def _update_diameter_label(edit, value):
        edit.setPlaceholderText(_dimension_text(value))
        caption = edit.property("caption")
        if edit.isReadOnly():
            badge, color = ("自动推算", "#687582") if value is not None else ("待补", "#B5473A")
        else:
            badge = caption.property("sourceBadge")
            color = caption.property("sourceColor")
            if badge == "待补" and edit.text():
                badge, color = "手动指定", "#687582"
        caption.setText(f"{caption.property('baseCaption')}  {badge}")
        caption.setStyleSheet(f"color:{color}")

    @staticmethod
    def _mark_unavailable_diameters(raw, diameters):
        for prefix, edit in diameters.items():
            if any(prefix + field in raw for field in (*_PIPE_SIZES, _OD)):
                PipeGeneralSectionWidget._update_diameter_label(edit, None)

    def _on_edit(self, *_args, publish=True):
        group = self._group()
        if group is None:
            return
        raw = self._raw_changes()
        for path, edit in self.edits.items():
            set_state(edit, "ewDirty", path in raw)
            set_state(edit, "ewInvalid", False)
        error = ""
        try:
            updates = self._changes(raw)
            self._render(updates)
        except ValueError as failure:
            error = str(failure)
            updates = {}
        if publish:
            key = self._key(group)
            if error or updates:
                self._drafts[key] = {"member": list(group["spans"][0][0][:2]),
                                     "members": [list(member) for member in self._members], "values": raw}
            else:
                self._drafts.pop(key, None)
            self.draft_changed.emit()
        self.cancel_button.setEnabled(bool(raw))
        self.cancel_button.setVisible(bool(raw))
        self.save_button.setEnabled(bool(updates))
        if error:
            for path in raw:
                if self._edit_labels[path] in error:
                    set_state(self.edits[path], "ewInvalid", True)
            self.error.setText(error)
            self.error.show()
            if not publish:
                self._render()
            self._mark_unavailable_diameters(raw, self._diameters)
            return
        self.error.hide()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.FocusIn and (path := watched.property("parameter_path")):
            view = self.comparison.model
            parent = watched.parentWidget()
            while parent is not None and parent is not self:
                if isinstance(parent, PipeSectionEditorDialog):
                    view = parent.view
                    break
                parent = parent.parentWidget()
            view.focusParameter(path)
        return super().eventFilter(watched, event)

    def focus_parameter(self, path, *, station=None):
        if not isinstance(path, str) or not path:
            return False
        if station is not None:
            for index, group in enumerate(self._groups):
                if any(span[0][2] <= station <= span[0][3] for span in group["spans"]):
                    self.scope.setCurrentIndex(index)
                    break
        return self._group() is not None and self._focus_edit(self.edits, path)

    @staticmethod
    def _focus_edit(fields, path):
        if path in _FINISH_FIELDS and fields[_FINISH].currentData() not in _COVER_MODES:
            path = _FINISH
        return focus_parameter(fields, path)

    def _cancel(self):
        group = self._group()
        if group is None:
            return
        removed = self._drafts.pop(self._key(group), None)
        self._load_fields(group)
        if removed:
            self.draft_changed.emit()

    def _save(self):
        if self._group() is None:
            return
        self._save_changes(self.edits, self.error)

    def _save_changes(self, edits, error_label, *, dialog=None, opened_group=None):
        group = self._group()
        try:
            if group is None or (opened_group is not None and group is not opened_group):
                raise ValueError(_CHANGED_SCOPE)
            conflict = self.first_unapplied_edit(include_scope=True, overlapping=group["spans"])
            if conflict:
                if dialog is None:
                    self.conflicting_draft_requested.emit(conflict)
                error_label.setText("两份一般段草稿涉及同一范围。请取消其中一份再保存。")
                error_label.show()
                return
            updated = apply_general_section(
                self._inputs, group["spans"], self._changes(self._raw_changes(edits)))
        except (ValueError, TypeError, KeyError, StopIteration) as error:
            error_label.setText(str(error) or "一般段已变化，请重新选择。")
            error_label.show()
            for path, edit in edits.items():
                if self._edit_labels[path] in str(error):
                    set_state(edit, "ewInvalid", True)
                    focus_parameter(edits, path)
                    break
            return
        if dialog is not None:
            dialog.accept()
        self._cancel()
        if updated is not None:
            self.inputs_applied.emit(updated)

    def _open_model_editor(self):
        group = self._group()
        if group is None:
            return
        dialog = PipeSectionEditorDialog(self.window(), object_name="enlargedGeneralPipeSection",
                                         title="一般施工段 · 参数化断面",
                                         terrain_case=self.comparison.terrain_case.currentData())
        original_draft = self._raw_changes()
        fields, diameters = self._build_parameter_fields(dialog.form, group, original_draft)
        dialog.view.parameterRequested.connect(lambda path: self._focus_edit(fields, path))
        def apply_enlarged():
            if self._group() is group and self._raw_changes() != original_draft:
                dialog.message.setText("一般段表单已修改。请核对当前参数后重新放大。")
                dialog.message.show()
                return
            self._save_changes(fields, dialog.message, dialog=dialog, opened_group=group)
        dialog.buttons.accepted.connect(apply_enlarged)

        def refresh(*_):
            raw = {}
            try:
                if self._group() is not group:
                    raise ValueError(_CHANGED_SCOPE)
                raw = self._raw_changes(fields)
                for path, edit in fields.items():
                    set_state(edit, "ewDirty", path in raw)
                    set_state(edit, "ewInvalid", False)
                updates = self._changes(raw)
                self._render(updates, view=dialog.view, diameters=diameters)
            except ValueError as failure:
                dialog.message.setText(str(failure))
                dialog.message.show()
                dialog.save_parameters.setEnabled(False)
                self._mark_unavailable_diameters(raw, diameters)
                return
            dialog.message.hide()
            dialog.save_parameters.setEnabled(bool(updates) or (bool(original_draft) and raw != original_draft))

        self._watch_form(fields, refresh)
        refresh()
        dialog.dirty_check = lambda: self._raw_changes(fields) != original_draft
        dialog.show()

    def first_unapplied_edit(self, *, include_scope=False, overlapping=None, member_scope=None):
        edit = next(self._unapplied_edits(overlapping, member_scope), None)
        if edit is not None:
            member, members, _ = edit
            return (member, members) if include_scope else member

    def unapplied_member_keys(self):
        return {span[0][:2] for _, _, group in self._unapplied_edits() for span in group["spans"]}

    def select_unapplied_group(self, member, members):
        for owner, scope, group in self._unapplied_edits(member_scope=[member]):
            if owner == member and scope == members:
                self.scope.setCurrentIndex(self.scope.findData(group["id"]))
                return

    def _unapplied_edits(self, overlapping=None, member_scope=None):
        scopes = {}
        span_keys = {span[0] for span in overlapping or ()}
        scope_members = set(member_scope) if member_scope is not None else None
        for key, draft in self._drafts.items():
            if not draft["values"]:
                continue
            member = tuple(draft["member"])
            members = tuple(map(tuple, draft.get("members", ())))
            if not members and member in self._members:
                members = self._members
            if not members or (self._live_member_sets is not None and members not in self._live_member_sets):
                continue
            if scope_members is not None and scope_members.isdisjoint(members):
                continue
            if overlapping is not None and (
                    members == self._members or not any(span[:2] in members for span in span_keys)):
                continue
            if members not in scopes:
                groups = (self._groups if self._live_inputs is self._inputs and members == self._members
                          else general_section_groups(self._live_inputs, members))
                scopes[members] = {_draft_key(members, group): group for group in groups}
            group = scopes[members].get(key)
            if group is None or (overlapping is not None
                                 and not any(span[0] in span_keys for span in group["spans"])):
                continue
            if draft["values"].keys() & _editable_fields(group["asset"]).keys():
                yield member, members, group

    def export_drafts(self):
        return deepcopy(self._drafts)

    def restore_drafts(self, state):
        if not isinstance(state, dict):
            self._drafts = {}
            return
        self._drafts = {}
        for key, draft in state.items():
            if not isinstance(draft, dict) or not isinstance(draft.get("values"), dict) or not _valid_member(draft.get("member")):
                continue
            members = draft.get("members", ())
            if isinstance(members, (list, tuple)) and all(_valid_member(member) for member in members):
                self._drafts[key] = deepcopy(draft)

    def reset_context(self):
        self._drafts.clear()
        self._live_member_sets = None
        self.set_context({}, ())
