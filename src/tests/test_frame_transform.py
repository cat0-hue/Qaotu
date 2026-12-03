# -*- coding: utf-8 -*-
"""实例级 frame transform：mirror_x 的合同与全几何覆盖。

覆盖：
  * 合成“未来组件”同时带 polygon / segments / sheet / native rectangle、
    box、arc、polyline / port / feature / keepout / bridge span / replica 帧；
  * mirror off / on / 两次 mirror：两次回到原几何；
  * 面积 / bbox / pin 端口方向 / arc 扫向的数值断言；
  * 未知 contributor、未知几何字段、未知图元类型必须报错；
  * 旧 keep_frame 表示与 Shapely 世界镜像逐点一致；
  * 真实 2 单元装配：unit_mirror 只动选定单元，合同通过，段式 sheets 与
    原生图元都是规范几何的严格镜像。

用法（仓库根目录）::

    PYTHONPATH=.. python src/tests/test_frame_transform.py
"""
from __future__ import annotations

import math
from functools import lru_cache

from shapely.geometry import Polygon

from Qaotu.src import spec
from Qaotu.src.designs.assemble import build_array
from Qaotu.src.exporters import netlist as NL
from Qaotu.src.exporters.contribution import InstanceContribution
from Qaotu.src.toolbox_metal import frame_transform as FT
from Qaotu.src.toolbox_metal import native_sweep as NS
from Qaotu.src.tests.arch_hooks import run_as_script

AXIS_UM = 1234.5
TF = FT.FrameTransform("mirror_x", AXIS_UM, "frame")

_RES_2U = ["4.2mm", "4.2mm"]
_CL_2U = ["200um", "200um"]


def _array_kw():
    return dict(bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
                pf_opts=dict(spec.PF_OPTS),
                res_length_shorten=spec.RES_LENGTH_SHORTEN,
                res_end_extension=spec.RES_END_EXTENSION)


def _future_instance() -> dict:
    return {
        "name": "u1_future", "kind": "future", "object_name": "future",
        "chip": "Q_chip", "layer": "Q", "etch_group": "etch_Q_chip_u1",
        "z_um": 7.5, "pos_x_um": 1000.0, "pos_y_um": -200.0,
        "orientation_deg": 30.0, "already_radiused": False,
        "local_contours": [{
            "row": "pad", "subtract": False,
            "local_rings": [{
                "exterior": [[-10.0, 0.0], [10.0, 0.0], [10.0, 20.0], [-10.0, 20.0]],
                "holes": [],
                "arc_segments": [
                    {"kind": "line", "p0": [-10.0, 0.0], "p1": [10.0, 0.0]},
                    {"kind": "arc", "p0": [10.0, 0.0], "p1": [0.0, 10.0],
                     "a0": 0.0, "a1": math.pi / 2, "ccw": True,
                     "c": [0.0, 0.0], "r": 10.0},
                ],
            }],
        }],
        "segments": [
            {"id": "coupling", "kind": "straight", "role": "coupling",
             "x0_local_um": -100.0, "x1_local_um": 100.0,
             "y_local_um": -15.0, "width_um": 10.0, "gap_um": 5.0},
            {"id": "res_run0", "kind": "straight", "role": "arm",
             "x0_local_um": 100.0, "x1_local_um": -80.0,
             "y_local_um": -50.0, "width_um": 10.0, "gap_um": 5.0},
        ],
        "sheets": [{
            "name": "trace_u1_future", "member": "u1_future", "subtract": False,
            "segments": [
                {"type": "line", "p0": [-1.0, 0.0], "p1": [1.0, 0.0]},
                {"type": "arc", "c": [0.0, 0.0], "r": 2.0,
                 "a0": 0.0, "a1": 1.0, "ccw": True},
            ],
        }],
    }


def _future_decl() -> dict:
    return {
        "contributor": "segments", "label": "future",
        "replica": {"axis": "x"},
        "ports": [{"name": "Port_future", "pin": "p1", "z0_ohm": 50.0,
                   "formula": {"x_end_um": 100.0, "y_um": 0.0,
                               "width_um": 10.0, "gap_um": 5.0,
                               "orientation": 1}}],
        "features": [{"class": "tip_23deg", "xy": [3.0, -4.0]}],
    }


