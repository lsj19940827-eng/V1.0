"""An exterior-only earthwork pipe never acquires invented inner dimensions."""
from copy import deepcopy
import json

import ezdxf
import pytest
from PySide6.QtWidgets import QDialog, QLabel, QTableWidgetItem

from app_渠系计算前端.earthwork.workbench_parameters import AssetParameterDialog
from 土石方计算.io.workbench_drawings import _caption, _normal_pipe_detail, save_dxf
from 土石方计算.services.workbench_calculator import calculate_workbench
from 土石方计算.services.pipe_dimensions import mark_imported_pipe_diameter
from 土石方计算.services.section_geometry import pipe_specs, section_structure
from test_section_workbench_shape_parameters import dialog_ui
from test_section_workbench_trenchless_scope import pipe, network, terrain, FIXED


def envelope_pipe():
    source=pipe("exterior",0.,10.)
    source["section"]={"earthwork_envelope_only":True,"outer_diameter":.9,"material":"ductile_iron","pipe_count":1,"pipe_spacing":0.}
    source["construction"].update(working_space_reference="pipe_outer",working_space_left=.8,working_space_right=.8,
                                  bedding_thickness=.2,excavation_slope_left=1.,excavation_slope_right=1.)
    return source


def test_exterior_only_single_pipe_and_outer_wall_working_space_edit_save_reopen(dialog_ui):
    app,warnings=dialog_ui;source=envelope_pipe();before=deepcopy(source)
    dialog=AssetParameterDialog(source)
    try:
        assert not any(dialog.pipe_table.isColumnHidden(c) for c in range(7))
        assert any("从管外壁起" in label.text() for label in dialog.findChildren(QLabel))
        dialog.add_pipe_row();assert dialog.pipe_table.rowCount()==2
        dialog.pipe_table.removeRow(1)
        dialog.pipe_table.setItem(0,1,QTableWidgetItem("1.1"))
        dialog.fields["construction.working_space_left"].setText("0.95")
        dialog.accept()
        assert dialog.result()==QDialog.Accepted,warnings
        saved=dialog.asset;section=saved["section"]
        assert section["earthwork_envelope_only"] is True and section["outer_diameter"]==1.1
        assert section["material"]=="ductile_iron" and section["pipes"][0]["material"]=="ductile_iron"
        assert section["pipe_count"]==1
        for values in (section,section["pipes"][0]):
            assert all(key not in values for key in ("inner_diameter","wall_thickness","lining_thickness"))
        assert saved["construction"]["working_space_reference"]=="pipe_outer"
        assert saved["construction"]["working_space_left"]==.95
        reopened=AssetParameterDialog(json.loads(json.dumps(saved)))
        try:
            assert reopened.pipe_table.item(0,1).text()=="1.1"
            assert reopened.pipe_table.cellWidget(0,3).currentData()=="ductile_iron"
            reopened.accept();assert reopened.result()==QDialog.Accepted,warnings
        finally:reopened.close()
        assert source==before
    finally:dialog.close();app.processEvents()


def test_dn_multiple_pipes_edit_save_reopen_and_build_actual_geometry(dialog_ui):
    app,warnings=dialog_ui;source=envelope_pipe();before=deepcopy(source)
    dialog=AssetParameterDialog(source)
    try:
        dialog.add_pipe_row()
        dialog.pipe_table.setItem(1,6,QTableWidgetItem("1200"))
        dialog.fields["section.pipe_spacing"].setText("0.6")
        dialog.accept();assert dialog.result()==QDialog.Accepted,warnings
        saved=json.loads(json.dumps(dialog.asset));specs=pipe_specs(saved["section"],require_material=True)
        assert [p["outer_diameter"] for p in specs]==[.9,1.2]
        assert specs[1]["offset"]-specs[0]["offset"]==pytest.approx(1.65)
        assert all(p["concrete_normal_area"]==0 for p in specs)
        reopened=AssetParameterDialog(saved)
        try:
            assert reopened.pipe_table.rowCount()==2
            assert reopened.pipe_table.item(1,6).text()=="1200"
            assert reopened.fields["section.pipe_spacing"].text()=="0.6"
            reopened.accept();assert reopened.result()==QDialog.Accepted,warnings
            structure=section_structure(reopened.asset,elevation=8.)
            assert len(structure["pipes"])==2 and structure["materials"]["concrete"].is_empty
        finally:reopened.close()
        assert source==before
    finally:dialog.close();app.processEvents()


