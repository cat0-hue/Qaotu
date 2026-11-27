# -*- coding: utf-8 -*-
"""Qaotu 新路径离线检查器：网表合同 → 渲染计划 → 构造摘要。

不启动 AEDT，不修改产品 out/。调用的是产品代码本身：
  * src/exporters/netlist.py       （导出侧合同，仅 --export 时用）
  * src/out/build_hfss.py    （渲染侧合同 / 计划 / 构造）
  * src/exporters/export_ir.py         （--export 时现场装配）

用法（仓库根目录，本快照为 projects/Qaotu/）::

    python docs/netlist-path/inspect_netlist.py
    python docs/netlist-path/inspect_netlist.py src/out/sample_netlist.json
    python docs/netlist-path/inspect_netlist.py --export u10
    python docs/netlist-path/inspect_netlist.py --plan
    python docs/netlist-path/inspect_netlist.py --export u10 --write ex-review-scratch/u10.json

退出码：0 = 合同通过且摘要算完；1 = 合同有问题或文件读不到。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
QSIM8 = ROOT / "Qaotu" / "src"
BUILD_HFSS = QSIM8 / "out" / "build_hfss.py"

EXPORTERS = {
    "u10": "export_u10_netlist",
    "sample": "export_sample_netlist",
    "swapped": "export_swapped_netlist",
}


def _utf8_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace",
                              line_buffering=True)
        sys.stderr.reconfigure(encoding="utf-8", errors="replace",
                              line_buffering=True)
    except Exception:                                   # noqa: BLE001
        pass


def load_renderer():
    """按路径加载 build_hfss.py（顶层只 import 标准库，不连 AEDT）。"""
    if not BUILD_HFSS.is_file():
        raise SystemExit(f"找不到 {BUILD_HFSS}")
    spec = importlib.util.spec_from_file_location("Qaotu_build_hfss_offline",
                                                  BUILD_HFSS)
    if spec is None or spec.loader is None:
        raise SystemExit(f"无法加载 {BUILD_HFSS}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def default_netlist() -> Path:
    preferred = QSIM8 / "out" / "u10_netlist.json"
    if preferred.is_file():
        return preferred
    cands = sorted(QSIM8.glob("out/*netlist*.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if not cands:
        raise SystemExit(f"{QSIM8 / 'out'} 下没有 *netlist*.json；"
                         "用 --export u10 现场生成，或传路径")
    return cands[0]


def export_netlist(kind: str, write: str | None) -> dict:
    """现场装配 + 导出（内存）。write 显式给出时才落盘。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    try:
        from Qaotu.src.exporters import export_ir
    except Exception as exc:                            # noqa: BLE001
        raise SystemExit(
            f"导入 Qaotu.src.exporters.export_ir 失败：{type(exc).__name__}: {exc}\n"
            "确认在仓库根目录、PYTHONPATH 包含仓库根，且已安装 qiskit_metal。"
        ) from exc
    fn = getattr(export_ir, EXPORTERS[kind])
    data = fn(write=False)
    if write:
        p = Path(write)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                     encoding="utf-8")
        print(f"[write] {p}  {p.stat().st_size / 1024:.0f} KB")
    return data


def _count_by(items, key):
    out: dict[str, int] = {}
    for item in items:
        k = str(item.get(key, "?"))
        out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items()))