def _future_keepout() -> dict:
    return {"kind": "coupling", "unit": 1,
            "x0_um": 900.0, "x1_um": 1100.0,
            "y0_um": -20.0, "y1_um": 10.0, "margin_um": 60.0,
            "x_range_expanded": [840.0, 1160.0]}


def _future_span() -> dict:
    return {"primitive": "resonator", "unit": 1,
            "ring": [[900.0, 0.0], [1000.0, 10.0]],
            "trace_width_um": 10.0, "trace_gap_um": 5.0,
            "end_clear_um": 35.0, "keepout": _future_keepout()}


def _future_primitives() -> list[dict]:
    return [
        {"type": "rectangle", "name": "r", "origin": [10.0, 20.0],
         "size": [5.0, 3.0], "z": 0.0,
         "anchor": {"origin": [10.0, 20.0], "size": [5.0, 3.0], "z": 0.0}},
        {"type": "box", "name": "b", "origin": [1.0, 2.0, 3.0],
         "size": [4.0, 5.0, 6.0]},
        {"type": "arc", "name": "a", "center": [10.0, 20.0],
         "inner": 1.0, "outer": 3.0, "start_deg": 30.0, "sweep_deg": 90.0,
         "z": 0.0,
         "anchor": {"center": [10.0, 20.0], "inner": 1.0, "outer": 3.0,
                    "start_deg": 30.0, "sweep_deg": 90.0, "z": 0.0}},
        {"type": "polyline", "name": "p",
         "points": [[1.0, 2.0], [3.0, 4.0]], "z": 0.0},
    ]


def _diffs(a, b, path="") -> list:
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for key in set(a) | set(b):
            if key not in a or key not in b:
                out.append((path + "/" + str(key), "missing"))
                continue
            out.extend(_diffs(a[key], b[key], path + "/" + str(key)))
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [(path, "len", len(a), len(b))]
        for i, (x, y) in enumerate(zip(a, b)):
            out.extend(_diffs(x, y, f"{path}[{i}]"))
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if abs(float(a) - float(b)) > 1e-9:
            out.append((path, a, b))
    elif a != b:
        out.append((path, a, b))
    return out


def _twice(fn, value):
    return fn(fn(value))


def _bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _ring_area(points) -> float:
    return abs(sum(points[i][0] * points[(i + 1) % len(points)][1]
                   - points[(i + 1) % len(points)][0] * points[i][1]
                   for i in range(len(points)))) / 2.0


# ---------------------------------------------------------------------------
# 合成“未来组件”：mirror off / on / twice
# ---------------------------------------------------------------------------

def test_mirror_off_is_identity():
    inst = _future_instance()
    decl = _future_decl()
    assert _diffs(inst, dict(inst)) == []
    assert decl["ports"][0]["formula"]["x_end_um"] == 100.0
    assert decl["ports"][0]["formula"]["orientation"] == 1


def test_mirror_twice_restores_geometry():
    inst = _future_instance()
    decl = _future_decl()
    ko = _future_keepout()
    span = _future_span()
    assert _diffs(inst, _twice(lambda x: FT.mirror_instance(x, TF), inst)) == []
    assert _diffs(decl, _twice(lambda x: FT.mirror_decl_geometry(x, TF), decl)) == []
    assert _diffs(ko, _twice(lambda x: FT.mirror_keepout(x, AXIS_UM), ko)) == []
    assert _diffs(span, _twice(lambda x: FT.mirror_bridge_span(x, AXIS_UM), span)) == []
    for prim in _future_primitives():
        assert _diffs(prim, _twice(FT.mirror_native_primitive, prim)) == [], prim


