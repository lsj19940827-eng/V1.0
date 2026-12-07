# -*- coding: utf-8 -*-
"""应用启动编排，负责运行环境、全局样式、图标和主窗口装配。"""

import os
import sys
from pathlib import Path
from typing import Iterable, Optional

from app_渠系计算前端.runtime_platform import ensure_safe_windows_platform_queries

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer, Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

import updater
from app_渠系计算前端.qfluentwidgets_compat import ensure_qfluentwidgets_compat
from app_渠系计算前端.startup_context import StartupContext
from app_渠系计算前端.styles import GLOBAL_STYLE


PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_ICON_FILE = PROJECT_ROOT / "icon.ico"
SHARED_LOGO_ICON_FILE = PROJECT_ROOT / "app_渠系计算前端" / "resources" / "logo.ico"
APP_USER_MODEL_ID = "CanalHydraulicCalc.App"


def _resolve_app_icon_path() -> str:
    """返回主程序应使用的应用图标路径。"""
    for candidate in (
        APP_ICON_FILE,
        SHARED_LOGO_ICON_FILE,
    ):
        if candidate.exists():
            return str(candidate)
    return ""


def _set_windows_app_user_model_id() -> None:
    """设置 Windows 任务栏应用标识，减少旧图标缓存和分组异常。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            APP_USER_MODEL_ID
        )
    except Exception:
        pass


def _apply_application_icon(app: QApplication) -> None:
    """把统一图标设置到 QApplication，供窗口和弹窗继承。"""
    icon_path = _resolve_app_icon_path()
    if icon_path:
        app.setWindowIcon(QIcon(icon_path))


def initialize_runtime_environment() -> None:
    """创建 QApplication 前应用进程级设置。"""
    ensure_safe_windows_platform_queries()
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    if sys.platform == "win32":
        local_data = os.environ.get("LOCALAPPDATA")
        if getattr(sys, "frozen", False) and local_data:
            # 目录版随程序分发字体。复用 Matplotlib 自带的版本化字体索引。
            os.environ["MPLCONFIGDIR"] = str(Path(local_data) / "CanalHydCalc" / "Cache" / "matplotlib")
        # 结果页使用 HTML/CSS 和本地公式。软件合成也能在缺少 GLES 的桌面显示。
        os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
    if os.environ.get("CANAL_QTWEBENGINE_FORCE_SINGLE_PROCESS", "").strip().lower() in {"1", "true", "yes", "on"}:
        flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        for flag in ("--single-process", "--disable-gpu"):
            if flag not in flags.split():
                flags = f"{flags} {flag}".strip()
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = flags
    _set_windows_app_user_model_id()
    if not QApplication.instance():
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )


def _get_dpi_scale(app: QApplication) -> float:
    screen = app.primaryScreen()
    if screen:
        return screen.devicePixelRatio()
    return 1.0


def _setup_matplotlib_dpi(app: QApplication) -> None:
    """在 QApplication 创建后配置 Matplotlib 显示比例。"""
    try:
        import matplotlib

        matplotlib.use("QtAgg")

        scale = _get_dpi_scale(app)
        fig_dpi = max(100, int(100 * scale))
        matplotlib.rcParams["figure.dpi"] = fig_dpi
        matplotlib.rcParams["savefig.dpi"] = 150

        base_font = max(10, int(10 * scale))
        matplotlib.rcParams["font.size"] = base_font
        matplotlib.rcParams["axes.titlesize"] = base_font + 2
        matplotlib.rcParams["axes.labelsize"] = base_font
        matplotlib.rcParams["xtick.labelsize"] = base_font - 1
        matplotlib.rcParams["ytick.labelsize"] = base_font - 1
        matplotlib.rcParams["legend.fontsize"] = base_font - 1
        matplotlib.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "SimSun"]
        matplotlib.rcParams["axes.unicode_minus"] = False
    except Exception:
        pass


def ensure_application(argv: Optional[Iterable[str]] = None, *, configure_plots: bool = True) -> QApplication:
    """返回已应用全局样式和图标的 QApplication。"""
    argv_list = list(argv) if argv is not None else sys.argv
    app = QApplication.instance() or QApplication(argv_list)
    from app_渠系计算前端.styles import DialogActionStyle
    app.setStyle(DialogActionStyle("Fusion"))
    app.setFont(QFont("Microsoft YaHei", 10))
    app.setStyleSheet(GLOBAL_STYLE)
    _apply_application_icon(app)
    if configure_plots:
        _setup_matplotlib_dpi(app)
    return app


def build_startup_context(*, update_checks_enabled: bool = True) -> StartupContext:
    return StartupContext(
        update_checks_enabled=update_checks_enabled,
        is_frozen_runtime=bool(getattr(sys, "frozen", False)),
    )


def _check_license() -> bool:
    from license_checker import check_license

    return bool(check_license())


def run(argv: Optional[Iterable[str]] = None) -> int:
    """Bootstrap the application and return the process exit code."""
    argv_list = list(argv) if argv is not None else list(sys.argv)
    initialize_runtime_environment()

    ensure_qfluentwidgets_compat()

    if not _check_license():
        return 1

    startup_context = build_startup_context(update_checks_enabled=True)
    app = ensure_application(argv_list, configure_plots=False)
    # 授权弹窗等启动期临时窗口关闭时，Qt 可能提前排入退出事件。
    # 主窗口关闭由 MainWindow.closeEvent 显式结束进程，因此此处禁用隐式退出，
    # 并清理主事件循环开始前遗留的 Quit 事件。
    app.setQuitOnLastWindowClosed(False)
    QCoreApplication.removePostedEvents(app, QEvent.Type.Quit)
    trace_enabled = os.environ.get("CANAL_STARTUP_TRACE", "").strip() == "1"
    if trace_enabled:
        print("[StartupTrace] application_ready", flush=True)

    from app_渠系计算前端.app import MainWindow

    open_update_dialog = updater.UPDATE_FLAG_OPEN_DIALOG in argv_list
    force_full_package = updater.UPDATE_FLAG_FORCE_FULL_PACKAGE in argv_list

    if trace_enabled:
        print("[StartupTrace] main_window_constructor_start", flush=True)
    window = MainWindow(startup_context, defer_initial_panel=True)
    if trace_enabled:
        print("[StartupTrace] main_window_constructor_returned", flush=True)
    if open_update_dialog:
        window.prepare_update_prompt(force_full_package_once=force_full_package)
    window.showNormal()
    native_window_id = int(window.winId())
    window.raise_()
    window.activateWindow()
    app.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
    if trace_enabled:
        geometry = window.frameGeometry()
        print(
            "[StartupTrace] window_show_committed "
            f"visible={window.isVisible()} hidden={window.isHidden()} "
            f"minimized={window.isMinimized()} win_id={native_window_id} "
            f"geometry={geometry.x()},{geometry.y()},{geometry.width()},{geometry.height()}",
            flush=True,
        )
    _setup_matplotlib_dpi(app)
    index = 0
    if "--earthwork" in argv_list:
        index = next(i for i, item in enumerate(window._panel_registry.descriptors) if item.key == "earthwork")
    window._switch_to(index)
    if startup_context.update_checks_enabled:
        window.start_silent_update_check()
    if open_update_dialog:
        QTimer.singleShot(300, window, window._open_update_dialog)
    if trace_enabled:
        print("[StartupTrace] event_loop_enter", flush=True)
        app.aboutToQuit.connect(
            lambda: print("[StartupTrace] application_about_to_quit", flush=True)
        )
    try:
        exit_code = app.exec()
    finally:
        window.finish_silent_update_check()
    if trace_enabled:
        print(
            f"[StartupTrace] event_loop_returned exit_code={exit_code}",
            flush=True,
        )
    return exit_code
