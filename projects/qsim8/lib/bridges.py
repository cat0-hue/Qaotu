# -*- coding: utf-8 -*-
"""bridges.py —— 空气桥佈局（纯几何，不碰 AEDT / QM）。

照搬参考实现 ``hfss_purcell_bridge_param.py`` 的规则：

* ``SIZES`` 工艺表：每座桥 = 1 张顶板（sheet）+ 2 个桥墩（box）
* 两条工艺约束（``size_of``）：
    1. ``sg = s/2 − (w + 2·gap)/2 ≥ 2.0 µm``  桥墩内侧离缝外沿
    2. ``m  = b/2 − (s/2 + c) ≥ 4.0 µm``      桥墩外沿离顶板边
* 分段布置（``bridge_list``）：总线被两个接点切成三段，支节沿水平段，
  段内**居中等距**，间距自适应落在 150–250 µm（名义 200）

单位：µm。
"""

from __future__ import annotations

import math

# 工艺表（µm）：a 顶板沿走线, b 顶板跨向, c 桥墩跨向, d 桥墩沿走线, s 桥墩内沿净跨
SIZES = {
    "16": dict(a=25.0, b=52.0, c=17.0, d=14.0, s=16.0),
    "24": dict(a=23.0, b=62.0, c=15.0, d=15.0, s=24.0),
    "36": dict(a=33.0, b=92.0, c=25.0, d=24.0, s=36.0),
}

AB_H = 2.47          # 桥面高度
PITCH = 200.0
GAP_MIN, GAP_MAX = 150.0, 250.0
MIN_SG = 2.0
MIN_EDGE = 4.0

# 间距策略：
#   True  —— 每段严格 PITCH（200 µm），剩余量平均分到两端；
#   False —— 按段长均分（s = L/n，会出现 199.04 这类值）
FIXED_PITCH = True
MIN_END = 15.0       # 固定间距时两端至少留的余量（≥ 桥面半宽）


def pick_size(slot: float) -> str:
    """按 CPW 总宽 slot = w + 2·gap 选桥型。"""
    need = slot + 2 * MIN_SG
    for key in ("16", "24", "36"):
        if SIZES[key]["s"] >= need - 1e-9:
            return key
    raise ValueError(f"槽宽 {slot:.1f} µm 没有标准桥")


def size_of(key: str, w: float, g: float) -> dict:
    """取工艺尺寸，并按两条规则收紧 s。"""
    z = dict(SIZES[key])
    s_max = z["b"] - 2 * z["c"] - 2 * MIN_EDGE
    if z["s"] > s_max:
        z["s"] = s_max
    sg = z["s"] / 2 - (w + 2 * g) / 2
    if sg < MIN_SG - 1e-9:
        raise ValueError(f"size {key} 在 slot {w + 2 * g:.1f} 下 sg={sg:.1f} < {MIN_SG}")
    z["sg"] = sg
    z["m_x"] = z["a"] / 2 - z["d"] / 2
    z["m_y"] = z["b"] / 2 - (z["s"] / 2 + z["c"])
    return z


def spread(x0: float, x1: float) -> tuple[list[float], float]:
    """在 [x0, x1] 内排桥。

    ``FIXED_PITCH=True``（默认）：间距严格等于 ``PITCH``，桥数取最接近
    ``L/PITCH`` 的整数，剩余量平均分到两端。``False``：旧的 ``s=L/n`` 均分。
    """
    L = abs(x1 - x0)
    if L <= 0:
        return [], 0.0
    sign = 1.0 if x1 >= x0 else -1.0

    if FIXED_PITCH:
        # A.3：尽量填满（ceil），两端平均分；不足 MIN_END 才退回一座
        n = max(1, int(math.ceil(L / PITCH)))
        while n > 1 and L - (n - 1) * PITCH < 2 * MIN_END:
            n -= 1
        span = (n - 1) * PITCH
        start = x0 + sign * 0.5 * (L - span)
        return [start + sign * k * PITCH for k in range(n)], PITCH

    n = max(1, int(round(L / PITCH)))
    s = L / n
    while s > GAP_MAX and n < 100000:
        n += 1
        s = L / n
    while s < GAP_MIN and n > 1:
        n -= 1
        s = L / n
    return [x0 + sign * (s / 2 + k * s) for k in range(n)], s


def bridge_layout(*, L_bus, L_ext, L_stub, d, R, w, gap_bus,
                  w_stub, gap_stub, n_stubs=2, stub_offset=0.0,
                  heights=None, y_shift=0.0) -> list[dict]:
    """返回每座桥的字典列表（含分段标签，便于整段复制）。

    段：
      ``feed_L`` / ``feed_M`` / ``feed_R`` —— 总线被两个接点切成三段（沿 x，
      桥跨向为 y，中心 y=0）
      ``stub{k}`` —— 支节的水平段（沿 x，中心 y=+d 或 −d，视朝向）
    """
    h = AB_H if heights is None else heights
    key_bus = pick_size(w + 2 * gap_bus)
    key_stub = pick_size(w_stub + 2 * gap_stub)
    z_bus = size_of(key_bus, w, gap_bus)
    z_stub = size_of(key_stub, w_stub, gap_stub)

    xj1, xj2 = -0.5 * L_bus, +0.5 * L_bus
    xl, xr = xj1 - L_ext, xj2 + L_ext
    out = []

    # ---- 总线三段 ----
    for tag, a, b in (("feed_L", xl, xj1), ("feed_M", xj1, xj2), ("feed_R", xj2, xr)):
        xs, s = spread(a, b)
        for i, xc in enumerate(xs):
            out.append(dict(name=f"AB_{tag}_{i}", segment=tag, tag=tag,
                            xc=xc, yc=y_shift, key=key_bus, h=h,
                            a=z_bus["a"], b=z_bus["b"], c=z_bus["c"],
                            d=z_bus["d"], s=z_bus["s"], sg=z_bus["sg"],
                            orient="x"))
        if xs:
            out[-1]["pitch"] = s

    # ---- 支节水平段 ----
    s_ctr = L_stub - (d - min(R, d)) - 0.5 * 3.141592653589793 * min(R, d)
    for k in range(1, int(n_stubs) + 1):
        left = k in (1, 3)
        # 下排（k=3,4）相对上排向外错开 stub_offset
        _off = stub_offset if k in (3, 4) else 0.0
        xj = (xj1 - _off) if left else (xj2 + _off)
        side = -1 if left else +1
        yc = +(d) if k in (1, 2) else -(d)          # 上排 / 下排
        x0 = xj + side * (min(R, d))
        x1 = xj + side * (min(R, d) + s_ctr)
        xs, s = spread(x0, x1)
        for i, xc in enumerate(xs):
            out.append(dict(name=f"AB_stub{k}_{i}", segment=f"stub{k}",
                            tag=f"stub{k}", xc=xc, yc=yc, key=key_stub, h=h,
                            a=z_stub["a"], b=z_stub["b"], c=z_stub["c"],
                            d=z_stub["d"], s=z_stub["s"], sg=z_stub["sg"],
                            orient="x"))
        if xs:
            out[-1]["pitch"] = s
    return out


