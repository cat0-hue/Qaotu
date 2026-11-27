# -*- coding: utf-8 -*-
"""C1：渲染端六条正确性守卫（设计机，不连 AEDT）。

覆盖：PF 合同、颜色开关、add_sheet 孔失败、桥复制失败/自检、replicate
死路径、subtract / unite 的布尔验证。每个用例都先在旧行为上会失败。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_build_guards.py
"""
from __future__ import annotations

import fnmatch
import json
from pathlib import Path

from Qaotu.src.tests.arch_hooks import load_build_hfss, run_as_script

BH = load_build_hfss()
SAMPLE = Path(__file__).resolve().parents[1] / "out" / "sample_netlist.json"


# ---------------- 假 modeler / hfss ----------------

class _Obj:
    def __init__(self, name, faces=4):
        self.name = name
        self.faces = [object()] * faces
        self.edges = [object()] * faces
        self.material_name = None


class _OEditor:
    def __init__(self, modeler):
        self.modeler = modeler

    def GetMatchedObjectName(self, pattern):
        return [n for n in self.modeler.objs if fnmatch.fnmatch(n, pattern)]


class _Modeler:
    def __init__(self):
        self.objs: dict[str, _Obj] = {}
        self.deleted: list[str] = []
        self.oeditor = _OEditor(self)
        self.hole_error = False

    def _add(self, name):
        obj = _Obj(name)
        self.objs[name] = obj
        return obj

    def create_rectangle(self, orientation=None, origin=None, sizes=None, name=None):
        return self._add(name)

    def create_box(self, pos, sizes, name=None, matname=None):
        obj = self._add(name)
        obj.material_name = matname
        return obj

    def create_polyline(self, pts, close_surface=False, cover_surface=False, name=None):
        return self._add(name)

    def __getitem__(self, name):
        return self.objs[name]

    def delete(self, names):
        if isinstance(names, str):
            names = [names]
        for n in names:
            self.deleted.append(n)
            self.objs.pop(n, None)

    def subtract(self, blank, tools, keep_originals=False):
        if self.hole_error:
            raise RuntimeError("injected hole subtract failure")
        self.objs[blank].faces = self.objs[blank].faces + [object()]
        return True

    def unite(self, names):
        a, b = names
        self.objs[a].faces = self.objs[a].faces + self.objs[b].faces
        del self.objs[b]
        return True

    def set_working_coordinate_system(self, name):
        pass

    @property
    def object_names(self):
        return list(self.objs)


class _Design:
    def GetModule(self, name):
        return self

    def AssignPerfectE(self, args):
        self.pec = args


class _HFSS:
    def __init__(self, modeler):
        self.modeler = modeler
        self.odesign = _Design()


class _NoCloneModeler(_Modeler):
    """DuplicateAlongLine 返回 False、不建任何复制件。"""

    def duplicate_along_line(self, names, vector, clones=0, duplicate_assignment=True):
        return False


class _LiarModeler(_Modeler):
    """DuplicateAlongLine 返回非空但实际没复制（旧代码会乐观计数）。"""

    def duplicate_along_line(self, names, vector, clones=0, duplicate_assignment=True):
        return ["AB_phantom"]


def _square(x0=0.0, y0=0.0, s=1.0):
    return [(x0, y0), (x0 + s, y0), (x0 + s, y0 + s), (x0, y0 + s)]


def _bridge(xc, name):
    return {"a": 10.0, "b": 4.0, "c": 2.0, "d": 6.0, "h": 5.0,
            "xc": xc, "yc": 0.0, "s": 8.0, "segment": "bus_pf",
            "name": name, "z_um": 0.0}


# ---------------- 1) PF 合同 ----------------

def test_purcell_filter_is_a_contract_error():
    """没有 PF 实例时，合同报错；内部取 PF 抛 ValueError 而不是 StopIteration。"""
    base = {"format": "qaotu-netlist", "instances": [{"kind": "cbit"}],
            "splice": {}, "ports": [], "bridges": [],
            "units": {"length": "um"}}
    assert "missing purcell_filter instance" in BH.check_netlist(base)

    base["instances"] = [{"kind": "purcell_filter"}]
    assert "missing purcell_filter instance" not in BH.check_netlist(base)
    assert BH._purcell_filter(base)["kind"] == "purcell_filter"

    try:
        BH._purcell_filter({"instances": [{"kind": "cbit"}]})
    except ValueError as exc:
        assert "purcell_filter" in str(exc)
    else:
        raise AssertionError("缺 PF 必须抛 ValueError")


