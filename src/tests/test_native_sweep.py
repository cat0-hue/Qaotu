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

from Qaotu.src import spec
from Qaotu.src.designs.assemble import build_array
from Qaotu.src.exporters import export_ir, netlist as NL
from Qaotu.src.exporters import feature_recompute as FR
from Qaotu.src.tests.arch_hooks import load_build_hfss, run_as_script
from Qaotu.src.toolbox_metal import native_sweep as NS

HERE = Path(__file__).resolve().parents[2]          # .../Qaotu
SRC = HERE / "src"
OUT = SRC / "out"
DELIVERY = {
    "u10_netlist.json":
        "56ccc576045652d9e433fa19d4cec337fb9d071e1ad44beaff07170608ec84b6",
    "sample_netlist.json":
        "cce1521b253aa0d1f398e84bfe94900399cae8c277433d92af4ec854fedda8bd",
    "swapped_netlist.json":
        "1a487b968533b4c9ddb8037b0eaac4ab0afa4a0bcd45645a094ee866363b68fa",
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


# ---------------------------------------------------------------- 10 单元
# u10 交付网表是真实锚点；样本按每个单元自己的锚点做仿射平移。
# 不重跑 50 次完整导出（每次 ~30 s），只保留块结构/渲染必需的字段，
# 让 10 单元门禁在秒级跑完。
_U10_TOP = ("format", "version", "meta", "units", "variables", "ports",
            "features", "chips", "hygiene", "replica_groups", "derived",
            "splice", "merged_etches", "connections", "segments",
            "declarations")
_U10_FULL = None
_U10_BUILT = None


def _u10_inst(netlist):
    return {i["name"]: i for i in netlist["instances"]
            if i.get("name", "").endswith("_res")}


def _u10_compact(full, units):
    keep = {f"u{u}_res" for u in units}
    anchor = {k: full[k] for k in _U10_TOP if k in full}
    anchor["instances"] = [
        copy.deepcopy({k: v for k, v in inst.items() if k != "sheets"})
        for inst in full["instances"] if inst.get("name") in keep]
    anchor["bridges"] = copy.deepcopy(full["bridges"])
    return anchor


def _u10_sample(full, unit, delta):
    """目标单元整体 x 平移 delta（局部直段 + 桥种子同步）。"""
    base = next(i for i in full["instances"]
                if i["name"] == f"u{unit}_res")
    inst = copy.deepcopy({k: v for k, v in base.items() if k != "sheets"})
    inst["arm_length_um"] = float(inst["arm_length_um"]) + delta
    for seg in inst.get("segments") or []:
        for key in ("x0_local_um", "x1_local_um"):
            if key in seg:
                seg[key] = float(seg[key]) + delta
    sample = {k: full[k] for k in _U10_TOP if k in full}
    sample["instances"] = [inst]
    sample["bridges"] = copy.deepcopy(full["bridges"])
    for sd in sample["bridges"].get("seeds") or []:
        if sd.get("unit") == unit:
            sd["seed"] = dict(sd.get("seed") or {})
            sd["seed"]["s0_um"] = float(sd["seed"]["s0_um"]) + delta
    return sample


def _u10_multi_fixture():
    """10 个 arm 轴的原生块（真实 u10 锚点 + 仿射样本）。"""
    global _U10_FULL, _U10_BUILT
    if _U10_BUILT is not None:
        return _U10_FULL, _U10_BUILT[0], _U10_BUILT[1]
    full = json.loads((OUT / "u10_netlist.json").read_text(encoding="utf-8"))
    anchor = _u10_compact(full, range(10))
    axes = []
    samples = {}
    for u in range(10):
        inst = _u10_inst(anchor)[f"u{u}_res"]
        arm = float(inst["arm_length_um"])
        param = f"arm_{u}"
        samples[param] = [(arm + d, _u10_sample(full, u, d))
                          for d in (-20.0, 0.0, 20.0)]
        axes.append({"param": param, "kind": "arm", "unit": u,
                     "lo_um": arm - 20.0, "hi_um": arm + 20.0,
                     "anchor_um": arm})
    built = NS.build_block(anchor, samples, axes)
    NS.attach(anchor, built)
    NS.attach(full, built)
    _U10_FULL = full
    _U10_BUILT = (anchor, built)
    return full, anchor, built


def test_multi_unit_block_structure():
    _, anchor, built = _u10_multi_fixture()
    block = built["native_sweep"]
    assert NS.validate(block, anchor) == []
    assert [a["param"] for a in block["axes"]] == \
        [f"arm_{u}" for u in range(10)]
    assert set(built["variables"]["official"]) == \
        {f"arm_{u}" for u in range(10)}
    assert block["seats"] == {"unit": 170, "total": 571}

    names = [r["name"] for r in block["recipes"]]
    prim_total = 0
    for u in range(10):
        expected = ([f"trace_u{u}_res", f"cut_u{u}_res"]
                    + [f"AB_res_run{r}_u{u}" for r in range(4)])
        assert names[6 * u:6 * u + 6] == expected, names[6 * u:6 * u + 6]
        recs = [r for r in block["recipes"] if r.get("owner") == f"u{u}_res"]
        local = [r for r in recs if r.get("frame") == "local"]
        bridges = [r for r in recs if r.get("frame") == "global"]
        assert [r["name"] for r in local] == expected[:2]
        assert [r["name"] for r in bridges] == expected[2:]
        assert all(len(b["primitives"]) == 3 for b in bridges)
        assert [int(b["duplicate"]["count"]) for b in bridges] == [4, 3, 4, 6]
        assert sum(int(b["duplicate"]["count"]) for b in bridges) == 17
        # 每单元图元/桥份数一致；表达式只引用本单元变量。
        used = set()
        prims_here = 0
        for rec in recs:
            prims_here += len(rec["primitives"])
            for prim in rec["primitives"]:
                for path in NS._prim_paths(prim):
                    value = NS._get_path(prim, path)
                    if isinstance(value, str):
                        used |= NS.expr_variables(value)
        assert used == {f"arm_{u}"}, (u, used)
        assert prims_here == 44, (u, prims_here)
        prim_total += prims_here
    assert prim_total == 440
    assert block["param_count"] == 2660
    assert block["expr_count"] == 440

    # 每个轴锚点等于该单元自己的臂长，包络随单元移动。
    anchors = [a["anchor_um"] for a in block["axes"]]
    assert len(set(anchors)) == 10


def test_multi_unit_res_length_axes_structure():
    """res_length_0..9 与 arm_0..9 同构：每轴只引用本单元变量。"""
    full = json.loads((OUT / "u10_netlist.json").read_text(encoding="utf-8"))
    anchor = _u10_compact(full, range(10))
    axes = []
    samples = {}
    for u in range(10):
        res0 = spec._to_mm(spec.RES_LENGTHS[u]) * 1e3
        param = f"res_length_{u}"
        # Δarm = Δres / n_arms (4)；仿射样本用同一组几何平移。
        samples[param] = [(res0 + 4.0 * d, _u10_sample(full, u, d))
                          for d in (-8.0, 0.0, 8.0)]
        axes.append({"param": param, "kind": "res_length", "unit": u,
                     "lo_um": res0 - 32.0, "hi_um": res0 + 32.0,
                     "anchor_um": res0})
    built = NS.build_block(anchor, samples, axes)
    NS.attach(anchor, built)
    block = built["native_sweep"]
    assert NS.validate(block, anchor) == []
    assert [a["param"] for a in block["axes"]] == \
        [f"res_length_{u}" for u in range(10)]
    for u in range(10):
        recs = [r for r in block["recipes"]
                if r.get("owner") == f"u{u}_res"]
        used = set()
        for rec in recs:
            for prim in rec["primitives"]:
                for path in NS._prim_paths(prim):
                    value = NS._get_path(prim, path)
                    if isinstance(value, str):
                        used |= NS.expr_variables(value)
        assert used == {f"res_length_{u}"}, (u, used)


def test_multi_unit_native_dry_run_cli():
    full, _, _ = _u10_multi_fixture()
    with tempfile.TemporaryDirectory(prefix="qaotu-native-all-") as td:
        path = Path(td) / "u10_native_all.json"
        export_ir._write_json(full, path)

        r = _run_build(path, "--check-native")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "[native] ok:" in r.stdout
        assert "轴 10" in r.stdout

        r = _run_build(path, "--dry-run", "--native-build", "--bridges")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "[native] 桥配方份数 170" in r.stdout
        assert "原生配方 60 个 / 图元 440 / 桥板 170" in r.stdout
        for u in range(10):
            assert f"[native] trace_u{u}_res:" in r.stdout
            assert f"[native] AB_res_run0_u{u}:" in r.stdout
        assert "桥 401 座" in r.stdout


def test_cli_native_unit_all_samples_per_unit():
    """真实导出链路：all 模式每个单元有自己的锚点/包络。"""
    with tempfile.TemporaryDirectory(prefix="qaotu-native-all-cli-") as td:
        out = Path(td) / "u2_native_all.json"
        rc = export_ir.main([
            "--units", "2", "--lengths", "4.247899,4.221098",
            "--coupling-lengths", "200um,200um",
            "--native-sweep", "--native-axis", "arm",
            "--native-unit", "all", "--native-span", "10",
            "--native-steps", "3",
            "--out", str(out)])
        assert rc == 0
        data = json.loads(out.read_text(encoding="utf-8"))
        axes = data["native_sweep"]["axes"]
        assert [a["param"] for a in axes] == ["arm_0", "arm_1"]
        assert axes[0]["anchor_um"] != axes[1]["anchor_um"]
        for ax in axes:
            assert ax["lo_um"] < ax["anchor_um"] < ax["hi_um"]
            assert abs(0.5 * (ax["lo_um"] + ax["hi_um"])
                       - ax["anchor_um"]) < 1e-9
            assert ax["samples"][0] <= ax["anchor_um"] <= ax["samples"][-1]
        assert NS.validate(data["native_sweep"], data) == []
        for u, ax in enumerate(axes):
            recs = [r for r in data["native_sweep"]["recipes"]
                    if r.get("owner") == f"u{u}_res"]
            used = set()
            for rec in recs:
                for prim in rec["primitives"]:
                    for path in NS._prim_paths(prim):
                        value = NS._get_path(prim, path)
                        if isinstance(value, str):
                            used |= NS.expr_variables(value)
            assert used == {ax["param"]}, (u, used)


def test_cli_native_all_argument_guards():
    base = ["--units", "2", "--lengths", "4.247899,4.221098",
            "--coupling-lengths", "200um,200um",
            "--native-sweep", "--native-unit", "all"]
    assert export_ir.main(base) == 2
    assert export_ir.main(base + ["--native-span", "1",
                                  "--native-lo", "0"]) == 2
    assert export_ir.main(base + ["--native-span", "1",
                                  "--native-anchor", "800"]) == 2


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


def test_arm_samples_keep_features_at_anchor():
    """真实导出对照：arm ±25 µm 的 5 个样本，features 与锚点逐字节相同。

    短接端在耦合段近端、23° 在第一转弯，二者都在臂端上游；Cbit/PF 不动。
    这里用导出端产物互相比较，再用特征重算离线层复核（不读写死 xy）。
    """
    anchor, _, samples = _fixture()
    ref = anchor["features"]
    assert len(ref) == 25
    for value, net in samples:
        assert net["features"] == ref, value
        assert FR.feature_drift_errors(net) == [], value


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


# ---------------------------------------------------------------- 实验 L_c
_LC_FIXTURE = None
LC_VALUES = (190.0, 200.0, 240.0)
LC_ANCHOR = 200.0


def _lc_build(cl_um: float):
    """单单元 u0，按给定耦合长度组装（与 ``export_ir`` 的 cl 路径同参）。"""
    return build_array(
        1, spec.PITCH, res_lengths=[spec.RES_LENGTHS[0]],
        coupling_lengths=[f"{cl_um:g}um"],
        bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
        pf_opts=dict(spec.PF_OPTS),
        res_length_shorten=spec.RES_LENGTH_SHORTEN,
        res_end_extension=spec.RES_END_EXTENSION)


def _lc_fixture():
    """实验 cl_0 块：190/200/240 三样本，臂长按 −Δcl/4 精确吸附。"""
    global _LC_FIXTURE
    if _LC_FIXTURE is not None:
        return _LC_FIXTURE
    anchor_design = _lc_build(LC_ANCHOR)
    anchor_arm = float(anchor_design.parse_value(
        anchor_design.components["u0_res"].options["arm_length"])) * 1e3
    nets = {LC_ANCHOR: export_ir.export_netlist(anchor_design, use_cache=False)}
    for cl in (190.0, 240.0):
        design = _lc_build(cl)
        comp = design.components["u0_res"]
        arm = anchor_arm + (LC_ANCHOR - cl) / 4.0
        comp.options["arm_length"] = f"{arm / 1000.0:.12f}mm"
        comp.rebuild()
        nets[cl] = export_ir.export_netlist(design, use_cache=False)
    anchor = nets[LC_ANCHOR]
    samples = [(cl, nets[cl]) for cl in LC_VALUES]
    axis = {"param": "cl_0", "kind": "cl", "unit": 0,
            "lo_um": 190.0, "hi_um": 240.0, "anchor_um": LC_ANCHOR}
    built = NS.build_block(anchor, {"cl_0": samples}, [axis], allow_lc=True)
    NS.attach(anchor, built)
    lc_fillet = FR.lc_fillet_summary(anchor)
    anchor["native_sweep"]["lc_fillet"] = lc_fillet
    anchor["native_sweep"]["fingerprint"] = NS.fingerprint(
        anchor["native_sweep"])
    _LC_FIXTURE = (anchor, built, nets)
    return _LC_FIXTURE


def _lc_res(netlist):
    return next(i for i in netlist["instances"] if i["name"] == "u0_res")


def _lc_rec(block, name):
    return next(r for r in block["recipes"] if r["name"] == name)


def _expr_linear(expr, var="cl_0"):
    a = NS.eval(expr, {var: 0.0})
    b = NS.eval(expr, {var: 1.0}) - a
    return a, b


def test_lc_block_structure_and_anchor():
    netlist, built, _ = _lc_fixture()
    block = built["native_sweep"]
    assert block["experimental"] == "lc"
    assert block["lc_units"] == [0]
    assert block["frame_origin"] == "anchor"
    assert block["moving_invariants"] == [
        "features", "bridge_keepouts", "splice_keepouts"]
    ax = block["axes"][0]
    assert (ax["param"], ax["kind"], ax["unit"]) == ("cl_0", "cl", 0)
    assert (ax["lo_um"], ax["hi_um"], ax["anchor_um"]) == (190.0, 240.0, 200.0)
    assert ax["samples"] == [190.0, 200.0, 240.0]
    assert ax["affine_ok"] is True and ax["max_residual_um"] <= NS.AFFINE_TOL_UM
    assert block["seats"] == {"unit": 17, "total": 432}
    assert built["variables"]["official"]["cl_0"]["value_um"] == 200.0

    names = [r["name"] for r in block["recipes"]]
    assert names == ["trace_u0_res", "cut_u0_res",
                     "AB_res_run0_u0", "AB_res_run1_u0",
                     "AB_res_run2_u0", "AB_res_run3_u0"]
    for name in ("trace_u0_res", "cut_u0_res"):
        rec = _lc_rec(block, name)
        assert rec["frame"] == "local" and rec["frame_origin"] == "anchor"
    for rec in block["recipes"]:
        if rec.get("frame") == "global":
            assert rec.get("frame_origin") is None
            assert rec["duplicate"]["count"] > 0

    # 锚点求值：每个图元参数表达式在 cl_0=200 处等于 anchor 数值。
    values = {"cl_0": 200.0}
    for rec in block["recipes"]:
        for prim in rec["primitives"]:
            for path in NS._prim_paths(prim):
                expr = NS._get_path(prim, path)
                assert isinstance(expr, str), (rec["name"], prim["name"], path)
                got = NS.eval(expr, values)
                want = NS._prim_anchor(prim, path)
                assert abs(got - want) <= NS.AFFINE_TOL_UM, (
                    f"{rec['name']}/{prim['name']} {path}: {got} != {want}")

    # 默认拒绝；显式 allow 才通过。
    assert NS.validate(block, netlist, allow_lc=True) == []
    assert NS.validate(block, netlist)
    assert NL.check_netlist_contract(netlist, allow_lc=True) == []
    assert NL.check_netlist_contract(netlist)
    bh = load_build_hfss()
    assert bh.check_native(netlist, allow_lc=True) == []
    assert bh.check_native(netlist)
    assert FR.check_native_features(netlist, allow_lc=True) == []
    assert FR.feature_drift_errors(netlist) == []

    lc = block["lc_fillet"]
    assert lc["class"] == "res_shorted_end_ground"
    assert lc["expression"] == "9000 - cl_0"
    assert lc["anchor_xy"] == [[8800.0, -20.0], [8800.0, -25.0]]
    assert [p["xy"][0][0] for p in lc["samples"]] == [8810.0, 8800.0, 8760.0]


def test_lc_samples_affine():
    """三样本的实例 pos/arm/短接端/臂桥 s0 都按 L_c 关系走。"""
    _, _, nets = _lc_fixture()
    expect = {
        190.0: (8905.0, 848.436913, 8810.0, 8275.81225),
        200.0: (8900.0, 845.936913, 8800.0, 8277.06225),
        240.0: (8880.0, 835.936913, 8760.0, 8282.06225),
    }
    for cl, (px, arm, short_x, s0) in expect.items():
        inst = _lc_res(nets[cl])
        assert abs(float(inst["pos_x_um"]) - px) <= 1e-6
        assert abs(float(inst["arm_length_um"]) - arm) <= 1e-6
        feat = next(f for f in nets[cl]["features"]
                    if f["class"] == "res_shorted_end_ground"
                    and f["owner"] == "u0_res")
        assert abs(float(feat["xy"][0]) - short_x) <= 1e-6
        seed = next(s for s in nets[cl]["bridges"]["seeds"]
                    if s.get("unit") == 0 and s.get("segment") == "res_run0_u0")
        assert abs(float(seed["seed"]["s0_um"]) - s0) <= 1e-6

    # 配方表达式系数：耦合左端 −1、耦合长度 +1、臂长 −1/4、臂远端 +1/4。
    block = _lc_fixture()[1]["native_sweep"]
    coeffs = set()
    for name in ("trace_u0_res", "cut_u0_res"):
        for prim in _lc_rec(block, name)["primitives"]:
            for path in NS._prim_paths(prim):
                expr = NS._get_path(prim, path)
                if isinstance(expr, str) and "cl_0" in expr:
                    _, b = _expr_linear(expr)
                    coeffs.add(round(b, 9))
    assert coeffs == {-1.0, -0.25, 0.25, 1.0}, coeffs
    for idx in range(4):
        plate = _lc_rec(block, f"AB_res_run{idx}_u0")["primitives"][0]
        _, b = _expr_linear(plate["origin"][0])
        assert abs(b - 0.125) <= 1e-12, (idx, b)

    # Cbit / Flip / Moat / PF 与 merged_etches 逐字节静态。
    def canon(obj):
        return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))

    base = {i["name"]: i for i in nets[200.0]["instances"] if i["name"] != "u0_res"}
    base_merged = canon(nets[200.0]["merged_etches"])
    for cl in (190.0, 240.0):
        cur = {i["name"]: i for i in nets[cl]["instances"] if i["name"] != "u0_res"}
        assert set(cur) == set(base)
        for name in base:
            assert canon(cur[name]) == canon(base[name]), (cl, name)
        assert canon(nets[cl]["merged_etches"]) == base_merged, cl


