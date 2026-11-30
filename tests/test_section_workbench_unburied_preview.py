"""Unburied geometry viewing has no construction or quantity side effects."""
from copy import deepcopy
import json
import math
import threading

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from shapely.geometry import shape

from test_section_workbench_ui import ui, terrain_file, inputs, wait_for
from 土石方计算.services.design_profiles import normalize_design_profile, evaluate_pipe_axis
from 土石方计算.services.section_geometry import section_structure
from 土石方计算.services.network_alignment import NetworkAlignment
from 土石方计算.services.unburied_preview import (
    preview_unburied_section, preview_unburied_profile,
)


def source(mode="elevated", *, unknown=False, curved=False):
    value=inputs(True);network=value["networks"][0];asset=network["assets"][0]
    asset["construction"]={"installation_mode":mode,"burial_mode":"actual_axis",
                           "encasement":{"enabled":True,"top_thickness":99.}}
    if unknown:
        asset["section"].pop("material",None)
        for p in asset["section"]["pipes"]:p.pop("material",None)
    if curved:
        asset["design_profile"]={"reference":"pipe_axis","elements":[
            {"kind":"arc","station_start":100.,"station_end":105.,"center_station":105.,
             "center_elevation":25.,"radius":6.5,"branch":-1},
            {"kind":"line","station_start":105.,"station_end":110.,"z_start":18.5,"slope":.25}]}
    else:
        asset["design_profile"]=normalize_design_profile([
            {"station":100.,"elevation":12.},{"station":110.,"elevation":14.5}],reference="pipe_axis")
    return value,network,asset


@pytest.mark.parametrize("mode",["exposed","elevated","above_ground","open"])
def test_unburied_view_uses_real_tilted_pipe_without_any_foundation_or_quantity(mode):
    _,network,asset=source(mode);before=deepcopy(asset);plan=network["alignment"].to_dict()
    r=preview_unburied_section(network,asset,105.,arc_segments=32)
    expected=section_structure(asset,elevation=13.25,slope=.25,station=105.,arc_segments=256)
    assert shape(r["structure_geometry"]["outer"]).equals_exact(expected["outer"],1e-12)
    assert r["center_xy"]==[5.,0.] and r["structure_geometry"]["pipe_centers"]==[[0.,13.25]]
    assert r["structure_geometry"]["pipes"][0]["outer_top"]==pytest.approx(13.25+.6*math.hypot(1,.25))
    assert r["quantity_status"]=="not_calculated" and r["not_in_quantity"]
    assert r["roles"]==r["construction_geometry"]==r["structure_geometry"]["materials"]=={}
    assert r["material_areas"] is None and not any(k.endswith("volume") for k in r)
    assert "concrete_normal_area" not in r["structure_geometry"]["pipes"][0]
    assert "未计土方/基础" in r["message"]
    assert asset==before and network["alignment"].to_dict()==plan
    json.dumps(r,allow_nan=False)


def test_unknown_material_and_lining_stay_unknown_not_legacy_concrete_recommendation():
    _,network,asset=source(unknown=True)
    asset["section"]["pipes"][0].update(lining_thickness=.05,outer_diameter=1.3)
    asset["section"]["outer_diameter"]=1.3
    r=preview_unburied_section(network,asset,105.)
    p=r["structure_geometry"]["pipes"][0]
    assert p["material"] is None and p["lining_material"] is None
    assert p["material_category"]==p["lining_material_category"]=="unknown"
    assert p["material_source"]=="unknown"
    assert r["structure_geometry"]["materials"]=={} and r["material_areas"] is None
    assert "未明确" in r["message"] and "preview_unknown_material" not in json.dumps(r)


def test_true_vertical_arc_unequal_common_bottom_and_two_limits_survive_display_samples():
    _,network,asset=source(curved=True)
    asset["section"]={"pipes":[{"inner_diameter":1.,"wall_thickness":.1,"material":"steel"},
                               {"inner_diameter":2.,"wall_thickness":.2,"material":"concrete"}],"pipe_spacing":.5}
    asset["design_profile"]["elements"][0]["radius"]=8.
    asset["design_profile"]["elements"][1]["z_start"]=17.
    before=deepcopy(asset)
    records=preview_unburied_profile(network,asset,station=103.123)
    same=[r for r in records if r["station"]==105.]
    assert {r["side"] for r in same}=={"left","right"}
    assert {r["vertical_slope"] for r in same}=={0.,.25}
    r=next(r for r in records if r["station"]==103.123)
    actual=r["structure_geometry"]["pipes"]
    for i,p in enumerate(actual):
        assert p["axis_elevation"]==pytest.approx(evaluate_pipe_axis(asset,p["outer_diameter"]/2,.6,103.123)[0])
    assert [p["outer_bottom"] for p in actual]==pytest.approx([actual[0]["outer_bottom"]]*2)
    assert asset==before and all(not any(k.endswith("volume") for k in r) for r in records)


