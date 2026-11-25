# -*- coding: utf-8 -*-
"""Flip 层量子比特单元：圆盘 + 两片扇形（±45°）+ 约瑟夫森引线，以及三块耦合器扇形。

对应 HFSS ``Pi_all`` 工程里那串 AEDT 布尔运算的重写（shapely 版）：

    Rectangle29  : 4 × 156 µm 的 JJ 引线，先画在 +Y，再绕 Z 转 -45°
    C1_5         : 圆 r=127 µm  减去 两片半平面（各转 ∓deg_Q）→ 两块 25° 扇形
    Q1           : 圆 r=66 µm ∪ C1_6（同上），再转 180°（扇形位置不变）
    Q            : 圆 r=66 µm ∪ Rectangle29 ∪ C1_5 ∪ Q1
    C1_2/3/4     : 扇环 r=75→137 µm，张角 ±deg_Q_C，轴 90°/180°/270°

三个类：

* :class:`FlipUnit`     —— **打包版**：Q + 三块耦合器，一个组件；
* :class:`FlipQ`        —— 只有 Q（单独用）；
* :class:`FlipCoupler`  —— 只有一块扇环（单独用）。

.. image::
    flip_q.png

.. meta::
    :description: Flip Unit
"""

import math

import numpy as np

from qiskit_metal import Dict, draw
from qiskit_metal.qlibrary.core import QComponent

__all__ = ["FlipUnit", "FlipQ", "FlipCoupler", "sector", "q_shapes", "coupler_shapes"]

# 三块耦合器在局部坐标里的轴向（Q 的两片扇形在 45°/225°）
COUPLER_AXES = ((90.0, "cpl1"), (180.0, "cpl2"), (270.0, "cpl3"))


def sector(radius: float, axis_deg: float, half_deg: float, resolution: int = 48):
    """原点出发、半径 ``radius``、方位 ``axis_deg``±``half_deg`` 的扇形。"""
    angles = np.linspace(axis_deg - half_deg, axis_deg + half_deg, resolution)
    pts = [(0.0, 0.0)]
    pts += [
        (radius * float(np.cos(np.radians(a))), radius * float(np.sin(np.radians(a))))
        for a in angles
    ]
    return draw.Polygon(pts)


def _annulus_sector(r_in: float, r_out: float, axis_deg: float, half_deg: float):
    """环形扇形（扇环）：外扇形减去内扇形。"""
    return sector(r_out, axis_deg, half_deg).difference(sector(r_in, axis_deg, half_deg))


def _round_corners(geom, radius: float):
    """用 buffer 往返做倒圆：先外扩再内缩（凸角），再反向（凹角）。"""
    if radius <= 0:
        return geom
    try:
        out = geom.buffer(radius, join_style=1).buffer(-radius, join_style=1)
        out = out.buffer(-radius, join_style=1).buffer(radius, join_style=1)
    except Exception:  # noqa: BLE001
        return geom
    return out if (not out.is_empty and out.area > 0) else geom


def q_shapes(radius_Q, deg_Q, W_JJ, gap_Q_C, W_C1, gap_50um, sub_Q, fillet):
    """返回 ``(pad, etch)``：铜片与它的蚀刻缝（未旋转/平移，局部坐标 mm）。"""
    r_tab = radius_Q + gap_Q_C + W_C1 - sub_Q - 0.010 + 0.010  # = radius_Q+gap+W_C1-sub_Q
    r_tab = radius_Q + gap_Q_C + W_C1 - sub_Q
    l_jj = radius_Q + gap_Q_C + W_C1 + gap_50um - 0.020

    disk = draw.Point(0.0, 0.0).buffer(radius_Q, resolution=128)
    fan_pos = sector(r_tab, 45.0, deg_Q)
    fan_neg = sector(r_tab, 225.0, deg_Q)

    lead = draw.rectangle(W_JJ, l_jj, 0.0, 0.5 * l_jj)
    lead = draw.rotate(lead, -45.0, origin=(0.0, 0.0))   # +Y → 45°

    pad = draw.union([disk, fan_pos, fan_neg, lead])
    pad = _round_corners(pad, fillet)
    etch = pad.buffer(gap_Q_C, join_style=1) if gap_Q_C > 0 else None
    return pad, etch, r_tab, l_jj


def coupler_shapes(radius_Q, gap_Q_C, W_C1, deg_Q_C, axis_deg, fillet):
    """返回一块耦合器扇环的 ``(body, etch)``（未旋转/平移，局部坐标 mm）。"""
    r_in = radius_Q + gap_Q_C
    r_out = r_in + W_C1
    body = _annulus_sector(r_in, r_out, axis_deg, deg_Q_C)
    body = _round_corners(body, fillet)
    etch = body.buffer(gap_Q_C, join_style=1) if gap_Q_C > 0 else None
    return body, etch, r_in, r_out


