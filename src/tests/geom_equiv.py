# -*- coding: utf-8 -*-
"""步骤 2 复刻验收：新路径网表（经新渲染器的构造）与旧路径交付 JSON 的几何等价（离线，只读）。

Ex 11-25 复核 B1/T1：ground_plan 被改成整片 die，而 test_u10_replica 只比计数和类，
于是全绿（假绿）。本模块逐项比几何，允许的差别只有两类（来自 Ex 的实测，不放宽）：

  * PF A/B 尖角：旧路径导出端预倒（exporters/export_geometry.round_corners n_seg=6），新路径是尖角、
    改在 AEDT 里倒。每个角的差 = 6 段折线圆角的腹板面积 r²(1 − 3·sin15°) = 0.50297 µm²（r=1.5）。
    要求恰好 8 块，各在一个 A/B 点 ±2 µm 内，面积 ≤ AB_WEB_UM2 + AB_WEB_SLACK_UM2。
  * 旧路径 simplify(0.10 µm) 留下的细条：每块宽度 ≤ THIN_WIDTH_UM = 0.10 µm
    （Ex 实测 ≤0.06 µm；按"细条宽 ≤0.1 µm 判"）。宽度用负缓冲判：piece.buffer(−w/2) 为空。

基准 = 旧路径交付 JSON（原 out/u10_nb_bridges.json，现归档 archive/old-path/）的
冻结拷贝 tests/fixtures/u10_nb_bridges.ref.json（md5 钉死 REF_MD5；QAOTU_REF_JSON 可覆盖，旧名 QSIM8_REF_JSON 兼容），
加载时过来源守卫（reference_source_problems）。只用拟合前 objects[].rings；segments 是旧路径 arcfit
叠加（给 --arc 用），u0/u1 Cbit 负片三处 9 µm 直边被拟成 0.333 µm 鼓包，登记在 KNOWN_DIFFS
（cbit_etch_arcfit_bulge），不作基准。新路径一侧用网表经 build_hfss.construct_sheets +
sheet_global_rings 得到的折线（弧按 NETLIST_ARC_SAGITTA_UM=0.1 离散）。
比较对象：
  ground：chips.*.ground  ↔  网表 chips.*.ground_plan_um
  metal / etch：每片非负片 / 负片并集的对称差（新：build_hfss.construct_sheets + sheet_global_rings）
  桥座：旧 bridges[] (xc, yc) ↔ 新 build_hfss.netlist_bridge_items 逐座（571）
  Base_Silicon / Flip_Silicon / airbox：按两条路径各自的建体公式算出的盒子
  Q 片实例包围盒：抽 3 个 Q 片金属 sheet，新旧包围盒逐值一致（联机再与 AEDT 读回比）
"""
from __future__ import annotations

import copy
import json
import math
import os
from functools import lru_cache
from pathlib import Path

from Qaotu.src.tests import fillet_check as fc

R_AB = fc.FILLET_R_UM
AB_WEB_UM2 = R_AB ** 2 * (1.0 - 3.0 * math.sin(math.radians(15.0)))   # 0.50297
AB_WEB_SLACK_UM2 = 0.01
AB_NEAR_UM = 2.0
THIN_WIDTH_UM = 0.10
#: Cbit 蚀刻在 2026-12-03 改为法线平移 gap（横臂 1.5 弧、脖子直角），与旧
#: JSON 的 6.5 弧/5 圆角是设计差别。差块都落在单颗 Cbit 的横臂/脖子范围
#: （半长 125 + gap ≈ 136 µm）内，单块面积 ≤30 µm²；按 Cbit 中心登记。
CBIT_ETCH_NEAR_UM = 160.0
CBIT_ETCH_PIECE_MAX_UM2 = 30.0
#: 设计差块是横臂端部/脖子底部的整块差异（宽 ≈2.1 µm）；0.333 µm 宽的 arcfit
#: 鼓包必须继续算未知差块（fitted_arc 自检）。
CBIT_ETCH_PIECE_MIN_WIDTH_UM = 0.5
SEAT_TOL_UM = 1e-3
EXTENT_TOL_UM = 1e-3
BBOX_TOL_UM = 0.05          # 网表折线弧的弦高 NETLIST_ARC_SAGITTA_UM=0.1 以内的包围盒偏差
# 用户原设计（旧 export_ir / 10:40 交付 JSON）：几何包围盒 + 缓冲，Q 片按几何裁
EXPECT_C_GROUND = (-30401.4602, -595.0, 30401.4602, 313.0)
EXPECT_Q_GROUND = (-14800.0, -595.0, 14800.0, 313.0)
Q_BBOX_SHEETS = ("Q_pad_u0_unit", "C1_3_u5_unit", "Q_pad_u9_unit")
# 对称差总面积上限（µm²）：在单块宽度限之外再封顶，防止大量 <0.1 µm 细条累积成实质差别。
# Ex 复核实测（现码 804ced98 / bde049f8 同值）：C metal 425.05、C etch 2309.09、Q metal 1.746、Q etch 0.213。
SYMDIFF_CAP_UM2 = {("C_chip", "metal"): 600.0, ("C_chip", "etch"): 3000.0,
                   ("Q_chip", "metal"): 5.0, ("Q_chip", "etch"): 5.0}

