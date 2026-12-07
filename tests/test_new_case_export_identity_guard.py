"""Byte-bound QA provenance checks; these fixtures do not claim engineering QA."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'outputs/section_workbench_drawings_20261014/new_case_identity_guard.py'
if not HELPER.is_file():
    pytest.skip('需要本地历史工程导出验收归档', allow_module_level=True)
SPEC = importlib.util.spec_from_file_location('new_case_identity_guard_test', HELPER)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


@pytest.fixture
def chain(tmp_path):
    workspace = tmp_path / 'workspace'
    qa = workspace / 'outputs/core'
    case = qa / 'case'
    case.mkdir(parents=True)
    backend = {}
    for relative in sorted(guard.REQUIRED_BACKEND):
        path = workspace / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# identity unit fixture ' + relative, encoding='utf-8')
        backend[relative] = guard.file_sha(path)
    helpers = {}
    for name in sorted(guard.REQUIRED_HELPERS):
        path = qa / name
        path.write_text('# QA identity unit fixture ' + name, encoding='utf-8')
        helpers[name] = guard.file_sha(path)
    accuracy = {'profile_step': 20., 'relative_tolerance': .001, 'absolute_tolerance': .01,
                'max_refinements': 5, 'arc_segments': 256, 'lateral_step': .25, 'chord_tolerance': .01}
    manifest = qa / 'finite_helix_final_freeze_manifest.json'
    write(manifest, {'schema_version': '1.0', 'status': 'FROZEN_FOR_FINAL_CHANNEL_QA',
        'computation_contract': guard.CONTRACT, 'backend_sha256': backend,
        'qa_helper_sha256': helpers, 'strict_accuracy': accuracy, 'regression': {'passed': 1}})
    freeze_sha = guard.file_sha(manifest)
    freeze_link = {'computation_contract': guard.CONTRACT, 'freeze_manifest_path': str(manifest),
                   'freeze_manifest_sha256': freeze_sha}
    explicit = case / '显式TEST输入.json'
    write(explicit, {'networks': [], 'pits': []})
    explicit_sha = guard.file_sha(explicit)
    terrain = case / 'terrain.npz'
    terrain.write_bytes(b'identity-only unit fixture; no actual terrain QA claimed')
    terrain_sha = guard.file_sha(terrain)
    choice = {'actual_mesh_sha256': 'd'*64, 'actual_constraint_sha256': 'e'*64,
              'vertex_count': 4, 'face_count': 2, 'constraint_count': 0, 'terrain_mode': 'points',
              'processing_options': {'duplicate_point_policy': 'max'}, 'cache_file_sha256': terrain_sha}
    quantities = {role + '_volume': 0. for role in guard.ROLES}
    quantities['total_fill_volume'] = 0.
    input_hash = 'a'*64
    payload = {'status': 'READY', 'converged': True, 'publishable': True, 'test_only': True,
        'method': 'exact_tin_actual_midpoint_section_integration', 'calculation_contract': guard.CONTRACT,
        'input_hash': input_hash, 'inputs': {'workbench': {'networks': [], 'pits': []},
            'calculation_contract': guard.CONTRACT, 'calculation_method': 'sections', 'accuracy': accuracy,
            'terrain_choice': choice}, 'quantities': quantities, 'sections': [{}], 'segments': [{}], 'rows': [{}],
        'validation': {'converged': True, 'three_dimensional_quantity_backend': False, 'terrain_extrapolation': False},
        'terrain': {'path': str(terrain), 'source_sha256': terrain_sha}}
    source = case / '新工作台工程量_TEST.json'
    write(source, payload)
    source_sha = guard.file_sha(source)
    startup = {**freeze_link, 'backend_sha256': backend,
        'driver_start_sha256': helpers['run_real_cases.py'], 'TEST_builder_sha256': helpers['test_inputs.py'],
        'QA_evidence_helper_sha256': helpers['qa_run_evidence.py'], 'actual_accuracy': accuracy,
        'explicit_TEST_input_file_sha256': explicit_sha, 'actual_terrain_cache_path': str(terrain),
        'actual_terrain_cache_sha256': terrain_sha}
    support = {'passed': True, 'failed_sections': 0, 'input_hash': input_hash,
        'source_payload_sha256': source_sha, 'explicit_TEST_input_file_sha256': explicit_sha,
        'support_validator_sha256': backend['土石方计算/services/support_validation.py']}
    readback = {**freeze_link, 'path': str(source), 'file_sha256': source_sha, 'passed': True,
        'reader_identity': {'path': str(qa / 'verify_saved_cases.py'),
                            'sha256': helpers['verify_saved_cases.py'],
                            'completion_source_sha256': helpers['verify_saved_cases.py']},
        'counts': {'sections': 1, 'segments': 1, 'rows': 1}, 'quantities': quantities, 'input_hash': input_hash,
        'explicit_TEST_input_file_sha256': explicit_sha, 'terrain_source_sha256': terrain_sha,
        'all_saved_coordinates_finite': True, 'five_global_and_asset_categories': True, 'local_check_count': 1,
        'buried_restore_support': deepcopy(support), 'actual_terrain_identity_audit': {
            **choice, 'passed': True, 'input_hash_includes_terrain_choice': True,
            'actual_cache_bytes_independently_bound': True}}
    acceptance = {**freeze_link, 'passed': True, 'input_hash': input_hash, 'source_payload_sha256': source_sha,
        'backend_sha256': backend, 'startup_identity': startup, 'accuracy': accuracy,
        'sections': 1, 'segments': 1, 'quantities': quantities, 'terrain_source_sha256': terrain_sha}
    for name, value in (('startup_identity.json', startup), ('acceptance.json', acceptance),
                        ('saved_readback.json', readback), ('buried_restore_support_readback.json', support)):
        write(case / name, value)
    return {'workspace': workspace, 'qa': qa, 'case': case, 'source': source,
            'source_sha': source_sha, 'input_hash': input_hash, 'manifest': manifest, 'freeze_sha': freeze_sha,
            'payload': payload, 'startup': startup, 'acceptance': acceptance, 'readback': readback,
            'support': support, 'backend': backend, 'helpers': helpers}


def verify(chain, payload=True):
    return guard.verify_case_identity(chain['source'], chain['source_sha'], chain['input_hash'],
        chain['manifest'], chain['freeze_sha'], payload=chain['payload'] if payload else None,
        workspace_root=chain['workspace'])


def test_actual_byte_chain_is_bound_and_guard_does_not_modify_any_file(chain):
    files = [path for path in chain['workspace'].rglob('*') if path.is_file()]
    before = {str(path): guard.file_sha(path) for path in files}
    proof = verify(chain)
    assert proof['passed'] and proof['computation_contract'] == guard.CONTRACT
    assert proof['evidence_files']['source_payload']['sha256'] == chain['source_sha']
    assert proof['stage_source_files'][str(chain['qa'] / 'verify_saved_cases.py')] == chain['helpers']['verify_saved_cases.py']
    assert {str(path): guard.file_sha(path) for path in files} == before


def test_missing_actual_reader_identity_is_rejected(chain):
    chain['readback'].pop('reader_identity')
    write(chain['case'] / 'saved_readback.json', chain['readback'])
    with pytest.raises(guard.CaseIdentityError, match='回读脚本身份'):
        verify(chain, payload=False)


def test_independent_corrected_reader_is_bound_separately_from_calculation_helpers(chain):
    reader = chain['qa'] / 'verify_saved_cases_corrected.py'
    reader.write_text('# separately corrected stage identity fixture', encoding='utf8')
    actual_sha = guard.file_sha(reader)
    chain['readback']['reader_identity'] = {'path': str(reader), 'sha256': actual_sha,
                                           'completion_source_sha256': actual_sha}
    write(chain['case'] / 'saved_readback.json', chain['readback'])
    proof = verify(chain, payload=False)
    assert proof['stage_source_files'][str(reader)] == actual_sha
    assert proof['evidence_files']['readback_reader']['sha256'] == actual_sha
    assert guard.file_sha(chain['qa'] / 'verify_saved_cases.py') == chain['helpers']['verify_saved_cases.py']
    reader.write_text('# changed stage', encoding='utf8')
    with pytest.raises(guard.CaseIdentityError, match='回读脚本字节'):
        verify(chain, payload=False)


def test_reader_cannot_change_during_execution(chain):
    chain['readback']['reader_identity']['completion_source_sha256'] = 'f'*64
    write(chain['case'] / 'saved_readback.json', chain['readback'])
    with pytest.raises(guard.CaseIdentityError, match='执行期间改变'):
        verify(chain, payload=False)


def make_defined_scope(chain):
    scope = {'scope_type': 'luojisi_defined_objects_excluding_source_0027',
             'authorization_file': 'scope_authorization.json', 'deferred_asset_id': 'source-0027',
             'station_start': 13002.790467988878, 'station_end': 17460.568486633867,
             'problem_station': 13124.00459751279, 'partial_acceptance': True}
    authorization = chain['qa'] / scope['authorization_file']
    write(authorization, {'user_answer': '按建议，先验收其余明确范围',
                          'conservative_boundary': 'Whole affected object is deferred', 'defined_scope': scope})
    auth_sha = guard.file_sha(authorization)
    scope['authorization_sha256'] = auth_sha
    manifest = json.loads(chain['manifest'].read_text(encoding='utf8'))
    manifest['defined_scope'] = scope
    manifest['qa_helper_sha256'][authorization.name] = auth_sha
    write(chain['manifest'], manifest)
    chain['freeze_sha'] = guard.file_sha(chain['manifest'])
    original = {'asset_id': 'source-0027', 'enabled': True, 'name': '张家山',
                'station_start': scope['station_start'], 'station_end': scope['station_end'],
                'section': {'outer_diameter': 1.2}}
    explicit = {'networks': [{'assets': [{**deepcopy(original), 'enabled': False}]}], 'pits': [],
                'defined_scope': scope, 'partial_acceptance': True, 'excluded': [{'asset_id': original['asset_id'],
                 'code': 'undefined_pipe_joint_deferred', 'original_asset_snapshot': original}]}
    write(chain['case'] / '显式TEST输入.json', explicit)
    chain['payload']['defined_scope'] = scope
    chain['payload']['partial_acceptance'] = True
    chain['payload']['inputs']['workbench'] = deepcopy(explicit)
    write(chain['source'], chain['payload'])
    chain['source_sha'] = guard.file_sha(chain['source'])
    chain['startup']['scope_authorization_sha256'] = auth_sha
    chain['acceptance']['defined_scope'] = scope
    for record in (chain['startup'], chain['acceptance'], chain['readback']):
        record['freeze_manifest_sha256'] = chain['freeze_sha']
    rebind_scope_input(chain)
    return explicit


def rebind_scope_input(chain):
    explicit_sha = guard.file_sha(chain['case'] / '显式TEST输入.json')
    for record in (chain['startup'], chain['readback'], chain['support']):
        record['explicit_TEST_input_file_sha256'] = explicit_sha
    chain['support']['source_payload_sha256'] = chain['source_sha']
    chain['readback']['file_sha256'] = chain['source_sha']
    chain['readback']['buried_restore_support'] = deepcopy(chain['support'])
    chain['acceptance']['source_payload_sha256'] = chain['source_sha']
    chain['acceptance']['startup_identity'] = deepcopy(chain['startup'])
    for name, key in (('startup_identity.json', 'startup'), ('acceptance.json', 'acceptance'),
                      ('saved_readback.json', 'readback'), ('buried_restore_support_readback.json', 'support')):
        write(chain['case'] / name, chain[key])


def test_partial_scope_requires_explicit_original_asset_and_actual_authorization(chain):
    make_defined_scope(chain)
    proof = verify(chain)
    assert proof['defined_scope'] == chain['payload']['defined_scope']
    assert proof['evidence_files']['scope_authorization']['sha256'] == chain['startup']['scope_authorization_sha256']


@pytest.mark.parametrize('change', ['enabled', 'geometry'])
def test_partial_scope_cannot_measure_deferred_asset_or_change_its_original_geometry(chain, change):
    explicit = make_defined_scope(chain)
    affected = explicit['networks'][0]['assets'][0]
    if change == 'enabled': affected['enabled'] = True
    else: affected['section']['outer_diameter'] = 1.3
    write(chain['case'] / '显式TEST输入.json', explicit)
    rebind_scope_input(chain)
    with pytest.raises(guard.CaseIdentityError, match='延期管段|原管道几何'):
        verify(chain, payload=False)


@pytest.mark.parametrize('table', ['rows', 'sections', 'segments'])
def test_partial_scope_cannot_include_deferred_asset_in_any_quantity_table(chain, table):
    make_defined_scope(chain)
    chain['payload'][table].append({'asset_id': 'source-0027'})
    with pytest.raises(guard.CaseIdentityError, match='延期管段仍进入局部成果'):
        verify(chain)


def test_partial_scope_cannot_lose_its_delivered_scope_label(chain):
    make_defined_scope(chain)
    chain['payload'].pop('defined_scope')
    with pytest.raises(guard.CaseIdentityError, match='局部验收成果'):
        verify(chain)


@pytest.mark.parametrize('status', ['NOT_CONVERGED', 'FAILED', 'RUNNING'])
def test_actual_nonready_payload_cannot_be_exported_even_with_matching_record_chain(chain, status):
    chain['payload']['status'] = status
    chain['payload']['converged'] = False
    with pytest.raises(guard.CaseIdentityError, match='READY'):
        verify(chain)


def test_stale_pre_helix_ready_payload_cannot_be_exported(chain):
    chain['payload'].pop('calculation_contract')
    chain['payload']['inputs'].pop('calculation_contract')
    with pytest.raises(guard.CaseIdentityError, match='旧计算内核'):
        verify(chain)


def test_legacy_startup_is_rejected_before_result_geometry_loading(chain):
    chain['startup'].pop('computation_contract')
    write(chain['case'] / 'startup_identity.json', chain['startup'])
    with pytest.raises(guard.CaseIdentityError, match='最终有限螺旋'):
        verify(chain, payload=False)


def test_changed_final_freeze_bytes_are_rejected(chain):
    with chain['manifest'].open('a', encoding='utf-8') as stream:
        stream.write('\n')
    with pytest.raises(guard.CaseIdentityError, match='冻结清单字节'):
        verify(chain, payload=False)


def test_actual_kernel_bytes_must_match_frozen_current_version(chain):
    (chain['workspace'] / '土石方计算/services/finite_pipe_sections.py').write_text('changed kernel', encoding='utf-8')
    with pytest.raises(guard.CaseIdentityError, match='物理模块字节'):
        verify(chain, payload=False)


def test_freeze_cannot_omit_the_new_helix_kernel(chain):
    manifest = json.loads(chain['manifest'].read_text(encoding='utf-8'))
    manifest['backend_sha256'].pop('土石方计算/services/finite_pipe_sections.py')
    write(chain['manifest'], manifest)
    chain['freeze_sha'] = guard.file_sha(chain['manifest'])
    with pytest.raises(guard.CaseIdentityError, match='遗漏物理'):
        verify(chain, payload=False)


@pytest.mark.parametrize('name', ['run_real_cases.py', 'test_inputs.py', 'qa_run_evidence.py', 'verify_saved_cases.py'])
def test_actual_helper_bytes_must_match_frozen_helper(chain, name):
    (chain['qa'] / name).write_text('changed helper', encoding='utf-8')
    with pytest.raises(guard.CaseIdentityError, match='辅助模块字节'):
        verify(chain, payload=False)


def test_full_readback_is_required_not_just_a_ready_flag(chain):
    (chain['case'] / 'saved_readback.json').unlink()
    with pytest.raises(guard.CaseIdentityError, match='验收记录不可读'):
        verify(chain, payload=False)


def test_readback_cannot_refer_to_an_older_json_with_same_input_hash(chain):
    chain['readback']['file_sha256'] = 'b'*64
    write(chain['case'] / 'saved_readback.json', chain['readback'])
    with pytest.raises(guard.CaseIdentityError, match='全记录回读实际结果SHA'):
        verify(chain, payload=False)


def test_acceptance_must_bind_its_actual_complete_json_bytes(chain):
    chain['acceptance'].pop('source_payload_sha256')
    write(chain['case'] / 'acceptance.json', chain['acceptance'])
    with pytest.raises(guard.CaseIdentityError, match='SHA256字段缺失'):
        verify(chain, payload=False)


def test_source_bytes_cannot_change_after_complete_readback(chain):
    with chain['source'].open('a', encoding='utf-8') as stream:
        stream.write('\n')
    with pytest.raises(guard.CaseIdentityError, match='实际完整结果文件字节'):
        verify(chain, payload=False)


def test_material_values_must_match_complete_saved_readback(chain):
    chain['payload']['quantities'] = {**chain['payload']['quantities'], 'concrete_volume': 1.}
    with pytest.raises(guard.CaseIdentityError, match='土方/材料量'):
        verify(chain)


def test_original_terrain_cache_bytes_and_array_identity_both_match(chain):
    chain['payload']['inputs']['terrain_choice']['actual_mesh_sha256'] = 'f'*64
    with pytest.raises(guard.CaseIdentityError, match='原XYZ/面/约束'):
        verify(chain)


def test_actual_terrain_bytes_must_not_change(chain):
    (chain['case'] / 'terrain.npz').write_bytes(b'changed cache')
    with pytest.raises(guard.CaseIdentityError, match='地形缓存字节'):
        verify(chain, payload=False)


def test_support_and_local_convergence_failure_cannot_pass(chain):
    chain['support']['passed'] = False
    write(chain['case'] / 'buried_restore_support_readback.json', chain['support'])
    with pytest.raises(guard.CaseIdentityError, match='成功计算.*支承'):
        verify(chain, payload=False)


def test_identity_bytes_must_not_switch_between_export_stages(chain):
    before = verify(chain, payload=False)
    with (chain['case'] / 'saved_readback.json').open('a', encoding='utf-8') as stream:
        stream.write('\n')
    after = verify(chain, payload=False)
    with pytest.raises(guard.CaseIdentityError, match='阶段之间改变'):
        guard.require_same_proof(after, before)
