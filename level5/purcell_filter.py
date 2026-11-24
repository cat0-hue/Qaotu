# -*- coding: utf-8 -*-
"""purcell_filter.py —— Purcell filter（PF）的 QM 组件。

几何完全对齐参考实现 ``purcell_hfss.py``（纯 Python 版本）：
    总线（直） + 2/4 根 L 形支节（各自 90° 弯头 + 长直段），支节末端短接到地。

默认 4 根（上 2 下 2）的拓扑（y 向上）::

                    支节1（向左）                     支节2（向右）
        ◄──────────────────────┐              ┌──────────────────────►
                              │              │
                              │              │         d = 100
    ══════════════════════════╧══════════════╧════════════════════════  总线 y = 0
     │                                                          │
     │                                                          │
    ◄┘                                                          └►
       支节3（向左）                                   支节4（向右）

    上排接点 x = ±L_bus/2；下排接点 x = ±(L_bus/2 + stub_offset)
    总线两端 x = ±(L_bus/2 + L_ext)
    ``n_stubs="2"`` 时只画上排两根（L1 / L2）

参数
----
``L1`` / ``L2``      上排支节长度（中心线，含弯头）
``L3`` / ``L4``      下排支节长度；缺省沿用 L1 / L2
``n_stubs``          支节根数，2 或 4（默认 4）
``stub_offset``      n_stubs=4 时下排接点相对上排的 x 偏移
``L_bus``            上排两个支节接点之间的距离
``L_ext``            接点外总线延伸到端口的长度
``d``                总线中心线到支节中心线的距离
``R``                90° 弯头半径
``w``                总线中心导体宽度
``w_stub``           支节中心导体宽度（金属和缝都按此宽度，默认 20 µm）
``gap_bus``         总线间隙
``gap_stub``        支节间隙

注意：支节金属宽度用 ``w_stub``（默认 20 µm），不是总线半宽 ``w/2``。
缝的外轮廓半宽是 ``w_stub/2 + gap_stub``。代码、导出和文档保持一致。
``make()`` 会按 ``pos_x`` / ``pos_y`` / ``orientation`` 变换几何和引脚。

.. image::
    purcell_filter.png

.. meta::
    :description: Purcell Filter
"""

from __future__ import annotations

import math

from qiskit_metal import Dict, draw
from qiskit_metal.qlibrary.core import QComponent


# 缝末端两个角的倒角半径（µm，按参考实现的补料半径 1.5）
FILLET_TIP_UM = 1.5


def _arc(cx, cy, radius, a0, a1, n=32):
    """圆弧采样点（度）。"""
    return [
        [
            cx + radius * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
            cy + radius * math.sin(math.radians(a0 + (a1 - a0) * i / n)),
        ]
        for i in range(n + 1)
    ]


def stub_points(xj, length, side, hw, d, r, tip_ext=0.0, y_start=0.0):
    """一根支节的闭合点列（默认从 y_start 出发，含 90° 弯头）。

    源层对接时 ``y_start`` 取总线导体半宽，与总线共边、不重叠。

    与参考实现 ``_stub_polygon`` 逐点一致。
    """
    h = d - r
    s = length - h - 0.5 * math.pi * r
    cx, cy = xj + side * r, h
    pts = [[xj + side * hw, y_start], [xj + side * hw, h]]
    if side < 0:
        pts += _arc(cx, cy, r - hw, 0.0, 90.0)
        pts += [[xj - r - s - tip_ext, d - hw], [xj - r - s - tip_ext, d + hw]]
        pts += _arc(cx, cy, r + hw, 90.0, 0.0)
        pts += [[xj + hw, y_start]]
    else:
        pts += _arc(cx, cy, r - hw, 180.0, 90.0)
        pts += [[xj + r + s + tip_ext, d - hw], [xj + r + s + tip_ext, d + hw]]
        pts += _arc(cx, cy, r + hw, 90.0, 180.0)
        pts += [[xj - hw, y_start]]
    return pts


