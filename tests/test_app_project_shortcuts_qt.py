"""Project actions use one real Qt shortcut route, including a closed popup menu."""

import importlib
import os
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

import pytest
from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app_渠系计算前端.panel_registry import PanelDescriptor, PanelRegistry

_QAPP = None
COMMANDS = (
    ("new", "act_new", Qt.Key_N, Qt.ControlModifier, "Ctrl+N"),
    ("open", "act_open", Qt.Key_O, Qt.ControlModifier, "Ctrl+O"),
    ("save", "act_save", Qt.Key_S, Qt.ControlModifier, "Ctrl+S"),
    ("save_as", "act_save_as", Qt.Key_S,
     Qt.ControlModifier | Qt.ShiftModifier, "Ctrl+Shift+S"),
)


class _CountingProjectManager(QObject):
    project_changed = Signal(str)
    dirty_changed = Signal(bool)
    status_message = Signal(str)
    project_open_progress = Signal(str, bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.calls = Counter()
        self.recent_projects = []
        self.session = SimpleNamespace()

    def bind_runtime(self, *args, **kwargs):
        pass

    def start_auto_save(self):
        pass

    def new_project(self):
        self.calls["new"] += 1

    def open_project_async(self, *args):
        self.calls["open"] += 1

    def cancel_project_open(self):
        self.calls["cancel_open"] += 1

    def save_project(self):
        self.calls["save"] += 1

    def save_as_project(self):
        self.calls["save_as"] += 1

    def get_window_title(self, title):
        return title

    def check_save_on_close(self):
        return True

    def finish_background_tasks(self):
        return True


class _InputPanel(QWidget):
    def __init__(self):
        super().__init__()
        self.field = QLineEdit(self)
        QVBoxLayout(self).addWidget(self.field)


@pytest.fixture
def window(monkeypatch, tmp_path):
    global _QAPP
    _QAPP = QApplication.instance() or QApplication([])
    compat = importlib.import_module("app_渠系计算前端.qfluentwidgets_compat")
    compat.ensure_qfluentwidgets_compat()
    module = importlib.import_module("app_渠系计算前端.app")
    context = importlib.import_module("app_渠系计算前端.startup_context")
    monkeypatch.setattr(module, "ProjectManager", _CountingProjectManager)
    monkeypatch.setattr(module, "QSettings", lambda *_: QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat))

    def services(self):
        self.siphon_manager = SimpleNamespace()
        self.pressure_pipe_manager = SimpleNamespace()

    def registry(self):
        return PanelRegistry([
            PanelDescriptor("open_channel", "Shortcut test", 0,
                            "open_channel_panel", _InputPanel,
                            "open_channel_panel"),
        ], self)

    monkeypatch.setattr(module.MainWindow, "_init_runtime_services", services)
    monkeypatch.setattr(module.MainWindow, "_build_panel_registry", registry)
    instance = module.MainWindow(context.StartupContext(
        webengine_mode="standard", webengine_probe_result=None,
        update_checks_enabled=False, is_frozen_runtime=False,
    ))
    # The production constructor creates the menu actions, connects their
    # real project-manager signals and calls the real _init_shortcuts method.
    instance.show()
    instance.activateWindow()
    instance.open_channel_panel.field.setFocus()
    QTest.qWait(20)
    assert not instance.project_menu.isVisible()
    assert _QAPP.activeWindow() is instance
    yield instance
    instance.close()
    instance.deleteLater()
    _QAPP.processEvents()


def test_collapsing_navigation_keeps_actions_and_remembers_preference(window):
    button, = window._nav_buttons
    utilities = [widget for widget, _ in window._nav_utility_buttons]
    titles = ["项目管理", "项目设置", "检查更新"]
    assert [widget.text() for widget in utilities] == titles
    assert window._nav_panel.width() == 180
    window.nav_toggle.click()
    assert window._nav_panel.width() == 56 and button.toolButtonStyle() == Qt.ToolButtonIconOnly
    assert button.accessibleName() == "Shortcut test" and not button.icon().isNull()
    assert window._nav_settings.value("ui/navigationCollapsed", type=bool)
    assert [widget.accessibleName() for widget in utilities] == titles
    assert all(not widget.text() and not widget.icon().isNull() for widget in utilities)
    assert window.btn_project.menu() is window.project_menu
    window.nav_toggle.click()
    assert window._nav_panel.width() == 180 and button.toolButtonStyle() == Qt.ToolButtonTextOnly
    assert not window._nav_settings.value("ui/navigationCollapsed", type=bool)
    assert [widget.text() for widget in utilities] == titles


@pytest.mark.parametrize("command,attribute,key,modifiers,sequence", COMMANDS)
def test_actual_qt_key_and_action_each_call_manager_once(
    window, command, attribute, key, modifiers, sequence,
):
    action = getattr(window, attribute)
    assert action.shortcut() == QKeySequence(sequence)
    ambiguous = []
    for shortcut in window.findChildren(QShortcut):
        shortcut.activatedAmbiguously.connect(
            lambda item=shortcut: ambiguous.append(item.key().toString())
        )
    action.trigger()
    _QAPP.processEvents()
    assert window.project_manager.calls == Counter({command: 1})
    QTest.keyClick(window.open_channel_panel.field, key, modifiers)
    _QAPP.processEvents()
    assert window.project_manager.calls == Counter({command: 2}), ambiguous
    assert not ambiguous


def test_reinitialization_keeps_one_action_per_key_and_no_qshortcut(window):
    window._init_shortcuts()
    window._init_shortcuts()
    assert not window.findChildren(QShortcut)
    for _, attribute, _, _, sequence in COMMANDS:
        action = getattr(window, attribute)
        assert window.actions().count(action) == 1
        assert window.project_menu.actions().count(action) == 1
        assert [item for item in window.actions()
                if item.shortcut() == QKeySequence(sequence)] == [action]


@pytest.mark.parametrize("command,attribute,key,modifiers,sequence", COMMANDS)
def test_keys_work_after_popup_menu_has_been_opened_and_closed(
    window, command, attribute, key, modifiers, sequence,
):
    window.project_menu.popup(window.mapToGlobal(window.rect().center()))
    _QAPP.processEvents()
    assert window.project_menu.isVisible()
    window.project_menu.close()
    window.activateWindow()
    window.open_channel_panel.field.setFocus()
    QTest.qWait(20)
    assert not window.project_menu.isVisible()
    QTest.keyClick(window.open_channel_panel.field, key, modifiers)
    _QAPP.processEvents()
    assert window.project_manager.calls == Counter({command: 1})