def test_dn_wall_entry_exits_occupation_and_material_volume_survives_reopen(dialog_ui):
    app,warnings=dialog_ui;source=envelope_pipe()
    source["section"].pop("earthwork_envelope_only")
    source["section"].update(inner_diameter=.9)
    mark_imported_pipe_diameter(source)
    dialog=AssetParameterDialog(source)
    try:
        assert dialog.pipe_table.item(0,6).text()=="900"
        dialog.pipe_table.setItem(0,2,QTableWidgetItem("50"))
        dialog.accept();assert dialog.result()==QDialog.Accepted,warnings
        saved=json.loads(json.dumps(dialog.asset))
        assert not saved["section"].get("earthwork_envelope_only")
        assert saved["section"]["inner_diameter"]==saved["section"]["hydraulic_inner_diameter_m"]==.9
        assert pipe_specs(saved["section"],require_material=True)[0]["inner_diameter"]==pytest.approx(.8)
        reopened=AssetParameterDialog(saved)
        try:
            assert float(reopened.pipe_table.item(0,2).text())==50
            reopened.accept();assert reopened.result()==QDialog.Accepted,warnings
            structure=section_structure(reopened.asset,elevation=8.)
            assert structure["materials"]["pipe_wall"].area>0
        finally:reopened.close()
    finally:dialog.close();app.processEvents()


@pytest.mark.parametrize("value",["0","nan"])
def test_exterior_only_rejects_nonpositive_or_nonfinite_outside_diameter(dialog_ui,value):
    _,warnings=dialog_ui;dialog=AssetParameterDialog(envelope_pipe())
    try:
        dialog.pipe_table.setItem(0,1,QTableWidgetItem(value));dialog.accept()
        assert dialog.result()!=QDialog.Accepted and warnings and "施工外径" in warnings[-1]
    finally:dialog.close()


def test_exterior_only_caption_and_saved_dxf_show_outside_diameter_without_placeholder_inner_wall(tmp_path):
    asset=envelope_pipe();_,payload=calculate_workbench(terrain(),network([asset],10.),accuracy=FIXED)
    sample=payload["sections"][0];detail=_normal_pipe_detail(sample)
    for section,is_detail in ((sample,False),(detail,True)):
        _,notes=_caption(section,payload,payload["rows"][0],asset,50.,detail=is_detail)
        text="\n".join(notes)
        assert "施工外径0.900m" in text and "球墨铸铁" in text and "轴▽8.000" in text
        assert "仅计管外土方（不计管材）" in text and "内径0.900" not in text and "壁厚0" not in text
        assert len(notes)<=5
        assert "m^2" not in text and "本详图不另计" not in text and "历史材料工程量" not in text
    target=tmp_path/"outside-only.dxf"
    audit=save_dxf(payload,target,include_plan=False,include_profile=False)
    saved=ezdxf.readfile(target)
    text="\n".join(e.plain_text() for layout in saved.layouts for e in layout.query("MTEXT"))
    assert "施工外径0.900m" in text and "仅计管外土方（不计管材）" in text
    assert "内径0.900" not in text and "壁厚0" not in text
    assert len(audit["dimensions"])==1
    assert audit["dimensions"][0]["measurement_m"]==pytest.approx(.9)


