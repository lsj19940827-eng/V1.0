"""Result tabs and delivery actions follow the current calculation."""
import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest

from test_section_workbench_ui import ui, terrain_file, inputs, ready, wait_for


def test_quantity_rows_use_the_preparation_building_names_on_their_saved_routes(ui):
    from app_渠系计算前端.earthwork.section_preparation import preparation_snapshot

    # The pressure pipe and the culvert in separate routes share both a round
    # calculation section and a local asset ID. Old result rows can lack kind.
    cases = [
        ("透龙寺分支管", "pipe", "有压管道", "-", "有压管道"),
        ("东线", "culvert", "暗涵-圆形", "-", "圆管涵"),
        ("西线", "siphon", "倒虹吸", "—", "倒虹吸"),
        ("北线", "pipe", "有压管道", "跨沟管", "跨沟管"),
    ]
    networks, rows = [], []
    for route, kind, source_type, name, _ in cases:
        network = inputs(pipe=True)["networks"][0]
        network.update(network_id=route, name=route)
        asset = network["assets"][0]
        asset.update(asset_id="A", section_type="circular_culvert", kind=kind, source_type=source_type, name=name)
        networks.append(network)
        rows.append(dict(asset_id=f"{route}:A", original_asset_id="A", route_id=route,
                         name="-", section_type="circular_culvert", station_start=0., station_end=10.))
    source = {"networks": networks}
    panel = ui[1]()
    panel._populate_quantity_result({"assets": rows, "inputs": {"workbench": source}})
    prepared = {row.route_name: row.name for row in preparation_snapshot(source).rows}
    for index, (route, _, _, _, expected) in enumerate(cases):
        assert panel.result_quantity_table.item(index, 0).text() == route
        assert panel.result_quantity_table.item(index, 1).text() == prepared[route] == expected

    bore = {"asset_id": "钻孔", "name": "-", "construction_method": "定向钻", "route_id": "钻孔线路",
            "station_start": 20., "station_end": 30., "trenchless_excavation_volume": 10.}
    panel._populate_quantity_result({"validation": {"trenchless_only": True}, "trenchless_excavation_rows": [bore]})
    assert panel.result_quantity_table.item(0, 1).text() == "定向钻"


def test_quantity_table_balances_columns_and_preserves_station_and_amount_precision(ui):
    app, create, _, _ = ui
    panel = create()
    route_name = "南干线跨沟段" * 12
    source = {"networks": [{"network_id": "N", "name": route_name, "station_prefix": "渠"}]}
    row = dict(asset_id="A", route_id="N", name="跨沟管", station_start=999.9996, station_end=1200.355,
               excavation_volume=123456789012.345, backfill_volume=0., embankment_volume=2.)
    pit = dict(asset_id="P", route_id="independent_pits", name="独立基坑", coordinate_kind="pit_local_slice",
               station_start=-2., station_end=4.5)
    panel._populate_quantity_result({"assets": [row, pit], "inputs": {"workbench": source}})
    table = panel.result_quantity_table
    table.setParent(None)
    try:
        table.resize(1230, 240)
        table.show()
        app.processEvents()
        assert table.item(0, 0).toolTip() == route_name
        assert table.item(0, 2).text() == "渠1+000 ～ 渠1+200.355"
        assert table.item(1, 2).text() == "-2.000 ～ 4.500 m"
        assert table.item(0, 3).text() == "123,456,789,012.345"
        assert table.item(0, 3).textAlignment() & Qt.AlignRight
        assert table.horizontalScrollBar().maximum() == 0
        assert table.columnWidth(1) < table.viewport().width() / 3
        wide_route = table.columnWidth(0)
        table.resize(460, 240)
        app.processEvents()
        assert table.columnWidth(0) < wide_route
        assert table.horizontalScrollBar().maximum() > 0
        for column in (2, 3, 4, 5):
            assert table.columnWidth(column) >= table.fontMetrics().horizontalAdvance(table.item(0, column).text())
        assert row["excavation_volume"] == 123456789012.345
    finally:
        table.close()
        table.setParent(panel)


