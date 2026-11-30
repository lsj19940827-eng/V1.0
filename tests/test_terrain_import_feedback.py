"""Terrain stages and readiness follow the actual saved background import."""
from pathlib import Path
import re
import threading

import ezdxf
import numpy as np
import pytest

from test_section_workbench_ui import ready, terrain_file, ui, wait_for


@pytest.fixture
def survey_file(tmp_path):
    document = ezdxf.new("R2013")
    document.units = 6
    for x in range(0, 61, 10):
        for y in range(0, 61, 10):
            document.modelspace().add_point((x, y, 100. + x * .2), dxfattribs={"layer": "GCD"})
    document.modelspace().add_polyline3d([(25., y, 105.) for y in (0., 30., 60.)],
                                       dxfattribs={"layer": "SQX"})
    document.modelspace().add_text("保留原图中的非地形文字", dxfattribs={"insert": (0., 0.)})
    source = tmp_path / "原始测量地形.dxf"
    document.saveas(source)
    return source


def import_panel(ui, tmp_path, monkeypatch):
    _, create, _, _ = ui
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "用户缓存"))
    panel = create()
    panel.output_directory.setText(str(tmp_path / "成果"))
    return panel


def hold_cache(panel, ui, monkeypatch):
    _, _, releases, _ = ui
    entered, release = threading.Event(), threading.Event()
    releases.append(release)
    actual = panel._cache_tin

    def held(tin, token, options):
        entered.set()
        assert release.wait(10), "test did not release the terrain cache"
        return actual(tin, token, options)

    monkeypatch.setattr(panel, "_cache_tin", held)
    return entered, release


@pytest.mark.parametrize("cancel", [False, True], ids=["failed", "cancelled"])
def test_terrain_replacement_is_committed_only_after_it_succeeds(
        ui, terrain_file, tmp_path, monkeypatch, cancel):
    from copy import deepcopy

    app, create, _, warnings = ui
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "用户缓存"))
    panel = ready(ui, terrain_file)
    panel._navigate_workflow(0)
    old_tin = panel._tin
    old_result = deepcopy(panel._result)
    terrain_before = panel.to_project_dict()["terrain"]
    replacement = tmp_path / "新地形.npz"

    def write_replacement():
        points = old_tin.points.copy()
        points[:, 2] += 1
        np.savez(replacement, points=points, triangles=old_tin.triangles)

    if cancel:
        write_replacement()
        entered, release = hold_cache(panel, ui, monkeypatch)
    panel.load_terrain_path(replacement)
    if cancel:
        wait_for(app, entered.is_set)
        assert panel.to_project_dict()["terrain"] == terrain_before
        panel.cancel_button.click()
        release.set()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._tin is old_tin and panel._valid and panel._result == old_result
    assert panel.calculate_button.isEnabled() and panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text() == "打开成果目录"
    assert not panel.terrain_retry_button.isHidden()
    saved = panel.to_project_dict()
    assert saved["terrain"] == terrain_before and saved["result_status"] == "READY"
    reopened = create()
    reopened.from_project_dict(saved)
    assert reopened._valid and reopened._result == old_result
    assert reopened.terrain_path.text() == str(terrain_file)
    assert reopened.terrain_retry_button.isHidden()
    if not cancel:
        write_replacement()
    panel.terrain_retry_button.click()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel.terrain_path.text() == str(replacement)
    assert panel._tin is not old_tin and panel._result == old_result and not panel._valid
    assert panel.terrain_retry_button.isHidden() and not warnings