def test_bedding_role_pipe_base_keeps_120_degree_wrap_and_020_bottom_roundtrip(dialog_ui):
    _,warnings=dialog_ui;source=envelope_pipe()
    source["construction"]["pipe_seat"]={"enabled":True,"material_role":"bedding","support_angle":120.,"base_thickness":.2,"bottom_width":1.3}
    dialog=AssetParameterDialog(source)
    try:
        labels=[label.text() for label in dialog.findChildren(QLabel)]
        assert any("垫层包角（中心角）" in label for label in labels)
        assert not any("混凝土管座" in label for label in labels)
        assert dialog.fields["construction.pipe_seat.support_angle"].text()=="120.0"
        assert dialog.fields["construction.pipe_seat.base_thickness"].text()=="0.2"
        dialog.accept();assert dialog.result()==QDialog.Accepted,warnings
        seat=dialog.asset["construction"]["pipe_seat"]
        assert seat["material_role"]=="bedding" and seat["support_angle"]==120. and seat["base_thickness"]==.2
        reopened=AssetParameterDialog(json.loads(json.dumps(dialog.asset)))
        try:
            reopened.accept();assert reopened.result()==QDialog.Accepted,warnings
            assert reopened.asset["construction"]["pipe_seat"]["material_role"]=="bedding"
        finally:reopened.close()
    finally:dialog.close()


def test_support_chord_width_tracks_outside_diameter_and_angle_without_saving_overrides(dialog_ui):
    _,warnings=dialog_ui;source=envelope_pipe()
    source["construction"]["pipe_seat"]={"enabled":True,"material_role":"bedding","bottom_width_mode":"support_chord",
        "support_angle":120.,"base_thickness":.2,"bottom_width":1.5,"height":.5,"extension":.3}
    dialog=AssetParameterDialog(source)
    try:
        assert dialog.pipe_seat_width_hint.isReadOnly() and "0.779423" in dialog.pipe_seat_width_hint.text()
        assert all("construction.pipe_seat."+key not in dialog.fields for key in ("bottom_width","height","extension"))
        dialog.pipe_table.item(0,1).setText("0.6")
        assert "0.519615" in dialog.pipe_seat_width_hint.text()
        dialog.fields["construction.pipe_seat.support_angle"].setText("90")
        assert "0.424264" in dialog.pipe_seat_width_hint.text()
        dialog.fields["construction.pipe_seat.support_angle"].setText("120")
        dialog.accept();assert dialog.result()==QDialog.Accepted,warnings
        seat=dialog.asset["construction"]["pipe_seat"]
        assert seat["bottom_width_mode"]=="support_chord" and seat["material_role"]=="bedding"
        assert seat["support_angle"]==120. and seat["base_thickness"]==.2
        assert all(key not in seat for key in ("bottom_width","height","extension"))
        saved=dialog.asset
        _,payload=calculate_workbench(terrain(),network([saved],10.),accuracy=FIXED)
        _,notes=_caption(payload["sections"][0],payload,payload["rows"][0],saved,50.)
        text="\n".join(notes)
        assert "包角垫层120°" in text and "管底下厚0.200m" in text and "侧边竖直" in text
        assert "管外工作面左0.800/右0.800m" in text
        assert "自动派生" not in text and "D×sin" not in text and len(notes)<=5
    finally:dialog.close()


def test_bedding_angle_and_under_pipe_base_thickness_are_user_inputs_and_reopen(dialog_ui):
    _,warnings=dialog_ui;source=envelope_pipe()
    source["construction"]["pipe_seat"]={"enabled":True,"material_role":"bedding","bottom_width_mode":"support_chord",
        "support_angle":120.,"base_thickness":.2}
    dialog=AssetParameterDialog(source)
    try:
        labels=[label.text() for label in dialog.findChildren(QLabel)]
        assert any(label.startswith("垫层包角（中心角） °") for label in labels)
        assert any(label.startswith("管外底以下垫层厚度 m") for label in labels)
        dialog.fields["construction.pipe_seat.support_angle"].setText("110")
        dialog.fields["construction.pipe_seat.base_thickness"].setText("0.25")
        dialog.accept();assert dialog.result()==QDialog.Accepted,warnings
        assert {"construction.pipe_seat.support_angle","construction.pipe_seat.base_thickness"}<=set(dialog.changed_paths)
        reopened=AssetParameterDialog(json.loads(json.dumps(dialog.asset)))
        try:
            assert reopened.fields["construction.pipe_seat.support_angle"].text()=="110.0"
            assert reopened.fields["construction.pipe_seat.base_thickness"].text()=="0.25"
            reopened.accept();assert reopened.result()==QDialog.Accepted,warnings
            assert reopened.asset["construction"]["pipe_seat"]["support_angle"]==110.
            assert reopened.asset["construction"]["pipe_seat"]["base_thickness"]==.25
        finally:reopened.close()
    finally:dialog.close()