# ---------------------------------------------------------------- 已知差别（显式登记）
# 前两类是比较时**允许**的差块（见 compare_geoms）；第三类**不在允许名单里**——它不出现，
# 是因为基准取的是拟合前的 rings。若有人把基准换成拟合弧 segments，它会作为未知差块判红
# （test_step2_gaps.test_selfcheck_equiv_fitted_arc_reference_goes_red）。
KNOWN_DIFFS = [
    dict(id="pf_ab_sharp", chip="C_chip", kind="metal", allowed=True,
         why="旧路径导出端把 PF A/B 预倒成 6 段折线圆角，新路径尖角、改在 AEDT 里倒",
         count=8, area_um2_max=AB_WEB_UM2 + AB_WEB_SLACK_UM2, near_um=AB_NEAR_UM),
    dict(id="simplify_sliver", chip="*", kind="*", allowed=True,
         why="旧路径 simplify(0.10 µm) 细条", width_um_max=THIN_WIDTH_UM, total_cap=SYMDIFF_CAP_UM2),
    dict(id="cbit_etch_redesign", chip="C_chip", kind="etch", allowed=True,
         why="Cbit 蚀刻改为法线平移 gap：横臂端部 6.5→1.5 弧、脖子 5→直角、bar/圆凹角改 HFSS 后倒",
         near_um=CBIT_ETCH_NEAR_UM, area_um2_max=CBIT_ETCH_PIECE_MAX_UM2),
    # u0/u1 Cbit 负片的 9 µm 直边被旧路径 arcfit（segments，r≈33.49 µm）拟成一段弧，
    # 向负片外鼓 ≈0.333 µm、每处 ≈2.094 µm²；网表里是直边（y=−395 / −135）。
    # 只存在于旧 JSON 的 segments（--arc 用），不在 rings 里 → 基准用 rings，故不进比较。
    dict(id="cbit_etch_arcfit_bulge", chip="C_chip", kind="etch", allowed=False,
         why="旧路径 arcfit 产物（segments），基准用拟合前 rings 故排除",
         ref_object="etch_C_chip", area_um2=2.094, area_tol_um2=0.05, width_um=0.333, width_tol_um=0.02,
         spots=[dict(id="u0_cbit_bottom", inst="u0_cbit", xy=(-10809.6596, -395.0), y_edge=-395.0),
                dict(id="u0_cbit_top", inst="u0_cbit", xy=(-10809.6964, -135.0), y_edge=-135.0),
                dict(id="u1_cbit_bottom", inst="u1_cbit", xy=(-8546.9176, -395.0), y_edge=-395.0)],
         spot_tol_um=1.0),
]
BULGE = next(k for k in KNOWN_DIFFS if k["id"] == "cbit_etch_arcfit_bulge")


# 冻结基准（Ex 建议）：tests/fixtures/ 里一份旧路径交付 JSON 的拷贝，md5 钉死。
# 缺省就用它；QSIM8_REF_JSON 仍可覆盖（覆盖时同样过来源守卫，但不比 md5）。
REF_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "u10_nb_bridges.ref.json"
REF_MD5 = "134a6c69e8ed824e6e7994ed72d1c1b6"      # out/u10_nb_bridges.json @ 2026-11-24 10:40 导出
PRODUCT_REF = fc.OUT / "u10_nb_bridges.json"


