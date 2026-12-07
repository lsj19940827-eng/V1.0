"""The normal profile editor adopts source units and local station origins."""
from copy import deepcopy
import math

import ezdxf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QLabel

from test_section_workbench_ui import ui, inputs, profile_controls, import_profile_file, confirm_profile
from 土石方计算.services.design_profiles import evaluate_profile


def write_profile(path, points, units=6):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = units
    doc.modelspace().add_lwpolyline(points, format="xyb")
    doc.saveas(path)


def test_local_metre_axis_with_inch_header_maps_and_retains_true_arc(ui, tmp_path, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    asset = panel._all_assets()[0][1]
    original = deepcopy(asset["design_profile"])
    source = tmp_path / "local-axis.dxf"
    write_profile(source, [(0., 0., math.tan(math.pi / 24)),
                           (10., 20. - math.sqrt(300.), 0.)], units=1)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(source), ""))
    def interact(dialog):
        table, _, load, confirm = profile_controls(dialog)
        assert dialog.findChild(QComboBox, "profileImportUnits").currentData() == "m"
        import_profile_file(load)
        units = dialog.findChild(QComboBox, "profileImportUnits")
        assert units.currentData() == "in"
        units.setCurrentIndex(units.findData("m"))
        assert float(table.item(0, 0).text()) == 100.
        status = dialog.findChild(QLabel, "profileImportStatus").text()
        assert "英寸" in status and "米 (m)" in status and "100m" in status
        confirm_profile(confirm)
        return dialog.result()
    monkeypatch.setattr(QDialog, "exec", interact)
    panel.import_profile()
    assert asset["design_profile"]["elements"][0]["kind"] == "arc"
    assert evaluate_profile(asset, 105.)[0] == pytest.approx(20. - math.sqrt(375.))
    assert asset["original_design_profile"] == original
    assert asset["profile_source_file"]["coordinate_units"] == "m"
    assert asset["profile_source_file"]["station_mapping"]["station_offset_m"] == 100.
    assert not warnings


@pytest.mark.parametrize("header,code,scale", [(1, "in", .0254), (4, "mm", .001)])
def test_dxf_header_converts_to_metres_before_station_matching(ui, tmp_path, monkeypatch, header, code, scale):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    source = tmp_path / "inch-axis.dxf"
    write_profile(source, [(100. / scale, 8. / scale, 0.), (110. / scale, 8. / scale, 0.)], units=header)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(source), ""))
    def interact(dialog):
        table, _, load, confirm = profile_controls(dialog)
        units = dialog.findChild(QComboBox, "profileImportUnits")
        import_profile_file(load)
        assert units.currentData() == code
        assert float(table.item(0, 0).text()) == pytest.approx(100.)
        assert float(table.item(0, 1).text()) == pytest.approx(8.)
        confirm_profile(confirm)
        return dialog.result()
    monkeypatch.setattr(QDialog, "exec", interact)
    panel.import_profile()
    asset = panel._all_assets()[0][1]
    assert evaluate_profile(asset, 105.)[0] == pytest.approx(8.)
    assert asset["profile_source_file"]["coordinate_units"] == code
    assert not warnings


def test_shared_profile_end_rounding_reaches_selected_segment_end(ui, tmp_path, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    source = tmp_path / "rounded-axis.dxf"
    write_profile(source, [(0., 8., 0.), (9.9996, 8., 0.)])
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(source), ""))
    def interact(dialog):
        _, _, load, confirm = profile_controls(dialog)
        import_profile_file(load)
        confirm_profile(confirm)
        return dialog.result()
    monkeypatch.setattr(QDialog, "exec", interact)
    panel.import_profile()
    asset = panel._all_assets()[0][1]
    assert asset["design_profile"]["station_end"] == 110.
    assert evaluate_profile(asset, 110.)[0] == 8.
    assert not warnings


