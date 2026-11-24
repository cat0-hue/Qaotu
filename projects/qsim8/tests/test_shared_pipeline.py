# -*- coding: utf-8 -*-
"""步骤 2：小样、10 比特复刻、换组件走同一导出入口和同一渲染入口。

差别只在网表实例，不另写导出或渲染器。PF A/B 按用户决定在 AEDT 内倒，三者处理一致。
缺 build_sample / build_swapped / export_u10_netlist 时 skip，不 FAIL。

用法（仓库根目录）::

    PYTHONPATH=. python projects/qsim8/tests/test_shared_pipeline.py
"""
from __future__ import annotations

from projects.qsim8 import export_ir
from projects.qsim8.tests.arch_hooks import (
    HookMissing,
    _netlist_n_units_stubs,
    assert_already_radiused_per_feature,
    assert_netlist_pf_ab_sharp,
    assert_plan_fillets_pf_ab,
    assert_clean_netlist_contract,
    assert_uses_export_netlist,
    export_sample_netlist,
    export_swapped_netlist,
    export_u10_netlist,
    load_build_hfss,
    plan_netlist,
    render_entry,
    require_export_netlist,
    run_as_script,
    skip_if_missing,
    splice_decl,
)


def _named(attr, label):
    fn = getattr(export_ir, attr, None)
    if not callable(fn):
        raise HookMissing(
            f"缺少 hook: export_ir.{attr}（{label}）。"
            "步骤 2 开工后再提供；不要把默认 export_netlist 冒充成该入口。"
        )
    return fn


def test_sample_u10_and_swapped_share_entry_points():
    """小样、10 比特、换组件后的设计走同一导出入口和同一渲染入口，差别只在网表实例。"""
    require_export_netlist()
    sample_fn = skip_if_missing(_named, "export_sample_netlist", "小样")
    u10_fn = skip_if_missing(_named, "export_u10_netlist", "10 比特复刻")
    swapped_fn = skip_if_missing(_named, "export_swapped_netlist", "换组件")
    assert_uses_export_netlist(sample_fn, "export_sample_netlist")
    assert_uses_export_netlist(u10_fn, "export_u10_netlist")
    assert_uses_export_netlist(swapped_fn, "export_swapped_netlist")

    sample = skip_if_missing(export_sample_netlist)
    u10 = skip_if_missing(export_u10_netlist)
    swapped = skip_if_missing(export_swapped_netlist)
    for label, data in (("sample", sample), ("u10", u10), ("swapped", swapped)):
        assert_clean_netlist_contract(data)
        splice_decl(data)

    bh, name, _fn = render_entry()
    assert bh.__file__ and str(bh.__file__).endswith("build_hfss.py")
    plans = [plan_netlist(sample), plan_netlist(u10), plan_netlist(swapped)]
    assert all(isinstance(p, dict) for p in plans)
    assert name in {"render_netlist", "build_from_netlist", "plan_netlist"}
    bh2 = load_build_hfss()
    assert bh2.__file__ == bh.__file__
    # 同一渲染器 ⇒ 三份计划的步骤顺序与倒角/空气桥方法一致，只是实例不同
    orders = [tuple(p.get("order") or ()) for p in plans]
    assert len(set(orders)) == 1, f"三份计划的步骤顺序不同：{orders}"
    methods = {(str((p.get("fillet") or {}).get("method")),
                str((p.get("bridges") or {}).get("method"))) for p in plans}
    assert len(methods) == 1, f"三份计划的倒角/空气桥方法不同：{methods}"
    for label, data, p in (("sample", sample, plans[0]), ("u10", u10, plans[1]),
                           ("swapped", swapped, plans[2])):
        assert_already_radiused_per_feature(data)
        if _netlist_n_units_stubs(data)[1]:
            assert_netlist_pf_ab_sharp(data)
            assert_plan_fillets_pf_ab(p)


if __name__ == "__main__":
    run_as_script(globals())
