# -*- coding: utf-8 -*-
"""native build 实时接线的离线门禁。

覆盖：

* 默认 ``construct_sheets`` / ``render_plan`` / ``netlist_bridge_items`` 不变；
* ``--native-build`` 计划：被配方覆盖的 trace/cut sheets 与臂桥种子不再出现，
  并插入 ``native_build`` 步（在 subtract 之前）；
* ``--native-build`` 用在没有 ``native_sweep`` 的网表上报错；
* ``--dry-run --native-build`` 输出原生图元/变量/桥份数；
* raw ChangeProperty 写变量（常数带 ``um``）；
* 实例 CS 先查 ``GetChildNames``：缺失才创建，已存在只复用，不在缺失名字上
  调用 SetWCS；
* 假 AEDT：配方图元 unite 成 member 名、cut 进 subtract 工具、桥按配方
  DuplicateAlongLine；unite 失败立即中止。

用法（Qaotu 工作树根目录）::

    PYTHONPATH='..;.' python src/tests/test_native_live_build.py
"""
from __future__ import annotations

import copy
import fnmatch
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from Qaotu.src.exporters import export_ir
from Qaotu.src.tests import test_native_sweep as NT
from Qaotu.src.tests.arch_hooks import load_build_hfss, run_as_script

HERE = Path(__file__).resolve().parents[2]
OUT = HERE / "src" / "out"

_FIXTURE = None


def _fixture():
    global _FIXTURE
    if _FIXTURE is None:
        _FIXTURE = NT._fixture()
    return _FIXTURE


# ---------------------------------------------------------------- 默认不变
def test_default_paths_ignore_native_recipes():
    netlist, built, _ = _fixture()
    bh = load_build_hfss()
    block = built["native_sweep"]
    covered_sheets = bh.native_covered_sheet_names(netlist)
    covered_bridges = bh.native_covered_bridge_segments(netlist)
    assert covered_sheets == {"trace_u0_res", "cut_u0_res"}
    assert covered_bridges == {r["segment"] for r in block["recipes"]
                               if r.get("duplicate")}

    all_sheets = bh.construct_sheets(netlist)
    names = {s["name"] for s in all_sheets}
    assert covered_sheets <= names
    assert len(bh.construct_sheets(netlist, skip_names=covered_sheets)) == \
        len(all_sheets) - len(covered_sheets)

    all_items = bh.netlist_bridge_items(netlist)
    skipped = bh.netlist_bridge_items(netlist, skip_segments=covered_bridges)
    native_plates = bh.native_bridge_plate_count(netlist)
    assert len(skipped) == len(all_items) - native_plates
    assert native_plates == 17

    # 默认 render_plan 不带 native_build 步、也不多出计划键。
    plan = bh.render_plan(netlist, cfg={"cbit_etch_primitives": False,
                                           "cbit_pad_primitives": False})
    assert "native_build" not in plan
    ops = [s["op"] for s in plan["steps"]]
    assert "native_build" not in ops
    assert "cbit_etch_primitives" not in ops
    assert "cbit_pad_primitives" not in ops
    assert plan["bridges"]["seeds"] == len(netlist["bridges"]["seeds"])
    assert "native_recipes" not in plan["bridges"]
    assert "native_plates" not in plan["bridges"]
    assert "native" not in plan["bridges"]["note"].lower()


def test_native_plan_skips_covered_sheets_and_seeds():
    netlist, _, _ = _fixture()
    bh = load_build_hfss()
    plan = bh.render_plan(netlist, cfg={"native_build": True,
                                        "with_bridges": True})
    step = plan["native_build"]
    assert step["op"] == "native_build"
    assert step["recipes"] == 6
    assert step["primitives"] == 44
    assert step["local_recipes"] == 2
    assert step["bridge_recipes"] == 4
    assert step["bridge_plates"] == 17
    assert step["variables"] == {"arm_0": "845.937um"}
    assert "实例位置" in step["note"]
    ops = [s["op"] for s in plan["steps"]]
    assert ops.index("native_build") < ops.index("subtract_etches")
    # 4 个臂桥种子被配方覆盖，只剩静态总线/支节种子。
    assert plan["bridges"]["seeds"] == 6
    assert plan["bridges"]["native_recipes"] == 4
    assert plan["bridges"]["native_plates"] == 17


