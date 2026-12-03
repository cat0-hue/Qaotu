# -*- coding: utf-8 -*-
"""spec.py —— 这块芯片的唯一参数源。

命令行参数只覆盖这里；默认值全部来自本文件，不再散落在各个脚本里。
单位：``*um``/``*mm`` 字符串按 QM 习惯写。
"""

from __future__ import annotations

# ---------------------------------------------------------------- 阵列
UNITS = 10                 # 比特数（Q 盘圆心个数）
PITCH_MM = 1.6 * 2 ** 0.5  # 1.6√2 ≈ 2.262742 mm
PITCH = f"{PITCH_MM:.6f}mm"   # 相邻 Q 盘圆心距离

# opt-in 整单元镜像：默认关闭，关闭时默认导出逐字节不变。
#   "x" 把单元所有成员关于该单元 Q 圆心竖线镜像；MIRROR_UNITS 选单元
#   （None = 全部）。由 build_array(unit_mirror=..., mirror_units=...) 覆盖。
UNIT_MIRROR = None
MIRROR_UNITS = None

# ★ 优化时直接改下面两列（每个单元独立，改一个不影响其他单元）：
#   腔长 RES_LENGTHS[i]       —— 最终中心线总长（含末段 500um）
#   耦合长度 COUPLING_LENGTHS[i] —— 与总线平行的耦合段长度
RES_LENGTHS = [
    "4.247899mm", "4.221098mm", "4.194633mm", "4.168499mm", "4.142687mm",
    "4.117194mm", "4.092012mm", "4.067137mm", "4.042562mm", "4.018282mm",
]  # 长度 = UNITS；按 H_UM=500 µm 由目标频率重算
COUPLING_LENGTHS = ["200um"] * 10

# 参考目标（不参与几何；只用于核对/记录，改它们不会改变芯片）
# 频率只是"腔长对应的理论值"，实际以 RES_LENGTHS 为准。
TARGET_FREQ_LO = 7.0           # GHz，频率计划下限
TARGET_FREQ_HI = 7.4           # GHz，频率计划上限
# TARGET_FREQS 是当前 UNITS 的均分值；改 UNITS 后应重新生成
# （界面会自动重排并重算腔长，CLI 可调用 even_target_freqs(UNITS)）。
TARGET_FREQS = [
    7.000000, 7.044444, 7.088889, 7.133333, 7.177778,
    7.222222, 7.266667, 7.311111, 7.355556, 7.400000,
]  # GHz
TARGET_QC = [None] * 10        # 目标 Qc（后续优化填）


def even_target_freqs(n: int) -> list[float]:
    """把 n 个比特的目标频率均匀铺在 [TARGET_FREQ_LO, TARGET_FREQ_HI]。"""
    if n <= 0:
        return []
    if n == 1:
        return [round(0.5 * (TARGET_FREQ_LO + TARGET_FREQ_HI), 6)]
    step = (TARGET_FREQ_HI - TARGET_FREQ_LO) / (n - 1)
    return [round(TARGET_FREQ_LO + i * step, 6) for i in range(n)]

# ---------------------------------------------------------------- CPW
BUS_WIDTH = "10um"
BUS_GAP = "5um"

# ---------------------------------------------------------------- PF
# ★ 支节布局：只改这两个就能改 PF 拓扑（装配、导出、建模都跟这里走）
PF_N_STUBS = 4              # 2 = 只上排两根；4 = 上 2 下 2
PF_STUB_OFFSET = "4000um"   # n=4 时下排接点相对上排的 ±x 偏移
# 下排接点外，总线至少要再延伸这么多；L_ext 不够时自动放大到
# PF_STUB_OFFSET + PF_BUS_EXT_MARGIN（保证下排支节连在总线上）
PF_BUS_EXT_MARGIN = "200um"

# ★ 阵列相对 PF 的位置（PF 固定在 x=0）：
#   PF_L_BUS           —— 上排两根支节接点之间的总线长度
#   PF_LAST_TURN_GAP   —— 默认基准：最后一颗（编号 N-1）第一个转弯中心线
#                         到最近 PF 支节中心线的距离
#   若下面 PF_FIRST_UNIT + PF_FIRST_TURN_GAP 同时给，则改以那颗比特为基准；
#   L_bus 不变，另一端距离由几何自然得到。
PF_L_BUS = "30000um"
PF_LAST_TURN_GAP = "6000um"

# ★ 可选：把阵列定位基准改成任意一颗比特。
#   两者同时给时，u<PF_FIRST_UNIT> 的第一转弯到最近 PF 支节 =
#   PF_FIRST_TURN_GAP；L_bus 固定，另一端间距由几何自然得到（日志会打印）。
#   都为 None 时沿用旧规则：最后一颗 + PF_LAST_TURN_GAP。
PF_FIRST_UNIT = None        # 例如 0 = u0；范围 0..UNITS-1
PF_FIRST_TURN_GAP = None    # 例如 "4000um"

PF_OPTS = dict(
    n_stubs=PF_N_STUBS,
    L1="11280um", L2="11280um", L3="11280um", L4="11280um",
    L_bus=PF_L_BUS,          # 显式值；不再按阵列自动放大
    L_ext="2000um",
    d="100um", R="50um",
    w="10um", w_stub="20um",
    gap_bus="5um", gap_stub="3um",
    stub_offset=PF_STUB_OFFSET,
)

