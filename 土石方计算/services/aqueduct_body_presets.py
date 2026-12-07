"""U 形槽身构造预设。已采用区段独立保存基础模板及完整尺寸。"""
from __future__ import annotations

from copy import deepcopy
import json
import math
import os
from pathlib import Path
from uuid import uuid4

from atomic_json import atomic_write_json
from .aqueduct_body import BODY_TEMPLATES, body_parameters, calculate_aqueduct_body


PRESET_SCOPES = {"builtin": "内置预设", "project": "本工程预设", "local": "本机预设"}
_METADATA = ("preset_id", "preset_name", "preset_scope", "preset_reference_span",
             "preset_reference_tie_pitch", "preset_include_net_dimensions")
_NET = {"R", "B", "Straight"}


def preset_display_name(config):
    template = BODY_TEMPLATES.get(config.get("template_id"), {})
    return config.get("preset_name") or template.get("display_name", "")


def preset_reference_span(config):
    value = config.get("preset_reference_span")
    if value is None:
        value = BODY_TEMPLATES[config["template_id"]]["span"]
    return _positive(value, "参考跨度")


def preset_metadata(config):
    return {key: config[key] for key in _METADATA if key in config}


def adopted_preset_metadata(record):
    return dict(preset_id=record["preset_id"], preset_name=record["name"], preset_scope=record["scope"],
                preset_reference_span=record["reference_span"], preset_reference_tie_pitch=record["reference_tie_pitch"],
                preset_include_net_dimensions=record["include_net_dimensions"])


def _positive(value, label):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{label}须为正数") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{label}须为正数")
    return value


def reference_spans(length, span):
    """按参考名义跨度试排，余长单设尾跨。"""
    length, span = _positive(length, "布跨全长"), _positive(span, "参考跨度")
    ratio = length/span
    if ratio >= 10001:
        raise ValueError("按此参考跨度试排超过 10000 跨")
    count = math.floor(ratio)
    tail = round(length-count*span, 9)
    if count == 10000 and tail > 0:
        raise ValueError("按此参考跨度试排超过 10000 跨")
    return [span]*count + ([tail] if tail > 0 else [])


def builtin_presets():
    records = []
    for code, t in BODY_TEMPLATES.items():
        params = dict(t["parameters"], TieMode=3, TiePitch=t["reference_tie_pitch"])
        records.append(dict(preset_id=code, name=t["display_name"], scope="builtin", base_template_id=code,
                            reference_span=t["span"], reference_tie_pitch=t["reference_tie_pitch"],
                            include_net_dimensions=False, parameters=params))
    return records


def _name(value):
    value = str(value or "").strip()
    if not value or "\n" in value or "\r" in value:
        raise ValueError("请输入单行预设名称")
    return value


def normalized_preset(record, scope):
    if not isinstance(record, dict) or not isinstance(record.get("preset_id"), str) or not record["preset_id"].strip():
        raise ValueError("槽身预设缺少标识")
    base = record.get("base_template_id")
    if not isinstance(base, str) or base not in BODY_TEMPLATES:
        raise ValueError(f"槽身预设的基础模板无效：{base}")
    template = BODY_TEMPLATES[base]
    span = _positive(record.get("reference_span", template["span"]), "参考跨度")
    pitch = _positive(record.get("reference_tie_pitch", template["reference_tie_pitch"]), "参考拉杆间距")
    raw = record.get("parameters", {})
    if not isinstance(raw, dict):
        raise ValueError("槽身预设的构造参数格式无效")
    params = body_parameters(base, {"TieMode": 3, "TiePitch": pitch, **raw})
    if params["TieMode"] not in range(6) or not isinstance(params["TiePositions"], (str, list, tuple)):
        raise ValueError("槽身预设的拉杆布置方式或中心位置无效")
    include_net = bool(record.get("include_net_dimensions", False))
    if not include_net and scope != "builtin":
        for key in _NET:
            params.pop(key, None)
    return dict(preset_id=record["preset_id"], name=_name(record.get("name")), scope=scope,
                base_template_id=base, reference_span=span, reference_tie_pitch=pitch,
                include_net_dimensions=include_net, parameters=params)


def make_preset(name, base_template_id, parameters, reference_span, *, include_net_dimensions=False):
    span = _positive(reference_span, "参考跨度")
    name = _name(name)
    values = body_parameters(base_template_id, parameters)
    calculate_aqueduct_body(base_template_id, [span], values)
    pitch = values["TiePitch"] if values["TiePitch"] > 0 else BODY_TEMPLATES[base_template_id]["reference_tie_pitch"]
    if not include_net_dimensions:
        for field in _NET:
            values.pop(field, None)
    return dict(preset_id=uuid4().hex, name=name, scope="project", base_template_id=base_template_id,
                reference_span=span, reference_tie_pitch=pitch, include_net_dimensions=bool(include_net_dimensions),
                parameters=values)


