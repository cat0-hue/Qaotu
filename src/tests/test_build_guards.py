# -*- coding: utf-8 -*-
"""C1：渲染端六条正确性守卫（设计机，不连 AEDT）。

覆盖：PF 合同、颜色开关、add_sheet 孔失败、桥复制失败/自检、replicate
死路径、subtract / unite 的布尔验证。每个用例都先在旧行为上会失败。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_build_guards.py
"""
from __future__ import annotations

import contextlib
import fnmatch
import io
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

    def GetFaceIDs(self, name):
        return list(range(len(self.modeler.objs[name].faces)))

    def GetVertexIDsFromObject(self, name):
        return list(range(len(self.modeler.objs[name].edges)))


class _Modeler:
    def __init__(self):
        self.objs: dict[str, _Obj] = {}
        self.deleted: list[str] = []
        self.oeditor = _OEditor(self)
        self.hole_error = False
        self.polyline_calls: list[dict] = []

    def _add(self, name):
        obj = _Obj(name)
        self.objs[name] = obj
        return obj

    def create_rectangle(self, orientation=None, origin=None, sizes=None, name=None):
        return self._add(name)

    def create_box(self, origin, sizes, name=None, material=None):
        obj = self._add(name)
        obj.material_name = material
        return obj

    def create_polyline(self, pts, close_surface=False, cover_surface=False,
                        name=None, segment_type=None):
        kinds = list(segment_type) if segment_type else None
        self.polyline_calls.append({"name": name, "segment_type": kinds,
                                    "n_pts": len(pts)})
        obj = self._add(name)
        obj.segment_type = kinds
        return obj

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


class _ArcFailModeler(_Modeler):
    """一看到 segment_type 就抛错：模拟 AEDT 拒绝三点弧组合。"""

    def create_polyline(self, pts, close_surface=False, cover_surface=False,
                        name=None, segment_type=None):
        if segment_type:
            raise RuntimeError("injected arc failure")
        return super().create_polyline(pts, close_surface=close_surface,
                                       cover_surface=cover_surface, name=name)


# ---------------- 桥墩材料：创建时一次赋值 + 一次回读 ----------------

class _MatObj:
    """记录材料写入/回读次数、创建参数；``readback`` 可覆盖回读值。"""

    def __init__(self, name, material=None, origin=None, sizes=None):
        self.name = name
        self._material = material
        self.material_sets = 1 if material is not None else 0   # create_* 时写一次
        self.material_reads = 0
        self.readback = None
        self.origin = list(origin) if origin is not None else None
        self.sizes = list(sizes) if sizes is not None else None

    @property
    def material_name(self):
        self.material_reads += 1
        return self.readback if self.readback is not None else self._material

    @material_name.setter
    def material_name(self, value):
        self.material_sets += 1
        self._material = value


class _MatOEditor:
    def __init__(self, modeler):
        self.modeler = modeler

    def GetMatchedObjectName(self, pattern):
        return [n for n in self.modeler.objs if fnmatch.fnmatch(n, pattern)]

    def GetFaceIDs(self, name):
        return list(range(len(self.modeler.objs[name].faces)))

    def GetVertexIDsFromObject(self, name):
        return list(range(len(self.modeler.objs[name].edges)))


class _MatModeler:
    """pyaedt 路径：create_*(material=) 在创建时写材料；额外 setter 即重复赋值。"""

    def __init__(self):
        self.objs: dict[str, _MatObj] = {}
        self.oeditor = _MatOEditor(self)

    def _add(self, name, material=None, origin=None, sizes=None):
        obj = _MatObj(name, material, origin, sizes)
        self.objs[name] = obj
        return obj

    def create_rectangle(self, orientation=None, origin=None, sizes=None, name=None):
        return self._add(name, None, origin, sizes)

    def create_box(self, origin, sizes, name=None, material=None):
        return self._add(name, material, origin, sizes)

    def duplicate_along_line(self, names, vector, clones=0, duplicate_assignment=True):
        return False                    # 单座 run 不走到这里

    def delete(self, names):
        if isinstance(names, str):
            names = [names]
        for n in names:
            self.objs.pop(n, None)

    def __getitem__(self, name):
        return self.objs[name]


