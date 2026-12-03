# -*- coding: utf-8 -*-
"""网表倒角角点精度（离线，只读）：联机 A 遍 10 个 Cbit C/D 下角（y=−275）切点超 0.05 µm 的离线复现。

被测几何：网表 → build_hfss.construct_sheets + sheet_global_rings 拼出的 C 片地面
（地面矩形 − 负片 − 全部金属，再并回与 ground_C_chip 同组的金属，同 fillet_check.rendered_ground）。
线+弧构造的 sheet（谐振腔、PF）在 AEDT 里按真弧画（--arc），离线按弦高 1e-4 µm 采样逼近真弧；
Cbit 等 local_contours 的 sheet 本身就是折线，AEDT 里画的也是这条折线，采样不引入额外误差。
采样噪声实测（1e-3 → 1e-4 µm 弦高）：角点 ≤0.001 µm、切点 ≤0.004 µm；默认 0.1 µm 弦高会让
23° 尖角偏 0.12 µm（所以不用默认值）。

基准（geom_equiv 同一个冻结、过来源守卫的旧路径 JSON）：
  * 角点位置（门限 CORNER_TOL_UM = 0.02 µm）：
      - Cbit C/D（20 个）：独立构造——QM Cbit 组件（assemble.CBIT_OPTS）在原点造一颗，负片外轮廓按
        网表 hygiene 同一规则（<0.1 µm 伪边合并、≥3 µm 真实直边端点为锚点不删）合并后的真顶点，
        按该 Cbit 在被测网表里的放置变换。QM 原多边形在每个 C/D 处有两段 0.036 µm 伪边，合并后
        角点 = 颈部直边端点，离 fillet_targets 解析点（直线 ∩ 理想圆）0.0212 µm——这是 QM 圆离散化，
        不是误差，所以解析点不能直接当角点基准（否则 0.0212 就吃光 0.02 的预算）。旧 JSON 在这里也
        不能当基准：它的 simplify 在 10 个下角和 u0 上角留下的是伪边上的点（离锚点 0.036 µm）。
      - 其余 54 个：旧 JSON 拟合前 rings 上的真顶点（与拟合弧顶点、解析点都一致到 1e-3 µm 内，断言）。
      - fillet_targets 只用来认领角点（0.5 µm 内）和分类；报告另给"相对解析点"一列。
      - A/B 点由同一份 fillet_targets 与 spec.PF_OPTS 推出。
  * 切点（门限 TANGENT_TOL_UM = 0.05 µm）：Cbit C/D 用上面同一个 QM 构造算 1.5 µm 倒角圆的两切点；
    其余用旧 JSON 地面上的倒角圆切点（fc.fillet_tangents，A/B 按 sharpen_ab 还原尖角），并取同一文件
    里旧路径自己的拟合弧（objects[].segments，联机 _reference() 也用它）：拟合前 rings 是粗采样折线，
    与拟合弧相比切点自身就差 0.108 µm（23° 尖角，线-弧角）——比门限还大。拟合弧的已知产物只有
    Cbit 负片三处 9 µm 直边鼓包（KNOWN_DIFFS），离任何倒角目标 ≥50 µm（下面断言）。
    rings 切点与 rings 角点照样算出来，只作报告列（"旧 JSON 自身偏差"）。门限 TANGENT_TOL_UM = 0.05 µm。
"""
from __future__ import annotations

import json
import math
from functools import lru_cache

from Qaotu.src.tests import fillet_check as fc
from Qaotu.src.tests import geom_equiv as ge

CORNER_TOL_UM = 0.02
TANGENT_TOL_UM = 0.05
NETLIST_SAGITTA_UM = 1e-4
BULGE_MIN_DIST_UM = 20.0
TRUST_UM = 1e-3             # 旧 JSON rings 与拟合弧真顶点一致的判据
CLASSES = ("res_shorted_end_ground", "cbit_gap_CD_upper", "cbit_gap_CD_lower", "tip_23deg",
           "stub_tip_ground", "stub_base_gap_CD", "pf_metal_AB")


# ---------------------------------------------------------------- 几何

def renderer_md5(bh=None) -> str:
    bh = bh or fc.load_renderer()
    return ge.file_md5(bh.__file__)[:8]


def load_renderer_file(path):
    """按文件载入某个版本的 build_hfss（对照用；与 fc.load_renderer 同法，按 md5 区分模块名）。"""
    import importlib.util
    import sys
    from pathlib import Path
    path = Path(path)
    name = "Qaotu_build_hfss_cp_" + ge.file_md5(path)
    if name in sys.modules:
        return sys.modules[name]
    spec_ = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec_)
    sys.path.insert(0, str(fc.OUT))
    spec_.loader.exec_module(mod)
    sys.modules[name] = mod
    return mod


def netlist_ground(netlist: dict, sagitta_um: float = NETLIST_SAGITTA_UM, chip: str = "C_chip", bh=None):
    """**送进 AEDT 的几何**：construct_sheets → contour_rings（drop_needle_vertices +
    collapse_pseudo_edges，即 build_hfss 建折线前的卫生步骤）→ sheet_global_rings。"""
    from shapely.geometry import Polygon, box
    from shapely.ops import unary_union
    bh = bh or fc.load_renderer()
    sheets = [s for s in bh.construct_sheets(netlist) if s["chip"] == chip]
    ground = f"ground_{chip}"
    united = set()
    for g in (netlist.get("splice") or {}).get("merge_groups") or []:
        if ground in (g.get("members") or []):
            united |= set(g["members"])

    def poly(s):
        r = bh.sheet_global_rings(s, sagitta_um)
        return Polygon(r[0], r[1:]).buffer(0)
    etch = unary_union([poly(s) for s in sheets if s["subtract"]])
    metals = [s for s in sheets if not s["subtract"]]
    allm = unary_union([poly(s) for s in metals])
    back = unary_union([poly(s) for s in metals if s.get("member") in united])
    g = box(*netlist["chips"][chip]["ground_plan_um"]).difference(etch).difference(allm)
    return unary_union([g, back]).simplify(1e-6)


