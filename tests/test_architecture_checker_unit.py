# -*- coding: utf-8 -*-
"""架构检查必须识别真正覆盖，同时保留 property 和纯数据适配层。"""
from pathlib import Path
import subprocess
import sys

import pytest

from tools.check_architecture import check_source, check_paths


def test_duplicate_method_reports_class_and_both_definitions():
    issues = check_source("class Engine:\n def calc(self): return 1\n def calc(self): return 2\n",
                          "calc_渠系计算算法内核/example.py")
    assert len(issues) == 1
    assert issues[0].rule == "duplicate-method"
    assert issues[0].line == 3
    assert "Engine.calc" in issues[0].message
    assert "2, 3" in issues[0].message


def test_property_accessors_and_overloads_are_legitimate():
    source = """
class State:
    @property
    def value(self): return self._value
    @value.setter
    def value(self, value): self._value = value
    @value.deleter
    def value(self): del self._value
    @overload
    def read(self, key: int): ...
    @overload
    def read(self, key: str): ...
    def read(self, key): return key
"""
    assert check_source(source, "推求水面线/models/example.py") == []


def test_unrelated_setter_does_not_hide_duplicate_function():
    issues = check_source("class State:\n def value(self): pass\n @other.setter\n def value(self, value): pass\n",
                          "推求水面线/models/example.py")
    assert [issue.rule for issue in issues] == ["duplicate-method"]


def test_nested_classes_are_checked_independently():
    source = """
class A:
    def calc(self): return 1
    class B:
        def calc(self): return 2
class C:
    def calc(self): return 3
"""
    assert check_source(source, "app_渠系计算前端/example.py") == []


def test_nested_optional_and_dynamic_ui_imports_are_rejected_in_domain():
    source = """
def calc():
    try:
        from PySide6.QtCore import QObject
    except ImportError:
        pass
    return importlib.import_module('app_渠系计算前端.water_profile.panel')
"""
    issues = check_source(source, "推求水面线/core/example.py")
    assert len(issues) == 2
    assert all(issue.rule == "domain-ui-import" for issue in issues)


def test_pure_frontend_adapter_can_import_only_approved_data_modules():
    valid = "from .schema import INPUT_HEADERS\nfrom . import engines\nfrom app_渠系计算前端.increase_input_helper import get_auto_increase_percent\n"
    assert check_source(valid, "app_渠系计算前端/batch/calculation_service.py") == []
    for source in ("from .panel import BatchPanel", "from .. import styles", "from PySide6 import QtCore"):
        issues = check_source(source, "app_渠系计算前端/batch/calculation_service.py")
        assert len(issues) == 1
        assert issues[0].rule == "domain-ui-import"


def test_domain_cannot_reach_back_even_to_frontend_data_adapter():
    source = "from app_渠系计算前端.report_meta_model import ReportMeta"
    assert check_source(source, "推求水面线/models/example.py")[0].rule == "domain-ui-import"


@pytest.mark.parametrize("module, function", [
    ("project_state", "normalize_earthwork_payload"),
    ("project_resources", "restore_project_resources"),
])
def test_project_codec_can_import_exact_earthwork_data_module(module, function):
    source = f"from .earthwork.{module} import {function}"
    assert check_source(source, "app_渠系计算前端/project_codec.py") == []
    # 新模块只开放其准确路径，不能顺带放行相邻面板或名称相似的模块。
    for source in (
        "from .earthwork.workbench_panel import SectionWorkbenchPanel",
        f"from .earthwork.{module}_ui import Panel",
        "from . import earthwork",
    ):
        issues = check_source(source, "app_渠系计算前端/project_codec.py")
        assert len(issues) == 1
        assert issues[0].rule == "domain-ui-import"


@pytest.mark.parametrize("module", ["project_state", "project_resources"])
@pytest.mark.parametrize("source", [
    "from PySide6.QtCore import QObject",
    "from PyQt6 import QtWidgets",
    "import qfluentwidgets",
    "from .workbench_panel import SectionWorkbenchPanel",
    "from .. import styles",
    "import app_渠系计算前端.earthwork.workbench_panel",
    "importlib.import_module('app_渠系计算前端.earthwork.workbench_panel')",
])
def test_earthwork_data_module_itself_cannot_import_ui(source, module):
    issues = check_source(source, f"app_渠系计算前端/earthwork/{module}.py")
    assert len(issues) == 1
    assert issues[0].rule == "domain-ui-import"


@pytest.mark.parametrize("module, function", [
    ("project_state", "normalize_earthwork_payload"),
    ("project_resources", "restore_project_resources"),
])
def test_domain_still_cannot_import_earthwork_frontend_data_module(module, function):
    source = f"from app_渠系计算前端.earthwork.{module} import {function}"
    issues = check_source(source, "推求水面线/models/example.py")
    assert len(issues) == 1
    assert issues[0].rule == "domain-ui-import"


def test_earthwork_state_resources_and_package_entries_import_without_gui():
    # 在独立进程核对纯数据模块和包入口的导入边界。
    script = r'''
import importlib.abc
import os
import platform
import sys
def unavailable_wmi(*args, **kwargs):
    raise OSError("WMI disabled as in application bootstrap")
platform._wmi_query = unavailable_wmi
platform._uname_cache = None
sys.path.insert(0, os.getcwd())
class BlockGui(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.startswith(("PySide", "PyQt", "qfluentwidgets", "tkinter")):
            raise AssertionError("纯数据导入触及界面：" + fullname)
        if fullname in {"app_渠系计算前端.earthwork.workbench_panel", "app_渠系计算前端.styles"}:
            raise AssertionError("纯数据导入触及相邻界面：" + fullname)
        return None
sys.meta_path.insert(0, BlockGui())
from app_渠系计算前端.earthwork.project_state import normalize_earthwork_payload
from app_渠系计算前端.earthwork.project_resources import restore_project_resources, prepare_project_resources
from app_渠系计算前端.project_codec import ProjectCodec
payload = {"schema_version": "1.0", "assets": []}
assert normalize_earthwork_payload(payload) == payload
assert ProjectCodec.normalize({"version": "2.0", "earthwork_panel": payload})["earthwork_panel"] == payload
project = {"version": "2.0", "earthwork_panel": payload}
# 没有几何引用的资源恢复只复制数据，不创建正式工程文件或缓存。
restored = restore_project_resources(project, "pure_import_test.qxproj")
assert restored == project and restored is not project
assert callable(prepare_project_resources)
assert not any(name.startswith(("PySide", "PyQt", "qfluentwidgets")) for name in sys.modules)
print("PURE_EARTHWORK_IMPORT_OK")
'''
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PURE_EARTHWORK_IMPORT_OK" in result.stdout


def test_tool_reads_sources_without_executing_top_level_code(tmp_path):
    folder = tmp_path / "calc_渠系计算算法内核"
    folder.mkdir()
    (folder / "example.py").write_text("raise RuntimeError('不可执行')\nclass C:\n def value(self): return 1\n", encoding="utf-8")
    files, issues = check_paths(tmp_path)
    assert len(files) == 1
    assert not issues


def test_syntax_errors_are_findings_not_silently_skipped():
    issues = check_source("class Broken:\n", "app_渠系计算前端/example.py")
    assert len(issues) == 1
    assert issues[0].rule == "syntax"


def test_production_architecture_contract():
    files, issues = check_paths(Path(__file__).resolve().parents[1])
    assert files
    assert not issues, "\n".join(f"{issue.path}:{issue.line}: {issue.message}" for issue in issues)
