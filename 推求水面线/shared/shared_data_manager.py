# -*- coding: utf-8 -*-
"""
共享数据管理器 - 跨模块断面参数共享

用于在多流量段批量计算结果和推求水面线系统之间传递数据。
当用户在批量计算标签页完成计算后，计算结果会被注册到这个管理器中。
然后在推求水面线系统中，用户可以直接从已有的批量计算结果中导入断面参数。
"""

from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field
import copy
import time

try:
    from models.enums import StructureType
except ImportError:
    StructureType = None


COMPOUND_TRAPEZOID_PARAM_KEYS = ("m1", "B1", "m2", "B2", "m3", "h1")


def _extract_compound_trapezoid_params(source: Any) -> Dict[str, float]:
    """提取复式梯形专用参数，统一转为浮点数。"""
    if not isinstance(source, dict):
        return {}

    params: Dict[str, float] = {}
    for key in COMPOUND_TRAPEZOID_PARAM_KEYS:
        value = source.get(key, None)
        if value is None or str(value).strip() == "":
            continue
        try:
            params[key] = float(value)
        except (TypeError, ValueError):
            continue
    return params


def normalize_section_type_name(section_type: Any) -> str:
    """统一结构/断面类型别名，避免各模块口径差异导致后续识别失败。"""
    text = str(section_type or "").strip()
    if text.endswith("(连接段)"):
        text = text[:-5].strip()
    alias_map = {
        "暗渠": "暗涵-矩形",
        "矩形暗渠": "暗涵-矩形",
        "矩形暗涵": "暗涵-矩形",
        "暗涵": "暗涵-矩形",
        "暗涵-矩形": "暗涵-矩形",
        "圆拱直墙型暗涵": "暗涵-圆拱直墙型",
        "暗涵圆拱直墙型": "暗涵-圆拱直墙型",
        "暗涵-圆拱直墙型": "暗涵-圆拱直墙型",
        "复式梯形": "明渠-复式梯形",
        "充水渠": "泄水渠与陡坡",
        "泄水渠": "泄水渠与陡坡",
        "泄水渠与陡坡": "泄水渠与陡坡",
        "陡坡": "泄水渠与陡坡",
        "泄槽": "泄水渠与陡坡",
        "陡槽": "泄水渠与陡坡",
        "泄水渠及陡坡": "泄水渠与陡坡",
        "平底圆形": "隧洞-平底圆形",
        "平底圆形隧洞": "隧洞-平底圆形",
        "隧洞平底圆形": "隧洞-平底圆形",
        "退水闸": "退水闸",
    }
    return alias_map.get(text, text)


def _normalize_section_type_name(section_type: Any) -> str:
    """兼容旧调用入口。"""
    return normalize_section_type_name(section_type)


def is_pressure_pipe_like_section_type(section_type: Any) -> bool:
    """判断结构类型是否按有压管道语义处理。"""
    text = normalize_section_type_name(section_type)
    if StructureType is not None and hasattr(StructureType, "is_pressure_pipe_like_str"):
        return StructureType.is_pressure_pipe_like_str(text)
    return text in {"有压管道", "定向钻", "顶管"}


