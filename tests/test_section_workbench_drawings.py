"""Saved editable drawing truth: viewport scale, islands and domain scaffolds."""
from copy import deepcopy
import json
import math

import ezdxf
import numpy as np
import pytest
from shapely.geometry import box, mapping
from shapely.ops import unary_union

from 土石方计算.io.workbench_drawings import (save_dxf,geometry_items,section_limits,
                                             construction_lines,longitudinal_values)


def payload(width=4.,name="真实几何验收"):
    outer=box(-1.2,7.8,1.2,9.2);void=box(-1.,8.,1.,9.)
    excavation=box(-width/2,7.7,width/2,10.)
    bedding=box(-1.4,7.7,1.4,7.8)
    asset={"asset_id":"A","name":name,"section_type":"rectangular_culvert",
           "kind":"culvert","station_start":0.,"station_end":10.,
           "section":{"inner_width":2.,"inner_height":1.,"wall_thickness":.2,"base_thickness":.2,"roof_thickness":.2},
           "construction":{"bedding_thickness":.1,"bedding_extension":.2,"excavation_slope_left":1.,"excavation_slope_right":1.,"bank_slope_left":1.5,"bank_slope_right":1.5}}
    sections=[]
    for i,station in enumerate([0.,5.,10.]):
        sections.append({"section_id":f"s{i}","asset_id":"A","station":station,"design_elevation":8.,
                         "center_xy":[station,0.],"tangent":[1.,0.],"ground_points":[[-width/2,10.],[width/2,10.]],
                         "domain":mapping(box(-width/2,-90.,width/2,110.)),
                         "construction_geometry":{"excavation":mapping(box(-width/2,7.7,width/2,110.)),"target":mapping(box(-1.5,-90.,1.5,9.2))},
                         "structure_geometry":{"outer":mapping(outer),"net_void":mapping(void),"materials":{"concrete":mapping(outer.difference(void)),"bedding":mapping(bedding)}},
                         "roles":{"excavation":{"area":excavation.area,"geometry":mapping(excavation)},"backfill":{"area":2.,"geometry":mapping(excavation.difference(outer.union(bedding)))},"embankment":{"area":0.,"geometry":mapping(box(0,0,0,0))}},
                         "material_areas":{"concrete":None,"bedding":None}})
    return {"sections":sections,"rows":[asset],"assets":[asset],"inputs":{"network":{"assets":[asset]}},"test_only":True,"input_hash":"immutable-design-input","excavation_volume":excavation.area*10,"backfill_volume":20.,"embankment_volume":0.,"total_fill_volume":20.,"concrete_volume":None,"bedding_volume":None}


def test_actual_domain_caps_never_control_bounds_or_become_closed_construction_lines():
    s=payload()["sections"][0]
    assert section_limits(s)==pytest.approx((-4.,4.,7.7,10.))
    lines=construction_lines(s)
    assert lines
    assert all(7.3<=line[:,1].min()<=line[:,1].max()<=10.4 for line in lines)
    assert all(not np.array_equal(line[0],line[-1]) for line in lines)
    assert not any(role=="construction" for role,_,_ in geometry_items(s))


@pytest.mark.parametrize("paper,ratio",[("A3",0),("A3",50),("A1",100)])
def test_saved_viewports_match_real_physical_ratio_and_cover_every_view(tmp_path,paper,ratio):
    source=payload();before=deepcopy(source);path=tmp_path/f"{paper}_{ratio}.dxf"
    audit=save_dxf(source,path,paper=paper,scale=ratio)
    saved=ezdxf.readfile(path)
    assert source==before
    assert audit["saved_no_overlap"] and audit["audit_errors"]==0
    for record in audit["viewports"]:
        vp=saved.entitydb[record["handle"]]
        assert 1000*vp.dxf.view_height/vp.dxf.height==pytest.approx(record["scale"],rel=1e-12)
    for view in audit["sections"]+audit["detail_views"]:
        visible=unary_union([box(*record["model_visible_bounds"]) for record in audit["viewports"] if record["view_id"]==view["view_id"]])
        assert visible.buffer(1e-7).covers(box(*view["bounds"]))
    assert all(e.dxf.char_height>=2.5 for layout in saved.layouts if layout.name!="Model" for e in layout.query("MTEXT"))


