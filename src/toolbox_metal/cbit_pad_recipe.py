# -*- coding: utf-8 -*-
"""Cbit 蚀刻的原生 pad-offset 图元配方（离线原型，opt-in）。

当前 u10 网表把每个 Cbit 的 ``etch`` 轮廓写进 ``local_contours``，卫生后由
``merged_etches.etch_C_chip`` 合并。本模块给出与 ``qlibrary/cbit.py`` 同源的
候选配方，**只做纯函数与离线对比，不接入默认导出或渲染**：

1. 圆：``r_pad + gap``（默认 60 µm），同心；调用方在 AEDT 里按 32 段/象限
   折线建（与 ``qlibrary/cbit.py`` 一致），不是 raw ``CreateCircle``；
2. 横臂圆角矩形：``(bar_length+2gap) × (bar_width+2gap)``，圆角
   ``fillet``（默认 1.5），四角圆心相对金属角平移 (±gap, ±gap)；
3. 脖子矩形：``(feed_width+2gap) × (neck_length+2gap)``，圆角 0（直角）。

bar 与圆交界的 4 个凹角在组件 etch 里保持尖角；导出端把它们写成
``features.cbit_bar_circle_concave``，由 HFSS 在 subtract/unite 之后统一倒
1.5 µm。本配方的 3 个图元只描述倒角前的 etch 工具轮廓。

配方是从 ``qlibrary/cbit.py`` 的构造顺序直接推出来的，不是拟合。金属 pad
与 ``neck_fillet``（A/B 凹角）不参与蚀刻图元；``gap_fillet`` 的 opening 只
清理 C/D 拼接点，不改变本配方的三个主图元。
``cbit_gap_CD`` 仍是圆 ``r_pad+gap`` 与脖子侧边
``x=±(feed_width/2+gap)`` 的解析交点，与当前导出端公式逐项一致。

``horizontal_fillet`` / ``vertical_fillet`` / ``fillet_segments`` 是金属 pad
配方的凹角补片（同一套几何），etch 配方不追加它们。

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


def _arc_between(center, radius, p0, p1):
    """从 ``p0`` 到 ``p1`` 走短弧的 arc 段（角度制输入，内部存弧度）。"""
    a0 = math.atan2(p0[1] - center[1], p0[0] - center[0])
    a1 = math.atan2(p1[1] - center[1], p1[0] - center[0])
    sweep = a1 - a0
    while sweep > math.pi:
        sweep -= 2.0 * math.pi
    while sweep < -math.pi:
        sweep += 2.0 * math.pi
    return {"type": "arc", "c": [float(center[0]), float(center[1])],
            "r": float(radius), "a0": a0, "a1": a0 + sweep,
            "ccw": bool(sweep > 0)}


def _patch_dict(name, corner, line_point, circle_point, arc_center,
                fillet, outer_r):
    return {"type": "corner_fillet", "name": name,
            "corner": [float(corner[0]), float(corner[1])],
            "line_point": [float(line_point[0]), float(line_point[1])],
            "circle_point": [float(circle_point[0]), float(circle_point[1])],
            "arc_center": [float(arc_center[0]), float(arc_center[1])],
            "r": float(fillet), "outer_r": float(outer_r)}


def horizontal_fillet(sx: int, sy: int, outer_r: float, edge: float,
                      fillet: float, prefix: str) -> dict:
    """横臂边 ``y=sy*edge`` 与圆 ``outer_r`` 交界的凹角补片。"""
    if fillet <= 0:
        raise ValueError("fillet 必须为正才能构造凹角补片")
    ay = sy * (edge + fillet)
    radicand = (outer_r + fillet) ** 2 - ay ** 2
    if radicand <= 0:
        raise ValueError("横臂边与圆没有凹角交点")
    ax = sx * math.sqrt(radicand)
    corner = (sx * math.sqrt(outer_r ** 2 - edge ** 2), sy * edge)
    line_point = (ax, sy * edge)
    arc_center = (ax, ay)
    scale = outer_r / (outer_r + fillet)
    tag = ("p" if sx > 0 else "n") + ("p" if sy > 0 else "n")
    return _patch_dict(f"{prefix}_{tag}", corner, line_point,
                       (scale * ax, scale * ay), arc_center, fillet, outer_r)


def vertical_fillet(sx: int, outer_r: float, half_width: float,
                    fillet: float, prefix: str) -> dict:
    """脖子竖边 ``x=sx*half_width`` 与圆 ``outer_r`` 交界的下方凹角补片。"""
    if fillet <= 0:
        raise ValueError("fillet 必须为正才能构造凹角补片")
    cx = sx * (half_width + fillet)
    radicand = (outer_r + fillet) ** 2 - cx ** 2
    if radicand <= 0:
        raise ValueError("脖子竖边与圆没有凹角交点")
    cy = -math.sqrt(radicand)
    corner = (sx * half_width, -math.sqrt(outer_r ** 2 - half_width ** 2))
    line_point = (sx * half_width, cy)
    arc_center = (cx, cy)
    scale = outer_r / (outer_r + fillet)
    tag = "p" if sx > 0 else "n"
    return _patch_dict(f"{prefix}_{tag}", corner, line_point,
                       (scale * cx, scale * cy), arc_center, fillet, outer_r)


def fillet_segments(prim: dict) -> list[dict]:
    """凹角补片 → 闭合的直线/圆弧段（直线 → 凹角弧 → 蚀刻圆短弧）。"""
    if prim.get("type") != "corner_fillet":
        raise ValueError(f"不是 corner_fillet 图元：{prim.get('type')!r}")
    corner = prim["corner"]
    line_point = prim["line_point"]
    circle_point = prim["circle_point"]
    arc_center = prim["arc_center"]
    center = (0.0, 0.0)
    return [
        _line(corner, line_point),
        _arc_between(arc_center, prim["r"], line_point, circle_point),
        _arc_between(center, prim["outer_r"], circle_point, corner),
    ]


def primitive_segments(prim: dict) -> list[dict]:
    """任意配方图元 → 闭合段列表。"""
    if prim.get("type") == "rounded_rectangle":
        return rounded_rect_segments(prim)
    if prim.get("type") == "corner_fillet":
        return fillet_segments(prim)
    raise ValueError(f"不支持的配方图元：{prim.get('type')!r}")


def etch_primitives(r_pad: float = DEFAULTS["r_pad"],
                    gap: float = DEFAULTS["gap"],
                    bar_width: float = DEFAULTS["bar_width"],
                    bar_length: float = DEFAULTS["bar_length"],
                    feed_width: float = DEFAULTS["feed_width"],
                    neck_length: float = DEFAULTS["neck_length"],
                    fillet: float = DEFAULTS["fillet"],
                    gap_fillet: float = DEFAULTS["gap_fillet"],
                    neck_fillet: float = DEFAULTS["neck_fillet"]) -> list[dict]:
    """返回蚀刻图元（实例局部坐标，单位 µm）。

    图元类型是 ``circle`` / ``rounded_rectangle`` / ``corner_fillet``；坐标
    与尺寸都是数值，可直接作为 AEDT ``CreateCircle`` / ``CreateRectangle``
    （+ ``Fillet``）或 ``CreatePolyline`` 的参数。

    ``gap_fillet``（C/D opening）与 ``neck_fillet``（金属 A/B 凹角）只影响
    拼接点不到 0.02 µm 的局部；默认值下不单独建模，见模块说明。参数仍保留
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
    bar_radius = float(fillet)
    if bar_radius > 0.5 * min(bar_size):
        raise ValueError(
            f"横臂圆角 {bar_radius} µm 超过半宽/半高 {bar_size}，图元退化")

    neck_size = [feed_width + 2.0 * gap, neck_length + 2.0 * gap]
    neck_radius = 0.0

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

    prims = [
        {"type": "circle", "name": "etch_pad",
         "center": [0.0, 0.0], "r": outer_r},
        {"type": "rounded_rectangle", "name": "etch_bar",
         "center": [0.0, 0.0], "size": bar_size,
         "corner_radius": bar_radius},
        {"type": "rounded_rectangle", "name": "etch_neck",
         "center": neck_center, "size": neck_size,
         "corner_radius": neck_radius},
    ]
    return prims


