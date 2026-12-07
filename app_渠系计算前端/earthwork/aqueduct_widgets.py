"""Shared controls for the aqueduct construction editors."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from app_渠系计算前端.styles import CollapsibleGroupBox
from .theme import set_role


def dimension_text(value):
    return f"{value:.3f}".rstrip("0").rstrip(".")


def confirm_aqueduct_change(parent, title, message, action):
    from app_渠系计算前端.styles import file_action_prompt
    return bool(file_action_prompt(parent, title, message, action, "留在此页").exec())


class CollapsibleSection(CollapsibleGroupBox):
    def __init__(self, title, summary="", *, expanded=False):
        super().__init__(title, collapsed=not expanded)
        self.content = self.content_widget()
        self.summary = set_role(QLabel(summary), "muted")
        self.header_layout.addWidget(self.summary)

    def set_summary(self, text):
        self.summary.setText(text)

    def set_expanded(self, expanded):
        self.set_collapsed(not expanded)


def align_form_labels(form):
    for row in range(form.rowCount()):
        item = form.itemAt(row, QFormLayout.LabelRole)
        if item is not None and item.widget() is not None:
            item.widget().setMinimumWidth(128)


def order_dialog_actions(box, primary_text="应用到当前渡槽"):
    from app_渠系计算前端.styles import order_dialog_actions as order
    order(box, primary_text)
    for button in box.buttons():
        if box.buttonRole(button) == QDialogButtonBox.AcceptRole:
            set_role(button, "primary")