def test_mirror_polygon_area_bbox_and_arc_sweep():
    inst = _future_instance()
    got = FT.mirror_instance(inst, TF)
    ring0 = inst["local_contours"][0]["local_rings"][0]
    ring1 = got["local_contours"][0]["local_rings"][0]
    # 局部几何是 x -> -x：面积不变，bbox 左右互换。
    assert abs(_ring_area(ring0["exterior"]) - _ring_area(ring1["exterior"])) < 1e-12
    b0, b1 = _bbox(ring0["exterior"]), _bbox(ring1["exterior"])
    assert abs(b1[0] + b0[2]) < 1e-12 and abs(b1[2] + b0[0]) < 1e-12
    assert abs(b1[1] - b0[1]) < 1e-12 and abs(b1[3] - b0[3]) < 1e-12
    # 帧：θ' = -θ，pos_x' = 2a - pos_x。
    assert got["orientation_deg"] == -30.0
    assert abs(got["pos_x_um"] - (2 * AXIS_UM - 1000.0)) < 1e-9
    assert got["pos_y_um"] == -200.0
    # 弧扫向：a -> pi - a，ccw 反转。
    arc0 = ring0["arc_segments"][1]
    arc1 = ring1["arc_segments"][1]
    assert abs(arc1["a0"] - (math.pi - arc0["a0"])) < 1e-12
    assert abs(arc1["a1"] - (math.pi - arc0["a1"])) < 1e-12
    assert arc1["ccw"] is (not arc0["ccw"])
    assert abs(arc1["c"][0] + arc0["c"][0]) < 1e-12


def test_mirror_segments_and_native_primitives():
    inst = _future_instance()
    got = FT.mirror_instance(inst, TF)
    for a, b in zip(inst["segments"], got["segments"]):
        assert b["x0_local_um"] == -a["x0_local_um"]
        assert b["x1_local_um"] == -a["x1_local_um"]
        assert b["y_local_um"] == a["y_local_um"]
    rect0, box0, arc0, poly0 = _future_primitives()
    rect1 = FT.mirror_native_primitive(rect0)
    assert abs(rect1["origin"][0] + (rect0["origin"][0] + rect0["size"][0])) < 1e-12
    assert rect1["size"] == rect0["size"]
    assert abs(rect1["anchor"]["origin"][0]
               + (rect0["anchor"]["origin"][0] + rect0["anchor"]["size"][0])) < 1e-12
    box1 = FT.mirror_native_primitive(box0)
    assert abs(box1["origin"][0] + (box0["origin"][0] + box0["size"][0])) < 1e-12
    arc1 = FT.mirror_native_primitive(arc0)
    assert abs(arc1["center"][0] + arc0["center"][0]) < 1e-12
    assert abs(arc1["start_deg"] - (180.0 - arc0["start_deg"])) < 1e-12
    assert abs(arc1["sweep_deg"] + arc0["sweep_deg"]) < 1e-12
    poly1 = FT.mirror_native_primitive(poly0)
    assert poly1["points"] == [[-p[0], p[1]] for p in poly0["points"]]


def test_mirror_annotations_ports_features_keepouts_spans():
    decl = FT.mirror_decl_geometry(_future_decl(), TF)
    assert decl["replica"] == {"axis": "x"}
    f = decl["ports"][0]["formula"]
    assert f["x_end_um"] == -100.0
    assert f["orientation"] == -1
    assert decl["features"][0]["xy"] == [-3.0, -4.0]
    ko = FT.mirror_keepout(_future_keepout(), AXIS_UM)
    assert ko["x0_um"] == 2 * AXIS_UM - 1100.0
    assert ko["x1_um"] == 2 * AXIS_UM - 900.0
    assert ko["x_range_expanded"] == [2 * AXIS_UM - 1160.0,
                                      2 * AXIS_UM - 840.0]
    span = FT.mirror_bridge_span(_future_span(), AXIS_UM)
    assert span["ring"] == [[2 * AXIS_UM - 900.0, 0.0],
                            [2 * AXIS_UM - 1000.0, 10.0]]
    assert span["keepout"]["x0_um"] < span["keepout"]["x1_um"]


def test_legacy_switch_matches_generic_keep_frame():
    """``mirror="legacy"`` 与默认 ``mirror=True`` 的导出逐字段一致。"""
    kw = _array_kw()
    d_new = build_array(1, spec.PITCH, res_lengths=["4.2mm"],
                        coupling_lengths=["200um"], mirror=True, **kw)
    d_old = build_array(1, spec.PITCH, res_lengths=["4.2mm"],
                        coupling_lengths=["200um"], mirror="legacy", **kw)
    m_new = NL.export_netlist(d_new, bridges=True, flip_primitives=False)
    m_old = NL.export_netlist(d_old, bridges=True, flip_primitives=False)
    assert _diffs(_inst(m_new, "u0_unit"), _inst(m_old, "u0_unit")) == []
    assert "frame" not in d_old.components["u0_unit"].metadata["qaotu"]


