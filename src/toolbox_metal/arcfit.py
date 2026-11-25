# -*- coding: utf-8 -*-
"""arcfit.py —— 把多边形边界上的采样点拟合成「直线 + 圆弧」段。

为什么需要
----------
QM / matplotlib / GDS 三层都只有多边形（见 QM 渲染器的 ``quad_segs`` 与 gdstk），
所以圆角在我们的 JSON 里是 64 个采样点。只有 AEDT 内部有真正的解析圆弧边
（``CreatePolyline`` 的 ``SegmentType:="Arc"``）。
要把"64 个点"变成"1 条弧"，就得在这里做弧拟合。

输出格式
--------
::

    [{"type": "line", "p0": [x, y], "p1": [x, y]},
     {"type": "arc",  "c": [cx, cy], "r": 50.0, "a0": 0.0, "a1": 1.5708, "ccw": True},
     ...]

角度为弧度，``a0``→``a1`` 按 ``ccw`` 方向扫过（扫角 < 2π）。
"""

from __future__ import annotations

import math

import numpy as np

# 我们明确设计过这些半径的圆弧（µm）：
#   1.0 / 1.5 / 2.5   各处小倒角
#   50  谐振器中心线转弯半径；金属边 45/55（50 ∓ w/2）
#   缝的边 40/60（50 ∓ (w/2+g)）← 这条之前漏了，导致缝上的真弧全被拒
#   66  Q 盘半径    75/137 耦合器内外径    146 Moat
KNOWN_RADII = (1.0, 1.5, 2.5,
               30.0, 40.0, 50.0, 60.0, 70.0,      # 转弯半径 r 及其内外偏置（r ± w/2±g）
               45.0, 55.0, 66.0, 75.0, 137.0, 146.0)
RADIUS_TOL = 0.02          # 2%：真弧 66.00 与假弧 67.69(2.5%)/129 才分得开


def _is_known_radius(r: float) -> bool:
    """半径是否可信。

    * r ≤ 3 µm：小圆角（缝倒角 1/1.5/2.5 µm），snap 后半径会略偏，一律接受
    * 其余必须落在白名单里（允许 6% 误差）
    """
    if r <= 3.0:
        return True
    return any(abs(r - k) <= RADIUS_TOL * k for k in KNOWN_RADII)


TOL_UM = 0.05          # 点落在圆上的容差
MIN_ARC_PTS = 4        # 少于这么多点不值得拟合


def _circumcircle(p0, p1, p2):
    """三点外接圆，返回 (cx, cy, r)；共线返回 None。"""
    ax, ay = p0
    bx, by = p1
    cx_, cy_ = p2
    d = 2.0 * (ax * (by - cy_) + bx * (cy_ - ay) + cx_ * (ay - by))
    if abs(d) < 1e-12:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy_) + (bx * bx + by * by) * (cy_ - ay)
          + (cx_ * cx_ + cy_ * cy_) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx_ - bx) + (bx * bx + by * by) * (ax - cx_)
          + (cx_ * cx_ + cy_ * cy_) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    return (ux, uy, r)


def _ang(cx, cy, p):
    return math.atan2(p[1] - cy, p[0] - cx)


def _sweep(a0, a1, ccw):
    d = a1 - a0
    if ccw:
        while d <= 0:
            d += 2 * math.pi
    else:
        while d >= 0:
            d -= 2 * math.pi
    return d


def _fit_circle_ls(pts):
    """Kasa 最小二乘圆拟合，返回 (cx, cy, r) 与最大残差。"""
    A = np.array([[2 * p[0], 2 * p[1], 1.0] for p in pts], dtype=float)
    b = np.array([p[0] ** 2 + p[1] ** 2 for p in pts], dtype=float)
    try:
        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    except Exception:                                   # noqa: BLE001
        return None
    cx, cy, c = sol
    r = math.sqrt(max(c + cx * cx + cy * cy, 0.0))
    res = max(abs(math.hypot(p[0] - cx, p[1] - cy) - r) for p in pts)
    return (cx, cy, r, res)


