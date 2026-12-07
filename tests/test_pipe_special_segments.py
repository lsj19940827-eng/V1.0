"""Focused UI saves both located construction and full-object material percentages."""
from copy import deepcopy
import re

import pytest

from test_default_section_schemes import source
from test_section_workbench_trenchless_scope import pipe, network, FIXED, terrain
from test_special_pipe_materials import group, road, selected, quantity
from test_special_pipe_materials_ui import app
from 土石方计算.services.pipe_special_segments import save_pipe_segment, segment_records
from 土石方计算.services.special_pipe_materials import list_special_material_groups
from 土石方计算.services.workbench_calculator import calculate_workbench


def save(value, mode, **kwargs):
    return save_pipe_segment(value,group(value)["group_id"],mode=mode,scheme=selected("tzk_pipe_d"),
                             overrides=road()["overrides"],**kwargs)


def siphon_source():
    initial = source()
    initial["networks"][0]["assets"][0].update(kind="siphon", section_type="circular_siphon")
    return initial


def archived_scheme():
    scheme = deepcopy(selected("tzk_siphon_d"))
    scheme.update(scheme_id="tangniwan_3", drawing_id="pipe", title="塘泥湾 3—3剖面")
    return scheme


@pytest.mark.parametrize("mode", ["station", "length", "ratio"])
def test_siphon_segments_offer_tingzikou_only_and_require_reselection_for_retired_draft(app, mode):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget

    initial = siphon_source()
    g = group(initial)
    assert g["general_asset"]["section_scheme_id"] == "tzk_siphon_a"
    widget = PipeSpecialSegmentsWidget()
    try:
        widget.set_context(initial, g["route_id"], g["asset_id"])
        assert "A型" in widget.general.text()
        widget.open_add()
        widget._choose_mode(mode)
        options = {widget.schemes.itemData(i) for i in range(widget.schemes.count())}
        assert options == {"tzk_siphon_b", "tzk_siphon_c", "tzk_siphon_d", "tzk_siphon_e"}

        draft = widget.export_drafts()
        draft[0]["draft"].update(scheme="tangniwan_1", overrides={"construction.working_space_left": .86})
        widget.restore_drafts(draft)
        assert widget.schemes.currentIndex() == -1
        assert widget.parameter_host.isHidden() and widget.comparison.isHidden()
        assert widget.export_drafts()[0]["draft"]["overrides"] == {"construction.working_space_left": .86}
        assert not widget.save()
        assert widget._inputs == initial

        for rejected in (archived_scheme(), selected("tzk_bridge_a"), selected("tzk_siphon_a")):
            with pytest.raises(ValueError, match="可用"):
                save_pipe_segment(initial, g["group_id"], mode=mode, scheme=rejected, start=5., end=15., quantity=10.)
        widget.schemes.setCurrentIndex(widget.schemes.findData("tzk_siphon_d"))
        if mode == "station":
            widget.edits["start"].setText("5")
            widget.edits["end"].setText("15")
        else:
            widget.edits[mode].setText("10" if mode == "length" else "20")
        widget._inline_editor.fields["construction.encasement.side_thickness"].setText(".3")
        assert widget.save(), widget.error.text()
        record, = segment_records(group(widget._inputs))
        assert (record["scheme"]["scheme_id"], record["mode"], record["length"]) == ("tzk_siphon_d", mode, 10.)
        for path, value in road()["overrides"].items():
            assert record["overrides"][path] == value
    finally:
        widget.close()


def test_archived_length_row_is_retained_until_removed_or_replaced(app):
    from app_渠系计算前端.earthwork.special_pipe_materials_widget import SpecialPipeMaterialsWidget
    from 土石方计算.services.section_scheme_bindings import _digest
    from 土石方计算.services.section_scheme_catalog import load_section_schemes
    from 土石方计算.services.special_pipe_materials import KEY, apply_length_materials, validate_special_pipe_materials

    initial = siphon_source()
    g = group(initial)
    current = save_pipe_segment(initial, g["group_id"], mode="length", scheme=selected("tzk_siphon_d"),
                                quantity=6.123456789, overrides=road()["overrides"])
    saved = current[KEY]["groups"][g["group_id"]]["rows"][0]
    snapshot = archived_scheme()
    saved.update(scheme_id=snapshot["scheme_id"], scheme_snapshot=snapshot, scheme_title=snapshot["title"],
                 scheme_sha256=_digest(snapshot))
    assert validate_special_pipe_materials(current)["valid"]
    assert apply_length_materials(current, g["group_id"], [saved])[KEY] == current[KEY]
    for changes in ({"length_m": 8.}, {"record_id": "another"}, {"overrides": {}}):
        with pytest.raises(ValueError, match="已停用"):
            apply_length_materials(current, g["group_id"], [{**saved, **changes}])

    widget = SpecialPipeMaterialsWidget()
    try:
        widget.set_context(current, (g["route_id"], g["asset_id"]), [*load_section_schemes(), snapshot])
        combo = widget.table.cellWidget(0, 0)
        assert combo.currentIndex() == -1 and combo.findData("tangniwan_3") < 0
        assert not widget.table.cellWidget(0, 2).isEnabled()
        assert not widget.current_pending_draft()
        assert widget._numeric_rows()[0] == saved
        combo.setCurrentIndex(combo.findData("tzk_siphon_d"))
        assert widget.table.cellWidget(0, 2).isEnabled()
        assert widget._numeric_rows()[0]["scheme_snapshot"]["scheme_id"] == "tzk_siphon_d"
    finally:
        widget.close()
    removed = save_pipe_segment(current, g["group_id"], editing=saved["record_id"], remove=True)
    assert not segment_records(group(removed))


