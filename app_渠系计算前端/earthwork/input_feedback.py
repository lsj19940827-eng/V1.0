"""Common feedback for engineering quantity input forms."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QScrollArea, QTabWidget
from qfluentwidgets import InfoBar, InfoBarPosition

from .theme import set_state


def input_warning(parent, title, message, edit=None):
    if edit is not None:
        set_state(edit, "ewInvalid", True)
        child = edit
        while (ancestor := child.parentWidget()) is not None:
            if isinstance(ancestor, QTabWidget):
                for index in range(ancestor.count()):
                    if ancestor.widget(index).isAncestorOf(edit):
                        ancestor.setCurrentIndex(index)
                        break
            if isinstance(ancestor, QScrollArea):
                ancestor.ensureWidgetVisible(edit)
            child = ancestor
        edit.setFocus(Qt.OtherFocusReason)
        if isinstance(edit, QLineEdit):
            edit.selectAll()
    InfoBar.warning(title, str(message), parent=parent.window(), duration=4500,
                    position=InfoBarPosition.TOP_RIGHT)