def test_lc_geometry_matches_samples_at_endpoints():
    """固定锚点 CS + 表达式在 190/240 处与重导出几何一致（不为 0 则失败）。"""
    from shapely.affinity import translate
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from Qaotu.src.toolbox_metal import cpw

    netlist, built, nets = _lc_fixture()
    block = built["native_sweep"]
    anchor_inst = _lc_res(netlist)
    ax = float(anchor_inst["pos_x_um"])
    ay = float(anchor_inst["pos_y_um"])
    for cl in (190.0, 240.0):
        inst = _lc_res(nets[cl])
        ox, oy = float(inst["pos_x_um"]), float(inst["pos_y_um"])
        sheets = {s["name"]: s for s in inst["sheets"]}
        values = {"cl_0": cl}
        for rec_name in ("trace_u0_res", "cut_u0_res"):
            polys = [_primitive_polygon(p, values, n=4096)
                     for p in _lc_rec(block, rec_name)["primitives"]
                     if p["type"] in ("rectangle", "arc")]
            got = translate(unary_union(polys), xoff=ax, yoff=ay)
            ring = cpw.segments_to_ring(
                sheets[rec_name]["segments"], sagitta_um=1e-4)
            want = translate(Polygon(ring), xoff=ox, yoff=oy)
            sym = got.symmetric_difference(want).area
            assert sym <= 1.0, f"{rec_name} @{cl}: 对称差 {sym:.6f} µm²"


