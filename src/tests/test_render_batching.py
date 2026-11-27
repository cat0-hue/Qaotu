# -*- coding: utf-8 -*-
"""P8b：unite / 倒角批量化（设计机，不连 AEDT，不写 out/）。

覆盖：
  * unite_batches 展平后与 unite_steps 逐项一致；
  * 批量 unite 成功、批量失败逐对回退、回退后失败计数与逐对一致；
  * 倒角批量成功、批量失败逐点回退、批内 stale 整表重读重选；
  * 顶点表批量读取的倒序探测与逐顶点回退。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_render_batching.py
"""
from __future__ import annotations

import fnmatch
import math
from pathlib import Path

from Qaotu.src.tests.arch_hooks import load_build_hfss, run_as_script

BH = load_build_hfss()
SAMPLE = Path(__file__).resolve().parents[1] / "out" / "sample_netlist.json"

STUBS = ["stub1", "stub2", "stub3", "stub4"]
RES = ["u0_res", "u1_res", "u2_res"]
PADS = ["u0_cbit.pad", "u1_cbit.pad", "u2_cbit.pad"]


def _netlist():
    """三组 merge：PF（bus+stub4）、谐振器短接端、Cbit 焊盘。"""
    groups = [
        {"name": "pf_metal", "pairwise_unite": True,
         "members": STUBS + ["bus", "ground_C_chip"],
         "order": STUBS + ["bus", "ground_C_chip"]},
        {"name": "res_short_ground", "pairwise_unite": True,
         "members": RES + ["ground_C_chip"], "order": RES + ["ground_C_chip"]},
        {"name": "cbit_pad_ground", "pairwise_unite": True,
         "members": PADS + ["ground_C_chip"], "order": PADS + ["ground_C_chip"]},
        {"name": "q_layer", "unite_with": None},
    ]
    return {"splice": {"merge_groups": groups}}


def _member_objects():
    """merge 成员名 → AEDT 对象名（模拟构造后的 name_of）。"""
    names = {"ground_C_chip": "ground_C_chip", "bus": "PF_bus"}
    names.update({s: f"PF_{s}" for s in STUBS})
    names.update({r: f"{r}_obj" for r in RES})
    names.update({p: f"{p}_obj" for p in PADS})
    return names


# ---------------- 假 modeler：支持多参数 unite ----------------

class _Obj:
    def __init__(self, name):
        self.name = name
        self.faces = [object()]
        self.edges = [object()]


class _OEditor:
    def __init__(self, modeler):
        self.modeler = modeler
        self.calls = 0

    def GetMatchedObjectName(self, pattern):
        self.calls += 1
        return [n for n in self.modeler.objs if fnmatch.fnmatch(n, pattern)]


class _BatchModeler:
    """unite：第一个名字存活；len>2 且 fail_batch 时整批返回 False 不合并。"""

    def __init__(self, names):
        self.objs = {n: _Obj(n) for n in names}
        self.oeditor = _OEditor(self)
        self.unite_calls: list[list[str]] = []
        self.fail_batch = False
        self.raise_batch = False
        self.partial_merge = 0       # 多参数批先并掉 N 个工具再返回 False
        self.fail_pairs: set[tuple[str, str]] = set()
        self.getitem_calls = 0

    def __getitem__(self, name):
        self.getitem_calls += 1
        return self.objs[name]

    def unite(self, names):
        names = list(names)
        self.unite_calls.append(names)
        a = names[0]
        if len(names) > 2 and self.raise_batch:
            raise RuntimeError("injected batch unite error")
        if len(names) > 2 and self.partial_merge:
            for b in names[1:1 + self.partial_merge]:
                self.objs[a].faces += self.objs[b].faces
                del self.objs[b]
            return False
        pairs = [(a, b) for b in names[1:]]
        if any(p in self.fail_pairs for p in pairs):
            return False
        if len(names) > 2 and self.fail_batch:
            return False
        for b in names[1:]:
            if b not in self.objs:
                raise KeyError(b)
        for b in names[1:]:
            self.objs[a].faces += self.objs[b].faces
            del self.objs[b]
        return True


