"""Cold-process exports must use the Windows platform fallback, without WMI."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows runtime compatibility")
def test_lightweight_guard_has_no_qt_dependency_and_preserves_platform_queries():
    source = """
import platform
import sys
from app_渠系计算前端.runtime_platform import ensure_safe_windows_platform_queries
assert not any(k.startswith(('PySide6', 'qfluentwidgets', 'numpy')) for k in sys.modules)
calls = []
def blocked(*args, **kwargs):
    calls.append(args)
    raise AssertionError('WMI must not be called')
platform._wmi_query = blocked
platform._v1_platform_wmi_guard_installed = False
platform._uname_cache = None
ensure_safe_windows_platform_queries()
first = platform._wmi_query
ensure_safe_windows_platform_queries()
assert first is platform._wmi_query
assert platform.system() == 'Windows'
assert platform.machine()
assert calls == []
assert not any(k.startswith(('PySide6', 'qfluentwidgets', 'numpy')) for k in sys.modules)
"""
    subprocess.run([sys.executable, "-c", source], cwd=ROOT, check=True, timeout=20)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows runtime compatibility")
@pytest.mark.parametrize("suffix", [".json", ".dxf"])
def test_cold_export_completes_without_wmi_and_saved_quantity_reopens(tmp_path, suffix):
    target = tmp_path / ("quantity_TEST" + suffix)
    source = """
import platform
import sys
import json
from pathlib import Path
sys.path.insert(0, 'tests')
from test_network_section_exports import payload_fixture
from 土石方计算.io.network_exporter import export_network_result
def blocked(*args, **kwargs):
    raise AssertionError('Cold export tried to query WMI')
platform._wmi_query = blocked
platform._v1_platform_wmi_guard_installed = False
platform._uname_cache = None
target = Path(sys.argv[1])
data = payload_fixture()
export_network_result(data, target)
assert getattr(platform, '_v1_platform_wmi_guard_installed', False)
if target.suffix == '.json':
    assert json.loads(target.read_text(encoding='utf-8')) == json.loads(json.dumps(data))
else:
    import ezdxf
    assert not ezdxf.readfile(target).audit().errors
"""
    subprocess.run([sys.executable, "-X", "utf8", "-c", source, str(target)],
                   cwd=ROOT, check=True, timeout=30)