def test_map_zoom_survives_layer_changes_and_can_return_to_full_extent(ui, terrain_file):
    from matplotlib.backend_bases import MouseEvent

    app, _, _, warnings = ui
    panel = ready(ui, terrain_file)
    panel._navigate_workflow(0)
    panel.show()
    wait_for(app, lambda: not panel.terrain_display_runner.isRunning())
    canvas = panel.terrain_canvas
    canvas.draw()
    axes, = panel.terrain_figure.axes
    full = axes.get_xlim()
    x, y = axes.transData.transform((0, 0))
    assert not axes.spines["right"].get_visible() and not axes.spines["top"].get_visible()
    canvas.callbacks.process("motion_notify_event", MouseEvent("motion_notify_event", canvas, x, y))
    assert "X " in panel.terrain_coordinates.text() and "Y " in panel.terrain_coordinates.text()
    canvas.callbacks.process("figure_leave_event", MouseEvent("figure_leave_event", canvas, x, y))
    assert not panel.terrain_coordinates.text()
    event = MouseEvent("scroll_event", canvas, x, y, button="up", step=1)
    canvas.callbacks.process("scroll_event", event)
    zoomed = axes.get_xlim()
    assert full[0] < zoomed[0] < zoomed[1] < full[1]
    panel.terrain_layers["points"].toggle()
    assert panel.terrain_figure.axes[0].get_xlim() == pytest.approx(zoomed)
    panel.terrain_fit_button.click()
    assert panel.terrain_figure.axes[0].get_xlim() == pytest.approx(full)
    assert panel._valid and not warnings


def test_map_double_click_enlarges_the_same_view_and_coalesces_dense_wheel_draws(ui, terrain_file):
    from matplotlib.backend_bases import MouseEvent
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    app, _, _, warnings = ui
    panel = ready(ui, terrain_file)
    panel._navigate_workflow(0)
    panel.show()
    wait_for(app, lambda: not panel.terrain_display_runner.isRunning())
    canvas = panel.terrain_canvas
    host = canvas.parentWidget()
    axes, = panel.terrain_figure.axes
    full = axes.get_xlim()

    def wheel():
        x, y = axes.transData.transform((0, 0))
        event = MouseEvent("scroll_event", canvas, x, y, button="up", step=1)
        canvas.callbacks.process("scroll_event", event)

    canvas.draw()
    wheel()
    previous = axes.get_xlim()
    QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton)
    app.processEvents()
    dialog = panel._terrain_enlarged_dialog
    assert dialog is not None and dialog.isMaximized() and canvas.window() is dialog
    assert panel.terrain_layer_button.window() is dialog
    assert axes.get_xlim() == pytest.approx(previous)

    canvas.draw()
    canvas._render_seconds = 1.0
    renders = []
    canvas.mpl_connect("draw_event", lambda _event: renders.append(axes.get_xlim()))
    for _ in range(3):
        wheel()
        canvas.repaint()
    zoomed = axes.get_xlim()
    assert previous[0] < zoomed[0] < zoomed[1] < previous[1]
    assert canvas._zoom_image is not None and not renders
    wait_for(app, lambda: bool(renders))
    assert renders == [zoomed] and canvas._zoom_image is None

    QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert panel._terrain_enlarged_dialog is None and canvas.parentWidget() is host
    assert canvas.isVisible() and axes.get_xlim() == pytest.approx(zoomed)
    panel.terrain_fit_button.click()
    assert panel.terrain_figure.axes == [axes] and axes.get_xlim() == pytest.approx(full)
    assert panel._valid and not warnings


def test_actual_dxf_import_reports_stages_and_total_time_only_after_verified_cache(
        ui, survey_file, tmp_path, monkeypatch):
    from 土石方计算.io.independent_terrain import file_sha256, load_terrain

    app, _, _, warnings = ui
    panel = import_panel(ui, tmp_path, monkeypatch)
    entered, release = hold_cache(panel, ui, monkeypatch)
    events = []
    panel._task_progress_event.connect(lambda generation, stage, fraction, message:
                                       events.append((generation, stage, fraction, message)))
    original_sha = file_sha256(survey_file)
    panel.load_terrain_path(survey_file)
    wait_for(app, entered.is_set)
    assert panel.feedback.active and panel.runner.isRunning()
    assert panel._tin is None and "地形就绪" not in panel.messages.toPlainText()
    assert "保存计算地形缓存" in panel.feedback.message_label.text()
    assert panel.progress.maximum() == 0
    release.set()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._tin is not None and not panel.feedback.active, panel.messages.toPlainText()
    assert panel.progress.value() == 100 and not warnings
    assert re.search(r"处理总耗时 \d+\.\d{2} 秒", panel.messages.toPlainText())
    assert "计算缓存已保存，可用于算量" in panel.messages.toPlainText()
    assert events and events[-1][1] == "terrain_cache"
    assert all(event[0] == panel.runner.generation for event in events)
    assert {"terrain_read", "terrain_sources", "terrain_conflicts", "terrain_quality",
            "terrain_build", "terrain_export", "terrain_validate", "terrain_cache"}.issubset(
                {event[1] for event in events})
    identity = panel._terrain_identity
    cache = Path(identity["cache_path"])
    assert cache.is_file() and file_sha256(cache) == identity["cache_sha256"]
    clean = identity["clean_terrain"]
    assert Path(clean["dxf_path"]).is_file()
    assert file_sha256(clean["dxf_path"]) == clean["dxf_sha256"]
    assert file_sha256(survey_file) == original_sha
    loaded = load_terrain(cache)
    assert np.array_equal(loaded.points, panel._tin.points)
    assert np.array_equal(loaded.triangles, panel._tin.triangles)


