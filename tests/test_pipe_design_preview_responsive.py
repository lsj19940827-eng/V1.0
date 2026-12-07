"""The pipe profile preview stays interactive while reading the original terrain."""
import threading

import numpy as np
import pytest
from test_support.pipe_profile_form import PipeProfileSourcesDialog
from PySide6.QtCore import QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from app_渠系计算前端.earthwork.pipe_preview_chart import PipePreviewChart
from app_渠系计算前端.earthwork.pipe_profile_sources import PipeProfileSourcesWidget
from test_section_workbench_ui import inputs, ui, wait_for
from 土石方计算.models.terrain import TINModel
from 土石方计算.services.design_profiles import normalize_design_profile


def test_selected_dxf_curve_preview_uses_the_reviewed_station_and_pipe_centerline(ui, tmp_path, monkeypatch):
    from app_渠系计算前端.earthwork.pipe_profile_sources import DxfProfileMappingDialog
    from test_pipe_profile_sources_ui import dxf

    updates = record_plot_updates(monkeypatch)
    drawing = dxf(tmp_path / "管轴.dxf", [("轴线", [(800, 8, 0), (810, 9, 0)])])
    dialog = DxfProfileMappingDialog(inputs(pipe=True), ("N", "A"), [drawing])
    dialog.show()
    try:
        _, start = dialog.controls[0]
        assert [dialog.table.horizontalHeaderItem(i).text() for i in range(dialog.table.columnCount())] == [
            "文件 / 图层", "图面 X 范围（m）", "采用对象", "对应起桩（m）"]
        start.setValue(100.)
        button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "查看选中多段线")
        QTest.mouseClick(button, Qt.LeftButton)
        wait_for(ui[0], lambda: bool(updates))
        _, profiles, ground, label = updates[-1]
        stations, heights = profiles[0]
        assert (stations[0], stations[-1], heights[0], heights[-1]) == pytest.approx((100., 110., 8., 9.))
        assert ground is None and label == "设计管轴"
        preview = dialog.findChild(QDialog, "pipeDesignPreview")
        assert preview.isVisible() and not preview.isModal()
        return_to_sources(preview)
    finally:
        dialog.close()


def terrain_with_hole(base):
    # Two separate faces leave the alignment without measured ground at x=4..6.
    points = [(x, y, base + .2 * x) for left, right in ((0., 4.), (6., 10.))
              for x, y in ((left, -1.), (right, -1.), (right, 1.), (left, 1.))]
    return TINModel(points=np.array(points), triangles=np.array([
        (0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7),
    ]))


def inherited_source(terrain, *, disconnected=False):
    data = inputs(pipe=True)
    asset = data["networks"][0]["assets"][0]
    if disconnected:
        asset.pop("design_profile")
        asset["water_profile_parts"] = [
            normalize_design_profile([(100., 6.), (101.237, 7.7), (104., 8.)], reference="pipe_axis"),
            normalize_design_profile([(106., 8.5), (110., 10.)], reference="pipe_axis"),
        ]
    else:
        asset["axis_source"] = "water_profile_real_elevation"
    source = PipeProfileSourcesDialog(data, selected=("N", "A"), terrain=terrain)
    source.show()
    return source


def open_preview(source):
    assert source.preview_design.isVisible()
    QTest.mouseClick(source.preview_design, Qt.LeftButton)
    return next(dialog for dialog in source.findChildren(QDialog) if dialog.isVisible())


def return_to_sources(preview):
    back = next(button for button in preview.findChildren(QPushButton) if button.text() == "返回")
    QTest.mouseClick(back, Qt.LeftButton)


def record_plot_updates(monkeypatch):
    records = []
    draw = PipePreviewChart.set_data

    def observe(chart, profiles, ground=None, reference_label="设计管轴", *, station_bounds=None, series_styles=None):
        records.append((chart, profiles, ground, reference_label))
        return draw(chart, profiles, ground=ground, reference_label=reference_label, station_bounds=station_bounds,
                    series_styles=series_styles)

    monkeypatch.setattr(PipePreviewChart, "set_data", observe)
    return records