def _solve(geom, points):
    """每个期望角点：几何上 PICK_TOL 内最近的真顶点 + 1.5 µm 倒角圆两切点。"""
    cs = fc.true_corners(geom)
    out = {}
    for p in points:
        near = [c for c in cs if math.dist(c["p"], p) <= fc.PICK_TOL_UM]
        if not near:
            out[p] = None
            continue
        c = min(near, key=lambda c: math.dist(c["p"], p))
        try:
            f = fc.fillet_tangents(c)
            out[p] = (tuple(c["p"]), tuple(map(tuple, f["pts"])))
        except ArithmeticError:
            out[p] = (tuple(c["p"]), None)
    return out


def _tdev(a_pts, b_pts) -> float:
    """两组切点的偏差：a 的每个切点到 b 最近切点的距离取最大。"""
    return max(min(math.dist(a, b) for b in b_pts) for a in a_pts)


# ---------------------------------------------------------------- 基准（u10，旧路径 JSON）

def classify(p, abp) -> str:
    x, y = p
    if any(math.dist(p, a) < 1e-6 for a in abp):
        return "pf_metal_AB"
    if abs(abs(y) - 87.0) < 1e-3 or abs(abs(y) - 113.0) < 1e-3:
        return "stub_tip_ground"
    if abs(abs(y) - 10.0) < 1e-3 and any(abs(x - a[0]) < 5.0 for a in abp):
        return "stub_base_gap_CD"
    if abs(y + 10.0) < 1e-3:
        return "tip_23deg"
    if abs(y + 20.0) < 1e-3 or abs(y + 25.0) < 1e-3:
        return "res_shorted_end_ground"
    if abs(y + 255.0) < 1e-3:
        return "cbit_gap_CD_upper"
    if abs(y + 275.0) < 1e-3:
        return "cbit_gap_CD_lower"
    return "unclassified"


@lru_cache(None)
def _reference_rows_cached(ref_key: str) -> tuple:
    ref = ge.reference()
    abp = [tuple(a) for a in fc.ab_points(ref)]
    targets = [tuple(t) for t in fc.ground_targets(ref) if not fc.is_ab_pending(t, abp)] + abp
    fitted = _solve(fc.sharpen_ab(fc.rendered_ground(ref, arc=True), ref), targets)
    rings = _solve(fc.sharpen_ab(fc.rendered_ground(ref, arc=False), ref), targets)
    rows = []
    for t in targets:
        f, r = fitted[t], rings[t]
        assert f and f[1], f"基准（拟合弧）在 {t} 解不出倒角"
        assert r, f"基准（rings）在 {t} 没有真顶点"
        rows.append(dict(cls=classify(t, abp), p=t, ref_tangents=f[1],
                         rings_corner=r[0], fitted_corner=f[0],
                         ref_fitted_corner_dev=math.dist(f[0], t),
                         ref_rings_corner_dev=math.dist(r[0], t),
                         ref_rings_vs_fitted_tangent=(_tdev(r[1], f[1]) if r[1] else None)))
    for d in rows:
        if d["cls"].startswith("cbit_gap_CD"):
            d["expected_corner"], d["expected_from"] = None, "待按实例放置填（QM Cbit 构造）"
        else:
            assert math.dist(d["rings_corner"], d["fitted_corner"]) <= TRUST_UM, \
                f"{d['cls']} {d['p']}：旧 JSON rings 与拟合弧角点不一致"
            d["expected_corner"], d["expected_from"] = d["rings_corner"], "旧 JSON rings"
    return tuple(rows)


def reference_rows() -> list[dict]:
    """u10 期望角点（74，Cbit C/D 的期望角点/切点尚未填，见 apply_cbit_reference）。"""
    rows = [dict(r) for r in _reference_rows_cached(str(ge.ref_json_path()))]
    for r in rows:
        for sp in ge.BULGE["spots"]:
            assert math.dist(r["p"], sp["xy"]) >= BULGE_MIN_DIST_UM, \
                f"倒角目标 {r['p']} 离 arcfit 鼓包 {sp['id']} 不足 {BULGE_MIN_DIST_UM} µm，拟合弧不能作切点基准"
    return rows


# ---------------------------------------------------------------- Cbit C/D：QM 组件独立构造

HYG_THRESHOLD_UM = 0.1      # 与网表 hygiene（preboolean_collapse）同一规则：<0.1 µm 是伪边
HYG_KEEP_UM = 3.0           # ≥3 µm 的边是真实直边，其端点是锚点、不删
CD_SANITY_UM = 0.03         # 构造出的角点离解析目标应在 QM 圆离散误差（0.0212）量级内


def collapse_pseudo_edges(ring, thr: float = HYG_THRESHOLD_UM, keep: float = HYG_KEEP_UM):
    """伪边合并（独立实现，只用于基准）：两侧都是伪边的点先删；一侧伪边、另一侧 <keep 的弧离散点再删；
    一侧伪边、另一侧 ≥keep 的点是真实直边端点（锚点），保留。"""
    P = [tuple(p) for p in ring]
    if P[0] == P[-1]:
        P = P[:-1]
    changed = True
    while changed and len(P) > 3:
        changed = False
        n = len(P)
        L = [math.dist(P[k], P[(k + 1) % n]) for k in range(n)]        # L[k] = 边 k→k+1
        for both in (True, False):
            for k in range(n):
                a, b = L[k - 1], L[k]
                short_a, short_b = a < thr, b < thr
                if both and short_a and short_b:
                    hit = k
                elif not both and (short_a != short_b) and max(a, b) < keep:
                    hit = k
                else:
                    continue
                del P[hit]
                changed = True
                break
            if changed:
                break
    return P


