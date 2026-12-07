"""Whole-channel profiles preserve all known design runs and their true gaps."""
from copy import deepcopy
from math import hypot

import pytest

from app_渠系计算前端.earthwork.route_design_profile import RouteDesignProfilePage, channel_profile_groups
from test_section_workbench_ui import inputs, ui, wait_for
from 土石方计算.adapters.workbench_sources import import_workbench_project
from 土石方计算.services.design_profiles import normalize_design_profile
from 土石方计算.services.earthwork_scope import trenchless_exclusion


def _mixed_channel():
    data = inputs()
    owner = data["networks"][0]
    first = owner["assets"][0]
    first.update(station_end=104.,
                 design_profile=normalize_design_profile([(101., 8.), (104., 8.5)], reference="inner_invert"))
    owner["source_route_extent"] = [100., 111.]

    next_owner = deepcopy(owner)
    next_owner["network_id"] = "N2"
    last = next_owner["assets"][0]
    last.update(asset_id="B", station_start=108., station_end=110.,
                profile_points=[(108., 9.), (110., 8.)])
    last.pop("design_profile")

    connection = {**owner, "network_id": "C", "assets": [{
        **first, "asset_id": "connection", "station_start": 104., "station_end": 105.,
        "design_profile": normalize_design_profile([(104., 8.5), (105., 8.6)], reference="inner_invert"),
    }]}
    bore = trenchless_exclusion({"kind": "pipe", "source_type": "定向钻", "asset_id": "drill",
                                 "station_start": 105., "station_end": 107.,
                                 "construction": {"installation_mode": "hdd"}}, route_id="N")
    bore["trenchless_route_profile"] = normalize_design_profile(
        [(105., 8.6), (107., 8.8)], reference="pipe_axis")

    pressure = inputs(pipe=True)["networks"][0]
    pressure["network_id"] = "P"
    data["networks"].extend((next_owner, connection, pressure))
    data["excluded"] = [bore]
    display = {"N": ("N", "总干渠"), "N2": ("N", "总干渠"), "C": ("N", "总干渠"), "P": ("P", "支管")}
    return data, display


def test_group_combines_route_members_connections_and_saved_bore_without_crossing_gap():
    data, display = _mixed_channel()
    groups = channel_profile_groups(data, display)
    assert set(groups) == {"N", "P"}
    assert groups["P"].members[0][1]["kind"] == "pressure_pipe"
    group = groups["N"]
    assert group.name == "总干渠" and group.span == "K0+100.000 ～ K0+111.000"
    assert [asset["asset_id"] for _, asset in group.members] == ["A", "connection", "B"]
    profiles = list(group.read_profiles())
    assert sorted((p["station_start"], p["station_end"]) for p in profiles) == [
        (101., 104.), (104., 105.), (105., 107.), (108., 110.),
    ]


def test_nanfeng_crowded_right_bank_labels_and_hover_are_readable(ui):
    from PySide6.QtCore import QEvent, QPoint
    from PySide6.QtGui import QHelpEvent
    from PySide6.QtWidgets import QApplication, QToolTip
    from app_渠系计算前端.earthwork.pipe_preview_chart import PipePreviewChart

    chart = PipePreviewChart()
    chart.resize(690, 245)
    marks = [(10432.971, "K10+432.971 上游矩形明渠"), (10733.859, "K10+733.859 楼梯塝出口"),
             (11655.934, "K11+655.934 文家院隧洞"), (11787.074, "K11+787.074 三溪沟渡槽"),
             (11849.931, "K11+849.931 三溪沟出口"), (11851.920, "K11+851.920 下游衔接渠终点")]
    chart.set_data([([marks[0][0], marks[-1][0]], [422.5, 421.5])])
    chart.set_boundaries(marks)
    try:
        chart.show()
        QApplication.processEvents()
        plot, left, right, *_ = chart._layout()
        visible = chart._visible_boundaries(plot, left, right)
        labels = chart._boundary_labels(visible, plot, chart.fontMetrics())
        assert marks[-1][1] in {text for _, text in labels}
        assert any(name in text for _, text in labels for name in ("文家院", "渡槽", "三溪沟出口"))
        assert all(plot.contains(rect) for rect, _ in labels)
        assert all(not rect.intersects(other) for i, (rect, _) in enumerate(labels)
                   for other, _ in labels[i+1:])
        x, _ = visible[-2]
        point = QPoint(round(x), round(plot.center().y()))
        QApplication.sendEvent(chart, QHelpEvent(QEvent.ToolTip, point, chart.mapToGlobal(point)))
        assert QToolTip.text().splitlines() == [marks[-2][1], marks[-1][1]]
    finally:
        QToolTip.hideText()
        chart.close()


