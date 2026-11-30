"""Required quantity inputs remain discoverable and optional groups retain data."""
from copy import deepcopy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog


@pytest.fixture
def ui(monkeypatch):
    app=QApplication.instance() or QApplication([])
    warnings=[]
    monkeypatch.setattr(QMessageBox,"warning",lambda *args:warnings.append(args[-1]))
    return app,warnings


def channel():
    return {"asset_id":"channel","name":"试验渠段","kind":"open_channel",
        "section_type":"rectangular_channel","station_start":20.,"station_end":80.,
        "section":{"inner_width":2.,"inner_height":1.5,"wall_thickness_left":.2,
            "wall_thickness_right":.25,"base_thickness":.3,"material_grade":"C25"},
        "construction":{"working_space_left":.5,"working_space_right":.6,
            "excavation_slope_left":1.,"excavation_slope_right":1.2,
            "bedding_thickness":.1,"bedding_extension":.1,
            "bank_top_width_left":.5,"bank_top_width_right":.7,
            "bank_slope_left":1.5,"bank_slope_right":1.6},
        "drawing_parameter_sources":{"section.base_thickness":{"template_id":"source_drawing",
            "adopted_value":.3,"source_handles":["F01"],"source_sha256":"a"*64}}}


def dispose(dialog,app):
    dialog.close();dialog.deleteLater();app.processEvents()


def test_quantity_inputs_stay_visible_while_unused_complex_controls_are_collapsed(ui):
    app,_warnings=ui;dialog=AssetParameterDialog(channel());dialog.show();app.processEvents()
    try:
        construction_page=dialog.tabs.currentWidget()
        assert dialog.tabs.tabText(dialog.tabs.currentIndex())=="施工参数"
        assert dialog.structure_type_label.text()=="矩形明渠"
        for key in ("working_space_left","working_space_right","excavation_slope_left",
                    "excavation_slope_right","bank_top_width_left","bank_slope_left",
                    "bedding_thickness","bedding_extension"):
            assert dialog.fields["construction."+key].isVisibleTo(construction_page),key
        assert not dialog.parameter_groups["分级与分层（选填）"].isExpanded()
        assert not dialog.stage_buttons["excavation_stages_left"].isVisibleTo(construction_page)
        assert dialog.scope.currentData()=="asset"
        dialog.parameter_groups["分级与分层（选填）"].toggle.click()
        assert dialog.stage_buttons["excavation_stages_left"].isVisibleTo(construction_page)
    finally:dispose(dialog,app)


def test_existing_optional_design_is_opened_and_survives_collapse_save_reopen(ui):
    app,warnings=ui;source=channel()
    source["construction"]["excavation_stages_left"]=[{"height":2.,"slope":1.,"berm_width":.5}]
    original=deepcopy(source);dialog=AssetParameterDialog(source)
    try:
        group=dialog.parameter_groups["分级与分层（选填）"]
        assert group.isExpanded()
        group.toggle.click()
        dialog.fields["construction.working_space_left"].setText("0.8")
        dialog.accept()
        assert dialog.result()==QDialog.Accepted,warnings
        assert source==original
        assert dialog.asset["construction"]["excavation_stages_left"]==original["construction"]["excavation_stages_left"]
        assert dialog.asset["drawing_parameter_sources"]==original["drawing_parameter_sources"]
        assert dialog.changed_fields["construction.working_space_left"]["after"]==.8
        reopened=AssetParameterDialog(dialog.asset)
        try:
            assert reopened.parameter_groups["分级与分层（选填）"].isExpanded()
            assert reopened.fields["construction.working_space_left"].text()=="0.8"
            assert "F01" in reopened.drawing_material_details.toPlainText()
        finally:dispose(reopened,app)
    finally:dispose(dialog,app)


def test_pipe_optional_dimensions_follow_enable_switch_without_losing_values(ui):
    app,warnings=ui;source=channel()
    source.update(kind="pressure_pipe",section_type="circular_siphon")
    source["section"]={"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"material":"steel"}
    source["construction"].update(pipe_seat={"enabled":False,"support_angle":120.,"height":.6,
        "base_thickness":.15,"bottom_width":1.4,"extension":.1},
        encasement={"enabled":True,"top_thickness":.2,"bottom_thickness":.3,
            "left_thickness":.25,"right_thickness":.25})
    dialog=AssetParameterDialog(source)
    try:
        assert dialog.pipe_optional_details["pipe_seat"].isHidden()
        assert not dialog.pipe_optional_details["encasement"].isHidden()
        seat_switch=dialog.fields["construction.pipe_seat.enabled"]
        seat_switch.click()
        assert not dialog.pipe_optional_details["pipe_seat"].isHidden()
        dialog.fields["construction.pipe_seat.base_thickness"].setText("0.18")
        seat_switch.click()
        dialog.accept()
        assert dialog.result()==QDialog.Accepted,warnings
        assert not dialog.asset["construction"]["pipe_seat"]["enabled"]
        assert dialog.asset["construction"]["pipe_seat"]["base_thickness"]==.18
        assert dialog.asset["construction"]["encasement"]==source["construction"]["encasement"]
    finally:dispose(dialog,app)


@pytest.mark.parametrize("enclosure_key",["encasement","pipe_encasement"])
def test_scheme_support_edits_only_the_selected_enclosure_and_roundtrips_sides(ui,enclosure_key):
    app,warnings=ui
    asset=channel()
    asset.update(kind="pressure_pipe",section_type="circular_siphon")
    asset["section"]={"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"material":"steel"}
    asset["construction"].update({enclosure_key:{"enabled":True,"side_thickness":.35,
        "left_thickness":.2,"top_thickness":.35,"bottom_thickness":.35}})
    original=deepcopy(asset)
    def editor(source):
        return AssetParameterDialog(source,context_title="跨道路铁路 · 混凝土包封",
                                    initial_page="pipe_support",show_scope=False)
    dialog=editor(asset);dialog.show();app.processEvents()
    try:
        assert dialog.tabs.tabText(dialog.tabs.currentIndex())=="管座与包封"
        assert not dialog.combos["construction.installation_mode"].isVisible()
        assert not dialog.application_options.isVisible()
        assert "pipe_seat" not in dialog.pipe_optional_details
        sides=dialog.encasement_sides
        assert sides.split.isChecked() and not sides.fields["side_thickness"].isVisible()
        assert sides.fields["left_thickness"].text()=="0.2" and sides.fields["right_thickness"].text()=="0.35"
        sides.split.click()
        sides.fields["side_thickness"].setText("0.45")
        dialog.accept()
        assert dialog.result()==QDialog.Accepted,warnings
        saved=dialog.asset["construction"][enclosure_key]
        assert saved["side_thickness"]==saved["left_thickness"]==.45
        assert saved.get("right_thickness",.45)==.45
        assert asset==original
        reopened=editor(dialog.asset)
        try:
            assert not reopened.encasement_sides.split.isChecked()
            assert reopened.encasement_sides.fields["side_thickness"].text()=="0.45"
        finally:dispose(reopened,app)
    finally:dispose(dialog,app)