@pytest.mark.parametrize("change,error",[("missing_spacing","净距"),("missing_profile","外推"),("unknown_reference","高程基准")])
def test_missing_real_data_is_rejected_without_guessed_pipe_placement_or_axis(change,error):
    _,network,asset=source()
    if change=="missing_spacing":
        asset["section"]["pipes"]*=2;asset["section"].pop("pipe_spacing")
    elif change=="missing_profile":asset["design_profile"]["elements"][0]["station_end"]=105.
    else:asset["design_profile"]["reference"]="water_surface"
    before=deepcopy(asset)
    with pytest.raises(ValueError,match=error):preview_unburied_section(network,asset,105.)
    assert asset==before


def test_current_query_button_shows_unburied_section_and_profile_without_terrain_or_quantity_backend(ui,monkeypatch):
    from 土石方计算.services import workbench_calculator as core
    app,create,_,warnings=ui;value,_,_=source(unknown=True,curved=True)
    monkeypatch.setattr(core,"prepare_workbench_inputs",lambda *_a,**_kw:pytest.fail("preview entered quantity preparation"))
    panel=create();panel._inputs=value;panel._refresh_assets()
    monkeypatch.setattr(panel,"_ensure_tin",lambda *_a,**_kw:pytest.fail("structure-only view loaded terrain"))
    panel.station_spin.setValue(103.123);QTest.mouseClick(panel.query_button,Qt.LeftButton)
    wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._records[0]["preview_kind"]=="unburied_pipe"
    assert "未计土方/基础" in panel.section_label.text() and "m²" not in panel.section_label.text()
    assert panel._result is None and not panel._valid and not panel.file_delivery_button.isEnabled()
    panel.view_combo.setCurrentIndex(panel.view_combo.findData("profile"));app.processEvents()
    labels={line.get_label() for line in panel.figure.axes[0].lines}
    assert {"管1管轴","管1外管顶","管1外管底"}<=labels
    assert "未计土方/基础" in panel.figure.axes[0].get_title()
    assert panel._section_groups=={} and not warnings
    assert "preview_kind" not in json.dumps(panel.to_project_dict(),default=str)


def mixed_ready(ui,terrain_file):
    app,create,_,warnings=ui;panel=create();value=inputs();extra,network,asset=source()
    network["network_id"]="P";asset["asset_id"]="P";value["networks"].append(network)
    panel._inputs=value;panel._refresh_assets();panel.load_terrain_path(terrain_file)
    wait_for(app,lambda:not panel.runner.isRunning())
    QTest.mouseClick(panel.calculate_button,Qt.LeftButton);wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._valid and not warnings,panel.messages.toPlainText()
    panel.table.selectRow(1);panel.station_spin.setValue(105.)
    return panel


def test_viewing_excluded_pipe_preserves_formal_result_export_and_saved_quantity_records(ui,terrain_file,tmp_path):
    app,_,_,warnings=ui;panel=mixed_ready(ui,terrain_file)
    result=deepcopy(panel._result);groups=deepcopy(panel._section_groups)
    QTest.mouseClick(panel.query_button,Qt.LeftButton);wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._records[0]["quantity_status"]=="not_calculated"
    assert panel._result==result and panel._section_groups==groups
    assert panel._valid and panel.file_delivery_button.isEnabled()
    assert panel.file_delivery_button.text()=="打开成果目录"
    target=tmp_path/"formal-excluded-pipe.xlsx";panel.export_to(target);wait_for(app,lambda:not panel.runner.isRunning())
    assert target.is_file() and panel._result==result and not warnings
    saved=panel.to_project_dict()
    assert saved["last_result"]==result and "preview_kind" not in json.dumps(saved,default=str)


