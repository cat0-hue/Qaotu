# -*- coding: utf-8 -*-
"""地面 1.5 µm 倒角目标的离线核对工具（只读，不改实现、不连 AEDT）。

2026-11-24 笔记本 AEDT 2023.1 实跑：66 个地面倒角里 16 个失败
（10 个被脚本以"只有圆弧采样点"跳过，6 个 PK_ERROR_cant_blend_vertex），
而 Qaotu 测试全绿。原因是旧测试只数 ``fillet_targets`` 的个数，从不核对：
  ① 每个目标是否落在**渲染出来的地面**的真顶点上、能否倒 1.5 µm；
  ② 渲染器按坐标选中的顶点 **id** 是否就是那个顶点。

本模块提供：
  * ``rendered_ground(data)``：按 build_hfss 的做法（--arc 时弧段按真圆弧，
    否则按 rings；地 = 矩形 − 负片 − 全部金属，再并回金属/总线）重建 C_chip 地面；
  * ``true_corners`` / ``resolve_targets``：把每个目标落到真顶点
    （切线方向突变 > ``CORNER_TURN_DEG``，圆弧采样点不算），给出内角、
    倒角切长与两侧到下一真顶点的直/弧段长度；
  * ``FakeHfss``：模拟 PyAEDT 0.26.x + AEDT 2023.1 的顶点接口——
    ``obj.vertices`` 相对 ``obj.vertex_positions`` **倒序**；``fillet`` 只有落在
    可倒真顶点上才返回 True，倒完删旧顶点、生成新 id。
  * PF T 形接点 A/B（金属角）落点仍待用户决定：落在 A/B 的目标只标 pending，
    不断言要倒。
"""
from __future__ import annotations

import importlib.util
import json
import math
import os
import random
import re
import sys
from pathlib import Path

QSIM8 = Path(__file__).resolve().parents[1]
OUT = QSIM8 / "out"

FILLET_R_UM = 1.5
PICK_TOL_UM = 0.5          # 目标到真顶点的最大距离（坐标 4 位小数，远小于此）
CORNER_TURN_DEG = 10.0     # 切线方向突变超过此值才算真顶点；圆弧采样 ≤ 0.5°
EDGE_STUB_UM = 20.0       # 假 sheet：真顶点两侧相邻（不可倒）顶点离真顶点的弧长上限
ARC_STEP_DEG = 0.5         # 离线重建时圆弧的采样步长（只用于离线几何）
# 可倒内角范围（地面一侧）：太接近 180° 是直线/相切点；太尖是退化细条
BLEND_INTERIOR_DEG = ((10.0, 170.0), (190.0, 350.0))

DEFAULT_JSONS = ("u10_nb_bridges.json", "u10_nb.json")


# ---------------------------------------------------------------------------
# 输入
# ---------------------------------------------------------------------------

def delivered_jsons() -> list[Path]:
    """旧路径交付的绝对坐标 JSON（已退役，归档在 archive/old-path/）。可用 QSIM8_FILLET_JSON 覆盖。"""
    env = os.environ.get("QSIM8_FILLET_JSON")
    if env:
        return [Path(p) for p in env.split(os.pathsep) if p]
    archive = Path(__file__).resolve().parents[2] / "archive" / "old-path"
    cands = [OUT / n for n in DEFAULT_JSONS] + [archive / n for n in DEFAULT_JSONS]
    return [p for p in cands if p.is_file()]


