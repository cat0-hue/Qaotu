# -*- coding: utf-8 -*-
"""实例级 frame transform（opt-in）：目前实现 ``mirror_x``。

装配层把意图写进组件的 ``metadata["qaotu"]["frame"]``::

    {"op": "mirror_x", "axis_um": -10809.678, "representation": "frame"}

导出端在把组件贡献写成网表实例之前只应用一次。两种表示：

``frame``（新路径，默认）
    新帧 = 关于世界竖线 ``x = axis_um`` 的镜像：
    ``orientation' = -orientation``、``pos_x' = 2*axis - pos_x``、
    局部几何做 ``x -> -x``。局部几何仍是正交的，原生图元
    （rectangle / box / arc / polyline）的参数可以直接映射。

``keep_frame``（旧 FlipUnit 兼容）
    帧不变，局部几何关于“世界竖线在实例局部坐标里的像”做反射。
    这是旧 ``mirror_component_x`` 在网表里的等价结果，逐点一致；
    只支持多边形组件（FlipUnit），带段/图元的组件直接报错。

所有函数是纯标准库（旧的 world 镜像走 Shapely affinity，只在
``mirror_shapely_x`` 里局部 import）。无法识别的 contributor、图元类型
或几何字段一律抛 :class:`FrameTransformError`，不静默跳过。
"""
from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, replace

OPS = ("mirror_x",)
REPRESENTATIONS = ("frame", "keep_frame")

#: 不能变换的字段名特征：坐标 / 几何容器。用于拒绝未来新增的未知几何字段。
_GEOMETRY_TOKEN_RE = re.compile(
    r"(^|_)(x|x0|x1|xj|y|y0|y1|center|origin|points|ring|rings|contour|"
    r"segment|segments|sheet|sheets|keepout|span|port|ports|feature|"
    r"features|arc)(_|$)|_local_um$",
    re.IGNORECASE,
)

#: 实例里已由本模块处理的键。其余 ``_um`` 标量按“尺寸/长度”原样保留。
_KNOWN_INSTANCE_KEYS = frozenset({
    "name", "kind", "object_name", "chip", "layer", "etch_group",
    "z_um", "pos_x_um", "pos_y_um", "orientation_deg",
    "already_radiused", "local_contours", "segments", "sheets",
    "metal_primitives",
    # 谐振器
    "coupling_length_um", "arm_length_um", "n_arms", "pitch_um",
    "fillet_um", "first_turn_gap_um", "last_arm_extra_um",
    "trace_width_um", "trace_gap_um", "bus_width_um", "bus_gap_um",
    "termination", "ground_short", "pin_overlap_um", "mirror",
    # PF
    "L_bus_um", "L_ext_um", "w_um", "gap_bus_um", "w_stub_um",
    "gap_stub_um", "d_um", "R_um", "n_stubs", "stub_offset_um",
    "L1_um", "L2_um", "L3_um", "L4_um",
    # Cbit
    "r_pad_um", "feed_width_um", "gap_um", "neck_fillet_um",
})

#: 各数据形状里已知的坐标键；出现坐标特征但不在集合里的键直接报错。
_LOCAL_SEG_X_KEYS = frozenset({"x0_local_um", "x1_local_um"})
_WORLD_SEG_X_KEYS = frozenset({"x0_um", "x1_um", "xj_um"})
_KNOWN_SEGMENT_KEYS = frozenset({
    "id", "kind", "role", "type", "index", "width_um", "gap_um",
    "length_um", "d_um", "R_um", "side", "sy", "y_um", "butt_join",
    "already_radiused", "termination", "orientation",
    "x0_local_um", "x1_local_um", "y_local_um",
    "x0_um", "x1_um", "xj_um",
    "p0", "p1", "c", "r", "a0", "a1", "ccw",
})


class FrameTransformError(ValueError):
    """frame transform 不合法或遇到无法变换的字段。"""


@dataclass(frozen=True)
class FrameTransform:
    op: str
    axis_um: float
    representation: str = "frame"

    def __post_init__(self):
        if self.op not in OPS:
            raise FrameTransformError(
                f"frame.op 须为 {list(OPS)}，实际 {self.op!r}")
        if self.representation not in REPRESENTATIONS:
            raise FrameTransformError(
                f"frame.representation 须为 {list(REPRESENTATIONS)}，"
                f"实际 {self.representation!r}")
        _num(self.axis_um, "frame.axis_um")

    def to_meta(self) -> dict:
        return {"op": self.op, "axis_um": float(self.axis_um),
                "representation": self.representation}


