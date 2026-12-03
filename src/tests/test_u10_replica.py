# -*- coding: utf-8 -*-
"""步骤 2：直接复刻用户这份 10 比特。

桥 571（逐段：feed_L/R 各 21、feed_M 135、四支节各 56、每腔 4+3+4+6）、
倒角特征类 74（= 5N+4n 的 66 + PF A/B 2n 的 8；A/B 由用户 11-24 定为 AEDT 内沿边倒 1.5 µm，
导出端不预倒，网表里是尖角）、already_radiused 按特征判、间隙（参考几何倒角后 > 1 µm）、
真实 23° 尖角 ≈3.46 µm 短边保留、端口、对象数含义（72 JSON / 58 / 1771 AEDT）、
与旧路径交付 JSON 的几何等价（地面 / 盒子 / metal·etch 对称差 / 571 桥座逐座 / Q 片包围盒）、
按腔独立倒角、建模机无 QM 交付包。
本文件属于步骤 2 验收：缺 ``export_u10_netlist`` / ``build_u10`` hook 时 skip，
以免步骤 1 期间因 571 复刻倒逼改布桥，或让部分用例提前绿。
需要建模型的部分仅在 ``QSIM8_RUN_AEDT=1`` 时连 AEDT。默认不启动 AEDT。
PF A/B 已定（AEDT 内倒），不再 pending；Cbit 颈部 A/B 仍在几何侧（already_radiused）。

用法（仓库根目录）::

    PYTHONPATH=.. python src/tests/test_u10_replica.py
"""
from __future__ import annotations

from Qaotu.src.tests import arch_hooks as ah
from Qaotu.src.tests.arch_hooks import (
    MIN_CLEARANCE_UM,
    U10_FILLET_TOTAL,
    U10_FILLET_TOTAL_STEP2,
    U10_PORT_COUNT,
    assert_already_radiused_excluded,
    assert_already_radiused_per_feature,
    assert_netlist_pf_ab_sharp,
    assert_plan_fillets_pf_ab,
    assert_real_tip_short_edges_kept,
    assert_step2_fillet_classes,
    reference_clearance_um,
    assert_handoff_package_without_qm,
    assert_no_column_duplicate_after_fillet,
    assert_ports_formula_50ohm,
    assert_q_metal_not_united_with_ground,
    assert_u10_bridge_breakdown,
    assert_u10_fillet_count,
    collapse_pseudo_edges,
    export_u10_netlist,
    fixture_23deg_short_edge,
    handoff_netlist_path,
    has_edge_near,
    minimum_clearance_um,
    plan_netlist,
    render_in_aedt,
    run_as_script,
    skip_if_missing,
    skip_live_aedt,
)

import Qaotu.src.tests.arch_hooks as _ah


def export_u10_netlist(*args, **kwargs):
    """复刻几何门禁用旧轮廓路径；默认图元面由 flip 套件覆盖。"""
    kwargs.setdefault("flip_primitives", False)
    return _ah.export_u10_netlist(*args, **kwargs)


def test_u10_export_bridge_count_571():
    """按自由区间座数（网表 bridges.seeds[].n）逐段核对：feed_L/R 各 21、feed_M 135、
    stub1–4 各 56、每腔 res_run0–3 = 4+3+4+6；合计 571。失败信息列出每一段的差额。"""
    data = skip_if_missing(export_u10_netlist)
    assert_u10_bridge_breakdown(data)


def test_u10_fillet_feature_classes_122_with_pf_ab():
    """1.5 µm 倒角按特征类计数 122 = 82（5N+4n+2n AB+2n 尖端）+ 4N Cbit bar/圆凹角。

    66：每单元 短接端 2 + Cbit C/D 2 + 23° 尖角 1；每根支节 末端 2 + 基部 C/D 2。
    +8：PF T 结 A/B 金属角（AEDT 里沿边倒）。
    +8：支节金属尖端（缝隙末端与中心导体交界）。
    +40：每颗 Cbit 的 bar/圆 4 个凹角（cbit_bar_circle_concave），unite 后倒。
    """
    data = skip_if_missing(export_u10_netlist)
    assert_step2_fillet_classes(data)
    plan = plan_netlist(data)
    assert_already_radiused_excluded(plan)
    assert_plan_fillets_pf_ab(plan)
    assert U10_FILLET_TOTAL == 66 and U10_FILLET_TOTAL_STEP2 == 74


