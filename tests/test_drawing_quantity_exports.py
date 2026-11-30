"""Drawing-bound quantities and real material outlines survive native exports."""
from copy import deepcopy
import csv
import hashlib
import json

import ezdxf
import numpy as np
from openpyxl import load_workbook
import pytest

from 土石方计算.io.workbench_drawings import (
    save_dxf,save_xlsx,NAMES,component_lines,geometry_items,
    _supplementary_export_tables,_supplementary_quantity_sheets,_verify_supplementary_hidden_records,
)
from 土石方计算.io.section_exporter import _csv,_verify_sources
from 土石方计算.models.terrain import TINModel
from 土石方计算.services import drawing_bindings as drawing
from 土石方计算.services.workbench_calculator import calculate_workbench
from test_engineering_drawing_bindings import inputs


def drawing_payload():
    value=inputs(start=3174.88,end=3197.38)
    value["networks"][0]["alignment"].elements[0]["tangent_angle"]=0.
    value["drawing_project_context"]={"project_key":"mapeng","station_mapping_confirmed":True}
    proposals=drawing.binding_candidates(value)
    chosen=[row for row in proposals if row["template_id"] in ("mp_u_lining","mp_u_half_fill")]
    report=drawing.apply_drawing_bindings(value,chosen)
    assert report["applied_count"]==2 and not report["rejected"]
    terrain=TINModel(points=np.array([[-30.,-25.,103.],[60.,-25.,103.],[60.,25.,103.],[-30.,25.,103.]]),
                     triangles=np.array([[0,1,2],[0,2,3]]))
    _,payload=calculate_workbench(terrain,value,accuracy={"profile_step":10.,"max_refinements":1})
    return payload


def test_real_template_quantities_export_mixed_units_and_exact_sources(tmp_path):
    source=drawing_payload();before=deepcopy(source)
    quantities=source["quantity_items"]
    mortar=next(item for item in quantities if item["component_id"]=="mp_m10_leveling")
    membrane=next(item for item in quantities if item["component_id"]=="mp_composite_membrane")
    assert mortar["unit"]=="m3" and mortar["grade"]=="M10" and mortar["quantity"]>0
    assert membrane["unit"]=="m2" and membrane["quantity"]>0
    path=tmp_path/"真实图纸分项量.xlsx"
    audit=save_xlsx(source,path)
    assert audit["component_units_sources_verified"] and audit["drawing_binding_count"]==2
    assert source==before
    saved=load_workbook(path,read_only=True,data_only=True)
    try:
        rows=list(saved["材料构件工程量"].iter_rows(min_row=2,values_only=True))
        assert len(rows)==len(quantities)
        for item,row in zip(quantities,rows):
            assert row[4]==item["component_id"] and row[8]==pytest.approx(item["quantity"])
            assert row[9]==item["unit"] and row[15]==item["source_sha256"]
        assert saved["工程量汇总"].cell(6,2).value==pytest.approx(source["concrete_volume"])
        assert "钢筋" in str(list(saved["图纸绑定依据"].values))
        assert saved["材料构件分段明细"].max_row==sum(len(segment["quantity_items"]) for segment in source["segments"])+1
    finally:saved.close()


def test_real_mortar_layer_and_membrane_are_editable_dxf_entities_with_drawing_caption(tmp_path):
    source=drawing_payload();path=tmp_path/"真实材料断面.dxf"
    sample=source["sections"][0]
    assert any(role.startswith("component_") for role,_,_ in geometry_items(sample))
    membrane_roles={role for role,_ in component_lines(sample)}
    assert membrane_roles
    audit=save_dxf(source,path,interval=20.,include_plan=False,include_profile=False)
    assert audit["saved_reopened"] and audit["audit_errors"]==0 and audit["editable_material_holes"]
    saved=ezdxf.readfile(path)
    mortar_layers=[layer.dxf.name for layer in saved.layers if "砂浆" in layer.dxf.name]
    assert mortar_layers and any(e.dxf.layer in mortar_layers for e in saved.modelspace().query("HATCH"))
    membrane_layers={NAMES[role] for role in membrane_roles}
    membrane_entities=[e for e in saved.modelspace().query("LWPOLYLINE") if e.dxf.layer in membrane_layers]
    assert membrane_entities and all(not entity.closed for entity in membrane_entities)
    assert not any(e.dxf.layer in membrane_layers for e in saved.modelspace().query("HATCH"))
    notes="\n".join(e.text for layout in saved.layouts if layout.name!="Model" for e in layout.query("MTEXT"))
    assert "M10砂浆" in notes and "0.020m" in notes
    assert "两布一膜" in notes and "0.5mm" in notes
    assert "图纸构造来源" not in notes and "新增材料断面" not in notes and "展开长" not in notes


