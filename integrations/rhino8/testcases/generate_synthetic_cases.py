# -*- coding: utf-8 -*-
"""生成可重放的原生 Rhino 验算资料；全部参数为合成测试值。"""

from copy import deepcopy
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from 土石方计算.services.contracts import SECTION_TYPES, content_hash, validate_snapshot
from 土石方计算.services.construction_templates import apply_test_profile, prepare_assets


def build_case(section_type, *, pipe_count=1, duplicate=False, profile=None, terrain_slope=0.0):
    settings={"base_z":80.0,"clip_top_z":110.0,"section_max_spacing":5.0,"arc_segments":64,
              "linear_tolerance":0.001,"volume_absolute_tolerance":0.001,"section_relative_tolerance":0.005}
    asset={"asset_id":"synthetic-a1","name":"合成20米直线验算","kind":"open_channel"
           if section_type.endswith("channel") else "siphon" if section_type=="circular_siphon" else "culvert",
           "section_type":section_type,"section":{},"construction":{},"enabled":True,
           "alignment":{"plan_points":[{"x":0.0,"y":0.0,"station":0.0},
                                         {"x":20.0,"y":0.0,"station":20.0}],"profile_points":[]},
           "original_fields":{"source":"synthetic_only"},"test_overrides":{}}
    parameters={"profile_id":"synthetic_native_acceptance_v1","section":{"pipe_count":pipe_count}}
    if profile:
        for key,value in profile.items():
            if isinstance(value,dict):parameters.setdefault(key,{}).update(value)
            else:parameters[key]=value
    assets=apply_test_profile([asset],ground_elevations={"synthetic-a1":[100.0,100.0]},profile=parameters)
    if duplicate:
        second=deepcopy(assets[0]);second["asset_id"]="synthetic-a2";second["name"]="完全重叠对象"
        assets.append(second)
    input_digest=content_hash({"assets":assets,"settings":settings})
    assets=prepare_assets(assets,settings)
    snapshot={"schema_version":"1.0","project_id":"synthetic-native-acceptance",
              "snapshot_id":section_type+("_two_pipes" if pipe_count==2 else "")+("_overlap" if duplicate else ""),
              "input_hash":input_digest,"revisions":{"terrain":1,"alignment":1,"section":1,"construction":1},
              "coordinate_reference":{"units":"m","horizontal":"synthetic_local","vertical":"synthetic_local"},
              "terrain":{"vertices":[[-5,-60,100],[25,-60,100],[25,60,100],[-5,60,100]],
                         "faces":[[0,1,2],[0,2,3]],"source":"synthetic_flat_ground_100m"},
              "assets":assets,"settings":settings,"test_only":True}
    assert validate_snapshot(snapshot)["valid"]
    for vertex in snapshot['terrain']['vertices']:vertex[2]+=terrain_slope*vertex[1]
    section=assets[0]["geometry_sections"][0]
    domain=Polygon(section["domain"][0])
    original=domain.intersection(Polygon([(-100,80),(100,80),(100,100-100*terrain_slope),(-100,100+100*terrain_slope)]))
    excavation=original.intersection(unary_union([Polygon(r) for r in section["excavation"]]))
    retained=original.difference(excavation)
    permanent=unary_union([Polygon(r) for r in section["permanent"]+section.get("open_air",[])])
    measured=unary_union([Polygon(r) for r in section["measured"]])
    target=original if section["target_mode"]=="restore_terrain" else original.union(
        unary_union([Polygon(r) for r in section["target"]]))
    fill=target.difference(permanent.union(measured)).difference(retained)
    backfill=fill.intersection(excavation).area*20
    embankment=fill.difference(excavation).area*20
    reference_method="independent_shapely_region_boolean_area_times_20m"
    if section_type in {"circular_culvert","circular_siphon","circular_channel"} and assets[0]['construction']['installation_mode']=='buried':
        # 管为原生圆截面，解析扣除管外包，禁止使用显示用64边形作理论值。
        exact_permanent=pipe_count*math.pi*(assets[0]["outer_diameter"]/2)**2
        backfill=(excavation.area-exact_permanent-measured.area)*20
        embankment=0.0
        reference_method="analytic_pi_pipe_occupancy_and_exact_trapezoid_cut"
    expected={"cut_volume":excavation.area*20,"backfill_volume":backfill,
              "embankment_volume":embankment,"fill_volume":backfill+embankment}
    return snapshot,{"expected_totals":expected,"reference_method":reference_method,
        "length_m":20.0,"ground_elevation_m":100.0,"tolerance_relative":0.005,"tolerance_absolute_m3":0.02,
        "notes":"合成测试；并集后计量。圆弧渠/拱涵按显式折线断面，圆管用解析圆面积。完全重叠对象总量不得加倍。"}


