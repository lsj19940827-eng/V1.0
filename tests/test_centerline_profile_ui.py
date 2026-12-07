"""Independent profile UI: real cutting, saved readback and no quantity changes."""
from copy import deepcopy
import json
import math
from pathlib import Path
import threading
import pytest

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog
from qfluentwidgets import InfoBar, PushButton

from test_section_workbench_ui import ui, inputs, terrain_file, wait_for
from test_terrain_import_feedback import survey_file
from app_渠系计算前端.earthwork.centerline_profile_dialog import CenterlineProfileDialog


@pytest.fixture(autouse=True)
def local_profile_cache(monkeypatch, tmp_path):
    cache = tmp_path / "appdata"
    cache.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(cache))


def _dialog(ui, terrain_file, *, station_prefix=None):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs()
    if station_prefix is not None:
        panel._inputs["networks"][0]["station_prefix"] = station_prefix
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    dialog = CenterlineProfileDialog(panel)
    dialog.show()
    app.processEvents()
    return app, panel, dialog, warnings


def test_profile_prefix_is_kept_in_controls_table_chart_and_saved_result(ui, terrain_file, tmp_path, monkeypatch):
    import ezdxf
    from 土石方计算.io.centerline_profile_exporter import load_centerline_profile, save_centerline_profile_bundle

    app, _, dialog, _ = _dialog(ui, terrain_file, station_prefix="支1K")
    try:
        wait_for(app, lambda: dialog.result is not None and not dialog.runner.isRunning())
        assert dialog.start.text() == "支1K0+100.000" and dialog.end.text() == "支1K0+110.000"
        chooser_calls = []
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: chooser_calls.append(1) or ("", ""))
        edit = dialog.start.lineEdit()
        edit.setFocus()
        edit.selectAll()
        QTest.keyClicks(edit, "105.0004")
        QTest.keyClick(edit, Qt.Key_Return)
        assert not chooser_calls
        assert dialog.start.value() == pytest.approx(105.0004, abs=1e-10)
        dialog.generate_button.click()
        wait_for(app, lambda: not dialog.runner.isRunning())
        result = dialog.result
        assert result["station_prefix"] == "支1K"
        first = result["points"][0]
        assert first["station"] == pytest.approx(105.0004, abs=1e-10)
        model = dialog.table.model()
        assert model.data(model.index(0, 0)) == "支1K0+105.000"
        assert float(model.data(model.index(0, 0), Qt.ToolTipRole)) == first["station"]
        assert model.headerData(1, Qt.Horizontal) == "X（m）"
        assert model.data(model.index(0, 1)) == f"{first['x']:.6f}"
        assert model.data(model.index(0, 3)) == f"{first['ground_elevation']:.6f}"
        assert "支1K0+105.000 ～ 支1K0+110.000" in dialog.status.text()
        axes, = dialog.figure.axes
        assert axes.xaxis.get_major_formatter()(105.) == "支1K0+105.000"
        assert axes.get_ylabel() == "高程（m）"
        saved = save_centerline_profile_bundle(result, tmp_path / "纵断面")
        assert load_centerline_profile(saved["json_path"]) == result
        drawing = ezdxf.readfile(saved["dxf_path"])
        assert any("起止桩号 支1K0+105.000 ～ 支1K0+110.000" in entity.dxf.text
                   for entity in drawing.modelspace().query("TEXT"))
        legacy = deepcopy(result)
        legacy.pop("station_prefix")
        dialog._show_profile(legacy)
        assert "支1K0+105.000" in dialog.status.text()
        legacy.pop("source_identity")
        dialog._show_profile(legacy)
        assert dialog.table.model().data(dialog.table.model().index(0, 0)) == "K0+105.000"
        assert "station_prefix" not in legacy
    finally:
        dialog.close()