def test_csv_retains_mixed_unit_totals_and_section_measures(tmp_path):
    source=drawing_payload()
    extra=[item for item in source["quantity_items"] if item["component_id"] not in {"concrete","bedding"}]
    for table in ("assets","segments","sections"):
        path=tmp_path/f"{table}.csv"
        audit=_csv(source,path,table)
        with path.open(encoding="utf-8-sig",newline="") as stream:
            rows=list(csv.reader(stream))
        assert audit["saved_record_count_exact"]
        for header,item in zip(rows[0][-len(extra):],extra):
            assert {"m3":"m³","m2":"m²"}[item["unit"]] in header
        assert [float(value) for value in rows[1][-2:]]==pytest.approx([item["quantity"] for item in extra])
        records=source["rows"] if table=="assets" else source[table]
        for saved,record in zip(rows[7:],records):
            items=record["quantity_components" if table=="sections" else "quantity_items"]
            expected=[next(item for item in items if item["component_id"]==component["component_id"])
                      for component in extra]
            key="section_measure" if table=="sections" else "quantity"
            assert [float(value) for value in saved[-2:]]==pytest.approx([item[key] for item in expected])
        if table=="sections":
            for header,item in zip(rows[6][-len(extra):],extra):
                assert ("断面积m²" if item["unit"]=="m3" else "铺设展开长m") in header


def test_export_checks_compiled_resource_bytes_instead_of_parent_drawing_digest(tmp_path):
    path=tmp_path/"catalog.json"
    path.write_text('{"compiled":"evidence"}',encoding="utf8")
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    resource={"path":str(path),"sha256":digest,"source_sha256":"a"*64,"role":"drawing_catalog"}
    payload={"inputs":{"workbench":{"input_files":[resource]}}}
    _verify_sources(payload)
    # A legacy source record without an explicit file digest remains checked.
    _verify_sources({"inputs":{"workbench":{"input_files":[{"path":str(path),"source_sha256":digest}]}}})
    path.write_text('{"compiled":"changed"}',encoding="utf8")
    with pytest.raises(ValueError,match="改变"):
        _verify_sources(payload)


def frame_height_payload(bearing_layer="weak", *, weathering=True):
    """Small saved-result fixture; no geotechnical design data are inferred."""
    ground=100.
    top=109.4
    layer_top=98. if bearing_layer=="strong" else 95.
    foundation_bottom=layer_top-.7
    foundation_top=foundation_bottom+1.
    record={"component_id":"TEST-column", "station":110., "xy":[10.,2.],
        "inner_invert_elevation":110., "terrain_elevation":ground,
        "invert_to_column_top_m":.6, "top_elevation":top,
        "bottom_elevation":foundation_top,"height_m":top-foundation_top,
        "formula":"柱高=柱顶高程-基础顶高程"}
    if weathering:
        record.update(foundation_mode="weathering",geology_method="surface_vertical_offset",
            bearing_layer=bearing_layer,
            weathering_foundation={"bearing_layer":bearing_layer,
                "strong_top_depth_m":2. if bearing_layer=="strong" else None,
                "strong_bottom_depth_m":5.,"weak_bottom_depth_m":9. if bearing_layer=="strong" else None,
                "embedment_m":.7,"foundation_thickness_m":1.},
            strong_top_elevation=98. if bearing_layer=="strong" else None,
            strong_bottom_elevation=95.,weak_top_elevation=95.,
            weak_bottom_elevation=91. if bearing_layer=="strong" else None,
            bearing_layer_top_elevation=layer_top,
            bearing_layer_bottom_elevation=95. if bearing_layer=="strong" else None,
            foundation_bottom_elevation=foundation_bottom,foundation_top_elevation=foundation_top,
            foundation_geometry_modeled=False,
            height_basis_scope="仅在各柱位核对所选持力层区间，未做基础承载力设计。")
    else:
        record.update(foundation_top_offset_m=.2,bottom_elevation=100.2,height_m=9.2)
    member={"component_id":"TEST-column","name":"TEST左柱","width":.4,"station_start":109.75,"station_end":110.25}
    section={"discrete_components":[member],
        "aqueduct_frame_layout":{"generated_snapshot":{"source_basis":{"TEST":"saved evidence"},"columns":[record]}}}
    return {"test_only":True,"rows":[],"sections":[],"segments":[],"quantity_items":[],
        "inputs":{"workbench":{"networks":[{"route_id":"TEST-route","assets":[{"asset_id":"TEST-aqueduct","section":section}]}]}}}