def test_partial_design_and_original_terrain_keep_separate_measured_spans(ui, monkeypatch):
    app = ui[0]
    updates = record_plot_updates(monkeypatch)
    source = inherited_source(terrain_with_hole(15.), disconnected=True)
    try:
        assert source.source.currentData() == "water_parts"
        preview = open_preview(source)
        wait_for(app, lambda: any(ground is not None for _, _, ground, _ in updates))
        chart, profiles, ground, reference_label = updates[-1]
        assert reference_label == "设计管轴"
        assert [(xs[0], xs[-1]) for xs, zs in profiles] == [(100., 104.), (106., 110.)]
        xs, zs = map(np.asarray, profiles[0])
        assert zs[np.flatnonzero(np.isclose(xs, 101.237, rtol=0, atol=1e-8))[0]] == pytest.approx(7.7)
        stations, elevations = map(np.asarray, ground)
        hole = (stations > 104.) & (stations < 106.)
        assert np.any(hole) and np.isnan(elevations[hole]).all()
        measured = (stations < 104.) | (stations > 106.)
        np.testing.assert_allclose(elevations[measured], 15. + .2 * (stations[measured] - 100.))
        assert len(chart._design) == len(chart._ground) == 2
        return_to_sources(preview)
        assert source.updated_inputs is None
    finally:
        source.close()


@pytest.mark.parametrize("embedded", (False, True))
def test_whole_pipeline_preview_reads_ground_and_design_across_bores(ui, monkeypatch, embedded):
    from app_渠系计算前端.earthwork.pipe_profile_mapping import profile_key
    from test_pipe_construction_objects import _three_pressure_runs

    data = _three_pressure_runs()
    for network in data["networks"]:
        for pipe in network["assets"]:
            pipe["design_profile"] = normalize_design_profile(
                [(pipe["station_start"], 8.), (pipe["station_end"], 8.)], reference="pipe_axis")
            pipe["axis_source"] = "user_input_real_elevation"
            pipe["construction"]["burial_mode"] = "actual_axis"
    first_owner = data["networks"][0]
    first_pipe = first_owner["assets"][0]
    if embedded:
        first_pipe.update(axis_source="terrain_and_user_cover_depth", pipe_profile_choice="cover_depth")
        first_pipe["construction"].update(burial_mode="cover_depth", cover_depth=2.5)
    for i, bore in enumerate(data["excluded"]):
        start, end = bore["station_start"], bore["station_end"]
        if i == 0:
            bore["original_asset_snapshot"]["trenchless_route_profile"] = normalize_design_profile(
                [(0., 8.), (50., 8.)], reference="pipe_axis")
        else:
            bore["trenchless_route_profile"] = normalize_design_profile([(start, 8.), (end, 8.)], reference="pipe_axis")
    terrain = TINModel(points=np.array([[-1., -1., 10.], [51., -1., 10.], [51., 1., 10.], [-1., 1., 10.]]),
                       triangles=np.array([(0, 1, 2), (0, 2, 3)]))
    updates = record_plot_updates(monkeypatch)
    if embedded:
        source = PipeProfileSourcesWidget()
        source.set_context(data, selected=profile_key(first_owner, first_pipe), terrain=terrain)
    else:
        source = PipeProfileSourcesDialog(data, terrain=terrain)
    source.show()
    try:
        assert source.object_choice.count() == 1
        if not embedded:
            preview = open_preview(source)
        wait_for(ui[0], lambda: any(result[2] is not None for result in updates))
        chart, profiles, ground, _ = updates[-1]
        assert sorted((xs[0], xs[-1]) for xs, _ in profiles) == [(start, start + 10.) for start in range(0, 50, 10)]
        np.testing.assert_allclose(ground[1], 10.)
        assert (ground[0][0], ground[0][-1]) == (0., 50.) and len(chart._ground) == 1
        if embedded:
            assert chart._design_styles == [("cover", "覆土管轴"), ("pipe", "管轴"), ("pipe", "管轴"),
                                             ("trenchless", "非开挖管轴"), ("trenchless", "非开挖管轴")]
            source.set_context(data, selected=profile_key(first_owner, first_pipe), terrain=terrain, exact=True)
            assert source.axis_length.text() == "管轴全长 50.000 m"
        else:
            return_to_sources(preview)
    finally:
        source.close()


