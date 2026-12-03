# -*- coding: utf-8 -*-
"""区间桥计划门禁：纯几何排座 + 区间导出一致性 + check_plan 正反例。

覆盖：

* ``bridge_plan`` 纯几何：总线贴边、T 结切割、臂端丢座、指纹稳定；
* 平移轴集成：同一区间、同一锚点在 190/200/240 三次导出的 ``bridges.seeds``
  与 ``plan.fingerprint`` 相同（构造时保持臂长不变）；
* plan bundle v2：固定总长 190/200/240（臂长差 Δcl/4）复用锚点 200 的
  ``bridges.seeds``/``sizes``/``plan``，保留各自当前 ``keepouts``；
* 默认导出 ``u10_netlist.json`` 与交付逐字节一致（sha256 289e…）；
* ``build_hfss.check_plan``：区间两端通过，手改一座桥失败，无 plan 返回空表。

用法（Qaotu 仓库根目录）::

    PYTHONPATH=..:. python src/tests/test_bridge_range_plan.py
"""
from __future__ import annotations

import copy
import hashlib
import json
import tempfile
from pathlib import Path

from Qaotu.src import spec
from Qaotu.src.tests.arch_hooks import run_as_script

U10_SHA256 = "289e93b14d339dc4ac5178b44c24c42564f0f3d6b38c9ed8a41e44f61e191a30"
HERE = Path(__file__).resolve().parents[2]          # projects/Qaotu
DELIVERY = HERE / "src" / "out" / "u10_netlist.json"

_TMP = tempfile.TemporaryDirectory(prefix="qaotu-bridge-plan-")
_CACHE = Path(_TMP.name) / "cache"
_STATE: dict = {}
_SLOTS = {"24": (10.0, 5.0)}


def _axes(lo=190.0, hi=240.0, anchor=200.0):
    return [{"param": "L_c", "kind": "translate",
             "lo_um": lo, "hi_um": hi, "anchor_um": anchor}]


def _apply(anchor_seeds, spans, keepouts, axes, edge=12.0, slots=None):
    from Qaotu.src.toolbox_metal import bridge_plan as BP
    return BP.apply(anchor_seeds, spans, keepouts, slots or _SLOTS, axes, edge)


# ---------------------------------------------------------------- 纯几何
def test_bus_seats_flush_and_clear():
    spans = [{"kind": "bus", "segment": "feed_M", "x0_um": 0.0,
              "x1_um": 1000.0, "size_key": "24"}]
    keepouts = [{"kind": "coupling", "unit": 0,
                 "x0_um": 100.0, "x1_um": 300.0}]
    seeds, _ = _apply([], spans, keepouts, _axes())
    bus = [s for s in seeds if s.get("grid") == "segment_fixed_pitch"]
    assert bus, "没有排到总线种子"
    a2e = 0.5 * 23.0 + 12.0                       # 板半长 + 净距
    lo_free = 300.0 - 240.0 - a2e                  # 右沿 - hi - a/2 - edge
    hi_free = 300.0 + a2e
    # 自由区间贴禁区：存在两端正好落在允许边界的区间
    assert any(abs(s["interval"][0] - hi_free) < 1e-4 for s in bus), \
        "禁区右侧没有自由区间贴边"
    assert any(abs(s["interval"][1] - lo_free) < 1e-4 for s in bus), \
        "禁区左侧没有自由区间贴边"
    assert any(abs(s["interval"][0] - 0.0) < 1e-4 for s in bus), \
        "总线左端没有贴边"
    # 每个区间两端贴允许边界，节距落在 150–250
    for s in bus:
        a, b = s["interval"]
        n = int(s["n"])
        p = s["pitch"]
        if n >= 2:
            assert abs(s["seed"]["s0_um"] - a) < 1e-4, (s["seed"]["s0_um"], a)
            assert abs(s["seed"]["s0_um"] + (n - 1) * p - b) < 1e-4, \
                "末座没有贴边"
            assert 150.0 - 1e-6 <= p <= 250.0 + 1e-6, p
    # 所有座在禁区外（贴边允许相等）
    for s in bus:
        for k in range(int(s["n"])):
            x = s["seed"]["s0_um"] + k * s["pitch"]
            assert not (lo_free + 1e-4 < x < hi_free - 1e-4), \
                (x, lo_free, hi_free)


