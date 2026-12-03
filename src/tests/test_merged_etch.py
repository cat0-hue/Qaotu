# -*- coding: utf-8 -*-
"""P1：v1 merged_etches 精确合并负片（设计机，不连 AEDT）。

只并 local_contours 的 60 张轮廓负片（u10 = C 10 + Q 50），15 张
SegmentLoop 原生弧负片保持 raw：总负片 75 → 35。检查
``symdiff == 0``、20 个面 / 约 15,530 点、raw / 组回退、合同。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_merged_etch.py
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import io
import json
import math
import sys
import contextlib
from pathlib import Path

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from Qaotu.src.exporters import netlist as NL
from Qaotu.src.exporters.contribution import polygon_contribution, to_instance
from Qaotu.src.tests.arch_hooks import cached_export

QSIM8 = Path(__file__).resolve().parents[1]
BUILD_HFSS = QSIM8 / "out" / "build_hfss.py"
GOLDENS = QSIM8 / "out" / "_verify" / "perf" / "goldens" / "before"


def load_build_hfss():
    spec = importlib.util.spec_from_file_location("Qaotu_merged_bh", BUILD_HFSS)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("Qaotu_merged_bh", mod)
    spec.loader.exec_module(mod)
    return mod


BH = load_build_hfss()
_CACHE: dict[str, dict] = {}


def _netlist(name: str) -> dict:
    if name not in _CACHE:
        _CACHE[name] = cached_export(name)
    return _CACHE[name]


def _groups(data: dict) -> list[dict]:
    return data.get("merged_etches") or []


def _frame(inst):
    return (float(inst.get("orientation_deg", 0.0)),
            float(inst.get("pos_x_um", 0.0)), float(inst.get("pos_y_um", 0.0)))


def _raw_contour_groups(data: dict) -> dict[str, list[Polygon]]:
    """用渲染端 construct 的同一套卫生/变换，重建每组的 raw 轮廓多边形。"""
    hyg = data.get("hygiene") or {}
    owner = {}
    for g in _groups(data):
        for name in g.get("provenance") or []:
            owner[name] = g["group"]
    out: dict[str, list[Polygon]] = {}
    for inst in data.get("instances") or []:
        frame = _frame(inst)
        for row in inst.get("local_contours") or []:
            if not row.get("subtract"):
                continue
            lrs = row.get("local_rings") or []
            for k, lr in enumerate(lrs):
                if k == 0:
                    name = f"{row['row']}_{inst['name']}"
                else:
                    name = f"{row['row']}_{inst['name']}_{k}"
                group = owner.get(name)
                if group is None:
                    continue
                rings = BH.contour_rings({"row": row["row"], "local_rings": [lr]},
                                         hyg, inst["name"])[0]
                world = [BH.transform_points([tuple(p) for p in r], *frame) for r in rings]
                ext = list(world[0])
                if ext[0] == ext[-1]:
                    ext.pop()
                holes = []
                for h in world[1:]:
                    h = list(h)
                    if h[0] == h[-1]:
                        h.pop()
                    if len(h) >= 3:
                        holes.append(h)
                out.setdefault(group, []).append(Polygon(ext, holes))
    return out


def test_merged_etch_counts_and_totals():
    """u10：11 组 / 20 面 / 60 轮廓 / 15 segment raw → 总负片 35。"""
    data = _netlist("u10")
    groups = _groups(data)
    ok = [g for g in groups if g["status"] == "ok"]
    assert len(groups) == 11, f"u10 组数 {len(groups)} != 11"
    assert len(ok) == 11, f"u10 ok 组 {len(ok)} != 11"
    assert sum(len(g["merged_surfaces"]) for g in ok) == 20
    assert sum(1 for g in groups if g["group"] == "etch_C_chip"
               and len(g["merged_surfaces"]) == 10) == 1
    q = [g for g in groups if g["group"].startswith("etch_Q_chip_")]
    assert len(q) == 10 and all(len(g["merged_surfaces"]) == 1 for g in q)
    assert sum(len(g["provenance"]) for g in groups) == 60
    assert sum(g["raw_n"] for g in groups) == 60
    assert sum(g["raw_points"] for g in groups) == 44030
    assert sum(g["merged_points"] for g in groups) == 12050
    counts = BH.negative_sheet_counts(data)
    assert counts["merged"] == 20 and counts["raw"] == 15 and counts["total"] == 35, counts
    assert counts["failures"] == [], counts["failures"]


def test_merged_etch_counts_sample_and_swapped():
    """sample / swapped 跟随同一导出：轮廓全部合并且 segment 负片不动。"""
    expect = {
        "sample": {"groups": 2, "surfaces": 2, "contour": 6, "raw": 4, "total": 6,
                   "merged_points": 1205},
        "swapped": {"groups": 11, "surfaces": 20, "contour": 60, "raw": 13,
                    "total": 33, "merged_points": 12050},
    }
    for name, exp in expect.items():
        data = _netlist(name)
        groups = _groups(data)
        counts = BH.negative_sheet_counts(data)
        assert len(groups) == exp["groups"], (name, len(groups))
        assert sum(len(g["merged_surfaces"]) for g in groups) == exp["surfaces"], name
        assert sum(len(g["provenance"]) for g in groups) == exp["contour"], name
        assert sum(len(g["raw_parts"]) for g in groups) == exp["raw"], name
        assert counts["merged"] == exp["surfaces"] and counts["raw"] == exp["raw"], (name, counts)
        assert counts["total"] == exp["total"], (name, counts)
        assert sum(g["merged_points"] for g in groups) == exp["merged_points"], name


def test_merged_etch_symdiff_is_zero():
    """每组的 merged 面与渲染端同一卫生环的 union 严格相等。"""
    for name in ("u10", "sample", "swapped"):
        data = _netlist(name)
        raw = _raw_contour_groups(data)
        for g in _groups(data):
            if g["status"] != "ok":
                assert g["merged_surfaces"] == []
                continue
            assert g["group"] in raw, f"{name}:{g['group']} 没有 raw 轮廓"
            merged = [Polygon(s["exterior"], s["holes"]) for s in g["merged_surfaces"]]
            raw_union = unary_union(raw[g["group"]])
            merged_union = unary_union(merged)
            sym = raw_union.symmetric_difference(merged_union)
            assert sym.area == 0.0, f"{name}:{g['group']} symdiff={sym.area}"
            # 面的面积由同一组环重算；只允许浮点重算噪声。
            assert abs(raw_union.area - merged_union.area) < 1e-6, (
                f"{name}:{g['group']} area {raw_union.area} vs {merged_union.area}")


def test_merged_etch_raw_fallback_identical_to_today():
    """--raw-etch / 缺块：不消费任何合并面，负片张数与 construct_sheets 一致。"""
    data = _netlist("u10")
    sheets = BH.construct_sheets(data)
    raw_names = sorted(s["name"] for s in sheets if s["subtract"])
    use, merged, drop, failures = BH.merged_etch_plan(data, raw_etch=True)
    assert use is False and merged == [] and drop == set() and failures == []
    counts = BH.negative_sheet_counts(data, raw_etch=True)
    assert counts == {"merged": 0, "raw": 75, "total": 75, "failures": []}, counts

    no_block = copy.deepcopy(data)
    no_block.pop("merged_etches", None)
    use2, merged2, drop2, _ = BH.merged_etch_plan(no_block)
    assert (use2, merged2, drop2) == (False, [], set())
    assert BH.negative_sheet_counts(no_block)["total"] == 75

    # 有 P0 黄金时，直接对照变更前的 sheet 名单。
    golden = GOLDENS / "u10.json"
    if golden.exists():
        before = json.loads(golden.read_text(encoding="utf-8"))
        assert sorted(before["object_names"]["etch"]) == raw_names


def test_merged_etch_group_fallback_injection():
    """单组 status=fallback：该组走 raw，其他组仍合并，failure 可见。"""
    data = copy.deepcopy(_netlist("u10"))
    groups = _groups(data)
    victim = next(g for g in groups if g["group"] == "etch_Q_chip_u3")
    victim["status"] = "fallback"
    victim["merged_surfaces"] = []
    victim_prov = set(victim["provenance"])
    assert victim_prov

    use, merged, drop, failures = BH.merged_etch_plan(data)
    assert use is True
    assert victim_prov.isdisjoint(drop), "fallback 组的 raw 轮廓不得被丢弃"
    assert any("etch_Q_chip_u3" in f for f in failures), failures
    counts = BH.negative_sheet_counts(data)
    # 10 C 面 + 9 个 ok Q 面 = 19；raw = 15 segment + 5 fallback 轮廓 = 20。
    assert counts["merged"] == 19, counts
    assert counts["raw"] == 20, counts
    assert counts["total"] == 39, counts

    summary = BH.render_netlist(data, cfg={
        "cbit_etch_primitives": False, "cbit_pad_primitives": False})
    assert summary["live"] is False
    assert any("etch_Q_chip_u3" in f for f in summary["failures"])
    assert summary["n_merged_etch"] == 19


def test_merged_etch_union_failure_falls_back():
    """导出端 union 抛错：该组 status=fallback、merged_surfaces 为空。"""
    data = _netlist("u10")
    instances = copy.deepcopy(data["instances"])
    hygiene = data["hygiene"]
    real = NL.unary_union
    calls = {"n": 0}

    def boom(geoms):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("injected union failure")
        return real(geoms)

    NL.unary_union = boom
    try:
        groups = NL.merge_etches(instances, hygiene)
    finally:
        NL.unary_union = real
    fallback = [g for g in groups if g["status"] == "fallback"]
    assert len(fallback) == 1, [(g["group"], g["status"]) for g in groups]
    assert fallback[0]["merged_surfaces"] == []
    assert fallback[0]["provenance"], "回退组仍须列出原始轮廓"
    assert fallback[0]["raw_n"] == (10 if fallback[0]["group"] == "etch_C_chip" else 5)


def test_merged_etch_contract_rejects_broken_group():
    """合同：ok 组必须有面有 provenance；掉一个就失败。"""
    data = copy.deepcopy(_netlist("sample"))
    assert NL.check_netlist_contract(data) == []
    data["merged_etches"][0]["merged_surfaces"] = []
    errs = NL.check_netlist_contract(data)
    assert any("merged_surfaces" in e for e in errs), errs


def test_merged_etch_absent_when_disabled():
    """merge_etches=False：v1 网表不带附加块，读端仍走原始路径。"""
    from Qaotu.src.exporters.export_ir import export_sample_netlist
    data = export_sample_netlist(write=False, merge_etches=False)
    assert "merged_etches" not in data
    assert NL.check_netlist_contract(data) == []
    use, merged, drop, _ = BH.merged_etch_plan(data)
    assert (use, merged, drop) == (False, [], set())


def test_merged_surfaces_arc_fit_within_gates():
    """合并面写出的弧段必须过同一套门禁；没写弧的环保留点列。"""
    checked = 0
    for name in ("u10", "sample", "swapped"):
        data = _netlist(name)
        for g in _groups(data):
            if g["status"] != "ok":
                continue
            for surf in g["merged_surfaces"]:
                entries = [(surf["exterior"], surf.get("arc_segments"))]
                hole_arcs = surf.get("hole_arc_segments") or []
                for hi, hole in enumerate(surf.get("holes") or []):
                    entries.append((hole, hole_arcs[hi] if hi < len(hole_arcs) else None))
                for pts, segs in entries:
                    if not segs:
                        continue
                    checked += 1
                    body = NL._ring_body(pts)
                    assert len(segs) * NL.ARC_MIN_REDUCTION <= len(body), (
                        f"{name}:{g['group']} 段数未减半")
                    orig = Polygon([tuple(map(float, p)) for p in pts])
                    recon = Polygon(NL._segments_to_points(segs))
                    assert orig.is_valid and recon.is_valid, (name, g["group"])
                    area = abs(recon.area - orig.area) / orig.area
                    sym = orig.symmetric_difference(recon).area / orig.area
                    haus = orig.hausdorff_distance(recon)
                    dev = max(recon.exterior.distance(Point(tuple(map(float, p))))
                              for p in pts)
                    assert area <= NL.ARC_GATE_AREA_REL and sym <= NL.ARC_GATE_AREA_REL, (
                        f"{name}:{g['group']} area={area} sym={sym}")
                    assert haus <= NL.ARC_GATE_HAUS_UM, (name, g["group"], haus)
                    assert dev <= NL.ARC_GATE_DEV_UM, (name, g["group"], dev)
    assert checked, "合并负片没有写出任何弧段"


def test_merged_etch_plan_attaches_surface_arcs():
    """渲染端 merged_etch_plan 把合并面弧段挂到 rings；无弧仍给点列。"""
    data = _netlist("u10")
    use, sheets, _drop, failures = BH.merged_etch_plan(data)
    assert use and not failures, failures
    expected = sum(1 for g in _groups(data) for s in g["merged_surfaces"]
                   if s.get("arc_segments"))
    got = sum(1 for s in sheets for r in s["rings"]
              if isinstance(r, dict) and r.get("arc_segments"))
    assert expected and got == expected, (expected, got)
    for s in sheets:
        for r in s["rings"]:
            if isinstance(r, dict):
                assert r.get("points"), "带弧 ring 缺回退点列"


def _strip_arc_hints(instances):
    """去掉渲染提示 arc_segments / hole_arc_segments、``sheets`` 配方与
    ``etch_group`` 声明，只留物理语义字段。

    弧段由同一份 exterior/holes 点列拟合而来；``sheets`` 由同一份段/参数
    经 ``toolbox_metal.cpw`` 算出的图元配方；``etch_group`` 只决定负片合并
    粒度。三者都是导出端的渲染优化，不改任何点、段、连接、倒角或桥；
    语义哈希比较时剔除。
    """
    out = copy.deepcopy(instances or [])
    for inst in out:
        inst.pop("sheets", None)
        inst.pop("etch_group", None)
        for row in inst.get("local_contours") or []:
            for lr in row.get("local_rings") or []:
                if isinstance(lr, dict):
                    lr.pop("arc_segments", None)
                    lr.pop("hole_arc_segments", None)
    return out


def test_semantic_goldens_unchanged_if_present():
    """P0 黄金存在时：除 merged_etches 与弧提示外的语义哈希必须不变。"""
    if not GOLDENS.exists():
        return
    for name in ("u10", "sample", "swapped"):
        golden = GOLDENS / f"{name}.json"
        if not golden.exists():
            continue
        before = json.loads(golden.read_text(encoding="utf-8"))
        after = _netlist(name)
        keep = {k: after.get(k) for k in (
            "format", "version", "meta", "units", "variables", "instances",
            "segments", "connections", "splice", "bridges", "ports", "chips",
            "hygiene", "derived")}
        keep["instances"] = _strip_arc_hints(keep["instances"])
        h = hashlib.sha256(json.dumps(keep, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":"), default=str)
                           .encode("utf-8")).hexdigest()
        assert h == before["hashes"]["semantic_sha256"], (
            f"{name} 语义哈希变了；除 merged_etches 与弧提示外的网表内容不应变化")


def _hygiene() -> dict:
    return {"threshold_um": NL.spec.HYGIENE_COLLAPSE_UM,
            "keep_min_edge_um": NL.spec.HYGIENE_KEEP_EDGE_UM}


def _drop_zero_area_rows(comp) -> None:
    """删上游组件 make() 留下的零面积退化行（与 build_upstream_swap 同规则）。"""
    table = comp.design.qgeometry.tables["poly"]
    mask = table["component"] == comp.id
    drop = [idx for idx in table.index[mask]
            if not float(table.at[idx, "geometry"].area)]
    if drop:
        table.drop(drop, inplace=True)


def _upstream_instances() -> list[dict]:
    """导入组件的两个实例：ReadoutResFC（C 片）+ TransmonCross（Q 片）。"""
    from qiskit_metal.designs import DesignFlipChip
    from qiskit_metal.qlibrary.qubits.transmon_cross import TransmonCross
    from qiskit_metal.qlibrary.resonators.readoutres_fc import ReadoutResFC

    design = DesignFlipChip({}, overwrite_enabled=True)
    res = ReadoutResFC(design, "u0_res_up", options=dict(
        chip="C_chip", pos_x="0mm", pos_y="0mm", orientation="0"))
    qubit = TransmonCross(design, "u0_qubit_up", options=dict(
        chip="Q_chip", pos_x="0mm", pos_y="0mm", orientation="0"))
    _drop_zero_area_rows(res)
    _drop_zero_area_rows(qubit)
    return [
        to_instance(polygon_contribution(
            design, res, res.name, "readout_res_fc", False, unit=0)),
        to_instance(polygon_contribution(
            design, qubit, qubit.name, "transmon_cross", False, unit=0)),
    ]


def test_upstream_merged_surface_uses_free_fit():
    """导入组件所在合并组走 free：103 段（16 弧）过自由门禁，不被 ≤8 挡。"""
    groups = NL.merge_etches(_upstream_instances(), _hygiene())
    c = next(g for g in groups if g["group"] == "etch_C_chip")
    assert c["status"] == "ok" and len(c["merged_surfaces"]) == 1, c["error"]
    surf = c["merged_surfaces"][0]
    segs = surf.get("arc_segments")
    assert segs, "上游 C 片合并面没有写出弧段"
    assert any(s["kind"] == "arc" for s in segs), "合并面没有原生圆弧"
    body = NL._ring_body(surf["exterior"])
    assert len(segs) >= 2 and len(segs) * 2 <= len(body), (len(segs), len(body))
    assert len(segs) > NL.MERGED_ARC_MAX_SEGMENTS, "仍受 shared 段数上限约束"
    orig = Polygon([tuple(map(float, p)) for p in surf["exterior"]])
    recon = Polygon(NL._segments_to_points(segs))
    assert orig.is_valid and recon.is_valid
    area = abs(recon.area - orig.area) / orig.area
    sym = orig.symmetric_difference(recon).area / orig.area
    haus = orig.hausdorff_distance(recon)
    assert area <= NL.ARC_GATE_AREA_REL, area
    assert sym <= NL.ARC_GATE_SYM_REL_FREE, sym
    assert haus <= NL.ARC_GATE_HAUS_UM, haus
    q = next(g for g in groups if g["group"] == "etch_Q_chip_u0")
    assert q["status"] == "ok" and q["merged_surfaces"]
    qsurf = q["merged_surfaces"][0]
    assert len(NL._ring_body(qsurf["exterior"])) == 12
    assert "arc_segments" not in qsurf, "直角十字没有可减半的拟合"


def test_free_merged_surface_falls_back_on_coedge():
    """free 合并面若与段式负片共边，退回 shared（不写弧）。"""
    instances = _upstream_instances()
    groups = NL.merge_etches(copy.deepcopy(instances), _hygiene())
    surf = next(g for g in groups if g["group"] == "etch_C_chip")["merged_surfaces"][0]
    body = NL._ring_body(surf["exterior"])
    p0, p1 = max(
        ((a, b) for a, b in zip(body, body[1:] + body[:1])),
        key=lambda e: (e[1][0] - e[0][0]) ** 2 + (e[1][1] - e[0][1]) ** 2)
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    n = math.hypot(dx, dy)
    nx, ny = -dy / n, dx / n
    q0 = [p0[0] + nx, p0[1] + ny]
    q1 = [p1[0] + nx, p1[1] + ny]

    def line(a, b):
        return {"type": "line", "p0": [float(a[0]), float(a[1])],
                "p1": [float(b[0]), float(b[1])]}

    instances[0]["sheets"] = [{
        "name": "fake_gap", "subtract": True,
        "segments": [line(p0, p1), line(p1, q1), line(q1, q0), line(q0, p0)],
    }]
    groups = NL.merge_etches(instances, _hygiene())
    c = next(g for g in groups if g["group"] == "etch_C_chip")
    assert c["status"] == "ok", c["error"]
    assert "arc_segments" not in c["merged_surfaces"][0], (
        "共边合并面仍写了 free 弧段")


def _circle_ring(cx: float, cy: float, r: float, n: int = 1024):
    """正 n 边形点列（闭合），顶点都在半径 r 的圆上。"""
    pts = [[cx + r * math.cos(2 * math.pi * i / n),
            cy + r * math.sin(2 * math.pi * i / n)] for i in range(n)]
    pts.append(list(pts[0]))
    return pts


def _rounded_square_ring(cx: float, cy: float, half: float = 150.0,
                         radius: float = 40.0):
    """圆角方外环，用来验证“顶点接近圆但边不是圆”的回退。"""
    geom = Polygon([(cx - half, cy - half), (cx + half, cy - half),
                    (cx + half, cy + half), (cx - half, cy + half)])
    geom = geom.buffer(-radius, join_style=1, quad_segs=64) \
               .buffer(radius, join_style=1, quad_segs=64)
    return [list(p) for p in geom.exterior.coords]


def _ellipse_ring(cx: float, cy: float, rx: float = 176.0, ry: float = 180.0,
                  n: int = 1024):
    pts = [[cx + rx * math.cos(2 * math.pi * i / n),
            cy + ry * math.sin(2 * math.pi * i / n)] for i in range(n)]
    pts.append(list(pts[0]))
    return pts


def _synthetic_group(exterior, holes=None, arcs=None):
    """在 sample 网表的 chips 上挂一个合成合并组。"""
    data = copy.deepcopy(_netlist("sample"))
    chip = next(iter(data["chips"]))
    surf = {"exterior": exterior, "holes": holes or []}
    if arcs is not None:
        surf["arc_segments"] = arcs
    data["merged_etches"] = [{
        "group": "etch_T_chip", "chip": chip, "z_um": 0.0,
        "status": "ok", "provenance": ["fake_prov"],
        "merged_surfaces": [surf],
    }]
    return data


def test_q_merged_surfaces_are_circles():
    """u10 的 10 个 Q 合并面识别为整圆；C 面与尺寸不变。"""
    data = _netlist("u10")
    use, sheets, _drop, failures = BH.merged_etch_plan(data)
    assert use and not failures, failures
    qz = {g["group"]: float(g["z_um"]) for g in _groups(data)
          if g["group"].startswith("etch_Q_chip_")}
    circles = [s for s in sheets if s.get("circle")]
    assert len(circles) == 10, [s["name"] for s in circles]
    assert {s["name"] for s in circles} == {f"etch_Q_chip_u{i}" for i in range(10)}
    for s in circles:
        fit = s["circle"]
        assert abs(fit["radius"] - 176.0) < 1e-6, (s["name"], fit["radius"])
        assert fit["points"] == 1024
        assert fit["fit_max_dev_um"] <= BH.CIRCLE_FIT_TOL_UM
        assert fit["edge_sagitta_um"] <= BH.CIRCLE_FIT_TOL_UM
        assert abs(fit["area_rel"]) <= 1e-5, (s["name"], fit["area_rel"])
        assert s["subtract"] is True and s["z_um"] == qz[s["name"]]
        assert s["etch_group"] == s["name"]
    # 有弧且弧在圆上：Q 面仍走圆，而不是因为带弧被排除。
    q0 = next(s for s in sheets if s["name"] == "etch_Q_chip_u0")
    assert any(isinstance(r, dict) and r.get("arc_segments")
               for r in q0["rings"]), "Q 面应仍带导出端弧段"
    assert sum(1 for s in sheets if s["name"].startswith("etch_C_chip")
               and s.get("circle")) == 0


def test_circle_fit_rejects_ellipse_rounded_square_and_hole():
    """椭圆 / 圆角方 / 带孔 / 弧偏离：都不得走 CreateCircle。"""
    c = (-1000.0, -200.0)
    ellipse = _ellipse_ring(*c)
    assert BH.circle_ring_fit(ellipse) is None
    rounded = _rounded_square_ring(*c)
    assert BH.circle_ring_fit(rounded) is None
    # 圆环（顶点全在圆上）但边是长弦：矢高门禁挡住粗多边形。
    coarse = _circle_ring(*c, 176.0, n=24)
    assert BH.circle_ring_fit(coarse) is None
    ring = _circle_ring(*c, 176.0)
    assert BH.circle_ring_fit(ring) is not None

    # 带孔：即使外环是整圆也不换，孔的语义保持不变。
    use, sheets, _drop, failures = BH.merged_etch_plan(
        _synthetic_group(ring, holes=[_circle_ring(c[0], c[1], 50.0)]))
    assert use and not failures, failures
    assert sheets[0]["circle"] is None

    # 弧段半径与拟合圆不符：回退。
    bad_arcs = [{"kind": "arc", "r": 200.0, "c": [c[0], c[1]],
                 "a0": 0.0, "a1": 1.0, "ccw": True,
                 "p0": [c[0] + 200.0, c[1]], "p1": [c[0] + 200.0 * math.cos(1.0),
                                                  c[1] + 200.0 * math.sin(1.0)]}]
    use, sheets, _drop, failures = BH.merged_etch_plan(
        _synthetic_group(ring, arcs=bad_arcs))
    assert sheets[0]["circle"] is None


def test_render_plan_exposes_circle_ops():
    """dry-run 计划能看出 10 个圆面，参数与网表面一致。"""
    data = _netlist("u10")
    plan = BH.render_plan(data)
    me = plan["merged_etch"]
    assert me["mode"] == "prefer_merged"
    assert me["circles"] == 10
    assert len(me["circle_sheets"]) == 10
    names = {c["name"] for c in me["circle_sheets"]}
    assert names == {f"etch_Q_chip_u{i}" for i in range(10)}
    for c in me["circle_sheets"]:
        assert abs(c["radius_um"] - 176.0) < 1e-6
        assert c["fit_max_dev_um"] <= BH.CIRCLE_FIT_TOL_UM
    # --raw-etch 计划不消费合并面，也就没有圆。
    assert BH.render_plan(data, cfg={"raw_etch": True})["merged_etch"]["circles"] == 0


def test_default_subtract_inputs_unchanged_by_circle():
    """关掉圆识别后，sheet 名单/环/z/subtract/etch_group 与开启时完全一致。"""
    data = _netlist("u10")
    _use, with_circle, _d1, _f1 = BH.merged_etch_plan(data)
    real = BH.circle_ring_fit
    BH.circle_ring_fit = lambda *a, **k: None
    try:
        _use, without, _d2, _f2 = BH.merged_etch_plan(data)
    finally:
        BH.circle_ring_fit = real
    assert len(with_circle) == len(without) == 20

    def shape(s):
        return (s["name"], s["chip"], s["z_um"], s["subtract"],
                s["etch_group"], s["rings"])

    assert [shape(s) for s in with_circle] == [shape(s) for s in without]
    assert sum(1 for s in with_circle if s.get("circle")) == 10
    assert not any(s.get("circle") for s in without)


class _CircleEditor:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def CreateCircle(self, params, attrs):
        if self.fail:
            raise RuntimeError("injected gRPC CreateCircle failure")
        self.calls.append((params, attrs))
        name = attrs[attrs.index("Name:=") + 1]
        return name


class _CircleModeler:
    def __init__(self, fail=False):
        self.oeditor = _CircleEditor(fail)
        self.polyline_calls = []
        self.deleted = []

    def create_polyline(self, pts, close_surface=False, cover_surface=False,
                        name=None):
        self.polyline_calls.append({"pts": pts, "name": name})
        return name

    def delete(self, names):
        self.deleted.extend(names if isinstance(names, list) else [names])


def test_add_sheet_uses_raw_create_circle():
    """整圆走 raw oeditor.CreateCircle，参数与目录/半径/z 一致，不建折线。"""
    ring = _circle_ring(123.0, -45.0, 176.0)
    fit = BH.circle_ring_fit(ring)
    assert fit is not None
    modeler = _CircleModeler()
    made = BH.add_sheet(modeler, "etch_Q_chip_u0", [ring], 7.5, circle=fit)
    assert made == "etch_Q_chip_u0"
    assert not modeler.polyline_calls
    assert len(modeler.oeditor.calls) == 1
    params, attrs = modeler.oeditor.calls[0]
    assert params[0] == "NAME:CircleParameters"
    vals = {params[i]: params[i + 1] for i in range(1, len(params), 2)}
    assert vals["XCenter:="] == f"{fit['center'][0]:.12g}um"
    assert vals["YCenter:="] == f"{fit['center'][1]:.12g}um"
    assert vals["ZCenter:="] == "7.5um"
    assert vals["Radius:="] == f"{fit['radius']:.12g}um"
    assert vals["WhichAxis:="] == "Z"
    assert all(str(vals[k]).endswith("um")
               for k in ("XCenter:=", "YCenter:=", "ZCenter:=", "Radius:="))
    assert attrs[attrs.index("Name:=") + 1] == "etch_Q_chip_u0"


def test_add_sheet_falls_back_when_create_circle_fails():
    """CreateCircle 抛错：打印原因，回退现有折线，名字不变。"""
    ring = _circle_ring(0.0, 0.0, 176.0)
    fit = BH.circle_ring_fit(ring)
    modeler = _CircleModeler(fail=True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        made = BH.add_sheet(modeler, "etch_Q_chip_u1", [ring], 0.0, circle=fit)
    assert made == "etch_Q_chip_u1"
    assert len(modeler.polyline_calls) == 1
    assert "回退" in buf.getvalue()


def test_add_sheet_non_circle_uses_polyline():
    """非整圆（圆角方）没有 circle 标记，仍走折线；CreateCircle 不调用。"""
    ring = _rounded_square_ring(0.0, 0.0)
    assert BH.circle_ring_fit(ring) is None
    modeler = _CircleModeler()
    made = BH.add_sheet(modeler, "etch_T_chip", [ring], 0.0)
    assert made == "etch_T_chip"
    assert len(modeler.polyline_calls) == 1
    assert not modeler.oeditor.calls


if __name__ == "__main__":
    from Qaotu.src.tests.arch_hooks import run_as_script
    run_as_script(globals())