def ref_json_path() -> Path:
    return Path(os.environ.get("QSIM8_REF_JSON") or REF_FIXTURE)


def file_md5(path: Path) -> str:
    import hashlib
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def product_reference_drift() -> str | None:
    """产品 out/u10_nb_bridges.json 若存在且 md5 ≠ 钉死值，返回说明；不存在或一致返回 None。"""
    if not PRODUCT_REF.is_file():
        return None
    got = file_md5(PRODUCT_REF)
    if got == REF_MD5:
        return None
    return (f"产品 {PRODUCT_REF} md5={got} ≠ 钉死基准 {REF_MD5}（tests/fixtures/{REF_FIXTURE.name}）。"
            "旧路径交付 JSON 被重写了：步骤 2 验收仍用冻结拷贝。旧路径已退役，"
            "out/ 不再生成这份 JSON；若是有意更新基准，复制到 fixtures/ 并改 REF_MD5。")


# ---------------------------------------------------------------- 基准来源守卫（Ex 复核追问 1）
# 基准只能是旧路径（assemble.build_array → 旧 export_ir）10:40 交付的绝对坐标 JSON。
# 用到的字段（全部取自该文件，不取网表/新导出的任何值）：
#   chips.{C,Q}_chip.ground（地面）、chips.Q_chip.z_um、chips.*.substrate.dz_um（盒子）、
#   chips.C_chip.fillet_targets（反推 A/B 点；PF 尺寸取 spec.PF_OPTS，是两条路径共同的设计输入）、
#   objects[].{chip, subtract, name, rings}（metal / etch / Q 包围盒；只用 rings，**不用 segments**）、
#   bridges[].{xc, yc}（桥座）。
OLD_SOURCE_MARK = "build_array"
NEW_PATH_KEYS = ("instances", "splice", "format", "segments", "connections")


