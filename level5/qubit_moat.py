# -*- coding: utf-8 -*-
"""qubit_moat.py —— Flip 层比特外围的圆形挖空（Moat）。

从 ``flip_unit_qm.QubitMoat`` 原样拆出，几何与默认参数未改。

.. image::
    qubit_moat.png

.. meta::
    :description: Qubit Moat
"""

from __future__ import annotations

from qiskit_metal import Dict, draw
from qiskit_metal.qlibrary.core import QComponent


class QubitMoat(QComponent):
    """在器件周围挖一个圆形负片（蚀刻缺口）。

    ``radius`` 取「JJ 枝节末端到 Q 圆心的距离 + 20 µm」：JJ 枝节是整个
    FlipUnit 伸得最远的金属（默认 156 µm，比耦合器外径 137 µm 还远），
    加 20 µm 后圆内那片地平面被整片挖掉，Q、三块耦合器和 JJ 枝节正好
    落在同一个圆形孤岛上，枝节尖端到地平面留 20 µm。

    默认 176 µm = 66 (radius_Q) + 9 (gap_Q_C) + 62 (W_C1)
    + 39 (gap_50um) − 20 + 20 (clearance)。装配时 ``assemble.py`` 会按
    实际 ``FlipUnit.jj_outer_radius`` 自动算，不依赖这里的默认值。

    ``inner_radius > 0`` 时改成圆环（保留圆心那块地），用于只想在器件外圈开槽的场合。
    """

    default_options = Dict(
        radius="176um",   # JJ 枝节 156um + 20um clearance
        inner_radius="0um",
        chip="Q_chip",
        layer="1",
        pos_x="0um",
        pos_y="0um",
        orientation="0",
    )
    """默认绘图选项。"""

    component_metadata = Dict(short_name="moat", _qgeometry_table_poly="True")
    """组件元数据。"""

    TOOLTIP = "Circular etch (negative shape) around the flip-layer qubit unit."

    def make(self):
        p = self.parse_options()
        r_out = float(p.radius)
        r_in = float(p.inner_radius)

        geom = draw.Point(0.0, 0.0).buffer(r_out, resolution=256)
        if r_in > 0.0:
            geom = geom.difference(draw.Point(0.0, 0.0).buffer(r_in, resolution=256))

        geom = draw.rotate(geom, p.orientation, origin=(0.0, 0.0))
        geom = draw.translate(geom, xoff=p.pos_x, yoff=p.pos_y)

        self.add_qgeometry("poly", {"moat": geom}, layer=p.layer,
                           subtract=True, chip=p.chip)