def load_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _um(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    m = re.fullmatch(r"\s*([-+0-9.eE]+)\s*(um|µm|mm|nm)?\s*", str(v))
    if not m:
        raise ValueError(f"无法解析长度 {v!r}")
    x = float(m.group(1))
    return x * {"mm": 1e3, "nm": 1e-3}.get(m.group(2) or "um", 1.0)


def pf_dims() -> dict:
    """PF 尺寸取自 spec（与导出同源），只用于识别 A/B 与 4n 计数。"""
    sys.path.insert(0, str(QSIM8.parents[1]))
    from Qaotu.src import spec  # noqa: E402
    o = spec.PF_OPTS
    return dict(w=_um(o["w"]), w_stub=_um(o["w_stub"]), gap_bus=_um(o["gap_bus"]),
                gap_stub=_um(o["gap_stub"]), n_stubs=int(o["n_stubs"]))


def n_units(data: dict) -> int:
    names = {o["name"] for o in data["objects"]}
    return sum(1 for n in names if re.fullmatch(r"trace_u\d+_res", n))


def expected_fillet_count(data: dict) -> int:
    """5N + 4n：每单元 短接端 2 + Cbit C/D 2 + 23° 尖角 1；每根支节 末端 2 + 基部 C/D 2。"""
    return 5 * n_units(data) + 4 * pf_dims()["n_stubs"]


def ground_targets(data: dict, chip: str = "C_chip") -> list[list[float]]:
    return list(data["chips"][chip].get("fillet_targets") or [])


# ---------------------------------------------------------------------------
# 渲染几何（与 build_hfss --arc 同源）
# ---------------------------------------------------------------------------

def _sweep(sg) -> float:
    d = sg["a1"] - sg["a0"]
    if sg["ccw"]:
        while d <= 0:
            d += 2 * math.pi
    else:
        while d >= 0:
            d -= 2 * math.pi
    return d


def ring_from_segments(segs) -> list[tuple[float, float]]:
    step = math.radians(ARC_STEP_DEG)
    pts: list[tuple[float, float]] = []
    for sg in segs:
        if sg["type"] == "line":
            if not pts:
                pts.append(tuple(sg["p0"]))
            pts.append(tuple(sg["p1"]))
        else:
            d = _sweep(sg)
            n = max(2, int(abs(d) / step) + 1)
            c, r = sg["c"], sg["r"]
            for k in range(0 if not pts else 1, n + 1):
                a = sg["a0"] + d * k / n
                pts.append((c[0] + r * math.cos(a), c[1] + r * math.sin(a)))
    return pts


def object_polygon(obj, arc: bool = True):
    from shapely.geometry import Polygon
    if arc and obj.get("segments"):
        return Polygon(ring_from_segments(obj["segments"])).buffer(0)
    return Polygon(obj["rings"][0], obj["rings"][1:]).buffer(0)


def rendered_ground(data: dict, chip: str = "C_chip", arc: bool = True):
    """build_hfss：ground 矩形 − (负片 + 本片全部金属)，再把 unite 金属与 bus_pf 并回。"""
    from shapely.geometry import box
    from shapely.ops import unary_union
    objs = [o for o in data["objects"] if o["chip"] == chip]
    subs = unary_union([object_polygon(o, arc) for o in objs if o["subtract"]])
    metals = [o for o in objs if not o["subtract"]]
    allm = unary_union([object_polygon(o, arc) for o in metals])
    g = box(*data["chips"][chip]["ground"]).difference(subs).difference(allm)
    back = [object_polygon(o, arc) for o in metals
            if o.get("unite_with") or o["name"] == "bus_pf"]
    return unary_union([g] + back)


def _rings(geom):
    from shapely.geometry.polygon import orient
    polys = list(getattr(geom, "geoms", [geom]))
    for p in polys:
        p = orient(p, 1.0)                     # 区域始终在行进方向左侧
        yield p.exterior
        for r in p.interiors:
            yield r


def true_corners(geom, turn_deg: float = CORNER_TURN_DEG) -> list[dict]:
    """地面边界上所有真顶点（切线突变）；附带两侧到下一真顶点的边界长度。"""
    out = []
    for ring in _rings(geom):
        raw = list(ring.coords)[:-1]
        P = [raw[0]]
        for p in raw[1:]:
            if math.dist(p, P[-1]) > 1e-4:
                P.append(p)
        n = len(P)
        if n < 3:
            continue
        turn = []
        for i in range(n):
            a, b, c = P[i - 1], P[i], P[(i + 1) % n]
            h1 = math.atan2(b[1] - a[1], b[0] - a[0])
            h2 = math.atan2(c[1] - b[1], c[0] - b[0])
            turn.append(math.degrees((h2 - h1 + math.pi) % (2 * math.pi) - math.pi))
        cum = [0.0]
        for i in range(n):
            cum.append(cum[-1] + math.dist(P[i], P[(i + 1) % n]))
        L = cum[-1]

        def at(s_, P=P, cum=cum, n=n, L=L):     # 默认参数绑定本圈，避免闭包晚绑定
            """沿边界弧长 s_ 处的点（真实走向，不是弦）。"""
            s_ %= L
            lo, hi = 0, n
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if cum[mid] <= s_:
                    lo = mid
                else:
                    hi = mid
            a, b = P[lo], P[(lo + 1) % n]
            seg = cum[lo + 1] - cum[lo]
            f = (s_ - cum[lo]) / seg if seg > 0 else 0.0
            return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)

        idx = [i for i in range(n) if abs(turn[i]) > turn_deg]
        for k, i in enumerate(idx):
            j, h = idx[(k + 1) % len(idx)], idx[k - 1]
            rp = ((cum[i] - cum[h]) % L) or L
            rn = ((cum[j] - cum[i]) % L) or L
            out.append(dict(
                p=P[i], turn=turn[i], interior=180.0 - turn[i],
                run_prev=rp, run_next=rn, prev=P[h], next=P[j],
                # 沿边界走出去 min(半段, EDGE_STUB_UM) 的点：模拟 AEDT 里与真顶点
                # 相邻的弧边端点/相切点（不可倒），且方向与真切线一致
                step_next=at(cum[i] + min(rn / 2, EDGE_STUB_UM)),
                step_prev=at(cum[i] - min(rp / 2, EDGE_STUB_UM)),
                # along(s)：从本真顶点沿边界走 s µm 的点（s<0 往回走）
                along=(lambda s_, _c=cum[i], _at=at: _at(_c + s_))))
    return out