@pytest.mark.parametrize("diameter,width",[(.9,2.5),(.6,2.2)])
def test_full_trench_bedding_width_follows_outside_diameter_and_both_workspaces_on_save_reopen(dialog_ui,diameter,width):
    app,warnings=dialog_ui;source=envelope_pipe()
    source["section"]["outer_diameter"]=diameter
    source["construction"]["working_space_reference"]="occupancy"
    source["construction"]["pipe_seat"]={"enabled":True,"material_role":"bedding","bottom_width_mode":"trench_bottom",
        "support_angle":120.,"base_thickness":.2,"bottom_width":9.,"height":.8,"extension":4.}
    before=deepcopy(source);dialog=AssetParameterDialog(source)
    try:
        assert dialog.pipe_seat_width_hint.isReadOnly() and f"{width:.6f}" in dialog.pipe_seat_width_hint.text()
        assert any("垫层铺满槽底工作面" in label.text() for label in dialog.findChildren(QLabel))
        assert any("从管外壁起" in label.text() for label in dialog.findChildren(QLabel))
        assert dialog.combos["construction.pipe_seat.side_boundary_mode"].currentData()=="excavation"
        assert "左右两侧三角形" in dialog.pipe_seat_side_hint.text()
        assert "槽底宽" in dialog.pipe_seat_width_hint.text() and "全宽" not in dialog.pipe_seat_width_hint.text()
        assert all("construction.pipe_seat."+key not in dialog.fields for key in ("bottom_width","height","extension"))
        dialog.pipe_table.item(0,1).setText("1.1")
        assert "2.700000" in dialog.pipe_seat_width_hint.text()
        dialog.fields["construction.working_space_left"].setText("0.95")
        assert "2.850000" in dialog.pipe_seat_width_hint.text()
        dialog.fields["construction.working_space_right"].setText("1.05")
        assert "3.100000" in dialog.pipe_seat_width_hint.text()
        dialog.fields["construction.pipe_seat.support_angle"].setText("110")
        dialog.fields["construction.pipe_seat.base_thickness"].setText("0.25")
        assert "3.100000" in dialog.pipe_seat_width_hint.text()
        dialog.accept();assert dialog.result()==QDialog.Accepted,warnings
        saved=json.loads(json.dumps(dialog.asset));seat=saved["construction"]["pipe_seat"]
        assert seat["bottom_width_mode"]=="trench_bottom" and seat["support_angle"]==110. and seat["base_thickness"]==.25
        assert seat["side_boundary_mode"]=="excavation"
        assert all(key not in seat for key in ("bottom_width","height","extension"))
        assert saved["construction"]["working_space_reference"]=="pipe_outer"
        reopened=AssetParameterDialog(saved)
        try:
            assert "3.100000" in reopened.pipe_seat_width_hint.text()
            assert reopened.fields["construction.pipe_seat.support_angle"].text()=="110.0"
            assert reopened.fields["construction.pipe_seat.base_thickness"].text()=="0.25"
            assert reopened.combos["construction.pipe_seat.side_boundary_mode"].currentData()=="excavation"
            reopened.accept();assert reopened.result()==QDialog.Accepted,warnings
            assert reopened.asset["construction"]["pipe_seat"]==seat
        finally:reopened.close()
        assert source==before
    finally:dialog.close();app.processEvents()


