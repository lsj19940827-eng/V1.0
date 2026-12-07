"""Editable support schedules, separate from hydraulic section bindings."""
from __future__ import annotations

from copy import deepcopy
import json
import math
import uuid

from app_渠系计算前端.styles import order_dialog_actions
from .theme import WORKBENCH_STYLE
from .choice_display import ChoiceDisplay

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QRadioButton,
    QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget)

from 土石方计算.services.slope_support_quantities import (
    TYPE_LABELS, calculate_slope_support_quantities, default_slope_support_parameters)


PARAMETERS = (
    ("slope_width_m", "坡面展开宽（m，优先采用）"),
    ("height_m", "或：竖直坡高（m）"),
    ("slope_ratio", "坡比 1:m 中的 m"),
    ("shotcrete_thickness_m", "喷混凝土厚度（m）"),
    ("drain_inner_width_m", "排水沟净宽（m）"),
    ("drain_inner_depth_m", "排水沟净深（m）"),
    ("drain_thickness_m", "排水沟混凝土厚度（m）"),
)
ITEMS = {
    "vegetation": ("草皮/喷播绿化", "vegetation", "", "m2"),
    "frame_beam": ("框格梁混凝土", "concrete", "C25", "m3"),
    "planting_soil": ("回填耕植土", "planting_soil", "", "m3"),
    "frame_rebar": ("框格梁钢筋", "steel", "", "kg"),
    "shotcrete": ("喷生态混凝土", "shotcrete", "C25W8F100", "m3"),
    "mesh": ("挂网净面积", "steel_mesh", "Ø6@20cm", "m2"),
    "anchors_3m": ("3m锚杆", "steel", "Ø22", "m"),
    "anchors_6m": ("6m锚杆", "steel", "Ø22", "m"),
    "pvc_drainage": ("PVC排水管", "pvc", "D5cm", "m"),
    "anchor_grouting": ("锚杆灌浆", "grout", "", "m3"),
    "drain_concrete": ("排水沟混凝土", "concrete", "C20", "m3"),
    "mesh_lap_loss": ("挂网搭接增量", "steel_mesh", "Ø6@20cm", "m2"),
}
TYPE_ITEMS = {
    "A": ("vegetation", "drain_concrete"),
    "B": ("vegetation", "frame_beam", "planting_soil", "frame_rebar", "drain_concrete"),
    "C": ("shotcrete", "anchors_3m", "pvc_drainage", "anchor_grouting", "drain_concrete"),
    "D": ("shotcrete", "mesh", "anchors_3m", "anchors_6m", "pvc_drainage", "anchor_grouting", "drain_concrete", "mesh_lap_loss"),
}