@pytest.mark.parametrize("reference,radius", [("inner_invert", .5), ("common_outer_bottom", .6)])
def test_full_route_derives_actual_pipe_axis_and_preserves_source_reference(ui, reference, radius):
    app = ui[0]
    data = inputs(pipe=True)
    asset = data["networks"][0]["assets"][0]
    asset["design_profile"] = normalize_design_profile([(100., 8.), (110., 10.)], reference=reference)
    group = channel_profile_groups(data, {"N": ("N", "支管")})["N"]
    page = RouteDesignProfilePage()
    try:
        page.set_context(group)
        page.show()
        wait_for(app, lambda: bool(page.chart._design))
        assert page.chart._design_styles == [("pipe", "管轴")]
        assert page.chart._design[0][0].y() == pytest.approx(8. + radius*hypot(1., .2))
        assert asset["design_profile"]["reference"] == reference
        asset["section"] = {}
        page.set_context(channel_profile_groups(data, {"N": ("N", "支管")})["N"])
        expected_label = "净内底" if reference == "inner_invert" else "共同外管底"
        wait_for(app, lambda: page.chart._design_styles == [("pipe", expected_label)])
        assert page.chart._design[0][0].y() == 8.
    finally:
        page.close()


def test_channel_page_plots_separate_design_runs_in_full_route_frame(ui):
    app = ui[0]
    data, display = _mixed_channel()
    page = RouteDesignProfilePage()
    try:
        page.set_context(channel_profile_groups(data, display)["N"])
        assert not page._preview.runner.isRunning()
        page.show()
        wait_for(app, lambda: len(page.chart._design) == 4)
        assert page.chart._bounds[:2] == (100., 111.)
        assert "K0+100.000 ～ K0+111.000" in page.status.text()
        assert "总干渠" in page.title.text()
        assert sorted((line[0].x(), line[-1].x()) for line in page.chart._design) == [
            (101., 104.), (104., 105.), (105., 107.), (108., 110.),
        ]
    finally:
        page.close()


def test_bore_only_source_gets_one_route_profile_and_preserves_missing_elevations(ui):
    app, create, _, _ = ui
    data = import_workbench_project({"pressure_pipe_manager_data": {
        "routes": {"穿越线路": {"profile_segments": [{
            "identity": "drill", "design_profile": normalize_design_profile(
                [(101., 8.), (104., 8.5)], reference="pipe_axis"),
        }]}},
        "pipes": {
            "drill": {"name": "定向钻段", "structure_type": "定向钻", "route_key": "穿越线路",
                      "start_mc": 100., "end_mc": 104., "D": 1.},
            "jack": {"name": "顶管段", "structure_type": "顶管", "route_key": "穿越线路",
                     "start_mc": 108., "end_mc": 110., "D": 1.},
        },
    }})
    assert not data["networks"]
    assert [record["construction_method"] for record in data["excluded"]] == ["定向钻", "顶管"]
    assert data["excluded"][0]["original_asset_snapshot"]["trenchless_route_profile"]

    panel = create()
    panel._inputs = data
    panel._refresh_assets()
    panel.show()
    scope, = panel._preparation_channel_profile_items
    entry = panel._preparation_channel_profile_items[scope]
    assert entry.text(0) == "设计纵断面"
    assert entry.text(2) == "K0+100.000 ～ K0+110.000"
    assert not panel._preparation_pipe_profile_items
    panel._preparation_object_clicked(entry, 0)
    page = panel.route_profile_page
    wait_for(app, lambda: bool(page.chart._design))
    assert panel.section_views.currentWidget() is page
    assert page.title.text() == "穿越线路 · 设计纵断面"
    assert page.chart._bounds[:2] == (100., 110.)
    assert [(line[0].x(), line[-1].x()) for line in page.chart._design] == [(101., 104.)]
