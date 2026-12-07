"""渡槽审查中的批量计算与水面线交互回归。"""
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractButton, QDialog, QTableWidgetItem, QTabWidget, QWidget

from app_渠系计算前端.batch import panel as batch
from app_渠系计算前端.water_profile import cad_tools, panel as water
from app_渠系计算前端.water_profile.water_profile_dialogs import BatchChannelConfirmDialog
from 推求水面线.models.data_models import ChannelNode, ProjectSettings
from 推求水面线.models.enums import StructureType


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("section,field_values", [
    ("明渠-U形", {"R": "0.85", "chamfer_angle": "14", "theta": "152"}),
    ("泄水渠与陡坡", {"b": "2.5", "m": "1", "inlet_head": "1.42", "inlet_connection_type_label": "宽顶堰"}),
])
def test_edit_flow_preserves_section_parameters(app, section, field_values):
    editor = batch.BatchPanel()
    table = editor.input_table
    table.setRowCount(1)
    table.setItem(0, batch.COL_SECTION_TYPE, QTableWidgetItem(section))
    values = {"Q": "1", "n": "0.015", "slope_inv": "1000", **field_values}
    dialog = batch.SectionParameterDialog(editor, section, values)
    dialog._entries["Q"].setText("2.5")
    dialog._on_confirm()
    assert dialog.result is not None
    editor._update_table_row(0, dialog.result, section)
    columns = dict(batch.SPILLWAY_STEEP_CHUTE_ADVANCED_COLUMN_MAP,
                   R=batch.COL_R, chamfer_angle=batch.COL_CHAMFER_ANGLE, theta=batch.COL_THETA,
                   b=batch.COL_B, m=batch.COL_M)
    for key, expected in field_values.items():
        actual = table.item(0, columns[key]).text()
        if key.endswith("_label"):
            assert actual == expected
        else:
            assert float(actual) == float(expected)
    assert table.isColumnHidden(batch.COL_SPILLWAY_INLET_HEAD) == ("明渠" in section)
    assert table.isColumnHidden(batch.COL_COMPOUND_M1)
    editor.deleteLater()


@pytest.mark.parametrize("action", ["esc", "close", "button"])
def test_cancel_gap_confirmation_stops_workflow(app, action):
    dialog = BatchChannelConfirmDialog(None, 0, [])
    dialog.show()
    if action == "button":
        next(b for b in dialog.findChildren(QAbstractButton) if b.text() == "取消").click()
    elif action == "esc":
        QTest.keyClick(dialog, Qt.Key_Escape)
    else:
        dialog.close()
    assert dialog.get_result()["mode"] == dialog.RESULT_CANCELLED
    dialog.deleteLater()


def test_combined_dxf_reuses_confirmed_geometry_until_new_type(app):
    panel = QWidget()
    panel._text_export_settings = {"scale_x": 2000, "scale_y": 1000}
    rect = ChannelNode(name="支渠", flow_section="1", structure_type=StructureType.MINGQU_RECTANGULAR,
                       section_params={"B": 1.2}, flow=2)
    trap = ChannelNode(name="明渠", flow_section="1", structure_type=StructureType.MINGQU_TRAPEZOIDAL,
                       section_params={"B": 1.5, "m": 1}, flow=2)
    observed = []
    for nodes in ([rect], [rect], [rect, trap]):
        profile = cad_tools.TextExportSettingsDialog(panel, panel._text_export_settings)
        summary = cad_tools.SectionSummaryDialog(panel, nodes, ProjectSettings(), panel=panel, config_only=True)
        def confirm():
            dialog = app.activeModalWidget()
            pages = next(w for w in dialog.findChildren(QTabWidget) if w.indexOf(profile) >= 0)
            observed.append(pages.isVisible())
            next(b for b in dialog.findChildren(QAbstractButton) if b.text() == "选择保存位置…").click()
        QTimer.singleShot(0, confirm)
        settings = cad_tools._confirm_combined_export(panel, panel, profile, summary, "本工程含空白建筑物名称")
        assert settings
        cad_tools._store_export_settings(panel, settings)
    assert observed == [True, False, True]
    panel.deleteLater()


def test_rectangular_culvert_accepts_ratio_without_fixed_width(app):
    dialog = batch.SectionParameterDialog(None, "暗涵-矩形", {"Q": "1", "n": "0.014", "slope_inv": "1000"})
    dialog._entries["HB_ratio_rect"].setText("0.9")
    dialog._on_confirm()
    assert dialog.result["HB_ratio_rect"] == 0.9
    assert dialog.result["B_rect"] == ""
    dialog.deleteLater()


