# -*- coding: utf-8 -*-
"""步骤 1：干净全芯片网表契约（设计机，不连 AEDT）。

检查 ``export_ir.export_netlist`` 产出的单文件网表：含拼接声明、
必填字段齐全、倒角契约不是绝对 ``fillet_targets``、几何不是已经
unite 好的实体、网表里没有 AEDT 命令、步骤 1 不要求挂腔臂变量。

用法（仓库根目录）::

    PYTHONPATH=.. python src/tests/test_netlist_contract.py
"""
from __future__ import annotations

import copy

from Qaotu.src.exporters import netlist as NL
from Qaotu.src.tests.arch_hooks import (
    assert_clean_netlist_contract,
    export_netlist,
    fillet_contract_is_feature_classes,
    has_absolute_fillet_targets_contract,
    has_separate_stub_and_bus,
    load_build_hfss,
    netlist_mentions_aedt,
    required_field_problems,
    run_as_script,
    splice_decl,
)


def _netlist():
    return export_netlist()


def test_netlist_is_single_file_with_splice_decl():
    """网表是一份 dict，拼接声明写在同一文件的 splice 里。"""
    data = _netlist()
    assert isinstance(data, dict), "export_netlist 须返回单文件 dict，不要拆成多份再靠外链拼接"
    splice = splice_decl(data)
    assert splice.get("merge_groups") or splice.get("merge_order") or splice.get("groups"), (
        "splice 须声明 merge_groups / merge_order，且只声明不执行布尔"
    )


def test_netlist_has_required_fields():
    """必填字段：meta、segments、splice、chips、ports、bridges。"""
    data = _netlist()
    problems = required_field_problems(data)
    assert not problems, "网表缺必填字段：\n  - " + "\n  - ".join(problems)


def test_netlist_rejects_absolute_fillet_targets_as_contract():
    """绝对坐标 fillet_targets 不能作为倒角契约；须声明特征类。"""
    data = _netlist()
    assert fillet_contract_is_feature_classes(data), (
        "splice 须声明 fillet_features / 特征类，渲染端在 unite 之后沿边倒 1.5 µm"
    )
    assert not has_absolute_fillet_targets_contract(data), (
        "不得把绝对坐标 fillet_targets 当作倒角契约"
        "（调试快照可以保留，但不能是唯一依据）"
    )


def test_netlist_rejects_pre_united_solids_as_only_geometry():
    """不得把已经 unite 的实体当作唯一几何；总线和支节须仍可拼接。"""
    data = _netlist()
    assert has_separate_stub_and_bus(data), (
        "新路径须保留总线与各支节，由渲染端按 splice 声明再 unite；"
        "不能只导出预合并的 bus_pf"
    )


def test_netlist_has_no_aedt_commands():
    """网表可单独拷贝到建模机渲染，本身不得带 AEDT 命令。"""
    data = _netlist()
    assert not netlist_mentions_aedt(data), (
        "网表里出现了 pyaedt / oEditor / hfss.modeler 等建模命令"
    )


def test_arm_variables_not_required():
    """步骤 1（以及步骤 2 验收）不依赖腔臂变量已挂上。"""
    data = _netlist()
    assert_clean_netlist_contract(data)
    variables = data.get("variables") or (data.get("meta") or {}).get("variables")
    # 允许缺省或空；若已提前写入，也不应成为本步契约的前置条件。
    if variables:
        assert isinstance(variables, (dict, list))


def test_contract_rejects_segment_instance_without_sheets():
    """PF / 谐振器缺 ``sheets`` 是合同错误（带实例名），不再回落旧 kind 分支。"""
    data = copy.deepcopy(_netlist())
    stripped = []
    for inst in data["instances"]:
        if inst.get("kind") in ("purcell_filter", "meander_hanger"):
            inst.pop("sheets", None)
            stripped.append(inst["name"])
    assert stripped, "夹具里没有构造段实例"
    errs = NL.check_netlist_contract(data)
    for name in stripped:
        assert any(name in e and "sheets" in e for e in errs), (name, errs)


def test_contract_rejects_undeclared_feature_class():
    """``features[].class`` 必须已在 splice.fillet.classes 里声明。"""
    data = copy.deepcopy(_netlist())
    data["features"] = [{"class": "not_a_declared_class", "owner": "x",
                         "chip": "C_chip", "xy": [0.0, 0.0]}]
    errs = NL.check_netlist_contract(data)
    assert any("not_a_declared_class" in e for e in errs), errs
    assert any("not_a_declared_class" in e for e in load_build_hfss().check_netlist(data))


def test_contract_rejects_declared_classes_without_features():
    """声明了倒角特征类却没有任何 features：渲染端会静默少倒角，必须拒绝。"""
    data = copy.deepcopy(_netlist())
    data.pop("features", None)
    errs = NL.check_netlist_contract(data)
    assert any("缺少 features" in e for e in errs), errs
    assert any("缺少 features" in e for e in load_build_hfss().check_netlist(data))


if __name__ == "__main__":
    run_as_script(globals())
