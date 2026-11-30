from copy import deepcopy
import hashlib
import pytest

from 土石方计算.io import section_exporter as exporter


def test_export_checks_each_imported_route_file(tmp_path):
    first=tmp_path/"route1.json";second=tmp_path/"route2.json"
    first.write_text("original-one");second.write_text("original-two")
    records=[{"path":str(p),"sha256":hashlib.sha256(p.read_bytes()).hexdigest()} for p in (first,second)]
    payload={"inputs":{"workbench":{"input_files":records}}}
    exporter._verify_sources(payload)
    second.write_text("changed-two")
    with pytest.raises(ValueError,match="源文件已改变"):exporter._verify_sources(payload)


def test_cancelled_export_preserves_existing_deliverable(tmp_path,monkeypatch):
    target=tmp_path/"quantity.json";target.write_text("previous-deliverable")
    payload={"method":exporter.METHOD,"status":"READY","converged":True,"input_hash":"H"}
    calls=[]
    def cancelled():calls.append(1);return len(calls)>1
    with pytest.raises(InterruptedError,match="取消"):
        exporter.export_section_result(payload,target,cancelled=cancelled)
    assert target.read_text()=="previous-deliverable"
    assert not target.with_suffix(".json.audit.json").exists()
