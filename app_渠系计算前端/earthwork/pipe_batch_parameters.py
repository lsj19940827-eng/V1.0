"""Select buried pipe objects and the common construction values to apply."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidgetItem

from 土石方计算.services.pipe_batch_parameters import BATCH_FIELDS, apply_pipe_batch_parameters, pipe_batch_objects
from 土石方计算.services.pipe_dimensions import construction_pipe_dimension_values
from 土石方计算.services.section_scheme_bindings import _get, format_station
from .batch_parameters_dialog import BatchParametersDialog
from .pipe_section_form import section_label, watch_nominal_mm
from .section_preparation import building_display_name, building_structure


class PipeBatchParametersDialog(BatchParametersDialog):
    def __init__(self, inputs, parent=None, *, selected=None, selected_keys=()):
        super().__init__(parent)
        self.setWindowTitle("批量设置施工参数")
        self.resize(520, 450)
        self.inputs = inputs
        self.objects = pipe_batch_objects(inputs)
        checked_keys = set(selected_keys)
        if selected is not None:
            checked_keys.add(selected)
        for key, (network, parts) in self.objects.items():
            route = str(network.get("name") or key[0])
            span = ""
            starts = [p.get("station_start") for p in parts]
            ends = [p.get("station_end") for p in parts]
            if all(v is not None for v in starts + ends):
                prefix = network.get("station_prefix") or "K"
                span = f"　{format_station(min(starts), prefix)} ～ {format_station(max(ends), prefix)}"
            name = building_display_name(parts[0])
            row = QListWidgetItem(f"{route} / {name}　{building_structure(parts[0])}{span}")
            row.setData(Qt.UserRole, key)
            row.setCheckState(Qt.Checked if key in checked_keys else Qt.Unchecked)
            self.targets.addItem(row)
        self.field_checks, self.edits = {}, {}
        for field, (label, _) in BATCH_FIELDS.items():
            if field in {"nominal_mm", "working_space"}:
                title = "管体尺寸（mm）" if field == "nominal_mm" else "沟槽与构造（m）"
                self.form.addWidget(section_label(title), self.form.rowCount(), 0, 1, 2)
            check, edit = self._add_field(field, label)
            self.field_checks[field], self.edits[field] = check, edit
            if field == "nominal_mm":
                warning = watch_nominal_mm(edit, check.toggled)
                self.form.addWidget(warning, self.form.rowCount(), 1)
        self._refresh_values()

    def _current_values(self, selected):
        parts = [part for key in selected for part in self.objects[key][1]]
        values = {}
        for field, (_, paths) in BATCH_FIELDS.items():
            if field in {"nominal_mm", "wall_mm"}:
                dimension = paths[0].removeprefix("section.")
                values[field] = {None if row[dimension] is None else row[dimension] * 1000
                                 for part in parts for row in construction_pipe_dimension_values(part)}
            else:
                values[field] = {_get(part, path) for part in parts for path in paths}
        return values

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
            self.updated_inputs = apply_pipe_batch_parameters(self.inputs, selected, values)
        except (ValueError, TypeError, KeyError) as error:
            invalid = next((self.edits[key] for key in values if BATCH_FIELDS[key][0] in str(error)), None)
            self._show_error(error, invalid)
            return
        super().accept()