def fillet_vertices(pts, radii, n=8):
    """把 pts 里指定下标的顶点用圆弧替换（只对 90° 角，半径 µm）。

    ``radii`` = {索引: 半径}。索引是**原始** pts 的下标。
    """
    out = []
    n_pts = len(pts)
    for i, p in enumerate(pts):
        r = radii.get(i)
        if not r:
            out.append(list(p))
            continue
        a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n_pts]
        v1 = (a[0] - b[0], a[1] - b[1])
        v2 = (c[0] - b[0], c[1] - b[1])
        l1 = math.hypot(*v1)
        l2 = math.hypot(*v2)
        if l1 < 1e-12 or l2 < 1e-12:
            out.append(list(b))
            continue
        cs = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
        ang = math.acos(cs)
        if ang < 1e-6 or abs(ang - math.pi) < 1e-6:
            out.append(list(b))
            continue
        t = min(r / math.tan(ang / 2), 0.45 * l1, 0.45 * l2)
        r_eff = t * math.tan(ang / 2)
        p1 = (b[0] + v1[0] / l1 * t, b[1] + v1[1] / l1 * t)
        p2 = (b[0] + v2[0] / l2 * t, b[1] + v2[1] / l2 * t)
        bis = (v1[0] / l1 + v2[0] / l2, v1[1] / l1 + v2[1] / l2)
        bl = math.hypot(*bis) or 1.0
        cen = (b[0] + bis[0] / bl * r_eff / math.sin(ang / 2),
               b[1] + bis[1] / bl * r_eff / math.sin(ang / 2))
        a1 = math.atan2(p1[1] - cen[1], p1[0] - cen[0])
        a2 = math.atan2(p2[1] - cen[1], p2[0] - cen[0])
        da = a2 - a1
        while da > math.pi:
            da -= 2 * math.pi
        while da < -math.pi:
            da += 2 * math.pi
        for k in range(n + 1):
            aa = a1 + da * k / n
            out.append([cen[0] + r_eff * math.cos(aa), cen[1] + r_eff * math.sin(aa)])
    return out

def stub_layout(Lb, L1, L2, L3, L4, offset, n_stubs):
    """返回 [(x, side, sy, length), ...]。

    side = -1 向左弯 / +1 向右弯；sy = +1 朝上 / -1 朝下。
      n=2: (-Lb/2,-1,+1,L1)  (+Lb/2,+1,+1,L2)
      n=4: 再加 (-Lb/2-offset,-1,-1,L3)  (+Lb/2+offset,+1,-1,L4)
    """
    h = 0.5 * Lb                       # 支节在 ±L_bus/2（与参考 junctions() 一致）
    out = [(-h, -1, +1, L1), (h, +1, +1, L2)]
    if int(n_stubs) == 4:
        out += [(-h - offset, -1, -1, L3), (h + offset, +1, -1, L4)]
    elif int(n_stubs) != 2:
        raise ValueError("n_stubs 只支持 2 或 4")
    return out


def mirror_y(pts):
    """把朝上的支节点列翻成朝下（关于 y=0 镜像）。

    镜像会把环的**绕向**反过来（逆时针→顺时针），弧拟合和 AEDT 建面都会因此
    与上排不一致（弧段绕向错、甚至建不出来）。所以镜像后再**反转点序**，
    让绕向与上排完全相同 —— 这样上下两根就是"同一种画法"。
    """
    return [[x, -y] for x, y in reversed(pts)]

