# -*- coding: utf-8 -*-
"""干净整芯片网表：只序列化，不建模。

把已摆好的源设计翻译成一份自包含网表（段、连接、拼接声明、
种子桥、倒角特征类、端口公式、芯片计划）。本模块不执行
unary_union、Shapely 预倒角，也不靠 simplify/buffer 改源轮廓。
"""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

from .. import spec
from ..toolbox_metal import bridges as BR

FORMAT = "qaotu-netlist"
LEGACY_FORMATS = frozenset({"qsim8-netlist"})
FORMATS = frozenset({FORMAT, *LEGACY_FORMATS})
FORMAT_VERSION = 1
KEEPOUT_MARGIN_UM = spec.BRIDGE_KEEPOUT_MARGIN_UM


def _um(design, v) -> float:
    return float(design.parse_value(v)) * 1e3


def _opt_um(design, comp, key, default=None):
    if key not in comp.options or comp.options[key] is None:
        return default
    return _um(design, comp.options[key])


def _orient_deg(comp) -> float:
    try:
        if "orientation" not in comp.options or comp.options.orientation is None:
            return 0.0
        return float(comp.options.orientation)
    except Exception:
        return 0.0


def _chip_z_um(design, chip: str) -> float:
    try:
        from ..toolbox_metal.qm_tables import chip_z_um
        return float(chip_z_um(design, chip))
    except Exception:
        size = (design.chips.get(chip) or {}).get("size") or {}
        raw = size.get("size_z") or size.get("z") or "0mm"
        try:
            return _um(design, raw)
        except Exception:
            return 0.0


def _substrate_um(design, chip: str) -> float:
    size = (design.chips.get(chip) or {}).get("size") or {}
    raw = size.get("size_z")
    if raw is not None:
        try:
            return abs(_um(design, raw))
        except Exception:
            pass
    return 500.0


def _local_to_world(x, y, ox, oy, ang_deg):
    th = math.radians(ang_deg)
    c, s = math.cos(th), math.sin(th)
    return ox + x * c - y * s, oy + x * s + y * c


def _world_to_local_ring(ring_um, ox, oy, ang_deg):
    th = -math.radians(ang_deg)
    c, s = math.cos(th), math.sin(th)
    out = []
    for x, y in ring_um:
        dx, dy = x - ox, y - oy
        out.append([round(dx * c - dy * s, 6), round(dx * s + dy * c, 6)])
    return out


def _rings_um(geom) -> list[list[list[float]]]:
    polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    rings = []
    for poly in polys:
        if poly.geom_type != "Polygon":
            continue
        ext = [[round(x * 1e3, 6), round(y * 1e3, 6)] for x, y in poly.exterior.coords]
        holes = [
            [[round(x * 1e3, 6), round(y * 1e3, 6)] for x, y in r.coords]
            for r in poly.interiors
        ]
        rings.append({"exterior": ext, "holes": holes})
    return rings


def _row_comp(design, row):
    return design._components.get(int(row["component"]))


def _cut_intervals(x0: float, x1: float, keepouts: list[tuple[float, float]]):
    lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
    iv = [(lo, hi)]
    for a, b in sorted((min(p), max(p)) for p in keepouts):
        nxt = []
        for u, v in iv:
            if b <= u or a >= v:
                nxt.append((u, v))
                continue
            if a > u:
                nxt.append((u, a))
            if b < v:
                nxt.append((b, v))
        iv = [(u, v) for u, v in nxt if v - u > 1e-9]
    return iv


def _seed_from_spread(tag, interval, size_key, yc, orient="x", end_clear=0.0,
                      extra=None):
    a, b = interval
    lo, hi = a + end_clear, b - end_clear
    if hi - lo <= 0:
        xs, pitch = [], BR.PITCH
    else:
        xs, pitch = BR.spread(lo, hi)
    seed = {
        "segment": tag,
        "interval": [round(a, 6), round(b, 6)],
        "end_clear_um": end_clear,
        "pitch": pitch,
        "n": len(xs),
        "seed": {"s0_um": round(xs[0], 6), "y_um": round(yc, 6)} if xs else None,
        "size_key": size_key,
        "orientation": orient,
    }
    if extra:
        seed.update(extra)
    return seed