def _hfss(modeler):
    class _H:
        pass
    h = _H()
    h.modeler = modeler
    return h


def _pairwise_batches(steps):
    return [{"group": "", "blank": b, "tools": [t]} for b, t in steps]


# ---------------- 1) 批量视图与逐对序列一致 ----------------

def test_unite_batches_flatten_equals_steps():
    data = _netlist()
    steps = BH.unite_steps(data)
    batches = BH.unite_batches(data)
    flat = [(b["blank"], t) for b in batches for t in b["tools"]]
    assert flat == steps, (flat, steps)
    # PF 5→2，谐振器 3→1，Cbit 3→1，共 4 次。
    assert len(batches) == 4, batches
    assert batches[0]["blank"] == "bus" and batches[0]["tools"] == STUBS
    # 组边界断开：PF 的地批与谐振器地批是两次调用。
    assert batches[1]["blank"] == "ground_C_chip" and batches[1]["tools"] == ["bus"]
    assert batches[2]["tools"] == RES
    assert batches[3]["tools"] == PADS


# ---------------- 2) 批量 unite 成功 ----------------

def test_unite_batches_succeed_in_few_calls():
    data = _netlist()
    steps = BH.unite_steps(data)
    m = _BatchModeler(["ground_C_chip", "PF_bus"] + [f"PF_{s}" for s in STUBS]
                      + [f"{r}_obj" for r in RES] + [f"{p}_obj" for p in PADS])
    name_of = _member_objects()
    failures = []
    fail, tools, calls = BH._apply_unite_batches(
        _hfss(m), BH.unite_batches(data), name_of, failures)
    assert fail == 0, failures
    assert calls == 4, m.unite_calls
    assert failures == [], failures
    assert [len(c) for c in m.unite_calls] == [5, 2, 4, 4], m.unite_calls
    assert set(m.objs) == {"ground_C_chip"}, m.objs
    assert name_of["bus"] == "ground_C_chip", name_of
    for member in RES + PADS:
        assert name_of[member] == "ground_C_chip", (member, name_of[member])
    assert len(tools) == len(steps) == 11


def test_unite_batch_matches_pairwise_end_state():
    data = _netlist()
    names = ["ground_C_chip", "PF_bus"] + [f"PF_{s}" for s in STUBS] \
        + [f"{r}_obj" for r in RES] + [f"{p}_obj" for p in PADS]
    m1 = _BatchModeler(names)
    n1 = _member_objects()
    f1 = []
    fail1, tools1, _ = BH._apply_unite_batches(
        _hfss(m1), BH.unite_batches(data), n1, f1)

    m2 = _BatchModeler(names)
    n2 = _member_objects()
    f2 = []
    fail2, tools2, calls2 = BH._apply_unite_batches(
        _hfss(m2), _pairwise_batches(BH.unite_steps(data)), n2, f2)

    assert fail1 == fail2 == 0
    assert set(m1.objs) == set(m2.objs) == {"ground_C_chip"}
    assert n1 == n2
    assert len(tools1) == len(tools2) == len(BH.unite_steps(data)) == 11
    assert calls2 == len(BH.unite_steps(data)) == 11, m2.unite_calls


# ---------------- 3) 批量失败逐对回退 ----------------