def test_cancelled_terrain_never_reports_ready_and_old_progress_cannot_update_new_import(
        ui, survey_file, tmp_path, monkeypatch):
    app, _, _, warnings = ui
    panel = import_panel(ui, tmp_path, monkeypatch)
    entered, release = hold_cache(panel, ui, monkeypatch)
    panel.load_terrain_path(survey_file)
    wait_for(app, entered.is_set)
    old_generation = panel.runner.generation
    panel._request_cancel()
    cancel_message = panel.feedback.message_label.text()
    panel._task_progress_event.emit(old_generation, "terrain_cache", 1., "旧任务声称保存完成")
    app.processEvents()
    assert panel.feedback.active and panel.feedback.message_label.text() == cancel_message
    release.set()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._tin is None and not panel.feedback.active
    assert "已取消" in panel.feedback.state_label.text()
    assert "地形就绪" not in panel.messages.toPlainText()
    assert "处理总耗时" not in panel.messages.toPlainText()
    assert not list((tmp_path / "用户缓存").rglob("*.npz"))
    assert not warnings

    entered.clear()
    release.clear()
    panel.load_terrain_path(survey_file)
    wait_for(app, entered.is_set)
    assert panel.runner.generation != old_generation
    current_message = panel.feedback.message_label.text()
    panel._task_progress_event.emit(old_generation, "terrain_validate", 1., "上一轮地形就绪")
    app.processEvents()
    assert panel.feedback.active and panel.feedback.message_label.text() == current_message
    assert "上一轮地形就绪" not in panel.messages.toPlainText()
    release.set()
    wait_for(app, lambda: not panel.runner.isRunning())
    assert panel._tin is not None and panel.progress.value() == 100
    assert len(re.findall(r"处理总耗时 \d+\.\d{2} 秒", panel.messages.toPlainText())) == 1
    assert not warnings


def test_cancelling_during_cache_compression_preserves_existing_cache(tmp_path, monkeypatch):
    from app_渠系计算前端.earthwork.workbench_panel import SectionWorkbenchPanel
    from 土石方计算.io.independent_terrain import file_sha256
    from 土石方计算.models.terrain import TINModel

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "用户缓存"))

    class Token:
        is_cancelled = False

        def raise_if_cancelled(self):
            if self.is_cancelled:
                raise InterruptedError("cancelled")

    token = Token()
    tin = TINModel(np.array([[0., 0., 1.], [1., 0., 2.], [0., 1., 3.]]),
                   np.array([[0, 1, 2]]))
    tin.import_report = {"original_source": {"path": "original.xyz"}}
    SectionWorkbenchPanel._cache_tin(tin, token, {})
    identity = tin.import_report
    old_cache = Path(identity["cache_path"])
    old_hash = file_sha256(old_cache)
    actual = np.lib.format.write_array
    calls = []

    def cancel_after_first_member(stream, values, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            token.is_cancelled = True
        return actual(stream, values, **kwargs)

    monkeypatch.setattr(np.lib.format, "write_array", cancel_after_first_member)
    with pytest.raises(InterruptedError):
        SectionWorkbenchPanel._cache_tin(tin, token, {})
    assert tin.import_report is identity
    assert file_sha256(old_cache) == old_hash
    assert list(old_cache.parent.glob("*.npz")) == [old_cache]
