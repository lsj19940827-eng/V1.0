"""Authorized partial-case preparation checks; never runs a real quantity job."""
import ast
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/'outputs/section_workbench_luojisi_scope_20261015'
if not all((QA / name).is_file() for name in ('scope_helper.py', 'verify_saved_cases.py', 'scope_authorization.json')):
    pytest.skip('需要本地罗寂寺限定范围验收归档', allow_module_level=True)
spec=importlib.util.spec_from_file_location('luo_scope_helper_test',QA/'scope_helper.py')
scope=importlib.util.module_from_spec(spec)
spec.loader.exec_module(scope)
sys.path.insert(0,str(QA))
reader_spec=importlib.util.spec_from_file_location('luo_scope_reader_test',QA/'verify_saved_cases.py')
reader=importlib.util.module_from_spec(reader_spec)
reader_spec.loader.exec_module(reader)


@pytest.fixture
def baseline():
    authorization=json.loads((QA/'scope_authorization.json').read_text(encoding='utf8'))
    path=Path(authorization['baseline_explicit_input_path'])
    assert scope.file_sha256(path)==authorization['baseline_explicit_input_sha256']
    return json.loads(path.read_text(encoding='utf8'))


def get_asset(inputs, identifier=scope.DEFERRED_ID):
    return next(asset for network in inputs['networks'] for asset in network['assets']
        if asset['asset_id']==identifier)


def test_exact_human_answer_and_separate_conservative_whole_object_boundary():
    authorization, digest, path=scope.load_authorization()
    assert authorization['human_authorization']['question']==scope.QUESTION
    assert authorization['human_authorization']['answer']=='按建议，先验收其余明确范围'
    assert authorization['boundary_basis']['exact_asset_span_was_not_an_additional_human_popup_selection'] is True
    assert authorization['boundary_basis']['whole_asset_length_m']==scope.END-scope.START
    assert scope.scope_binding()['authorization_sha256']==digest
    assert path==QA/'scope_authorization.json'


def test_source_input_unmodified_and_asset_has_only_enabled_flag_changed(baseline):
    before=deepcopy(baseline)
    applied=scope.apply_defined_scope(baseline)
    assert baseline==before
    expected_networks=deepcopy(before['networks'])
    get_asset({'networks':expected_networks})['enabled']=False
    assert applied['networks']==expected_networks
    original=get_asset(before)
    excluded=applied['excluded'][-1]
    assert excluded['code']=='undefined_pipe_joint_deferred'
    assert excluded['original_asset_snapshot']==original
    assert excluded['original_asset_snapshot']['enabled'] is True
    assert excluded['station_start']==scope.START and excluded['station_end']==scope.END
    for key in ('pits','deferred_gate_TEST_drafts','test_assumptions','original_TEST_payload','diagnostics'):
        assert applied[key]==before[key]
    assert applied['excluded'][:-1]==before['excluded']
    get_asset(applied)['section']['inner_diameter']=99
    assert baseline==before


def test_actual_prepare_has_41_defined_objects_and_keeps_connector_26(baseline):
    from 土石方计算.services.workbench_calculator import prepare_workbench_inputs
    applied=scope.apply_defined_scope(baseline)
    before=deepcopy(applied)
    source, prepared, excluded=prepare_workbench_inputs(None,applied)
    assert applied==before
    assets=prepared['assets']
    assert len(assets)==41
    assert scope.DEFERRED_ID not in {asset['asset_id'] for asset in assets}
    assert not any(asset['kind']=='tunnel' for asset in assets)
    connector=next(asset for asset in assets if asset['asset_id']=='test-connector-0026')
    assert connector['station_start']==12893.791294368559
    assert connector['station_end']==scope.START
    assert connector['original_fields']['from_asset']=='source-0026'
    assert connector['original_fields']['to_asset']==scope.DEFERRED_ID
    assert get_asset(source)['enabled'] is False
    assert any(item.get('code')=='undefined_pipe_joint_deferred' for item in excluded)


