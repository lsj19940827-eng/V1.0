"""Exercise the visible siphon calculation, batch review and file deletion controls."""
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QTabWidget, QTableWidget, QWidget

from app_渠系计算前端.siphon import panel as siphon


class StaticView(QWidget):
    def setHtml(self, *_args):
        pass


@pytest.fixture
def calculated(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(siphon, "create_web_view", lambda parent=None: StaticView(parent))
    monkeypatch.setattr(siphon.SiphonPanel, "_save_autosave", lambda self: None)
    notices = []
    for level in ("warning", "error", "success", "info"):
        monkeypatch.setattr(siphon.InfoBar, level, lambda *a, **kw: notices.append((a, kw)))
    panel = siphon.SiphonPanel(show_case_management=False, disable_autosave_load=True)
    panel.from_dict({"Q": 0.51, "v_guess": 2.0, "n": 0.012, "inc_checked": False, "num_pipes": 1,
                     "plan_feature_points": [{"chainage": 0., "x": 0., "y": 0.},
                                             {"chainage": 120., "x": 120., "y": 0.}]})
    panel._num_pipes_user_confirmed = True
    calculate = next(b for b in panel.findChildren(QPushButton) if b.text() == "计算")
    calculate.click()
    assert panel.calculation_result is not None and panel.calculation_result.total_head_loss > 0, notices
    yield panel
    panel.close()
    panel.deleteLater()
    app.processEvents()


def test_calculate_selects_result_and_geometry_or_input_changes_block_exports(calculated, monkeypatch):
    panel = calculated
    QTest.qWait(300)
    assert panel.params_notebook.currentWidget() is panel._result_tab
    assert panel.get_result() is not None and panel.export_result_button.isEnabled()
    assert panel.detail_text.toPlainText() and panel.clear_result_button.isEnabled()
    original_n = panel.edit_n.text()
    panel.edit_n.setText("0.021")
    assert not panel.export_result_button.isEnabled() and panel.get_result() is None
    assert "total_head_loss" not in panel.to_dict()
    panel.edit_n.setText(original_n)
    assert panel.export_result_button.isEnabled()
    panel.plan_feature_points[-1].chainage += 50.
    panel._refresh_seg_table()
    assert not panel.export_result_button.isEnabled() and panel.get_result() is None
    from app_渠系计算前端 import export_utils
    monkeypatch.setattr(export_utils, "choose_export_path", lambda *a, **kw: pytest.fail("打开了过期成果导出"))
    panel._export_word()
    panel._export_excel()
    panel._export_txt()


def test_double_click_batch_summary_shows_selected_siphon_detail(calculated, monkeypatch):
    from app_渠系计算前端.siphon.multi_siphon_dialog import MultiSiphonDialog
    panel = calculated
    dialog = MultiSiphonDialog.__new__(MultiSiphonDialog)
    QDialog.__init__(dialog)
    dialog.notebook = QTabWidget(dialog)
    dialog.notebook.addTab(QWidget(), "第一处")
    dialog.notebook.addTab(panel, "第二处")
    panel.params_notebook.setCurrentIndex(0)
    panel.summary_text.clear()
    panel.detail_text.clear()
    panel._suppress_result_display = True

    def double_click(window):
        table = window.findChild(QTableWidget)
        table.cellDoubleClicked.emit(0, 1)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", double_click)
    dialog._show_summary_dialog([("第二处", panel)])
    assert dialog.notebook.currentWidget() is panel
    assert panel.params_notebook.currentWidget() is panel._result_tab
    assert panel.result_notebook.currentIndex() == 1
    assert panel.summary_text.toPlainText() and panel.detail_text.toPlainText()
    assert panel._detail_text_cache == panel.detail_text.toPlainText()
    panel.setParent(None)


def test_delete_key_preserves_case_file_when_cancelled_then_deletes_when_confirmed(tmp_path, monkeypatch):
    from app_渠系计算前端 import styles
    from app_渠系计算前端.siphon.case_manager import CaseManager
    from app_渠系计算前端.siphon.case_sidebar import CaseSidebar
    app = QApplication.instance() or QApplication([])
    manager = CaseManager(str(tmp_path))
    case = manager.create_case("枯水工况")
    path = Path(case.file_path)
    sidebar = CaseSidebar(manager)
    sidebar.list_widget.setCurrentRow(0)
    choices = iter([False, True])
    monkeypatch.setattr(styles, "fluent_question", lambda *args: next(choices))
    QTest.keyClick(sidebar.list_widget, Qt.Key_Delete)
    assert path.exists() and sidebar.list_widget.count() == 1 and manager.cases == [case]
    QTest.keyClick(sidebar.list_widget, Qt.Key_Delete)
    assert not path.exists() and sidebar.list_widget.count() == 0 and manager.cases == []
    sidebar.deleteLater()
    app.processEvents()


def test_siphon_long_table_clear_button_and_viewer_checkable_state(calculated):
    from app_渠系计算前端.siphon.viewer_dialog import SiphonCanvasViewerDialog
    panel = calculated
    assert panel.inc_cb.text() == "考虑加大流量"
    clear_buttons = [b for b in panel.findChildren(QPushButton) if b.text() == "清空"]
    assert clear_buttons and all(b.isEnabled() for b in clear_buttons)
    result_clears = [b for b in panel.findChildren(QPushButton) if b.text() == "清空结果"]
    assert len(result_clears) == 1 and result_clears[0] is panel.clear_result_button

    viewer = SiphonCanvasViewerDialog()
    try:
        assert viewer.btn_view_profile.isCheckable() and viewer.btn_view_plan.isCheckable()
        viewer._change_view_mode("plan")
        assert viewer.btn_view_plan.isChecked() and not viewer.btn_view_profile.isChecked()
        viewer._change_view_mode("profile")
        assert viewer.btn_view_profile.isChecked() and not viewer.btn_view_plan.isChecked()
    finally:
        viewer.close()
        viewer.deleteLater()