def test_inline_profile_frames_the_entire_pipeline_when_the_design_misses_its_ends(ui):
    app = ui[0]
    data = inputs(pipe=True)
    asset = data["networks"][0]["assets"][0]
    asset["design_profile"] = normalize_design_profile([(102., 8.), (108., 9.)], reference="pipe_axis")
    source = PipeProfileSourcesWidget()
    try:
        source.set_context(data, selected=("N", "A"))
        source.show()
        preview = source._preview
        wait_for(app, lambda: bool(preview.chart._design))
        assert preview.chart._bounds[:2] == (100., 110.)
        line, = preview.chart._design
        assert (line[0].x(), line[-1].x()) == (102., 108.)
        assert "K0+100.000 ～ K0+110.000" in preview.status.text()
    finally:
        source.close()


def test_inline_cover_preview_reads_terrain_at_a_narrow_dip_on_an_axis_control(ui):
    from 土石方计算.services.network_alignment import NetworkAlignment

    app = ui[0]
    data = inputs(pipe=True)
    network = data["networks"][0]
    network["alignment"] = NetworkAlignment([{"kind": "line", "station_start": 100., "station_end": 3100.,
        "length": 3000., "start_xy": [0., 0.], "end_xy": [3000., 0.], "tangent_angle": 0.}], [], start_station=100.)
    asset = network["assets"][0]
    asset.update(station_end=3100., axis_source="terrain_and_user_cover_depth", pipe_profile_choice="cover_depth")
    asset["construction"].update(burial_mode="cover_depth", cover_depth=2.5)
    asset["design_profile"] = normalize_design_profile(
        [(100., 9.), (151., 9.), (152., 7.), (153., 9.), (3100., 9.)], reference="pipe_axis")

    ground_points = [(x, y, z) for x, z in ((0., 12.), (51., 12.), (52., 10.), (53., 12.), (3000., 12.))
                     for y in (-1., 1.)]
    faces = [(i, i + 2, i + 3) for i in (0, 2, 4, 6)] + [(i, i + 3, i + 1) for i in (0, 2, 4, 6)]
    terrain = TINModel(points=np.array(ground_points), triangles=np.array(faces))
    source = PipeProfileSourcesWidget()
    try:
        source.set_context(data, selected=("N", "A"), terrain=terrain)
        source.show()
        chart = source._preview.chart
        wait_for(app, lambda: bool(chart._ground))
        axis, = chart._design
        ground, = chart._ground
        assert [point.y() for point in axis if point.x() == 152.] == [7.]
        assert [point.y() for point in ground if point.x() == 152.] == [10.]
    finally:
        source.close()


def test_inline_exact_repair_keeps_whole_profile_visible_without_joining_the_gap(ui):
    from app_渠系计算前端.earthwork.pipe_profile_mapping import profile_key
    from 土石方计算.services.pipe_profile_partitions import partition_piece

    app = ui[0]
    data = inputs(pipe=True)
    network = data["networks"][0]
    original = network["assets"][0]
    gap = partition_piece(original, 104., 106., "pending")
    network["assets"] = [partition_piece(original, 100., 104., "mapped"), gap,
                         partition_piece(original, 106., 110., "mapped")]
    selected = profile_key(network, gap)
    source = PipeProfileSourcesWidget()
    try:
        source.set_context(data, selected=selected, exact=True)
        source.show()
        chart = source._preview.chart
        wait_for(app, lambda: bool(chart._design))
        assert source.selected_key == selected
        assert source._members() == ((network, gap),)
        assert [(run[0].x(), run[-1].x()) for run in chart._design] == [(100., 104.), (106., 110.)]
        assert chart._bounds[:2] == (100., 110.)
    finally:
        source.close()