@pytest.mark.parametrize("text,display", [("", "不限"), ("100", "100.0")])
def test_blank_velocity_limit_reaches_batch_solver_and_report(app, text, display):
    from app_渠系计算前端.batch.calculation_service import BatchCalculationRequest, BatchCalculationService
    from app_渠系计算前端.velocity_validation import UNLIMITED_VELOCITY
    row = [""] * len(batch.INPUT_HEADERS)
    for index, value in {batch.COL_SEQ: "1", batch.COL_SEGMENT: "1", batch.COL_SECTION_TYPE: "明渠-矩形",
                         batch.COL_Q: "1", batch.COL_N: "0.014", batch.COL_SLOPE: "2000",
                         batch.COL_B: "1.2", batch.COL_V_MAX: text}.items():
        row[index] = value
    supplied = []
    service = BatchCalculationService()
    def calculate(*args, **kwargs):
        supplied.append(args[5])
        return service._calculate_single(*args, **kwargs)
    service._section_calculator = calculate
    result = service.calculate(BatchCalculationRequest((row,)))
    assert result.success_count == 1, result.error_details
    assert supplied == [100 if text else UNLIMITED_VELOCITY]
    panel = batch.BatchPanel()
    output = panel._fmt_mingqu_report(row, result.batch_results[0]["result"])
    assert display in output and "1.797693" not in output
    panel.deleteLater()


def test_compute_prepares_transitions_and_waits_for_pressure_confirmation(app, monkeypatch):
    stages = []
    panel = water.WaterProfilePanel()
    node = ChannelNode(name="虹吸", structure_type=StructureType.from_string("倒虹吸"), flow_section="1", flow=1)
    from 推求水面线.models.enums import InOutType
    node.in_out = InOutType.OUTLET
    nodes = [ChannelNode(), node]
    panel.node_table.setRowCount(2)
    panel._ensure_downstream_ready = lambda label: True
    panel._build_nodes_from_table = lambda: nodes
    panel._has_transition_topology_ready = lambda rows: "transitions" in stages
    panel._insert_transitions = lambda **opts: stages.append("transitions")
    def siphon():
        stages.append("siphon")
        node.head_loss_siphon = 0.5
    panel._open_siphon_calculator = siphon
    panel._collect_pending_pressure_pipe_execute_members = lambda *_a, **_kw: ["管道"]
    summary = QDialog(panel)
    def pressure():
        stages.append("pressure")
        panel._pressure_pipe_summary_dialog = summary
        summary.show()
    panel._open_pressure_pipe_calculator = pressure
    assert panel._prepare_calculation() is None
    assert stages == ["transitions", "siphon", "pressure"]
    assert summary.property("continueWaterProfile")
    summary.close()
    panel.deleteLater()


def test_clear_table3_undo_restores_both_project_configurations(app, tmp_path, monkeypatch):
    from 推求水面线.managers.siphon_manager import SiphonManager
    from 推求水面线.managers.pressure_pipe_manager import PressurePipeManager
    siphons = SiphonManager(str(tmp_path), load_existing=False)
    pipes = PressurePipeManager(str(tmp_path), load_existing=False)
    siphons.from_dict({"siphons": {"甲虹吸": {"design_flow": 2.0}}})
    pipes.from_dict({"pipes": {"乙管": {"turn_R": 6.0}}, "routes": {"乙路线": {"name": "乙路线"}}})
    panel = water.WaterProfilePanel()
    panel._siphon_manager, panel._pressure_pipe_manager = siphons, pipes
    panel.node_table.setRowCount(1)
    panel.node_table.setItem(0, 1, QTableWidgetItem("甲虹吸"))
    monkeypatch.setattr(panel, "_ask_destructive_confirm", lambda *_a, **_kw: True)
    panel._on_clear_table3_clicked()
    assert not siphons.to_dict()["siphons"] and not pipes.to_dict()["routes"]
    assert panel._undo_node_table()
    assert panel.node_table.item(0, 1).text() == "甲虹吸"
    assert siphons.to_dict()["siphons"]["甲虹吸"]["design_flow"] == 2
    assert pipes.to_dict()["pipes"]["乙管"]["turn_R"] == 6
    assert "乙路线" in pipes.to_dict()["routes"]
    panel.deleteLater()


def test_excel_roundtrip_keeps_blank_and_explicit_velocity_limits(app, tmp_path, monkeypatch):
    import openpyxl
    from app_渠系计算前端 import export_utils
    panel = batch.BatchPanel()
    panel.channel_name_edit.setText("试算渠道")
    panel.start_station_edit.setText("0")
    panel.start_wl_edit.setText("100")
    panel.input_table.setRowCount(2)
    panel.result_table.setRowCount(2)
    for row, limit in enumerate(("", "100")):
        for table in (panel.input_table, panel.result_table):
            table.setItem(row, batch.COL_SEQ, QTableWidgetItem(str(row + 1)))
            table.setItem(row, batch.COL_SECTION_TYPE, QTableWidgetItem("明渠-矩形"))
        panel.input_table.setItem(row, batch.COL_V_MAX, QTableWidgetItem(limit))
    path = tmp_path / "批量.xlsx"
    monkeypatch.setattr(export_utils, "choose_export_path", lambda *_: (str(path), "Excel"))
    monkeypatch.setattr(batch, "ask_open_file", lambda *_: None)
    panel._export_excel()
    book = openpyxl.load_workbook(path)
    sheet = book.active
    assert [sheet.cell(i, sheet.max_column).value for i in (3, 4, 5)] == ["不冲流速(m/s)", "不限", "100"]
    book.close()
    restored = batch.BatchPanel()
    restored._clear_input(force=True)
    restored._do_load_from_filepath(str(path))
    assert restored.input_table.rowCount() == 2
    assert [restored.input_table.item(r, batch.COL_V_MAX).text() for r in range(2)] == ["", "100"]
    restored.deleteLater()
    panel.deleteLater()