@lru_cache(None)
def cbit_local_cd() -> dict:
    """在原点、0° 用 QM Cbit 组件（assemble.CBIT_OPTS）造一颗 Cbit，取负片外轮廓，按伪边规则合并，
    求两个 C/D 地面角及其 1.5 µm 倒角切点（局部坐标，µm）。与网表 / 旧 JSON 都无关。
    QM 原多边形在每个 C/D 处有两段 0.036 µm 伪边；合并后角点 = 颈部直边（15.78 µm）端点，
    在直边线上、离解析点（直线 ∩ 理想圆）0.0212 µm。"""
    import contextlib
    import io
    from shapely import affinity
    from shapely.geometry import Polygon, box
    from Qaotu.src.designs import assemble
    from qiskit_metal import designs
    from Qaotu.src.qlibrary.cbit import Cbit
    with contextlib.redirect_stdout(io.StringIO()):
        d = designs.DesignPlanar()
        d.overwrite_enabled = True
        cb = Cbit(d, "cd_ref", options=dict(assemble.CBIT_OPTS, pos_x="0mm", pos_y="0mm", orientation="0"))
    p = cb.parse_options()
    r, g = float(p.r_pad) * 1e3, float(p.gap) * 1e3
    hg = 0.5 * float(p.feed_width) * 1e3 + g
    yg = -math.sqrt((r + g) ** 2 - hg * hg)
    geo = {bool(row["subtract"]): affinity.scale(row["geometry"], 1e3, 1e3, origin=(0, 0))
           for _, row in cb.qgeometry_table("poly").iterrows()}
    raw = [tuple(p) for p in list(geo[True].exterior.coords)[:-1]]
    etch = Polygon(collapse_pseudo_edges(raw))
    ground = box(-3 * r, -3 * r, 3 * r, 3 * r).difference(etch).union(geo[False])  # pad 并地（cbit_pad_ground）
    cs = fc.true_corners(ground)
    out = {}
    for sx in (-1, 1):
        q = (sx * hg, yg)
        c = min(cs, key=lambda c: math.dist(c["p"], q))
        f = fc.fillet_tangents(c)
        out[sx] = dict(corner=tuple(c["p"]), tangents=tuple(map(tuple, f["pts"])), analytic=q,
                       raw_near=tuple(v for v in raw if math.dist(v, c["p"]) <= 2 * HYG_THRESHOLD_UM))
    return out


def _xf(frame, q):
    ang, ox, oy = frame
    a = math.radians(ang)
    return (ox + q[0] * math.cos(a) - q[1] * math.sin(a), oy + q[0] * math.sin(a) + q[1] * math.cos(a))


def apply_cbit_reference(rows: list[dict], candidate: dict) -> list[dict]:
    """Cbit C/D 行：期望角点 / 切点 = QM 局部构造按候选网表里该 Cbit 的放置（pos、orientation）变换。
    放置不是被测对象；构造结果必须落在旧 JSON 解析目标 CD_SANITY_UM 内（核放置与配对）。"""
    loc = cbit_local_cd()
    cbits = [i for i in candidate["instances"] if i.get("kind") == "cbit"]
    out = []
    for d in rows:
        if not d["cls"].startswith("cbit_gap_CD"):
            out.append(d)
            continue
        inst = min(cbits, key=lambda i: math.dist((float(i["pos_x_um"]), float(i["pos_y_um"])), d["p"]))
        fr = (float(inst.get("orientation_deg", 0.0)), float(inst["pos_x_um"]), float(inst["pos_y_um"]))
        sx = min(loc, key=lambda k: math.dist(_xf(fr, loc[k]["corner"]), d["p"]))
        e = _xf(fr, loc[sx]["corner"])
        assert math.dist(e, d["p"]) <= CD_SANITY_UM, \
            f"{inst['name']} C/D 构造角 {e} 离解析目标 {d['p']} 超过 {CD_SANITY_UM} µm（放置/配对不对）"
        out.append(dict(d, expected_corner=e, owner=inst["name"],
                        analytic_qm=_xf(fr, loc[sx]["analytic"]),
                        old_fitted_tangents=d["ref_tangents"],
                        ref_tangents=tuple(_xf(fr, q) for q in loc[sx]["tangents"]),
                        expected_from="QM Cbit 构造 + 伪边合并"))
    return out


def expected_rows_u10(u10: dict) -> list[dict]:
    return apply_cbit_reference(reference_rows(), u10)


# ---------------------------------------------------------------- 小样 / 换组件：把 u10 基准按实例平移

_KEY_SKIP = ("name", "pos_x_um", "object_name")
_STUB_SKIP = ("id", "xj_um")


def _ikey(inst):
    return json.dumps({k: v for k, v in inst.items() if k not in _KEY_SKIP}, sort_keys=True)


def _skey(seg):
    return json.dumps({k: v for k, v in seg.items() if k not in _STUB_SKIP}, sort_keys=True)


def _stubs(netlist):
    pf = next(i for i in netlist["instances"] if i.get("kind") == "purcell_filter")
    return pf, [s for s in pf.get("segments") or [] if s.get("role") == "stub"]


