"""本机下部结构模板，只在采用时复制到当前工程。"""
import json

from PySide6.QtCore import QLockFile
from atomic_json import atomic_write_json
from 土石方计算.services.aqueduct_substructure_presets import save_custom_preset


def library_path():
    from 土石方计算.services.aqueduct_body_presets import local_presets_path
    return local_presets_path().with_name("aqueduct_substructure_presets.json")


def local_presets():
    try:
        values = json.loads(library_path().read_text(encoding="utf-8"))
        if not isinstance(values,dict):
            raise ValueError("本机下部结构预设库格式无效")
        result = {}
        for record in values.values():
            result = save_custom_preset(result,record)
        return result
    except FileNotFoundError:
        return {}


def change_local(key, *, record=None, name=None):
    path = library_path()
    path.parent.mkdir(parents=True,exist_ok=True)
    lock = QLockFile(str(path)+".lock")
    if not lock.tryLock(1000):
        raise ValueError("本机下部结构预设库正在写入，请重试")
    try:
        values = local_presets()
        if record is not None or name is not None:
            entry = record if record is not None else dict(values[key],name=name)
            if any(k!=key and p["name"].strip().casefold()==entry["name"].strip().casefold() for k,p in values.items()):
                raise ValueError("已有同名本机模板")
            values = save_custom_preset(values,entry)
        else:
            values.pop(key,None)
        atomic_write_json(path,values)
    finally:
        lock.unlock()