@pytest.mark.parametrize("bearing_layer", ["strong","weak"])
def test_weathering_column_height_xlsx_reopens_all_adopted_interfaces_and_unknown_lower_bound(tmp_path,bearing_layer):
    source=frame_height_payload(bearing_layer)
    before=deepcopy(source)
    path=tmp_path/f"TEST-{bearing_layer}-排架基础取高.xlsx"
    audit=save_xlsx(source,path)
    assert audit["saved_reopened"] and source==before
    saved=load_workbook(path,read_only=True,data_only=True)
    try:
        values=list(saved["渡槽排架柱高"].values)
        row=dict(zip(values[0],values[1]))
        assert len(values)==2
        assert row["基础顶取高模式"]=="weathering"
        assert row["所选持力层"]=={"strong":"强风化","weak":"弱风化"}[bearing_layer]
        assert row["基础顶相对地面高差m"] is None
        assert row["强风化底距地表深度m"]==5.
        assert row["基础底进入持力层深度m"]==.7
        assert row["扩大基础总厚度m"]==1.
        assert row["基础顶高程m"]==row["柱底高程m"]
        assert row["基础顶高程m"]-row["基础底高程m"]==pytest.approx(1.)
        assert row["柱高m"]==pytest.approx(row["柱顶高程m"]-row["基础顶高程m"])
        if bearing_layer=="weak":
            for key in ("强风化顶距地表深度m","弱风化底距地表深度m","强风化顶高程m","弱风化底高程m","所选持力层底高程m"):
                assert row[key] is None
        else:
            assert row["强风化顶距地表深度m"]==2.
            assert row["所选持力层顶高程m"]==98.
            assert row["所选持力层底高程m"]==95.
        assert "用户假定" in row["界面假定及取高校核范围"]
        assert "未校核全基础范围" in row["界面假定及取高校核范围"]
        assert "未自动生成扩大基础实体" in row["界面假定及取高校核范围"]
    finally:
        saved.close()


def test_offset_frame_export_keeps_original_evidence_and_leaves_weathering_fields_empty():
    tables=_supplementary_export_tables(frame_height_payload(weathering=False))
    _title,headers,rows=next(table for table in tables if table[0]=="渡槽排架柱高")
    row=dict(zip(headers,rows[0]))
    assert row["基础顶相对地面高差m"]==.2
    assert row["柱底高程m"]==100.2 and row["柱高m"]==9.2
    assert row["基础顶取高模式"]=="offset"
    assert all(value is None for value in rows[0][19:])


