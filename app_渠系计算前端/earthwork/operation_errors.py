"""Separate delivery diagnostics from the recovery action shown to the operator."""
from pathlib import Path
import traceback
from datetime import datetime

from PySide6.QtCore import QStandardPaths

from 土石方计算.services.quantity_terms import quantity_message


def delivery_error(error):
    detail = str(error)
    if isinstance(error, PermissionError):
        return "成果文件无法写入。请关闭正在使用的同名文件，或更换成果目录后重试。"
    if any(word in detail for word in ("回读", "计算身份", "写入校验", "保存不一致", "未能恢复")):
        return "成果文件写入校验未通过，当前计算结果已保留。请更换成果目录并重新保存。"
    if isinstance(error, OSError):
        return "成果文件写入失败，当前计算结果已保留。请核对目录、磁盘空间及写入权限后重新保存。"
    if not any("一" <= char <= "龥" for char in detail):
        return "成果文件生成失败，当前计算结果已保留。请查看日志后重新保存。"
    return f"成果未能保存。{quantity_message(detail).rstrip('。')}。请核对后重新导出。"


def operation_error(error):
    """Keep domain input guidance visible and separate implementation failures."""
    detail = quantity_message(error)
    if isinstance(error, PermissionError):
        return "所选文件无法访问。请关闭占用文件的程序，或选择其他文件后重试。", True
    if isinstance(error, FileNotFoundError):
        return "工程关联文件缺失。请重新选择地形、图纸或工程文件后重试。", True
    if isinstance(error, (AssertionError, AttributeError, KeyError, TypeError)) or not any(
            "一" <= char <= "龥" for char in detail):
        return "当前操作未完成。请核对所选对象和输入文件后重试。", True
    return detail, False


def save_error_log(error):
    directory = QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)
    if not directory:
        return None
    path = Path(directory) / "logs" / "工程量计算.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(datetime.now().isoformat(timespec="seconds") + "\n")
            traceback.print_exception(type(error), error, error.__traceback__, file=stream)
    except OSError:
        return None
    return path
