"""Shape-specific construction inputs stay editable without replacing hydraulic sizes."""
from copy import deepcopy
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QTableWidgetItem

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog, QuantityRuleDialog


@pytest.fixture
def dialog_ui(monkeypatch):
    app = QApplication.instance() or QApplication([])
    warnings = []
    from qfluentwidgets import InfoBar
    monkeypatch.setattr(InfoBar, "warning", lambda title, content, **kwargs: warnings.append(content))
    yield app, warnings
    app.processEvents()


def asset(section_type):
    return {
        "asset_id": "source_A", "name": "实际区段", "kind": "open_channel",
        "section_type": section_type, "station_start": 100., "station_end": 140.,
        "section": {"inner_width": 2.3, "inner_height": 1.8, "inner_radius": 1.3,
                    "inner_diameter": 2.6, "bottom_width": 1.1, "inner_side_slope": 1.25,
                    "u_arc_angle_degrees": 180., "u_side_angle_degrees": 0.,
                    "wall_height": .5, "arch_angle_degrees": 180., "horseshoe_type": 2,
                    "wall_thickness_left": .22, "wall_thickness_right": .26, "base_thickness": .3,
                    "lining_thickness": .25, "shotcrete_thickness": .08},
        "construction": {"working_space_left": .4, "working_space_right": .5,
                         "bedding_thickness": .1, "bedding_extension": .1,
                         "excavation_slope_left": 1., "excavation_slope_right": 1.2,
                         "excavation_clearance": .1, "excavation_base_mode": "flat",
                         "bank_top_width_left": .6, "bank_top_width_right": .8,
                         "bank_slope_left": 1.5, "bank_slope_right": 1.5, "target_mode": "union_terrain"},
        "original_fields": {"hydraulic_identity": "current_waterline_20261016"},
        "parameter_sources": {"section.inner_height": "当前水面线实际结构高度"}}


@pytest.mark.parametrize("section_type", ["u_channel", "trapezoidal_channel"])
def test_crest_excavation_controls_edit_and_reopen_without_bottom_trench_controls(dialog_ui, section_type):
    app, warnings = dialog_ui
    source = asset(section_type)
    dialog = AssetParameterDialog(source)
    try:
        assert "construction.working_space_left" not in dialog.fields
        assert "construction.excavation_base_mode" not in dialog.combos
        assert "渠顶高程" in dialog.fields["construction.bank_top_width_left"].toolTip()
        dialog.fields["construction.bank_top_width_left"].setText("1.15")
        dialog.fields["construction.excavation_clearance"].setText("0.12")
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, warnings
        assert dialog.asset["construction"]["bank_top_width_left"] == 1.15
        assert dialog.asset["construction"]["excavation_clearance"] == .12
        assert dialog.asset["section"]["inner_height"] == source["section"]["inner_height"]
        assert dialog.asset["original_fields"] == source["original_fields"]
        assert dialog.asset["parameter_sources"]["section.inner_height"] == source["parameter_sources"]["section.inner_height"]
        reopened = AssetParameterDialog(json.loads(json.dumps(dialog.asset)))
        try:
            assert reopened.fields["construction.bank_top_width_left"].text() == "1.15"
            assert reopened.fields["construction.excavation_clearance"].text() == "0.12"
        finally:
            reopened.close()
    finally:
        dialog.close(); app.processEvents()


def test_rectangular_channel_preserves_bottom_working_space_controls(dialog_ui):
    dialog = AssetParameterDialog(asset("rectangular_channel"))
    try:
        assert dialog.fields["construction.working_space_left"].text() == "0.4"
        assert dialog.combos["construction.excavation_base_mode"].currentData() == "flat"
        assert "construction.excavation_clearance" not in dialog.fields
    finally:
        dialog.close()