def test_can_return_and_reopen_while_previous_terrain_request_is_still_running(ui, monkeypatch):
    from app_渠系计算前端.earthwork import pipe_design_preview

    app = ui[0]
    updates = record_plot_updates(monkeypatch)
    first_terrain = terrain_with_hole(5.)
    source = inherited_source(first_terrain)
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    sample = pipe_design_preview.sample_ground
    tokens = []
    worker_threads = []

    def gated(terrain, alignment, bounds, token):
        worker_threads.append(threading.get_ident())
        if terrain is first_terrain:
            tokens.append(token)
            entered.set()
            try:
                if not release.wait(8):
                    raise AssertionError("ground sampler blocked the GUI before it could return")
                # Simulate a non-interruptible backend finishing after the window was closed.
                return np.array(bounds), np.array([-1234., -1234.])
            finally:
                finished.set()
        return sample(terrain, alignment, bounds, token)

    monkeypatch.setattr(pipe_design_preview, "sample_ground", gated)
    try:
        first = open_preview(source)
        old_chart = first.chart
        wait_for(app, entered.is_set)
        assert worker_threads[0] != threading.get_ident()
        assert any(chart is old_chart and len(profiles) and ground is None for chart, profiles, ground, _ in updates)
        assert first.status.text()
        heartbeat = []
        QTimer.singleShot(0, lambda: heartbeat.append(True))
        wait_for(app, lambda: bool(heartbeat))
        return_to_sources(first)
        assert tokens[0].is_cancelled and not finished.is_set()
        source.terrain = terrain_with_hole(25.)
        second = open_preview(source)
        assert second is not first and second.isVisible()
        wait_for(app, lambda: any(chart is second.chart and ground is not None for chart, _, ground, _ in updates))
        release.set()
        wait_for(app, finished.is_set)
        assert all(t != threading.get_ident() for t in worker_threads)
        for chart, _, ground, _ in updates:
            if ground is not None:
                assert chart is second.chart
                assert np.nanmin(ground[1]) == pytest.approx(25.)
        assert source.updated_inputs is None
        return_to_sources(second)
    finally:
        release.set()
        if entered.is_set():
            wait_for(app, finished.is_set)
        source.close()


def test_default_and_selected_vertical_scale_across_resizes(ui):
    app = ui[0]
    source = inherited_source(None)
    try:
        preview = open_preview(source)
        chart = preview.chart
        wait_for(app, lambda: chart.effective_vertical_exaggeration is not None)
        assert chart.vertical_exaggeration == pytest.approx(5.)
        assert chart.effective_vertical_exaggeration == pytest.approx(5.)
        one = preview.scale.findText("1× 等比例")
        assert one >= 0
        preview.scale.setCurrentIndex(one)
        for width, height in ((1050, 440), (650, 570)):
            preview.resize(width, height)
            app.processEvents()
            assert chart.effective_vertical_exaggeration == pytest.approx(1.)
        fit = next(i for i in range(preview.scale.count()) if "适" in preview.scale.itemText(i))
        preview.scale.setCurrentIndex(fit)
        assert chart.vertical_exaggeration is None
        fitted = chart.effective_vertical_exaggeration
        preview.resize(1000, 410)
        app.processEvents()
        assert chart.effective_vertical_exaggeration != pytest.approx(fitted)
        chart.set_data([([0., 10.], [330., 400.])])
        preview.scale.setCurrentIndex(one)
        assert chart.effective_vertical_exaggeration == pytest.approx(1.)
        return_to_sources(preview)
    finally:
        source.close()


def _wheel(widget, point, delta):
    event = QWheelEvent(QPointF(point), QPointF(widget.mapToGlobal(point)), QPoint(), QPoint(0, delta),
                        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)


def test_design_profile_mouse_zoom_pan_and_reset(ui):
    chart = PipePreviewChart()
    chart.resize(740, 370)
    profiles = [([100., 500.], [320., 350.])]
    chart.set_data(profiles)
    chart.show()
    try:
        plot, left, right, low, high, ratio = chart._layout()
        initial = left, right, low, high
        point = (plot.center() + QPointF(-80., 40.)).toPoint()
        fractions = ((point.x() - plot.left()) / plot.width(), (plot.bottom() - point.y()) / plot.height())
        anchor = left + (right-left) * fractions[0], low + (high-low) * fractions[1]
        _wheel(chart, point, 120)
        _, left, right, low, high, zoomed_ratio = chart._layout()
        assert right - left < initial[1] - initial[0]
        assert (left + (right-left) * fractions[0], low + (high-low) * fractions[1]) == pytest.approx(anchor)
        assert zoomed_ratio == pytest.approx(ratio)

        QTest.mousePress(chart, Qt.LeftButton, pos=point)
        QTest.mouseMove(chart, point + QPoint(50, 30))
        QTest.mouseRelease(chart, Qt.LeftButton, pos=point + QPoint(50, 30))
        _, moved_left, moved_right, moved_low, _, _ = chart._layout()
        assert moved_left < left and moved_low > low
        assert moved_right - moved_left == pytest.approx(right - left)
        chart.set_data(profiles, ([100., 500.], [321., 351.]))
        assert chart._layout()[1] == pytest.approx(moved_left)
        _wheel(chart, point, -120)
        assert chart._layout()[2] - chart._layout()[1] == pytest.approx(initial[1] - initial[0])
        QTest.mouseDClick(chart, Qt.LeftButton, pos=point)
        assert chart._layout()[1:5] == pytest.approx((initial[0], initial[1], initial[2]+.5, initial[3]+.5))
    finally:
        chart.close()


