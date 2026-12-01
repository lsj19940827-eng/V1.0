"""The pipe batch form changes only checked fields and selected building roots."""
from copy import deepcopy

import pytest
from PySide6.QtCore import Qt

from test_pipe_special_segments import save
from test_special_pipe_materials import group, road, selected
from test_special_pipe_materials_ui import app, source
from test_section_workbench_trenchless_scope import pipe, network, terrain, FIXED
from app_渠系计算前端.earthwork.pipe_batch_parameters import PipeBatchParametersDialog
from 土石方计算.services.pipe_batch_parameters import apply_pipe_batch_parameters
from 土石方计算.services.pipe_special_segments import save_pipe_segment
from 土石方计算.services.section_scheme_bindings import validate_section_scheme_bindings
from 土石方计算.services.special_pipe_materials import list_special_material_groups, validate_special_pipe_materials
from 土石方计算.services.workbench_calculator import calculate_workbench


def test_marked_root_and_fields_preserve_design_and_material_bindings():
    value=save(save(source(),"station",start=10,end=20),"ratio",quantity=20)
    before=deepcopy(value)
    g=group(value)
    twin=deepcopy(value["networks"][0])
    twin["route_id"]="other"
    twin["assets"]=[pipe(g["asset_id"],0,50)]
    value["networks"].append(twin)
    result=apply_pipe_batch_parameters(value,[(g["route_id"],g["asset_id"])],{"working_space":.87})
    assert result["networks"][1]==twin
    for old,new in zip(before["networks"][0]["assets"],result["networks"][0]["assets"]):
        assert old["design_profile"]==new["design_profile"]
        assert old.get("section_scheme_binding")==new.get("section_scheme_binding")
        assert old["section"]==new["section"]
        assert {k:v for k,v in new["construction"].items() if not k.startswith("working_space_")}=={
            k:v for k,v in old["construction"].items() if not k.startswith("working_space_")}
        assert new["construction"]["working_space_left"]==new["construction"]["working_space_right"]==.87
    assert result["section_scheme_bindings"]==before["section_scheme_bindings"]
    assert validate_section_scheme_bindings(result)["valid"]
    assert validate_special_pipe_materials(result)["valid"]
    updated=next(g for g in list_special_material_groups(result) if g["route_id"]=="route")
    assert updated["group_id"]!=g["group_id"]
    assert updated["rows"][0]["object_percent"]==20 and updated["rows"][0]["length_m"]==10
    assert updated["rows"][0]["record_id"]==g["rows"][0]["record_id"]
    result["networks"].pop()
    assert calculate_workbench(terrain(),result,accuracy=FIXED)[1]["special_pipe_material_items"]


def test_merge_previously_different_working_spaces_keeps_material_rows():
    first,second=pipe("p1",0.,20.),pipe("p2",20.,50.)
    first["parent_asset_id"]=second["parent_asset_id"]="p"
    first["construction"]["working_space_left"]=.73
    value={"networks":[network([first,second])]}
    for g in list_special_material_groups(value):
        value=save_pipe_segment(value,g["group_id"],mode="ratio",scheme=selected("tzk_pipe_d"),
                                overrides=road()["overrides"],quantity=10.)
    result=apply_pipe_batch_parameters(value,[("route","p")],{"working_space":1.})
    g=group(result)
    assert [r["length_m"] for r in g["rows"]]==[5.,5.]
    assert len({r["record_id"] for r in g["rows"]})==2
    assert validate_special_pipe_materials(result)["valid"]


def test_batch_dialog_selected_objects_and_no_change(app):
    value=source()
    p=value["networks"][0]["assets"][0]
    twin=deepcopy(p)
    twin.update(asset_id="siphon",kind="siphon",section_type="circular_siphon")
    value["networks"][0]["assets"].append(twin)
    dlg=PipeBatchParametersDialog(value,selected=("route",p["asset_id"]))
    assert dlg._keys()==[("route",p["asset_id"])]
    dlg._select_all(Qt.Checked)
    assert "2 / 2" in dlg.targets_label.text()
    dlg._select_all(Qt.Unchecked)
    assert dlg._keys() == [] and "0 / 2" in dlg.targets_label.text()
    assert all(not c.isChecked() for c in dlg.field_checks.values())
    dlg.accept()
    assert dlg.updated_inputs is None
    dlg=PipeBatchParametersDialog(value,selected=("route",p["asset_id"]))
    dlg.targets.item(1).setCheckState(Qt.Checked)
    dlg.field_checks["manual_backfill_height"].setChecked(True)
    dlg.edits["manual_backfill_height"].setText("0.72")
    dlg.accept()
    for old,new in zip(value["networks"][0]["assets"],dlg.updated_inputs["networks"][0]["assets"]):
        assert new["construction"]["backfill_partition"]["above_crown_height_m"]==.72
        assert new["construction"]["working_space_left"]==old["construction"]["working_space_left"]
        assert old["design_profile"]==new["design_profile"]
    assert apply_pipe_batch_parameters(dlg.updated_inputs,dlg._keys(),{"manual_backfill_height":.72}) is None
    with pytest.raises(ValueError,match="勾选"):
        apply_pipe_batch_parameters(value,[],{"working_space":1})


