# -*- coding: utf-8 -*-
"""Application startup and first result view regression tests."""

import importlib
import os
import sys
import tempfile
import types
from pathlib import Path

import pytest


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "MPLCONFIGDIR",
    str(Path(tempfile.gettempdir()) / "codex-mplconfig"),
)

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BASE_PACKAGE = "app_渠系计算前端"

bootstrap = importlib.import_module(BASE_PACKAGE + ".bootstrap")


def test_windows_platform_wmi_guard_prevents_platform_machine_from_calling_wmi(monkeypatch):
    if not sys.platform.startswith("win"):
        pytest.skip("Windows 专用的启动兼容测试")

    import platform as std_platform

    calls = []

    def _blocking_wmi_query(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("platform WMI query should be disabled before pandas import")

    monkeypatch.setattr(
        std_platform,
        "_v1_platform_wmi_guard_installed",
        False,
        raising=False,
    )
    monkeypatch.setattr(std_platform, "_wmi_query", _blocking_wmi_query, raising=False)
    monkeypatch.setattr(std_platform, "_uname_cache", None, raising=False)

    bootstrap.ensure_safe_windows_platform_queries()

    assert std_platform.machine()
    assert calls == []


def test_initialize_runtime_environment_installs_platform_wmi_guard(monkeypatch):
    calls = []

    monkeypatch.setattr(
        bootstrap,
        "ensure_safe_windows_platform_queries",
        lambda: calls.append("platform_guard"),
    )
    monkeypatch.setattr(bootstrap, "_set_windows_app_user_model_id", lambda: None)
    monkeypatch.setattr(bootstrap.QApplication, "instance", lambda: object())

    bootstrap.initialize_runtime_environment()

    assert calls == ["platform_guard"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows packaged application")
def test_packaged_app_reuses_font_cache_across_launches(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(bootstrap.sys, "frozen", True, raising=False)
    monkeypatch.setattr(bootstrap.QApplication, "instance", lambda: object())
    for name in ("temporary-directory-1", "temporary-directory-2"):
        monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / name))
        bootstrap.initialize_runtime_environment()
        assert Path(os.environ["MPLCONFIGDIR"]) == tmp_path / "CanalHydCalc" / "Cache" / "matplotlib"


def test_package_import_does_not_run_qfluentwidgets_compat(monkeypatch):
    compat = importlib.import_module(BASE_PACKAGE + ".qfluentwidgets_compat")
    calls = []

    monkeypatch.setattr(
        compat,
        "ensure_qfluentwidgets_compat",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    monkeypatch.delitem(sys.modules, BASE_PACKAGE, raising=False)

    importlib.import_module(BASE_PACKAGE)

    assert calls == []


def test_bootstrap_run_builds_main_window_and_starts_update_check(monkeypatch):
    compat_calls = []
    opened_dialog = []
    call_log = []

    class DummyApp:
        def setQuitOnLastWindowClosed(self, enabled):
            call_log.append(("app.setQuitOnLastWindowClosed", enabled))

        def processEvents(self, flags):
            call_log.append("app.processEvents")

        def exec(self):
            call_log.append("app.exec")
            return 123

    class DummyWindow:
        def __init__(self, context, *, defer_initial_panel):
            assert defer_initial_panel
            call_log.append("window.init")
            self.context = context

        def _switch_to(self, index):
            call_log.append(("open_panel", index))

        def prepare_update_prompt(self, *, force_full_package_once=False):
            call_log.append(("prepare_update_prompt", force_full_package_once))

        def showNormal(self):
            call_log.append("window.showNormal")

        def winId(self):
            call_log.append("window.winId")
            return 123

        def raise_(self):
            call_log.append("window.raise")

        def activateWindow(self):
            call_log.append("window.activateWindow")

        def start_silent_update_check(self):
            call_log.append("window.start_silent_update_check")

        def finish_silent_update_check(self):
            call_log.append("window.finish_silent_update_check")

        def _open_update_dialog(self):
            opened_dialog.append(True)

    dummy_app_module = types.ModuleType(BASE_PACKAGE + ".app")
    dummy_app_module.MainWindow = DummyWindow

    monkeypatch.setattr(bootstrap, "initialize_runtime_environment", lambda: call_log.append("initialize_runtime_environment"))
    monkeypatch.setattr(
        bootstrap,
        "ensure_qfluentwidgets_compat",
        lambda: compat_calls.append("ensure_qfluentwidgets_compat"),
    )
    monkeypatch.setattr(bootstrap, "_check_license", lambda: True)
    monkeypatch.setattr(bootstrap, "_setup_matplotlib_dpi", lambda app: None)
    import subprocess
    def unexpected_process(*args, **kwargs):
        pytest.fail("Opening the main window started a subprocess before loading the first panel")
    monkeypatch.setattr(subprocess, "Popen", unexpected_process)
    monkeypatch.setattr(bootstrap, "ensure_application", lambda argv, *, configure_plots: DummyApp())
    monkeypatch.setattr(bootstrap.QCoreApplication, "removePostedEvents", lambda *_args: None)
    def _run_owned_callback(delay_ms, owner, callback):
        # 启动提示必须归属主窗口，替身也严格验证对象上下文和延迟契约。
        assert delay_ms == 300
        assert isinstance(owner, DummyWindow)
        assert callback.__self__ is owner
        callback()

    monkeypatch.setattr(bootstrap.QTimer, "singleShot", _run_owned_callback)
    monkeypatch.setitem(sys.modules, BASE_PACKAGE + ".app", dummy_app_module)

    code = bootstrap.run(
        [
            "main.py",
            bootstrap.updater.UPDATE_FLAG_OPEN_DIALOG,
            bootstrap.updater.UPDATE_FLAG_FORCE_FULL_PACKAGE,
        ]
    )

    assert code == 123
    assert compat_calls == ["ensure_qfluentwidgets_compat"]
    assert call_log == [
        "initialize_runtime_environment",
        ("app.setQuitOnLastWindowClosed", False),
        "window.init",
        ("prepare_update_prompt", True),
        "window.showNormal",
        "window.winId",
        "window.raise",
        "window.activateWindow",
        "app.processEvents",
        ("open_panel", 0),
        "window.start_silent_update_check",
        "app.exec",
        "window.finish_silent_update_check",
    ]
    assert opened_dialog == [True]



@pytest.mark.skipif(sys.platform != "win32", reason="Windows Qt helper path")
def test_missing_renderer_uses_text_view_only_when_component_is_absent(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication
    from app_渠系计算前端 import webview_compat

    app = QApplication.instance() or QApplication([])
    monkeypatch.delenv("CODEX_FORCE_QTEXTBROWSER", raising=False)
    monkeypatch.setenv("QTWEBENGINEPROCESS_PATH", str(tmp_path / "QtWebEngineProcess.exe"))
    monkeypatch.setattr(webview_compat, "_QtWebEngineView", webview_compat._NOT_IMPORTED)
    monkeypatch.setattr(webview_compat, "_WEB_ENGINE_IMPORT_ERROR", None)
    view = webview_compat.create_web_view()
    view.setHtml("<p>计算结果 12.5</p>")
    assert "12.5" in view.toPlainText()
    assert isinstance(webview_compat.get_web_engine_import_error(), FileNotFoundError)
