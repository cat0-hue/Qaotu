# -*- coding: utf-8 -*-
"""Cbit 蚀刻的原生 pad-offset 图元配方（离线原型，opt-in）。

当前 u10 网表把每个 Cbit 的 ``etch`` 轮廓以 1,215 点写进 ``local_contours``，
卫生后由 ``merged_etches.etch_C_chip`` 建成每面 528 点的面，10 个单元合计
5,280 个 AEDT 点（占全部合并负片 AEDT 点的 99.3%）。本模块给出不改变关键
几何的候选配方，**只做纯函数与离线对比，不接入默认导出或渲染**：

1. 圆：``r_pad + gap``（默认 60 µm）；
2. 横臂圆角矩形：``(bar_length+2gap) × (bar_width+2gap)``，圆角
   ``fillet + gap``（默认 260 × 22，r=6.5）；
3. 脖子圆角矩形：``(feed_width+2gap) × (neck_length+2gap)``，圆角
   ``gap``（默认 20 × 30，r=5）。

配方是从 ``qlibrary/cbit.py`` 的构造顺序直接推出来的，不是拟合：

* ``pad.buffer(gap, join_style="round")`` 把金属圆盘 55→60、横臂端部
  1.5→6.5、脖子底角 0→5；三个凸角半径因此分别是 ``r_pad+gap``、
  ``fillet+gap``、``gap``。
* ``etch.buffer(-gap_fillet).buffer(gap_fillet)``（opening）只把 C/D 两个
  接近 170° 的角修掉不到 0.02 µm；三个主图元都已带更大圆角，不重复建模。
* ``cbit_gap_CD`` 仍是圆 ``r_pad+gap`` 与脖子侧边
  ``x=±(feed_width/2+gap)`` 的解析交点，与当前导出端公式逐项一致。

本模块不 import Qiskit Metal / Shapely / AEDT。调用方负责把图元离散成面并
与当前轮廓对比；``select_source`` 在最大偏差 >0.05 µm 或特征点差 >0.01 µm
时明确回退现有轮廓。
"""
from __future__ import annotations

import math

#: 验收线。不过就回退轮廓，不放宽。
MAX_DEVIATION_UM = 0.05
MAX_FEATURE_DELTA_UM = 0.01

#: ``Cbit`` 的默认几何参数（与 ``qlibrary/cbit.py`` 一致，单位 µm）。
DEFAULTS = dict(
    r_pad=55.0,
    gap=5.0,
    bar_width=12.0,
    bar_length=250.0,
    feed_width=10.0,
    neck_length=20.0,
    fillet=1.5,
    gap_fillet=1.5,
    neck_fillet=1.5,
)


def _line(p0, p1):
    return {"type": "line", "p0": [float(p0[0]), float(p0[1])],
            "p1": [float(p1[0]), float(p1[1])]}


def _arc(center, radius, a0_deg, a1_deg, ccw=True):
    return {"type": "arc", "c": [float(center[0]), float(center[1])],
            "r": float(radius),
            "a0": math.radians(float(a0_deg)),
            "a1": math.radians(float(a1_deg)),
            "ccw": bool(ccw)}


def _check_positive(**values):
    bad = [name for name, value in values.items() if not float(value) > 0]
    if bad:
        raise ValueError(f"Cbit 图元配方参数必须为正：{bad}")


