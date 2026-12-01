# -*- coding: utf-8 -*-
"""步骤 2 缺口预览 + 断言自检（离线，不连 AEDT）。

``test_u10_replica`` 等步骤 2 文件在 ``export_u10_netlist`` / ``build_sample`` /
``build_swapped`` 等 hook 缺失时 SKIP。为了在 Action 动手前就看到哪些断言会红、红在哪，
本文件把同一批网表级断言直接跑在步骤 1 已有的 ``export_netlist()``（按 spec 组装的
默认 10 比特设计，与复刻对象同一 spec）上：

  * ``test_preview_*``：现状预览。红 = 真实缺口（不是复刻已通过的证明；复刻验收仍以
    test_u10_replica 为准）。
  * ``test_selfcheck_*``：用改过的网表副本证明断言对错误实现必红、对正确实现必绿，
    防止"测试本身坏了"造成的假红/假绿。

用法（仓库根目录）::

    PYTHONPATH=.. python src/tests/test_step2_gaps.py
"""
from __future__ import annotations

import copy

from Qaotu.src.tests import arch_hooks as ah
from Qaotu.src.tests.arch_hooks import MIN_CLEARANCE_UM, run_as_script
from Qaotu.src.tests.netlist_fixtures import sample_netlist


def _netlist():
    return copy.deepcopy(sample_netlist(True))


def _expect_red(fn, needle: str):
    try:
        fn()
    except AssertionError as exc:
        assert needle in str(exc), f"红了但理由不对（应含 {needle!r}）：{exc}"
        return str(exc)
    raise AssertionError(f"应判红（{needle}）却通过了")


def _fixed_ab(d: dict) -> dict:
    """按用户决定修好的样子：A/B 进特征类（每根支节 2 个），不再 pending。"""
    sp = d["splice"]
    sp.setdefault("fillet", {})
    ab = {"class": "pf_metal_AB", "radius_um": 1.5, "after": "unite_ground",
          "per": "stub", "count_per": 2}
    classes = [c for c in sp["fillet_features"] if not ah.is_pf_ab_class(c["class"])] + [ab]
    sp["fillet_features"] = sp["fillet_feature_classes"] = classes
    sp["fillet"]["classes"] = classes
    sp["fillet"]["pending"] = []
    return d


def _fixed_radiused(d: dict) -> dict:
    """按特征列出已带圆角的边，而不是整颗实例 True。"""
    feats = {"meander_hanger": ["turn_fillet_25um"], "cbit": ["cbit_neck_AB"],
             "purcell_filter": ["pf_stub_R"]}
    for inst in d["instances"]:
        if inst["kind"] in feats:
            inst["already_radiused"] = feats[inst["kind"]]
        for seg in inst.get("segments") or []:
            if seg.get("already_radiused") is True:
                seg["already_radiused"] = ["turn_fillet_25um"] if seg.get("role") != "stub" else ["pf_stub_R"]
    return d


# ---------------------------------------------------------------- 现状预览

def test_preview_bridges_571_per_segment():
    """seeds 逐段：feed_L/R 21、feed_M 135、stub1–4 各 56、每腔 4+3+4+6 → 571。"""
    d = _netlist()
    bad, summary = ah.bridge_breakdown_report(d)
    print(f"      分项 {summary}")
    ah.assert_u10_bridge_breakdown(d)


def test_preview_pf_ab_sharp_in_netlist():
    ah.assert_netlist_pf_ab_sharp(_netlist())


def test_preview_fillet_classes_74_with_pf_ab():
    ah.assert_step2_fillet_classes(_netlist())


def test_preview_plan_lists_pf_ab():
    ah.assert_plan_fillets_pf_ab(ah.plan_netlist(_netlist()))


def test_preview_already_radiused_per_feature():
    ah.assert_already_radiused_per_feature(_netlist())


def test_preview_real_tip_short_edges_kept():
    ah.assert_real_tip_short_edges_kept()