def test_batch_sizes_use_millimetres_and_recompute_construction_outer_diameter(app):
    value = source()
    asset = value["networks"][0]["assets"][0]
    key = ("route", asset["asset_id"])
    dlg = PipeBatchParametersDialog(value, selected_keys=[key])
    for field, text in (("nominal_mm", "1250"), ("wall_mm", "12")):
        dlg.field_checks[field].setChecked(True)
        dlg.edits[field].setText(text)
    dlg.accept()
    from 土石方计算.services.pipe_dimensions import construction_pipe_dimension_values
    adopted = construction_pipe_dimension_values(dlg.updated_inputs["networks"][0]["assets"][0])[0]
    assert adopted["nominal_diameter_m"] == 1.25
    assert adopted["construction_wall_thickness_m"] == .012
    assert adopted["outer_diameter"] == pytest.approx(1.274)


def test_explicit_zero_wall_replaces_legacy_outer_diameter_once(app):
    from 土石方计算.services.pipe_dimensions import construction_pipe_dimension_values
    value = source()
    value["networks"][0]["assets"][0]["section"].update(
        nominal_diameter_m=1.3, outer_diameter=1.4, material_outer_diameter_m=1.2)
    key = ("route", "pipe")
    dialog = PipeBatchParametersDialog(value, selected_keys=[key])
    dialog.field_checks["wall_mm"].setChecked(True)
    assert dialog.edits["wall_mm"].text() == "0"
    dialog.accept()
    adopted, = construction_pipe_dimension_values(dialog.updated_inputs["networks"][0]["assets"][0])
    assert adopted["outer_diameter"] == adopted["nominal_diameter_m"] == 1.3
    assert adopted["material_outer_diameter_m"] == 1.2
    assert apply_pipe_batch_parameters(dialog.updated_inputs, [key], {"wall_mm": "0"}) is None


def test_batch_rejects_new_diameter_outside_saved_length_scheme_at_apply(app):
    from 土石方计算.services.special_pipe_materials import apply_length_materials
    value = source()
    scheme = deepcopy(selected("tzk_pipe_d"))
    scheme.setdefault("constraints", {}).setdefault("field_ranges", {})["section.outer_diameter"] = {"max": 1.5}
    value = apply_length_materials(value, group(value)["group_id"], [{**road(5.), "scheme_snapshot": scheme}])
    before = deepcopy(value)
    dialog = PipeBatchParametersDialog(value, selected_keys=[("route", "pipe")])
    dialog.field_checks["nominal_mm"].setChecked(True)
    dialog.edits["nominal_mm"].setText("2000")
    dialog.accept()
    assert "超过方案适用上限" in dialog.message.text()
    assert dialog.updated_inputs is None and value == before


def test_batch_slope_and_sand_bedding_preserve_positioned_special_and_length_materials():
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes

    value = save(save(source(), "station", start=10, end=20), "ratio", quantity=20)
    value, report = ensure_default_section_schemes(value)
    assert not report["errors"]
    target = ("route", group(value)["asset_id"])

    result = apply_pipe_batch_parameters(value, [target], {
        "working_space": 0.92,
        "bedding_thickness": 0.22,
        "bedding_angle": 150,
        "excavation_slope_left": 0.75,
        "excavation_slope_right": 1.25,
    })
    assert result is not None
    assert validate_section_scheme_bindings(result)["valid"]
    assert validate_special_pipe_materials(result)["valid"]
    parts = result["networks"][0]["assets"]
    ordinary = [part for part in parts if (part["station_start"], part["station_end"]) != (10., 20.)]
    special = next(part for part in parts if (part["station_start"], part["station_end"]) == (10., 20.))
    for part in ordinary:
        assert part["construction"]["working_space_left"] == part["construction"]["working_space_right"] == 0.92
        assert part["construction"]["pipe_seat"]["base_thickness"] == 0.22
        assert part["construction"]["pipe_seat"]["support_angle"] == 150.
        assert part["construction"]["excavation_slope_left"] == 0.75
        assert part["construction"]["excavation_slope_right"] == 1.25
    assert special["construction"]["excavation_slope_left"] == 0.75
    assert special["construction"]["excavation_slope_right"] == 1.25
    assert (special["construction"].get("pipe_seat") or {}).get("material_role") != "bedding"
    assert apply_pipe_batch_parameters(result, [target], {
        "working_space": 0.92,
        "bedding_thickness": 0.22,
        "bedding_angle": 150,
        "excavation_slope_left": 0.75,
        "excavation_slope_right": 1.25,
    }) is None
    assert calculate_workbench(terrain(), result, accuracy=FIXED)[1]["special_pipe_material_items"]


