"""Saved editable section and quantity exports preserve simplified geology scope."""
from copy import deepcopy
import csv

import ezdxf
from openpyxl import load_workbook
import pytest
from shapely.geometry import box,mapping

from 土石方计算.io.section_exporter import METHOD,export_section_result
from 土石方计算.io.workbench_drawings import geometry_items,save_dxf,save_xlsx


def result_fixture(*,mixed=False,layered=True):
    quantities={"excavation_volume":80.,"backfill_volume":0.,"embankment_volume":0.,"total_fill_volume":0.}
    rows=[];sections=[];segments=[]
    for index,aid in enumerate(("A","B") if mixed else ("A",)):
        active=layered and aid=="A"
        row={"asset_id":aid,"name":aid,"section_type":"rectangular_channel","station_start":0.,"station_end":10.,**quantities}
        segment={**row,"mid_station":5.,"length":10.}
        if active:
            row.update(overburden_volume=40.,bedrock_volume=40.)
            segment.update(overburden_volume=40.,bedrock_volume=40.)
        elif mixed:
            row["unclassified_excavation_volume"]=80.
            segment["unclassified_excavation_volume"]=80.
        rows.append(row);segments.append(segment)
        for station in (0.,5.,10.):
            section={"section_id":f"{aid}-{station}","asset_id":aid,"station":station,
                     "design_elevation":8.,"center_xy":[station,index*50.],"tangent":[1.,0.],
                     "ground_points":[[-2.,10.],[2.,10.]],
                     "roles":{"excavation":{"area":8.,"weighted_area":8.,"geometry":mapping(box(-2,8,2,10))}},
                     "construction_geometry":{},"structure_geometry":{}}
            if active:
                section["geology"]={"mode":"surface_thickness","thickness":1.,"interface_points":[[-2.,9.],[2.,9.]],
                    "source":"user_assumed_vertical_thickness","slopes":{"overburden":{"left":1.5,"right":2.},"bedrock":{"left":.5,"right":.75}}}
                for role,geometry in (("overburden",box(-2,9,2,10)),("bedrock",box(-2,8,2,9))):
                    section["roles"][role]={"area":4.,"weighted_area":4.,"first_moment_u":0.,"geometry":mapping(geometry)}
            elif mixed:
                # Mixed runs may carry empty layer roles for integration.
                for role in ("overburden","bedrock"):
                    section["roles"][role]={"area":0.,"geometry":mapping(box(0,0,0,0))}
            sections.append(section)
    result={"status":"READY","converged":True,"method":METHOD,"input_hash":"layered-export-fixture",
            "inputs":{"network":{"assets":deepcopy(rows)}},"rows":rows,"sections":sections,"segments":segments,
            **{key:value*len(rows) for key,value in quantities.items()}}
    if layered:
        result.update(overburden_volume=40.,bedrock_volume=40.,layered_excavation_scope={
            "layered_asset_ids":["A"],"unlayered_asset_ids":["B"] if mixed else [],"complete":not mixed})
    if mixed:result["unclassified_excavation_volume"]=80.
    return result


def test_saved_DXF_retains_two_material_regions_and_editable_vertical_offset_interface(tmp_path):
    source=result_fixture(mixed=True);before=deepcopy(source);path=tmp_path/"分层断面.dxf"
    audit=save_dxf(source,path,include_plan=False,include_profile=True)
    saved=ezdxf.readfile(path)
    assert source==before and audit["saved_reopened"] and audit["audit_errors"]==0
    hatches=list(saved.modelspace().query("HATCH"))
    assert {h.dxf.layer for h in hatches}>={"覆盖层开挖（简化）","基岩开挖（简化）","天然开挖"}
    assert saved.layers.get("覆盖层开挖（简化）").dxf.color!=saved.layers.get("基岩开挖（简化）").dxf.color
    for view in audit["sections"]:
        group=[e for e in saved.modelspace() if e.get_xdata("QX_DRAWING_VIEW")[0].value==view["view_id"]]
        interfaces=[e for e in group if e.dxftype()=="LWPOLYLINE" and e.dxf.layer=="简化基覆界面"]
        assert bool(interfaces)==(view["asset_id"]=="A")
        if interfaces:
            coordinates=list(interfaces[0].get_points("xy"));ox,oy=view["model_offset"]
            assert coordinates[0]==pytest.approx((-2+ox,9+oy))
            assert coordinates[-1]==pytest.approx((2+ox,9+oy))
            assert not interfaces[0].closed
    text="\n".join(e.plain_text() for layout in saved.layouts if layout.name!="Model" for e in layout.query("MTEXT"))
    assert "假定分界：地表下1.000m" in text and "覆盖层挖坡 左1:1.5 右1:2" in text
    assert "未分层" in text
    assert "挖方子项：" not in text and "本断面未设简化分层" not in text
    assert "简化基覆界面" in audit["profile"][0]["drawn_levels"]


