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


#: 段式实例的图元配方注册表；新器件只能引用已注册配方或自带 sheets。
SEGMENT_RECIPES = frozenset({"cpw.purcell_filter", "cpw.meander_hanger",
                             "declared"})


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
    #: 新段式器件自带的图元配方；内置 PF/谐振器仍由 ``segment_sheets`` 生成。
    declared_sheets: list = field(default_factory=list)
    #: Flip Q 层金属的原生图元面（opt-in）。每面含 row/primitives/fillet。
    metal_primitives: list[dict] = field(default_factory=list)


def etch_group_for(chip: str, layer: str, unit) -> str:
    """负片合并组：组名由芯片/层/单元声明决定，不解析实例名。"""
    if layer == "Q" and unit is not None:
        return f"etch_{chip}_u{int(unit)}"
    return f"etch_{chip}"


def _flip_metal_faces(design, comp) -> list[dict]:
    """从 FlipUnit 实例选项算 Q 层金属图元面（局部坐标，µm）。

    几何参数只读组件选项；与 ``qlibrary/flip_q.py`` 的构造顺序一致。
    面只存局部图元/倒角点；``<实例>.<行名>`` 的 member 由渲染端派生，
    保证 replica 成员逐字段一致。
    """
    from . import netlist as nl
    from ..toolbox_metal import flip_sector_recipe as FS

    faces = FS.flip_faces(
        radius_Q=nl._opt_um(design, comp, "radius_Q"),
        deg_Q=float(comp.options["deg_Q"]),
        W_JJ=nl._opt_um(design, comp, "W_JJ"),
        gap_Q_C=nl._opt_um(design, comp, "gap_Q_C"),
        W_C1=nl._opt_um(design, comp, "W_C1"),
        gap_50um=nl._opt_um(design, comp, "gap_50um"),
        sub_Q=nl._opt_um(design, comp, "sub_Q"),
        deg_Q_C=float(comp.options["deg_Q_C"]),
        fillet_um=nl._opt_um(design, comp, "fillet"),
        with_couplers=_truthy(comp.options.get("with_couplers", True)),
    )
    return faces


def polygon_contribution_from_decl(design, comp, name: str, decl: dict,
                                   unit=None, already_radiused=None,
                                   metal_recipe=None
                                   ) -> InstanceContribution:
    """执行多边形组件的几何工作，返回贡献记录（不认 kind）。"""
    from . import netlist as nl
    from ..toolbox_metal import frame_transform as FT

    ox = nl._um(design, comp.options.pos_x)
    oy = nl._um(design, comp.options.pos_y)
    ang = nl._orient_deg(comp)
    chip = str(comp.options.chip)
    kind = str(decl.get("label") or name)
    policy = nl.fit_policy_for_decl(decl)
    tf = FT.from_meta(decl)
    legacy_mirror = (tf is not None and tf.representation == "keep_frame")
    metal_faces = []
    metal_rows = set()
    if metal_recipe == "flip_sectors":
        try:
            metal_faces = _flip_metal_faces(design, comp)
        except (KeyError, TypeError, ValueError):
            # 声明为 flip_unit 但不是 FlipUnit 选项集（如 TransmonStar）：
            # 没有图元配方所需参数时回到普通多边形贡献，不中断导出。
            metal_faces = []
        metal_rows = {str(face["row"]) for face in metal_faces}
    elif metal_recipe not in (None, ""):
        raise ValueError(f"{name}: 未注册的金属图元配方 {metal_recipe!r}")
    parts = []
    for _, row in comp.qgeometry_table("poly").iterrows():
        is_metal = not bool(row["subtract"])
        if is_metal and str(row["name"]) in metal_rows:
            # 该行由原生图元面替代；不得同时留下轮廓，避免重复建面。
            continue
        geom = row.geometry
        if legacy_mirror:
            # 旧 FlipUnit 兼容路径：先在**世界坐标**做与 mirror_component_x
            # 完全相同的 Shapely 镜像，再走原来的世界→局部转换，保证
            # 默认网表逐字节不变。新路径（frame）在 mirror_contribution 里
            # 对局部环做 x -> -x。
            geom = FT.mirror_shapely_x(geom, tf.axis_um)
        local_rings = []
        for ringinfo in nl._rings_um(geom):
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
    layer = decl.get("plane") or ("Q" if "Q" in chip or "Flip" in chip else "C")
    extra_recipe = decl.get("extra_recipe")
    if already_radiused is None:
        already_radiused = ["cbit_neck_AB"] if extra_recipe == "cbit" else False
    etch = decl.get("etch") or {}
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
        etch_group=etch.get("group") or etch_group_for(chip, layer, unit),
        metal_primitives=metal_faces,
    )
    if extra_recipe == "cbit":
        contrib.extra["object_name"] = name
        contrib.extra["neck_fillet_um"] = nl._opt_um(design, comp, "neck_fillet")
        # 渲染端算 Cbit 脖子–圆盘缝 C/D 角（特征类 cbit_gap_CD）与
        # bar/圆凹角（cbit_bar_circle_concave）用的参数。
        for key in ("r_pad", "feed_width", "gap", "bar_width"):
            contrib.extra[f"{key}_um"] = nl._opt_um(design, comp, key)
    for key, value in (decl.get("extra") or {}).items():
        contrib.extra.setdefault(key, value)
    return contrib