def _owner(row, u10: dict):
    """u10 基准角点归属：腔类 → 最近的同类实例（按 pos_x）；PF 类 → 同侧最近的支节（根部 xj 或末端）。"""
    x, y = row["p"]
    if row["cls"] in ("res_shorted_end_ground", "tip_23deg"):
        kind = "meander_hanger"
    elif row["cls"].startswith("cbit_gap_CD"):
        kind = "cbit"
    else:
        pf, stubs = _stubs(u10)
        sy = 1 if y > 0 else -1
        cand = [s for s in stubs if s.get("sy") == sy]
        s = min(cand, key=lambda s: min(abs(x - s["xj_um"]),
                                        abs(x - (s["xj_um"] + s["side"] * s["length_um"]))))
        return ("stub", s, float(pf["pos_x_um"]) + float(s["xj_um"]))
    insts = [i for i in u10["instances"] if i.get("kind") == kind and i.get("chip") == "C_chip"]
    i = min(insts, key=lambda i: abs(x - float(i["pos_x_um"])))
    return ("inst", i, float(i["pos_x_um"]))


def _same_pf_frame(candidate, u10):
    a, b = _stubs(candidate)[0], _stubs(u10)[0]
    for k in ("orientation_deg", "pos_y_um"):
        assert float(a.get(k, 0.0) or 0.0) == float(b.get(k, 0.0) or 0.0), \
            f"PF {k} 与 u10 不同（{a.get(k)} vs {b.get(k)}）：平移映射不适用"


def mapped_reference_rows(candidate: dict, u10: dict) -> tuple[list[dict], list[str]]:
    """候选网表（小样 / 换组件）的期望角点：u10 基准里**参数完全相同**的实例 / 支节上的角点，
    按放置平移（只差 pos_x；朝向 orientation_deg 与 pos_y 属于参数键，必须相同才算匹配）。返回 (rows, 没有对应 u10 基准的实例/支节说明)。

    选择理由：这些设计与 u10 同一份 spec，同参数的组件几何只差放置；平移后的基准仍来自旧路径 JSON，
    不取候选网表自己的几何。放置（pos_x / xj）取自两份网表——u10 网表的放置已由 geom_equiv 与旧 JSON
    逐座 / 对称差核对，并由下面"同一参数的各单元局部偏移一致"再核一次。"""
    _same_pf_frame(candidate, u10)
    rows = reference_rows()
    owned = {}
    for r in rows:
        typ, obj, x0 = _owner(r, u10)
        key = ("stub", _skey(obj)) if typ == "stub" else ("inst", obj["kind"], _ikey(obj))
        owned.setdefault(key, {}).setdefault(obj.get("name") or obj.get("id"), []).append(
            dict(r, local=(r["p"][0] - x0, r["p"][1])))
    # 同参数的不同 u10 单元：局部偏移必须一致（核放置）
    for key, by_owner in owned.items():
        locs = [sorted((d["cls"], round(d["local"][0], 3), round(d["local"][1], 3)) for d in v)
                for v in by_owner.values()]
        assert all(l == locs[0] for l in locs), f"同参数实例局部角点不一致：{list(by_owner)}"
    out, missing = [], []

    def emit(key, x_new, label):
        tmpl = owned.get(key)
        if not tmpl:
            missing.append(label)
            return
        for d in next(iter(tmpl.values())):
            dx = x_new + d["local"][0] - d["p"][0]
            sh = (lambda q, dx=dx: None if q is None else (q[0] + dx, q[1]))
            out.append(dict(d, p=sh(d["p"]), expected_corner=sh(d["expected_corner"]),
                            rings_corner=sh(d["rings_corner"]), fitted_corner=sh(d["fitted_corner"]),
                            ref_tangents=tuple(sh(q) for q in d["ref_tangents"]), owner=label))
    for i in candidate["instances"]:
        if i.get("chip") == "C_chip" and i.get("kind") in ("meander_hanger", "cbit"):
            emit(("inst", i["kind"], _ikey(i)), float(i["pos_x_um"]), i["name"])
    pf, stubs = _stubs(candidate)
    for s in stubs:
        emit(("stub", _skey(s)), float(pf["pos_x_um"]) + float(s["xj_um"]), f"pf.{s['id']}")
    return apply_cbit_reference(out, candidate), missing


# ---------------------------------------------------------------- 评估 / 断言

def evaluate(geom, rows: list[dict]) -> list[dict]:
    got = _solve(geom, [r["p"] for r in rows])
    res = []
    for r in rows:
        g = got[r["p"]]
        d = dict(r)
        if g is None:
            d.update(found=False, corner_dev=None, tangent_dev=None)
        else:
            d.update(found=True, corner=g[0], corner_dev=math.dist(g[0], r["expected_corner"]),
                     corner_vs_target=math.dist(g[0], r["p"]),
                     tangent_dev=(_tdev(g[1], r["ref_tangents"]) if g[1] else None))
        res.append(d)
    return res


def problems(res: list[dict]) -> list[str]:
    out = []
    for d in res:
        tag = f"{d['cls']} {tuple(round(v, 4) for v in d['p'])}"
        if not d["found"]:
            out.append(f"{tag}: {fc.PICK_TOL_UM} µm 内没有真顶点")
        elif d["tangent_dev"] is None:
            out.append(f"{tag}: 解不出 1.5 µm 倒角圆")
        else:
            if d["corner_dev"] > CORNER_TOL_UM:
                out.append(f"{tag}: 角点偏 {d['corner_dev']:.4f} µm > {CORNER_TOL_UM}"
                           f"（网表角 {tuple(round(v, 5) for v in d['corner'])}，期望 "
                           f"{tuple(round(v, 5) for v in d['expected_corner'])}）")
            if d["tangent_dev"] > TANGENT_TOL_UM:
                out.append(f"{tag}: 切点偏 {d['tangent_dev']:.4f} µm > {TANGENT_TOL_UM}")
    return out


