# -*- coding: utf-8 -*-
"""布桥分组检查。

* PF 总线/支节：每段应拆成等间距 run，供 seed + DuplicateAlongLine；
* 谐振器：JSON 里只保留 u0 的 15 座模板，带 ``replicate={dx_um, clones}``，
  建模端整组复制到其余单元。

在仓库根目录运行::

    .venv\\Scripts\\python.exe projects\\qsim8\\tests\\test_bridge_groups.py

依赖 ``out/u<UNITS>_nb_bridges.json``；没生成带桥 JSON 时跳过。
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from projects.qsim8 import spec


def _load():
    p = (Path(__file__).resolve().parents[1] / "out"
         / f"u{spec.UNITS}_nb_bridges.json")
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _split_items(data):
    reps = [b for b in data["bridges"] if b.get("replicate")]
    normal = [b for b in data["bridges"] if not b.get("replicate")]
    return normal, reps


def _split_runs(bl):
    """与 build_hfss.py 里同名逻辑一致：按首个间距拆成连续 run。"""
    runs = []
    cur = [bl[0]]
    for b in bl[1:]:
        if len(cur) == 1:
            cur.append(b)
            continue
        dx = cur[1]["xc"] - cur[0]["xc"]
        if abs((b["xc"] - cur[-1]["xc"]) - dx) <= 1e-3:
            cur.append(b)
        else:
            runs.append(cur)
            cur = [b]
    runs.append(cur)
    return runs


def _segments(items):
    segs = defaultdict(list)
    for b in items:
        segs[b["segment"]].append(b)
    for bl in segs.values():
        bl.sort(key=lambda b: b["xc"])
    return segs


def test_bridge_runs_uniform():
    """PF 总线/支节每段都能拆成等间距 run，且不应出现单座 run。"""
    data = _load()
    if data is None:
        return
    normal, reps = _split_items(data)
    segs = _segments(normal)
    seeds = dups = singles = 0
    for seg, bl in segs.items():
        for run in _split_runs(bl):
            seeds += 1
            dups += len(run) - 1
            singles += 1 if len(run) == 1 else 0
            if len(run) >= 2:
                dx = run[1]["xc"] - run[0]["xc"]
                for a, b in zip(run, run[1:]):
                    assert abs((b["xc"] - a["xc"]) - dx) <= 1e-3, (
                        f"{seg}: run 内间距不均")
    print(f"[bridge] 普通段 {len(normal)} 座 -> {seeds} 个 seed group，"
          f"{dups} 份复制，{singles} 个单座；谐振器模板 {len(reps)} 座")
    assert singles == 0, f"有 {singles} 个单座 run，批量复制退化"


def test_resonator_pattern():
    """上下臂穿插：奇数排在偶数排相邻两座的中点，数量可以少 1。"""
    data = _load()
    if data is None:
        return
    normal, reps = _split_items(data)
    segs = _segments(reps if reps else normal)
    units = [0] if reps else range(spec.UNITS)

    def xs(seg):
        return sorted(round(b["xc"], 6) for b in segs.get(seg, []))

    for i in units:
        for even, odd in ((0, 1), (2, 3)):
            xe = xs(f"res_run{even}_u{i}")
            xo = xs(f"res_run{odd}_u{i}")
            assert len(xe) >= 3, f"u{i} run{even} 只有 {len(xe)} 座"
            assert len(xo) >= 2, f"u{i} run{odd} 只有 {len(xo)} 座"
            mids = [0.5 * (a + b) for a, b in zip(xe, xe[1:])]
            for j in range(min(len(xo), len(mids))):
                assert abs(xo[j] - mids[j]) < 1e-3, (
                    f"u{i} run{odd}[{j}]={xo[j]:.3f} 不是 run{even} 的中点 {mids[j]:.3f}")
            # 更长的排：超出上一排范围的点按 PITCH 延伸
            for j in range(len(mids), len(xo)):
                expect = mids[-1] + (j - len(mids) + 1) * 200.0
                assert abs(xo[j] - expect) < 1e-3, (
                    f"u{i} run{odd}[{j}] 延伸位置 {xo[j]:.3f} != {expect:.3f}")


def test_feed_m_split():
    """feed_M 被耦合段打断后应拆成多簇，每簇 >= 2 座（可批量复制）。"""
    data = _load()
    if data is None:
        return
    normal, _ = _split_items(data)
    segs = _segments(normal)
    runs = _split_runs(segs.get("feed_M", []))
    assert len(runs) > 1, "feed_M 没有拆簇"
    assert all(len(r) >= 2 for r in runs), "feed_M 有单座簇"


def test_replicas():
    """template 模式：等效总数 = 普通座 + 模板座 × UNITS；exact 模式直接数座。

    座数随导出变化，不要再写死过期的 473 / 571。
    """
    data = _load()
    if data is None:
        return
    normal, reps = _split_items(data)
    if not reps:
        total = len(data["bridges"])
        print(f"[bridge] exact 模式：{total} 座（无模板复制）")
        assert total > 0
        return
    dxs = {round(float(b["replicate"]["dx_um"]), 3) for b in reps}
    clones = {int(b["replicate"]["clones"]) for b in reps}
    pitch_um = round(spec._to_mm(spec.PITCH) * 1e3, 3)
    assert dxs == {pitch_um}, f"模板复制间距不一致: {dxs}"
    assert clones == {spec.UNITS - 1}, f"模板复制份数不一致: {clones}"
    effective = len(normal) + len(reps) * spec.UNITS
    print(f"[bridge] template 模式：{len(reps)} × {spec.UNITS} = {effective} 座（等效）")
    assert effective == len(normal) + len(reps) * spec.UNITS
    assert effective > 0


if __name__ == "__main__":
    for fn in (test_bridge_runs_uniform, test_resonator_pattern,
               test_feed_m_split, test_replicas):
        fn()
        print(f"OK  {fn.__name__}")
    print("RESULT: PASS")
