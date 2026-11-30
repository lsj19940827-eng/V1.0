"""Actual terrain chooses construction on the unchanged user station grid."""
from copy import deepcopy

import numpy as np
import pytest
from shapely.geometry import box

from 土石方计算.models.terrain import TINModel
from 土石方计算.services.contracts import ConstructionInputError
from 土石方计算.services.network_alignment import build_ip_alignment
from 土石方计算.services.network_section_calculator import calculate_network_sections, _integrate_endpoint_components
from 土石方计算.services.section_geometry import section_structure, add_foundation_materials
from 土石方计算.services.section_terrain_variants import (
    classify_terrain_case, terrain_variant_asset, clip_fill_contact_components, selector_metrics,
)


def mortar(contact=False):
    return {"component_id": "mortar", "name": "砂浆", "material": "mortar", "grade": "M10",
        "unit": "m3", "geometry_kind": "outer_offset_layer", "offset_m": 0., "thickness_m": .02,
        **({"placement_condition": "on_fill_contact_only"} if contact else {})}


def membrane():
    return {"component_id": "membrane", "name": "防渗膜", "material": "membrane", "grade": "复合膜",
        "unit": "m2", "geometry_kind": "outer_surface", "offset_m": 0.}


def source():
    from test_channel_crown_excavation import channel
    asset = channel("u_channel")
    asset.update(asset_id="u", name="U形明渠", kind="open_channel", station_start=0., station_end=40.,
        profile_points=[{"station": 0., "elevation": 0.}, {"station": 40., "elevation": 0.}])
    asset["section_scheme_terrain_variants"] = {
        "cut": {"fields": {"section.component_specs": [membrane()], "section.material_grade": "C20"}},
        "mixed": {"fields": {"section.component_specs": [mortar(True), membrane()], "section.material_grade": "C25"}},
        "fill": {"fields": {"section.component_specs": [], "section.material_grade": "C30"}}}
    return {"route_id": "route", "alignment": build_ip_alignment([{"x":0.,"y":0.},{"x":40.,"y":0.}]), "assets": [asset]}


def ground():
    # At 0m: above the crown, at 20m: within the section, at 40m: below its base.
    xs=(-20.,0.,20.,40.,60.)
    points=np.array([[x,y,3.-x*.1] for x in xs for y in (-100.,100.)])
    triangles=np.array([[2*i,2*i+2,2*i+3] if side==0 else [2*i,2*i+3,2*i+1]
        for i in range(len(xs)-1) for side in (0,1)])
    return TINModel(points,triangles)


@pytest.mark.parametrize("height,expected", [(3.,"cut"),(1.,"mixed"),(-1.,"fill")])
def test_terrain_classification_uses_whole_permanent_envelope(height,expected):
    result=classify_terrain_case(box(-1,0,1,2),[(-2.,height),(2.,height)])
    assert result["code"]==expected and result["source"]=="actual_terrain"
    assert result["below_ground_area_m2"]+result["above_ground_area_m2"]==pytest.approx(4.)


def test_hillside_classification_and_missing_terrain_are_explicit():
    assert classify_terrain_case(box(-1,0,1,2),[(-2.,5.),(2.,-3.)])["code"]=="mixed"
    with pytest.raises(ConstructionInputError,match="缺测"):
        classify_terrain_case(box(-1,0,1,2),[(-2.,3.),(0.,float("nan")),(2.,3.)])


def test_batch_uses_only_fixed_stations_but_all_terrain_materials_and_grades(monkeypatch):
    from 土石方计算.services.network_section_calculator import _Sections
    network=source();before=deepcopy(network["assets"])
    seen=[];original=_Sections.exact
    def exact(self,part,station,side="right"):
        seen.append(station)
        return original(self,part,station,side)
    monkeypatch.setattr(_Sections,"exact",exact)
    result=calculate_network_sections(ground(),network,sampling_mode="fixed",profile_step=20.,
        overlap_policy="independent_sections",max_refinements=0)
    assert seen==[0.,20.,40.]
    assert [row["station"] for row in result.sections]==[0.,20.,40.]
    assert [row["terrain_case"]["code"] for row in result.sections]==["cut","mixed","fill"]
    assert [row["effective_asset"]["section"]["material_grade"] for row in result.sections]==["C20","C25","C30"]
    assert network["assets"]==before
    by_grade={item["grade"]:item for item in result.quantity_items if item["component_id"]=="concrete"}
    assert set(by_grade)=={"C20","C25","C30"}
    assert all(row["method"]=="actual_terrain_variant_material_average_end_sections" for row in result.quantity_items)
    # Only the mixed endpoint has mortar; each adjoining cell contributes half.
    middle=next(row for row in result.sections if row["terrain_case"]["code"]=="mixed")
    mortar_rate=next(row["rate"] for row in middle["quantity_components"] if row["component_id"]=="mortar")
    assert next(row["quantity"] for row in result.quantity_items if row["component_id"]=="mortar")==pytest.approx(20.*mortar_rate)


def test_explicit_user_values_take_priority_over_automatic_construction():
    asset=source()["assets"][0]
    asset["section_scheme_user_overrides"]={"section.material_grade":"用户C40"}
    asset["drawing_user_overrides"]={"section.material_grade":"用户C45"}
    chosen=terrain_variant_asset(asset,"mixed")
    assert chosen["section"]["material_grade"]=="用户C45"
    assert "material_grade" not in asset["section"]


