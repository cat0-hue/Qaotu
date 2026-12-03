# -*- coding: utf-8 -*-
"""cli/run.py —— PF 阵列五步入口。

在仓库根目录运行::

    python -m Qaotu.src.cli.run define
    python -m Qaotu.src.cli.run assemble --units 8 --pitch 1.6mm
    python -m Qaotu.src.cli.run export --units 8 --out out/u8_nb.json
    python -m Qaotu.src.cli.run gui          # 图形建模助手

``build`` / ``check`` 只在有 AEDT 的机器上跑：它们直接转调
``out/build_hfss.py`` 和 ``out/check_model.py``。``gui`` 转调
``out/panel.py``（双击 ``建模助手.bat`` 的效果一样）。
"""

from __future__ import annotations

import argparse
import runpy
import sys
from pathlib import Path

from .. import spec
from ..toolbox_python.console import safe_console

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "out"

# 固定样片走各自 hook；u10 仍是原来的 spec 默认导出。GUI 页①只暴露
# 阵列 / PF，sample / swapped / transmon 保留给测试和调试。
SAMPLE_DESIGN_FILES = {
    "sample": "sample_netlist.json",
    "swapped": "swapped_netlist.json",
    "transmon": "transmon_swap_netlist.json",
    "pf_only": "pf_only_netlist.json",
}


def cmd_define(args) -> int:
    print("=" * 68)
    print("① spec")
    print("=" * 68)
    print(f"  units      = {spec.UNITS}")
    print(f"  pitch      = {spec.PITCH}")
    print(f"  bus w/g    = {spec.BUS_WIDTH} / {spec.BUS_GAP}")
    print(f"  PF stubs   = {spec.PF_N_STUBS} 根，offset = {spec.PF_STUB_OFFSET}，"
          f"总线外延余量 = {spec.PF_BUS_EXT_MARGIN}")
    if (getattr(spec, "PF_FIRST_UNIT", None) is not None
            and getattr(spec, "PF_FIRST_TURN_GAP", None) is not None):
        print(f"  PF L_bus   = {spec.PF_L_BUS}，基准 u{spec.PF_FIRST_UNIT} "
              f"第一转弯→最近枝节 = {spec.PF_FIRST_TURN_GAP}")
    else:
        print(f"  PF L_bus   = {spec.PF_L_BUS}，"
              f"最后一颗第一转弯→最近枝节 = {spec.PF_LAST_TURN_GAP}")
    print(f"  PF opts    = {spec.PF_OPTS}")
    print(f"  bridges    = {spec.BRIDGES}")
    print(f"  out netlist = {spec.OUT_NETLIST}")
    print("-" * 78)
    print(f"  {'u':>2}  {'腔长 L_res/mm':>14}  {'耦合长度':>12}  "
          f"{'等效 f/GHz':>10}  {'目标 f/GHz':>10}")
    for r in spec.table():
        print(f"  {r['unit']:>2}  {r['res_length_mm']:14.6f}  "
              f"{r['coupling_length']:>12}  {r['freq_ghz']:10.4f}  "
              f"{r['target_freq']:10.4f}")
    _qc = [r for r in spec.table() if r["qc_target"] is not None]
    if _qc:
        print("  目标 Qc（参考，不参与几何）: "
              + ", ".join(f"u{r['unit']}={r['qc_target']}" for r in _qc))
    return 0


def cmd_assemble(args) -> int:
    from ..designs.assemble import build_array

    print("=" * 68)
    print(f"② 装配（units={args.units}, pitch={args.pitch}）")
    print("=" * 68)
    if args.freqs:
        freqs = [float(x) for x in args.freqs.split(",")]
        res_lengths = None
    elif getattr(args, "lengths", None):
        freqs = None
        res_lengths = [x.strip() for x in args.lengths.split(",")]
    elif args.units == 1:
        freqs = [args.freq]
        res_lengths = None
    else:
        freqs = None
        res_lengths = spec.RES_LENGTHS
    cls = ([x.strip() for x in args.coupling_lengths.split(",")]
           if args.coupling_lengths else spec.COUPLING_LENGTHS)
    mirror_kw = {}
    if getattr(args, "unit_mirror", None) is not None:
        mirror_units = None
        if getattr(args, "mirror_units", None):
            try:
                mirror_units = [int(x) for x in args.mirror_units.split(",")
                                if x.strip()]
            except ValueError:
                print(f"[参数] --mirror-units 需要逗号分隔的整数，"
                      f"收到 {args.mirror_units!r}")
                return 2
        mirror_kw = dict(unit_mirror=args.unit_mirror,
                         mirror_units=mirror_units)
    design = build_array(args.units, unit_pitch=args.pitch, freqs=freqs,
                         coupling_lengths=cls, res_lengths=res_lengths,
                         bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
                         pf_opts=dict(spec.PF_OPTS),
                         res_length_shorten=spec.RES_LENGTH_SHORTEN,
                         res_end_extension=spec.RES_END_EXTENSION,
                         **mirror_kw)
    for i in range(args.units):
        r = design.components[f"u{i}_res"]
        u = design.components[f"u{i}_unit"]
        print(f"  u{i}: cl={float(design.parse_value(r.options.coupling_length)) * 1e3:6.1f} µm  "
              f"Q 圆心 x={float(design.parse_value(u.options.pos_x)) * 1e3:9.1f} µm")
    return 0