def test_unite_batch_failure_falls_back_pairwise():
    data = _netlist()
    names = ["ground_C_chip", "PF_bus"] + [f"PF_{s}" for s in STUBS] \
        + [f"{r}_obj" for r in RES] + [f"{p}_obj" for p in PADS]
    m = _BatchModeler(names)
    m.fail_batch = True                 # 只让多参数批失败
    name_of = _member_objects()
    failures = []
    fail, _tools, calls = BH._apply_unite_batches(
        _hfss(m), BH.unite_batches(data), name_of, failures)
    assert fail == 0, failures
    # 3 个多参数批先试一次再逐对；PF 的 ground+bus 本来就是单对。
    assert calls == (1 + 4) + 1 + (1 + 3) + (1 + 3) == 14, m.unite_calls
    assert set(m.objs) == {"ground_C_chip"}, m.objs
    # 批量失败已由逐对回退恢复，只打 warn，不计入 failures。
    assert failures == [], failures
    # 没有对已并掉的对象重复 union：每次调用里的工具都不重复。
    for call in m.unite_calls:
        assert len(call) == len(set(call)), call


def test_batch_fallback_never_touches_modeler_getitem():
    """批量失败回退只走 raw 名字查询：不触发 modeler[name]（会 parse 整模型）。"""
    data = _netlist()
    names = ["ground_C_chip", "PF_bus"] + [f"PF_{s}" for s in STUBS] \
        + [f"{r}_obj" for r in RES] + [f"{p}_obj" for p in PADS]
    m = _BatchModeler(names)
    m.fail_batch = True
    failures = []
    fail, _tools, _calls = BH._apply_unite_batches(
        _hfss(m), BH.unite_batches(data), _member_objects(), failures)
    assert fail == 0 and failures == [], (fail, failures)
    assert m.getitem_calls == 0, m.getitem_calls
    assert m.oeditor.calls > 0, m.oeditor.calls
    assert set(m.objs) == {"ground_C_chip"}, m.objs


def test_unite_batch_exception_falls_back_pairwise():
    data = _netlist()
    names = ["ground_C_chip", "PF_bus"] + [f"PF_{s}" for s in STUBS] \
        + [f"{r}_obj" for r in RES] + [f"{p}_obj" for p in PADS]
    m = _BatchModeler(names)
    m.raise_batch = True                 # 多参数批抛错
    failures = []
    fail, _tools, calls = BH._apply_unite_batches(
        _hfss(m), BH.unite_batches(data), _member_objects(), failures)
    assert fail == 0, failures
    assert calls == 14, m.unite_calls
    assert set(m.objs) == {"ground_C_chip"}, m.objs
    assert failures == [], failures


def test_unite_partial_batch_does_not_reunion_merged_tools():
    """批量先并掉一部分再返回 False：已并的对象不再参与逐对重试。"""
    data = _netlist()
    names = ["ground_C_chip", "PF_bus"] + [f"PF_{s}" for s in STUBS] \
        + [f"{r}_obj" for r in RES] + [f"{p}_obj" for p in PADS]
    m = _BatchModeler(names)
    m.partial_merge = 2             # 每个多参数批先并 2 个，再返回 False
    failures = []
    fail, _tools, calls = BH._apply_unite_batches(
        _hfss(m), BH.unite_batches(data), _member_objects(), failures)
    assert fail == 0, (fail, failures)
    assert failures == [], failures
    assert set(m.objs) == {"ground_C_chip"}, m.objs
    # 第一次多参数批并掉了 PF_stub1/PF_stub2；它们不得出现在任何后续调用里。
    first = m.unite_calls[0]
    merged = first[1:3]
    assert merged == ["PF_stub1", "PF_stub2"], first
    for call in m.unite_calls[1:]:
        for name in merged:
            assert name not in call, (name, m.unite_calls)
    # 幸存工具各补一次逐对，没有重复。
    assert [c for c in m.unite_calls[1:4]] == [
        ["PF_bus", "PF_stub3"], ["PF_bus", "PF_stub4"], ["ground_C_chip", "PF_bus"]
    ], m.unite_calls


