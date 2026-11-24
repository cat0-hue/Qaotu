# -*- coding: utf-8 -*-
"""步骤 1：源层放置与 PF 支节–总线对头拼接（设计机，不连 AEDT）。

对头拼接：支节与总线接触、共面不重叠。放置留在源层（assemble），
splice 只声明合并组、倒角特征类、keep-out 和种子坐标系。

用法（仓库根目录）::

    PYTHONPATH=. python projects/qsim8/tests/test_source_butt_join.py
"""
from __future__ import annotations

from projects.qsim8 import spec
from projects.qsim8.tests.arch_hooks import (
    SPLICE_FORBIDDEN_EXEC,
    assembled_design,
    assert_butt_join_no_overlap,
    export_netlist,
    run_as_script,
    splice_decl,
)


def test_pf_stub_bus_butt_join_no_overlap():
    """PF 支节与总线在源层对头相接，不得再共面重叠。"""
    design = assembled_design()
    assert_butt_join_no_overlap(design)


def test_placement_stays_in_source():
    """腔体调谐、针脚放置、Q 盘间距、镜像等放置在源层完成；splice 不执行放置。"""
    design = assembled_design()
    assert "pf" in design.components, "源层 assemble 须仍然放置 pf"
    n = int(spec.UNITS)
    res_names = [f"u{i}_res" for i in range(n)]
    missing = [name for name in res_names if name not in design.components]
    assert not missing, f"源层须按 spec 放置 {n} 个腔: 缺 {missing}"
    pf = design.components["pf"]
    assert "pos_x" in pf.options and "pos_y" in pf.options, (
        "pf 须在源层写入 pos_x / pos_y（原点也必须显式写出，不能靠空断言）"
    )
    xs = []
    for name in res_names:
        comp = design.components[name]
        assert "pos_x" in comp.options and "pos_y" in comp.options, (
            f"{name} 未在源层写入 pos_x/pos_y"
        )
        xs.append(float(design.parse_value(comp.options.pos_x)))
    assert len({round(x, 12) for x in xs}) >= min(2, n), (
        f"各腔 pos_x 应在源层拉开间距，不能都挤在同一点: {xs}"
    )
    data = export_netlist(design)
    splice = splice_decl(data)
    exec_keys = [k for k in splice if k in SPLICE_FORBIDDEN_EXEC]
    assert not exec_keys, (
        "splice 只声明、不执行。出现了放置/布尔/倒角执行键: "
        f"{exec_keys}。允许的声明键见 arch_hooks.SPLICE_ALLOWED。"
    )
    assert "assemble" not in splice and "place_by_pin" not in splice


if __name__ == "__main__":
    run_as_script(globals())