# ---------------------------------------------------------------- CLI
def _run_build(netlist_path, *flags):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(OUT / "build_hfss.py"), "--netlist",
         str(netlist_path), *flags],
        cwd=str(HERE), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace")


def test_native_build_requires_native_sweep():
    netlist, _, _ = _fixture()
    static = copy.deepcopy(netlist)
    static.pop("native_sweep")
    with tempfile.TemporaryDirectory(prefix="qaotu-native-live-") as td:
        path = Path(td) / "static.json"
        export_ir._write_json(static, path)
        r = _run_build(path, "--dry-run", "--native-build")
        assert r.returncode == 2, r.stdout + r.stderr
        assert "需要网表带 native_sweep" in r.stdout


def test_dry_run_native_build_summary():
    netlist, _, _ = _fixture()
    with tempfile.TemporaryDirectory(prefix="qaotu-native-live-") as td:
        path = Path(td) / "native.json"
        export_ir._write_json(netlist, path)
        r = _run_build(path, "--dry-run", "--native-build", "--bridges",
                       "--no-cbit-etch-primitives", "--no-cbit-pad-primitives")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "[native] 变量 arm_0=845.937um" in r.stdout
        assert "[native] 桥配方份数 17" in r.stdout
        assert "原生配方 6 个 / 图元 44 / 桥板 17" in r.stdout
        assert "13 张构造片" in r.stdout
        assert "桥 141 座" in r.stdout


# ---------------------------------------------------------------- fake AEDT
class _FakeOeditor:
    def __init__(self, modeler):
        self.modeler = modeler
        self.changes = []
        self.variables: set[str] = set()

    def ChangeProperty(self, arg):
        self.changes.append(arg)
        flat = repr(arg)
        if "NAME:LocalVariableTab" in flat:
            if "NAME:NewProps" in flat:
                m = re.search(r"NAME:(arm_\d+|res_length_\d+|cl_\d+)", flat)
                var = m.group(1) if m else "arm_0"
                if var in self.variables:
                    raise RuntimeError("variable already exists")
                self.variables.add(var)
            elif "NAME:ChangedProps" in flat and not self.variables:
                raise RuntimeError("variable does not exist")

    def GetMatchedObjectName(self, pattern):
        return [n for n in self.modeler.objects if fnmatch.fnmatch(n, pattern)]

    def GetChildNames(self, child_type):
        if child_type == "CoordinateSystems":
            return sorted(self.modeler.coordinate_systems)
        return []


class _FakeModeler:
    def __init__(self):
        self.objects: set[str] = set()
        self.coordinate_systems: set[str] = {"Global"}
        self.wcs = "Global"
        self.create_calls: list[str] = []
        self.set_wcs_calls: list[str] = []
        self.bad_wcs_calls: list[str] = []
        self.unite_ok = True
        self.events: list[tuple] = []
        self.rect_calls: list[tuple] = []
        self.oeditor = _FakeOeditor(self)

    def register(self, name):
        self.objects.add(name)
        return name

    def set_working_coordinate_system(self, name):
        self.set_wcs_calls.append(name)
        if name not in self.coordinate_systems:
            self.bad_wcs_calls.append(name)
            raise KeyError(name)
        self.wcs = name

    def create_coordinate_system(self, origin=None, reference_cs=None,
                                 name=None, mode=None, x_pointing=None,
                                 y_pointing=None):
        self.create_calls.append(name)
        self.coordinate_systems.add(name)
        return name

    def create_polyline(self, pts, **kwargs):
        kinds = kwargs.get("segment_type")
        if kinds:
            need = 1 + sum(2 if str(k).lower() == "arc" else 1 for k in kinds)
            assert len(pts) == need, (
                f"segment_type 需要 {need} 点，收到 {len(pts)}")
            assert str(kinds[0]).lower() != "arc", \
                "首段不能是 Arc（AEDT 不稳定，收口会把弧变成弦）"
            assert any(str(k).lower() == "arc" for k in kinds), \
                "segment_type 里没有 Arc，圆弧被建成直线"
            assert pts[0] != pts[-1], "close_surface 收口，不应重复首点"
        name = kwargs.get("name")
        self.register(name)
        self.last_polyline = (pts, kwargs)
        return name

    def unite(self, names):
        if not self.unite_ok:
            return False
        for n in names[1:]:
            self.objects.discard(n)
        return True

    def subtract(self, blank, tools, keep_originals=False):
        self.events.append(("subtract", blank))
        return True

    def delete(self, names):
        if isinstance(names, str):
            names = [names]
        for n in names:
            self.objects.discard(n)
        return True

    def duplicate_along_line(self, names, vector, clones=2,
                             duplicate_assignment=False):
        for name in names:
            for k in range(1, int(clones)):
                self.register(f"{name}_{k}")
        return True