@pytest.mark.parametrize('fault',[None,'missing','duplicate','scope27','source_range','tiny_gap','tail'])
def test_readback_requires_actual_prepared_object_collection_and_every_scope_tail(baseline,fault):
    expected=reader.prepared_asset_scope(scope.apply_defined_scope(baseline))
    rows=[{'asset_id':identifier,'station_start':span[0],'station_end':span[1],
        'original_asset_id':span[2],'route_id':span[3]} for identifier,span in expected.items()]
    spans={identifier:[span[:2]] for identifier,span in expected.items()}
    if fault=='missing':
        rows.pop()
    elif fault=='duplicate':
        rows[-1]=deepcopy(rows[0])
    elif fault=='scope27':
        rows[-1]['asset_id']=scope.DEFERRED_ID
    elif fault=='source_range':
        rows[-1]['station_end']-=.001
    elif fault=='tiny_gap':
        row=rows[-1];start,end=spans[row['asset_id']][0];mid=(start+end)/2
        spans[row['asset_id']]=[(start,mid),(mid+.000005,end)]
    elif fault=='tail':
        identifier=rows[-1]['asset_id'];start,end=spans[identifier][0]
        spans[identifier]=[(start,end-.000005)]
    if fault:
        with pytest.raises(ValueError):
            reader.verify_prepared_scope_rows(rows,spans,expected)
    else:
        proof=reader.verify_prepared_scope_rows(rows,spans,expected)
        assert proof['passed'] and proof['actual_prepared_object_count']==41


@pytest.mark.parametrize('case',['luojisi_points','luojisi_combined'])
def test_both_actual_historical_modes_have_the_same_bounded_test_design(baseline,case):
    authorization,_,_=scope.load_authorization()
    record=authorization['allowed_cases'][case]
    baseline['original_TEST_payload'].update(path=record['original_path'],
        sha256=record['original_file_sha256'],original_input_hash=record['original_input_hash'])
    applied=scope.apply_defined_scope(baseline)
    assert scope.validate_scoped_inputs(applied)['case']==case
    assert applied['defined_scope']['scope_type']==scope.SCOPE_TYPE
    assert applied['partial_acceptance'] is True
    assert '不是完整全线或正式设计数量' in applied['acceptance_scope']


@pytest.mark.parametrize('field', ['name','kind','section_type','station_start','station_end',
    'profile_points','diameter','bedding','source_record','enabled'])
def test_changed_deferred_asset_body_or_true_range_fails_before_disabling(baseline,field):
    asset=get_asset(baseline)
    if field in ('name','kind','section_type'):
        asset[field]='changed'
    elif field in ('station_start','station_end'):
        asset[field]+=.001
    elif field=='profile_points':
        asset['alignment']['profile_points'][0]['elevation']+=.001
    elif field=='diameter':
        asset['section']['inner_diameter']+=.001
    elif field=='bedding':
        asset['construction']['bedding_thickness']+=.001
    elif field=='source_record':
        asset['original_fields']['records'][0]['source_row']+=1
    else:
        asset['enabled']=False
    before=deepcopy(baseline)
    with pytest.raises(scope.ScopeAuthorizationError):
        scope.apply_defined_scope(baseline)
    assert baseline==before


def test_scope_cannot_be_silently_reapplied_or_asset_identity_duplicated(baseline):
    applied=scope.apply_defined_scope(baseline)
    with pytest.raises(scope.ScopeAuthorizationError):
        scope.apply_defined_scope(applied)
    baseline['networks'][0]['assets'].append(deepcopy(get_asset(baseline)))
    with pytest.raises(scope.ScopeAuthorizationError,match='exactly once'):
        scope.apply_defined_scope(baseline)


@pytest.mark.parametrize('field',['body','snapshot','range','scope','active','retained_asset'])
def test_changed_saved_excluded_asset_or_retained_network_fails(baseline,field):
    applied=scope.apply_defined_scope(baseline)
    if field=='body':
        get_asset(applied)['section']['wall_thickness']+=.001
    elif field=='snapshot':
        applied['excluded'][-1]['original_asset_snapshot']['enabled']=False
    elif field=='range':
        applied['excluded'][-1]['station_end']-=.001
    elif field=='scope':
        applied['defined_scope']['problem_station']+=.001
    elif field=='active':
        get_asset(applied)['enabled']=True
    else:
        get_asset(applied,'test-connector-0026')['construction']['bedding_thickness']+=.001
    with pytest.raises(scope.ScopeAuthorizationError):
        scope.validate_scoped_inputs(applied)


