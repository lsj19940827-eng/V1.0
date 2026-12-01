# -*- coding: utf-8 -*-
"""施工参数校验和输入摘要。"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

SECTION_TYPES = frozenset({
    "trapezoidal_channel", "rectangular_channel", "u_channel",
    "compound_trapezoidal_channel", "circular_culvert", "rectangular_culvert",
    "arch_culvert", "circular_siphon", "circular_channel", "box_foundation",
})


class ConstructionInputError(ValueError):
    """输入不足或相互矛盾，不能准备施工实体。"""


def finite_number(value: Any, field: str) -> float:
    """拒绝空值、布尔值和非有限值，不把缺失高程补成零。"""
    if value is None or isinstance(value, bool) or value == "":
        raise ConstructionInputError(f"缺少有效参数：{field}")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConstructionInputError(f"参数 {field} 必须为数值") from exc
    if not math.isfinite(number):
        raise ConstructionInputError(f"参数 {field} 必须为有限数值")
    return number


def content_hash(value: Any) -> str:
    """对可传输输入生成稳定摘要，拒绝 NaN 和无限值。"""
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