def _blob_md5(obj) -> str:
    import hashlib
    return hashlib.md5(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def reference_source_problems(path: Path, ref: dict, candidate: dict | None = None) -> list[str]:
    import hashlib
    out = []
    path = Path(path)
    if path.name.endswith("_netlist.json"):
        out.append(f"基准文件 {path.name} 是新路径网表")
    bad_keys = [k for k in NEW_PATH_KEYS if k in ref]
    if bad_keys:
        out.append(f"基准含新路径网表字段 {bad_keys}")
    src = str((ref.get("meta") or {}).get("source", ""))
    if OLD_SOURCE_MARK not in src:
        out.append(f"基准 meta.source={src!r} 不是旧路径（应含 {OLD_SOURCE_MARK!r}）")
    objs = ref.get("objects")
    if not isinstance(objs, list) or not objs or not all("rings" in o for o in objs):
        out.append("基准缺 objects[].rings（旧路径拟合前轮廓）")
    for c in ("C_chip", "Q_chip"):
        if "ground" not in ((ref.get("chips") or {}).get(c) or {}):
            out.append(f"基准缺 chips.{c}.ground")
    if path.is_file():
        md5 = hashlib.md5(path.read_bytes()).hexdigest()
        if path.resolve() == REF_FIXTURE.resolve() and md5 != REF_MD5:
            out.append(f"冻结基准 {path.name} md5={md5} ≠ 钉死值 {REF_MD5}")
        for q in sorted(fc.OUT.glob("*_netlist.json")):
            if hashlib.md5(q.read_bytes()).hexdigest() == md5:
                out.append(f"基准文件与新路径 {q.name} 字节相同")
    if candidate is not None:
        if candidate is ref:
            out.append("基准与被测是同一个对象")
        elif _blob_md5(candidate) == _blob_md5(ref):
            out.append("基准与被测内容哈希相同")
    return out


def assert_reference_source(path: Path, ref: dict, candidate: dict | None = None):
    probs = reference_source_problems(path, ref, candidate)
    assert not probs, "基准不是旧路径交付 JSON：" + "；".join(probs)


@lru_cache(None)
def _ref_cached(path: str) -> dict:
    ref = fc.load_json(Path(path))
    assert_reference_source(Path(path), ref)
    return ref


def reference() -> dict:
    return _ref_cached(str(ref_json_path()))


# ---------------------------------------------------------------- 几何

def _new_union(netlist: dict, chip: str, subtract: bool):
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    bh = fc.load_renderer()
    ps = []
    for sh in bh.construct_sheets(netlist):
        if sh["chip"] != chip or bool(sh["subtract"]) != subtract:
            continue
        rings = bh.sheet_global_rings(sh)
        ps.append(Polygon(rings[0], rings[1:]).buffer(0))
    return unary_union(ps)


def _old_union(ref: dict, chip: str, subtract: bool, ref_arc: bool = False):
    """旧路径几何：objects[].rings（拟合前）。ref_arc=True 只给自检用（改用 arcfit segments）。"""
    from shapely.ops import unary_union
    return unary_union([fc.object_polygon(o, arc=ref_arc) for o in ref["objects"]
                        if o["chip"] == chip and bool(o["subtract"]) == subtract])


def piece_width_um(p, hi: float = 5.0) -> float:
    """负缓冲二分：最小 w 使 p.buffer(−w/2) 为空（≈ 最大内切圆直径）。"""
    lo = 0.0
    for _ in range(18):
        m = 0.5 * (lo + hi)
        if p.buffer(-m / 2).is_empty:
            hi = m
        else:
            lo = m
    return hi


def symdiff_report(netlist: dict, ref: dict, chip: str, subtract: bool, ref_arc: bool = False) -> dict:
    a, b = _new_union(netlist, chip, subtract), _old_union(ref, chip, subtract, ref_arc)
    abp = fc.ab_points(ref) if chip == "C_chip" and not subtract else []
    cbitp = ([(float(i["pos_x_um"]), float(i["pos_y_um"]))
              for i in netlist.get("instances") or []
              if i.get("kind") == "cbit"]
             if chip == "C_chip" and subtract else [])
    return compare_geoms(a, b, chip, "etch" if subtract else "metal", abp, cbitp)


def compare_geoms(a, b, chip: str, kind: str, abp: list,
                  cbitp: list | None = None) -> dict:
    """a=新、b=旧（基准）。分类对称差：细条 / A/B 腹板 / Cbit 蚀刻 / 未知；并核对总面积上限。"""
    cbitp = list(cbitp or ())
    sd = a.symmetric_difference(b)
    pieces = [p for p in getattr(sd, "geoms", [sd]) if not p.is_empty and p.area > 0]
    ab_pieces, thin, cbit_pieces, bad = [], [], [], []
    for p in pieces:
        if p.buffer(-THIN_WIDTH_UM / 2).is_empty:
            thin.append(p)
            continue
        c = p.representative_point()
        near = [q for q in abp if math.dist((c.x, c.y), q) <= AB_NEAR_UM]
        if near and p.area <= AB_WEB_UM2 + AB_WEB_SLACK_UM2:
            ab_pieces.append((near[0], p.area))
            continue
        if cbitp and p.area <= CBIT_ETCH_PIECE_MAX_UM2 and any(
                math.dist((c.x, c.y), q) <= CBIT_ETCH_NEAR_UM for q in cbitp):
            width = piece_width_um(p)
            if width >= CBIT_ETCH_PIECE_MIN_WIDTH_UM:
                cbit_pieces.append(p.area)
                continue
        x0, y0, x1, y1 = p.bounds
        bad.append(dict(area=round(p.area, 4), width=round(piece_width_um(p), 3),
                        bounds=(round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)),
                        at=(round(c.x, 3), round(c.y, 3))))
    ab_corners = {q for q, _ in ab_pieces}
    cap = SYMDIFF_CAP_UM2.get((chip, kind))
    return dict(chip=chip, kind=kind, cap_um2=cap, over_cap=cap is not None and sd.area > cap,
                area_new=a.area, area_old=b.area, symdiff_area=sd.area,
                n_pieces=len(pieces), n_thin=len(thin),
                thin_area=sum(p.area for p in thin),
                thin_max_width=max((piece_width_um(p, THIN_WIDTH_UM) for p in thin), default=0.0),
                ab_pieces=ab_pieces, n_ab_corners=len(ab_corners), n_ab_expected=len(abp),
                n_cbit_etch_pieces=len(cbit_pieces),
                cbit_etch_area=sum(cbit_pieces),
                unexplained=sorted(bad, key=lambda d: -d["area"]))


