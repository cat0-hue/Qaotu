# -*- coding: utf-8 -*-
"""步骤 1：导出层不再做建模补丁（设计机，不连 AEDT）。

只检查新路径 ``export_netlist``：不得 unary_union 预合并总线+支节、
不得 Shapely 预倒 A/B、空气桥须是 seed+个数而不是只有世界坐标、
端口须是公式/针脚声明而不是只有烤熟四边形。

A/B 1.5 µm 倒角落点仍待定，本文件不指定方案。

用法（仓库根目录）::

    PYTHONPATH=.. python src/tests/test_export_no_modeling.py
"""
from __future__ import annotations

from Qaotu.src.tests.arch_hooks import (
    assembled_design,
    assert_export_ab_not_shapely_prefilleted,
    assert_new_export_avoids_modeling_patches,
    bridges_are_seed_counts,
    export_netlist,
    has_separate_stub_and_bus,
    ports_are_formulas,
    run_as_script,
    unary_union_violations,
)


def test_export_does_not_unary_union_bus_pf():
    """新路径导出不得把总线+支节 unary_union 成预合并 bus_pf。"""
    assert_new_export_avoids_modeling_patches()
    design = assembled_design()
    data = export_netlist(design)
    assert has_separate_stub_and_bus(data), (
        "export_netlist 输出仍只有预合并金属，看不到可拼接的总线与支节"
    )


def test_unary_union_only_allowed_in_merge_etches():
    """unary_union 只许出现在 P1 的 merge_etches；金属预合并仍被拒。"""
    assert unary_union_violations(
        "def export_netlist(design):\n    return unary_union(design.polys)\n"
    ), "导出入口里的 unary_union（金属预合并）必须仍被门禁拒绝"
    assert not unary_union_violations(
        "def merge_etches(instances, hygiene):\n    return unary_union(instances)\n"
    ), "合并负片函数里的 unary_union 是 P1 允许的唯一位置"
    assert_new_export_avoids_modeling_patches()


def test_export_does_not_shapely_fillet_ab():
    """新路径不得用 Shapely 预倒 A/B 角当作倒角已完成。落点方案不在本步选定。"""
    assert_new_export_avoids_modeling_patches()
    design = assembled_design()
    data = export_netlist(design)
    assert_export_ab_not_shapely_prefilleted(data, design)


def test_bridges_are_seeds_and_counts_not_only_world_xy():
    """空气桥须给出自由区间 + seed + 个数（及 keep-out），不能只有世界 (xc, yc)。"""
    data = export_netlist(assembled_design())
    assert bridges_are_seed_counts(data), (
        "bridges 须是 seed + 个数 + 节距/区间，而不是只烤 571 个世界坐标点"
    )


def test_ports_are_formulas_not_baked_quads_only():
    """端口须按针脚/公式声明，不能只有烤熟四边形。"""
    data = export_netlist(assembled_design())
    assert ports_are_formulas(data), (
        "ports 须带 attach/pin/formula（宽、缝、取向或表达式），"
        "不能只给烤熟 quad"
    )


if __name__ == "__main__":
    run_as_script(globals())