def by_class(res: list[dict]) -> dict:
    """每类：数量、最差角点偏差（及位置）、最差切点偏差、旧 JSON 自身偏差（rings 角点 / 拟合弧角点 /
    rings 相对拟合弧的切点差）。"""
    rep = {}
    for c in sorted({d["cls"] for d in res}, key=lambda c: CLASSES.index(c) if c in CLASSES else 99):
        v = [d for d in res if d["cls"] == c]
        ok = [d for d in v if d["found"] and d["tangent_dev"] is not None]
        wc = max(ok, key=lambda d: d["corner_dev"], default=None)
        wt = max(ok, key=lambda d: d["tangent_dev"], default=None)
        rep[c] = dict(
            n=len(v), missing=len(v) - len(ok),
            worst_corner=(round(wc["corner_dev"], 4), wc["p"]) if wc else None,
            worst_tangent=(round(wt["tangent_dev"], 4), wt["p"]) if wt else None,
            n_bad=sum(1 for d in v if not d["found"] or d["tangent_dev"] is None
                      or d["corner_dev"] > CORNER_TOL_UM or d["tangent_dev"] > TANGENT_TOL_UM),
            worst_vs_target=max((d["corner_vs_target"] for d in ok), default=None),
            old_rings_vs_expected=max(math.dist(d["rings_corner"], d["expected_corner"]) for d in v),
            old_rings_corner=max((d["ref_rings_corner_dev"] or 0.0) for d in v),
            old_fitted_corner=max(d["ref_fitted_corner_dev"] for d in v),
            old_rings_vs_fitted_tangent=max((d["ref_rings_vs_fitted_tangent"] or 0.0) for d in v),
            old_fitted_tangent_vs_ref=max(_tdev(d.get("old_fitted_tangents") or d["ref_tangents"],
                                                d["ref_tangents"]) for d in v))
    return rep


def format_report(res: list[dict]) -> str:
    lines = []
    for c, r in by_class(res).items():
        wvt = r["worst_vs_target"]
        lines.append(f"{c:24s} n={r['n']:2d} 超限={r['n_bad']:2d} 最差角点={r['worst_corner']} "
                     f"最差切点={r['worst_tangent']} 相对解析点≤{(wvt if wvt is not None else float('nan')):.4f}"
                     f" | 旧JSON自身: rings角点相对期望 {r['old_rings_vs_expected']:.4f}、相对解析点 "
                     f"{r['old_rings_corner']:.4f}；拟合弧角点相对解析点 {r['old_fitted_corner']:.4f}；"
                     f"rings↔拟合弧切点 {r['old_rings_vs_fitted_tangent']:.4f}；"
                     f"拟合弧切点相对切点基准 {r['old_fitted_tangent_vs_ref']:.4f}")
    return "\n".join(lines)


def assert_corner_precision(geom, rows: list[dict], label: str):
    res = evaluate(geom, rows)
    probs = problems(res)
    if probs:
        worst = sorted(probs, key=lambda m: m)[:6]
        raise AssertionError(
            f"{label}：{len(probs)} 处倒角角点 / 切点超出预算（角点 ≤{CORNER_TOL_UM}、切点 ≤{TANGENT_TOL_UM} µm）\n"
            + format_report(res) + "\n最差：\n  - " + "\n  - ".join(worst))
    return res


def sampling_noise(netlist: dict, rows: list[dict]) -> tuple[float, float]:
    """网表弧采样噪声：弦高 1e-3 与 1e-4 µm 两次结果的最大差（角点、切点）。"""
    a = evaluate(netlist_ground(netlist, 1e-3), rows)
    b = evaluate(netlist_ground(netlist, NETLIST_SAGITTA_UM), rows)
    dc = max(abs(x["corner_dev"] - y["corner_dev"]) for x, y in zip(a, b) if x["found"] and y["found"])
    dt = max(abs(x["tangent_dev"] - y["tangent_dev"]) for x, y in zip(a, b)
             if x["tangent_dev"] is not None and y["tangent_dev"] is not None)
    return dc, dt


# ---------------------------------------------------------------- 卫生步骤不得删真实直边端点

def _anchors(ring, keep: float):
    P = [tuple(map(float, p)) for p in ring]
    if len(P) > 1 and P[0] == P[-1]:
        P = P[:-1]
    n = len(P)
    out = {}
    for k in range(n):
        a, b = math.dist(P[k - 1], P[k]), math.dist(P[k], P[(k + 1) % n])
        if max(a, b) >= keep:
            out[P[k]] = max(a, b)
    return out


def hygiene_anchor_problems(netlist: dict, bh=None) -> tuple[list[str], int, int]:
    """所有 local_contours 的 sheet（两片芯片）：卫生步骤（build_hfss.contour_rings，与建折线前同一调用）
    之后，原始轮廓里每个"相邻直边 ≥ keep_min_edge_um"的顶点（真实直边端点 / 弧与直边切点）必须原样还在。
    返回 (问题, 检查的环数, 检查的锚点数)。"""
    bh = bh or fc.load_renderer()
    hyg = netlist.get("hygiene") or {}
    keep = float(hyg.get("keep_min_edge_um", HYG_KEEP_UM))
    probs, n_rings, n_anchor = [], 0, 0
    for inst in netlist.get("instances") or []:
        for row in inst.get("local_contours") or []:
            try:
                after = bh.contour_rings(row, hyg)
            except Exception as exc:  # noqa: BLE001
                probs.append(f"{inst['name']}.{row['row']}: 卫生步骤抛错 {type(exc).__name__}: {exc}")
                continue
            for li, lr in enumerate(row.get("local_rings") or []):
                rings = [lr["exterior"]] + list(lr.get("holes") or lr.get("interiors") or [])
                for ri, ring in enumerate(rings):
                    n_rings += 1
                    kept = [tuple(map(float, p)) for p in after[li][ri]]
                    anc = _anchors(ring, keep)
                    n_anchor += len(anc)
                    for v, L in anc.items():
                        if not any(math.dist(v, q) <= 1e-9 for q in kept):
                            probs.append(f"{inst['name']}.{row['row']} 环{li}.{ri}: 删掉了直边端点 "
                                         f"{tuple(round(c, 6) for c in v)}（相邻直边 {L:.3f} µm ≥ {keep}）")
    return probs, n_rings, n_anchor