def test_excavation_cards_distinguish_open_cut_tunnel_and_bore_quantities(ui):
    panel = ui[1]()
    payload = {
        "excavation_volume": 40.0, "total_excavation_volume": 48.0,
        "trenchless_excavation_volume": 8.0, "trenchless_excavation_complete": True,
        "assets": [{"name": "明渠", "section_type": "rectangular_channel", "excavation_volume": 25.0},
                   {"name": "隧洞", "section_type": "arch_tunnel", "excavation_volume": 15.0}],
        "trenchless_excavation_rows": [{"name": "顶管", "trenchless_excavation_volume": 8.0}],
    }
    panel._populate_quantity_result(payload)
    assert panel.result_metric_values["open_excavation_volume"].text() == "25.000"
    assert panel.result_metric_values["total_excavation_volume"].text() == "48.000"
    assert "8.000 m³" in panel.result_metric_chips["trenchless_excavation_volume"].text()
    payload.update(total_excavation_volume=None, trenchless_excavation_complete=False)
    payload["trenchless_excavation_rows"].append({"name": "定向钻", "trenchless_excavation_volume": None})
    panel._populate_quantity_result(payload)
    assert panel.result_metric_values["total_excavation_volume"].text() == "—"
    assert "1 段洞挖待补资料" in panel.result_metrics.text()


def test_saved_delivery_opens_from_result_tabs_and_history(ui, terrain_file, monkeypatch):
    app, create, _, warnings = ui
    empty = create()
    assert not empty.file_delivery_button.isEnabled()
    assert not hasattr(empty, "folder_calculation_button")
    panel = ready(ui, terrain_file)
    panel._navigate_workflow(2)
    panel.show()
    app.processEvents()
    assert panel.result_tabs.currentIndex() == 2
    assert panel.file_delivery_button.isVisible() and panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "打开成果目录"
    assert panel.open_delivery_button is panel.file_delivery_button
    delivery_position = panel.file_delivery_button.mapTo(panel, panel.file_delivery_button.rect().center())
    for tab in (0, 1, 2):
        panel.result_tabs.setCurrentIndex(tab)
        app.processEvents()
        assert panel.file_delivery_button.isVisible()
        assert panel.file_delivery_button.mapTo(panel, panel.file_delivery_button.rect().center()) == delivery_position
        if tab == 1:
            panel.slider.setValue(0)
            QTest.keyClick(panel.canvas, Qt.Key_Right)
            assert panel.slider.value() == 1
            QTest.keyClick(panel.canvas, Qt.Key_Left)
            assert panel.slider.value() == 0
            area = panel._records[0]["roles"]["excavation"]["area"]
            assert f"{area:,.3f} m²" in panel.review_area_chips["excavation"].text()
    directory = panel.last_delivery_path
    assert directory and panel._delivery_matches_result(directory, panel._result)

    opened_paths = []

    def open_url(url):
        opened_paths.append(Path(url.toLocalFile()))
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", open_url)
    QTest.mouseClick(panel.file_delivery_button, Qt.LeftButton)
    assert opened_paths == [Path(directory)]
    assert panel.last_delivery_path == directory and not panel.runner.isRunning()

    panel.result_tabs.setCurrentIndex(0)
    assert panel.result_quantity_table.isVisible()
    assert panel.open_delivery_button.isVisible() and panel.open_delivery_button.isEnabled()
    QTest.mouseClick(panel.open_delivery_button, Qt.LeftButton)
    assert opened_paths == [Path(directory)] * 2
    panel.result_tabs.setCurrentIndex(2)
    table = panel.result_files_table
    assert [table.item(row, 0).text() for row in range(table.rowCount())] == [
        "工程量.xlsx", "施工断面.dxf", "挖填平面外包络.dxf",
    ]
    panel._busy(True)
    assert not panel.file_delivery_button.isEnabled()
    panel._busy(False)
    assert panel.file_delivery_button.isEnabled()
    panel.step.setValue(panel.step.value() + 1)
    assert panel.result_states.currentWidget() is panel.result_tabs
    assert panel.results_title.text() == "上次成果 · 需重算"
    QTest.mouseClick(panel.results_recalculate_button, Qt.LeftButton)
    assert panel.result_states.currentWidget() is panel.result_preflight
    QTest.mouseClick(panel.results_history_button, Qt.LeftButton)
    assert panel.result_states.currentWidget() is panel.result_tabs
    assert panel.result_tabs.currentIndex() == 2
    assert panel.file_delivery_button.isVisible() and panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "打开上次成果目录"
    assert panel.result_file_status.text() == f"输出目录：{directory}"
    assert panel.file_delivery_button.isVisible()
    QTest.mouseClick(panel.file_delivery_button, Qt.LeftButton)
    assert opened_paths == [Path(directory)] * 3
    assert not warnings