def etch_primitives(r_pad: float = DEFAULTS["r_pad"],
                    gap: float = DEFAULTS["gap"],
                    bar_width: float = DEFAULTS["bar_width"],
                    bar_length: float = DEFAULTS["bar_length"],
                    feed_width: float = DEFAULTS["feed_width"],
                    neck_length: float = DEFAULTS["neck_length"],
                    fillet: float = DEFAULTS["fillet"],
                    gap_fillet: float = DEFAULTS["gap_fillet"],
                    neck_fillet: float = DEFAULTS["neck_fillet"]) -> list[dict]:
    """返回 3 个原生图元，只覆盖蚀刻轮廓（实例局部坐标，单位 µm）。

    图元类型是 ``circle`` / ``rounded_rectangle``；坐标与尺寸都是数值，可
    直接作为 AEDT ``CreateCircle`` / ``CreateRectangle``+``Fillet``（或一条
    线+弧 ``CreatePolyline``）的参数。

    ``gap_fillet``（etch opening）与 ``neck_fillet``（金属 A/B 凹角）只影响
    C/D 附近不到 0.02 µm 的局部；默认值下不单独建模，见模块说明。参数仍保留
    在签名里，避免调用方以为传了却被静默忽略。
    """
    _check_positive(r_pad=r_pad, gap=gap, bar_width=bar_width,
                    bar_length=bar_length, feed_width=feed_width,
                    neck_length=neck_length)
    non_negative = {"fillet": fillet, "gap_fillet": gap_fillet,
                    "neck_fillet": neck_fillet}
    bad = [name for name, value in non_negative.items() if float(value) < 0]
    if bad:
        raise ValueError(f"Cbit 图元配方圆角不能为负：{bad}")

    bar_size = [bar_length + 2.0 * gap, bar_width + 2.0 * gap]
    bar_radius = fillet + gap
    if bar_radius > 0.5 * min(bar_size):
        raise ValueError(
            f"横臂圆角 {bar_radius} µm 超过半宽/半高 {bar_size}，图元退化")

    neck_size = [feed_width + 2.0 * gap, neck_length + 2.0 * gap]
    neck_radius = gap
    if neck_radius > 0.5 * min(neck_size):
        raise ValueError(
            f"脖子圆角 {neck_radius} µm 超过半宽/半高 {neck_size}，图元退化")

    # 脖子下沿 = -(r_pad + neck_length + gap)，上沿 = -(r_pad - gap)，圆心取中。
    neck_center = [0.0, -(r_pad + 0.5 * neck_length)]
    outer_r = r_pad + gap
    neck_top_y = neck_center[1] + 0.5 * neck_size[1]
    if 0.5 * neck_size[0] >= outer_r:
        raise ValueError("脖子半宽已达到/超过蚀刻圆半径，C/D 交点不存在")
    # 脖子顶角必须藏在圆内；否则圆角矩形顶角的构造会改变配方轮廓。
    if math.hypot(0.5 * neck_size[0], neck_top_y) >= outer_r:
        raise ValueError(
            "脖子顶角已露出蚀刻圆；该参数组合需要重新推导图元配方")

    return [
        {"type": "circle", "name": "etch_pad",
         "center": [0.0, 0.0], "r": outer_r},
        {"type": "rounded_rectangle", "name": "etch_bar",
         "center": [0.0, 0.0], "size": bar_size,
         "corner_radius": bar_radius},
        {"type": "rounded_rectangle", "name": "etch_neck",
         "center": neck_center, "size": neck_size,
         "corner_radius": neck_radius},
    ]


def rounded_rect_segments(prim: dict) -> list[dict]:
    """圆角矩形 → 闭合的直线/圆弧段（与 ``cpw`` 段 schema 相同）。

    段列表首段是直线，可直接交给渲染端 ``_create_arc_ring`` 的
    ``create_polyline(segment_type=...)``；四条直线 + 四个 90° 圆弧。
    """
    if prim.get("type") != "rounded_rectangle":
        raise ValueError(f"不是 rounded_rectangle 图元：{prim.get('type')!r}")
    cx, cy = prim["center"]
    hw = 0.5 * float(prim["size"][0])
    hh = 0.5 * float(prim["size"][1])
    rad = float(prim["corner_radius"])
    if rad <= 0:
        pts = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        segs = [_line(pts[i], pts[(i + 1) % 4]) for i in range(4)]
    else:
        if rad > min(hw, hh):
            raise ValueError(f"圆角 {rad} 超过半宽/半高 {hw},{hh}")
        kx, ky = hw - rad, hh - rad
        segs = [
            _line((-kx, -hh), (kx, -hh)),             # 下边
            _arc((kx, -ky), rad, -90.0, 0.0),         # 右下
            _line((hw, -ky), (hw, ky)),               # 右边
            _arc((kx, ky), rad, 0.0, 90.0),           # 右上
            _line((kx, hh), (-kx, hh)),               # 上边
            _arc((-kx, ky), rad, 90.0, 180.0),        # 左上
            _line((-hw, ky), (-hw, -ky)),             # 左边
            _arc((-kx, -ky), rad, 180.0, 270.0),      # 左下
        ]
    if abs(cx) > 1e-15 or abs(cy) > 1e-15:
        segs = _translate_segments(segs, cx, cy)
    return segs


