# -*- coding: utf-8 -*-
"""P2：导出端与渲染端的卫生实现必须逐点一致。

bare-`out/` 约束要求渲染器自带一份卫生算法；导出端为弧拟合复制了同一套。
两份实现独立存在，就要有一条测试逐轮廓比对，而不是只靠合并负片的 symdiff
间接证明。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_hygiene_parity.py
"""
from __future__ import annotations

from Qaotu.src.exporters import netlist as NL
from Qaotu.src.tests.arch_hooks import cached_export, load_build_hfss, run_as_script

BH = load_build_hfss()
TOL = 1e-9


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


if __name__ == "__main__":
    run_as_script(globals())