def test_combined_dxf_direct_export_reuses_confirmed_settings_without_modal(app, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QDialog
    from app_渠系计算前端.water_profile import cad_tools

    panel = SimpleNamespace(_combined_dxf_types=["明渠-矩形"], _text_export_settings={"scale_x": 2000})
    profile = SimpleNamespace(result={"scale_x": 1000}, _on_confirm=lambda close_dialog=True: True)
    summary = SimpleNamespace(present_structure_types={"明渠-矩形"}, export_settings={},
                              _on_generate=lambda close_dialog=True: True)
    monkeypatch.setattr(QDialog, "exec", lambda self: pytest.fail("已确认过的直接导出不应再弹确认窗"))
    settings = cad_tools._confirm_combined_export(panel, None, profile, summary, "", use_last_settings=True)
    assert settings["_text_export_settings"]["scale_x"] == 1000
    assert panel._text_export_settings["scale_x"] == 2000


def test_combined_dxf_commits_only_successful_changes_and_releases_editors(app, tmp_path, monkeypatch):
    import json
    import ezdxf
    from PySide6.QtCore import QEvent
    from app_渠系计算前端.project_manager import ProjectManager

    panel = water.WaterProfilePanel()
    node = ChannelNode(name="支渠", flow_section="1", structure_type=StructureType.MINGQU_RECTANGULAR,
                       section_params={"B": 1.2}, flow=2, bottom_elevation=5, water_level=7)
    panel.nodes = panel.calculated_nodes = [node]
    manager = ProjectManager()
    manager._connect_panel_dirty_signal(panel)
    errors, receipts, changes = [], [], []
    panel.data_changed.connect(lambda: changes.append(True))
    monkeypatch.setattr(cad_tools, "fluent_error", lambda parent, title, text: errors.append(text))
    monkeypatch.setattr(cad_tools, "ask_open_file", lambda path, *a, **kw: receipts.append(path))

    def choose_parameters(dialog):
        if reject_parameters:
            return QDialog.Rejected
        if edit_thickness:
            profile = dialog.findChild(cad_tools.TextExportSettingsDialog)
            profile._entries["scale_x"].setText("4000")
            profile._entries["scale_y"].setText("800")
            section = dialog.findChild(cad_tools.SectionSummaryDialog)
            section._rect_ch_wall_t.setText(edit_thickness)
            section._rect_ch_tie_w.setText("0.52")
            section._rect_ch_tie_h.setText("0.61")
        next(b for b in dialog.findChildren(QAbstractButton) if b.text() == "选择保存位置…").click()
        return dialog.result()

    def export(target, direct=False):
        monkeypatch.setattr(cad_tools, "choose_export_path", lambda *a: (str(target) if target else "", "DXF"))
        cad_tools.export_combined_dxf(panel, use_last_settings=direct)
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        assert not panel.findChildren(cad_tools.TextExportSettingsDialog)
        assert not panel.findChildren(cad_tools.SectionSummaryDialog)
        assert all(d.windowTitle() != "导出全部 DXF" for d in panel.findChildren(QDialog))

    monkeypatch.setattr(QDialog, "exec", choose_parameters)
    original = panel.to_project_dict()
    reject_parameters, edit_thickness = True, ""
    export(None)
    reject_parameters, edit_thickness = False, "0.67"
    export(None)
    export(tmp_path / "缺失的目录" / "合并.dxf")
    assert len(errors) == 1
    assert not manager.is_dirty and not changes and not receipts
    assert panel.to_project_dict() == original

    saved = tmp_path / "合并.dxf"
    export(saved)
    assert manager.is_dirty and changes == [True] and receipts == [str(saved)]
    text = [entity.dxf.text for entity in ezdxf.readfile(saved).modelspace().query("TEXT")]
    assert "0.67" in text and "0.52×0.61" in text
    state = json.loads(json.dumps(panel.to_project_dict()))
    panel.deleteLater()

    panel = water.WaterProfilePanel()
    panel.from_project_dict(state)
    manager._connect_panel_dirty_signal(panel)
    panel.data_changed.connect(lambda: changes.append(True))
    manager._clear_dirty()
    assert panel._text_export_settings["scale_x"] == 4000
    assert panel._text_export_settings["scale_y"] == 800
    assert panel._custom_struct_thickness["rect_channel"] == {"wall_t": 0.67, "tie_rod": "0.52×0.61"}
    restored = panel.to_project_dict()
    edit_thickness = "0.82"
    export(None)
    edit_thickness = ""
    export(saved)
    monkeypatch.setattr(QDialog, "exec", lambda dlg: pytest.fail("复用已确认参数时仍然弹窗"))
    for target in (None, saved, None):
        export(target, direct=True)
    assert changes == [True] and not manager.is_dirty
    assert panel.to_project_dict() == restored
    assert len(receipts) == 3
    panel.deleteLater()
