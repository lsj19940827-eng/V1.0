import os
from copy import deepcopy

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app_渠系计算前端.earthwork.aqueduct_body_dialog import AqueductBodyDialog
from tests.test_aqueduct_parametric_workbench import adopted, flat_ground, measured_route
from 土石方计算.services.aqueduct_body import AqueductBodySpan, body_outer_length
from 土石方计算.services.aqueduct_body_copy import copy_body_targets, preview_body_copy
from 土石方计算.services.aqueduct_body_supports import body_support_stations
from 土石方计算.services.aqueduct_body_takeoff import body_structure, preview_body_range, body_waterstop_rule
from 土石方计算.services.aqueduct_components import quantity_rule_items
from 土石方计算.services.workbench_calculator import calculate_workbench, query_workbench_section
from 土石方计算.services.workbench_identity import result_contract_is_current


def test_rectangle_solid_and_expansion_joint_developed_length():
    parameters = dict(B=2., Straight=1.5, Wall=.2, BottomT=.3, InnerChamfer=.1,
                      TopBeamOn=0, EndOn=0, HaunchL=0., TieN=0)
    span = AqueductBodySpan("RECT", 12., parameters)
    expected = 2.4*1.8 - 2.*1.5 + .1**2
    assert span.standard_area_m2 == pytest.approx(expected)
    assert span.cut(6.)["shell"].area == pytest.approx(expected)
    assert span.interval_quantities(0., 12.)["total_m3"] == pytest.approx(expected*11.98)
    assert body_outer_length("RECT", parameters) == pytest.approx(2*1.8+2.4)


def test_insets_joint_count_supports_and_edit_reopen():
    app = QApplication.instance() or QApplication([])
    source = adopted()
    source.update(section_type="aqueduct_rectangular", station_end=306.)
    source["section"] = {"inner_width": 2., "inner_height": 1.6}
    source["profile_points"] = [{"station": 100., "elevation": 100.}, {"station": 306., "elevation": 99.8}]
    editor = AqueductBodyDialog(source)
    assert editor.template_choice.findData("SZ1") < 0
    assert editor.template_choice.currentData() == "RECT"
    assert editor.slope_button.isHidden()
    assert "纵断高程差" in editor.hydro_edits["slope_inv"].toolTip()
    assert float(editor.hydro_edits["slope_inv"].text()) == pytest.approx(1030.)
    editor.inset_check.setChecked(True)
    editor.inlet_inset.setText("4")
    editor.outlet_inset.setText("4")
    editor.spans_edit.setText("8 + 13 * 14 + 8")
    editor.refresh()
    assert not editor.swap_button.isHidden() and "14 跨" in editor.span_source.text()
    editor.swap_button.click()
    editor.grade_edit.setText("C40F150W6")
    saved = editor.validated_asset()
    assert len(editor._result["spans"]) == 15
    assert body_support_stations(saved, include_ends=True) == [104., *[112.+14*i for i in range(14)], 302.]
    assert body_waterstop_rule(saved)["count"] == 14
    # A joint on a measuring slice boundary is owned by exactly one slice.
    first, rest = {**saved, "station_end": 126.}, {**saved, "station_start": 126.}
    assert body_waterstop_rule(first)["count"]+body_waterstop_rule(rest)["count"] == 14
    editor.show()
    app.processEvents()
    QTest.mouseClick(editor.navigator, Qt.LeftButton, pos=QPoint(editor.navigator.width()-2, 10))
    assert editor.table.currentRow() == 14
    reopened = AqueductBodyDialog(saved)
    assert not reopened.is_slice and reopened.inset_check.isChecked()
    assert reopened.grade_edit.text() == "C40F150W6"
    assert reopened._result["total_m3"] == pytest.approx(editor._result["total_m3"])
    target = deepcopy(source)
    target.update(asset_id="rect-target", station_end=130.)
    inputs = {"networks": [{"route_id": "route", "assets": [saved, target]}]}
    candidate, = copy_body_targets(inputs, saved, source_route_id="route")
    copied = preview_body_copy(saved, candidate)
    assert copied.config["template_id"] == "RECT" and copied.config["material_grade"] == "C40F150W6"
    assert copied.spans == (15., 15.) and copied.config["station_start"] == 100.
    editor.apply_button.click()
    assert editor.asset == saved
    reopened.close()


