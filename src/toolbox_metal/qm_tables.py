# -*- coding: utf-8 -*-
"""qm_tables.py —— 把 QM 的 qgeometry 表读成扁平记录。

从 ``hfss_render_qm.py`` 里只取出通用部分（原来的直连 HFSS 渲染代码没有搬）。
"""

from __future__ import annotations

import numpy as np

from ..toolbox_python.constants import BUFFER_UM


def um(value_mm: float) -> float:
    """mm → µm。"""
    return float(value_mm) * 1000.0


def clean(name: str) -> str:
    """对象名只留字母数字下划线，且不能以数字开头。"""
    out = "".join(ch for ch in str(name) if ch.isalnum() or ch == "_")
    while out and out[0].isdigit():
        out = out[1:]
    return out or "obj"


def row_key(row) -> str:
    """对象名：``元素名_组件名``（和 QM 的 Ansys 渲染器同一套约定）。"""
    return f"{clean(row['name'])}_{clean(row['component_name'])}"


def row_geometry(row):
    """把一条表行变成 shapely 多边形（path 按 width buffer 成金属）。"""
    from shapely.geometry import CAP_STYLE, JOIN_STYLE

    geom = row["geometry"]
    if row["type"] == "path":
        width = row.get("width")
        if width is None or not np.isfinite(width) or width <= 0:
            return None
        return geom.buffer(width / 2.0, cap_style=CAP_STYLE.flat,
                           join_style=JOIN_STYLE.mitre, resolution=16)
    return geom


def iterate_rows(design):
    """按表遍历所有要画的几何，产出扁平记录。

    注意 ``component`` 列是**整数 id**，要经 ``design._components[id]`` 取回器件。
    """
    out = []
    for table_name in ("poly", "path"):
        table = design.qgeometry.tables[table_name]
        for _, row in table.iterrows():
            comp_id = int(row["component"])
            comp = design._components.get(comp_id)
            if comp is None:
                print(f"  [跳过] 表行 {row['name']}：组件 id={comp_id} 已不在设计里")
                continue
            rec = dict(
                type=table_name,
                name=row["name"],
                component_name=comp.name,
                chip=str(row["chip"]),
                layer=int(row["layer"]),
                subtract=bool(row["subtract"]),
                helper=bool(row["helper"]),
                width=float(row["width"]) if table_name == "path" else None,
                geometry=row["geometry"],
            )
            if rec["helper"]:
                continue
            rec["shape"] = row_geometry(rec)
            if rec["shape"] is None or rec["shape"].is_empty:
                print(f"  [跳过] {rec['name']}：没有有效几何")
                continue
            out.append(rec)
    return out


def chip_z_um(design, chip: str) -> float:
    return um(design.parse_value(design.chips[chip]["size"]["center_z"]))


def chip_extent_um(design, chip: str, records, use_die: bool = False
                   ) -> tuple[float, float, float, float]:
    """芯片上的地平面范围。

    ``use_die=False``：几何包围盒 + ``BUFFER_UM``；
    ``use_die=True``：直接用 ``design.chips[chip]["size"]``。
    """
    if use_die:
        size = design.chips[chip]["size"]
        cx = um(design.parse_value(size["center_x"]))
        cy = um(design.parse_value(size["center_y"]))
        sx = um(design.parse_value(size["size_x"]))
        sy = um(design.parse_value(size["size_y"]))
        return cx - sx / 2, cy - sy / 2, cx + sx / 2, cy + sy / 2

    mine = [r for r in records if r["chip"] == chip]
    if not mine:
        size = design.chips[chip]["size"]
        cx = um(design.parse_value(size["center_x"]))
        cy = um(design.parse_value(size["center_y"]))
        sx = um(design.parse_value(size["size_x"]))
        sy = um(design.parse_value(size["size_y"]))
        return cx - sx / 2, cy - sy / 2, cx + sx / 2, cy + sy / 2
    boxes = np.array([r["shape"].bounds for r in mine], dtype=float) * 1000.0
    x0, y0 = boxes[:, 0].min() - BUFFER_UM, boxes[:, 1].min() - BUFFER_UM
    x1, y1 = boxes[:, 2].max() + BUFFER_UM, boxes[:, 3].max() + BUFFER_UM
    return x0, y0, x1, y1


def pin_port_quad(pin: dict) -> np.ndarray:
    """引脚 → 端口 sheet 的四个角（µm，xy 平面）。"""
    mid = np.asarray(pin["middle"], dtype=float) * 1000.0
    n = np.asarray(pin["normal"], dtype=float)
    n = n / np.linalg.norm(n)
    t = np.array([-n[1], n[0]])
    half = float(pin["width"]) * 1000.0 / 2.0
    gap = float(pin["gap"]) * 1000.0
    return np.array([mid - t * half, mid + t * half,
                     mid + t * half + n * gap, mid - t * half + n * gap])