def test_u10_pf_ab_sharp_in_netlist():
    """导出端不预倒 A/B：网表里 A/B 是尖角真顶点，点位与旧路径（fillet_check.ab_points）逐点一致。"""
    import math
    from Qaotu.src.tests import fillet_check as fc
    data = skip_if_missing(export_u10_netlist)
    assert_netlist_pf_ab_sharp(data)
    js = fc.delivered_jsons()
    if js:
        got = sorted(ah.netlist_pf_ab_points(data))
        want = sorted(fc.ab_points(fc.load_json(js[0])))
        assert len(got) == len(want) == 8 and all(
            math.dist(a, b) < 1e-6 for a, b in zip(got, want)), (got, want)


def test_u10_already_radiused_is_per_feature():
    """already_radiused 按角/特征判：承载 1.5 µm 目标的实例/段不得整颗标 True。"""
    data = skip_if_missing(export_u10_netlist)
    assert_already_radiused_per_feature(data)


def test_u10_minimum_clearance():
    """卫生之后、倒角前后均 minimum_clearance > 1 µm；23° 短边保留且可倒 1.5 µm。"""
    data = skip_if_missing(export_u10_netlist)
    poly, _edge, length = fixture_23deg_short_edge()
    cleaned = collapse_pseudo_edges(poly)
    assert has_edge_near(cleaned, length, tol=0.2), "23° 短边须保留，且仍应能倒 1.5 µm"
    # 真实几何：10 个 23° 尖角处 ≈3.46 µm 首段短边卫生后仍在
    assert_real_tip_short_edges_kept()
    # 参考几何（fillet_check 精确切点，含 A/B）真正倒角后，各目标附近最小缝宽仍 > 1 µm
    ref = reference_clearance_um(include_ab=True)
    assert ref["n"] == U10_FILLET_TOTAL_STEP2 and ref["after"][0] > MIN_CLEARANCE_UM, ref
    for stage in ("after_hygiene", "before_fillet"):
        gap = minimum_clearance_um(data, stage=stage)
        assert gap > MIN_CLEARANCE_UM, (
            f"{stage} 的 minimum_clearance = {gap} µm，须 > {MIN_CLEARANCE_UM} µm"
        )
    try:
        gap = minimum_clearance_um(data, stage="after_fillet")
    except Exception:
        gap = None
        if skip_live_aedt("倒角后的 minimum_clearance 请在建模机上核。"):
            return
        result = render_in_aedt(data)
        if isinstance(result, dict) and "minimum_clearance_um" in result:
            gap = float(result["minimum_clearance_um"])
    if gap is not None:
        assert gap > MIN_CLEARANCE_UM, (
            f"after_fillet 的 minimum_clearance = {gap} µm，须 > {MIN_CLEARANCE_UM} µm"
        )


def test_u10_ports_objects_and_layers():
    """2 个 50 Ω 端口由公式落到 PF 命名端点；对象/层可对照现行职责；Q 层金属不与地 unite。"""
    data = skip_if_missing(export_u10_netlist)
    assert_ports_formula_50ohm(data, n=U10_PORT_COUNT)
    plan = plan_netlist(data)
    assert_q_metal_not_united_with_ground(data, plan)
    chips = data.get("chips") or {}
    names = {str(k).lower() for k in chips}
    assert any("c" in n for n in names) and any("q" in n for n in names), (
        f"须能对照 C/Q 两层归属，当前 chips={sorted(chips)}"
    )