def test_unite_failure_count_matches_pairwise():
    """一个 pair 必败：批量回退后的 unite_fail 与逐对路径一致。"""
    data = _netlist()
    names = ["ground_C_chip", "PF_bus"] + [f"PF_{s}" for s in STUBS] \
        + [f"{r}_obj" for r in RES] + [f"{p}_obj" for p in PADS]
    bad = ("ground_C_chip", "u1_res_obj")
    m1 = _BatchModeler(names)
    m1.fail_pairs = {bad}
    n1, f1 = _member_objects(), []
    fail1, _, _ = BH._apply_unite_batches(
        _hfss(m1), BH.unite_batches(data), n1, f1)

    m2 = _BatchModeler(names)
    m2.fail_pairs = {bad}
    n2, f2 = _member_objects(), []
    fail2, _, _ = BH._apply_unite_batches(
        _hfss(m2), _pairwise_batches(BH.unite_steps(data)), n2, f2)

    assert fail1 == fail2 == 1, (fail1, fail2, f1, f2)
    assert len(f1) == len(f2) == 1, (f1, f2)
    assert set(m1.objs) == set(m2.objs)
    assert n1 == n2
    # 失败的工具留在模型里，供 render 的存活校验发现。
    assert "u1_res_obj" in m1.objs


def test_unite_default_is_pairwise_and_flag_batches():
    """默认逐对：每对一批，调用数=对数；开关打开才合并。"""
    data = _netlist()
    steps = BH.unite_steps(data)
    default = BH._unite_batch_plan(data, steps, False)
    batched = BH._unite_batch_plan(data, steps, True)
    assert len(default) == len(steps) == 11, default
    assert all(len(b["tools"]) == 1 for b in default), default
    assert len(batched) == 4, batched

    names = ["ground_C_chip", "PF_bus"] + [f"PF_{s}" for s in STUBS] \
        + [f"{r}_obj" for r in RES] + [f"{p}_obj" for p in PADS]
    m = _BatchModeler(names)
    failures = []
    fail, _tools, calls = BH._apply_unite_batches(
        _hfss(m), default, _member_objects(), failures)
    assert fail == 0 and failures == [], (fail, failures)
    assert calls == len(steps) == 11, m.unite_calls
    assert set(m.objs) == {"ground_C_chip"}, m.objs


# ---------------- 假 sheet：顶点 / 边 / 批量倒角 ----------------

class _V:
    def __init__(self, sheet, vid):
        self._sheet, self.id = sheet, vid

    @property
    def position(self):
        p = self._sheet._pos[self.id]
        return [p[0], p[1], 0.0]


class _E:
    def __init__(self, sheet, a, b):
        self.vertices = [_V(sheet, a), _V(sheet, b)]


class _Editor:
    def __init__(self, sheet, ids_reversed=False, with_ids=True,
                 poison_middle=False):
        self._s = sheet
        self._ids_reversed = ids_reversed
        self._with_ids = with_ids
        self._poison_middle = poison_middle
        if with_ids:
            self.GetVertexIDsFromObject = self._get_ids  # noqa: N815

    def _get_ids(self, name):
        ids = self._s.id_order()
        if self._ids_reversed:
            ids = ids[::-1]
        if self._poison_middle:
            # 首项刻意对上、其余倒序：旧版只看锚点会误判为正序。
            ids = [ids[0]] + ids[:0:-1]
        return ids

    def GetVertexPosition(self, vid):  # noqa: N802
        p = self._s._pos.get(vid)
        if p is None:
            raise RuntimeError(f"no vertex {vid}")
        return [repr(p[0]), repr(p[1]), "0"]


class _Prims:
    def __init__(self, editor):
        self.oeditor = editor


