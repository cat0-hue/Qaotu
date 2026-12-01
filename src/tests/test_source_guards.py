# -*- coding: utf-8 -*-
"""源码守卫：长 AEDT 会话中途禁止用 ``hfss.modeler[name]``；导出端禁止按名字枚举。

pyaedt 的 ``__getitem__`` 会触发整模型解析（``_parse_objs`` →
``GetObjectsInGroup``）；在复杂模型上慢到数分钟，批量布尔失败后还会抛
AEDT API Error 把 gRPC 会话带死。unite 存活检查和 subtract 形状校验都踩过
同一个坑，所以用静态检查钉住这几个函数。

第二条守卫钉住 P5 的声明式导出：组件角色由装配层写进
``metadata["qaotu"]``，导出端不得再拼 ``u{i}_*`` 名字或正则解析单元号；
``--keep-etch`` 的合并粒度读网表 ``etch_group``。

守卫函数用 raw ``hfss.modeler.oeditor``；新增同类检查请照做，或把名字加进
``GUARDED``。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_source_guards.py
"""
from __future__ import annotations

import ast
from pathlib import Path

from Qaotu.src.tests.arch_hooks import run_as_script

BUILD = Path(__file__).resolve().parents[1] / "out" / "build_hfss.py"
NETLIST = Path(__file__).resolve().parents[1] / "exporters" / "netlist.py"

# 这些函数在长会话中途被调用，只能走 raw oeditor。
GUARDED = {
    "_object_alive",
    "_unite_leftovers",
    "_unite_call",
    "_apply_unite_batches",
    "_bool_shape",
    "_subtract_failure",
}


def modeler_subscripts(source: str) -> list[tuple[str, int]]:
    """返回受守卫函数里对 ``*.modeler[...]`` 的下标访问 (函数名, 行号)。"""
    tree = ast.parse(source)
    hits: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name not in GUARDED:
            continue
        for sub in ast.walk(node):
            if (isinstance(sub, ast.Subscript)
                    and isinstance(sub.value, ast.Attribute)
                    and sub.value.attr == "modeler"):
                hits.append((node.name, sub.lineno))
    return hits


def test_guarded_functions_use_raw_editor_only():
    hits = modeler_subscripts(BUILD.read_text(encoding="utf-8"))
    assert hits == [], (
        "这些函数必须用 hfss.modeler.oeditor，不能用 modeler[name]: "
        f"{hits}")


def test_detector_catches_the_past_bug():
    """用当初真实的写法证明检查会红。"""
    bad = """
def _object_alive(hfss, name):
    try:
        hfss.modeler[name]
        return True
    except Exception:
        return False
"""
    assert modeler_subscripts(bad) == [("_object_alive", 4)]


def _function_source(source: str, name: str) -> str:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(source, node) or ""
    return ""


def test_exporter_does_not_enumerate_component_names():
    """导出端只读装配声明，不得按 ``u{i}_*`` 名字枚举或正则解析单元号。"""
    src = NETLIST.read_text(encoding="utf-8")
    bad = [p for p in ('f"u{i}_res"', 'f"u{i}_cbit"', 'f"u{i}_unit"',
                       'f"u{i}_moat"', 're.search(r"u(\\d+)_"')
           if p in src]
    assert bad == [], f"导出端仍有名字枚举/解析：{bad}"


def test_keep_etch_uses_declared_group():
    """--keep-etch 的合并粒度来自网表 ``etch_group``，不解析对象名。"""
    body = _function_source(BUILD.read_text(encoding="utf-8"), "_merge_kept_etches")
    assert body, "找不到 _merge_kept_etches"
    assert "re.search" not in body
    assert "etch_group" in body


def test_netlist_has_no_port_pin_table():
    """端口由装配层写进 ``metadata``；导出端不得再读 ``spec.PORT_PINS``。"""
    src = NETLIST.read_text(encoding="utf-8")
    assert "PORT_PINS" not in src, "netlist.py 仍引用 spec.PORT_PINS"


def test_renderer_ports_do_not_read_pf_params():
    """``netlist_ports`` 只解析数值公式；不得回读 ``_purcell_filter`` 或 PF 参数。"""
    body = _function_source(BUILD.read_text(encoding="utf-8"), "netlist_ports")
    assert body, "找不到 netlist_ports"
    assert "_purcell_filter" not in body
    assert "L_bus_um" not in body


if __name__ == "__main__":
    run_as_script(globals())