def test_archived_positioned_siphon_segment_can_be_removed_or_replaced(app, monkeypatch):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from 土石方计算.services import section_scheme_bindings as bindings
    from 土石方计算.services.special_pipe_materials import (
        apply_length_materials, set_special_material_mode, summarize_station_material_rows,
    )

    initial = siphon_source()
    g = group(initial)
    with monkeypatch.context() as old_version:
        old_version.setattr(bindings, "is_selectable_section_scheme", lambda *_: True)
        saved = bindings.apply_section_scheme(initial, route_id=g["route_id"], asset_id=g["asset_id"],
            station_start=5., station_end=15., scheme=archived_scheme(), overrides=road()["overrides"])
    assert summarize_station_material_rows(saved, g["group_id"]) == []
    switched = set_special_material_mode(saved, g["group_id"], "length")
    held, = segment_records(group(switched))
    assert held["scheme"]["scheme_id"] == "tangniwan_3" and not held["soil_only"]
    with pytest.raises(ValueError, match="超过"):
        apply_length_materials(saved, g["group_id"], [{**road(41.), "scheme_id": "tzk_siphon_d"}])
    widget = PipeSpecialSegmentsWidget()
    try:
        widget.set_context(saved, g["route_id"], g["asset_id"])
        assert widget.table.rowCount() == 1
        widget.table.selectRow(0)
        widget._edit()
        assert widget.schemes.currentIndex() == -1 and widget.schemes.findData("tangniwan_3") < 0
        assert not widget.save()
        widget.schemes.setCurrentIndex(widget.schemes.findData("tzk_siphon_d"))
        widget._draft()["overrides"] = road()["overrides"]
        assert widget.save(), widget.error.text()
        adopted, = segment_records(group(widget._inputs))
        assert adopted["scheme"]["scheme_id"] == "tzk_siphon_d"
        assert (adopted["start"], adopted["end"]) == (5., 15.)
    finally:
        widget.close()
    record, = segment_records(group(saved))
    removed = save_pipe_segment(saved, g["group_id"], editing=record["key"], remove=True)
    assert not segment_records(group(removed))
    assert group(removed)["general_asset"]["section_scheme_id"] == "tzk_siphon_a"


def test_joint_station_and_percentage_keep_located_material_and_earthwork():
    initial = source()
    located = save(initial,"station",start=20.,end=30.)
    both = save(located,"ratio",quantity=20.)
    actual = calculate_workbench(terrain(),both,accuracy=FIXED)[1]
    located_only = calculate_workbench(terrain(),located,accuracy=FIXED)[1]
    assert actual["excavation_volume"] == located_only["excavation_volume"]
    assert actual["backfill_volume"] == located_only["backfill_volume"]
    assert actual["sections"] == located_only["sections"]
    added = sum(i["quantity"] for i in actual["special_pipe_material_items"]
                if i.get("component_id")=="pipe_encasement")
    assert added>0
    assert quantity(actual,"pipe_encasement") == pytest.approx(quantity(located_only,"pipe_encasement")+added)
    assert actual["special_pipe_materials"]["rows"][0]["object_percent"] == 20
    assert actual["special_pipe_materials"]["rows"][0]["length_m"] == 10
    assert both["networks"][0]["assets"] == located["networks"][0]["assets"]
    with pytest.raises(ValueError, match="超过"):
        save(both,"length",quantity=31.)
    with pytest.raises(ValueError, match="重叠"):
        save(both,"station",start=19.,end=21.)


def test_ratio_of_entire_object_checked_against_its_chosen_spec():
    first,second=pipe("pipe",0.,20.),pipe("pipe",20.,50.)
    for i,part in enumerate((first,second)):
        part.update(asset_id=f"part-{i}",parent_asset_id="pipe")
    second["section"].update(inner_diameter=1.2,outer_diameter=1.4)
    inputs={"networks":[network([first,second])]}
    g=list_special_material_groups(inputs)[0]
    options=dict(mode="ratio",scheme=selected("tzk_pipe_d"),overrides=road()["overrides"])
    result=save_pipe_segment(inputs,g["group_id"],quantity=20,**options)
    current=list_special_material_groups(result)[0]
    assert current["rows"][0]["length_m"] == 10
    assert current["object_axis_length_m"] == 50
    changed=deepcopy(result)
    changed["networks"][0]["assets"][1]["design_profile"]["elements"][0]["slope"]=1.
    refreshed=list_special_material_groups(changed)[0]
    assert refreshed["rows"][0]["length_m"]==pytest.approx(.2*(20+30*2**.5))
    with pytest.raises(ValueError,match="超过"):
        save_pipe_segment(inputs,g["group_id"],quantity=50,**options)
    with pytest.raises(ValueError,match="规格"):
        save_pipe_segment(inputs,g["group_id"],mode="station",scheme=selected("tzk_pipe_d"),
                          start=10,end=30,overrides=road()["overrides"])


def test_new_whole_pipe_ratio_keeps_legacy_local_ratio_after_non_open_cut_splits():
    from test_section_workbench_trenchless_scope import mixed_inputs

    owner, parts = mixed_inputs()
    for part in parts:
        part["name"] = "有压管道"
    inputs = {"networks": [owner]}
    first = next(item for item in list_special_material_groups(inputs) if item["asset_id"] == "before")
    options = {"mode": "ratio", "scheme": selected("tzk_pipe_d"), "overrides": road()["overrides"]}
    initial = save_pipe_segment(inputs, first["group_id"], quantity=20, **options)
    updated = save_pipe_segment(initial, first["group_id"], quantity=10, percent_basis="whole_pipe", **options)
    configured, = [item for item in list_special_material_groups(updated) if item["configured"]]
    assert configured["object_axis_length_m"] == 10.
    assert configured["whole_pipe_axis_length_m"] == 50.
    assert configured["whole_pipe_axis_basis"] == "plan_chainage_in_trenchless"
    old, new = configured["rows"]
    assert old["length_m"] == 2. and "percent_basis" not in old
    assert new["length_m"] == 5. and new["percent_basis"] == "whole_pipe"
    assert "整条管轴 50.000 m" in new["length_source"]

    payload = calculate_workbench(terrain(), updated, accuracy=FIXED)[1]
    old, new = payload["special_pipe_materials"]["rows"]
    assert old["object_axis_length_m"] == 10. and "percent_basis" not in old
    assert new["object_axis_length_m"] == 50. and new["percent_basis"] == "whole_pipe"

    changed = deepcopy(updated)
    changed["networks"][0]["assets"][-1]["design_profile"]["elements"][0]["slope"] = .75
    again, = [item for item in list_special_material_groups(changed) if item["configured"]]
    assert again["whole_pipe_axis_length_m"] == pytest.approx(52.5)
    assert [row["length_m"] for row in again["rows"]] == pytest.approx([2., 5.25])


