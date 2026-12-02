# -*- coding: utf-8 -*-
"""合同规则清单门禁：E01–E20 / R01–R13 两边一致，实现没有漏项。

历史文档里的 16/19/20 与 8/10/12 是旧快照；v2 起验收只看清单。本测试
不写死“19 条”，而是从清单读 ID，再核对：

* 导出与渲染清单 ID 连续、唯一；
* 每条规则在两份实现里都有检查函数；
* Markdown 生成器输出的行数等于清单长度；
* 清单里的 ``check`` 标识与实现函数名一一对应（导出端直接按 ID 查表，
  渲染端同理）。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_contract_registry.py
"""
from __future__ import annotations

from Qaotu.src.exporters import contract_rules as CR
from Qaotu.src.exporters import netlist as NL
from Qaotu.src.tests.arch_hooks import load_build_hfss, run_as_script

BH = load_build_hfss()


def _ids(rules) -> list[str]:
    return [r.id for r in rules]


def test_export_rule_ids_are_e01_to_e20():
    ids = _ids(CR.EXPORT_RULES)
    assert ids == [f"E{i:02d}" for i in range(1, 21)], ids
    assert len(set(ids)) == len(ids)


def test_render_rule_ids_are_r01_to_r13():
    ids = _ids(CR.RENDER_RULES)
    assert ids == [f"R{i:02d}" for i in range(1, 14)], ids
    assert len(set(ids)) == len(ids)


def test_every_export_rule_has_one_implementation():
    listed = set(_ids(CR.EXPORT_RULES))
    implemented = set(NL.EXPORT_CHECKS)
    assert listed == implemented, (
        f"导出清单与实现不一致：清单多 {sorted(listed - implemented)}，"
        f"实现多 {sorted(implemented - listed)}")
    for rule in CR.EXPORT_RULES:
        assert callable(NL.EXPORT_CHECKS[rule.id]), rule.id


def test_every_render_rule_has_one_implementation():
    listed = {r["id"] for r in BH.RENDER_RULES}
    implemented = set(BH.RENDER_CHECKS)
    assert listed == implemented, (
        f"渲染清单与实现不一致：清单多 {sorted(listed - implemented)}，"
        f"实现多 {sorted(implemented - listed)}")
    for rule in BH.RENDER_RULES:
        assert callable(BH.RENDER_CHECKS[rule["id"]]), rule["id"]


def test_render_registry_matches_exporter_registry():
    """建模机上的单文件副本必须与设计机清单同 ID、同顺序。"""
    exp = [r.id for r in CR.RENDER_RULES]
    bh = [r["id"] for r in BH.RENDER_RULES]
    assert bh == exp, (bh, exp)
    exp_check = [r.check for r in CR.RENDER_RULES]
    bh_check = [r["check"] for r in BH.RENDER_RULES]
    assert bh_check == exp_check, (bh_check, exp_check)


def test_markdown_is_generated_from_registry():
    md = CR.render_markdown("export")
    rows = [ln for ln in md.splitlines() if ln.startswith("| E")]
    assert len(rows) == len(CR.EXPORT_RULES)
    assert all(r.id in md for r in CR.EXPORT_RULES)
    md_r = CR.render_markdown("render")
    rows_r = [ln for ln in md_r.splitlines() if ln.startswith("| R")]
    assert len(rows_r) == len(CR.RENDER_RULES)


def test_unknown_scope_is_rejected():
    try:
        CR.rules_for("native")
    except ValueError:
        return
    raise AssertionError("未知范围必须报错，不能悄悄少跑一组")


if __name__ == "__main__":
    run_as_script(globals())
