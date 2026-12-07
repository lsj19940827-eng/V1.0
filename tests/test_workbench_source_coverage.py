"""The source card follows adopted terrain and analytical axes across project changes."""
from copy import deepcopy
import math
import threading

import pytest

from app_渠系计算前端.earthwork.source_summary import terrain_coverage
from app_渠系计算前端.task_runner import CancellationToken
from test_automatic_terrain_gap_workbench_ui import _write_partial_terrain
from test_centerline_profile import arc_network, line_network, strip
from test_section_workbench_ui import inputs, terrain_file, ui, wait_for


def test_source_coverage_keeps_substep_curve_gaps_and_distinct_routes():
    tin = strip([-1., 2.999, 3.001, 6.], gap=1)
    tin.points[:, 1] *= 4.
    curve = arc_network()["alignment"]
    straight = line_network(length=5., start=100.)["alignment"]
    routes = [("弯线", curve), ("弯线", deepcopy(curve)), ("直线", straight)]
    curve_gap = 5 * (math.acos(2.999 / 5) - math.acos(3.001 / 5))
    assert terrain_coverage(tin, routes, CancellationToken(1)) == pytest.approx(curve_gap + .002)


def test_pending_coverage_cannot_replace_new_terrain_after_reopening(ui, terrain_file, tmp_path, monkeypatch):
    from app_渠系计算前端.earthwork import workbench_workflow

    app, create, releases, _ = ui
    panel = create()
    panel._inputs = inputs()
    panel._refresh_assets()
    first_started, release_first = threading.Event(), threading.Event()
    releases.append(release_first)
    checked = []

    def coverage(tin, routes, token):
        checked.append(token)
        if len(checked) == 1:
            first_started.set()
            assert release_first.wait(15)
        return terrain_coverage(tin, routes, token)

    monkeypatch.setattr(workbench_workflow, "terrain_coverage", coverage)
    partial = tmp_path / "局部测区.npz"
    _write_partial_terrain(partial, 4.25)
    panel.load_terrain_path(partial)
    wait_for(app, lambda: first_started.is_set() and not panel.runner.isRunning())
    panel.section_page_button.click()
    assert checked[0].is_cancelled
    panel.show_project_and_terrain()
    panel.load_terrain_path(terrain_file)
    wait_for(app, lambda: not panel.runner.isRunning())
    assert checked[0].is_cancelled
    panel.from_project_dict(panel.to_project_dict())
    release_first.set()
    wait_for(app, lambda: panel.terrain_coverage.text().startswith("轴线中心线已覆盖"))
    assert len(checked) >= 2 and not checked[-1].is_cancelled
    assert panel.terrain_path.text() == str(terrain_file) and panel.terrain_gap_button.isHidden()

    count = len(checked)
    panel._inputs = deepcopy(panel._inputs)
    panel._inputs["networks"][0]["assets"][0]["construction"]["working_space_left"] = .8
    panel._refresh_assets()
    app.processEvents()
    assert not panel.coverage_runner.isRunning() and len(checked) == count
    panel.load_terrain_path(partial)
    wait_for(app, lambda: panel.terrain_coverage.text() == "轴线地形缺测 4.25 m")