def naive_collapse(rings, threshold_um, keep_min_edge_um):
    """自检用变异体：顺序扫描、短边一律删后一个端点（不认锚点）——bd3ec9b3 那类行为。"""
    out = []
    for ring in rings:
        P = [tuple(map(float, p)) for p in ring]
        closed = len(P) > 1 and P[0] == P[-1]
        if closed:
            P = P[:-1]
        kept = [P[0]]
        for p in P[1:]:
            if math.dist(kept[-1], p) >= threshold_um:
                kept.append(p)
        if closed:
            kept.append(kept[0])
        out.append(kept)
    return out


def cbit_raw_contour_problems(netlist: dict) -> list[str]:
    """卫生前（网表文件本身）：每颗 Cbit 负片原始轮廓在 C/D 处含 QM 构造的原始顶点（锚点 + 两段
    0.036 µm 伪边的点），≤1e-4 µm。证明偏差不在网表文件里。非门禁。"""
    loc = cbit_local_cd()
    want = [v for sx in loc for v in loc[sx]["raw_near"]]
    probs = []
    for inst in netlist.get("instances") or []:
        if inst.get("kind") != "cbit":
            continue
        row = next((r for r in inst.get("local_contours") or [] if r.get("subtract")), None)
        if row is None:
            probs.append(f"{inst['name']}: 没有负片轮廓")
            continue
        pts = [tuple(map(float, p)) for lr in row["local_rings"] for p in lr["exterior"]]
        miss = [v for v in want if not any(math.dist(v, q) <= 1e-4 for q in pts)]
        if miss:
            probs.append(f"{inst['name']}: 原始轮廓缺 QM 顶点 {[tuple(round(c, 6) for c in v) for v in miss]}")
    return probs



# ---------------------------------------------------------------- 第 5 轮（Ex 复核建议，独立于锚点规则）

QM_CIRCLE_DISCRETIZATION_UM = 0.0212   # 锚点（颈部直边端点）离解析点的距离：QM 圆离散化
ANALYTIC_CD_TOL_UM = QM_CIRCLE_DISCRETIZATION_UM + 0.005
INVARIANCE_STARTS = 40
INVARIANCE_TOL_UM = 2e-3


def analytic_cd_problems(res: list[dict]) -> tuple[list[str], dict]:
    """独立门禁（不用锚点规则构造的基准）：每个卫生后 Cbit C/D 真顶点离 fillet_targets 解析点
    （冻结 JSON 的 chips.C_chip.fillet_targets；小样/换组件按同参数实例平移）≤ 0.0212 + 0.005 µm。
    同时核对：该解析点与 QM 选项直接算的"颈部直线 ∩ 理想圆"按候选放置变换一致到 1e-3 µm。
    返回 (问题, 每类最差 (偏差, 目标))。"""
    probs, worst = [], {}
    for d in res:
        if not d["cls"].startswith("cbit_gap_CD"):
            continue
        tag = f"{d['cls']} {tuple(round(v, 4) for v in d['p'])}"
        if "analytic_qm" in d and math.dist(d["analytic_qm"], d["p"]) > TRUST_UM:
            probs.append(f"{tag}: fillet_targets 点与 QM 解析点差 {math.dist(d['analytic_qm'], d['p']):.4f} µm")
        if not d["found"]:
            probs.append(f"{tag}: {fc.PICK_TOL_UM} µm 内没有真顶点")
            continue
        v = d["corner_vs_target"]
        if v > worst.get(d["cls"], (-1.0,))[0]:
            worst[d["cls"]] = (v, d["p"])
        if v > ANALYTIC_CD_TOL_UM:
            probs.append(f"{tag}: 卫生后角点 {tuple(round(c, 5) for c in d['corner'])} 离解析点 {v:.4f} µm "
                         f"> {QM_CIRCLE_DISCRETIZATION_UM} + 0.005")
    return probs, {k: (round(v, 4), p) for k, (v, p) in worst.items()}


def _open(ring):
    P = [tuple(map(float, p)) for p in ring]
    return P[:-1] if len(P) > 1 and P[0] == P[-1] else P


