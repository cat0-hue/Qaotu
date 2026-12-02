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
import re
from pathlib import Path

from Qaotu.src.tests.arch_hooks import run_as_script

BUILD = Path(__file__).resolve().parents[1] / "out" / "build_hfss.py"
NETLIST = Path(__file__).resolve().parents[1] / "exporters" / "netlist.py"
CONTRIB = Path(__file__).resolve().parents[1] / "exporters" / "contribution.py"
DECLARATIONS = Path(__file__).resolve().parents[1] / "exporters" / "declarations.py"

#: 声明式路径禁止按这些设备标签分派；它们只应该出现在 registry/legacy_*。
DEVICE_LITERALS = frozenset({
    "purcell_filter", "meander_hanger", "cbit", "flip_unit", "qubit_moat"})

#: 通用路径里禁止再引用的旧身份清单。
FORBIDDEN_IDENTITY_NAMES = frozenset({
    "KIND_ORDER", "REPLICA_KINDS", "SEGMENT_KINDS", "BUILTIN_FIT_KINDS",
    "SEGMENT_INSTANCE_KINDS"})


def _is_legacy(name: str) -> bool:
    """``legacy_*`` 是唯一允许 old-kind 写法的函数名前缀。"""
    return name.startswith("legacy_")


def _function_nodes(source: str):
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _kind_expr(node) -> bool:
    """判断表达式是否在读设备 kind/label。"""
    if isinstance(node, ast.Name) and node.id in ("kind", "label"):
        return True
    if isinstance(node, ast.Attribute) and node.attr in ("kind", "label"):
        return True
    return (isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value in ("kind", "label"))


def _literal_strings(node) -> set[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        out = set()
        for elt in node.elts:
            out |= _literal_strings(elt)
        return out
    return set()


def kind_dispatch_hits(source: str) -> list[tuple[str, int, str]]:
    """通用函数里按设备 kind/label 字面量比较的位置。"""
    hits = []
    for fn in _function_nodes(source):
        if _is_legacy(fn.name):
            continue
        for node in ast.walk(fn):
            if not isinstance(node, ast.Compare):
                continue
            operands = [node.left] + list(node.comparators)
            for k in range(len(operands) - 1):
                a, b = operands[k], operands[k + 1]
                if _kind_expr(a):
                    found = _literal_strings(b) & DEVICE_LITERALS
                elif _kind_expr(b):
                    found = _literal_strings(a) & DEVICE_LITERALS
                else:
                    found = set()
                if found:
                    hits.append((fn.name, node.lineno, sorted(found)[0]))
    return hits


FSTRING_DEVICE_NAME_RE = re.compile(r"u\{[^}]*\}_")


def name_parse_hits(source: str) -> list[tuple[str, int]]:
    """通用函数里按 ``u{i}_*`` / ``u(\\d+)_*`` / ``startswith('u')`` 解析实例名。"""
    hits = []
    for fn in _function_nodes(source):
        if _is_legacy(fn.name):
            continue
        seg = ast.get_source_segment(source, fn) or ""
        if FSTRING_DEVICE_NAME_RE.search(seg):
            hits.append((fn.name, fn.lineno))
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                func = node.func
                if (isinstance(func, ast.Attribute) and func.attr == "startswith"
                        and node.args and isinstance(node.args[0], ast.Constant)
                        and node.args[0].value == "u"):
                    hits.append((fn.name, node.lineno))
                if (isinstance(func, ast.Attribute)
                        and func.attr in ("search", "match", "fullmatch")
                        and node.args and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)):
                    pat = node.args[0].value
                    if ("u(" in pat and "\\d" in pat) or "u\\d" in pat:
                        hits.append((fn.name, node.lineno))
    return hits


def identity_reference_hits(source: str) -> list[tuple[str, int, str]]:
    """通用函数里引用旧身份清单（KIND_ORDER/REPLICA_KINDS/...）。"""
    hits = []
    for fn in _function_nodes(source):
        if _is_legacy(fn.name):
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Name) and node.id in FORBIDDEN_IDENTITY_NAMES:
                hits.append((fn.name, node.lineno, node.id))
    return hits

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


def test_generic_paths_do_not_dispatch_on_device_kind():
    """导出/渲染通用路径不得比较设备 kind/label 字面量。"""
    for path in (NETLIST, CONTRIB, BUILD):
        hits = kind_dispatch_hits(path.read_text(encoding="utf-8"))
        assert hits == [], f"{path.name} 仍按 kind/label 字面量分派：{hits}"