def test_lc_default_rejection_and_cli_switch():
    """``build_block`` / ``--check-native`` 默认拒绝，实验开关正反例。"""
    netlist, built, nets = _lc_fixture()
    samples = [(cl, nets[cl]) for cl in LC_VALUES]
    axis = {"param": "cl_0", "kind": "cl", "unit": 0,
            "lo_um": 190.0, "hi_um": 240.0, "anchor_um": LC_ANCHOR}
    try:
        NS.build_block(copy.deepcopy(nets[LC_ANCHOR]), {"cl_0": samples}, [axis])
    except NS.NativeError as exc:
        assert "默认禁止" in str(exc) or "allow_lc" in str(exc)
    else:
        raise AssertionError("默认 build_block 应拒绝 cl_0 轴")

    bh = load_build_hfss()
    assert bh.check_native(netlist)
    assert bh.check_native(netlist, allow_lc=True) == []

    with tempfile.TemporaryDirectory(prefix="qaotu-native-lc-") as td:
        path = Path(td) / "u1_lc.json"
        export_ir._write_json(netlist, path)
        r = _run_build(path, "--check-native")
        assert r.returncode != 0, r.stdout + r.stderr
        assert "experimental cl axis" in r.stdout or "默认禁止" in r.stdout
        r = _run_build(path, "--check-native", "--native-experimental-lc")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "[native] ok:" in r.stdout
        assert "cl_0" in r.stdout
        r = _run_build(path, "--dry-run", "--native-build",
                       "--native-experimental-lc", "--bridges")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "[native] 轴 cl_0" in r.stdout
        assert "9000 - cl_0" in r.stdout
        assert "原生配方 6 个 / 图元 44 / 桥板 17" in r.stdout


