"""The same leave/apply/discard decision for construction drafts."""
from PySide6.QtCore import Qt
from qfluentwidgets import MessageBox, PushButton


def confirm_draft_leave(parent, description):
    box = MessageBox("处理未应用修改", description, parent.window())
    box.contentLabel.setTextFormat(Qt.PlainText)
    box.yesButton.setText("应用并继续")
    box.cancelButton.setText("留在此页")
    discard = PushButton("放弃并继续", box.buttonGroup)
    box.buttonLayout.removeWidget(box.yesButton)
    box.buttonLayout.addWidget(discard, 1)
    box.buttonLayout.addWidget(box.yesButton, 1)
    discard.clicked.connect(lambda: box.done(2))
    box.widget.setFixedWidth(max(390, box.widget.width()))
    box.cancelButton.setFocus()
    try:
        return {1: "apply", 2: "discard"}.get(box.exec(), "stay")
    finally:
        box.deleteLater()