@pytest.mark.parametrize("section_type,shape_fields", [
    ("arch_tunnel", {"inner_width", "inner_height", "wall_height", "arch_angle_degrees"}),
    ("circular_tunnel", {"inner_diameter"}),
    ("flat_bottom_tunnel", {"inner_diameter", "bottom_width"}),
    ("horseshoe_tunnel", {"inner_radius"}),
])
def test_tunnel_lining_shotcrete_and_overbreak_roundtrip_with_correct_hydraulic_shape(dialog_ui, section_type, shape_fields):
    _, warnings = dialog_ui
    source = asset(section_type); source["kind"] = "tunnel"
    dialog = AssetParameterDialog(source)
    try:
        for key in shape_fields:
            assert "section."+key in dialog.fields
        assert "construction.working_space_left" not in dialog.fields
        assert "construction.target_mode" not in dialog.combos
        if section_type == "horseshoe_tunnel":
            assert dialog.combos["section.horseshoe_type"].currentData() == 2
        dialog.fields["section.lining_thickness"].setText("0.35")
        dialog.fields["section.shotcrete_thickness"].setText("0.12")
        dialog.fields["construction.excavation_clearance"].setText("0.18")
        dialog.text_fields["section.shotcrete_grade"].setText("C25")
        dialog.text_fields["construction.overbreak_material"].setText("混凝土")
        dialog.text_fields["construction.overbreak_grade"].setText("C20")
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, warnings
        assert dialog.asset["section"]["lining_thickness"] == .35
        assert dialog.asset["section"]["shotcrete_thickness"] == .12
        assert dialog.asset["construction"]["excavation_clearance"] == .18
        assert dialog.asset["section"]["shotcrete_grade"] == "C25"
        assert dialog.asset["construction"]["overbreak_material"] == "混凝土"
        assert dialog.asset["construction"]["overbreak_grade"] == "C20"
        for key in shape_fields:
            assert dialog.asset["section"][key] == source["section"][key]
    finally:
        dialog.close()


@pytest.mark.parametrize("section_type", ["aqueduct_u", "aqueduct_rectangular"])
def test_aqueduct_discrete_components_keep_identity_and_actual_coordinates(dialog_ui, section_type):
    _, warnings = dialog_ui
    source = asset(section_type); source["kind"] = "aqueduct"
    component = {"component_id": "foundation_A", "name": "一号基础", "material": "concrete", "grade": "C25",
                 "station_start": 110., "station_end": 114., "offset": -.5, "width": 3.2,
                 "bottom_elevation": 94., "top_elevation": 96., "excavate": True,
                 "source_identity": {"drawing_handle": "A12"}}
    source["section"]["discrete_components"] = [deepcopy(component)]
    dialog = AssetParameterDialog(source)
    try:
        assert "section.roof_thickness" not in dialog.fields
        assert "construction.bedding_thickness" in dialog.fields
        assert "construction.working_space_front" in dialog.fields
        assert "construction.excavation_slope_back" in dialog.fields
        dialog.fields["construction.working_space_front"].setText("0.65")
        dialog.fields["construction.excavation_slope_back"].setText("1.25")
        dialog.discrete_table.setItem(0, 6, QTableWidgetItem("3.6"))
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, warnings
        actual = dialog.asset["section"]["discrete_components"][0]
        assert dialog.asset["construction"]["working_space_front"] == .65
        assert dialog.asset["construction"]["excavation_slope_back"] == 1.25
        assert actual["width"] == 3.6
        for key in set(component)-{"width"}:
            assert actual[key] == component[key]
        reopened = AssetParameterDialog(json.loads(json.dumps(dialog.asset)))
        try:
            assert reopened.discrete_table.item(0, 6).text() == "3.6"
            assert reopened.discrete_table.item(0, 10).text() == "foundation_A"
            assert reopened.discrete_table.cellWidget(0, 9).isChecked()
        finally:
            reopened.close()
    finally:
        dialog.close()


