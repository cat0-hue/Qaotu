# -*- coding: utf-8 -*-
"""P3a：多边形组件贡献层必须逐字段复现旧 ``_polygon_instance``。

``exporters/contribution.py`` 只搬运数据形状，不改 v1 网表。本测试用
改动前的 ``_polygon_instance`` 实现作对照，对 Cbit / FlipUnit / QubitMoat
各比一次实例 dict（含键顺序），并钉住非 Polygon 行与默认回退的处理。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_contribution.py
"""
from __future__ import annotations

import pandas as pd
from shapely.geometry import Point, Polygon

from Qaotu.src.exporters import netlist as NL
from Qaotu.src.exporters.contribution import (
    InstanceContribution,
    Part,
    polygon_contribution,
    to_instance,
)
from Qaotu.src.tests.arch_hooks import run_as_script
from Qaotu.src.tests.netlist_fixtures import assembled_design


def _legacy_polygon_instance(design, name: str, kind: str, already_radiused) -> dict:
    """改动前的实现，作为等价性对照。"""
    comp = design.components[name]
    ox = NL._um(design, comp.options.pos_x)
    oy = NL._um(design, comp.options.pos_y)
    ang = NL._orient_deg(comp)
    chip = str(comp.options.chip)
    contours = []
    table = comp.qgeometry_table("poly")
    for _, row in table.iterrows():
        is_metal = not bool(row["subtract"])
        local_rings = []
        for ringinfo in NL._rings_um(row.geometry):
            lr = {
                "exterior": NL._world_to_local_ring(
                    ringinfo["exterior"], ox, oy, ang),
                "holes": [NL._world_to_local_ring(h, ox, oy, ang)
                          for h in ringinfo["holes"]],
            }
            if is_metal:
                ext_clean = NL._hygienic_metal_ring(lr["exterior"])
                ext_arcs = NL._fit_ring_arcs(ext_clean) if ext_clean else None
                if ext_arcs:
                    lr["arc_segments"] = ext_arcs
                if lr["holes"]:
                    hole_arcs = []
                    for h in lr["holes"]:
                        hclean = NL._hygienic_metal_ring(h)
                        hole_arcs.append(NL._fit_ring_arcs(hclean) if hclean else None)
                    if any(hole_arcs):
                        lr["hole_arc_segments"] = hole_arcs
            local_rings.append(lr)
        contours.append({
            "row": str(row["name"]),
            "subtract": bool(row["subtract"]),
            "local_rings": local_rings,
        })
    inst = {
        "name": name,
        "kind": kind,
        "chip": chip,
        "layer": "Q" if "Q" in chip or "Flip" in chip
        or kind in ("flip_unit", "qubit_moat") else "C",
        "z_um": NL._chip_z_um(design, chip),
        "pos_x_um": ox,
        "pos_y_um": oy,
        "orientation_deg": ang,
        "already_radiused": already_radiused,
        "local_contours": contours,
        "segments": [],
    }
    if kind == "cbit":
        inst["object_name"] = name
        inst["neck_fillet_um"] = NL._opt_um(design, comp, "neck_fillet")
        for key in ("r_pad", "feed_width", "gap"):
            inst[f"{key}_um"] = NL._opt_um(design, comp, key)
    return inst


def _assert_kind_matches(name: str, kind: str, already_radiused):
    design = assembled_design()
    comp = design.components[name]
    got = NL._polygon_instance(design, name, kind, already_radiused)
    exp = _legacy_polygon_instance(design, name, kind, already_radiused)
    assert list(got) == list(exp), (name, list(got), list(exp))
    assert got == exp, f"{name}: 贡献层输出与旧实现不一致"

    contrib = polygon_contribution(
        design, comp, name, kind, already_radiused)
    assert isinstance(contrib, InstanceContribution)
    assert contrib.parts and all(isinstance(p, Part) for p in contrib.parts)
    assert [p.row for p in contrib.parts] == [
        c["row"] for c in got["local_contours"]]
    assert to_instance(contrib) == got


def test_cbit_matches_legacy_instance():
    _assert_kind_matches("u0_cbit", "cbit", ["cbit_neck_AB"])


def test_flip_unit_matches_legacy_instance():
    _assert_kind_matches("u0_unit", "flip_unit", False)


def test_qubit_moat_matches_legacy_instance():
    _assert_kind_matches("u0_moat", "qubit_moat", False)


def test_part_defaults_to_empty_rings():
    assert Part(row="etch", subtract=True).rings == []
    assert Part(row="pad", subtract=False, rings=[{"exterior": []}]).rings


def test_contribution_extra_is_per_instance():
    design = assembled_design()
    comp = design.components["u0_cbit"]
    a = polygon_contribution(design, comp, "u0_cbit", "cbit", ["cbit_neck_AB"])
    b = polygon_contribution(design, comp, "u0_cbit", "cbit", ["cbit_neck_AB"])
    a.extra["sentinel"] = True
    assert "sentinel" not in b.extra
    assert to_instance(b).get("sentinel") is None


class _Options(dict):
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError as exc:
            raise AttributeError(key) from exc


class _Component:
    def __init__(self, options, table):
        self.options = _Options(options)
        self._table = table

    def qgeometry_table(self, _element_type):
        return self._table


class _Design:
    def __init__(self, component):
        self.components = {"poly_bad": component}
        self.chips = {"T_chip": {"size": {"size_z": "0mm"}}}

    def parse_value(self, value):
        text = str(value).strip().lower()
        if text.endswith("um"):
            return float(text[:-2]) * 1e-6
        if text.endswith("mm"):
            return float(text[:-2]) * 1e-3
        return float(text)


def test_non_polygon_row_matches_legacy():
    """qgeometry 里的非 Polygon 行不产环，但行本身仍在，与旧实现一致。"""
    table = pd.DataFrame([
        {"name": "pad", "subtract": False,
         "geometry": Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])},
        {"name": "bad", "subtract": True, "geometry": Point(0, 0)},
    ])
    comp = _Component(
        {"pos_x": "0um", "pos_y": "0um", "chip": "T_chip"}, table)
    design = _Design(comp)

    got = NL._polygon_instance(design, "poly_bad", "cbit", False)
    exp = _legacy_polygon_instance(design, "poly_bad", "cbit", False)
    assert got == exp
    parts = polygon_contribution(
        design, comp, "poly_bad", "cbit", False).parts
    assert [p.row for p in parts] == ["pad", "bad"]
    assert parts[1].subtract is True and parts[1].rings == []
    assert got["neck_fillet_um"] is None and got["r_pad_um"] is None


if __name__ == "__main__":
    run_as_script(globals())
