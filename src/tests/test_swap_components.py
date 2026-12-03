# -*- coding: utf-8 -*-
"""步骤 2：换一两个组件后，仍共用同一套导出层和渲染器。

换哪 1–2 个组件由实现时再定，本文件不预先指定。PF A/B 已定为 AEDT 内倒 1.5 µm：
换组件后若仍有 PF 支节，A/B 照样须是网表尖角、计划特征类。
若换组件改了拓扑，只要求同一套导出/渲染仍能跑通并满足合同，
不要求倒角计数仍等于 66。缺 build_swapped hook 时 skip，不 FAIL。

用法（仓库根目录）::

    PYTHONPATH=.. python src/tests/test_swap_components.py
"""
from __future__ import annotations

from Qaotu.src.exporters import export_ir
from Qaotu.src.tests.arch_hooks import (
    HookMissing,
    _feature_class_items,
    _netlist_n_units_stubs,
    assert_already_radiused_per_feature,
    assert_netlist_pf_ab_sharp,
    assert_plan_feature_fillets,
    assert_plan_fillets_pf_ab,
    assert_render_order,
    splice_decl,
    MIN_CLEARANCE_UM,
    assert_clean_netlist_contract,
    assert_uses_export_netlist,
    collapse_pseudo_edges,
    export_swapped_netlist,
    fixture_23deg_short_edge,
    has_edge_near,
    minimum_clearance_um,
    plan_netlist,
    render_entry,
    require_export_netlist,
    run_as_script,
    skip_if_missing,
)

from Qaotu.src.tests import arch_hooks as _ah


def export_swapped_netlist(*args, **kwargs):
    """几何/合同门禁用旧轮廓路径；默认图元面由 flip 套件覆盖。"""
    kwargs.setdefault("flip_primitives", False)
    return _ah.export_swapped_netlist(*args, **kwargs)


def _require_swapped_exporter():
    fn = getattr(export_ir, "export_swapped_netlist", None)
    if not callable(fn):
        raise HookMissing(
            "缺少 hook: export_ir.export_swapped_netlist 或 assemble.build_swapped。"
            "换哪 1–2 个组件由实现时再定，测试不预先指定。"
        )
    return fn


def test_swapped_design_uses_same_exporter():
    """换组件后仍调用同一份 exporters/export_ir.py（同一入口、同一网表合同）。"""
    require_export_netlist()
    fn = skip_if_missing(_require_swapped_exporter)
    assert_uses_export_netlist(fn, "export_swapped_netlist")
    data = skip_if_missing(export_swapped_netlist)
    assert_clean_netlist_contract(data)


def test_swapped_design_uses_same_renderer():
    """换组件后的网表仍由同一份 build_hfss.py 渲染，不另写渲染器。"""
    data = skip_if_missing(export_swapped_netlist)
    bh, name, fn = render_entry()
    assert bh.__file__ and str(bh.__file__).endswith("build_hfss.py"), (
        f"渲染入口须是 out/build_hfss.py，实际 {getattr(bh, '__file__', bh)}"
    )
    plan = plan_netlist(data)
    assert isinstance(plan, dict)
    assert name in {"render_netlist", "build_from_netlist", "plan_netlist"}
    assert_render_order(plan)
    assert_plan_feature_fillets(plan)
    # 计划里的倒角类须覆盖网表声明的全部特征类（换组件不得让某类静默丢失）
    sp = splice_decl(data)
    declared = {str(it.get("class")) for it in _feature_class_items(
        sp.get("fillet_features") or sp.get("fillet_classes") or sp.get("fillet"))}
    planned = {str(it.get("class")) for it in _feature_class_items(plan.get("fillet") or {})}
    assert declared <= planned, f"计划漏了特征类 {declared - planned}"
    if _netlist_n_units_stubs(data)[1]:
        assert_plan_fillets_pf_ab(plan)


def test_swapped_design_ab_and_already_radiused():
    """换组件后：already_radiused 仍按特征判；有 PF 支节则 A/B 在网表里是尖角。"""
    data = skip_if_missing(export_swapped_netlist)
    assert_already_radiused_per_feature(data)
    if _netlist_n_units_stubs(data)[1]:
        assert_netlist_pf_ab_sharp(data)