# ---------------------------------------------------------------- 实验 10 单元 cl + res
_LC2D_ANCHOR = None


def _lc2d_anchor():
    """10 单元锚点网表（紧凑版：只留块校验必需的字段）。"""
    global _LC2D_ANCHOR
    if _LC2D_ANCHOR is not None:
        return _LC2D_ANCHOR
    full = json.loads((OUT / "u10_netlist.json").read_text(encoding="utf-8"))
    _LC2D_ANCHOR = _u10_compact(full, range(10))
    return _LC2D_ANCHOR


def _lc2d_axes(anchor):
    axes = []
    for u in range(10):
        comp = _u10_inst(anchor)[f"u{u}_res"]
        cl = float(comp["coupling_length_um"])
        arm = float(comp["arm_length_um"])
        res = spec._to_mm(spec.RES_LENGTHS[u]) * 1e3
        axes.append({"param": f"cl_{u}", "kind": "cl", "unit": u,
                     "lo_um": 190.0, "hi_um": 240.0, "anchor_um": cl})
        axes.append({"param": f"res_length_{u}", "kind": "res_length",
                     "unit": u, "lo_um": res - 100.0, "hi_um": res + 100.0,
                     "anchor_um": res})
    return axes


def _lc2d_grid(anchor, unit):
    """四角 + 锚点 + 中心；锚点取该单元当前 cl/腔长。"""
    cl = float(_u10_inst(anchor)[f"u{unit}_res"]["coupling_length_um"])
    res = spec._to_mm(spec.RES_LENGTHS[unit]) * 1e3
    center = 0.5 * (190.0 + 240.0)
    return [(190.0, res - 100.0), (190.0, res + 100.0),
            (240.0, res - 100.0), (240.0, res + 100.0),
            (cl, res), (center, res)]


