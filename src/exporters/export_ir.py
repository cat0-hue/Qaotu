# -*- coding: utf-8 -*-
"""exporters/export_ir.py —— PF 阵列 → JSON IR（几何 + 端口 + 倒角目标）。

用法（在仓库根目录）::

    python -m Qaotu.src.cli.run export
    python -m Qaotu.src.cli.run export --units 8 --pitch 1.6mm --bridges

默认值全部来自 ``spec.py``。本版默认**不布空气桥**。
倒角目标 = 2×N（谐振器短接端）+ 4×n（PF 支节末端）。
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from .. import spec
from ..designs.assemble import build_array
from . import export_geometry as EG

OUT = (Path(__file__).resolve().parent.parent / "out"
       / f"u{spec.UNITS}_nb.json")



# ============================================================
# 导出契约：组件名 / 参数名 / 对象名
#   组件改了（改名、改参数名、改行名）→ 这里会立刻报错，
#   而不是悄悄导出一份几何错误的 JSON。
# ============================================================
REQUIRED_COMPONENTS = {
    "pf": "Purcell filter（总线 + 支节）",
}

REQUIRED_PF_OPTIONS = [
    "L_bus", "L_ext", "L1", "d", "R", "w", "w_stub", "gap_bus", "gap_stub",
    "n_stubs",            # make() 里读它决定支节根数
]
OPTIONAL_PF_OPTIONS = ["L2", "L3", "L4", "stub_offset", "pos_x", "pos_y"]

REQUIRED_RES_OPTIONS = [
    "pos_x", "coupling_length", "trace_width", "trace_gap",
    "bus_width", "bus_gap",
]


def _has_row(design, row_name, comp_name):
    for _, r in design.qgeometry.tables["poly"].iterrows():
        c = design._components.get(int(r["component"]))
        if str(r["name"]) == row_name and c is not None and c.name == comp_name:
            return True
    return False


def validate_contract(design, units: int) -> list[str]:
    """检查导出依赖是否齐全；返回问题列表（空 = 通过）。"""
    bad: list[str] = []
    for name, desc in REQUIRED_COMPONENTS.items():
        if name not in design.components:
            bad.append(f"缺组件 '{name}'（{desc}）；现有: {list(design.components)}")

    pf = design.components["pf"] if "pf" in design.components else None
    if pf is not None:
        for opt in REQUIRED_PF_OPTIONS:
            if opt not in pf.options or pf.options[opt] is None:
                bad.append(f"pf 缺参数 '{opt}'（可用 {list(pf.options)}）")

    for i in range(units):
        name = f"u{i}_res"
        if name not in design.components:
            bad.append(f"缺组件 '{name}'（第 {i} 个谐振器）")
            continue
        res = design.components[name]
        for opt in REQUIRED_RES_OPTIONS:
            if opt not in res.options or res.options[opt] is None:
                bad.append(f"{name} 缺参数 '{opt}'（可用 {list(res.options)}）")
        if not _has_row(design, "trace", name):
            bad.append(f"缺几何行 'trace'（组件 {name}）")
    return bad


def _um(design, v):
    return float(design.parse_value(v)) * 1e3


def export_netlist(design=None, **kwargs):
    """新路径：只序列化干净整芯片网表，不执行建模补丁。

    ``design is None`` 时按 ``spec`` 组装默认阵列。
    现行绝对坐标 JSON 主路径仍由 ``main()`` 负责，本函数不替代它。
    """
    from .netlist import export_netlist as _export
    return _export(design, **kwargs)


#: 建模机交付包：out/ 目录 + 10 比特网表文件
HANDOFF_DIR = Path(__file__).resolve().parent.parent / "out"
HANDOFF_NETLIST = HANDOFF_DIR / "u10_netlist.json"


def _write_json(data: dict, path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def export_u10_netlist(design=None, *, write: bool = False, **kwargs) -> dict:
    """10 比特复刻：assemble.build_u10() → 同一份 export_netlist。

    默认不写盘（测试不改写产品 out/）；``write=True`` 时才写交付网表 ``out/u10_netlist.json``。
    """
    from ..designs.assemble import build_u10
    data = export_netlist(design if design is not None else build_u10(), **kwargs)
    if write:
        _write_json(data, HANDOFF_NETLIST)
    return data


def export_sample_netlist(design=None, *, write: bool = False, **kwargs) -> dict:
    """单腔小样：assemble.build_sample() → 同一份 export_netlist。"""
    from ..designs.assemble import build_sample
    data = export_netlist(design if design is not None else build_sample(), **kwargs)
    if write:
        _write_json(data, HANDOFF_DIR / "sample_netlist.json")
    return data


def export_swapped_netlist(design=None, *, write: bool = False, **kwargs) -> dict:
    """换组件（PF 2 支节 + u0 大 Moat）：assemble.build_swapped() → 同一份 export_netlist。"""
    from ..designs.assemble import build_swapped
    data = export_netlist(design if design is not None else build_swapped(), **kwargs)
    if write:
        _write_json(data, HANDOFF_DIR / "swapped_netlist.json")
    return data


def minimum_clearance_um(netlist: dict, stage: str = "after_hygiene") -> float:
    """从网表几何算最小间隙（µm）。实现见 toolbox_metal/clearance.py。"""
    from ..toolbox_metal.clearance import minimum_clearance_um as _mc
    return _mc(netlist, stage=stage)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="导出 PF 阵列 JSON")
    ap.add_argument("--n", type=int, default=spec.PF_OPTS["n_stubs"], help="支节根数 2/4")
    ap.add_argument("--units", type=int, default=spec.UNITS, help="比特数（Q 盘圆心个数）")
    ap.add_argument("--pitch", default=spec.PITCH, help="相邻 Q 盘圆心距离")
    ap.add_argument("--lbus", default=spec.PF_OPTS["L_bus"],
                    help="PF 上排支节接点之间的总线长度（显式值）")
    ap.add_argument("--l-stub", default=spec.PF_OPTS["L1"])
    ap.add_argument("--lengths", default=None,
                    help="每单元腔长，逗号分隔；缺省用 spec.RES_LENGTHS")
    ap.add_argument("--freq", type=float, default=None,
                    help="旧接口：单比特目标频率（仅 units=1）")
    ap.add_argument("--freqs", default=None,
                    help="旧接口：按频率驱动，逗号分隔（会忽略 --lengths）")
    ap.add_argument("--coupling-lengths", default=None,
                    help="每单元独立的耦合段长度，逗号分隔，如 200um,220um,...")
    ap.add_argument("--anchor-unit", type=int, default=None,
                    help="阵列定位基准比特编号；须与 --anchor-gap 同时给")
    ap.add_argument("--anchor-gap", default=None,
                    help="基准比特第一转弯到最近支节的间距，如 4000um")
    ap.add_argument("--no-anchor", action="store_true",
                    help="关闭 spec 的 PF_FIRST_UNIT 基准，沿用 PF_LAST_TURN_GAP")
    ap.add_argument("--bridges", action="store_true", default=spec.BRIDGES,
                    help="布空气桥（默认不布）")
    ap.add_argument("--bridge-mode", choices=("exact", "template"),
                    default=spec.BRIDGE_MODE,
                    help="exact=逐单元布桥(0误差)；template=u0模板复制(快)")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--netlist", nargs="?", const="AUTO", default=None,
                    help="额外写出干净网表（不取代现行绝对坐标 JSON 主路径）")
    args = ap.parse_args(argv)

    res_lengths = None
    freqs = None
    if args.lengths:
        res_lengths = [x.strip() for x in args.lengths.split(",")]
        if len(res_lengths) != args.units:
            print(f"[参数] --lengths 给了 {len(res_lengths)} 个，但 --units = {args.units}")
            return 2
    elif args.freqs:
        freqs = [float(x) for x in args.freqs.split(",")]
        if len(freqs) != args.units:
            print(f"[参数] --freqs 给了 {len(freqs)} 个，但 --units = {args.units}")
            return 2
    elif args.freq is not None and args.units == 1:
        freqs = [args.freq]
    else:
        res_lengths = spec.RES_LENGTHS
        if res_lengths is not None and len(res_lengths) != args.units:
            print(f"[参数] spec.RES_LENGTHS 有 {len(res_lengths)} 个，"
                  f"但 --units = {args.units}")
            return 2

    cls = ([x.strip() for x in args.coupling_lengths.split(",")]
           if args.coupling_lengths else spec.COUPLING_LENGTHS)
    if cls is not None and len(cls) != args.units:
        print(f"[参数] --coupling-lengths 给了 {len(cls)} 个，但 --units = {args.units}")
        return 2

    _anchor_kw = {}
    if args.no_anchor:
        _anchor_kw = dict(anchor_unit=None, anchor_gap=None)
    elif args.anchor_unit is not None or args.anchor_gap is not None:
        if args.anchor_unit is None or args.anchor_gap is None:
            print("[参数] --anchor-unit 和 --anchor-gap 必须同时给")
            return 2
        _anchor_kw = dict(anchor_unit=args.anchor_unit,
                          anchor_gap=args.anchor_gap)

    pf_opts = dict(spec.PF_OPTS, n_stubs=args.n, L_bus=args.lbus)
    if args.l_stub != spec.PF_OPTS["L1"]:
        for _k in ("L1", "L2", "L3", "L4"):
            pf_opts[_k] = args.l_stub

    design = build_array(args.units, unit_pitch=args.pitch, freqs=freqs,
                         coupling_lengths=cls, res_lengths=res_lengths,
                         bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
                         pf_opts=pf_opts,
                         res_length_shorten=spec.RES_LENGTH_SHORTEN,
                         res_end_extension=spec.RES_END_EXTENSION,
                         **_anchor_kw)
    _bad = validate_contract(design, args.units)
    if _bad:
        print("[契约检查] 导出依赖不满足：")
        for b in _bad:
            print("   ✗ " + b)
        print("   → 请检查组件名 / 参数名 / 行名，或更新本文件的 REQUIRED_* 列表")
        return 3
    print("[契约检查] OK：组件 / 参数 / 行名齐全")

    data = EG.export(design, use_die=False)

    # ---- PF：总线 + 支节在 QM 侧先合并成一个金属多边形 ----
    # 支节和总线是共面重叠的两张 sheet，HFSS 里直接 unite 会失败；
    # 合并后 bus_pf 的边界自然带上连接处 A/B 两个顶点，倒角才找得到。
    from shapely.geometry import Polygon as _PG
    from shapely.ops import unary_union as _uu
    _pf_objs = [o for o in data["objects"]
                if o.get("chip") == "C_chip" and not o.get("subtract")
                and (o["name"] == "bus_pf" or o["name"].startswith("stub"))]
    if len(_pf_objs) > 1:
        _bus = next(o for o in _pf_objs if o["name"] == "bus_pf")
        _merged = _uu([_PG(o["rings"][0], o["rings"][1:]) for o in _pf_objs])
        _parts = (list(_merged.geoms) if _merged.geom_type == "MultiPolygon"
                  else [_merged])
        _ids = {id(o) for o in _pf_objs}
        data["objects"] = [o for o in data["objects"]
                           if id(o) not in _ids or o is _bus]
        _bus["rings"] = [[[round(x, 4), round(y, 4)] for x, y in r.coords]
                         for r in [_parts[0].exterior] + list(_parts[0].interiors)]
        _bus.pop("unite_with", None)
        _bus.pop("segments", None)

        # A/B（支节侧边与总线边缘的交点）在 HFSS 里检测不到顶点，
        # 直接在 QM 几何里倒圆，半径与建模端 --fillet-um 一致。
        from ..qlibrary.purcell_filter import stub_layout as _sl
        _pf = design.components["pf"]
        _ws = _um(design, _pf.options.w_stub)
        _wb = _um(design, _pf.options.w)
        _nst = int(_pf.options.n_stubs)
        _off = (_um(design, _pf.options.stub_offset)
                if "stub_offset" in _pf.options else 200.0)
        _L1 = _um(design, _pf.options.L1)
        _L2 = _um(design, _pf.options.L2) if "L2" in _pf.options else _L1
        _L3 = _um(design, _pf.options.L3) if "L3" in _pf.options else _L1
        _L4 = _um(design, _pf.options.L4) if "L4" in _pf.options else _L2
        _ab = [(x + dx, sy * _wb / 2)
               for x, _side, sy, _L in _sl(_um(design, _pf.options.L_bus),
                                           _L1, _L2, _L3, _L4, _off, _nst)
               for dx in (-_ws / 2, _ws / 2)]
        _new, _n = EG.fillet_vertices_at(
            _PG(_bus["rings"][0], _bus["rings"][1:]), _ab, 1.5)
        if _n:
            _bus["rings"] = [[[round(x, 4), round(y, 4)] for x, y in r.coords]
                             for r in [_new.exterior] + list(_new.interiors)]
        print(f"[pf] 总线 + {len(_pf_objs) - 1} 根支节已合并为 1 个金属对象"
              f"（A/B 倒圆 {_n}/{len(_ab)} 个，r=1.5 µm）")

    # ---- 空气桥（本版默认不布；--bridges 才生成）----
    pf = design.components["pf"]
    _bl = []
    if args.bridges:
        from ..toolbox_metal import bridges as _BR
        try:
            _stub_offset = _um(design, pf.options.stub_offset)
        except Exception:                   # QM 的 Dict 包装取不到时用默认值
            _stub_offset = 200.0
        print(f"[bridge] stub_offset = {_stub_offset:.1f} µm")
        _bl = _BR.bridge_layout(
            L_bus=_um(design, pf.options.L_bus),
            L_ext=_um(design, pf.options.L_ext),
            L_stub=_um(design, pf.options.L1),
            d=_um(design, pf.options.d),
            R=_um(design, pf.options.R),
            w=_um(design, pf.options.w),
            gap_bus=_um(design, pf.options.gap_bus),
            w_stub=_um(design, pf.options.w_stub),
            gap_stub=_um(design, pf.options.gap_stub),
            n_stubs=int(pf.options.n_stubs),
            stub_offset=_stub_offset,
        )
        for _b in _bl:
            _b["chip"] = "C_chip"
            _b["name"] = f"{_b['name']}_pf"

        # ---- 谐振器：exact=每单元按自己的 trace；template=u0 模板 + pitch 复制 ----
        _drop_x = []
        _pitch_um = _um(design, args.pitch)
        _mode = getattr(args, "bridge_mode", spec.BRIDGE_MODE)
        for i in range(args.units):
            res = design.components[f"u{i}_res"]
            _px = _um(design, res.options.pos_x)
            _cl = _um(design, res.options.coupling_length)
            _wtr = _um(design, res.options.trace_width)
            _wbs = _um(design, res.options.bus_width)
            _gbs = _um(design, res.options.bus_gap)
            _yc = -(0.5 * _wbs + 0.5 * _gbs + 0.5 * _wtr)
            _ko = (_px - 0.5 * _cl, _px + 0.5 * _cl,
                   _yc - 0.5 * _wtr - _gbs, 0.5 * _wbs + _gbs)
            _drop_x.append((_ko[0], _ko[1]))
            if _mode == "template" and i != 0:
                continue
            _res_o = next((o for o in data["objects"]
                           if o["name"] == f"trace_u{i}_res"), None)
            if _res_o is None:
                continue
            _rb = _BR.resonator_bridges(
                _res_o["rings"][0],
                _um(design, res.options.trace_width),
                _um(design, res.options.trace_gap),
                keepout=_ko)
            print(f"[bridge] u{i} 耦合段禁区 x[{_ko[0]:.0f},{_ko[1]:.0f}] "
                  f"y[{_ko[2]:.0f},{_ko[3]:.0f}]")
            for _b in _rb:
                _b["chip"] = "C_chip"
                _b["segment"] = f"{_b['segment']}_u{i}"
                _b["tag"] = f"{_b['tag']}_u{i}"
                _b["name"] = f"{_b['name']}_u{i}"
                if _mode == "template":
                    _b["replicate"] = {"dx_um": round(_pitch_um, 6),
                                       "clones": args.units - 1}
            _bl = _bl + _rb
            if _mode == "template":
                print(f"[bridge] u0 模板 {len(_rb)} 座 -> 按 {_pitch_um:.1f} µm "
                      f"复制到其余 {args.units - 1} 个单元")
            else:
                print(f"[bridge] u{i} 谐振器 {len(_rb)} 座"
                      f"（{len({x['segment'] for x in _rb})} 条直段）")

        # ---- 任一耦合段正上方的总线桥都要剔除（桥墩会落进耦合段的缝里）----
        _keep, _dropped = [], []
        for _b in _bl:
            if (_b["segment"].startswith("feed")
                    and any(x0 - 60 <= _b["xc"] <= x1 + 60 for x0, x1 in _drop_x)):
                _dropped.append(_b["name"])
                continue
            _keep.append(_b)
        if _dropped:
            print(f"[bridge] 耦合段上方剔除 {len(_dropped)} 座总线桥: {_dropped}")
        _bl = _keep
    else:
        print("[bridge] --bridges 未启用：本次导出不含空气桥")

    data["bridges"] = _bl

    # ---- 负片逐个保留（不合并）：便于检查/复用，不影响建模（ground 仍用合并结果）----
    _ets = []
    for _row in design.qgeometry.tables.get("poly").itertuples(index=False)             if hasattr(design.qgeometry.tables.get("poly"), "itertuples") else []:
        if not bool(getattr(_row, "subtract", False)):
            continue
        _comp = design._components.get(int(_row.component))
        _cname = _comp.name if _comp is not None else "?"
        _g = _row.geometry
        _ets.append(dict(name=f"{_row.name}_{_cname}", chip=str(_row.chip),
                         layer=int(_row.layer),
                         rings=[[[round(x, 4), round(y, 4)] for x, y in r.coords]
                                for r in [_g.exterior] + list(_g.interiors)]))
    data["etches"] = _ets
    print(f"[etch] 保留 {len(_ets)} 个原始负片: "
          f"{[e['name'] for e in _ets]}")

    # ---- 顶片（Flip 层）尺寸：宽 = base 宽；长 = 两支节之间再各让一个桥间距 ----
    _c_chip = data["chips"]["C_chip"]["ground"]          # [x0, y0, x1, y1]
    _lbus = _um(design, pf.options.L_bus)
    _pitch = 200.0                                       # 桥间距
    _xj1, _xj2 = -0.5 * _lbus, +0.5 * _lbus
    _q_new = [round(_xj1 + _pitch, 4), round(_c_chip[1], 4),
              round(_xj2 - _pitch, 4), round(_c_chip[3], 4)]
    _q_old = data["chips"]["Q_chip"]["ground"]
    data["chips"]["Q_chip"]["ground"] = _q_new
    print(f"[flip] 顶片 Q_chip: x[{_q_new[0]:.0f}, {_q_new[2]:.0f}] "
          f"({_q_new[2] - _q_new[0]:.0f} µm)  y[{_q_new[1]:.0f}, {_q_new[3]:.0f}] "
          f"({_q_new[3] - _q_new[1]:.0f} µm, 与 base 同宽)")
    print(f"[flip]   原 x[{_q_old[0]:.0f}, {_q_old[2]:.0f}] → "
          f"支节 x=±{_lbus / 2:.0f} 各内缩 {_pitch:.0f} µm")
    # 多比特检查：所有 Q_chip 负片（每个比特的 Moat 洞）都要落在 flip 层内
    for _e in _ets:
        if _e["chip"] != "Q_chip":
            continue
        _xs = [p[0] for r in _e["rings"] for p in r]
        _ys = [p[1] for r in _e["rings"] for p in r]
        if (_xs and (min(_xs) < _q_new[0] or max(_xs) > _q_new[2]
                     or min(_ys) < _q_new[1] or max(_ys) > _q_new[3])):
            print(f"[flip] ⚠ {_e['name']} 超出 flip 层 x[{min(_xs):.0f},{max(_xs):.0f}] "
                  f"y[{min(_ys):.0f},{max(_ys):.0f}] —— 需要加宽顶片")
        else:
            print(f"[flip] ✓ {_e['name']} 在 flip 层内")

    if _bl:
        from ..toolbox_metal import bridges as _BR
        print("[bridge] 共 %d 座:" % len(_bl))
        for _seg, _n, _p, _k in _BR.summarize(_bl):
            print(f"   {_seg:<8} {_n:4d} 座  间距 {_p:6.1f} µm  桥型 {_k}"
                  f"  (a={[x for x in _bl if x['segment']==_seg][0]['a']:.0f},"
                  f" b={[x for x in _bl if x['segment']==_seg][0]['b']:.0f})")

    # ---- 23° 尖角：在**导出端**做多边形倒角（规则：内角 < 60°，半径 1.5 µm）。
    #      阵列里每个谐振器都有一个对应尖角，必须逐个倒，不能只取最尖的那一个。
    _R23 = 1.5
    _tip23 = []
    _eo = next((o for o in data["objects"]
                if o["chip"] == "C_chip" and o["subtract"]), None)
    if _eo is not None:
        import math as _m
        _P = _eo["rings"][0]
        _cands = []
        for _i in range(len(_P)):
            _a, _b, _c = _P[_i - 1], _P[_i], _P[(_i + 1) % len(_P)]
            _v1 = (_a[0] - _b[0], _a[1] - _b[1])
            _v2 = (_c[0] - _b[0], _c[1] - _b[1])
            _l1, _l2 = _m.hypot(*_v1), _m.hypot(*_v2)
            if _l1 < 1e-9 or _l2 < 1e-9:
                continue
            _cs = max(-1.0, min(1.0, (_v1[0] * _v2[0] + _v1[1] * _v2[1]) / (_l1 * _l2)))
            _ang = _m.degrees(_m.acos(_cs))
            if _ang < 60.0:
                _cands.append((_ang, _b[0], _b[1]))
        if _cands:
            # 这些是“直线缝上沿 × R35 圆弧”的交点：圆弧一端来自第一转弯
            # 缝隙外沿，但交点本身确实有约 31° 的尖角，需要倒。
            _tip23 = [[round(_x, 4), round(_y, 4)] for _, _x, _y in _cands]
            _angs = [a for a, _, _ in _cands]
            print(f"[fillet] 尖角 {len(_cands)} 个"
                  f"（{min(_angs):.1f}°…{max(_angs):.1f}°） -> "
                  f"写入地面 fillet_targets r={_R23:g} µm")

    # ---- 清掉布尔合并留下的亚微米退化边 / 微小三角形 ----
    # Cbit C/D 角会出现边长约 0.036 µm 的小三角。原先 simplify(0.02) 小于
    # 该三角形的高（约 0.031 µm），退化边会留下来。0.10 µm 能并掉这些
    # 退化边和过密的圆弧采样，且不动约 3.5 µm 的 23° 短边；合并后
    # etch_C_chip 的 minimum_clearance > 1 µm（坐标单位就是 µm）。
    _ETCH_SIMPLIFY_UM = 0.10
    for _o in data["objects"]:
        if _o.get("name") != "etch_C_chip" or len(_o.get("rings") or []) != 1:
            continue
        from shapely.geometry import Polygon as _PG0
        _p0 = _PG0(_o["rings"][0], _o["rings"][1:])
        _q0 = _p0.simplify(_ETCH_SIMPLIFY_UM, preserve_topology=True)
        if _q0.is_valid and _q0.geom_type == "Polygon":
            _o["rings"] = [[[round(x, 4), round(y, 4)] for x, y in r.coords]
                           for r in [_q0.exterior] + list(_q0.interiors)]

    # ---- 弧段：拟合 → 3 点弧 → 验证，通过才写 segments ----
    from ..toolbox_metal import arcfit as _AF
    _okc = 0
    for _o in data["objects"]:
        if len(_o["rings"]) != 1:
            continue
        _seg, _inf = _AF.fit_and_check(_o["rings"][0])
        if _seg:
            _o["segments"] = _seg
            _okc += 1
            print(f"[arc] {_o['name']:<16} {_inf['pts']:4d}点 → {_inf['segs']:3d}段"
                  f"({_inf['arcs']:2d}弧)  面积{_inf['area']:.3f}% 偏差{_inf['dev']:.2f}µm")
        else:
            _o.pop("segments", None)
            print(f"[arc] {_o['name']:<16} 折线（验证未通过: "
                  f"面积{_inf['area']:.3f}% 偏差{_inf['dev']:.2f}µm）")
    print(f"[arc] {_okc} 个对象使用弧段")

    # ---- 保拓扑简化：0.02 µm 容差，砍顶点数（几何/布尔都更快）----
    from shapely.geometry import Polygon as _PGs
    _before = _after = 0
    _amax = 0.0
    for _o in data["objects"]:
        if _o.get("segments"):      # 已有弧段的对象：环不再改，避免与 segments 不一致
            continue
        _pg = _PGs(_o["rings"][0], _o["rings"][1:])
        if not _pg.is_valid:
            continue
        _sp = _pg.simplify(0.02, preserve_topology=True)
        if _sp.is_empty or _sp.geom_type != "Polygon":
            continue
        _amax = max(_amax, abs(_sp.area - _pg.area) / max(_pg.area, 1e-9) * 100)
        _before += sum(len(r) for r in _o["rings"])
        _o["rings"] = [[[round(x, 4), round(y, 4)] for x, y in r.coords]
                       for r in [_sp.exterior] + list(_sp.interiors)]
        _after += sum(len(r) for r in _o["rings"])
    if _before:
        print(f"[simplify] 顶点 {_before} → {_after}（-{100*(1-_after/_before):.0f}%）, "
              f"面积最大偏差 {_amax:.4f}%")

    # ---- 端口：PF 的 p1/p2 引脚线跨的是"缝"而不是导体宽度，不符合
    #      ``pin_port_quad`` 的标准约定，所以按已验证的 PF 几何公式生成。
    #      ``spec.PORT_PINS`` 只决定"哪两个端口 / 阻抗"。
    pf = design.components["pf"]
    w = _um(design, pf.options.w)
    g = _um(design, pf.options.gap_bus)
    lbus = _um(design, pf.options.L_bus)
    lext = _um(design, pf.options.L_ext)
    data["ports"] = []
    h = 0.5 * lbus
    for comp, tag, z0 in spec.PORT_PINS:
        out = -1 if tag == "p1" else +1
        x_end = -h - lext if out < 0 else h + lext
        xa = x_end if out > 0 else x_end - g
        xb = xa + g
        chip = str(design.components[comp].options.chip)
        data["ports"].append({
            "name": f"Port_{comp}_{tag}",
            "chip": chip,
            "z_um": data["chips"][chip]["z_um"] if chip in data["chips"] else 0.0,
            "quad": [[round(xa, 4), round(-w / 2, 4)],
                     [round(xb, 4), round(-w / 2, 4)],
                     [round(xb, 4), round(+w / 2, 4)],
                     [round(xa, 4), round(+w / 2, 4)]],
            "intline": {"start": [round(x_end, 4), 0.0],
                        "end": [round(x_end + out * g, 4), 0.0]},
            "z0_ohm": float(z0),
        })

    # ---- 倒角目标点 ----
    # 每单元：谐振器短接端 2 + Cbit C/D 2；每根支节：末端 2 + 基部 2。
    tg = []
    for i in range(args.units):
        res = design.components[f"u{i}_res"]
        px = _um(design, res.options.pos_x)
        cl = _um(design, res.options.coupling_length)
        wtr = _um(design, res.options.trace_width)
        wbs = _um(design, res.options.bus_width)
        gbs = _um(design, res.options.bus_gap)
        yc = -(wbs / 2 + gbs + wtr / 2)
        x_short = px - cl / 2
        tg += [[round(x_short, 4), round(yc - wtr / 2, 4)],
               [round(x_short, 4), round(yc - wtr / 2 - gbs, 4)]]

        # Cbit 脖子–圆盘缝隙的 C/D 两角（金属 A/B 已在组件里倒圆）
        cb = design.components[f"u{i}_cbit"]
        cp = cb.parse_options()
        r_pad = float(cp["r_pad"])
        hg = 0.5 * float(cp["feed_width"]) + float(cp["gap"])
        yg = -math.sqrt(max((r_pad + float(cp["gap"])) ** 2 - hg * hg, 0.0))
        th = math.radians(float(cp["orientation"]))
        ccx, ccy = float(cp["pos_x"]), float(cp["pos_y"])
        for sx in (-1, 1):
            lx, ly = sx * hg, yg
            gx = ccx + lx * math.cos(th) - ly * math.sin(th)
            gy = ccy + lx * math.sin(th) + ly * math.cos(th)
            tg.append([round(gx * 1e3, 4), round(gy * 1e3, 4)])
        print(f"[fillet] u{i}: 短接端 x={x_short:.1f} µm  "
              f"Cbit C/D = ({tg[-2][0]:.1f},{tg[-2][1]:.1f}) / "
              f"({tg[-1][0]:.1f},{tg[-1][1]:.1f}) µm")

    d_ = _um(design, pf.options.d)
    R = _um(design, pf.options.R)
    lbus = _um(design, pf.options.L_bus)
    L1s = _um(design, pf.options.L1)
    L2s = _um(design, pf.options.L2) if "L2" in pf.options else L1s
    ws, gs = _um(design, pf.options.w_stub), _um(design, pf.options.gap_stub)
    n = int(pf.options.n_stubs)
    off = _um(design, pf.options.stub_offset) if "stub_offset" in pf.options else 200.0
    L3 = _um(design, pf.options.L3) if "L3" in pf.options else L1s
    L4 = _um(design, pf.options.L4) if "L4" in pf.options else L2s
    from ..qlibrary.purcell_filter import stub_layout
    wb, gb = _um(design, pf.options.w), _um(design, pf.options.gap_bus)
    for x, side, sy, L in stub_layout(lbus, L1s, L2s, L3, L4, off, n):
        s_c = L - (d_ - R) - 0.5 * math.pi * R
        xt = x + side * (R + s_c)
        # ① 支节末端短接到地：缝隙方头地平面上的 2 个角
        for dy in (ws / 2 + gs,):
            tg += [[round(xt, 4), round(sy * (d_ - dy), 4)],
                   [round(xt, 4), round(sy * (d_ + dy), 4)]]
        # ② 支节与总线连接处：地面缝隙的 2 个角（C/D）；
        #    A/B 两个金属角已经在合并 bus 时直接用几何倒圆，不再进 JSON。
        y_gap = sy * (wb / 2 + gb)
        for dx in (-(ws / 2 + gs), (ws / 2 + gs)):
            tg += [[round(x + dx, 4), round(y_gap, 4)]]

    tg += _tip23
    data["chips"]["C_chip"]["fillet_targets"] = tg

    print(f"[n] {args.units} 单元  {n} 根支节  倒角目标 {len(tg)} 个"
          f"（5×{args.units} + 4×{n} = {5 * args.units + 4 * n}）")

    # ---- 最终修复：4 位小数取整可能让密集倒角环自交，AEDT 会拒绝建面 ----
    from shapely.geometry import Polygon as _PG2
    _fixed = 0
    for _seq in (data["objects"], data.get("etches", [])):
        for _o in _seq:
            _pg = _PG2(_o["rings"][0], _o["rings"][1:])
            if _pg.is_valid:
                continue
            _q = _pg.buffer(0)
            _parts = list(_q.geoms) if _q.geom_type == "MultiPolygon" else [_q]
            if not _parts:
                continue
            _q = max(_parts, key=lambda g: g.area)
            _rings = [[[round(x, 4), round(y, 4)] for x, y in r.coords]
                      for r in [_q.exterior] + list(_q.interiors)]
            # 取整后可能又自交（密集倒角），这时保留原始浮点坐标
            if not _PG2(_rings[0], _rings[1:]).is_valid:
                _rings = [[[x, y] for x, y in r.coords]
                          for r in [_q.exterior] + list(_q.interiors)]
            _o["rings"] = _rings
            _o.pop("segments", None)
            _fixed += 1
    if _fixed:
        print(f"[repair] {_fixed} 个自交环已用 buffer(0) 修复")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"文件 {out}  {out.stat().st_size / 1024:.0f} KB  对象 {len(data['objects'])}  端口 {len(data['ports'])}")
    if getattr(args, "netlist", None):
        nl = export_netlist(design, bridges=bool(args.bridges),
                            bridge_mode=getattr(args, "bridge_mode", None))
        nl_path = (out.with_name(out.stem + ".netlist.json")
                   if args.netlist == "AUTO" else Path(args.netlist))
        nl_path.parent.mkdir(parents=True, exist_ok=True)
        nl_path.write_text(json.dumps(nl, ensure_ascii=False, indent=1),
                           encoding="utf-8")
        print(f"网表 {nl_path}  {nl_path.stat().st_size / 1024:.0f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
