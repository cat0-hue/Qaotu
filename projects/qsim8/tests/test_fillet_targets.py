# -*- coding: utf-8 -*-
"""地面 1.5 µm 倒角目标：离线核对（不连 AEDT，不改实现）。

为什么旧测试全绿而实跑失败 16/66：旧测试只检查 ``fillet_targets`` 的个数与公式，
从没把目标放回**渲染后的地面**上，也从没让渲染器的顶点选择跑一遍 PyAEDT
0.26.x 的真实接口（``obj.vertices`` 相对 ``vertex_positions`` 倒序）。旧实现按下标
把两者 zip，于是夹角、倒角都落到别的顶点上：-25 尖角被当成"圆弧采样点"跳过，
-20 等顶点被选错后 Parasolid 报 PK_ERROR_cant_blend_vertex。

本文件补上：
  1. 计数 = 5N + 4n（10 比特、4 支节时 66）；
  2. 每个目标落在渲染地面的真顶点（切线突变 > 10°，不是圆弧采样点），
     内角在可倒范围内，1.5 µm 切长连同相邻目标切长放得进两侧边；
  3. PF T 形接点 A/B 若成为目标，只标 pending-user-decision，不断言要倒；
  4. 用模拟 AEDT sheet（顶点 id 倒序）跑 ``build_hfss.fillet_after_unite``：
     必须 66/66 成功、每次 fillet 的 id 都是该目标真顶点、零失败；正序对照同样要求；
  5. 守住选点规则：0.5 µm 容差（非目标真角 1 µm 外的假目标须被拒）、170° 过滤
     （比真顶点更近的共线干扰点须跳过）；
  6. 倒角后 id 变化：全部换新 id、同一批 id 重分给别的顶点，重选后仍 66/66、零误倒。

用法（仓库根目录）::

    PYTHONPATH=. python projects/qsim8/tests/test_fillet_targets.py
    # 对照旧实现（应失败）：
    QSIM8_BUILD_HFSS=<旧 build_hfss.py> PYTHONPATH=. python projects/qsim8/tests/test_fillet_targets.py
"""
from __future__ import annotations

import contextlib
import io
import math

from projects.qsim8.tests.arch_hooks import HookSkip, run_as_script
from projects.qsim8.tests import fillet_check as fc


def _jsons():
    js = fc.delivered_jsons()
    if not js:
        raise HookSkip("out/ 下没有交付 JSON（u10_nb_bridges.json / u10_nb.json）")
    return js


def _fmt(rows, status):
    bad = [r for r in rows if r["status"] == status]
    return "; ".join(f"{tuple(r['target'])}: {r.get('why', status)}" for r in bad[:12])


def test_fillet_target_count_is_5N_plus_4n():
    """目标个数 = 5N + 4n（每单元 5、每支节 4）；u10 为 66。"""
    for p in _jsons():
        d = fc.load_json(p)
        n_exp = fc.expected_fillet_count(d)
        got = len(fc.ground_targets(d))
        assert got == n_exp, f"{p.name}: fillet_targets {got} 个，应为 5N+4n={n_exp}"
        if fc.n_units(d) == 10 and fc.pf_dims()["n_stubs"] == 4:
            assert got == 66, f"{p.name}: u10 应为 66 个，实际 {got}"


def test_every_target_is_true_blendable_vertex_of_rendered_ground():
    """每个目标都落在渲染地面（--arc）的真顶点上，且 1.5 µm 倒角放得下。"""
    for p in _jsons():
        d = fc.load_json(p)
        rows = fc.resolve_targets(d, arc=True)["rows"]
        miss = [r for r in rows if r["status"] == "no_true_vertex"]
        nb = [r for r in rows if r["status"] == "not_blendable"]
        assert not miss, (f"{p.name}: {len(miss)} 个目标没落在真顶点（只有圆弧采样点）："
                          + _fmt(rows, "no_true_vertex"))
        assert not nb, f"{p.name}: {len(nb)} 个目标倒不了 1.5 µm：" + _fmt(rows, "not_blendable")
        pend = [r for r in rows if r["status"] == "pending_user_decision_AB"]
        ok = [r for r in rows if r["status"] == "resolved"]
        assert len(ok) + len(pend) == fc.expected_fillet_count(d)
        # 同一真顶点不得被两个目标共用
        pos = [r["corner"]["p"] for r in ok]
        assert len(set(pos)) == len(pos), f"{p.name}: 有目标落在同一顶点上"


def test_pf_ab_junction_targets_are_pending_not_asserted():
    """A/B（PF T 形接点金属角）落点未定：识别得出来，且只标 pending。"""
    d = fc.load_json(_jsons()[0])
    abp = fc.ab_points(d)
    assert len(abp) == 2 * fc.pf_dims()["n_stubs"], \
        f"每根支节应有 A、B 两点，共 {2 * fc.pf_dims()['n_stubs']}，实际 {len(abp)}"
    # 人为把一个 A 点放进目标：必须被标 pending，不进入倒角断言
    d2 = dict(d)
    d2["chips"] = {k: dict(v) for k, v in d["chips"].items()}
    d2["chips"]["C_chip"]["fillet_targets"] = list(fc.ground_targets(d)) + [list(abp[0])]
    rows = fc.resolve_targets(d2)["rows"]
    st = [r["status"] for r in rows if tuple(r["target"]) == tuple(abp[0])]
    assert st == ["pending_user_decision_AB"], st
    n_pend_real = sum(r["status"] == "pending_user_decision_AB"
                      for r in fc.resolve_targets(d)["rows"])
    print(f"      当前交付 JSON 中落在 A/B 的目标：{n_pend_real} 个（pending-user-decision）")