# ---------------------------------------------------------------- 地面 / 盒子 / 桥 / 包围盒

def ground_extents(netlist: dict, ref: dict) -> dict:
    out = {}
    for chip in ("C_chip", "Q_chip"):
        out[chip] = dict(new=tuple(float(v) for v in netlist["chips"][chip]["ground_plan_um"]),
                         old=tuple(float(v) for v in ref["chips"][chip]["ground"]))
    return out


def boxes_old(ref: dict) -> dict:
    """旧 build()：Base 在 C 地面下 t_base；Flip 在 Q 地面、z_flip 起 t_flip；airbox = C 地面 × (−t_base → z_flip+t_flip)。
    厚度取旧 JSON chips.*.substrate.dz_um（= 旧 build 的 500 µm 缺省）。"""
    t_base = fc.load_renderer().chip_thickness_um(ref, "C_chip")
    t_flip = fc.load_renderer().chip_thickness_um(ref, "Q_chip")
    g, q = ref["chips"]["C_chip"]["ground"], ref["chips"]["Q_chip"]
    qg, zf = q["ground"], float(q["z_um"])
    return {
        "Base_Silicon": (g[0], g[1], -t_base, g[2] - g[0], g[3] - g[1], t_base),
        "Flip_Silicon": (qg[0], qg[1], zf, qg[2] - qg[0], qg[3] - qg[1], t_flip),
        "airbox": (g[0], g[1], -t_base, g[2] - g[0], g[3] - g[1], zf + t_flip + t_base),
    }


def boxes_new(netlist: dict) -> dict:
    """新 _render_boxes：同名同公式，尺寸取网表 chips.*.ground_plan_um / substrate_um / z_um。"""
    c, q = netlist["chips"]["C_chip"], netlist["chips"]["Q_chip"]
    tb, tf = float(c.get("substrate_um", 500.0)), float(q.get("substrate_um", 500.0))
    zc, zf = float(c.get("z_um", 0.0)), float(q.get("z_um", 0.0))
    g, qg = c["ground_plan_um"], q["ground_plan_um"]
    return {
        "Base_Silicon": (g[0], g[1], zc - tb, g[2] - g[0], g[3] - g[1], tb),
        "Flip_Silicon": (qg[0], qg[1], zf, qg[2] - qg[0], qg[3] - qg[1], tf),
        "airbox": (g[0], g[1], zc - tb, g[2] - g[0], g[3] - g[1], zf + tf - (zc - tb)),
    }


def seat_report(netlist: dict, ref: dict) -> dict:
    bh = fc.load_renderer()
    new = sorted((round(b["xc"], 6), round(b["yc"], 6)) for b in bh.netlist_bridge_items(netlist))
    old = sorted((round(float(b["xc"]), 6), round(float(b["yc"]), 6)) for b in ref.get("bridges") or [])
    miss, extra, worst = [], [], 0.0
    if len(new) == len(old):
        for a, b in zip(new, old):
            d = math.dist(a, b)
            worst = max(worst, d)
            if d > SEAT_TOL_UM:
                miss.append((b, a))
    else:
        so, sn = set(old), set(new)
        miss = sorted(so - sn)[:10]
        extra = sorted(sn - so)[:10]
    return dict(n_new=len(new), n_old=len(old), max_dev=worst, mismatched=miss, extra=extra)


def sheet_bbox_new(netlist: dict, name: str):
    bh = fc.load_renderer()
    sh = next(s for s in bh.construct_sheets(netlist) if s["name"] == name)
    pts = [p for r in bh.sheet_global_rings(sh) for p in r]
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def object_bbox_old(ref: dict, name: str):
    o = next(o for o in ref["objects"] if o["name"] == name)
    return tuple(fc.object_polygon(o, arc=False).bounds)


# ---------------------------------------------------------------- 汇总

