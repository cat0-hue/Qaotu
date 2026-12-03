# -*- coding: utf-8 -*-
"""Flip Q 层金属的原生图元配方（opt-in，离线）。

当前导出把 ``FlipUnit`` 的 ``Q_pad`` / ``C1_2`` / ``C1_3`` / ``C1_4`` 写成
上千点的 ``local_contours`` 轮廓（Q_pad 1339 点）。本模块把它们拆成 AEDT
原生图元，由渲染端逐面 unite：

* ``Q_pad`` = 圆盘 ``circle`` + 两片 ``pie`` 扇形 + 一条 45° 引线
  ``polyline``（四角矩形，旋转 -45°）；
* ``C1_x`` = 一片 ``annulus`` 扇环（``arc``，inner=r_in, outer=r_out）。

扇形一律用 ``arc`` 图元的线优先约定，与 ``native_sweep`` / ``_native_arc_points``
相同：

* 环形扇区 ``[Line, Arc, Line, Arc]``（从 a1 径向线中点起笔）；
* 实心扇形（inner=0）``[Line, Arc]``（圆心 → 弧起点/中点/终点，收口由
  ``close_surface`` 补回圆心）。

1.5 µm 圆角：图元本身是尖角。扇区工具（``arc`` 图元的 inner/outer 两段
圆弧 + 两条径向线）没有圆角参数，能在图元里直接表达的只有圆盘/扇环的圆弧
本身；union 之后才出现的角（圆盘∩扇形、引线∩扇环外弧、引线端角、扇区
四角）在本模块里逐个算出来，随面一起写进网表的 ``fillet_points``，由渲染
端在 unite 之后用 HFSS 后倒角。不静默省略，也不提前烤圆角坐标。

本模块只做纯标准库计算，不 import Qiskit Metal / Shapely / AEDT。调用方
（导出端）负责把图元写进实例；渲染端负责建面、unite、后倒角。

参数单位：全部 µm；角度单位度。
"""
from __future__ import annotations

import math

#: 验收线：图元并集（后倒角）与现有轮廓的 Hausdorff / 面积差。
MAX_DEVIATION_UM = 0.05
#: 默认 1.5 µm 后倒角半径（与 ``spec.POST_SPLICE_FILLET_UM`` 一致）。
DEFAULT_FILLET_UM = 1.5

#: 允许出现在 Flip 面配方里的图元类型。
PRIMITIVE_TYPES = ("circle", "arc", "polyline", "rectangle")


def _num(v: float) -> str:
    """图元参数 → arith1 数字串（不带单位；渲染端 ``native_to_aedt`` 补 um）。"""
    v = float(v)
    if not math.isfinite(v):
        raise ValueError(f"图元参数不是有限值：{v!r}")
    if abs(v) < 5e-13:
        v = 0.0
    s = f"{v:.12f}".rstrip("0").rstrip(".")
    return s or "0"


def _pt(x: float, y: float) -> list[str]:
    return [_num(x), _num(y)]


def _check_positive(**values) -> None:
    bad = [name for name, value in values.items() if not float(value) > 0]
    if bad:
        raise ValueError(f"Flip 图元配方参数必须为正：{bad}")


def _check_non_negative(**values) -> None:
    bad = [name for name, value in values.items() if float(value) < 0]
    if bad:
        raise ValueError(f"Flip 图元配方圆角不能为负：{bad}")


def _lead_corners(W_JJ: float, l_jj: float, angle_deg: float = 45.0):
    """JJ 引线四角：宽 ``W_JJ``、长 ``l_jj``，从原点沿 ``angle_deg``。

    与组件 ``draw.rectangle ... rotate(-45°)`` 等价：矩形先在 +Y 方向，
    再转到 ``angle_deg``。这里直接沿方向向量 ``u`` 与法向 ``n`` 构造。
    """
    hw = 0.5 * W_JJ
    th = math.radians(angle_deg)
    ux, uy = math.cos(th), math.sin(th)
    nx, ny = -math.sin(th), math.cos(th)
    return [
        (s * hw * nx, s * hw * ny) for s in (-1.0, +1.0)
    ] + [
        (l_jj * ux + s * hw * nx, l_jj * uy + s * hw * ny)
        for s in (+1.0, -1.0)
    ]


