"""Check per-object profile choices from the earthwork entry point."""

from copy import deepcopy

import ezdxf
from PySide6.QtWidgets import QComboBox, QFileDialog, QDoubleSpinBox, QLabel

from app_渠系计算前端.earthwork.siphon_profiles_dialog import SiphonProfilesDialog
from test_section_workbench_ui import inputs, ui
from 土石方计算.services.design_profiles import evaluate_profile
from 土石方计算.services.siphon_axis_choices import configure_siphon_axis


def test_mixed_source_import_alignment_and_cover_stay_staged_per_siphon(ui, tmp_path, monkeypatch):
    data = inputs(pipe=True)
    assets = data["networks"][0]["assets"]
    first = assets[0]
    first.update(kind="siphon", name="已有水面线轴线", asset_id="siphon-one")
    first["design_profile"]["reference"] = "common_outer_bottom"
    configure_siphon_axis(first, mode="auto", profile=first["design_profile"],
                          source={"kind": "water_profile"})
    second = deepcopy(first)
    second.update(name="缺少轴线", asset_id="siphon-two")
    second.pop("siphon_axis_input")
    second.pop("design_profile")
    configure_siphon_axis(second, mode="auto")
    assets.append(second)
    original = deepcopy(assets)
    source = tmp_path / "short-profile.DXF"
    drawing = ezdxf.new(units=6)
    drawing.modelspace().add_lwpolyline([(0, 7), (8, 8)])
    drawing.saveas(source)

    def select_file(_parent, _title, _directory, file_filter):
        assert file_filter == "DXF (*.dxf)"
        return [str(source)], file_filter

    monkeypatch.setattr(QFileDialog, "getOpenFileNames", select_file)

    dialog = SiphonProfilesDialog(data)
    try:
        assert dialog.table.rowCount() == 2
        assert "水面线" in dialog.table.item(0, 3).text()
        assert "覆土" in dialog.table.item(1, 5).text()
        assert dialog.import_button.text() == "导入 DXF"
        assert dialog.findChildren(QComboBox) == [dialog.mode]
        assert any("图纸单位自动识别" in label.text() for label in dialog.findChildren(QLabel))
        assert dialog.rows[0][1]["design_profile"]["reference"] == "common_outer_bottom"
        dialog.table.selectRow(1)
        dialog.mode.setCurrentIndex(dialog.mode.findData("exact"))
        dialog.import_button.click()
        assert dialog.import_runner.wait(10000)
        assert dialog.reports[1]["status"] == "mismatch"
        dialog.mode.setCurrentIndex(dialog.mode.findData("align_end"))
        assert dialog.reports[1]["status"] == "aligned"
        assert evaluate_profile(dialog.changed_assets[1], 110.)[0] == 8.
        assert "起端延伸" in dialog.details.text()
        assert dialog.mode.findData("cover_depth") >= 0
        assert not dialog.findChildren(QDoubleSpinBox)
        assert dialog.changed_assets[1]["construction"]["cover_depth"] == original[1]["construction"]["cover_depth"]
        assert dialog.changed_assets[1]["siphon_axis_input"]["source"]["filename"] == source.name
        assert dialog.changed_assets[1]["siphon_axis_input"]["source"]["kind"] == "quantity_dxf"
        assert dialog.changed_assets[1]["design_profile"]["reference"] == "pipe_axis"
        assert set(dialog.changed_assets) == {1}
        saved = deepcopy(dialog.changed_assets)
        for suffix in (".csv", ".json"):
            source = tmp_path / ("unsupported" + suffix)
            dialog.import_button.click()
            assert dialog.import_runner.wait(10000)
            assert "请选择 DXF 纵断面轴线文件" in dialog.details.text()
            assert dialog.changed_assets == saved
        assert assets == original
    finally:
        dialog.close()