class _FakeDesign:
    def __init__(self, modeler):
        self.modeler = modeler

    def ChangeProperty(self, arg):
        self.modeler.oeditor.ChangeProperty(arg)


class _FakeHfss:
    def __init__(self):
        self.modeler = _FakeModeler()
        self.odesign = _FakeDesign(self.modeler)


def _fake_build(bh, netlist, unite_ok=True, allow_lc=False):
    hfss = _FakeHfss()
    hfss.modeler.unite_ok = unite_ok
    metals: dict = {}
    etches: dict = {}
    name_of: dict = {}
    failures: list = []
    old_rect, old_box = bh._raw_create_rectangle, bh._raw_create_box

    def rect(modeler, origin, sizes, name, material=None):
        modeler.register(name)
        modeler.last_rect = (name, list(origin), list(sizes))
        modeler.rect_calls.append((name, list(origin), list(sizes)))
        return name

    def box(modeler, origin, sizes, name, material):
        modeler.register(name)
        return name

    bh._raw_create_rectangle, bh._raw_create_box = rect, box
    try:
        out = bh.build_native_recipes(
            hfss, netlist, metals=metals, etches=etches,
            name_of=name_of, failures=failures, with_bridges=True,
            allow_lc=allow_lc)
    finally:
        bh._raw_create_rectangle, bh._raw_create_box = old_rect, old_box
    return hfss, out, metals, etches, name_of, failures


def test_native_instance_cs_creates_when_missing():
    """CS 不存在时直接创建，不能拿 SetWCS 试探（fake 对缺失名字抛 KeyError）。"""
    bh = load_build_hfss()
    hfss = _FakeHfss()
    name = bh._native_instance_cs(hfss, {"name": "u0_res"}, 120.0)
    assert name == "CS_u0_res"
    assert "CS_u0_res" in hfss.modeler.coordinate_systems
    assert hfss.modeler.create_calls == ["CS_u0_res"]
    assert hfss.modeler.set_wcs_calls == []
    assert hfss.modeler.bad_wcs_calls == []


def test_native_instance_cs_reuses_existing():
    """CS 已存在时只复用并切 WCS，不再 create。"""
    bh = load_build_hfss()
    hfss = _FakeHfss()
    hfss.modeler.coordinate_systems.add("CS_u0_res")
    name = bh._native_instance_cs(hfss, {"name": "u0_res"}, 120.0)
    assert name == "CS_u0_res"
    assert hfss.modeler.create_calls == []
    bh._set_wcs(hfss, name)                 # 调用方负责切 WCS
    assert hfss.modeler.wcs == "CS_u0_res"
    assert hfss.modeler.set_wcs_calls == ["CS_u0_res"]
    assert hfss.modeler.bad_wcs_calls == []


def test_native_instance_cs_handles_empty_table():
    """GetChildNames 返回空表（连 Global 都没有）时走创建。"""
    bh = load_build_hfss()
    hfss = _FakeHfss()
    hfss.modeler.coordinate_systems.clear()
    name = bh._native_instance_cs(hfss, {"name": "u0_res"}, 0.0)
    assert name == "CS_u0_res"
    assert hfss.modeler.create_calls == ["CS_u0_res"]
    assert hfss.modeler.bad_wcs_calls == []


def test_inner_zero_arc_points_match_segment_types():
    _, _, _ = _fixture()
    bh = load_build_hfss()
    pts, kinds = bh._native_arc_points({
        "center": [0, 0], "inner": "0", "outer": "5",
        "start_deg": "-180", "sweep_deg": "-90", "z": "0"})
    assert kinds == ["Line", "Arc"]
    assert len(pts) == 4, "圆心 + 弧起点/中点/终点；收口由 close_surface 补"