def test_relocate_and_remove_only_selected_records():
    initial=save(source(),"ratio",quantity=10)
    old=segment_records(group(initial))[0]["key"]
    changed=save(initial,"station",editing=old,start=5,end=12)
    records=segment_records(group(changed))
    assert [(r["mode"],r["start"],r["end"]) for r in records]==[("station",5,12)]
    moved=save(changed,"station",editing=records[0]["key"],start=16,end=24)
    records=segment_records(group(moved))
    assert [(r["start"],r["end"]) for r in records]==[(16,24)]
    removed=save_pipe_segment(moved,group(moved)["group_id"],editing=records[0]["key"],remove=True)
    assert segment_records(group(removed))==[]


def test_choice_of_cover_then_material_percentage_uses_generated_axis():
    from app_渠系计算前端.earthwork.pipe_profile_sources import _cover_candidate
    from 土石方计算.services.batch_cover_profiles import prepare_batch_cover_profiles
    inputs=source()
    network_input=inputs["networks"][0]
    network_input["assets"][0]=_cover_candidate(network_input["assets"][0],1.5)
    assert group(inputs)["object_axis_length_m"] is None
    prepared,report=prepare_batch_cover_profiles(terrain(), inputs,cover_depth=None)
    assert not report["failures"] and report["completed"]
    updated=save(prepared,"ratio",quantity=25.)
    row=group(updated)["rows"][0]
    assert row["length_m"]==pytest.approx(12.5)
    assert "25%" in row["length_source"]


def test_separate_profile_lines_skip_the_explicit_pending_gap():
    parts=[pipe(f"piece-{i}",i*10.,(i+1)*10.) for i in range(3)]
    for part in parts:
        part["section_scheme_root_asset_id"]="pipe"
    parts[1].update(enabled=False,pipe_profile_choice="pending_gap")
    parts[1].pop("design_profile")
    inputs={"networks":[network(parts,30.)]}
    result=save(inputs,"ratio",quantity=50.)
    g=group(result)
    assert g["has_pending_profile_gap"] and g["object_axis_length_m"]==20
    assert g["rows"][0]["length_m"]==10
    assert g["whole_pipe_axis_length_m"] is None
    with pytest.raises(ValueError,match="整条管轴长度待补"):
        save(inputs,"ratio",quantity=20.,percent_basis="whole_pipe")
    with pytest.raises(ValueError,match="连续"):
        save(result,"station",start=9.,end=21.)