def _variants(P, n_starts=None):
    """(反向?, 起点, 环)：n_starts=None → 每个点都当一次起点。"""
    n = len(P)
    starts = range(n) if n_starts is None else sorted({(k * n) // n_starts for k in range(n_starts)})
    for rev in (False, True):
        Q = P[::-1] if rev else P
        for s in starts:
            yield rev, s, Q[s:] + Q[:s]


def hygiene_one_ring(bh, ring, thr=HYG_THRESHOLD_UM, keep=HYG_KEEP_UM):
    """单个闭环走一遍渲染器卫生步骤（contour_rings = drop_needle + collapse_pseudo_edges）。"""
    R = _open(ring)
    row = {"row": "synthetic", "local_rings": [{"exterior": R + [R[0]]}]}
    return _open(bh.contour_rings(row, {"threshold_um": thr, "keep_min_edge_um": keep})[0][0])


def ring_hausdorff(A, B) -> float:
    """两条闭合折线的 Hausdorff（顶点到对方折线，双向）；共有顶点距离为 0，只算非共有顶点。"""
    from shapely.geometry import LinearRing, Point
    sa, sb = set(A), set(B)
    la, lb = LinearRing(A), LinearRing(B)
    h = 0.0
    for p in sa - sb:
        h = max(h, lb.distance(Point(p)))
    for p in sb - sa:
        h = max(h, la.distance(Point(p)))
    return h


def start_invariance(netlist: dict, bh=None, n_starts: int = INVARIANCE_STARTS) -> list[dict]:
    """每颗 Cbit 的负片（subtract 行）每个环：40 个起点 × 正反两向，各自整行走 bh.contour_rings，
    结果两两 Hausdorff 的最大值。返回每环一条 dict(inst, ring, n, runs, raises, uniq, worst)。"""
    bh = bh or fc.load_renderer()
    hyg = netlist.get("hygiene") or {}
    out = []
    for inst in netlist.get("instances") or []:
        if inst.get("kind") != "cbit":
            continue
        row = next(r for r in inst.get("local_contours") or [] if r.get("subtract"))
        for li, lr in enumerate(row["local_rings"]):
            hk = "holes" if "holes" in lr else "interiors"
            rings = [lr["exterior"]] + list(lr.get(hk) or [])
            for ri, ring in enumerate(rings):
                P = _open(ring)
                outs, errs, runs = {}, [], 0
                for rev, s, R in _variants(P, n_starts):
                    runs += 1
                    new = list(rings)
                    new[ri] = [list(p) for p in R + [R[0]]]
                    nlr = dict(lr, exterior=new[0], **({hk: new[1:]} if len(new) > 1 else {}))
                    nrow = dict(row, local_rings=[nlr if k == li else x for k, x in enumerate(row["local_rings"])])
                    try:
                        got = _open(bh.contour_rings(nrow, hyg)[li][ri])
                    except ValueError as exc:
                        errs.append(f"rev={rev} start={s}: {exc}")
                        continue
                    outs.setdefault(frozenset(got), got)
                u = list(outs.values())
                worst = max((ring_hausdorff(u[i], u[j]) for i in range(len(u)) for j in range(i + 1, len(u))),
                            default=0.0)
                out.append(dict(inst=inst["name"], ring=f"{row['row']}.{li}.{ri}", n=len(P),
                                runs=runs,
                                raises=errs, uniq=len(u), worst=worst))
    return out


def invariance_problems(rep: list[dict], tol: float = INVARIANCE_TOL_UM) -> list[str]:
    probs = []
    for r in rep:
        if r["raises"]:
            probs.append(f"{r['inst']} {r['ring']}: {len(r['raises'])} 个起点/方向抛错，如 {r['raises'][0]}")
        if r["worst"] > tol:
            probs.append(f"{r['inst']} {r['ring']} (n={r['n']}): 不同起点/方向结果 Hausdorff "
                         f"{r['worst']:.4f} µm > {tol}（{r['uniq']} 种不同结果）")
    return probs


# Ex 复核 §2/§3 的 801/802/803：u10 网表 u0_cbit 负片外环（局部坐标）原始顶点序号。
# 2026-12-03 Cbit 蚀刻改为法线平移 gap 后，C/D 由 opening 清理；仍有 0.073 µm
# 伪边。801 = 弧上最后一个离散点，802 = 两段伪边中间的伪角，803 = 颈部直边
# 起点（切点，锚点），804 = 脖子底部直角。799/800 为前面的弧点。
CD_TRIPLET = {799: (14.614300, -58.192054), 800: (14.542883, -58.209943),
              801: (11.741348, -58.839049), 802: (11.669139, -58.853412),
              803: (10.0, -59.143035), 804: (10.0, -80.0)}
#: 语义标签 799..804 → 新 188 点 u0_cbit 负片外环的 0-based 序号。
CD_RAW_INDEX = {799: 181, 800: 182, 801: 183, 802: 184, 803: 185, 804: 186}
#: 2026-12-03 之前的 C/D 顶点（0.036 µm 伪边 + 74.4° QM 伪角）。冻结 bd3ec9b3
#: 与 naive 变异体的"删掉 803"缺陷只在这套旧伪边上触发；自检用它证明门禁。
LEGACY_CD_TRIPLET = {799: (11.557539, -58.874191),
                     800: (11.539422, -58.877449),
                     801: (10.036929, -59.138156),
                     802: (10.001799, -59.146077),
                     803: (10.0, -59.182044), 804: (10.0, -74.963177)}
STEP_UM = 0.05


def triplet_ring(step: bool = False, triplet: dict | None = None):
    """801→802→803→长直边 的合成闭环；step=True 时在 803→804 直边中段插 0.05 µm 台阶
    （台阶两侧都是 ≥3 µm 的真实直边 → 真实几何，卫生步骤必须报错，不得静默删点）。"""
    c = triplet or CD_TRIPLET
    ring = [c[799], c[800], c[801], c[802], c[803]]
    if step:
        ring += [(10.0, -66.0), (10.0 + STEP_UM, -66.0), (10.0 + STEP_UM, c[804][1])]
    else:
        ring += [c[804]]
    return ring + [(30.0, c[804][1]), (30.0, -50.0), (c[799][0], -50.0)]


def triplet_matches_netlist(netlist: dict) -> list[str]:
    i = next(x for x in netlist["instances"] if x["name"] == "u0_cbit")
    raw = next(r for r in i["local_contours"] if r.get("subtract"))["local_rings"][0]["exterior"]
    return [f"u0_cbit 负片外环 [{CD_RAW_INDEX[k]}] = {raw[CD_RAW_INDEX[k]]} ≠ {v}"
            for k, v in CD_TRIPLET.items()
            if math.dist(tuple(map(float, raw[CD_RAW_INDEX[k]])), v) > 1e-9]


def triplet_problems(bh, triplet: dict | None = None) -> list[str]:
    """所有起点 × 两向：切点 803 与直边另一端 804 都保留（且不抛错）。"""
    c = triplet or CD_TRIPLET
    probs = []
    for rev, s, R in _variants(triplet_ring(triplet=c)):
        try:
            got = hygiene_one_ring(bh, R)
        except ValueError as exc:
            probs.append(f"rev={rev} start={s}: 抛错 {exc}")
            continue
        for k in (803, 804):
            if c[k] not in got:
                probs.append(f"rev={rev} start={s}: 删掉了 {k} {c[k]}"
                             f"（Hausdorff {ring_hausdorff(got, _open(R)):.4f} µm）")
    return probs


def step_problems(bh, netlist: dict | None = None, n_starts: int = INVARIANCE_STARTS) -> tuple[list[str], int]:
    """0.05 µm 台阶夹在两条 ≥3 µm 真实直边之间：卫生步骤必须 ValueError（'hygiene abort'），
    合成环每个起点 × 两向；给了 netlist 时再把台阶插进真实 u0_cbit 负片外环 803→804 之间，40 起点 × 两向。
    返回 (问题, 检查的变体数)。"""
    cases = [("合成环", R, rev, s) for rev, s, R in _variants(triplet_ring(step=True))]
    if netlist is not None:
        i = next(x for x in netlist["instances"] if x["name"] == "u0_cbit")
        raw = _open(next(r for r in i["local_contours"] if r.get("subtract"))["local_rings"][0]["exterior"])
        k = raw.index(CD_TRIPLET[803])
        assert raw[k + 1] == CD_TRIPLET[804], raw[k + 1]
        y = 0.5 * (CD_TRIPLET[803][1] + CD_TRIPLET[804][1])
        stepped = raw[:k + 1] + [(10.0, y), (10.0 + STEP_UM, y), (10.0 + STEP_UM, CD_TRIPLET[804][1])] + raw[k + 2:]
        cases += [("u0_cbit 负片外环", R, rev, s) for rev, s, R in _variants(stepped, n_starts)]
    probs = []
    for name, R, rev, s in cases:
        try:
            got = hygiene_one_ring(bh, R)
        except ValueError as exc:
            if "hygiene abort" not in str(exc):
                probs.append(f"{name} rev={rev} start={s}: 抛的不是 hygiene abort：{exc}")
            continue
        probs.append(f"{name} rev={rev} start={s}: 没报错，静默改几何（{len(R)}→{len(got)} 点，"
                     f"Hausdorff {ring_hausdorff(got, R):.4f} µm）")
    return probs, len(cases)


def old_algorithm_mismatches(netlist: dict, old_bh) -> tuple[list[str], int]:
    """naive_collapse 是否就是 bd3ec9b3 的旧算法：所有 local_contours 环（drop_needle 之后）两者逐点相同。"""
    hyg = netlist.get("hygiene") or {}
    thr = float(hyg.get("threshold_um", HYG_THRESHOLD_UM))
    keep = float(hyg.get("keep_min_edge_um", HYG_KEEP_UM))
    bad, n = [], 0
    for inst in netlist.get("instances") or []:
        for row in inst.get("local_contours") or []:
            for lr in row.get("local_rings") or []:
                for ring in [lr["exterior"]] + list(lr.get("holes") or lr.get("interiors") or []):
                    r = old_bh.drop_needle_vertices(ring, thr)
                    n += 1
                    a = [tuple(map(float, p)) for p in naive_collapse([r], thr, keep)[0]]
                    b = [tuple(map(float, p)) for p in old_bh.collapse_pseudo_edges([r], thr, keep)[0]]
                    if a != b:
                        bad.append(f"{inst['name']}.{row['row']}: naive {len(a)} 点 / 旧算法 {len(b)} 点")
    return bad, n



def assert_analytic_cd(netlist: dict, rows: list[dict], label: str):
    res = evaluate(netlist_ground(netlist), rows)
    probs, worst = analytic_cd_problems(res)
    n = sum(1 for d in res if d["cls"].startswith("cbit_gap_CD"))
    assert n and not probs, (f"{label}：{len(probs)} 处 Cbit C/D 角离解析点超 {ANALYTIC_CD_TOL_UM:.4f} µm"
                             f"（共 {n} 个；每类最差 {worst}）：\n  - " + "\n  - ".join(probs[:8]))
    print(f"      {label}：{n} 个 C/D 角，每类离解析点最差 {worst}（门限 {ANALYTIC_CD_TOL_UM:.4f}）")


def assert_start_invariance(netlist: dict, label: str):
    rep = start_invariance(netlist)
    probs = invariance_problems(rep)
    worst = max((r["worst"] for r in rep), default=0.0)
    assert rep and not probs, (f"{label}：{len(probs)} 个 Cbit 负片环对起点/方向不稳定"
                               f"（最差 {worst:.4f} µm，门限 {INVARIANCE_TOL_UM}）：\n  - " + "\n  - ".join(probs[:8]))
    print(f"      {label}：{len(rep)} 个 Cbit 负片环 × {rep[0]['runs']} 次（{INVARIANCE_STARTS} 起点 × 2 向），"
          f"两两 Hausdorff 最差 {worst:.4f} µm（门限 {INVARIANCE_TOL_UM}）")