def test_preview_reference_clearance_after_fillet():
    """参考几何（含 A/B 共 74 处）倒角后最小缝宽 > 1 µm（11-24：前 3.00、后 1.88 µm）。"""
    ref = ah.reference_clearance_um(include_ab=True)
    print(f"      倒角前 {ref['before'][0]:.3f} µm，倒角后 {ref['after'][0]:.3f} µm"
          f"（位置 {tuple(round(x, 3) for x in ref['after'][1])}），{ref['n']} 处")
    assert ref["n"] == ah.U10_FILLET_TOTAL_STEP2
    assert ref["after"][0] > MIN_CLEARANCE_UM, ref


# ---------------------------------------------------------------- 断言自检

def test_selfcheck_bridge_total_reads_seeds():
    """bridge_total 读 bridges.seeds；只有 seeds 时不得给 0（旧版假红）。"""
    d = _netlist()
    assert "seeds" in d["bridges"] and not d["bridges"].get("groups")
    assert ah.bridge_total(d) == sum(s["n"] for s in d["bridges"]["seeds"])
    assert ah.bridge_total(d) > 0


def test_selfcheck_bridge_breakdown_names_missing_segments():
    """11-24 的 461 形态（stub1/stub3 为 0、feed_M 137）必红，且逐段指出差额。"""
    d = _netlist()
    seeds = d["bridges"]["seeds"]
    d["bridges"]["seeds"] = [s for s in seeds if s["group"] not in ("stub1", "stub3")]
    fm = next(s for s in d["bridges"]["seeds"] if s["group"] == "feed_M")
    fm["n"] += 2
    msg = _expect_red(lambda: ah.assert_u10_bridge_breakdown(d), "stub1: 实际 0，应为 56")
    assert "stub3: 实际 0，应为 56" in msg and "feed_M: 实际 137，应为 135" in msg, msg
    assert "空气桥座数 461" in msg, msg


def test_selfcheck_ab_asserts():
    """A/B：pending → 红；导出端预倒参数 → 红；按特征类 2/支节 → 82 且计划列出 A/B（绿）。"""
    d = _netlist()
    d["splice"]["fillet"]["pending"] = [{"class": "pf_metal_AB", "radius_um": 1.5, "status": "pending"}]
    _expect_red(lambda: ah.assert_step2_fillet_classes(d), "pending")
    d = _netlist()
    next(i for i in d["instances"] if i["kind"] == "purcell_filter")["ab_fillet_um"] = 1.5
    _expect_red(lambda: ah.assert_netlist_pf_ab_sharp(d), "预倒角")
    d = _fixed_ab(_netlist())
    ah.assert_step2_fillet_classes(d)
    assert ah.fillet_feature_total(d) == ah.U10_FILLET_TOTAL_MODEL == 82
    ah.assert_plan_fillets_pf_ab(ah.plan_netlist(d))
    ah.assert_netlist_pf_ab_sharp(d)


def test_selfcheck_already_radiused():
    """整颗 True → 红（指出实例）；按特征列出 → 绿；列表里混进要倒的类 → 红。"""
    d = _netlist()
    for inst in d["instances"]:
        if inst["kind"] in ("meander_hanger", "cbit", "purcell_filter"):
            inst["already_radiused"] = True          # 11-24 步骤 1 网表的样子
    _expect_red(lambda: ah.assert_already_radiused_per_feature(d), "整颗 already_radiused=True")
    d = _fixed_radiused(_netlist())
    ah.assert_already_radiused_per_feature(d)
    d["instances"][0]["already_radiused"] = ["turn_fillet_25um", "tip_23deg"]
    _expect_red(lambda: ah.assert_already_radiused_per_feature(d), "列了要倒的类")



# ---------------------------------------------------------------- 几何等价自检（Ex 复核 B1/T1/T2）