class _Sheet:
    """一张地 sheet。fillet 支持多顶点；stable / renumber 两种 id 变化。"""

    def __init__(self, pts, blendable=None, reverse_ids=True, id_mode="stable",
                 ids_reversed=False, with_ids=True, poison_middle=False):
        self.name = "ground"
        self._pos = {1000 + i: tuple(p) for i, p in enumerate(pts)}
        self._ring = list(self._pos)
        self._blendable = set(self._ring if blendable is None else blendable)
        self.reverse_ids = reverse_ids
        self.id_mode = id_mode
        self._next = 5000
        self.fillet_calls: list[list[int]] = []
        self.batch_fail = False
        self.raise_batch = False
        self._primitives = _Prims(_Editor(self, ids_reversed, with_ids,
                                          poison_middle))

    def id_order(self):
        return list(self._ring)

    @property
    def vertices(self):
        ids = self.id_order()
        if self.reverse_ids:
            ids = ids[::-1]
        return [_V(self, i) for i in ids]

    @property
    def vertex_positions(self):
        return [[*self._pos[i], 0.0] for i in self.id_order()]

    @property
    def edges(self):
        n = len(self._ring)
        return [_E(self, self._ring[i], self._ring[(i + 1) % n]) for i in range(n)]

    def _new_id(self):
        self._next += 1
        return self._next

    def fillet(self, vertices=None, radius=None):
        ids = list(vertices or [])
        self.fillet_calls.append(ids)
        if len(ids) > 1 and self.raise_batch:
            raise RuntimeError("injected batch fillet error")
        if len(ids) > 1 and self.batch_fail:
            return False
        if any(v not in self._pos for v in ids):
            return False
        if any(v not in self._blendable for v in ids):
            return False
        for vid in ids:
            if vid not in self._pos:
                continue
            k = self._ring.index(vid)
            p = self._pos[vid]
            a = self._pos[self._ring[k - 1]]
            b = self._pos[self._ring[(k + 1) % len(self._ring)]]
            new = []
            for q in (a, b):
                length = math.dist(p, q) or 1.0
                s = min(0.25, 0.5 * length) / length
                nid = self._new_id()
                self._pos[nid] = (p[0] + (q[0] - p[0]) * s, p[1] + (q[1] - p[1]) * s)
                new.append(nid)
            self._ring[k:k + 1] = new
            del self._pos[vid]
            self._blendable.discard(vid)
        if self.id_mode == "renumber":
            self._renumber()
        return True

    def _renumber(self):
        old = list(self._ring)
        mapping = {i: self._new_id() for i in old}
        self._pos = {mapping[i]: self._pos[i] for i in old}
        self._blendable = {mapping[i] for i in old if i in self._blendable}
        self._ring = [mapping[i] for i in old]


def _corner_targets(step=80.0):
    """正八边形 8 个顶点：每个都是真尖角（135°），坐标与顶点完全重合。"""
    pts = [(step * math.cos(math.pi / 4 * i), step * math.sin(math.pi / 4 * i))
           for i in range(8)]
    return pts, [[p[0], p[1]] for p in pts]


def _modeler_with(sheet):
    return _hfss({"ground": sheet})


# ---------------- 4) 倒角批量成功 ----------------

def test_fillet_batches_reduce_calls():
    pts, targets = _corner_targets()
    sheet = _Sheet(pts)
    stats = {}
    done, failed = BH.fillet_after_unite(
        _modeler_with(sheet), "ground", targets, radius_um=1.5,
        batch_size=6, stats=stats)
    assert done == len(targets) and failed == 0, (done, failed)
    # 8 个目标、每批 6：两次调用（6 + 2），而不是 8 次单点。
    assert [len(c) for c in sheet.fillet_calls] == [6, 2], sheet.fillet_calls
    assert stats["calls"] == 2, stats


def test_fillet_default_batch_is_one():
    """默认逐点：调用数 = 目标数，每批 1 个。"""
    pts, targets = _corner_targets()
    sheet = _Sheet(pts)
    stats = {}
    done, failed = BH.fillet_after_unite(
        _modeler_with(sheet), "ground", targets, radius_um=1.5, stats=stats)
    assert done == len(targets) and failed == 0, (done, failed)
    assert len(sheet.fillet_calls) == len(targets), sheet.fillet_calls
    assert all(len(c) == 1 for c in sheet.fillet_calls), sheet.fillet_calls
    assert stats["batch_size"] == 1 and stats["calls"] == len(targets), stats