def tangent_length(c: dict, r: float = FILLET_R_UM) -> float:
    """两条**直线**夹角处的切长 r·tan(φ/2)。只在两侧都是直边时成立；
    线-弧、弧-弧角用 ``fillet_tangents``（10 个 23° 尖角是线-弧，这里会给出 5.36，
    实际是 4.78 / 4.68）。只作初值与比较用。"""
    return r * math.tan(math.radians(abs(c["turn"])) / 2.0)


def fillet_tangents(c: dict, r: float = FILLET_R_UM, span_um: float | None = None,
                    n: int = 800) -> dict:
    """按真实边界（直线或圆弧）求半径 r 的倒角圆：圆心到两侧边界距离都等于 r。

    两侧边界取自重建地面（圆弧按 0.5° 采样，弦高 < 1e-3 µm），从真顶点沿边界
    各取 span_um。初值放在两切线夹角的平分线上（直-直时即精确解），再用牛顿法
    让到两侧折线的距离都等于 r。返回圆心、两侧切点，以及切点沿边界离真顶点的弧长
    s_prev / s_next 与直线距离 d_prev / d_next。
    """
    from shapely.geometry import LineString, Point
    t0 = tangent_length(c, r)
    span = span_um or max(4.0 * t0 + 5.0, 10.0)
    sp, sn = min(span, 0.98 * c["run_prev"]), min(span, 0.98 * c["run_next"])
    A = LineString([c["along"](-sp * k / n) for k in range(n + 1)])
    B = LineString([c["along"](sn * k / n) for k in range(n + 1)])
    p = c["p"]
    da = c["along"](-1e-3)
    db = c["along"](1e-3)
    ua = ((da[0] - p[0]) / 1e-3, (da[1] - p[1]) / 1e-3)
    ub = ((db[0] - p[0]) / 1e-3, (db[1] - p[1]) / 1e-3)
    na, nb = math.hypot(*ua), math.hypot(*ub)
    ua, ub = (ua[0] / na, ua[1] / na), (ub[0] / nb, ub[1] / nb)
    th = math.acos(max(-1.0, min(1.0, ua[0] * ub[0] + ua[1] * ub[1])))
    bx, by = ua[0] + ub[0], ua[1] + ub[1]
    bn = math.hypot(bx, by)
    k0 = r / math.sin(th / 2)
    x, y = p[0] + bx / bn * k0, p[1] + by / bn * k0

    def f(x_, y_):
        q = Point(x_, y_)
        return A.distance(q) - r, B.distance(q) - r

    for _ in range(60):
        f0 = f(x, y)
        if max(abs(f0[0]), abs(f0[1])) < 1e-10:
            break
        h = 1e-6
        fx, fy = f(x + h, y), f(x, y + h)
        j11, j12 = (fx[0] - f0[0]) / h, (fy[0] - f0[0]) / h
        j21, j22 = (fx[1] - f0[1]) / h, (fy[1] - f0[1]) / h
        det = j11 * j22 - j12 * j21
        if abs(det) < 1e-14:
            break
        x -= (f0[0] * j22 - f0[1] * j12) / det
        y -= (j11 * f0[1] - j21 * f0[0]) / det
    f0 = f(x, y)
    if max(abs(f0[0]), abs(f0[1])) > 1e-6:
        raise ArithmeticError(f"倒角圆不收敛：{p} 残差 {f0}")
    q = Point(x, y)
    sa, sb = A.project(q), B.project(q)
    pa, pb = A.interpolate(sa), B.interpolate(sb)
    return dict(center=(x, y), pts=((pa.x, pa.y), (pb.x, pb.y)), s_prev=sa, s_next=sb,
                d_prev=math.dist(p, (pa.x, pa.y)), d_next=math.dist(p, (pb.x, pb.y)))