def from_meta(meta: dict | None) -> FrameTransform | None:
    """从组件声明里读 ``frame``；没有时返回 None。"""
    if not isinstance(meta, dict):
        return None
    raw = meta.get("frame")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise FrameTransformError(f"frame 须是对象，实际 {type(raw).__name__}")
    return FrameTransform(
        op=str(raw.get("op") or ""),
        axis_um=_num(raw.get("axis_um"), "frame.axis_um"),
        representation=str(raw.get("representation") or "frame"),
    )


# =====================================================================
# 基础几何
# =====================================================================

def _num(value, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FrameTransformError(f"{where} 须是数值，实际 {value!r}")
    out = float(value)
    if not math.isfinite(out):
        raise FrameTransformError(f"{where} 不是有限值: {value!r}")
    return out


def _is_num(value) -> bool:
    return (not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(float(value)))


def _local_point(p, where: str):
    if not isinstance(p, (list, tuple)) or len(p) < 2:
        raise FrameTransformError(f"{where}: 点须是 [x, y]，实际 {p!r}")
    x, y = _num(p[0], f"{where}[0]"), _num(p[1], f"{where}[1]")
    return [-x, y]


def _world_point(p, axis: float, where: str):
    if not isinstance(p, (list, tuple)) or len(p) < 2:
        raise FrameTransformError(f"{where}: 点须是 [x, y]，实际 {p!r}")
    x, y = _num(p[0], f"{where}[0]"), _num(p[1], f"{where}[1]")
    return [2.0 * axis - x, y]


def _angles_local(a0, a1, ccw, where: str):
    """关于竖线反射：角度 a -> pi - a，绕向反转。"""
    return math.pi - _num(a0, f"{where}.a0"), math.pi - _num(a1, f"{where}.a1"), not bool(ccw)


def _reject_unknown_geometry(obj: dict, allowed: frozenset, where: str) -> None:
    for key in obj:
        if not isinstance(key, str) or key in allowed:
            continue
        if _GEOMETRY_TOKEN_RE.search(key):
            raise FrameTransformError(
                f"{where}: 无法变换的几何字段 {key!r}（支持的键：{sorted(allowed)}）")


def mirror_ring(ring, axis_um: float, where: str = "ring"):
    """世界坐标环：``x -> 2*axis - x``；点序保留。"""
    if not isinstance(ring, (list, tuple)):
        raise FrameTransformError(f"{where}: 环须是点列表")
    return [_world_point(p, axis_um, f"{where}[{i}]")
            for i, p in enumerate(ring)]


def mirror_local_ring(ring, where: str = "ring"):
    """实例局部环：``x -> -x``；点序保留。"""
    if not isinstance(ring, (list, tuple)):
        raise FrameTransformError(f"{where}: 环须是点列表")
    return [_local_point(p, f"{where}[{i}]") for i, p in enumerate(ring)]


def _reflect_point_line(p, q0, d):
    qx, qy = p[0] - q0[0], p[1] - q0[1]
    dot = qx * d[0] + qy * d[1]
    return [q0[0] + 2.0 * dot * d[0] - qx,
            q0[1] + 2.0 * dot * d[1] - qy]


def _reflect_arc_line(arc: dict, q0, d, where: str) -> dict:
    """关于任意局部直线的反射：圆心反射，角度 a -> 2*phi - a，绕向反转。"""
    phi = math.atan2(d[1], d[0])
    c = _reflect_point_line(list(arc["c"]), q0, d)
    return {"c": c, "r": float(arc["r"]),
            "a0": 2.0 * phi - _num(arc["a0"], f"{where}.a0"),
            "a1": 2.0 * phi - _num(arc["a1"], f"{where}.a1"),
            "ccw": not bool(arc["ccw"])}


def mirror_sheet_segment(seg: dict, where: str = "segment") -> dict:
    """局部线/弧段（schema 与 ``cpw`` 一致）的 ``x -> -x``。"""
    if not isinstance(seg, dict):
        raise FrameTransformError(f"{where}: 段须是对象")
    typ = seg.get("type")
    _reject_unknown_geometry(seg, _KNOWN_SEGMENT_KEYS, where)
    if typ == "line":
        out = copy.deepcopy(seg)
        out["p0"] = _local_point(seg["p0"], f"{where}.p0")
        out["p1"] = _local_point(seg["p1"], f"{where}.p1")
        return out
    if typ == "arc":
        out = copy.deepcopy(seg)
        out["c"] = _local_point(seg["c"], f"{where}.c")
        out["a0"], out["a1"], out["ccw"] = _angles_local(
            seg["a0"], seg["a1"], seg["ccw"], where)
        return out
    raise FrameTransformError(f"{where}: 未知段类型 {typ!r}")


def mirror_ring_arcs(segs, where: str = "arc_segments"):
    """导出端 ``arc_segments`` / ``hole_arc_segments`` 的 ``x -> -x``。"""
    if segs is None:
        return None
    if not isinstance(segs, (list, tuple)):
        raise FrameTransformError(f"{where}: 须是段列表")
    out = []
    for i, seg in enumerate(segs):
        w = f"{where}[{i}]"
        if not isinstance(seg, dict):
            raise FrameTransformError(f"{w}: 段须是对象")
        kind = seg.get("kind")
        if kind == "line":
            item = copy.deepcopy(seg)
            item["p0"] = _local_point(seg["p0"], f"{w}.p0")
            item["p1"] = _local_point(seg["p1"], f"{w}.p1")
            out.append(item)
        elif kind == "arc":
            item = copy.deepcopy(seg)
            item["p0"] = _local_point(seg["p0"], f"{w}.p0")
            item["p1"] = _local_point(seg["p1"], f"{w}.p1")
            item["c"] = _local_point(seg["c"], f"{w}.c")
            item["a0"], item["a1"], item["ccw"] = _angles_local(
                seg["a0"], seg["a1"], seg["ccw"], w)
            out.append(item)
        else:
            raise FrameTransformError(f"{w}: 未知 arc_segments.kind {kind!r}")
    return out


def _neg_angle(value) -> float:
    out = -float(value)
    return 0.0 if abs(out) < 1e-12 else out


def _mirror_local_rings(rings, where: str):
    out = []
    for i, ring in enumerate(rings or []):
        w = f"{where}[{i}]"
        if not isinstance(ring, dict):
            raise FrameTransformError(f"{w}: 环记录须是对象")
        item = dict(ring)
        item["exterior"] = mirror_local_ring(ring.get("exterior") or [], f"{w}.exterior")
        item["holes"] = [mirror_local_ring(h, f"{w}.holes[{k}]")
                         for k, h in enumerate(ring.get("holes") or [])]
        if "arc_segments" in ring:
            item["arc_segments"] = mirror_ring_arcs(
                ring["arc_segments"], f"{w}.arc_segments")
        if "hole_arc_segments" in ring:
            item["hole_arc_segments"] = [
                mirror_ring_arcs(h, f"{w}.hole_arc_segments[{k}]")
                for k, h in enumerate(ring["hole_arc_segments"])]
        out.append(item)
    return out


# =====================================================================
# 段 / 桥跨度 / 禁区
# =====================================================================

def mirror_segment(seg: dict, tf: FrameTransform, where: str = "segment") -> dict:
    """组件构造段：局部段做 ``x -> -x``；世界段按竖线镜像。

    原生 sheet 段（``type=line/arc``）按局部段处理。
    """
    if not isinstance(seg, dict):
        raise FrameTransformError(f"{where}: 段须是对象")
    if seg.get("type") in ("line", "arc"):
        return mirror_sheet_segment(seg, where)
    _reject_unknown_geometry(seg, _KNOWN_SEGMENT_KEYS, where)
    has_local = any(k in seg for k in _LOCAL_SEG_X_KEYS)
    has_world = any(k in seg for k in _WORLD_SEG_X_KEYS)
    if has_local and has_world:
        raise FrameTransformError(f"{where}: 同时含局部/世界坐标键")
    out = copy.deepcopy(seg)
    if has_local:
        for key in _LOCAL_SEG_X_KEYS:
            if key in out:
                out[key] = -_num(seg[key], f"{where}.{key}")
        return out
    if has_world:
        for key in ("x0_um", "x1_um", "xj_um"):
            if key in out:
                out[key] = 2.0 * tf.axis_um - _num(seg[key], f"{where}.{key}")
        if "side" in out:
            out["side"] = -int(seg["side"])
        return out
    return out


def mirror_keepout(ko: dict, axis_um: float, where: str = "keepout") -> dict:
    if not isinstance(ko, dict):
        raise FrameTransformError(f"{where}: 禁区须是对象")
    allowed = frozenset({"kind", "unit", "x0_um", "x1_um", "y0_um", "y1_um",
                         "margin_um", "x_range_expanded"})
    _reject_unknown_geometry(ko, allowed, where)
    out = copy.deepcopy(ko)
    has_x0, has_x1 = "x0_um" in ko, "x1_um" in ko
    if has_x0 != has_x1:
        raise FrameTransformError(f"{where}: x0_um/x1_um 必须同时给出")
    if has_x0:
        x0 = 2.0 * axis_um - _num(ko["x0_um"], f"{where}.x0_um")
        x1 = 2.0 * axis_um - _num(ko["x1_um"], f"{where}.x1_um")
        out["x0_um"], out["x1_um"] = min(x0, x1), max(x0, x1)
    if "x_range_expanded" in ko:
        a, b = ko["x_range_expanded"]
        lo, hi = sorted((2.0 * axis_um - _num(a, f"{where}.x_range_expanded[0]"),
                         2.0 * axis_um - _num(b, f"{where}.x_range_expanded[1]")))
        out["x_range_expanded"] = [lo, hi]
    return out


def mirror_bridge_span(span: dict, axis_um: float,
                       where: str = "bridge_span") -> dict:
    if not isinstance(span, dict):
        raise FrameTransformError(f"{where}: 桥跨度须是对象")
    primitive = span.get("primitive") or span.get("kind")
    common = {"primitive", "kind", "segment", "size_key", "unit",
              "trace_width_um", "trace_gap_um", "end_clear_um",
              "d_um", "R_um", "length_um", "width_um", "gap_um",
              "side", "sy", "y_um", "ring", "keepout"}
    if primitive == "bus":
        allowed = common | {"x0_um", "x1_um"}
        _reject_unknown_geometry(span, frozenset(allowed), where)
        out = copy.deepcopy(span)
        if ("x0_um" in span) != ("x1_um" in span):
            raise FrameTransformError(f"{where}: x0_um/x1_um 必须同时给出")
        if "x0_um" in span:
            a = 2.0 * axis_um - _num(span["x0_um"], f"{where}.x0_um")
            b = 2.0 * axis_um - _num(span["x1_um"], f"{where}.x1_um")
            out["x0_um"], out["x1_um"] = min(a, b), max(a, b)
        return out
    if primitive == "stub":
        allowed = common | {"xj_um"}
        _reject_unknown_geometry(span, frozenset(allowed), where)
        out = copy.deepcopy(span)
        if "xj_um" in span:
            out["xj_um"] = 2.0 * axis_um - _num(span["xj_um"], f"{where}.xj_um")
        if "side" in span:
            out["side"] = -int(span["side"])
        return out
    if primitive == "resonator":
        allowed = common
        _reject_unknown_geometry(span, frozenset(allowed), where)
        out = copy.deepcopy(span)
        if "ring" in span:
            out["ring"] = mirror_ring(span["ring"], axis_um, f"{where}.ring")
        if "keepout" in span:
            out["keepout"] = mirror_keepout(
                span["keepout"], axis_um, f"{where}.keepout")
        return out
    raise FrameTransformError(f"{where}: 未知桥跨度类型 {primitive!r}")


# =====================================================================
# 原生图元（参数层）
# =====================================================================

def _as_number(v):
    """数值或可解析的数值字符串 → float；其余（含变量表达式）→ None。"""
    if _is_num(v):
        return float(v)
    if isinstance(v, str):
        try:
            out = float(v)
        except ValueError:
            return None
        return out if math.isfinite(out) else None
    return None


def _expr_neg(v):
    n = _as_number(v)
    if n is not None:
        out = -n
        return 0.0 if abs(out) < 1e-12 else out
    if isinstance(v, str):
        return f"-({v})"
    raise FrameTransformError(f"原生图元参数须是数值或表达式，实际 {v!r}")


def _expr_sub(a, b):
    na, nb = _as_number(a), _as_number(b)
    if na is not None and nb is not None:
        out = na - nb
        return 0.0 if abs(out) < 1e-12 else out
    return f"({a}) - ({b})"


def _expr_add(a, b):
    na, nb = _as_number(a), _as_number(b)
    if na is not None and nb is not None:
        out = na + nb
        return 0.0 if abs(out) < 1e-12 else out
    return f"({a}) + ({b})"


def _mirror_prim_anchor(prim: dict, path_fn) -> None:
    anchor = prim.get("anchor")
    if anchor is None:
        return
    if not isinstance(anchor, dict):
        raise FrameTransformError(f"{prim.get('name')}: anchor 须是对象")
    path_fn(anchor)


def mirror_native_primitive(prim: dict) -> dict:
    """原生图元参数级的 ``x -> -x``。

    * rectangle：``origin.x' = -(origin.x + size.x)``，``size`` 不变；
    * box：同上，``z`` 不变；
    * arc：``center.x' = -center.x``，``start_deg' = 180 - start_deg``，
      ``sweep_deg' = -sweep_deg``；
    * polyline：``points[i].x' = -x``。
    """
    if not isinstance(prim, dict):
        raise FrameTransformError("原生图元须是对象")
    typ = prim.get("type")
    out = copy.deepcopy(prim)
    if typ in ("rectangle", "box"):
        origin, size = prim.get("origin"), prim.get("size")
        if not isinstance(origin, (list, tuple)) or not isinstance(size, (list, tuple)) \
                or len(origin) < 2 or len(size) < 1:
            raise FrameTransformError(f"{prim.get('name')}: {typ} 缺 origin/size")
        out["origin"] = list(origin)
        out["origin"][0] = _expr_neg(_expr_add(origin[0], size[0]))

        def _anchor(a, typ=typ, size=size):
            a["origin"] = list(a["origin"])
            a["origin"][0] = _expr_neg(_expr_add(a["origin"][0], size[0]))

        _mirror_prim_anchor(out, _anchor)
        return out
    if typ == "arc":
        center = prim.get("center")
        if not isinstance(center, (list, tuple)) or len(center) < 2:
            raise FrameTransformError(f"{prim.get('name')}: arc 缺 center")
        out["center"] = list(center)
        out["center"][0] = _expr_neg(center[0])
        out["start_deg"] = _expr_sub(180, prim["start_deg"])
        out["sweep_deg"] = _expr_neg(prim["sweep_deg"])

        def _anchor(a):
            a["center"] = list(a["center"])
            a["center"][0] = -float(a["center"][0])
            a["start_deg"] = 180.0 - float(a["start_deg"])
            a["sweep_deg"] = -float(a["sweep_deg"])

        _mirror_prim_anchor(out, _anchor)
        return out
    if typ == "circle":
        center = prim.get("center")
        if not isinstance(center, (list, tuple)) or len(center) < 2:
            raise FrameTransformError(f"{prim.get('name')}: circle 缺 center")
        out["center"] = list(center)
        out["center"][0] = _expr_neg(center[0])

        def _anchor(a):
            a["center"] = list(a["center"])
            a["center"][0] = -float(a["center"][0])

        _mirror_prim_anchor(out, _anchor)
        return out
    if typ == "polyline":
        pts = prim.get("points")
        if not isinstance(pts, (list, tuple)):
            raise FrameTransformError(f"{prim.get('name')}: polyline 缺 points")
        out["points"] = [_local_point(p, f"{prim.get('name')}.points[{i}]")
                         for i, p in enumerate(pts)]

        def _anchor(a):
            a["points"] = [_local_point(p, f"{prim.get('name')}.anchor.points[{i}]")
                           for i, p in enumerate(a["points"])]

        _mirror_prim_anchor(out, _anchor)
        return out
    raise FrameTransformError(f"未知原生图元类型 {typ!r}")


def mirror_native_recipe(rec: dict) -> dict:
    """原生配方：图元逐个变换，桥配方 ``duplicate.vector`` 的 x 取反。"""
    if not isinstance(rec, dict):
        raise FrameTransformError("原生配方须是对象")
    out = copy.deepcopy(rec)
    if "primitives" in rec:
        out["primitives"] = [mirror_native_primitive(p)
                             for p in rec.get("primitives") or []]
    dup = rec.get("duplicate")
    if isinstance(dup, dict) and isinstance(dup.get("vector"), (list, tuple)):
        vec = list(dup["vector"])
        vec[0] = _expr_neg(vec[0])
        out["duplicate"] = dict(dup, vector=vec)
    return out


# =====================================================================
# 复杂数据形状
# =====================================================================

def mirror_sheet(sheet: dict, where: str = "sheet") -> dict:
    if not isinstance(sheet, dict):
        raise FrameTransformError(f"{where}: sheet 须是对象")
    allowed = frozenset({"name", "member", "subtract", "segments", "rings"})
    _reject_unknown_geometry(sheet, allowed, where)
    out = copy.deepcopy(sheet)
    if "segments" in sheet:
        out["segments"] = [mirror_sheet_segment(s, f"{where}.segments[{i}]")
                           for i, s in enumerate(sheet.get("segments") or [])]
    if "rings" in sheet:
        out["rings"] = [mirror_local_ring(r, f"{where}.rings[{i}]")
                        for i, r in enumerate(sheet.get("rings") or [])]
    return out


def mirror_part(part, where: str = "part"):
    """``InstanceContribution.Part``：局部环 + 弧段。"""
    return replace(
        part,
        rings=[_mirror_local_rings([r], f"{where}.rings[{i}]")[0]
               for i, r in enumerate(part.rings)],
    )


def mirror_metal_face(face: dict, where: str = "metal_face") -> dict:
    """Flip Q 层金属面：图元参数级镜像 + 后倒角点 ``x -> -x``。"""
    if not isinstance(face, dict):
        raise FrameTransformError(f"{where}: 面须是对象")
    prims = face.get("primitives")
    if not isinstance(prims, (list, tuple)) or not prims:
        raise FrameTransformError(f"{where}: primitives 须是非空列表")
    out = copy.deepcopy(face)
    out["primitives"] = [mirror_native_primitive(p)
                         for p in prims]
    if "fillet_points" in face:
        pts = face["fillet_points"]
        if not isinstance(pts, (list, tuple)):
            raise FrameTransformError(f"{where}: fillet_points 须是列表")
        out["fillet_points"] = [_local_point(p, f"{where}.fillet_points[{i}]")
                                for i, p in enumerate(pts)]
    return out


def mirror_contribution(contrib, tf: FrameTransform):
    """把一个 ``InstanceContribution`` 烘焙成镜像后的贡献，返回新对象。"""
    if tf.op != "mirror_x":
        raise FrameTransformError(f"未实现的 frame.op {tf.op!r}")
    for key in contrib.extra:
        if key not in _KNOWN_INSTANCE_KEYS and _GEOMETRY_TOKEN_RE.search(key):
            raise FrameTransformError(
                f"{contrib.name}: extra 里无法变换的几何字段 {key!r}")
    if tf.representation == "keep_frame":
        if contrib.segments or contrib.declared_sheets or contrib.metal_primitives:
            raise FrameTransformError(
                f"{contrib.name}: keep_frame 只支持多边形组件，"
                "段式/原生图元须用 representation='frame'")
        return replace(
            contrib,
            keepouts=[mirror_keepout(k, tf.axis_um, f"{contrib.name}.keepouts[{i}]")
                      for i, k in enumerate(contrib.keepouts)],
            bridge_spans=[mirror_bridge_span(s, tf.axis_um,
                                             f"{contrib.name}.bridge_spans[{i}]")
                          for i, s in enumerate(contrib.bridge_spans)],
        )
    return replace(
        contrib,
        pos_x_um=2.0 * tf.axis_um - float(contrib.pos_x_um),
        orientation_deg=_neg_angle(contrib.orientation_deg),
        parts=[mirror_part(p, f"{contrib.name}.parts[{i}]")
               for i, p in enumerate(contrib.parts)],
        segments=[mirror_segment(s, tf, f"{contrib.name}.segments[{i}]")
                  for i, s in enumerate(contrib.segments)],
        declared_sheets=[mirror_sheet(s, f"{contrib.name}.sheets[{i}]")
                         for i, s in enumerate(contrib.declared_sheets)],
        metal_primitives=[mirror_metal_face(
                              f, f"{contrib.name}.metal_primitives[{i}]")
                          for i, f in enumerate(contrib.metal_primitives)],
        keepouts=[mirror_keepout(k, tf.axis_um, f"{contrib.name}.keepouts[{i}]")
                  for i, k in enumerate(contrib.keepouts)],
        bridge_spans=[mirror_bridge_span(s, tf.axis_um,
                                         f"{contrib.name}.bridge_spans[{i}]")
                      for i, s in enumerate(contrib.bridge_spans)],
    )


def _mirror_instance_local_parts(inst: dict, tf: FrameTransform) -> dict:
    out = copy.deepcopy(inst)
    if "local_contours" in inst:
        rows = []
        for i, row in enumerate(inst.get("local_contours") or []):
            if not isinstance(row, dict):
                raise FrameTransformError(f"{inst.get('name')}.local_contours[{i}] 不是对象")
            item = dict(row)
            item["local_rings"] = _mirror_local_rings(
                row.get("local_rings") or [],
                f"{inst.get('name')}.local_contours[{i}].local_rings")
            rows.append(item)
        out["local_contours"] = rows
    if "metal_primitives" in inst:
        out["metal_primitives"] = [
            mirror_metal_face(face,
                              f"{inst.get('name')}.metal_primitives[{i}]")
            for i, face in enumerate(inst.get("metal_primitives") or [])]
    if "segments" in inst:
        out["segments"] = [mirror_segment(s, tf,
                                          f"{inst.get('name')}.segments[{i}]")
                           for i, s in enumerate(inst.get("segments") or [])]
    if "sheets" in inst:
        out["sheets"] = [mirror_sheet(s, f"{inst.get('name')}.sheets[{i}]")
                         for i, s in enumerate(inst.get("sheets") or [])]
    return out


def mirror_instance(inst: dict, tf: FrameTransform,
                    frame: tuple[float, float, float] | None = None) -> dict:
    """把一个网表实例 dict 烘焙成镜像后的实例。

    ``frame`` 只在 ``keep_frame`` 表示下需要，用来把世界竖线落到实例
    局部坐标：``(orientation_deg, pos_x_um, pos_y_um)``。
    """
    if not isinstance(inst, dict):
        raise FrameTransformError("实例须是对象")
    name = inst.get("name", "?")
    _reject_unknown_geometry(inst, _KNOWN_INSTANCE_KEYS, str(name))
    if tf.representation == "keep_frame":
        if frame is None:
            frame = (float(inst.get("orientation_deg", 0.0)),
                     float(inst.get("pos_x_um", 0.0)),
                     float(inst.get("pos_y_um", 0.0)))
        out = _mirror_instance_keep_frame(inst, tf, frame)
        return out
    out = _mirror_instance_local_parts(inst, tf)
    out["pos_x_um"] = 2.0 * tf.axis_um - float(inst.get("pos_x_um", 0.0))
    out["orientation_deg"] = _neg_angle(inst.get("orientation_deg", 0.0))
    return out


def _mirror_instance_keep_frame(inst: dict, tf: FrameTransform,
                                frame: tuple[float, float, float]) -> dict:
    """旧兼容：帧不变，局部点关于世界竖线的局部像做反射。"""
    if inst.get("segments") or inst.get("sheets") or inst.get("metal_primitives"):
        raise FrameTransformError(
            f"{inst.get('name')}: keep_frame 只支持 local_contours")
    ang, ox, oy = (float(v) for v in frame)
    axis = tf.axis_um
    th = math.radians(ang)
    # 世界竖线 x=axis 在局部坐标里的像：过 q0、方向 d。
    c, s = math.cos(-th), math.sin(-th)
    q0 = ((axis - ox) * c - (0.0 - oy) * s,
          (axis - ox) * s + (0.0 - oy) * c)
    d = (math.sin(th), math.cos(th))
    out = copy.deepcopy(inst)
    rows = []
    for i, row in enumerate(inst.get("local_contours") or []):
        item = dict(row)
        rings = []
        for j, ring in enumerate(row.get("local_rings") or []):
            item_ring = dict(ring)
            item_ring["exterior"] = [
                [round(v, 6) for v in _reflect_point_line(p, q0, d)]
                for p in ring.get("exterior") or []]
            item_ring["holes"] = [
                [[round(v, 6) for v in _reflect_point_line(p, q0, d)]
                 for p in h]
                for h in ring.get("holes") or []]
            if "arc_segments" in ring:
                item_ring["arc_segments"] = _reflect_ring_arcs(
                    ring["arc_segments"], q0, d)
            if "hole_arc_segments" in ring:
                item_ring["hole_arc_segments"] = [
                    _reflect_ring_arcs(h, q0, d)
                    for h in ring["hole_arc_segments"]]
            rings.append(item_ring)
        item["local_rings"] = rings
        rows.append(item)
    out["local_contours"] = rows
    return out


def _reflect_ring_arcs(segs, q0, d):
    if segs is None:
        return None
    out = []
    for seg in segs or []:
        if seg.get("kind") == "line":
            item = copy.deepcopy(seg)
            item["p0"] = _reflect_point_line(seg["p0"], q0, d)
            item["p1"] = _reflect_point_line(seg["p1"], q0, d)
            out.append(item)
        elif seg.get("kind") == "arc":
            item = copy.deepcopy(seg)
            item["p0"] = _reflect_point_line(seg["p0"], q0, d)
            item["p1"] = _reflect_point_line(seg["p1"], q0, d)
            arc = _reflect_arc_line(seg, q0, d, "arc")
            item["c"], item["a0"], item["a1"], item["ccw"] = (
                arc["c"], arc["a0"], arc["a1"], arc["ccw"])
            out.append(item)
        else:
            raise FrameTransformError(f"未知 arc_segments.kind {seg.get('kind')!r}")
    return out


def mirror_decl_geometry(decl: dict, tf: FrameTransform) -> dict:
    """变换声明里的端口公式与特征点（实例局部坐标）。

    ``keepouts`` / ``bridge_spans`` 是世界数据，由贡献层统一变换；
    这里不重复处理。``keep_frame`` 只用于旧 FlipUnit（无端口/特征），
    遇到这两类字段直接报错，不猜测一个非轴对齐的端口方向。
    """
    if not isinstance(decl, dict):
        raise FrameTransformError("声明须是对象")
    contributor = decl.get("contributor")
    if contributor is not None and contributor not in ("polygon", "segments"):
        raise FrameTransformError(f"未知 contributor {contributor!r}")
    if tf.representation == "keep_frame" and (decl.get("ports") or decl.get("features")):
        raise FrameTransformError(
            "keep_frame 不支持端口/特征（反射后不再轴对齐）；"
            "请用 representation='frame'")
    out = dict(decl)
    if "ports" in decl:
        ports = []
        for i, port in enumerate(decl.get("ports") or []):
            if not isinstance(port, dict) or not isinstance(port.get("formula"), dict):
                raise FrameTransformError(f"ports[{i}]: 缺 formula")
            f = dict(port["formula"])
            f["x_end_um"] = -_num(f["x_end_um"], f"ports[{i}].formula.x_end_um")
            f["orientation"] = -int(f.get("orientation", 1))
            ports.append(dict(port, formula=f))
        out["ports"] = ports
    if "features" in decl:
        feats = []
        for i, feat in enumerate(decl.get("features") or []):
            if not isinstance(feat, dict) or not isinstance(feat.get("xy"), (list, tuple)):
                raise FrameTransformError(f"features[{i}]: 缺 xy")
            item = dict(feat)
            item["xy"] = _local_point(feat["xy"], f"features[{i}].xy")
            feats.append(item)
        out["features"] = feats
    return out


def mirror_shapely_x(geom, axis_um: float):
    """世界坐标 Shapely 几何的 ``x -> 2*axis - x``（旧 keep_frame 用）。"""
    from shapely import affinity
    return affinity.scale(geom, xfact=-1.0, yfact=1.0,
                          origin=(axis_um * 1e-3, 0.0))
