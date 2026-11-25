# -*- coding: utf-8 -*-
"""bridge_stats.py —— 桥数量与间距的参数化分析（纯布局函数，不连 AEDT/QM）。

数据来源：
* 总线/支节：``lib.bridges.bridge_layout``，按阵列的 L_bus/接点/耦合段 keepout；
* 谐振器：读 ``out/u10_nb.json`` 里每个单元真实的 trace 环，用
  ``lib.bridges.resonator_bridges`` 重算（与导出端同一函数）。

运行（仓库根目录）::

    .venv\\Scripts\\python.exe projects\\Qaotu\\src\\analysis\\bridge_stats.py
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from Qaotu.src import spec                      # noqa: E402
from Qaotu.src.toolbox_metal import bridges as BR         # noqa: E402

JSON = Path(__file__).resolve().parents[1] / "out" / "u10_nb.json"

# 阵列几何常数（与 designs/assemble.py 一致）
CBIT_OFFSET = 555.0        # Q 圆心到谐振器 pos_x 的固定偏移（µm，cl 之外）
CLEARANCE = 1400.0         # 耦合段到接点的最小边距
DROP_MARGIN = 60.0         # 耦合段上方剔除总线桥的余量


def _um(v):
    s = str(v).strip().lower()
    if s.endswith("um"):
        return float(s[:-2])
    if s.endswith("mm"):
        return float(s[:-2]) * 1e3
    return float(v)


def array_lbus(n, pitch_um, cl_um):
    """装配端实际用的 L_bus（单比特沿用 3000，多比特按耦合段自动放大）。"""
    if n == 1:
        return 3000.0
    half_span = 0.5 * (n - 1) * pitch_um
    return 2.0 * (half_span + CBIT_OFFSET + cl_um + CLEARANCE)


def res_x(n, i, pitch_um, cl_um, legacy_single=True):
    """第 i 个谐振器的 pos_x（µm）。"""
    if n == 1 and legacy_single:
        return -0.5 * cl_um
    q = (i - 0.5 * (n - 1)) * pitch_um
    return q - (CBIT_OFFSET + 0.5 * cl_um)


def coupling_keepouts(n, pitch_um, cl_um):
    out = []
    for i in range(n):
        px = res_x(n, i, pitch_um, cl_um)
        out.append((px - 0.5 * cl_um, px + 0.5 * cl_um))
    return out


def res_bridge_count(ring, w=10.0, gap=5.0):
    return len(BR.resonator_bridges(ring, w, gap, keepout=None))


def load_trace_rings():
    data = json.loads(JSON.read_text(encoding="utf-8"))
    rings = {}
    for o in data["objects"]:
        if o["name"].startswith("trace_u") and o["name"].endswith("_res"):
            rings[o["name"]] = o["rings"][0]
    return rings


def case(n=10, pitch="1.6mm", cl="200um", bridge_pitch=200.0,
         n_stubs=4, l_stub="11280um", l_ext="2000um", rings=None):
    pitch_um, cl_um = _um(pitch), _um(cl)
    l_stub_um, l_ext_um = _um(l_stub), _um(l_ext)
    lbus = array_lbus(n, pitch_um, cl_um)

    old = BR.PITCH
    BR.PITCH = bridge_pitch
    try:
        bl = BR.bridge_layout(
            L_bus=lbus, L_ext=l_ext_um, L_stub=l_stub_um,
            d=100.0, R=50.0, w=10.0, gap_bus=5.0,
            w_stub=20.0, gap_stub=3.0, n_stubs=n_stubs,
            stub_offset=200.0)
    finally:
        BR.PITCH = old

    keep = coupling_keepouts(n, pitch_um, cl_um)

    def _blocked(x):
        return any(a - DROP_MARGIN <= x <= b + DROP_MARGIN for a, b in keep)

    feed = [b for b in bl if b["segment"].startswith("feed")]
    stubs = [b for b in bl if b["segment"].startswith("stub")]
    feed_keep = [b for b in feed if not _blocked(b["xc"])]
    dropped = len(feed) - len(feed_keep)

    # 谐振器：用 u10 的真实 trace 环重算；N 不同时按前 N 个环复用
    rings = rings or {}
    res_counts = []
    for i in range(n):
        name = f"trace_u{i}_res" if i < 10 else "trace_u0_res"
        if name in rings:
            old = BR.PITCH
            BR.PITCH = bridge_pitch
            try:
                res_counts.append(res_bridge_count(rings[name]))
            finally:
                BR.PITCH = old

    # 间距统计
    def _pitch_stats(items):
        xs = sorted(b["xc"] for b in items)
        if len(xs) < 2:
            return (0.0, 0.0, 0.0)
        d = [b - a for a, b in zip(xs, xs[1:])]
        return (min(d), statistics.mean(d), max(d))

    bx = sorted(b["xc"] for b in feed_keep)
    gaps = [b - a for a, b in zip(bx, bx[1:])]

    # 连续 run 内部的间距（不含被耦合段打断产生的空档）
    runs, cur = [], [bx[0]] if bx else []
    for x in bx[1:]:
        if len(cur) == 1:
            cur.append(x)
            continue
        if abs((x - cur[-1]) - (cur[1] - cur[0])) <= 1e-3:
            cur.append(x)
        else:
            runs.append(cur)
            cur = [x]
    if cur:
        runs.append(cur)
    inner = [b - a for run in runs for a, b in zip(run, run[1:])]
    # 接点处最近的桥
    xj = 0.5 * lbus
    junc_gaps = []
    for x0 in (-xj, xj):
        if bx:
            junc_gaps.append(min(abs(x - x0) for x in bx))
    # 耦合段边缘到最近桥
    cpl_gaps = []
    for a, b in keep:
        near = [abs(x - a) for x in bx if x < a] + [abs(x - b) for x in bx if x > b]
        if near:
            cpl_gaps.append(min(near))

    old = BR.PITCH
    BR.PITCH = bridge_pitch
    try:
        res_items = (BR.resonator_bridges(rings["trace_u0_res"], 10.0, 5.0,
                                          keepout=None)
                     if "trace_u0_res" in rings else [])
    finally:
        BR.PITCH = old

    total = len(feed_keep) + len(stubs) + sum(res_counts)
    return dict(
        n=n, pitch=pitch_um, cl=cl_um, bp=bridge_pitch, n_stubs=n_stubs,
        l_stub=l_stub_um, lbus=lbus,
        feed_total=len(feed), feed_keep=len(feed_keep), dropped=dropped,
        bus_pitch=_pitch_stats(feed_keep),
        nominal=(min(inner) if inner else 0.0, max(inner) if inner else 0.0),
        max_gap=max(gaps) if gaps else 0.0,
        junc_gap=max(junc_gaps) if junc_gaps else 0.0,
        cpl_gap=max(cpl_gaps) if cpl_gaps else 0.0,
        stubs=len(stubs), res_per_unit=(res_counts[0] if res_counts else 0),
        res_total=sum(res_counts), total=total,
        feed_items=feed_keep, stub_items=stubs, res_items=res_items,
    )


def _runs_of(xs):
    runs, cur = [], [xs[0]] if xs else []
    for x in xs[1:]:
        if len(cur) == 1:
            cur.append(x)
            continue
        if abs((x - cur[-1]) - (cur[1] - cur[0])) <= 1e-3:
            cur.append(x)
        else:
            runs.append(cur)
            cur = [x]
    if cur:
        runs.append(cur)
    return runs


def segment_report(items, title):
    d = defaultdict(list)
    for b in items:
        d[b["segment"]].append(b)
    print(f"\n### {title}")
    print(f"{'segment':<16} {'count':>5} {'runs':>4} {'inner(µm)':>12} {'maxgap':>7}")
    for seg in sorted(d):
        xs = sorted(b["xc"] for b in d[seg])
        runs = _runs_of(xs)
        inner = [b - a for run in runs for a, b in zip(run, run[1:])]
        maxgap = max((b - a for a, b in zip(xs, xs[1:])), default=0.0)
        rng = f"{min(inner):.0f}-{max(inner):.0f}" if inner else "-"
        print(f"{seg:<16} {len(xs):5d} {len(runs):4d} {rng:>12} {maxgap:7.0f}")


def _by_seg(items):
    d = defaultdict(list)
    for b in items:
        d[b["segment"]].append(b)
    for v in d.values():
        v.sort(key=lambda b: b["xc"])
    return d


def template_copy_errors(rings, n, pitch_um, bp=200.0):
    """u0 模板平移 i×pitch 后，与第 i 个单元真实 trace 上的理想桥位比较。"""

    def ideal(ring):
        old = BR.PITCH
        BR.PITCH = bp
        try:
            return _by_seg(BR.resonator_bridges(ring, 10.0, 5.0, keepout=None))
        finally:
            BR.PITCH = old

    base = ideal(rings["trace_u0_res"])
    rows, seg_err = [], defaultdict(list)
    for i in range(1, n):
        ring = rings.get(f"trace_u{i}_res", rings["trace_u0_res"])
        cur = ideal(ring)
        signed, mism = [], []
        for seg in sorted(set(base) | set(cur)):
            b, c = base.get(seg, []), cur.get(seg, [])
            if len(b) != len(c):
                mism.append((seg, len(b), len(c)))
            for j in range(min(len(b), len(c))):
                # 复制位置 = u0 + i*pitch；ideal = 该单元自己 trace 上的位置
                e = (b[j]["xc"] + i * pitch_um) - c[j]["xc"]
                signed.append(e)
                seg_err[seg].append(abs(e))
        if signed:
            mean = statistics.mean(signed)
            resid = [abs(e - mean) for e in signed]
            rows.append((i, len(signed), mean, statistics.mean(resid),
                         max(resid), mism))
    return rows, seg_err


def copy_landing(rings, n, pitch_um, bp=200.0, plate_half=11.5,
                 end_clear=40.0):
    """复制后的桥面（沿走线半宽 11.5 µm）是否仍落在该单元的直段范围内。"""
    def ideal(ring):
        old = BR.PITCH
        BR.PITCH = bp
        try:
            return _by_seg(BR.resonator_bridges(ring, 10.0, 5.0, keepout=None))
        finally:
            BR.PITCH = old

    base = ideal(rings["trace_u0_res"])
    out = []
    for i in range(1, n):
        ring = rings.get(f"trace_u{i}_res", rings["trace_u0_res"])
        cur = ideal(ring)
        over = 0.0
        bad = 0
        for seg in sorted(set(base) & set(cur)):
            b, c = base.get(seg, []), cur.get(seg, [])
            if not b or not c:
                continue
            sp = (c[1]["xc"] - c[0]["xc"]) if len(c) > 1 else bp
            a0 = min(x["xc"] for x in c) - 0.5 * sp - end_clear
            a1 = max(x["xc"] for x in c) + 0.5 * sp + end_clear
            for j in range(min(len(b), len(c))):
                x = b[j]["xc"] + i * pitch_um
                o = max(a0 - (x - plate_half), (x + plate_half) - a1, 0.0)
                over = max(over, o)
                bad += 1 if o > 1e-9 else 0
        out.append((i, bad, over))
    return out


def print_table(title, rows):
    print(f"\n## {title}")
    print(f"{'case':<34} {'bus':>5} {'drop':>5} {'stub':>5} {'res':>5} "
          f"{'total':>6} {'nominal':>10} {'junc':>6} {'cpl':>6} {'maxgap':>7}")
    for label, r in rows:
        span = f"{r['nominal'][0]:.0f}-{r['nominal'][1]:.0f}"
        print(f"{label:<34} {r['feed_keep']:5d} {r['dropped']:5d} "
              f"{r['stubs']:5d} {r['res_total']:5d} {r['total']:6d} "
              f"{span:>10} {r['junc_gap']:6.0f} {r['cpl_gap']:6.0f} "
              f"{r['max_gap']:7.0f}")


def main():
    rings = load_trace_rings()
    print(f"trace rings: {len(rings)}  (source: {JSON.name})")

    rows = [(f"N={n}", case(n=n, rings=rings))
            for n in (1, 2, 4, 8, 10, 16)]
    print_table("阵列规模（pitch=1.6mm, cl=200um, bp=200um）", rows)

    rows = [(f"pitch={p}", case(pitch=p, rings=rings))
            for p in ("1.5mm", "1.6mm", "2.0mm", "2.4mm")]
    print_table("单元间距（N=10）", rows)

    rows = [(f"cl={c}", case(cl=c, rings=rings))
            for c in ("150um", "200um", "300um", "500um")]
    print_table("耦合段长度（N=10）", rows)

    rows = [(f"bridge pitch={p}um", case(bridge_pitch=float(p), rings=rings))
            for p in (150, 200, 250)]
    print_table("桥间距（N=10）", rows)

    rows = [(f"n_stubs={s}", case(n_stubs=s, rings=rings))
            for s in (2, 4)]
    print_table("PF 支节数（N=10）", rows)

    rows = [(f"L_stub={l}", case(l_stub=l, rings=rings))
            for l in ("9000um", "11280um", "13000um")]
    print_table("PF 支节长度（N=10）", rows)

    r = case(rings=rings)
    print(f"\n基线（N=10, 1.6mm, cl=200um, bp=200um）: "
          f"bus={r['feed_keep']}+drop{r['dropped']}  stub={r['stubs']}  "
          f"res={r['res_total']}  总 {r['total']}")

    segment_report(r["feed_items"], "总线段（feed）")
    segment_report(r["stub_items"], "PF 支节段（stub）")
    segment_report(r["res_items"], "谐振器模板（u0，res_run）")

    errs, seg_err = template_copy_errors(rings, 10, _um("1.6mm"))
    print("\n### u0 模板复制误差（相对逐单元真实 trace）")
    print(f"{'u':>2} {'n':>4} {'mean dx':>8} {'resid mean':>10} "
          f"{'resid max':>9}  count mismatch")
    for i, n, mean, rmean, rmax, mism in errs:
        print(f"{i:>2} {n:4d} {mean:8.3f} {rmean:10.3f} {rmax:9.3f}  "
              f"{mism if mism else ''}")
    print("  per-segment max|dx|: " + ", ".join(
        f"{seg}={max(v):.2f}" for seg, v in sorted(seg_err.items())) + " µm")

    print("\n### 复制后桥面是否仍在直段上（超出量 = 桥面边缘越过直段端）")
    print(f"{'u':>2} {'越界座数':>8} {'最大超出/µm':>12}")
    for i, bad, over in copy_landing(rings, 10, _um("1.6mm")):
        print(f"{i:>2} {bad:8d} {over:12.2f}")


if __name__ == "__main__":
    main()