def test_u10_object_count_meanings():
    """72 / 58 / 1771 三个数含义不同：72 是旧交付 JSON 的 objects 条数；
    AEDT 不建桥 58 = 72 − 21（20 根金属 + bus_pf 并进 ground_C_chip）+ 2 地面 + 2 端口面 + 3 实体
    （3 实体 + 55 面）；建桥 1771 = 58 + 3×571（AB_*_post 1142 实体、AB_*_plate 571 面；
    实体 1145、面 626）。571 取自网表 seeds。AEDT 实数由联机用例核对。"""
    from Qaotu.src.tests import fillet_check as fc
    data = skip_if_missing(export_u10_netlist)
    assert ah.U10_AEDT_SOLIDS_NOBRIDGE + ah.U10_AEDT_SHEETS_NOBRIDGE == ah.U10_AEDT_OBJECTS_NOBRIDGE
    assert (ah.U10_JSON_OBJECTS - ah.U10_JSON_UNITED_INTO_GROUND + 2 + 2 + 3
            == ah.U10_AEDT_OBJECTS_NOBRIDGE == 58)
    n_br = ah.bridge_total(data)
    assert n_br == ah.U10_BRIDGE_TOTAL, f"网表 seeds 座数 {n_br}，应为 571"
    assert ah.U10_AEDT_OBJECTS_NOBRIDGE + ah.U10_AEDT_PER_BRIDGE * n_br == ah.U10_AEDT_OBJECTS_BRIDGES == 1771
    assert ah.U10_AEDT_SOLIDS_NOBRIDGE + 2 * n_br == ah.U10_AEDT_SOLIDS_BRIDGES == 1145
    assert ah.U10_AEDT_SHEETS_NOBRIDGE + n_br == ah.U10_AEDT_SHEETS_BRIDGES == 626
    js = fc.delivered_jsons()
    if js:
        d = fc.load_json(js[0])
        assert len(d["objects"]) == ah.U10_JSON_OBJECTS, len(d["objects"])
        united = sum(1 for o in d["objects"] if o["chip"] == "C_chip"
                     and (o.get("unite_with") or o["name"] == "bus_pf"))
        assert united == ah.U10_JSON_UNITED_INTO_GROUND, united
        _assert_united_into_ground_matches_old(data, d)



def _united_into_ground(netlist: dict) -> set:
    out = set()
    for g in (netlist.get("splice") or {}).get("merge_groups") or []:
        mem = g.get("members") or []
        if "ground_C_chip" in mem:
            out |= {m for m in mem if m != "ground_C_chip"}
    return out


def _assert_united_into_ground_matches_old(netlist: dict, old: dict):
    """58 依赖"并进 C 地面"的成员与旧 JSON 一致：旧 unite_with=ground_C_chip 的 20 条
    （trace_uN_res / pad_uN_cbit）+ bus_pf（bus + stub1–4）↔ 网表含 ground_C_chip 的合并组成员
    （res_short_ground 的 uN_res、cbit_pad_ground 的 uN_cbit.pad、pf_metal）。按内容比，不按组名。"""
    import re
    exp = set()
    for o in old["objects"]:
        if o["chip"] != "C_chip":
            continue
        n = o["name"]
        if o.get("unite_with") == "ground_C_chip":
            m = re.fullmatch(r"trace_(u\d+)_res", n) or re.fullmatch(r"pad_(u\d+)_cbit", n)
            assert m, f"旧 JSON 并地对象名未识别：{n}"
            exp.add(f"{m.group(1)}_res" if n.startswith("trace_") else f"{m.group(1)}_cbit.pad")
        elif n == "bus_pf":
            exp |= {"bus", "stub1", "stub2", "stub3", "stub4"}
    got = _united_into_ground(netlist)
    assert got == exp, (f"并进 ground_C_chip 的成员与旧路径不一致：缺 {sorted(exp - got)}，"
                        f"多 {sorted(got - exp)}（58 = 72 − 21 + 7 依赖此项）")


# ---------------------------------------------------------------- 几何等价（Ex 复核 B1/T1）
# 计数和类全对、几何却变了（ground_plan 改成整片 die）会假绿；以下逐项对旧路径交付 JSON。
# 基准：out/u10_nb_bridges.json（可用 QSIM8_REF_JSON 覆盖）。容差见 geom_equiv 模块头。