def ab_points(data: dict) -> list[tuple[float, float]]:
    """PF T 形接点 A/B 金属角：由每对支节基部 C/D 目标反推支节轴线。"""
    pf = pf_dims()
    half_cd = pf["w_stub"] / 2 + pf["gap_stub"]
    y_cd = pf["w"] / 2 + pf["gap_bus"]
    tg = ground_targets(data)
    pts = []
    for a in tg:
        for b in tg:
            if (abs(abs(a[1]) - y_cd) < 0.05 and a[1] == b[1]
                    and abs((b[0] - a[0]) - 2 * half_cd) < 0.05):
                xc, s = 0.5 * (a[0] + b[0]), (1 if a[1] > 0 else -1)
                pts += [(xc - pf["w_stub"] / 2, s * pf["w"] / 2),
                        (xc + pf["w_stub"] / 2, s * pf["w"] / 2)]
    return pts


def is_ab_pending(t, abs_pts, tol: float = 1.0) -> bool:
    return any(math.dist(t, p) <= tol for p in abs_pts)


# ---------------------------------------------------------------------------
# 步骤 2 可选模式：PF A/B 在 AEDT 里按特征类倒 1.5 µm（用户 11-24 决定）
# 默认（include_ab=False）行为不变：旧 JSON 路径的 A/B 仍只标 pending。
# ---------------------------------------------------------------------------

def ab_corners(data: dict) -> list[dict]:
    """A/B 金属角及其朝向：p=角点，dx=沿总线背离支节轴的方向，sy=背离总线的方向。"""
    pf = pf_dims()
    out = []
    pts = ab_points(data)
    for k in range(0, len(pts) - 1, 2):
        a, b = pts[k], pts[k + 1]
        xc = 0.5 * (a[0] + b[0])
        for p in (a, b):
            out.append(dict(p=p, xc=xc, dx=(1.0 if p[0] > xc else -1.0),
                            sy=(1.0 if p[1] > 0 else -1.0), w_stub=pf["w_stub"]))
    return out


def sharpen_ab(geom, data: dict, r: float = FILLET_R_UM):
    """把旧 JSON 里导出端已预倒的 A/B（bus_pf 凹角上 r 的金属"腹板"）去掉，
    还原成步骤 2 网表应有的尖角真顶点。腹板在 [x, x+dx·r]×[y, y+sy·r] 小方框内，
    方框其余部分都是缝（无金属、无地），所以做差只去掉腹板。"""
    from shapely.geometry import box
    for c in ab_corners(data):
        (x, y), dx, sy = c["p"], c["dx"], c["sy"]
        geom = geom.difference(box(min(x, x + dx * r), min(y, y + sy * r),
                                   max(x, x + dx * r), max(y, y + sy * r)))
    return geom.simplify(1e-6)                 # 只去掉做差留下的共线/重合点