def test_editor_draft_context_ratio_save_and_cancel(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    w=PipeSpecialSegmentsWidget()
    value=source()
    profile = value["networks"][0]["assets"][0]["design_profile"]
    profile["elements"][0]["slope"] = 0.75
    g=group(value)
    w.set_context(value,g["route_id"],g["asset_id"])
    emitted=[]
    w.inputs_applied.connect(emitted.append)
    w.resize(820,610)
    w.show()
    length_hint = w.table.horizontalHeaderItem(2).toolTip()
    assert "平面线路" in length_hint and "沿线高差" in length_hint
    assert "一般材料余长（沿管轴） 62.5 m" in w.general.text()
    w.open_add()
    assert w.first_unapplied_edit() is None
    assert w.summary.isHidden()
    app.processEvents()
    assert w.comparison.model.isVisible() and not w.comparison.source.isVisible()
    w.comparison.tabs.setCurrentIndex(2)
    assert w.comparison.source.isVisible() and not w.comparison.model.isVisible()
    w.comparison.tabs.setCurrentIndex(0)
    assert w.edits["start"].height() >= 30 and w.save_button.visibleRegion().boundingRect().height() >= 30
    w.modes["ratio"].click()
    assert w.first_unapplied_edit() == (g["route_id"],g["asset_id"])
    w.edits["ratio"].setText("20")
    assert w.first_unapplied_edit() == (g["route_id"],g["asset_id"])
    path = "construction.encasement.side_thickness"
    w._inline_editor.fields[path].setText("0.3")
    assert w.finish_inline_edit()
    drafts=w.export_drafts()
    w.set_context(value,g["route_id"],"other")
    assert w.pages.currentIndex() == 0
    w.set_context(value,g["route_id"],g["asset_id"])
    assert w.pages.currentIndex()==1 and w.edits["ratio"].text()=="20"
    assert w.summary.isVisible()
    assert "折算 12.5 m" in w.summary.text()
    assert "一般材料余长（沿管轴） 50 m" in w.summary.text()
    assert w.save()
    assert segment_records(group(w._inputs))[0]["overrides"][path] == .3
    assert "一般材料余长（沿管轴） 50 m" in w.general.text()
    w.table.selectRow(0)
    w.edit_button.click()
    assert w.first_unapplied_edit() is None
    w.edits["ratio"].setText("21")
    assert w.first_unapplied_edit() == (g["route_id"],g["asset_id"])
    w.cancel_button.click()
    assert w.table.rowCount()==1 and "20%" in w.table.item(0,1).text()
    assert emitted[-1]["networks"][0]["assets"]==value["networks"][0]["assets"]
    w.restore_drafts(drafts)
    assert w.edits["ratio"].text()=="20"
    assert {mode for mode, button in w.modes.items() if button.isEnabled()} == {"ratio"}
    w.cancel_button.click()
    assert w.export_drafts()==[] and w.table.rowCount()==1
    w.restore_drafts(drafts)
    w.restore_drafts({})
    assert w.export_drafts()==[]
    w.close()


def test_located_editor_shows_compact_fields_and_keeps_only_adopted_edits(app):
    from PySide6.QtWidgets import QTabWidget
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget

    value = source()
    asset = value["networks"][0]["assets"][0]
    asset["construction"]["working_space_left"] = 1.72
    asset.setdefault("parameter_sources", {})["construction.working_space_left"] = "用户覆盖：现场施工要求"
    g = group(value)
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(value, g["route_id"], g["asset_id"])
    widget.open_add()
    widget.edits["start"].setText("5")
    widget.edits["end"].setText("15")
    widget._draft()["overrides"]["section.material_grade"] = "C40"
    widget._refresh_parameters()

    dialog = widget._inline_editor
    assert dialog.findChild(QTabWidget) is None
    assert "construction.cover_depth" not in dialog.fields
    assert "section.material_grade" not in dialog.fields
    assert "construction.pipe_seat.base_thickness" not in dialog.fields
    assert dialog.fields["construction.working_space_left"].text() == "1.72"
    assert widget.finish_inline_edit()
    assert widget._draft()["overrides"] == {"section.material_grade": "C40"}

    dialog = widget._inline_editor
    dialog.fields["construction.encasement.side_thickness"].setText("-")
    assert not widget.set_context(value, g["route_id"], "another-pipe")
    assert widget._inline_editor is dialog
    assert not dialog._inline_message.isHidden()
    dialog.fields["construction.encasement.side_thickness"].setText(".77")
    dialog.reject()
    assert widget._draft()["overrides"] == {"section.material_grade": "C40"}

    dialog = widget._inline_editor
    dialog.fields["construction.encasement.side_thickness"].setText(".48")
    dialog.fields["construction.excavation_slope_right"].setText("1.25")
    assert widget.finish_inline_edit()
    expected = {f"construction.encasement.{side}_thickness": .48 for side in ("top", "side", "bottom")}
    expected.update({"construction.excavation_slope_right": 1.25, "section.material_grade": "C40"})
    assert widget._draft()["overrides"] == expected
    assert widget.parameter_summary.isHidden()
    assert widget.comparison.model._details["construction.encasement.left_thickness"][1] == "b1 0.48 m"
    assert widget.save(), widget.error.text()
    general_before, special, general_after = widget._inputs["networks"][0]["assets"]
    assert special["construction"]["working_space_left"] == 1.72
    assert special["construction"]["encasement"]["side_thickness"] == .48
    assert special["construction"]["excavation_slope_right"] == 1.25
    assert special["section"]["material_grade"] == "C40"
    assert all("encasement" not in a["construction"] for a in (general_before, general_after))


@pytest.mark.parametrize("mode", ["station", "length"])
def test_edit_saved_asymmetric_encasement_to_uniform_updates_both_sides(mode, app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget

    value = source()
    g = group(value)
    dimensions = dict(road()["overrides"], **{"construction.encasement.left_thickness": .27,
                                               "construction.encasement.right_thickness": .51})
    value = save_pipe_segment(value, g["group_id"], mode=mode, start=5., end=15., quantity=10.,
                              scheme=selected("tzk_pipe_d"), overrides=dimensions)
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(value, g["route_id"], g["asset_id"])
    widget.table.selectRow(0)
    widget._edit()

    fields = widget._inline_editor.fields
    assert float(fields["construction.encasement.left_thickness"].text()) == .27
    assert float(fields["construction.encasement.right_thickness"].text()) == .51
    fields["construction.encasement.left_thickness"].setText(".42")
    fields["construction.encasement.right_thickness"].setText(".42")
    assert widget.save(), widget.error.text()
    record, = segment_records(group(widget._inputs))
    for key in ("left", "right"):
        assert record["overrides"][f"construction.encasement.{key}_thickness"] == .42
    if mode == "length":
        assert widget._inputs["networks"][0]["assets"] == value["networks"][0]["assets"]


def test_restored_draft_keeps_axis_settings_owned_by_profile_source(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget

    value = source()
    g = group(value)
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(value, g["route_id"], g["asset_id"])
    widget.open_add()
    widget._choose_mode("length")
    drafts = widget.export_drafts()
    drafts[0]["draft"].update(length="10", overrides={
        **road()["overrides"], "construction.cover_depth": 1.2, "construction.burial_mode": "cover_depth"})
    widget.restore_drafts(drafts)

    dialog = widget._inline_editor
    assert "construction.cover_depth" not in dialog.edits
    assert "construction.burial_mode" not in dialog.edits
    assert widget.save(), widget.error.text()
    record, = segment_records(group(widget._inputs))
    assert record["overrides"] == road()["overrides"]
    assert widget._inputs["networks"][0]["assets"] == value["networks"][0]["assets"]


def test_switch_from_road_to_soft_ground_opens_its_fields_and_its_drawing(app):
    from pathlib import Path
    from PySide6.QtWidgets import QPushButton
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget

    value = source()
    g = group(value)
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(value, g["route_id"], g["asset_id"])
    assert "B型" in widget.general.text()
    assert "局部" in widget.general.text()
    widget.open_add()
    assert "B型" in widget.general_context.text()
    assert not widget.parameter_host.isHidden()
    assert widget.schemes.isEnabled() and widget.edits["start"].isEnabled()
    assert widget.schemes.currentText().startswith("D型")
    assert Path(widget.comparison.source.source_path).name == Path(selected("tzk_pipe_d")["source_preview"]).name
    widget.schemes.setCurrentIndex(widget.schemes.findData("tzk_pipe_c"))
    assert Path(widget.comparison.source.source_path).name == Path(selected("tzk_pipe_c")["source_preview"]).name
    widget.comparison.model.parameterRequested.emit("construction.foundation_replacement_width")
    dialog = widget._inline_editor
    assert dialog.view is widget.comparison.model
    assert "construction.foundation_replacement_width" in dialog.fields
    assert "construction.foundation_replacement.side_slope" in dialog.fields
    assert "construction.pipe_seat.extension" in dialog.fields
    assert "construction.encasement.top_thickness" not in dialog.fields
    assert dialog.findChild(QPushButton, "viewSchemeDrawing") is None


def test_special_parameterized_section_enlargement_keeps_live_drawing_and_edits(app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog, QDialogButtonBox
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget

    value = source()
    g = group(value)
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(value, g["route_id"], g["asset_id"])
    widget.resize(900, 620)
    widget.show()
    widget.open_add()
    widget._choose_mode("length")
    embedded = widget.comparison.model
    app.processEvents()
    QTest.mouseDClick(embedded.viewport(), Qt.LeftButton, pos=embedded.viewport().rect().center())
    app.processEvents()

    dialog = widget.findChild(QDialog, "enlargedSpecialPipeSection")
    assert dialog is not None and dialog.isVisible() and dialog.isWindow()
    path = "construction.encasement.side_thickness"
    shared = dialog.fields[path]
    before = dialog.view._details[path][1]
    dialog.view.parameterRequested.emit(path)
    assert shared.hasFocus()
    shared.setText(".48")
    app.processEvents()
    assert dialog.view._details[path][1] == "b1 0.48 m" and dialog.view._details[path][1] != before
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
    assert dialog.isVisible() and dialog.message.text() and not dialog.isModal()
    widget.edits["length"].setText("10")
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
    record, = segment_records(group(widget._inputs))
    assert record["overrides"][path] == .48 and record["length"] == 10
    assert not dialog.isVisible()
    widget.close()


def test_grouped_pipe_lists_every_open_cut_member_and_saves_to_selected_span(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from test_section_workbench_trenchless_scope import mixed_inputs

    route, parts = mixed_inputs()
    value = {"networks": [route]}
    groups = {group["asset_id"]: group for group in list_special_material_groups(value)}
    for identifier, start, end in (("before", 2, 4), ("after", 42, 44)):
        value = save_pipe_segment(value, groups[identifier]["group_id"], mode="station", start=start, end=end,
                                  scheme=selected("tzk_pipe_d"), overrides=road()["overrides"])

    widget = PipeSpecialSegmentsWidget()
    members = [(route["route_id"], part["asset_id"]) for part in parts]
    widget.set_context(value, *members[0], member_identities=members)
    assert widget.table.rowCount() == 2
    assert widget.spec.isHidden()

    widget.table.selectRow(1)
    widget.edit_button.click()
    assert widget._group()["asset_id"] == "after"
    widget.edits["start"].setText("43")
    assert widget.save(), widget.error.text()
    assert [record["start"] for record in widget._records] == [2, 43]


def test_new_positioned_segment_matches_the_third_open_cut_range_from_chainage(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from test_section_workbench_trenchless_scope import mixed_inputs

    route, parts = mixed_inputs()
    parts[-1]["design_profile"]["elements"][0]["slope"] = .75
    inputs = {"networks": [route]}
    members = [(route["route_id"], part["asset_id"]) for part in parts]
    widget = PipeSpecialSegmentsWidget()
    widget.set_context(inputs, *members[0], member_identities=members)
    widget.open_add()
    assert widget.spec.isHidden()
    assert widget.spec_label.isHidden()
    widget.edits["start"].setText("K0+042")
    assert {mode for mode, button in widget.modes.items() if button.isEnabled()} == {"station"}
    widget.edits["end"].setText("K0+044")
    assert widget._group()["asset_id"] == "after"
    assert set(widget.unapplied_member_keys()) == {members[-1]}
    assert "K0+042.000 ～ K0+044.000" in widget.summary.text()
    assert widget.save(), widget.error.text()
    assert [(record["start"], record["end"]) for record in widget._records] == [(42, 44)]

    widget.open_add()
    widget.modes["ratio"].click()
    assert not widget.spec.isHidden()
    assert not widget.spec_label.isHidden()
    assert widget._group()["object_axis_length_m"] == pytest.approx(12.5)
    widget.edits["ratio"].setText("20")
    assert "所选管段轴长 12.5 m" in widget.summary.text()
    assert "折算 2.5 m" in widget.summary.text()
    assert {mode for mode, button in widget.modes.items() if button.isEnabled()} == {"ratio"}
    widget.modes["length"].click()
    assert widget.modes["ratio"].isChecked()
    widget.edits["ratio"].clear()
    widget.modes["length"].click()
    widget.edits["length"].setText("2.5")
    assert "占所选管段轴长 20%" in widget.summary.text()
    assert {mode for mode, button in widget.modes.items() if button.isEnabled()} == {"length"}
    widget.edits["length"].setText(" ")
    assert all(button.isEnabled() for button in widget.modes.values())
    widget.modes["station"].click()
    assert widget.modes["station"].isChecked()


def test_station_rows_preserve_a_later_draft_and_unlock_after_removal(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget

    inputs = source()
    pipe_group = group(inputs)
    identity = pipe_group["route_id"], pipe_group["asset_id"]
    widget = PipeSpecialSegmentsWidget()
    try:
        widget.set_context(inputs, *identity)
        widget.open_add()
        assert len(widget.station_edits) == 1 and widget.station_remove_buttons[0].isHidden()
        widget.add_station_row_button.click()
        assert not widget.station_remove_buttons[0].isHidden()
        widget.station_edits[1]["start"].setText("5")
        assert widget.station_edits[1]["end"].property("ewInvalid")
        assert not widget.modes["length"].isEnabled() and not widget.modes["ratio"].isEnabled()
        assert widget.first_unapplied_edit() == identity
        widget.station_edits[1]["end"].setText("10")
        widget.add_station_row_button.click()
        widget.station_edits[2]["start"].setText("20")
        widget.station_edits[2]["end"].setText("25")

        saved_drafts = widget.export_drafts()
        widget.cancel()
        widget.restore_drafts(saved_drafts)
        assert [(row["start"].text(), row["end"].text()) for row in widget.station_edits] == [
            ("", ""), ("5", "10"), ("20", "25"),
        ]
        assert not widget.modes["length"].isEnabled() and not widget.modes["ratio"].isEnabled()

        widget.station_remove_buttons[1].click()
        assert len(widget.station_edits) == 2
        assert widget.station_edits[1]["start"].text() == "20"
        assert widget.station_edits[1]["end"].text() == "25"
        widget.station_remove_buttons[1].click()
        assert len(widget.station_edits) == 1
        assert all(button.isEnabled() for button in widget.modes.values())

        widget.edits["start"].setText("2")
        widget.station_remove_buttons[0].click()
        assert len(widget.station_edits) == 1
        assert not widget.edits["start"].text() and not widget.edits["end"].text()
        assert widget.first_unapplied_edit() is None

        old_drafts = widget.export_drafts()
        old_drafts[0]["draft"].pop("station_rows", None)
        old_drafts[0]["draft"].update(start="2", end="4")
        widget.restore_drafts(old_drafts)
        assert len(widget.station_edits) == 1
        assert widget.edits["start"].text() == "2" and widget.edits["end"].text() == "4"
    finally:
        widget.close()


@pytest.mark.parametrize("field, station, interval", [
    ("start", "12", "K0+010.000 ～ K0+020.000"),
    ("end", "34", "K0+030.000 ～ K0+040.000"),
])
def test_station_row_accepts_an_endpoint_inside_a_crossing_after_the_other_endpoint_is_filled(app, field, station, interval):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from test_section_workbench_trenchless_scope import mixed_inputs

    route, parts = mixed_inputs()
    members = [(route["route_id"], part["asset_id"]) for part in parts]
    widget = PipeSpecialSegmentsWidget()
    try:
        widget.set_context({"networks": [route]}, *members[0], member_identities=members, route_level=True)
        widget.open_add()
        widget.edits[field].setText(station)
        assert "缺少" in widget.summary.text()
        assert not widget.save_button.isEnabled()
        assert not widget.save() and "缺少" in widget.error.text()
        widget.edits["end" if field == "start" else "start"].setText("26" if field == "start" else "25")
        assert widget.save_button.isEnabled()
        assert "已自动跳过" in widget.summary.text()
    finally:
        widget.close()


def test_station_batch_previews_crossings_and_rejects_conflicting_explicit_rows(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from test_section_workbench_trenchless_scope import mixed_inputs

    route, parts = mixed_inputs()
    inputs = {"networks": [route]}
    members = [(route["route_id"], part["asset_id"]) for part in parts]
    last_group = next(group for group in list_special_material_groups(inputs) if group["asset_id"] == "after")
    scheme = selected("tzk_pipe_d")
    inputs = save_pipe_segment(inputs, last_group["group_id"], mode="station", scheme=scheme,
                               start=43, end=44, overrides=road()["overrides"])
    original_assets = deepcopy(inputs["networks"][0]["assets"])
    emitted = []
    widget = PipeSpecialSegmentsWidget()
    try:
        widget.set_context(inputs, *members[0], member_identities=members, route_level=True)
        widget.inputs_applied.connect(emitted.append)
        widget.open_add()
        widget.schemes.setCurrentIndex(widget.schemes.findData(scheme["scheme_id"]))
        shared_overrides = {path: .35 for path in road()["overrides"]}
        widget._draft()["overrides"] = shared_overrides
        widget.edits["start"].setText("5")
        widget.edits["end"].setText("10")
        widget.add_station_row_button.click()
        second = widget.station_edits[1]
        second["start"].setText("22")
        assert not widget.save()
        assert re.search(r"第\s*2\s*行", widget.error.text())

        second["end"].setText("42")
        crossing = "K0+030.000 ～ K0+040.000"
        assert f"已自动跳过 {crossing} 顶管段" in widget.summary.text()
        assert set(widget.unapplied_member_keys()) == {("route", "before"), ("route", "middle"), ("route", "after")}
        assert widget.save_button.isEnabled()
        assert not emitted and widget._inputs["networks"][0]["assets"] == original_assets

        second["start"].setText("6")
        second["end"].setText("9")
        assert not widget.save() and "重叠" in widget.error.text()
        second["start"].setText("42")
        second["end"].setText("44")
        assert not widget.save() and "重叠" in widget.error.text()
        assert not emitted and widget._inputs["networks"][0]["assets"] == original_assets

        second["start"].setText("20")
        second["end"].setText("24")
        widget.add_station_row_button.click()
        widget.station_edits[2]["start"].setText("40")
        widget.station_edits[2]["end"].setText("43")
        assert widget.save_button.isEnabled()
        assert widget.save(), widget.error.text()
        saved, = emitted
        records = [record for pipe_group in list_special_material_groups(saved)
                   for record in segment_records(pipe_group) if record["mode"] == "station"]
        assert sorted((record["start"], record["end"], record["overrides"]["construction.encasement.side_thickness"])
                      for record in records) == [(5, 10, .35), (20, 24, .35), (40, 43, .35), (43, 44, .3)]
        assert [asset for asset in saved["networks"][0]["assets"] if asset["asset_id"] in {"drill", "jack"}] == [
            asset for asset in original_assets if asset["asset_id"] in {"drill", "jack"}
        ]
    finally:
        widget.close()


def test_adding_many_station_rows_brings_the_new_row_into_view(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget

    inputs = source()
    pipe_group = group(inputs)
    widget = PipeSpecialSegmentsWidget()
    try:
        widget.resize(985, 600)
        widget.set_context(inputs, pipe_group["route_id"], pipe_group["asset_id"])
        widget.show()
        widget.open_add()
        app.processEvents()
        for _ in range(10):
            widget.add_station_row_button.click()
            app.processEvents()
        new_start = widget.station_edits[-1]["start"]
        assert widget.scroll.verticalScrollBar().maximum() > 0
        assert new_start.visibleRegion().boundingRect().height() == new_start.height()
        add_row = widget.add_station_row_button
        assert add_row.visibleRegion().boundingRect().height() == add_row.height()
        assert widget.save_button.visibleRegion().boundingRect().height() == widget.save_button.height()
    finally:
        widget.close()


def test_route_special_register_shows_mixed_methods_and_whole_pipe_shares(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from test_section_workbench_trenchless_scope import mixed_inputs

    route, parts = mixed_inputs()
    for part in parts:
        part["name"] = "有压管道"
    inputs = {"networks": [route]}
    members = [(route["route_id"], part["asset_id"]) for part in parts]
    widget = PipeSpecialSegmentsWidget()
    try:
        widget.set_context(inputs, *members[0], member_identities=members, route_level=True)
        assert "整条管轴 50 m" in widget.general.text()
        assert "暂无特殊施工段" in widget.general.text() and widget.table.rowCount() == 0

        for mode, scheme, entered in (("ratio", "tzk_pipe_hillside", "10"),
                                      ("length", "tzk_pipe_a", "2.5")):
            widget.open_add()
            widget.modes[mode].click()
            index = widget.schemes.findData(scheme)
            assert index >= 0
            widget.schemes.setCurrentIndex(index)
            widget.edits[mode].setText(entered)
            assert widget.save(), widget.error.text()

        widget.open_add()
        widget.schemes.setCurrentIndex(widget.schemes.findData("tzk_pipe_d"))
        widget._draft()["overrides"] = road()["overrides"]
        widget.edits["start"].setText("22")
        widget.edits["end"].setText("24")
        assert widget.save(), widget.error.text()

        assert widget.table.rowCount() == 3
        items = {record["scheme"]["scheme_id"]: widget.table.item(row, 3).text()
                 for row, record in enumerate(widget._records)}
        assert items == {"tzk_pipe_hillside": "10%", "tzk_pipe_a": "5%", "tzk_pipe_d": "4%"}
        assert all(label in widget.scheme_totals.text() for label in ("F型 10%", "A型 5%", "特殊段合计 19%"))

        index = next(i for i, record in enumerate(widget._records) if record["scheme"]["scheme_id"] == "tzk_pipe_hillside")
        widget.table.selectRow(index)
        widget.edit_button.click()
        assert widget.edits["ratio"].text() == "10"
        widget.edits["ratio"].setText("15")
        assert widget.save(), widget.error.text()
        assert widget.table.rowCount() == 3 and "F型 15%" in widget.scheme_totals.text()
        for remaining in (2, 1, 0):
            widget.table.selectRow(0)
            widget.remove_button.click()
            assert widget.table.rowCount() == remaining
        assert "暂无特殊施工段" in widget.general.text()
    finally:
        widget.close()


def test_route_special_register_keeps_a_legacy_local_ratio_until_the_share_is_edited(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from test_section_workbench_trenchless_scope import mixed_inputs

    route, parts = mixed_inputs()
    for part in parts:
        part["name"] = "有压管道"
    inputs = {"networks": [route]}
    group_id = next(group["group_id"] for group in list_special_material_groups(inputs)
                    if group["asset_id"] == "before")
    inputs = save_pipe_segment(inputs, group_id, mode="ratio", scheme=selected("tzk_pipe_a"), quantity=20)
    members = [(route["route_id"], part["asset_id"]) for part in parts]
    widget = PipeSpecialSegmentsWidget()
    try:
        widget.set_context(inputs, *members[0], member_identities=members, route_level=True)
        assert widget.table.rowCount() == 1
        assert widget.table.item(0, 3).text() == "4%"
        widget.set_context(inputs, *members[0], member_identities=members)
        widget.table.selectRow(0)
        widget.edit_button.click()
        assert widget.edits["ratio"].text() == "20"
        old_draft = widget.export_drafts()
        widget.cancel_button.click()
        widget.set_context(inputs, *members[0], member_identities=members, route_level=True)
        widget.restore_drafts(old_draft)
        assert widget.edits["ratio"].text() == "4"
        assert widget.first_unapplied_edit() is None
        widget.cancel_button.click()
        widget.table.selectRow(0)
        widget.edit_button.click()
        assert widget.edits["ratio"].text() == "4"
        assert widget.save(), widget.error.text()
        assert widget._records[0]["percent"] == 20 and not widget._records[0].get("percent_basis")

        widget.table.selectRow(0)
        widget.edit_button.click()
        widget.edits["ratio"].setText("8")
        assert widget.save(), widget.error.text()
        assert widget.table.item(0, 3).text() == "8%"
        assert widget._records[0]["length"] == 4 and widget._records[0]["percent_basis"] == "whole_pipe"
    finally:
        widget.close()


@pytest.mark.parametrize("archived", [False, True], ids=["live", "archived"])
def test_positioned_ranges_report_all_crossed_trenchless_intervals(archived):
    from 土石方计算.services.earthwork_scope import trenchless_exclusions
    from 土石方计算.services.pipe_special_segments import positioned_pipe_ranges
    from test_section_workbench_trenchless_scope import mixed_inputs

    route, open_cut = mixed_inputs()
    inputs = {"networks": [route]}
    if archived:
        inputs["excluded"] = trenchless_exclusions(inputs)
        route["assets"] = open_cut
    groups = list_special_material_groups(inputs)
    spans, gaps = positioned_pipe_ranges(inputs, groups, [(5., 45.)])
    assert [(span.start, span.end) for span in spans] == [(5., 10.), (20., 30.), (40., 45.)]
    assert gaps == [(10., 20.), (30., 40.)]

    spans, gaps = positioned_pipe_ranges(inputs, groups, [(5., 10.), (20., 30.), (40., 45.)])
    assert [(span.start, span.end) for span in spans] == [(5., 10.), (20., 30.), (40., 45.)]
    assert not gaps


def test_positioned_span_splits_across_known_trenchless_ranges_and_saves_atomically():
    from 土石方计算.services.pipe_special_segments import positioned_pipe_spans, save_positioned_pipe_spans
    from test_section_workbench_trenchless_scope import mixed_inputs

    route, _ = mixed_inputs()
    inputs = {"networks": [route]}
    groups = list_special_material_groups(inputs)
    spans, gaps = positioned_pipe_spans(inputs, groups, 5., 45.)
    assert [(span.group["asset_id"], span.start, span.end) for span in spans] == [
        ("before", 5., 10.), ("middle", 20., 30.), ("after", 40., 45.),
    ]
    assert gaps == [(10., 20.), (30., 40.)]
    scheme = selected("tzk_pipe_d")
    overrides = road()["overrides"]
    updated = save_positioned_pipe_spans(inputs, spans, scheme=scheme, overrides=overrides)
    assert [(_group["asset_id"], record["start"], record["end"])
            for _group in list_special_material_groups(updated)
            for record in segment_records(_group)] == [
        ("before", 5., 10.), ("middle", 20., 30.), ("after", 40., 45.),
    ]
    assert [asset for asset in updated["networks"][0]["assets"] if asset["asset_id"] in {"drill", "jack"}] == [
        asset for asset in route["assets"] if asset["asset_id"] in {"drill", "jack"}
    ]

    conflict = save_pipe_segment(inputs, spans[-1].group["group_id"], mode="station", scheme=scheme,
                                 start=42., end=43., overrides=overrides)
    before = deepcopy(conflict["networks"][0]["assets"])
    with pytest.raises(ValueError, match="重叠"):
        save_positioned_pipe_spans(conflict, spans, scheme=scheme, overrides=overrides)
    assert conflict["networks"][0]["assets"] == before


def test_positioned_span_reports_unknown_gap_and_mixed_pipe_size():
    from 土石方计算.services.pipe_special_segments import positioned_pipe_spans
    from test_section_workbench_trenchless_scope import mixed_inputs

    route, parts = mixed_inputs()
    route["assets"] = parts
    inputs = {"networks": [route]}
    with pytest.raises(ValueError, match=r"K0\+010\.000 ～ K0\+020\.000"):
        positioned_pipe_spans(inputs, list_special_material_groups(inputs), 5., 25.)
    route, parts = mixed_inputs()
    parts[1]["section"].update(inner_diameter=1.2, outer_diameter=1.4)
    inputs = {"networks": [route]}
    with pytest.raises(ValueError, match="不同管道尺寸"):
        positioned_pipe_spans(inputs, list_special_material_groups(inputs), 5., 25.)


@pytest.mark.parametrize("archived", [False, True], ids=["live", "archived"])
def test_terminal_trenchless_spans_extend_selected_pipe_and_whole_axis(archived):
    from app_渠系计算前端.earthwork.pipe_construction_objects import source_scope_asset
    from test_section_workbench_trenchless_scope import mixed_inputs
    from 土石方计算.services.earthwork_scope import trenchless_exclusions
    from 土石方计算.services.pipe_special_route_overview import pipe_special_route_overview
    from 土石方计算.services.pipe_special_segments import positioned_pipe_ranges, skipped_trenchless_details

    owner, open_cut = mixed_inputs()
    inputs = {"networks": [owner]}
    isolated = [group for group in list_special_material_groups(inputs) if group["asset_id"] == "middle"]
    open_cut[0]["enabled"] = False
    with pytest.raises(ValueError, match="当前管道范围"):
        positioned_pipe_ranges(inputs, isolated, [(10., 30.)])
    # Leave the central open cut between a leading HDD and a trailing jacked segment.
    owner["assets"] = owner["assets"][1:-1]
    if archived:
        inputs["excluded"] = trenchless_exclusions(inputs)
        owner["assets"] = [open_cut[1]]
    groups = list_special_material_groups(inputs)
    spans, gaps = positioned_pipe_ranges(inputs, groups, [(10., 40.)])
    assert [(span.start, span.end) for span in spans] == [(20., 30.)]
    assert gaps == [(10., 20.), (30., 40.)]
    assert skipped_trenchless_details(inputs, groups, [(20.-1e-10, 20.+1e-10)]) == []
    overview = pipe_special_route_overview(inputs, [("route", "middle")], [])
    assert (overview["station_start"], overview["station_end"], overview["axis_length_m"]) == (10., 40., 30.)
    label = source_scope_asset([(owner, open_cut[1])], inputs)
    assert (label["station_start"], label["station_end"]) == (10., 40.)
    assert groups[0]["whole_pipe_axis_length_m"] == 30.
    with pytest.raises(ValueError, match="当前管道范围"):
        positioned_pipe_ranges(inputs, groups, [(9., 40.)])
    updated = save_pipe_segment(inputs, groups[0]["group_id"], mode="ratio", scheme=selected("tzk_pipe_d"),
                                overrides=road()["overrides"], quantity=20., percent_basis="whole_pipe")
    assert list_special_material_groups(updated)[0]["rows"][0]["length_m"] == pytest.approx(6.)


def test_automatic_size_switch_keeps_overrides_with_their_own_scheme(app):
    from app_渠系计算前端.earthwork.pipe_special_segments import PipeSpecialSegmentsWidget
    from test_section_workbench_trenchless_scope import mixed_inputs

    route, parts = mixed_inputs()
    parts[1]["section"].update(inner_diameter=1.2, outer_diameter=1.4)
    members = [(route["route_id"], part["asset_id"]) for part in parts]
    widget = PipeSpecialSegmentsWidget()
    widget.set_context({"networks": [route]}, *members[0], member_identities=members)
    widget.open_add()
    widget.edits["start"].setText("2")
    widget.edits["end"].setText("4")
    widget._draft()["overrides"] = {"construction.encasement.top_thickness": .51}

    widget.edits["start"].setText("21")
    widget.edits["end"].setText("24")
    assert widget._group()["asset_id"] == "middle"
    assert widget._draft()["overrides"] == {}
    widget.schemes.setCurrentIndex(widget.schemes.findData("tzk_pipe_a"))
    widget.edits["end"].setText("4")
    widget.edits["start"].setText("2")
    assert widget._group()["asset_id"] == "before"
    assert widget.schemes.currentData() == "tzk_pipe_a"
    assert widget._draft()["overrides"] == {}