def polygon_contribution(design, comp, name: str, kind: str,
                         already_radiused, unit=None) -> InstanceContribution:
    """旧签名兼容：``kind`` 只用来构造一份等价声明。"""
    from .declarations import legacy_decl
    decl = legacy_decl(kind, unit, name)
    return polygon_contribution_from_decl(
        design, comp, name, decl, unit=unit,
        already_radiused=already_radiused)


def pf_contribution_from_decl(design, comp, name: str, decl: dict
                              ) -> InstanceContribution:
    """把总线 + 支节的构造段写进贡献记录（配方 ``cpw.purcell_filter``）。"""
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
            spans.append({"primitive": "bus", "segment": seg["id"],
                          "x0_um": seg["x0_um"], "x1_um": seg["x1_um"],
                          "size_key": key_bus})
        elif seg["role"] == "stub":
            spans.append({"primitive": "stub", "segment": seg["id"],
                          "xj_um": seg["xj_um"], "side": seg["side"],
                          "sy": seg["sy"], "length_um": seg["length_um"],
                          "d_um": seg["d_um"], "R_um": seg["R_um"],
                          "size_key": key_stub})
    _layer = decl.get("plane") or "C"
    _etch = decl.get("etch") or {}
    return InstanceContribution(
        name=name,
        kind=str(decl.get("label") or name),
        chip=str(pf.options.chip),
        layer=_layer,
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
        etch_group=(_etch.get("group")
                    or etch_group_for(str(pf.options.chip), _layer, None)),
        bridge_spans=spans,
        bridge_sizes={key_bus: (w, gb), key_stub: (ws, gs)},
    )


def pf_contribution(design, comp, name: str) -> InstanceContribution:
    """旧签名兼容：构造一份总线宿主声明。"""
    from .declarations import legacy_decl
    decl = legacy_decl("purcell_filter", None, name)
    return pf_contribution_from_decl(design, comp, name, decl)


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


def resonator_contribution_from_decl(design, comp, name: str, decl: dict,
                                     unit=None) -> InstanceContribution:
    """把蛇形谐振腔的构造段写进贡献记录（配方 ``cpw.meander_hanger``）。"""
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
        "primitive": "resonator",
        "unit": unit,
        "ring": _trace_ring_um(res),
        "trace_width_um": w,
        "trace_gap_um": g,
        "end_clear_um": float(spec.BRIDGE_END_CLEAR_RES_UM),
        "keepout": keepout,
    }
    _layer = decl.get("plane") or "C"
    _etch = decl.get("etch") or {}
    contrib = InstanceContribution(
        name=name,
        kind=str(decl.get("label") or name),
        chip=str(res.options.chip),
        layer=_layer,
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
        etch_group=(_etch.get("group")
                    or etch_group_for(str(res.options.chip), _layer, None)),
        keepouts=[keepout],
        bridge_spans=[span],
        bridge_sizes={BR.pick_size(w + 2 * g): (w, g)},
    )
    return contrib


def resonator_contribution(design, comp, name: str,
                           unit=None) -> InstanceContribution:
    """旧签名兼容：构造一份单元成员声明。"""
    from .declarations import legacy_decl
    decl = legacy_decl("meander_hanger", unit, name)
    return resonator_contribution_from_decl(design, comp, name, decl, unit=unit)