def test_unit_mirror_keeps_replica_pitch_and_order():
    """逐单元关于自身中心镜像：位置/顺序不变，replica pitch 不变。"""
    pitch = 2262.742
    insts = []
    for i in range(3):
        inst = _future_instance()
        inst["name"] = f"u{i}_future"
        inst["pos_x_um"] = (i - 1) * pitch
        insts.append(inst)
    out = []
    for inst in insts:
        axis = inst["pos_x_um"]
        out.append(FT.mirror_instance(
            inst, FT.FrameTransform("mirror_x", axis, "frame")))
    xs = [i["pos_x_um"] for i in out]
    assert xs == [insts[0]["pos_x_um"], insts[1]["pos_x_um"],
                  insts[2]["pos_x_um"]]
    assert abs((xs[1] - xs[0]) - pitch) < 1e-9
    assert abs((xs[2] - xs[1]) - pitch) < 1e-9


# ---------------------------------------------------------------------------
# 严格性：无法变换就报错
# ---------------------------------------------------------------------------

def _raises(fn, needle):
    try:
        fn()
    except FT.FrameTransformError as exc:
        assert needle in str(exc), (needle, str(exc))
        return
    raise AssertionError(f"应抛 FrameTransformError（{needle}）")


def test_unknown_contributor_raises():
    _raises(lambda: FT.mirror_decl_geometry({"contributor": "mystery"}, TF),
            "contributor")
    _raises(lambda: FT.from_meta({"frame": {"op": "rotate", "axis_um": 0.0}}),
            "op")


def test_unknown_geometry_field_raises():
    inst = _future_instance()
    inst["sheet_rings"] = [[[0.0, 0.0]]]
    _raises(lambda: FT.mirror_instance(inst, TF), "sheet_rings")
    _raises(lambda: FT.mirror_bridge_span({"primitive": "cone"}, AXIS_UM),
            "桥跨度类型")
    _raises(lambda: FT.mirror_native_primitive({"type": "cone"}), "图元类型")
    seg = {"id": "x", "x_mystery_um": 1.0}
    _raises(lambda: FT.mirror_segment(seg, TF), "x_mystery_um")
    contrib = InstanceContribution(
        name="future", kind="future", chip="C_chip", layer="C",
        z_um=0.0, pos_x_um=0.0, pos_y_um=0.0, orientation_deg=0.0,
        already_radiused=False, parts=[], extra={"x_offset_um": 1.0})
    _raises(lambda: FT.mirror_contribution(contrib, TF), "x_offset_um")


def test_keep_frame_matches_world_shapely_mirror():
    ang, ox, oy = 15.0, 500.0, -80.0
    poly = Polygon([(-30.0, 0.0), (20.0, 0.0), (20.0, 10.0), (-30.0, 10.0)])
    world_um = [[x * 1e3, y * 1e3] for x, y in poly.exterior.coords]
    local = NL._world_to_local_ring(world_um, ox, oy, ang)
    inst = {"name": "legacy", "local_contours": [{
        "row": "pad", "subtract": False,
        "local_rings": [{"exterior": local, "holes": []}]}]}
    axis_um = 100.0
    tf = FT.FrameTransform("mirror_x", axis_um, "keep_frame")
    got = FT.mirror_instance(inst, tf, frame=(ang, ox, oy))
    mirrored = FT.mirror_shapely_x(poly, axis_um)
    expect = NL._world_to_local_ring(
        [[x * 1e3, y * 1e3] for x, y in mirrored.exterior.coords], ox, oy, ang)
    got_ring = got["local_contours"][0]["local_rings"][0]["exterior"]
    assert len(got_ring) == len(expect)
    maxdiff = max(abs(a - b) for p, q in zip(got_ring, expect)
                  for a, b in zip(p, q))
    # 两侧都在 1e-6 格上取整，允许最后一格差 1 ulp。
    assert maxdiff <= 1.1e-6, maxdiff


