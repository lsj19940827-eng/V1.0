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
@pytest.mark.parametrize("entry", ["independent_cli", "export_service"])
@pytest.mark.parametrize("suffix", [".xlsx", ".dxf"])
def test_cold_export_completes_without_wmi_and_saved_quantity_reopens(tmp_path, entry, suffix):
    terrain = tmp_path/"terrain.json"
    terrain.write_text(json.dumps({"units": "m", "vertices": [[-30,-30,10], [30,-30,10],
        [30,30,10], [-30,30,10]], "faces": [[0,1,2], [0,2,3]]}), encoding="utf-8")
    request = tmp_path/"request.json"
    request.write_text(json.dumps({"mode": "site", "site_boundary": [[-2,-2], [2,-2], [2,2], [-2,2]],
        "bottom_elevation": 8, "site_grades": [{"ratio": 0, "height": None, "berm_width": 0}]}), encoding="utf-8")
    target = tmp_path/("quantity"+suffix)
    source = """
import platform
import sys
from pathlib import Path
calls = []
def blocked(*args, **kwargs):
    calls.append(args)
    raise AssertionError('Cold export tried to query WMI')
platform._wmi_query = blocked
platform._v1_platform_wmi_guard_installed = False
platform._uname_cache = None
entry, terrain, request, target = sys.argv[1:]
if entry == 'independent_cli':
    from 土石方计算.independent_app import main
    assert main(['--terrain', terrain, '--request', request, '--output', target]) == 0
else:
    from 土石方计算.io.independent_exporter import export_result
    export_result({'status': 'READY', 'converged': True, 'kind': 'site', 'excavation_volume': 32}, target)
assert getattr(platform, '_v1_platform_wmi_guard_installed', False)
assert calls == []
if target.endswith('.xlsx'):
    from openpyxl import load_workbook
    book = load_workbook(target, data_only=True)
    assert book['工程量与计算依据']['B2'].value == 32
    book.close()
else:
    import ezdxf
    drawing = ezdxf.readfile(target)
    assert not drawing.audit().errors
    assert any(e.dxf.text == 'Cut=32.000m3' for e in drawing.modelspace().query('TEXT'))
"""
    subprocess.run([sys.executable, "-X", "utf8", "-c", source, entry, str(terrain), str(request), str(target)],
                   cwd=ROOT, check=True, timeout=30)
