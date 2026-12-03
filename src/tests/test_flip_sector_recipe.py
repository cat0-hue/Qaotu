# -*- coding: utf-8 -*-
"""Flip Q 层金属原生图元配方的离线验收（不连 AEDT）。

覆盖：

* 配方形态：``Q_pad`` = circle + 两片 pie arc + 45° 引线 polyline，
  ``C1_x`` = 一片 annulus arc；扇形线优先约定与渲染端 ``_native_arc_points``
  逐点一致；
* 几何：图元并集 + 1.5 µm 后倒角 与现有 ``local_contours`` 轮廓比
  Hausdorff ≤ 0.05 µm、面积等效边界偏差 ≤ 0.05 µm；
* 后倒角点正好落在图元并集的顶点上（HFSS 选点容差 0.5 µm）；
* 镜像：默认 keep_frame 换成等价 frame 表示后，图元 arc 走
  ``start_deg -> 180-start``、``sweep_deg -> -sweep``；镜像前后世界几何
  一致，两次镜像回到原值；
* 默认导出：三份交付网表哈希与 571 座桥不变，网表没有 ``metal_primitives``；
* 渲染端：``construct_sheets`` 生成图元面，假 AEDT 下 unite/后倒角/复制
  路径可跑，unite 后只留 ``Q_pad_u0_unit`` 等面名。

用法（Qaotu 工作树根目录）::

    PYTHONPATH='..;../..' python src/tests/test_flip_sector_recipe.py
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from Qaotu.src import spec
from Qaotu.src.designs.assemble import _world_bbox_x_um, build_array
from Qaotu.src.exporters.netlist import export_netlist
from Qaotu.src.qlibrary.flip_q import _round_corners
from Qaotu.src.tests import test_native_live_build as LIVE
from Qaotu.src.tests.arch_hooks import load_build_hfss, run_as_script
from Qaotu.src.toolbox_metal import cpw
from Qaotu.src.toolbox_metal import flip_sector_recipe as FS
from Qaotu.src.toolbox_metal import frame_transform as FT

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

_DESIGNS: dict = {}
_EXPORTS: dict = {}


def _design(mirror: bool, units: int = 1):
    key = (mirror, units)
    if key not in _DESIGNS:
        _DESIGNS[key] = build_array(
            units, mirror=mirror,
            res_lengths=[spec.RES_LENGTHS[i] for i in range(units)],
            coupling_lengths=[spec.COUPLING_LENGTHS[i] for i in range(units)])
    return _DESIGNS[key]


def _export(mirror: bool, flip: bool, units: int = 1) -> dict:
    key = (mirror, flip, units)
    if key not in _EXPORTS:
        _EXPORTS[key] = export_netlist(
            _design(mirror, units), bridges=False, flip_primitives=flip,
            use_cache=False)
    return _EXPORTS[key]


def _unit(nl: dict, name: str = "u0_unit") -> dict:
    return next(i for i in nl["instances"] if i["name"] == name)


# ---------------------------------------------------------------- 图元几何
def primitive_polygon(prim: dict, sagitta_um: float = 1e-5,
                      circle_quad_segs: int = 2048) -> Polygon:
    """把图元离散成闭合面；圆弧用极小弦高，近似 AEDT 的真弧。"""
    typ = prim["type"]
    if typ == "circle":
        return Point(float(prim["center"][0]),
                     float(prim["center"][1])).buffer(
                         float(prim["r"]), quad_segs=circle_quad_segs)
    if typ == "polyline":
        return Polygon([(float(x), float(y)) for x, y in prim["points"]])
    if typ != "arc":
        raise AssertionError(f"测试不处理图元类型 {typ!r}")
    cx, cy = float(prim["center"][0]), float(prim["center"][1])
    r_in, r_out = float(prim["inner"]), float(prim["outer"])
    a0 = math.radians(float(prim["start_deg"]))
    sweep = math.radians(float(prim["sweep_deg"]))

    def nseg(radius):
        step = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - sagitta_um / radius)))
        return max(2, int(math.ceil(abs(sweep) / step)))

    n = nseg(r_out)
    angs = [a0 + sweep * k / n for k in range(n + 1)]
    outer = [(cx + r_out * math.cos(a), cy + r_out * math.sin(a)) for a in angs]
    if abs(r_in) < 5e-13:
        return Polygon([(cx, cy)] + outer)
    m = nseg(r_in)
    angs_in = [a0 + sweep * k / m for k in range(m + 1)]
    inner = [(cx + r_in * math.cos(a), cy + r_in * math.sin(a))
             for a in reversed(angs_in)]
    return Polygon(outer + inner)


def face_polygon(face: dict) -> Polygon:
    """图元并集 → 后倒角后的局部面（与渲染端 unite + fillet 对应）。"""
    raw = unary_union([primitive_polygon(p) for p in face["primitives"]])
    return _round_corners(raw, float(face["fillet_radius_um"]))


def sharp_polygon(face: dict) -> Polygon:
    return unary_union([primitive_polygon(p) for p in face["primitives"]])


def _seg_type(segs):
    return [dict(s, type=s["kind"]) for s in segs]


def contour_polygon(row: dict) -> Polygon:
    lr = row["local_rings"][0]
    if lr.get("arc_segments"):
        return Polygon(cpw.segments_to_ring(_seg_type(lr["arc_segments"]),
                                            sagitta_um=1e-6))
    return Polygon(lr["exterior"])


def _world(poly: Polygon, inst: dict) -> Polygon:
    ang = float(inst["orientation_deg"])
    ox, oy = float(inst["pos_x_um"]), float(inst["pos_y_um"])
    th = math.radians(ang)
    c, s = math.cos(th), math.sin(th)
    return Polygon([(ox + x * c - y * s, oy + x * s + y * c)
                    for x, y in poly.exterior.coords])


def _face_delta(face: dict, ref: Polygon) -> dict:
    poly = face_polygon(face)
    return {
        "row": face["row"],
        "hausdorff_um": poly.hausdorff_distance(ref),
        "area_delta_um2": poly.area - ref.area,
        "area_boundary_um": abs(poly.area - ref.area) / max(ref.length, 1e-9),
        "sharp_hausdorff_um": sharp_polygon(face).hausdorff_distance(ref),
    }


# ---------------------------------------------------------------- 配方
def test_recipe_structure_and_arc_convention():
    faces = FS.flip_faces(66.0, 12.5, 4.0, 9.0, 62.0, 39.0, 10.0, 24.0)
    assert [f["row"] for f in faces] == ["Q_pad", "C1_2", "C1_3", "C1_4"]
    q = faces[0]
    assert [p["type"] for p in q["primitives"]] == [
        "circle", "arc", "arc", "polyline"], q["primitives"]
    assert q["primitives"][0]["r"] == "66"
    assert len(q["fillet_points"]) == 12
    assert all(len(f["primitives"]) == 1 for f in faces[1:])
    assert all(len(f["fillet_points"]) == 4 for f in faces[1:])
    assert all(f["fillet_radius_um"] == FS.DEFAULT_FILLET_UM for f in faces)

    pies = [p for p in q["primitives"] if p["type"] == "arc"]
    assert [(float(p["start_deg"]), float(p["sweep_deg"])) for p in pies] == [
        (32.5, 25.0), (212.5, 25.0)]
    assert [float(p["inner"]) for p in pies] == [0.0, 0.0]
    assert [float(p["outer"]) for p in pies] == [127.0, 127.0]

    lead = next(p for p in q["primitives"] if p["type"] == "polyline")
    assert lead["closed"] is True and len(lead["points"]) == 4
    far = max(lead["points"], key=lambda p: p[0] + p[1])
    assert abs(math.hypot(*far) - math.hypot(156.0, 2.0)) < 1e-9

    ann = faces[1]["primitives"][0]
    assert (float(ann["inner"]), float(ann["outer"])) == (75.0, 137.0)
    assert (float(ann["start_deg"]), float(ann["sweep_deg"])) == (66.0, 48.0)

    bh = load_build_hfss()
    for face in faces:
        for prim in face["primitives"]:
            if prim["type"] != "arc":
                continue
            pts, kinds = FS.primitive_arc_points(prim)
            rpts, rkinds = bh._native_arc_points(prim)
            assert kinds == rkinds, (prim, kinds, rkinds)
            assert len(pts) == len(rpts)
            if abs(float(prim["inner"])) < 5e-13:
                assert kinds == ["Line", "Arc"] and len(pts) == 4
            else:
                assert kinds == ["Line", "Arc", "Line", "Arc"] and len(pts) == 7
            for a, b in zip(pts, rpts):
                assert abs(a[0] - bh.native_eval(b[0], {})) < 1e-9
                assert abs(a[1] - bh.native_eval(b[1], {})) < 1e-9


def test_geometry_matches_current_contours():
    nl_def = _export(False, False)
    nl_prim = _export(False, True)
    ref_inst = _unit(nl_def)
    prim_inst = _unit(nl_prim)
    metrics = []
    for face in prim_inst["metal_primitives"]:
        ref = contour_polygon(next(r for r in ref_inst["local_contours"]
                                   if r["row"] == face["row"]))
        metrics.append(_face_delta(face, ref))
    print("Flip 图元面验收：", json.dumps(metrics, ensure_ascii=False))
    for m in metrics:
        assert m["hausdorff_um"] <= FS.MAX_DEVIATION_UM, m
        assert m["area_boundary_um"] <= FS.MAX_DEVIATION_UM, m
        # 尖角版（不后倒角）必须显著超线，证明 1.5 µm 后倒角不是可选项。
        assert m["sharp_hausdorff_um"] > FS.MAX_DEVIATION_UM, m


def test_fillet_points_are_union_vertices():
    for face in _unit(_export(False, True))["metal_primitives"]:
        raw = sharp_polygon(face)
        coords = list(raw.exterior.coords)
        for p in face["fillet_points"]:
            assert min(math.dist(p, c) for c in coords) <= 1e-3, (face["row"], p)
            assert raw.boundary.distance(Point(p)) <= 1e-6, (face["row"], p)


def test_mirror_arc_mapping_and_world_geometry():
    nl_off = _export(False, True)
    nl_on = _export(True, True)
    ref_off = _unit(_export(False, False))
    ref_on = _unit(_export(True, False))
    off = _unit(nl_off)
    on = _unit(nl_on)

    # 默认 mirror=True 原为 keep_frame；开图元后应改成等价 frame 表示。
    off_arc = next(p for p in off["metal_primitives"][0]["primitives"]
                   if p["type"] == "arc")
    on_arc = next(p for p in on["metal_primitives"][0]["primitives"]
                  if p["type"] == "arc")
    assert float(on_arc["start_deg"]) == 180.0 - float(off_arc["start_deg"])
    assert float(on_arc["sweep_deg"]) == -float(off_arc["sweep_deg"])
    assert float(on_arc["center"][0]) == -float(off_arc["center"][0])
    assert float(on["orientation_deg"]) == -float(off["orientation_deg"])
    axis = _world_bbox_x_um(_design(False), "u0_unit")
    assert abs(float(on["pos_x_um"]) - (2.0 * axis - float(off["pos_x_um"]))) <= 1e-6

    for face_on, face_ref in zip(on["metal_primitives"],
                                 ref_on["local_contours"]):
        world = _world(face_polygon(face_on), on)
        ref = _world(contour_polygon(face_ref), ref_on)
        assert world.hausdorff_distance(ref) <= FS.MAX_DEVIATION_UM, (
            face_on["row"], world.hausdorff_distance(ref))

    # 镜像后引线朝左：远端角 x 为负。
    lead = next(p for p in on["metal_primitives"][0]["primitives"]
                if p["type"] == "polyline")
    far = max(lead["points"], key=lambda p: math.hypot(*p))
    assert far[0] < 0.0, lead

    # 两次镜像回到原值（数值字符串按数值比较）。
    tf = FT.FrameTransform("mirror_x", axis, "frame")
    twice = FT.mirror_instance(FT.mirror_instance(off, tf), tf)
    assert abs(float(twice["pos_x_um"]) - float(off["pos_x_um"])) <= 1e-9
    assert abs(float(twice["orientation_deg"])
               - float(off["orientation_deg"])) <= 1e-9
    assert _norm(twice["metal_primitives"]) == _norm(off["metal_primitives"])


def _norm(obj):
    if isinstance(obj, str):
        try:
            return round(float(obj), 9)
        except ValueError:
            return obj
    if isinstance(obj, dict):
        return {k: _norm(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_norm(v) for v in obj]
    return obj


# ---------------------------------------------------------------- 导出 / 默认
def test_export_structure_and_default_unchanged():
    defaults = _export(False, False)
    prim = _export(False, True)
    d_inst = _unit(defaults)
    p_inst = _unit(prim)
    assert [r["row"] for r in d_inst["local_contours"]] == [
        "Q_pad", "C1_2", "C1_3", "C1_4",
        "Q_etch", "C1_2_etch", "C1_3_etch", "C1_4_etch"]
    assert "metal_primitives" not in d_inst
    assert [r["row"] for r in p_inst["local_contours"]] == [
        "Q_etch", "C1_2_etch", "C1_3_etch", "C1_4_etch"]
    assert [f["row"] for f in p_inst["metal_primitives"]] == [
        "Q_pad", "C1_2", "C1_3", "C1_4"]
    assert prim["ports"] == defaults["ports"]
    # member 由渲染端按实例名派生，不写进实例；保证 replica 成员逐字段一致。
    assert all("member" not in f for f in p_inst["metal_primitives"])
    bh = load_build_hfss()
    sheets = [s for s in bh.construct_sheets(prim)
              if s["inst"] == "u0_unit" and s.get("primitives")]
    assert [s["member"] for s in sheets] == [
        "u0_unit.Q_pad", "u0_unit.C1_2", "u0_unit.C1_3", "u0_unit.C1_4"]

    # 组件 pin 不受影响。
    assert set(_design(False).components["u0_unit"].pins) == {
        "pin_jj", "pin_cpl1", "pin_cpl2", "pin_cpl3"}

    for name, want in DELIVERY.items():
        data = (OUT / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == want, f"{name} 交付哈希变了"
        doc = json.loads(data.decode("utf-8"))
        units = [i for i in doc["instances"] if i.get("kind") == "flip_unit"]
        expect_units = 1 if name.startswith("sample") else 10
        assert len(units) == expect_units
        assert all(i.get("metal_primitives") for i in units)
    u10 = json.loads((OUT / "u10_netlist.json").read_text(encoding="utf-8"))
    assert sum(int(s.get("n") or 0) for s in u10["bridges"]["seeds"]) == 571


def test_two_unit_replica_keeps_primitives_identical():
    nl = _export(False, True, units=2)
    groups = nl["replica_groups"]
    assert len(groups) == 1 and len(groups[0]["members"]) == 2, groups
    names = groups[0]["members"]
    faces = [_unit(nl, n)["metal_primitives"] for n in names]
    assert faces[0] == faces[1], "replica 成员的图元面必须逐字段一致"
    assert groups[0]["pitch_um"][0] > 0

    bh = load_build_hfss()
    assert bh.check_flip_primitives(nl) == []
    assert not [e for e in bh.check_netlist(nl) if "metal_primitives" in e]


# ---------------------------------------------------------------- 渲染
def _fake_faces(bh, netlist):
    """假 AEDT：画图元面，收集后倒角任务。返回 (hfss, metals, name_of, tasks)。"""
    hfss = LIVE._FakeHfss()
    hfss.modeler.circle_calls = []
    hfss.modeler.coordinate_systems.add("CS_u0_unit")
    metals: dict = {}
    etches: dict = {}
    name_of: dict = {}
    failures: list = []
    tasks: list = []
    old_circle = bh._raw_create_circle

    def circle(modeler, center, radius, z_um, name, material=None):
        modeler.register(name)
        modeler.circle_calls.append((tuple(center), float(radius), float(z_um), name))
        return name

    bh._raw_create_circle = circle
    try:
        _set = bh._set_wcs
        _set(hfss, "CS_u0_unit")
        inst = _unit(netlist)
        sheets = [s for s in bh.construct_sheets(netlist)
                  if s["inst"] == inst["name"] and s.get("primitives")]
        assert sheets, "没有生成图元面 sheet"
        bh._draw_sheet_list(hfss, sheets, metals, etches, name_of, failures,
                            metal_fillets=tasks)
    finally:
        bh._raw_create_circle = old_circle
    return hfss, metals, name_of, tasks, failures


def test_renderer_unites_and_fillets_primitive_faces():
    bh = load_build_hfss()
    netlist = _export(False, True)
    hfss, metals, name_of, tasks, failures = _fake_faces(bh, netlist)
    assert not failures, failures
    for row in ("Q_pad", "C1_2", "C1_3", "C1_4"):
        name = f"{row}_u0_unit"
        assert name in hfss.modeler.objects, name
        assert name in metals["Q_chip"]
        assert name_of[f"u0_unit.{row}"] == name
        # 子图元被 unite 消耗（C1 只有一个图元，名字就是面名）。
        assert not [n for n in hfss.modeler.objects if n.startswith(name + "__")]
    assert hfss.modeler.circle_calls == [((0.0, 0.0), 66.0, 0.0,
                                          "Q_pad_u0_unit")]
    assert len(tasks) == 4
    by_obj = {t["object"]: t for t in tasks}
    assert len(by_obj["Q_pad_u0_unit"]["points"]) == 12
    assert all(len(by_obj[f"C1_{k}_u0_unit"]["points"]) == 4 for k in (2, 3, 4))
    assert all(t["radius_um"] == FS.DEFAULT_FILLET_UM for t in tasks)

    # 假 fillet：记录世界坐标；12 + 3×4 = 24 个后倒角点。
    calls = []
    old = bh.fillet_after_unite

    def fillet(h, obj_name, targets, radius_um=1.5, **kwargs):
        calls.append((obj_name, len(targets), radius_um))
        return len(targets), 0

    bh.fillet_after_unite = fillet
    try:
        done, failed = bh._apply_flip_fillets(hfss, tasks, [])
    finally:
        bh.fillet_after_unite = old
    assert (done, failed) == (24, 0)
    assert sum(n for _, n, _ in calls) == 24
    assert {name for name, _, _ in calls} == {t["object"] for t in tasks}

    # 复制：模板面已倒好角，DuplicateAlongLine 的复制件继承几何（假模型只验名字）。
    copies, err = bh._duplicate_sheet(hfss, "Q_pad_u0_unit", 2262.742, 2)
    assert err is None and len(copies) == 1, (copies, err)
    assert copies[0] in hfss.modeler.objects


def test_render_plan_declares_flip_step():
    bh = load_build_hfss()
    netlist = _export(False, True)
    plan = bh.render_plan(netlist)
    step = plan.get("flip_primitives")
    assert step, plan
    assert step["faces"] == 4
    assert step["primitives"] == 7
    assert step["fillet_points"] == 24
    assert step["unite_per_face"] is True
    ops = [s["op"] for s in plan["steps"]]
    assert ops.index("flip_metal_primitives") < ops.index("subtract_etches")
    # 默认网表计划不变。
    assert "flip_primitives" not in bh.render_plan(_export(False, False))


def test_default_export_reproduces_delivery_bytes():
    """默认导出（无图元面）重新序列化后必须与交付文件逐字节一致。"""
    import tempfile

    from Qaotu.src.exporters import export_ir
    data = export_ir.export_u10_netlist(write=False)
    with tempfile.TemporaryDirectory(prefix="qaotu-flip-") as td:
        path = Path(td) / "u10_netlist.json"
        export_ir._write_json(data, path)
        got = path.read_bytes()
    want = (OUT / "u10_netlist.json").read_bytes()
    assert hashlib.sha256(got).hexdigest() == hashlib.sha256(want).hexdigest(), (
        "默认 u10 导出的字节变了")


if __name__ == "__main__":
    run_as_script(globals())