@pytest.mark.parametrize("scope", ["covered_route", "current"])
def test_full_axis_can_apply_to_three_same_route_parts_and_two_bores(ui, tmp_path, monkeypatch, scope):
    from test_quantity_workflow_profiles import split_route_fixture
    from 土石方计算.services.design_profiles import normalize_design_profile
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = split_route_fixture()
    panel._inputs.update(pits=[], diagnostics=[])
    template = inputs(pipe=True)["networks"][0]["assets"][0]
    for network in panel._inputs["networks"]:
        for asset in network["assets"]:
            asset.update(section=deepcopy(template["section"]), construction=deepcopy(template["construction"]),
                         name=asset["asset_id"], workbench_geometry=True)
            asset["design_profile"] = normalize_design_profile([
                {"station": asset["station_start"], "elevation": 8.},
                {"station": asset["station_end"], "elevation": 8.}], reference="pipe_axis")
    panel._refresh_assets()
    before = deepcopy(panel._inputs)
    source = tmp_path / "full-axis.dxf"
    write_profile(source, [(0., 300., 0.), (100., 310., 0.)], units=6)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(source), ""))
    def interact(dialog):
        _, _, load, confirm = profile_controls(dialog)
        import_profile_file(load)
        application = dialog.findChild(QComboBox, "profileImportScope")
        assert application.currentData() == "covered_route" and "3段" in application.currentText()
        application.setCurrentIndex(application.findData(scope))
        assert dialog.findChild(QDoubleSpinBox, "profileImportStationOrigin").value() == 1000.
        confirm_profile(confirm)
        return dialog.result()
    monkeypatch.setattr(QDialog, "exec", interact)
    panel.import_profile()
    actual = panel._inputs
    assert evaluate_profile(actual["networks"][0]["assets"][0], 1000.)[0] == 300.
    if scope == "covered_route":
        assert evaluate_profile(actual["networks"][1]["assets"][0], 1040.)[0] == 304.
        assert evaluate_profile(actual["networks"][2]["assets"][0], 1100.)[0] == 310.
        assert all("trenchless_route_profile" in row for row in actual["excluded"][:2])
    else:
        assert actual["networks"][1]["assets"][0]["design_profile"] == before["networks"][1]["assets"][0]["design_profile"]
        assert actual["excluded"] == before["excluded"]
    assert actual["networks"][-1]["assets"][0]["design_profile"] == before["networks"][-1]["assets"][0]["design_profile"]
    assert actual["excluded"][-1] == before["excluded"][-1]
    assert not warnings


def test_local_excess_tail_uses_visible_origin_and_clips_without_stretching(ui, tmp_path, monkeypatch):
    app, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    source = tmp_path / "longer-local-axis.dxf"
    write_profile(source, [(0., 8., 0.), (10.035, 9., 0.)], units=6)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(source), ""))
    def interact(dialog):
        _, _, load, confirm = profile_controls(dialog)
        import_profile_file(load)
        origin = dialog.findChild(QDoubleSpinBox, "profileImportStationOrigin")
        assert origin.value() == 100.
        confirm_profile(confirm)
        return dialog.result()
    monkeypatch.setattr(QDialog, "exec", interact)
    panel.import_profile()
    asset = panel._all_assets()[0][1]
    assert asset["design_profile"]["station_start"] == 100.
    assert asset["design_profile"]["station_end"] == 110.
    assert asset["design_profile"]["elements"][0]["slope"] == pytest.approx(1. / 10.035)
    assert evaluate_profile(asset, 110.)[0] == pytest.approx(8. + 10. / 10.035)
    assert not warnings


def test_generic_profile_import_can_align_the_end_without_an_origin_entry(ui, tmp_path, monkeypatch):
    _, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    source = tmp_path / "displaced-axis.dxf"
    write_profile(source, [(7., 8., 0.), (17.2, 9., 0.)], units=6)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(source), ""))

    def interact(dialog):
        table, _, load, confirm = profile_controls(dialog)
        mapping = dialog.findChild(QComboBox, "profileImportAlignment")
        mapping.setCurrentIndex(mapping.findData("align_end"))
        import_profile_file(load)
        assert float(table.item(0, 0).text()) == 100.
        confirm_profile(confirm)
        return dialog.result()

    monkeypatch.setattr(QDialog, "exec", interact)
    panel.import_profile()
    _, asset = panel.selected_asset()
    assert evaluate_profile(asset, 110.)[0] == pytest.approx(9.)
    assert not warnings


