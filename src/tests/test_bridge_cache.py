# -*- coding: utf-8 -*-
"""布桥缓存门禁：同样布桥输入复用 ``bridges`` 块，导出结果逐字节不变。

``bridge_cache.key`` 覆盖全部布桥输入（spans、禁区、尺寸槽、模式、首单元）
和工艺常量；``store``/``load`` 只做原子读写，坏 JSON、错误 schema、缺失
文件都当未命中。导出侧默认开缓存，``--no-cache`` / ``use_cache=False``
强制重算；命中时不再调用 ``BR.resonator_bridges``。

用法（Qaotu 仓库根目录）::

    PYTHONPATH=..:. python src/tests/test_bridge_cache.py
"""
from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path

from Qaotu.src import spec
from Qaotu.src.tests.arch_hooks import run_as_script
from Qaotu.src.toolbox_metal import bridge_cache as BC
from Qaotu.src.toolbox_metal import bridges as BR

# 一份全进程复用的临时缓存目录；解释器退出时清理，不碰 src/out/.cache。
_TMP = tempfile.TemporaryDirectory(prefix="qaotu-bridge-cache-")
_DESIGN = None
_STATE: dict = {}


def _bridge_inputs():
    """与导出端同形状的一组布桥输入：总线 / 支节 / 谐振器 + 禁区 + 尺寸槽。"""
    keepout = {
        "kind": "coupling",
        "unit": 0,
        "x0_um": -100.0,
        "x1_um": 100.0,
        "y0_um": -20.0,
        "y1_um": 5.0,
        "margin_um": spec.BRIDGE_KEEPOUT_MARGIN_UM,
        "x_range_expanded": [-160.0, 160.0],
    }
    spans = [
        {"kind": "bus", "segment": "feed_L",
         "x0_um": -4000.0, "x1_um": -2000.0, "size_key": "16"},
        {"kind": "stub", "segment": "stub1", "xj_um": -2000.0, "side": -1,
         "sy": 1, "length_um": 11280.0, "d_um": 100.0, "R_um": 50.0,
         "size_key": "24"},
        {"kind": "resonator", "unit": 0,
         "ring": [(-100.0, 0.0), (100.0, 0.0), (100.0, -20.0), (-100.0, -20.0)],
         "trace_width_um": 10.0, "trace_gap_um": 5.0, "end_clear_um": 35.0,
         "keepout": keepout},
    ]
    keepouts = [dict(keepout)]
    size_slots = {"16": (20.0, 5.0), "24": (20.0, 3.0)}
    return spans, keepouts, size_slots, "exact", 0


def _design():
    global _DESIGN
    if _DESIGN is None:
        from Qaotu.src.designs.assemble import build_sample
        _DESIGN = build_sample()
    return _DESIGN


def _export(cache_dir, use_cache=True):
    from Qaotu.src.exporters import export_ir
    return export_ir.export_netlist(_design(), use_cache=use_cache,
                                    cache_dir=cache_dir)


def _netlist_bytes(data) -> bytes:
    """与 ``export_ir._write_json`` 相同的序列化，用来比导出字节。"""
    return json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")


def _cold_warm_plain():
    if not _STATE:
        _STATE["cold"] = _export(_TMP.name)
        _STATE["warm"] = _export(_TMP.name)
        _STATE["plain"] = _export(_TMP.name, use_cache=False)
    return _STATE["cold"], _STATE["warm"], _STATE["plain"]