def _place(hfss_geom, orientation, pos_x, pos_y):
    g = draw.rotate(hfss_geom, orientation, origin=(0.0, 0.0))
    return draw.translate(g, xoff=pos_x, yoff=pos_y)


class FlipQ(QComponent):
    r"""Flip 层单个量子比特：圆盘 + 两片扇形 + JJ 引线。

    形状对应 ``Pi_all.aedt`` 里 ``Q`` 那块铜片（含并入的 Rectangle29 / C1_5 / Q1）。
    """

    default_options = Dict(
        radius_Q="66um",
        deg_Q=12.5,
        W_JJ="4um",
        gap_Q_C="9um",
        W_C1="62um",
        gap_50um="39um",
        sub_Q="10um",
        fillet="1.5um",
        pin_length="20um",
        chip="Q_chip",
        layer="1",
        pos_x="0um",
        pos_y="0um",
        orientation="0",
    )
    """默认绘图选项。"""

    component_metadata = Dict(short_name="flipQ", _qgeometry_table_poly="True")
    """组件元数据。"""

    TOOLTIP = "Flip-layer transmon: disk + two 25-deg fans + Josephson lead."

    def make(self):
        """生成铜片、蚀刻缝与 JJ pin。"""
        p = self.parse_options()
        pad, etch, _r_tab, l_jj = q_shapes(
            float(p.radius_Q), float(p.deg_Q), float(p.W_JJ), float(p.gap_Q_C),
            float(p.W_C1), float(p.gap_50um), float(p.sub_Q), float(p.fillet),
        )
        pin_len = float(p.pin_length)

        if etch is not None:
            self.add_qgeometry(
                "poly", {"etch": _place(etch, p.orientation, p.pos_x, p.pos_y)},
                layer=p.layer, subtract=True, chip=p.chip,
            )
        self.add_qgeometry(
            "poly", {"pad": _place(pad, p.orientation, p.pos_x, p.pos_y)},
            layer=p.layer, subtract=False, chip=p.chip,
        )

        pin = draw.LineString([(0.0, l_jj), (0.0, l_jj + pin_len)])
        pin = draw.rotate(pin, 45.0 - 90.0, origin=(0.0, 0.0))
        pin = _place(pin, p.orientation, p.pos_x, p.pos_y)
        self.add_pin("pin_jj", points=np.array(pin.coords), width=float(p.W_JJ),
                     input_as_norm=True, chip=p.chip)

        # JJ 枝节末端到 Q 圆心的距离（mm），挖 Moat 时用这个加 clearance
        self.jj_outer_radius = l_jj


class FlipCoupler(QComponent):
    r"""Flip 层单块耦合器扇环：轴 ``axis_deg`` ± ``deg_Q_C``。"""

    default_options = Dict(
        radius_Q="66um",
        gap_Q_C="9um",
        W_C1="62um",
        deg_Q_C=24.0,
        axis_deg=90.0,
        fillet="1.5um",
        pin_length="20um",
        chip="Q_chip",
        layer="1",
        pos_x="0um",
        pos_y="0um",
        orientation="0",
    )
    """默认绘图选项。"""

    component_metadata = Dict(short_name="flipC", _qgeometry_table_poly="True")
    """组件元数据。"""

    TOOLTIP = "Flip-layer coupler fan (annular sector)."

    def make(self):
        """画扇环、蚀刻缝，并在外弧放一个向外的 pin。"""
        p = self.parse_options()
        body, etch, _r_in, r_out = coupler_shapes(
            float(p.radius_Q), float(p.gap_Q_C), float(p.W_C1), float(p.deg_Q_C),
            float(p.axis_deg), float(p.fillet),
        )
        pin_len = float(p.pin_length)
        pin_w = 2.0 * r_out * math.sin(math.radians(float(p.deg_Q_C)))

        if etch is not None:
            self.add_qgeometry(
                "poly", {"etch": _place(etch, p.orientation, p.pos_x, p.pos_y)},
                layer=p.layer, subtract=True, chip=p.chip,
            )
        self.add_qgeometry(
            "poly", {"fan": _place(body, p.orientation, p.pos_x, p.pos_y)},
            layer=p.layer, subtract=False, chip=p.chip,
        )

        pin = draw.LineString([(0.0, r_out), (0.0, r_out + pin_len)])
        pin = draw.rotate(pin, float(p.axis_deg) - 90.0, origin=(0.0, 0.0))
        pin = _place(pin, p.orientation, p.pos_x, p.pos_y)
        self.add_pin("pin_cpl", points=np.array(pin.coords), width=pin_w,
                     input_as_norm=True, chip=p.chip)


