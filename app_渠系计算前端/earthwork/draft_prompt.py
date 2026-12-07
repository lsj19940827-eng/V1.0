"""The same leave/apply/discard decision for construction drafts."""
from PySide6.QtCore import Qt
from qfluentwidgets import MessageBox, PushButton


def confirm_draft_leave(parent, description, *, count=0, closing=False):
    box = MessageBox("处理未应用修改", description, parent.window())
    box.contentLabel.setTextFormat(Qt.PlainText)
    box.yesButton.setText("应用修改并关闭" if closing else "应用全部修改并继续")
    box.cancelButton.setText("留在此页")
    review = PushButton("放弃修改并关闭" if closing else "逐项处理", box.buttonGroup)
    if count:
        box.contentLabel.setText(f"{count} 个工程对象有未应用修改。\n{description}")
    box.buttonLayout.removeWidget(box.yesButton)
    box.buttonLayout.addWidget(review, 1)
    box.buttonLayout.addWidget(box.yesButton, 1)
    review.clicked.connect(lambda: box.done(2))
    box.widget.setFixedWidth(max(470, box.widget.width()))
    box.cancelButton.setFocus()
    try:
        return {1: "apply", 2: "discard" if closing else "review"}.get(box.exec(), "stay")
    finally:
        box.deleteLater()