def fit_ring(ring, tol=TOL_UM, max_r=200.0, min_pts=MIN_ARC_PTS):
    """把闭合环拟合成 line/arc 段（最小二乘圆 + 迭代延伸）。

    关键点：QM 的边界是**多边形偏置**，不是精确圆，三点定圆会漂 0.5 µm、
    把同一段弧切成好几段。这里改成：
      1. 用 3 个点做种子
      2. 逐步延伸，用已有点做最小二乘拟合，最大残差 ≤ tol 才继续
      3. 残差超标就定稿，从该点开新段
    """
    P = [tuple(map(float, p)) for p in ring]
    n = len(P)
    segs = []
    i = 0
    while i < n - 1:
        fit = None
        if i + min_pts - 1 < n:
            seed = _fit_circle_ls(P[i:i + 3])
            if seed and 1e-6 < seed[2] <= max_r:
                j = i + 3
                max_run = 400          # 单段最多 400 点
                while j < n and j - i < max_run:
                    cand = _fit_circle_ls(P[i:j + 1])
                    if cand is None or cand[2] > max_r or cand[3] > tol:
                        break
                    j += 1
                if j - i >= min_pts:
                    cx, cy, r, _res = _fit_circle_ls(P[i:j])
                    angs = [_ang(cx, cy, P[k]) for k in range(i, j)]
                    diffs = [math.atan2(math.sin(angs[k + 1] - angs[k]),
                                        math.cos(angs[k + 1] - angs[k]))
                             for k in range(len(angs) - 1)]
                    ok_dir = all(d > 0 for d in diffs) or all(d < 0 for d in diffs)
                    ok_step = all(abs(d) < 0.3 for d in diffs)
                    if ok_dir and ok_step:
                        # 反过拟合：扫角 < 10° 或弧高 < 0.3 µm 的"弧"其实就是直线，
                        # 硬拟合会把本该直的边画成浅弯（Cbit 手臂就出现过这个问题）。
                        _sweep = abs(sum(diffs))
                        _chord = math.hypot(P[j - 1][0] - P[i][0],
                                            P[j - 1][1] - P[i][1])
                        _sag = (r - math.sqrt(max(r * r - (_chord / 2) ** 2, 0.0))
                                if _chord < 2 * r else r)
                        # 大半径(>5 µm)的弧必须扫过 ≥25°：短直段落在任意大圆上
                        # 都在容差内（弧高只有零点几微米），否则会把直边误判成圆盘边。
                        # 小半径(r≤5)是 1.5/2.5 µm 倒角：直线段拟合到这种圆上
                        # 中点偏差 >0.8 µm，残差检测必然拒绝，所以不需要扫角门槛
                        # （否则内角 175° 的倒角只扫 5°，会被误拒）。
                        # 判定准则只看**是否共线**：真实弯曲的弧高 ≥ 0.1 µm，
                        # 而一段直线的弧高≈0，必然被拒。不再用半径白名单/扫角门槛。
                        if _sag >= 0.1:
                            fit = (j, dict(type="arc", c=[cx, cy], r=r,
                                           a0=angs[0], a1=angs[-1], ccw=diffs[0] > 0))
        if fit:
            j, seg = fit
            segs.append(seg)
            i = j - 1
        else:
            segs.append(dict(type="line", p0=list(P[i]), p1=list(P[i + 1])))
            i += 1
    if segs and segs[-1].get("p1") != list(P[0]):
        segs.append(dict(type="line", p0=list(P[-1]), p1=list(P[0])))
    return segs


def rebuild(segs, arc_pts=8):
    """按段重建点表（弧按 arc_pts 采样），用于验证面积/形状。"""
    pts = []
    for s in segs:
        if s["type"] == "line":
            if not pts:
                pts.append(s["p0"])
            pts.append(s["p1"])
        else:
            cx, cy = s["c"]
            r = s["r"]
            a0, a1, ccw = s["a0"], s["a1"], s["ccw"]
            d = _sweep(a0, a1, ccw)
            for k in range(arc_pts + 1):
                a = a0 + d * k / arc_pts
                p = [cx + r * math.cos(a), cy + r * math.sin(a)]
                if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1e-9:
                    pts.append(p)
    return pts


def summarize(ring):
    segs = fit_ring(ring)
    n_arc = sum(1 for s in segs if s["type"] == "arc")
    n_line = len(segs) - n_arc
    return segs, len(ring), n_line, n_arc


if __name__ == "__main__":
    import json
    from pathlib import Path

    from shapely.geometry import Polygon

    p = Path(r"D:\quibte_aotu\py\json_relay\flipunit_geometry.json")
    d = json.loads(p.read_text(encoding="utf-8"))
    print(f"{'object':<18}{'顶点':>6}{'直线':>6}{'弧':>5}{'重构面积差':>12}")
    for o in d["objects"]:
        if o["subtract"]:
            continue
        ring = o["rings"][0][:-1]
        segs, npts, nl, na = summarize(ring)
        if na == 0:
            continue
        got = Polygon(rebuild(segs, 32) + [rebuild(segs, 32)[0]])
        ref = Polygon(ring)
        print(f"{o['name']:<18}{npts:>6}{nl:>6}{na:>5}{got.area - ref.area:>12.4f}")

