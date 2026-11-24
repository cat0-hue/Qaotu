# -*- coding: utf-8 -*-
"""PF 阵列的几何断言。

在仓库根目录运行（本机 venv 没装 pytest，直接跑）::

    .venv\\Scripts\\python.exe projects/qsim8/tests/test_geometry.py
"""

from __future__ import annotations

import json
from pathlib import Path

from projects.qsim8 import spec
from projects.qsim8.assemble import build_array

_DESIGN = None


def _design():
    global _DESIGN
    if _DESIGN is None:
        _DESIGN = build_array(
            spec.UNITS, spec.PITCH,
            res_lengths=spec.RES_LENGTHS,
            coupling_lengths=spec.COUPLING_LENGTHS,
            bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
            pf_opts=dict(spec.PF_OPTS),
            res_length_shorten=spec.RES_LENGTH_SHORTEN,
            res_end_extension=spec.RES_END_EXTENSION,
        )
    return _DESIGN


def _um(design, v):
    return float(design.parse_value(v)) * 1e3


def test_qubit_pitch():
    """相邻 Q 盘圆心距离 == spec.PITCH。"""
    d = _design()
    xs = [_um(d, d.components[f"u{i}_unit"].options.pos_x)
          for i in range(spec.UNITS)]
    pitch = _um(d, spec.PITCH)
    diffs = [b - a for a, b in zip(xs, xs[1:])]
    bad = [x for x in diffs if abs(x - pitch) > 0.1]
    assert not bad, f"圆心间距异常: {diffs}, 目标 {pitch}"


def test_coupling_inside_pf_bus():
    """所有耦合段都在 PF 两条支节之间。"""
    d = _design()
    pf = d.components["pf"]
    half = _um(d, pf.options.L_bus) / 2
    for i in range(spec.UNITS):
        r = d.components[f"u{i}_res"]
        px = _um(d, r.options.pos_x)
        cl = _um(d, r.options.coupling_length)
        lo, hi = px - cl / 2, px + cl / 2
        assert -half <= lo and hi <= half, (
            f"u{i} 耦合段 [{lo:.1f}, {hi:.1f}] 超出 ±{half:.1f}")


def test_units_do_not_overlap():
    """相邻单元的 C_chip 金属包围盒不重叠。"""
    d = _design()
    boxes = []
    for i in range(spec.UNITS):
        xs = []
        for name in (f"u{i}_res", f"u{i}_cbit"):
            comp = d.components[name]
            for kind, df in d.qgeometry.tables.items():
                if not len(df):
                    continue
                sub = df[df["component"] == comp.id]
                for _, row in sub.iterrows():
                    if bool(row["subtract"]):
                        continue
                    b = row.geometry.bounds
                    xs += [b[0], b[2]]
        boxes.append((min(xs) * 1e3, max(xs) * 1e3))
    for i, ((a0, a1), (b0, b1)) in enumerate(zip(boxes, boxes[1:])):
        assert b0 - a1 > 0, f"u{i} 与 u{i+1} 重叠: {a1:.1f} vs {b0:.1f}"


def test_unit_lengths():
    """每单元的腔长和耦合长度都按 spec 的独立值生效。"""
    d = _design()
    rows = spec.table()
    assert len(rows) == spec.UNITS
    assert len(spec.RES_LENGTHS) == spec.UNITS
    assert len(spec.COUPLING_LENGTHS) == spec.UNITS
    for r in rows:
        i = r["unit"]
        res = d.components[f"u{i}_res"]
        L_um = float(res.centerline_length) * 1e3        # mm → µm
        assert abs(L_um - r["res_length_mm"] * 1e3) < 1.0, (
            f"u{i} 腔长 {L_um:.3f} µm != spec {r['res_length_mm'] * 1e3:.3f} µm")
        cl_um = _um(d, res.options.coupling_length)
        cl_expect = _um(d, r["coupling_length"])
        assert abs(cl_um - cl_expect) < 1e-6, (
            f"u{i} 耦合长度 {cl_um:.3f} != {cl_expect:.3f} µm")


