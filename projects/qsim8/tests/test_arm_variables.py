# -*- coding: utf-8 -*-
"""步骤 3：只把各腔臂长绑成 AEDT 独立变量（耦合固定、只扫腔长）。

耦合长度不进这一批，变化时须在设计机重导出。默认不启动 AEDT；
建模机联机核验仅在 ``QSIM8_RUN_AEDT=1`` 时进行。不改 GUI。
缺臂长变量 / apply_arm_delta hook 时 skip，不 FAIL，以免倒逼步骤 1 绑定臂长。

用法（仓库根目录）::

    PYTHONPATH=. python projects/qsim8/tests/test_arm_variables.py
"""
from __future__ import annotations

from projects.qsim8.tests.arch_hooks import (
    apply_arm_delta,
    assert_coupling_change_requires_reexport,
    assert_coupling_not_in_variables,
    assert_only_arm_lengths_bound,
    assert_plan_seed_duplicate,
    bound_variable_names,
    bridge_total,
    export_u10_netlist,
    fillet_feature_total,
    plan_netlist,
    render_in_aedt,
    run_as_script,
    skip_if_missing,
    skip_live_aedt,
)


def _step3_netlist():
    data = skip_if_missing(export_u10_netlist)
    skip_if_missing(bound_variable_names, data)
    return data


def test_only_arm_lengths_are_bound():
    """AEDT 独立变量名单只有各腔臂长；衬底/空气盒/端口阻抗若顺手绑定须单独列出。"""
    data = _step3_netlist()
    assert_only_arm_lengths_bound(data)
    names = bound_variable_names(data)
    assert names, "须至少绑定各腔臂长"


def test_coupling_length_not_in_variable_list():
    """耦合长度不是设计变量，不进 Optimetrics 主变量。"""
    data = _step3_netlist()
    assert_coupling_not_in_variables(data)


def test_arm_change_keeps_fillet_feature_counts():
    """耦合固定、只改臂长（±50 µm 量级）后，倒角仍按特征类沿边存在，不因微调丢类。"""
    data = _step3_netlist()
    before = fillet_feature_total(data)
    result = skip_if_missing(apply_arm_delta, data, delta_um=50.0)
    # apply_arm_delta 已保证返回 dict；非 dict 不得视为通过。
    after = result.get("fillet_feature_count") or result.get("fillet_count")
    updated = data
    if after is None and result.get("netlist"):
        after = fillet_feature_total(result["netlist"])
        updated = result["netlist"]
    assert after is not None, (
        "apply_arm_delta 须返回 fillet_feature_count，或带更新后的 netlist"
    )
    assert int(after) == int(before), (
        f"只改臂长后倒角特征类计数 {after} != 改前 {before}，不得丢类"
    )
    if result.get("netlist"):
        updated = result["netlist"]
    if skip_live_aedt("改臂长后的沿边倒角请在建模机上跑。"):
        return
    live = render_in_aedt(updated)
    if isinstance(live, dict) and "fillet_feature_count" in live:
        assert int(live["fillet_feature_count"]) == int(before), (
            f"AEDT 中改臂长后倒角计数 {live['fillet_feature_count']} != {before}"
        )


def test_arm_change_keeps_bridge_n():
    """座数 n 保持网表冻结值；种子桥仍落在对应直段上。"""
    data = _step3_netlist()
    before = bridge_total(data)
    result = skip_if_missing(apply_arm_delta, data, delta_um=50.0)
    after = result.get("bridge_n") or result.get("bridge_total")
    updated = data
    if after is None and result.get("netlist"):
        after = bridge_total(result["netlist"])
    assert after is not None, "apply_arm_delta 须返回 bridge_n，或带更新后的 netlist"
    assert int(after) == int(before), (
        f"只改臂长后桥座数 {after} != 网表冻结值 {before}"
    )
    if result.get("seeds_on_segments") is False:
        raise AssertionError("改臂长后种子桥须仍落在对应直段上")
    if result.get("netlist"):
        updated = result["netlist"]
    plan = plan_netlist(data)
    assert_plan_seed_duplicate(plan)
    if skip_live_aedt("改臂长后的种子桥位置请在建模机上跑。"):
        return
    live = render_in_aedt(updated)
    if isinstance(live, dict):
        if "bridge_n" in live:
            assert int(live["bridge_n"]) == int(before)
        assert live.get("seeds_on_segments", True), "种子桥须仍落在对应直段上"


def test_coupling_change_requires_reexport():
    """改变耦合长度不能只靠改 AEDT 变量完成，必须走设计机重导出。"""
    data = _step3_netlist()
    skip_if_missing(assert_coupling_change_requires_reexport, data)


if __name__ == "__main__":
    run_as_script(globals())
