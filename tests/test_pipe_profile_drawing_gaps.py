"""Review actual gaps between independent pressure-pipe DXF entities."""
from copy import deepcopy

import pytest
from PySide6.QtWidgets import QDialog

from app_渠系计算前端.earthwork.pipe_profile_sources import DxfProfileMappingDialog
from test_pipe_profile_sources_ui import dxf
from test_section_workbench_ui import inputs, ui
from 土石方计算.services.design_profiles import evaluate_profile, normalize_design_profile
from 土石方计算.services.pipe_profile_partitions import pending_gap_section


def three_pipe_lines(path, drawing_starts):
    lines = []
    for i, x in enumerate(drawing_starts):
        z = 4. + 2 * i
        points = [(x, z, 0), (x + .5, z - .2, 0), (x + 1.5, z + .3, 0), (x + 2, z, 0)]
        lines.append(("管轴", points[::-1] if i == 1 else points))
    return dxf(path, [lines[2], lines[0], lines[1]])


def two_tunnel_route():
    data = inputs(pipe=True)
    network = data["networks"][0]
    base = network["assets"][0]
    network["assets"] = []
    for i, start in enumerate([100., 104., 108.], 1):
        pipe = dict(deepcopy(base), asset_id=f"P{i}", name=f"管段{i}",
                    station_start=start, station_end=start + 2.)
        network["assets"].append(pipe)
        if i < 3:
            tunnel = dict(asset_id=f"T{i}", name=f"{i}号无压隧洞", kind="tunnel",
                          station_start=start + 2., station_end=start + 4.,
                          design_profile=normalize_design_profile(
                              [(start + 2., 6.1), (start + 4., 6.2)], reference="inner_invert"))
            network["assets"].append(tunnel)
    return data


def test_drawing_blanks_cover_two_existing_tunnels_without_any_tunnel_entity(ui, tmp_path):
    data = two_tunnel_route()
    network = data["networks"][0]
    original = deepcopy(network["assets"])
    # The empty widths on the sheet (3 m, 8 m) differ from the two true 2 m tunnels.
    path = three_pipe_lines(tmp_path / "两处留空.dxf", [10., 15., 25.])
    dialog = DxfProfileMappingDialog(data, ("N", "P1"), [path])
    try:
        assert len(dialog.curves) == 3
        assert [(target.currentData(), start.value()) for target, start in dialog.controls] == [
            (("N", "P1"), 100.), (("N", "P2"), 104.), (("N", "P3"), 108.),
        ]
        assert dialog.drawing_layout.gap_bounds == [(12., 15.), (17., 25.)]
        assert dialog.drawing_layout.gap_rows == [(0, 1), (1, 2)]
        note = dialog.drawing_gaps.text()
        assert "图面留空 2 处" in note
        assert "1号无压隧洞" in note and "K0+102.000 ～ K0+104.000" in note
        assert "2号无压隧洞" in note and "K0+106.000 ～ K0+108.000" in note
        assert "纵断面待补" not in note
        assert dialog.apply.isEnabled(), dialog.status.text()
        dialog.apply.click()
        assert dialog.result() == QDialog.Accepted, dialog.status.text()
        assets = dialog.updated_inputs["networks"][0]["assets"]
        assert assets[1::2] == original[1::2]
        for i, pipe in enumerate(assets[::2]):
            start = 100. + 4 * i
            profile = pipe["design_profile"]
            assert (profile["station_start"], profile["station_end"]) == (start, start + 2.)
            assert evaluate_profile(profile, start + .5)[0] == pytest.approx(3.8 + 2 * i)
            assert evaluate_profile(profile, start + 1.5)[0] == pytest.approx(4.3 + 2 * i)
        assert network["assets"] == original
    finally:
        dialog.close()


