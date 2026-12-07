# -*- coding: utf-8 -*-
"""工程文件边界：版本检查、旧格式迁移及关键数据块校验。"""

import copy
import json
import os
import re
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any, Dict

from app_渠系计算前端.report_meta_model import ReportMeta


PROJECT_VERSION = "2.0"
PANEL_TITLES = {
    "merged_panel": "水面线", "batch_panel": "批量计算", "water_profile_panel": "水面线",
    "open_channel_panel": "明渠", "aqueduct_panel": "渡槽", "tunnel_panel": "隧洞",
    "culvert_panel": "暗涵", "siphon_panel": "倒虹吸", "pressure_pipe_panel": "有压管道",
    "spillway_steep_chute_panel": "泄水渠与陡坡", "earthwork_panel": "工程量计算",
}
MANAGER_SECTIONS = {
    "siphon_manager_data": ("siphons",),
    "pressure_pipe_manager_data": ("pipes", "routes", "segments"),
}
MANAGER_TITLES = {
    "siphon_manager_data": "倒虹吸管理",
    "pressure_pipe_manager_data": "有压管道管理",
}
MANAGER_SECTION_TITLES = {
    "siphons": "倒虹吸列表",
    "pipes": "管道列表",
    "routes": "线路列表",
    "segments": "管段列表",
}
REPORT_META_FIELD_TITLES = {
    "project_name": "工程名称",
    "design_stage": "设计阶段",
    "product_level": "产品等级",
    "record_number": "档案编号",
    "specialty": "专业",
    "calculator": "计算人",
    "checker": "校核人",
    "reviewer": "审查人",
    "approver": "审定人",
    "volume_current": "本册册号",
    "volume_total": "总册数",
    "basic_info": "基本资料",
    "mandatory_clause": "强制性条文",
}
WATER_SECTION_TITLES = {
    "ui_settings": "界面设置",
    "project_settings": "工程设置",
    "batch_panel_compat": "批量计算兼容信息",
    "merged_section": "合并断面信息",
    "extra_caches": "附加缓存",
    "nodes": "节点数据",
    "calculated_nodes": "计算结果节点数据",
}


class ProjectFormatError(ValueError):
    """工程格式不受支持或数据损坏，必须在改变界面前中止。"""


