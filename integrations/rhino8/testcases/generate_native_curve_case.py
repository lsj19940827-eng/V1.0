"""生成空间曲管测试，校验并载入独立数值收敛参考；不把已知失败改为通过。"""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import sys
import numpy as np

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from 土石方计算.services.construction_templates import prepare_assets
from 土石方计算.services.contracts import content_hash,validate_snapshot


def loft_volume(sections,role):
    """散度定理积分直纹多边形侧面；不调用 Rhino，也不采用端面积均值。"""
    total=0.0
    def world(section,ring):
        side=np.array(section['lateral']);origin=np.array(section['origin'])
        return np.array([[origin[0]+side[0]*x,origin[1]+side[1]*x,z] for x,z in ring[:-1]])
    nodes=(0.5-math.sqrt(3)/6,0.5+math.sqrt(3)/6)
    for first,last in zip(sections,sections[1:]):
        for r,s in zip(first[role],last[role]):
            a,b=world(first,r),world(last,s)
            signed=0.0
            for n in range(1,len(a)-1):
                signed+=np.dot(a[0],np.cross(a[n],a[n+1]))/6
                signed+=np.dot(b[0],np.cross(b[n+1],b[n]))/6
            for n in range(len(a)):
                p,q,r,s=a[n],b[n],b[(n+1)%len(b)],a[(n+1)%len(a)]
                for u in nodes:
                    for v in nodes:
                        position=(1-u)*(1-v)*p+u*(1-v)*q+u*v*r+(1-u)*v*s
                        du=(1-v)*(q-p)+v*(r-s);dv=(1-u)*(s-p)+u*(r-q)
                        signed+=np.dot(position,np.cross(du,dv))/12
            total+=abs(signed)
    return total


def load_independent_reference(data,cases):
    """只接受同一冻结输入的独立参考，输入变化时必须重新复核。"""
    path=cases/'references/native_curved_siphon.reference.json'
    reference=json.loads(path.read_text(encoding='utf-8'))
    source=reference['source']
    binding=data['assets'][0]['alignment']
    checks={
        'assets':content_hash(data['assets'])==source['assets_content_hash'],
        'settings':content_hash(data['settings'])==source['settings_content_hash'],
        'terrain':content_hash(data['terrain'])==source['terrain_content_hash'],
        'axis':hashlib.sha256(Path(binding['native_curve_path']).read_bytes()).hexdigest()==source['native_curve_sha256'],
        'axis_id':binding['native_curve_id']==source['native_curve_id'],
        'independence':reference['no_production_boolean_result_used'] is True,
    }
    if not all(checks.values()):
        raise ValueError('独立曲管参考与输入不一致，必须重新生成证据：'+str(checks))
    sections=data['assets'][0]['geometry_sections']
    for role,key in (('excavation','cut_volume'),('measured','material_volume')):
        if abs(loft_volume(sections,role)-reference['quantities'][key])>1e-7:
            raise ValueError('独立直纹体积与冻结参考不一致：'+key)
    return reference,path


def main():
    cases=Path(__file__).resolve().parent
    data=json.loads((cases/'circular_siphon.json').read_text(encoding='utf-8'))
    binding=json.loads((cases/'curve-binding.json').read_text(encoding='utf-8'))
    asset=deepcopy(data['assets'][0]);asset['alignment']=binding
    asset['name']='TEST 原生平曲线与竖曲线下凹倒虹管'
    asset['test_overrides']['axis_basis']='native_interpolated_3d_curve_TEST_control_points'
    data['settings']['clip_top_z']=100
    data['terrain']['vertices']=[[-20,-60,100],[120,-60,100],[120,60,100],[-20,60,100]]
    data['assets']=prepare_assets([asset],data['settings'])
    data['snapshot_id']='native_curved_siphon';data['input_hash']=content_hash(data['assets'])
    assert validate_snapshot(data)['valid']
    sections=data['assets'][0]['geometry_sections']
    independent,reference_path=load_independent_reference(data,cases)
    reference=deepcopy(independent['expected_totals'])
    filename=data['snapshot_id']+'.json'
    (cases/filename).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    manifest=json.loads((cases/'manifest.json').read_text(encoding='utf-8'))
    manifest['cases']=[case for case in manifest['cases'] if case['snapshot']!=filename]
    manifest['cases'].append({'snapshot':filename,'expected_totals':reference,
        'reference_method':'independent_bilinear_divergence_minus_complete_native_pipe_plus_triangle_halfspace_overlap',
        'reference_kind':independent['reference_kind'],
        'reference_file':str(reference_path.relative_to(cases)).replace('\\','/'),
        'reference_sha256':hashlib.sha256(reference_path.read_bytes()).hexdigest(),
        'reference_error':deepcopy(independent['error_estimate']),
        'current_support_status':'UNSUPPORTED_NATIVE_TANGENCY',
        'acceptance_requirement':'native_success_and_valid_geometry_and_reference_match; no_expected_failure_exemption',
        'notes':'相切曲管当前原生布尔不受支持，仍须记为验收失败。参考使用完整原生P体积，并加回独立计算的M与P交叠；数值收敛参考不是严格零误差解析值，网格两级差不是全局误差上界。'})
    (cases/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'sections':len(sections),'totals':reference},ensure_ascii=False))


if __name__=='__main__':
    main()
