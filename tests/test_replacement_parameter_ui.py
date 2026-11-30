"""The pipe replacement inputs follow confirmed construction geometry until overridden."""
import pytest
from PySide6.QtWidgets import QDialog

from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
from app_渠系计算前端.earthwork.replacement_parameters import ReplacementDimension
from test_default_section_schemes import source
from test_special_pipe_materials import group
from test_special_pipe_materials_ui import app
from 土石方计算.services.replacement_geometry import WIDTH, WIDTH_ALIAS, SLOPE


def make_editor(mode, slopes=(.6,.6), confirmed=True):
    value = source()
    pipe = value["networks"][0]["assets"][0]
    for side, slope in zip(("left", "right"), slopes):
        path = "excavation_slope_"+side
        pipe["construction"][path] = slope
        if confirmed:
            pipe.setdefault("parameter_sources", {})["construction."+path] = "用户设定"
    g = group(value)
    page = PipeSpecialSegmentsWidget()
    page.set_context(value, g["route_id"], g["asset_id"])
    page.open_add()
    page._choose_mode(mode)
    page.schemes.setCurrentIndex(page.schemes.findData("tzk_pipe_c"))
    if mode == "station":
        page.edits["start"].setText("5")
        page.edits["end"].setText("15")
    else:
        page.edits[mode].setText("10" if mode == "length" else "20")
    return page


@pytest.mark.parametrize("mode",["station","length","ratio"])
def test_confirmed_replacement_can_be_adjusted_and_returned_to_this_segment(app, mode):
    page = make_editor(mode)
    def adjust(d):
        width, slope = d.replacement_dimensions[WIDTH], d.replacement_dimensions[SLOPE]
        assert width.edit.isReadOnly() and slope.edit.isReadOnly()
        assert "左工作面" in width.basis.text() and "右工作面" in width.basis.text()
        assert float(slope.edit.text()) == .6 and "1:0.6" in slope.basis.text()
        previous = float(width.edit.text())
        fields = d.fields if mode == "station" else d.edits
        extension = fields["construction.pipe_seat.extension"]
        extension.setText(str(float(extension.text())+.1))
        assert float(width.edit.text()) == pytest.approx(previous+.2)
        width.action.click()
        width.edit.setText("3.75")
        d.accept()
        assert d.result() == QDialog.Accepted
    adjust(page._inline_editor)
    assert page._draft()["overrides"][WIDTH] == 3.75
    assert SLOPE not in page._draft()["overrides"]
    def restore(d):
        width = d.replacement_dimensions[WIDTH]
        assert not width.edit.isReadOnly() and float(width.edit.text()) == 3.75
        width.action.click()
        assert width.edit.isReadOnly() and float(width.edit.text()) != 3.75
        d.accept()
        assert d.result() == QDialog.Accepted
    restore(page._inline_editor)
    assert page._draft()["overrides"].get(WIDTH) is None
    assert page._draft()["overrides"].get(WIDTH_ALIAS) is None
    assert page.save(), page.error.text()


@pytest.mark.parametrize("slopes,confirmed,tip",[((.5,1.),True,"右侧"),((.5,.5),False,"核定")])
def test_open_slope_requires_matching_confirmed_inputs(app, slopes, confirmed, tip):
    page = make_editor("station", slopes, confirmed)
    def inspect(d):
        slope = d.replacement_dimensions[SLOPE]
        assert not slope.edit.text()
        assert not slope.edit.isReadOnly()
        assert tip in slope.basis.text()
        for side in ("left", "right"):
            d.fields["construction.excavation_slope_"+side].setText(".75")
        assert float(slope.edit.text()) == .75
        d.reject()
    inspect(page._inline_editor)


def test_compact_editor_shows_impossible_replacement_width_before_adopting(app):
    page = make_editor("station")
    dialog = page._inline_editor
    width = dialog.replacement_dimensions[WIDTH]
    width.action.click()
    width.edit.setText("0.2")
    assert not dialog.save_parameters.isEnabled()
    assert "收坡后底宽" in dialog.message.text()
    dialog.accept()
    assert page._inline_editor is dialog
    width.edit.setText("3.75")
    assert dialog.save_parameters.isEnabled()
    dialog.accept()
    assert page._draft()["overrides"][WIDTH] == 3.75
    page.close()


def test_compact_editor_edits_the_effective_thickness_of_a_saved_replacement(app):
    page = make_editor("station")
    path = "construction.foundation_replacement_thickness"
    legacy = "construction.foundation_replacement.thickness"
    page._draft()["overrides"][legacy] = .9
    page._refresh_parameters()
    dialog = page._inline_editor
    assert float(dialog.fields[path].text()) == .9
    dialog.fields[path].setText("0.7")
    geometry = dialog.view.geometry_model.structure["component_regions"]["foundation_replacement"]["geometry"]
    assert geometry.bounds[3] - geometry.bounds[1] == pytest.approx(.7)
    assert page.save(), page.error.text()
    part = page._inputs["networks"][0]["assets"][1]
    assert part["construction"]["foundation_replacement"]["thickness"] == .7
    page.close()


def test_auto_rounds_for_display_and_preserves_stored_manual_precision(app):
    original = 2.506217781234567
    source_value = {"construction": {"foundation_replacement_width": original}}
    row = ReplacementDimension(WIDTH, source_value)
    row.refresh(original, {"construction":{"working_space_left":.5,"working_space_right":.5}})
    assert float(row.edit.text()) == original and row.changes() == {}
    row.action.click()
    assert row.edit.text() == "2.506218" and "1.506218" in row.basis.text()
    row.action.click()
    assert float(row.edit.text()) == original and row.changes() == {}


def test_box_paddy_explains_walls_and_rectangular_replacement(app):
    asset = {"section": {"inner_width": 2., "wall_thickness_left": .3, "wall_thickness_right": .4},
             "construction": {"working_space_left": .5, "working_space_right": .65,
                              "excavation_slope_left": 1., "excavation_slope_right": 2.}}
    scheme = {"scheme_id": "tzk_box_paddy"}
    width = ReplacementDimension(WIDTH, asset, scheme=scheme)
    width.refresh(3.85, asset)
    assert width.edit.text() == "3.85"
    for detail in ("涵身净宽 2", "左墙厚 0.3", "右墙厚 0.4", "左工作面 0.5", "右工作面 0.65", "各 0.50 m"):
        assert detail in width.basis.text()
    slope = ReplacementDimension(SLOPE, asset, scheme=scheme)
    slope.refresh(0., asset)
    assert slope.edit.text() == "0" and "两侧竖直，上下等宽" in slope.basis.text()
    slope.action.click()
    slope.edit.setText(".15")
    assert slope.changes() == {SLOPE: .15}
    slope.action.click()
    assert slope.edit.text() == "0" and not slope.changes()
    del asset["section"]["wall_thickness_right"]
    width.refresh(None, asset)
    assert "核对右墙厚" in width.basis.text() and not width.edit.isReadOnly()