def _u10_fixed_ground():
    """复刻网表副本，地面换回旧路径值（= B1 修好的样子）；自检从这里出发，不依赖现码对错。"""
    from Qaotu.src.tests import geom_equiv as ge
    data = ah.skip_if_missing(ah.export_u10_netlist)
    if not ge.ref_json_path().is_file():
        raise ah.HookSkip(f"缺旧路径交付 JSON {ge.ref_json_path()}")
    return ge, ge.with_old_ground(data)


def test_selfcheck_equiv_baseline_green():
    """地面换回旧值后与旧 JSON 全部等价（ground/boxes/metal/etch/seats/q_bbox）→ 断言能绿。"""
    ge, d = _u10_fixed_ground()
    ge.assert_same_design(d)


def test_selfcheck_equiv_u3_res_shift_300um():
    """u3_res 平移 300 µm → 必须红在 [metal]/[etch] 的未知差块上，而不是地面/盒子。"""
    ge, d = _u10_fixed_ground()
    m = copy.deepcopy(d)
    inst = next(i for i in m["instances"] if i["name"] == "u3_res")
    inst["pos_x_um"] = float(inst["pos_x_um"]) + 300.0
    msg = _expect_red(lambda: ge.assert_same_design(m), "[metal] C_chip metal 对称差")
    assert "超出已知差别" in msg and "[ground]" not in msg and "[boxes]" not in msg, msg


def test_selfcheck_equiv_ground_99999():
    """C 地面改成 ±99999 → 必须红在 [ground]（含 99999）与 [boxes]（Base/airbox），metal/etch 不红。"""
    ge, d = _u10_fixed_ground()
    m = copy.deepcopy(d)
    m["chips"]["C_chip"]["ground_plan_um"] = [-99999.0, -99999.0, 99999.0, 99999.0]
    msg = _expect_red(lambda: ge.assert_same_design(m), "[ground] C_chip 地面 (-99999.0")
    assert "[boxes] Base_Silicon" in msg and "[boxes] airbox" in msg, msg
    assert "[metal]" not in msg and "[etch]" not in msg, msg


def test_selfcheck_equiv_seat_moved():
    """挪一段桥种子 0.5 µm（座数仍 571）→ [seats] 红（逐座按坐标，不只是数 571）。"""
    ge, d = _u10_fixed_ground()
    m = copy.deepcopy(d)
    seeds = m["bridges"]["seeds"]
    s0 = next(s for s in seeds if s.get("n") and "s0_um" in (s.get("seed") or {}))
    s0["seed"]["s0_um"] = float(s0["seed"]["s0_um"]) + 0.5     # 整段沿线挪 0.5 µm，座数不变
    _expect_red(lambda: ge.assert_same_design(m, only=("seats",)), "[seats]")