@pytest.mark.parametrize("folder_choice", ["open", "close"])
def test_profile_cut_save_and_open_without_quantity_calculation(ui, terrain_file, tmp_path, monkeypatch, folder_choice):
    app, panel, dialog, warnings = _dialog(ui, terrain_file)
    from app_渠系计算前端.earthwork.workbench_panel import serialize_inputs
    before = deepcopy(serialize_inputs(panel._inputs))
    opened_folders = []

    def open_url(url):
        opened_folders.append(Path(url.toLocalFile()))
        return True

    monkeypatch.setattr(QDesktopServices, "openUrl", open_url)
    try:
        assert panel._result is None and not panel._valid
        wait_for(app, lambda: dialog.result is not None and not dialog.runner.isRunning())
        assert dialog.result is not None, dialog.status.text()
        assert dialog.table.model().rowCount() >= 11
        assert all(point["ground_elevation"] == 10. for point in dialog.result["points"])
        assert all(point["design_elevation"] == 8. for point in dialog.result["points"])
        assert dialog.result["source_identity"]["project_id"] == panel.project_id
        assert dialog.save_button.isEnabled()
        summary = dialog.status.text()
        assert "K0+100.000 ～ K0+110.000" in summary and "地形缺测 0 处" in summary
        assert "设计来源" not in summary
        original = deepcopy(dialog.result)
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(tmp_path))
        dialog.save_button.click()
        wait_for(app, lambda: not dialog.runner.isRunning())
        assert dialog.last_save_audit["audit"]["saved_reopened"]
        directory = Path(dialog.last_save_audit["json_path"]).parent
        assert directory.parent == tmp_path
        assert {path.name for path in directory.iterdir()} == {
            "中心轴线纵断面.dxf", "高程表.xlsx", "纵断面成果.json",
        }
        receipt, = [bar for bar in dialog.findChildren(InfoBar) if bar.title == "纵断面成果已保存"]
        assert receipt.isVisible() and app.activeModalWidget() is None
        assert str(directory) in receipt.content
        assert not opened_folders
        if folder_choice == "open":
            open_folder, = [b for b in receipt.findChildren(PushButton) if b.text() == "打开所在文件夹"]
            QTest.mouseClick(open_folder, Qt.LeftButton)
        else:
            QTest.mouseClick(receipt.closeButton, Qt.LeftButton)
            app.sendPostedEvents(None, QEvent.DeferredDelete)
            assert receipt not in dialog.findChildren(InfoBar)
        assert opened_folders == ([directory] if folder_choice == "open" else [])
        assert dialog.status.text() == summary
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (dialog.last_save_audit["json_path"], ""))
        dialog.result = None
        dialog.open_button.click()
        wait_for(app, lambda: not dialog.runner.isRunning())
        assert dialog.result == json.loads(json.dumps(original))
        assert dialog.status.text() == summary
        assert panel._result is None and not panel._valid
        assert serialize_inputs(panel._inputs) == before
        assert panel.step.value() == 20.
        assert not warnings
    finally:
        dialog.runner.cancel()
        assert dialog.runner.wait(5000)
        dialog.close()


def test_crop_and_changed_settings_require_fresh_cut(ui, terrain_file):
    app, panel, dialog, _ = _dialog(ui, terrain_file)
    try:
        dialog.generate()
        wait_for(app, lambda: not dialog.runner.isRunning())
        dialog.start.setValue(102.)
        dialog.end.setValue(108.)
        assert not dialog.save_button.isEnabled()
        dialog.generate()
        wait_for(app, lambda: not dialog.runner.isRunning())
        assert dialog.result["station_start"] == 102.
        assert dialog.result["station_end"] == 108.
        assert dialog.result["points"][0]["station"] == 102.
        assert dialog.result["points"][-1]["station"] == 108.
        assert dialog.save_button.isEnabled()
        dialog.start.setValue(108.)
        dialog.generate()
        assert "止桩必须大于起桩" in dialog.status.text()
        assert panel._result is None
    finally:
        dialog.runner.cancel()
        assert dialog.runner.wait(5000)
        dialog.close()