def test_fillet_batch_flag_reaches_cfg():
    """CLI 开关写进 cfg；默认每批 6 / 慢表 / 批量 unite。"""
    import json
    seen = {}
    orig = BH.render_netlist

    def fake(data, cfg=None, **kw):
        seen["cfg"] = dict(cfg or {})
        return {}

    BH.render_netlist = fake
    try:
        assert BH.main(["--netlist", str(SAMPLE), "--dry-run",
                        "--fillet-batch", "6"]) == 0
        assert seen["cfg"]["fillet_batch"] == 6, seen
        assert BH.main(["--netlist", str(SAMPLE), "--dry-run"]) == 0
        assert seen["cfg"]["fillet_batch"] == 6, seen
        assert seen["cfg"]["fillet_fast_table"] is False, seen
        assert seen["cfg"]["unite_batch"] is True, seen
        assert BH.main(["--netlist", str(SAMPLE), "--dry-run",
                        "--fillet-fast-table", "--unite-batch"]) == 0
        assert seen["cfg"]["fillet_fast_table"] is True, seen
        assert seen["cfg"]["unite_batch"] is True, seen
    finally:
        BH.render_netlist = orig
    # 顺带确认样例网表确实存在且可读，避免上面的门禁被空文件骗过。
    assert json.loads(SAMPLE.read_text(encoding="utf-8"))["format"] == "qaotu-netlist"


# ---------------- 5) 倒角批量失败逐点回退 ----------------

def test_fillet_batch_failure_falls_back_to_single():
    pts, targets = _corner_targets()
    sheet = _Sheet(pts)
    sheet.batch_fail = True             # 多顶点批失败，单点成功
    done, failed = BH.fillet_after_unite(
        _modeler_with(sheet), "ground", targets, radius_um=1.5, batch_size=6)
    assert done == len(targets) and failed == 0, (done, failed)
    # 两次批量失败 + 8 次单点 = 10 次调用。
    sizes = [len(c) for c in sheet.fillet_calls]
    assert sizes.count(6) == 1 and sizes.count(2) == 1, sizes
    assert sum(1 for n in sizes if n == 1) == 8, sizes


def test_fillet_batch_exception_falls_back_to_single():
    pts, targets = _corner_targets()
    sheet = _Sheet(pts)
    sheet.raise_batch = True          # 多顶点批抛错，单点成功
    done, failed = BH.fillet_after_unite(
        _modeler_with(sheet), "ground", targets, radius_um=1.5, batch_size=6)
    assert done == len(targets) and failed == 0, (done, failed)
    assert sum(1 for c in sheet.fillet_calls if len(c) == 1) == len(targets)


# ---------------- 6) 批内 stale：整表重读重选 ----------------

def test_fillet_batch_stale_triggers_reread_and_reselect():
    pts, targets = _corner_targets()
    sheet = _Sheet(pts, id_mode="renumber")   # 每批倒完 id 全换
    done, failed = BH.fillet_after_unite(
        _modeler_with(sheet), "ground", targets, radius_um=1.5, batch_size=4)
    assert done == len(targets) and failed == 0, (done, failed)
    # 第二批起每个 id 都已失效，必须重读重选后才能继续；没有把 stale 算失败。
    assert all(len(c) > 1 for c in sheet.fillet_calls), sheet.fillet_calls


# ---------------- 7) 顶点 id 倒序探测 ----------------

def test_vertex_table_probes_reversed_ids():
    pts, _ = _corner_targets()
    for ids_reversed in (False, True):
        sheet = _Sheet(pts, reverse_ids=True, ids_reversed=ids_reversed)
        table = BH._vertex_table_fast(sheet)
        got = {vid: p for vid, p in table}
        want = {vid: [*p, 0.0] for vid, p in sheet._pos.items()}
        assert got == want, (ids_reversed, got, want)