class ProjectCodec:
    """将历史文件转换成当前结构，不依赖页面和 Qt。"""

    @staticmethod
    def _check_version(value: Any, current: str, label: str) -> None:
        if value is None or value == "":
            return
        if not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+){0,2}", value):
            raise ProjectFormatError(f"{label}版本格式无效：{value!r}")
        parts = tuple(int(part) for part in value.split("."))
        supported = tuple(int(part) for part in current.split("."))
        parts += (0,) * (3 - len(parts))
        supported += (0,) * (3 - len(supported))
        if parts > supported:
            raise ProjectFormatError(f"{label}版本 {value} 高于当前支持的 {current}，请使用新版程序打开。")

    @classmethod
    def normalize(cls, source: Any, *, copy_input: bool = True) -> Dict[str, Any]:
        """保留未知字段，仅迁移已知旧字段；未来版本禁止写回。"""
        if not isinstance(source, dict):
            raise ProjectFormatError("工程文件格式无效，请确认文件未损坏。")
        cls._check_version(source.get("version"), PROJECT_VERSION, "工程")
        data = copy.deepcopy(source) if copy_input else source
        for slot, title in PANEL_TITLES.items():
            if data.get(slot) is not None and not isinstance(data[slot], dict):
                raise ProjectFormatError(f"工程文件中的{title}数据格式有误。")
        if data.get("earthwork_panel"):
            from app_渠系计算前端.earthwork.project_state import normalize_earthwork_payload
            try:
                data["earthwork_panel"] = normalize_earthwork_payload(data["earthwork_panel"], copy_input=False)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ProjectFormatError(f"工程量计算数据无效：{exc}") from exc
        for slot, sections in MANAGER_SECTIONS.items():
            manager_title = MANAGER_TITLES.get(slot, "工程模块")
            payload = data.get(slot)
            if payload is None:
                payload = {}
            if not isinstance(payload, dict):
                raise ProjectFormatError(f"工程文件中的{manager_title}数据格式有误。")
            cls._check_version(payload.get("version"), "1.0", manager_title)
            for section in sections:
                section_title = MANAGER_SECTION_TITLES.get(section, "数据项")
                bucket = payload.setdefault(section, {})
                if not isinstance(bucket, dict) or any(not isinstance(item, dict) for item in bucket.values()):
                    raise ProjectFormatError(f"工程文件中的{manager_title}（{section_title}）数据格式有误。")
            payload.setdefault("version", "1.0")
            data[slot] = payload

        meta = data.get("report_meta")
        if meta is not None:
            if not isinstance(meta, dict):
                raise ProjectFormatError("工程文件中的报告信息格式有误。")
            field_names = {item.name for item in fields(ReportMeta)}
            unknown = set(meta) - field_names
            if unknown:
                raise ProjectFormatError(f"报告信息含未支持字段：{', '.join(sorted(unknown))}")
            for key, value in meta.items():
                if key == "extra_references":
                    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                        raise ProjectFormatError("报告附加依据必须是文本列表。")
                elif key == "calc_purposes":
                    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
                        raise ProjectFormatError("计算目的必须按模块保存文本。")
                elif not isinstance(value, str):
                    field_title = REPORT_META_FIELD_TITLES.get(key, "文本字段")
                    raise ProjectFormatError(f"报告信息中的{field_title}必须是文本。")
        # 缺少工程报告块时使用干净工程默认值，不继承上一工程名称和人员。
        data["report_meta"] = asdict(ReportMeta(**(meta or {})))

        batch = data.get("batch_panel")
        water = data.get("merged_panel") or data.get("water_profile_panel")
        if not water and batch:
            aliases = {
                "channel_name": "channel_name", "channel_level": "channel_level",
                "start_water_level": "start_water_level", "start_station": "start_station_text",
                "flow_segments": "design_flows_text",
            }
            water = {
                "batch_panel_compat": copy.deepcopy(batch),
                "ui_settings": {target: str(batch[key]) for key, target in aliases.items() if key in batch},
            }
        if water:
            cls._check_version(water.get("version"), "1.0", "水面线")
            for key in ("ui_settings", "project_settings", "batch_panel_compat", "merged_section", "extra_caches"):
                if key in water and not isinstance(water[key], dict):
                    raise ProjectFormatError(f"水面线{WATER_SECTION_TITLES[key]}数据格式有误。")
            for key in ("nodes", "calculated_nodes"):
                if key in water and (not isinstance(water[key], list)
                                     or any(not isinstance(node, dict) for node in water[key])):
                    raise ProjectFormatError(f"水面线{WATER_SECTION_TITLES[key]}必须是由对象组成的列表。")
            if "table_state" in water:
                from 推求水面线.models.profile_state import ProfileTableState
                try:
                    water["table_state"] = ProfileTableState.from_dict(water["table_state"]).to_dict()
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ProjectFormatError(f"水面线表格状态无效：{exc}") from exc
            if batch and "batch_panel_compat" not in water:
                water["batch_panel_compat"] = copy.deepcopy(batch)
            data["merged_panel"] = water
            data["water_profile_panel"] = copy.deepcopy(water)
            if not batch and isinstance(water.get("batch_panel_compat"), dict):
                data["batch_panel"] = copy.deepcopy(water["batch_panel_compat"])

            earthwork = data.get("earthwork_panel") or {}
            ui_state = earthwork.get("ui_state") or {}
            source_hash = earthwork.get("source_project_hash")
            if earthwork.get("kind") == "section_workbench" and source_hash:
                from app_渠系计算前端.earthwork.project_state import (
                    remove_duplicate_pressure_profile_drafts, source_channel_name,
                )

                remove_duplicate_pressure_profile_drafts(data, water)
                if not ui_state.get("source_channel_name"):
                    from 土石方计算.services.workbench_identity import source_project_hash

                    channel_name = source_channel_name(water)
                    if channel_name and source_hash == source_project_hash(data):
                        earthwork["ui_state"] = {**ui_state, "source_channel_name": channel_name}
        data["version"] = PROJECT_VERSION
        return data

    @classmethod
    def read(cls, path: str) -> Dict[str, Any]:
        """仅在工程未内嵌管理数据时，显式导入同名历史旁文件。"""
        from filesystem_paths import filesystem_path, resolved_path
        path = filesystem_path(path, extended=True)
        with open(path, "r", encoding="utf-8") as handle:
            source = json.load(handle)
        if not isinstance(source, dict):
            return cls.normalize(source)
        # 先验证版本，不能为未来格式自动套用旧格式兼容逻辑。
        cls._check_version(source.get("version"), PROJECT_VERSION, "工程")
        base = os.path.splitext(os.fspath(path))[0]
        for slot, suffix in (("siphon_manager_data", ".siphon.json"),
                             ("pressure_pipe_manager_data", ".ppipe.json")):
            if source.get(slot) is None:
                sidecar = base + suffix
                if os.path.isfile(sidecar):
                    with open(sidecar, "r", encoding="utf-8") as handle:
                        source[slot] = json.load(handle)
        # JSON decoding owns this complete tree. Keep one copy through validation
        # and resource restoration, including large retained earthwork results.
        data = cls.normalize(source, copy_input=False)
        if data.get("earthwork_panel"):
            from app_渠系计算前端.earthwork.project_resources import restore_project_resources
            try:
                data = restore_project_resources(data, path, copy_input=False)
            except (OSError, TypeError, ValueError) as exc:
                raise ProjectFormatError(f"挖填工程资源无法恢复：{exc}") from exc
            workbench = data["earthwork_panel"]
            project = resolved_path(path)
            if workbench.get("kind") == "section_workbench" and project.name == "算量工程.qxproj":
                from 土石方计算.services.workbench_delivery import delivery_matches_result

                result = workbench.get("last_result") or {}
                old_delivery = workbench.get("last_delivery_path")
                if old_delivery and delivery_matches_result(project.parent, result.get("input_hash"),
                                                             workbench.get("project_id"), require_project_id=True):
                    if workbench.get("output_directory") == str(Path(old_delivery).parent):
                        workbench["output_directory"] = str(project.parent.parent)
                    workbench["last_delivery_path"] = str(project.parent)
        return data