def test_generic_paths_do_not_parse_instance_names():
    """导出/渲染通用路径不得用 ``u{i}_*``、``u(\\d+)_``、startswith('u') 解析。"""
    for path in (NETLIST, CONTRIB, BUILD):
        hits = name_parse_hits(path.read_text(encoding="utf-8"))
        assert hits == [], f"{path.name} 仍解析实例名：{hits}"


def test_identity_lists_left_generic_paths():
    """KIND_ORDER / REPLICA_KINDS / SEGMENT_KINDS 等旧清单不得出现在通用函数。"""
    for path in (NETLIST, CONTRIB, BUILD):
        hits = identity_reference_hits(path.read_text(encoding="utf-8"))
        assert hits == [], f"{path.name} 仍引用旧身份清单：{hits}"


def test_kind_guard_catches_the_historical_writing():
    """用历史真实写法证明会红：``inst.get("kind") == "cbit"``。"""
    bad = '''
def adapter(inst):
    if inst.get("kind") == "cbit":
        return True
    return False
'''
    assert kind_dispatch_hits(bad) == [("adapter", 3, "cbit")]


def test_name_guard_catches_the_historical_writing():
    """用真实 bug 证明会红：``f"u{i}_res"`` 与 ``re.search(r"u(\\d+)_res")``。"""
    bad = '''
def adapter(i, name):
    obj = f"u{i}_res"
    m = re.search(r"u(\\d+)_res", name)
    return obj, m
'''
    hits = name_parse_hits(bad)
    assert ("adapter", 2) in hits, hits


def test_legacy_functions_are_exempt():
    """``legacy_*`` 是唯一白名单；同写法放进 legacy 函数不报。"""
    legacy = '''
def legacy_role(kind):
    if kind == "purcell_filter":
        return "bus_host"
    return None
'''
    assert kind_dispatch_hits(legacy) == []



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


def _is_hfss_modeler_subtract(node) -> bool:
    """``hfss.modeler.subtract(...)``：只认带 modeler 属性链的调用。"""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if not (isinstance(func, ast.Attribute) and func.attr == "subtract"):
        return False
    return isinstance(func.value, ast.Attribute) and func.value.attr == "modeler"


def subtract_tool_expressions(source: str) -> list[str]:
    """返回每个 ``hfss.modeler.subtract`` 第二位实参的源码。

    tools 是变量时取它所在函数内的赋值表达式：负片存 ``(名字, 组)``，
    tools 里出现 ``etches`` 就必须先经 ``_etch_names`` 归一。
    """
    tree = ast.parse(source)
    out = []
    for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
        assigned: dict[str, list] = {}
        for sub in ast.walk(fn):
            if isinstance(sub, ast.Assign):
                for tgt in sub.targets:
                    if isinstance(tgt, ast.Name):
                        assigned.setdefault(tgt.id, []).append(sub.value)
        for sub in ast.walk(fn):
            if not _is_hfss_modeler_subtract(sub) or len(sub.args) < 2:
                continue
            arg = sub.args[1]
            values = assigned.get(arg.id, []) if isinstance(arg, ast.Name) else []
            if values:
                out.extend(ast.get_source_segment(source, v) or "" for v in values)
            else:
                out.append(ast.get_source_segment(source, arg) or "")
    return out


def test_subtract_tools_do_not_take_etch_records_raw():
    """负片存 (名字, 组)；tools 里出现 etches 时必须先经 _etch_names。"""
    exprs = subtract_tool_expressions(BUILD.read_text(encoding="utf-8"))
    assert exprs, "找不到 hfss.modeler.subtract 的 tools 实参"
    bad = [e for e in exprs if "etches" in e and "_etch_names" not in e]
    assert bad == [], f"subtract 直接吃了 etches 记录：{bad}"


def test_subtract_guard_catches_the_past_bug():
    """用出问题时的写法证明守卫会红。"""
    bad = '''
def render(hfss, etches, metals, chip):
    tools = etches.get(chip, []) + metals.get(chip, [])
    hfss.modeler.subtract(gnd, tools, keep_originals=True)
'''
    exprs = subtract_tool_expressions(bad)
    assert any("etches" in e and "_etch_names" not in e for e in exprs), exprs


if __name__ == "__main__":
    run_as_script(globals())