def test_default_cross_and_longitudinal_saved_actual_scale_is_1000(tmp_path):
    path=tmp_path/"default_1000.dxf"
    audit=save_dxf(payload(),path,include_plan=False)
    assert all(view["scale"]==1000 for view in audit["sections"])
    assert all(view["saved_actual_scale"]==pytest.approx(1000) for view in audit["viewports"] if view["view_id"].endswith(":cross"))
    assert all(view["horizontal_scale"]==view["vertical_scale"]==1000 and view["saved_geometry_exact"] for view in audit["profile"])
    saved=ezdxf.readfile(path)
    ground=list(saved.layouts.get(audit["profile"][0]["layout"]).query('LWPOLYLINE[layer=="原地面"]'))
    assert len(ground)==1
    xy=list(ground[0].get_points("xy"))
    assert xy[-1][0]-xy[0][0]==pytest.approx(10.)  # 10 m is 10 mm at 1:1000.


def test_fixed_longitudinal_tiles_preserve_scale_and_complete_original_line(tmp_path):
    from shapely.geometry import LineString
    source=payload()
    for section,station,z in zip(source["sections"],[0.,500.,1000.],[10.,130.,250.]):
        section["station"]=station
        section["ground_points"]=[[-2.,z],[2.,z]]
    path=tmp_path/"long_profile_1000.dxf"
    audit=save_dxf(source,path,all_sections=True,include_plan=False)
    assert len(audit["profile"])==6
    saved=ezdxf.readfile(path);world_lines=[]
    for tile in audit["profile"]:
        assert tile["horizontal_scale"]==tile["vertical_scale"]==1000
        assert tile["saved_geometry_exact"]
        a,_=tile["station_range"];z0,_=tile["elevation_range"]
        for entity in saved.layouts.get(tile["layout"]).query('LWPOLYLINE[layer=="原地面"]'):
            xy=list(entity.get_points("xy"))
            assert all(35-1e-8<=x<=385+1e-8 and 35-1e-8<=y<=242+1e-8 for x,y in xy)
            world_lines.append(LineString([(a+x-35,z0+y-35) for x,y in xy]))
    original=LineString([(0.,10.),(500.,130.),(1000.,250.)])
    assert unary_union(world_lines).buffer(1e-8).covers(original)


def test_explicit_wide_section_uses_true_scale_tiles_instead_of_shrinking(tmp_path):
    source=payload(width=100.)
    audit=save_dxf(source,tmp_path/"wide.dxf",scale=50,include_profile=False,include_plan=False)
    assert any(len([v for v in audit["viewports"] if v["view_id"]==s["view_id"]])>1 for s in audit["sections"])
    assert all(v["scale"]==50 for v in audit["viewports"] if ":cross" in v["view_id"])
    for view in audit["sections"]:
        combined=unary_union([box(*v["model_visible_bounds"]) for v in audit["viewports"] if v["view_id"]==view["view_id"]])
        assert combined.buffer(1e-7).covers(box(*view["bounds"]))


def test_real_material_hatches_have_normal_island_style_and_editable_inner_paths(tmp_path):
    path=tmp_path/"holes.dxf";audit=save_dxf(payload(),path)
    saved=ezdxf.readfile(path)
    hatches=[e for e in saved.modelspace().query("HATCH") if e.dxf.layer=="结构混凝土"]
    assert hatches and all(e.dxf.hatch_style==0 for e in hatches)
    assert all(len(e.paths.paths)==2 for e in hatches)
    for hatch in hatches:
        assert hatch.paths.paths[0].path_type_flags&1
        assert not hatch.paths.paths[1].path_type_flags&1
    assert audit["material_hole_count"]==len(hatches)
    assert audit["editable_material_holes"]


@pytest.mark.parametrize("ratio,section_layout", [
    (1000, "overview"), (50, "overview"), (1000, "pages"), (50, "pages"),
    (1000, None),
])
def test_saved_section_hatches_keep_half_mm_paper_spacing(tmp_path, ratio, section_layout):
    path = tmp_path / "section_hatch_spacing.dxf"
    options = {"concise": True, "section_layout": section_layout} if section_layout else {}
    audit = save_dxf(payload(), path, scale=ratio, sections_only=True, **options)
    if section_layout is None:
        assert audit["detail_views"]
    scales = {view["view_id"]: view["scale"] for view in audit["sections"] + audit["detail_views"]}

    saved = ezdxf.readfile(path)
    hatches = saved.modelspace().query("HATCH")
    assert {hatch.get_xdata("QX_DRAWING_VIEW")[0].value for hatch in hatches} == set(scales)
    for hatch in hatches:
        view_id = hatch.get_xdata("QX_DRAWING_VIEW")[0].value
        assert hatch.dxf.pattern_name == "ANSI31"
        line, = hatch.pattern.lines
        angle = math.radians(line.angle)
        spacing_m = abs(line.offset.y * math.cos(angle) - line.offset.x * math.sin(angle))
        assert spacing_m * 1000 / scales[view_id] == pytest.approx(0.5, abs=1e-8)