def _equiv_inputs():
    from Qaotu.src.tests import geom_equiv as ge
    data = skip_if_missing(export_u10_netlist)
    if not ge.ref_json_path().is_file():
        raise ah.HookSkip(f"缺旧路径交付 JSON {ge.ref_json_path()}")
    return ge, data, ge.reference()


def test_u10_reference_json_is_user_design():
    """基准本身：C 地面 x ±30401.46、y −595..313；Q 地面 x ±14800、y −595..313（旧 export_ir 按几何裁）。"""
    ge, _, ref = _equiv_inputs()
    for chip, exp in (("C_chip", ge.EXPECT_C_GROUND), ("Q_chip", ge.EXPECT_Q_GROUND)):
        got = tuple(ref["chips"][chip]["ground"])
        assert all(abs(a - b) < 1e-3 for a, b in zip(got, exp)), f"{chip} 基准地面 {got} ≠ {exp}"


def test_u10_reference_source_is_old_json():
    """基准来源守卫：旧路径（meta.source 含 build_array）、有 objects[].rings、无网表字段、
    与 out/*_netlist.json 字节不同、与被测不是同一对象/同哈希。几何只取 rings（不取 arcfit segments）。"""
    ge, data, ref = _equiv_inputs()
    ge.assert_reference_source(ge.ref_json_path(), ref, data)


def test_u10_reference_frozen_and_pinned():
    """冻结基准 tests/fixtures/u10_nb_bridges.ref.json 的 md5 = REF_MD5；产品 out/u10_nb_bridges.json
    若存在必须仍是同一份（否则**失败**：test_fillet_live 等直接读 out/ 的用例基准会悄悄变）。
    QSIM8_REF_JSON 覆盖时只核冻结拷贝与产品文件，不管覆盖文件的 md5（它照样过来源守卫）。"""
    from Qaotu.src.tests import geom_equiv as ge
    assert ge.REF_FIXTURE.is_file(), f"缺冻结基准 {ge.REF_FIXTURE}"
    got = ge.file_md5(ge.REF_FIXTURE)
    assert got == ge.REF_MD5, f"冻结基准被改：md5={got} ≠ {ge.REF_MD5}"
    drift = ge.product_reference_drift()
    assert drift is None, drift
    """网表 chips.*.ground_plan_um 必须等于旧路径地面（不是整片 die）。"""
    ge, data, ref = _equiv_inputs()
    ge.assert_same_design(data, ref, only=("ground",))


def test_u10_substrate_airbox_match_old_path():
    """Base_Silicon / Flip_Silicon / airbox 的 (x0,y0,z0,dx,dy,dz) 按新旧两条路径各自的建体公式逐值相等。"""
    ge, data, ref = _equiv_inputs()
    ge.assert_same_design(data, ref, only=("boxes",))


def test_u10_metal_etch_symdiff_only_known_differences():
    """每片 metal / etch 并集的对称差只允许：8 处 PF A/B 尖角腹板（各 ≤0.513 µm²，在 A/B 点 2 µm 内）
    + simplify 细条（宽 ≤0.1 µm）。其余任何一块都红。"""
    ge, data, ref = _equiv_inputs()
    ge.assert_same_design(data, ref, only=("metal", "etch"))


def test_u10_bridge_seats_match_old_by_coordinate():
    """571 个桥座逐座按 (xc, yc) 对旧路径 bridges[]，偏差 ≤ 1e-3 µm。"""
    ge, data, ref = _equiv_inputs()
    ge.assert_same_design(data, ref, only=("seats",))


def test_u10_q_instance_bboxes_match_old():
    """抽 3 个 Q 片金属（Q_pad_u0_unit / C1_3_u5_unit / Q_pad_u9_unit）包围盒新旧一致（≤0.05 µm）；
    联机用例再用同一组期望值核对 AEDT 读回。"""
    ge, data, ref = _equiv_inputs()
    ge.assert_same_design(data, ref, only=("q_bbox",))