def test_quantity_rule_form_builds_repeat_length_without_json_entry(dialog_ui):
    _, warnings = dialog_ui
    rule = {"id": "waterstop", "name": "橡胶止水", "material": "rubber", "unit": "m",
            "station_start": 100., "station_end": 140., "length_m": 4.2, "count": 9,
            "source_identity": {"drawing_handle": "B19"}}
    editor = QuantityRuleDialog(rule)
    try:
        editor.fields["length_m"].setText("4.5")
        editor.accept()
        assert editor.result() == QDialog.Accepted, warnings
        assert editor.rule == {**rule, "length_m": 4.5}
        source = asset("aqueduct_u"); source["section"]["quantity_rules"] = [editor.rule]
        dialog = AssetParameterDialog(source)
        try:
            assert dialog.quantity_rules_table.item(0, 0).text() == "橡胶止水"
            assert dialog.quantity_rules_table.item(0, 3).text() == "9"
            dialog.accept()
            assert dialog.result() == QDialog.Accepted, warnings
            assert dialog.asset["section"]["quantity_rules"] == [editor.rule]
        finally:
            dialog.close()
    finally:
        editor.close()


def test_supplementary_unit_labels_preserve_rule_data(dialog_ui):
    source = asset("aqueduct_u")
    source["section"]["quantity_rules"] = [
        dict(id=unit, name=name, material="材料", unit=unit, quantity=1.)
        for unit, name in (("count", "支座"), ("m2", "土工布"), ("m3", "混凝土"))
    ]
    dialog = AssetParameterDialog(source)
    try:
        assert [dialog.quantity_rules_table.item(i, 2).text() for i in range(3)] == ["件", "m²", "m³"]
        assert dialog.quantity_rules() == source["section"]["quantity_rules"]
    finally:
        dialog.close()


def test_empty_supplementary_scopes_never_create_example_quantities(dialog_ui):
    _, warnings = dialog_ui
    dialog = AssetParameterDialog(asset("aqueduct_u"))
    try:
        assert dialog.discrete_table.rowCount() == 0
        assert dialog.quantity_rules_table.rowCount() == 0
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, warnings
        assert dialog.asset["section"]["discrete_components"] == []
        assert dialog.asset["section"]["quantity_rules"] == []
    finally:
        dialog.close()


def test_negative_tunnel_overbreak_is_rejected_before_save(dialog_ui):
    _, warnings = dialog_ui
    dialog = AssetParameterDialog(asset("circular_tunnel"))
    try:
        dialog.fields["construction.excavation_clearance"].setText("-0.2")
        dialog.accept()
        assert dialog.result() != QDialog.Accepted
        assert warnings and "非负数" in warnings[-1]
    finally:
        dialog.close()


def test_quantity_scope_requires_explicit_classification_or_not_applicable_choice(dialog_ui):
    _, warnings = dialog_ui
    source = asset("aqueduct_u")
    dialog = AssetParameterDialog(source)
    try:
        assert not any(check.isChecked() for check in dialog.not_applicable_scope.values())
        dialog.not_applicable_scope["tie_rod"].setChecked(True)
        dialog.not_applicable_scope["joint_waterstop"].setChecked(True)
        dialog.accept()
        assert dialog.result() == QDialog.Accepted, warnings
        assert set(dialog.asset["section"]["quantity_scope_not_applicable"]) == {"tie_rod", "joint_waterstop"}
        reopened = AssetParameterDialog(json.loads(json.dumps(dialog.asset)))
        try:
            assert reopened.not_applicable_scope["tie_rod"].isChecked()
            assert not reopened.not_applicable_scope["foundation"].isChecked()
        finally:
            reopened.close()
    finally:
        dialog.close()


def test_rule_scope_category_uses_normal_dropdown_and_preserves_user_choice(dialog_ui):
    _, warnings = dialog_ui
    editor = QuantityRuleDialog({"id":"drainage_A", "name":"排水孔", "material":"drainage", "unit":"count", "count":8}, kind="tunnel")
    try:
        assert editor.scope_category.currentData() is None
        editor.scope_category.setCurrentIndex(editor.scope_category.findData("drainage"))
        editor.accept()
        assert editor.result() == QDialog.Accepted, warnings
        assert editor.rule["scope_category"] == "drainage"
    finally:
        editor.close()