class PurcellFilter(QComponent):
    """总线 + 2/4 根 λ/4 支节的 Purcell filter（默认 4 根：上 2 下 2）。"""

    default_options = Dict(
        L1="11280um",
        L2="11280um",
        L_bus="30000um",
        L_ext="4200um",
        d="100um",
        R="50um",
        w="10um",
        w_stub="20um",
        gap_bus="5um",
        gap_stub="3um",
        n_stubs="4",            # 2 或 4；2 根时只用 L1/L2
        stub_offset="4000um",   # n_stubs=4 时下排两根相对上排的 x 偏移
        pos_x="0um",
        pos_y="0um",
        orientation="0",
    )

    def make(self):
        p = self.p
        L1 = float(p.L1)
        L2 = float(p.L2)
        # 可选选项一律用 "in p" 判断：直接写 p.L3，取不到时解析器会先记一条
        # ERROR 再返回 None（日志很脏），而且 float(None) 还要靠 except 兜。
        L3 = float(p.L3) if "L3" in p else L1
        L4 = float(p.L4) if "L4" in p else L2
        Lb = float(p.L_bus)
        Le = float(p.L_ext)
        d = float(p.d)
        r = min(float(p.R), d)
        hw = float(p.w) / 2.0
        hw_s = float(p.w_stub) / 2.0
        gb = float(p.gap_bus)
        gs = float(p.gap_stub)

        # ---- 支节布局（2 或 4 根，长度各自独立）----
        _n = int(p.n_stubs) if "n_stubs" in p else 2
        _off = float(p.stub_offset) if "stub_offset" in p else 0.2
        _lay = stub_layout(Lb, L1, L2, L3, L4, _off, _n)

        # ---- 中心导体 / 缝（先在局部坐标画，再按摆放变换）----
        metal = {"bus": draw.rectangle(Lb + 2 * Le, 2 * hw, 0.0, 0.0)}
        for _i, (_x, _sd, _sy, _L) in enumerate(_lay):
            _pts = stub_points(_x, _L, _sd, hw_s, d, r, tip_ext=0.0, y_start=hw)
            if _sy < 0:
                _pts = mirror_y(_pts)
            metal[f"stub{_i + 1}"] = draw.Polygon(_pts)

        etch = {"gap_bus": draw.rectangle(
            Lb + 2 * (Le + gb), 2 * (hw + gb), 0.0, 0.0)}
        for _i, (_x, _sd, _sy, _L) in enumerate(_lay):
            # 支节末端是**短接到地**的：金属端头压进地平面，缝隙不绕端头。
            _pts = stub_points(_x, _L, _sd, hw_s + gs, d, r, tip_ext=0.0)
            if _sy < 0:
                _pts = mirror_y(_pts)
            etch[f"gap_stub{_i + 1}"] = draw.Polygon(_pts)

        # ---- 引脚（与参考 junctions()/bus_ends() 一致）----
        _h = 0.5 * Lb
        pins = {
            "bus_mid": draw.LineString([[0.0, 0.0], [0.0, -hw]]),
            "p1": draw.LineString([[-_h - Le, hw], [-_h - Le, hw + gb]]),
            "p2": draw.LineString([[_h + Le, -hw], [_h + Le, -hw - gb]]),
        }

        # add_qgeometry / add_pin 不会自动套 pos_x / pos_y / orientation。
        ox = float(p.pos_x)
        oy = float(p.pos_y)
        ang = float(p.orientation) if "orientation" in p else 0.0

        def _place(geom):
            geom = draw.rotate(geom, ang, origin=(0.0, 0.0))
            return draw.translate(geom, xoff=ox, yoff=oy)

        metal = {k: _place(v) for k, v in metal.items()}
        etch = {k: _place(v) for k, v in etch.items()}
        pins = {k: _place(v) for k, v in pins.items()}

        for name, geom in metal.items():
            self.add_qgeometry("poly", {name: geom}, subtract=False)
        for name, geom in etch.items():
            self.add_qgeometry("poly", {name: geom}, subtract=True)

        self.add_pin("bus_mid", points=list(pins["bus_mid"].coords),
                     width=hw, input_as_norm=True)
        self.add_pin("p1", points=list(pins["p1"].coords),
                     width=2 * hw, gap=gb)
        self.add_pin("p2", points=list(pins["p2"].coords),
                     width=2 * hw, gap=gb)
    