def expected_fillet_count_with_ab(data: dict) -> int:
    """步骤 2：5N + 4n（旧 66 类）+ A/B 角数（从几何数出，每根支节 T 结 2 个）。"""
    return expected_fillet_count(data) + len(ab_points(data))


def resolve_targets(data: dict, arc: bool = True, include_ab: bool = False) -> dict:
    """把每个目标落到渲染地面的真顶点上，并判断能否倒 1.5 µm。

    ``include_ab=True``（步骤 2 新渲染路径用）：地面几何里 A/B 还原为尖角
    （``sharpen_ab``），A/B 角作为普通目标参与解算与断言，不再标 pending。
    默认 ``False`` 与步骤 1 / 旧 JSON 路径完全一致。
    """
    G = rendered_ground(data, arc=arc)
    abp = ab_points(data)
    targets = list(ground_targets(data))
    if include_ab:
        G = sharpen_ab(G, data)
        targets = [t for t in targets if not is_ab_pending(t, abp)] + [list(p) for p in abp]
    corners = true_corners(G)
    rows, by_pos = [], {}
    for t in targets:
        if not include_ab and is_ab_pending(t, abp):
            rows.append(dict(target=t, status="pending_user_decision_AB"))
            continue
        near = [c for c in corners if math.dist(c["p"], t) <= PICK_TOL_UM]
        if not near:
            # 报告附近（2 µm）最接近的点，帮助定位"只剩圆弧采样点"
            rows.append(dict(target=t, status="no_true_vertex",
                             why=f"{PICK_TOL_UM} µm 内没有真顶点（切线突变 > {CORNER_TURN_DEG}°）"))
            continue
        c = min(near, key=lambda c: math.dist(c["p"], t))
        rows.append(dict(target=t, status="resolved", corner=c))
        by_pos[c["p"]] = c
    ft = {}
    for p_, c in by_pos.items():
        try:
            ft[p_] = fillet_tangents(c)
        except ArithmeticError as exc:
            ft[p_] = None
            for r in rows:
                if r.get("corner") is c:
                    r["status"], r["why"] = "not_blendable", str(exc)
    for r in rows:
        if r["status"] != "resolved":
            continue
        c = r["corner"]
        g = ft[c["p"]]
        why = []
        ia = c["interior"]
        if not any(lo <= ia <= hi for lo, hi in BLEND_INTERIOR_DEG):
            why.append(f"内角 {ia:.1f}° 不在可倒范围 {BLEND_INTERIOR_DEG}")
        # 每侧：本角切点弧长 + 相邻目标角在同一段上的切点弧长 ≤ 段长
        gp, gn = ft.get(c["prev"]), ft.get(c["next"])
        need_prev = g["s_prev"] + (gp["s_next"] if gp else 0.0)
        need_next = g["s_next"] + (gn["s_prev"] if gn else 0.0)
        if need_prev > c["run_prev"] + 1e-6:
            why.append(f"前侧边长 {c['run_prev']:.3f} µm < 需要 {need_prev:.3f} µm")
        if need_next > c["run_next"] + 1e-6:
            why.append(f"后侧边长 {c['run_next']:.3f} µm < 需要 {need_next:.3f} µm")
        r["tangent_um"] = min(g["d_prev"], g["d_next"])
        r["tangent_pts"] = g["pts"]
        r["fillet"] = g
        if why:
            r["status"] = "not_blendable"
            r["why"] = "；".join(why)
    return dict(rows=rows, ground=G, corners=corners, ab=abp, include_ab=include_ab)