# ---------------- 2) 颜色开关 ----------------

def test_color_flag_reaches_the_renderer():
    """cfg['color'] 在渲染入口写进 _COLOR_ON；--no-color 不再是死开关。"""
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    BH.render_netlist(data, cfg={"color": False})
    assert BH._COLOR_ON is False
    BH.render_netlist(data, cfg={"color": True})
    assert BH._COLOR_ON is True


# ---------------- 3) add_sheet 孔失败 ----------------

def test_add_sheet_drops_the_sheet_when_a_hole_fails():
    """孔减法失败：整张面删除并返回 None，不留未赋 PEC 的孤儿孔。"""
    m = _Modeler()
    m.hole_error = True
    made = BH.add_sheet(m, "s", [_square(), _square(0.2, 0.2, 0.2)], 0.0)
    assert made is None
    assert set(m.deleted) == {"s", "s_h0"}, m.deleted
    assert not m.objs


def test_add_sheet_drops_the_sheet_when_a_hole_ring_is_degenerate():
    """孔环退化：同样整张丢掉，不返回一个带实心孔的面。"""
    m = _Modeler()
    made = BH.add_sheet(m, "s", [_square(), [(0.2, 0.2), (0.3, 0.3)]], 0.0)
    assert made is None
    assert "s" not in m.objs


# ---------------- 4) 桥复制与自检 ----------------

def test_bridge_duplicate_false_falls_back_and_still_counts():
    """DuplicateAlongLine 返回 False：逐个回退建，最终片数和 built 一致。"""
    m = _NoCloneModeler()
    failures = []
    built = BH.build_bridges(_HFSS(m), {"bridges": [_bridge(0, "a"), _bridge(10, "b"),
                                                    _bridge(20, "c")]}, {}, failures)
    plates = [n for n in m.objs if n.endswith("_plate")]
    assert built == 3, built
    assert len(plates) == 3, plates
    assert failures == [], failures


def test_bridge_selfcheck_overrides_optimistic_count():
    """复制声称成功但没建对象：自检以实际片数为准，并记 failure。"""
    m = _LiarModeler()
    failures = []
    built = BH.build_bridges(_HFSS(m), {"bridges": [_bridge(0, "a"), _bridge(10, "b"),
                                                    _bridge(20, "c")]}, {}, failures)
    plates = [n for n in m.objs if n.endswith("_plate")]
    assert len(plates) == 1, plates
    assert built == 1, built
    assert any("selfcheck" in f for f in failures), failures


def test_bridge_replicate_is_rejected_explicitly():
    """旧的 replicate 模板条目：显式报未实现，不静默少桥。"""
    item = _bridge(0, "a")
    item["replicate"] = {"dx_um": 10.0, "clones": 2}
    failures = []
    built = BH.build_bridges(_HFSS(_NoCloneModeler()), {"bridges": [item]}, {}, failures)
    assert built == 0
    assert any("replicate" in f for f in failures), failures


# ---------------- 5) subtract / unite 验证 ----------------

def test_subtract_verification_prefers_area_then_edges():
    """subtract 成功不能只看没抛异常：面积或边数必须变，地必须还在。"""
    before = {"faces": 1, "edges": 4, "area": 100.0}
    assert BH._subtract_failure(before, {"faces": 1, "edges": 8, "area": 80.0}) is None
    assert "面积" in BH._subtract_failure(
        before, {"faces": 1, "edges": 4, "area": 100.0})
    # 2D sheet 挖孔后面数仍是 1；面积读不到时退回边数。
    flat = {"faces": 1, "edges": 4, "area": None}
    assert BH._subtract_failure(flat, {"faces": 1, "edges": 8, "area": None}) is None
    assert "边数" in BH._subtract_failure(
        flat, {"faces": 1, "edges": 4, "area": None})
    assert "消失" in BH._subtract_failure(before, None)


def test_bool_shape_reads_faces_and_edges():
    """形状指纹逐项读取；读不到的项留 None，不整体失败。"""
    m = _Modeler()
    m._add("gnd")
    shape = BH._bool_shape(_HFSS(m), "gnd")
    assert shape == {"faces": 4, "edges": 4, "area": None}, shape
    assert BH._bool_shape(_HFSS(m), "missing") is None


def test_unite_verification_detects_surviving_tools():
    """unite 返回 True 但工具对象还在，必须算失败。"""
    assert BH._unite_leftovers(["b"], {"b", "c"}) == ["b"]
    assert BH._unite_leftovers(["b"], {"a"}) == []


if __name__ == "__main__":
    run_as_script(globals())
