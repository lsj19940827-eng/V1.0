"""单建筑物计算页从输入到导出的交互回归。"""
from importlib import import_module

import pytest
from PySide6.QtWidgets import QApplication, QTextBrowser


@pytest.mark.parametrize(("module", "name"), [
    ("open_channel", "OpenChannelPanel"), ("aqueduct", "AqueductPanel"),
    ("culvert", "CulvertPanel"), ("tunnel", "TunnelPanel"),
    ("pressure_pipe", "PressurePipePanel"),
])
def test_result_buttons_follow_current_inputs_and_project_restore(monkeypatch, module, name):
    app = QApplication.instance() or QApplication([])
    source = import_module(f"app_渠系计算前端.{module}.panel")
    monkeypatch.setattr(source, "create_web_view", QTextBrowser)
    panel = getattr(source, name)()
    try:
        bar = panel.action_bar
        assert not bar.clear_button.isEnabled()
        assert all(not b.isEnabled() for b in bar.export_buttons)
        panel.notebook.setCurrentIndex(1)
        panel._calculate()
        app.processEvents()
        assert panel.notebook.currentIndex() == 0
        assert bar.clear_button.isEnabled()
        assert all(b.isEnabled() for b in bar.export_buttons)
        panel.Q_edit.setText("5.73")
        assert panel._results_dirty
        assert all(not b.isEnabled() for b in bar.export_buttons)
        saved = panel.to_project_dict()
        panel.from_project_dict(saved)
        assert all(not b.isEnabled() for b in bar.export_buttons)
        panel._clear()
        assert not bar.clear_button.isEnabled()
    finally:
        panel.close()
        panel.deleteLater()


def test_malformed_optional_input_marks_control_and_prevents_aqueduct_calculation(monkeypatch):
    app = QApplication.instance() or QApplication([])
    source = import_module("app_渠系计算前端.aqueduct.panel")
    monkeypatch.setattr(source, "create_web_view", QTextBrowser)
    panel = source.AqueductPanel()
    try:
        panel.R_edit.setText("2..5")
        assert panel.R_edit.property("numberValid") is False
        panel._calculate()
        assert not panel.current_result["success"]
        assert "半径" in panel.current_result["error_message"]
        assert not panel.action_bar.export_buttons[-1].isEnabled()
        panel.R_edit.clear()
        panel._calculate()
        assert panel.current_result["success"]
        assert panel.action_bar.export_buttons[-1].isEnabled()
    finally:
        panel.close()
        panel.deleteLater()


def test_culvert_word_export_opens_confirm_dialog_without_name_error(monkeypatch):
    from PySide6.QtWidgets import QDialog
    app = QApplication.instance() or QApplication([])
    source = import_module("app_渠系计算前端.culvert.panel")
    monkeypatch.setattr(source, "create_web_view", QTextBrowser)
    opened = []

    class StubConfirmDialog:
        def __init__(self, module_key, title, auto_purpose, **kwargs):
            opened.append((module_key, title, kwargs.get("n_cases")))

        def exec(self):
            return QDialog.Rejected

    monkeypatch.setattr(source, "WORD_EXPORT_AVAILABLE", True)
    monkeypatch.setattr(source, "ExportConfirmDialog", StubConfirmDialog)
    panel = source.CulvertPanel()
    try:
        panel._calculate()
        app.processEvents()
        panel._export_word()
        assert opened == [("culvert", "暗涵水力计算书", 1)]
    finally:
        panel.close()
        panel.deleteLater()


def test_tunnel_malformed_inputs_highlight_and_report_chinese_error(monkeypatch):
    app = QApplication.instance() or QApplication([])
    source = import_module("app_渠系计算前端.tunnel.panel")
    monkeypatch.setattr(source, "create_web_view", QTextBrowser)
    panel = source.TunnelPanel()
    try:
        panel.D_edit.setText("2..5")
        assert panel.D_edit.property("numberValid") is False
        with pytest.raises(ValueError, match="指定直径 D输入无效"):
            panel._parse_and_calc_case(
                {"section_type": "圆形", "Q": "10", "n": "0.014", "slope_inv": "2000", "v_min": "0.1", "D": "2..5"},
                1,
            )
        with pytest.raises(ValueError, match="指定半径 r输入无效"):
            panel._parse_and_calc_case(
                {"section_type": "马蹄形标准Ⅰ型", "Q": "10", "n": "0.014", "slope_inv": "2000", "v_min": "0.1", "r": "inf"},
                1,
            )
    finally:
        panel.close()
        panel.deleteLater()


def test_culvert_word_section_image_matches_selected_cases(monkeypatch, tmp_path):
    from io import BytesIO
    from zipfile import ZipFile
    from docx import Document
    from matplotlib.figure import Figure

    app = QApplication.instance() or QApplication([])
    source = import_module("app_渠系计算前端.culvert.panel")
    monkeypatch.setattr(source, "create_web_view", QTextBrowser)
    panel = source.CulvertPanel()
    images = []
    savefig = Figure.savefig

    def record_figure(figure, target, **kwargs):
        savefig(figure, target, **kwargs)
        if isinstance(target, BytesIO):
            titles = [axis.get_title().splitlines()[0] for axis in figure.axes]
            images.append((titles, target.getvalue()))

    monkeypatch.setattr(Figure, "savefig", record_figure)
    try:
        panel.Q_edit.setText("10")
        panel._add_case()
        panel.Q_edit.setText("4.25")
        panel._calculate()
        app.processEvents()
        for scope, expected in (
            ("current", ["工况2 Q=4.25"]),
            ("all", ["工况1 Q=10.00", "工况2 Q=4.25"]),
        ):
            panel._word_export_scope = scope
            output = tmp_path / f"{scope}.docx"
            panel._build_word_report(str(output))
            text = "\n".join(p.text for p in Document(output).paragraphs)
            assert "Q = 4.250" in text
            assert ("Q = 10.000" in text) == (scope == "all")
            titles, image = images[-1]
            assert titles == expected
            with ZipFile(output) as document:
                assert any(document.read(p) == image for p in document.namelist() if p.startswith("word/media/"))
        assert len(panel.section_fig.axes) == 2
    finally:
        panel.close()
        panel.deleteLater()