class FlipUnit(QComponent):
    r"""**打包版** Flip 层单元：Q + 三块耦合器扇形，一个组件。

    几何名：``Q_pad`` / ``Q_etch`` / ``C1_2`` / ``C1_2_etch`` / ``C1_3`` … ；

    Pins:
        * ``pin_jj`` —— JJ 引线末端（45°）
        * ``pin_cpl1`` / ``pin_cpl2`` / ``pin_cpl3`` —— 三块耦合器外弧（90°/180°/270°）
    """

    default_options = Dict(
        radius_Q="66um",
        deg_Q=12.5,
        W_JJ="4um",
        gap_Q_C="9um",
        W_C1="62um",
        gap_50um="39um",
        sub_Q="10um",
        deg_Q_C=24.0,
        fillet="1.5um",
        pin_length="20um",
        with_couplers="True",
        chip="Q_chip",
        layer="1",
        pos_x="0um",
        pos_y="0um",
        orientation="0",
    )
    """默认绘图选项。"""

    component_metadata = Dict(short_name="flipUnit", _qgeometry_table_poly="True")
    """组件元数据。"""

    TOOLTIP = "Flip-layer unit: qubit Q + three coupler fans, packed as one component."

    def make(self):
        """一次画出 Q + 三块耦合器（金属与蚀刻缝分开登记），并加 pin。"""
        p = self.parse_options()

        r_q = float(p.radius_Q)
        deg_q = float(p.deg_Q)
        w_jj = float(p.W_JJ)
        gap = float(p.gap_Q_C)
        w_c1 = float(p.W_C1)
        gap_50 = float(p.gap_50um)
        sub_q = float(p.sub_Q)
        deg_c = float(p.deg_Q_C)
        f = float(p.fillet)
        pin_len = float(p.pin_length)
        orientation = p.orientation
        pos_x, pos_y = p.pos_x, p.pos_y

        metal = {}
        etch = {}

        # ---- Q ----
        pad, pad_etch, _r_tab, l_jj = q_shapes(
            r_q, deg_q, w_jj, gap, w_c1, gap_50, sub_q, f,
        )
        metal["Q_pad"] = _place(pad, orientation, pos_x, pos_y)
        if pad_etch is not None:
            etch["Q_etch"] = _place(pad_etch, orientation, pos_x, pos_y)

        # ---- 三块耦合器 ----
        with_couplers = str(p.with_couplers).strip().lower() in ("true", "1", "yes")
        couplers = []
        if with_couplers:
            for axis, tag in COUPLER_AXES:
                name = f"C1_{2 + len(couplers)}"
                body, body_etch, _r_in, r_out = coupler_shapes(
                    r_q, gap, w_c1, deg_c, axis, f,
                )
                metal[name] = _place(body, orientation, pos_x, pos_y)
                if body_etch is not None:
                    etch[f"{name}_etch"] = _place(body_etch, orientation, pos_x, pos_y)
                couplers.append((axis, tag, r_out))

        self.add_qgeometry("poly", metal, layer=p.layer, subtract=False, chip=p.chip)
        if etch:
            self.add_qgeometry("poly", etch, layer=p.layer, subtract=True, chip=p.chip)

        # ---- pins ----
        pin = draw.LineString([(0.0, l_jj), (0.0, l_jj + pin_len)])
        pin = draw.rotate(pin, 45.0 - 90.0, origin=(0.0, 0.0))
        pin = _place(pin, orientation, pos_x, pos_y)
        self.add_pin("pin_jj", points=np.array(pin.coords), width=w_jj,
                     input_as_norm=True, chip=p.chip)

        for axis, tag, r_out in couplers:
            pin_w = 2.0 * r_out * math.sin(math.radians(deg_c))
            line = draw.LineString([(0.0, r_out), (0.0, r_out + pin_len)])
            line = draw.rotate(line, axis - 90.0, origin=(0.0, 0.0))
            line = _place(line, orientation, pos_x, pos_y)
            self.add_pin(f"pin_{tag}", points=np.array(line.coords), width=pin_w,
                         input_as_norm=True, chip=p.chip)

        self.pad_area = metal["Q_pad"].area
        # JJ 枝节末端到 Q 圆心的距离（mm），挖 Moat 时用这个加 clearance
        self.jj_outer_radius = l_jj


# GUI 的 Library 面板每个文件只挑一个类：本文件包含整机，默认打开 FlipUnit。
GUI_COMPONENT = FlipUnit