def test_reopening_reuses_completed_terrain_only_for_same_source(ui, monkeypatch):
    from app_渠系计算前端.earthwork import pipe_design_preview

    app = ui[0]
    updates = record_plot_updates(monkeypatch)
    sample = pipe_design_preview.sample_ground
    sampled = []

    def count_samples(terrain, alignment, bounds, token):
        sampled.append(terrain)
        return sample(terrain, alignment, bounds, token)

    monkeypatch.setattr(pipe_design_preview, "sample_ground", count_samples)
    original, replacement = terrain_with_hole(12.), terrain_with_hole(24.)
    source = inherited_source(original)
    try:
        for terrain, expected_height, expected_calls in (
                (original, 12., 1), (original, 12., 1), (replacement, 24., 2)):
            source.terrain = terrain
            preview = open_preview(source)
            wait_for(app, lambda: any(c is preview.chart and g is not None for c, _, g, _ in updates))
            assert len(sampled) == expected_calls
            ground = next(g for c, _, g, _ in updates if c is preview.chart and g is not None)
            assert np.nanmin(ground[1]) == pytest.approx(expected_height)
            return_to_sources(preview)
    finally:
        source.close()


def test_terrain_read_failure_keeps_the_design_visible_and_allows_retry(ui, monkeypatch):
    from app_渠系计算前端.earthwork import pipe_design_preview

    app = ui[0]
    sample = pipe_design_preview.sample_ground
    source = inherited_source(terrain_with_hole(12.))
    attempts = []

    def fail_once(terrain, alignment, bounds, token):
        attempts.append(True)
        if len(attempts) == 1:
            raise ValueError("测试地形数据异常")
        return sample(terrain, alignment, bounds, token)

    monkeypatch.setattr(pipe_design_preview, "sample_ground", fail_once)
    try:
        preview = open_preview(source)
        wait_for(app, lambda: "测试地形数据异常" in preview.status.text())
        assert preview.chart._design and not preview.chart._ground
        return_to_sources(preview)
        retry = open_preview(source)
        wait_for(app, lambda: bool(retry.chart._ground))
        assert retry.chart._design and len(attempts) == 2
        return_to_sources(retry)
    finally:
        source.close()


def test_preview_samples_match_complete_original_tin_at_edges_and_holes():
    from app_渠系计算前端.task_runner import CancellationToken, TaskCancelled
    from 土石方计算.core.tin_interpolator import TINInterpolator
    from 土石方计算.services.profile_preview_terrain import sample_ground_points

    grid = range(-16, 17)
    nodes = [(x, y, 24. + .017*x*x - .03*y + .007*x*y) for y in grid for x in grid]
    faces = []
    for y in range(-16, 16):
        for x in range(-16, 16):
            if -2 <= x < 2 and -2 <= y < 2:
                continue
            lo = (y+16)*len(grid) + x+16
            hi = lo+len(grid)
            cell = [(lo, lo+1, hi+1), (lo, hi+1, hi)]
            if (x,y) == (-10,-8):
                cell.pop()  # The remaining triangle's rectangular bounds cover the missing half.
            faces.extend([c[::-1] if (x+y)%3 == 0 else c for c in cell])
    tin = TINModel(points=np.array(nodes), triangles=np.array(faces))
    assert tin.num_triangles > 1024
    points = np.array([
        (-9.75, -7.25), (0., 0.), (20., -5.),  # Half-cell void, square hole, off the survey.
        (-9.25, -7.75), (-9.5, -7.5), (-8., -7.), (-13.4, -11.8),
        (6., 8.5), (12.2, -10.9), (16., 4.),
    ])
    expected = TINInterpolator(tin).query_batch(points)
    assert np.isnan(expected[:3]).all() and np.isfinite(expected[3:]).all()
    token = CancellationToken(1)
    actual = sample_ground_points(tin, points, token)
    np.testing.assert_allclose(actual, expected, rtol=0., atol=1e-9, equal_nan=True)
    token.cancel()
    with pytest.raises(TaskCancelled):
        sample_ground_points(tin, points, token)