def test_selfcheck_reference_source_guard():
    """基准必须是旧路径交付 JSON：指向新路径网表 / 被测本身 / 同哈希副本 / 网表改名 → 都红。"""
    import json as _json
    import os
    import shutil
    import tempfile
    from pathlib import Path
    from Qaotu.src.tests import fillet_check as fc
    ge, d = _u10_fixed_ground()
    ref = ge.reference()
    assert ge.reference_source_problems(ge.ref_json_path(), ref, d) == []
    net_file = fc.OUT / "u10_netlist.json"
    if net_file.is_file():
        probs = ge.reference_source_problems(net_file, fc.load_json(net_file))
        assert any("新路径网表" in m for m in probs) and any("字节相同" in m for m in probs), probs
        old_env = os.environ.get("QSIM8_REF_JSON")
        os.environ["QSIM8_REF_JSON"] = str(net_file)
        try:
            _expect_red(ge.reference, "基准不是旧路径交付 JSON")
        finally:
            if old_env is None:
                os.environ.pop("QSIM8_REF_JSON", None)
            else:
                os.environ["QSIM8_REF_JSON"] = old_env
    _expect_red(lambda: ge.assert_same_design(ref, ref, only=("ground",)), "同一个对象")
    _expect_red(lambda: ge.assert_same_design(copy.deepcopy(ref), ref, only=("ground",)), "内容哈希相同")
    tmp_dir = Path(tempfile.mkdtemp(prefix="Qaotu_refguard_"))
    try:
        tmp = tmp_dir / "old_looking.json"
        tmp.write_text(_json.dumps(d), encoding="utf-8")      # 网表改个旧名字也不行
        probs = ge.reference_source_problems(tmp, d)
        assert any("新路径网表字段" in m for m in probs) and any("meta.source" in m for m in probs), probs
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_selfcheck_equiv_fitted_arc_reference_goes_red():
    """KNOWN_DIFFS cbit_etch_arcfit_bulge：基准用 rings 时 C etch 没有未知块；把基准换成 arcfit
    segments → C etch 恰好红在三处鼓包（u0 下/上、u1 下，各 ≈2.094 µm²、宽 ≈0.333 µm），别无其他。"""
    ge, d = _u10_fixed_ground()
    ref = ge.reference()
    r = ge.symdiff_report(d, ref, "C_chip", True)
    assert not r["unexplained"] and not r["over_cap"], r["unexplained"]
    r = ge.symdiff_report(d, ref, "C_chip", True, ref_arc=True)
    hit, rest = ge.bulge_matches(r["unexplained"])
    assert sorted(hit) == sorted(sp["id"] for sp in ge.BULGE["spots"]) and not rest, (hit, rest)
    msg = _expect_red(lambda: ge.assert_same_design(d, only=("etch",), ref_arc=True), "[etch] C_chip etch")
    assert "3 块超出已知差别" in msg, msg


def test_selfcheck_symdiff_cap_many_slivers():
    """70 条 0.08×1 µm 细条（每条都过单块宽度限）加进 Q etch → 总面积 >5 µm² 上限 → [etch] 红在"超上限"；
    10 条（总面积仍在上限内）→ 不红。"""
    from shapely.geometry import box
    from shapely.ops import unary_union
    ge, d = _u10_fixed_ground()
    orig = ge._new_union

    def run(n):
        slivers = unary_union([box(1000.0 + 2.0 * i, 2000.0, 1000.08 + 2.0 * i, 2001.0) for i in range(n)])

        def patched(netlist, chip, subtract):
            g = orig(netlist, chip, subtract)
            return g.union(slivers) if (chip, subtract) == ("Q_chip", True) else g
        ge._new_union = patched
        try:
            return ge.same_design_problems(d, only=("etch",))
        finally:
            ge._new_union = orig
    assert run(10) == {}, run(10)
    probs = run(70)
    text = " ".join(probs.get("etch", []))
    assert "Q_chip etch 对称差总面积" in text and "超上限 5" in text and "超出已知差别" not in text, probs


def _cp_inputs():
    from Qaotu.src.tests import corner_precision as cp
    data = ah.skip_if_missing(ah.export_u10_netlist)
    return cp, data, cp.expected_rows_u10(data)


def _frozen_bad_renderer(cp):
    from pathlib import Path
    from Qaotu.src.tests import geom_equiv as ge
    p = Path(__file__).resolve().parent / "fixtures" / "build_hfss_bd3ec9b3.py"
    if not p.is_file():
        raise ah.HookSkip(f"缺冻结的 bd3ec9b3 渲染器 {p}")
    assert ge.file_md5(p).startswith("bd3ec9b3"), ge.file_md5(p)
    return cp.load_renderer_file(p)


