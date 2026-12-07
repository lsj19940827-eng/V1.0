"""表单内删除操作的短时撤销入口。"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog
from qfluentwidgets import InfoBar, InfoBarPosition, PushButton


def offer_undo(parent, title, restore, *, shortcut=True):
    bar = InfoBar.info(title, "", parent=parent, duration=10000, position=InfoBarPosition.TOP)
    button = PushButton("撤销", bar)
    bar.addWidget(button)

    def undo():
        button.setEnabled(False)
        if restore() is False:
            InfoBar.warning("暂时无法撤销", "对象或区段已变化，请重新选择对应记录。",
                            parent=parent, duration=3500, position=InfoBarPosition.TOP)
            button.setEnabled(True)
        else:
            bar.close()

    button.clicked.connect(undo)
    window = parent.window()
    if shortcut and isinstance(window, QDialog):
        previous = getattr(window, "_delete_undo_shortcut", None)
        if previous is not None:
            previous.setEnabled(False)
            previous.deleteLater()
        shortcut = QShortcut(QKeySequence.Undo, window)
        shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        window._delete_undo_shortcut = shortcut
        def restore_from_keyboard():
            if restore() is not False:
                shortcut.setEnabled(False)
                from shiboken6 import isValid
                if isValid(bar):
                    bar.close()
        shortcut.activated.connect(restore_from_keyboard)
        button.clicked.connect(lambda: shortcut.setEnabled(False))