def test_reopening_project_only_offers_matching_saved_directory(ui, terrain_file, tmp_path):
    from 土石方计算.services.workbench_delivery import read_delivery_manifest

    panel = ready(ui, terrain_file)
    panel._navigate_workflow(2)
    panel.result_tabs.setCurrentIndex(2)
    state = panel.to_project_dict()
    manifest = read_delivery_manifest(panel.last_delivery_path)
    assert manifest["project_id"] == state["project_id"]
    other = tmp_path / "同名成果"
    other.mkdir()
    state["last_delivery_path"] = str(other)
    reopened = ui[1]()
    (other / "成果清单.json").write_text(json.dumps(manifest), encoding="utf8")
    reopened.from_project_dict(state)
    assert reopened.result_states.currentWidget() is reopened.result_tabs
    assert reopened.result_tabs.currentIndex() == 2
    assert not reopened.last_delivery_path
    manifest.pop("delivery_directory")
    for wrong in ({"project_id": "different-project"}, {"input_hash": "different-result"}):
        (other / "成果清单.json").write_text(json.dumps({**manifest, **wrong}), encoding="utf8")
        reopened.from_project_dict(state)
        assert reopened._valid and not reopened.last_delivery_path
        assert reopened.file_delivery_button.isVisibleTo(reopened.results_page)
        assert reopened.file_delivery_button.text() == "保存全部成果"
    manifest.pop("project_id")
    (other / "成果清单.json").write_text(json.dumps(manifest), encoding="utf8")
    reopened.from_project_dict(state)
    assert reopened.last_delivery_path == str(other)