def _run_renderer(reverse_ids: bool = True, id_mode: str = "stable",
                  with_primitives: bool = False, decoy_um=None, extra_targets=()):
    """用假 sheet 跑 build_hfss.fillet_after_unite，返回 (summary, 断言信息)。"""
    bh = fc.load_renderer()
    if not hasattr(bh, "fillet_after_unite"):
        raise AssertionError("build_hfss 缺少 fillet_after_unite")
    d = fc.load_json(_jsons()[0])
    sheet, res = fc.fake_ground_sheet(d, reverse_ids=reverse_ids, id_mode=id_mode,
                                      with_primitives=with_primitives, decoy_um=decoy_um)
    want = [r for r in res["rows"] if r["status"] == "resolved"]
    targets = [r["target"] for r in want] + [list(t) for t in extra_targets]
    hfss = fc.FakeHfss({"ground_C_chip": sheet})
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        done, failed = bh.fillet_after_unite(hfss, "ground_C_chip", targets,
                                             radius_um=fc.FILLET_R_UM)
    log = buf.getvalue()
    goal = [tuple(r["corner"]["p"]) for r in want]
    wrong = [(vid, p) for vid, p, ok in sheet.fillet_calls
             if p is None or not any(math.dist(p, g) < 1e-6 for g in goal)]
    landed = set(goal) & {tuple(p) for _, p, ok in sheet.fillet_calls if ok and p is not None}
    msg = (f"done={done} failed={failed}/{len(targets)}，"
           f"fillet 调用 {len(sheet.fillet_calls)} 次，其中 {len(wrong)} 次落在非目标顶点，"
           f"真正倒到的目标 {len(landed)}/{len(want)}。")
    if wrong:
        msg += f" 误倒例：{[tuple(round(c, 3) for c in p) for _, p in wrong[:3] if p]}"
    skips = [ln for ln in log.splitlines() if "跳过" in ln or "未倒" in ln or "FAILED" in ln]
    if skips:
        msg += " 例：" + " | ".join(skips[:3])
    return dict(done=done, failed=failed, n=len(want), wrong=wrong, landed=landed,
                res=res, msg=msg)


def _assert_all_on_target(o, expect_failed: int = 0):
    m = o["msg"]
    assert not o["wrong"], m
    assert o["done"] == o["n"] and o["failed"] == expect_failed, m
    assert len(o["landed"]) == o["n"], m


def test_renderer_fillets_the_target_vertex_with_reversed_vertex_ids():
    """模拟 PyAEDT 0.26.x / AEDT 2023.1：vertices 相对 vertex_positions 倒序。"""
    _assert_all_on_target(_run_renderer(reverse_ids=True))


def test_renderer_fillets_the_target_vertex_with_forward_vertex_ids():
    """对照：顶点 id 正序时同样必须全部倒在目标顶点上。"""
    _assert_all_on_target(_run_renderer(reverse_ids=False))


def test_renderer_pick_tolerance_is_0p5um():
    """容差守卫：一个只在非目标真角 1.0 µm 处的假目标必须被拒（计 1 个失败），
    不得去倒那个非目标真角。容差放宽到 2 µm 就会倒错 → 本例失败。"""
    d = fc.load_json(_jsons()[0])
    res = fc.resolve_targets(d)
    goal = [r["corner"]["p"] for r in res["rows"] if r["status"] == "resolved"]
    # 找一个离所有目标都远、两侧直边都够长的非目标真角
    pick = None
    for c in fc.true_corners(res["ground"]):
        if (min(math.dist(c["p"], g) for g in goal) > 50 and abs(c["turn"]) > 30
                and c["run_next"] > 5 and c["run_prev"] > 5):
            pick = c
            break
    assert pick is not None, "找不到可用的非目标真角"
    bogus = pick["along"](1.0)
    o = _run_renderer(reverse_ids=True, extra_targets=[bogus])
    hit = [p for _, p in o["wrong"] if p and math.dist(p, pick["p"]) < 1e-6]
    assert not hit, (f"距非目标真角 {tuple(round(v, 3) for v in pick['p'])} 1.0 µm 的假目标"
                     f"被倒到了该真角上（容差 > 0.5 µm？）。" + o["msg"])
    _assert_all_on_target(o, expect_failed=1)


def test_renderer_angle_filter_skips_tangent_point_closer_than_corner():
    """角度守卫：每个目标的直边上、比真顶点更近目标处放一个共线（≈180°）干扰点，
    渲染器必须跳过它、仍倒在 0.3 µm 外的真顶点上。关掉 170° 过滤就会倒错 → 本例失败。"""
    o = _run_renderer(reverse_ids=True, decoy_um=0.25)
    n_dec = sum(1 for r in o["res"]["rows"] if r.get("decoy"))
    assert n_dec >= 40, f"只给 {n_dec} 个目标放上了干扰点，用例太弱"
    _assert_all_on_target(o)


def test_renderer_reselect_when_ids_renumbered_after_each_fillet():
    """每倒一次，全部顶点换成新 id：重选分支仍须 66/66 倒在目标上。"""
    _assert_all_on_target(_run_renderer(reverse_ids=True, id_mode="renumber_fresh",
                                        with_primitives=True))


def test_renderer_reselect_when_same_ids_reassigned_after_each_fillet():
    """每倒一次，同一批 id 重新分给别的顶点（AEDT 未承诺不这样做）：
    重选必须按实时坐标 + 170° 过滤，仍须 66/66 倒在目标上、零误倒。"""
    _assert_all_on_target(_run_renderer(reverse_ids=True, id_mode="permute",
                                        with_primitives=True))


if __name__ == "__main__":
    run_as_script(globals(), "地面倒角目标（离线）")