def test_ring_sector_arc_points_keep_both_arcs_after_line():
    """环形扇区：首段 Line（切在 a1 径向线中点），两段 Arc 都保留。"""
    bh = load_build_hfss()
    pts, kinds = bh._native_arc_points({
        "name": "b1", "center": ["0", "0"], "inner": "20", "outer": "30",
        "start_deg": "90", "sweep_deg": "-90", "z": "0"})
    need = 1 + sum(2 if k == "Arc" else 1 for k in kinds)
    assert kinds == ["Line", "Arc", "Line", "Arc"]
    assert len(pts) == need == 7
    assert pts[0] != pts[-1], "close_surface 收口，点位里不能重复首点"

    def xy(p):
        return bh.native_eval(p[0], {}), bh.native_eval(p[1], {})

    r2 = 20.0 / math.sqrt(2)
    r3 = 30.0 / math.sqrt(2)
    want = [(25.0, 0.0),                     # M：a1=0° 径向线半径中点
            (20.0, 0.0),                     # I(a1)
            (r2, r2),                        # I(am=45°)
            (0.0, 20.0),                     # I(a0=90°)
            (0.0, 30.0),                     # O(a0)
            (r3, r3),                        # O(am)
            (30.0, 0.0)]                     # O(a1)；close_surface 补回 M
    for got, expect in zip([xy(p) for p in pts], want):
        assert abs(got[0] - expect[0]) < 1e-9, (got, expect)
        assert abs(got[1] - expect[1]) < 1e-9, (got, expect)


def _unitless_literals(expr):
    """列出没有跟 um 的长度字面量；紧跟 * 的是无量纲系数，放过。"""
    bad = []
    for m in re.finditer(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w.])", expr):
        tail = expr[m.end():].lstrip()
        if tail.startswith("um") or tail.startswith("*"):
            continue
        bad.append(m.group(1))
    return bad


def test_arc_point_expressions_carry_units_and_are_not_collinear():
    _, _, _ = _fixture()
    bh = load_build_hfss()
    pts, kinds = bh._native_arc_points({
        "center": [75, -40], "inner": "20", "outer": "30",
        "start_deg": "-90", "sweep_deg": "90", "z": "0"})
    assert kinds == ["Line", "Arc", "Line", "Arc"]
    for p in pts:
        for v in p[:2]:
            s = bh.native_to_aedt(v)
            assert not _unitless_literals(s), (v, s)
    def xy(p):
        return (bh.native_eval(p[0], {}), bh.native_eval(p[1], {}))
    for a, b, c in ((pts[1], pts[2], pts[3]), (pts[4], pts[5], pts[6])):
        (x1, y1), (x2, y2), (x3, y3) = xy(a), xy(b), xy(c)
        cross = abs((x2 - x1) * (y3 - y1) - (y2 - y1) * (x3 - x1))
        assert cross > 1.0, f"弧三点共线: {a} {b} {c}"


def test_merge_kept_etches_uses_group_name_as_blank():
    bh = load_build_hfss()
    calls = []

    class _Obj:
        def __init__(self, name):
            self._name = name
            self.renames = []

        @property
        def name(self):
            return self._name

        @name.setter
        def name(self, value):
            self.renames.append(value)
            self._name = value

    class _Modeler:
        def __init__(self):
            self.objs = {"gap_bus_pf": _Obj("gap_bus_pf"),
                         "etch_C_chip": _Obj("etch_C_chip")}

        def unite(self, names):
            calls.append(list(names))
            return True

        def __getitem__(self, name):
            return self.objs[name]

    modeler = _Modeler()

    class _Hfss:
        pass

    hfss = _Hfss()
    hfss.modeler = modeler
    failures = []
    out = bh._merge_kept_etches(
        hfss, "C_chip",
        [("gap_bus_pf", "etch_C_chip"), ("etch_C_chip", "etch_C_chip")],
        failures)
    assert calls and calls[0][0] == "etch_C_chip", calls
    assert out == ["etch_C_chip"] and not failures, (out, failures)
    assert modeler.objs["etch_C_chip"].renames == [], "blank 已叫组名时不应改名"


def test_native_set_variable_existing_uses_changedprops():
    _, _, _ = _fixture()
    bh = load_build_hfss()
    hfss = _FakeHfss()
    hfss.modeler.oeditor.variables.add("arm_0")
    bh._native_set_variable(hfss, "arm_0", 845.936913)
    calls = hfss.modeler.oeditor.changes
    assert "NewProps" in str(calls[0])
    assert any("ChangedProps" in str(c) for c in calls[1:])