def cmd_export(args) -> int:
    from ..exporters import export_ir
    design = getattr(args, "design", "u10")
    overrides = {}
    if getattr(args, "pf_json", None):
        try:
            overrides = export_ir.load_pf_json(args.pf_json)
        except ValueError as exc:
            print(f"[参数] {exc}")
            return 2
    if design != "u10":
        if getattr(args, "unit_mirror", None) is not None or getattr(
                args, "mirror_units", None):
            print("[参数] --unit-mirror/--mirror-units 只用于 u10 默认设计")
            return 2
        if getattr(args, "native_sweep", False):
            print("[参数] --native-sweep 第一版只支持 u10 默认设计")
            return 2
        hooks = {
            "sample": export_ir.export_sample_netlist,
            "swapped": export_ir.export_swapped_netlist,
            "transmon": export_ir.export_transmon_swap_netlist,
            "pf_only": export_ir.export_pf_only_netlist,
        }
        kwargs = dict(bridge_mode=args.bridge_mode,
                      use_cache=not getattr(args, "no_cache", False),
                      contract_v2=getattr(args, "contract_v2", False),
                      flip_primitives=getattr(args, "flip_primitives", False))
        if getattr(args, "coupling_range", None):
            try:
                lo_s, hi_s = args.coupling_range.split(":")
                kwargs["plan_range"] = (float(lo_s), float(hi_s))
            except ValueError:
                print(f"[参数] --coupling-range 需要 lo:hi，收到 "
                      f"{args.coupling_range!r}")
                return 2
            kwargs["plan_anchor"] = args.plan_anchor
            kwargs["plan_edge_um"] = args.bridge_edge_um
        plan_from = None
        if getattr(args, "plan_from", None):
            try:
                plan_from = export_ir.load_plan_netlist(args.plan_from)
            except ValueError as exc:
                print(f"[参数] {exc}")
                return 2
            for key in ("plan_range", "plan_anchor", "plan_edge_um"):
                kwargs.pop(key, None)
        if design == "pf_only":
            kwargs["pf_opts"] = export_ir.merge_pf_opts(
                overrides, n=args.n, lbus=args.lbus, l_stub=args.l_stub)
        data = hooks[design](**kwargs)
        if plan_from is not None:
            try:
                export_ir.merge_plan_bundle(data, plan_from)
            except ValueError as exc:
                print(f"[参数] {exc}")
                return 2
            print(f"[plan] 复用锚点 {args.plan_from} 指纹 "
                  f"{(data['bridges'].get('plan') or {}).get('fingerprint', '')}")
        out = (Path(args.out) if args.out
               else export_ir.HANDOFF_DIR / SAMPLE_DESIGN_FILES[design])
        export_ir._write_json(data, out)
        n_bridges = sum(int(s.get("n") or 0)
                        for s in data["bridges"].get("seeds") or [])
        print(f"网表 {out}  {out.stat().st_size / 1024:.0f} KB  "
              f"实例 {len(data['instances'])}  桥 {n_bridges}")
        return 0

    argv = ["--units", str(args.units), "--pitch", args.pitch,
            "--bridge-mode", getattr(args, "bridge_mode", "exact")]
    for flag, value in (("--n", args.n), ("--lbus", args.lbus),
                        ("--l-stub", args.l_stub),
                        ("--pf-json", getattr(args, "pf_json", None))):
        if value is not None:
            argv += [flag, str(value)]
    if args.out:
        argv += ["--out", args.out]
    if args.freq is not None:
        argv += ["--freq", str(args.freq)]
    if args.freqs:
        argv += ["--freqs", args.freqs]
    if args.coupling_lengths:
        argv += ["--coupling-lengths", args.coupling_lengths]
    if getattr(args, "lengths", None):
        argv += ["--lengths", args.lengths]
    if getattr(args, "anchor_unit", None) is not None:
        argv += ["--anchor-unit", str(args.anchor_unit)]
    if getattr(args, "anchor_gap", None):
        argv += ["--anchor-gap", args.anchor_gap]
    if getattr(args, "no_anchor", False):
        argv += ["--no-anchor"]
    if getattr(args, "unit_mirror", None) is not None:
        argv += ["--unit-mirror", args.unit_mirror]
        if getattr(args, "mirror_units", None):
            argv += ["--mirror-units", args.mirror_units]
    if args.bridges:
        argv += ["--bridges"]
    if getattr(args, "no_cache", False):
        argv += ["--no-cache"]
    if getattr(args, "coupling_range", None):
        argv += ["--coupling-range", args.coupling_range,
                 "--bridge-edge-um", str(args.bridge_edge_um)]
        if args.plan_anchor is not None:
            argv += ["--plan-anchor", str(args.plan_anchor)]
    if getattr(args, "plan_from", None):
        argv += ["--plan-from", args.plan_from]
    if getattr(args, "contract_v2", False):
        argv += ["--contract-v2"]
    if getattr(args, "flip_primitives", False):
        argv += ["--flip-primitives"]
    if getattr(args, "native_sweep", False):
        argv += ["--native-sweep", "--native-axis", args.native_axis,
                 "--native-unit", str(args.native_unit)]
        if args.native_span is not None:
            argv += ["--native-span", str(args.native_span)]
        if args.native_steps != 5:
            argv += ["--native-steps", str(args.native_steps)]
        if args.native_lo is not None:
            argv += ["--native-lo", str(args.native_lo)]
        if args.native_hi is not None:
            argv += ["--native-hi", str(args.native_hi)]
        if args.native_anchor is not None:
            argv += ["--native-anchor", str(args.native_anchor)]
    return export_ir.main(argv)