def _attr_value(args, key):
    """属性记录是扁平 [key, value, ...] 列表；取 key 后的值。"""
    try:
        return args[args.index(key) + 1]
    except (ValueError, IndexError):
        return None


class _RawOEditor:
    """raw oeditor.CreateRectangle/CreateBox；记录参数与调用次数。"""

    def __init__(self, modeler):
        self.modeler = modeler
        self.calls = []
        self.fail = set()
        self.readback = {}

    def GetMatchedObjectName(self, pattern):
        return [n for n in self.modeler.objs if fnmatch.fnmatch(n, pattern)]

    def GetFaceIDs(self, name):
        return list(range(len(self.modeler.objs[name].faces)))

    def GetVertexIDsFromObject(self, name):
        return list(range(len(self.modeler.objs[name].edges)))

    def GetPropertyValue(self, tab, name, prop):
        self.calls.append(("GetPropertyValue", name, prop))
        if name in self.readback:
            return self.readback[name]
        return self.modeler.objs[name].material_name

    def _create(self, kind, arg1, arg2, origin_keys, size_keys):
        self.calls.append((kind, arg1, arg2))
        if kind in self.fail:
            raise RuntimeError(f"injected raw {kind} failure")
        name = _attr_value(arg2, "Name:=")
        mat = _attr_value(arg2, "MaterialValue:=")
        mat = mat.strip('"') if isinstance(mat, str) else mat
        origin = [_attr_value(arg1, k) for k in origin_keys]
        sizes = [_attr_value(arg1, k) for k in size_keys]
        self.modeler._add(name, mat, origin, sizes)
        return name

    def CreateRectangle(self, arg1, arg2):
        return self._create("CreateRectangle", arg1, arg2,
                            ("XStart:=", "YStart:=", "ZStart:="),
                            ("Width:=", "Height:="))

    def CreateBox(self, arg1, arg2):
        return self._create("CreateBox", arg1, arg2,
                            ("XPosition:=", "YPosition:=", "ZPosition:="),
                            ("XSize:=", "YSize:=", "ZSize:="))


class _RawModeler(_MatModeler):
    """pyaedt 路径可回退；raw 成功时不应调用它们。"""

    def __init__(self):
        super().__init__()
        self.raw = _RawOEditor(self)
        self.oeditor = self.raw
        self.pyaedt_creates = []

    def create_rectangle(self, orientation=None, origin=None, sizes=None, name=None):
        self.pyaedt_creates.append(("rect", name))
        return super().create_rectangle(orientation=orientation, origin=origin,
                                        sizes=sizes, name=name)

    def create_box(self, origin, sizes, name=None, material=None):
        self.pyaedt_creates.append(("box", name))
        return super().create_box(origin, sizes, name=name, material=material)


def _run_bridges(modeler, bridges):
    failures = []
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        built = BH.build_bridges(_HFSS(modeler), {"bridges": bridges}, {}, failures)
    return built, failures, out.getvalue()


def _square(x0=0.0, y0=0.0, s=1.0):
    return [(x0, y0), (x0 + s, y0), (x0 + s, y0 + s), (x0, y0 + s)]


def _line_arc_loop():
    """三条直线 + 半圆组成的闭合环：首末段都是直线，可安全 close_surface。"""
    import math
    pts = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    segs = [
        {"kind": "line", "p0": [0.0, 0.0], "p1": [10.0, 0.0]},
        {"kind": "line", "p0": [10.0, 0.0], "p1": [10.0, 10.0]},
        {"kind": "line", "p0": [10.0, 10.0], "p1": [0.0, 10.0]},
        {"kind": "arc", "p0": [0.0, 10.0], "p1": [0.0, 0.0],
         "a0": math.pi / 2, "a1": 3 * math.pi / 2, "ccw": True,
         "c": [0.0, 5.0], "r": 5.0},
    ]
    return pts, segs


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