def same_design_problems(netlist: dict, ref: dict | None = None, only: tuple = (),
                         ref_arc: bool = False) -> dict[str, list[str]]:
    """按类返回不等价项：ground / boxes / metal / etch / seats / q_bbox。空 dict = 等价。
    ref_arc 只给自检用（基准换成 arcfit segments），验收一律 False（拟合前 rings）。"""
    if ref is None:
        ref = reference()
        assert_reference_source(ref_json_path(), ref, netlist)
    else:
        assert_reference_source(Path("<in-memory>"), ref, netlist)
    want = lambda k: not only or k in only  # noqa: E731
    probs: dict[str, list[str]] = {}
    for chip, e in ground_extents(netlist, ref).items():
        if want("ground") and any(abs(a - b) > EXTENT_TOL_UM for a, b in zip(e["new"], e["old"])):
            probs.setdefault("ground", []).append(f"{chip} 地面 {e['new']} ≠ 旧路径 {e['old']}")
    bn, bo = boxes_new(netlist), boxes_old(ref)
    for k in bo:
        if want("boxes") and any(abs(a - b) > EXTENT_TOL_UM for a, b in zip(bn[k], bo[k])):
            probs.setdefault("boxes", []).append(f"{k} (x0,y0,z0,dx,dy,dz) {bn[k]} ≠ 旧 {bo[k]}")
    for chip in ("C_chip", "Q_chip"):
        for sub in (False, True):
            if not want("etch" if sub else "metal"):
                continue
            r = symdiff_report(netlist, ref, chip, sub, ref_arc)
            key = r["kind"]
            if r["over_cap"]:
                probs.setdefault(key, []).append(
                    f"{chip} {key} 对称差总面积 {r['symdiff_area']:.3f} µm² 超上限 {r['cap_um2']:.0f} µm²"
                    f"（{r['n_thin']} 块细条共 {r['thin_area']:.3f} µm²）")
            if r["unexplained"]:
                probs.setdefault(key, []).append(
                    f"{chip} {key} 对称差 {r['symdiff_area']:.3f} µm²，{len(r['unexplained'])} 块超出"
                    f"已知差别（细条宽 ≤{THIN_WIDTH_UM} µm / A/B 腹板 ≤{AB_WEB_UM2 + AB_WEB_SLACK_UM2:.3f} µm²）："
                    f"{r['unexplained'][:4]}")
            if r["n_ab_corners"] != r["n_ab_expected"]:
                probs.setdefault(key, []).append(
                    f"{chip} {key} A/B 腹板差 {r['n_ab_corners']} 处，应为 {r['n_ab_expected']}")
    s = seat_report(netlist, ref) if want("seats") else dict(n_new=0, n_old=0, mismatched=[], extra=[])
    if s["n_new"] != s["n_old"] or s["mismatched"] or s["extra"]:
        probs.setdefault("seats", []).append(
            f"桥座 新 {s['n_new']} / 旧 {s['n_old']}，逐座不符 {s['mismatched'][:5]} 多出 {s['extra'][:5]}")
    for name in (Q_BBOX_SHEETS if want("q_bbox") else ()):
        a, b = sheet_bbox_new(netlist, name), object_bbox_old(ref, name)
        if any(abs(x - y) > BBOX_TOL_UM for x, y in zip(a, b)):
            probs.setdefault("q_bbox", []).append(f"{name} 包围盒 {a} ≠ 旧 {b}")
    return probs


def assert_same_design(netlist: dict, ref: dict | None = None, only: tuple = (), ref_arc: bool = False):
    probs = same_design_problems(netlist, ref, only, ref_arc)
    assert not probs, "与旧路径（用户原设计）几何不等价：\n  - " + "\n  - ".join(
        f"[{k}] {m}" for k, v in probs.items() for m in v)


def with_old_ground(netlist: dict, ref: dict | None = None) -> dict:
    """副本：地面范围换回旧路径值（模拟 B1 修好），用于自检基线。"""
    ref = ref or reference()
    d = copy.deepcopy(netlist)
    for chip in ("C_chip", "Q_chip"):
        d["chips"][chip]["ground_plan_um"] = list(ref["chips"][chip]["ground"])
    return d