def cmd_gui(args) -> int:
    script = OUT / "panel.py"
    if not script.exists():
        print(f"[错误] 缺少 {script}")
        return 2
    sys.argv = [str(script)] + list(args.rest)
    runpy.run_path(str(script), run_name="__main__")
    return 0


def cmd_build(args) -> int:
    script = OUT / "build_hfss.py"
    if not script.exists():
        print(f"[错误] 缺少 {script}")
        return 2
    sys.argv = [str(script)] + list(args.rest)
    runpy.run_path(str(script), run_name="__main__")
    return 0


def cmd_check(args) -> int:
    script = OUT / "check_model.py"
    if not script.exists():
        print(f"[错误] 缺少 {script}")
        return 2
    sys.argv = [str(script)] + list(args.rest)
    runpy.run_path(str(script), run_name="__main__")
    return 0


def passthrough_args(argv, cmd: str) -> list[str]:
    """返回子命令之后的原始参数，保持顺序；供 build/check/gui 原样透传。"""
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        i = argv.index(cmd)
    except ValueError:
        return []
    return argv[i + 1:]


def main(argv=None) -> int:
    safe_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description="Qaotu 五步流程")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("define", help="① 打印 spec")

    p0 = sub.add_parser("gui", help="打开图形建模助手（out/panel.py）")
    p0.add_argument("rest", nargs=argparse.REMAINDER,
                    help="原样传给 out/panel.py，如 --menu / --selftest")

    p2 = sub.add_parser("assemble", help="② 装配")
    p2.add_argument("--units", type=int, default=spec.UNITS)
    p2.add_argument("--pitch", default=spec.PITCH)
    p2.add_argument("--freq", type=float, default=7.2, help="仅 units=1 时使用")
    p2.add_argument("--freqs", default=None)
    p2.add_argument("--coupling-lengths", default=None)
    p2.add_argument("--lengths", default=None,
                    help="逗号分隔的每单元腔长；缺省用 spec.RES_LENGTHS")
    p2.add_argument("--unit-mirror", choices=("x",), default=None,
                    help="opt-in 整单元镜像（x）")
    p2.add_argument("--mirror-units", default=None,
                    help="整单元镜像的单元号，逗号分隔；缺省全部")

    p3 = sub.add_parser("export", help="③ 导出 JSON")
    p3.add_argument("--design", choices=("u10", "sample", "swapped",
                                         "transmon", "pf_only"), default="u10",
                    help="u10=按 spec 默认；其余导出固定样片，忽略 --units 等"
                         "（GUI 只暴露阵列/PF，CLI 保留 sample/swapped/transmon）")
    p3.add_argument("--units", type=int, default=spec.UNITS)
    p3.add_argument("--pitch", default=spec.PITCH)
    p3.add_argument("--n", type=int, default=None,
                    help="PF 支节数 2/4；缺省取 spec.PF_OPTS 或 --pf-json")
    p3.add_argument("--lbus", default=None,
                    help="PF 总线 L_bus；缺省取 spec.PF_OPTS 或 --pf-json")
    p3.add_argument("--l-stub", default=None,
                    help="四根支节统一长度；显式给出时覆盖 --pf-json")
    p3.add_argument("--pf-json", default=None,
                    help="PF 选项覆盖 JSON（键如 n_stubs/L_bus/w_stub），"
                         "合并顺序：spec → --pf-json → 显式 --n/--lbus/--l-stub")
    p3.add_argument("--freq", type=float, default=None)
    p3.add_argument("--freqs", default=None)
    p3.add_argument("--coupling-lengths", default=None)
    p3.add_argument("--lengths", default=None,
                    help="逗号分隔的每单元腔长；缺省用 spec.RES_LENGTHS")
    p3.add_argument("--anchor-unit", type=int, default=None,
                    help="阵列定位基准比特编号；须与 --anchor-gap 同时给")
    p3.add_argument("--anchor-gap", default=None,
                    help="基准比特第一转弯到最近支节的间距，如 4000um")
    p3.add_argument("--no-anchor", action="store_true",
                    help="关闭 spec 的 PF_FIRST_UNIT 基准")
    p3.add_argument("--unit-mirror", choices=("x",), default=None,
                    help="opt-in 整单元镜像：x=关于该单元 Q 圆心竖线镜像所有成员")
    p3.add_argument("--mirror-units", default=None,
                    help="整单元镜像的单元号，逗号分隔；缺省全部")
    p3.add_argument("--bridges", action="store_true", default=spec.BRIDGES)
    p3.add_argument("--bridge-mode", choices=("exact", "template"),
                    default=spec.BRIDGE_MODE,
                    help="exact=逐单元布桥(0误差)；template=u0模板复制(快)")
    p3.add_argument("--no-cache", action="store_true",
                    help="不复用布桥布局缓存，强制重新计算")
    p3.add_argument("--coupling-range", default=None,
                    help="lo:hi，显式开启区间桥计划（一套桥座覆盖该 L_c 区间）")
    p3.add_argument("--bridge-edge-um", type=float,
                    default=spec.BRIDGE_EDGE_CLEAR_UM,
                    help="区间计划的桥板到禁区净距 µm，默认 12")
    p3.add_argument("--plan-anchor", type=float, default=None,
                    help="区间计划的锚点 L_c µm；缺省取 spec.COUPLING_LENGTHS")
    p3.add_argument("--plan-from", default=None,
                    help="复用锚点网表的区间桥计划（bridges.seeds/sizes/plan）")
    p3.add_argument("--contract-v2", action="store_true",
                    help="启用声明式合同 v2（写 version:2 与 declarations 块）")
    p3.add_argument("--native-sweep", dest="native_sweep", action="store_true",
                    help="写 opt-in 的 native_sweep 图元配方（臂长/腔长轴）")
    p3.add_argument("--flip-primitives", dest="flip_primitives",
                    action="store_true", default=spec.FLIP_PRIMITIVES,
                    help="opt-in：Flip Q 层金属改用原生图元面（默认走轮廓）")
    p3.add_argument("--native-axis", choices=("arm", "res_length"),
                    default="arm",
                    help="原生轴：arm=臂长 arm_i；res_length=腔长 res_length_i")
    p3.add_argument("--native-unit", default="0",
                    help="原生轴对应的单元号，默认 0；all=全部单元各一条轴")
    p3.add_argument("--native-lo", type=float, default=None,
                    help="原生轴下界（µm）")
    p3.add_argument("--native-hi", type=float, default=None,
                    help="原生轴上界（µm）")
    p3.add_argument("--native-span", type=float, default=None,
                    help="每个单元各自的包络半宽（µm），即 anchor±span")
    p3.add_argument("--native-steps", type=int, default=5, choices=(3, 5),
                    help="每个轴的样本数：5=两端+中点+锚点，3=两端+锚点")
    p3.add_argument("--native-anchor", type=float, default=None,
                    help="原生轴锚点（µm）；只用于单单元")
    p3.add_argument("--out", default=None,
                    help="缺省 out/u<units>_netlist.json")

    p4 = sub.add_parser("build", help="④ AEDT 建模（需 AEDT）")
    p4.add_argument("rest", nargs=argparse.REMAINDER,
                    help="原样传给 out/build_hfss.py")

    p5 = sub.add_parser("check", help="⑤ 模型清点（需 AEDT）")
    p5.add_argument("rest", nargs=argparse.REMAINDER,
                    help="原样传给 out/check_model.py")

    args, extra = ap.parse_known_args(argv)
    if args.cmd in ("build", "check", "gui"):
        # REMAINDER 会把 "--json X" 拆成位置参数和 extra，拼回去会打乱顺序；
        # 直接用子命令后的原始 argv 尾部。
        args.rest = passthrough_args(argv, args.cmd)
    elif extra:
        ap.error("unrecognized arguments: " + " ".join(extra))
    return {"define": cmd_define, "assemble": cmd_assemble,
            "export": cmd_export, "build": cmd_build,
            "check": cmd_check, "gui": cmd_gui}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