@pytest.mark.parametrize("side_mode",["excavation","vertical"])
def test_full_trench_bedding_notes_survive_real_section_dxf_save_reopen(tmp_path,side_mode):
    asset=envelope_pipe()
    asset["construction"].update(bedding_thickness=0.,bedding_extension=0.,
        pipe_seat={"enabled":True,"material_role":"bedding","bottom_width_mode":"trench_bottom",
                   "support_angle":120.,"base_thickness":.2,"side_boundary_mode":side_mode})
    _,payload=calculate_workbench(terrain(),network([asset],10.),accuracy=FIXED)
    sample=payload["sections"][0]
    _,notes=_caption(sample,payload,payload["rows"][0],asset,50.)
    text="\n".join(notes)
    assert "槽底宽2.500m" in text
    assert "包角垫层120°" in text and "管底下厚0.200m" in text
    assert "D×sin" not in text and "无外伸" not in text
    assert "全宽" not in text
    if side_mode=="excavation":
        assert "侧边沿挖坡" in text and "计入垫层" not in text
    else:
        assert "侧边竖直" in text and "历史" not in text
    assert len(notes)<=5
    target=tmp_path/"full-trench-bedding.dxf"
    save_dxf(payload,target,include_plan=False,include_profile=False)
    saved=ezdxf.readfile(target)
    text="\n".join(e.plain_text() for layout in saved.layouts for e in layout.query("MTEXT"))
    assert "槽底宽2.500m" in text
    assert "管外工作面左0.800/右0.800m" in text
    assert ("侧边沿挖坡" in text)==(side_mode=="excavation")


def test_explicit_historical_vertical_bedding_can_be_preserved_or_switched_to_excavation(dialog_ui):
    _,warnings=dialog_ui;source=envelope_pipe()
    source["construction"]["pipe_seat"]={"enabled":True,"material_role":"bedding","bottom_width_mode":"trench_bottom",
        "side_boundary_mode":"vertical","support_angle":120.,"base_thickness":.2}
    dialog=AssetParameterDialog(source)
    try:
        mode=dialog.combos["construction.pipe_seat.side_boundary_mode"]
        assert mode.currentData()=="vertical"
        assert "历史竖直侧边" in dialog.pipe_seat_side_hint.text()
        assert "三角形" not in dialog.pipe_seat_width_hint.toolTip()
        assert "2.500000" in dialog.pipe_seat_width_hint.text()
        dialog.accept();assert dialog.result()==QDialog.Accepted,warnings
        assert dialog.asset["construction"]["pipe_seat"]["side_boundary_mode"]=="vertical"
        reopened=AssetParameterDialog(json.loads(json.dumps(dialog.asset)))
        try:
            mode=reopened.combos["construction.pipe_seat.side_boundary_mode"]
            mode.setCurrentIndex(mode.findData("excavation"))
            assert "左右两侧三角形" in reopened.pipe_seat_side_hint.text()
            assert "左右两侧三角形" in reopened.pipe_seat_width_hint.toolTip()
            assert "2.500000" in reopened.pipe_seat_width_hint.text()
            reopened.accept();assert reopened.result()==QDialog.Accepted,warnings
            assert reopened.asset["construction"]["pipe_seat"]["side_boundary_mode"]=="excavation"
        finally:reopened.close()
    finally:dialog.close()


def test_concrete_seat_does_not_acquire_bedding_excavation_boundary_default(dialog_ui):
    _,warnings=dialog_ui;source=envelope_pipe()
    source["construction"]["pipe_seat"]={"enabled":True,"material_role":"concrete","bottom_width_mode":"trench_bottom",
        "support_angle":120.,"base_thickness":.2}
    dialog=AssetParameterDialog(source)
    try:
        assert "construction.pipe_seat.side_boundary_mode" not in dialog.combos
        assert "三角形" not in dialog.pipe_seat_width_hint.toolTip()
        dialog.accept();assert dialog.result()==QDialog.Accepted,warnings
        assert "side_boundary_mode" not in dialog.asset["construction"]["pipe_seat"]
        assert dialog.asset["construction"]["pipe_seat"]["material_role"]=="concrete"
    finally:dialog.close()
