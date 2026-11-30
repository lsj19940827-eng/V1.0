# -*- coding: utf-8 -*-
"""真实等高线、真实样表平面点与明确测试设计组合，绝不回写来源。"""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from 土石方计算.adapters.source_adapters import load_batch_sample
from 土石方计算.services.construction_templates import apply_test_profile,prepare_assets
from 土石方计算.services.contracts import content_hash,validate_snapshot


def main():
    source=next((ROOT/'联动rhino8的测试文件').glob('*.xlsx'))
    original_hash=hashlib.sha256(source.read_bytes()).hexdigest()
    imported=load_batch_sample(source)
    rows={r['source_row']:r for a in imported['assets'] for r in a['original_fields']['records']}
    a,b=rows[6],rows[7]
    length=math.hypot(b['x']-a['x'],b['y']-a['y'])
    assets=[]
    for i,stype in enumerate(('rectangular_channel','trapezoidal_channel','circular_culvert')):
        points=[]
        for fraction in (i/3,(i+1)/3):
            points.append({'x':a['x']+(b['x']-a['x'])*fraction,
                           'y':a['y']+(b['y']-a['y'])*fraction,
                           'station':a['derived_chord_station']+length*fraction})
        asset={'asset_id':f'real-plan-test-{i+1}','name':f'真实平面测试段{i+1} {stype}',
            'kind':'open_channel' if stype.endswith('channel') else 'culvert','section_type':stype,
            'section':{},'construction':{},'enabled':True,
            'alignment':{'plan_points':points,'profile_points':[]},
            'original_fields':{'records':deepcopy([a,b]),'source':deepcopy(imported['source'])},
            'test_overrides':{}}
        # 该常数只为显式测试纵断面建立起点，绝不声称是真实地面插值。
        asset=apply_test_profile([asset],profile={'constant_ground_elevation':410.0,
            'open_invert_depth':1.5,'cover_depth':2.1,'profile_id':'real_terrain_explicit_test_design_v1'})[0]
        z=408.5 if stype.endswith('channel') else 407.0
        asset['alignment']['profile_points']=[{'station':p['station'],'elevation':z} for p in points]
        asset['test_overrides']['profile_points']=deepcopy(asset['alignment']['profile_points'])
        asset['test_overrides']['design_elevation_basis']='explicit_constant_test_design_not_ground_sample'
        asset['test_overrides']['source_segment_fraction']=[i/3,(i+1)/3]
        asset['test_overrides']['plan_assumption']='样表第6至7行真实端点间直线测试段，分成三等份；源转弯半径未冒充解析圆弧'
        assets.append(asset)
    settings={'base_z':393.0,'clip_top_z':450.0,'section_max_spacing':4.0,'arc_segments':64,
              'linear_tolerance':0.001,'volume_absolute_tolerance':0.02,'section_relative_tolerance':0.005}
    snapshot={'schema_version':'1.0','project_id':'luojisi-real-terrain-test',
        'snapshot_id':'luojisi_first_reach_three_types','input_hash':content_hash({'assets':assets,'settings':settings}),
        'revisions':{'terrain':1,'alignment':1,'section':1,'construction':1},
        'coordinate_reference':{'units':'m','horizontal':'source_plan_coordinates_unverified_CRS','vertical':'source_DWG_elevation_unverified_datum'},
        'terrain':{'mesh_path':'terrain_first_reach_mesh.json','source_points_file':'terrain_first_reach.json',
                   'source_dxf':'terrain_first_reach.dxf','mesh_status':'requires_Rhino_native_tessellation'},
        'assets':prepare_assets(assets,settings),'settings':settings,'test_only':True,
        'source_notes':{'terrain':'真实DWG SQX/JQX等高线，12506点；由Rhino原生创建三角网后填入mesh_path',
                        'plan':'真实Excel第6、7行坐标之间36.546m测试直线','design':'全部设计高程、壁厚、工作面和施工边坡均为明确测试参数',
                        'xlsx_sha256':original_hash,'length_m':length}}
    if not validate_snapshot(snapshot)['valid']:raise RuntimeError('快照合同失败')
    output=ROOT/'integrations/rhino8/testcases/luojisi_first_reach_three_types.json'
    output.write_text(json.dumps(snapshot,ensure_ascii=False,indent=2),encoding='utf-8')
    if hashlib.sha256(source.read_bytes()).hexdigest()!=original_hash:raise RuntimeError('来源发生变化')
    print(json.dumps({'snapshot':str(output),'length_m':length,'segments':3,'prepared_sections':[len(v['geometry_sections']) for v in snapshot['assets']]},ensure_ascii=False))


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
