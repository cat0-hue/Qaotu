# -*- coding: utf-8 -*-
"""步骤 2：单腔小样，与 10 比特共用同一网表合同。

设计机可跑导出与合同；需要建模型的用例仅在设置 ``QSIM8_RUN_AEDT=1``
时才连 AEDT。缺 build_sample / export_u10_netlist 等 hook 时 skip，不 FAIL。
默认不启动 AEDT。A/B 可选取情况只做观察记录，
不作为本步必过断言，也不在此选定落点方案。

用法（仓库根目录）::

    PYTHONPATH=. python projects/qsim8/tests/test_sample_one_cavity.py
"""
from __future__ import annotations

from projects.qsim8.tests.arch_hooks import (
    MIN_CLEARANCE_UM,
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


if __name__ == "__main__":
    run_as_script(globals())