def summarize(bridges: list[dict]) -> list[tuple[str, int, float, str]]:
    """按段汇总：(段名, 数量, 间距, 桥型)。"""
    segs: dict[str, list[dict]] = {}
    for b in bridges:
        segs.setdefault(b["segment"], []).append(b)
    rows = []
    for seg, items in segs.items():
        xs = sorted(b["xc"] for b in items)
        pitch = (xs[1] - xs[0]) if len(xs) > 1 else 0.0
        rows.append((seg, len(items), pitch, items[0]["key"]))
    return rows

def resonator_bridges(trace_ring, w, gap, end_clear=35.0, key=None, h=None,
                      keepout=None, margin=60.0):
    """沿谐振器的**长直段**布桥（180° 弯头不布）。

    做法：从 trace 多边形里找成对的水平长边（上下沿相距 ≈ w），
    取其中心线 y，再沿 x 等距排点（两端各留 end_clear）。

    ``end_clear=35``：刚好让固定 200 间距在最短的谐振器直段上放下 3 座；
    40 会让 u8/u9 的奇数排掉到 2 座，10 以下会多出第 4 座。
    """
    h = AB_H if h is None else h
    key = key or pick_size(w + 2 * gap)
    z = size_of(key, w, gap)
    P = [(round(float(x), 4), round(float(y), 4)) for x, y in trace_ring]
    n = len(P)
    horiz = []
    for i in range(n):
        x0, y0 = P[i]
        x1, y1 = P[(i + 1) % n]
        if abs(y1 - y0) < 0.05 and abs(x1 - x0) >= 150.0:
            horiz.append((min(x0, x1), max(x0, x1), y0))
    # 配成上/下沿（y 相差 ≈ w，x 范围几乎相同）
    used = [False] * len(horiz)
    runs = []
    for i, (a0, a1, ya) in enumerate(horiz):
        if used[i]:
            continue
        for j in range(i + 1, len(horiz)):
            if used[j]:
                continue
            b0, b1, yb = horiz[j]
            if abs(abs(yb - ya) - w) < 0.2 and abs(a0 - b0) < 0.5 and abs(a1 - b1) < 0.5:
                used[i] = used[j] = True
                runs.append((a0, a1, 0.5 * (ya + yb)))
                break
    # keepout = (x0, x1, y0, y1)：耦合段及其余量，里面的桥全部剔除
    def _blocked(xc, yc):
        if not keepout:
            return False
        kx0, kx1, ky0, ky1 = keepout
        return (kx0 - margin <= xc <= kx1 + margin
                and ky0 - margin <= yc <= ky1 + margin)

    out = []
    prev_xs = None
    for k, (a0, a1, yc) in enumerate(runs):
        lo, hi = a0 + end_clear, a1 - end_clear
        if hi - lo < 60:
            continue
        if k % 2 == 1 and prev_xs:
            # 穿插：本排落在上一排相邻两座的正中间，保证上下两臂错开。
            # 数量允许比上一排少 1 座（例如上一排 3 座 → 本排 2 座）。
            xs = [0.5 * (a + b) for a, b in zip(prev_xs, prev_xs[1:])]
            xs = [x for x in xs if lo - 1e-9 <= x <= hi + 1e-9]
            sp = PITCH
            # 本排更长（末端延伸）时，按 PITCH 继续向后补
            if xs:
                x = xs[-1]
                while x + PITCH <= hi + 1e-9:
                    x += PITCH
                    xs.append(x)
            if not xs:                  # 两排范围完全不重叠时退回常规排布
                xs, sp = spread(lo, hi)
                xs = [x + 0.5 * sp for x in xs
                      if lo - 1e-9 <= x + 0.5 * sp <= hi + 1e-9]
        else:
            xs, sp = spread(lo, hi)
        prev_xs = list(xs)
        for i, xc in enumerate(xs):
            if _blocked(xc, yc):        # 耦合段禁布
                continue
            out.append(dict(name=f"AB_res_run{k}_{i}", segment=f"res_run{k}",
                            tag=f"res_run{k}", xc=xc, yc=yc, key=key, h=h,
                            a=z["a"], b=z["b"], c=z["c"], d=z["d"], s=z["s"],
                            sg=z["sg"], orient="x"))
        if xs:
            out[-1]["pitch"] = sp
    return out