@pytest.mark.parametrize("bearing_layer", ["strong","weak"])
def test_weathering_column_dxf_preserves_full_hidden_evidence_without_text_only_sheets(tmp_path,bearing_layer):
    source=frame_height_payload(bearing_layer)
    before=deepcopy(source)
    doc=ezdxf.new("R2018")
    original_layouts=list(doc.layouts.names())
    audit=_supplementary_quantity_sheets(doc,source,420.,297.)
    assert audit["layouts"]==[] and audit["texts"]==[] and source==before
    assert list(doc.layouts.names())==original_layouts
    path=tmp_path/f"TEST-{bearing_layer}-附属取高.dxf"
    doc.saveas(path)
    saved=ezdxf.readfile(path)
    assert not saved.audit().errors
    assert list(saved.layouts.names())==original_layouts
    assert not any(layout.query("MTEXT") for layout in saved.layouts)
    _verify_supplementary_hidden_records(saved,audit)
    assert audit["saved_hidden_records_exact"]
    directory,record_name=audit["hidden_record_path"]
    record=saved.rootdict[directory][record_name]
    adopted=json.loads("".join(tag.value for tag in record.tags))
    table=next(value for value in adopted["tables"] if value["title"]=="渡槽排架柱高")
    row=dict(zip(table["headers"],table["records"][0]))
    assert row["所选持力层"]==("强风化" if bearing_layer=="strong" else "弱风化")
    assert row["基础顶高程m"]==row["柱底高程m"]
    assert row["基础顶高程m"]-row["基础底高程m"]==pytest.approx(1.)
    assert row["基础底进入持力层深度m"]==.7
    assert "用户假定" in row["界面假定及取高校核范围"]
    if bearing_layer=="weak":assert row["所选持力层底高程m"] is None


def test_supplementary_dxf_large_hidden_record_survives_unicode_chunks_and_detects_loss(tmp_path):
    source=frame_height_payload()
    section=source["inputs"]["workbench"]["networks"][0]["assets"][0]["section"]
    column=section["aqueduct_frame_layout"]["generated_snapshot"]["columns"][0]
    member=section["discrete_components"][0]
    names=[];columns=[];members=[]
    for index in range(30):
        name=f"第{index+1:02d}排左柱（河谷段扩大基础部位）"+"详细部位名称"*6
        names.append(name)
        columns.append({**column,"component_id":f"TEST-column-{index}","station":110.+index})
        members.append({**member,"component_id":f"TEST-column-{index}","name":name})
    section["aqueduct_frame_layout"]["generated_snapshot"]["columns"]=columns
    section["discrete_components"]=members
    source["quantity_items"]=[{"support_row_id":"TEST-support","component_id":"slope_shotcrete",
        "asset_name":"河谷两岸支护","name":"喷射混凝土","quantity":12.3456789,"unit":"m3",
        "formula":"单侧长度×侧数×每延米用量","input_snapshot":{"type":"D","length_m":20.,"side_count":2,
            "per_m_items":[{"name":"网筋","quantity_per_m":.42,"unit":"kg"}],"scope":"未校核全基础范围"}}]
    doc=ezdxf.new("R2018")
    audit=_supplementary_quantity_sheets(doc,source,210.,148.)
    assert not audit["layouts"] and not audit["texts"]
    path=tmp_path/"TEST大于16KB隐藏依据.dxf"
    doc.saveas(path)
    saved=ezdxf.readfile(path)
    assert not saved.audit().errors
    _verify_supplementary_hidden_records(saved,audit)
    assert audit["saved_hidden_records_exact"]
    record=saved.entitydb[audit["hidden_record_handle"]]
    assert record.dxftype()=="XRECORD" and record.xdata is None
    assert all(tag.code==1 and len(tag.value.encode("utf8"))<=240 for tag in record.tags)
    encoded="".join(tag.value for tag in record.tags)
    assert len(encoded.encode("utf8"))>16*1024
    content=json.loads(encoded)
    assert all(name in encoded for name in names)
    assert content["support_quantity_items"]==source["quantity_items"]
    assert content["tables"]==[{"title":title,"headers":headers,"records":rows}
        for title,headers,rows in _supplementary_export_tables(source)]
    assert not any(name.startswith("附属计量") for name in saved.layouts.names())
    assert not any(layout.query("MTEXT") for layout in saved.layouts)
    record.reset(record.tags[:-1])
    with pytest.raises(ValueError,match="隐藏记录"):
        _verify_supplementary_hidden_records(saved,audit)


