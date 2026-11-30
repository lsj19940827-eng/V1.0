"""Independent section areas for source pipe beds and replacement foundations."""
from copy import deepcopy
import math

import pytest

from 土石方计算.services.section_geometry import section_structure, add_foundation_materials


def pipe():
    return {"section_type":"circular_siphon","kind":"siphon","workbench_geometry":True,
        "section":{"inner_diameter":1.4,"outer_diameter":1.65,"wall_thickness":.125,"material":"concrete"}}


def test_c15_bed_and_c10_blinding_use_distinct_materials_and_real_seat_bottom():
    body=section_structure(pipe(),elevation=10.,arc_segments=256)
    c={"bedding_reference":"pipe_seat_bottom","bedding_thickness":.1,"bedding_extension":.2,
        "pipe_seat":{"bottom_width_mode":"inner_diameter_offset","extension":.3,"base_thickness":.3,
            "support_angle":120,"separate_material":True,"material":"concrete","grade":"C15"}}
    result=add_foundation_materials(deepcopy(body),c)
    bed=result["component_regions"]["pipe_seat"]["geometry"]
    pad=result["materials"]["bedding"]
    assert bed.bounds[0]==pytest.approx(-1.)
    assert bed.bounds[2]==pytest.approx(1.)
    assert pad.area==pytest.approx(2.4*.1)
    assert pad.bounds[3]==pytest.approx(bed.bounds[1])
    assert pad.intersection(bed).area==0
    assert result["materials"]["concrete"].area==pytest.approx(body["materials"]["concrete"].area)
    # Circular segment below the 120-degree chord, subtracted from the bed box.
    r=.825;angle=math.radians(120)
    expected=2*(.3+r*(1-math.cos(angle/2)))-r*r/2*(angle-math.sin(angle))
    assert bed.area==pytest.approx(expected,abs=.0003)


def test_soft_foundation_replacement_is_measured_below_existing_materials():
    result=add_foundation_materials(section_structure(pipe(),elevation=10),{
        "bedding_thickness":.2,"bedding_extension":.1,"working_space_left":.5,"working_space_right":.7,
        "foundation_replacement":{"thickness":.6,"material":"rockfill","width_reference":"excavation_bottom"}})
    region=result["component_regions"]["foundation_replacement"]["geometry"]
    assert region.area==pytest.approx((1.65+.2+.5+.7)*.6)
    assert region.bounds[3]==pytest.approx(10-.825-.2)
    assert region.intersection(result["materials"]["bedding"]).area==0
    assert result["occupancy"].bounds[1]==pytest.approx(10-.825-.2-.6)


def test_pipe_bed_width_follows_current_outer_diameter_and_source_side_distance():
    result=add_foundation_materials(section_structure(pipe(),elevation=0),{
        "pipe_seat":{"bottom_width_mode":"support_chord_plus_sides","extension":.2,
            "base_thickness":.2,"support_angle":120}})
    assert result["measured"].bounds[2]-result["measured"].bounds[0]==pytest.approx(1.65*math.sin(math.pi/3)+.4)


def test_saved_pipe_bridge_counts_only_located_members_and_real_foundation_excavation(monkeypatch):
    from test_dedicated_structure_quantities import inputs, terrain
    from 土石方计算.services import section_scheme_bindings as bindings
    from 土石方计算.services.section_scheme_catalog import load_section_schemes
    from 土石方计算.services.workbench_calculator import calculate_workbench
    members=[{"component_id":"pier","name":"管桥墩","material":"concrete","grade":"C25",
        "station_start":4.,"station_end":6.,"width":.6,"bottom_elevation":1.,"top_elevation":4.4},
        {"component_id":"footing","name":"基础","material":"concrete","grade":"C25",
        "station_start":3.,"station_end":7.,"width":2.,"bottom_elevation":0.,"top_elevation":1.,"excavate":True}]
    source=inputs("circular_siphon",{"inner_diameter":1.,"wall_thickness":.1,"material":"steel",
        "discrete_components":members},z=5.,kind="siphon")
    chosen=next(s for s in load_section_schemes() if s["scheme_id"] == "tzk_bridge_a")
    with monkeypatch.context() as old_version:
        old_version.setattr(bindings, "is_selectable_section_scheme", lambda *_: True)
        saved=bindings.apply_section_scheme(source,route_id="n",asset_id="dedicated",scheme=chosen,station_start=0,station_end=10)
    data=bindings.replay_section_schemes(source,saved)
    _,payload=calculate_workbench(terrain(2.),data,accuracy={"profile_step":10.})
    pier=next(item for item in payload["quantity_items"] if item["component_id"]=="pier")
    assert pier["quantity"]==pytest.approx(.6*3.4*2)
    assert payload["excavation_volume"]>0
    assert payload["section_scheme_binding_validation"]["valid"]


def test_arch_tunnel_source_blinding_is_counted_below_lining():
    from test_dedicated_structure_quantities import inputs, terrain
    from 土石方计算.services.workbench_calculator import calculate_workbench
    data=inputs("arch_tunnel",{"inner_width":2.,"inner_height":2.5,"wall_height":1.5,
        "arch_angle_degrees":180.,"lining_thickness":.3,"shotcrete_thickness":.1,
        "material_specs":{"bedding":{"material":"concrete","grade":"C25F50","name":"底板垫层"}}})
    data["networks"][0]["assets"][0]["construction"].update(
        bedding_thickness=.1,bedding_extension=0.,bedding_reference="lining_outer_bottom")
    _,payload=calculate_workbench(terrain(10.),data)
    assert payload["bedding_volume"]==pytest.approx(2.6*.1*10)
    pad=next(item for item in payload["quantity_items"] if item["component_id"]=="bedding")
    assert pad["grade"]=="C25F50"
