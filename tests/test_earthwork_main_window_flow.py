"""Actual main-window navigation, project save and upstream feedback."""
import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from test_app_panel_registry_unit import _get_qapp
from test_section_workbench_ui import inputs


@pytest.mark.parametrize("collapsed", [False, True])
def test_workbench_navigation_drafts_and_upstream_feedback(monkeypatch, tmp_path, collapsed):
    from app_渠系计算前端 import app as host
    from app_渠系计算前端.project_codec import ProjectCodec
    from app_渠系计算前端.project_manager import ProjectManager
    from app_渠系计算前端.startup_context import StartupContext

    app = _get_qapp()
    monkeypatch.setenv("CODEX_FORCE_QTEXTBROWSER", "1")
    monkeypatch.setattr(ProjectManager, "start_auto_save", lambda self: None)
    settings = QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat)
    settings.setValue("ui/navigationCollapsed", collapsed)
    monkeypatch.setattr(host, "QSettings", lambda *args: settings)
    window = host.MainWindow(StartupContext(
                                            update_checks_enabled=False, is_frozen_runtime=False))
    window.show()
    window.activateWindow()
    app.processEvents()
    index = window._panel_stack_indexes
    try:
        window._nav_buttons[index["earthwork"]].click()
        panel = window.earthwork_panel
        assert window.stack.currentWidget() is panel and window._nav_panel.width() == 56
        assert "工程量计算" in window.statusBar().currentMessage()
        assert any(label.text() == "工程量计算" for label in panel.workflow_stepper.findChildren(QLabel))
        assert window._panel_registry.descriptor_for_project_slot("earthwork_panel").title == "工程量计算"
        window.nav_toggle.click()
        assert window._nav_panel.width() == 180
        assert settings.value("ui/navigationCollapsed", type=bool) is collapsed
        window._nav_buttons[index["water_profile"]].click()
        water = window.water_profile_panel
        monkeypatch.setattr(water, "nodes", [object()])
        window._nav_buttons[index["earthwork"]].click()
        assert panel.upstream_button.isVisible() and "待计算" in panel.upstream_button.text()
        panel.upstream_button.click()
        assert window.stack.currentWidget() is water
        monkeypatch.setattr(water, "nodes", [])
        window._nav_buttons[index["earthwork"]].click()
        panel._inputs = inputs(pipe=True)
        panel._refresh_assets()
        panel._show_pipe_segments("N", "A")
        field = panel.pipe_general.edits["construction.working_space_left"]
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, "0.84")
        window._nav_buttons[index["open_channel"]].click()
        assert window._nav_panel.width() == (56 if collapsed else 180)
        window._nav_buttons[index["earthwork"]].click()
        assert window._nav_panel.width() == 56
        assert panel.workflow_stack.currentWidget() is panel.section_page
        assert panel.pipe_general.edits["construction.working_space_left"].text() == "0.84"
        manager = window.project_manager
        manager._current_path = str(tmp_path / "线路.qxproj")
        field.setFocus()
        QTest.keyClick(field, Qt.Key_S, Qt.ControlModifier)
        app.processEvents()
        saved = ProjectCodec.read(manager._current_path)["earthwork_panel"]
        assert saved["workbench_inputs"]["networks"][0]["assets"][0]["construction"]["working_space_left"] == .84
        assert not panel._workspace_has_draft()
        if not collapsed:
            from PySide6.QtWidgets import QFileDialog
            from test_section_workbench_ui import wait_for
            decisions = []
            monkeypatch.setattr(panel, "_draft_leave_decision", lambda: decisions.append("stay") or "stay")
            field = panel.pipe_general.edits["construction.working_space_left"]
            field.setText("0.85")
            filename = manager._current_path
            window.act_new.trigger()
            assert len(decisions) == 1 and panel._workspace_has_draft()
            monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (filename, ""))
            window.act_open.trigger()
            wait_for(app, lambda: not manager._project_open_runner.isRunning())
            manager._recent_projects = [filename]
            window._update_recent_menu()
            window.recent_menu.actions()[0].trigger()
            wait_for(app, lambda: not manager._project_open_runner.isRunning())
            assert not window.close()
            assert decisions == ["stay"] * 4 and manager._current_path == filename
            assert field.text() == "0.85" and panel._workspace_has_draft()
            alternate = tmp_path / "另存线路.qxproj"
            monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(alternate), ""))
            window.act_save_as.trigger()
            assert not panel._workspace_has_draft() and alternate.is_file()
            stored = ProjectCodec.read(alternate)["earthwork_panel"]["workbench_inputs"]
            assert stored["networks"][0]["assets"][0]["construction"]["working_space_left"] == .85
            original = ProjectCodec.read(filename)["earthwork_panel"]["workbench_inputs"]
            assert original["networks"][0]["assets"][0]["construction"]["working_space_left"] == .84
        window._nav_buttons[index["water_profile"]].click()
        water = window.water_profile_panel
        assert water.btn_earthwork.text() == "转入工程量计算"
        monkeypatch.setattr(water, "calculated_nodes", [object()])
        monkeypatch.setattr(water, "_section_sync_ready", True)
        monkeypatch.setattr(water, "is_water_result_current", lambda: False)
        panel._source_hash = "previous"
        window._nav_buttons[index["earthwork"]].click()
        assert panel.workflow_stack.currentWidget() is panel.section_page
        assert panel.upstream_button.isVisible() and "返回推求水面线" in panel.upstream_button.text()
        panel.upstream_button.click()
        assert window.stack.currentWidget() is water
        assert window._nav_panel.width() == (56 if collapsed else 180)
    finally:
        window.project_manager.stop_auto_save()
        if panel := window._panel_registry.get_existing("earthwork"):
            panel.shutdown()
        window.deleteLater()
        app.processEvents()