def _lead_side_cross(r: float, W_JJ: float, angle_deg: float = 45.0):
    """引线两条侧边与半径 ``r`` 圆的交点（沿侧边参数 t>0）。"""
    hw = 0.5 * W_JJ
    if r <= hw:
        raise ValueError(f"引线半宽 {hw} 已达到/超过圆半径 {r}")
    t = math.sqrt(r * r - hw * hw)
    th = math.radians(angle_deg)
    ux, uy = math.cos(th), math.sin(th)
    nx, ny = -math.sin(th), math.cos(th)
    return [((t * ux + s * hw * nx), (t * uy + s * hw * ny))
            for s in (+1.0, -1.0)]


def _pie(radius: float, axis_deg: float, half_deg: float,
         name: str = "fan") -> dict:
    """实心扇形图元（inner=0）：线优先 ``[Line, Arc]``。"""
    return {
        "type": "arc", "name": name, "center": _pt(0.0, 0.0),
        "inner": _num(0.0), "outer": _num(radius),
        "start_deg": _num(axis_deg - half_deg),
        "sweep_deg": _num(2.0 * half_deg), "z": _num(0.0),
    }


def _annulus(r_in: float, r_out: float, axis_deg: float, half_deg: float,
             name: str = "fan") -> dict:
    """环形扇区图元：线优先 ``[Line, Arc, Line, Arc]``。"""
    return {
        "type": "arc", "name": name, "center": _pt(0.0, 0.0),
        "inner": _num(r_in), "outer": _num(r_out),
        "start_deg": _num(axis_deg - half_deg),
        "sweep_deg": _num(2.0 * half_deg), "z": _num(0.0),
    }


def q_pad_geometry(radius_Q: float, deg_Q: float, W_JJ: float,
                   gap_Q_C: float, W_C1: float, gap_50um: float,
                   sub_Q: float) -> dict:
    """返回 Q pad 的图元与后倒角点（实例局部，µm）。

    与 ``qlibrary/flip_q.py::q_shapes`` 同一构造顺序：

    * 圆盘 ``r=radius_Q``；
    * 两片 ``deg_Q`` 扇形，轴 45°/225°，半径 ``r_tab``；
    * 引线矩形 ``W_JJ × l_jj``，绕原点 -45°。
    """
    _check_positive(radius_Q=radius_Q, deg_Q=deg_Q, W_JJ=W_JJ,
                    W_C1=W_C1, gap_50um=gap_50um)
    _check_non_negative(gap_Q_C=gap_Q_C, sub_Q=sub_Q)
    if not 0.0 < deg_Q < 90.0:
        raise ValueError(f"deg_Q 须在 (0, 90)，实际 {deg_Q}")
    r_tab = float(radius_Q) + float(gap_Q_C) + float(W_C1) - float(sub_Q)
    l_jj = float(radius_Q) + float(gap_Q_C) + float(W_C1) + float(gap_50um) - 20.0
    if r_tab <= radius_Q:
        raise ValueError(f"扇形半径 r_tab={r_tab} 不大于圆盘 {radius_Q}")
    if l_jj <= r_tab:
        raise ValueError(f"引线长 l_jj={l_jj} 不超出扇形半径 {r_tab}")
    if 2.0 * r_tab * math.sin(math.radians(deg_Q)) <= W_JJ:
        raise ValueError("引线宽度不小于扇形弧长；扇形/引线并集假设失效")

    primitives = [
        {"type": "circle", "name": "disk", "center": _pt(0.0, 0.0),
         "r": _num(radius_Q), "z": _num(0.0)},
        _pie(r_tab, 45.0, deg_Q, "fan_pos"),
        _pie(r_tab, 225.0, deg_Q, "fan_neg"),
        {"type": "polyline", "name": "lead",
         "points": [[float(x), float(y)] for x, y in _lead_corners(W_JJ, l_jj, 45.0)],
         "closed": True, "z": _num(0.0)},
    ]

    corners = []
    for axis in (45.0, 225.0):
        for sign in (-1.0, +1.0):
            ang = math.radians(axis + sign * deg_Q)
            corners.append((radius_Q * math.cos(ang), radius_Q * math.sin(ang)))
            corners.append((r_tab * math.cos(ang), r_tab * math.sin(ang)))
    corners.extend(_lead_side_cross(r_tab, W_JJ, 45.0))
    hw = 0.5 * W_JJ
    th = math.radians(45.0)
    ux, uy = math.cos(th), math.sin(th)
    nx, ny = -math.sin(th), math.cos(th)
    corners.extend((l_jj * ux + s * hw * nx, l_jj * uy + s * hw * ny)
                   for s in (+1.0, -1.0))
    return {"row": "Q_pad", "primitives": primitives,
            "fillet_points": [list(p) for p in corners]}