def test_t_junction_cuts_bus():
    spans = [
        {"kind": "bus", "segment": "feed_M", "x0_um": 0.0,
         "x1_um": 1200.0, "size_key": "24"},
        {"kind": "stub", "segment": "stub1", "xj_um": 600.0, "side": 1,
         "sy": 1, "length_um": 11280.0, "d_um": 100.0, "R_um": 50.0,
         "size_key": "24"},
    ]
    seeds, _ = _apply([], spans, [], _axes())
    a2e = 0.5 * 23.0 + 12.0
    node_lo, node_hi = 600.0 - (50.0 + a2e), 600.0 + (50.0 + a2e)
    for s in seeds:
        p = s["pitch"]
        for k in range(int(s["n"])):
            x = s["seed"]["s0_um"] + k * p
            assert not (node_lo + 1e-4 < x < node_hi - 1e-4), \
                f"总线座 {x} 落在 T 结禁区"


def _ring_run():
    return [(-200.0, 5.0), (200.0, 5.0), (200.0, -5.0), (-200.0, -5.0)]


def _arm_span():
    return [{"kind": "resonator", "unit": 0, "ring": _ring_run(),
             "trace_width_um": 10.0, "trace_gap_um": 5.0,
             "end_clear_um": 35.0,
             "keepout": {"kind": "coupling", "unit": 0,
                         "x0_um": -100.0, "x1_um": 100.0}}]


def _arm_seed(s0=-100.0, n=2):
    return [{"segment": "res_run0_u0", "unit": 0, "interval": None,
             "end_clear_um": 35.0, "pitch": 200.0, "n": n,
             "seed": {"s0_um": s0, "y_um": 0.0}, "size_key": "24",
             "orientation": "x", "interleave": False, "group": "res_run0_u0"}]


def test_arm_drop_from_tight_end():
    # 左端收紧：hi-anchor=160 -> 平移 80，80+12 > d0=88.5，丢左端一座
    seeds, plan = _apply(_arm_seed(), _arm_span(), [], _axes(hi=360.0))
    sd = next(s for s in seeds if s.get("unit") == 0)
    assert sd["n"] == 1 and abs(sd["seed"]["s0_um"] - 100.0) < 1e-6, (
        sd["n"], sd["seed"]["s0_um"])
    assert plan["seats"]["dropped"] == 1
    assert plan["arm_margin_um"] is not None and plan["arm_margin_um"] >= 0

    # 右端收紧：anchor-lo=200 -> 平移 100，100+12 > d0=88.5，丢右端一座
    seeds, plan = _apply(_arm_seed(), _arm_span(), [], _axes(lo=0.0))
    sd = next(s for s in seeds if s.get("unit") == 0)
    assert sd["n"] == 1 and abs(sd["seed"]["s0_um"] - (-100.0)) < 1e-6
    assert plan["seats"]["dropped"] == 1

    # 区间窄：不丢座
    seeds, plan = _apply(_arm_seed(), _arm_span(), [], _axes(lo=190.0, hi=210.0))
    sd = next(s for s in seeds if s.get("unit") == 0)
    assert sd["n"] == 2 and plan["seats"]["dropped"] == 0


def test_fingerprint_stable_and_sensitive():
    from Qaotu.src.toolbox_metal import bridge_plan as BP
    spans = [{"kind": "bus", "segment": "feed_M", "x0_um": 0.0,
              "x1_um": 1000.0, "size_key": "24"}]
    keepouts = [{"kind": "coupling", "unit": 0,
                 "x0_um": 100.0, "x1_um": 300.0}]
    axes = _axes()
    seeds, _ = _apply([], spans, keepouts, axes)
    fp = BP.fingerprint(seeds, axes, 12.0)
    assert fp == BP.fingerprint(copy.deepcopy(seeds), axes, 12.0), "指纹不稳定"
    assert fp != BP.fingerprint(seeds, axes, 10.0), "edge 未进指纹"
    assert fp != BP.fingerprint(seeds, _axes(anchor=201.0), 12.0), "轴未进指纹"
    bumped = copy.deepcopy(seeds)
    bumped[0]["n"] = int(bumped[0]["n"]) + 1
    assert fp != BP.fingerprint(bumped, axes, 12.0), "种子未进指纹"


# ---------------------------------------------------------------- 导出集成
def _design_for(cl: float):
    from Qaotu.src.designs.assemble import build_array
    # 平移轴：L_c 变 Δ 时腔长同步变 Δ，臂长和臂座保持不变
    base = [float(x.replace("mm", "")) * 1e3 for x in spec.RES_LENGTHS]
    lengths = [f"{(b + (cl - 200.0)):.6f}um" for b in base]
    return build_array(
        spec.UNITS, spec.PITCH, res_lengths=lengths,
        coupling_lengths=[f"{cl}um"] * spec.UNITS,
        bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
        pf_opts=dict(spec.PF_OPTS),
        res_length_shorten=spec.RES_LENGTH_SHORTEN,
        res_end_extension=spec.RES_END_EXTENSION)


def _plan_export(cl: float) -> dict:
    from Qaotu.src.exporters import export_ir
    _CACHE.mkdir(parents=True, exist_ok=True)
    return export_ir.export_netlist(
        _design_for(cl), plan_range=(190.0, 240.0), plan_edge_um=12,
        use_cache=True, cache_dir=str(_CACHE))