@pytest.mark.parametrize(("datum", "offset"), [("pipe_axis", -.6), ("inner_invert", -.1),
                                              ("common_outer_bottom", 0.)])
def test_screening_uses_absolute_pipe_bottom_once(datum, offset):
    from app_渠系计算前端.task_runner import CancellationToken
    from app_渠系计算前端.earthwork.pipe_design_preview import ProfilePreviewSeries, _sample_design, _screen_ranges

    asset = inputs(pipe=True)["networks"][0]["assets"][0]
    profile = normalize_design_profile([(100., 500.), (110., 501.)], reference=datum)
    series = ProfilePreviewSeries(profile, "pipe", asset)
    _, _, _, screening = _sample_design(lambda: [series], CancellationToken(1))
    (kind, xs, zs), = screening
    expected = 500. + .1 * (xs - 100.) + offset * np.hypot(1., .1)
    np.testing.assert_allclose(zs, expected)
    assert _screen_ranges((xs, expected + 1.), (100., 110.), screening) == []
    spans = _screen_ranges((xs, expected + (105. - xs)), (100., 110.), screening)
    assert len(spans) == 1 and spans[0][0] == kind
    assert spans[0][1:] == pytest.approx((105., 110.))


def test_screening_follows_the_concentric_outer_bottom_on_a_vertical_curve():
    from app_渠系计算前端.task_runner import CancellationToken
    from app_渠系计算前端.earthwork.pipe_design_preview import ProfilePreviewSeries, _sample_design

    asset = inputs(pipe=True)["networks"][0]["assets"][0]
    profile = {"reference": "pipe_axis", "elements": [
        dict(kind="arc", station_start=100., station_end=110., center_station=105.,
             center_elevation=500., radius=20., branch=1)]}
    series = ProfilePreviewSeries(profile, "cover", asset)
    _, _, _, screening = _sample_design(lambda: [series], CancellationToken(1))
    (_, xs, zs), = screening
    np.testing.assert_allclose(zs, 500. + np.sqrt((20. - .6)**2 - (xs - 105.)**2))


def test_double_click_cancels_first_release_navigation(ui):
    chart = PipePreviewChart()
    chart.resize(800, 350)
    chart.set_data([(np.array([0., 100.]), np.array([500., 505.]))])
    chart.show()
    ui[0].processEvents()
    selected = []
    chart.station_clicked.connect(selected.append)
    point = chart._layout()[0].center().toPoint()
    try:
        QTest.mouseClick(chart, Qt.LeftButton, pos=point)
        QTest.mouseDClick(chart, Qt.LeftButton, pos=point)
        QTest.mouseRelease(chart, Qt.LeftButton, pos=point)
        QTest.qWait(QApplication.doubleClickInterval() + 50)
        assert selected == []
        QTest.mouseClick(chart, Qt.LeftButton, pos=point)
        wait_for(ui[0], lambda: len(selected) == 1)
    finally:
        chart.close()


def test_preview_anomaly_bands_interpolate_crossings_and_keep_terrain_gaps():
    import numpy as np
    from app_渠系计算前端.earthwork.pipe_design_preview import _screen_ranges
    x = np.array([0., 5., np.nan, 7., 10.])
    z = np.array([2., 0., np.nan, 0., 3.])
    axis = np.array([0., 10.])
    records = _screen_ranges((x, z), (0., 10.), [
        ("疑似悬空", axis, np.array([1., 1.])), ("疑似露顶", axis, np.array([2., 2.]))])
    assert sorted((start, end) for label, start, end in records if label == "地形缺测") == [(5., 7.)]
    assert sorted((start, end) for label, start, end in records if label == "疑似悬空") == [(2.5, 5.), (7., 8.)]
    assert sorted((start, end) for label, start, end in records if label == "疑似露顶") == [(0., 5.), (7., 9.)]