def test_gap_nonmodel_help_documents_opt_in():
    """--gap-nonmodel 默认关闭；help 说明开启后可能丢网格。"""
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            BH.main(["--help"])
    except SystemExit as exc:
        assert exc.code == 0
    else:
        raise AssertionError("--help 应抛 SystemExit(0)")
    text = out.getvalue()
    assert "--gap-nonmodel" in text
    assert "默认关闭" in text and "可能丢网格" in text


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


# ---------------- 3b) 金属环：原生弧 / 回退 ----------------

def test_add_sheet_uses_native_arcs_for_arc_ring():
    """带 arc_segments 的环走 create_polyline(segment_type=Arc...)。"""
    m = _Modeler()
    pts, segs = _line_arc_loop()
    made = BH.add_sheet(m, "s", [{"points": pts, "arc_segments": segs}], 0.0)
    assert made == "s"
    assert m.objs["s"].segment_type.count("Arc") == 1, m.objs["s"].segment_type
    assert m.polyline_calls[-1]["segment_type"].count("Arc") == 1
    assert m.deleted == []


def test_add_sheet_falls_back_to_polyline_when_arc_build_fails():
    """AEDT 拒绝弧组合：删半成品、回退点列建面，sheet 仍存在。"""
    m = _ArcFailModeler()
    pts, segs = _line_arc_loop()
    made = BH.add_sheet(m, "s", [{"points": pts, "arc_segments": segs}], 0.0)
    assert made == "s"
    assert m.objs["s"].segment_type is None
    assert any(c["segment_type"] is None for c in m.polyline_calls)
    assert set(m.objs) == {"s"}


def test_add_sheet_without_arcs_is_unchanged():
    """无弧环仍走原来的点列路径，不产生 segment_type。"""
    m = _Modeler()
    made = BH.add_sheet(m, "s", [_square()], 0.0)
    assert made == "s"
    assert m.objs["s"].segment_type is None
    assert len(m.polyline_calls) == 1


def test_add_sheet_arc_rings_keep_object_count():
    """外环带弧、孔不带弧：对象数与纯点列路径一致（外环 + 孔）。"""
    pts, segs = _line_arc_loop()
    plain = _Modeler()
    BH.add_sheet(plain, "s", [pts, _square(-0.5, -0.5, 0.2)], 0.0)
    arced = _Modeler()
    BH.add_sheet(arced, "s", [{"points": pts, "arc_segments": segs},
                              _square(-0.5, -0.5, 0.2)], 0.0)
    assert set(arced.objs) == set(plain.objs) == {"s", "s_h0"}
    assert len(arced.polyline_calls) == len(plain.polyline_calls) == 2
    assert arced.polyline_calls[0]["segment_type"].count("Arc") == 1
    assert arced.polyline_calls[1]["segment_type"] is None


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


# ---------------- 4b) 桥墩材料：只赋一次、回读失败可见 ----------------

def test_bridge_post_material_assigned_once_and_read_once():
    """create_box 已写材料：不再重复赋值；每颗种子只回读一次。"""
    m = _MatModeler()
    built, failures, out = _run_bridges(m, [_bridge(0, "a")])
    assert built == 1, built
    assert failures == [], failures
    post0 = m.objs["AB_bus_pf_post0"]
    post1 = m.objs["AB_bus_pf_post1"]
    # 每个桥墩在创建时只写一次材料，没有 _set_solid_material 的第二次写。
    assert post0.material_sets == 1, post0.material_sets
    assert post1.material_sets == 1, post1.material_sets
    # 每颗种子只回读第一个桥墩一次；第二个不读。
    assert post0.material_reads == 1, post0.material_reads
    assert post1.material_reads == 0, post1.material_reads
    create = next(l for l in out.splitlines() if "bridges.seed.create" in l)
    material = next(l for l in out.splitlines() if "bridges.seed.material" in l)
    assert "n=3" in create, create       # 1 rectangle + 2 box
    assert "n=1" in material, material   # 每颗种子一次回读