def _exports():
    if "exports" not in _STATE:
        _STATE["exports"] = {cl: _plan_export(cl) for cl in (190.0, 200.0, 240.0)}
    return _STATE["exports"]


def test_plan_identical_across_range():
    data = _exports()
    blobs = {cl: json.dumps(d["bridges"]["seeds"], sort_keys=True)
             for cl, d in data.items()}
    assert len(set(blobs.values())) == 1, "190/200/240 的 bridges.seeds 不同"
    fps = {cl: d["bridges"]["plan"]["fingerprint"] for cl, d in data.items()}
    assert len(set(fps.values())) == 1, f"指纹不一致：{fps}"
    seats = data[200.0]["bridges"]["plan"]["seats"]
    assert seats == {"bus": 189, "stub": 224, "arm": 170,
                     "dropped": 0, "total": 583}, seats
    assert data[200.0]["bridges"]["plan"]["arm_margin_um"] >= 12.0


# ---------------------------------------------------------------- 固定总长 v2
def _fixed_design_for(cl: float):
    """固定总长：只改 L_c，臂长随 Δcl/4 变（stage1 的真实几何）。"""
    from Qaotu.src.designs.assemble import build_array
    return build_array(
        spec.UNITS, spec.PITCH, res_lengths=spec.RES_LENGTHS,
        coupling_lengths=[f"{cl}um"] * spec.UNITS,
        bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
        pf_opts=dict(spec.PF_OPTS),
        res_length_shorten=spec.RES_LENGTH_SHORTEN,
        res_end_extension=spec.RES_END_EXTENSION)


def _fixed_exports():
    """(锚点 bundle 复用后的网表, 各取值当前禁区的普通网表)。"""
    if "fixed" not in _STATE:
        from Qaotu.src.exporters import export_ir
        _CACHE.mkdir(parents=True, exist_ok=True)
        anchor = export_ir.export_netlist(
            _fixed_design_for(200.0), plan_range=(190.0, 240.0),
            plan_edge_um=12, plan_anchor=200.0,
            use_cache=True, cache_dir=str(_CACHE))
        data, plain = {}, {}
        for cl in (190.0, 200.0, 240.0):
            plain[cl] = export_ir.export_netlist(
                _fixed_design_for(cl), use_cache=True, cache_dir=str(_CACHE))
            data[cl] = export_ir.merge_plan_bundle(
                copy.deepcopy(plain[cl]), anchor)
        _STATE["fixed"] = (data, plain)
    return _STATE["fixed"]


def test_fixed_total_reuses_anchor_bundle():
    data, plain = _fixed_exports()
    blobs = {cl: json.dumps(d["bridges"]["seeds"], sort_keys=True)
             for cl, d in data.items()}
    assert len(set(blobs.values())) == 1, "固定总长 190/200/240 的 bridges.seeds 不同"
    fps = {cl: d["bridges"]["plan"]["fingerprint"] for cl, d in data.items()}
    assert len(set(fps.values())) == 1, f"固定总长指纹不一致：{fps}"
    assert fps[200.0] == "sha256:9932bedd2f16afed4ae47c94fefa4768a0e346e8cbfdbd045b64853996c5aedd"

    seats = data[200.0]["bridges"]["plan"]["seats"]
    assert seats == {"bus": 189, "stub": 224, "arm": 170,
                     "dropped": 0, "total": 583}, seats
    assert seats["arm"] == 170

    # 当前取值的禁区必须保留（锚点 bundle 只换座位，不换禁区）。
    for cl in (190.0, 200.0, 240.0):
        assert data[cl]["bridges"]["keepouts"] == plain[cl]["bridges"]["keepouts"]
        assert data[cl]["splice"]["keepouts"] == plain[cl]["splice"]["keepouts"]

    from Qaotu.src.tests import arch_hooks
    bh = arch_hooks.load_build_hfss()
    for cl in (190.0, 240.0):
        errs = bh.check_plan(data[cl])
        assert errs == [], f"固定总长 {cl} 检查未通过：{errs[:4]}"


def test_default_export_unchanged():
    from Qaotu.src.exporters import export_ir
    data = export_ir.export_u10_netlist(write=False, use_cache=False)
    out = Path(_TMP.name) / "u10_default.json"
    export_ir._write_json(data, out)
    got = out.read_bytes()
    want = DELIVERY.read_bytes()
    assert hashlib.sha256(want).hexdigest() == U10_SHA256, "交付文件 sha 变了"
    assert got == want, "默认导出与交付逐字节不同"


