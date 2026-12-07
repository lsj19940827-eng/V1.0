"""User-facing regressions covered by the December UX audit."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QWidget


_QAPP = None


@pytest.fixture
def app():
    global _QAPP
    _QAPP = QApplication.instance() or QApplication([])
    return _QAPP


def test_report_edit_preserves_stage_references_and_project_boundary(app, tmp_path, monkeypatch):
    from app_渠系计算前端 import report_meta as reports
    from app_渠系计算前端.project_codec import ProjectCodec
    from app_渠系计算前端.project_manager import ProjectManager

    settings = QSettings(str(tmp_path / "preferences.ini"), QSettings.IniFormat)
    monkeypatch.setattr(reports, "_qs", lambda: settings)
    monkeypatch.setattr(reports, "_active_meta", None)
    parent = QWidget()
    pm = ProjectManager(parent)
    parent.project_manager = pm
    reports.save_meta(reports.ReportMeta(project_name="甲工程", design_stage="施工图"))
    editor = reports.ProjectSettingsDialog(parent)
    editor.show()
    editor.findChild(reports.QTabWidget).setCurrentIndex(2)
    editor.ed_ref_input.setFocus()
    editor.ed_ref_input.setText("现场复核记录")
    QTest.keyClick(editor.ed_ref_input, Qt.Key_Return)
    assert editor.isVisible() and editor.ref_list.item(0).text() == "现场复核记录"
    editor.ed_calc.setText("张工")
    editor._save_and_accept()
    assert pm.is_dirty and reports.load_meta().design_stage == "施工详图设计"
    reports.save_calc_purpose("aqueduct", "甲工程跨河渡槽")
    snapshot = pm._collect_project_data()
    monkeypatch.setattr(pm, "_check_save_before_close", lambda: True)
    assert pm.new_project()
    assert reports.load_calc_purpose("aqueduct") == ""
    assert reports.load_meta().project_name == "" and reports.load_meta().calculator == "张工"
    pm._apply_project_transaction(ProjectCodec.normalize(snapshot), "")
    assert reports.load_calc_purpose("aqueduct") == "甲工程跨河渡槽"
    parent.close()


def test_word_template_carries_approver_clause_and_no_editor_prompts(tmp_path):
    from docx import Document
    from app_渠系计算前端.export_utils import create_engineering_report_doc_from_template
    from app_渠系计算前端.report_meta_model import ReportMeta
    meta = ReportMeta(project_name="工程", approver="陈工", mandatory_clause="执行条款 5.1")
    doc = create_engineering_report_doc_from_template(meta, "渡槽计算书", "跨河渡槽", "核对过流能力", [])
    path = tmp_path / "计算书.docx"
    doc.save(path)
    reopened = Document(path)
    text = "\n".join(p.text for p in reopened.paragraphs)
    assert "陈工" in text and "基本资料未填写" not in text
    assert "执行条款 5.1" in reopened.tables[1].cell(5, 1).text


def test_recovery_opens_dirty_copy_until_user_chooses_a_project_path(app, tmp_path, monkeypatch):
    import json
    from app_渠系计算前端 import report_meta as reports
    from app_渠系计算前端.project_manager import ProjectManager
    settings = QSettings(str(tmp_path / "preferences.ini"), QSettings.IniFormat)
    monkeypatch.setattr(reports, "_qs", lambda: settings)
    monkeypatch.setattr(reports, "_active_meta", None)
    backup = tmp_path / "工程_autosave.qxproj"
    backup.write_text(json.dumps({"report_meta": {"project_name": "恢复的工程"}}), encoding="utf8")
    pm = ProjectManager()
    assert pm.recover_backup(str(backup))
    assert pm.current_path == "" and pm.is_dirty
    assert reports.load_meta().project_name == "恢复的工程"
    assert pm.session.path == ""


def test_update_size_and_cancel_reset(app):
    from app_渠系计算前端.update_dialog import UpdateDialog
    dialog = UpdateDialog()
    dialog.show()
    app.processEvents()
    assert dialog._btn_close.geometry().right() < dialog._btn_check.geometry().left()
    dialog._on_check_finished(None)
    app.processEvents()
    assert dialog._btn_close.geometry().right() < dialog._btn_check.geometry().left()
    info = SimpleNamespace(allow_downgrade=False, is_newer_than_local=True, latest_version="2.1",
                           release_date="2026-12-03", can_use_patch=True, changelog="更新",
                           patch_size_mb=3.2, file_size_mb=185, is_forced=False)
    dialog._on_check_finished(info)
    app.processEvents()
    assert dialog._btn_close.geometry().right() < dialog._btn_download.geometry().left()
    shown = dialog._info_text.toPlainText()
    assert "3.2 MB" in shown and "185.0 MB" not in shown
    dialog._btn_cancel.setDisabled(True)
    dialog._btn_cancel.setText("正在取消...")
    dialog._on_download_cancelled()
    assert dialog._btn_cancel.isEnabled() and dialog._btn_cancel.text() == "取消下载"
    dialog.close()


def test_search_enter_click_and_close_select_structure(app):
    from app_渠系计算前端.structure_type_selector import StructureTypeSelector
    dialog = StructureTypeSelector(excluded_items={"明渠-矩形"})
    dialog.show()
    dialog.search.setText("渡槽-U形")
    QTest.keyClick(dialog.search, Qt.Key_Return)
    assert dialog.result() == QDialog.DialogCode.Accepted and dialog.selected_type == "渡槽-U形"
    dialog = StructureTypeSelector()
    dialog.set_current("隧洞-圆形")
    dialog.show()
    dialog._item_cards["分水闸"].click()
    assert dialog.result() == QDialog.DialogCode.Accepted and dialog.selected_type == "分水闸"
    dialog = StructureTypeSelector()
    dialog.set_current("节制闸")
    dialog.show()
    dialog.close()
    assert not dialog.selected_type and dialog.result() == QDialog.DialogCode.Rejected


def test_delete_case_undo_preserves_results_and_later_edits(app):
    from copy import deepcopy
    from PySide6.QtWidgets import QVBoxLayout
    from qfluentwidgets import InfoBar, PushButton
    from app_渠系计算前端.case_manager import CaseWorkbenchStrip

    class Panel(QWidget):
        def __init__(self):
            super().__init__()
            self._case_strip = CaseWorkbenchStrip(self)
            QVBoxLayout(self).addWidget(self._case_strip)
            self._case_strip.remove_current_requested.connect(self.remove)
            self.from_project_dict({"cases": [{"custom_label": "枯水"}, {"custom_label": "丰水"}],
                                    "current_case_idx": 0, "all_results": [[0, {"Q": 2}]]})

        def remove(self):
            self._cases.pop(0)
            self.state["all_results"] = []
            self.sync()

        def sync(self):
            self._case_strip.sync_cases(self._cases, 0, lambda case, i: case["custom_label"])

        def from_project_dict(self, state):
            self.state = deepcopy(state)
            self._cases = self.state["cases"]
            self.sync()

        def to_project_dict(self):
            return deepcopy(self.state)

    window = Panel()
    window.show()
    before = window.to_project_dict()
    window._case_strip._remove_button.click()
    assert window._cases == [{"custom_label": "丰水"}]
    bar = window.findChildren(InfoBar)[-1]
    next(b for b in bar.findChildren(PushButton) if b.text() == "撤销").click()
    assert window.state == before
    window._case_strip._remove_button.click()
    window._cases[0]["custom_label"] = "丰水修订"
    window.state["all_results"] = [[0, {"Q": 7}]]
    bar = window.findChildren(InfoBar)[-1]
    next(b for b in bar.findChildren(PushButton) if b.text() == "撤销").click()
    assert window._cases == [{"custom_label": "丰水修订"}, {"custom_label": "枯水"}]
    assert window.state["all_results"] == [[0, {"Q": 7}]]
    for bar in window.findChildren(InfoBar):
        bar.close()
    QTest.qWait(220)
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    window.close()


def test_export_receipt_has_two_nonmodal_actions_and_dxf_details(app, tmp_path):
    from qfluentwidgets import InfoBar, PushButton
    from app_渠系计算前端.export_utils import ask_open_file
    parent = QWidget()
    parent.show()
    ask_open_file(tmp_path / "轴线.dxf", parent, details="输出 12 个节点")
    receipt = parent.findChild(InfoBar)
    assert receipt is not None and "12 个节点" in receipt.content
    assert {"打开文件", "打开所在文件夹"} <= {button.text() for button in receipt.findChildren(PushButton)}
    receipt.close()
    QTest.qWait(220)
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    parent.close()


def test_result_chips_follow_custom_names_and_selected_case(app):
    from PySide6.QtWidgets import QVBoxLayout
    from app_渠系计算前端.case_manager import CaseWorkbenchStrip
    from app_渠系计算前端.result_navigation import CaseResultNavigationBar
    window = QWidget()
    layout = QVBoxLayout(window)
    window._case_strip = CaseWorkbenchStrip(window)
    bar = CaseResultNavigationBar(window)
    layout.addWidget(window._case_strip)
    layout.addWidget(bar)
    cases = [{"custom_label": ""}, {"custom_label": "丰水工况"}]
    window._case_strip.sync_cases(cases, 1, lambda case, index: case["custom_label"])
    bar.set_items([{"case_idx": i, "label": f"工况{i+1}", "summary": f"Q={i+3}"} for i in range(2)])
    assert bar.chips()[1].text().startswith("丰水工况") and bar.chips()[1].isChecked()
    cases[0]["custom_label"] = "下游设计"
    window._case_strip.sync_cases(cases, 0, lambda case, index: case["custom_label"])
    assert bar.chips()[0].text().startswith("下游设计") and bar.chips()[0].isChecked()
    assert not bar.chips()[1].isChecked()
    window.close()
