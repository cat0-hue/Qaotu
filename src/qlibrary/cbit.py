# -*- coding: utf-8 -*-
"""Cbit：谐振器末端的圆盘 + 两根短臂。

在保持原组件几何逻辑、参数名称和 pin 定义不变的前提下，减少圆弧离散点，
并把重复的坐标变换集中到最后执行，以降低 Qiskit Metal 几何处理开销。

.. image::
    cbit.png

.. meta::
    :description: Cbit
"""

import math

import numpy as np

from qiskit_metal import Dict, draw
from qiskit_metal.qlibrary.core import QComponent


def _mask(targets, reach):
    from shapely.geometry import Point
    from shapely.ops import unary_union
    return unary_union([Point(t).buffer(reach, resolution=32) for t in targets])


def _fillet_concave_corners(poly, targets, radius, reach=None):
    """在 ``targets`` 附近的**凹角**补圆角（加材料），其它角不动。

    闭运算（先膨胀再腐蚀）只填凹角，再与目标附近的小圆取交集，避免影响
    器件其它角。金属 A/B 凹角用这一实现；蚀刻的 bar/圆凹角保持尖角，交给
    unite 后的 HFSS 倒角。``radius`` / 坐标单位都是 mm。
    """
    if radius <= 0 or poly.is_empty:
        return poly
    reach = 4.0 * radius if reach is None else reach
    closed = poly.buffer(radius, join_style=1).buffer(-radius, join_style=1)
    add = closed.difference(poly).intersection(_mask(targets, reach))
    out = poly.union(add)
    return out if out.is_valid else out.buffer(0)


def _open_concave_corners(poly, targets, radius, reach=None):
    """只在 ``targets`` 附近做 opening，用来清理 C/D 拼接点。

    全局 opening 会把脖子底部的凸角重新倒圆；这里把去除量限制在目标附近
    的小圆内，脖子底部保持直角。
    """
    if radius <= 0 or poly.is_empty:
        return poly
    reach = 4.0 * radius if reach is None else reach
    opened = poly.buffer(-radius, join_style=1).buffer(radius, join_style=1)
    remove = poly.difference(opened).intersection(_mask(targets, reach))
    out = poly.difference(remove)
    return out if out.is_valid else out.buffer(0)


def _rounded_rectangle(width, height, radius):
    """以原点为中心的圆角矩形；``radius=0`` 时保持直角。"""
    rect = draw.rectangle(width, height, 0.0, 0.0)
    if radius <= 0:
        return rect
    half_min = 0.5 * min(width, height)
    if radius > half_min:
        raise ValueError(f"圆角 {radius} 超过半宽/半高 {half_min}")
    # 先内缩成直边（mitre），再外扩补圆角；四角圆心距金属角 (±radius)。
    return rect.buffer(-radius, join_style=2).buffer(radius, join_style=1)


def _snap_polygon_vertices(poly, points):
    """把离每个点最近的折线顶点替换成该点（不增点）。

    让 bar/圆交点成为真正的折线顶点：否则交点落在两顶点之间，相邻弦只有
    约 0.7 µm，1.5 µm fillet 的切点长度约 1.26 µm 超出邻边，HFSS 报
    ``cant_blend_vertex``。
    """
    from shapely.geometry import Polygon
    coords = list(poly.exterior.coords)[:-1]
    for px, py in points:
        idx = min(range(len(coords)),
                  key=lambda k: math.dist(coords[k], (px, py)))
        coords[idx] = (float(px), float(py))
    return Polygon(coords)