def _translate_segments(segs, dx: float, dy: float) -> list[dict]:
    out = []
    for seg in segs:
        if seg["type"] == "line":
            out.append(_line((seg["p0"][0] + dx, seg["p0"][1] + dy),
                             (seg["p1"][0] + dx, seg["p1"][1] + dy)))
        else:
            out.append(_arc((seg["c"][0] + dx, seg["c"][1] + dy), seg["r"],
                            math.degrees(seg["a0"]), math.degrees(seg["a1"]),
                            seg["ccw"]))
    return out


def feature_points(r_pad: float = DEFAULTS["r_pad"],
                   feed_width: float = DEFAULTS["feed_width"],
                   gap: float = DEFAULTS["gap"]) -> list[tuple[float, float]]:
    """``cbit_gap_CD`` 的 2 个解析角点（实例局部坐标）。

    与 ``exporters/contribution.py::cbit_features`` 的公式逐项一致：
    ``x=±(feed_width/2+gap)``，``y=-sqrt((r_pad+gap)²-x²)``。圆与脖子侧边
    的解析交点，正好是配方里 ``etch_pad`` 与 ``etch_neck`` 的交点。
    """
    hg = 0.5 * float(feed_width) + float(gap)
    outer_r = float(r_pad) + float(gap)
    if hg >= outer_r:
        raise ValueError("脖子侧边已达到/超过蚀刻圆半径，C/D 交点不存在")
    yg = -math.sqrt(max(outer_r ** 2 - hg * hg, 0.0))
    return [(-hg, yg), (hg, yg)]


def select_source(max_deviation_um: float,
                  feature_delta_um: float,
                  area_delta_um2: float | None = None) -> dict:
    """按验收线选择图元配方或回退轮廓。

    ``max_deviation_um`` 是配方与当前轮廓的最大偏差（双向 Hausdorff 与
    径向取大），``feature_delta_um`` 是 ``cbit_gap_CD`` 特征点位置差。
    任一超线都返回 ``source="contour"``；不做四舍五入、不放宽。
    """
    reasons = []
    if not math.isfinite(float(max_deviation_um)):
        reasons.append("最大偏差不是有限数")
    elif float(max_deviation_um) > MAX_DEVIATION_UM:
        reasons.append(
            f"最大偏差 {float(max_deviation_um):.6g} µm > {MAX_DEVIATION_UM} µm")
    if not math.isfinite(float(feature_delta_um)):
        reasons.append("特征点差不是有限数")
    elif float(feature_delta_um) > MAX_FEATURE_DELTA_UM:
        reasons.append(
            f"特征点差 {float(feature_delta_um):.6g} µm > {MAX_FEATURE_DELTA_UM} µm")
    return {
        "source": "contour" if reasons else "recipe",
        "pass": not reasons,
        "max_deviation_um": float(max_deviation_um),
        "feature_delta_um": float(feature_delta_um),
        "area_delta_um2": (None if area_delta_um2 is None
                           else float(area_delta_um2)),
        "reasons": reasons,
    }