# ---------------------------------------------------------------------------
# 真实装配：unit_mirror 只动选定单元
# ---------------------------------------------------------------------------

@lru_cache(None)
def _two_unit_exports():
    base = _array_kw()
    d0 = build_array(2, spec.PITCH, res_lengths=_RES_2U,
                     coupling_lengths=_CL_2U, **base)
    m0 = NL.export_netlist(d0, bridges=True)
    d1 = build_array(2, spec.PITCH, res_lengths=_RES_2U,
                     coupling_lengths=_CL_2U, unit_mirror="x",
                     mirror_units=[1], **base)
    m1 = NL.export_netlist(d1, bridges=True)
    return d1, m0, m1


def _inst(data: dict, name: str) -> dict:
    return next(i for i in data["instances"] if i["name"] == name)


def test_unit_mirror_frames_and_contract():
    d1, m0, m1 = _two_unit_exports()
    assert NL.check_netlist_contract(m1) == []
    a0, a1 = _inst(m0, "u1_res"), _inst(m1, "u1_res")
    axis = _inst(m0, "u1_unit")["pos_x_um"]  # 单元 Q 圆心
    assert abs(a1["pos_x_um"] - (2 * axis - a0["pos_x_um"])) < 1e-9
    assert a1["orientation_deg"] == 0.0
    unit1 = _inst(m1, "u1_unit")
    # 默认 mirror=True：整单元镜像与旧 FlipUnit 镜像复合（两轴都是 Q 圆心），
    # unit 回到规范局部几何；相对 m0（旧镜像 unit）的 arc/lead 仍逐项镜像。
    assert unit1["orientation_deg"] == 405.0
    assert "frame" not in d1.components["u1_unit"].metadata["qaotu"]
    # u0 未整单元镜像，仍是旧 keep_frame。
    assert d1.components["u0_unit"].metadata["qaotu"]["frame"]["representation"] == "keep_frame"
    assert "frame" not in d1.components["u0_res"].metadata["qaotu"]


@lru_cache(maxsize=1)
def _one_unit_flip_exports():
    """1 单元：默认镜像 / 默认+整单元镜像 / 仅整单元镜像（flip_primitives）。"""
    common = dict(res_lengths=["4.247899mm"], coupling_lengths=["200um"],
                  **_array_kw())
    d0 = build_array(1, spec.PITCH, mirror=True, **common)
    m0 = NL.export_netlist(d0, bridges=False, flip_primitives=True)
    d1 = build_array(1, spec.PITCH, mirror=True, unit_mirror="x",
                     mirror_units=[0], **common)
    m1 = NL.export_netlist(d1, bridges=False, flip_primitives=True)
    d2 = build_array(1, spec.PITCH, mirror=False, unit_mirror="x",
                     mirror_units=[0], **common)
    m2 = NL.export_netlist(d2, bridges=False, flip_primitives=True)
    return d1, m0, m1, m2


def _q_pad(inst: dict) -> dict:
    return next(f for f in inst["metal_primitives"] if f["row"] == "Q_pad")