def test_fill_source_conflict_blocks_until_confirmation_instead_of_zeroing_materials():
    network=source()
    network["assets"][0]["section_scheme_terrain_variants"]["fill"]["required_fields"]=["section.fill_membrane_confirmed"]
    with pytest.raises(ConstructionInputError,match="缺少已确认参数"):
        terrain_variant_asset(network["assets"][0],"fill")
    network["assets"][0]["section_scheme_user_overrides"]={"section.fill_membrane_confirmed":True}
    assert terrain_variant_asset(network["assets"][0],"fill")["section"]["fill_membrane_confirmed"] is True


def test_saved_fill_choices_drive_actual_components_and_cannot_be_boolean_only():
    from 土石方计算.services.section_scheme_catalog import load_section_schemes
    scheme=next(s for s in load_section_schemes() if s["scheme_id"]=="mp_u_family")
    asset=source()["assets"][0]
    asset["section_scheme_binding"]={"scheme_snapshot":scheme}
    asset["section_scheme_terrain_variants"]=scheme["terrain_variants"]
    asset["section_scheme_user_overrides"]={"section.fill_membrane_confirmed":True}
    with pytest.raises(ConstructionInputError,match="缺少已确认参数"):
        terrain_variant_asset(asset,"fill")
    asset["section_scheme_user_overrides"]["section.fill_membrane_mode"]="with_membrane"
    chosen=terrain_variant_asset(asset,"fill")
    assert {c["unit"] for c in chosen["section"]["component_specs"]}=={"m2","m3"}
    asset["section_scheme_user_overrides"]["section.fill_membrane_mode"]="without_membrane"
    assert terrain_variant_asset(asset,"fill")["section"]["component_specs"]==[]


def test_mixed_mortar_is_clipped_to_fill_contact_but_membrane_remains_complete():
    asset=terrain_variant_asset(source()["assets"][0],"mixed")
    structure=add_foundation_materials(section_structure(asset),asset["construction"])
    before=structure["component_regions"]["mortar"]["geometry"].area
    membrane_length=structure["component_surfaces"]["membrane"]["geometry"].length
    clipped=clip_fill_contact_components(structure,[(-100.,1.),(100.,1.)])
    after=clipped["component_regions"]["mortar"]["geometry"].area
    assert 0 < after < before
    assert clipped["component_regions"]["mortar"]["geometry"].bounds[1]>=1.-1e-9
    assert clipped["component_surfaces"]["membrane"]["geometry"].length==membrane_length
    assert structure["component_regions"]["mortar"]["geometry"].area==before
    assert clipped["measured"].area==pytest.approx(after)


def test_nonautomatic_assets_still_reject_discrete_material_changes():
    item={"component_id":"mortar","unit":"m3","material":"mortar","grade":"M10","rate":1.}
    with pytest.raises(ConstructionInputError,match="突变"):
        _integrate_endpoint_components([[item],[]],20.,{"asset_id":"manual"},0.,20.)


def test_drop_selector_measures_actual_permanent_slope_toe_not_channel_edge():
    asset={"section_type":"rectangular_channel","section":{},"construction":{
        "bank_top_width_left":.5,"bank_top_width_right":.5,"bank_slope_left":1.,"bank_slope_right":1.},
        "section_scheme_terrain_variants":{"mixed":{"fields":{},"selectors":[
            {"metric":"max_outer_drop_m","min":0,"max":6,"max_inclusive":True,"fields":{"section.material_grade":"C25"}},
            {"metric":"max_outer_drop_m","min":6,"min_inclusive":False,"fields":{"section.material_grade":"C30"}}]}}}
    structure={"outer":box(-1,0,1,2),"occupancy":box(-1,0,1,2)}
    result=selector_metrics(asset,structure,{"code":"mixed"},[(-100.,23.),(100.,-27.)])
    assert result["max_outer_drop_m"]==pytest.approx(35/6)
    # At the channel's outer edge the apparent drop is only4.25m.
    assert result["max_outer_drop_m"]>4.25
    selected=terrain_variant_asset(asset,result)
    assert selected["section"]["material_grade"]=="C25"
    result["max_outer_drop_m"]=6.
    assert terrain_variant_asset(asset,result)["section"]["material_grade"]=="C25"
    result["max_outer_drop_m"]=6.001
    assert terrain_variant_asset(asset,result)["section"]["material_grade"]=="C30"


def test_cover_threshold_and_selector_cache_use_actual_centre_ground():
    from test_fixed_spacing_sections import source as culvert_source
    network=culvert_source(40.)
    asset=network["assets"][0]
    asset["section_scheme_selectors"]=[
        {"metric":"cover_depth_m","max":2.,"max_inclusive":False,"fields":{"section.material_grade":"C25"}},
        {"metric":"cover_depth_m","min":2.,"fields":{"section.material_grade":"C30"}}]
    # Culvert roof is9.2m. Ground falls12 ->10m: cover2.8 ->0.8m.
    terrain=TINModel(np.array([[-10.,-50.,12.5],[50.,-50.,9.5],[50.,50.,9.5],[-10.,50.,12.5]]),
        np.array([[0,1,2],[0,2,3]]))
    result=calculate_network_sections(terrain,network,sampling_mode="fixed",profile_step=20.,overlap_policy="independent_sections")
    assert [s["effective_asset"]["section"]["material_grade"] for s in result.sections]==["C30","C25","C25"]
    assert [s["terrain_case"]["cover_depth_m"] for s in result.sections]==pytest.approx([2.8,1.8,.8])
    assert {row["grade"] for row in result.quantity_items if row["component_id"]=="concrete"}=={"C25","C30"}