def test_selfcheck_corner_precision_red_on_bd3ec9b3():
    """冻结的 build_hfss bd3ec9b3（联机 A 遍所用）：恰好 10 个 Cbit C/D 下角红（角点 + 切点），其余 64 个绿；
    卫生锚点检查也红。证明门禁抓得住联机 A 遍那个缺陷。"""
    cp, data, rows = _cp_inputs()
    bad = _frozen_bad_renderer(cp)
    res = cp.evaluate(cp.netlist_ground(data, bh=bad), rows)
    red = {d["p"] for d in res if d["corner_dev"] > cp.CORNER_TOL_UM or d["tangent_dev"] > cp.TANGENT_TOL_UM}
    lower = {d["p"] for d in res if d["cls"] == "cbit_gap_CD_lower"}
    assert red == lower and len(lower) == 10, (len(red), sorted(red)[:4])
    assert all(d["tangent_dev"] > cp.TANGENT_TOL_UM and d["corner_dev"] > cp.CORNER_TOL_UM
               for d in res if d["p"] in lower)
    probs, _, _ = cp.hygiene_anchor_problems(data, bh=bad)
    assert probs and all("删掉了直边端点" in m for m in probs), probs[:3]


def test_selfcheck_hygiene_mutant_goes_red():
    """把现行 collapse_pseudo_edges 换成"短边一律删后一个端点"的变异体 → 锚点检查红、C/D 下角精度红。"""
    cp, data, rows = _cp_inputs()
    from Qaotu.src.tests import fillet_check as fc
    bh = fc.load_renderer()
    orig = bh.collapse_pseudo_edges
    bh.collapse_pseudo_edges = cp.naive_collapse
    try:
        probs, _, _ = cp.hygiene_anchor_problems(data)
        res = cp.evaluate(cp.netlist_ground(data), rows)
    finally:
        bh.collapse_pseudo_edges = orig
    assert probs and "删掉了直边端点" in probs[0], probs[:3]
    bad = [m for m in cp.problems(res) if m.startswith("cbit_gap_CD")]
    assert bad, "变异体没让任何 Cbit C/D 角超预算"


def test_selfcheck_corner_precision_shift():
    """整片卫生后地面平移 0.03 µm → 74 个角全红在角点；平移 0.01 µm → 本来准的角仍在 0.02 内。"""
    from shapely import affinity
    cp, data, rows = _cp_inputs()
    g = cp.netlist_ground(data)
    res = cp.evaluate(affinity.translate(g, 0.03, 0.0), rows)
    assert all(d["corner_dev"] > cp.CORNER_TOL_UM for d in res), \
        [d["p"] for d in res if d["corner_dev"] <= cp.CORNER_TOL_UM][:4]
    base = {d["p"]: d["corner_dev"] for d in cp.evaluate(g, rows) if d["found"]}
    good = {p for p, v in base.items() if v < 1e-3}          # 与渲染器版本无关：只看本来就准的角
    assert len(good) >= 60, len(good)
    res = cp.evaluate(affinity.translate(g, 0.01, 0.0), rows)
    assert all(d["corner_dev"] <= cp.CORNER_TOL_UM for d in res if d["p"] in good), \
        max(d["corner_dev"] for d in res if d["p"] in good)


def test_selfcheck_corner_precision_sampling_noise():
    """网表弧采样噪声：弦高 1e-3 → 1e-4 µm，角点变化 <0.002、切点变化 <0.005 µm（远小于预算，未加进门限）。"""
    cp, data, rows = _cp_inputs()
    dc, dt = cp.sampling_noise(data, rows)
    assert dc < 0.002 and dt < 0.005, (dc, dt)

def test_hooks_do_not_write_out_netlists():
    """export_u10/sample/swapped 钩子不得改写 out/*_netlist.json（前后 mtime + md5 对照）。"""
    before = ah.out_netlist_snapshot()
    for hook in (ah.export_u10_netlist, ah.export_sample_netlist, ah.export_swapped_netlist):
        ah.skip_if_missing(hook)
    changed = ah.out_netlist_changes(before, ah.out_netlist_snapshot())
    assert not changed, f"钩子写了 out/：{changed}"


