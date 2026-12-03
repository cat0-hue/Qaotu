# -*- coding: utf-8 -*-
"""步骤 2：单腔小样，与 10 比特共用同一网表合同。

设计机可跑导出与合同；需要建模型的用例仅在设置 ``QSIM8_RUN_AEDT=1``
时才连 AEDT。缺 build_sample / export_u10_netlist 等 hook 时 skip，不 FAIL。
默认不启动 AEDT。PF A/B 已由用户 11-24 定为 AEDT 内按特征类倒 1.5 µm：
小样若带对接支节，A/B 须在网表里是尖角、在计划里列为特征类，倒角数 = 5N+4n+2n。

用法（仓库根目录）::

    PYTHONPATH=.. python src/tests/test_sample_one_cavity.py
"""
from __future__ import annotations

from Qaotu.src.tests.arch_hooks import (
    MIN_CLEARANCE_UM,
    _feature_class_items,
    _netlist_n_units_stubs,
    assert_already_radiused_per_feature,
    assert_netlist_pf_ab_sharp,
    assert_plan_fillets_pf_ab,
    assert_real_tip_short_edges_kept,
    assert_step2_fillet_classes,
    assert_butt_join_no_overlap,
    assert_clean_netlist_contract,
    assert_plan_feature_fillets,
    assert_plan_seed_duplicate,
    assert_plan_unites_stub_bus_ground,
    assert_render_order,
    build_sample,
    collapse_pseudo_edges,
    export_sample_netlist,
    export_u10_netlist,
    fixture_23deg_short_edge,
    has_edge_near,
    minimum_clearance_um,
    plan_netlist,
    render_in_aedt,
    run_as_script,
    skip_if_missing,
    skip_live_aedt,
    splice_decl,
)

from Qaotu.src.tests import arch_hooks as _ah


def export_sample_netlist(*args, **kwargs):
    """几何门禁用旧轮廓路径；默认图元面由 flip 套件覆盖。"""
    kwargs.setdefault("flip_primitives", False)
    return _ah.export_sample_netlist(*args, **kwargs)


def test_sample_exports_with_same_contract():
    """单腔 + 一段总线（可含一对对接支节）的网表通过同一合同，与 10 比特同一格式。"""
    sample = skip_if_missing(export_sample_netlist)
    assert_clean_netlist_contract(sample)
    u10 = skip_if_missing(export_u10_netlist)
    assert_clean_netlist_contract(u10)
    s_keys = set(splice_decl(sample))
    u_keys = set(splice_decl(u10))

    def kinds(keys):
        k = set()
        if keys & {"merge_groups", "merge_order", "groups"}:
            k.add("merge")
        if keys & {"fillet_features", "fillet_classes", "fillet"}:
            k.add("fillet")
        if keys & {"keepouts", "keep_outs"}:
            k.add("keepouts")
        if keys & {"seed_cs", "seeds", "bridges"}:
            k.add("seed")
        return k

    assert kinds(s_keys) == kinds(u_keys), (
        f"小样与 10 比特须共用同一 splice 合同类别: "
        f"sample={kinds(s_keys)} u10={kinds(u_keys)}"
    )

    def classes(d):
        sp = splice_decl(d)
        return {str(it.get("class")) for it in _feature_class_items(
            sp.get("fillet_features") or sp.get("fillet_classes") or sp.get("fillet"))}

    extra = classes(sample) - classes(u10)
    assert not extra, f"小样的倒角特征类须是 10 比特的子集（同一套类），多出 {extra}"
    n_units, _ = _netlist_n_units_stubs(sample)
    assert n_units == 1, f"小样应只有 1 个腔，网表 n_units={n_units}"


def test_sample_butt_join_unites_in_aedt():
    """源层对头拼接后，渲染计划按声明 unite；建模机设置 QSIM8_RUN_AEDT=1 时再确认实际 unite。"""
    design = skip_if_missing(build_sample)
    assert_butt_join_no_overlap(design)
    data = skip_if_missing(export_sample_netlist)
    plan = plan_netlist(data)
    assert_render_order(plan)
    assert_plan_unites_stub_bus_ground(plan, data)
    if skip_live_aedt("小样支节–总线对接后的实际 unite 请在建模机上跑。"):
        return
    result = render_in_aedt(data)
    if isinstance(result, dict):
        failures = result.get("failures") or result.get("errors") or []
        assert result.get("unite_ok", True) and not failures, (
            f"AEDT 未能按声明 unite: {result}"
        )


