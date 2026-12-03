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
import copy
import hashlib
import json
import math
from pathlib import Path

from .. import spec
from ..designs.assemble import build_array
from ..toolbox_python.console import safe_console

OUT = Path(__file__).resolve().parent.parent / "out"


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


def load_plan_netlist(path) -> dict:
    """读 ``--plan-from`` 锚点网表；必须是带 ``bridges.plan`` 的区间网表。"""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:                            # noqa: BLE001
        raise ValueError(f"读取 --plan-from 失败：{path}：{exc}") from exc
    if not isinstance(data, dict) or not (data.get("bridges") or {}).get("plan"):
        raise ValueError(f"--plan-from 网表没有 bridges.plan：{path}")
    return data


def design_fingerprint(data: dict) -> str:
    """设计拓扑指纹：只含实例/段/支节/芯片与单元数，不含长度或位置。

    用于 ``--plan-from``：同一设计的不同 ``L_c`` 取值指纹相同；4 支节与
    2 支节、10 单元与单腔等拓扑不同的网表指纹不同。
    """
    insts = sorted(
        (str(i.get("name")), str(i.get("kind") or i.get("label") or ""))
        for i in data.get("instances") or [] if isinstance(i, dict))
    segs = sorted(
        (str(s.get("id") or ""), str(s.get("role") or ""))
        for s in data.get("segments") or [] if isinstance(s, dict))
    stubs = sorted(str(s.get("id")) for s in data.get("segments") or []
                   if isinstance(s, dict) and s.get("role") == "stub")
    payload = {
        "n_units": (data.get("meta") or {}).get("n_units"),
        "instances": insts,
        "segments": segs,
        "stubs": stubs,
        "chips": sorted(str(k) for k in (data.get("chips") or {})),
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def merge_plan_bundle(data: dict, anchor: dict) -> dict:
    """plan bundle v2：把锚点的 ``seeds`` / ``sizes`` / ``plan`` 复用到当前网表。

    固定腔长 sweep 改 ``L_c`` 会同时改臂长，按当前几何重排臂座会得到不同
    指纹。这里只换桥座本身；``bridges.keepouts`` 与 ``splice.keepouts``
    保留当前取值，构建端仍按当前几何复查禁区。

    锚点与当前设计必须拓扑一致（``design_fingerprint``）；4 支节锚点套到
    2 支节设计、template 只含 u0 的锚点套到 10 单元设计都会被拒绝。
    ``splice.seed_cs`` 随新 seeds 一起重写，避免同一网表里两套种子视图。
    """
    ab = anchor.get("bridges") or {}
    if not ab.get("plan"):
        raise ValueError("--plan-from 锚点网表没有 bridges.plan")
    afp = design_fingerprint(anchor)
    dfp = design_fingerprint(data)
    if afp != dfp:
        raise ValueError(
            f"--plan-from 锚点设计指纹 {afp[:19]} 与当前设计 {dfp[:19]} 不一致")
    bb = data.setdefault("bridges", {})
    for key in ("seeds", "sizes", "plan"):
        bb[key] = copy.deepcopy(ab.get(key))
    splice = data.setdefault("splice", {})
    splice["seed_cs"] = [
        {
            "segment": s.get("segment") or s.get("group"),
            "seed": copy.deepcopy(s.get("seed")),
            "n": s.get("n"),
            "pitch": s.get("pitch"),
        }
        for s in bb.get("seeds") or []
    ]
    return data


def load_pf_json(path) -> dict:
    """读 ``--pf-json``：一个 PF 选项字典；读不了或不是对象时抛 ValueError。"""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:                            # noqa: BLE001
        raise ValueError(f"读取 --pf-json 失败：{path}：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"--pf-json 必须是 JSON 对象：{path}")
    return data


def merge_pf_opts(overrides: dict | None = None, *, n=None, lbus=None,
                  l_stub=None) -> dict:
    """PF 参数合并：``spec.PF_OPTS`` 为底 → ``overrides`` → 显式命令行参数。"""
    opts = dict(spec.PF_OPTS)
    if overrides:
        opts.update(overrides)
    if n is not None:
        opts["n_stubs"] = n
    if lbus is not None:
        opts["L_bus"] = lbus
    if l_stub is not None:
        for key in ("L1", "L2", "L3", "L4"):
            opts[key] = l_stub
    return opts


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


def export_transmon_swap_netlist(design=None, *, write: bool = False,
                                 **kwargs) -> dict:
    """换比特结构：assemble.build_transmon_swap() → 同一份 export_netlist。"""
    from ..designs.assemble import build_transmon_swap
    data = export_netlist(design if design is not None
                          else build_transmon_swap(), **kwargs)
    if write:
        _write_json(data, HANDOFF_DIR / "transmon_swap_netlist.json")
    return data


def export_pf_only_netlist(design=None, *, write: bool = False,
                           pf_opts: dict | None = None,
                           **kwargs) -> dict:
    """只建 PF：assemble.build_pf_only() → 同一份 export_netlist。

    设计里只有一个 PurcellFilter 实例、芯片只留 C_chip，没有任何 unit。
    ``pf_opts`` 是 PF 选项覆盖（``spec.PF_OPTS`` 为底合并）；默认不写盘，
    ``write=True`` 时写 ``out/pf_only_netlist.json``。
    """
    from ..designs.assemble import build_pf_only
    if design is None:
        design = build_pf_only(pf_opts=pf_opts)
    data = export_netlist(design, **kwargs)
    if write:
        _write_json(data, HANDOFF_DIR / "pf_only_netlist.json")
    return data


def minimum_clearance_um(netlist: dict, stage: str = "after_hygiene") -> float:
    """从网表几何算最小间隙（µm）。实现见 toolbox_metal/clearance.py。"""
    from ..toolbox_metal.clearance import minimum_clearance_um as _mc
    return _mc(netlist, stage=stage)


def main(argv=None) -> int:
    """导出 Qaotu 网表。旧路径的绝对坐标 JSON 已退役。"""
    safe_console()
    ap = argparse.ArgumentParser(description="导出 Qaotu 网表")
    ap.add_argument("--n", type=int, default=None, help="支节根数 2/4")
    ap.add_argument("--units", type=int, default=spec.UNITS, help="比特数（Q 盘圆心个数）")
    ap.add_argument("--pitch", default=spec.PITCH, help="相邻 Q 盘圆心距离")
    ap.add_argument("--unit-mirror", choices=("x",), default=None,
                    help="opt-in 整单元镜像：x=关于该单元 Q 圆心竖线镜像所有成员")
    ap.add_argument("--mirror-units", default=None,
                    help="整单元镜像的单元号，逗号分隔；缺省全部")
    ap.add_argument("--lbus", default=None,
                    help="PF 上排支节接点之间的总线长度（显式值）")
    ap.add_argument("--l-stub", default=None)
    ap.add_argument("--pf-json", default=None,
                    help="PF 选项覆盖 JSON；键如 n_stubs / L_bus / w_stub")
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
    ap.add_argument("--bridges", action="store_true", default=True,
                    help="网表声明空气桥（默认声明；渲染端再用 --bridges 决定是否建）")
    ap.add_argument("--bridge-mode", choices=("exact", "template"),
                    default=spec.BRIDGE_MODE,
                    help="exact=逐单元布桥(0误差)；template=u0模板复制(快)")
    ap.add_argument("--no-cache", action="store_true",
                    help="不复用布桥布局缓存，强制重新计算")
    ap.add_argument("--coupling-range", default=None,
                    help="lo:hi，显式开启区间桥计划（一套桥座覆盖该 L_c 区间）")
    ap.add_argument("--bridge-edge-um", type=float,
                    default=spec.BRIDGE_EDGE_CLEAR_UM,
                    help="区间计划的桥板到禁区净距 µm，默认 12")
    ap.add_argument("--plan-anchor", type=float, default=None,
                    help="区间计划的锚点 L_c µm；缺省取 spec.COUPLING_LENGTHS")
    ap.add_argument("--plan-from", default=None,
                    help="复用锚点网表的区间桥计划（bridges.seeds/sizes/plan）；"
                         "当前取值的 keepouts 保留")
    ap.add_argument("--native-sweep", dest="native_sweep", action="store_true",
                    help="写 opt-in 的 native_sweep 图元配方（臂长/腔长轴，离线生成）")
    ap.add_argument("--native-axis", choices=("arm", "res_length", "cl"),
                    default="arm",
                    help="原生轴：arm=臂长 arm_i；res_length=腔长 res_length_i；"
                         "cl=实验耦合长度 cl_i + res_length_i（需 "
                         "--native-experimental-lc）")
    ap.add_argument("--native-experimental-lc", dest="native_experimental_lc",
                    action="store_true",
                    help="显式允许实验 cl 轴（默认仍拒绝）")
    ap.add_argument("--native-cl-only", dest="native_cl_only",
                    action="store_true",
                    help="实验 cl 轴只生成 cl_i，不附带 res_length_i 轴")
    ap.add_argument("--native-skip-bridges", dest="native_skip_bridges",
                    action="store_true",
                    help="cl 原生扫参不把臂桥写进配方；桥保持锚点静态")
    ap.add_argument("--native-res-span", dest="native_res_span", type=float,
                    default=100.0,
                    help="实验 cl 轴同时生成的 res_length_i 半宽（µm），默认 100；"
                         "仅 --native-axis cl 且未给 --native-cl-only 时使用")
    ap.add_argument("--native-unit", default="0",
                    help="原生轴对应的单元号，默认 0；all=全部单元各一条轴")
    ap.add_argument("--native-lo", type=float, default=None,
                    help="原生轴下界（µm）")
    ap.add_argument("--native-hi", type=float, default=None,
                    help="原生轴上界（µm）")
    ap.add_argument("--native-span", type=float, default=None,
                    help="每个单元各自的包络半宽（µm），即 anchor±span；"
                         "与 --native-lo/--native-hi 互斥")
    ap.add_argument("--native-steps", type=int, default=5, choices=(3, 5),
                    help="每个轴的样本数：5=两端+中点+锚点，3=两端+锚点")
    ap.add_argument("--native-anchor", type=float, default=None,
                    help="原生轴锚点（µm）；只用于单单元，缺省取当前设计值")
    ap.add_argument("--out", default=None, help="缺省 out/u<units>_netlist.json")
    ap.add_argument("--contract-v2", action="store_true",
                    help="启用声明式合同 v2（写 version:2 与 declarations 块）")
    ap.add_argument("--flip-primitives", dest="flip_primitives",
                    action="store_true", default=spec.FLIP_PRIMITIVES,
                    help="默认开启：Flip Q 层金属写原生图元面"
                         "（circle/arc/polyline + 后倒角点）")
    ap.add_argument("--no-flip-primitives", dest="flip_primitives",
                    action="store_false",
                    help="关闭 Flip 图元，回到 4 行金属 local_contours")
    ap.add_argument("--netlist", nargs="?", const="AUTO", default=None,
                    help="已退役：网表是唯一输出，本参数被忽略")
    args = ap.parse_args(argv)

    mirror_units = None
    if args.mirror_units:
        try:
            mirror_units = [int(x.strip()) for x in args.mirror_units.split(",")
                            if x.strip()]
        except ValueError:
            print(f"[参数] --mirror-units 需要逗号分隔的整数，"
                  f"收到 {args.mirror_units!r}")
            return 2
    _mirror_kw = {}
    if args.unit_mirror is not None:
        _mirror_kw = dict(unit_mirror=args.unit_mirror,
                          mirror_units=mirror_units)
    elif mirror_units is not None:
        print("[参数] --mirror-units 需要同时给 --unit-mirror x")
        return 2

    plan_range = None
    if args.coupling_range:
        try:
            _lo, _hi = args.coupling_range.split(":")
            plan_range = (float(_lo), float(_hi))
        except ValueError:
            print(f"[参数] --coupling-range 需要 lo:hi，收到 {args.coupling_range!r}")
            return 2
        if not plan_range[0] < plan_range[1]:
            print(f"[参数] --coupling-range 需要 lo<hi，收到 {args.coupling_range!r}")
            return 2

    plan_from = None
    if args.plan_from:
        try:
            plan_from = load_plan_netlist(args.plan_from)
        except ValueError as exc:
            print(f"[参数] {exc}")
            return 2
        if plan_range:
            print("[参数] --plan-from 已带区间计划，忽略 --coupling-range")
            plan_range = None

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

    overrides = {}
    if args.pf_json:
        try:
            overrides = load_pf_json(args.pf_json)
        except ValueError as exc:
            print(f"[参数] {exc}")
            return 2
    pf_opts = merge_pf_opts(overrides, n=args.n, lbus=args.lbus,
                            l_stub=args.l_stub)

    design = build_array(args.units, unit_pitch=args.pitch, freqs=freqs,
                         coupling_lengths=cls, res_lengths=res_lengths,
                         bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
                         pf_opts=pf_opts,
                         res_length_shorten=spec.RES_LENGTH_SHORTEN,
                         res_end_extension=spec.RES_END_EXTENSION,
                         **_anchor_kw, **_mirror_kw)
    bad = validate_contract(design, args.units)
    if bad:
        print("[契约检查] 导出依赖不满足：")
        for b in bad:
            print("   ✗ " + b)
        print("   → 请检查组件名 / 参数名 / 行名，或更新本文件的 REQUIRED_* 列表")
        return 3

    native_axes = None
    native_samples = None
    multi_samples = None
    is_lc = args.native_axis == "cl"
    if args.native_sweep:
        if res_lengths is None or freqs is not None:
            print("[参数] 原生扫参需要显式 --lengths；--freq/--freqs 不支持")
            return 2
        if plan_range or plan_from is not None:
            print("[参数] 原生扫参与区间桥计划/plan-from 不能同时使用")
            return 2
        if is_lc and not args.native_experimental_lc:
            print("[参数] cl 轴是实验性 L_c 轴，需显式 --native-experimental-lc；"
                  "默认仍拒绝")
            return 2
        unit_arg = str(args.native_unit).strip().lower()
        if unit_arg == "all":
            targets = list(range(args.units))
        else:
            try:
                _u = int(unit_arg)
            except ValueError:
                print(f"[参数] --native-unit 需要 0..{args.units - 1} 或 all，"
                      f"收到 {args.native_unit!r}")
                return 2
            if not (0 <= _u < args.units):
                print(f"[参数] --native-unit {_u} 越界（units={args.units}）")
                return 2
            targets = [_u]
        if args.native_anchor is not None and len(targets) > 1:
            print("[参数] --native-anchor 只用于单单元；all 模式请用 --native-span")
            return 2

        def _export(d):
            return export_netlist(d, bridges=True, bridge_mode=args.bridge_mode,
                                  use_cache=not args.no_cache,
                                  contract_v2=args.contract_v2)

        def _export_nb(d):
            return export_netlist(d, bridges=False, bridge_mode=args.bridge_mode,
                                  use_cache=not args.no_cache,
                                  contract_v2=args.contract_v2)

        multi_samples = None
        if is_lc:
            # 实验 10 单元 L_c：每单元 cl_i（190–240，锚点当前值）与
            # res_length_i（当前腔长 ±100 µm）两条轴，配方按二维仿射联合拟合。
            if args.native_anchor is not None:
                print("[参数] 实验 cl 轴锚点固定为当前设计值，不支持 --native-anchor")
                return 2
            if args.native_lo is not None or args.native_hi is not None:
                if args.native_span is not None:
                    print("[参数] --native-span 与 --native-lo/--native-hi 互斥")
                    return 2
                if args.native_lo is None or args.native_hi is None:
                    print("[参数] --native-lo 和 --native-hi 必须同时给")
                    return 2
                cl_lo_arg, cl_hi_arg = float(args.native_lo), float(args.native_hi)
                if not cl_lo_arg < cl_hi_arg:
                    print(f"[参数] --native-lo 必须小于 --native-hi，"
                          f"收到 [{cl_lo_arg},{cl_hi_arg}]")
                    return 2
            else:
                cl_lo_arg = cl_hi_arg = None
            if args.native_span is not None and not float(args.native_span) > 0:
                print(f"[参数] --native-span 必须为正，收到 {args.native_span}")
                return 2
            cl_only = bool(getattr(args, "native_cl_only", False))
            skip_bridges = bool(getattr(args, "native_skip_bridges", False))
            res_span = float(args.native_res_span)
            if not cl_only and not res_span > 0:
                print(f"[参数] --native-res-span 必须为正，收到 {res_span}")
                return 2

            anchor_net = _export_nb(design) if skip_bridges else _export(design)
            native_axes = []
            multi_samples = {}
            native_samples = {}
            for u in targets:
                comp = design.components[f"u{u}_res"]
                anchor_arm = float(design.parse_value(
                    comp.options["arm_length"])) * 1e3
                anchor_res = spec._to_mm(res_lengths[u]) * 1e3
                anchor_cl = float(design.parse_value(
                    comp.options["coupling_length"])) * 1e3
                n_arms = int(comp.options.get("n_arms") or 4)
                if cl_lo_arg is not None:
                    cl_lo, cl_hi = cl_lo_arg, cl_hi_arg
                elif args.native_span is not None:
                    cl_lo = anchor_cl - float(args.native_span)
                    cl_hi = anchor_cl + float(args.native_span)
                else:
                    cl_lo, cl_hi = anchor_cl - 10.0, anchor_cl + 40.0
                if not cl_lo < anchor_cl < cl_hi:
                    print(f"[参数] u{u} cl 轴需要 lo < anchor < hi，收到 "
                          f"[{cl_lo},{anchor_cl},{cl_hi}]")
                    return 2
                if cl_only:
                    samples = []
                    for cl in (cl_lo, anchor_cl, cl_hi):
                        if abs(cl - anchor_cl) <= 1e-12:
                            net = anchor_net
                        else:
                            cls2 = list(cls)
                            cls2[u] = f"{cl:g}um"
                            d = build_array(
                                args.units, unit_pitch=args.pitch,
                                freqs=None, coupling_lengths=cls2,
                                res_lengths=res_lengths,
                                bus_width=spec.BUS_WIDTH,
                                bus_gap=spec.BUS_GAP, pf_opts=pf_opts,
                                res_length_shorten=spec.RES_LENGTH_SHORTEN,
                                res_end_extension=spec.RES_END_EXTENSION,
                                **_anchor_kw)
                            c = d.components[f"u{u}_res"]
                            target_arm = (anchor_arm
                                          - (cl - anchor_cl) / n_arms)
                            c.options["arm_length"] = (
                                f"{target_arm / 1000.0:.12f}mm")
                            c.rebuild()
                            net = (_export_nb(d) if skip_bridges
                                   else _export(d))
                        samples.append((round(float(cl), 9), net))
                    native_samples[f"cl_{u}"] = samples
                    native_axes.append({
                        "param": f"cl_{u}", "kind": "cl", "unit": u,
                        "lo_um": round(cl_lo, 9), "hi_um": round(cl_hi, 9),
                        "anchor_um": anchor_cl})
                    continue
                res_lo, res_hi = anchor_res - res_span, anchor_res + res_span
                center_cl = 0.5 * (cl_lo + cl_hi)
                grid = [(cl_lo, res_lo), (cl_lo, res_hi),
                        (cl_hi, res_lo), (cl_hi, res_hi),
                        (anchor_cl, anchor_res), (center_cl, anchor_res)]
                pairs = []
                for cl, res in grid:
                    if (abs(cl - anchor_cl) <= 1e-12
                            and abs(res - anchor_res) <= 1e-12):
                        net = anchor_net
                    else:
                        cls2 = list(cls)
                        cls2[u] = f"{cl:g}um"
                        d = build_array(
                            args.units, unit_pitch=args.pitch, freqs=None,
                            coupling_lengths=cls2, res_lengths=res_lengths,
                            bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
                            pf_opts=pf_opts,
                            res_length_shorten=spec.RES_LENGTH_SHORTEN,
                            res_end_extension=spec.RES_END_EXTENSION,
                            **_anchor_kw)
                        c = d.components[f"u{u}_res"]
                        target_arm = (anchor_arm
                                      - (cl - anchor_cl) / n_arms
                                      + (res - anchor_res) / n_arms)
                        c.options["arm_length"] = f"{target_arm / 1000.0:.12f}mm"
                        c.rebuild()
                        net = _export(d)
                    pairs.append(({f"cl_{u}": round(float(cl), 9),
                                   f"res_length_{u}": round(float(res), 9)},
                                  net))
                native_axes.append({
                    "param": f"cl_{u}", "kind": "cl", "unit": u,
                    "lo_um": round(cl_lo, 9), "hi_um": round(cl_hi, 9),
                    "anchor_um": anchor_cl})
                native_axes.append({
                    "param": f"res_length_{u}", "kind": "res_length", "unit": u,
                    "lo_um": round(res_lo, 9), "hi_um": round(res_hi, 9),
                    "anchor_um": anchor_res})
                multi_samples[str(u)] = {
                    "params": [f"cl_{u}", f"res_length_{u}"],
                    "samples": pairs}
            if not cl_only:
                native_samples = {}
        else:
            if args.native_span is not None:
                if args.native_lo is not None or args.native_hi is not None:
                    print("[参数] --native-span 与 --native-lo/--native-hi 互斥")
                    return 2
                if not float(args.native_span) > 0:
                    print(f"[参数] --native-span 必须为正，收到 {args.native_span}")
                    return 2
            elif args.native_lo is None or args.native_hi is None:
                print("[参数] --native-sweep 需要 --native-lo 和 --native-hi，"
                      "或用 --native-span 给每个单元各自的包络")
                return 2

            def _rebuild_array():
                return build_array(args.units, unit_pitch=args.pitch, freqs=None,
                                   coupling_lengths=cls, res_lengths=res_lengths,
                                   bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
                                   pf_opts=pf_opts,
                                   res_length_shorten=spec.RES_LENGTH_SHORTEN,
                                   res_end_extension=spec.RES_END_EXTENSION,
                                   **_anchor_kw)

            native_axes = []
            native_samples = {}
            for u in targets:
                comp = design.components[f"u{u}_res"]
                anchor_arm = float(design.parse_value(
                    comp.options["arm_length"])) * 1e3
                anchor_res = spec._to_mm(res_lengths[u]) * 1e3
                n_arms = int(comp.options.get("n_arms") or 4)
                if args.native_axis == "res_length":
                    anchor = (float(args.native_anchor)
                              if args.native_anchor is not None else anchor_res)
                    step = 4e-4      # Δarm = Δres/4；让臂端落在同一 1e-4 µm 量化格
                else:
                    anchor = (float(args.native_anchor)
                              if args.native_anchor is not None else anchor_arm)
                    step = 1e-4
                if args.native_span is not None:
                    lo_in = anchor - float(args.native_span)
                    hi_in = anchor + float(args.native_span)
                else:
                    lo_in, hi_in = float(args.native_lo), float(args.native_hi)
                if not lo_in < anchor < hi_in:
                    print(f"[参数] u{u} 原生轴需要 lo < anchor < hi，收到 "
                          f"[{lo_in},{anchor},{hi_in}]")
                    return 2

                def _snap(value):
                    return anchor + round((float(value) - anchor) / step) * step

                lo, hi = _snap(lo_in), _snap(hi_in)
                if not lo < anchor < hi:
                    print(f"[参数] u{u} 原生轴包络太窄：lo={lo}, anchor={anchor}, hi={hi}")
                    return 2
                if args.native_steps == 3:
                    values = sorted({round(v, 9) for v in (lo, anchor, hi)})
                else:
                    values = sorted({round(v, 9) for v in
                                     (lo, _snap((lo + anchor) / 2.0), anchor,
                                      _snap((anchor + hi) / 2.0), hi)})
                param = f"{args.native_axis}_{u}"
                samples = []
                for value in values:
                    # 直接改臂长选项：右端固定、左端移动，几何严格仿射；
                    # 不走“腔长→臂长”求解，避免求解器 1 nm 容差污染样本。
                    target_arm = (float(value) if args.native_axis == "arm"
                                  else anchor_arm
                                  + (float(value) - anchor_res) / n_arms)
                    d = _rebuild_array()
                    c = d.components[f"u{u}_res"]
                    c.options["arm_length"] = f"{target_arm / 1000.0:.12f}mm"
                    c.rebuild()
                    samples.append((float(value), _export(d)))
                native_axes.append({"param": param,
                                    "kind": args.native_axis,
                                    "unit": u, "lo_um": values[0],
                                    "hi_um": values[-1], "anchor_um": anchor})
                native_samples[param] = samples

    data = export_netlist(design, bridges=True, bridge_mode=args.bridge_mode,
                          use_cache=not args.no_cache,
                          plan_range=plan_range,
                          plan_anchor=args.plan_anchor,
                          plan_edge_um=args.bridge_edge_um,
                          contract_v2=args.contract_v2,
                          native_axes=native_axes,
                          native_samples=native_samples,
                          multi_samples=multi_samples,
                          allow_lc=bool(is_lc and args.native_sweep),
                          flip_primitives=args.flip_primitives,
                          native_skip_bridges=skip_bridges)
    if native_axes:
        blk = data.get("native_sweep") or {}
        prims = sum(len(r["primitives"]) for r in blk.get("recipes") or [])
        if len(native_axes) == 1:
            ax = native_axes[0]
            print(f"[native] 轴 {ax['param']} "
                  f"[{ax['lo_um']:g},{ax['hi_um']:g}] 锚 {ax['anchor_um']:g} µm  "
                  f"图元 {prims}  "
                  f"参数 {blk.get('param_count')}  随变量 {blk.get('expr_count')}  "
                  f"指纹 {blk.get('fingerprint', '')[:23]}")
        else:
            print(f"[native] 轴 {len(native_axes)} 个（{native_axes[0]['param']} … "
                  f"{native_axes[-1]['param']}）  图元 {prims}  "
                  f"参数 {blk.get('param_count')}  随变量 {blk.get('expr_count')}  "
                  f"桥座 {(blk.get('seats') or {}).get('unit')}/"
                  f"{(blk.get('seats') or {}).get('total')}  "
                  f"指纹 {blk.get('fingerprint', '')[:23]}")
            for ax in native_axes:
                print(f"[native]   {ax['param']} "
                      f"[{ax['lo_um']:g},{ax['hi_um']:g}] 锚 {ax['anchor_um']:g} µm")
        lc = blk.get("lc_fillet")
        if lc:
            units = lc.get("units") or []
            if units:
                print(f"[native] 实验 L_c fillet {lc.get('class')} "
                      f"{len(units)} 个单元；u0 目标 "
                      f"{units[0].get('anchor_xy')} 表达式 "
                      f"{units[0].get('expression')}")
            else:
                print(f"[native] 实验 L_c fillet {lc.get('class')} "
                      f"目标 {lc.get('anchor_xy')} 表达式 {lc.get('expression')}")
    if plan_from is not None:
        try:
            merge_plan_bundle(data, plan_from)
        except ValueError as exc:
            print(f"[参数] {exc}")
            return 2
        fp = (data["bridges"].get("plan") or {}).get("fingerprint", "")
        print(f"[plan] 复用锚点 {args.plan_from} 指纹 {fp}")
    if args.out:
        out = Path(args.out)
    elif is_lc and args.native_sweep:
        out = OUT / f"u{args.units}_lc_res.json"
    else:
        out = OUT / f"u{args.units}_netlist.json"
    _write_json(data, out)
    n_bridges = sum(int(s.get("n") or 0) for s in data["bridges"].get("seeds") or [])
    print(f"网表 {out}  {out.stat().st_size / 1024:.0f} KB  "
          f"实例 {len(data['instances'])}  桥 {n_bridges}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