def test_check_plan_endpoints_and_mutation():
    from Qaotu.src.tests import arch_hooks
    bh = arch_hooks.load_build_hfss()
    data = _exports()
    for cl in (190.0, 240.0):
        errs = bh.check_plan(data[cl])
        assert errs == [], f"区间端点 {cl} 检查未通过：{errs[:4]}"

    bad = copy.deepcopy(data[200.0])
    bus = next(s for s in bad["bridges"]["seeds"]
               if s.get("grid") == "segment_fixed_pitch")
    ko = bad["bridges"]["keepouts"][0]
    bus["seed"]["s0_um"] = 0.5 * (ko["x0_um"] + ko["x1_um"])
    bus["n"] = 1
    assert bh.check_plan(bad), "手改一座桥后 check_plan 应失败"

    from Qaotu.src.exporters import export_ir
    plain = export_ir.export_u10_netlist(write=False, use_cache=False)
    assert bh.check_plan(plain) == [], "无 plan 的旧网表应返回空表"


# ---------------------------------------------------------------- 负向：重算与交叉核对
def test_check_plan_rejects_bad_seat_ledger():
    """空 seeds、座数、指纹、seed_cs 任一不一致都必须红。"""
    from Qaotu.src.tests import arch_hooks
    bh = arch_hooks.load_build_hfss()
    base = _exports()[200.0]

    empty = copy.deepcopy(base)
    empty["bridges"]["seeds"] = []
    assert bh.check_plan(empty), "空 bridges.seeds 应被拒绝"

    seats = copy.deepcopy(base)
    seats["bridges"]["plan"]["seats"]["total"] += 1
    assert any("seats.total" in e for e in bh.check_plan(seats)), \
        "plan.seats.total 与 seeds 不符应红"

    fingerprint = copy.deepcopy(base)
    fingerprint["bridges"]["plan"]["fingerprint"] = "sha256:deadbeef"
    assert any("fingerprint" in e for e in bh.check_plan(fingerprint)), \
        "plan.fingerprint 与 seeds 不符应红"

    seed_cs = copy.deepcopy(base)
    seed_cs["splice"]["seed_cs"][0]["n"] += 1
    assert any("seed_cs" in e for e in bh.check_plan(seed_cs)), \
        "splice.seed_cs 与 bridges.seeds 不符应红"


def test_check_plan_full_footprint_negative():
    """y / b / c / d 任一越界都必须红；fingerprint 不变以隔离 footprint 检查。"""
    from Qaotu.src.tests import arch_hooks
    bh = arch_hooks.load_build_hfss()
    base = _exports()[200.0]

    def bad_y(d):
        sd = next(s for s in d["bridges"]["seeds"]
                  if s.get("unit") == 0 and s.get("seed"))
        sd["seed"]["y_um"] += 5000.0

    def bad_b(d):
        d["bridges"]["sizes"]["24"]["b"] = 10.0

    def bad_c(d):
        d["bridges"]["sizes"]["24"]["c"] = 100.0

    def bad_d(d):
        d["bridges"]["sizes"]["24"]["d"] = 100.0

    for name, fn in (("y 移到 5 mm 外", bad_y), ("板宽 b 过小", bad_b),
                     ("桥墩 c 过大", bad_c), ("桥墩 d 过大", bad_d)):
        bad = copy.deepcopy(base)
        fn(bad)
        errs = bh.check_plan(bad)
        assert errs, f"{name} 应被 check_plan 拒绝"


def test_template_plan_rejected_when_units_missing():
    """template 只含 u0 臂桥：其余单元有运行段但 plan 无种子，必须红。"""
    from Qaotu.src.exporters import export_ir
    from Qaotu.src.tests import arch_hooks
    bh = arch_hooks.load_build_hfss()
    _CACHE.mkdir(parents=True, exist_ok=True)
    data = export_ir.export_netlist(
        _design_for(200.0), bridge_mode="template",
        plan_range=(190.0, 240.0), plan_edge_um=12, plan_anchor=200.0,
        use_cache=True, cache_dir=str(_CACHE))
    errs = bh.check_plan(data)
    assert any("plan 没有臂桥种子" in e for e in errs), \
        f"template 计划缺单元应红：{errs[:4]}"


def test_merge_plan_rejects_different_design():
    """--plan-from 锚点与当前设计拓扑不一致必须拒绝（4 支节 → 2 支节）。"""
    from Qaotu.src.exporters import export_ir
    anchor = _exports()[200.0]
    other = export_ir.export_swapped_netlist(write=False, use_cache=False)
    try:
        export_ir.merge_plan_bundle(copy.deepcopy(other), anchor)
    except ValueError as exc:
        assert "设计指纹" in str(exc), exc
    else:
        raise AssertionError("不同设计的 plan-from 应被拒绝")


if __name__ == "__main__":
    run_as_script(globals())