def test_vertex_table_falls_back_when_bulk_ids_missing():
    pts, _ = _corner_targets()
    sheet = _Sheet(pts, with_ids=False)   # oEditor 没有 GetVertexIDsFromObject
    table = BH._vertex_table_fast(sheet)
    got = {vid: p for vid, p in table}
    want = {vid: [*p, 0.0] for vid, p in sheet._pos.items()}
    assert got == want, (got, want)


def test_vertex_table_rejects_poisoned_bulk_order():
    """首项对、中/末错：只看锚点会误配，三点核对必须退回逐顶点表。"""
    pts, _ = _corner_targets()
    sheet = _Sheet(pts, poison_middle=True)
    table = BH._vertex_table_fast(sheet)
    got = {vid: p for vid, p in table}
    want = {vid: [*p, 0.0] for vid, p in sheet._pos.items()}
    assert got == want, (got, want)


def test_vertex_table_switch_default_slow():
    """默认逐点读表；--fillet-fast-table 才走批量快表。"""
    counts = {"slow": 0, "fast": 0}
    orig_slow, orig_fast = BH._vertex_table, BH._vertex_table_fast

    def slow(obj):
        counts["slow"] += 1
        return orig_slow(obj)

    def fast(obj):
        counts["fast"] += 1
        return orig_fast(obj)

    BH._vertex_table = slow
    BH._vertex_table_fast = fast
    try:
        pts, targets = _corner_targets()
        sheet = _Sheet(pts)
        done, failed = BH.fillet_after_unite(
            _modeler_with(sheet), "ground", targets, radius_um=1.5)
        assert done == len(targets) and failed == 0, (done, failed)
        assert counts["slow"] >= 1 and counts["fast"] == 0, counts

        counts.update(slow=0, fast=0)
        sheet2 = _Sheet(pts)
        done, failed = BH.fillet_after_unite(
            _modeler_with(sheet2), "ground", targets, radius_um=1.5,
            fast_table=True)
        assert done == len(targets) and failed == 0, (done, failed)
        assert counts["fast"] >= 1, counts
    finally:
        BH._vertex_table = orig_slow
        BH._vertex_table_fast = orig_fast


# ---------------- 8) BoundarySetup 重试 ----------------

class _OdesignRetry:
    def __init__(self, fails, sentinel):
        self.fails = fails
        self.calls = 0
        self.sentinel = sentinel

    def GetModule(self, name):
        self.calls += 1
        if self.calls <= self.fails:
            raise RuntimeError("grpc GetModule boom")
        return self.sentinel


class _HfssRetry:
    def __init__(self, odesign):
        self.odesign = odesign


def test_boundary_module_retries_then_succeeds():
    sentinel = object()
    od = _OdesignRetry(fails=2, sentinel=sentinel)
    got = BH._boundary_module(_HfssRetry(od), attempts=3, delay_s=0)
    assert got is sentinel
    assert od.calls == 3, od.calls


class _Boundary:
    def __init__(self):
        self.calls = []

    def AssignPerfectE(self, args):
        self.calls.append(args)


def test_pec_uses_boundary_retry():
    """_assign_pec_sheets 走 _boundary_module：前两次失败也能赋上 PEC。"""
    boundary = _Boundary()
    od = _OdesignRetry(fails=2, sentinel=boundary)
    hfss = _hfss(_BatchModeler(["gnd"]))
    hfss.odesign = od
    assert BH._assign_pec_sheets(hfss, ["gnd"], boundary_name="Metal_PEC") is True
    assert od.calls == 3, od.calls
    assert len(boundary.calls) == 1, boundary.calls


def test_boundary_module_raises_after_retries():
    od = _OdesignRetry(fails=5, sentinel=object())
    try:
        BH._boundary_module(_HfssRetry(od), attempts=3, delay_s=0)
    except RuntimeError as exc:
        assert "BoundarySetup" in str(exc), exc
        assert "3" in str(exc), exc
    else:
        raise AssertionError("GetModule 连续失败必须抛错，不能吞")
    assert od.calls == 3, od.calls


if __name__ == "__main__":
    run_as_script(globals())
