# -*- coding: utf-8 -*-
"""P2：导出端与渲染端的卫生实现必须逐点一致。

bare-`out/` 约束要求渲染器自带一份卫生算法；导出端为弧拟合复制了同一套。
两份实现独立存在，就要有一条测试逐轮廓比对，而不是只靠合并负片的 symdiff
间接证明。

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


def _renderer_sheets_for(inst: dict) -> list[dict] | None:
    """用渲染端 bare-out 副本重算实例应有的图元配方（命名同 construct_sheets）。"""
    name = inst["name"]
    if inst.get("kind") == "purcell_filter":
        out = [
            {"name": f"bus_{name}", "member": "bus", "subtract": False,
             "segments": BH.pf_bus_segments(inst, False)},
            {"name": f"gap_bus_{name}", "member": None, "subtract": True,
             "segments": BH.pf_bus_segments(inst, True)},
        ]
        for seg in inst.get("segments") or []:
            if seg.get("role") != "stub":
                continue
            sid = seg["id"]
            out.append({"name": f"{sid}_{name}", "member": sid, "subtract": False,
                        "segments": BH.pf_stub_segments(inst, seg, False)})
            out.append({"name": f"gap_{sid}_{name}", "member": None, "subtract": True,
                        "segments": BH.pf_stub_segments(inst, seg, True)})
        return out
    if inst.get("kind") == "meander_hanger":
        obj = inst.get("object_name") or f"trace_{name}"
        return [
            {"name": obj, "member": name, "subtract": False,
             "segments": BH.resonator_segments(inst, False)},
            {"name": f"cut_{name}", "member": None, "subtract": True,
             "segments": BH.resonator_segments(inst, True)},
        ]
    return None


def test_export_sheets_match_renderer_copy():
    """导出端 cpw.py 与渲染端 build_hfss 副本对同一实例算出逐点相同的段。"""
    compared = 0
    for name in NAMES:
        data = _netlist(name)
        for inst in data.get("instances") or []:
            exp = _renderer_sheets_for(inst)
            if exp is None:
                assert "sheets" not in inst, f"{name}/{inst['name']}: 非构造段实例不应带 sheets"
                continue
            got = inst.get("sheets")
            assert got is not None, f"{name}/{inst['name']}: 缺 sheets 配方"
            _eq(got, exp, f"{name}/{inst['name']}")
            compared += 1
    assert compared >= 30, f"只比对了 {compared} 个构造段实例，样本不对"


def test_construct_sheets_same_with_and_without_sheets():
    """渲染端新路径（读 sheets）与旧 kind 分支输出逐对象一致。"""
    for name in NAMES:
        full = _netlist(name)
        bare = _strip_sheets(full)
        new = BH.construct_sheets(full)
        old = BH.construct_sheets(bare)
        assert len(new) == len(old), f"{name}: sheet 数 {len(new)} != {len(old)}"
        for i, (a, b) in enumerate(zip(new, old)):
            _eq(a, b, f"{name}:sheet[{i}]")
        n_metal = sum(1 for s in new if not s["subtract"])
        n_etch = sum(1 for s in new if s["subtract"])
        assert n_metal == sum(1 for s in old if not s["subtract"])
        assert n_etch == sum(1 for s in old if s["subtract"])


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