def test_key_stable_and_covers_every_input():
    base = BC.key(*_bridge_inputs())
    assert BC.key(*_bridge_inputs()) == base, "同一输入 key 不稳定"

    def changed(mutate):
        args = [copy.deepcopy(v) for v in _bridge_inputs()]
        mutate(*args)
        return BC.key(*args)

    def coupling_length(spans, keepouts, slots, mode, unit):
        spans[2]["ring"] = [(x + 1.0, y) for x, y in spans[2]["ring"]]

    def arm_length(spans, keepouts, slots, mode, unit):
        x, y = spans[2]["ring"][2]
        spans[2]["ring"][2] = (x, y - 1.0)

    def keepout_range(spans, keepouts, slots, mode, unit):
        keepouts[0]["x_range_expanded"][1] += 1.0

    def size_slot(spans, keepouts, slots, mode, unit):
        slots["16"] = (20.0, 5.5)

    assert changed(coupling_length) != base, "耦合长度（ring 水平范围）不参与 key"
    assert changed(arm_length) != base, "臂长（ring 竖直范围）不参与 key"
    assert changed(keepout_range) != base, "耦合禁区不参与 key"
    assert changed(size_slot) != base, "尺寸槽不参与 key"

    spans, keepouts, slots, mode, unit = _bridge_inputs()
    assert BC.key(spans, keepouts, slots, "template", unit) != base, \
        "bridge_mode 不参与 key"
    assert BC.key(spans, keepouts, slots, mode, unit + 1) != base, \
        "first_unit 不参与 key"

    old = spec.BRIDGE_KEEPOUT_MARGIN_UM
    try:
        spec.BRIDGE_KEEPOUT_MARGIN_UM = old + 1.0
        assert BC.key(*_bridge_inputs()) != base, \
            "spec.BRIDGE_KEEPOUT_MARGIN_UM 不参与 key"
    finally:
        spec.BRIDGE_KEEPOUT_MARGIN_UM = old

    old_pitch = BR.PITCH
    try:
        BR.PITCH = old_pitch + 1.0
        assert BC.key(*_bridge_inputs()) != base, "BR.PITCH 不参与 key"
    finally:
        BR.PITCH = old_pitch


def test_store_load_roundtrip_and_failures():
    block = {
        "mode": "seed_duplicate_along_line",
        "layout_mode": "exact",
        "pitch_um": 200.0,
        "sizes": {"16": {"a": 25.0, "b": 52.0, "c": 17.0, "d": 14.0,
                         "s": 16.0, "h": 2.47}},
        "seeds": [{"segment": "feed_L", "group": "feed_L",
                   "interval": [-1600.0, -400.0], "end_clear_um": 0.0,
                   "pitch": 200.0, "n": 7,
                   "seed": {"s0_um": -1400.0, "y_um": 0.0},
                   "size_key": "16", "orientation": "x",
                   "grid": "segment_fixed_pitch"}],
        "keepouts": [],
    }
    k = BC.key(*_bridge_inputs())
    with tempfile.TemporaryDirectory(prefix="qaotu-bridge-cache-") as d:
        assert BC.store(k, block, d) is True
        assert BC.load(k, d) == {**block, "schema": spec.BRIDGE_CACHE_SCHEMA}, \
            "store/load 往返不一致"
        assert BC.load("0" * 64, d) is None, "不存在的 key 应返回 None"

        path = Path(d) / f"{k}.json"
        path.write_text("{not json", encoding="utf-8")
        assert BC.load(k, d) is None, "损坏 JSON 应返回 None"

        path.write_text(json.dumps(
            {**block, "schema": spec.BRIDGE_CACHE_SCHEMA + 1}),
            encoding="utf-8")
        assert BC.load(k, d) is None, "schema 不匹配应返回 None"

        target = Path(d) / "blocked"
        target.write_text("not a dir", encoding="utf-8")
        assert BC.store(k, block, target) is False, "写入失败应返回 False 而不抛错"


def test_export_cold_and_warm_bytes_match():
    cold, warm, plain = _cold_warm_plain()
    assert list(Path(_TMP.name).glob("*.json")), "冷导出没有写缓存"
    assert cold["bridges"] == warm["bridges"], "冷/热导出的 bridges 块不同"
    assert "schema" not in warm["bridges"], "导出块不应带缓存专用 schema 字段"
    assert _netlist_bytes(cold) == _netlist_bytes(warm), "冷/热网表字节不同"
    assert _netlist_bytes(plain) == _netlist_bytes(warm), \
        "use_cache=False 与热缓存结果字节不同"
    assert sum(int(s.get("n") or 0) for s in warm["bridges"]["seeds"]) > 0


def test_cache_hit_skips_layout_computation():
    cold, warm, _ = _cold_warm_plain()
    calls = []

    def boom(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("缓存命中时不应重算布桥")

    original = BR.resonator_bridges
    BR.resonator_bridges = boom
    try:
        with tempfile.TemporaryDirectory(prefix="qaotu-bridge-cache-") as miss:
            try:
                _export(miss)
            except RuntimeError:
                pass
            else:
                raise AssertionError("缓存未命中时应重算布桥（探针未被调用）")
        hit = _export(_TMP.name)
    finally:
        BR.resonator_bridges = original
    assert calls == [1], f"探针调用次数 {len(calls)}，应只在未命中时调用一次"
    assert hit["bridges"] == warm["bridges"] == cold["bridges"]


if __name__ == "__main__":
    run_as_script(globals())
