"""断面水力计算与计算说明共用的流速限值。"""

import sys


# 求解器接收有限的上下界，项目参数按标准 JSON 数值保存。
UNLIMITED_VELOCITY = sys.float_info.max


def velocity_upper_text(value, spec=""):
    """用于单列的不冲流速，数值随单位一起显示。"""
    return "不限" if value == UNLIMITED_VELOCITY else f"{value:{spec}} m/s"


def velocity_range_text(v_min, v_max, *, strict=False, subject="V", spec=""):
    """用与校核一致的开闭区间显示设计流速范围。"""
    lower = format(v_min, spec)
    if v_max == UNLIMITED_VELOCITY:
        return f"{subject} {'>' if strict else '≥'} {lower} m/s"
    relation = "<" if strict else "≤"
    return f"{lower} {relation} {subject} {relation} {v_max:{spec}} m/s"