class Cbit(QComponent):
    """谐振器末端圆盘（默认 r=55 µm）+ 两根短臂。

    脖子与圆盘相接处：
    * 金属 2 个角（A/B）由 ``neck_fillet``（默认 1.5 µm）在组件几何里倒圆；
    * 缝隙 2 个角（C/D）在导出时写进 ``fillet_targets``，由建模端
      在 ``ground_C_chip`` 上统一倒角，避免在 etch 里产生零宽夹缝。

    蚀刻（``etch``，负片）按外法线平移 gap 构造，不做同心放大：
    * 圆：``r_pad + gap``，同心；
    * 横臂：``(bar_length+2gap) × (bar_width+2gap)`` 圆角矩形，圆角等于
      金属的 ``fillet``（默认 1.5 µm），四角圆心相对金属角平移 (±gap, ±gap)；
    * 脖子：``(feed_width+2gap) × (neck_length+2gap)`` 直角矩形，底部保持直角；
    * bar 与圆交界的 4 个凹角在组件里保持尖角；导出端写特征类
      ``cbit_bar_circle_concave``，由 HFSS 在 unite 后倒 1.5 µm。
    """

    # 每个象限的圆弧离散段数。32 对 55 µm 半径的圆盘已足够细，
    # 相比原来的 64，可将圆盘边界顶点数约减半。
    CIRCLE_RESOLUTION = 32

    default_options = Dict(
        r_pad="55um",
        bar_width="12um",
        bar_length="250um",
        fillet="1.5um",
        feed_width="10um",
        neck_length="20um",
        gap="5um",            # 与谐振器 trace_gap 一致，避免连接处台阶
        gap_fillet="1.5um",
        neck_fillet="1.5um",   # 脖子与圆盘相接处：金属 + 缝隙各 2 个角
        layer="1",
    )

    component_metadata = Dict(short_name="cbit", _qgeometry_table_poly="True")
    TOOLTIP = "Round pad with two short arms at the end of a resonator."

    def make(self):
        p = self.parse_options()

        r = float(p.r_pad)
        w = float(p.bar_width)
        length = float(p.bar_length)
        fillet = float(p.fillet)
        feed_w = float(p.feed_width)
        neck = float(p.neck_length)
        gap = float(p.gap)
        gap_fillet = float(p.gap_fillet)
        neck_fillet = float(p.neck_fillet)

        # 参数检查：避免非法尺寸进入 Shapely 布尔/缓冲运算。
        if min(r, w, length, feed_w, neck) <= 0:
            raise ValueError(
                f"{self.name}: r_pad / bar_width / bar_length / "
                "feed_width / neck_length 必须为正"
            )
        if fillet < 0 or gap < 0 or gap_fillet < 0:
            raise ValueError(f"{self.name}: fillet / gap / gap_fillet 不能为负")
        if feed_w > 2 * r:
            raise ValueError(f"{self.name}: feed_width 不能大于圆盘直径")

        # 1. 圆盘与横向短臂合并。降低圆盘离散精度，减少后续布尔运算顶点数。
        disk = draw.Point(0.0, 0.0).buffer(r, resolution=self.CIRCLE_RESOLUTION)
        bar = draw.rectangle(length, w, 0.0, 0.0)
        body = draw.union([disk, bar])

        # 2. 保留原脚本的两组缓冲倒角顺序，避免改变原有几何轮廓。
        if fillet > 0:
            body = body.buffer(fillet, join_style=1).buffer(-fillet, join_style=1)
            body = body.buffer(-fillet, join_style=1).buffer(fillet, join_style=1)

        # 3. 生成连接脖子。顶部稍微压入圆盘，避免连接处出现细小缺口。
        half_feed = 0.5 * feed_w
        radicand = max(r * r - half_feed * half_feed, 0.0)
        sagitta = r - np.sqrt(radicand)
        y_top = -r + sagitta + 0.0005
        y_bottom = -(r + neck)
        neck_rect = draw.rectangle(
            feed_w, y_top - y_bottom, 0.0, 0.5 * (y_top + y_bottom)
        )
        pad = draw.union([body, neck_rect])

        # 脖子与圆盘相接的 2 个金属角（A/B）：直接在组件几何里倒圆。
        if neck_fillet > 0:
            pad = _fillet_concave_corners(
                pad, [(-half_feed, y_top), (half_feed, y_top)],
                neck_fillet)

        # 4. 蚀刻：直边各外移 gap；横臂圆角保留金属半径 fillet，四角圆心
        #    相对金属角沿外法线平移 (±gap, ±gap)；bar 与圆交界的 4 个凹角
        #    保持尖角（由导出端特征类 cbit_bar_circle_concave 在 unite 后
        #    交给 HFSS 倒角）；脖子底部保持直角。金属 pad 不变。
        etch = None
        if gap > 0:
            outer_r = r + gap
            half_bar = 0.5 * w + gap
            if half_bar >= outer_r:
                raise ValueError(f"{self.name}: bar_width/2 + gap 不小于蚀刻圆半径")
            etch = draw.union([
                _snap_polygon_vertices(
                    draw.Point(0.0, 0.0).buffer(
                        outer_r, resolution=self.CIRCLE_RESOLUTION),
                    [(sx * math.sqrt(outer_r * outer_r - half_bar * half_bar),
                      sy * half_bar)
                     for sx in (-1, 1) for sy in (-1, 1)]),
                _rounded_rectangle(length + 2.0 * gap, w + 2.0 * gap, fillet),
                draw.rectangle(feed_w + 2.0 * gap, neck + 2.0 * gap,
                               0.0, -(r + 0.5 * neck)),
            ])
            # C/D 是拼接后才出现的缝；opening 只作用于 C/D 附近，脖子底部
            # 的 2 个直角不受影响。
            if gap_fillet > 0:
                half_neck = 0.5 * feed_w + gap
                y_cd = -math.sqrt(
                    max(outer_r * outer_r - half_neck * half_neck, 0.0))
                etch = _open_concave_corners(
                    etch,
                    [(sx * half_neck, y_cd) for sx in (-1, 1)],
                    gap_fillet)

        # 5. 统一在几何构建完成后做旋转和平移，避免中间对象反复变换。
        origin = (0.0, 0.0)
        pad = draw.translate(
            draw.rotate(pad, p.orientation, origin=origin),
            xoff=p.pos_x,
            yoff=p.pos_y,
        )
        if etch is not None:
            etch = draw.translate(
                draw.rotate(etch, p.orientation, origin=origin),
                xoff=p.pos_x,
                yoff=p.pos_y,
            )
            # 倒角后边界有极近的点，平移到大坐标时 GEOS 会判 invalid；buffer(0) 修复。
            if not etch.is_valid:
                etch = etch.buffer(0)
            self.add_qgeometry("poly", {"etch": etch}, layer=p.layer, subtract=True)
        if not pad.is_valid:
            pad = pad.buffer(0)

        self.add_qgeometry("poly", {"pad": pad}, layer=p.layer, subtract=False)

        # 6. Pin 保持原位置、方向和宽度定义。
        pins = {
            "feed": draw.LineString(
                [(half_feed, y_bottom), (-half_feed, y_bottom)]
            ),
            "arm_left": draw.LineString(
                [(-0.5 * length, -0.5 * w), (-0.5 * length, 0.5 * w)]
            ),
            "arm_right": draw.LineString(
                [(0.5 * length, 0.5 * w), (0.5 * length, -0.5 * w)]
            ),
        }
        pins = draw.translate(
            draw.rotate(pins, p.orientation, origin=origin),
            xoff=p.pos_x,
            yoff=p.pos_y,
        )

        for name, line in pins.items():
            self.add_pin(
                name,
                points=np.asarray(line.coords),
                width=feed_w if name == "feed" else w,
                gap=0.6 * feed_w,
            )

        self.pad_area = pad.area