def bulge_matches(unexplained: list[dict]) -> tuple[list, list]:
    """把未知差块对到 KNOWN_DIFFS 的 arcfit 鼓包：返回 (命中的 spot id, 剩下对不上的块)。"""
    hit, rest = [], []
    for d in unexplained:
        sp = next((sp for sp in BULGE["spots"]                  # 块跨过直边中点、且贴着该直边
                   if d["bounds"][0] <= sp["xy"][0] <= d["bounds"][2]
                   and abs(d["at"][1] - sp["y_edge"]) <= BULGE["spot_tol_um"]), None)
        if (sp and abs(d["area"] - BULGE["area_um2"]) <= BULGE["area_tol_um2"]
                and abs(d["width"] - BULGE["width_um"]) <= BULGE["width_tol_um"]):
            hit.append(sp["id"])
        else:
            rest.append(d)
    return hit, rest


# ---------------------------------------------------------------- 联机探针：Cbit 负片鼓包处
PROBE_IN_UM = 0.20      # 负片内侧控制点：网表与拟合弧都在负片里（证明探针能看见 sheet 内部）
PROBE_BULGE_UM = 0.17   # 鼓包半深处：距网表直边 0.17 µm（外）、距拟合弧 ≈0.16 µm（内）——两者可分


def bulge_probes(netlist: dict) -> list[dict]:
    """由**网表**几何算探针：每个鼓包位置的网表直边中点 m、指向负片内的法向 n；
    in = m + 0.20·n（应在 etch_C_chip 里），bulge = m − 0.17·n（网表几何：不在；拟合弧：在）。"""
    from shapely.geometry import Point
    etch = _new_union(netlist, "C_chip", True)
    out = []
    for sp in BULGE["spots"]:
        x, y = sp["xy"]
        up_in = etch.contains(Point(x, y + 0.1))
        dn_in = etch.contains(Point(x, y - 0.1))
        assert up_in != dn_in, f"{sp['id']}：网表在 ({x}, {y}) 处不是负片直边（上 {up_in} 下 {dn_in}）"
        n = 1.0 if up_in else -1.0
        out.append(dict(id=sp["id"], obj=BULGE["ref_object"], z=0.0,
                        inside=[x, y + n * PROBE_IN_UM], bulge=[x, y - n * PROBE_BULGE_UM]))
    return out


def synthetic_probe_readback(probes: list[dict], geom, name: str = "etch_C_chip") -> dict:
    """离线自检用：按给定几何回答"该点落在哪些体上"，形状同 aedt_fillet_readback 的 probes 记录。"""
    from shapely.geometry import Point
    rb = {}
    for p in probes:
        for k in ("inside", "bulge"):
            bodies = [name] if geom.contains(Point(*p[k])) else []
            rb[f"{p['id']}:{k}"] = dict(xyz_um=[p[k][0], p[k][1], p.get("z", 0.0)], bodies=bodies,
                                        raw_pyaedt=repr(bodies), raw_oeditor=repr(tuple(bodies)))
    return rb


def _probe_bodies(rec):
    """读回记录 → 名字列表；兼容旧格式（直接是 list）。读不出返回 None。"""
    if isinstance(rec, list):
        return rec
    if isinstance(rec, dict) and isinstance(rec.get("bodies"), list):
        return rec["bodies"]
    return None


def _raw(rec) -> str:
    """失败信息里原样打印该点的读回（raw_pyaedt / raw_oeditor / error_*）。"""
    if isinstance(rec, dict):
        keys = ("raw_pyaedt", "raw_oeditor", "error_pyaedt", "error_oeditor")
        return "{" + ", ".join(f"{k}={rec[k]}" for k in keys if k in rec) + "}"
    return repr(rec)


def bulge_probe_problems(probes: list[dict], probe_rb: dict) -> list[str]:
    out = []
    for p in probes:
        ri, rb_ = probe_rb.get(f"{p['id']}:inside"), probe_rb.get(f"{p['id']}:bulge")
        ins, bul = _probe_bodies(ri), _probe_bodies(rb_)
        raw = f"原始读回 inside={_raw(ri)} bulge={_raw(rb_)}"
        if ins is None or bul is None:
            out.append(f"{p['id']}: 没读回探针名字列表；{raw}")
            continue
        if p["obj"] not in ins:
            out.append(f"{p['id']}: 控制点 {p['inside']} 不在 {p['obj']} 里（探针看不见 sheet 内部或负片丢失）；{raw}")
        if p["obj"] in bul:
            out.append(f"{p['id']}: 鼓包点 {p['bulge']} 落在 {p['obj']} 里——AEDT 形状是旧拟合弧，不是网表直边；{raw}")
    return out