def _lc2d_synthetic(full, unit, cl, res):
    """按实测仿射关系平移样本：实例 −Δcl/2、臂长 −Δcl/4+Δres/4、
    短接端/禁区 x0 −Δcl、臂桥 s0 +Δcl/8−Δres/8。"""
    base = next(i for i in full["instances"]
                if i["name"] == f"u{unit}_res")
    inst = copy.deepcopy({k: v for k, v in base.items() if k != "sheets"})
    acl = float(base["coupling_length_um"])
    ares = spec._to_mm(spec.RES_LENGTHS[unit]) * 1e3
    dcl, dres = cl - acl, res - ares
    FR._move_lc(inst, cl, acl)
    new_arm = float(inst["arm_length_um"]) + dres / 4.0
    FR._move_arm(inst, new_arm)
    inst["arm_length_um"] = new_arm
    sample = {k: copy.deepcopy(full[k]) for k in _U10_TOP if k in full}
    sample["instances"] = [inst]
    sample["bridges"] = copy.deepcopy(full["bridges"])
    for sd in sample["bridges"].get("seeds") or []:
        if sd.get("unit") == unit and sd.get("seed"):
            sd["seed"] = dict(sd["seed"])
            sd["seed"]["s0_um"] = (float(sd["seed"]["s0_um"])
                                   + dcl / 8.0 - dres / 8.0)
    for holder in (sample["bridges"], sample.get("splice") or {}):
        for ko in holder.get("keepouts") or []:
            if ko.get("kind") == "coupling" and int(ko.get("unit", -1)) == unit:
                ko["x0_um"] = float(ko["x0_um"]) - dcl
                xr = ko.get("x_range_expanded")
                if isinstance(xr, list) and len(xr) == 2:
                    xr[0] = float(xr[0]) - dcl
    for feat in sample.get("features") or []:
        if (feat.get("class") == "res_shorted_end_ground"
                and feat.get("owner") == f"u{unit}_res"):
            feat["xy"] = [float(feat["xy"][0]) - dcl, float(feat["xy"][1])]
    return sample


def _lc2d_synthetic_fixture():
    anchor = copy.deepcopy(_lc2d_anchor())
    axes = _lc2d_axes(anchor)
    multi = {}
    for u in range(10):
        pairs = []
        for cl, res in _lc2d_grid(anchor, u):
            pairs.append(({f"cl_{u}": cl, f"res_length_{u}": res},
                          _lc2d_synthetic(anchor, u, cl, res)))
        multi[str(u)] = {"params": [f"cl_{u}", f"res_length_{u}"],
                         "samples": pairs}
    built = NS.build_block(anchor, {}, axes, allow_lc=True,
                           multi_samples=multi)
    NS.attach(anchor, built)
    anchor["native_sweep"]["lc_fillet"] = FR.lc_fillet_summaries(
        anchor, [f"cl_{u}" for u in range(10)])
    anchor["native_sweep"]["fingerprint"] = NS.fingerprint(
        anchor["native_sweep"])
    return anchor, built