def test_check_native_rejects_missing_local_owner():
    netlist, _, _ = _fixture()
    bad = copy.deepcopy(netlist)
    rec = next(r for r in bad["native_sweep"]["recipes"]
               if r.get("frame") == "local")
    rec["owner"] = "u9_res"
    errs = load_build_hfss().check_native(bad)
    assert any("local owner" in e for e in errs), errs


def test_fake_build_unites_and_registers():
    netlist, _, _ = _fixture()
    bh = load_build_hfss()
    hfss, out, metals, etches, name_of, failures = _fake_build(bh, netlist)
    assert "trace_u0_res" in hfss.modeler.objects
    assert "cut_u0_res" in hfss.modeler.objects
    assert "trace_u0_res__trace_u0_res_r1" not in hfss.modeler.objects
    assert name_of["u0_res"] == "trace_u0_res"
    assert "trace_u0_res" in metals["C_chip"]
    assert any(name == "cut_u0_res" for name, _ in etches["C_chip"])
    assert out["bridge_plates"] == 17
    # 实例 CS 由 GetChildNames 判定缺失后创建，全程没有失败的 SetWCS。
    assert "CS_u0_res" in hfss.modeler.coordinate_systems
    assert hfss.modeler.bad_wcs_calls == []
    # 4 个配方 × (plate + 2 posts) 的复制件都在。
    assert "AB_res_run0_u0_plate_3" in hfss.modeler.objects
    assert "AB_res_run3_u0_post0_5" in hfss.modeler.objects
    # 变量用 raw ChangeProperty 写入且带 um。
    calls = hfss.modeler.oeditor.changes
    assert calls
    assert hfss.modeler.oeditor.variables == {"arm_0"}
    assert "NAME:NewProps" in str(calls[0])
    assert not any("NAME:ChangedProps" in str(c) for c in calls)
    assert any("arm_0" in str(c) and "845.936913um" in str(c) for c in calls)
    # 图元顶点表达式也带 um。
    pts, kwargs = hfss.modeler.last_polyline
    assert kwargs.get("segment_type")
    assert any("um" in str(v) for p in pts for v in p)


def test_fake_build_all_ten_units_in_instance_order():
    """10 个单元各建 trace/cut，臂桥在 bridges 步全部建，CS 按实例顺序。"""
    netlist, _, _ = NT._u10_multi_fixture()
    bh = load_build_hfss()
    hfss, out, metals, etches, name_of, failures = _fake_build(bh, netlist)
    assert not failures, failures
    for u in range(10):
        assert f"trace_u{u}_res" in hfss.modeler.objects
        assert f"cut_u{u}_res" in hfss.modeler.objects
        assert name_of[f"u{u}_res"] == f"trace_u{u}_res"
        assert f"trace_u{u}_res" in metals["C_chip"]
        assert any(name == f"cut_u{u}_res" for name, _ in etches["C_chip"])
    assert hfss.modeler.create_calls == [f"CS_u{u}_res" for u in range(10)]
    assert hfss.modeler.bad_wcs_calls == []
    assert out["bridge_plates"] == 170
    for u in range(10):
        assert f"AB_res_run3_u{u}_plate_5" in hfss.modeler.objects
    assert set(hfss.modeler.oeditor.variables) == {f"arm_{u}"
                                                   for u in range(10)}


def test_fake_build_experimental_lc():
    """实验 cl_0：变量写入、锚点实例 CS、局部图元带 cl_0 表达式、臂桥 17 份。"""
    netlist, built, _ = NT._lc_fixture()
    bh = load_build_hfss()
    hfss, out, metals, etches, name_of, failures = _fake_build(
        bh, netlist, allow_lc=True)
    assert not failures, failures
    assert out["variables"] == {"cl_0": 200.0}
    assert set(hfss.modeler.oeditor.variables) == {"cl_0"}
    assert "CS_u0_res" in hfss.modeler.coordinate_systems
    assert hfss.modeler.create_calls == ["CS_u0_res"]
    assert name_of["u0_res"] == "trace_u0_res"
    assert "trace_u0_res" in metals["C_chip"]
    assert any(name == "cut_u0_res" for name, _ in etches["C_chip"])
    assert out["bridge_plates"] == 17
    # 至少一个矩形参数是 cl_0 表达式（trace/cut/桥板），不是常量锚点。
    assert any("cl_0" in str(origin) for _, origin, _ in hfss.modeler.rect_calls)
    # 默认（allow_lc=False）必须拒绝。
    try:
        bh.build_native_recipes(_FakeHfss(), netlist, with_bridges=True)
    except bh.NativeError:
        pass
    else:
        raise AssertionError("默认 native build 应拒绝实验 cl 块")


