"""Select buried pipe objects and the common construction values to apply."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QListWidgetItem, QPushButton

from 土石方计算.services.pipe_batch_parameters import (
    BATCH_FIELDS, apply_pipe_batch_parameters, has_fixed_excavation_slopes, length_material_batch_overrides, pipe_batch_field_values,
    pipe_batch_objects, supports_sand_bedding,
)
from 土石方计算.services.pipe_construction_defaults import excavation_slope_mode
from 土石方计算.services.pipe_general_section import effective_pipe_sections
from 土石方计算.services.section_scheme_bindings import format_station
from .batch_parameters_dialog import BatchParametersDialog
from .pipe_section_form import excavation_side_text, section_label, watch_nominal_mm
from .section_preparation import building_display_name, building_structure
from .theme import set_role


class PipeBatchParametersDialog(BatchParametersDialog):
    def __init__(self, inputs, parent=None, *, selected=None, selected_keys=(), lock_targets=False):
        super().__init__(parent)
        self.setWindowTitle("批量设置施工参数")
        self.inputs = inputs
        self.objects = pipe_batch_objects(inputs)
        self._lock_targets = bool(lock_targets)
        checked_keys = set(selected_keys)
        if selected is not None:
            checked_keys.add(selected)
        self._locked_keys = tuple(key for key in self.objects if key in checked_keys)
        self._length_overrides = length_material_batch_overrides(
            inputs, self._locked_keys if lock_targets else self.objects)
        self.targets_toggle = None
        if self._lock_targets:
            for button in self._selection_buttons:
                button.hide()
            self.targets_toggle = QPushButton("查看已选管段")
            self.targets_toggle.setFlat(True)
            self.targets_toggle.clicked.connect(self._toggle_locked_targets)
            self.toolbar.addWidget(self.targets_toggle)
            for key in self._locked_keys:
                row = QListWidgetItem(self._target_caption(key))
                row.setData(Qt.UserRole, key)
                row.setFlags(row.flags() & ~Qt.ItemIsUserCheckable)
                self.targets.addItem(row)
            self.targets.setMaximumHeight(110)
            self.targets.hide()
            self.resize(500, 400)
        else:
            for key in self.objects:
                row = QListWidgetItem(self._target_caption(key))
                row.setData(Qt.UserRole, key)
                row.setCheckState(Qt.Checked if key in checked_keys else Qt.Unchecked)
                self.targets.addItem(row)
            self.resize(520, 540)
        self.field_checks, self.edits, self.scope_notes = {}, {}, {}
        for field, (label, _) in BATCH_FIELDS.items():
            if field in {"nominal_mm", "working_space"}:
                title = "管体尺寸（mm）" if field == "nominal_mm" else "沟槽与构造"
                self.form.addWidget(section_label(title), self.form.rowCount(), 0, 1, 2)
            check, edit = self._add_field(field, label)
            self.field_checks[field], self.edits[field] = check, edit
            if field == "nominal_mm":
                warning = watch_nominal_mm(edit, check.toggled)
                self.form.addWidget(warning, self.form.rowCount(), 1)
            elif field in {"bedding_thickness", "bedding_angle", "excavation_slope_left", "excavation_slope_right"}:
                note = set_role(QLabel(), "muted")
                note.setWordWrap(True)
                note.hide()
                self.form.addWidget(note, self.form.rowCount(), 0, 1, 2)
                self.scope_notes[field] = note
        self.sync_bores = QCheckBox("同步更新同管线非开挖公称直径")
        self.form.addWidget(self.sync_bores, self.form.rowCount(), 0, 1, 2)
        self.sync_bores.setEnabled(self.field_checks["nominal_mm"].isChecked())
        self.field_checks["nominal_mm"].toggled.connect(self.sync_bores.setEnabled)
        self._refresh_values()

    def _target_caption(self, key):
        network, parts = self.objects[key]
        route = str(network.get("name") or key[0])
        span = ""
        starts = [p.get("station_start") for p in parts]
        ends = [p.get("station_end") for p in parts]
        if all(v is not None for v in starts + ends):
            prefix = network.get("station_prefix") or "K"
            span = f"　{format_station(min(starts), prefix, fixed_precision=True)} ～ {format_station(max(ends), prefix, fixed_precision=True)}"
        name = building_display_name(parts[0])
        return f"{route} / {name}　{building_structure(parts[0])}{span}"

    def _toggle_locked_targets(self):
        showing = self.targets.isHidden()
        self.targets.setVisible(showing)
        if self.targets_toggle is not None:
            self.targets_toggle.setText("收起已选管段" if showing else "查看已选管段")
        self.layout().activate()
        self.resize(self.width(), max(self.sizeHint().height(), 400))

    def _keys(self):
        if self._lock_targets:
            return list(self._locked_keys)
        return super()._keys()

    def _current_values(self, selected):
        parts = effective_pipe_sections([part for key in selected for part in self.objects[key][1]])
        values = {field: pipe_batch_field_values(parts, field) for field in BATCH_FIELDS}
        for key in selected:
            for overrides in self._length_overrides.get(key, ()):
                for field in ("working_space", "excavation_slope_left", "excavation_slope_right"):
                    values[field].update(overrides[path] for path in BATCH_FIELDS[field][1] if path in overrides)
        return values

    def _set_field_scope(self, field, enabled, message):
        check, edit = self.fields[field]
        check.setEnabled(enabled)
        edit.setEnabled(enabled)
        check.setToolTip(message)
        edit.setToolTip(message)
        note = self.scope_notes[field]
        note.setText(message)
        note.setVisible(bool(message))
        if not enabled:
            check.setChecked(False)
            if field not in self._typed:
                edit.clear()

    def _set_interval_scope(self, field, groups, counts, reason, *, explain_partial=False):
        applicable = sum(count > 0 for count in counts)
        partial = sum(0 < count < len(group) for count, group in zip(counts, groups))
        message = ""
        if applicable < len(groups) or partial:
            message = f"适用 {applicable} / {len(groups)} 个管段"
            if partial:
                message += f"，其中 {partial} 个管段仅部分区间适用"
            if not applicable or explain_partial:
                message += f"（{reason}）"
        self._set_field_scope(field, not groups or applicable > 0, message)

    def _refresh_values(self):
        super()._refresh_values()
        selected = self._keys()
        if self._lock_targets:
            self.targets_label.setText(f"将应用到已选 {len(selected)} 个管段")
        groups = [self.objects[key][1] for key in selected]
        for field, for_angle, support in (
            ("bedding_thickness", False, "砂垫层支承"),
            ("bedding_angle", True, "可调包角的砂垫层支承"),
        ):
            counts = [sum(supports_sand_bedding(part, for_angle=for_angle) for part in group) for group in groups]
            self._set_interval_scope(field, groups, counts, f"所选管段未采用{support}")
        adjustable = [[part for part in group if not has_fixed_excavation_slopes(part)] for group in groups]
        for side in ("left", "right"):
            field = "excavation_slope_" + side
            affected = [part for group in adjustable for part in group if excavation_slope_mode(part, side)]
            if not affected:
                self._set_interval_scope(field, groups, [len(group) for group in adjustable],
                                         "跨水田区间按原图直挖，保留原坡比", explain_partial=True)
                continue
            descriptions = {excavation_side_text(part, side) for part in affected}
            if len(descriptions) > 1:
                modes = {excavation_slope_mode(part, side) for part in affected}
                summary = "、".join(sorted(modes)) + "，各段坡比不同"
            else:
                summary = next(iter(descriptions), "")
            self._set_field_scope(field, False, f"所选管段包含{summary}，请在对应管段调整该侧坡比。")

    def accept(self):
        selected = self._keys()
        if not selected:
            self._show_error("请勾选要设置的管道对象。")
            return
        values = {key: edit.text() for key, (check, edit) in self.fields.items() if check.isChecked()}
        if not values:
            self._show_error("请勾选要修改的施工参数。")
            return
        try:
            result = apply_pipe_batch_parameters(self.inputs, selected, values)
            if "nominal_mm" in values and self.sync_bores.isChecked():
                from 土石方计算.services.earthwork_scope import (
                    TRENCHLESS_RADIAL_CLEARANCE_M, TRENCHLESS_SECTION_OVERRIDE, trenchless_edit_key, update_trenchless_section,
                )
                from 土石方计算.services.pipe_construction_objects import construction_objects, pipe_trenchless_records
                from 土石方计算.services.section_scheme_bindings import _root, _route
                diameter = float(values["nominal_mm"]) / 1000
                targets = set(selected)
                for members in construction_objects(result).values():
                    if not any((_route(owner), _root(part)) in targets for owner, part in members):
                        continue
                    for record in pipe_trenchless_records(result, members):
                        key = trenchless_edit_key(record, allow_incomplete=True)
                        options = record.get(TRENCHLESS_SECTION_OVERRIDE) or {}
                        override = options.get("bore_diameter_override_m")
                        if override is not None and override < diameter:
                            raise ValueError("非开挖手工洞径小于新的公称直径，请先核对该洞段。")
                        result = update_trenchless_section(result, key, bore_diameter_override_m=override,
                            radial_clearance_m=options.get("radial_clearance_m", TRENCHLESS_RADIAL_CLEARANCE_M),
                            nominal_override_m=diameter)
            self.updated_inputs = result
        except (ValueError, TypeError, KeyError) as error:
            invalid = next((self.edits[key] for key in values if BATCH_FIELDS[key][0] in str(error)), None)
            self._show_error(error, invalid)
            return
        super().accept()