# ---------------------------------------------------------------- 送进 AEDT 的几何：倒角角点 / 切点精度
# 联机 A 遍：10 个 Cbit C/D 下角切点偏 0.0573 > 0.05。根因在渲染端卫生步骤
# （build_hfss.collapse_pseudo_edges 删了 y=−275 直边上的切点），不在网表文件。
# 门禁跑在卫生之后的几何上（corner_precision.netlist_ground），基准见 corner_precision 模块头。

def _cp_u10():
    from Qaotu.src.tests import corner_precision as cp
    data = skip_if_missing(export_u10_netlist)
    return cp, data


def test_u10_render_corner_precision():
    """74 个倒角目标：卫生后真顶点离期望角点 ≤0.02 µm、1.5 µm 倒角两切点离基准 ≤0.05 µm。
    失败信息按特征类列最差项、旧 JSON 自身偏差，并注明所用 build_hfss 的 md5。"""
    cp, data = _cp_u10()
    rows = cp.expected_rows_u10(data)
    res = cp.assert_corner_precision(cp.netlist_ground(data), rows,
                                     f"u10（build_hfss {cp.renderer_md5()}）")
    print("      " + cp.format_report(res).replace("\n", "\n      "))


def test_u10_hygiene_keeps_straight_edge_endpoints():
    """所有 local_contours sheet：卫生步骤后，相邻直边 ≥3 µm 的顶点（直边端点 / 切点）一个不少。"""
    cp, data = _cp_u10()
    probs, n_rings, n_anchor = cp.hygiene_anchor_problems(data)
    assert not probs, (f"build_hfss {cp.renderer_md5()} 卫生步骤删了 {len(probs)} 个直边端点"
                       f"（{n_rings} 环 / {n_anchor} 锚点）：\n  - " + "\n  - ".join(probs[:8]))


def test_u10_netlist_cbit_contours_match_qm_raw():
    """[非门禁] 卫生前：网表文件里每颗 Cbit 负片轮廓在 C/D 处与 QM 原始多边形逐点一致（≤1e-4 µm），
    即偏差不在网表文件里。"""
    cp, data = _cp_u10()
    probs = cp.cbit_raw_contour_problems(data)
    assert not probs, probs

def test_u10_no_column_duplicate_after_fillet():
    """十个腔长不同，倒角按腔独立识别，而不是倒完一颗再整列复制。"""
    data = skip_if_missing(export_u10_netlist)
    plan = plan_netlist(data)
    assert_no_column_duplicate_after_fillet(plan, data)


def test_u10_handoff_package_renders_without_qm():
    """建模机只拿 out/ 交付包（网表 + build_hfss.py 等）、没有 QM 也能复刻。"""
    # 先确认步骤 2 复刻入口已声明，再检查交付包；缺 hook 则 skip。
    skip_if_missing(export_u10_netlist)
    skip_if_missing(assert_handoff_package_without_qm)
    if skip_live_aedt("无 QM 交付包的实际建模请在建模机上跑。"):
        return
    import json
    data = json.loads(handoff_netlist_path().read_text(encoding="utf-8"))
    result = render_in_aedt(data)
    if isinstance(result, dict):
        failures = result.get("failures") or result.get("errors") or []
        assert not failures, f"交付包在无 QM 条件下渲染失败: {result}"



def test_u10_cd_corner_vs_analytic():
    """[独立门禁，不依赖锚点规则] 20 个 Cbit C/D 卫生后真顶点离 fillet_targets 解析点 ≤ 0.0212 + 0.005 µm。"""
    cp, data = _cp_u10()
    cp.assert_analytic_cd(data, cp.expected_rows_u10(data), f"u10（build_hfss {cp.renderer_md5()}）")


def test_u10_cbit_hygiene_start_direction_invariance():
    """每颗 Cbit 负片环：40 个起点 × 正反两向走卫生步骤，结果两两 Hausdorff ≤ 2e-3 µm，且不抛错。"""
    cp, data = _cp_u10()
    cp.assert_start_invariance(data, f"u10（build_hfss {cp.renderer_md5()}）")


if __name__ == "__main__":
    run_as_script(globals())
