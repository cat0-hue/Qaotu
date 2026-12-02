# -*- coding: utf-8 -*-
"""bridge_plan.py —— 区间桥计划（纯几何，不 import QM / AEDT）。

一套桥座覆盖一个 ``L_c`` 区间：总线按联合禁区重排，支节原样，臂座按锚点
几何固定、在区间两端不够净距时按排丢座。默认导出不走这里；只有显式传
``plan_range`` 才启用。

坐标口径（和本仓实际构建一致）：耦合窗口随 ``L_c`` 变化时，窗口右沿（u 的
``+cl/2``，也是臂的挂点、阵列锚定的结果）保持不变，窗口向左长。所以联合
禁区以**窗口右沿**为锚点：``[right − hi − a/2 − edge, right + a/2 + edge]``，
``hi`` 是区间内最大耦合长度。按窗口中心 ±hi/2 展开会在 hi 端把桥座放回真实
窗口内，``check_plan`` 会红。臂的几何在平移轴下不动（平移轴要求臂长不变），
所以臂座直接用锚点 seeds，不再平移。

``apply`` 只吃纯数据（seeds / spans / keepouts / size_slots / axes），渲染端
不 import 本模块，``build_hfss.py`` 自己读 ``plan`` 做轻量校验。
"""
from __future__ import annotations

import hashlib
import json
import math

from . import bridges as BR
from .. import spec


# ---------------------------------------------------------------- 基础
def _plate_a(size_key, size_slots) -> float:
    """桥顶板沿走线长度 ``a``（µm）。"""
    w, g = size_slots[size_key]
    return float(BR.size_of(size_key, float(w), float(g))["a"])


def _cut(x0, x1, keep):
    """从 ``[x0, x1]`` 减去若干禁区区间，返回自由区间列表（升序）。"""
    lo, hi = sorted((float(x0), float(x1)))
    iv = [(lo, hi)]
    for a, b in sorted((min(p), max(p)) for p in keep):
        nxt = []
        for u, v in iv:
            if b <= u or a >= v:
                nxt.append((u, v))
                continue
            if a > u:
                nxt.append((u, a))
            if b < v:
                nxt.append((b, v))
        iv = [(u, v) for u, v in nxt if v - u > 1e-9]
    return iv


def _pack(lo, hi, plate_a):
    """自由区间内排桥：首末座贴两端，节距取最接近 200 且落在 150–250 的 n。"""
    L = hi - lo
    if L <= 0 or L < plate_a:            # 连一块顶板都放不下
        return [], 0.0
    if L < BR.GAP_MIN:                   # 放不下两座，居中一座
        return [0.5 * (lo + hi)], 0.0
    n_max = int(math.floor(L / BR.GAP_MIN)) + 1
    n_min = max(1, int(math.ceil(L / BR.GAP_MAX)) + 1)
    n = min(n_max, max(n_min, int(round(L / BR.PITCH)) + 1))
    n = max(n, 2)
    p = L / (n - 1)
    return [lo + k * p for k in range(n)], p


def _arm_runs(ring, w):
    """与 ``bridges.resonator_bridges`` 同一套水平长边配对，返回运行段。

    每个元素 ``(x_lo, x_hi, yc)``，索引与种子 ``res_run{k}`` 的 ``k`` 对齐。
    """
    P = [(round(float(x), 4), round(float(y), 4)) for x, y in ring]
    n = len(P)
    horiz = []
    for i in range(n):
        x0, y0 = P[i]
        x1, y1 = P[(i + 1) % n]
        if abs(y1 - y0) < 0.05 and abs(x1 - x0) >= 150.0:
            horiz.append((min(x0, x1), max(x0, x1), y0))
    used = [False] * len(horiz)
    runs = []
    for i, (a0, a1, ya) in enumerate(horiz):
        if used[i]:
            continue
        for j in range(i + 1, len(horiz)):
            if used[j]:
                continue
            b0, b1, yb = horiz[j]
            if (abs(abs(yb - ya) - w) < 0.2 and abs(a0 - b0) < 0.5
                    and abs(a1 - b1) < 0.5):
                used[i] = used[j] = True
                runs.append((a0, a1, 0.5 * (ya + yb)))
                break
    return runs


# ---------------------------------------------------------------- 总线
def _bus_seeds(spans, keepouts, size_slots, hi, edge):
    """按联合禁区重排总线，返回新种子（替换锚点里的总线种子）。"""
    buses = [s for s in spans if (s.get("primitive") or s.get("kind")) == "bus"]
    if not buses:
        return []
    key = buses[0]["size_key"]
    plate_a = _plate_a(key, size_slots)
    a2e = 0.5 * plate_a + edge

    keep = []
    for ko in keepouts:
        if ko.get("kind") != "coupling":
            continue
        right = max(float(ko["x0_um"]), float(ko["x1_um"]))
        keep.append((right - hi - a2e, right + a2e))
    for span in spans:
        if (span.get("primitive") or span.get("kind")) != "stub":
            continue
        half = float(span["R_um"]) + a2e
        xj = float(span["xj_um"])
        keep.append((xj - half, xj + half))

    seeds = []
    for span in buses:
        seg = span["segment"]
        lo, hi_s = sorted((float(span["x0_um"]), float(span["x1_um"])))
        for a0, b0 in _cut(lo, hi_s, keep):
            xs, p = _pack(a0, b0, plate_a)
            if not xs:
                continue
            seeds.append({
                "segment": seg,
                "group": seg,
                "interval": [round(a0, 6), round(b0, 6)],
                "end_clear_um": 0.0,
                "pitch": round(p, 6),
                "n": len(xs),
                "seed": {"s0_um": round(xs[0], 6), "y_um": 0.0},
                "size_key": key,
                "orientation": "x",
                "grid": "segment_fixed_pitch",
            })
    return seeds