def test_batch_unbound_sand_bedding_and_validation_guards(app):
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes

    base = {"networks": [network([pipe("p", 0., 20.)], 20.)]}
    updated = apply_pipe_batch_parameters(base, [("route", "p")], {
        "bedding_thickness": 0.25,
        "bedding_angle": 150,
        "excavation_slope_left": 0.5,
        "excavation_slope_right": 1.0,
    })
    bound, report = ensure_default_section_schemes(updated)
    assert not report["errors"]
    assert validate_section_scheme_bindings(bound)["valid"]
    adopted = bound["networks"][0]["assets"][0]["construction"]
    assert adopted["bedding_thickness"] == 0.
    assert adopted["pipe_seat"]["base_thickness"] == 0.25
    assert adopted["pipe_seat"]["support_angle"] == 150.
    assert adopted["excavation_slope_left"] == 0.5
    assert adopted["excavation_slope_right"] == 1.0

    with pytest.raises(ValueError, match="不能超过 360"):
        apply_pipe_batch_parameters(bound, [("route", "p")], {"bedding_angle": 361})
    chord = deepcopy(bound)
    chord["networks"][0]["assets"][0]["construction"]["pipe_seat"]["bottom_width_mode"] = "support_chord"
    with pytest.raises(ValueError, match="小于 180"):
        apply_pipe_batch_parameters(chord, [("route", "p")], {"bedding_angle": 180})
    staged = deepcopy(bound)
    staged["networks"][0]["assets"][0]["construction"]["excavation_stages_left"] = [{"height": 2.0, "slope": 0.5}]
    with pytest.raises(ValueError, match="分级放坡"):
        apply_pipe_batch_parameters(staged, [("route", "p")], {"excavation_slope_left": 1.0})

    encased = deepcopy(base)
    encased["networks"][0]["assets"][0]["construction"]["encasement"] = {
        "enabled": True, "side_thickness": 0.2, "bottom_thickness": 0.2, "top_thickness": 0.2,
    }
    encased["networks"][0]["assets"][0]["construction"]["pipe_seat"] = {"enabled": False}
    with pytest.raises(ValueError, match="未采用砂垫层"):
        apply_pipe_batch_parameters(encased, [("route", "p")], {"bedding_thickness": 0.2})
    dialog = PipeBatchParametersDialog(encased, selected_keys=[("route", "p")], lock_targets=True)
    assert not dialog.field_checks["bedding_thickness"].isEnabled()
    assert not dialog.field_checks["bedding_angle"].isEnabled()


def test_locked_targets_dialog_hides_redundant_checklist_and_toggles_readonly_summary(app):
    from 土石方计算.services.default_section_schemes import ensure_default_section_schemes

    first, second = pipe("p1", 0., 20.), pipe("p2", 20., 50.)
    first["construction"]["excavation_slope_left"] = second["construction"]["excavation_slope_left"] = 1.0
    first["construction"]["excavation_slope_right"] = second["construction"]["excavation_slope_right"] = 1.0
    value, _ = ensure_default_section_schemes({"networks": [network([first, second], 50.)]})
    keys = [("route", "p1"), ("route", "p2")]

    dialog = PipeBatchParametersDialog(value, selected_keys=keys, lock_targets=True)
    assert dialog._keys() == keys
    assert dialog.targets.isHidden()
    assert all(button.isHidden() for button in dialog._selection_buttons)
    assert dialog.targets_label.text() == "将应用到已选 2 个管段"
    assert dialog.targets_toggle.text() == "查看已选管段"
    assert dialog.edits["bedding_thickness"].text() == "0.1"
    assert dialog.edits["bedding_angle"].text() == "120"
    assert dialog.edits["excavation_slope_left"].text() == "1"
    assert dialog.edits["excavation_slope_right"].text() == "1"

    dialog.targets_toggle.click()
    assert not dialog.targets.isHidden()
    assert dialog.targets_toggle.text() == "收起已选管段"
    assert dialog.targets.count() == 2
    assert all(not (dialog.targets.item(i).flags() & Qt.ItemIsUserCheckable) for i in range(2))
    dialog.targets_toggle.click()
    assert dialog.targets.isHidden()

    for field, text in (("bedding_thickness", "0.2"), ("excavation_slope_left", "0.75")):
        dialog.field_checks[field].setChecked(True)
        dialog.edits[field].setText(text)
    dialog.accept()
    assert dialog.updated_inputs is not None
    for part in dialog.updated_inputs["networks"][0]["assets"]:
        assert part["construction"]["pipe_seat"]["base_thickness"] == 0.2
        assert part["construction"]["excavation_slope_left"] == 0.75
        assert part["construction"]["excavation_slope_right"] == 1.0