def test_hygiene_cd_triplet_keeps_tangent_all_starts():
    """Ex 复核 §2 的 801/802/803（u0_cbit 负片外环原始顶点：801 弧末点、802 0.036 µm 伪边间的 74.4° 伪角、
    803 颈部直边起点 = 切点）：合成环每个起点 × 两向（16 种）走现行卫生步骤，803 与 804 都保留；
    坐标与 u10 网表逐点一致。"""
    cp, data, _ = _cp_inputs()
    from Qaotu.src.tests import fillet_check as fc
    assert not cp.triplet_matches_netlist(data), cp.triplet_matches_netlist(data)
    probs = cp.triplet_problems(fc.load_renderer())
    assert not probs, f"build_hfss {cp.renderer_md5()}：{len(probs)}/16 丢切点：" + "; ".join(probs[:4])


def test_hygiene_step_005_raises():
    """801/802/803 合成环在 803→804 直边中段加 0.05 µm 台阶（两侧都是 ≥3 µm 直边 = 真实几何）：
    卫生步骤必须 ValueError('hygiene abort')。合成环每起点 × 两向，另把台阶插进真实 u0_cbit 负片外环 40 起点 × 两向。"""
    cp, data, _ = _cp_inputs()
    from Qaotu.src.tests import fillet_check as fc
    probs, n = cp.step_problems(fc.load_renderer(), data)
    assert not probs, f"build_hfss {cp.renderer_md5()}：{len(probs)}/{n} 个变体没报错：" + "; ".join(probs[:4])
    print(f"      {n} 个变体全部 hygiene abort")


def test_selfcheck_naive_collapse_is_old_algorithm():
    """自检的变异体 naive_collapse 与冻结 bd3ec9b3 的 collapse_pseudo_edges 在 u10 全部 local_contours 环上
    逐点相同——即"锚点逻辑被删掉"的变异体就是旧算法本身。"""
    cp, data, _ = _cp_inputs()
    bad, n = cp.old_algorithm_mismatches(data, _frozen_bad_renderer(cp))
    assert n >= 100 and not bad, (n, bad[:4])
    print(f"      {n} 个环逐点相同")


def test_selfcheck_round5_gates_red_on_old_algorithm():
    """第 5 轮四个新检查在旧算法上必须红：冻结 bd3ec9b3 整个渲染器，以及把现行渲染器的
    collapse_pseudo_edges 换成 naive_collapse（删掉锚点逻辑）。"""
    cp, data, rows = _cp_inputs()
    from Qaotu.src.tests import fillet_check as fc
    cur = fc.load_renderer()
    orig = cur.collapse_pseudo_edges
    for tag, get in (("bd3ec9b3", lambda: _frozen_bad_renderer(cp)), ("naive 变异体", lambda: cur)):
        bh = get()
        if tag != "bd3ec9b3":
            cur.collapse_pseudo_edges = cp.naive_collapse
        try:
            res = cp.evaluate(cp.netlist_ground(data, bh=bh), rows)
            ana, worst = cp.analytic_cd_problems(res)
            lower = [m for m in ana if m.startswith("cbit_gap_CD_lower")]
            assert len(lower) == 10 and len(ana) == 10, (tag, len(ana), ana[:2])
            inv = cp.invariance_problems(cp.start_invariance(data, bh))
            assert len(inv) == 10 and all("Hausdorff" in m for m in inv), (tag, inv[:2])
            tri = cp.triplet_problems(bh)
            assert tri and all("删掉了 803" in m for m in tri), (tag, tri[:2])
            stp, n = cp.step_problems(bh, data)
            assert len(stp) == n and all("没报错" in m for m in stp), (tag, len(stp), n)
            print(f"      {tag}：解析点 {len(ana)} 红（下角最差 {worst['cbit_gap_CD_lower'][0]}），"
                  f"起点不变性 {len(inv)} 环红，801/802/803 {len(tri)}/16 丢切点，台阶 {len(stp)}/{n} 静默")
        finally:
            cur.collapse_pseudo_edges = orig


if __name__ == "__main__":
    run_as_script(globals(), "步骤 2 缺口预览 [preview，非验收] + 断言自检（离线）；复刻验收以 test_u10_replica 为准")
