"""Saved QA report/done scope protocol; geometry workers are intentionally mocked."""
from pathlib import Path
import copy
import importlib.util
import json
import sys
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / 'outputs' / 'section_workbench_drawings_20261014'


def controller_module():
    controller = QA / 'export_new_channel_case.py'
    if not controller.is_file():
        pytest.skip('需要本地历史工程导出验收归档')
    sys.path.insert(0, str(QA))
    spec = importlib.util.spec_from_file_location('scoped_export_controller_test', controller)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def scope():
    return {'scope_type': 'luojisi_defined_objects_excluding_source_0027',
            'deferred_asset_id': 'source-0027', 'station_start': 13002.790467988878,
            'station_end': 17460.568486633867, 'problem_station': 13124.00459751279,
            'partial_acceptance': True, 'authorization_file': 'scope_authorization.json'}


@pytest.mark.parametrize('alias', ['mapeng_points', 'luojisi_points', 'luojisi_combined'])
def test_controller_saves_correct_report_and_done_scope_without_geometry_jobs(tmp_path, monkeypatch, alias):
    module = controller_module()
    partial = alias.startswith('luojisi')
    source_dir = tmp_path / alias
    source_dir.mkdir()
    source = source_dir / 'result.json'
    source.write_text('{"protocol_fixture_only": true}', encoding='utf-8')
    manifest = source_dir / 'manifest.json'
    manifest.write_text(json.dumps({'defined_scope': scope()} if partial else {}), encoding='utf-8')
    source_sha = module.sha(source)
    input_sha = '1' * 64
    proof = {'passed': True, 'computation_contract': 'workbench_sections_finite_helix_1.0',
             'input_hash': input_sha, 'source_payload_sha256': source_sha,
             'freeze_manifest_path': str(manifest), 'freeze_manifest_sha256': module.sha(manifest)}
    if partial:
        proof['defined_scope'] = scope()
    source_dir.joinpath('acceptance.json').write_text(
        json.dumps({'passed': True, 'input_hash': input_sha}), encoding='utf-8')
    output = tmp_path / 'drawing_protocol'
    code_sha = {'qa_controller': module.sha(QA / 'export_new_channel_case.py')}
    monkeypatch.setattr(module, 'actual_case_proof', lambda options, payload=None: copy.deepcopy(proof))
    monkeypatch.setattr(module, 'frozen_sources', lambda: code_sha)
    stages = []

    def saved_worker_protocol(command, **kwargs):
        # This checks the real controller's filesystem protocol, not engineering geometry.
        worker = command[command.index('--worker') + 1]
        stages.append(worker)
        precheck, final = module.scope_report_names(proof)
        if worker == 'export':
            record = {'passed': True, 'source_payload_sha256': source_sha,
                      'case_identity_proof': copy.deepcopy(proof), 'frozen_code_sha256': code_sha,
                      **module.scope_record_fields(proof)}
            artifact = output / 'protocol_artifact.txt'
            artifact.write_text('QA report naming fixture only', encoding='utf-8')
            record['files'] = [{'path': str(artifact), 'sha256': module.sha(artifact)}]
            module.write(output / precheck, record)
        else:
            record = module.read(output / precheck)
            module.require_record_scope(record, proof)
            module.write(output / final, record)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module.subprocess, 'run', saved_worker_protocol)
    done_path = source_dir / 'drawing_export_complete.json'
    monkeypatch.setattr(sys, 'argv', [str(QA / 'export_new_channel_case.py'),
        '--source', str(source), '--expected-sha', source_sha, '--expected-input', input_sha,
        '--output', str(output), '--label', alias,
        '--freeze-manifest', str(manifest), '--expected-freeze-sha', module.sha(manifest),
        '--completion-flag', str(done_path)])
    module.main()
    assert stages == ['export', 'verify']
    expected_precheck = '明确范围导出预核对.json' if partial else '全线导出预核对.json'
    expected_final = '明确范围部分验收记录.json' if partial else '全线导出验收记录.json'
    assert (output / expected_precheck).exists()
    final_path = output / expected_final
    report = module.read(final_path)
    done = module.read(done_path)
    assert done['saved_export_acceptance'] == str(final_path)
    assert done['saved_export_acceptance_sha256'] == module.sha(final_path)
    assert report['source_payload_sha256'] == done['source_payload_sha256'] == source_sha
    assert module.sha(source) == source_sha
    for record in (report, done):
        if partial:
            assert record['partial_acceptance'] is True
            assert record['formal_complete_line_acceptance'] is False
            assert record['defined_scope'] == scope()
        else:
            assert all(key not in record for key in
                       ('partial_acceptance', 'formal_complete_line_acceptance', 'defined_scope'))
    if partial:
        assert not (output / '全线导出验收记录.json').exists()
        assert '不是全线验收' in module.scope_readme_prefix(proof)
        assert 'source-0027 K13002.790～17460.568' in module.scope_readme_prefix(proof)
        assert '终端真实接头未验收' in module.scope_readme_prefix(proof)


def test_scope_report_rejects_changed_actual_payload_and_missing_top_level_scope():
    module = controller_module()
    proof = {'defined_scope': scope()}
    with pytest.raises(ValueError, match='实际成果范围'):
        module.scope_record_fields(proof, {'defined_scope': {}, 'partial_acceptance': True})
    with pytest.raises(ValueError, match='实际成果范围'):
        module.scope_record_fields(proof, {'defined_scope': scope(), 'partial_acceptance': False})
    with pytest.raises(ValueError, match='实际部分范围'):
        module.require_record_scope({'passed': True}, proof)
    fields = module.scope_record_fields(proof, {'defined_scope': scope(), 'partial_acceptance': True})
    changed = copy.deepcopy(fields)
    changed['defined_scope']['station_end'] += 1
    with pytest.raises(ValueError, match='实际部分范围'):
        module.require_record_scope(changed, proof)


def test_nonpartial_manifest_cannot_reuse_partial_report():
    module = controller_module()
    with pytest.raises(ValueError, match='其它部分范围'):
        module.require_record_scope({'partial_acceptance': True, 'defined_scope': scope()}, {})


def test_defined_scope_requires_explicit_partial_acceptance():
    module = controller_module()
    bad = scope()
    bad['partial_acceptance'] = False
    with pytest.raises(ValueError, match='部分范围标记'):
        module.scope_report_names({'defined_scope': bad})