def test_bridge_material_mismatch_fails_loudly_and_removes_partial_seed():
    """回读不是 pec：记 failure、打印 FAILED、删掉半成品、built 不计。"""
    m = _MatModeler()
    orig = m.create_box

    def bad_create_box(origin, sizes, name=None, material=None):
        obj = orig(origin, sizes, name=name, material=material)
        if name.endswith("_post0"):
            obj.readback = "vacuum"
        return obj

    m.create_box = bad_create_box
    built, failures, out = _run_bridges(m, [_bridge(0, "a")])
    assert built == 0, built
    assert any("材料" in f and "pec" in f for f in failures), failures
    assert "FAILED" in out, out
    # 半成品连同顶板一起删掉，模型不留孤儿对象。
    assert m.objs == {}, m.objs


def test_material_failure_does_not_break_other_segments():
    """一段材料坏：该段不建，其他段照建，自检仍按实际片数核对。"""
    m = _MatModeler()
    orig = m.create_box

    def bad_create_box(origin, sizes, name=None, material=None):
        obj = orig(origin, sizes, name=name, material=material)
        if name == "AB_bus_pf_post0":
            obj.readback = "vacuum"
        return obj

    m.create_box = bad_create_box
    bridges = [_bridge(0, "a"), dict(_bridge(0, "b"), segment="other")]
    built, failures, out = _run_bridges(m, bridges)
    assert built == 1, built
    assert sorted(n for n in m.objs if n.endswith("_plate")) == ["AB_other_plate"]
    assert any("材料" in f for f in failures), failures
    assert "[bridge] 自检：桥面 1 片（期望 1）" in out, out


def test_bridge_uses_raw_create_without_pyaedt_wrapper():
    """raw 可用时每颗种子只调 3 次 Create*，几何/命名与 pyaedt 路径逐项相同。"""
    m = _RawModeler()
    built, failures, out = _run_bridges(m, [_bridge(0, "a")])
    assert built == 1, built
    assert failures == [], failures
    assert m.pyaedt_creates == [], m.pyaedt_creates
    kinds = [c[0] for c in m.raw.calls]
    assert kinds.count("CreateRectangle") == 1, kinds
    assert kinds.count("CreateBox") == 2, kinds
    assert kinds.count("GetPropertyValue") == 1, kinds
    create = next(l for l in out.splitlines() if "bridges.seed.create" in l)
    material = next(l for l in out.splitlines() if "bridges.seed.material" in l)
    assert "n=3" in create, create
    assert "n=1" in material, material
    # 与 pyaedt 路径同一输入：位置、尺寸、名字完全一致。
    ref = _MatModeler()
    _run_bridges(ref, [_bridge(0, "a")])
    for name in ("AB_bus_pf_plate", "AB_bus_pf_post0", "AB_bus_pf_post1"):
        assert m.objs[name].origin == ref.objs[name].origin, name
        assert m.objs[name].sizes == ref.objs[name].sizes, name


def test_bridge_raw_failure_falls_back_per_call():
    """raw CreateBox 失败只影响该次调用：顶板仍 raw，桥墩逐次退回 pyaedt。"""
    m = _RawModeler()
    m.raw.fail.add("CreateBox")
    built, failures, _ = _run_bridges(m, [_bridge(0, "a")])
    assert built == 1, built
    assert failures == [], failures
    assert [c for c in m.pyaedt_creates if c[0] == "rect"] == [], m.pyaedt_creates
    assert [c for c in m.pyaedt_creates if c[0] == "box"] == [
        ("box", "AB_bus_pf_post0"), ("box", "AB_bus_pf_post1")], m.pyaedt_creates
    assert m.objs["AB_bus_pf_post0"].material_sets == 1


