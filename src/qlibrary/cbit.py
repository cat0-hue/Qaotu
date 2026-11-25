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


def _round_metal_corners(poly, targets, radius, reach=None):
    """在 ``targets`` 附近把**凹角**填圆（加金属）。

    做法：闭运算（先膨胀再腐蚀）只改凹角，再与目标附近的小圆取交集，
    避免影响器件其它角。``radius`` / 坐标单位都是 mm。
    """
    if radius <= 0 or poly.is_empty:
        return poly
    reach = 4.0 * radius if reach is None else reach
    closed = poly.buffer(radius, join_style=1).buffer(-radius, join_style=1)
    add = closed.difference(poly).intersection(_mask(targets, reach))
    out = poly.union(add)
    return out if out.is_valid else out.buffer(0)


class Cbit(QComponent):
    """谐振器末端圆盘（默认 r=55 µm）+ 两根短臂。

    脖子与圆盘相接处：
    * 金属 2 个角（A/B）由 ``neck_fillet``（默认 1.5 µm）在组件几何里倒圆；
    * 缝隙 2 个角（C/D）在导出时写进 ``fillet_targets``，由建模端
      在 ``ground_C_chip`` 上统一倒角，避免在 etch 里产生零宽夹缝。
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
            pad = _round_metal_corners(
                pad, [(-half_feed, y_top), (half_feed, y_top)],
                neck_fillet)

        # 4. 单独生成蚀刻缝；不对金属 pad 做额外缓冲。
        etch = None
        if gap > 0:
            etch = pad.buffer(gap, join_style=1)
            if gap_fillet > 0:
                etch = etch.buffer(-gap_fillet, join_style=1).buffer(
                    gap_fillet, join_style=1
                )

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