class SlopeSupportDialog(QDialog):
    def __init__(self, inputs, parent=None, *, initial_type="A", owner=None):
        super().__init__(parent)
        self.setStyleSheet(WORKBENCH_STYLE)
        self.setWindowTitle("边坡支护数量 · 按类型和长度")
        self.resize(1160, 810)
        self.updated_inputs = deepcopy(inputs)
        self.owner = tuple(owner) if owner else None
        self._other_rows = []
        self.rows = []
        for row in deepcopy(inputs.get("slope_support_rows", [])):
            scope = row.get("route_id"), row.get("asset_id")
            visible = self.owner is None or scope in ((None, None), self.owner, (self.owner[0], None))
            (self.rows if visible else self._other_rows).append(row)
        self.templates = deepcopy(inputs.get("slope_support_templates", []))
        self._editing_id = None
        self._loading = False
        self._form_changed = False
        root = QVBoxLayout(self)
        intro = QLabel("选择支护类型，填写长度与构造尺寸。已有模板可直接复用。")
        intro.setWordWrap(True)
        root.addWidget(intro)
        split = QSplitter()
        root.addWidget(split, 1)
        left = QWidget(); left_layout = QVBoxLayout(left)
        self.rows_table = QTableWidget(0, 5)
        self.rows_table.setHorizontalHeaderLabels(["名称", "类型", "输入长度（m）", "计量倍数", "计量归属"])
        self.rows_table.setColumnHidden(4, self.owner is None)
        self.rows_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.rows_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.rows_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.rows_table.cellClicked.connect(self._select_row)
        left_layout.addWidget(self.rows_table)
        bar = QHBoxLayout()
        for text, callback in (("新增记录", self._new_row), ("删除选中记录", self._delete_row)):
            button = QPushButton(text); button.clicked.connect(callback); bar.addWidget(button)
        left_layout.addLayout(bar)
        self.result_text = QPlainTextEdit(); self.result_text.setReadOnly(True)
        self.result_text.setMaximumHeight(230)
        left_layout.addWidget(self.result_text)
        split.addWidget(left)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        right = QWidget(); form = self.form = QFormLayout(right)
        self.type_choice = QComboBox()
        for code, label in TYPE_LABELS.items(): self.type_choice.addItem(label, code)
        form.addRow("支护类型", self.type_choice)
        self.template_choice = QComboBox()
        self.template_display = ChoiceDisplay(self.template_choice)
        form.addRow("复用模板", self.template_display)
        self.name_edit = QLineEdit(); form.addRow("记录名称", self.name_edit)
        self.assign_owner = QCheckBox("将本条支护归属当前渠道")
        form.addRow(self.assign_owner)
        self.length_edit = QLineEdit(); self.length_edit.setPlaceholderText("必填，m")
        form.addRow("输入长度（m）", self.length_edit)
        self.side_choice = QButtonGroup(self)
        lengths = QVBoxLayout()
        for count, title in ((1, "已汇总总长度（按实计）"), (2, "单侧长度（左右对称，自动 ×2）")):
            button = QRadioButton(title)
            self.side_choice.addButton(button, count)
            lengths.addWidget(button)
        form.addRow("长度口径", lengths)
        self.parameter_edits = {}
        for key, label in PARAMETERS:
            edit = QLineEdit(); edit.setPlaceholderText("留空表示待补")
            self.parameter_edits[key] = edit; form.addRow(label, edit)
        self.drain_check = QCheckBox("计入排水沟（尺寸或每米指标明确后计算）")
        form.addRow(self.drain_check)
        self.drain_check.toggled.connect(self._show_relevant_fields)
        hint = QLabel("每延米指标可覆盖上面的几何计算。新指标留空采用几何公式或列为缺项；清空已引用模板的指标会列为待补。单位m表示每米支护对应的构件总长度，“件”表示每米支护对应的根数。平台和多级坡须按实际范围分别配置。")
        hint.setWordWrap(True); form.addRow(hint)
        self.rates_table = QTableWidget(0, 6)
        self.rates_table.setHorizontalHeaderLabels(["分项", "材质", "等级", "工程量单位", "每米支护的工程量", "编号"])
        self.rates_table.horizontalHeaderItem(4).setToolTip("填每1m单侧支护对应的工程量；例如锚杆单位m填总杆长/m，单位“件”填根/m。不是每根长度。")
        self.rates_table.setMinimumHeight(225)
        self.rates_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.rates_table.setColumnHidden(5, True)
        form.addRow(self.rates_table)
        self.template_name = QLineEdit(); self.template_name.setPlaceholderText("保存后可重复使用")
        form.addRow("模板名称", self.template_name)
        save_template = QPushButton("将当前构造保存为模板"); save_template.clicked.connect(self._save_template)
        form.addRow(save_template)
        self.save_row_button = QPushButton("保存本条记录"); self.save_row_button.clicked.connect(self._save_row)
        form.addRow(self.save_row_button)
        scroll.setWidget(right); split.addWidget(scroll); split.setSizes([440, 690])
        self.error = QLabel(); self.error.setWordWrap(True); self.error.setStyleSheet("color:#A63E2F")
        root.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        order_dialog_actions(buttons, "应用修改")
        buttons.button(QDialogButtonBox.Ok).setText("应用修改")
        buttons.button(QDialogButtonBox.Cancel).setText("放弃修改")
        buttons.accepted.connect(self._finish); buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.type_choice.currentIndexChanged.connect(self._type_changed)
        self.template_choice.currentIndexChanged.connect(self._template_changed)
        self.type_choice.setCurrentIndex(max(0, self.type_choice.findData(initial_type)))
        self._new_row(); self._refresh_rows()
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(90)
        self._preview_timer.timeout.connect(self._preview_form)
        for edit in (self.length_edit, self.name_edit, *self.parameter_edits.values()):
            edit.textChanged.connect(self._form_edited)
        self.side_choice.idToggled.connect(self._form_edited)
        for combo in (self.type_choice, self.template_choice):
            combo.currentIndexChanged.connect(self._form_edited)
        self.drain_check.toggled.connect(self._form_edited)
        self.assign_owner.toggled.connect(self._form_edited)
        self.rates_table.itemChanged.connect(self._form_edited)
        screen = self.screen()
        if screen: self.resize(min(1160, screen.availableGeometry().width()-32), min(810, screen.availableGeometry().height()-70))

    @staticmethod
    def _number(text, label, *, positive=False):
        try: value = float(text)
        except ValueError: raise ValueError(label + "须填写数字") from None
        if not math.isfinite(value) or value < 0 or positive and value <= 0:
            raise ValueError(label + ("须为有限正数" if positive else "须为有限非负数"))
        return value

    def _refresh_templates(self):
        self.template_choice.blockSignals(True)
        self.template_choice.clear(); self.template_choice.addItem("不引用模板 / 当前构造", None)
        for template in self.templates:
            if template["type"] == self.type_choice.currentData():
                self.template_choice.addItem(template.get("name", template["id"]), template["id"])
        self.template_choice.blockSignals(False)
        self.template_display.refresh()

    def _set_rates(self, items=()):
        chosen = {item["component_id"]: item for item in items}
        keys = list(dict.fromkeys([*TYPE_ITEMS[self.type_choice.currentData()], *chosen]))
        self.rates_table.setRowCount(len(keys))
        for row, key in enumerate(keys):
            default = ITEMS.get(key, (key, "", "", "m3")); item = chosen.get(key, {})
            values = (item.get("name", default[0]), item.get("material", default[1]),
                item.get("grade", default[2]), item.get("unit", default[3]), item.get("quantity_per_m", ""), key)
            for column, value in enumerate(values):
                cell = QTableWidgetItem("" if value is None else str(value))
                if column == 3:
                    choice = QComboBox()
                    for unit, label in (("m3", "m³"), ("m2", "m²"), ("m", "m"), ("kg", "kg"), ("count", "件")):
                        choice.addItem(label, unit)
                    choice.setCurrentIndex(choice.findData(value))
                    choice.currentIndexChanged.connect(self._form_edited)
                    self.rates_table.setCellWidget(row, column, choice)
                if column == 5: cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                self.rates_table.setItem(row, column, cell)

    def _type_changed(self):
        if self._loading: return
        self._refresh_templates()
        self._set_parameters(default_slope_support_parameters(self.type_choice.currentData()))
        self._set_rates()

    def _set_parameters(self, parameters):
        for key, edit in self.parameter_edits.items():
            edit.setText(str(parameters[key]) if parameters.get(key) is not None else "")
        self.drain_check.setChecked(parameters.get("drain_enabled", True))
        self._show_relevant_fields()

    def _show_relevant_fields(self):
        self.form.setRowVisible(self.parameter_edits["shotcrete_thickness_m"], self.type_choice.currentData() in {"C", "D"})
        for key in ("drain_inner_width_m", "drain_inner_depth_m", "drain_thickness_m"):
            self.form.setRowVisible(self.parameter_edits[key], self.drain_check.isChecked())

    def _template_changed(self):
        if self._loading: return
        template = next((t for t in self.templates if t["id"] == self.template_choice.currentData()), None)
        if template:
            self._set_parameters({**default_slope_support_parameters(template["type"]), **template.get("parameters", {})})
            self._set_rates(template.get("per_m_items", []))
            self.template_name.setText(template.get("name", ""))

    def _new_row(self):
        if self._form_changed and not self._save_row():
            return
        self._editing_id = None; self.rows_table.clearSelection(); self.rows_table.setCurrentCell(-1, -1)
        self.assign_owner.setChecked(False)
        self.assign_owner.hide()
        self.name_edit.clear(); self.length_edit.clear(); self.template_name.clear()
        self.side_choice.button(1).setChecked(True); self._type_changed(); self.error.clear()
        self._form_changed = False

    def _read_construction(self):
        parameters = {"drain_enabled": self.drain_check.isChecked()}
        for key, edit in self.parameter_edits.items():
            # A blank is an explicit missing value. Omitting it would restore
            # the old dimension from the referenced template during merging.
            parameters[key] = (self._number(edit.text().strip(), dict(PARAMETERS)[key])
                               if edit.text().strip() else None)
        template = next((t for t in self.templates if t["id"] == self.template_choice.currentData()), {})
        inherited = {item["component_id"] for item in template.get("per_m_items", [])}
        items = []
        for row in range(self.rates_table.rowCount()):
            values = [self.rates_table.item(row, col).text().strip() for col in range(6)]
            if not values[4] and values[5] not in inherited: continue
            values[3] = self.rates_table.cellWidget(row, 3).currentData()
            items.append(dict(zip(("name", "material", "grade", "unit"), values[:4]),
                component_id=values[5], quantity_per_m=(self._number(values[4], values[0]+"每延米指标") if values[4] else None)))
        return parameters, items

    def _read_row(self):
        parameters, items = self._read_construction()
        row = {"id": self._editing_id or "support_"+uuid.uuid4().hex[:16],
            "type": self.type_choice.currentData(), "name": self.name_edit.text().strip() or self.type_choice.currentText(),
            "length_m": self._number(self.length_edit.text().strip(), "支护长度", positive=True),
            "side_count": self.side_choice.checkedId(), "parameters": parameters, "per_m_items": items}
        previous = next((item for item in self.rows if item["id"] == row["id"]), None)
        if previous:
            row = {**previous, **row}
            row.pop("template_id", None)
        if self.owner and (not previous or self.assign_owner.isChecked()):
            row["route_id"], row["asset_id"] = self.owner
        if self.template_choice.currentData(): row["template_id"] = self.template_choice.currentData()
        return row

    def _saved_message(self, text):
        self.error.setStyleSheet("color:#207148")
        self.error.setText(text)

    def _error_message(self, text):
        self.error.setStyleSheet("color:#A63E2F")
        self.error.setText(text)

    def _save_row(self):
        try:
            row = self._read_row()
            proposed = [deepcopy(x) for x in self.rows if x["id"] != row["id"]]
            index = next((i for i, x in enumerate(self.rows) if x["id"] == row["id"]), len(proposed))
            proposed.insert(index, row)
            calculate_slope_support_quantities({"slope_support_rows": proposed, "slope_support_templates": self.templates})
        except (ValueError, TypeError) as error:
            self._error_message(str(error)); return False
        self.rows = proposed; self._editing_id = row["id"]
        if row.get("asset_id"):
            self.assign_owner.setChecked(False)
            self.assign_owner.hide()
        self._form_changed = False
        self._saved_message("本条已保存")
        self._refresh_rows(); return True

    def _save_template(self):
        try:
            name = self.template_name.text().strip()
            if not name: raise ValueError("请填写模板名称")
            parameters, items = self._read_construction()
            existing = next((t for t in self.templates if t.get("name") == name and t["type"] == self.type_choice.currentData()), None)
            template = {"id": existing["id"] if existing else "support_template_"+uuid.uuid4().hex[:16],
                "type": self.type_choice.currentData(), "name": name, "parameters": parameters, "per_m_items": items}
            proposed = [t for t in self.templates if t["id"] != template["id"]] + [template]
            calculate_slope_support_quantities({"slope_support_rows": self.rows, "slope_support_templates": proposed})
            self.templates = proposed
            self._refresh_templates(); self.template_choice.setCurrentIndex(self.template_choice.findData(template["id"]))
            self._saved_message("模板已保存")
        except (ValueError, TypeError) as error: self._error_message(str(error))

    def _form_edited(self, *_):
        if not self._loading:
            self._form_changed = True
            self._preview_timer.start()

    def _preview_form(self):
        if not self._form_changed:
            return
        try:
            row = self._read_row()
        except (ValueError, TypeError) as error:
            self.result_text.setPlainText(f"当前记录待补全 · {error}")
            return
        rows = [r for r in self.rows if r["id"] != row["id"]] + [row]
        self._show_quantities(rows, f"当前计量长度 {row['length_m'] * row['side_count']:.3f} m · 试算")

    def _select_row(self, index, _column=0):
        if self._form_changed and self.rows[index]["id"] != self._editing_id:
            if not self._save_row():
                old = next((i for i, r in enumerate(self.rows) if r["id"] == self._editing_id), -1)
                self.rows_table.setCurrentCell(old, 0)
                return
        row = self.rows[index]; self._loading = True
        self._editing_id = row["id"]
        self.assign_owner.setChecked(False)
        self.assign_owner.setVisible(self.owner is not None and not row.get("asset_id"))
        self.type_choice.setCurrentIndex(self.type_choice.findData(row["type"]))
        self._refresh_templates(); self.template_choice.setCurrentIndex(max(0, self.template_choice.findData(row.get("template_id"))))
        template = next((t for t in self.templates if t["id"] == row.get("template_id")), {})
        self.name_edit.setText(row.get("name", "")); self.length_edit.setText(str(row["length_m"]))
        self.side_choice.button(int(row.get("side_count", 1))).setChecked(True)
        self._set_parameters({**default_slope_support_parameters(row["type"]), **template.get("parameters", {}), **row.get("parameters", {})})
        items = {i["component_id"]: i for i in template.get("per_m_items", [])}
        items.update({i["component_id"]: i for i in row.get("per_m_items", [])})
        self._set_rates(items.values()); self.template_name.setText(template.get("name", ""))
        self._loading = False; self.error.clear()
        self._form_changed = False

    def _delete_row(self):
        selected = self.rows_table.selectionModel().selectedRows()
        if not selected:
            self._error_message("请先选择需要删除的支护记录。")
            return
        index = selected[0].row()
        row = self.rows.pop(index)
        self._form_changed = False
        self._new_row()
        self._refresh_rows()
        def restore():
            self.rows.insert(min(index, len(self.rows)), row)
            self._refresh_rows()
        from .undo_feedback import offer_undo
        offer_undo(self, "已删除支护记录 " + str(row.get("name") or row.get("start") or index + 1), restore)

    def _refresh_rows(self):
        self.rows_table.setRowCount(len(self.rows))
        for i, row in enumerate(self.rows):
            scope = "当前渠道" if row.get("asset_id") else "本线路" if row.get("route_id") else "全工程"
            for j, value in enumerate((row.get("name", ""), row["type"], row["length_m"], row.get("side_count", 1), scope)):
                self.rows_table.setItem(i, j, QTableWidgetItem(str(value)))
        self._show_quantities(self.rows, f"已保存 {len(self.rows)} 条支护记录")

    def _show_quantities(self, rows, title):
        try:
            report = calculate_slope_support_quantities({"slope_support_rows": rows, "slope_support_templates": self.templates})
            totals = {}
            for item in report["quantity_items"]:
                key = (item["name"], item["unit"]); totals[key] = totals.get(key, 0.) + item["quantity"]
            unit_labels = {"m3": "m³", "m2": "m²", "m": "m", "kg": "kg", "count": "件"}
            lines = [f"{name}：{value:.3f} {unit_labels.get(unit, unit)}" for (name, unit), value in totals.items()]
            issues = [x.get("message", str(x)) for x in report["scope_issues"]]
            self.result_text.setPlainText("\n".join([title, *lines, *(["待补："+"；".join(issues)] if issues else [])]))
        except (ValueError, TypeError) as error: self.result_text.setPlainText(str(error))

    def _finish(self):
        # Include a populated current form, including edits made after selecting
        # a stored row; blank new forms do not manufacture an empty record.
        if (self._editing_id is not None or self.length_edit.text().strip()) and not self._save_row(): return
        try:
            calculate_slope_support_quantities({"slope_support_rows": self.rows, "slope_support_templates": self.templates})
        except (ValueError, TypeError) as error: self._error_message(str(error)); return
        rows = {row["id"]: row for row in (*self.rows, *self._other_rows)}
        ordered = [rows.pop(row["id"]) for row in self.updated_inputs.get("slope_support_rows", ())
                   if row["id"] in rows]
        self.updated_inputs["slope_support_rows"] = deepcopy([*ordered, *rows.values()])
        self.updated_inputs["slope_support_templates"] = deepcopy(self.templates)
        self.accept()
