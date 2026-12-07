"""Undoable construction edits, scoped to the current workbench and project."""
from collections import deque
from copy import deepcopy
from functools import wraps

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QLineEdit,
                               QPlainTextEdit, QTextEdit, QWidget)
from qfluentwidgets import InfoBar, InfoBarPosition, PushButton


def records_edit(label):
    def decorate(method):
        @wraps(method)
        def run(panel, *args, **kwargs):
            history = getattr(panel, "edit_history", None)
            if history is None or history.active or panel._restoring:
                return method(panel, *args, **kwargs)
            before = history.snapshot()
            history.active = True
            try:
                result = method(panel, *args, **kwargs)
                history.record(label, before)
                return result
            finally:
                history.active = False
        return run
    return decorate


class WorkbenchEditHistory(QObject):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.undo = deque(maxlen=20)
        self.redo = deque(maxlen=20)
        self.active = False
        QApplication.instance().installEventFilter(self)

    def clear(self):
        self.undo.clear()
        self.redo.clear()

    def bind_discard(self, button):
        before = []
        def capture():
            before.clear()
            if not self.active:
                before.append(self.snapshot())
        def finish():
            if before:
                self.record("放弃修改", before.pop())
        button.pressed.connect(capture)
        button.clicked.connect(finish)

    def snapshot(self):
        from .workbench_panel import serialize_inputs
        panel = self.panel
        drafts = {name: editor.export_drafts() for name, editor in self.editors().items()}
        sections = deepcopy(panel._section_drafts)
        workspace = panel._saved_workspace_state()
        state = (workspace or {}).get("editor", {})
        if state.get("pending_draft"):
            sections[state["route_id"], state.get("part_id") or state["group_id"]] = state
        drafts["sections"] = sections
        drafts["connections"] = deepcopy(panel._connection_draft_state)
        return {"inputs": serialize_inputs(panel._inputs), **drafts}

    def editors(self):
        panel = self.panel
        return {"pipe": panel.pipe_general, "special": panel.pipe_segments, "profile": panel.pipe_profile_editor,
                "bore": panel.section_bore_card, "gate": panel.gate_page}

    def record(self, label, before):
        after = self.snapshot()
        changes = {key: (value, after[key]) for key, value in before.items() if value != after[key]}
        if changes:
            entry = label, changes
            self.undo.append(entry)
            self.redo.clear()
            if self.panel.isVisible() and not self.panel._restoring:
                bar = InfoBar.success("已" + label, "", parent=self.panel, duration=2500,
                                      position=InfoBarPosition.BOTTOM_RIGHT)
                button = PushButton("撤销", bar)
                bar.addWidget(button)
                def revert():
                    if self.undo and self.undo[-1] is entry and self.restore():
                        bar.close()
                    else:
                        button.setText("请先撤销后续修改")
                        button.setEnabled(False)
                button.clicked.connect(revert)

    def restore(self, redo=False):
        from .workbench_panel import restore_inputs
        panel = self.panel
        source, destination = (self.redo, self.undo) if redo else (self.undo, self.redo)
        if not source or self.active or panel.runner.isRunning():
            return False
        label, changes = source[-1]
        current = self.snapshot()
        old, new = (0, 1) if redo else (1, 0)
        if any(current[key] != values[old] for key, values in changes.items()):
            InfoBar.warning("当前修改已变化", "请先处理后续修改，再撤销或重做此项。",
                            parent=panel, duration=3500, position=InfoBarPosition.BOTTOM_RIGHT)
            return False
        self.active = True
        try:
            if "inputs" in changes:
                panel._inputs = restore_inputs(deepcopy(changes["inputs"][new]))
                # The captured inputs already include the corresponding source diagnostics.
                panel._invalidate()
            for key, editor in self.editors().items():
                if key in changes:
                    editor.restore_drafts(deepcopy(changes[key][new]))
            if "connections" in changes:
                panel._connection_draft_state = deepcopy(changes["connections"][new])
            section_changed = "sections" in changes
            if section_changed:
                panel._dispose_section_workspace()
                panel._pending_workspace_state = None
                panel._section_drafts.clear()
                panel._section_drafts.update(deepcopy(changes["sections"][new]))
            panel._refresh_assets()
            if panel.section_views.currentWidget() is panel.section_scroll and panel._workbench_object:
                panel._open_section_preparation_item(*panel._workbench_object)
            panel._refresh_workflow()
            panel.data_changed.emit()
            destination.append(source.pop())
            action = "重做" if redo else "撤销"
            InfoBar.info(f"已{action}{label}", "", parent=panel, duration=2500,
                         position=InfoBarPosition.BOTTOM_RIGHT)
            return True
        finally:
            self.active = False

    def eventFilter(self, watched, event):
        if event.type() not in (QEvent.ShortcutOverride, QEvent.KeyPress):
            return False
        if not isinstance(watched, QWidget) or watched.window() != self.panel.window():
            return False
        if watched is not self.panel and not self.panel.isAncestorOf(watched):
            return False
        redo = event.matches(QKeySequence.Redo) or (
            event.key() == Qt.Key_Y and event.modifiers() == Qt.ControlModifier)
        if not ((redo and self.redo) or (event.matches(QKeySequence.Undo) and self.undo)):
            return False
        editor = QApplication.focusWidget()
        if isinstance(editor, (QAbstractSpinBox, QComboBox)):
            editor = editor.findChild(QLineEdit)
        if isinstance(editor, (QTextEdit, QPlainTextEdit, QLineEdit)) and not editor.isReadOnly():
            document = editor if isinstance(editor, QLineEdit) else editor.document()
            native_available = document.isRedoAvailable() if redo else document.isUndoAvailable()
            if native_available:
                return False
        event.accept()
        if event.type() == QEvent.KeyPress and not event.isAutoRepeat():
            self.restore(redo=redo)
        return True