def pad_primitives(r_pad: float = DEFAULTS["r_pad"],
                   bar_width: float = DEFAULTS["bar_width"],
                   bar_length: float = DEFAULTS["bar_length"],
                   feed_width: float = DEFAULTS["feed_width"],
                   neck_length: float = DEFAULTS["neck_length"],
                   fillet: float = DEFAULTS["fillet"],
                   neck_fillet: float = DEFAULTS["neck_fillet"]) -> list[dict]:
    """金属 pad 的图元配方（实例局部 µm）。

    圆 ``r_pad`` + 横臂 ``bar_length × bar_width``（圆角 ``fillet``）+
    脖子 ``feed_width × neck_length``（直角）+ bar/圆 4 个凹角补片
    （``fillet``）+ 脖子 A/B 2 个凹角补片（``neck_fillet``）。金属 pad 的
    两个脖子底角是直角。

    脖子矩形顶部按组件同一算法压进圆盘（``y_top = -r + sagitta + 0.0005``，
    高度因此比标称 ``neck_length`` 多约 ``sagitta``），否则圆盘与脖子只在
    切点相接，union 会留下缝。
    """
    _check_positive(r_pad=r_pad, bar_width=bar_width,
                    bar_length=bar_length, feed_width=feed_width,
                    neck_length=neck_length)
    bad = [name for name, value in (("fillet", fillet),
                                    ("neck_fillet", neck_fillet))
           if float(value) < 0]
    if bad:
        raise ValueError(f"Cbit 金属配方圆角不能为负：{bad}")
    bar_size = [float(bar_length), float(bar_width)]
    if float(fillet) > 0.5 * min(bar_size):
        raise ValueError(f"横臂圆角 {fillet} µm 超过半宽/半高 {bar_size}")
    half_feed = 0.5 * float(feed_width)
    sagitta = float(r_pad) - math.sqrt(float(r_pad) ** 2 - half_feed ** 2)
    y_top = -float(r_pad) + sagitta + 0.0005
    y_bottom = -(float(r_pad) + float(neck_length))
    neck_center = [0.0, 0.5 * (y_top + y_bottom)]
    neck_size = [float(feed_width), y_top - y_bottom]
    prims = [
        {"type": "circle", "name": "pad_disk",
         "center": [0.0, 0.0], "r": float(r_pad)},
        {"type": "rounded_rectangle", "name": "pad_bar",
         "center": [0.0, 0.0], "size": bar_size,
         "corner_radius": float(fillet)},
        {"type": "rounded_rectangle", "name": "pad_neck",
         "center": neck_center, "size": neck_size,
         "corner_radius": 0.0},
    ]
    if fillet > 0:
        prims.extend(
            horizontal_fillet(sx, sy, float(r_pad), 0.5 * float(bar_width),
                              float(fillet), "pad_fillet")
            for sx in (1, -1) for sy in (1, -1))
    if neck_fillet > 0:
        prims.extend(
            vertical_fillet(sx, float(r_pad), 0.5 * float(feed_width),
                            float(neck_fillet), "pad_neck_fillet")
            for sx in (1, -1))
    return prims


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
