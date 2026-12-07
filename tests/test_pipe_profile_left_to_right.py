"""Review and adopt pressure-pipe axes from a CAD sheet in drawing order."""
from test_support.pipe_profile_form import PipeProfileSourcesDialog
from copy import deepcopy

import pytest
from PySide6.QtWidgets import QDialog, QFileDialog

from app_渠系计算前端.earthwork.pipe_profile_sources import (
    DxfProfileMappingDialog,
)
from test_pipe_profile_sources_ui import dxf
from test_section_workbench_ui import inputs, ui
from 土石方计算.services.design_profiles import evaluate_profile


def pipe_route():
    data = inputs(pipe=True)
    network = data["networks"][0]
    base = network["assets"][0]
    sections = [
        ("P1", 100., 102., "pressure_pipe"),
        ("T1", 102., 104., "tunnel"),
        ("P2", 104., 106., "pressure_pipe"),
        ("T2", 106., 108., "tunnel"),
        ("P3", 108., 110., "pressure_pipe"),
    ]
    # Project record order and duplicate display names must not determine the match.
    network["assets"] = [
        dict(deepcopy(base), asset_id=key, station_start=start, station_end=end,
             kind=kind, name="无压隧洞" if kind == "tunnel" else "输水管道")
        for key, start, end, kind in reversed(sections)
    ]
    return data


def test_offset_panels_are_assigned_in_chainage_order_through_metric_import(ui, tmp_path, monkeypatch):
    data = pipe_route()
    original_assets = deepcopy(data["networks"][0]["assets"])
    # Entity order is right, left, middle; the right-hand axis was drawn in reverse.
    path = dxf(tmp_path / "分幅管线.dxf", [
        ("轴线", [(122000, 9000, 0), (120000, 8000, 0)]),
        ("轴线", [(40000, 3000, 0), (42000, 4000, 0)]),
        ("轴线", [(70000, 5500, 0), (72000, 6500, 0)]),
    ], units=4)
    selected = ("N", "P2")
    review = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (path, "DXF"))

    def accept_proposal(dialog):
        for curve, (target, units, origin, _) in zip(dialog.curves, dialog._assignments()):
            review.append((curve["profile"]["station_start"], target, units, origin))
        if dialog.apply.isEnabled():
            dialog.apply.click()
        return dialog.result()

    monkeypatch.setattr(DxfProfileMappingDialog, "exec", accept_proposal)
    sources = PipeProfileSourcesDialog(data, selected=selected, initial_action="dxf")
    try:
        sources.files.click()
        assert review == [
            (40000, ("N", "P1"), "mm", 100.),
            (70000, ("N", "P2"), "mm", 104.),
            (120000, ("N", "P3"), "mm", 108.),
        ]
        assert sources.result() == QDialog.Accepted
        assets = {a["asset_id"]: a for a in sources.updated_inputs["networks"][0]["assets"]}
        for key, start, elevation, drawing_x in (
            ("P1", 100., 3., 40.), ("P2", 104., 5.5, 70.), ("P3", 108., 8., 120.),
        ):
            pipe = assets[key]
            assert pipe["pipe_profile_choice"] == "quantity_dxf"
            assert evaluate_profile(pipe, start)[0] == pytest.approx(elevation)
            assert evaluate_profile(pipe, start + 2.)[0] == pytest.approx(elevation + 1.)
            assert pipe["profile_source_file"]["station_offset_m"] == pytest.approx(start - drawing_x)
        for old in original_assets:
            if old["kind"] == "tunnel":
                assert assets[old["asset_id"]] == old
        assert data["networks"][0]["assets"] == original_assets
        assert "input_files" not in data
    finally:
        sources.close()


def test_real_station_partial_axes_keep_their_original_chainage(ui, tmp_path):
    data = pipe_route()
    path = dxf(tmp_path / "真实局部桩号.dxf", [
        ("轴线", [(110, 5, 0), (109, 4, 0)]),
        ("轴线", [(101, 6, 0), (102, 7, 0)]),
    ])
    dialog = DxfProfileMappingDialog(data, ("N", "P2"), [path])
    try:
        assert [(target.currentData(), start.value()) for target, start in dialog.controls] == [
            (("N", "P1"), 101.), (("N", "P3"), 109.),
        ]
        assert not dialog.apply.isEnabled()
        dialog.keep_covered.setChecked(True)
        dialog.apply.click()
        assert dialog.result() == QDialog.Accepted, dialog.status.text()
        assets = dialog.updated_inputs["networks"][0]["assets"]
        assert sorted((a["station_start"], a["station_end"]) for a in assets
                      if a.get("pipe_profile_choice") == "pending_gap") == [(100., 101.), (108., 109.)]
        original = {a["asset_id"]: a for a in data["networks"][0]["assets"]}
        for asset in assets:
            if asset["asset_id"] in {"P2", "T1", "T2"}:
                assert asset == original[asset["asset_id"]]
    finally:
        dialog.close()