def aedt_segments(segs):
    """把 {line|arc} 段转成 AEDT 的写法：弧给 start/mid/end 三个**实际点**。

    AEDT 的 ``create_polyline(segment_type="Arc")`` 吃 3 个点（起点/中点/终点），
    不是圆心+半径+角度。这一步转错就会画出完全不同的弧（Q 盘变菱形就是这么来的）。
    """
    out = []
    for s in segs:
        if s["type"] == "line":
            out.append(dict(type="line", start=list(s["p0"]), end=list(s["p1"])))
            continue
        cx, cy = s["c"]
        r, a0, a1, ccw = s["r"], s["a0"], s["a1"], s["ccw"]
        d = _sweep(a0, a1, ccw)
        am = a0 + 0.5 * d
        out.append(dict(
            type="arc",
            start=[cx + r * math.cos(a0), cy + r * math.sin(a0)],
            mid=[cx + r * math.cos(am), cy + r * math.sin(am)],
            end=[cx + r * math.cos(a1), cy + r * math.sin(a1)],
        ))
    return out


def verify(ring, segs, samples=16, tol_um=0.05):
    """验证拟合是否忠实：重建多边形，给出面积偏差(%) 与最大顶点偏差(µm)。

    返回 ``(area_pct, max_dev_um, ok)``。只有 ok 才允许把 segments 交给 AEDT。
    """
    from shapely.geometry import Polygon

    def _pts(ss):
        pts = []
        for s in ss:
            if s["type"] == "line":
                if not pts:
                    pts.append(list(s["start"]))
                pts.append(list(s["end"]))
            else:
                cx, cy = s.get("c", [None, None])
                if cx is None:          # aedt_segments 形式：用 3 点插值
                    p0, pm, p1 = s["start"], s["mid"], s["end"]
                else:
                    r, a0, a1, ccw = s["r"], s["a0"], s["a1"], s["ccw"]
                    d = _sweep(a0, a1, ccw)
                    p0 = [cx + r * math.cos(a0), cy + r * math.sin(a0)]
                    p1 = [cx + r * math.cos(a1), cy + r * math.sin(a1)]
                    am = a0 + 0.5 * d
                    pm = [cx + r * math.cos(am), cy + r * math.sin(am)]
                pts += _arc_from_three(p0, pm, p1, samples)
        return pts

    try:
        pg0 = Polygon(ring).buffer(0)
        pg1 = Polygon(_pts(segs)).buffer(0)
        if pg0.is_empty or pg1.is_empty:
            return (999.0, 999.0, False)
        area_pct = abs(pg1.area - pg0.area) / max(pg0.area, 1e-12) * 100
        dev = pg0.exterior.hausdorff_distance(pg1.exterior) if pg1.geom_type == "Polygon" \
            else 999.0
        # symdiff 面积比更稳：形状错位时它会明显变大
        sym = pg0.symmetric_difference(pg1).area / max(pg0.area, 1e-12) * 100
        ok = (area_pct < 0.05) and (sym < 0.1) and (dev < tol_um * 4)
        return (area_pct, dev, ok)
    except Exception:                                   # noqa: BLE001
        return (999.0, 999.0, False)


def _arc_from_three(p0, pm, p1, n):
    """三点定弧并采样 n 段（方向：p0→pm→p1）。"""
    c = _circumcircle(p0, pm, p1)
    if c is None:
        return [list(p0), list(p1)]
    cx, cy, r = c
    a0, am, a1 = _ang(cx, cy, p0), _ang(cx, cy, pm), _ang(cx, cy, p1)
    ccw = _sweep(a0, am, True) < math.pi       # pm 在 a0 的逆时针半程内 → 逆时针
    d = _sweep(a0, a1, ccw)
    return [[cx + r * math.cos(a0 + d * k / n), cy + r * math.sin(a0 + d * k / n)]
            for k in range(n + 1)]

def fit_and_check(ring, tol=TOL_UM, area_pct=0.35, dev_um=1.5):
    """拟合 → 转 AEDT 3 点弧 → 验证。只有验证通过才返回 segments。

    返回 ``(segments | None, info)``，info 含点数/段数/弧数/面积偏差/最大偏差。
    """
    segs = fit_ring(ring, tol=tol)
    ae = aedt_segments(segs)
    area, dev, _ok = verify(ring, ae)
    ok = (area <= area_pct) and (dev <= dev_um)
    info = dict(pts=len(ring), segs=len(segs),
                arcs=sum(1 for x in segs if x["type"] == "arc"),
                area=area, dev=dev, ok=ok)
    if not ok:
        return None, info
    # 注意：**验证**用三点格式（aedt_segments，对绕向安全），
    #        **写进 JSON** 用原始格式（p0/p1 + c/r/a0/a1），因为建模端按它建弧。
    return segs, info