# ---------------------------------------------------------------- 臂
def _arm_seeds(arm_seeds, spans, size_slots, hi, lo, anchor, edge):
    """臂座不动，按区间两端净距从紧端丢座。返回 (seeds, dropped, margins)。"""
    runs_by_unit = {}
    for span in spans:
        if (span.get("primitive") or span.get("kind")) != "resonator" or not span.get("ring"):
            continue
        runs_by_unit[span.get("unit")] = _arm_runs(
            span["ring"], float(span["trace_width_um"]))

    left_shift = 0.5 * (hi - anchor)
    right_shift = 0.5 * (anchor - lo)
    dropped = 0
    margins = []
    out = []
    for sd in arm_seeds:
        sd = dict(sd)
        sd["seed"] = dict(sd.get("seed") or {})
        seg = str(sd.get("segment") or "")
        k = None
        if "_run" in seg:
            try:
                k = int(seg.split("_run", 1)[1].split("_", 1)[0])
            except ValueError:
                k = None
        runs = runs_by_unit.get(sd.get("unit"))
        if runs and k is not None and 0 <= k < len(runs) and sd.get("n"):
            a = 0.5 * _plate_a(sd["size_key"], size_slots)
            rl, rr = runs[k][0], runs[k][1]
            s0 = float(sd["seed"]["s0_um"])
            p = float(sd.get("pitch") or BR.PITCH)
            n = int(sd["n"])
            while n > 0:
                d0_left = (s0 - a) - rl
                if left_shift + edge <= d0_left + 1e-9:
                    break
                s0 += p
                n -= 1
                dropped += 1
            while n > 0:
                d0_right = rr - ((s0 + (n - 1) * p) + a)
                if right_shift + edge <= d0_right + 1e-9:
                    break
                n -= 1
                dropped += 1
            sd["n"] = n
            sd["seed"]["s0_um"] = round(s0, 6)
            if n > 0:
                d0_left = (s0 - a) - rl
                d0_right = rr - ((s0 + (n - 1) * p) + a)
                margins.append(min(d0_left - left_shift,
                                   d0_right - right_shift) - edge)
        out.append(sd)
    return out, dropped, margins


# ---------------------------------------------------------------- 指纹
def _canon(obj):
    if isinstance(obj, dict):
        return {k: _canon(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_canon(v) for v in obj]
    if isinstance(obj, float):
        return round(obj, 6)
    return obj


def fingerprint(seeds, axes, edge_um) -> str:
    """seeds + axes + edge 的规范 sha256（十六进制，不带前缀）。"""
    payload = {
        "seeds": _canon(seeds),
        "axes": _canon(axes),
        "edge_um": round(float(edge_um), 6),
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 入口
def apply(anchor_seeds, spans, keepouts, size_slots, axes, edge_um):
    """锚点 seeds → (区间固定 seeds, plan 块)。

    ``anchor_seeds`` 来自现有 ``_resolve_bridges``（按锚点构造）；``spans`` /
    ``keepouts`` 用同一套锚点口径。总线种子整体替换，支节原样，臂座按紧端
    丢座。``axes`` v1 只支持一条 ``L_c`` 平移轴。
    """
    edge = float(edge_um)
    ax = next((a for a in axes if a.get("param") == "L_c"), None)
    if ax is None:
        raise ValueError("区间桥计划需要有 L_c 轴")
    hi = float(ax["hi_um"])
    lo = float(ax["lo_um"])
    anchor = float(ax["anchor_um"])

    bus_ids = {s["segment"] for s in spans if (s.get("primitive") or s.get("kind")) == "bus"}
    new_bus = _bus_seeds(spans, keepouts, size_slots, hi, edge)
    rest = [s for s in anchor_seeds if s.get("segment") not in bus_ids]
    stub_seeds = [s for s in rest if s.get("unit") is None]
    arm_in = [s for s in rest if s.get("unit") is not None]
    arm_out, dropped, margins = _arm_seeds(
        arm_in, spans, size_slots, hi, lo, anchor, edge)

    seeds = list(new_bus) + stub_seeds + arm_out
    seats = {
        "bus": sum(int(s.get("n") or 0) for s in new_bus),
        "stub": sum(int(s.get("n") or 0) for s in stub_seeds),
        "arm": sum(int(s.get("n") or 0) for s in arm_out),
        "dropped": dropped,
    }
    seats["total"] = seats["bus"] + seats["stub"] + seats["arm"]
    plan = {
        "schema": spec.BRIDGE_PLAN_SCHEMA,
        "kind": "bridge_range",
        "edge_um": round(edge, 6),
        "axes": axes,
        "seats": seats,
        "arm_margin_um": round(min(margins), 6) if margins else None,
        "outside": "reexport",
        "fingerprint": "sha256:" + fingerprint(seeds, axes, edge),
    }
    return seeds, plan
