# -*- coding: utf-8 -*-
"""步骤 1：硬编码建模补丁必须被根上替换，而不是绕过去。

九个用例对应计划第 4 节的补丁→替换表：预合并 bus_pf、Shapely 预倒角 +
绝对 fillet_targets、世界坐标空气桥、导出端 simplify/buffer 卫生。
A/B 落点仍待定，本文件只禁止把导出端 Shapely 预倒角当作已完成。

用法（仓库根目录）::

    PYTHONPATH=. python projects/qsim8/tests/test_patches_replaced.py
"""
from __future__ import annotations

from shapely.geometry import Polygon

from projects.qsim8.tests.arch_hooks import (
    assert_already_radiused_excluded,
    assert_export_ab_not_shapely_prefilleted,
    assert_hygiene_threshold_not_scattered_in_new_export,
    assert_new_export_avoids_modeling_patches,
    assert_plan_feature_fillets,
    assert_plan_hygiene_preboolean,
    assert_plan_seed_duplicate,
    assert_plan_unites_stub_bus_ground,
    assert_render_order,
    boundary_edge_lengths,
    bridges_are_seed_counts,
    collapse_pseudo_edges,
    export_netlist,
    fixture_23deg_short_edge,
    fixture_c1_sliver,
    fillet_contract_is_feature_classes,
    has_absolute_fillet_targets_contract,
    has_edge_near,
    has_separate_stub_and_bus,
    hygiene_threshold_um,
    plan_netlist,
    run_as_script,
)


def _both():
    data = export_netlist()
    plan = plan_netlist(data)
    return data, plan


def test_new_path_has_no_premerged_bus_pf():
    """替换「导出 unary_union 预合并 bus_pf」：新路径须保留可拼接的总线与支节。"""
    assert_new_export_avoids_modeling_patches()
    data, _plan = _both()
    assert has_separate_stub_and_bus(data), (
        "新路径仍只有预合并 bus_pf，补丁被绕过而不是被替换"
    )


def test_render_plan_unites_stub_bus_ground():
    """替换方案：渲染端按 splice 声明把支节、总线与地平面 unite。"""
    data, plan = _both()
    assert_render_order(plan)
    assert_plan_unites_stub_bus_ground(plan, data)


def test_new_path_has_no_shapely_prefillet_or_fillet_targets_contract():
    """替换「Shapely 预倒角 + 绝对 fillet_targets 契约」。A/B 落点不在此选定。"""
    assert_new_export_avoids_modeling_patches()
    data, _plan = _both()
    assert fillet_contract_is_feature_classes(data)
    assert not has_absolute_fillet_targets_contract(data), (
        "新路径仍把绝对 fillet_targets 当作倒角契约"
    )
    assert_export_ab_not_shapely_prefilleted(data)


def test_render_fillet_plan_uses_feature_classes():
    """替换方案：unite 之后按特征类沿边倒 1.5 µm，并排除 already_radiused。"""
    _data, plan = _both()
    assert_plan_feature_fillets(plan)
    assert_already_radiused_excluded(plan)


def test_new_path_bridges_are_not_baked_world_xy():
    """替换「571 座桥烤成世界 (xc, yc)」：须是自由区间 + seed + 个数。"""
    data, _plan = _both()
    assert bridges_are_seed_counts(data), (
        "新路径 bridges 仍是烤熟世界坐标点列，补丁未被替换"
    )


def test_render_plan_uses_seed_and_duplicate_along_line():
    """替换方案：渲染端用种子桥 + DuplicateAlongLine。"""
    _data, plan = _both()
    assert_plan_seed_duplicate(plan)


def test_hygiene_is_preboolean_collapse_not_simplify_buffer():
    """替换「导出端 simplify/buffer 改源轮廓」：卫生是布尔前的伪边坍缩。"""
    assert_new_export_avoids_modeling_patches()
    _data, plan = _both()
    assert_plan_hygiene_preboolean(plan)
    # 实现须真能坍缩 C1 风格伪边，而不是只改了计划字段。
    sliver = fixture_c1_sliver()
    cleaned = collapse_pseudo_edges(sliver)
    assert isinstance(cleaned, Polygon) or cleaned.geom_type.endswith("Polygon")
    assert not has_edge_near(cleaned, 0.036, tol=0.01), (
        "布尔前坍缩应去掉 ~0.036 µm 伪边，结果里仍能看到这条边"
    )
    max_y = cleaned.bounds[3]
    assert max_y <= 10.0 + hygiene_threshold_um() * 0.5, (
        f"伪尖刺应被坍缩，结果最高 y={max_y} µm"
    )


def test_hygiene_threshold_lives_in_spec():
    """坍缩阈值必须写在 spec.py，而不是散落在导出脚本里。"""
    thr = hygiene_threshold_um()
    # 已验证过的建议量级：0.10 µm 左右，须远小于 1.5 与 3.5
    assert abs(thr - 0.10) <= 0.05 or (0.02 <= thr <= 0.2), (
        f"spec 卫生阈值 {thr} µm 不在已验证的 0.10 µm 量级（允许 0.02–0.2）"
    )
    assert_hygiene_threshold_not_scattered_in_new_export()


def test_hygiene_keeps_23deg_short_edge():
    """~3.5 µm 的 23° 短边不得被卫生删掉。"""
    poly, _edge, length = fixture_23deg_short_edge()
    assert has_edge_near(poly, length, tol=0.15), "夹具本身应含这条 3.5 µm 边"
    cleaned = collapse_pseudo_edges(poly)
    assert has_edge_near(cleaned, length, tol=0.2), (
        f"卫生后丢失了约 {length} µm 的 23° 短边；"
        f"剩余边长: {sorted(boundary_edge_lengths(cleaned))[:8]}"
    )


if __name__ == "__main__":
    run_as_script(globals())