def summarize(data: dict, bh, path_label: str, show_plan: bool) -> int:
    print("=" * 72)
    print(f"网表: {path_label}")
    print(f"格式: {data.get('format')} v{data.get('version')}  "
          f"单位: {(data.get('units') or {}).get('length')}  "
          f"N = {(data.get('meta') or {}).get('n_units')}")

    insts = data.get("instances") or []
    segs = data.get("segments") or []
    print(f"\n实例 {len(insts)}: {_count_by(insts, 'kind')}")
    print(f"段   {len(segs)}: {_count_by(segs, 'role')}")
    print(f"连接 {len(data.get('connections') or [])}")

    splice = data.get("splice") or {}
    print("\n拼接组:")
    for g in splice.get("merge_groups") or []:
        print(f"  - {g.get('name'):<16} pairwise={g.get('pairwise_unite')} "
              f"members={len(g.get('members') or [])}")

    classes = (splice.get("fillet_feature_classes")
               or (splice.get("fillet") or {}).get("classes") or [])
    per_unit = sum(int(c.get("count_per") or 0) for c in classes
                   if c.get("per") == "unit")
    per_stub = sum(int(c.get("count_per") or 0) for c in classes
                   if c.get("per") == "stub")
    n_units = int((data.get("meta") or {}).get("n_units") or 0)
    n_stubs = next((int(i.get("n_stubs") or 0) for i in insts
                    if i.get("kind") == "purcell_filter"), 0)
    expected = per_unit * n_units + per_stub * n_stubs
    print(f"\n倒角特征类 {len(classes)} 类：每单位 {per_unit} + 每支节 {per_stub} "
          f"→ 期望 {per_unit}×{n_units} + {per_stub}×{n_stubs} = {expected}")
    for c in classes:
        print(f"  - {c.get('class'):<24} per={c.get('per'):<5} "
              f"×{c.get('count_per')} r={c.get('radius_um')}µm"
              + (f" method={c['method']}" if c.get("method") else ""))

    br = data.get("bridges") or {}
    seeds = br.get("seeds") or []
    total = sum(int(s.get("n") or 0) for s in seeds)
    print(f"\n桥: {len(seeds)} 颗种子 → {total} 座；"
          f"尺寸键 {sorted((br.get('sizes') or {}).keys())}")

    print("\n端口:")
    for p in data.get("ports") or []:
        f = p.get("formula") or {}
        print(f"  - {p.get('name')}: {p.get('z0_ohm')}Ω  "
              f"x_end={f.get('x_end')} width={f.get('width')} gap={f.get('gap')}")

    print("\n芯片:")
    for name, info in (data.get("chips") or {}).items():
        print(f"  - {name}: z={info.get('z_um')}µm "
              f"sub={info.get('substrate_um')}µm "
              f"ground={info.get('ground_plan_um')}")
    print(f"\n卫生: {data.get('hygiene')}")
    print(f"派生: {data.get('derived')}")

    # ---- 渲染侧离线 ----
    errs = bh.check_netlist(data)
    print("\n" + "-" * 72)
    print(f"渲染合同: {'OK' if not errs else f'{len(errs)} 个问题'}")
    for e in errs:
        print("  -", e)

    plan = bh.plan_netlist(data)
    print(f"计划顺序: {' → '.join(str(x) for x in plan.get('order') or [])}")
    if show_plan:
        print(json.dumps(plan, ensure_ascii=False, indent=1))

    sheets = bh.construct_sheets(data)
    metal = sum(1 for s in sheets if not s["subtract"])
    etch = len(sheets) - metal
    targets = bh.feature_fillet_targets(data)
    n_targets = sum(len(v) for v in targets.values())
    steps = bh.unite_steps(data)
    ports = bh.netlist_ports(data)
    items = bh.netlist_bridge_items(data)

    print(f"\n构造片: {len(sheets)}（金属 {metal} / 负片 {etch}）")
    print(f"倒角目标: {n_targets}  " +
          ", ".join(f"{k}={len(v)}" for k, v in targets.items()))
    if n_targets != expected:
        print(f"  ⚠ 与特征类声明期望 {expected} 不一致")
    print(f"unite 步: {len(steps)}")
    print(f"端口条目: {len(ports)}")
    print(f"桥条目: {len(items)}（网表声明 {total}）")
    if len(items) != total:
        print("  ⚠ 桥条目数与种子座数不一致")
    print("=" * 72)
    return 1 if errs else 0


def main(argv=None) -> int:
    _utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("netlist", nargs="?", help="网表 JSON；缺省用 out/u10_netlist.json")
    ap.add_argument("--export", choices=sorted(EXPORTERS),
                    help="现场装配并导出（不写盘，除非 --write）")
    ap.add_argument("--write", metavar="PATH",
                    help="仅与 --export 同用：把导出的网表写到 PATH")
    ap.add_argument("--plan", action="store_true", help="打印完整七步计划 JSON")
    args = ap.parse_args(argv)

    if args.write and not args.export:
        raise SystemExit("--write 必须与 --export 同用")
    if args.export and args.netlist:
        raise SystemExit("--export 与网表路径不能同时给")

    bh = load_renderer()
    if args.export:
        data = export_netlist(args.export, args.write)
        label = f"<现场导出 {args.export}>"
    else:
        path = Path(args.netlist) if args.netlist else default_netlist()
        if not path.is_file():
            raise SystemExit(f"找不到 {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        label = str(path)
    return summarize(data, bh, label, args.plan)


if __name__ == "__main__":
    raise SystemExit(main())