def test_inset_workbench_integrates_adopted_range_and_counts_waterstop_once():
    source = adopted()
    source.update(section_type="aqueduct_rectangular")
    source["section"]["aqueduct_body"].update(template_id="RECT", spans=[11., 11.],
        station_start=104., station_end=126., inlet_inset_m=4., outlet_inset_m=4.,
        material_grade="C40W6", waterstop={"enabled": True, "material": "紫铜", "length_per_joint_m": 4.5})
    route = measured_route(100., 130.)
    inputs = {"networks": [{"network_id": "渠", "alignment": route, "assets": [source]}]}
    ground = flat_ground()
    _, payload = calculate_workbench(ground, inputs, accuracy={"profile_step": 10.})
    schedule = payload["aqueduct_body_spans"]
    assert [(row["span_start"], row["span_end"]) for row in schedule] == [(104., 115.), (115., 126.)]
    assert all(row["inner_radius_m"] is None and row["inner_width_m"] == 2. for row in schedule)
    assert payload["all_concrete_volume"] == pytest.approx(preview_body_range(source)["total_m3"])
    assert query_workbench_section(ground, inputs, source["asset_id"], 102.)["material_areas"]["concrete"] == 0.
    stop, = [item for item in payload["quantity_items"] if item.get("scope_category") == "joint_waterstop"]
    assert stop["quantity"] == 4.5 and stop["material"] == "紫铜"
    assert all(item["grade"] == "C40W6" for item in payload["quantity_items"] if item["material"] == "concrete")
    assert quantity_rule_items(source)[0]["quantity"] == 4.5
    assert result_contract_is_current(payload)
    assert not result_contract_is_current({**payload, "aqueduct_body_spans": []})


def test_waterstops_use_each_routes_original_chainage_and_reject_manual_duplicates():
    source = adopted()
    source["section"]["aqueduct_body"]["waterstop"] = dict(enabled=True, material="紫铜", length_per_joint_m=6.)
    route = measured_route(100., 130.)
    inputs = {"networks": [{"network_id": rid, "alignment": route, "assets": [deepcopy(source)]}
                           for rid in ("甲渠", "乙渠")]}
    _, result = calculate_workbench(flat_ground(), inputs, accuracy={"profile_step": 10.})
    items = [item for item in result["quantity_items"] if item.get("scope_category") == "joint_waterstop"]
    assert sorted((item["route_id"], item["station_start"], item["quantity"]) for item in items) == [
        ("乙渠", 115., 6.), ("甲渠", 115., 6.)]
    source["section"]["quantity_rules"] = [dict(id="manual_stop", scope_category="joint_waterstop",
                                                name="手填止水带", material="橡胶", quantity=6., unit="m")]
    with pytest.raises(ValueError, match="手工接缝止水"):
        quantity_rule_items(source)


@pytest.mark.parametrize("start,end", [(100., 104.), (126., 130.)])
def test_transition_only_slice_reopens_as_current_with_empty_span_schedule(start, end):
    source = adopted()
    source.update(station_start=start, station_end=end)
    source["section"]["aqueduct_body"].update(station_start=104., station_end=126., spans=[11., 11.],
                                               inlet_inset_m=4., outlet_inset_m=4.)
    route = measured_route(start, end)
    _, payload = calculate_workbench(flat_ground(), {"networks": [
        {"network_id": "渠", "alignment": route, "assets": [source]}]}, accuracy={"profile_step": 3.})
    assert payload["all_concrete_volume"] == 0 and payload["aqueduct_body_spans"] == []
    assert result_contract_is_current(payload)
    assert not result_contract_is_current({**payload, "aqueduct_body_policy": None})
    assert not result_contract_is_current({k:v for k,v in payload.items() if k != "aqueduct_body_spans"})


def test_rectangle_joint_bounds_use_half_net_width_and_full_net_height():
    source = adopted()
    source["section_type"] = "aqueduct_rectangular"
    source["section"]["aqueduct_body"].update(template_id="RECT", overrides={
        "B": 3.6, "R": .73, "Straight": 2.15, "EndOn": 0, "HaunchT": 0})
    body_asset = deepcopy(source)
    body_asset["section"]["component_specs"] = []
    geometry = body_structure(source, body_asset, 115., "right", 1073., 48)
    assert geometry["outer"].is_empty
    assert geometry["aqueduct_joint_bounds"] == pytest.approx((-1.8, 1073., 1.8, 1075.15))
