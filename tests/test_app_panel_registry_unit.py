# -*- coding: utf-8 -*-
"""Unit tests for main-window panel registry wiring."""

import importlib
import os
import sys
import tempfile
import types
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication, QWidget


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
os.environ.setdefault(
    "MPLCONFIGDIR",
    str(Path(tempfile.gettempdir()) / "codex-mplconfig"),
)

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BASE_PACKAGE = "app_渠系计算前端"
_QAPP = None


def _get_qapp():
    global _QAPP
    _QAPP = QApplication.instance() or QApplication([])
    return _QAPP


def _flush_events(rounds=4):
    app = _get_qapp()
    for _ in range(max(1, rounds)):
        app.processEvents()


class _DummyPanel(QWidget):
    data_changed = Signal()

    def __init__(self, name):
        super().__init__()
        self.name = name


class _DummySiphonPanel(_DummyPanel):
    def _save_autosave(self):
        return None


def test_main_window_builds_stack_from_panel_registry(monkeypatch, tmp_path):
    _get_qapp()

    compat_module = importlib.import_module(BASE_PACKAGE + ".qfluentwidgets_compat")
    compat_module.ensure_qfluentwidgets_compat()

    app_module = importlib.import_module(BASE_PACKAGE + ".app")
    project_manager_module = importlib.import_module(BASE_PACKAGE + ".project_manager")
    startup_context_module = importlib.import_module(BASE_PACKAGE + ".startup_context")

    monkeypatch.setattr(project_manager_module.ProjectManager, "start_auto_save", lambda self: None)
    monkeypatch.setattr(project_manager_module.ProjectManager, "check_save_on_close", lambda self: True)

    def _stub_runtime_services(self):
        self.siphon_manager = types.SimpleNamespace(set_project_path=lambda _path: None)
        self.pressure_pipe_manager = types.SimpleNamespace(set_project_path=lambda _path: None)

    monkeypatch.setattr(app_module.MainWindow, "_init_runtime_services", _stub_runtime_services)
    monkeypatch.setattr(app_module, "_create_open_channel_panel", lambda: _DummyPanel("open_channel"))
    monkeypatch.setattr(app_module, "_create_aqueduct_panel", lambda: _DummyPanel("aqueduct"))
    monkeypatch.setattr(app_module, "_create_tunnel_panel", lambda: _DummyPanel("tunnel"))
    monkeypatch.setattr(app_module, "_create_culvert_panel", lambda: _DummyPanel("culvert"))
    monkeypatch.setattr(
        app_module,
        "_create_siphon_panel",
        lambda **kwargs: _DummySiphonPanel("siphon"),
    )
    monkeypatch.setattr(app_module, "_create_pressure_pipe_panel", lambda: _DummyPanel("pressure_pipe"))
    monkeypatch.setattr(
        app_module,
        "_create_water_profile_panel",
        lambda **kwargs: _DummyPanel("water_profile"),
    )
    monkeypatch.setattr(
        app_module,
        "_create_spillway_steep_chute_panel",
        lambda: _DummyPanel("spillway_steep_chute"),
    )
    earthwork_factory_calls = []
    earthwork_source_visits = []

    def _create_dummy_earthwork_panel(*, project_provider, session_provider, project_file_opener=None):
        # 保留工厂的真实关键字契约，同时记录延迟创建和运行时提供者连线。
        earthwork_factory_calls.append((project_provider, session_provider, project_file_opener))
        panel = _DummyPanel("earthwork")
        panel._all_assets = lambda: []
        panel.show_project_and_terrain = lambda: earthwork_source_visits.append(True)
        return panel

    monkeypatch.setattr(app_module, "_create_earthwork_panel", _create_dummy_earthwork_panel)

    startup_context = startup_context_module.StartupContext(
        webengine_mode="standard",
        webengine_probe_result=None,
        update_checks_enabled=False,
        is_frozen_runtime=False,
    )

    window = app_module.MainWindow(startup_context)
    _flush_events()

    titles = [descriptor.title for descriptor in window._panel_registry.descriptors]
    assert titles == [
        "明渠设计",
        "渡槽设计",
        "隧洞设计",
        "暗涵设计",
        "倒虹吸设计",
        "有压管道设计",
        "推求水面线",
        "泄水渠与陡坡",
        "挖填工程量",
    ]
    expected_keys = [
        "open_channel", "aqueduct", "tunnel", "culvert", "siphon",
        "pressure_pipe", "water_profile", "spillway_steep_chute", "earthwork",
    ]
    assert [descriptor.key for descriptor in window._panel_registry.descriptors] == expected_keys
    assert [descriptor.nav_order for descriptor in window._panel_registry.descriptors] == list(range(9))
    assert [descriptor.attr_name for descriptor in window._panel_registry.descriptors] == [
        key + "_panel" for key in expected_keys
    ]
    assert [descriptor.project_slot for descriptor in window._panel_registry.descriptors] == [
        key + "_panel" for key in expected_keys
    ]
    assert [button.text() for button in window._nav_buttons] == titles
    assert window.stack.count() == len(titles)
    assert [
        descriptor.key
        for descriptor in window._panel_registry.descriptors
        if window._panel_registry.get_existing(descriptor.key) is not None
    ] == ["open_channel"]
    assert earthwork_factory_calls == []

    window._switch_to(1)
    assert window._panel_registry.get_existing("aqueduct") is window.aqueduct_panel
    assert window._panel_registry.get_existing("tunnel") is None
    assert window._panel_registry.get_existing("earthwork") is None
    assert earthwork_factory_calls == []

    assert window.open_channel_panel is window._panel_registry.get("open_channel")
    assert window.aqueduct_panel is window._panel_registry.get("aqueduct")
    assert window.tunnel_panel is window._panel_registry.get("tunnel")
    assert window.culvert_panel is window._panel_registry.get("culvert")
    assert window.siphon_panel is window._panel_registry.get("siphon")
    assert window.pressure_pipe_panel is window._panel_registry.get("pressure_pipe")
    assert window.water_profile_panel is window._panel_registry.get("water_profile")
    assert window.spillway_steep_chute_panel is window._panel_registry.get("spillway_steep_chute")
    assert window.earthwork_panel is window._panel_registry.get("earthwork")
    assert window.earthwork_panel.name == "earthwork"
    assert len(earthwork_factory_calls) == 1
    project_provider, session_provider, project_file_opener = earthwork_factory_calls[0]
    project_snapshot = {"source": "registry-test"}
    monkeypatch.setattr(window.project_manager, "collect_earthwork_source", lambda: project_snapshot)
    assert project_provider() is project_snapshot
    assert session_provider() is window.project_manager.session
    assert project_file_opener == window.project_manager.open_loaded_project
    window._switch_to(8)
    assert window.stack.currentWidget() is window.earthwork_panel
    assert len(earthwork_factory_calls) == 1
    assert earthwork_source_visits == [True]
    assert window.btn_project.toolTip() == "项目文件：新建/打开/保存整个工程"

    opened = []
    cancelled = []
    monkeypatch.setattr(window.project_manager, "open_project_async", lambda path=None: opened.append(path))
    recent = str(tmp_path / "近期工程.qxproj")
    window.project_manager._recent_projects = [recent]
    window._update_recent_menu()
    window.act_open.trigger()
    window.recent_menu.actions()[0].trigger()
    assert opened == [None, recent]
    monkeypatch.setattr(window.project_manager._project_open_runner, "isRunning", lambda: True)
    monkeypatch.setattr(window.project_manager._project_open_runner, "cancel", lambda: cancelled.append(True))
    window.project_manager.project_open_progress.emit("正在读取项目 近期工程.qxproj", True)
    assert window._project_open_label.text() == "正在读取项目 近期工程.qxproj"
    assert not window._project_open_feedback.isHidden()
    window._project_open_cancel.click()
    assert cancelled == [True]
    assert not window._project_open_cancel.isEnabled()
    window.project_manager.project_open_progress.emit("", False)
    assert window._project_open_feedback.isHidden()

    window.project_manager._is_dirty = False
    window.deleteLater()
    _flush_events()