def test_first_manual_save_generates_bundle_and_switches_to_open_folder(ui, terrain_file, tmp_path):
    app, create, _, warnings = ui
    panel = create()
    panel.auto_delivery.setChecked(False)
    panel._inputs = inputs()
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid and panel._result and not panel.last_delivery_path
    panel._navigate_workflow(2)
    panel.result_tabs.setCurrentIndex(2)
    panel.show()
    app.processEvents()
    assert panel.file_delivery_button.isVisible() and panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "保存全部成果"
    assert panel.open_delivery_button is panel.file_delivery_button
    result = panel._result
    panel._source_channel_name = "茶亭支渠"
    panel.output_directory.setText(str(tmp_path / "all"))
    QTest.mouseClick(panel.file_delivery_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    delivery = Path(panel.last_delivery_path)
    assert panel._result is result
    assert delivery.parent == tmp_path / "all" and delivery.name.startswith("茶亭支渠_")
    assert {file.name for file in delivery.iterdir()} == {"工程量.xlsx", "施工断面.dxf", "挖填平面外包络.dxf"}
    assert panel.file_delivery_button.isVisible() and panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "打开成果目录"
    assert not warnings


def test_historical_review_uses_saved_section_after_current_asset_changes(ui, terrain_file):
    app, _, _, warnings = ui
    panel = ready(ui, terrain_file)
    result = panel._result
    old_asset = result["assets"][0]["asset_id"]
    current = panel._inputs["networks"][0]["assets"][0]
    current["asset_id"] = "changed-asset"
    panel._invalidate()
    panel._refresh_assets()
    panel._navigate_workflow(2)
    assert panel.result_states.currentWidget() is panel.result_tabs
    panel.result_tabs.setCurrentIndex(1)
    app.processEvents()
    assert panel.result_review_picker.currentData() == old_asset
    assert panel._records and all(section["asset_id"] == old_asset for section in panel._records)
    assert not panel.query_button.isEnabled()
    assert panel.open_delivery_button.text() == "打开上次成果目录"
    assert panel._result is result and not warnings


def test_calculation_prepares_defaults_even_when_section_detail_was_not_opened(ui, terrain_file, monkeypatch):
    from 土石方计算.services import batch_cover_profiles

    app, create, _, warnings = ui
    panel = create()
    panel.auto_delivery.setChecked(False)
    panel._inputs = inputs(pipe=True)
    pipe = panel._inputs["networks"][0]["assets"][0]
    pipe.pop("design_profile")
    pipe["construction"]["cover_depth"] = 2.
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    panel._navigate_workflow(2)
    assert panel._section_workspace is None
    original = batch_cover_profiles.prepare_batch_cover_profiles
    bindings_at_cover = []

    def observe(terrain, prepared, **kwargs):
        bindings_at_cover.extend(prepared.get("section_scheme_bindings", ()))
        return original(terrain, prepared, **kwargs)

    monkeypatch.setattr(batch_cover_profiles, "prepare_batch_cover_profiles", observe)
    QTest.mouseClick(panel.calculate_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid and panel._result["sections"], panel.messages.toPlainText()
    assert len(bindings_at_cover) == 1
    assert bindings_at_cover[0]["asset_id"] == "A"
    assert panel._result["inputs"]["accuracy"]["overlap_policy"] == "independent_sections"
    assert not warnings


def test_station_query_keeps_measured_navigation_and_returns_from_temporary_view(ui, terrain_file):
    app, _, _, warnings = ui
    panel = ready(ui, terrain_file)
    panel._navigate_workflow(2)
    panel.result_tabs.setCurrentIndex(1)
    panel.show()
    app.processEvents()
    measured = list(panel._records)
    assert len(measured) > 1

    panel.station_spin.setValue(measured[-1]["station"])
    panel.query_button.click()
    assert panel._records == measured
    assert panel.slider.value() == panel.slider.maximum() == len(measured) - 1
    assert panel.previous.isEnabled() and not panel.next.isEnabled()
    panel.previous.click()
    assert panel.station_spin.value() == round(measured[-2]["station"], 3)

    panel.station_spin.setValue(103.333)
    panel.query_button.click()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._records[0]["view_only"]
    assert panel.result_restore_review_button.isVisible()
    panel.result_restore_review_button.click()
    assert panel._records == measured
    nearest = min(measured, key=lambda s: abs(s["station"] - 103.333))
    assert panel.station_spin.value() == round(nearest["station"], 3)
    assert not panel.result_restore_review_button.isVisible()

    panel.station_spin.setValue(500.)
    panel.query_button.click()
    assert not panel.runner.isRunning()
    assert panel._records == measured
    messages = panel.messages.toPlainText()
    assert "当前区段桩号范围为 100.000 ～ 110.000 m" in messages
    assert not warnings


def test_station_query_uses_selected_route_for_duplicate_asset_ids(ui, terrain_file):
    app, create, _, warnings = ui
    panel = create()
    panel.auto_delivery.setChecked(False)
    case = inputs()
    second = inputs()["networks"][0]
    second.update(route_id="route-2", name="第二线")
    second["assets"][0]["section"]["inner_width"] = 4.
    case["networks"].append(second)
    panel._inputs = case
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    panel.calculate_button.click()
    wait_for(app, lambda: not panel.runner.isRunning())
    panel._navigate_workflow(2)
    panel.result_tabs.setCurrentIndex(1)
    assert panel._valid
    for index, route in enumerate(("N", "route-2")):
        panel.result_review_picker.setCurrentIndex(index)
        panel.station_spin.setValue(103.333)
        panel.query_button.click()
        wait_for(app, lambda: not panel.runner.isRunning())
        record = panel._records[0]
        assert record.get("view_only") and record["route_id"] == route, panel.messages.toPlainText()
        assert panel.to_project_dict()["ui_state"]["query_view"]["section"]["route_id"] == route
    panel._inputs["networks"][1]["assets"][0]["enabled"] = False
    panel._invalidate()
    panel._refresh_assets()
    panel.results_recalculate_button.click()
    panel.calculate_button.click()
    wait_for(app, lambda: not panel.runner.isRunning())
    panel.result_tabs.setCurrentIndex(1)
    panel.result_review_picker.setCurrentIndex(1)
    assert panel._valid and not panel._records and not panel.query_button.isEnabled()
    assert "没有已计量横断面" in panel.section_label.text()
    assert not warnings


def test_quantity_export_checks_corrected_filename(ui, terrain_file, tmp_path, monkeypatch):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QFileDialog
    from qfluentwidgets import MessageBox
    from openpyxl import load_workbook

    app, _, _, warnings = ui
    panel = ready(ui, terrain_file)
    chosen = tmp_path / "分段复核.dxf"
    target = chosen.with_suffix(".xlsx")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(chosen), "工程量 Excel (*.xlsx)"))
    panel.choose_result_export("quantities")
    wait_for(app, lambda: not panel.runner.isRunning())
    assert target.is_file() and not chosen.exists()
    assert not target.with_suffix(".xlsx.audit.json").exists()
    workbook = load_workbook(target, read_only=True)
    try:
        assert "分建筑物工程量" in workbook.sheetnames
    finally:
        workbook.close()
    original = target.read_bytes()
    prompts = []
    def cancel_overwrite():
        prompt = panel.window().findChild(MessageBox)
        prompts.append((prompt.content, prompt.cancelButton.isDefault()))
        prompt.cancelButton.click()
    QTimer.singleShot(0, cancel_overwrite)
    panel.choose_result_export("quantities")
    assert not panel.runner.isRunning() and target.read_bytes() == original
    assert len(prompts) == 1 and str(target) in prompts[0][0] and prompts[0][1] and not warnings