def preset_summary(record):
    base = BODY_TEMPLATES[record["base_template_id"]]
    p = record["parameters"]
    radius = f"R {p['R']:g} m" if "R" in p else "沿用目标净尺寸"
    if "B" in p:
        radius = f"净宽 B {p['B']:g} m"
    bottom = p["BottomT"] if p["BottomOn"] else p["Wall"]
    beam = "有" if p["TopBeamOn"] else "无"
    ribs = "有" if p["EndOn"] or (not p["EndLink"] and p["EndOn_2"]) else "无"
    scope = f" · {base['name']}" if record["scope"] == "builtin" else ""
    return (f"{radius} · 槽壁/槽底 {p['Wall']:g}/{bottom:g} m · 顶梁{beam} / 端肋{ribs}"
            f" · 参考拉杆间距 {record['reference_tie_pitch']:g} m{scope}")


def update_preset_list(records, record):
    """Return an independent catalog with this record inserted or renamed."""
    name = _name(record["name"])
    pid = record["preset_id"]
    if any(isinstance(r, dict) and r.get("preset_id") != pid and str(r.get("name", "")).casefold() == name.casefold()
           for r in records):
        raise ValueError(f"已有同名预设“{name}”")
    updated = deepcopy(records)
    pos = next((i for i, r in enumerate(updated) if isinstance(r, dict) and r.get("preset_id") == pid), len(updated))
    updated[pos:pos+1] = [deepcopy(dict(record, name=name))]
    return updated


def local_presets_path():
    root = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    return Path(root) / "CanalHydraulics" / "earthwork" / "aqueduct_body_presets.json"


def _local_records():
    path = local_presets_path()
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取本机槽身预设库：{exc}") from exc
    if not isinstance(records, list):
        raise ValueError("本机槽身预设库格式无效")
    return records


def list_local_presets():
    return [normalized_preset(record, "local") for record in _local_records()]


def commit_local_preset_changes(path, baseline, draft, read_current, *, as_list=False):
    """Atomically merge this editor's adopted edits, retaining other dialogs' changes."""
    from PySide6.QtCore import QLockFile
    changed = [key for key in dict.fromkeys([*baseline,*draft]) if baseline.get(key)!=draft.get(key)]
    if not changed:
        return
    path.parent.mkdir(parents=True,exist_ok=True)
    lock = QLockFile(str(path)+".lock")
    if not lock.tryLock(1000):
        raise ValueError("本机预设库正在写入，请重试")
    try:
        if as_list:
            raw = {r["preset_id"]:r for r in _local_records()}
            current = {key:normalized_preset(r,"local") for key,r in raw.items()}
        else:
            current = read_current()
        for key in changed:
            if current.get(key) not in (baseline.get(key), draft.get(key)):
                raise ValueError("本机预设已被其他窗口修改，请重新打开编辑器核对")
            if key in draft:
                current[key] = draft[key]
                if as_list:
                    if key in raw and key in baseline:
                        changed_fields = {k:v for k,v in draft[key].items() if baseline[key].get(k)!=v}
                        raw[key] = {**raw[key],**changed_fields}
                    else:
                        raw[key] = draft[key]
            else:
                current.pop(key,None)
                if as_list:
                    raw.pop(key,None)
        names = [p["name"].strip().casefold() for p in current.values()]
        if len(names)!=len(set(names)):
            raise ValueError("已有同名本机预设，请使用其他名称")
        atomic_write_json(path,list(raw.values()) if as_list else current)
    finally:
        lock.unlock()


def edit_local_preset(preset_id, *, new_record=None, new_name=None):
    """Merge one edit into the latest local catalog under an interprocess lock."""
    from PySide6.QtCore import QLockFile

    path = local_presets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(path) + ".lock")
    if not lock.tryLock(1000):
        raise ValueError("本机槽身预设库正在写入，请重试")
    try:
        records = _local_records()
        for record in records:
            normalized_preset(record, "local")
        if new_record is not None:
            records = update_preset_list(records, dict(new_record, scope="local"))
        else:
            current = next((r for r in records if r["preset_id"] == preset_id), None)
            if current is None:
                raise ValueError("该本机预设已删除")
            if new_name is not None:
                records = update_preset_list(records, dict(current, name=new_name))
            else:
                records = [r for r in records if r["preset_id"] != preset_id]
        atomic_write_json(path, records)
        return [normalized_preset(record, "local") for record in records]
    finally:
        lock.unlock()