def test_last_turn_to_stub():
    """最后一颗第一转弯中心线 → 最近 PF 支节中心线 == spec.PF_LAST_TURN_GAP。"""
    d = _design()
    pf = d.components["pf"]
    lbus = _um(d, pf.options["L_bus"])
    res = d.components[f"u{spec.UNITS - 1}_res"]
    x_turn = _um(d, res.options["pos_x"]) + 0.5 * _um(d, res.options["coupling_length"])
    gap = 0.5 * lbus - x_turn
    expect = _um(d, spec.PF_LAST_TURN_GAP)
    assert abs(gap - expect) < 1e-6, (
        f"u{spec.UNITS - 1} 转弯 {x_turn:.1f} µm → 支节 {0.5 * lbus:.1f} µm "
        f"= {gap:.3f} µm，应为 {expect:.3f} µm")

    # 左端由 L_bus 和这个距离自然确定，且必须为正
    res0 = d.components["u0_res"]
    x_turn0 = _um(d, res0.options["pos_x"]) + 0.5 * _um(d, res0.options["coupling_length"])
    left = x_turn0 + 0.5 * lbus
    assert left > 0, f"u0 到左支节的距离 {left:.3f} µm ≤ 0，L_bus 太小"
    print(f"[pf] u{spec.UNITS - 1} → 右支节 {gap:.1f} µm，u0 → 左支节 {left:.1f} µm")


def test_pf_stubs_connected():
    """4 根支节都必须与总线刚好对接（共边、不重叠），由渲染 unite。"""
    d = _design()
    pf = d.components["pf"]
    metal = {row["name"]: row["geometry"]
             for _, row in pf.qgeometry_table("poly").iterrows()
             if not row["subtract"]}
    assert "bus" in metal, "PF 没有总线对象"
    bus = metal.pop("bus")
    assert metal, "PF 没有支节"
    for name, g in sorted(metal.items()):
        area = g.intersection(bus).area
        assert area <= 1e-18, f"{name} 与总线共面重叠 area={area} mm²"
        assert g.touches(bus) or g.distance(bus) < 1e-12, (
            f"{name} 与总线未对接")


def test_moat_radius():
    """Moat 半径 = JJ 枝节末端 + MOAT_CLEARANCE（不是耦合器外径）。"""
    d = _design()
    clear = float(d.parse_value(spec.MOAT_CLEARANCE))
    for i in range(spec.UNITS):
        unit = d.components[f"u{i}_unit"]
        moat = d.components[f"u{i}_moat"]
        r = float(d.parse_value(moat.options["radius"]))
        expect = float(unit.jj_outer_radius) + clear
        assert abs(r - expect) < 1e-9, (
            f"u{i} moat R={r * 1e3:.3f} µm != JJ {float(unit.jj_outer_radius) * 1e3:.3f}"
            f" + {clear * 1e3:.1f} = {expect * 1e3:.3f} µm")


def test_export_counts_if_present():
    """如果 out/u8_nb.json 已生成，检查端口/桥/倒角目标数量。"""
    p = (Path(__file__).resolve().parents[1] / "out"
         / f"u{spec.UNITS}_nb.json")
    if not p.exists():
        return
    data = json.loads(p.read_text(encoding="utf-8"))
    n = int(spec.PF_OPTS["n_stubs"])
    assert len(data["ports"]) == len(spec.PORT_PINS), "端口数不对"
    assert len(data.get("bridges") or []) == 0, "本版不应有空气桥"
    expect = 5 * spec.UNITS + 4 * n
    assert len(data["chips"]["C_chip"]["fillet_targets"]) == expect, (
        f"倒角目标 {len(data['chips']['C_chip']['fillet_targets'])} != {expect}")
    assert "fillet_metal_targets" not in data["chips"]["C_chip"], (
        "A/B 金属角应在几何里倒圆，不应再写进 fillet_metal_targets")


if __name__ == "__main__":
    for fn in (test_qubit_pitch, test_coupling_inside_pf_bus,
               test_units_do_not_overlap, test_unit_lengths, test_last_turn_to_stub,
               test_pf_stubs_connected, test_moat_radius, test_export_counts_if_present):
        fn()
        print(f"OK  {fn.__name__}")
    print("RESULT: PASS")