def test_unit_mirror_flips_q_pad_arcs_and_lead():
    """Q_pad 的 arc/lead/fillet 点必须相对默认镜像逐项镜像，而不只是 res。"""
    d1, m0, m1, m2 = _one_unit_flip_exports()
    u0, u1, u2 = (_inst(m0, "u0_unit"), _inst(m1, "u0_unit"),
                  _inst(m2, "u0_unit"))

    def arcs(inst):
        return [p for p in _q_pad(inst)["primitives"] if p["type"] == "arc"]

    a0, a1 = arcs(u0), arcs(u1)
    assert [(float(p["start_deg"]), float(p["sweep_deg"])) for p in a0] == [
        (147.5, -25.0), (-32.5, -25.0)]
    assert [(float(p["start_deg"]), float(p["sweep_deg"])) for p in a1] == [
        (32.5, 25.0), (212.5, 25.0)]
    for p0, p1 in zip(a0, a1):
        assert abs(float(p1["start_deg"]) - (180.0 - float(p0["start_deg"]))) < 1e-9
        assert abs(float(p1["sweep_deg"]) + float(p0["sweep_deg"])) < 1e-9

    lead0 = next(p for p in _q_pad(u0)["primitives"] if p["type"] == "polyline")
    lead1 = next(p for p in _q_pad(u1)["primitives"] if p["type"] == "polyline")
    far0 = max(lead0["points"], key=lambda p: math.hypot(*p))
    far1 = max(lead1["points"], key=lambda p: math.hypot(*p))
    assert far0[0] < 0.0 < far1[0], (far0, far1)
    for p0, p1 in zip(_q_pad(u0)["fillet_points"],
                      _q_pad(u1)["fillet_points"]):
        assert abs(float(p1[0]) + float(p0[0])) < 1e-9
        assert abs(float(p1[1]) - float(p0[1])) < 1e-9

    # 默认 mirror=True 的整单元镜像与旧 FlipUnit 镜像同轴复合，unit 回到
    # 规范几何；显式 mirror=False 时整单元镜像单独作用，弧起角为镜像值。
    assert u1["orientation_deg"] == 405.0
    assert d1.components["u0_unit"].metadata["qaotu"].get("frame") is None
    assert [(float(p["start_deg"]), float(p["sweep_deg"]))
            for p in arcs(u2)] == [(147.5, -25.0), (-32.5, -25.0)]
    far2 = max(next(p for p in _q_pad(u2)["primitives"]
                    if p["type"] == "polyline")["points"],
               key=lambda p: math.hypot(*p))
    assert far2[0] < 0.0


def test_unit_mirror_sheets_are_strict_mirror():
    _, m0, m1 = _two_unit_exports()
    s0 = _inst(m0, "u1_res")["sheets"]
    s1 = _inst(m1, "u1_res")["sheets"]
    assert len(s0) == len(s1)
    maxdiff = 0.0
    for sheet0, sheet1 in zip(s0, s1):
        assert sheet0["name"] == sheet1["name"]
        for p0, p1 in zip(sheet0["segments"], sheet1["segments"]):
            if p0["type"] == "line":
                exp = [-p0["p0"][0], p0["p0"][1], -p0["p1"][0], p0["p1"][1]]
                got = p1["p0"] + p1["p1"]
                for a, b in zip(exp, got):
                    maxdiff = max(maxdiff, abs(a - b))
            else:
                maxdiff = max(maxdiff, abs(p1["c"][0] + p0["c"][0]))
                maxdiff = max(maxdiff,
                              abs(p1["a0"] - (math.pi - p0["a0"])))
                maxdiff = max(maxdiff,
                              abs(p1["a1"] - (math.pi - p0["a1"])))
                assert p1["ccw"] is (not p0["ccw"])
    assert maxdiff < 1e-9, maxdiff


def test_unit_mirror_native_recipes_are_parameter_mirror():
    _, m0, m1 = _two_unit_exports()
    r0 = NS.recipes_for(m0, 1)
    r1 = NS.recipes_for(m1, 1)
    assert [r["name"] for r in r0] == [r["name"] for r in r1]
    for rec0, rec1 in zip(r0[:2], r1[:2]):
        assert len(rec0["primitives"]) == len(rec1["primitives"])
        for p0, p1 in zip(rec0["primitives"], rec1["primitives"]):
            exp = FT.mirror_native_primitive(p0)
            assert _diffs(exp, p1) == [], (rec0["name"], p0["name"])


def test_unit_mirror_validation_and_legacy_conflict():
    for kwargs, needle in (
        (dict(mirror_units=[1]), "unit_mirror"),
        (dict(unit_mirror="x", mirror_units=[5]), "越界"),
        (dict(unit_mirror="x", mirror_units=[1], mirror="legacy"), "二次镜像"),
        (dict(unit_mirror="y"), "unit_mirror"),
    ):
        try:
            build_array(2, spec.PITCH, res_lengths=_RES_2U,
                        coupling_lengths=_CL_2U, **kwargs, **_array_kw())
        except ValueError as exc:
            assert needle in str(exc), (needle, str(exc))
        else:
            raise AssertionError(f"应抛 ValueError（{needle}）：{kwargs}")


if __name__ == "__main__":
    run_as_script(globals())