def test_swapped_design_passes_contract_and_clearance():
    """换组件后的网表通过合同；卫生后 minimum_clearance > 1 µm；若仍有 23° 短边则规则仍适用。"""
    data = skip_if_missing(export_swapped_netlist)
    assert_clean_netlist_contract(data)
    gap = skip_if_missing(minimum_clearance_um, data, stage="after_hygiene")
    assert gap > MIN_CLEARANCE_UM, (
        f"换组件后 after_hygiene 的 minimum_clearance = {gap} µm，须 > {MIN_CLEARANCE_UM} µm"
    )
    poly, _edge, length = fixture_23deg_short_edge()
    cleaned = collapse_pseudo_edges(poly)
    assert has_edge_near(cleaned, length, tol=0.2), (
        "23° 短边卫生规则在换组件后仍须适用（阈值与坍缩函数是共用的）"
    )



def test_swapped_render_corner_precision():
    """换组件（PF 2 支节 + u0 大 Moat）：同 test_u10_render_corner_precision，在卫生后几何上查角点 ≤0.02、切点 ≤0.05 µm。
    基准：u10 旧 JSON 里参数完全相同的实例 / 支节上的角点按放置平移；Cbit C/D 用 QM 构造按放置变换
    （见 corner_precision.mapped_reference_rows / apply_cbit_reference）。"""
    import json as _json
    from Qaotu.src.tests import arch_hooks as _ah
    from Qaotu.src.tests import corner_precision as cp
    data = _ah.skip_if_missing(_ah.export_swapped_netlist)
    u10 = _ah.skip_if_missing(_ah.export_u10_netlist)
    rows, missing = cp.mapped_reference_rows(data, u10)
    assert not missing, f"这些实例/支节在 u10 基准里没有同参数的对应：{missing}"
    res = cp.assert_corner_precision(cp.netlist_ground(data), rows,
                                     f"换组件（PF 2 支节 + u0 大 Moat）（build_hfss {cp.renderer_md5()}）")
    print("      " + cp.format_report(res).replace("\n", "\n      "))


def test_swapped_hygiene_keeps_straight_edge_endpoints():
    """换组件（PF 2 支节 + u0 大 Moat）：卫生步骤后，相邻直边 ≥3 µm 的顶点一个不少。"""
    from Qaotu.src.tests import arch_hooks as _ah
    from Qaotu.src.tests import corner_precision as cp
    data = _ah.skip_if_missing(_ah.export_swapped_netlist)
    probs, n_rings, n_anchor = cp.hygiene_anchor_problems(data)
    assert not probs, (f"build_hfss {cp.renderer_md5()} 删了 {len(probs)} 个直边端点"
                       f"（{n_rings} 环 / {n_anchor} 锚点）：" + "; ".join(probs[:5]))


def test_swapped_cd_corner_vs_analytic():
    """[独立门禁] 换组件（PF 2 支节 + u0 大 Moat）：Cbit C/D 卫生后真顶点离解析点（u10 fillet_targets 按同参数实例平移，并与 QM 解析点核对）
    ≤ 0.0212 + 0.005 µm。"""
    from Qaotu.src.tests import arch_hooks as _ah
    from Qaotu.src.tests import corner_precision as cp
    data = _ah.skip_if_missing(_ah.export_swapped_netlist)
    u10 = _ah.skip_if_missing(_ah.export_u10_netlist)
    rows, missing = cp.mapped_reference_rows(data, u10)
    assert not missing, missing
    cp.assert_analytic_cd(data, rows, f"换组件（PF 2 支节 + u0 大 Moat）（build_hfss {cp.renderer_md5()}）")


def test_swapped_cbit_hygiene_start_direction_invariance():
    """换组件（PF 2 支节 + u0 大 Moat）：每颗 Cbit 负片环 40 起点 × 两向走卫生步骤，两两 Hausdorff ≤ 2e-3 µm。"""
    from Qaotu.src.tests import arch_hooks as _ah
    from Qaotu.src.tests import corner_precision as cp
    data = _ah.skip_if_missing(_ah.export_swapped_netlist)
    cp.assert_start_invariance(data, f"换组件（PF 2 支节 + u0 大 Moat）（build_hfss {cp.renderer_md5()}）")


if __name__ == "__main__":
    run_as_script(globals())
