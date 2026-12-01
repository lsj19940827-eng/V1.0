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
from 土石方计算.io.section_exporter import export_section_result


def main():
 p=argparse.ArgumentParser()
 p.add_argument('--case',choices=('mapeng','luojisi'),required=True)
 p.add_argument('--mode',choices=('points','combined'),required=True)
 p.add_argument('--output',type=Path,required=True)
 p.add_argument('--terrain',type=Path,required=True,help='Frozen survey or TIN file')
 p.add_argument('--terrain-sha256',required=True,help='Expected SHA256 of the frozen terrain')
 p.add_argument('--network',type=Path,required=True,help='Frozen network JSON')
 p.add_argument('--no-dxf',action='store_true')
 a=p.parse_args(); a.output.mkdir(parents=True,exist_ok=True)
 input_path=a.network
 terrain_path=a.terrain
 started=time.monotonic()
 report={'case':a.case,'mode':a.mode,'test_only':True,'passed':False,'network_file':str(input_path),'terrain_path':str(terrain_path)}
 report['dependencies']={'python':platform.python_version(),**{name:version(name) for name in ('shapely','numpy')}}
 source_paths=[ROOT/'土石方计算/services/network_section_calculator.py',ROOT/'土石方计算/services/network_alignment.py',
               ROOT/'土石方计算/services/network_project.py',ROOT/'土石方计算/adapters/test_case_network.py',
               ROOT/'土石方计算/services/construction_templates.py',ROOT/'土石方计算/adapters/source_adapters.py',
               ROOT/'土石方计算/core/tin_interpolator.py',ROOT/'土石方计算/core/cross_section.py',
               ROOT/'土石方计算/services/contracts.py',ROOT/'土石方计算/io/independent_terrain.py',
               ROOT/'土石方计算/core/terrain_sections.py',ROOT/'土石方计算/adapters/independent_assets.py',
               ROOT/'土石方计算/io/section_exporter.py']
 report['source_code_sha256']={str(path.relative_to(ROOT)):hashlib.sha256(path.read_bytes()).hexdigest() for path in source_paths}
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
  tin=load_terrain(terrain_path,terrain_mode=a.mode,terrain_options={'export_clean_terrain':False})
  report['terrain_sha256']=tin.import_report['source_sha256']
  if report['terrain_sha256']!=a.terrain_sha256.lower():
   raise ValueError('地形文件与指定的 SHA256 不符')
  progress('preparation',0,'按真实路线预选原地形三角片并计算各断面')
  accuracy={'chord_tolerance':.04,'profile_step':10.,'relative_tolerance':.002,
            'absolute_tolerance':1.,'terrain_selection_width':100.}
  result,payload=calculate_network_request(tin,network,accuracy=accuracy,progress=progress)
  payload['network_file']=identity
  payload['case_id']=a.case;payload['terrain_mode']=a.mode
  export_section_result(payload,a.output/'全线工程量_TEST.json',result)
  export_section_result(payload,a.output/'全线分项工程量_TEST.csv',result)
  report['quantities']={key:payload[key] for key in ('excavation_volume','backfill_volume','embankment_volume','total_fill_volume')}
  report['convergence_history']=payload['convergence_history'];report['validation']=payload['validation'];save()
  if not a.no_dxf:
   progress('export',.98,'导出逐结构复核断面')
   export_section_result(payload,a.output/'逐结构复核断面_TEST.dxf',result)
  if any(hashlib.sha256((ROOT/key).read_bytes()).hexdigest()!=value for key,value in report['source_code_sha256'].items()):
   raise RuntimeError('计算期间核心源码改变，此次结果需用最终源码重新核验')
  report['passed']=True;report['progress']={'stage':'complete','fraction':1.,'message':'全线四分项及保存件检查通过'};save()
  print(json.dumps({'passed':True,**report['quantities'],'elapsed_seconds':report['elapsed_seconds']},ensure_ascii=False),flush=True)
  return 0
 except Exception as error:
  import traceback
  report['traceback']=traceback.format_exc()
  report['error']=repr(error);report['diagnostics']=getattr(error,'diagnostics',[]);save()
  print(json.dumps({'passed':False,'error':repr(error),'diagnostics':report['diagnostics']},ensure_ascii=False),flush=True)
  return 1

if __name__=='__main__':raise SystemExit(main())
