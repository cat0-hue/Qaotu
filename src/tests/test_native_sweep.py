# -*- coding: utf-8 -*-
"""原生扫参「图元配方」门禁。

覆盖：

* arith1 文法白名单 / 求值 / ``to_aedt`` 长度常数补 ``um``；
* 仿射拟合与残差容限；
* 默认导出 u10/sample/swapped 逐字节不变（交付哈希）；
* 图元配方结构：rectangle/box/arc，一个特征一个图元，参数表达式锚点求值；
* 配方几何与网表 ``sheets`` 在锚点处一致（只做测试侧对比，不进生产路径）；
* 桥配方：每段固定 n/size，位置 s0/y 是图元参数表达式；
* 导出端 ``build_block`` 拒绝 L_c / 非线性 / 拓扑或座数变化；
* 渲染端 ``check_native`` 接受好块、拒绝坏块；未知图元类型不回落；
* ``build_hfss.py --check-native`` / ``--dry-run`` 正反例；
* 导出端与渲染端 parity（文法、求值、仿射、配方校验）。

用法（Qaotu 工作树根目录）::

    PYTHONPATH='..;.' python src/tests/test_native_sweep.py
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from Qaotu.src.exporters import export_ir
from Qaotu.src.tests.arch_hooks import load_build_hfss, run_as_script
from Qaotu.src.toolbox_metal import native_sweep as NS

HERE = Path(__file__).resolve().parents[2]          # .../Qaotu
SRC = HERE / "src"
OUT = SRC / "out"
DELIVERY = {
    "u10_netlist.json":
        "3456f924bc1e5c1ad2fe553dab96c2565ddf23d5c43beee6385576b41ac08b4a",
    "sample_netlist.json":
        "9ceedf9632f611016959c5c3f3c232af6ecf3a991e67596f8f12a86155571373",
    "swapped_netlist.json":
        "0de7492ad0b439c89cabc138980297bc770f2f03bde38b558f7237b3ff709064",
}
EXPORTERS = {
    "u10_netlist.json": export_ir.export_u10_netlist,
    "sample_netlist.json": export_ir.export_sample_netlist,
    "swapped_netlist.json": export_ir.export_swapped_netlist,
}

_FIXTURE = None


def _fixture():
    """单腔 5 个臂长样本 → 一块通过校验的原生图元配方（缓存）。"""
    global _FIXTURE
    if _FIXTURE is not None:
        return _FIXTURE
    from Qaotu.src.designs.assemble import build_sample
    anchor_design = build_sample()
    comp = anchor_design.components["u0_res"]
    anchor_arm = float(anchor_design.parse_value(comp.options["arm_length"])) * 1e3
    samples = []
    for delta in (-25.0, -12.5, 0.0, 12.5, 25.0):
        design = build_sample()
        c = design.components["u0_res"]
        c.options["arm_length"] = f"{(anchor_arm + delta) / 1000.0:.12f}mm"
        c.rebuild()
        samples.append((anchor_arm + delta,
                        export_ir.export_netlist(design, use_cache=False)))
    anchor = copy.deepcopy(samples[2][1])
    axis = {"param": "arm_0", "kind": "arm", "unit": 0,
            "lo_um": samples[0][0], "hi_um": samples[-1][0],
            "anchor_um": anchor_arm}
    built = NS.build_block(anchor, {"arm_0": samples}, [axis])
    NS.attach(anchor, built)
    _FIXTURE = (anchor, built, samples)
    return _FIXTURE


# ---------------------------------------------------------------- 文法
def test_grammar_whitelist_and_units():
    good = ["0", "1.5", "-2", "arm_0", "(arm_0 + 1) * 2",
            "100 - 0.5 * arm_0", "-(a) / (b) + 3", "1 / 3"]
    for expr in good:
        NS.parse(expr)
        assert NS.to_aedt(expr)
        NS.eval(expr, {"arm_0": 4.0, "a": 2.0, "b": 5.0})

    # 长度常数补 um；乘除系数保持无量纲。
    assert NS.to_aedt("1000") == "1000um"
    assert NS.to_aedt("-2") == "-2um"
    assert NS.to_aedt("arm_0 + 1000") == "arm_0 + 1000um"
    assert NS.to_aedt("0.5 * arm_0 - 1000") == "0.5 * arm_0 - 1000um"
    assert NS.to_aedt("(arm_0 + 1) * 2") == "(arm_0 + 1um) * 2"
    assert NS.eval("100 - arm_0", {"arm_0": 45.5}) == 54.5

    bad = ["sin(x)", "x**2", "x % 2", "x > 1", '"a"', "10um",
           "1e3", "x and y", "arm_0;", "", "(1+2", "2+", "()",
           "a = b", "x[0]"]
    for expr in bad:
        try:
            NS.parse(expr)
        except NS.NativeError:
            continue
        raise AssertionError(f"非法表达式被接受: {expr!r}")

    try:
        NS.eval("undeclared + 1", {"arm_0": 1.0})
    except NS.NativeError:
        pass
    else:
        raise AssertionError("未声明变量应被拒绝")
    try:
        NS.eval("1 / 0", {})
    except NS.NativeError:
        pass
    else:
        raise AssertionError("除以零应被拒绝")

    long_expr = " + ".join(["1"] * 70)
    deep = "(" * 20 + "1" + ")" * 20
    for expr in (long_expr, deep, "1+" * 200 + "1"):
        try:
            NS.parse(expr)
        except NS.NativeError:
            continue
        raise AssertionError("超限表达式被接受")


def test_affine_fit_and_tolerance():
    fit = NS.affine_fit([(0.0, 10.0), (1.0, 12.0), (2.0, 14.0)])
    assert abs(fit["a"] - 10.0) < 1e-12
    assert abs(fit["b"] - 2.0) < 1e-12
    assert fit["max_residual_um"] < 1e-12
    try:
        NS.affine_fit([(0.0, 0.0), (1.0, 1.0), (2.0, 4.0)])
    except NS.NativeError:
        pass
    else:
        raise AssertionError("非线性样本应被拒绝")
    assert NS._linear_expr(100.0, -1.0, "arm_0") == "100 - arm_0"
    assert NS._linear_expr(0.0, 2.0, "arm_0") == "2 * arm_0"
    assert NS._linear_expr(5.0, 0.0, "arm_0") is None


# ---------------------------------------------------------------- 默认不变
def test_delivery_files_untouched():
    for name, want in DELIVERY.items():
        data = (OUT / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == want, f"{name} 交付哈希变了"
        doc = json.loads(data.decode("utf-8"))
        assert doc.get("variables") == {}, f"{name} 默认 variables 不是空对象"
        assert "native_sweep" not in doc, f"{name} 默认不应有 native_sweep"
    u10 = json.loads((OUT / "u10_netlist.json").read_text(encoding="utf-8"))
    seats = sum(int(s.get("n") or 0) for s in u10["bridges"]["seeds"])
    assert seats == 571, f"u10 桥座 {seats} != 571"


def test_default_exports_byte_identical():
    with tempfile.TemporaryDirectory(prefix="qaotu-native-default-") as td:
        for name, fn in EXPORTERS.items():
            data = fn(write=False, use_cache=False)
            assert data.get("variables") == {}
            assert "native_sweep" not in data
            tmp = Path(td) / name
            export_ir._write_json(data, tmp)
            assert tmp.read_bytes() == (OUT / name).read_bytes(), (
                f"{name} 默认导出与交付逐字节不同")


# ---------------------------------------------------------------- 图元配方
def _iter_primitive_params(prim):
    for path in NS._prim_paths(prim):
        yield path, NS._get_path(prim, path)


def test_recipe_block_structure_and_anchor():
    netlist, built, _ = _fixture()
    block = built["native_sweep"]
    assert NS.validate(block, netlist) == []
    values = {"arm_0": block["axes"][0]["anchor_um"]}

    names = [r["name"] for r in block["recipes"]]
    assert names == ["trace_u0_res", "cut_u0_res",
                     "AB_res_run0_u0", "AB_res_run1_u0",
                     "AB_res_run2_u0", "AB_res_run3_u0"], names

    types = set()
    prim_count = 0
    for rec in block["recipes"]:
        assert rec["primitives"], rec["name"]
        for prim in rec["primitives"]:
            types.add(prim["type"])
            prim_count += 1
            assert isinstance(prim.get("anchor"), dict), prim.get("name")
            for path, expr in _iter_primitive_params(prim):
                assert isinstance(expr, str), (prim.get("name"), path)
                got = NS.eval(expr, values)
                want = NS._prim_anchor(prim, path)
                assert abs(got - want) <= NS.AFFINE_TOL_UM, (
                    f"{rec['name']}/{prim['name']} {path}: {got} != {want}")
    assert types == {"rectangle", "box", "arc"}, types
    assert "polyline" not in types, "动特征不应退回逐点 polyline"

    # 变量只挂在图元参数上：随变量表达式数跟图元数同阶，不跟圆弧离散点数。
    assert block["expr_count"] < 3 * prim_count, (block["expr_count"], prim_count)
    assert block["expr_count"] < block["param_count"]

    # 直段是矩形、90° 弯是环形扇区（arc），不是逐点折线。
    trace = next(r for r in block["recipes"] if r["name"] == "trace_u0_res")
    assert sum(1 for p in trace["primitives"] if p["type"] == "rectangle") >= 5
    assert sum(1 for p in trace["primitives"] if p["type"] == "arc") == 8
    for prim in trace["primitives"]:
        if prim["type"] == "arc":
            assert abs(float(prim["start_deg"])) in (0.0, 45.0, 90.0,
                                                     135.0, 180.0, 270.0)
            assert abs(float(prim["sweep_deg"])) == 90.0

    # 桥配方：每段固定 n/size，位置是表达式；座数由锚点种子决定。
    seeds = {s["segment"]: s for s in netlist["bridges"]["seeds"]
             if s.get("unit") == 0}
    bridge_recipes = [r for r in block["recipes"] if r.get("frame") == "global"]
    assert len(bridge_recipes) == len(seeds)
    for rec in bridge_recipes:
        sd = seeds[rec["segment"]]
        assert rec["duplicate"]["count"] == sd["n"]
        assert rec["size_key"] == str(sd["size_key"])
        plate = rec["primitives"][0]
        assert plate["type"] == "rectangle" and plate["name"] == "plate"
        assert any(NS.expr_variables(str(v)) for _, v in _iter_primitive_params(plate))
        assert rec["primitives"][1]["type"] == "box"
        assert rec["primitives"][2]["type"] == "box"

    block_axes = block["axes"][0]
    assert block_axes["affine_ok"] is True
    assert block_axes["max_residual_um"] <= NS.AFFINE_TOL_UM
    assert built["variables"]["official"]["arm_0"]["unit"] == "um"

    # to_aedt：图元参数里的长度常数带 um。
    sample_expr = trace["primitives"][0]["origin"][0]
    assert "um" in NS.to_aedt(sample_expr)


def _primitive_polygon(prim, values, n=512):
    from shapely.geometry import Polygon
    typ = prim["type"]
    if typ == "rectangle":
        x = NS.eval(prim["origin"][0], values)
        y = NS.eval(prim["origin"][1], values)
        w = NS.eval(prim["size"][0], values)
        h = NS.eval(prim["size"][1], values)
        return Polygon([(x, y), (x + w, y), (x + w, y + h), (x, y + h)])
    if typ == "arc":
        cx = NS.eval(prim["center"][0], values)
        cy = NS.eval(prim["center"][1], values)
        ri = NS.eval(prim["inner"], values)
        ro = NS.eval(prim["outer"], values)
        a0 = math.radians(NS.eval(prim["start_deg"], values))
        sw = math.radians(NS.eval(prim["sweep_deg"], values))
        outer = []
        inner = []
        for k in range(n + 1):
            a = a0 + sw * k / n
            outer.append((cx + ro * math.cos(a), cy + ro * math.sin(a)))
            if ri > 0:
                inner.append((cx + ri * math.cos(a), cy + ri * math.sin(a)))
        if ri > 0:
            return Polygon(outer + inner[::-1])
        return Polygon([(cx, cy)] + outer)
    raise AssertionError(f"测试不处理图元类型 {typ}")


def test_recipe_geometry_matches_sheets_at_anchor():
    """测试侧对比：矩形/扇区并集与网表 sheets 的外环面积一致。"""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from Qaotu.src.toolbox_metal import cpw
    netlist, built, _ = _fixture()
    block = built["native_sweep"]
    values = {"arm_0": block["axes"][0]["anchor_um"]}
    inst = next(i for i in netlist["instances"] if i["name"] == "u0_res")
    sheets = {s["name"]: s for s in inst["sheets"]}
    for rec_name in ("trace_u0_res", "cut_u0_res"):
        rec = next(r for r in block["recipes"] if r["name"] == rec_name)
        polys = [_primitive_polygon(p, values) for p in rec["primitives"]
                 if p["type"] in ("rectangle", "arc")]
        got = unary_union(polys)
        ring = cpw.segments_to_ring(sheets[rec_name]["segments"],
                                    sagitta_um=1e-4)
        want = Polygon(ring)
        sym = got.symmetric_difference(want).area
        assert sym <= 1.0, f"{rec_name}: 配方与 sheets 对称差 {sym:.6f} µm²"


def test_native_cut_tip_matches_fillet_feature():
    """native cut 的 23° 尖角落在 features.tip_23deg 上，误差 < 1 nm。"""
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    from Qaotu.src.toolbox_metal import cpw
    netlist, built, _ = _fixture()
    block = built["native_sweep"]
    values = {"arm_0": block["axes"][0]["anchor_um"]}
    inst = next(i for i in netlist["instances"] if i["name"] == "u0_res")
    sheets = {s["name"]: s for s in inst["sheets"]}
    rec = next(r for r in block["recipes"] if r["name"] == "cut_u0_res")
    native = unary_union([
        _primitive_polygon(p, values, n=4096) for p in rec["primitives"]
        if p["type"] in ("rectangle", "arc")])
    static = Polygon(cpw.segments_to_ring(
        sheets["cut_u0_res"]["segments"], sagitta_um=1e-6))
    feature = next(f for f in netlist["features"]
                   if f["class"] == "tip_23deg" and f["owner"] == "u0_res")
    # features 是世界坐标；反变换回实例局部再比。
    th = math.radians(-float(inst.get("orientation_deg", 0.0)))
    wx = float(feature["xy"][0]) - float(inst.get("pos_x_um", 0.0))
    wy = float(feature["xy"][1]) - float(inst.get("pos_y_um", 0.0))
    target = Point(wx * math.cos(th) - wy * math.sin(th),
                   wx * math.sin(th) + wy * math.cos(th))
    assert native.boundary.distance(target) < 1e-3, \
        f"native cut 尖角离目标 {native.boundary.distance(target):.6g} µm"
    assert static.boundary.distance(target) < 1e-3, \
        f"静态 cut 尖角离目标 {static.boundary.distance(target):.6g} µm"


def test_build_block_rejects_bad_axes():
    netlist, _, samples = _fixture()
    axis = {"param": "L_c", "kind": "arm", "unit": 0,
            "lo_um": 190.0, "hi_um": 240.0, "anchor_um": 200.0}
    try:
        NS.build_block(copy.deepcopy(netlist), {"L_c": samples}, [axis])
    except NS.NativeError as exc:
        assert "L_c" in str(exc) or "禁止" in str(exc)
    else:
        raise AssertionError("L_c 轴应被拒绝")

    # 拓扑变化：某样本的臂桥种子少一座。
    bad_samples = [(v, copy.deepcopy(n)) for v, n in samples]
    for sd in bad_samples[-1][1]["bridges"]["seeds"]:
        if sd.get("unit") == 0:
            sd["n"] = int(sd["n"]) + 1
            break
    good_axis = {"param": "arm_0", "kind": "arm", "unit": 0,
                 "lo_um": samples[0][0], "hi_um": samples[-1][0],
                 "anchor_um": samples[2][0]}
    try:
        NS.build_block(copy.deepcopy(samples[2][1]), {"arm_0": bad_samples},
                       [good_axis])
    except NS.NativeError:
        pass
    else:
        raise AssertionError("包络内桥座数变化应被拒绝")

    # 非线性：改一个样本的直段端点，仿射残差超限或拓扑断裂。
    bad = [(v, copy.deepcopy(n)) for v, n in samples]
    c = math.ceil(len(bad) / 2.0)
    inst = next(i for i in bad[c][1]["instances"] if i["name"] == "u0_res")
    seg = next(s for s in inst["segments"] if s["id"] == "res_run0")
    seg["x1_local_um"] = float(seg["x1_local_um"]) + 10.0
    try:
        NS.build_block(copy.deepcopy(samples[2][1]), {"arm_0": bad}, [good_axis])
    except NS.NativeError:
        pass
    else:
        raise AssertionError("非线性/断开的坐标应被拒绝")


# ---------------------------------------------------------------- 渲染端
def test_render_check_native_accepts_good_block():
    netlist, _, _ = _fixture()
    bh = load_build_hfss()
    assert bh.check_native(netlist) == []
    prep = bh._apply_native_variables(netlist)
    assert prep["native"] is True and prep["ok"] is True
    assert prep["variables"]["arm_0"] > 0
    assert prep["param_count"] == netlist["native_sweep"]["param_count"]
    lines = bh.native_summary(netlist)
    assert any("native" in line for line in lines)
    assert any("Draw" in line for line in lines)
    assert set(bh.NATIVE_DRAW_OPS) == {"rectangle", "box", "arc", "polyline"}


def _mutate(netlist, fn):
    data = copy.deepcopy(netlist)
    fn(data)
    return data


def _first_expr_prim(netlist):
    for rec in netlist["native_sweep"]["recipes"]:
        for prim in rec["primitives"]:
            if prim["type"] in ("rectangle", "arc"):
                return prim
    raise AssertionError("没有图元")


def test_render_check_native_rejects_bad_blocks():
    netlist, _, _ = _fixture()
    bh = load_build_hfss()

    def bad_function(d):
        prim = _first_expr_prim(d)
        prim["origin"][0] = "sin(arm_0)"

    def bad_anchor(d):
        prim = _first_expr_prim(d)
        prim["anchor"]["origin"][0] += 1.0

    def bad_port(d):
        d["ports"][0]["expr"] = {"x_end_um": "arm_0"}

    def bad_seats(d):
        rec = next(r for r in d["native_sweep"]["recipes"]
                   if r.get("duplicate"))
        rec["duplicate"]["count"] += 1

    def bad_l_c(d):
        d["native_sweep"]["axes"][0]["param"] = "L_c"

    def bad_type(d):
        prim = _first_expr_prim(d)
        prim["type"] = "circle"

    for name, fn in (("函数调用", bad_function), ("锚点不符", bad_anchor),
                     ("端口移动", bad_port), ("座数变化", bad_seats),
                     ("L_c 轴", bad_l_c), ("未知图元", bad_type)):
        errs = bh.check_native(_mutate(netlist, fn))
        assert errs, f"{name} 应被渲染端拒绝"

    # 旧网表没有 native_sweep：按数值锚点静态建模，必须通过。
    static = _mutate(netlist, lambda d: d.pop("native_sweep"))
    assert bh.check_native(static) == []
    assert bh._apply_native_variables(static)["native"] is False


# ---------------------------------------------------------------- parity
def test_export_render_parity():
    bh = load_build_hfss()
    corpus = ["0", "1.5", "-2", "arm_0", "(arm_0 + 1) * 2",
              "100 - 0.5 * arm_0", "-(a) / (b) + 3", "1 / 3"]
    variables = {"arm_0": 4.0, "a": 2.0, "b": 5.0}
    for expr in corpus:
        assert NS.to_aedt(expr) == bh.native_to_aedt(expr)
        assert abs(NS.eval(expr, variables)
                   - bh.native_eval(expr, variables)) < 1e-12
    for expr in ["sin(x)", "x**2", "x % 2", "x > 1", '"a"', "10um", "",
                 "(1+2", "2+"]:
        ns_err = bh_err = None
        try:
            NS.parse(expr)
        except NS.NativeError as exc:
            ns_err = str(exc)
        try:
            bh.native_parse(expr)
        except bh.NativeError as exc:
            bh_err = str(exc)
        assert bool(ns_err) == bool(bh_err), f"拒绝行为不一致: {expr!r}"
    a = NS.affine_fit([(0.0, 1.0), (1.0, 3.5), (2.0, 6.0)])
    b = bh.native_affine_fit([(0.0, 1.0), (1.0, 3.5), (2.0, 6.0)])
    for key in ("a", "b", "max_residual_um"):
        assert abs(a[key] - b[key]) < 1e-12

    netlist, built, _ = _fixture()
    assert bh.check_native(netlist) == NS.validate(
        netlist["native_sweep"], netlist)
    # 每个图元参数表达式两边渲染一致。
    for rec in built["native_sweep"]["recipes"]:
        for prim in rec["primitives"]:
            for _, expr in _iter_primitive_params(prim):
                assert NS.to_aedt(expr) == bh.native_to_aedt(expr), expr


# ---------------------------------------------------------------- CLI
def _run_build(netlist_path, *flags):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    build = OUT / "build_hfss.py"
    return subprocess.run([sys.executable, str(build), "--netlist",
                           str(netlist_path), *flags],
                          cwd=str(HERE), env=env,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def test_check_native_and_dry_run_cli():
    netlist, _, _ = _fixture()
    with tempfile.TemporaryDirectory(prefix="qaotu-native-cli-") as td:
        good = Path(td) / "native_good.json"
        export_ir._write_json(netlist, good)
        r = _run_build(good, "--check-native")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "native" in r.stdout and "ok" in r.stdout

        r = _run_build(good, "--dry-run")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "[native]" in r.stdout and "Draw" in r.stdout
        assert "DuplicateAlongLine" in r.stdout

        bad = copy.deepcopy(netlist)
        _first_expr_prim(bad)["origin"][0] = "sin(arm_0)"
        bad_path = Path(td) / "native_bad.json"
        export_ir._write_json(bad, bad_path)
        r = _run_build(bad_path, "--check-native")
        assert r.returncode != 0
        assert "native" in r.stdout.lower()

        # 旧网表：没有 native_sweep 仍能 --check-native。
        static = copy.deepcopy(netlist)
        static.pop("native_sweep")
        static_path = Path(td) / "native_static.json"
        export_ir._write_json(static, static_path)
        r = _run_build(static_path, "--check-native")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "没有 native_sweep" in r.stdout


if __name__ == "__main__":
    run_as_script(globals())