def normalize_use_increase_flag(value: Any, default: bool = True) -> bool:
    """统一解析 use_increase 标记，兼容批量结果中的新旧键名。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    if not text:
        return default
    if text in {"true", "1", "yes", "y", "on"}:
        return True
    if text in {"false", "0", "no", "n", "off"}:
        return False
    return bool(value)


def _format_metric(value: Any, suffix: str = "m") -> str:
    """格式化可选数值，空值返回空串。"""
    if value is None:
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    return f"{number:.2f}{suffix}"


@dataclass
class SectionResult:
    """断面计算结果"""
    source: str              # 来源标识（如"批量计算-1"、"批量计算-2"等）
    timestamp: float         # 计算时间戳
    section_type: str        # 断面类型（梯形、矩形、圆形、U形等）
    
    # 基本参数
    Q: float = 0.0           # 设计流量 (m³/s)
    n: float = 0.0           # 糙率
    slope_inv: float = 0.0   # 坡降倒数 (1/i)
    
    # 坐标信息（批量计算时使用）
    coord_X: float = 0.0     # X坐标
    coord_Y: float = 0.0     # Y坐标
    
    # 断面尺寸
    B: Optional[float] = None       # 底宽 (m)
    h: Optional[float] = None       # 水深 (m)
    m: Optional[float] = None       # 边坡系数
    D: Optional[float] = None       # 直径 (m) - 圆形断面
    R: Optional[float] = None       # 半径 (m) - U形断面
    H_straight: Optional[float] = None  # 直墙高度 (m) - 圆拱直墙型隧洞/暗涵
    
    # 计算结果
    A: float = 0.0           # 过水面积 (m²)
    V: float = 0.0           # 流速 (m/s)
    X: float = 0.0           # 湿周 (m)
    R_hydraulic: float = 0.0 # 水力半径 (m)
    
    # 加大流量工况
    Q_max: float = 0.0       # 加大流量 (m³/s)
    h_max: float = 0.0       # 加大水深 (m)
    V_max: float = 0.0       # 加大流速 (m/s)
    
    # 超高和净空（用于验证）
    Fb: float = 0.0          # 超高 (m)
    clearance_design: float = 0.0  # 设计净空高度 (m)
    clearance_max: float = 0.0     # 加大净空高度 (m)
    
    # 结构高度（用于计算渠顶高程）
    H_total: float = 0.0    # 结构总高度 (m)
    
    # 基础信息（批量计算专用）
    channel_name: str = ""        # 渠道名称
    channel_level: str = ""       # 渠道类型（支渠/干渠等）
    start_water_level: float = 0.0  # 起始水位 (m)
    start_station: float = 0.0    # 起始桩号
    flow_section: str = ""        # 流量段编号
    building_name: str = ""       # 建筑物名称
    turn_radius: float = 0.0      # 平面转弯半径 (m)，0表示未指定
    pipe_material: str = ""       # 管材（有压管道专用）
    local_loss_ratio: float = 0.0 # 局部损失比例（有压管道专用）
    in_out_raw: str = ""          # 进出口标识原始值（有压管道专用）
    use_increase: bool = True     # 是否采用加大流量工况

    # 原始结果字典（用于导出完整数据）
    raw_result: Dict = field(default_factory=dict)
    
    def get_display_info(self) -> str:
        """获取用于显示的参数信息"""
        if self.section_type == "隧洞-平底圆形":
            parts = []
            d_text = _format_metric(self.D)
            b_text = _format_metric(self.B)
            h_total_text = _format_metric(self.H_total if self.H_total and self.H_total > 0 else None)
            if d_text:
                parts.append(f"D={d_text}")
            if b_text:
                parts.append(f"B={b_text}")
            if h_total_text:
                parts.append(f"H={h_total_text}")
            if parts:
                return ", ".join(parts)
            return f"Q={self.Q:.2f}m³/s, V={self.V:.2f}m/s"
        if self.section_type in {"隧洞-圆拱直墙型", "暗涵-圆拱直墙型"}:
            parts = []
            b_text = _format_metric(self.B)
            h_straight_text = _format_metric(self.H_straight)
            h_total_text = _format_metric(self.H_total if self.H_total and self.H_total > 0 else None)
            theta_deg = None
            if self.raw_result:
                theta_deg = self.raw_result.get("theta_deg", None)
            if b_text:
                parts.append(f"B={b_text}")
            if h_straight_text:
                parts.append(f"H直={h_straight_text}")
            if h_total_text:
                parts.append(f"H={h_total_text}")
            if theta_deg not in (None, ""):
                try:
                    parts.append(f"θ={float(theta_deg):.1f}°")
                except (TypeError, ValueError):
                    pass
            if parts:
                return ", ".join(parts)
            return f"Q={self.Q:.2f}m³/s, V={self.V:.2f}m/s"
        if self.section_type in ('梯形', '矩形') or (self.B is not None and self.h is not None):
            m_str = f", m={self.m:.1f}" if self.m else ""
            return f"B={self.B:.2f}m, h={self.h:.2f}m{m_str}"
        elif self.section_type == '圆形' and self.D is not None:
            return f"D={self.D:.2f}m, h={self.h:.2f}m"
        elif self.section_type == 'U形' and self.R is not None:
            return f"R={self.R:.2f}m, h={self.h:.2f}m"
        else:
            return f"Q={self.Q:.2f}m³/s, V={self.V:.2f}m/s"
    
    def to_node_params(self) -> Dict[str, Any]:
        """转换为推求水面线节点参数格式"""
        compound_params = {}
        if self.section_type == "明渠-复式梯形":
            compound_params = _extract_compound_trapezoid_params(self.raw_result)

        bottom_width = self.B
        if bottom_width is None and compound_params.get("B2") is not None:
            bottom_width = compound_params["B2"]

        params = {
            'flow': self.Q,
            'roughness': self.n,
            'water_depth': self.h,
            'velocity': self.V,
            'use_increase': self.use_increase,
            'x': self.coord_X,
            'y': self.coord_Y,
            'flow_section': self.flow_section,
            'name': self.building_name,
            'section_params': {
                'B': bottom_width,
                'm': self.m,
                'D': self.D,
                'R_circle': self.R,
                'A': self.A,
                'X': self.X,
                'R': self.R_hydraulic,
                'H_total': self.H_total if self.H_total and self.H_total > 0 else None,
                'H_straight': self.H_straight,
                'theta_deg': self.raw_result.get('theta_deg', None) if self.raw_result else None,
                'manual_H_straight': self.raw_result.get('manual_H_straight', None) if self.raw_result else None,
                'used_manual_H_straight': self.raw_result.get('used_manual_H_straight', None) if self.raw_result else None,
                'chamfer_angle': self.raw_result.get('chamfer_angle', None) if self.raw_result else None,
                'chamfer_length': self.raw_result.get('chamfer_length', None) if self.raw_result else None,
                'pipe_material': self.pipe_material or None,
                'local_loss_ratio': self.local_loss_ratio if self.local_loss_ratio else None,
                'in_out_raw': self.in_out_raw or None,
                'use_increase': self.use_increase,
            }
        }
        if compound_params:
            params['section_params'].update(compound_params)
        if self.section_type == "渡槽-U形" and isinstance(self.raw_result, dict):
            for key in ("tie_rod_height", "increase_percent"):
                if self.raw_result.get(key) is not None:
                    params['section_params'][key] = self.raw_result[key]
        spillway_payload = {}
        if isinstance(self.raw_result, dict):
            spillway_payload = self.raw_result.get('spillway_steep_chute', {}) or {}
        if isinstance(spillway_payload, dict) and spillway_payload:
            params['section_params']['spillway_steep_chute'] = copy.deepcopy(spillway_payload)
        # 计算比降
        if self.slope_inv and self.slope_inv > 0:
            params['slope_i'] = 1.0 / self.slope_inv
        
        return params


class SharedDataManager:
    """
    单例模式：管理跨模块断面参数共享
    
    主要功能：
    1. 缓存多流量段批量计算标签页的计算结果
    2. 提供给推求水面线系统导入断面参数
    """
    _instance = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init_data_storage()
        return cls._instance
    
    def _init_data_storage(self):
        """初始化数据存储"""
        self._batch_results: List[SectionResult] = []  # 批量计算结果
        self._listeners: List[callable] = []          # 数据变化监听器
    
    def register_batch_results(self, results: List[Dict[str, Any]]) -> int:
        """
        注册批量计算结果
        
        Args:
            results: 批量计算结果列表
            
        Returns:
            成功注册的数量
        """
        self._batch_results.clear()
        count = 0
        
        for i, result in enumerate(results):
            if result.get('success', False):
                source = f"批量计算-{i+1}"
                section_result = self._extract_section_result(source, result)
                if section_result:
                    self._batch_results.append(section_result)
                    count += 1
        
        if count > 0:
            self._notify_listeners('batch', 'batch_results', self._batch_results)
        
        return count
    
    def _extract_section_result(self, source: str, result: Dict) -> Optional[SectionResult]:
        """从计算结果中提取断面参数"""
        try:
            section_type = _normalize_section_type_name(result.get('section_type', ''))
            use_increase = normalize_use_increase_flag(
                result.get('use_increase', result.get('_use_increase', True)),
                default=True,
            )
            
            # 判断是否为批量计算结果（检测特征字段）
            is_batch = 'coord_X' in result or 'channel_name' in result or 'flow_section' in result
            
            # 倒虹吸特殊处理：不参与水力计算，只记录位置和名称信息
            is_siphon = result.get('is_siphon', False) or section_type == "倒虹吸"
            if is_siphon:
                return SectionResult(
                    source=source,
                    timestamp=time.time(),
                    section_type="倒虹吸",
                    Q=result.get('Q', 0.0),
                    n=result.get('n', 0.014),
                    slope_inv=0,
                    coord_X=result.get('coord_X', 0.0),
                    coord_Y=result.get('coord_Y', 0.0),
                    D=result.get('D', 0.0),
                    flow_section=str(result.get('flow_section', '')),
                    building_name=str(result.get('building_name', '')),
                    turn_radius=float(result.get('turn_radius', 0.0) or 0.0),
                    pipe_material=str(result.get('pipe_material', '') or ''),
                    use_increase=use_increase,
                    raw_result=result
                )
            
            # 闸·分水类特殊处理：不参与断面计算，只记录位置和名称信息
            is_diversion_gate = result.get('is_diversion_gate', False) or "闸" in section_type or "分水" in section_type
            if is_diversion_gate:
                return SectionResult(
                    source=source,
                    timestamp=time.time(),
                    section_type=section_type,
                    Q=result.get('Q', 0.0),
                    n=result.get('n', 0.014),
                    slope_inv=0,
                    coord_X=result.get('coord_X', 0.0),
                    coord_Y=result.get('coord_Y', 0.0),
                    flow_section=str(result.get('flow_section', '')),
                    building_name=str(result.get('building_name', '')),
                    turn_radius=float(result.get('turn_radius', 0.0) or 0.0),
                    use_increase=use_increase,
                    raw_result=result
                )
            
            # 有压管道特殊处理：不参与水力计算，只记录位置、管径和名称信息
            is_pressure_pipe = result.get('is_pressure_pipe', False) or is_pressure_pipe_like_section_type(section_type)
            if is_pressure_pipe:
                return SectionResult(
                    source=source,
                    timestamp=time.time(),
                    section_type=section_type,
                    Q=result.get('Q', 0.0),
                    n=result.get('n', 0.014),
                    slope_inv=0,
                    coord_X=result.get('coord_X', 0.0),
                    coord_Y=result.get('coord_Y', 0.0),
                    D=result.get('D', 0.0),  # 管道直径
                    flow_section=str(result.get('flow_section', '')),
                    building_name=str(result.get('building_name', '')),
                    turn_radius=float(result.get('turn_radius', 0.0) or 0.0),
                    pipe_material=str(result.get('pipe_material', '') or ''),
                    local_loss_ratio=float(result.get('local_loss_ratio', 0.0) or 0.0),
                    in_out_raw=str(result.get('in_out_raw', '') or ''),
                    use_increase=use_increase,
                    raw_result=result
                )

            section_result = SectionResult(
                source=source,
                timestamp=time.time(),
                section_type=section_type,
                Q=result.get('Q', result.get('Q_design', 0)),
                n=result.get('n', result.get('roughness', 0)),
                slope_inv=result.get('slope_inv', 0),
                V=result.get('V_design', result.get('v_design', result.get('V_d', 0))),
                A=result.get('A_design', result.get('area_design', result.get('A_d', 0))),
                use_increase=use_increase,
                raw_result=result
            )
            
            # 提取坐标信息（批量计算时使用）
            if is_batch:
                section_result.coord_X = result.get('coord_X', 0.0)
                section_result.coord_Y = result.get('coord_Y', 0.0)
                section_result.flow_section = str(result.get('flow_section', ''))
                section_result.building_name = str(result.get('building_name', ''))
                section_result.turn_radius = float(result.get('turn_radius', 0.0) or 0.0)
                section_result.channel_name = str(result.get('channel_name', ''))
                section_result.channel_level = str(result.get('channel_level', ''))
                section_result.start_water_level = result.get('start_water_level', 0.0)
                section_result.start_station = result.get('start_station', 0.0)
            
            # 提取断面尺寸
            # 梯形、矩形断面（包括明渠、渡槽、隧洞-圆拱直墙型、矩形暗涵等）
            if section_type == "隧洞-平底圆形":
                section_result.B = result.get('B', None)
                section_result.D = result.get('D', None)
                section_result.h = result.get('h_design', result.get('water_depth', result.get('y_d', None)))
                section_result.H_total = result.get('H_total', 0)
            elif section_type in ('梯形', '矩形') or 'b_design' in result or 'B' in result:
                section_result.B = result.get('b_design', result.get('B', None))
                section_result.h = result.get('h_design', result.get('h', None))
                if section_type in {"隧洞-圆拱直墙型", "暗涵-圆拱直墙型"}:
                    section_result.H_straight = result.get('H_straight', None)
                # 梯形和充水渠类断面都需要把边坡系数传到表3。
                if "梯形" in section_type or section_type in {'梯形', '泄水渠与陡坡'}:
                    section_result.m = result.get('m', 0)
            
            # 圆形断面（明渠-圆形、隧洞-圆形）
            if section_type == '圆形' or '圆形' in section_type or 'D' in result or 'D_design' in result:
                section_result.D = result.get('D', result.get('D_design', None))
                section_result.h = result.get('h_design', result.get('water_depth', result.get('y_d', None)))
            
            # U形断面（渡槽-U形 或 明渠-U形）
            if section_type == 'U形' or 'U形' in section_type or ('R' in result and 'U' in str(result.get('section_type', ''))):
                section_result.R = result.get('R', result.get('R_design', None))
                section_result.h = result.get('h_design', result.get('water_depth', result.get('y_d', None)))
                # 明渠-U形角层边坡系数 m = tan(α)
                if '明渠-U形' in section_type:
                    section_result.m = result.get('m', 0)
            
            # 马蹄形隧洞（半径用小写 'r' 存储）
            if "马蹄形" in section_type or 'r' in result:
                section_result.R = result.get('r', result.get('R_design', None))
                section_result.h = result.get('h_design', result.get('water_depth', result.get('y_d', None)))

            if section_type == "明渠-复式梯形":
                compound_params = _extract_compound_trapezoid_params(result)
                section_result.B = result.get('b_design', compound_params.get('B2', result.get('B', None)))
                section_result.h = result.get('h_design', result.get('h', result.get('water_depth', None)))
            
            # 提取水力参数（兼容不同断面类型的键名）
            section_result.X = result.get('X_design', result.get('wetted_perimeter',
                              result.get('P_design', result.get('P_d', 0))))
            section_result.R_hydraulic = result.get('R_hyd_design', result.get('hydraulic_radius',
                                        result.get('R_design', result.get('R_d', 0))))
            
            # 提取加大流量工况（兼容圆形/隧洞的键名 Q_inc, y_i, V_i）
            section_result.Q_max = result.get('Q_increased', result.get('Q_max', result.get('Q_inc', 0)))
            section_result.h_max = result.get('h_increased', result.get('h_max', result.get('y_i', 0)))
            section_result.V_max = result.get('V_increased', result.get('V_max', result.get('V_i', 0)))
            
            # 提取超高和净空
            section_result.Fb = result.get('Fb', result.get('FB_d', 0))
            section_result.clearance_design = result.get('clearance_design', 0)
            section_result.clearance_max = result.get('clearance_max', 0)
            
            # 提取结构高度（用于计算渠顶高程 = 渠底高程 + 结构高度）
            # 不同结构类型的结构高度取值不同：
            #   明渠-梯形/矩形: 渠道高度 h_prime
            #   明渠-圆形/隧洞-圆形: 设计直径 D
            #   渡槽-U形/矩形: 槽身总高 H_total
            #   隧洞-圆拱直墙型/矩形暗涵: 总高 H_total
            #   隧洞-马蹄形: 2R
            if section_type in ('梯形', '矩形') and 'h_prime' in result:
                # 明渠梯形/矩形：渠道高度 H = h加大 + Fb
                section_result.H_total = result.get('h_prime', 0)
            elif '明渠-' in section_type and 'h_prime' in result:
                # 明渠其他子类型（含明渠-U形、明渠-梯形 等）：h_prime
                section_result.H_total = result.get('h_prime', 0)
            elif section_type == "隧洞-平底圆形":
                section_result.H_total = result.get('H_total', 0)
            elif section_type == '圆形' or '圆形' in section_type:
                # 明渠圆形/隔洞圆形：设计直径 D
                section_result.H_total = result.get('D', result.get('D_design', 0))
            elif '马蹄形' in section_type:
                # 马蹄形隔洞：2R
                r_val = result.get('r', result.get('R_design', 0))
                section_result.H_total = 2 * r_val if r_val else 0
            else:
                # 渡槽(U形/矩形)、隔洞-圆弧直墙型、矩形暗涵等：H_total
                section_result.H_total = result.get('H_total', result.get('H', result.get('h_prime', 0)))
            
            return section_result
            
        except Exception as e:
            print(f"提取断面参数失败: {e}")
            return None
    
    def get_batch_results(self) -> List[SectionResult]:
        """获取批量计算结果"""
        return self._batch_results.copy()
    
    def clear_batch_results(self) -> None:
        """清除批量计算结果"""
        self._batch_results.clear()
    
    def add_listener(self, callback: callable) -> None:
        """添加数据变化监听器"""
        if callback not in self._listeners:
            self._listeners.append(callback)
    
    def remove_listener(self, callback: callable) -> None:
        """移除数据变化监听器"""
        if callback in self._listeners:
            self._listeners.remove(callback)
    
    def _notify_listeners(self, event_type: str, source: str, data: Any) -> None:
        """通知所有监听器数据已更新"""
        for listener in self._listeners:
            try:
                listener(event_type, source, data)
            except Exception as e:
                print(f"通知监听器失败: {e}")
    
    def get_batch_count(self) -> int:
        """获取批量计算结果数量"""
        return len(self._batch_results)
    
    def get_summary(self) -> str:
        """获取当前缓存数据的摘要信息"""
        if self._batch_results:
            return f"【批量计算结果】共 {len(self._batch_results)} 条"
        return "暂无计算结果"


# 全局单例获取函数
_shared_data_manager: Optional[SharedDataManager] = None

def get_shared_data_manager() -> SharedDataManager:
    """获取共享数据管理器单例"""
    global _shared_data_manager
    if _shared_data_manager is None:
        _shared_data_manager = SharedDataManager()
    return _shared_data_manager