def test_failed_profile_terrain_can_be_replaced_in_the_same_dialog(ui, terrain_file, tmp_path, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs()
    panel._refresh_assets()
    dialog = CenterlineProfileDialog(panel)
    choices = iter([str(tmp_path / "选错的地形.npz"), str(terrain_file)])
    monkeypatch.setattr(panel, "choose_terrain_file", lambda *_: next(choices))
    try:
        dialog.import_terrain_button.click()
        dialog.generate_button.click()
        wait_for(app, lambda: not dialog.runner.isRunning())
        assert dialog.result is None and not dialog.import_terrain_button.isHidden()
        assert not panel.terrain_path.text()
        dialog.import_terrain_button.click()
        dialog.generate_button.click()
        wait_for(app, lambda: not dialog.runner.isRunning())
        assert dialog.result is not None and panel.terrain_path.text() == str(terrain_file)
        assert all(point["ground_elevation"] == 10 for point in dialog.result["points"])
        assert not warnings
    finally:
        dialog.runner.cancel()
        assert dialog.runner.wait(5000)
        dialog.close()


def test_profile_preview_belongs_to_the_project_that_generated_it(ui, terrain_file):
    app, panel, first, _ = _dialog(ui, terrain_file)
    first.generate()
    wait_for(app, lambda: not first.runner.isRunning())
    assert first.result is not None
    first.close()
    same_project = CenterlineProfileDialog(panel)
    assert same_project.result == first.result
    same_project.close()
    other_project = panel.to_project_dict()
    other_project["project_id"] = "another-project"
    panel.from_project_dict(other_project)
    wait_for(app, lambda: not panel.map_terrain_runner.isRunning())
    other = CenterlineProfileDialog(panel)
    try:
        assert other.sources_ready and other.result is None and not other.save_button.isEnabled()
    finally:
        other.close()


def test_cancel_and_close_preserve_parent_and_old_result(ui, terrain_file, monkeypatch):
    app, panel, dialog, _ = _dialog(ui, terrain_file)
    release = threading.Event()
    started = threading.Event()
    ensure_tin = panel._ensure_tin
    def blocked(token, request):
        started.set()
        release.wait(5)
        token.raise_if_cancelled()
        return ensure_tin(token, request)
    try:
        dialog.generate()
        wait_for(app, lambda: not dialog.runner.isRunning())
        old = deepcopy(dialog.result)
        monkeypatch.setattr(panel, "_ensure_tin", blocked)
        dialog.generate()
        wait_for(app, started.is_set)
        assert dialog.feedback.active and dialog.cancel_button.isVisible()
        dialog.reject()
        assert dialog.runner.isRunning()
        assert dialog._close_when_idle
        release.set()
        wait_for(app, lambda: not dialog.runner.isRunning())
        assert dialog.result == old
        assert not dialog.isVisible()
        assert panel._result is None
        assert "已取消" in dialog.feedback.state_label.text()
    finally:
        release.set()
        dialog.runner.cancel()
        assert dialog.runner.wait(5000)
        dialog.close()


def test_source_entry_cuts_single_route_and_supports_custom_range(ui, terrain_file, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs()
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    panel._navigate_workflow(0, prepare=False)
    QTest.mouseClick(panel.centerline_source_button, Qt.LeftButton)
    dialog = panel.findChild(CenterlineProfileDialog)
    assert dialog.isVisible() and not dialog.isModal()
    wait_for(app, lambda: dialog.result is not None)
    assert dialog.start.value() == 100. and dialog.end.value() == 110.
    dialog.start.setValue(102.)
    dialog.end.setValue(109.)
    dialog.step.setValue(2.5)
    dialog.generate_button.click()
    wait_for(app, lambda: not dialog.runner.isRunning())
    assert dialog.result["sample_step"] == 2.5
    assert [point["station"] for point in dialog.result["points"]] == [102., 104.5, 107., 109.]
    dialog.close()
    assert panel._result is None and not warnings


def _batch_project(points):
    rows = []
    for x, y, radius in points:
        row = [""] * 25
        row[3], row[4], row[5], row[24] = "矩形渠道", str(x), str(y), str(radius)
        rows.append(row)
    return {"merged_panel": {"batch_panel_compat": {
        "input_rows": rows, "start_station": "0+100", "channel_name": "表格线路"}}}


def test_batch_centerline_preserves_explicit_arc_and_true_plan_distance():
    from math import pi
    from 土石方计算.adapters.workbench_sources import import_batch_centerline

    project = _batch_project([(0, 0, 0), (10, 0, 2), (10, 10, 0)])
    alignment = import_batch_centerline(project)["alignment"]
    assert [element["kind"] for element in alignment.elements] == ["line", "arc", "line"]
    assert alignment.end_station == pytest.approx(116 + pi)


@pytest.mark.parametrize("first_source", ["axis", "terrain"])
def test_fresh_profile_imports_terrain_and_batch_workbook_in_the_same_window(
    ui, terrain_file, tmp_path, monkeypatch, first_source,
):
    from openpyxl import load_workbook
    from test_default_pipe_radius_earthwork import batch_workbook

    app, create, _, warnings = ui
    workbook = batch_workbook(tmp_path / "管道批量计算表.xlsx", middle_radius=2.,
                              coordinates=[(0., 0.), (10., 0.), (10., 10.)])
    with_water_level = load_workbook(workbook)
    with_water_level.active.cell(row=1, column=6).value = None
    with_water_level.save(workbook)
    with_water_level.close()
    original = workbook.read_bytes()
    panel = create(project_provider=lambda: {})
    dialog = CenterlineProfileDialog(panel)
    files = {"axis": workbook, "terrain": terrain_file}
    buttons = {"axis": dialog.import_axis_button, "terrain": dialog.import_terrain_button}
    second_source = "terrain" if first_source == "axis" else "axis"
    selected = iter(["", str(files[first_source]), str(files[second_source])])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_k: (next(selected), ""))
    dialog.show()
    try:
        assert all(button.isVisible() for button in buttons.values())
        assert not dialog.generate_button.isEnabled()
        buttons[first_source].click()
        assert dialog.isVisible() and all(button.isVisible() for button in buttons.values())
        buttons[first_source].click()
        wait_for(app, lambda: buttons[first_source].text().startswith("更换"))
        assert dialog.isVisible() and buttons[second_source].isVisible()
        assert not dialog.generate_button.isEnabled()
        buttons[second_source].click()
        wait_for(app, dialog.generate_button.isEnabled)
        assert all(button.isVisible() and button.text().startswith("更换") for button in buttons.values())
        assert dialog.route.currentText() == "默认管线"
        dialog.generate_button.click()
        wait_for(app, lambda: not dialog.runner.isRunning())
        assert dialog.result is not None, dialog.status.text()
        assert dialog.result["station_start"] == 0.
        assert dialog.result["station_end"] == pytest.approx(16 + math.pi)
        assert all(point["ground_elevation"] == 10. and point["design_elevation"] is None
                   for point in dialog.result["points"])
        assert panel.terrain_path.text() == str(terrain_file)
        assert not panel._all_assets() and panel._result is None and not warnings
        assert workbook.read_bytes() == original
    finally:
        dialog.runner.cancel()
        assert dialog.runner.wait(5000)
        dialog.close()

    wait_for(app, lambda: not panel.terrain_display_runner.isRunning())
    axes, = panel.terrain_figure.axes
    centerline, = axes.lines
    assert centerline.get_label() == "剖切中心轴线"
    xy = centerline.get_xydata()
    assert tuple(xy[0]) == pytest.approx((0., 0.))
    assert tuple(xy[-1]) == pytest.approx((10., 10.))
    arc_points = [(x, y) for x, y in xy if 8. < x < 10. and 0. < y < 2.]
    assert len(arc_points) > 2
    assert all(math.hypot(x - 8., y - 2.) == pytest.approx(2.) for x, y in arc_points)
    assert axes.collections and panel.terrain_display_range.text() == "已加载范围"
    assert panel._inputs["networks"] == [] and not panel.calculate_button.isEnabled()
    display = panel._terrain_display_cache[panel._terrain_display_desired_key]
    assert display["metadata"]["selected_face_count"] == len(panel._tin.triangles)

    reopened = CenterlineProfileDialog(panel)
    try:
        assert reopened.route.currentText() == "默认管线"
        assert reopened.route.isHidden()
        assert reopened.route_display.label.text() == "默认管线"
        assert reopened.result is not None
    finally:
        reopened.close()


@pytest.mark.parametrize("terrain_failed,pending_draft", [(False, False), (True, False), (False, True)])
def test_profile_can_cut_after_reading_current_project_without_importing_again(
    ui, terrain_file, monkeypatch, terrain_failed, pending_draft,
):
    from 土石方计算.io import independent_terrain

    app, create, _, warnings = ui
    snapshot = {"merged_panel": {"calculated_nodes": [
        {"structure_type": "有压管道", "name": "工程管道", "x": x, "y": 0.,
         "station_MC": 100. + x, "section_params": {"D": 1.2}}
        for x in (0., 10.)
    ]}}
    panel = create(project_provider=lambda: snapshot)
    if terrain_failed:
        import numpy as np

        previous = terrain_file.with_name("previous.npz")
        with np.load(terrain_file) as terrain:
            points = terrain["points"]
            points[:, 2] = 20.
            np.savez(previous, points=points, triangles=terrain["triangles"])
        panel.load_terrain_path(previous)
        wait_for(app, lambda: not panel.runner.isRunning())
        assert panel._tin is not None
    load_terrain = independent_terrain.load_terrain
    source_reads = []

    def load_selected_terrain(path, *args, **kwargs):
        if Path(path) == terrain_file:
            source_reads.append(path)
            if terrain_failed and len(source_reads) == 1:
                raise ValueError("首次地形处理失败")
        return load_terrain(path, *args, **kwargs)

    monkeypatch.setattr(independent_terrain, "load_terrain", load_selected_terrain)
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert bool(panel._pending_terrain_note) == terrain_failed
    assert terrain_file.name in panel.terrain_source_label.text()
    if terrain_failed:
        assert "首次地形处理失败" in panel.terrain_import_hint.text()
    panel._navigate_workflow(0)
    QTest.mouseClick(panel.import_button, Qt.LeftButton)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert any(asset["kind"] == "pipe" for _, asset in panel._all_assets())
    if pending_draft:
        monkeypatch.setattr(panel, "_workspace_has_draft", lambda: True)

    panel.open_centerline_profile()
    dialog = panel.findChild(CenterlineProfileDialog)
    assert dialog.isVisible() and not dialog.isModal()
    app.processEvents()
    if not dialog.runner.isRunning() and dialog.result is None:
        dialog.generate_button.click()
    wait_for(app, lambda: dialog.result is not None)
    assert dialog.result["station_start"] == 100.
    assert dialog.result["station_end"] == 110.
    assert all(point["ground_elevation"] == 10. for point in dialog.result["points"])
    assert dialog.result["source_identity"]["terrain"]["path"] == str(terrain_file)
    issues = dialog.result["metadata"]["design_issues"]
    assert issues
    assert all(issue["asset_id"] not in dialog.status.text() for issue in issues)
    assert "缺少真实设计纵断面" not in dialog.status.text()
    dialog.close()
    assert len(source_reads) == (2 if terrain_failed else 1)
    assert panel._tin is not None and not panel._terrain_import_failed and panel._result is None
    assert not warnings


@pytest.mark.parametrize("source_plan", [False, True])
def test_profile_reopens_saved_raw_dxf_without_exporting_clean_terrain(
    ui, survey_file, tmp_path, monkeypatch, source_plan,
):
    from 土石方计算.io import terrain_clean_export
    from 土石方计算.io.independent_terrain import file_sha256, load_terrain

    app, create, _, warnings = ui
    source_hash = file_sha256(survey_file)
    source = survey_file.rename(tmp_path / (source_hash + ".dxf"))
    original = create()
    original._inputs = inputs()
    saved = original.to_project_dict()
    saved["terrain"] = {"path": str(source), "source_sha256": source_hash}
    saved["ui_state"]["view"] = "section"
    saved["ui_state"]["workflow_step"] = 0 if source_plan else 2

    attempted_export = []

    def fail_clean_terrain_export(*_args, **_kwargs):
        attempted_export.append(True)
        raise OSError("地形附带成果路径过长")

    monkeypatch.setattr(terrain_clean_export, "export_clean_terrain_sources", fail_clean_terrain_export)
    panel = create()
    panel.from_project_dict(saved)
    if source_plan:
        wait_for(app, lambda: not panel.map_terrain_runner.isRunning())
        assert panel._tin is not None and panel._terrain_identity.get("cache_path")
    else:
        assert panel._tin is None and not panel._terrain_identity.get("cache_path")
    dialog = CenterlineProfileDialog(panel)
    stages = []
    dialog.task_progress.connect(lambda _generation, stage, *_details: stages.append(stage))
    try:
        assert dialog.generate_button.isEnabled() and dialog.import_terrain_button.text() == "更换地形图"
        dialog.generate_button.click()
        wait_for(app, lambda: not dialog.runner.isRunning())
        assert dialog.result is not None, dialog.status.text()
        assert not attempted_export and "terrain_export" not in stages
        if not source_plan:
            assert {"terrain_read", "terrain_build", "terrain_validate", "terrain_cache"} <= set(stages)
        terrain = dialog.result["source_identity"]["terrain"]
        assert terrain["source_sha256"] == file_sha256(source) == source_hash
        cache = Path(terrain["cache_path"])
        assert cache.is_file() and terrain["cache_sha256"] == file_sha256(cache)
        assert panel.to_project_dict()["terrain"]["cache_path"] == str(cache)
        assert len(load_terrain(cache).triangles) == len(panel._tin.triangles)
        points = dialog.result["points"]
        assert points[0]["ground_elevation"] == pytest.approx(100.)
        assert points[-1]["ground_elevation"] == pytest.approx(102.)
        assert not warnings
    finally:
        dialog.runner.cancel()
        assert dialog.runner.wait(5000)
        dialog.close()


@pytest.mark.parametrize("has_axis,has_terrain", [(False, False), (False, True), (True, False), (True, True)])
def test_profile_guides_only_missing_sources_and_cuts_from_batch_axis(ui, terrain_file, has_axis, has_terrain):
    app, create, _, warnings = ui
    project = _batch_project([(0, 0, 0), (10, 0, 0)]) if has_axis else {}
    panel = create(project_provider=lambda: project)
    if has_terrain:
        panel.load_terrain_path(terrain_file)
        wait_for(app, lambda: not panel.runner.isRunning())
    dialog = CenterlineProfileDialog(panel)
    try:
        assert not dialog.import_axis_button.isHidden() and not dialog.import_terrain_button.isHidden()
        assert dialog.import_axis_button.text() == ("更换轴线表" if has_axis else "导入轴线表")
        assert dialog.import_terrain_button.text() == ("更换地形图" if has_terrain else "导入地形图")
        assert ("导入批量计算表格" in dialog.source_hint.text()) == (not has_axis)
        assert ("导入原地形图" in dialog.source_hint.text()) == (not has_terrain)
        assert dialog.generate_button.isEnabled() == (has_axis and has_terrain)
        if has_axis and has_terrain:
            assert dialog.route.currentText() == "表格线路"
            dialog.generate()
            wait_for(app, lambda: not dialog.runner.isRunning())
            assert dialog.result is not None, dialog.status.text()
            assert dialog.result["station_start"] == 100.
            assert dialog.result["station_end"] == 110.
            assert all(point["design_elevation"] is None for point in dialog.result["points"])
            centerline, = panel.terrain_figure.axes[0].lines
            assert centerline.get_label() == "剖切中心轴线"
        assert not panel._all_assets() and panel._result is None and not warnings
    finally:
        dialog.runner.cancel()
        assert dialog.runner.wait(5000)
        dialog.close()

    if has_axis and has_terrain:
        project = _batch_project([(0, 0, 0), (0, 10, 0)])
        updated = CenterlineProfileDialog(panel)
        try:
            assert updated.result is None
            updated.generate()
            wait_for(app, lambda: not updated.runner.isRunning())
            assert updated.result is not None, updated.status.text()
            centerline, = panel.terrain_figure.axes[0].lines
            assert tuple(centerline.get_xydata()[-1]) == pytest.approx((0., 10.))
        finally:
            updated.runner.cancel()
            assert updated.runner.wait(5000)
            updated.close()


def test_full_route_retains_exact_analytical_end_station(ui, terrain_file):
    app, create, _, _ = ui
    from 土石方计算.services.network_alignment import NetworkAlignment
    panel = create()
    panel._inputs = inputs()
    network = panel._inputs["networks"][0]
    end = 110.123456789123
    network["alignment"] = NetworkAlignment([{"kind": "line", "station_start": 100.,
        "station_end": end, "length": end - 100., "start_xy": [0., 0.],
        "end_xy": [end - 100., 0.], "tangent_angle": 0.}], [], start_station=100.)
    panel._refresh_assets()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    dialog = CenterlineProfileDialog(panel)
    try:
        dialog.generate()
        wait_for(app, lambda: not dialog.runner.isRunning())
        assert dialog.result is not None, dialog.status.text()
        assert dialog.result["station_end"] == end
        assert dialog.result["points"][-1]["station"] == end
    finally:
        dialog.runner.cancel()
        assert dialog.runner.wait(5000)
        dialog.close()