def test_bridge_raw_material_mismatch_fails_loudly_and_removes_seed():
    """raw 回读不是 pec：记 failure、打印 FAILED、删光半成品、built 不计。"""
    m = _RawModeler()
    m.raw.readback["AB_bus_pf_post0"] = "vacuum"
    built, failures, out = _run_bridges(m, [_bridge(0, "a")])
    assert built == 0, built
    assert any("材料" in f and "pec" in f for f in failures), failures
    assert "FAILED" in out, out
    assert m.objs == {}, m.objs


# ---------------- 5) subtract / unite 验证 ----------------

def test_subtract_verification_prefers_vertices():
    """subtract 成功不能只看没抛异常：顶点数必须变，地必须还在。"""
    before = {"faces": 1, "vertices": 4}
    assert BH._subtract_failure(before, {"faces": 1, "vertices": 8}) is None
    assert "顶点数" in BH._subtract_failure(
        before, {"faces": 1, "vertices": 4})
    # 读不到顶点数时退回面数。
    assert BH._subtract_failure(
        {"faces": 1, "vertices": None}, {"faces": 2, "vertices": None}) is None
    assert "面数" in BH._subtract_failure(
        {"faces": 1, "vertices": None}, {"faces": 1, "vertices": None})
    assert "消失" in BH._subtract_failure(before, None)


def test_bool_shape_uses_raw_queries():
    """形状指纹走 raw oeditor 查询，不碰 hfss.modeler[name]。"""
    m = _Modeler()
    m._add("gnd")
    shape = BH._bool_shape(_HFSS(m), "gnd")
    assert shape == {"faces": 4, "vertices": 4}, shape
    assert BH._bool_shape(_HFSS(m), "missing") is None


def test_unite_verification_detects_surviving_tools():
    """unite 返回 True 但工具对象还在，必须算失败。"""
    assert BH._unite_leftovers(["b"], {"b", "c"}) == ["b"]
    assert BH._unite_leftovers(["b"], {"a"}) == []


# ---------------- 5b) 负片记录：subtract 只吃对象名 ----------------

def test_etch_names_normalizes_group_records_and_plain_names():
    """etches 存 (名字, 组)，也兼容纯名字；交给 subtract 的 tools 全是字符串。"""
    etches = {"C_chip": [("etch_C_chip", "etch_C_chip"),
                         ("etch_C_chip_u0", "etch_C_chip")],
              "Q_chip": ["etch_Q_chip_u0"]}
    metals = {"C_chip": ["bus_pf"]}
    tools = BH._etch_names(etches["C_chip"]) + metals["C_chip"]
    assert tools == ["etch_C_chip", "etch_C_chip_u0", "bus_pf"]
    assert all(isinstance(t, str) for t in tools)
    assert BH._etch_names(etches["Q_chip"]) == ["etch_Q_chip_u0"]
    assert BH._etch_names(None) == []


def test_draw_sheet_list_records_groups_and_subtract_gets_names():
    """_draw_sheet_list 记 (名字, 组)；归一后的 tools 不得混入元组。"""
    m = _Modeler()
    sheets = [{"name": "etch_C_chip", "chip": "C_chip", "subtract": True,
               "etch_group": "etch_C_chip", "z_um": 0.0,
               "rings": [[(0, 0), (10, 0), (10, 10), (0, 10)]]}]
    etches, metals, name_of, failures = {}, {}, {}, []
    BH._draw_sheet_list(_HFSS(m), sheets, metals, etches, name_of, failures)
    assert etches["C_chip"] == [("etch_C_chip", "etch_C_chip")], etches
    tools = BH._etch_names(etches["C_chip"]) + ["bus_pf"]
    assert tools == ["etch_C_chip", "bus_pf"], tools
    assert all(isinstance(t, str) for t in tools)


if __name__ == "__main__":
    run_as_script(globals())
