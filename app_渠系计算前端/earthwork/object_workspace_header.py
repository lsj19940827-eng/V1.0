"""Object identity and actions shared by construction workspaces."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QLabel, QVBoxLayout, QWidget

from .theme import set_role


class ObjectWorkspaceHeader(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        line = QHBoxLayout()
        self.title = QLabel()
        self.title.setTextFormat(Qt.PlainText)
        self.title.setWordWrap(True)
        set_role(self.title, "objectTitle")
        line.addWidget(self.title)
        self.badge = QLabel()
        self.badge.setTextFormat(Qt.PlainText)
        self.badge.hide()
        line.addWidget(self.badge)
        line.addStretch(1)
        self.actions = QHBoxLayout()
        line.addLayout(self.actions)
        layout.addLayout(line)
        self.meta = QLabel()
        self.meta.setTextFormat(Qt.PlainText)
        self.meta.setWordWrap(True)
        set_role(self.meta, "subtitle")
        layout.addWidget(self.meta)

    def add_action(self, title, callback):
        button = QPushButton(title)
        self.actions.addWidget(button)
        button.clicked.connect(callback)
        button.hide()
        return button

    def set_status(self, text, role="chip"):
        self.badge.setText(text)
        set_role(self.badge, role)
        self.badge.setVisible(bool(text))