def test_unclassified_drawing_blanks_stay_empty_inside_one_pipe(ui, tmp_path):
    data = inputs(pipe=True)
    path = three_pipe_lines(tmp_path / "一条管线的三段设计线.dxf", [50., 54., 58.])
    dialog = DxfProfileMappingDialog(data, ("N", "A"), [path])
    try:
        assert not dialog.apply.isEnabled()
        assert dialog.drawing_layout.gap_bounds == [(52., 54.), (56., 58.)]
        assert dialog.drawing_layout.gap_rows == [(0, 1), (1, 2)]
        note = dialog.drawing_gaps.text()
        assert "图面留空 2 处" in note and "纵断面待补" in note
        assert "K0+102.000 ～ K0+104.000" in note and "K0+106.000 ～ K0+108.000" in note
        assert "隧洞" not in note
        assert dialog.mapped[("N", "A")].gaps == [(102., 104.), (106., 108.)]
        middle = dialog.controls[1][0]
        middle.setCurrentIndex(middle.findData(None))
        assert dialog.drawing_layout.gap_bounds == [(52., 58.)]
        assert "图面留空 1 处" in dialog.drawing_gaps.text()
        middle.setCurrentIndex(middle.findData(("N", "A")))
        assert dialog.drawing_layout.gap_bounds == [(52., 54.), (56., 58.)]
        dialog.keep_covered.setChecked(True)
        dialog.apply.click()
        assert dialog.result() == QDialog.Accepted, dialog.status.text()
        result = dialog.updated_inputs
        assets = result["networks"][0]["assets"]
        assert [(a["station_start"], a["station_end"], a["pipe_profile_choice"]) for a in assets] == [
            (100., 102., "quantity_dxf"), (102., 104., "pending_gap"),
            (104., 106., "quantity_dxf"), (106., 108., "pending_gap"), (108., 110., "quantity_dxf"),
        ]
        for unknown in assets[1::2]:
            assert "design_profile" not in unknown
            assert "profile_points" not in unknown
            assert not unknown["enabled"]
            station = (unknown["station_start"] + unknown["station_end"]) / 2
            assert pending_gap_section(result, "N::A", station, "right")["skip_code"] == "pipe_profile_gap"
    finally:
        dialog.close()


@pytest.mark.parametrize("split_middle", [False, True])
def test_shared_drawing_origin_keeps_partial_coverage_at_true_stations(ui, tmp_path, split_middle):
    data = two_tunnel_route()
    bounds = [(50., 52.), (54.6, 56.), (58., 59.6)]
    if split_middle:
        bounds[1:2] = [(54.6, 55.), (55.4, 56.)]
    path = dxf(tmp_path / "同一基点的局部管轴.dxf",
               [("管轴", [(a, 6., 0), (b, 6., 0)]) for a, b in reversed(bounds)])
    dialog = DxfProfileMappingDialog(data, ("N", "P1"), [path])
    try:
        starts = [start.value() for _, start in dialog.controls]
        assert starts == pytest.approx([a + 50. for a, b in bounds])
        middle = dialog.mapped[("N", "P2")]
        expected_gaps = [(104., 104.6)] + ([(105., 105.4)] if split_middle else [])
        assert len(middle.gaps) == len(expected_gaps)
        for span, expected in zip(middle.gaps, expected_gaps):
            assert span == pytest.approx(expected)
        assert "K0+102.000 ～ K0+104.000　1号无压隧洞" in dialog.drawing_gaps.text()
        assert "K0+104.000 ～ K0+104.600　纵断面待补" in dialog.drawing_gaps.text()
        assert dialog.mapped[("N", "P3")].gaps[0] == pytest.approx((109.6, 110.))
    finally:
        dialog.close()


@pytest.mark.parametrize("downstream, expected", [
    (102., "两侧管段在 K0+102.000 相接"),
    (104., "K0+102.000 ～ K0+104.000　工程对象待核对"),
])
def test_blank_on_sheet_uses_actual_boundaries_of_distinct_assets(ui, tmp_path, downstream, expected):
    data = two_tunnel_route()
    network = data["networks"][0]
    first, _, second, _, _ = network["assets"]
    second.update(station_start=downstream, station_end=downstream+2.)
    network["assets"] = [first, second]
    path = dxf(tmp_path / "两段管轴.dxf", [
        ("管轴", [(10, 8, 0), (12, 8, 0)]),
        ("管轴", [(25, 8, 0), (27, 8, 0)]),
    ])
    dialog = DxfProfileMappingDialog(data, ("N", "P1"), [path])
    try:
        assert dialog.drawing_layout.gap_bounds == [(12., 25.)]
        assert expected in dialog.drawing_gaps.text()
        assert dialog.apply.isEnabled()
    finally:
        dialog.close()