def _resonator_instance(design, i: int) -> dict:
    name = f"u{i}_res"
    res = design.components[name]
    ox = _um(design, res.options.pos_x)
    oy = _um(design, res.options.pos_y)
    ang = _orient_deg(res)
    cl = _um(design, res.options.coupling_length)
    arm = _um(design, res.options.arm_length)
    n_arms = int(float(res.options.n_arms))
    pitch = _um(design, res.options.pitch)
    fillet = _um(design, res.options.fillet) if "fillet" in res.options else _um(
        design, spec.TURN_FILLET)
    first_gap = (_um(design, res.options.first_turn_gap)
                 if "first_turn_gap" in res.options
                 else _um(design, spec.FIRST_TURN_GAP))
    last_extra = (_um(design, res.options.last_arm_extra)
                  if "last_arm_extra" in res.options
                  else _um(design, spec.RES_END_EXTENSION))
    w = _um(design, res.options.trace_width)
    g = _um(design, res.options.trace_gap)
    bw = _um(design, res.options.bus_width)
    bg = _um(design, res.options.bus_gap)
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
    return {
        "name": name,
        "kind": "meander_hanger",
        "object_name": f"trace_u{i}_res",
        "chip": str(res.options.chip),
        "layer": "C",
        "z_um": _chip_z_um(design, str(res.options.chip)),
        "pos_x_um": ox,
        "pos_y_um": oy,
        "orientation_deg": ang,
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
        "pin_overlap_um": _opt_um(design, res, "pin_overlap", 0.0) or 0.0,
        "mirror": _truthy(res.options.get("mirror", False)),
        # 按特征：只有 25 µm 转弯本身已带圆角
        "already_radiused": ["turn_fillet_25um"],
        "segments": segments,
    }