def test_generic_editor_also_limits_siphon_file_import_to_dxf(ui, tmp_path, monkeypatch):
    _, create, _, warnings = ui
    panel = create()
    panel._inputs = inputs(pipe=True)
    asset = panel._inputs["networks"][0]["assets"][0]
    asset.update(kind="siphon", section_type="circular_siphon")
    panel._refresh_assets()
    path = tmp_path / "profile.csv"

    def select_file(_parent, _title, _directory, file_filter):
        assert file_filter == "DXF (*.dxf)"
        return str(path), file_filter

    monkeypatch.setattr(QFileDialog, "getOpenFileName", select_file)

    def interact(dialog):
        table, _, load, _ = profile_controls(dialog)
        rows = table.rowCount()
        assert load.text() == "导入 DXF"
        assert "请选择 DXF 纵断面轴线文件" in import_profile_file(load)
        assert table.rowCount() == rows
        return QDialog.Rejected

    monkeypatch.setattr(QDialog, "exec", interact)
    panel.import_profile()


def test_reread_replaced_dxf_uses_new_units_and_verifies_file_off_ui_thread(ui, tmp_path, monkeypatch):
    import threading
    from 土石方计算.io import independent_terrain
    panel = ui[1]()
    panel._inputs = inputs(pipe=True)
    panel._refresh_assets()
    source = tmp_path / "复测纵线.dxf"
    write_profile(source, [(0, 8, 0), (10, 9, 0)], units=6)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(source), ""))
    verifier_threads = []
    original_hash = independent_terrain.file_sha256
    def record_hash(path, cancelled=None):
        verifier_threads.append(threading.get_ident())
        return original_hash(path, cancelled=cancelled)
    def interact(dialog):
        _, _, load, confirm = profile_controls(dialog)
        import_profile_file(load)
        write_profile(source, [(0, 8000, 0), (10000, 9000, 0)], units=4)
        import_profile_file(load)
        assert dialog.findChild(QComboBox, "profileImportUnits").currentData() == "mm"
        monkeypatch.setattr(independent_terrain, "file_sha256", record_hash)
        confirm_profile(confirm)
        return dialog.result()
    monkeypatch.setattr(QDialog, "exec", interact)
    panel.import_profile()
    _, asset = panel.selected_asset()
    assert asset["profile_source_file"]["coordinate_units"] == "mm"
    assert evaluate_profile(asset, 105.)[0] == pytest.approx(8.5)
    assert len(verifier_threads) == 1 and verifier_threads[0] != threading.get_ident()


def test_profile_control_table_preserves_submillimetre_station_behind_route_label(ui, monkeypatch):
    from 土石方计算.services.design_profiles import normalize_design_profile
    panel = ui[1]()
    panel._inputs = inputs(pipe=True)
    route = panel._inputs["networks"][0]
    route["station_prefix"] = "支"
    asset = route["assets"][0]
    asset["design_profile"] = normalize_design_profile(
        [{"station": 100., "elevation": 8.}, {"station": 104.123456, "elevation": 8.2},
         {"station": 110., "elevation": 8.}], reference="pipe_axis")
    panel._refresh_assets()
    def interact(dialog):
        table, _, _, confirm = profile_controls(dialog)
        assert table.item(1, 0).text() == "支0+104.123"
        assert dialog.findChild(QDoubleSpinBox, "profileImportStationOrigin").text() == "支0+100.000"
        table.item(1, 1).setText("8.3")
        confirm_profile(confirm)
        return dialog.result()
    monkeypatch.setattr(QDialog, "exec", interact)
    panel.import_profile()
    assert asset["design_profile"]["elements"][0]["station_end"] == 104.123456
    assert evaluate_profile(asset, 104.123456)[0] == pytest.approx(8.3)
