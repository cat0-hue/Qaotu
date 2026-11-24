# -*- coding: utf-8 -*-
"""步骤 2：换一两个组件后，仍共用同一套导出层和渲染器。

换哪 1–2 个组件由实现时再定，本文件不预先指定。不选定 A/B 倒角落点。
若换组件改了拓扑，只要求同一套导出/渲染仍能跑通并满足合同，
不要求倒角计数仍等于 66。缺 build_swapped hook 时 skip，不 FAIL。

用法（仓库根目录）::

    PYTHONPATH=. python projects/qsim8/tests/test_swap_components.py
"""
from __future__ import annotations

from projects.qsim8 import export_ir
from projects.qsim8.tests.arch_hooks import (
    HookMissing,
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


def _require_swapped_exporter():
    fn = getattr(export_ir, "export_swapped_netlist", None)
    if not callable(fn):
        raise HookMissing(
            "缺少 hook: export_ir.export_swapped_netlist 或 assemble.build_swapped。"
            "换哪 1–2 个组件由实现时再定，测试不预先指定。"
        )
    return fn


def test_swapped_design_uses_same_exporter():
    """换组件后仍调用同一份 export_ir.py（同一入口、同一网表合同）。"""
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


if __name__ == "__main__":
    run_as_script(globals())