def test_cancelled_or_late_preview_never_applies_to_changed_source(ui,monkeypatch):
    from 土石方计算.services import unburied_preview as service
    app,create,releases,_=ui;value,_,asset=source();entered=threading.Event();gate=threading.Event();releases.append(gate)
    original=service.preview_unburied_profile
    def blocked(*args,**kwargs):entered.set();gate.wait(5);return original(*args,**kwargs)
    monkeypatch.setattr(service,"preview_unburied_profile",blocked)
    panel=create();panel._inputs=value;panel._refresh_assets();panel.station_spin.setValue(105.)
    QTest.mouseClick(panel.query_button,Qt.LeftButton);wait_for(app,entered.is_set)
    asset["design_profile"]=normalize_design_profile([{"station":100.,"elevation":30.},{"station":110.,"elevation":30.}],reference="pipe_axis")
    gate.set();wait_for(app,lambda:not panel.runner.isRunning())
    assert not panel._records and not panel._result
    entered.clear();gate.clear();QTest.mouseClick(panel.query_button,Qt.LeftButton);wait_for(app,entered.is_set)
    QTest.mouseClick(panel.cancel_button,Qt.LeftButton);gate.set();wait_for(app,lambda:not panel.runner.isRunning())
    assert not panel._records and not panel._result and not panel._valid


def helix_source(direction=1, *, grade=1., join=False):
    value,network,asset=source()
    radius=10.
    if join:
        elements=[{"kind":"line","station_start":100.,"station_end":105.,"length":5.,
                   "start_xy":[0.,0.],"end_xy":[5.,0.],"tangent_angle":0.},
                  {"kind":"arc","station_start":105.,"station_end":110.,"length":5.,
                   "start_xy":[5.,0.],"end_xy":[5+10*math.sin(.5),10-10*math.cos(.5)],
                   "center_xy":[5.,10.],"radius":radius,"start_angle":-math.pi/2,"sweep_angle":.5}]
    else:
        elements=[{"kind":"arc","station_start":100.,"station_end":110.,"length":10.,
                   "start_xy":[radius,0.],"end_xy":[radius*math.cos(1.),direction*radius*math.sin(1.)],
                   "center_xy":[0.,0.],"radius":radius,"start_angle":0.,"sweep_angle":float(direction)}]
    network["alignment"]=NetworkAlignment(elements,[],start_station=100.)
    asset["section"]={"pipes":[{"inner_diameter":1.,"outer_diameter":1.2,"wall_thickness":.1,"material":"steel","offset":-1.},
                               {"inner_diameter":2.,"outer_diameter":2.4,"wall_thickness":.2,"material":"concrete","offset":1.}],
                      "pipe_spacing":.2}
    asset["design_profile"]={"reference":"pipe_axis","elements":[{"kind":"line","station_start":100.,
        "station_end":110.,"z_start":12.,"slope":grade}]}
    return value,network,asset


def helix_height(radius,pipe_plan_radius,grade_per_route,radius_route=10.):
    """Independent radial slice of a circular disk normal to a true helix.

    Its Frenet disk meets the station plane at angle t determined by y=0.
    Maximize the actual z; a tangent-cylinder ellipse is not this reference.
    """
    h=grade_per_route*radius_route;speed=math.hypot(pipe_plan_radius,h)
    def level(phi):
        sn,cs=math.sin(phi),math.cos(phi)
        t=math.atan2(radius*h/speed*sn,pipe_plan_radius-radius*cs)
        return h*t+radius*pipe_plan_radius/speed*sn
    left,right=0.,math.pi
    for _ in range(100):
        a=left+(right-left)/3;b=right-(right-left)/3
        if level(a)<level(b):left=a
        else:right=b
    return level((left+right)/2)