def coupler_geometry(radius_Q: float, gap_Q_C: float, W_C1: float,
                     deg_Q_C: float, axis_deg: float) -> dict:
    """返回一块耦合器扇环的图元与后倒角点（实例局部，µm）。"""
    _check_positive(radius_Q=radius_Q, W_C1=W_C1, deg_Q_C=deg_Q_C)
    _check_non_negative(gap_Q_C=gap_Q_C)
    if not 0.0 < deg_Q_C < 90.0:
        raise ValueError(f"deg_Q_C 须在 (0, 90)，实际 {deg_Q_C}")
    r_in = float(radius_Q) + float(gap_Q_C)
    r_out = r_in + float(W_C1)
    if r_in <= 0:
        raise ValueError(f"扇环内半径必须为正，实际 {r_in}")

    corners = []
    for sign in (-1.0, +1.0):
        ang = math.radians(axis_deg + sign * deg_Q_C)
        corners.append([r_in * math.cos(ang), r_in * math.sin(ang)])
        corners.append([r_out * math.cos(ang), r_out * math.sin(ang)])
    return {"primitives": [_annulus(r_in, r_out, axis_deg, deg_Q_C, "fan")],
            "fillet_points": corners}


def flip_faces(radius_Q: float, deg_Q: float, W_JJ: float, gap_Q_C: float,
               W_C1: float, gap_50um: float, sub_Q: float, deg_Q_C: float,
               fillet_um: float = DEFAULT_FILLET_UM,
               with_couplers: bool = True,
               coupler_axes=((90.0, "cpl1"), (180.0, "cpl2"),
                             (270.0, "cpl3"))) -> list[dict]:
    """一个 FlipUnit 的全部金属面配方（Q_pad + 三块 C1_x）。

    每面带 ``row`` / ``primitives`` / ``fillet_radius_um`` /
    ``fillet_points``；行名与 ``qlibrary/flip_q.py::FlipUnit.make`` 一致。
    """
    _check_non_negative(fillet_um=fillet_um)
    q = q_pad_geometry(radius_Q, deg_Q, W_JJ, gap_Q_C, W_C1,
                       gap_50um, sub_Q)
    faces = [{
        "row": "Q_pad",
        "primitives": q["primitives"],
        "fillet_radius_um": float(fillet_um),
        "fillet_points": q["fillet_points"],
    }]
    if with_couplers:
        for k, (axis, _tag) in enumerate(coupler_axes):
            body = coupler_geometry(radius_Q, gap_Q_C, W_C1, deg_Q_C, float(axis))
            faces.append({
                "row": f"C1_{2 + k}",
                "primitives": body["primitives"],
                "fillet_radius_um": float(fillet_um),
                "fillet_points": body["fillet_points"],
            })
    return faces


def primitive_arc_points(prim: dict) -> tuple[list[tuple[float, float]], list[str]]:
    """与渲染端 ``_native_arc_points`` 同一约定的离线复算（测试/报告用）。

    返回 ``(points, kinds)``；坐标是 µm 数值。环形扇区从 a1 径向线半径中点
    起笔，实心扇形从圆心起笔。
    """
    if prim.get("type") != "arc":
        raise ValueError(f"不是 arc 图元：{prim.get('type')!r}")
    cx, cy = (float(v) for v in prim["center"])
    ri, ro = float(prim["inner"]), float(prim["outer"])
    a0 = math.radians(float(prim["start_deg"]))
    sw = math.radians(float(prim["sweep_deg"]))
    am = a0 + 0.5 * sw
    a1 = a0 + sw

    def pt(radius, ang):
        return (cx + radius * math.cos(ang), cy + radius * math.sin(ang))

    outer = [pt(ro, a0), pt(ro, am), pt(ro, a1)]
    if abs(ri) < 5e-13:
        return [(cx, cy)] + outer, ["Line", "Arc"]
    inner = [pt(ri, a1), pt(ri, am), pt(ri, a0)]
    mid = pt(0.5 * (ri + ro), a1)
    return [mid] + inner + outer, ["Line", "Arc", "Line", "Arc"]