def filleted_ground(res: dict, r: float = FILLET_R_UM, n_arc: int = 24):
    """按 resolve_targets 解出的倒角圆，在离线地面上真正倒角（参考几何，非实现）。

    区域内角 > 180°（凹角，如 A/B）补上"角 − 圆"的腹板；< 180°（凸角）减去它。
    角两侧沿真实边界（直线或圆弧）取到切点，所以线-弧尖角也是精确的。
    """
    from shapely.geometry import Point, Polygon
    G = res["ground"]
    for row in res["rows"]:
        g = row.get("fillet")
        if row["status"] != "resolved" or not g:
            continue
        c = row["corner"]
        path = ([c["along"](-g["s_prev"] * (1 - k / n_arc)) for k in range(n_arc)]
                + [c["p"]] + [c["along"](g["s_next"] * k / n_arc) for k in range(1, n_arc + 1)])
        web = Polygon(path).buffer(0).difference(Point(g["center"]).buffer(r, 256))
        web = web.buffer(1e-6)                 # 与原边界略交叠，避免发丝缝
        G = G.union(web) if c["interior"] > 180.0 else G.difference(web)
    # 圆弧侧按 0.5° 折线采样，做差会在切点处留下 < 1e-3 µm² 的碎屑；去掉
    from shapely.ops import unary_union
    G = unary_union([q for q in getattr(G, "geoms", [G]) if q.area > 1e-2])
    return G.simplify(1e-6)


def local_clearance_um(geom, centers, box_um: float = 12.0, step_um: float = 0.05,
                       reach_um: float = 8.0) -> tuple[float, tuple]:
    """目标角附近（±box_um）的最小缝宽：沿边界每 step_um 取点，沿外法线（指向缝）
    射线找下一处边界。平行缝给出精确缝宽，转角处只会偏大，不会漏掉变窄。"""
    from shapely.geometry import LineString, Point, box
    from shapely.ops import unary_union
    best, where = float("inf"), None
    for (cx, cy) in centers:
        win = box(cx - box_um, cy - box_um, cx + box_um, cy + box_um)
        loc = geom.intersection(win.buffer(reach_um))
        loc = unary_union([q for q in getattr(loc, "geoms", [loc])
                           if q.geom_type in ("Polygon", "MultiPolygon")])
        if loc.is_empty:
            continue
        bnd = loc.boundary
        for ring in _rings(loc):
            co = list(ring.coords)
            for a, b in zip(co, co[1:]):
                L = math.dist(a, b)
                if L < 1e-3:
                    continue
                tx, ty = (b[0] - a[0]) / L, (b[1] - a[1]) / L
                nx, ny = ty, -tx                      # 区域在左侧 → 右手法线指向缝
                for k in range(max(1, int(L / step_um))):
                    f = (k + 0.5) / max(1, int(L / step_um))
                    p = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
                    if not win.contains(Point(p)):
                        continue
                    ray = LineString([(p[0] + nx * 1e-4, p[1] + ny * 1e-4),
                                      (p[0] + nx * reach_um, p[1] + ny * reach_um)])
                    hit = ray.intersection(bnd)
                    if hit.is_empty:
                        continue
                    pts = [hit] if hit.geom_type == "Point" else [
                        q for q in getattr(hit, "geoms", []) if q.geom_type == "Point"]
                    for q in pts:
                        d = math.dist(p, (q.x, q.y))
                        if not (1e-3 < d < best):
                            continue
                        mid = Point(0.5 * (p[0] + q.x), 0.5 * (p[1] + q.y))
                        if loc.contains(mid):          # 射线穿的是金属/地，不是缝
                            continue
                        best, where = d, p
    return best, where


# ---------------------------------------------------------------------------
# 渲染器（build_hfss）载入 + AEDT 顶点接口模拟
# ---------------------------------------------------------------------------

def load_renderer():
    """载入 out/build_hfss.py；QSIM8_BUILD_HFSS 可指向别的版本（用于对照旧版）。"""
    path = Path(os.environ.get("QSIM8_BUILD_HFSS") or (OUT / "build_hfss.py"))
    name = "Qaotu_build_hfss_fillet_" + str(abs(hash(str(path.resolve()))))
    if name in sys.modules:
        return sys.modules[name]
    spec_ = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec_)
    sys.path.insert(0, str(path.parent))
    spec_.loader.exec_module(mod)
    sys.modules[name] = mod
    return mod


