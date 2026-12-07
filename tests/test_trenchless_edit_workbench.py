"""Adopted excavation dimensions survive workbench and design reloads."""

import json
from math import pi

import pytest
from PySide6.QtTest import QTest

from test_section_workbench_ui import ui, wait_for


def _design(diameter):
    return {"water_profile_panel": {
        "project_settings": {"channel_name": "试验支管"},
        "calculated_nodes": [
            {"structure_type": "定向钻", "name": "陈家咀", "profile_row_id": f"xlsx-row-{index}",
             "station_MC": station, "x": station + 1000., "y": 500., "section_params": {"D": diameter}}
            for index, station in enumerate((0., 20.), 3)
        ],
    }}


def _open_bore(panel):
    row, = panel._section_preparation().rows
    panel._open_section_preparation_item(row.route_id, row.asset_id)
    return panel.section_bore_card


def _type(field, value):
    field.selectAll()
    QTest.keyClicks(field, value)


@pytest.mark.parametrize("spatial", (False, True))
def test_complete_archived_bore_in_place_and_roundtrip_mm_and_station_range(ui, spatial):
    from 土石方计算.services.design_profiles import normalize_design_profile
    from 土石方计算.services.earthwork_scope import trenchless_exclusion, trenchless_excavation_quantities
    from 土石方计算.services.trenchless_edits import replay_trenchless_section_overrides

    _, create, _, warnings = ui
    panel = create()
    record = trenchless_exclusion(dict(asset_id="jack", name="跨渠顶管", construction_method="顶管",
                                        station_start=10., station_end=None), route_id="R")
    if spatial:
        record["original_asset_snapshot"]["trenchless_route_profile"] = normalize_design_profile(
            [(0., 8.), (40., 38.)], reference="pipe_axis")
    source_inputs = {"networks": [], "excluded": [record]}
    panel._inputs = source_inputs
    panel._refresh_assets()
    row, = panel._section_preparation().rows
    panel._open_section_task(row.issues[0])
    card = panel.section_bore_card
    assert panel.section_views.currentWidget() is panel.section_object_summary
    _type(card.nominal_diameter, "800")
    _type(card.station_edits[1], "K0+030")
    assert card.sketch.values == pytest.approx((.8, 1.2))
    length = 25. if spatial else 20.
    length_text = "25.000 m · 设计纵断面空间长度" if spatial else "20.000 m · 平面桩号差"
    assert card.length.text() == length_text
    assert card.volume.text() == f"{pi * .6**2 * length:.3f} m³"
    card.save_button.click()
    saved = json.loads(json.dumps(panel.to_project_dict()))
    reopened = create()
    reopened.from_project_dict(saved)
    card = _open_bore(reopened)
    assert card.nominal_source.text() == "手工补录" and card.nominal_diameter.text() == "800"
    assert card.length.text() == length_text
    result, = trenchless_excavation_quantities(reopened._inputs["excluded"])["trenchless_excavation_rows"]
    assert (result["station_start"], result["station_end"], result["pipe_diameter_m"]) == (10., 30., .8)
    assert result["length_m"] == pytest.approx(length)
    reimported = replay_trenchless_section_overrides(source_inputs, reopened._inputs, same_project=True)
    reapplied, = reimported["excluded"]
    assert reapplied["station_end"] == 30.
    assert reapplied["trenchless_section_override"]["nominal_diameter_m"] == .8
    assert reapplied["original_asset_snapshot"] == record["original_asset_snapshot"]
    assert reapplied["original_asset_snapshot"]["station_end"] is None
    assert not card.station_edits[1].isHidden()
    _type(card.station_edits[1], "K0+034")
    card.save_button.click()
    corrected, = reopened._inputs["excluded"]
    assert corrected["station_end"] == 34. and corrected["trenchless_section_override"]["source_station_range"] == [10., None]
    assert not warnings


def test_trenchless_applied_settings_and_draft_roundtrip_and_use_current_batch_diameter(ui, monkeypatch):
    app, create, _, warnings = ui
    design = _design(.7)
    panel = create(project_provider=lambda: design)
    panel.import_current_project()
    card = _open_bore(panel)
    assert float(card.diameter_edit.text()) == pytest.approx(1.1)
    assert float(card.clearance_edit.text()) == pytest.approx(.2)

    _type(card.clearance_edit, ".35")
    assert float(card.diameter_edit.text()) == pytest.approx(1.4)
    monkeypatch.setattr(panel, "_draft_leave_decision", lambda: "stay")
    panel.show_project_and_terrain()
    panel.start_calculation()
    assert panel.section_views.currentWidget() is panel.section_object_summary
    assert panel.workflow_stack.currentWidget() is panel.source_page
    card = _open_bore(panel)
    assert not panel.runner.isRunning() and panel._result is None
    card.save_button.click()
    assert not card.save_button.isEnabled()

    _type(card.diameter_edit, "1.25")
    state = json.loads(json.dumps(panel.to_project_dict()))
    (record,) = state["workbench_inputs"]["excluded"]
    assert record["trenchless_section_override"] == {"radial_clearance_m": .35}
    reopened = create(project_provider=lambda: design)
    reopened.from_project_dict(state)
    restored_card = reopened.section_bore_card
    assert reopened.section_views.currentWidget() is reopened.section_object_summary
    assert float(restored_card.diameter_edit.text()) == pytest.approx(1.25)
    assert float(restored_card.clearance_edit.text()) == pytest.approx(.275)
    assert reopened._workspace_has_draft()
    restored_card.cancel_button.click()
    assert float(restored_card.diameter_edit.text()) == pytest.approx(1.4)
    assert float(restored_card.clearance_edit.text()) == pytest.approx(.35)

    _type(restored_card.diameter_edit, "1.25")
    restored_card.save_button.click()
    saved_state = json.loads(json.dumps(reopened.to_project_dict()))
    saved = create(project_provider=lambda: design)
    saved.from_project_dict(saved_state)
    saved_card = _open_bore(saved)
    assert not saved._workspace_has_draft()
    assert saved_card.restore_button.isEnabled()
    assert float(saved_card.diameter_edit.text()) == pytest.approx(1.25)
    assert float(saved_card.clearance_edit.text()) == pytest.approx(.275)

    # A new batch diameter changes the derived clearance for a manual bore.
    design = _design(.8)
    saved.import_current_project()
    _open_bore(saved)
    assert float(saved_card.diameter_edit.text()) == pytest.approx(1.25)
    assert float(saved_card.clearance_edit.text()) == pytest.approx(.225)
    saved_card.restore_button.click()
    assert float(saved_card.diameter_edit.text()) == pytest.approx(1.25)
    assert saved_card.save_button.isEnabled()
    saved_card.save_button.click()
    assert not saved_card.restore_button.isEnabled()

    design = _design(.9)
    saved.import_current_project()
    _open_bore(saved)
    assert float(saved_card.clearance_edit.text()) == pytest.approx(.225)
    assert float(saved_card.diameter_edit.text()) == pytest.approx(1.35)
    saved.auto_delivery.setChecked(False)
    saved.start_calculation()
    wait_for(app, lambda: not saved.runner.isRunning())
    assert saved._valid
    result, = saved._result["trenchless_excavation_rows"]
    assert result["bore_diameter_m"] == pytest.approx(1.35)
    assert result["trenchless_excavation_volume"] == pytest.approx(pi * .675**2 * 20.)
    assert not warnings
