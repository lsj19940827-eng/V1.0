"""A loaded nonconverged result stays available only as a historical review."""
from copy import deepcopy
import pytest
from test_section_workbench_ui import ui,terrain_file,ready
from test_section_spacing_ui import legacy_result


@pytest.mark.parametrize('status,converged',[('NOT_CONVERGED',False),('READY',False),('NOT_CONVERGED',True)])
def test_opening_saved_failed_result_and_project_ready_label_cannot_enable_formal_export(ui,terrain_file,status,converged):
    original=ready(ui,terrain_file);payload=legacy_result(original)
    payload.update(status=status,converged=converged)
    reviewed=ui[1]();reviewed.load_result(payload)
    assert reviewed._result['sections']==payload['sections']
    assert reviewed._records and not reviewed._valid and not reviewed.file_delivery_button.isEnabled()
    assert '未收敛' in reviewed.summary.text()
    saved=reviewed.to_project_dict();saved['result_status']='READY'
    reopened=ui[1]();reopened.from_project_dict(saved)
    assert not reopened._valid and not reopened.file_delivery_button.isEnabled()


@pytest.mark.parametrize('contract',[None,'workbench_sections_before_finite_helix'])
def test_saved_old_algorithm_is_browsable_but_requires_recalculation(ui,terrain_file,contract):
    original=ready(ui,terrain_file);payload=deepcopy(original._result)
    if contract is None:
        payload.pop('calculation_contract',None);payload['inputs'].pop('calculation_contract',None)
    else:
        payload['calculation_contract']=contract;payload['inputs']['calculation_contract']=contract
    reviewed=ui[1]();reviewed.load_result(payload)
    assert reviewed._records and reviewed._result==payload
    assert not reviewed._valid and not reviewed.file_delivery_button.isEnabled()
    saved=reviewed.to_project_dict();saved['result_status']='READY'
    reopened=ui[1]();reopened.from_project_dict(saved)
    assert reopened._records and not reopened._valid and not reopened.file_delivery_button.isEnabled()
    from 土石方计算.io.section_exporter import export_section_result
    with pytest.raises(ValueError,match='算法已更新'):
        export_section_result(payload,terrain_file.parent/'stale-result.json')
