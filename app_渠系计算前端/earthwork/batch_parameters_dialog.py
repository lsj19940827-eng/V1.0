"""Shared selection, prefilling and feedback for construction batch editors."""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QPushButton, QVBoxLayout,
)

from .theme import WORKBENCH_STYLE, set_role


class BatchParametersDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(WORKBENCH_STYLE)
        self.updated_inputs = None
        self.fields = {}
        self._typed = set()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        self.toolbar = QHBoxLayout()
        self.targets_label = QLabel()
        self.toolbar.addWidget(self.targets_label, 1)
        self._selection_buttons = []
        for text, state in (("全选", Qt.Checked), ("清空", Qt.Unchecked)):
            button = QPushButton(text)
            button.clicked.connect(lambda checked, state=state: self._select_all(state))
            self.toolbar.addWidget(button)
            self._selection_buttons.append(button)
        layout.addLayout(self.toolbar)
        self.targets = QListWidget()
        self.targets.setAccessibleName("应用对象")
        self.targets.setAlternatingRowColors(True)
        self.targets.setWordWrap(True)
        self.targets.setMinimumHeight(78)
        layout.addWidget(self.targets, 1)
        self.form = QGridLayout()
        self.form.setVerticalSpacing(6)
        layout.addLayout(self.form)
        self.message = QLabel()
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)
        set_role(self.message, "danger")
        self.message.hide()
        layout.addWidget(self.message)
        footer = QHBoxLayout()
        footer.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        apply = QPushButton("应用修改")
        apply.setDefault(True)
        set_role(apply, "primary")
        apply.clicked.connect(self.accept)
        footer.addWidget(apply)
        layout.addLayout(footer)
        self.targets.itemChanged.connect(self._refresh_values)

    def _add_field(self, key, title):
        row = self.form.rowCount()
        check, edit = QCheckBox(title), QLineEdit()
        self.fields[key] = check, edit
        edit.setEnabled(False)
        edit.setAccessibleName(title)
        check.toggled.connect(edit.setEnabled)
        edit.textEdited.connect(lambda: self._typed.add(key))
        edit.textChanged.connect(lambda: set_role(edit, ""))
        check.toggled.connect(lambda: set_role(edit, ""))
        self.form.addWidget(check, row, 0)
        self.form.addWidget(edit, row, 1)
        return check, edit

    def _select_all(self, state):
        with QSignalBlocker(self.targets):
            for row in range(self.targets.count()):
                self.targets.item(row).setCheckState(state)
        self._refresh_values()

    def _keys(self):
        selected = []
        for row in range(self.targets.count()):
            item = self.targets.item(row)
            if item.checkState() == Qt.Checked:
                data = item.data(Qt.UserRole)
                selected.append(tuple(data) if isinstance(data, list) else data)
        return selected

    def _refresh_values(self):
        selected = self._keys()
        self.targets_label.setText(f"应用对象（已选 {len(selected)} / {self.targets.count()}）")
        self.message.hide()
        prefills = self._current_values(selected)
        for key, (_, edit) in self.fields.items():
            if key in self._typed:
                continue
            values = prefills[key]
            value = next(iter(values)) if len(values) == 1 else None
            edit.setText(f"{value:g}" if isinstance(value, (float, int)) else "")
            edit.setPlaceholderText("各段当前值不同" if len(values) > 1 else "填写设计值")

    def _show_error(self, message, edit=None):
        self.message.setText(str(message))
        self.message.show()
        if edit is not None:
            set_role(edit, "danger")
            edit.setFocus()
            edit.selectAll()
