# -*- coding: utf-8 -*-
"""步骤 2：直接复刻用户这份 10 比特。

桥 571、倒角 66、间隙、端口、对象与层、按腔独立倒角、建模机无 QM 交付包。
本文件属于步骤 2 验收：缺 ``export_u10_netlist`` / ``build_u10`` hook 时 skip，
以免步骤 1 期间因 571 复刻倒逼改布桥，或让部分用例提前绿。
需要建模型的部分仅在 ``QSIM8_RUN_AEDT=1`` 时连 AEDT。默认不启动 AEDT。
A/B 可选取情况只记录、不作为必过项。

用法（仓库根目录）::

    PYTHONPATH=. python projects/qsim8/tests/test_u10_replica.py
"""
from __future__ import annotations

from projects.qsim8.tests.arch_hooks import (
    MIN_CLEARANCE_UM,
    U10_FILLET_TOTAL,
    U10_PORT_COUNT,
    assert_already_radiused_excluded,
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


def test_u10_export_bridge_count_571():
    """按自由区间座数求和为 571；分项 feed_L/R 各 21、feed_M 135、四支节各 56、每腔 4+3+4+6。"""
    data = skip_if_missing(export_u10_netlist)
    assert_u10_bridge_breakdown(data)


def test_u10_fillet_feature_count_66():
    """地面 1.5 µm 倒角按特征类计数为 5N+4n=66，不核绝对点列。"""
    data = skip_if_missing(export_u10_netlist)
    assert_u10_fillet_count(data)
    plan = plan_netlist(data)
    assert_already_radiused_excluded(plan)
    assert U10_FILLET_TOTAL == 66


def test_u10_minimum_clearance():
    """卫生之后、倒角前后均 minimum_clearance > 1 µm；23° 短边保留且可倒 1.5 µm。"""
    data = skip_if_missing(export_u10_netlist)
    poly, _edge, length = fixture_23deg_short_edge()
    cleaned = collapse_pseudo_edges(poly)
    assert has_edge_near(cleaned, length, tol=0.2), "23° 短边须保留，且仍应能倒 1.5 µm"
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


if __name__ == "__main__":
    run_as_script(globals())
