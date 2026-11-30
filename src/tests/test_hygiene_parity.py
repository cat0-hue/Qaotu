# -*- coding: utf-8 -*-
"""P2：导出端与渲染端的卫生实现必须逐点一致。

bare-`out/` 约束要求渲染器自带一份卫生算法；导出端为弧拟合复制了同一套。
两份实现独立存在，就要有一条测试逐轮廓比对，而不是只靠合并负片的 symdiff
间接证明。

P4b 起 PF / 谐振器的图元由导出端 ``sheets`` 声明，渲染端逐张照抄、不再按
kind 重算；本文件同时钉住「只吃 sheets」与「缺 sheets 直接拒绝」。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_hygiene_parity.py
"""
from __future__ import annotations

import copy

from Qaotu.src.exporters import export_ir
from Qaotu.src.exporters import netlist as NL
from Qaotu.src.tests.arch_hooks import cached_export, load_build_hfss, run_as_script

BH = load_build_hfss()
TOL = 1e-9
NAMES = ("u10", "sample", "swapped", "transmon_swap")
_SWAP: dict | None = None


def _netlist(name: str) -> dict:
    global _SWAP
    if name == "transmon_swap":
        if _SWAP is None:
            _SWAP = export_ir.export_transmon_swap_netlist(write=False)
        return _SWAP
    return cached_export(name)


def _strip_sheets(data: dict) -> dict:
    out = copy.deepcopy(data)
    for inst in out.get("instances") or []:
        inst.pop("sheets", None)
    return out


def _assert_rings_equal(exp, got, where: str):
    assert len(exp) == len(got), f"{where}: 环数 {len(exp)} != {len(got)}"
    for i, (a, b) in enumerate(zip(exp, got)):
        assert len(a) == len(b), f"{where} 环{i}: 点数 {len(a)} != {len(b)}"
        for pa, pb in zip(a, b):
            assert abs(pa[0] - pb[0]) <= TOL and abs(pa[1] - pb[1]) <= TOL, (
                f"{where} 环{i}: {pa} != {pb}")


def test_every_contour_matches_between_exporter_and_renderer():
    compared = 0
    for name in ("u10", "sample", "swapped"):
        data = cached_export(name)
        hyg = data.get("hygiene") or {}
        thr = float(hyg.get("threshold_um"))
        keep = float(hyg.get("keep_min_edge_um"))
        for inst in data.get("instances") or []:
            rows = inst.get("local_contours") or []
            for row in rows:
                render = BH.contour_rings(row, hyg, inst.get("name"))
                for k, lr in enumerate(row.get("local_rings") or []):
                    serialized = [lr["exterior"]] + list(
                        lr.get("holes") or lr.get("interiors") or [])
                    exp = NL._hygienic_rings(serialized, thr, keep)
                    _assert_rings_equal(
                        exp, render[k],
                        f"{name}:{inst.get('name')}:{row.get('row')}:{k}")
                    compared += 1
    assert compared >= 100, f"只比对了 {compared} 个环，样本不对"


def _eq(a, b, where: str):
    """数值容差递归比较（dict/list/tuple/数值/布尔/字符串）。"""
    if isinstance(a, dict):
        assert isinstance(b, dict) and set(a) == set(b), (
            f"{where}: 键 {sorted(a)} != {sorted(b)}")
        for k in a:
            _eq(a[k], b[k], f"{where}.{k}")
    elif isinstance(a, (list, tuple)):
        assert isinstance(b, (list, tuple)) and len(a) == len(b), (
            f"{where}: 长度 {len(a)} != {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            _eq(x, y, f"{where}[{i}]")
    elif isinstance(a, bool) or isinstance(b, bool):
        assert a is b, f"{where}: {a!r} != {b!r}"
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)):
        assert abs(float(a) - float(b)) <= TOL, f"{where}: {a} != {b}"
    else:
        assert a == b, f"{where}: {a!r} != {b!r}"


def test_construct_sheets_consumes_declared_sheets():
    """渲染端逐张照抄导出端 ``sheets``：name/member/subtract/segments 原样进模型。"""
    compared = 0
    for name in NAMES:
        data = _netlist(name)
        out = {s["name"]: s for s in BH.construct_sheets(data)}
        for inst in data.get("instances") or []:
            for sh in inst.get("sheets") or []:
                got = out[sh["name"]]
                assert got["inst"] == inst["name"], (name, sh["name"])
                assert got["subtract"] == bool(sh["subtract"]), (name, sh["name"])
                assert got["member"] == sh.get("member"), (name, sh["name"])
                assert got["segments"] == sh["segments"], (name, sh["name"])
                compared += 1
    assert compared >= 30, f"只比对了 {compared} 张声明片，样本不对"


def test_construct_sheets_reads_sheets_not_kind():
    """改声明片的名字/成员，构造结果随之变化——证明不再按 kind 重算。"""
    data = _netlist("sample")
    mutated = copy.deepcopy(data)
    inst = next(i for i in mutated["instances"] if i.get("sheets"))
    sh = inst["sheets"][0]
    new_name = sh["name"] + "_sentinel"
    sh["name"] = new_name
    sh["member"] = "sentinel_member"
    out = {s["name"]: s for s in BH.construct_sheets(mutated)}
    assert new_name in out, "渲染端没有照抄声明片的名字"
    assert out[new_name]["member"] == "sentinel_member"


def test_construct_sheets_rejects_segment_instance_without_sheets():
    """PF / 谐振器缺 ``sheets`` 时直接拒绝，不回落旧 kind 分支。"""
    for name in NAMES:
        bare = _strip_sheets(_netlist(name))
        kinds = {i.get("kind") for i in bare.get("instances") or []}
        assert kinds & {"purcell_filter", "meander_hanger"}, name
        try:
            BH.construct_sheets(bare)
        except ValueError as exc:
            assert "sheets" in str(exc), (name, exc)
        else:
            raise AssertionError(f"{name}: 缺 sheets 的构造段实例必须被拒")


def test_dry_run_plan_unchanged_by_sheets():
    """sheets 只改建面来源，不改 unite 步、倒角目标、端口与桥。"""
    for name in NAMES:
        full = _netlist(name)
        bare = _strip_sheets(full)
        assert BH.unite_steps(full) == BH.unite_steps(bare), name
        _eq(BH.feature_fillet_targets(full), BH.feature_fillet_targets(bare),
            f"{name}:fillet_targets")
        _eq(BH.netlist_ports(full), BH.netlist_ports(bare), f"{name}:ports")
        _eq(BH.netlist_bridge_items(full), BH.netlist_bridge_items(bare), f"{name}:bridges")


if __name__ == "__main__":
    run_as_script(globals())
