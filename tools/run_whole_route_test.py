"""Run one approved whole-route TEST input against one frozen terrain."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import platform
from importlib.metadata import version
if hasattr(sys.stdout, 'reconfigure'):
 sys.stdout.reconfigure(encoding='utf-8')
if hasattr(sys.stderr, 'reconfigure'):
 sys.stderr.reconfigure(encoding='utf-8')

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from app_渠系计算前端.runtime_platform import ensure_safe_windows_platform_queries
ensure_safe_windows_platform_queries()
from 土石方计算.io.independent_terrain import load_terrain
from 土石方计算.services.network_project import load_network,calculate_network_request
from 土石方计算.io.network_exporter import export_network_result
from 土石方计算.services import network_calculator as _loaded_core


def cache_final_raw_solids(calculation,output,*,source_bindings=None,input_hash=None):
 """Save original live Mesh64 arrays and relations, without reconstructing solids."""
 import numpy as np
 from tools.cache_network_failure_solids import RELATION_DTYPES,sha
 output=Path(output).resolve();output.mkdir(parents=True,exist_ok=True)
 target=output/'cache_manifest.json'
 origin=np.asarray(calculation.origin,dtype=np.float64)
 if origin.shape!=(3,) or not np.isfinite(origin).all():
  raise ValueError('最终实体缓存缺少有限double三维原点')
 manifest={'schema_version':'1.0','complete':False,
           'purpose':'unchanged_production_final_actual_Mesh64_cache',
           'origin':origin.tolist(),'input_hash':input_hash,'solids':{},'references':{},
           'source_bindings':{},'helper':{'path':str(Path(__file__).resolve()),'sha256':sha(__file__)}}
 for relative,expected in (source_bindings or {}).items():
  actual=sha(ROOT/relative)
  manifest['source_bindings'][relative]={'loaded_sha256':expected,'actual_sha256':actual,'matches_loaded':actual==expected}
 manifest['source_bindings_match_loaded']=all(item['matches_loaded'] for item in manifest['source_bindings'].values())
 def save_manifest():
  temporary=target.with_suffix('.json.partial')
  temporary.write_text(json.dumps(manifest,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
  temporary.replace(target)
 save_manifest()
 try:
  for role in ('excavation','backfill','embankment','occupancy'):
   solid=calculation.solids.get(role)
   if solid is None:raise ValueError('最终实体缓存缺少角色：'+role)
   reference='result.solids.'+role;key=f"solid_{len(manifest['solids']):05d}"
   path=output/(role+'.npz');tolerance=float(solid.get_tolerance())
   mesh=solid.to_mesh64()
   vertices=np.asarray(mesh.vert_properties[:,:3]);faces=np.asarray(mesh.tri_verts)
   if vertices.dtype!=np.dtype('float64') or not np.isfinite(vertices).all():
    raise ValueError('最终实体不是有限原double坐标：'+role)
   arrays={'vertices':vertices,'faces':faces,'origin':origin,
           'mesh_tolerance':np.asarray(tolerance,dtype=np.float64)}
   if mesh.vert_properties.shape[1]!=3:
    arrays['mesh_vert_properties']=np.asarray(mesh.vert_properties)
   for name,dtype in RELATION_DTYPES.items():
    arrays['mesh_'+name]=np.asarray(getattr(mesh,name),dtype=dtype)
   temporary=path.with_suffix('.npz.partial')
   with temporary.open('wb') as stream:np.savez_compressed(stream,**arrays)
   with np.load(temporary,allow_pickle=False) as saved:
    if set(saved.files)!=set(arrays) or not all(
      saved[name].dtype==values.dtype and np.array_equal(saved[name],values) for name,values in arrays.items()):
     raise ValueError('最终实体缓存回读不完全相等：'+role)
   temporary.replace(path)
   manifest['references'][reference]=key
   manifest['solids'][key]={'path':str(path),'python_object_id':id(solid),'first_reference':reference,
      'role':role,'status':str(solid.status()),'volume_m3':solid.volume(),'empty':solid.is_empty(),
      'original_manifold_tolerance':tolerance,'sha256':sha(path),'bytes':path.stat().st_size,
      'vertices':len(vertices),'faces':len(faces),'vertex_dtype':str(vertices.dtype),'face_dtype':str(faces.dtype),
      'all_xyz_and_faces_exact':True,'original_mesh_relations_preserved':True,
      'arrays':{name:{'shape':list(value.shape),'dtype':str(value.dtype)} for name,value in arrays.items()}}
   del vertices,faces,mesh,arrays
   save_manifest()
  manifest.update(complete=True,solid_count=len(manifest['solids']),reference_count=len(manifest['references']))
  save_manifest()
 except BaseException as error:
  manifest['cache_error']=repr(error);save_manifest();raise
 return {'path':str(target),'sha256':sha(target),'complete':True,
         'solid_count':manifest['solid_count'],'source_bindings_match_loaded':manifest['source_bindings_match_loaded']}


def main():
 p=argparse.ArgumentParser()
 p.add_argument('--case',choices=('mapeng','luojisi'),required=True)
 p.add_argument('--mode',choices=('points','combined'),required=True)
 p.add_argument('--output',type=Path,required=True)
 p.add_argument('--no-model',action='store_true')
 a=p.parse_args(); a.output.mkdir(parents=True,exist_ok=True)
 base=ROOT/'outputs/dual_case_full_test_20261014'
 input_path=base/'input'/(a.case+'_network.json')
 manifest=json.loads((base/'terrain_cov/supported_terrain_manifest.json').read_text(encoding='utf8'))
 terrain_path=Path(manifest['models'][a.case+'_'+a.mode]['path'])
 started=time.monotonic()
 report={'case':a.case,'mode':a.mode,'test_only':True,'passed':False,'network_file':str(input_path),'terrain_path':str(terrain_path)}
 report['dependencies']={'python':platform.python_version(),**{name:version(name) for name in ('manifold3d','shapely','numpy')}}
 source_paths=[ROOT/'土石方计算/services/network_calculator.py',ROOT/'土石方计算/services/network_alignment.py',
               ROOT/'土石方计算/services/network_project.py',ROOT/'土石方计算/adapters/test_case_network.py',
               ROOT/'土石方计算/services/construction_templates.py',ROOT/'土石方计算/adapters/source_adapters.py',
               ROOT/'土石方计算/core/tin_interpolator.py',ROOT/'土石方计算/core/cross_section.py',
               ROOT/'土石方计算/services/contracts.py',ROOT/'土石方计算/io/independent_terrain.py',
               ROOT/'土石方计算/core/terrain_sections.py',ROOT/'土石方计算/adapters/independent_assets.py',
               ROOT/'土石方计算/io/network_exporter.py',ROOT/'tools/terrain_mesh_reader/writer.py']
 report['source_code_sha256']={str(path.relative_to(ROOT)):hashlib.sha256(path.read_bytes()).hexdigest() for path in source_paths}
 writer_paths=[ROOT/'tools/terrain_mesh_reader/Program.cs',ROOT/'tools/terrain_mesh_reader/build-manifest.json',
               ROOT/'tools/terrain_mesh_reader/bin/TerrainMeshReader.exe']
 report['native_writer_bindings']={str(path.relative_to(ROOT)):hashlib.sha256(path.read_bytes()).hexdigest() for path in writer_paths}
 def save():
  report['elapsed_seconds']=time.monotonic()-started
  (a.output/'run_status.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 def progress(stage,fraction,message):
  report['progress']={'stage':stage,'fraction':fraction,'message':message};save()
  print(json.dumps(report['progress'],ensure_ascii=False),flush=True)
 try:
  network,identity=load_network(input_path)
  report['network_sha256']=identity['sha256'];save()
  progress('terrain',0,'读取冻结原地形')
  tin=load_terrain(terrain_path)
  report['terrain_sha256']=tin.import_report['source_sha256']
  assert report['terrain_sha256']==manifest['models'][a.case+'_'+a.mode]['sha256']
  progress('preparation',0,'按真实路线预选原三角片；建立全局施工状态')
  accuracy={'chord_tolerance':.04,'profile_step':10.,'relative_tolerance':.002,
            'absolute_tolerance':1.,'max_refinements':3,'terrain_selection_width':100.}
  result,payload=calculate_network_request(tin,network,accuracy=accuracy,progress=progress)
  payload['network_file']=identity
  payload['case_id']=a.case;payload['terrain_mode']=a.mode
  export_network_result(payload,a.output/'全线工程量_TEST.json',result)
  export_network_result(payload,a.output/'全线分项工程量_TEST.csv',result)
  report['quantities']={key:payload[key] for key in ('excavation_volume','backfill_volume','embankment_volume','total_fill_volume')}
  report['convergence_history']=payload['convergence_history'];report['validation']=payload['validation'];save()
  # Persist exact local meshes before expensive document exports.
  report['raw_mesh_cache']=cache_final_raw_solids(result,a.output,
      source_bindings=report['source_code_sha256'],input_hash=payload['input_hash']);save()
  if not a.no_model:
   progress('export',.98,'保存完整原地形及闭合挖填实体，并逐点逐面回读')
   export_network_result(payload,a.output/'全线计算实体_TEST.3dm',result)
   export_network_result(payload,a.output/'逐结构实体复核断面_TEST.dxf',result)
  if any(hashlib.sha256((ROOT/key).read_bytes()).hexdigest()!=value for key,value in report['source_code_sha256'].items()):
   raise RuntimeError('计算期间核心源码改变，此次结果需用最终源码重新核验')
  if any(hashlib.sha256((ROOT/key).read_bytes()).hexdigest()!=value for key,value in report['native_writer_bindings'].items()):
   raise RuntimeError('计算期间3DM保存组件改变，此次保存件须重新核验')
  report['passed']=True;report['progress']={'stage':'complete','fraction':1.,'message':'全线四分项及保存件检查通过'};save()
  print(json.dumps({'passed':True,**report['quantities'],'elapsed_seconds':report['elapsed_seconds']},ensure_ascii=False),flush=True)
  return 0
 except Exception as error:
  import traceback
  report['traceback']=traceback.format_exc()
  report['error']=repr(error);report['diagnostics']=getattr(error,'diagnostics',[]);save()
  try:
   from tools.cache_network_failure_solids import cache_failure_solids
   def cache_progress(count,reference):
    print(json.dumps({'stage':'failure_cache','saved_solids':count,'reference':reference},ensure_ascii=False),flush=True)
   report['failure_cache']=cache_failure_solids(error,a.output/'failure_cache',
       source_bindings=report['source_code_sha256'],progress=cache_progress)
  except Exception:
   report['failure_cache_error']=traceback.format_exc()
  save()
  print(json.dumps({'passed':False,'error':repr(error),'diagnostics':report['diagnostics']},ensure_ascii=False),flush=True)
  return 1

if __name__=='__main__':raise SystemExit(main())