# ---------------------------------------------------------------- 谐振器
RES_LENGTH_SHORTEN = "500um"   # 横臂公式里先减掉，末段再加回
RES_END_EXTENSION = "500um"
RES_PITCH = "50um"            # 相邻横臂中心距（原 100um；50 对应 50um 直径半圆）
TURN_FILLET = "25um"          # 所有转弯角的倒角半径（原 50um）
FIRST_TURN_GAP = "100um"      # 耦合段中心线到第一臂中心线

# 频率 → 腔长的局部修正斜率（GHz/mm）。用于已知仿真 f 时直接估腔长：
#   ΔL = (f_sim - f_target) / FREQ_LENGTH_SLOPE_GHZ_MM
# 实测 6.95–7.15 GHz 约 1.64；解析局部值 7.0→1.648、7.2→1.743、7.4→1.841。
FREQ_LENGTH_SLOPE_GHZ_MM = 1.64

# Moat（Q 层圆形挖空）半径 = JJ 枝节末端到 Q 圆心的距离 + 这个 clearance
MOAT_CLEARANCE = "20um"

# ---------------------------------------------------------------- 导出 / 建模
BRIDGES = False            # 本版先做无空气桥
# 谐振器布桥方式：
#   "exact"    —— 每个单元按自己的 trace 算桥位（0 误差；建模端按单元分组）
#   "template" —— 只算 u0，按 1600um 复制（快；u9 纵向偏差可达 ~48um，但落点检查合格）
BRIDGE_MODE = "exact"

# 后拼接倒角（unite 之后沿边重生，不是导出端预倒）
POST_SPLICE_FILLET_UM = 1.5
# 布尔前伪边塌缩阈值（约 0.036 µm 的 C1 伪边）；不得删约 3.5 µm 的 23° 短边
HYGIENE_COLLAPSE_UM = 0.10
HYGIENE_KEEP_EDGE_UM = 3.0
# 耦合段禁布余量（先切自由区间再布桥）
BRIDGE_KEEPOUT_MARGIN_UM = 60.0
BRIDGE_END_CLEAR_RES_UM = 35.0
# 布桥布局缓存 schema：改布桥算法但没改输入或工艺常量时手动加一，旧缓存即失效
BRIDGE_CACHE_SCHEMA = 1
# 区间桥计划：桥板外沿到禁区的净距（µm）；区间模式显式开启，默认导出不变
BRIDGE_EDGE_CLEAR_UM = 12.0
# 区间桥计划 plan 块 schema
BRIDGE_PLAN_SCHEMA = 1

# ---------------------------------------------------------------- 图元建模默认
# 默认使用原生图元；旧多边形/轮廓路径只作回退或显式 --no-* 对照。
# Flip Q 层金属写 metal_primitives（circle + arc + polyline，渲染端 unite
# 后按声明点做 1.5 µm 后倒角）。
FLIP_PRIMITIVES = True
# Cbit 蚀刻用 1 条闭合轮廓（圆真弧 + bar + 脖子）；金属 pad 用圆 + 2 矩形
# + 6 个凹角补片。失败仍整组回退旧轮廓。
CBIT_ETCH_PRIMITIVES = True
CBIT_PAD_PRIMITIVES = True

# ---------------------------------------------------------------- 原生扫参（opt-in）
# 默认导出不写 native_sweep、variables 仍为 {}。只有显式请求才生成。
NATIVE_SWEEP_SCHEMA = 1
NATIVE_GRAMMAR = {
    "name": "arith1",
    "version": 1,
    "max_len": 256,
    "max_tokens": 64,
    "max_depth": 8,
}
NATIVE_AFFINE_TOL_UM = 1e-6
# 第一版开放轴：臂长 arm_i / 腔长 res_length_i。L_c 会平移 Q 层，默认禁止。
NATIVE_AXIS_KINDS = ("arm", "res_length")
NATIVE_L_C_ALLOWED = False
OUT_NETLIST = f"out/u{UNITS}_netlist.json"   # 跟着 UNITS 走，例如 u10_netlist.json
PORT_PINS = [("pf", "p1", 50.0), ("pf", "p2", 50.0)]


def _to_mm(v) -> float:
    """把 ``'4.2mm'`` / ``'4200um'`` / 4.2 统一成 mm。"""
    s = str(v).strip().lower()
    if s.endswith("um"):
        return float(s[:-2]) * 1e-3
    if s.endswith("nm"):
        return float(s[:-2]) * 1e-6
    if s.endswith("mm"):
        return float(s[:-2])
    return float(s)


def table():
    """每单元一行：可改的腔长/耦合长度，以及由腔长反算的参考频率。

    ``RES_LENGTHS`` / ``COUPLING_LENGTHS`` 是优化变量；``freq_ghz`` 只是
    由当前腔长按 λ/4 反算出来的参考值，``target_freq`` 是记录用的目标。
    ``cli/run.py define`` 会打印这张表。
    """
    from .toolbox_metal.design_resonator import freq_for_length

    rows = []
    # UNITS 和 TARGET_FREQS/TARGET_QC 长度不一致时（例如界面里改过比特数），
    # 目标频率按 7.0–7.4 GHz 重新均分，避免索引越界或显示旧计划。
    targets = (TARGET_FREQS if len(TARGET_FREQS) == UNITS
               else even_target_freqs(UNITS))
    for i in range(UNITS):
        L_mm = _to_mm(RES_LENGTHS[i])
        rows.append(dict(
            unit=i,
            res_length_mm=L_mm,
            coupling_length=COUPLING_LENGTHS[i],
            freq_ghz=freq_for_length(L_mm * 1e-3),   # 由腔长反算
            target_freq=targets[i],                  # 参考目标
            qc_target=TARGET_QC[i] if i < len(TARGET_QC) else None,
        ))
    return rows