def test_lc_all_units_2d_block_structure():
    """20 条轴（cl_i + res_length_i）、每单元配方只引用本单元两个变量。"""
    anchor, built = _lc2d_synthetic_fixture()
    block = built["native_sweep"]
    assert block["experimental"] == "lc"
    assert block["lc_units"] == list(range(10))
    params = [a["param"] for a in block["axes"]]
    assert params == [p for u in range(10)
                      for p in (f"cl_{u}", f"res_length_{u}")]
    for u in range(10):
        assert block["axes"][2 * u]["lo_um"] == 190.0
        assert block["axes"][2 * u]["hi_um"] == 240.0
        assert abs((block["axes"][2 * u + 1]["hi_um"]
                    - block["axes"][2 * u + 1]["lo_um"]) - 200.0) < 1e-6
    assert set(built["variables"]["official"]) == set(params)
    assert block["seats"] == {"unit": 170, "total": 571}

    names = [r["name"] for r in block["recipes"]]
    assert len(names) == 60
    prim_total = 0
    for u in range(10):
        recs = [r for r in block["recipes"] if r.get("owner") == f"u{u}_res"]
        assert [r["name"] for r in recs[:2]] == [f"trace_u{u}_res",
                                                 f"cut_u{u}_res"]
        used = set()
        both = 0
        prims_here = 0
        for rec in recs:
            prims_here += len(rec["primitives"])
            for prim in rec["primitives"]:
                for path in NS._prim_paths(prim):
                    value = NS._get_path(prim, path)
                    if isinstance(value, str):
                        used |= NS.expr_variables(value)
                        if (f"cl_{u}" in value
                                and f"res_length_{u}" in value):
                            both += 1
        assert used == {f"cl_{u}", f"res_length_{u}"}, (u, used)
        assert both > 0, f"u{u} 没有同时引用 cl/res 的图元参数"
        assert prims_here == 44, (u, prims_here)
        prim_total += prims_here
        for rec in recs:
            if rec.get("frame") == "local":
                assert rec.get("frame_origin") == "anchor"
    assert prim_total == 440
    assert block["expr_count"] < block["param_count"]

    assert NS.validate(block, anchor, allow_lc=True) == []
    # 默认拒绝。
    assert NS.validate(block, anchor)
    bh = load_build_hfss()
    assert bh.check_native(anchor, allow_lc=True) == []
    assert bh.check_native(anchor)
    covered = bh.native_covered_sheet_names(anchor)
    assert covered == {f"{kind}_u{u}_res"
                       for u in range(10) for kind in ("trace", "cut")}
    assert set(bh.native_local_recipe_map(anchor)) == {
        f"u{u}_res" for u in range(10)}
    assert bh.native_bridge_plate_count(anchor) == 170


def test_lc_2d_real_samples_affine_at_anchor_unit():
    """真实 10 单元样本：u9（阵列锚点）二维拟合残差、系数与静态块。"""
    units = 10

    def build(cls):
        return build_array(
            units, spec.PITCH, res_lengths=list(spec.RES_LENGTHS),
            coupling_lengths=[f"{c:g}um" for c in cls],
            bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
            pf_opts=dict(spec.PF_OPTS),
            res_length_shorten=spec.RES_LENGTH_SHORTEN,
            res_end_extension=spec.RES_END_EXTENSION)

    anchor_design = build([200.0] * units)
    comp = anchor_design.components["u9_res"]
    anchor_arm = float(anchor_design.parse_value(comp.options["arm_length"])) * 1e3
    anchor_cl = float(anchor_design.parse_value(
        comp.options["coupling_length"])) * 1e3
    anchor_res = spec._to_mm(spec.RES_LENGTHS[9]) * 1e3
    n_arms = int(comp.options.get("n_arms") or 4)
    anchor = export_ir.export_netlist(anchor_design, use_cache=False)

    def sample(cl, res):
        cls = [200.0] * units
        cls[9] = cl
        d = build(cls)
        c = d.components["u9_res"]
        arm = anchor_arm - (cl - anchor_cl) / n_arms \
            + (res - anchor_res) / n_arms
        c.options["arm_length"] = f"{arm / 1000.0:.12f}mm"
        c.rebuild()
        return export_ir.export_netlist(d, use_cache=False)

    grid = [(190.0, anchor_res - 100.0), (190.0, anchor_res + 100.0),
            (240.0, anchor_res - 100.0), (240.0, anchor_res + 100.0),
            (anchor_cl, anchor_res), (215.0, anchor_res),
            (anchor_cl, anchor_res - 100.0)]
    pairs = []
    nets = {}
    for cl, res in grid:
        net = (anchor if abs(cl - anchor_cl) < 1e-9
               and abs(res - anchor_res) < 1e-9 else sample(cl, res))
        nets[(cl, res)] = net
        pairs.append(({"cl_9": cl, "res_length_9": res}, net))
    axes = [
        {"param": "cl_9", "kind": "cl", "unit": 9,
         "lo_um": 190.0, "hi_um": 240.0, "anchor_um": anchor_cl},
        {"param": "res_length_9", "kind": "res_length", "unit": 9,
         "lo_um": anchor_res - 100.0, "hi_um": anchor_res + 100.0,
         "anchor_um": anchor_res},
    ]
    built = NS.build_block(anchor, {}, axes, allow_lc=True,
                           multi_samples={9: {
                               "params": ["cl_9", "res_length_9"],
                               "samples": pairs}})
    NS.attach(anchor, built)
    block = built["native_sweep"]
    assert NS.validate(block, anchor, allow_lc=True) == []
    assert FR.feature_drift_errors(anchor) == []
    assert FR.check_native_features(anchor, allow_lc=True) == []
    for ax in block["axes"]:
        assert ax["max_residual_um"] <= ax["affine_tol_um"]
        assert ax["affine_tol_um"] == NS.MULTI_AFFINE_TOL_UM

    def lin(expr, var):
        vals = {"cl_9": 0.0, "res_length_9": 0.0}
        a = NS.eval(expr, vals)
        vals[var] = 1.0
        return NS.eval(expr, vals) - a

    recs = {r["name"]: r for r in block["recipes"]
            if r.get("owner") == "u9_res"}
    # trace/cut：本单元两变量都有 −/+1/4 量级系数（臂远端）。
    for name in ("trace_u9_res", "cut_u9_res"):
        b_cl, b_res = set(), set()
        for prim in recs[name]["primitives"]:
            for path in NS._prim_paths(prim):
                expr = NS._get_path(prim, path)
                if not isinstance(expr, str):
                    continue
                if "cl_9" in expr:
                    b_cl.add(round(lin(expr, "cl_9"), 9))
                if "res_length_9" in expr:
                    b_res.add(round(lin(expr, "res_length_9"), 9))
        assert {-0.25, 0.25} <= b_cl, b_cl
        assert {-0.25, 0.25} <= b_res, b_res
    plate = recs["AB_res_run0_u9"]["primitives"][0]
    assert abs(lin(plate["origin"][0], "cl_9") - 0.125) <= 1e-9
    assert abs(lin(plate["origin"][0], "res_length_9") + 0.125) <= 1e-9

    # 短接端只随 cl 动：190 角 +10、240 角 −40；res 角不动。
    def short_x(net):
        return next(f["xy"][0] for f in net["features"]
                    if f["class"] == "res_shorted_end_ground"
                    and f["owner"] == "u9_res")

    base_x = short_x(anchor)
    assert abs(short_x(nets[(190.0, anchor_res - 100.0)]) - (base_x + 10.0)) < 1e-6
    assert abs(short_x(nets[(240.0, anchor_res + 100.0)]) - (base_x - 40.0)) < 1e-6
    assert abs(short_x(nets[(anchor_cl, anchor_res - 100.0)]) - base_x) < 1e-6

    # Cbit/Flip/Moat 与 merged_etches 逐字节静态（非目标实例）。
    def canon(obj):
        return json.dumps(obj, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))

    ai = {i["name"]: i for i in anchor["instances"]}
    for net in nets.values():
        si = {i["name"]: i for i in net["instances"]}
        for name in ai:
            if name == "u9_res":
                continue
            assert canon(ai[name]) == canon(si[name]), name
        assert canon(net["merged_etches"]) == canon(anchor["merged_etches"])
    bh = load_build_hfss()
    assert bh.check_native(anchor, allow_lc=True) == []
    assert bh.check_native(anchor)


