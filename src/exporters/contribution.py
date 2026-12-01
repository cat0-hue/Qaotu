# -*- coding: utf-8 -*-
"""组件→网表实例的贡献层（P3a/P3b）。

``polygon_contribution`` 负责 Cbit / FlipUnit / QubitMoat 这类
``qgeometry_table("poly")`` 组件的几何工作：世界坐标转实例局部坐标、
金属环卫生与弧拟合、逐行拆成 ``Part``。``pf_contribution`` 与
``resonator_contribution`` 负责 PurcellFilter / MeanderHanger 的构造段
与参数，``segments`` 与 ``parts`` 同为实例的一等字段。``to_instance``
按 kind 序列化成 v1 网表的实例 dict，键与顺序与旧的 netlist 函数一致。

枚举由装配层在 ``QComponent.metadata["qaotu"]`` 里声明，``netlist.export_netlist``
按声明分派到本模块；它不再解析实例名。本模块不改变任何输出字段的语义，
渲染端只消费序列化结果。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .. import spec
from ..toolbox_metal import bridges as BR
from ..toolbox_metal import cpw


@dataclass
class Part:
    """qgeometry 表的一行：一个金属或负片轮廓，已转成实例局部坐标。"""

    row: str
    subtract: bool
    rings: list[dict] = field(default_factory=list)


#: 从构造段而非多边形轮廓序列化的 kind。
SEGMENT_KINDS = frozenset({"purcell_filter", "meander_hanger"})


def _truthy(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in {"1", "true", "yes", "on"}
    return bool(v)


@dataclass
class InstanceContribution:
    """一个组件贡献给网表的一个实例，未序列化。

    多边形组件填 ``parts``，构造段组件填 ``segments``；另一侧保持空。
    其余按 kind 的标量参数放 ``extra``（插入顺序即序列化顺序）。
    """

    name: str
    kind: str
    chip: str
    layer: str
    z_um: float
    pos_x_um: float
    pos_y_um: float
    orientation_deg: float
    already_radiused: list[str] | bool
    parts: list[Part]
    segments: list[dict] = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    #: 合并负片组名；Q 层按单元一组，其余按芯片一组（渲染端 --keep-etch 同粒度）。
    etch_group: str = ""
    #: 该组件声明的耦合禁区（原 ``_keepouts`` 的逐单元条目）。
    keepouts: list[dict] = field(default_factory=list)
    #: 该组件声明的桥跨度（总线 / 支节 / 谐振器），由导出端通用解析器排桥。
    bridge_spans: list[dict] = field(default_factory=list)
    #: 桥尺寸槽：``size_key -> (w_um, gap_um)``，解析器据此算 ``BR.size_of``。
    bridge_sizes: dict = field(default_factory=dict)


def etch_group_for(chip: str, layer: str, unit) -> str:
    """负片合并组：组名由芯片/层/单元声明决定，不解析实例名。"""
    if layer == "Q" and unit is not None:
        return f"etch_{chip}_u{int(unit)}"
    return f"etch_{chip}"


def polygon_contribution(design, comp, name: str, kind: str,
                         already_radiused, unit=None) -> InstanceContribution:
    """执行旧 ``_polygon_instance`` 的几何工作，返回贡献记录。"""
    from . import netlist as nl

    ox = nl._um(design, comp.options.pos_x)
    oy = nl._um(design, comp.options.pos_y)
    ang = nl._orient_deg(comp)
    chip = str(comp.options.chip)
    # 内置 kind 走 shared（严格共边门禁），导入组件走 free；metadata 可覆盖。
    policy = nl.fit_policy_for(
        kind, (getattr(comp, "metadata", None) or {}).get("qaotu"))
    parts = []
    for _, row in comp.qgeometry_table("poly").iterrows():
        is_metal = not bool(row["subtract"])
        local_rings = []
        for ringinfo in nl._rings_um(row.geometry):
            lr = {
                "exterior": nl._world_to_local_ring(ringinfo["exterior"], ox, oy, ang),
                "holes": [nl._world_to_local_ring(h, ox, oy, ang)
                          for h in ringinfo["holes"]],
            }
            if is_metal:
                # 只给金属轮廓写弧段；负片与合并负片走原路径。
                # 在卫生后的点列上拟合，渲染端实际建的就是这份几何。
                ext_clean = nl._hygienic_metal_ring(lr["exterior"])
                ext_arcs = (nl._fit_ring_arcs(ext_clean, policy)
                            if ext_clean else None)
                if ext_arcs:
                    lr["arc_segments"] = ext_arcs
                if lr["holes"]:
                    hole_arcs = []
                    for h in lr["holes"]:
                        hclean = nl._hygienic_metal_ring(h)
                        hole_arcs.append(nl._fit_ring_arcs(hclean, policy)
                                         if hclean else None)
                    if any(hole_arcs):
                        # 与 holes 逐项对齐；没有弧的孔为 None，渲染端回落点列。
                        lr["hole_arc_segments"] = hole_arcs
            local_rings.append(lr)
        parts.append(Part(row=str(row["name"]), subtract=bool(row["subtract"]),
                          rings=local_rings))
    layer = ("Q" if "Q" in chip or "Flip" in chip
             or kind in ("flip_unit", "qubit_moat") else "C")
    contrib = InstanceContribution(
        name=name,
        kind=kind,
        chip=chip,
        layer=layer,
        z_um=nl._chip_z_um(design, chip),
        pos_x_um=ox,
        pos_y_um=oy,
        orientation_deg=ang,
        already_radiused=already_radiused,
        parts=parts,
        etch_group=etch_group_for(chip, layer, unit),
    )
    if kind == "cbit":
        contrib.extra["object_name"] = name
        contrib.extra["neck_fillet_um"] = nl._opt_um(design, comp, "neck_fillet")
        # 渲染端算 Cbit 脖子–圆盘缝 C/D 角（特征类 cbit_gap_CD）用的参数
        for key in ("r_pad", "feed_width", "gap"):
            contrib.extra[f"{key}_um"] = nl._opt_um(design, comp, key)
    return contrib


def pf_contribution(design, comp, name: str) -> InstanceContribution:
    """把旧 ``_pf_instance`` 的计算搬进贡献记录（参数与段原样）。"""
    from . import netlist as nl

    pf = comp
    Lb = nl._um(design, pf.options.L_bus)
    Le = nl._um(design, pf.options.L_ext)
    w = nl._um(design, pf.options.w)
    gb = nl._um(design, pf.options.gap_bus)
    ws = nl._um(design, pf.options.w_stub)
    gs = nl._um(design, pf.options.gap_stub)
    d = nl._um(design, pf.options.d)
    R = nl._um(design, pf.options.R)
    n = int(pf.options.n_stubs)
    off = nl._opt_um(design, pf, "stub_offset", 0.0) or 0.0
    L1 = nl._um(design, pf.options.L1)
    L2 = nl._um(design, pf.options.L2) if "L2" in pf.options else L1
    L3 = nl._um(design, pf.options.L3) if "L3" in pf.options else L1
    L4 = nl._um(design, pf.options.L4) if "L4" in pf.options else L2
    from ..qlibrary.purcell_filter import stub_layout
    lay = stub_layout(Lb, L1, L2, L3, L4, off, n)
    xj1, xj2 = -0.5 * Lb, 0.5 * Lb
    xl, xr = xj1 - Le, xj2 + Le
    segments = [
        {"id": "feed_L", "kind": "straight", "role": "bus",
         "x0_um": xl, "x1_um": xj1, "y_um": 0.0,
         "width_um": w, "gap_um": gb, "already_radiused": False},
        {"id": "feed_M", "kind": "straight", "role": "bus",
         "x0_um": xj1, "x1_um": xj2, "y_um": 0.0,
         "width_um": w, "gap_um": gb, "already_radiused": False},
        {"id": "feed_R", "kind": "straight", "role": "bus",
         "x0_um": xj2, "x1_um": xr, "y_um": 0.0,
         "width_um": w, "gap_um": gb, "already_radiused": False},
    ]
    for i, (xj, side, sy, length) in enumerate(lay):
        segments.append({
            "id": f"stub{i + 1}",
            "kind": "stub",
            "role": "stub",
            "xj_um": xj,
            "length_um": length,
            "side": int(side),
            "sy": int(sy),
            "d_um": d,
            "R_um": R,
            "width_um": ws,
            "gap_um": gs,
            "butt_join": "bus_edge",
            "already_radiused": ["pf_stub_R"],  # 支节自身 R
        })
    key_bus = BR.pick_size(w + 2 * gb)
    key_stub = BR.pick_size(ws + 2 * gs)
    spans = []
    for seg in segments:
        if seg["role"] == "bus":
            spans.append({"kind": "bus", "segment": seg["id"],
                          "x0_um": seg["x0_um"], "x1_um": seg["x1_um"],
                          "size_key": key_bus})
        elif seg["role"] == "stub":
            spans.append({"kind": "stub", "segment": seg["id"],
                          "xj_um": seg["xj_um"], "side": seg["side"],
                          "sy": seg["sy"], "length_um": seg["length_um"],
                          "d_um": seg["d_um"], "R_um": seg["R_um"],
                          "size_key": key_stub})
    return InstanceContribution(
        name=name,
        kind="purcell_filter",
        chip=str(pf.options.chip),
        layer="C",
        z_um=nl._chip_z_um(design, str(pf.options.chip)),
        pos_x_um=nl._opt_um(design, pf, "pos_x", 0.0) or 0.0,
        pos_y_um=nl._opt_um(design, pf, "pos_y", 0.0) or 0.0,
        orientation_deg=nl._orient_deg(pf),
        already_radiused=["pf_stub_R"],
        parts=[],
        segments=segments,
        extra={
            "object_name": name,
            "L_bus_um": Lb,
            "L_ext_um": Le,
            "w_um": w,
            "gap_bus_um": gb,
            "w_stub_um": ws,
            "gap_stub_um": gs,
            "d_um": d,
            "R_um": R,
            "n_stubs": n,
            "stub_offset_um": off,
            "L1_um": L1, "L2_um": L2, "L3_um": L3, "L4_um": L4,
        },
        etch_group=etch_group_for(str(pf.options.chip), "C", None),
        bridge_spans=spans,
        bridge_sizes={key_bus: (w, gb), key_stub: (ws, gs)},
    )


def _trace_ring_um(comp):
    """组件 ``trace`` 金属行的外环（世界坐标，µm）；没有则 None。"""
    table = comp.qgeometry_table("poly")
    if table is None:
        return None
    for _, row in table.iterrows():
        if str(row["name"]) == "trace" and not bool(row["subtract"]):
            return [(float(x) * 1e3, float(y) * 1e3)
                    for x, y in row.geometry.exterior.coords]
    return None


def resonator_contribution(design, comp, name: str,
                           unit=None) -> InstanceContribution:
    """把旧 ``_resonator_instance`` 的计算搬进贡献记录（参数与段原样）。"""
    from . import netlist as nl

    res = comp
    ox = nl._um(design, res.options.pos_x)
    oy = nl._um(design, res.options.pos_y)
    ang = nl._orient_deg(res)
    cl = nl._um(design, res.options.coupling_length)
    arm = nl._um(design, res.options.arm_length)
    n_arms = int(float(res.options.n_arms))
    pitch = nl._um(design, res.options.pitch)
    fillet = nl._um(design, res.options.fillet) if "fillet" in res.options else nl._um(
        design, spec.TURN_FILLET)
    first_gap = (nl._um(design, res.options.first_turn_gap)
                 if "first_turn_gap" in res.options
                 else nl._um(design, spec.FIRST_TURN_GAP))
    last_extra = (nl._um(design, res.options.last_arm_extra)
                  if "last_arm_extra" in res.options
                  else nl._um(design, spec.RES_END_EXTENSION))
    w = nl._um(design, res.options.trace_width)
    g = nl._um(design, res.options.trace_gap)
    bw = nl._um(design, res.options.bus_width)
    bg = nl._um(design, res.options.bus_gap)
    # 局部 µm（源层几何，已含 25 µm 转弯半径政策）
    y_top = -0.5 * bw
    yc = y_top - bg - 0.5 * w
    x0, x1 = -0.5 * cl, +0.5 * cl
    xl = x1 - arm
    segments = [{
        "id": "coupling",
        "kind": "straight",
        "role": "coupling",
        "x0_local_um": x0, "x1_local_um": x1, "y_local_um": yc,
        "width_um": w, "gap_um": g,
        # 耦合段承载 23° 尖角与短接端：按特征判，不整段排除
        "already_radiused": False,
    }]
    cur_x = x1
    for k in range(1, n_arms + 1):
        y = yc - (first_gap + (k - 1) * pitch)
        x_start, x_end = cur_x, (xl if k % 2 == 1 else x1)
        if k == n_arms and last_extra:
            # 末段在臂远端再延长 last_arm_extra（方向沿当前臂）
            sign = 1.0 if x_end >= x_start else -1.0
            # 与源一致：先走到臂端，再沿最后一段方向延长
            x_end = x_end + (1.0 if (xl if k % 2 == 1 else x1) >= cur_x else -1.0) * 0
            # last extra is applied after the last arm point, along last segment dir
            direction = 1.0 if x_end - x_start >= 0 else -1.0
            # In hanger: last points go to cur_x after append, then extra along last dir
            # last dir is from (cur_x_before_update, y) to (new cur_x, y)
            direction = 1.0 if (xl if k % 2 == 1 else x1) - cur_x >= 0 else -1.0
            x_end = (xl if k % 2 == 1 else x1) + direction * last_extra
        segments.append({
            "id": f"res_run{k - 1}",
            "kind": "straight",
            "role": "arm",
            "index": k - 1,
            "x0_local_um": cur_x,
            "x1_local_um": x_end,
            "y_local_um": y,
            "width_um": w, "gap_um": g,
            "already_radiused": ["turn_fillet_25um"],
        })
        cur_x = xl if k % 2 == 1 else x1

    margin = float(spec.BRIDGE_KEEPOUT_MARGIN_UM)
    kyc = -(0.5 * bw + 0.5 * bg + 0.5 * w)
    kx0, kx1 = ox - 0.5 * cl, ox + 0.5 * cl
    ky0, ky1 = kyc - 0.5 * w - bg, 0.5 * bw + bg
    keepout = {
        "kind": "coupling",
        "unit": unit,
        "x0_um": kx0,
        "x1_um": kx1,
        "y0_um": ky0,
        "y1_um": ky1,
        "margin_um": margin,
        "x_range_expanded": [kx0 - margin, kx1 + margin],
    }
    span = {
        "kind": "resonator",
        "unit": unit,
        "ring": _trace_ring_um(res),
        "trace_width_um": w,
        "trace_gap_um": g,
        "end_clear_um": float(spec.BRIDGE_END_CLEAR_RES_UM),
        "keepout": keepout,
    }
    return InstanceContribution(
        name=name,
        kind="meander_hanger",
        chip=str(res.options.chip),
        layer="C",
        z_um=nl._chip_z_um(design, str(res.options.chip)),
        pos_x_um=ox,
        pos_y_um=oy,
        orientation_deg=ang,
        already_radiused=["turn_fillet_25um"],
        parts=[],
        segments=segments,
        extra={
            "object_name": f"trace_{name}",
            "coupling_length_um": cl,
            "arm_length_um": arm,
            "n_arms": n_arms,
            "pitch_um": pitch,
            "fillet_um": fillet,
            "first_turn_gap_um": first_gap,
            "last_arm_extra_um": last_extra,
            "trace_width_um": w,
            "trace_gap_um": g,
            "bus_width_um": bw,
            "bus_gap_um": bg,
            # 渲染端构造缝/端头需要的拓扑开关（源层 MeanderHanger 选项原样搬过来）
            "termination": str(res.options.get("termination", "open")),
            "ground_short": _truthy(res.options.get("ground_short", True)),
            "pin_overlap_um": nl._opt_um(design, res, "pin_overlap", 0.0) or 0.0,
            "mirror": _truthy(res.options.get("mirror", False)),
        },
        etch_group=etch_group_for(str(res.options.chip), "C", None),
        keepouts=[keepout],
        bridge_spans=[span],
        bridge_sizes={BR.pick_size(w + 2 * g): (w, g)},
    )


def _segment_instance(contrib: InstanceContribution) -> dict:
    """构造段组件的 dict：``object_name`` 紧跟 ``kind``，参数在倒角/段之前。"""
    inst = {
        "name": contrib.name,
        "kind": contrib.kind,
        "object_name": contrib.extra["object_name"],
        "chip": contrib.chip,
        "layer": contrib.layer,
        "etch_group": contrib.etch_group,
        "z_um": contrib.z_um,
        "pos_x_um": contrib.pos_x_um,
        "pos_y_um": contrib.pos_y_um,
        "orientation_deg": contrib.orientation_deg,
    }
    for key, value in contrib.extra.items():
        if key != "object_name":
            inst[key] = value
    inst["already_radiused"] = contrib.already_radiused
    inst["segments"] = list(contrib.segments)
    return inst


def segment_sheets(inst: dict) -> list[dict]:
    """PF / 谐振器实例的图元配方：渲染端可直接逐张建面。

    返回 ``[{name, member, subtract, segments}]``，命名与旧渲染
    ``construct_sheets`` 完全一致；``member`` 是被 unite / 合并组引用的名字，
    负片为 ``None``。``segments`` 是渲染端 ``add_polyline_segments`` 直接吃的
    段列表（直线 + 圆弧，µm，实例局部坐标）。几何来自 ``toolbox_metal.cpw``，
    与 ``out/build_hfss`` 的 bare-``out/`` 副本由测试逐点钉住。
    """
    kind = inst.get("kind")
    name = inst["name"]
    if kind == "purcell_filter":
        sheets = [
            {"name": f"bus_{name}", "member": "bus", "subtract": False,
             "segments": cpw.pf_bus_segments(inst, False)},
            {"name": f"gap_bus_{name}", "member": None, "subtract": True,
             "segments": cpw.pf_bus_segments(inst, True)},
        ]
        for seg in inst.get("segments") or []:
            if seg.get("role") != "stub":
                continue
            sid = seg["id"]
            sheets.append({"name": f"{sid}_{name}", "member": sid, "subtract": False,
                           "segments": cpw.pf_stub_segments(inst, seg, False)})
            sheets.append({"name": f"gap_{sid}_{name}", "member": None, "subtract": True,
                           "segments": cpw.pf_stub_segments(inst, seg, True)})
        return sheets
    if kind == "meander_hanger":
        obj = inst.get("object_name") or f"trace_{name}"
        return [
            {"name": obj, "member": name, "subtract": False,
             "segments": cpw.resonator_segments(inst, False)},
            {"name": f"cut_{name}", "member": None, "subtract": True,
             "segments": cpw.resonator_segments(inst, True)},
        ]
    raise ValueError(f"{name}: kind={kind} 没有构造段配方")


# ---------------- 倒角特征点（网表顶层 features） ----------------
# 与旧渲染端 build_hfss.feature_fillet_targets 的按 kind 计算逐点一致：
# 坐标是世界坐标，保留 6 位小数；``owner`` 为实例名，PF 支节用 stub id。

def _world_feature(inst: dict, cls: str, owner: str, local_xy) -> dict:
    ang, ox, oy = cpw._inst_frame(inst)
    x, y = cpw.transform_points([local_xy], ang, ox, oy)[0]
    return {"class": cls, "owner": owner, "chip": inst.get("chip", "C_chip"),
            "xy": [round(x, 6), round(y, 6)]}


def resonator_features(inst: dict, classes) -> list[dict]:
    """谐振器特征点：短接端 2 点 + 23° 尖角 1 点。"""
    return [_world_feature(inst, cls, inst["name"], local)
            for cls, local in cpw.resonator_feature_points(inst, classes)]


def pf_features(inst: dict, classes) -> list[dict]:
    """PF 特征点：每根支节的末端 2 点、T 结 A/B 2 点、基部 C/D 2 点。"""
    out = []
    for seg in inst.get("segments") or []:
        if seg.get("role") != "stub":
            continue
        out.extend(_world_feature(inst, cls, seg["id"], local)
                   for cls, local in cpw.pf_stub_feature_points(inst, seg, classes))
    return out


def cbit_features(inst: dict, classes) -> list[dict]:
    """Cbit 特征点：脖子圆盘缝 C/D 两角，仍按 cbit 实例参数算。"""
    if classes is not None and "cbit_gap_CD" not in classes:
        return []
    r_pad, fw, gap = (inst.get("r_pad_um"), inst.get("feed_width_um"),
                      inst.get("gap_um"))
    if None in (r_pad, fw, gap):
        raise ValueError(f"{inst['name']}: 网表缺 r_pad_um/feed_width_um/gap_um，"
                         "算不出 C/D 角")
    hg = 0.5 * float(fw) + float(gap)
    yg = -math.sqrt(max((float(r_pad) + float(gap)) ** 2 - hg * hg, 0.0))
    return [_world_feature(inst, "cbit_gap_CD", inst["name"], (sx * hg, yg))
            for sx in (-1, 1)]


def instance_features(inst: dict, classes) -> list[dict]:
    """一个实例贡献的特征点；无特征的 kind 返回空。"""
    kind = inst.get("kind")
    if kind == "purcell_filter":
        return pf_features(inst, classes)
    if kind == "meander_hanger":
        return resonator_features(inst, classes)
    if kind == "cbit":
        return cbit_features(inst, classes)
    return []


def to_instance(contrib: InstanceContribution) -> dict:
    """序列化成 v1 实例 dict；键与顺序与旧实现按 kind 逐一相同。"""
    if contrib.kind in SEGMENT_KINDS:
        return _segment_instance(contrib)
    inst = {
        "name": contrib.name,
        "kind": contrib.kind,
        "chip": contrib.chip,
        "layer": contrib.layer,
        "etch_group": contrib.etch_group,
        "z_um": contrib.z_um,
        "pos_x_um": contrib.pos_x_um,
        "pos_y_um": contrib.pos_y_um,
        "orientation_deg": contrib.orientation_deg,
        "already_radiused": contrib.already_radiused,
        "local_contours": [
            {"row": p.row, "subtract": p.subtract, "local_rings": p.rings}
            for p in contrib.parts
        ],
        "segments": list(contrib.segments),
    }
    inst.update(contrib.extra)
    return inst
