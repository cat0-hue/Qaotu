# -*- coding: utf-8 -*-
"""步骤 1：渲染端构造计划（不连 AEDT）。

``out/build_hfss.plan_netlist`` 须能在没有绝对 ``fillet_targets`` 的情况下
读入网表，按 splice 合并顺序生成计划：先减再两两 unite，再沿边倒 1.5 µm，
排除 already_radiused；几何用构造段而不是只有烤熟折线。

用法（仓库根目录）::

    PYTHONPATH=. python projects/qsim8/tests/test_render_plan.py
"""
from __future__ import annotations

from projects.qsim8.tests.arch_hooks import (
    assert_already_radiused_excluded,
    assert_constructive_geometry,
    assert_plan_unites_stub_bus_ground,
    assert_render_order,
    export_netlist,
    has_absolute_fillet_targets_contract,
    load_build_hfss,
    plan_netlist,
    run_as_script,
)


def test_renderer_loads_netlist_without_fillet_targets():
    """渲染器加载网表不得依赖绝对 fillet_targets。"""
    data = export_netlist()
    assert not has_absolute_fillet_targets_contract(data)
    bh = load_build_hfss()
    # load() 现行实现要求 meta/chips/objects；新路径应能接受干净网表
    if hasattr(bh, "load_netlist"):
        # 若实现提供 load_netlist，用它；否则 plan_netlist 自己负责读取
        loaded = bh.load_netlist(data) if callable(getattr(bh, "load_netlist")) else data
    else:
        loaded = data
    plan = plan_netlist(loaded if isinstance(loaded, dict) else data)
    assert isinstance(plan, dict)


def test_render_plan_follows_splice_merge_order():
    """计划顺序：subtract → 两两 unite → 沿边倒角，然后才是端口和空气桥。"""
    data = export_netlist()
    plan = plan_netlist(data)
    assert_render_order(plan)
    assert_plan_unites_stub_bus_ground(plan, data)


def test_constructive_plan_uses_segments_not_only_baked_polylines():
    """构造式计划使用段/相对坐标系，而不是只重放烤熟折线。"""
    data = export_netlist()
    plan = plan_netlist(data)
    assert_constructive_geometry(plan, data)


def test_already_radiused_edges_excluded_from_post_fillet():
    """源层已倒圆的边（25 µm 路径半径、支节 R、颈金属等）不得再被 1.5 µm 后倒角。"""
    data = export_netlist()
    plan = plan_netlist(data)
    assert_already_radiused_excluded(plan)


if __name__ == "__main__":
    run_as_script(globals())