def test_cli_lc_all_units_2d_reject_and_accept():
    """CLI：无 --native-experimental-lc 拒绝；有则导出 cl_i + res_length_i。"""
    base = ["--units", "2", "--lengths", "4.247899,4.221098",
            "--coupling-lengths", "200um,200um",
            "--native-sweep", "--native-axis", "cl",
            "--native-unit", "all", "--no-cache"]
    with tempfile.TemporaryDirectory(prefix="qaotu-lc2d-cli-") as td:
        out = Path(td) / "u2_lc_res.json"
        assert export_ir.main(base + ["--out", str(out)]) == 2
        assert not out.exists()
        rc = export_ir.main(base + ["--native-experimental-lc",
                                    "--out", str(out)])
        assert rc == 0, rc
        data = json.loads(out.read_text(encoding="utf-8"))
        axes = data["native_sweep"]["axes"]
        assert [a["param"] for a in axes] == [
            "cl_0", "res_length_0", "cl_1", "res_length_1"]
        for u in range(2):
            assert axes[2 * u]["lo_um"] == 190.0
            assert axes[2 * u]["hi_um"] == 240.0
            assert abs((axes[2 * u + 1]["hi_um"]
                        - axes[2 * u + 1]["lo_um"]) - 200.0) < 1e-6
        assert NS.validate(data["native_sweep"], data, allow_lc=True) == []
        assert NL.check_netlist_contract(data, allow_lc=True) == []
        assert NS.validate(data["native_sweep"], data)
        lc = data["native_sweep"]["lc_fillet"]
        assert lc["class"] == "res_shorted_end_ground"
        assert [u["unit"] for u in lc["units"]] == [0, 1]

        r = _run_build(out, "--check-native")
        assert r.returncode != 0, r.stdout + r.stderr
        r = _run_build(out, "--check-native", "--native-experimental-lc")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "轴 4" in r.stdout or "变量" in r.stdout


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


def test_check_native_rejects_empty_seeds_and_fingerprint():
    """空 bridges.seeds 与 native_sweep 指纹不符都必须红（O-B2）。"""
    netlist, _, _ = _fixture()
    bh = load_build_hfss()

    def empty_seeds(d):
        d["bridges"]["seeds"] = []

    def bad_fp(d):
        d["native_sweep"]["fingerprint"] = "sha256:deadbeef"

    for name, fn in (("空 seeds", empty_seeds), ("指纹不符", bad_fp)):
        errs = bh.check_native(_mutate(netlist, fn))
        assert errs, f"{name} 应被 check_native 拒绝"
    assert any("seeds" in e for e in bh.check_native(_mutate(netlist, empty_seeds)))
    assert any("fingerprint" in e for e in bh.check_native(_mutate(netlist, bad_fp)))