def test_fake_build_fails_fast_on_unite():
    netlist, _, _ = _fixture()
    bh = load_build_hfss()
    try:
        _fake_build(bh, netlist, unite_ok=False)
    except bh.NativeError as exc:
        assert "unite 失败" in str(exc)
    else:
        raise AssertionError("unite 失败必须中止，不能回退预计算 sheets")


def test_native_local_recipes_follow_instance_order():
    """u0_res 的 trace/cut 在其实例位置建；臂桥配方留到 bridges 步。"""
    netlist, _, _ = _fixture()
    bh = load_build_hfss()
    hfss = _FakeHfss()
    events = hfss.modeler.events
    saved = {}

    def patch(name, fn):
        saved[name] = getattr(bh, name)
        setattr(bh, name, fn)

    def ground(h, chip, info):
        name = f"ground_{chip}"
        h.modeler.register(name)
        return name

    def sheet(h, sh):
        events.append(("sheet", sh["inst"], sh["name"]))
        h.modeler.register(sh["name"])
        return sh["name"]

    orig_primitive = bh._native_build_primitive

    def native_primitive(h, rec, prim, name=None):
        events.append(("native", rec["name"], prim.get("name")))
        return orig_primitive(h, rec, prim, name=name)

    def rect(modeler, origin, sizes, name, material=None):
        modeler.register(name)
        return name

    def box(modeler, origin, sizes, name, material):
        modeler.register(name)
        return name

    def unite_batches(h, batches, name_of, failures):
        events.append(("unite", len(batches)))
        return 0, [], len(batches)

    def fillet(h, obj_name, targets, *args, **kwargs):
        events.append(("fillet", obj_name))
        return 0, 0

    def pec(h, names, boundary_name="Metal_PEC"):
        events.append(("pec", len(names)))
        return True

    def bridges(h, data, cfg, failures=None, native_plates=0):
        events.append(("bridges", int(native_plates)))
        return len(data.get("bridges") or [])

    patch("_draw_ground", ground)
    patch("_draw_local_sheet", sheet)
    patch("_native_build_primitive", native_primitive)
    patch("_raw_create_rectangle", rect)
    patch("_raw_create_box", box)
    patch("_apply_unite_batches", unite_batches)
    patch("fillet_after_unite", fillet)
    patch("_assign_pec_sheets", pec)
    patch("build_bridges", bridges)
    try:
        out = bh.render_netlist(
            netlist, cfg={"connect": True, "raw_etch": True}, hfss=hfss,
            with_ports=False, with_bridges=True,
            with_substrate=False, with_airbox=False,
            fillet=True, native_build=True)
    finally:
        for name, fn in saved.items():
            setattr(bh, name, fn)

    # local native：pf 的 sheets 之后、u0_cbit 的 sheets 之前。
    native_local = [i for i, e in enumerate(events)
                    if e[0] == "native"
                    and e[1] in ("trace_u0_res", "cut_u0_res")]
    pf = [i for i, e in enumerate(events)
          if e[0] == "sheet" and e[1] == "pf"]
    cbit = [i for i, e in enumerate(events)
            if e[0] == "sheet" and e[1] == "u0_cbit"]
    assert native_local and pf and cbit
    assert max(pf) < min(native_local) < max(native_local) < min(cbit)
    local_names = []
    for e in events:
        if e[0] == "native" and e[1] in ("trace_u0_res", "cut_u0_res"):
            if not local_names or local_names[-1] != e[1]:
                local_names.append(e[1])
    assert local_names == ["trace_u0_res", "cut_u0_res"]

    # global native 桥：PEC 之后、bridges 步里建，17 座一起交给自检。
    native_bridge = [i for i, e in enumerate(events)
                     if e[0] == "native" and str(e[1]).startswith("AB_")]
    bridge_step = next(i for i, e in enumerate(events) if e[0] == "bridges")
    last_pec = max(i for i, e in enumerate(events) if e[0] == "pec")
    assert native_bridge
    assert last_pec < min(native_bridge) < bridge_step
    assert events[bridge_step][1] == 17
    assert out["n_native_bridges_built"] == 17


if __name__ == "__main__":
    run_as_script(globals())