class FakeVertex:
    def __init__(self, obj, vid):
        self._obj, self.id = obj, vid

    @property
    def position(self):                         # 与 PyAEDT 相同：按 id 查自己的坐标
        p = self._obj._pos.get(self.id)
        return None if p is None else [p[0], p[1], 0.0]


class FakeEdge:
    def __init__(self, obj, a, b):
        self.vertices = [FakeVertex(obj, a), FakeVertex(obj, b)]


class FakeSheet:
    """一张已 unite 的地面 sheet 的顶点/边/倒角接口。

    * ``vertices``：GetVertexIDsFromObject 顺序**倒序**（PyAEDT 0.26.x，AEDT>2022.2）；
    * ``vertex_positions``：不倒序；
    * ``fillet(vertices=[id])``：该 id 是可倒的目标真顶点才成功；成功后删旧
      id、在两侧切点生成两个新 id（与 Parasolid 一致：旧 id 失效）。
    """

    ID_MODES = ("stable", "renumber_fresh", "permute")

    def __init__(self, rings, blendable: set, reverse_ids: bool = True,
                 id_mode: str = "stable", with_primitives: bool = False):
        self._rings: list[list[int]] = []       # 每圈一个有序 id 环
        self._pos = {}
        self._next = 1000
        for ring_pts in rings:
            ids = []
            for p in ring_pts:
                vid = self._new_id()
                self._pos[vid] = tuple(p)
                ids.append(vid)
            self._rings.append(ids)
        self._blendable = {self._id_at(p) for p in blendable}
        self.reverse_ids = reverse_ids
        assert id_mode in self.ID_MODES, id_mode
        self.id_mode = id_mode
        self.fillet_calls: list[tuple[int, tuple, bool]] = []
        if with_primitives:
            self._primitives = _FakePrimitives(self)

    def _new_id(self):
        self._next += 1
        return self._next

    def _id_at(self, p):
        for vid, q in self._pos.items():
            if math.dist(q, p) < 1e-9:
                return vid
        raise KeyError(p)

    def _all_ids(self):
        return [i for r in self._rings for i in r]

    @property
    def vertices(self):
        ids = self._all_ids()
        if self.reverse_ids:
            ids = ids[::-1]
        return [FakeVertex(self, i) for i in ids]

    @property
    def vertex_positions(self):
        return [[*self._pos[i], 0.0] for i in self._all_ids()]

    @property
    def edges(self):
        out = []
        for r in self._rings:
            n = len(r)
            out += [FakeEdge(self, r[i], r[(i + 1) % n]) for i in range(n)]
        return out

    def fillet(self, vertices=None, radius=None, **_):
        (vid,) = list(vertices or [None])
        p = self._pos.get(vid)
        ok = vid in self._blendable
        self.fillet_calls.append((vid, p, ok))
        if not ok:
            return False
        ring = next(r for r in self._rings if vid in r)
        k = ring.index(vid)
        a = self._pos[ring[k - 1]]
        b = self._pos[ring[(k + 1) % len(ring)]]
        new = []
        for q in (a, b):
            L = math.dist(p, q) or 1.0
            s = min(0.25, 0.5 * L) / L
            nid = self._new_id()
            self._pos[nid] = (p[0] + (q[0] - p[0]) * s, p[1] + (q[1] - p[1]) * s)
            new.append(nid)
        ring[k:k + 1] = new
        del self._pos[vid]
        self._blendable.discard(vid)
        self._renumber()
        return True

    def _renumber(self):
        """倒角后 id 的变化方式（AEDT 未写明，三种都要扛住）：
        stable 其余 id 不变；renumber_fresh 全部换成新 id；
        permute 同一批 id 重新分给别的顶点（最坏情况）。"""
        if self.id_mode == "stable":
            return
        old = self._all_ids()
        if self.id_mode == "renumber_fresh":
            new = [self._new_id() for _ in old]
        else:
            new = old[:]
            random.Random(len(self.fillet_calls)).shuffle(new)
        m = dict(zip(old, new))
        self._pos = {m[i]: self._pos[i] for i in old}
        self._blendable = {m[i] for i in self._blendable if i in m}
        self._rings = [[m[i] for i in r] for r in self._rings]


