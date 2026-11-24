# -*- coding: utf-8 -*-
"""回归测试：每个已修复的具体问题对应一个用例。

约定：以后修完一个 bug，在这里加一个 ``test_<症状>`` 函数；测试名说清
“哪个位置 / 什么现象”，断言直接检查当时的判据（面积、有效性、顶点）。
这样下次改组件/导出时，不需要靠手工看图。

在仓库根目录运行::

    set PYTHONPATH=.
    .venv\\Scripts\\python.exe projects\\qsim8\\tests\\test_regressions.py
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from shapely.geometry import Polygon

from qiskit_metal.designs import DesignFlipChip
from qiskit_metal.qlibrary.level5 import (
    Cbit,
    FlipUnit,
    MeanderHanger,
    PurcellFilter,
    QubitMoat,
)

from projects.qsim8 import spec

OUT = Path(__file__).resolve().parents[1] / "out"
JSON = OUT / f"u{spec.UNITS}_nb.json"


def _cbit(neck_fillet: str):
    """按阵列里的位置/朝向建一个 Cbit，返回 (pad, etch)。"""
    design = DesignFlipChip({}, overwrite_enabled=True)
    cb = Cbit(design, "cbit", options=dict(
        pos_x="9.555mm", pos_y="-265um", orientation="-90",
        r_pad="55um", gap="5um", gap_fillet="1.5um",
        neck_fillet=neck_fillet))
    design.rebuild()
    rows = list(cb.qgeometry_table("poly").iterrows())
    pad = [r.geometry for _, r in rows if not r["subtract"]][0]
    etch = [r.geometry for _, r in rows if r["subtract"]][0]
    return pad, etch


def _sharp_corners(geom, x0, x1, y0, y1, lo=60.0, hi=120.0):
    """目标框内、转角在 [lo, hi] 度的顶点。"""
    out = []
    polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    for poly in polys:
        if poly.geom_type != "Polygon":
            continue
        pts = list(poly.exterior.coords)[:-1]
        n = len(pts)
        for i in range(n):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            x, y = b[0] * 1e3, b[1] * 1e3
            if not (x0 < x < x1 and y0 < y < y1):
                continue
            v1 = (a[0] - b[0], a[1] - b[1])
            v2 = (c[0] - b[0], c[1] - b[1])
            l1, l2 = math.hypot(*v1), math.hypot(*v2)
            if l1 < 1e-12 or l2 < 1e-12:
                continue
            cs = max(-1.0, min(1.0,
                               (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
            ang = math.degrees(math.acos(cs))
            if lo <= ang <= hi:
                out.append((round(x, 2), round(y, 2), round(ang, 1)))
    return out


def test_cbit_neck_fillet_applied():
    """Cbit 脖子 A/B 金属角必须真实倒圆；C/D 留给地面 fillet_targets。"""
    pad0, etch0 = _cbit("0um")
    pad1, etch1 = _cbit("1.5um")

    assert pad1.is_valid and etch1.is_valid, "倒角后 Cbit 几何必须是 valid"
    d_pad = (pad1.area - pad0.area) * 1e6      # µm²
    d_etch = (etch1.area - etch0.area) * 1e6
    assert 0.4 < d_pad < 1.2, f"金属倒角面积 {d_pad:.3f} µm² 不在 0.4–1.2"
    assert abs(d_etch) < 0.01, (
        f"etch 面积变化 {d_etch:.3f} µm²；C/D 不应在组件里补片")

    assert not _sharp_corners(pad1, 9490, 9510, -285, -245), \
        "金属 A/B 仍有尖角"
    # etch 仍应保留 C/D 两个角，供建模端倒角
    cd = _sharp_corners(etch1, 9490, 9510, -285, -245)
    assert len(cd) == 2, f"etch 的 C/D 角数量 {len(cd)} != 2: {cd}"


def test_etch_no_sliver():
    """合并后的 etch_C_chip 不能有零宽夹缝（约 0.58 µm 的那种细线）。"""
    if not JSON.exists():
        print(f"[skip] {JSON.name} 不存在，先跑 export")
        return
    data = json.loads(JSON.read_text(encoding="utf-8"))
    o = next((x for x in data["objects"] if x["name"] == "etch_C_chip"), None)
    assert o is not None, "缺少 etch_C_chip"
    pg = Polygon(o["rings"][0], o["rings"][1:])
    # 坐标单位就是 µm，不要再乘 1000。阈值按微米断言。
    assert pg.minimum_clearance > 1.0, (
        f"etch_C_chip 最小间隙 {pg.minimum_clearance:.3f} µm，疑似夹缝")


def test_export_rings_valid():
    """JSON 里每个对象/负片的环必须是 valid（AEDT 会拒绝自交环）。"""
    if not JSON.exists():
        print(f"[skip] {JSON.name} 不存在，先跑 export")
        return
    data = json.loads(JSON.read_text(encoding="utf-8"))
    bad = []
    for seq in (data["objects"], data.get("etches", [])):
        for obj in seq:
            pg = Polygon(obj["rings"][0], obj["rings"][1:])
            if not pg.is_valid:
                bad.append(obj["name"])
    assert not bad, f"自交环: {bad[:10]}（共 {len(bad)} 个）"


def test_pf_bus_merged_and_corners():
    """PF 总线+支节已合并，A/B 是 bus_pf 的真实顶点；不再有金属倒角目标。"""
    if not JSON.exists():
        print(f"[skip] {JSON.name} 不存在，先跑 export")
        return
    data = json.loads(JSON.read_text(encoding="utf-8"))
    names = {o["name"] for o in data["objects"]}
    assert "bus_pf" in names, "缺少 bus_pf"
    assert not any(n.startswith("stub") for n in names), "支节应已并入 bus_pf"

    bus = next(o for o in data["objects"] if o["name"] == "bus_pf")
    pts = {(round(p[0], 3), round(p[1], 3)) for r in bus["rings"] for p in r}
    L = spec._to_mm(spec.PF_L_BUS) * 1e3
    off = spec._to_mm(spec.PF_STUB_OFFSET) * 1e3
    ws = spec._to_mm(spec.PF_OPTS["w_stub"]) * 1e3
    w = spec._to_mm(spec.PF_OPTS["w"]) * 1e3
    for xj, y in ((L / 2, w / 2), (-L / 2, w / 2),
                  (L / 2 + off, -w / 2), (-L / 2 - off, -w / 2)):
        for dx in (-ws / 2, ws / 2):
            tx, ty = xj + dx, y
            # A/B 已被 1.5 µm 倒圆，精确尖角点不在环上；
            # 只要附近 2 µm 内有顶点，就说明这个角存在且已倒角。
            near = any(math.hypot(px - tx, py - ty) < 2.0
                       for px, py in pts)
            assert near, f"bus_pf 缺少 A/B 顶点 ({tx:.1f},{ty:.1f})"

    chips = data["chips"]["C_chip"]
    assert "fillet_metal_targets" not in chips, \
        "A/B 应在几何里倒圆，不应再写 fillet_metal_targets"
    n = int(spec.PF_OPTS["n_stubs"])
    expect = 5 * spec.UNITS + 4 * n
    assert len(chips["fillet_targets"]) == expect, \
        f"地面倒角目标 {len(chips['fillet_targets'])} != {expect}"


def test_component_defaults_match_spec():
    """组件 default_options 必须跟 spec 当前值一致（防止 GUI 拖出来是旧参数）。"""
    pf = PurcellFilter.default_options
    assert spec._to_mm(pf["L_bus"]) == spec._to_mm(spec.PF_L_BUS)
    assert spec._to_mm(pf["stub_offset"]) == spec._to_mm(spec.PF_STUB_OFFSET)
    ext = spec._to_mm(spec.PF_STUB_OFFSET) + spec._to_mm(spec.PF_BUS_EXT_MARGIN)
    assert spec._to_mm(pf["L_ext"]) == ext, "PF L_ext 应为 offset + 200um"

    hg = MeanderHanger.default_options
    for key, want in (("trace_gap", spec.BUS_GAP), ("bus_gap", spec.BUS_GAP),
                      ("coupling_gap", spec.BUS_GAP),
                      ("pitch", spec.RES_PITCH), ("fillet", spec.TURN_FILLET),
                      ("first_turn_gap", spec.FIRST_TURN_GAP),
                      ("last_arm_extra", spec.RES_END_EXTENSION)):
        assert spec._to_mm(hg[key]) == spec._to_mm(want), f"MeanderHanger {key}"

    cb = Cbit.default_options
    assert spec._to_mm(cb["gap"]) == spec._to_mm(spec.BUS_GAP)
    # 倒角半径统一 1.5 µm
    for key in ("fillet", "gap_fillet", "neck_fillet"):
        assert abs(spec._to_mm(cb[key]) - 0.0015) < 1e-12, f"Cbit {key} != 1.5um"
    assert abs(spec._to_mm(FlipUnit.default_options["fillet"]) - 0.0015) < 1e-12
    from qiskit_metal.qlibrary.level5.purcell_filter import FILLET_TIP_UM
    assert abs(FILLET_TIP_UM - 1.5) < 1e-12

    fu = FlipUnit.default_options
    moat = QubitMoat.default_options
    expect = (spec._to_mm(fu["radius_Q"]) + spec._to_mm(fu["gap_Q_C"])
              + spec._to_mm(fu["W_C1"]) + spec._to_mm(fu["gap_50um"])
              - 0.020 + spec._to_mm(spec.MOAT_CLEARANCE))
    assert abs(spec._to_mm(moat["radius"]) - expect) < 1e-9, \
        "Moat 半径 = JJ 枝节末端 + clearance"


def test_panel_command_builder():
    """建模助手（out/panel.py）拼出的命令必须与正式建模命令一致。"""
    import importlib.util

    path = OUT / "panel.py"
    assert path.is_file(), "缺少 out/panel.py"
    mod_spec = importlib.util.spec_from_file_location("qsim8_panel", path)
    panel = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(panel)

    st = panel._normalize(dict(panel.BUILTIN_STATE, units=2,
                               res_lengths_mm=[4.2, 4.1],
                               coupling_um=[200, 210], bridges=True,
                               anchor_on=True, anchor_unit=0,
                               anchor_gap="4000um"))
    out = panel.export_name(st, True)
    assert out.name == "u2_nb_bridges.json", out.name
    cmd = panel.export_cmd(st, True, out)
    for flag in ("--units", "--pitch", "--lengths", "--coupling-lengths",
                 "--bridge-mode", "--bridges", "--out",
                 "--anchor-unit", "--anchor-gap"):
        assert flag in cmd, f"导出命令缺 {flag}"
    assert cmd[cmd.index("--lengths") + 1] == "4.200000mm,4.100000mm"
    assert cmd[cmd.index("--anchor-unit") + 1] == "0"
    assert cmd[cmd.index("--anchor-gap") + 1] == "4000um"
    assert "--no-anchor" in panel.export_cmd(dict(st, anchor_on=False),
                                             False, out)

    # 比特数变了，目标频率必须按新的数量均分 7.0–7.4 GHz
    assert panel._even_freqs(8)[0] == 7.0
    assert panel._even_freqs(8)[-1] == 7.4
    assert abs(panel._length_by_slope(4.130172, 7.2, 7.0, 1.64)
               - (4.130172 + 0.2 / 1.64)) < 1e-12
    st8 = panel._normalize(dict(panel.BUILTIN_STATE, units=8))
    assert len(st8["target_freqs"]) == 8
    assert st8["target_freqs"][0] == 7.0
    assert st8["target_freqs"][-1] == 7.4

    bcmd = panel.build_cmd(dict(panel.DEFAULT_BUILD, json=str(out)))
    for flag in ("--fresh", "--arc", "--fillet-after-unite", "--keep-etch",
                 "--substrate", "--airbox", "--ports", "--solve"):
        assert flag in bcmd, f"建模命令缺 {flag}"
    assert bcmd[bcmd.index("--fillet-um") + 1] == "1.5"
    assert bcmd[bcmd.index("--port-termination") + 1] == "lumped_rlc"

    # 写回 spec.py 的渲染结果必须仍是合法 Python，且值对得上。
    text = (OUT.parent / "spec.py").read_text(encoding="utf-8")
    ns = {}
    exec(compile(panel.render_spec(text, st), "rendered_spec", "exec"), ns)
    assert ns["UNITS"] == 2 and len(ns["RES_LENGTHS"]) == 2
    assert len(ns["COUPLING_LENGTHS"]) == 2
    assert abs(panel._mm_from(ns["RES_LENGTHS"][0]) - 4.2) < 1e-9
    assert ns["BRIDGES"] is True

    # 改位数后频率计划常量必须还在（LO/HI 不变，TARGET_FREQS 按新位数重写）。
    assert ns["TARGET_FREQ_LO"] == 7.0 and ns["TARGET_FREQ_HI"] == 7.4
    assert ns["TARGET_FREQS"] == [7.0, 7.4]

    # 写入 spec.py 两次必须仍能 compile，值不变；频率计划常量仍在。
    rendered1 = panel.render_spec(text, st)
    rendered2 = panel.render_spec(rendered1, st)
    ns2 = {}
    exec(compile(rendered2, "rendered_spec_twice", "exec"), ns2)
    assert ns2["UNITS"] == 2 and len(ns2["RES_LENGTHS"]) == 2
    assert len(ns2["COUPLING_LENGTHS"]) == 2
    assert abs(panel._mm_from(ns2["RES_LENGTHS"][0]) - 4.2) < 1e-9
    assert abs(panel._um_from(ns2["COUPLING_LENGTHS"][0])
               - panel._um_from(ns["COUPLING_LENGTHS"][0])) < 1e-9
    assert ns2["TARGET_FREQ_LO"] == 7.0 and ns2["TARGET_FREQ_HI"] == 7.4
    assert ns2["TARGET_FREQS"] == [7.0, 7.4]



def test_render_spec_keeps_freq_plan_on_default_spec():
    """从当前默认 spec.py（单行 COUPLING_LENGTHS）写回，不得删掉频率计划。

    回归必须用官方默认文件，而不是已经多行的夹具；写一次后
    TARGET_FREQ_LO / TARGET_FREQ_HI / TARGET_FREQS 仍在且值正确，
    第二次仍可 compile。
    """
    import importlib.util
    import re

    path = OUT / "panel.py"
    mod_spec = importlib.util.spec_from_file_location("qsim8_panel_m2", path)
    panel = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(panel)

    text = (OUT.parent / "spec.py").read_text(encoding="utf-8")
    # 当前默认必须仍是单行写法，否则测不到当初的过匹配。
    m = re.search(r"(?m)^COUPLING_LENGTHS = \[.*\].*$", text)
    assert m is not None, "默认 spec.py 缺少 COUPLING_LENGTHS"
    assert "\n" not in m.group(0), m.group(0)

    orig = {}
    exec(compile(text, "orig_spec", "exec"), orig)
    st = panel._normalize(dict(
        units=int(orig["UNITS"]),
        pitch_mm=panel._mm_from(orig["PITCH"]),
        pf_n_stubs=int(orig["PF_N_STUBS"]),
        pf_l_bus=str(orig["PF_L_BUS"]),
        res_lengths_mm=[panel._mm_from(v) for v in orig["RES_LENGTHS"]],
        coupling_um=[panel._um_from(v) for v in orig["COUPLING_LENGTHS"]],
        bridges=bool(orig["BRIDGES"]),
        bridge_mode=str(orig["BRIDGE_MODE"]),
        target_freqs=list(orig["TARGET_FREQS"]),
        target_qc=list(orig["TARGET_QC"]),
    ))

    rendered1 = panel.render_spec(text, st)
    ns1 = {}
    exec(compile(rendered1, "rendered_spec_once", "exec"), ns1)
    assert ns1["TARGET_FREQ_LO"] == orig["TARGET_FREQ_LO"]
    assert ns1["TARGET_FREQ_HI"] == orig["TARGET_FREQ_HI"]
    assert ns1["TARGET_FREQS"] == orig["TARGET_FREQS"]
    assert len(ns1["COUPLING_LENGTHS"]) == orig["UNITS"]
    assert all(abs(panel._um_from(v) - 200) < 1e-9
               for v in ns1["COUPLING_LENGTHS"])

    rendered2 = panel.render_spec(rendered1, st)
    ns2 = {}
    exec(compile(rendered2, "rendered_spec_twice", "exec"), ns2)
    assert ns2["TARGET_FREQ_LO"] == orig["TARGET_FREQ_LO"]
    assert ns2["TARGET_FREQ_HI"] == orig["TARGET_FREQ_HI"]
    assert ns2["TARGET_FREQS"] == orig["TARGET_FREQS"]
    assert ns2["UNITS"] == orig["UNITS"]
    assert [panel._mm_from(v) for v in ns2["RES_LENGTHS"]] == [
        panel._mm_from(v) for v in orig["RES_LENGTHS"]
    ]

    # 已经是多行的 COUPLING_LENGTHS 同样不能吃掉后面的赋值。
    multiline = text.replace(
        'COUPLING_LENGTHS = ["200um"] * 10',
        'COUPLING_LENGTHS = [\n    "200um", "200um",\n]',
        1,
    )
    assert '\n    "200um"' in multiline
    ns_ml = {}
    exec(compile(panel.render_spec(multiline, st),
                 "rendered_multiline", "exec"), ns_ml)
    assert ns_ml["TARGET_FREQ_LO"] == orig["TARGET_FREQ_LO"]
    assert ns_ml["TARGET_FREQ_HI"] == orig["TARGET_FREQ_HI"]
    assert ns_ml["TARGET_FREQS"] == orig["TARGET_FREQS"]


def test_sweep_helpers():
    """扫参生成器和对比脚本的纯函数。"""
    from projects.qsim8 import sweep, sweep_compare

    assert sweep._um("160um") == 160
    assert sweep._um("0.16mm") == 160
    assert sweep._um("160") == 160
    assert sweep._um_str(160) == "160um"
    assert sweep._slug("bridge 3bit") == "bridge_3bit"

    assert sweep_compare._pass_text(7.2, 1600) == "OK"
    assert sweep_compare._pass_text(6.9, 1600) == "F"
    assert sweep_compare._pass_text(7.2, 1400) == "Q"
    assert sweep_compare._pass_text(None, 1600) == "—"
    assert abs(sweep_compare._delta(7.3, 7.2) - 0.1) < 1e-12


def test_build_initial_mesh_direct_write():
    """pyaedt 滑块 API 返回 True 但没写入时，build_hfss 要直接写 props。"""
    import importlib.util

    path = OUT / "build_hfss.py"
    mod_spec = importlib.util.spec_from_file_location("build_hfss_test", path)
    bh = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(bh)

    class MeshSettings:
        def __init__(self):
            self.props = {
                "GlobalSurfApproximation": {
                    "CurvedSurfaceApproxChoice": "UseSlider",
                    "SliderMeshSettings": 5},
                "GlobalCurvilinear": {"Apply": False},
                "MeshMethod": "Auto",
                "DynamicSurfaceResolution": False,
            }
            self.updated = False

        def update(self):
            self.updated = True

    class Mesh:
        def __init__(self):
            self.settings = MeshSettings()

        @property
        def initial_mesh_settings(self):
            return self.settings

        def assign_initial_mesh_from_slider(self, **kw):
            return True          # 模拟“返回成功但没写进去”

    class Hfss:
        def __init__(self):
            self.mesh = Mesh()

    h = Hfss()
    assert bh.setup_initial_mesh(h) is True
    p = h.mesh.settings.props
    assert p["GlobalSurfApproximation"]["SliderMeshSettings"] == 7
    assert p["GlobalCurvilinear"]["Apply"] is True
    assert p["MeshMethod"] == "Auto"
    assert h.mesh.settings.updated

    # Eigenmode 模式数默认 = 比特数
    assert bh._unit_count(
        {"objects": [{"name": f"trace_u{i}_res"} for i in range(3)]}) == 3
    assert bh._unit_count(
        {"objects": [], "meta": {"sweep": {"units": 4}}}) == 4

    # 类级 patch 必须走 MRO 找到 GeometryModeler，而不是 import Primitives
    class GeometryModeler:
        def _check_material(self, material, default_material, threshold=100000):
            raise RuntimeError("original must not be called")

        def _default_object_attributes(self, name=None, material=None, flags=""):
            raise RuntimeError("original must not be called")

    class Primitives3D(GeometryModeler):
        pass

    class Modeler3D(Primitives3D):
        pass

    modeler = Modeler3D()
    bh._patch_material_check(modeler)
    assert modeler._check_material("pec", "vacuum") == ("pec", False)
    attrs = modeler._default_object_attributes(name="t", material="vacuum")
    assert attrs[0] == "NAME:Attributes" and "t" in attrs


def test_spec_even_target_freqs():
    """目标频率按 UNITS 均分 7.0–7.4；10 比特时与 spec 现值一致。"""
    from projects.qsim8.lib.design_resonator import length_for

    assert spec.even_target_freqs(10) == spec.TARGET_FREQS
    f8 = spec.even_target_freqs(8)
    assert len(f8) == 8 and f8[0] == 7.0 and f8[-1] == 7.4
    assert spec.even_target_freqs(1) == [7.2]

    # 现有腔长就是按这些目标频率算出来的（误差只来自 6 位小数取整）
    for f, L in zip(spec.TARGET_FREQS, spec.RES_LENGTHS):
        got = round(length_for(f) * 1e3, 6)
        assert abs(got - spec._to_mm(L)) < 1e-5, (f, got, L)

    # UNITS 与目标列表长度不一致时，table() 不能越界，且按新数量均分
    old = spec.UNITS
    try:
        spec.UNITS = 8
        rows = spec.table()
    finally:
        spec.UNITS = old
    assert len(rows) == 8
    assert rows[0]["target_freq"] == 7.0
    assert rows[-1]["target_freq"] == 7.4


def test_array_anchor_unit():
    """选定基准比特 u0 后，u0 第一转弯 → 最近支节 = 4000 µm；另一端由此得到。"""
    from projects.qsim8.assemble import build_array

    d = build_array(
        3, unit_pitch="2.262742mm",
        res_lengths=["4.2mm", "4.1mm", "4.0mm"],
        coupling_lengths=["200um", "200um", "200um"],
        pf_opts=dict(spec.PF_OPTS, L_bus="9000um"),
        anchor_unit=0, anchor_gap="4000um")

    pf = d.components["pf"]
    lbus = float(d.parse_value(pf.options["L_bus"]))
    half = 0.5 * lbus

    def turn(i):
        r = d.components[f"u{i}_res"]
        return (float(d.parse_value(r.options["pos_x"]))
                + 0.5 * float(d.parse_value(r.options["coupling_length"])))

    t0, t2 = turn(0), turn(2)
    gap0 = (half - abs(t0)) * 1e3
    gap2 = (half - abs(t2)) * 1e3
    assert abs(gap0 - 4000.0) < 1e-3, f"u0 → 最近支节 {gap0:.3f} µm"
    assert gap2 > 0, f"u2 → 最近支节 {gap2:.3f} µm"
    # 两端间距之和 = L_bus - 两个第一转弯之间的距离
    assert abs(gap0 + gap2 - (lbus - (t2 - t0)) * 1e3) < 1e-3
    # 指定基准后，旧的 PF_LAST_TURN_GAP 不再决定右端
    assert abs(gap2 - spec._to_mm(spec.PF_LAST_TURN_GAP) * 1e3) > 1.0
    print(f"[anchor] u0 → {gap0:.1f} µm，u2 → {gap2:.1f} µm")


def test_ports_are_50ohm():
    """导出的两个端口必须是 50 Ω（Eigenmode 下再赋集总 RLC）。"""
    if not JSON.exists():
        print(f"[skip] {JSON.name} 不存在，先跑 export")
        return
    data = json.loads(JSON.read_text(encoding="utf-8"))
    assert len(data["ports"]) == 2
    for p in data["ports"]:
        assert float(p["z0_ohm"]) == 50.0


def test_panel_imports_without_tkinter():
    """没有 tkinter 时 out/panel.py 必须能导入，并走到文字菜单入口。"""
    import os
    import subprocess
    import sys

    panel_path = str(OUT / "panel.py")
    script = (
        "import builtins, importlib.util\n"
        "from pathlib import Path\n"
        "_real = builtins.__import__\n"
        "def _imp(name, *a, **k):\n"
        "    if name == 'tkinter' or name.startswith('tkinter.'):\n"
        "        raise ModuleNotFoundError('blocked tkinter')\n"
        "    return _real(name, *a, **k)\n"
        "builtins.__import__ = _imp\n"
        f"path = Path({panel_path!r})\n"
        "spec = importlib.util.spec_from_file_location('qsim8_panel_notk', path)\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "assert mod.HAVE_TK is False, 'HAVE_TK 应为 False'\n"
        "assert hasattr(mod, 'text_menu')\n"
        "assert not hasattr(mod, 'ScrollTable')\n"
        "print('NO_TK_IMPORT_OK')\n"
    )
    env = dict(os.environ)
    env.setdefault("MPLBACKEND", "Agg")
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env=env, capture_output=True, text=True,
    )
    assert proc.returncode == 0, (
        f"无 tkinter 导入失败\nstdout={proc.stdout}\nstderr={proc.stderr}")
    assert "NO_TK_IMPORT_OK" in proc.stdout


def test_build_hfss_helpers():
    """衬底厚度、收尾参数、失败退出码：不连 AEDT。"""
    import importlib.util

    path = OUT / "build_hfss.py"
    spec_mod = importlib.util.spec_from_file_location("qsim8_build_hfss", path)
    bh = importlib.util.module_from_spec(spec_mod)
    spec_mod.loader.exec_module(bh)
    data = {"chips": {"C_chip": {"substrate": {"dz_um": 500}},
                      "Q_chip": {"substrate": {"dz_um": 500}}}}
    assert bh.chip_thickness_um(data, "C_chip") == 500
    assert bh.chip_thickness_um(data, "Q_chip") == 500
    assert bh.chip_thickness_um({"chips": {}}, "C_chip") == 500
    assert bh.release_kwargs(False) == dict(
        close_projects=False, close_desktop=False)
    assert bh.release_kwargs(True) == dict(
        close_projects=True, close_desktop=True)
    assert bh.exit_code_for([]) == 0
    assert bh.exit_code_for(["[unite] FAILED"]) == 2


def test_purcell_filter_follows_placement():
    """非零位移时包围盒跟着 pos_x / pos_y 移动（不依赖装配碰巧放在原点）。"""
    from shapely.ops import unary_union

    design = DesignFlipChip({}, overwrite_enabled=True)
    common = dict(L1="2000um", L2="2000um", L_bus="4000um", L_ext="400um",
                  n_stubs="2")
    pf0 = PurcellFilter(design, "pf0", options=dict(
        common, pos_x="0um", pos_y="0um", orientation="0"))
    dx, dy = 200.0, -50.0
    pf1 = PurcellFilter(design, "pf1", options=dict(
        common, pos_x=f"{dx}um", pos_y=f"{dy}um", orientation="0"))
    design.rebuild()

    def bbox_um(comp):
        geoms = [row.geometry for _, row in comp.qgeometry_table("poly").iterrows()]
        b = unary_union(geoms).bounds
        return tuple(v * 1e3 for v in b)

    b0 = bbox_um(pf0)
    b1 = bbox_um(pf1)
    expect = (b0[0] + dx, b0[1] + dy, b0[2] + dx, b0[3] + dy)
    assert all(abs(a - b) < 1e-6 for a, b in zip(b1, expect)), (
        f"包围盒未随位移移动: origin={b0} moved={b1} expect={expect}")



if __name__ == "__main__":
    for fn in (test_cbit_neck_fillet_applied, test_etch_no_sliver,
               test_export_rings_valid, test_pf_bus_merged_and_corners,
               test_component_defaults_match_spec, test_panel_command_builder,
               test_render_spec_keeps_freq_plan_on_default_spec,
               test_panel_imports_without_tkinter, test_build_hfss_helpers,
               test_purcell_filter_follows_placement,
               test_sweep_helpers, test_build_initial_mesh_direct_write,
               test_spec_even_target_freqs, test_array_anchor_unit,
               test_ports_are_50ohm):
        fn()
        print(f"OK  {fn.__name__}")
    print("RESULT: PASS")