def test_mixed_XLSX_keeps_parent_total_layer_scope_and_unlayered_values(tmp_path):
    source=result_fixture(mixed=True);before=deepcopy(source);path=tmp_path/"分层工程量.xlsx"
    audit=save_xlsx(source,path);saved=load_workbook(path,data_only=True)
    try:
        assert source==before and audit["numeric_quantities_verified"]
        summary={row[0].value:row[1].value for row in saved["工程量汇总"].iter_rows(min_row=2)}
        assert summary["天然开挖"]==160.
        assert summary["覆盖层开挖（简化）"]+summary["基岩开挖（简化）"]+summary["未分层挖方"]==160.
        assert "两层小计仅覆盖已设分层对象" in summary["简化分层计量范围"]
        header=[c.value for c in saved["分项工程量"][1]]
        assert saved["分项工程量"].cell(3,header.index("覆盖层开挖（简化）m³")+1).value is None
        assert saved["分项工程量"].cell(3,header.index("未分层挖方m³")+1).value==80.
        area_header=[c.value for c in saved["断面面积"][1]]
        assert saved["断面面积"].cell(2,area_header.index("假定覆盖层竖直厚度m")+1).value==1.
    finally:saved.close()


@pytest.mark.parametrize("table",["assets","sections","segments"])
def test_three_CSV_tables_include_layer_scope_without_summing_subitems_twice(tmp_path,table):
    source=result_fixture(mixed=True);path=tmp_path/(table+".csv")
    export_section_result(source,path,table=table)
    with path.open(encoding="utf-8-sig",newline="") as stream:rows=list(csv.reader(stream))
    assert rows[1][1]=="160.0"
    assert "未分层挖方" in rows[0] and "覆盖层开挖（简化）" in rows[0]
    assert rows[6][0]=="简化分层及计量范围"
    assert "用户输入的竖直覆盖层厚度" in rows[6][1] and "1个未分层对象" in rows[6][1]
    assert "不重复累加" in rows[6][1]
    if table=="sections":assert "假定覆盖层竖直厚度 m" in rows[7]


def test_legacy_exports_do_not_add_layer_columns_or_hide_excavation(tmp_path):
    source=result_fixture(layered=False);path=tmp_path/"legacy.xlsx"
    save_xlsx(source,path);saved=load_workbook(path,data_only=True)
    try:
        assert "简化" not in " ".join(str(c.value) for c in saved["分项工程量"][1])
        assert saved["断面面积"].max_column==9
        assert any(role=="excavation" for role,_,_ in geometry_items(source["sections"][0]))
    finally:saved.close()


def test_network_CSV_entry_preserves_dynamic_layer_quantities(tmp_path):
    from 土石方计算.io.network_exporter import export_network_result
    source=result_fixture(mixed=True);source.pop("method");path=tmp_path/"network.csv"
    export_network_result(source,path)
    with path.open(encoding="utf-8-sig",newline="") as stream:rows=list(csv.reader(stream))
    assert rows[0][-3:]==["覆盖层开挖（简化） m³","基岩开挖（简化） m³","未分层挖方 m³"]
    assert rows[1][-3:]==["40.0","40.0","80.0"]
    assert rows[-1][0]=="简化分层及计量范围"