def _truthy(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in {"1", "true", "yes", "on"}
    return bool(v)


def _pf_instance(design) -> dict:
    pf = design.components["pf"]
    Lb = _um(design, pf.options.L_bus)
    Le = _um(design, pf.options.L_ext)
    w = _um(design, pf.options.w)
    gb = _um(design, pf.options.gap_bus)
    ws = _um(design, pf.options.w_stub)
    gs = _um(design, pf.options.gap_stub)
    d = _um(design, pf.options.d)
    R = _um(design, pf.options.R)
    n = int(pf.options.n_stubs)
    off = _opt_um(design, pf, "stub_offset", 0.0) or 0.0
    L1 = _um(design, pf.options.L1)
    L2 = _um(design, pf.options.L2) if "L2" in pf.options else L1
    L3 = _um(design, pf.options.L3) if "L3" in pf.options else L1
    L4 = _um(design, pf.options.L4) if "L4" in pf.options else L2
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
    return {
        "name": "pf",
        "kind": "purcell_filter",
        "object_name": "pf",
        "chip": str(pf.options.chip),
        "layer": "C",
        "z_um": _chip_z_um(design, str(pf.options.chip)),
        "pos_x_um": _opt_um(design, pf, "pos_x", 0.0) or 0.0,
        "pos_y_um": _opt_um(design, pf, "pos_y", 0.0) or 0.0,
        "orientation_deg": _orient_deg(pf),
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
        "already_radiused": ["pf_stub_R"],
        "segments": segments,
    }


def _polygon_instance(design, name: str, kind: str, already_radiused) -> dict:
    comp = design.components[name]
    ox = _um(design, comp.options.pos_x)
    oy = _um(design, comp.options.pos_y)
    ang = _orient_deg(comp)
    chip = str(comp.options.chip)
    contours = []
    table = comp.qgeometry_table("poly")
    for _, row in table.iterrows():
        local_rings = []
        for ringinfo in _rings_um(row.geometry):
            local_rings.append({
                "exterior": _world_to_local_ring(ringinfo["exterior"], ox, oy, ang),
                "holes": [_world_to_local_ring(h, ox, oy, ang) for h in ringinfo["holes"]],
            })
        contours.append({
            "row": str(row["name"]),
            "subtract": bool(row["subtract"]),
            "local_rings": local_rings,
        })
    inst = {
        "name": name,
        "kind": kind,
        "chip": chip,
        "layer": "Q" if "Q" in chip or "Flip" in chip or kind in ("flip_unit", "qubit_moat") else "C",
        "z_um": _chip_z_um(design, chip),
        "pos_x_um": ox,
        "pos_y_um": oy,
        "orientation_deg": ang,
        "already_radiused": already_radiused,
        "local_contours": contours,
        "segments": [],
    }
    if kind == "cbit":
        inst["object_name"] = f"pad_{name}" if False else name
        inst["neck_fillet_um"] = _opt_um(design, comp, "neck_fillet")
        # 渲染端算 Cbit 脖子–圆盘缝 C/D 角（特征类 cbit_gap_CD）用的参数
        for key in ("r_pad", "feed_width", "gap"):
            inst[f"{key}_um"] = _opt_um(design, comp, key)
    return inst


def _connections(design, n_units: int) -> list[dict]:
    out = []
    for i in range(n_units):
        out.append({
            "from": f"u{i}_res.end",
            "to": f"u{i}_cbit.feed",
            "rule": "centerline_align",
        })
        out.append({
            "from": f"u{i}_res.coupling",
            "to": "pf.bus",
            "rule": "coupled_not_united",
            "gap_from": "bus",
        })
    return out


def _splice(design, n_units: int, pf: dict,
             keepouts=None, seed_cs=None) -> dict:
    stub_ids = [s["id"] for s in pf["segments"] if s["role"] == "stub"]
    bus_ids = [s["id"] for s in pf["segments"] if s["role"] == "bus"]
    n_stubs = pf["n_stubs"]
    members = stub_ids + ["bus", "ground_C_chip"]
    fillet_classes = [
        {"class": "res_shorted_end_ground", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "unit", "count_per": 2},
        {"class": "cbit_gap_CD", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "unit", "count_per": 2},
        {"class": "tip_23deg", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "unit", "count_per": 1},
        {"class": "stub_tip_ground", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "stub", "count_per": 2},
        {"class": "stub_base_gap_CD", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "stub", "count_per": 2},
        # 用户 11-24 决定：PF T 结 A/B 金属角也倒 1.5 µm，在 AEDT 里 unite 后沿边倒，
        # 导出端不预倒；点位 (xj ± w_stub/2, sy·w/2) 由渲染端从段参数算。
        {"class": "pf_metal_AB", "radius_um": spec.POST_SPLICE_FILLET_UM,
         "after": "unite_ground", "per": "stub", "count_per": 2,
         "method": "aedt_feature_edge"},
    ]
    pending = []
    return {
        "merge_groups": [
            {
                "name": "pf_metal",
                "description": "stub → bus → ground",
                "pairwise_unite": True,
                "members": members,
                "order": members,
            },
            {
                "name": "res_short_ground",
                "description": "谐振器耦合段近端与地共边（短路端）→ 与地 unite",
                "pairwise_unite": True,
                "members": [f"u{i}_res" for i in range(n_units)] + ["ground_C_chip"],
                "order": [f"u{i}_res" for i in range(n_units)] + ["ground_C_chip"],
            },
            {
                "name": "cbit_pad_ground",
                "description": "Cbit 焊盘经颈部接谐振器末端（与旧 JSON unite_with=ground_C_chip 一致）→ 与地 unite",
                "pairwise_unite": True,
                "members": [f"u{i}_cbit.pad" for i in range(n_units)] + ["ground_C_chip"],
                "order": [f"u{i}_cbit.pad" for i in range(n_units)] + ["ground_C_chip"],
            },
            {
                "name": "q_layer",
                "unite_with": None,
                "note": "Q 层金属不与地 unite",
            },
        ],
        "merge_order": members,
        "pairwise_unite": True,
        "notes": "渲染端先减负片，再按 members 两两 unite（支节→总线→地）",
        "keepouts": list(keepouts or []),
        "seed_cs": list(seed_cs or []),
        "fillet": {
            "radius_um": spec.POST_SPLICE_FILLET_UM,
            "after": "unite",
            "method": "feature_class",
            "classes": fillet_classes,
            "pending": pending,
            "exclude": [
                "already_radiused",
                "turn_fillet_25um",
                "cbit_neck_AB",
                "pf_stub_R",
            ],
        },
        "fillet_features": fillet_classes,
        "fillet_feature_classes": fillet_classes,
        "already_radiused": [
            "turn_fillet_25um",
            "cbit_neck_AB",
            "pf_stub_R",
        ],
        "chip_extents": {
            "margin_mm": 0.4,
            "flip_covers_base_gap_mm": 0.15,
            "min_size_mm": 2.0,
            "top_inset_from_lbus": True,
            "note": "计划数字；外形由渲染执行",
        },
        "n_stubs": n_stubs,
        "n_units": n_units,
    }


def _keepouts(design, n_units: int) -> list[dict]:
    out = []
    for i in range(n_units):
        res = design.components[f"u{i}_res"]
        px = _um(design, res.options.pos_x)
        cl = _um(design, res.options.coupling_length)
        wtr = _um(design, res.options.trace_width)
        wbs = _um(design, res.options.bus_width)
        gbs = _um(design, res.options.bus_gap)
        yc = -(0.5 * wbs + 0.5 * gbs + 0.5 * wtr)
        x0, x1 = px - 0.5 * cl, px + 0.5 * cl
        y0, y1 = yc - 0.5 * wtr - gbs, 0.5 * wbs + gbs
        out.append({
            "kind": "coupling",
            "unit": i,
            "x0_um": x0,
            "x1_um": x1,
            "y0_um": y0,
            "y1_um": y1,
            "margin_um": KEEPOUT_MARGIN_UM,
            "x_range_expanded": [x0 - KEEPOUT_MARGIN_UM, x1 + KEEPOUT_MARGIN_UM],
        })
    return out


def _trace_ring_um(design, comp_name: str):
    for _, row in design.qgeometry.tables["poly"].iterrows():
        c = _row_comp(design, row)
        if (c is not None and c.name == comp_name
                and str(row["name"]) == "trace" and not bool(row["subtract"])):
            return [(float(x) * 1e3, float(y) * 1e3)
                    for x, y in row.geometry.exterior.coords]
    return None


def _bridge_seeds(design, n_units: int, pf: dict, keepouts: list[dict],
                  bridge_mode: str) -> dict:
    key_bus = BR.pick_size(pf["w_um"] + 2 * pf["gap_bus_um"])
    key_stub = BR.pick_size(pf["w_stub_um"] + 2 * pf["gap_stub_um"])
    seeds = []
    # 总线：整段按固定 pitch 排座（与现行布桥 ``bridge_layout`` 同一网格），
    # 再剔除落在耦合禁区（含 margin）里的座；剩下的连续座按自由区间分组，
    # 每组一颗种子 + 座数（DuplicateAlongLine 等距复制）。不重新均分，
    # 以免座数和位置与现行交付不一致。
    bus_keep = [(k["x_range_expanded"][0], k["x_range_expanded"][1]) for k in keepouts]
    for seg in pf["segments"]:
        if seg["role"] != "bus":
            continue
        lo, hi = sorted((seg["x0_um"], seg["x1_um"]))
        grid, pitch = BR.spread(lo, hi)
        free = _cut_intervals(lo, hi, bus_keep)
        for iv in free:
            xs = [x for x in grid
                  if iv[0] <= x <= iv[1]
                  and not any(a <= x <= b for a, b in bus_keep)]
            seeds.append({
                "segment": seg["id"],
                "group": seg["id"],
                "interval": [round(iv[0], 6), round(iv[1], 6)],
                "end_clear_um": 0.0,
                "pitch": pitch,
                "n": len(xs),
                "seed": {"s0_um": round(xs[0], 6), "y_um": 0.0} if xs else None,
                "size_key": key_bus,
                "orientation": "x",
                "grid": "segment_fixed_pitch",
            })
    # 支节水平段：区间按从小到大排（左侧支节 x 递减，原先直接传反向区间会得 0 座）
    d, R = pf["d_um"], pf["R_um"]
    for seg in pf["segments"]:
        if seg["role"] != "stub":
            continue
        length = seg["length_um"]
        s_ctr = length - (d - min(R, d)) - 0.5 * math.pi * min(R, d)
        xj, side, sy = seg["xj_um"], seg["side"], seg["sy"]
        x0 = xj + side * min(R, d)
        x1 = xj + side * (min(R, d) + s_ctr)
        yc = d if sy > 0 else -d
        seeds.append(_seed_from_spread(
            seg["id"], tuple(sorted((x0, x1))), key_stub, yc=yc,
            extra={"group": seg["id"], "side": int(side)}))

    # 谐振器：exact 时每腔按自己的臂长出种子；奇数排穿插规则写入种子
    end_clear = spec.BRIDGE_END_CLEAR_RES_UM
    for i in range(n_units):
        if bridge_mode == "template" and i != 0:
            continue
        res = design.components[f"u{i}_res"]
        ring = _trace_ring_um(design, f"u{i}_res")
        if not ring:
            continue
        ko = keepouts[i]
        keepout = (ko["x0_um"], ko["x1_um"], ko["y0_um"], ko["y1_um"])
        w = _um(design, res.options.trace_width)
        g = _um(design, res.options.trace_gap)
        laid = BR.resonator_bridges(
            ring, w, g, end_clear=end_clear, keepout=keepout,
            margin=KEEPOUT_MARGIN_UM)
        by_seg: dict[str, list] = {}
        for b in laid:
            by_seg.setdefault(b["segment"], []).append(b)
        for seg, items in by_seg.items():
            xs = [b["xc"] for b in items]
            ys = items[0]["yc"]
            pitch = items[-1].get("pitch") or (xs[1] - xs[0] if len(xs) > 1 else BR.PITCH)
            k = int(seg.replace("res_run", "") or 0)
            seeds.append({
                "segment": f"{seg}_u{i}",
                "unit": i,
                "interval": None,
                "end_clear_um": end_clear,
                "pitch": pitch,
                "n": len(items),
                "seed": {"s0_um": round(xs[0], 6), "y_um": round(ys, 6)},
                "size_key": items[0]["key"],
                "orientation": "x",
                "interleave": bool(k % 2 == 1),
                "group": f"{seg}_u{i}",
            })
    # 渲染端（不 import QM / lib）建桥要的尺寸：按首次使用的槽宽收紧 s
    sizes = {}
    slot_of = {key_bus: (pf["w_um"], pf["gap_bus_um"]),
               key_stub: (pf["w_stub_um"], pf["gap_stub_um"])}
    for sd in seeds:
        k = sd["size_key"]
        if k in sizes:
            continue
        w_, g_ = slot_of.get(k, (pf["w_um"], pf["gap_bus_um"]))
        z = BR.size_of(k, w_, g_)
        sizes[k] = {kk: float(z[kk]) for kk in ("a", "b", "c", "d", "s")}
        sizes[k]["h"] = float(BR.AB_H)
    return {
        "mode": "seed_duplicate_along_line",
        "layout_mode": bridge_mode,
        "pitch_um": BR.PITCH,
        "sizes": sizes,
        "seeds": seeds,
        "keepouts": keepouts,
    }


def _ports(design, pf: dict) -> list[dict]:
    out = []
    chip = pf["chip"]
    for comp, tag, z0 in spec.PORT_PINS:
        sign = -1 if tag == "p1" else +1
        formula = {
            "x_end": ("-(L_bus/2 + L_ext)" if sign < 0 else "+(L_bus/2 + L_ext)"),
            "y": 0,
            "width": "w",
            "gap": "gap_bus",
            "orientation": sign,
        }
        out.append({
            "name": f"Port_{comp}_{tag}",
            "attach": f"{comp}.{tag}",
            "chip": chip,
            "z0_ohm": float(z0),
            "formula": formula,
        })
    return out


FLIP_INSET_UM = 200.0     # 与旧 export_ir 相同：顶片两端各从支节 x=±L_bus/2 内缩一个桥间距


def _chip_ground_extents_um(design) -> dict:
    """地面范围 = 旧 export_ir 的算法（复刻，不是整片 die）：
    各片几何包围盒 + BUFFER_UM（qm_tables.chip_extent_um, use_die=False）；
    Q 片（Flip 层）再按旧规则裁切：x = ±(L_bus/2 − 200 µm)，y 与 C 片地面同宽。"""
    from ..toolbox_metal.qm_tables import chip_extent_um, iterate_rows
    records = iterate_rows(design)
    have = {r["chip"] for r in records}
    missing = [chip for chip in design.chips if chip not in have]
    if missing:
        # 不回退整片 die：没有几何就没有"包围盒 + 缓冲"可言，直接报错
        raise ValueError(f"芯片 {missing} 没有任何几何记录，无法按包围盒 + 缓冲定地面范围")
    ext = {chip: [round(float(v), 4) for v in chip_extent_um(design, chip, records, False)]
           for chip in design.chips}
    try:
        pf = design.components["pf"]
    except Exception:                                       # noqa: BLE001
        pf = None
    q_chips = [q for q in ("Q_chip", "Q") if q in ext]
    c = ext.get("C_chip") or ext.get("C")
    if q_chips and (pf is None or c is None):
        # 不静默跳过裁切：Q 片范围由 L_bus 和 C 片地面决定，缺一样就报错
        raise ValueError("设计里没有 pf（PurcellFilter）或 C 片，无法按旧规则裁切 Q 片地面")
    if q_chips:
        lbus = _um(design, pf.options.L_bus)
        for q in q_chips:
            ext[q] = [round(-0.5 * lbus + FLIP_INSET_UM, 4), c[1],
                      round(0.5 * lbus - FLIP_INSET_UM, 4), c[3]]
    return ext


def _chips(design) -> dict:
    ext = _chip_ground_extents_um(design)
    out = {}
    for chip in design.chips:
        out[chip] = {
            "z_um": _chip_z_um(design, chip),
            "substrate_um": _substrate_um(design, chip),
            "ground_plan_um": ext[chip],
        }
    return out


@lru_cache(maxsize=1)
def _default_design():
    """按 spec 组装默认阵列（export_netlist(design=None) 使用）。"""
    from ..designs.assemble import build_array
    return build_array(
        spec.UNITS, spec.PITCH,
        res_lengths=spec.RES_LENGTHS,
        coupling_lengths=spec.COUPLING_LENGTHS,
        bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
        pf_opts=dict(spec.PF_OPTS),
        res_length_shorten=spec.RES_LENGTH_SHORTEN,
        res_end_extension=spec.RES_END_EXTENSION,
    )


def export_netlist(design=None, *, bridges: bool = True,
                   bridge_mode: str | None = None, **kwargs) -> dict:
    """从已摆好的设计序列化干净网表。不执行建模操作。

    ``design is None`` 时按 ``spec`` 组装默认阵列。
    """
    if design is None:
        design = _default_design()
    n_units = sum(1 for name in design.components if name.endswith("_res"))
    if n_units <= 0:
        n_units = int(getattr(spec, "UNITS", 0) or 0)
    pf = _pf_instance(design)
    instances: list[dict] = [pf]
    for i in range(n_units):
        instances.append(_resonator_instance(design, i))
        if f"u{i}_cbit" in design.components:
            instances.append(_polygon_instance(
                design, f"u{i}_cbit", "cbit", already_radiused=["cbit_neck_AB"]))
        if f"u{i}_unit" in design.components:
            instances.append(_polygon_instance(
                design, f"u{i}_unit", "flip_unit", already_radiused=False))
        if f"u{i}_moat" in design.components:
            instances.append(_polygon_instance(
                design, f"u{i}_moat", "qubit_moat", already_radiused=False))

    keepouts = _keepouts(design, n_units)
    mode = bridge_mode or spec.BRIDGE_MODE
    if bridges:
        bridge_block = _bridge_seeds(design, n_units, pf, keepouts, mode)
    else:
        bridge_block = {"mode": "seed_duplicate_along_line",
                        "layout_mode": mode, "pitch_um": BR.PITCH,
                        "seeds": [], "keepouts": keepouts}

    seed_cs = []
    for s in bridge_block.get("seeds") or []:
        seed_cs.append({
            "segment": s.get("segment") or s.get("group"),
            "seed": s.get("seed"),
            "n": s.get("n"),
            "pitch": s.get("pitch"),
        })
    flat_segments = []
    for inst in instances:
        for seg in inst.get("segments") or []:
            item = dict(seg)
            item.setdefault("name", item.get("id"))
            item.setdefault("instance", inst.get("id") or inst.get("name"))
            flat_segments.append(item)
    if not any(str(s.get("name") or s.get("id") or "").lower()
               in {"bus", "bus_pf"} for s in flat_segments):
        flat_segments.append({
            "id": "bus", "name": "bus", "role": "bus",
            "parts": [s["id"] for s in pf["segments"] if s["role"] == "bus"],
        })

    data = {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "meta": {
            "format": FORMAT,
            "version": FORMAT_VERSION,
            "n_units": n_units,
            "N": n_units,
            "units": "um",
        },
        "units": {"length": "um"},
        "variables": {},
        "instances": instances,
        "segments": flat_segments,
        "connections": _connections(design, n_units),
        "splice": _splice(design, n_units, pf, keepouts=keepouts, seed_cs=seed_cs),
        "bridges": bridge_block,
        "ports": _ports(design, pf),
        "chips": _chips(design),
        "hygiene": {
            "method": "preboolean_collapse",
            "threshold_um": spec.HYGIENE_COLLAPSE_UM,
            "keep_min_edge_um": spec.HYGIENE_KEEP_EDGE_UM,
            "when": "pre_boolean",
        },
        "derived": {
            "n_units": n_units,
            "L_ext_um": pf["L_ext_um"],
            "L_bus_um": pf["L_bus_um"],
            "pitch_um": _um(design, spec.PITCH),
        },
    }
    errs = check_netlist_contract(data)
    if errs:
        raise ValueError("网表合同失败: " + "; ".join(errs))
    return data


def check_netlist_contract(data: dict) -> list[str]:
    """第 2.1 节最小合同。空列表 = 通过。"""
    bad: list[str] = []
    if not isinstance(data, dict):
        return ["网表不是对象"]
    if data.get("format") not in FORMATS:
        bad.append(f"缺 format={FORMAT}（旧值 qsim8-netlist 兼容）")
    if "splice" not in data:
        bad.append("拼接声明必须与段写在同一份文件")
    if "instances" not in data or not data["instances"]:
        bad.append("缺段与实例")
    if "connections" not in data or not data["connections"]:
        bad.append("缺连接")
    if "bridges" not in data:
        bad.append("缺种子桥")
    if "ports" not in data or not data["ports"]:
        bad.append("缺端口")
    units = data.get("units") or {}
    if units.get("length") not in ("um", "µm"):
        bad.append("单位未标注为 um")
    if "fillet_targets" in data:
        bad.append("不得把绝对 fillet_targets 当作合同")
    chips = data.get("chips") or {}
    for name, info in chips.items() if isinstance(chips, dict) else []:
        if isinstance(info, dict) and "fillet_targets" in info:
            bad.append(f"{name} 含绝对 fillet_targets")
    if "aedt_commands" in data or "modeling_steps" in data:
        bad.append("网表含建模步骤列表")
    inst = data.get("instances") or []
    segs = []
    for i in inst:
        segs.extend(i.get("segments") or [])
    ids = [s.get("id") or s.get("name") for s in segs]
    ids += [i.get("name") or i.get("id") for i in inst]
    has_stub = any("stub" in str(x) for x in ids)
    has_bus = any(str(x) in ("bus", "feed_L", "feed_M", "feed_R")
                  or str(x).startswith("feed_") for x in ids)
    if not (has_stub and has_bus):
        bad.append("不能只交付已并好的 bus_pf")
    splice = data.get("splice") or {}
    classes = (splice.get("fillet_feature_classes")
               or (splice.get("fillet") or {}).get("classes"))
    if not classes:
        bad.append("缺倒角特征类")
    bridges = data.get("bridges")
    if not isinstance(bridges, dict) or not (
            bridges.get("seeds") is not None or bridges.get("runs") is not None):
        if data.get("bridges") is not None:
            # 允许种子为空（-- 无桥），但结构必须是字典
            if not isinstance(bridges, dict):
                bad.append("桥必须以种子+座数结构表达")
    for p in data.get("ports") or []:
        if not (p.get("formula") or p.get("attach_formula")):
            bad.append(f"端口 {p.get('name')} 缺少公式")
    if not (data.get("chips") or data.get("derived")):
        bad.append("缺芯片与派生参数")
    return bad