def test_check_native_full_footprint_negative():
    """y / b / c / d 与桥墩位置任一越界都必须红（O-B1）。"""
    netlist, _, _ = _fixture()
    bh = load_build_hfss()
    key = next(str(s["size_key"]) for s in netlist["bridges"]["seeds"]
               if s.get("unit") is not None and int(s.get("n") or 0) > 0)

    def bad_y(d):
        sd = next(s for s in d["bridges"]["seeds"]
                  if s.get("unit") is not None and s.get("seed"))
        sd["seed"]["y_um"] += 5000.0

    def bad_b(d):
        d["bridges"]["sizes"][key]["b"] = 10.0

    def bad_c(d):
        d["bridges"]["sizes"][key]["c"] = 100.0

    def bad_d(d):
        d["bridges"]["sizes"][key]["d"] = 100.0

    def bad_post(d):
        rec = next(r for r in d["native_sweep"]["recipes"]
                   if r.get("frame") == "global" and r.get("duplicate"))
        plate = rec["primitives"][0]
        box = next(p for p in rec["primitives"] if p.get("type") == "box")
        # 把下桥墩抬进顶板中心线，直段落 footprint。
        box["origin"][1] = (f"({plate['origin'][1]}) + "
                            f"{0.5 * float(plate['size'][1]):g}")

    expect = {
        "y 移到 5 mm 外": (bad_y, ("y off run centerline", "anchor y")),
        "板宽 b 过小": (bad_b, ("plate size", "装不下")),
        "桥墩 c 过大": (bad_c, ("post size", "装不下")),
        "桥墩 d 过大": (bad_d, ("post size", "超过顶板")),
        "桥墩进入走线": (bad_post, ("post outside plate", "post overlaps trace")),
    }
    for name, (fn, needles) in expect.items():
        errs = bh.check_native(_mutate(netlist, fn))
        assert errs, f"{name} 应被 check_native 拒绝"
        assert any(any(n in e for n in needles) for e in errs), (name, errs[:4])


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


def _policy_kind(errs) -> set[str]:
    """把三份实现的 L_c 报错归到同一套分类。"""
    text = " | ".join(str(e) for e in errs)
    kinds = set()
    if "forbidden by default" in text:
        kinds.add("default")
    if "l_c.allowed=true" in text:
        kinds.add("missing_allowed")
    if "l_c.validated_by" in text:
        kinds.add("missing_validated_by")
    if ("invalid axis name" in text or "非法" in text
            or "必须形如" in text or "L_c/耦合轴" in text):
        kinds.add("unsupported")
    return kinds


def test_l_c_policy_three_way_parity():
    """build_block / validate / check_native 对 L_c 走同一门禁。

    默认拒绝；``NATIVE_L_C_ALLOWED`` 为真时仍要求 ``l_c.allowed`` 与
    ``l_c.validated_by``；条件齐全后三处都落到“轴名不受支持”，而不是
    某一份实现静默放行。不打开 L_c 几何。
    """
    netlist, _, samples = _fixture()
    bh = load_build_hfss()
    good_block = copy.deepcopy(netlist["native_sweep"])
    assert good_block["policy"]["l_c_allowed"] is False

    def build_axis(extra=None):
        axis = {"param": "L_c", "kind": "arm", "unit": 0,
                "lo_um": 190.0, "hi_um": 240.0, "anchor_um": 200.0}
        if extra:
            axis.update(extra)
        return axis

    def build_errors(axis):
        try:
            NS.build_block(copy.deepcopy(netlist), {"L_c": samples}, [axis])
        except NS.NativeError as exc:
            return [str(exc)]
        raise AssertionError("build_block 应拒绝 L_c 轴")

    def validate_errors(block):
        return NS.validate(copy.deepcopy(block), copy.deepcopy(netlist))

    def render_errors(block):
        data = copy.deepcopy(netlist)
        data["native_sweep"] = copy.deepcopy(block)
        return bh.check_native(data)

    def mutate_block(axis_extra, policy):
        block = copy.deepcopy(good_block)
        ax = block["axes"][0]
        ax["param"] = "L_c"
        ax["kind"] = "arm"
        ax.update(axis_extra)
        block["policy"]["l_c_allowed"] = policy
        return block

    cases = [
        # (案例名, axis 附加字段, spec 开关, 块策略, 期望分类)
        ("默认", None, False, False, {"default"}),
        ("缺 l_c.allowed", None, True, True, {"missing_allowed"}),
        ("缺 validated_by",
         {"l_c": {"allowed": True}}, True, True, {"missing_validated_by"}),
        ("条件齐全但轴不支持",
         {"l_c": {"allowed": True, "validated_by": "O-L1"}},
         True, True, {"unsupported"}),
    ]
    old = spec.NATIVE_L_C_ALLOWED
    try:
        for name, extra, flag, policy, want in cases:
            spec.NATIVE_L_C_ALLOWED = flag
            axis = build_axis(extra)
            block = mutate_block(extra or {}, policy)
            got = [build_errors(axis), validate_errors(block),
                   render_errors(block)]
            kinds = [_policy_kind(g) for g in got]
            for impl, kind in zip(("build_block", "validate", "check_native"),
                                  kinds):
                assert kind == want, f"{name}: {impl} 分类 {kind} != {want}"
            if want == {"default"}:
                assert any("NATIVE_L_C_ALLOWED=False" in e for e in got[0])
    finally:
        spec.NATIVE_L_C_ALLOWED = old

    # 两份自包含实现的门禁逐字一致（含放行时的 None）。
    for axis in ({"param": "L_c"}, build_axis(),
                 build_axis({"l_c": {"allowed": True}}),
                 build_axis({"l_c": {"allowed": True, "validated_by": "O-L1"}})):
        for allowed in (False, True):
            assert (NS.l_c_policy_error("L_c", axis, allowed)
                    == bh.native_l_c_policy_error("L_c", axis, allowed))

    # 默认块（非 L_c）在三处都通过。
    spec.NATIVE_L_C_ALLOWED = old
    assert NS.validate(copy.deepcopy(netlist["native_sweep"]),
                       copy.deepcopy(netlist)) == []
    assert bh.check_native(copy.deepcopy(netlist)) == []


if __name__ == "__main__":
    run_as_script(globals())