def main():
    output=Path(__file__).resolve().parent
    manifest={"test_only":True,"cases":[]}
    specifications=[(section_type,1,False) for section_type in sorted(SECTION_TYPES)]
    specifications += [("circular_siphon",2,False),("rectangular_channel",1,True)]
    for section_type,count,duplicate in specifications:
        snapshot,reference=build_case(section_type,pipe_count=count,duplicate=duplicate)
        filename=snapshot["snapshot_id"]+".json"
        (output/filename).write_text(json.dumps(snapshot,ensure_ascii=False,indent=2),encoding="utf-8")
        manifest["cases"].append({"snapshot":filename,**reference})
    extras=[('deep_open_channel','rectangular_channel',{'open_invert_depth':3},0),
            ('pure_fill_channel','trapezoidal_channel',{'open_invert_depth':-1.5},0),
            ('cross_slope_channel','rectangular_channel',{},0.08),
            ('unlined_vertical_cut','rectangular_channel',{'open_invert_depth':3,'section':{'wall_thickness':0,'base_thickness':0},
                'construction':{'working_space_left':0,'working_space_right':0,'bedding_thickness':0,'bedding_extension':0,
                                'excavation_slope_left':0,'excavation_slope_right':0}},0),
            ('exposed_pipe','circular_siphon',{'construction':{'installation_mode':'exposed'}},0),
            ('elevated_pipe','circular_siphon',{'construction':{'installation_mode':'elevated'}},0),
            ('staged_asymmetric_cut','rectangular_culvert',{'construction':{
                'excavation_stages_left':[{'height':1,'slope':0.5,'berm_width':0.8},{'height':2,'slope':1,'berm_width':0}],
                'excavation_slope_right':0}},0)]
    for name,kind,profile,slope in extras:
        snapshot,reference=build_case(kind,profile=profile,terrain_slope=slope)
        snapshot['snapshot_id']=name
        filename=name+'.json';(output/filename).write_text(json.dumps(snapshot,ensure_ascii=False,indent=2),encoding='utf-8')
        manifest['cases'].append({'snapshot':filename,**reference})
    for count in (2,3):
        snapshot,reference=build_case('rectangular_channel');base=deepcopy(snapshot['assets'][0])
        for index in range(1,count):
            second=deepcopy(base);second['asset_id']=f'synthetic-a{index+1}';shift=10*index/(count-1)
            for point in second['alignment']['plan_points']:point['x']+=shift;point['station']+=shift
            for point in second['alignment']['profile_points']:point['station']+=shift
            for section in second['geometry_sections']:section['origin'][0]+=shift;section['station']+=shift
            second['station_start']+=shift;second['station_end']+=shift;snapshot['assets'].append(second)
        snapshot['terrain']['vertices'][1][0]=35;snapshot['terrain']['vertices'][2][0]=35
        snapshot['input_hash']=content_hash(snapshot['assets']);name=f'partial_overlap_{count}_channels'
        snapshot['snapshot_id']=name;reference['expected_totals']={k:v*1.5 for k,v in reference['expected_totals'].items()}
        reference['reference_method']='independent_constant_section_union_length_30m'
        filename=name+'.json';(output/filename).write_text(json.dumps(snapshot,ensure_ascii=False,indent=2),encoding='utf-8')
        manifest['cases'].append({'snapshot':filename,**reference})
    for kind in ('rectangular_channel','trapezoidal_channel','circular_culvert'):
        snapshot,reference=build_case(kind,profile={'open_invert_depth':0.5})
        angle=math.radians(37);c,s=math.cos(angle),math.sin(angle)
        def rotate(point, vector=False):
            x,y=point[:2]
            return [c*x-s*y+(0 if vector else 624500),s*x+c*y+(0 if vector else 3481500),
                    point[2] if vector else point[2]-120]
        snapshot['terrain']['vertices']=[rotate(p) for p in snapshot['terrain']['vertices']]
        for asset in snapshot['assets']:
            for section in asset['geometry_sections']:
                section['origin']=rotate(section['origin'])
                for key in ('tangent','lateral','up'):section[key]=rotate(section[key],True)
                for key in ('domain','excavation','target','permanent','measured','open_air'):
                    for ring in section.get(key,[]):
                        for point in ring:point[1]-=120
            for rail in asset.get('pipe_axes',[]):
                for index,point in enumerate(rail):rail[index]=rotate(point)
        snapshot['settings']['base_z']-=120;snapshot['settings']['clip_top_z']-=120
        snapshot['snapshot_id']='rotated_negative_offset_'+kind
        snapshot['input_hash']=content_hash(snapshot['assets'])
        filename=snapshot['snapshot_id']+'.json'
        (output/filename).write_text(json.dumps(snapshot,ensure_ascii=False,indent=2),encoding='utf-8')
        manifest['cases'].append({'snapshot':filename,**reference})
    (output/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"cases":len(manifest["cases"]),"manifest":str(output/"manifest.json")},ensure_ascii=False))


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