def test_sample_fillet_along_edges_and_seed_bridges():
    """小样 unite 后按特征类沿边倒 1.5 µm，一段上的种子桥可 DuplicateAlongLine。"""
    data = skip_if_missing(export_sample_netlist)
    plan = plan_netlist(data)
    assert_plan_feature_fillets(plan)
    assert_plan_seed_duplicate(plan)
    # 计数与 10 比特同一公式 5N+4n+2n（N=1；n=小样里的支节数，可为 0）
    assert_step2_fillet_classes(data, u10=False)
    assert_already_radiused_per_feature(data)
    if _netlist_n_units_stubs(data)[1]:
        assert_netlist_pf_ab_sharp(data)
        assert_plan_fillets_pf_ab(plan)
    if skip_live_aedt("小样沿边倒角与种子桥复制请在建模机上跑。"):
        return
    result = render_in_aedt(data)
    if isinstance(result, dict):
        assert result.get("fillet_ok", True), f"小样沿边倒角失败: {result}"
        assert result.get("bridges_ok", True), f"小样种子桥 DuplicateAlongLine 失败: {result}"


def test_sample_hygiene_keeps_23deg_edge_and_clearance():
    """小样塌缩不删约 3.5 µm 的 23° 短边；minimum_clearance > 1 µm。"""
    data = skip_if_missing(export_sample_netlist)
    poly, _edge, length = fixture_23deg_short_edge()
    cleaned = collapse_pseudo_edges(poly)
    assert has_edge_near(cleaned, length, tol=0.2), (
        "小样卫生不得删除约 3.5 µm 的 23° 短边"
    )
    assert_real_tip_short_edges_kept()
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



def test_sample_render_corner_precision():
    """小样（一个腔）：同 test_u10_render_corner_precision，在卫生后几何上查角点 ≤0.02、切点 ≤0.05 µm。
    基准：u10 旧 JSON 里参数完全相同的实例 / 支节上的角点按放置平移；Cbit C/D 用 QM 构造按放置变换
    （见 corner_precision.mapped_reference_rows / apply_cbit_reference）。"""
    import json as _json
    from Qaotu.src.tests import arch_hooks as _ah
    from Qaotu.src.tests import corner_precision as cp
    data = _ah.skip_if_missing(_ah.export_sample_netlist)
    u10 = _ah.skip_if_missing(_ah.export_u10_netlist)
    rows, missing = cp.mapped_reference_rows(data, u10)
    assert not missing, f"这些实例/支节在 u10 基准里没有同参数的对应：{missing}"
    res = cp.assert_corner_precision(cp.netlist_ground(data), rows,
                                     f"小样（一个腔）（build_hfss {cp.renderer_md5()}）")
    print("      " + cp.format_report(res).replace("\n", "\n      "))


def test_sample_hygiene_keeps_straight_edge_endpoints():
    """小样（一个腔）：卫生步骤后，相邻直边 ≥3 µm 的顶点一个不少。"""
    from Qaotu.src.tests import arch_hooks as _ah
    from Qaotu.src.tests import corner_precision as cp
    data = _ah.skip_if_missing(_ah.export_sample_netlist)
    probs, n_rings, n_anchor = cp.hygiene_anchor_problems(data)
    assert not probs, (f"build_hfss {cp.renderer_md5()} 删了 {len(probs)} 个直边端点"
                       f"（{n_rings} 环 / {n_anchor} 锚点）：" + "; ".join(probs[:5]))


def test_sample_cd_corner_vs_analytic():
    """[独立门禁] 小样（一个腔）：Cbit C/D 卫生后真顶点离解析点（u10 fillet_targets 按同参数实例平移，并与 QM 解析点核对）
    ≤ 0.0212 + 0.005 µm。"""
    from Qaotu.src.tests import arch_hooks as _ah
    from Qaotu.src.tests import corner_precision as cp
    data = _ah.skip_if_missing(_ah.export_sample_netlist)
    u10 = _ah.skip_if_missing(_ah.export_u10_netlist)
    rows, missing = cp.mapped_reference_rows(data, u10)
    assert not missing, missing
    cp.assert_analytic_cd(data, rows, f"小样（一个腔）（build_hfss {cp.renderer_md5()}）")


def test_sample_cbit_hygiene_start_direction_invariance():
    """小样（一个腔）：每颗 Cbit 负片环 40 起点 × 两向走卫生步骤，两两 Hausdorff ≤ 2e-3 µm。"""
    from Qaotu.src.tests import arch_hooks as _ah
    from Qaotu.src.tests import corner_precision as cp
    data = _ah.skip_if_missing(_ah.export_sample_netlist)
    cp.assert_start_invariance(data, f"小样（一个腔）（build_hfss {cp.renderer_md5()}）")


if __name__ == "__main__":
    run_as_script(globals())