def test_long_titles_are_wrapped_not_unbounded_text_entities(tmp_path):
    source=payload(name="山区复杂渠道施工断面"*18)
    path=tmp_path/"long_title.dxf";save_dxf(source,path)
    saved=ezdxf.readfile(path)
    titles=[e for layout in saved.layouts if layout.name!="Model" for e in layout.query("MTEXT") if "山区" in e.text]
    assert titles and all(e.dxf.width<420 and e.dxf.char_height>=2.5 for e in titles)
    assert all("\\P" in e.text for e in titles)


def test_longitudinal_and_plan_use_actual_saved_heights_and_world_projection(tmp_path):
    source=payload();path=tmp_path/"geometry.dxf";audit=save_dxf(source,path)
    levels=longitudinal_values(source["sections"][0])
    assert levels["outer_top"]==pytest.approx(9.2)
    assert levels["outer_bottom"]==pytest.approx(7.8)
    assert levels["bedding_bottom"]==pytest.approx(7.7)
    assert levels["finished"]==pytest.approx(9.2)
    assert "结构外顶" in audit["profile"][0]["drawn_levels"]
    assert "完成面" in audit["profile"][0]["drawn_levels"]
    assert audit["plan"]["ground_point_count"]==6
    assert audit["plan"]["generated_surface"] is False
    assert audit["plan"]["ground_height_label_count"]>0
    assert audit["plan"]["saved_point_xyz_exact"]
    assert audit["plan"]["saved_plan_all_geometry_covered"]
    saved=ezdxf.readfile(path)
    assert len([e for e in saved.modelspace().query("POINT") if e.dxf.layer=="地形剖切点"])==6
    assert all(e.dxf.location.z==10. for e in saved.modelspace().query("POINT") if e.dxf.layer=="地形剖切点")
    plan=audit["plan"]
    world=[np.array(tuple(e.dxf.location)[:2])-np.asarray(plan["model_xy_origin"])+np.asarray(plan["world_xy_origin"]) for e in saved.modelspace().query("POINT") if e.dxf.layer=="地形剖切点"]
    assert np.allclose(sorted(map(tuple,world)),[(0.,-2.),(0.,2.),(5.,-2.),(5.,2.),(10.,-2.),(10.,2.)],atol=1e-8,rtol=0)
    assert len([e for e in saved.modelspace().query("LWPOLYLINE") if e.dxf.layer=="断面位置"])==3


def test_non_concrete_pipe_wall_is_not_relabelled_concrete():
    s=payload()["sections"][0]
    s["structure_geometry"]["materials"]={"pipe_wall":s["structure_geometry"]["materials"]["concrete"]}
    assert any(role=="pipe_wall" for role,_,fill in geometry_items(s) if fill)
    assert not any(role=="concrete" for role,_,fill in geometry_items(s) if fill)


def test_saved_cjk_ttf_and_dimension_numbers_are_clear_of_structure(tmp_path):
    path=tmp_path/"dimension_text.dxf";audit=save_dxf(payload(),path)
    saved=ezdxf.readfile(path)
    assert saved.styles.get("中文").dxf.font=="simhei.ttf"
    assert audit["text_unicode_saved_verified"]
    for view in audit["detail_views"]:
        ox,oy=view["model_offset"];horizontal=[]
        for dim in saved.modelspace().query("DIMENSION"):
            if dim.get_xdata("QX_DRAWING_VIEW")[0].value!=view["view_id"]:continue
            texts=list(saved.blocks[dim.dxf.geometry].query("MTEXT"))
            assert texts and any(c.isdigit() for c in texts[0].plain_text())
            assert "m" in texts[0].plain_text()
            assert texts[0].dxf.char_height==pytest.approx(2.5*view["scale"]/1000)
            if dim.dxf.angle==0:
                # Both numbers stay below the actual outer floor, rather than
                # the TTC/default-dimgap failure that moved them into concrete.
                assert texts[0].dxf.insert.y<7.8+oy
                horizontal.append(texts[0].dxf.insert.y)
        assert len(horizontal)==2
        assert abs(horizontal[0]-horizontal[1])>=3*2.5*view["scale"]/1000