def segment_contribution(design, comp, name: str, decl: dict,
                         unit=None) -> InstanceContribution:
    """声明式段式器件：组件给 ``segments`` + ``sheets``，导出端只序列化。

    配方名 ``declared`` 时 sheets 由组件方法或 ``declaration.extra`` 提供；
    导出端不按 kind 构造任何几何。
    """
    from . import netlist as nl

    chip = str(getattr(comp.options, "chip", "C_chip"))
    layer = decl.get("plane") or ("Q" if "Q" in chip or "Flip" in chip else "C")
    extra = dict(decl.get("extra") or {})
    segments = extra.pop("segments", None)
    sheets = extra.pop("sheets", None)
    if callable(getattr(comp, "qaotu_segments", None)):
        segments = comp.qaotu_segments()
    if callable(getattr(comp, "qaotu_sheets", None)):
        sheets = comp.qaotu_sheets(segments)
    segments = list(segments or [])
    sheets = list(sheets or [])
    if not segments:
        raise ValueError(f"{name}: contributor=segments 但没有段声明")
    if not sheets:
        raise ValueError(f"{name}: contributor=segments 但没有 sheets 配方")
    etch = decl.get("etch") or {}
    out_extra = {"object_name": name}
    for key, value in extra.items():
        out_extra.setdefault(key, value)
    return InstanceContribution(
        name=name,
        kind=str(decl.get("label") or name),
        chip=chip,
        layer=layer,
        z_um=nl._chip_z_um(design, chip),
        pos_x_um=nl._opt_um(design, comp, "pos_x", 0.0) or 0.0,
        pos_y_um=nl._opt_um(design, comp, "pos_y", 0.0) or 0.0,
        orientation_deg=nl._orient_deg(comp),
        already_radiused=decl.get("already_radiused", False),
        parts=[],
        segments=segments,
        extra=out_extra,
        etch_group=(etch.get("group")
                    or etch_group_for(chip, layer, unit)),
        keepouts=list(decl.get("keepouts") or []),
        bridge_spans=list(decl.get("bridge_spans") or []),
        bridge_sizes=dict(decl.get("bridge_sizes") or {}),
        declared_sheets=sheets,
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


def segment_sheets(inst: dict, decl: dict | None = None) -> list[dict]:
    """段式实例的图元配方；按声明的 ``sheets_recipe`` 选择已注册配方。

    内置配方 ``cpw.purcell_filter`` / ``cpw.meander_hanger`` 逐张生成；
    ``declared`` 直接把实例自带的 ``sheets`` 原样返回。新器件只能引用
    已注册配方（开放决策 7），否则明确报错。
    """
    decl = decl or {}
    recipe = decl.get("sheets_recipe")
    name = inst["name"]
    if recipe in (None, "declared") and inst.get("sheets") is not None:
        return list(inst["sheets"])
    if recipe == "cpw.purcell_filter":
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
    if recipe == "cpw.meander_hanger":
        obj = inst.get("object_name") or f"trace_{name}"
        return [
            {"name": obj, "member": name, "subtract": False,
             "segments": cpw.resonator_segments(inst, False)},
            {"name": f"cut_{name}", "member": None, "subtract": True,
             "segments": cpw.resonator_segments(inst, True)},
        ]
    raise ValueError(f"{name}: 没有注册的段配方 {recipe!r}")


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
    """Cbit 特征点：脖子圆盘缝 C/D 两角 + bar/圆 4 个凹角。"""
    r_pad, fw, gap = (inst.get("r_pad_um"), inst.get("feed_width_um"),
                      inst.get("gap_um"))
    if None in (r_pad, fw, gap):
        raise ValueError(f"{inst['name']}: 网表缺 r_pad_um/feed_width_um/gap_um，"
                         "算不出 Cbit 特征点")
    out = []
    if classes is None or "cbit_gap_CD" in classes:
        hg = 0.5 * float(fw) + float(gap)
        yg = -math.sqrt(max((float(r_pad) + float(gap)) ** 2 - hg * hg, 0.0))
        out.extend(_world_feature(inst, "cbit_gap_CD", inst["name"],
                                  (sx * hg, yg)) for sx in (-1, 1))
    if classes is None or "cbit_bar_circle_concave" in classes:
        bar_width = inst.get("bar_width_um")
        if bar_width is None:
            raise ValueError(f"{inst['name']}: 网表缺 bar_width_um，"
                             "算不出 bar/圆凹角")
        outer_r = float(r_pad) + float(gap)
        edge = 0.5 * float(bar_width) + float(gap)
        if edge >= outer_r:
            raise ValueError(f"{inst['name']}: bar_width/2+gap 超过蚀刻圆")
        cx = math.sqrt(outer_r ** 2 - edge ** 2)
        out.extend(_world_feature(inst, "cbit_bar_circle_concave",
                                  inst["name"], (sx * cx, sy * edge))
                   for sx in (-1, 1) for sy in (-1, 1))
    return out


#: 特征点配方注册表。顺序即旧渲染端的汇总顺序（谐振器 → Cbit → PF）。
FEATURE_RECIPES = {
    "resonator": resonator_features,
    "cbit": cbit_features,
    "purcell_filter": pf_features,
}


def instance_features(inst: dict, classes, recipe: str | None = None) -> list[dict]:
    """一个实例贡献的特征点；配方由声明给出，未声明则不贡献。"""
    fn = FEATURE_RECIPES.get(str(recipe or ""))
    if fn is None:
        return []
    return fn(inst, classes)


def to_instance(contrib: InstanceContribution, decl: dict | None = None) -> dict:
    """序列化成 v1 实例 dict；几何形态只看声明 ``contributor``。"""
    contributor = (decl or {}).get("contributor")
    if contributor == "segments" or (contributor is None and contrib.segments):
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
    if contrib.metal_primitives:
        # opt-in：Q 层金属由原生图元面表达；默认导出不含该键。
        inst["metal_primitives"] = [dict(face) for face in contrib.metal_primitives]
    inst.update(contrib.extra)
    return inst