class _FakeEditor:
    def __init__(self, sheet):
        self._s = sheet

    def GetVertexPosition(self, vid):            # AEDT oeditor：返回字符串坐标
        p = self._s._pos.get(vid)
        if p is None:
            raise RuntimeError(f"no vertex {vid}")
        return [repr(p[0]), repr(p[1]), "0"]


class _FakePrimitives:
    def __init__(self, sheet):
        self.oeditor = _FakeEditor(sheet)


class FakeModeler(dict):
    pass


class FakeHfss:
    def __init__(self, sheets: dict):
        self.modeler = FakeModeler(sheets)


def fake_ground_sheet(data: dict, reverse_ids: bool = True, arc: bool = True,
                      id_mode: str = "stable", with_primitives: bool = False,
                      decoy_um: float | None = None):
    """用离线重建的地面造一张假 sheet。

    顶点 = 所有真顶点 + 每个真顶点两侧沿边界走出 min(半段, 20 µm) 的点
    （模拟 AEDT 弧边端点/相切点那类"不可倒"的顶点，相邻边方向与真切线一致）。
    可倒集合 = 离线核对为 resolved 的目标顶点。

    ``decoy_um``：在每个目标真顶点的一条**直边**上、距真顶点 decoy_um 处插一个
    共线（≈180°）干扰顶点，并把目标挪到该直边上距真顶点 decoy_um+0.05 µm 处——
    干扰点比真顶点**更近**目标。返回的 res["rows"] 里 target 已相应挪动，
    r["decoy"] 记干扰点坐标（没有合适直边的目标不挪，r["decoy"]=None）。
    """
    res = resolve_targets(data, arc=arc)
    blend = {r["corner"]["p"] for r in res["rows"] if r["status"] == "resolved"}
    G = res["ground"]
    corners = true_corners(G)
    decoys = {}
    if decoy_um is not None:
        for r in res["rows"]:
            r["decoy"] = None
            if r["status"] != "resolved":
                continue
            c = r["corner"]
            for sgn, run, step in ((1, c["run_next"], c["step_next"]),
                                   (-1, c["run_prev"], c["step_prev"])):
                if run < 2 * (decoy_um + 0.05) + 3.0:
                    continue
                dp = c["along"](sgn * decoy_um)
                # 只用直边：真顶点、干扰点、相邻非可倒点三点共线
                ax, ay = dp[0] - c["p"][0], dp[1] - c["p"][1]
                bx, by = step[0] - c["p"][0], step[1] - c["p"][1]
                if abs(ax * by - ay * bx) / (math.hypot(ax, ay) * math.hypot(bx, by)) > 1e-6:
                    continue
                decoys[(c["p"], sgn)] = dp
                r["decoy"] = dp
                r["target"] = list(c["along"](sgn * (decoy_um + 0.05)))
                break
    rings = []
    for ring in _rings(G):
        coords = set(ring.coords)
        cs = [c for c in corners if c["p"] in coords]
        pts = []
        for k, c in enumerate(cs):
            if (c["p"], -1) in decoys:
                pts.append(decoys[(c["p"], -1)])
            pts.append(c["p"])
            if (c["p"], 1) in decoys:
                pts.append(decoys[(c["p"], 1)])
            pts.append(c["step_next"])
            nxt = cs[(k + 1) % len(cs)]
            if c["run_next"] > 2 * EDGE_STUB_UM + 1e-6:
                pts.append(nxt["step_prev"])
        if len(pts) >= 3:
            rings.append(pts)
    sheet = FakeSheet(rings, blend, reverse_ids=reverse_ids, id_mode=id_mode,
                      with_primitives=with_primitives)
    return sheet, res