def test_every_real_excavation_grade_and_bench_is_labelled(tmp_path):
    from shapely.geometry import Polygon
    source=payload(width=10.)
    for section in source["sections"]:
        trench=Polygon([(-2,7.7),(2,7.7),(5,10.7),(5,110),(-5,110),(-5,10.7),(-4,9.7),(-3,9.7),(-2,7.7)])
        section["construction_geometry"]["excavation"]=mapping(trench)
        section["roles"]["excavation"]={"area":trench.intersection(box(-5,0,5,10.7)).area,"geometry":mapping(trench.intersection(box(-5,0,5,10.7)))}
    path=tmp_path/"grades.dxf";save_dxf(source,path)
    texts=[e.dxf.text for e in ezdxf.readfile(path).modelspace().query("TEXT")]
    assert any("挖坡1:0.5"==text for text in texts)
    assert any("挖坡1:1"==text for text in texts)
    assert any("马道宽1.000m"==text for text in texts)
    assert any("工作面" in text for text in texts)


def test_plan_retains_exact_source_arc_instead_of_chord_between_selected_sections(tmp_path):
    import math
    source=payload()
    e={"kind":"arc","start_xy":[0.,0.],"end_xy":[10.,10.],"center_xy":[0.,10.],"radius":10.,"start_angle":-math.pi/2,"sweep_angle":math.pi/2,"station_start":0.,"station_end":math.pi*5,"length":math.pi*5}
    source["inputs"]["network"]["alignment"]={"elements":[e]}
    path=tmp_path/"analytic_arc.dxf";audit=save_dxf(source,path)
    arcs=list(ezdxf.readfile(path).modelspace().query("ARC"))
    assert len(arcs)==1 and arcs[0].dxf.radius==10.
    assert arcs[0].dxf.start_angle==pytest.approx(-90.)
    assert arcs[0].dxf.end_angle==pytest.approx(0.)
    assert audit["plan"]["route_geometry_source"]=="saved_analytic_lines_and_arcs"


@pytest.mark.parametrize("large_plan",[False,True])
def test_every_saved_viewport_excludes_all_other_actual_model_groups(tmp_path,large_plan):
    from ezdxf import bbox
    source=payload(width=100.)
    if large_plan:
        source["inputs"]["network"]["alignment"]={"elements":[{"kind":"line","start_xy":[0.,0.],"end_xy":[2e6,10.]}]}
    path=tmp_path/"isolated_views.dxf"
    # A deliberately generous fixed ratio exercises blank viewport margins;
    # a long route also exercises the overview that used to see prior details.
    audit=save_dxf(source,path,scale=5000,include_profile=False)
    saved=ezdxf.readfile(path);groups={}
    for entity in saved.modelspace():
        identity=entity.get_xdata("QX_DRAWING_VIEW")[0].value
        groups.setdefault(identity,[]).append(entity)
    bounds={identity:box(e.extmin.x,e.extmin.y,e.extmax.x,e.extmax.y) for identity,values in groups.items() if (e:=bbox.extents(values,fast=True)).has_data}
    checked=audit["viewports"]+[{'handle':audit['plan']['viewport_handle'],'view_id':audit['plan']['view_id']}]
    for record in checked:
        visible=box(*saved.entitydb[record["handle"]].get_modelspace_limits())
        for identity,geometry in bounds.items():
            if identity!=record["view_id"]:assert visible.intersection(geometry).area<1e-8
    assert audit["saved_viewport_group_isolation_verified"]
    assert audit["checked_viewport_count"]==len(checked)


def test_minimal_nonredundant_arc_exports_saved_analytic_endpoints(tmp_path):
    import math
    source=payload()
    source["inputs"]["network"]["alignment"]={"elements":[{
        "kind":"arc","center_xy":[0.,0.],"radius":10.,"start_angle":0.,"sweep_angle":1.,
        "station_start":0.,"station_end":10.,"length":10.}]}
    before=deepcopy(source);path=tmp_path/"no_redundant_arc_endpoints.dxf"
    audit=save_dxf(source,path);saved=ezdxf.readfile(path)
    assert source==before and not saved.audit().errors
    arc=next(iter(saved.modelspace().query("ARC")))
    offset=np.asarray(audit["plan"]["world_xy_origin"])-audit["plan"]["model_xy_origin"]
    assert np.asarray(arc.start_point)[:2]+offset==pytest.approx([10.,0.],abs=1e-12)
    assert np.asarray(arc.end_point)[:2]+offset==pytest.approx([10*math.cos(1.),10*math.sin(1.)],abs=1e-12)
    assert audit["plan"]["saved_plan_all_geometry_covered"]