def test_adjacent_pieces_within_each_drawing_panel_keep_their_relative_offsets(ui, tmp_path):
    data = pipe_route()
    network = data["networks"][0]
    network["assets"] = [a for a in network["assets"] if a["asset_id"] in {"P1", "T1", "P3"}]
    next(a for a in network["assets"] if a["kind"] == "tunnel")["station_end"] = 108.
    # The first CAD panel overlaps the first pipe numerically. Its origin is still
    # different from the project's true origin by 0.25 m.
    path = dxf(tmp_path / "每幅两条.dxf", [
        ("轴线", [(282, 9, 0), (281, 8, 0)]),
        ("轴线", [(101.25, 7, 0), (102.25, 8, 0)]),
        ("轴线", [(280, 7, 0), (281, 8, 0)]),
        ("轴线", [(100.25, 6, 0), (101.25, 7, 0)]),
    ])
    dialog = DxfProfileMappingDialog(data, ("N", "P3"), [path])
    try:
        expected = [(("N", "P1"), 100.), (("N", "P1"), 101.),
                    (("N", "P3"), 108.), (("N", "P3"), 109.)]
        assert [(target.currentData(), start.value()) for target, start in dialog.controls] == expected
        target, origin = dialog.controls[1]
        target.setCurrentIndex(target.findData(("N", "P3")))
        target.setCurrentIndex(target.findData(("N", "P1")))
        assert origin.value() == 101.
        dialog.apply.click()
        assert dialog.result() == QDialog.Accepted, dialog.status.text()
        assets = {a["asset_id"]: a for a in dialog.updated_inputs["networks"][0]["assets"]}
        for key, station, height in (("P1", 101., 7.), ("P3", 109., 8.)):
            assert evaluate_profile(assets[key], station)[0] == pytest.approx(height)
            assert len(assets[key]["profile_source_file"]["curves"]) == 2
    finally:
        dialog.close()


def test_shorter_ordered_axis_preserves_length_and_requires_gap_review(ui, tmp_path):
    data = pipe_route()
    path = dxf(tmp_path / "中段轴线待补.dxf", [
        ("轴线", [(240, 8, 0), (242, 9, 0)]),
        ("轴线", [(30, 4, 0), (32, 5, 0)]),
        ("轴线", [(80, 6, 0), (81.5, 7, 0)]),
    ])
    dialog = DxfProfileMappingDialog(data, ("N", "P2"), [path])
    try:
        assert [(target.currentData(), start.value()) for target, start in dialog.controls] == [
            (("N", "P1"), 100.), (("N", "P2"), 104.), (("N", "P3"), 108.),
        ]
        assert not dialog.apply.isEnabled()
        dialog.keep_covered.setChecked(True)
        dialog.apply.click()
        assert dialog.result() == QDialog.Accepted, dialog.status.text()
        pieces = [a for a in dialog.updated_inputs["networks"][0]["assets"]
                  if a.get("section_scheme_root_asset_id") == "P2"]
        assert [(p["station_start"], p["station_end"], p["pipe_profile_choice"]) for p in pieces] == [
            (104., 105.5, "quantity_dxf"), (105.5, 106., "pending_gap"),
        ]
        assert evaluate_profile(pieces[0], 105.5)[0] == pytest.approx(7.)
    finally:
        dialog.close()


@pytest.mark.parametrize("second_left_x", [40., 41.])
def test_overlapping_rows_can_be_assigned_manually(ui, tmp_path, second_left_x):
    data = pipe_route()
    path = dxf(tmp_path / "重叠轴线.dxf", [
        ("候选1", [(40, 5, 0), (42, 6, 0)]),
        ("候选2", [(second_left_x + 2, 8, 0), (second_left_x, 7, 0)]),
    ])
    dialog = DxfProfileMappingDialog(data, ("N", "P1"), [path])
    try:
        assert all(c[0].currentData() is None for c in dialog.controls)
        assert not dialog.apply.isEnabled()
        row = next(i for i, curve in enumerate(dialog.curves) if curve["layer"] == "候选2")
        target, origin = dialog.controls[row]
        target.setCurrentIndex(target.findData(("N", "P2")))
        origin.setValue(104.)
        dialog.apply.click()
        assert dialog.result() == QDialog.Accepted, dialog.status.text()
        selected = next(a for a in dialog.updated_inputs["networks"][0]["assets"] if a["asset_id"] == "P2")
        assert evaluate_profile(selected, 105.)[0] == pytest.approx(7.5)
        assert selected["profile_source_file"]["layer"] == "候选2"
    finally:
        dialog.close()