def test_preflight_task_opens_the_named_missing_profile_while_terrain_is_missing(ui, monkeypatch):
    _, create, _, warnings = ui
    panel = create()
    case = inputs()
    route = case["networks"][0]
    route["name"] = "西支线"
    route["assets"][0].pop("design_profile")
    panel._inputs = case
    panel._refresh_assets()
    panel._navigate_workflow(2)
    assert not panel.calculate_button.isEnabled()
    assert panel.results_source_button.text() == "导入地形图"
    task = panel.results_task_table.topLevelItem(0)
    assert "西支线" in task.text(0)
    action = panel.results_task_table.itemWidget(task, 1)
    assert action.text() == "补充设计纵断面"
    panel._busy(True)
    assert not action.isEnabled()
    panel._busy(False)
    assert action.isEnabled()
    tasks = []
    monkeypatch.setattr(panel, "_open_section_task", tasks.append)
    action.click()
    assert [task.asset_id for task in tasks] == ["A"]
    assert panel._result is None and not panel.runner.isRunning() and not warnings


def test_partial_result_reopens_its_specific_preparation_task(ui, terrain_file, monkeypatch):
    from test_workbench_pending_scope import add_route

    app, create, _, warnings = ui
    panel = create()
    case = inputs()
    pending = add_route(case, "待补对象")
    pending.pop("design_profile")
    panel._inputs = case
    panel.auto_delivery.setChecked(False)
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    panel._navigate_workflow(2)
    assert panel.calculate_button.text() == "先算已就绪区段"
    panel.preflight_count.buttons["pending"].click()
    assert panel.partial_scope_note.isVisibleTo(panel.result_preflight)
    table = panel.result_preflight_table
    assert [table.item(i, 1).text() for i in range(table.rowCount()) if not table.isRowHidden(i)] == ["待补对象"]
    panel._show_preparation_overview()
    panel.object_pending.click()
    assert not panel._preparation_items[("待补对象", "待补对象")].isHidden()
    assert panel._preparation_items[("N", "A")].isHidden()
    panel.preparation_status.buttons["pending"].click()
    assert [panel.parameter_overview.topLevelItem(i).text(0) for i in range(panel.parameter_overview.topLevelItemCount())
            if not panel.parameter_overview.topLevelItem(i).isHidden()] == ["待补对象 / 待补对象"]
    panel._navigate_workflow(2)
    panel.calculate_button.click()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._valid and panel.result_issue_table.rowCount() == 1
    assert panel.result_issue_table.currentRow() == -1 and not panel.result_issue_table.selectedItems()
    tasks = []
    monkeypatch.setattr(panel, "_open_section_task", tasks.append)
    panel.result_locate_button.click()
    assert [(task.asset_id, task.action) for task in tasks] == [("待补对象", "profile")]
    assert not warnings


@pytest.mark.parametrize("diameter", [None, .8])
def test_bore_result_is_visible_alongside_fully_suspended_ranges(ui, diameter):
    from test_automatic_unsupported_pipe_calculation import source, terrain
    from 土石方计算.services.pipe_axis_continuity import calculate_checked_workbench

    case = source()
    bore = {"asset_id": "D", "name": "穿路顶管", "kind": "pipe", "source_type": "顶管",
            "section_type": "circular_culvert", "station_start": 20., "station_end": 30.}
    if diameter:
        bore["D"] = diameter
    case["networks"][0]["assets"].append(bore)
    _, result = calculate_checked_workbench(terrain(False, 7.), case)
    panel = ui[1]()
    panel.load_result(result)
    panel._navigate_workflow(2)
    assert panel.result_states.currentWidget() is panel.result_tabs
    assert panel.result_issue_table.item(0, 0).text() == "悬空"
    panel.resize(1280, 800)
    panel.show()
    ui[0].processEvents()
    for table in (panel.result_quantity_table, panel.result_issue_table):
        assert table.isVisible()
        assert 0 <= table.viewport().height() - table.verticalHeader().length() < table.rowHeight(0)
    assert "本次无已计施工断面" in panel.result_metrics.text()
    assert panel.result_quantity_heading.text() == "非开挖洞挖明细"
    assert panel.result_quantity_table.item(0, 1).text() == "穿路顶管"
    if diameter:
        expected = f"{result['trenchless_excavation_volume']:,.3f}"
        assert expected in panel.result_metric_chips["trenchless_excavation_volume"].text()
        assert panel.result_quantity_table.item(0, 4).text() == expected
    else:
        assert "1 段洞挖待补资料" in panel.result_metrics.text()
        assert panel.result_quantity_table.item(0, 5).text() == "待补资料"