@pytest.mark.parametrize('field',['scope_type','station_start','station_end','answer','allowed_cases'])
def test_tampered_authorization_is_not_a_new_permission(tmp_path,field):
    authorization,_,_=scope.load_authorization()
    authorization=deepcopy(authorization)
    if field=='answer':
        authorization['human_authorization']['answer']='edited answer'
    elif field=='allowed_cases':
        authorization['allowed_cases']['mapeng_points']={}
    elif field=='scope_type':
        authorization[field]='full_line'
    else:
        authorization[field]+=.001
    path=tmp_path/'scope_authorization.json'
    path.write_text(json.dumps(authorization,ensure_ascii=False),encoding='utf8')
    with pytest.raises(scope.ScopeAuthorizationError):
        scope.load_authorization(path)


def test_changed_original_case_hash_rejected_without_guessing_other_input(baseline):
    baseline['original_TEST_payload']['sha256']='0'*64
    with pytest.raises(scope.ScopeAuthorizationError,match='historical'):
        scope.apply_defined_scope(baseline)


def test_original_frozen_20_modules_four_helpers_and_manifest_are_unchanged():
    preserved=json.loads((QA/'basis_qa_bytes_before.json').read_text(encoding='utf-8-sig'))
    for item in preserved:
        assert scope.file_sha256(item['path'])==item['sha256']
    manifest_path=ROOT/'outputs/section_workbench_core_20261014/finite_helix_final_freeze_manifest.json'
    manifest=json.loads(manifest_path.read_text(encoding='utf8'))
    assert len(manifest['backend_sha256'])==20
    for relative,digest in manifest['backend_sha256'].items():
        assert scope.file_sha256(ROOT/relative)==digest
    for name in ('test_inputs.py','qa_run_evidence.py'):
        assert (QA/name).read_bytes()==(manifest_path.parent/name).read_bytes()


def test_original_historical_files_and_quantity_numbers_preserved():
    authorization,_,_=scope.load_authorization()
    for record in authorization['allowed_cases'].values():
        path=Path(record['original_path'])
        assert scope.file_sha256(path)==record['original_file_sha256']
        with path.open(encoding='utf8') as stream:
            prefix=stream.read(65536)
        import re
        match=re.search(r'"quantities"\s*:\s*(\{[^}]+\})',prefix)
        assert json.loads(match.group(1))==record['original_quantities']


def test_clone_cli_and_reader_source_do_not_start_a_case():
    before_cases=sorted((QA/'new_defined_scope_20261015').glob('*'))
    process=subprocess.run([str(ROOT/'.venv/Scripts/python.exe'),str(QA/'run_real_cases.py'),'--help'],
        capture_output=True,text=True,check=False)
    assert process.returncode==0
    assert 'luojisi_points' in process.stdout and 'luojisi_combined' in process.stdout
    assert 'mapeng_points' not in process.stdout
    tree=ast.parse((QA/'verify_saved_cases.py').read_text(encoding='utf8'))
    function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='verify')
    text=ast.get_source_segment((QA/'verify_saved_cases.py').read_text(encoding='utf8'),function)
    assert text.index('payload_sha=sha256(path)') < text.index("acceptance.get('source_payload_sha256')!=payload_sha")
    assert "'reader_identity'" in text and 'reader_completion_sha!=READER_START_SHA256' in text
    assert sorted((QA/'new_defined_scope_20261015').glob('*'))==before_cases
    invalid=subprocess.run([str(ROOT/'.venv/Scripts/python.exe'),str(QA/'run_real_cases.py'),'mapeng_points'],
        capture_output=True,text=True,check=False)
    assert invalid.returncode==2 and 'START ' not in invalid.stdout