def test_generated_caption_retains_dimensions_without_area_lists(tmp_path):
    path=tmp_path/"readable_units.dxf";save_dxf(payload(),path)
    saved=ezdxf.readfile(path)
    text="".join(e.plain_text() for layout in saved.layouts if layout.name!="Model" for e in layout.query("MTEXT"))
    assert "底板t=0.200m" in text and "垫层 t=0.100m" in text
    assert "m^2" not in text and "m²" not in text and "历史材料工程量" not in text


@pytest.mark.parametrize("reference",["pipe_axis","common_outer_bottom"])
def test_actual_helix_normal_detail_keeps_real_axes_and_per_pipe_normal_dimensions(tmp_path,reference):
    import runpy
    from pathlib import Path
    m=runpy.run_path(str(Path(__file__).with_name("test_section_workbench_helical_geometry.py")))
    source=m["source"](reference=reference,grade=1.)
    _,result=m["calculate_workbench"](m["terrain"](),{"alignment":m["alignment"](),"assets":[source]},
        accuracy={"profile_step":5.,"relative_tolerance":.001,"absolute_tolerance":.01,
                  "max_refinements":3,"arc_segments":256,"lateral_step":.25})
    before=deepcopy(result);path=tmp_path/(reference+"_normal.dxf")
    audit=save_dxf(result,path);saved=ezdxf.readfile(path)
    assert result==before
    detail=audit["detail_views"][0];sample=next(s for s in result["sections"] if s["section_id"]==detail["section_id"])
    assert detail["geometry_origin"]=="per_pipe_transverse_binormal_normal_disks_saved_absolute_axis_Z"
    group=[e for e in saved.modelspace() if e.get_xdata("QX_DRAWING_VIEW")[0].value==detail["view_id"]]
    outer=[np.asarray(list(e.get_points("xy")))-detail["model_offset"] for e in group if e.dxftype()=="LWPOLYLINE" and e.dxf.layer=="结构外包"]
    outer.sort(key=lambda a:a[:,0].mean())
    for circle,center,pipe in zip(outer,sample["structure_geometry"]["pipe_centers"],sample["structure_geometry"]["pipes"]):
        assert (circle.min(axis=0)+circle.max(axis=0))/2==pytest.approx(center,abs=1e-12)
        assert circle.max(axis=0)-circle.min(axis=0)==pytest.approx([pipe["outer_diameter"]]*2,abs=1e-12)
    texts=[e.dxf.text for e in group if e.dxftype()=="TEXT"]
    for index,center in enumerate(sample["structure_geometry"]["pipe_centers"],1):
        assert f"管{index}轴▽{center[1]:.3f}" in texts
    assert not any("外顶" in text or "外底" in text or "净空顶" in text for text in texts)
    dims=sorted(e.get_measurement() for e in group if e.dxftype()=="DIMENSION")
    assert dims==pytest.approx([1.,1.2,2.,2.4],abs=1e-12)
    assert all(e.dxf.layer!="垫层" for e in group)
    page=next(v["layout"] for v in audit["viewports"] if v["view_id"]==detail["view_id"])
    caption="".join(e.plain_text() for e in saved.layouts.get(page).query("MTEXT")).replace("\n","")
    assert "各管独立法向构造" not in caption and "仅管轴标绝对高程" not in caption
    for pipe in sample["structure_geometry"]["pipes"]:
        assert f"外径{pipe['outer_diameter']:.3f}m" in caption
        assert f"内径{pipe['inner_diameter']:.3f}m" in caption
        assert f"壁厚{pipe['wall_thickness'] * 1000:g}mm" in caption
        assert f"轴▽{pipe['axis_elevation']:.3f}" in caption
    assert "结构外顶▽" not in caption and "结构外底▽" not in caption
    assert audit["editable_material_holes"] and audit["saved_viewport_group_isolation_verified"]