@pytest.mark.parametrize("direction",[1,-1])
def test_unburied_horizontal_arc_grade_uses_actual_helix_and_keeps_first_real_axis(direction):
    _,network,asset=helix_source(direction);before=deepcopy(asset)
    record=preview_unburied_section(network,asset,105.,arc_segments=1024)
    pipes=record["structure_geometry"]["pipes"]
    h=[helix_height(p["outer_diameter"]/2,10.+direction*p["offset"],1.) for p in pipes]
    assert pipes[0]["axis_elevation"]==17.
    assert [p["actual_plan_grade"] for p in pipes]==pytest.approx([1/(1+.1*direction*p["offset"]) for p in pipes])
    assert all(p["section_model"]=="finite_helix_normal_disk_radial_cut" for p in pipes)
    support=17.-h[0]
    assert [p["outer_bottom"] for p in pipes]==pytest.approx([support,support],abs=2e-6)
    assert [p["outer_top"] for p in pipes]==pytest.approx([support+2*x for x in h],abs=2e-6)
    assert pipes[1]["axis_elevation"]==pytest.approx(support+h[1],abs=2e-6)
    assert record["roles"]==record["structure_geometry"]["materials"]=={} and record["material_areas"] is None
    assert not any(k.endswith("volume") for k in record)
    assert asset==before


def test_unburied_horizontal_curve_with_zero_grade_retains_original_values():
    _,network,asset=helix_source(grade=0.)
    record=preview_unburied_section(network,asset,105.)
    old=section_structure(asset,elevation=12.,slope=0.,station=105.,arc_segments=256)
    assert shape(record["structure_geometry"]["outer"]).equals_exact(old["outer"],0.)
    assert shape(record["structure_geometry"]["net_void"]).equals_exact(old["net_void"],0.)
    assert record["structure_geometry"]["pipe_centers"]==old["pipe_centers"]
    assert [[p[k] for k in ("axis_elevation","outer_bottom","outer_top")] for p in record["structure_geometry"]["pipes"]]==[
        [p[k] for k in ("axis_elevation","outer_bottom","outer_top")] for p in old["pipes"]]


def test_plan_primitive_join_keeps_both_curvatures_and_actual_profile_levels():
    _,network,asset=helix_source(join=True)
    records=preview_unburied_profile(network,asset,station=105.,arc_segments=1024)
    limits={r["side"]:r for r in records if r["station"]==105.}
    assert set(limits)=={"left","right"}
    assert limits["left"]["curvature_right"]==0. and limits["right"]["curvature_right"]==-.1
    left,right=[limits[side]["structure_geometry"]["pipes"][0] for side in ("left","right")]
    assert left["axis_elevation"]==right["axis_elevation"]==17.
    assert left["outer_top"]==pytest.approx(17.+.6*math.sqrt(2.))
    assert right["outer_top"]==pytest.approx(17.+helix_height(.6,9.,1.),abs=2e-6)
    assert right["outer_top"]-left["outer_top"]>.04


def test_unburied_simultaneous_true_vertical_arc_and_horizontal_arc_is_explicitly_unsupported():
    _,network,asset=helix_source();_,_,curved=source(curved=True)
    asset["design_profile"]=deepcopy(curved["design_profile"]);before=deepcopy(asset)
    with pytest.raises(ValueError) as failure:preview_unburied_section(network,asset,103.)
    assert "竖" in str(failure.value) and "水平" in str(failure.value)
    assert asset==before


def test_query_button_longitudinal_view_uses_real_plan_curve_top_bottom_without_quantity(ui,monkeypatch):
    from 土石方计算.services import workbench_calculator as core
    app,create,_,warnings=ui;value,_,_=helix_source(join=True)
    monkeypatch.setattr(core,"prepare_workbench_inputs",lambda *_a,**_kw:pytest.fail("preview entered quantity preparation"))
    panel=create();panel._inputs=value;panel._refresh_assets()
    monkeypatch.setattr(panel,"_ensure_tin",lambda *_a,**_kw:pytest.fail("unburied profile loaded terrain"))
    panel.station_spin.setValue(105.);QTest.mouseClick(panel.query_button,Qt.LeftButton)
    wait_for(app,lambda:not panel.runner.isRunning())
    assert panel._records[0]["structure_geometry"]["pipes"][0]["outer_top"]==pytest.approx(17.+helix_height(.6,9.,1.),abs=2e-5)
    panel.view_combo.setCurrentIndex(panel.view_combo.findData("profile"));app.processEvents()
    top=next(line for line in panel.figure.axes[0].lines if line.get_label()=="管1外管顶")
    same=[z for x,z in zip(top.get_xdata(),top.get_ydata()) if x==105.]
    assert len(same)==2 and same[1]-same[0]>.04
    assert panel._result is None and panel._section_groups=={} and not panel._valid
    assert not panel.file_delivery_button.isEnabled()
    assert "未计土方/基础" in panel.figure.axes[0].get_title() and not warnings
