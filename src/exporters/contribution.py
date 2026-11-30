# -*- coding: utf-8 -*-
"""多边形组件→网表实例的贡献层（P3a）。

``polygon_contribution`` 负责 Cbit / FlipUnit / QubitMoat 这类
``qgeometry_table("poly")`` 组件的几何工作：世界坐标转实例局部坐标、
金属环卫生与弧拟合、逐行拆成 ``Part``。``to_instance`` 把它序列化成
v1 网表的实例 dict，键与顺序与旧的 ``netlist._polygon_instance`` 一致。

枚举与 kind 赋值仍留在 ``netlist.export_netlist``（P5 再拆）。本模块
不改变任何输出字段，渲染端不感知它。
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Part:
    """qgeometry 表的一行：一个金属或负片轮廓，已转成实例局部坐标。"""

    row: str
    subtract: bool
    rings: list[dict] = field(default_factory=list)


@dataclass
class InstanceContribution:
    """一个组件贡献给网表的一个实例，未序列化。"""

    name: str
    kind: str
    chip: str
    layer: str
    z_um: float
    pos_x_um: float
    pos_y_um: float
    orientation_deg: float
    already_radiused: list[str] | bool
    parts: list[Part]
    extra: dict = field(default_factory=dict)


def polygon_contribution(design, comp, name: str, kind: str,
                         already_radiused) -> InstanceContribution:
    """执行 ``_polygon_instance`` 原有的几何工作，返回贡献记录。"""
    from . import netlist as nl

    ox = nl._um(design, comp.options.pos_x)
    oy = nl._um(design, comp.options.pos_y)
    ang = nl._orient_deg(comp)
    chip = str(comp.options.chip)
    parts = []
    for _, row in comp.qgeometry_table("poly").iterrows():
        is_metal = not bool(row["subtract"])
        local_rings = []
        for ringinfo in nl._rings_um(row.geometry):
            lr = {
                "exterior": nl._world_to_local_ring(ringinfo["exterior"], ox, oy, ang),
                "holes": [nl._world_to_local_ring(h, ox, oy, ang)
                          for h in ringinfo["holes"]],
            }
            if is_metal:
                # 只给金属轮廓写弧段；负片与合并负片走原路径。
                # 在卫生后的点列上拟合，渲染端实际建的就是这份几何。
                ext_clean = nl._hygienic_metal_ring(lr["exterior"])
                ext_arcs = nl._fit_ring_arcs(ext_clean) if ext_clean else None
                if ext_arcs:
                    lr["arc_segments"] = ext_arcs
                if lr["holes"]:
                    hole_arcs = []
                    for h in lr["holes"]:
                        hclean = nl._hygienic_metal_ring(h)
                        hole_arcs.append(nl._fit_ring_arcs(hclean) if hclean else None)
                    if any(hole_arcs):
                        # 与 holes 逐项对齐；没有弧的孔为 None，渲染端回落点列。
                        lr["hole_arc_segments"] = hole_arcs
            local_rings.append(lr)
        parts.append(Part(row=str(row["name"]), subtract=bool(row["subtract"]),
                          rings=local_rings))
    contrib = InstanceContribution(
        name=name,
        kind=kind,
        chip=chip,
        layer="Q" if "Q" in chip or "Flip" in chip
        or kind in ("flip_unit", "qubit_moat") else "C",
        z_um=nl._chip_z_um(design, chip),
        pos_x_um=ox,
        pos_y_um=oy,
        orientation_deg=ang,
        already_radiused=already_radiused,
        parts=parts,
    )
    if kind == "cbit":
        contrib.extra["object_name"] = name
        contrib.extra["neck_fillet_um"] = nl._opt_um(design, comp, "neck_fillet")
        # 渲染端算 Cbit 脖子–圆盘缝 C/D 角（特征类 cbit_gap_CD）用的参数
        for key in ("r_pad", "feed_width", "gap"):
            contrib.extra[f"{key}_um"] = nl._opt_um(design, comp, key)
    return contrib


def to_instance(contrib: InstanceContribution) -> dict:
    """序列化成 v1 实例 dict；键与顺序与旧 ``_polygon_instance`` 相同。"""
    inst = {
        "name": contrib.name,
        "kind": contrib.kind,
        "chip": contrib.chip,
        "layer": contrib.layer,
        "z_um": contrib.z_um,
        "pos_x_um": contrib.pos_x_um,
        "pos_y_um": contrib.pos_y_um,
        "orientation_deg": contrib.orientation_deg,
        "already_radiused": contrib.already_radiused,
        "local_contours": [
            {"row": p.row, "subtract": p.subtract, "local_rings": p.rings}
            for p in contrib.parts
        ],
        "segments": [],
    }
    inst.update(contrib.extra)
    return inst
