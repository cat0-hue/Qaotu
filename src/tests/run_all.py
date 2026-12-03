# -*- coding: utf-8 -*-
"""并行跑 Qaotu 离线套件。

套件本身就是独立进程，彼此只读网表/源码，可以并行。默认跑全部 36 个；
``--quick`` 只跑合同、计划、回归、合并负片、守卫、复制组、只建 PF、
布桥缓存、特征点重算、表示结构、GUI 面板、变更说明、frame transform 和
测试注册这 25 个。

按改动选组（不跑全量）::

    python projects/Qaotu/src/tests/run_all.py --changed
    python projects/Qaotu/src/tests/run_all.py --group native etch
    python projects/Qaotu/src/tests/run_all.py --list-groups

用法（仓库任意目录）::

    python projects/Qaotu/src/tests/run_all.py --quick
    python projects/Qaotu/src/tests/run_all.py --jobs 6

退出码：全过 0，否则 1。失败套件的日志尾部会原样打印。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
# HERE = .../projects/Qaotu/src/tests；parents[0]=src, [2]=projects, [3]=repo
PROJECTS = HERE.parents[2]          # .../projects
REPO = HERE.parents[3]              # .../qiskit-metal-main

QUICK = [
    "test_netlist_contract",
    "test_contract_registry",
    "test_declaration_contract",
    "test_export_no_modeling",
    "test_bridge_cache",
    "test_render_plan",
    "test_patches_replaced",
    "test_source_butt_join",
    "test_regressions",
    "test_merged_etch",
    "test_build_guards",
    "test_render_batching",
    "test_replica_groups",
    "test_structure_representation",
    "test_source_guards",
    "test_delivery_hashes",
    "test_hygiene_parity",
    "test_bare_out",
    "test_contribution",
    "test_frame_transform",
    "test_pf_only",
    "test_feature_recompute",
    "test_gui_panel",
    "test_changelog_sync",
    "test_suite_registry",
]
SLOW = [
    "test_step2_gaps",
    "test_u10_replica",
    "test_sample_one_cavity",
    "test_swap_components",
    "test_swap_qubit",
    "test_bridge_range_plan",
    "test_native_sweep",
    "test_native_live_build",
    "test_cbit_pad_recipe",
    "test_mirror_delivery",
    "test_flip_sector_recipe",
]

# 按“改什么”分组，而不是一股脑跑全量。一个套件可以出现在多个组里。
GROUPS = {
    "contract": [
        "test_netlist_contract",
        "test_contract_registry",
        "test_declaration_contract",
        "test_export_no_modeling",
        "test_hygiene_parity",
    ],
    "representation": [
        "test_structure_representation",
        "test_source_butt_join",
    ],
    "replica": ["test_replica_groups", "test_u10_replica"],
    "merged": ["test_merged_etch"],
    "native": ["test_native_sweep", "test_native_live_build"],
    "etch": ["test_cbit_pad_recipe"],
    "frame": ["test_frame_transform", "test_mirror_delivery"],
    "flip": ["test_flip_sector_recipe"],
    "splice": [
        "test_render_plan",
        "test_render_batching",
        "test_contribution",
        "test_feature_recompute",
    ],
    "bridge": ["test_bridge_range_plan", "test_bridge_cache"],
    "geometry": [
        "test_regressions",
        "test_pf_only",
        "test_sample_one_cavity",
        "test_step2_gaps",
    ],
    "swap": ["test_swap_components", "test_swap_qubit"],
    "delivery": ["test_delivery_hashes"],
    "source": [
        "test_source_guards",
        "test_build_guards",
        "test_patches_replaced",
    ],
    "gui": ["test_gui_panel", "test_bare_out"],
    "registry": ["test_changelog_sync", "test_suite_registry"],
}

# 改动路径（相对 Qaotu 根）→ 需要跑的组。未匹配的代码改动回退全量；
# 只改 docs/ 不跑代码门禁。新增主要源文件时在这里补一行。
CHANGE_GROUPS = (
    ("src/qlibrary/", ("representation", "replica", "geometry", "delivery")),
    ("src/qlibrary/cbit.py",
     ("etch", "representation", "replica", "geometry", "delivery")),
    ("src/qlibrary/qubit_moat.py",
     ("merged", "representation", "replica", "geometry", "delivery")),
    ("src/designs/", ("geometry", "representation", "replica", "flip",
                      "delivery")),
    ("src/exporters/netlist.py",
     ("contract", "representation", "replica", "splice", "bridge",
      "flip", "delivery")),
    ("src/exporters/export_ir.py",
     ("contract", "representation", "replica", "frame", "flip", "delivery")),
    ("src/exporters/contract_rules.py", ("contract",)),
    ("src/exporters/declarations.py", ("contract", "representation", "flip")),
    ("src/exporters/contribution.py", ("splice", "flip", "delivery")),
    ("src/exporters/feature_recompute.py", ("splice",)),
    ("src/toolbox_metal/native_sweep.py", ("native",)),
    ("src/toolbox_metal/frame_transform.py", ("frame", "flip")),
    ("src/toolbox_metal/cbit_pad_recipe.py", ("etch",)),
    ("src/toolbox_metal/flip_sector_recipe.py",
     ("flip", "representation", "delivery")),
    ("src/toolbox_metal/cpw.py", ("splice", "geometry")),
    ("src/toolbox_metal/bridge", ("bridge", "delivery")),
    ("src/toolbox_metal/bridges.py", ("bridge", "delivery")),
    ("src/toolbox_metal/clearance.py", ("geometry",)),
    ("src/toolbox_metal/design_resonator.py", ("representation", "geometry")),
    ("src/toolbox_metal/hygiene.py", ("representation", "geometry")),
    ("src/toolbox_metal/place_by_pin.py", ("geometry",)),
    ("src/out/build_hfss.py",
     ("native", "merged", "splice", "bridge", "source", "flip", "delivery")),
    ("src/out/panel.py", ("gui",)),
    ("src/spec.py",
     ("delivery", "representation", "replica", "bridge", "geometry")),
    ("src/tests/", ("registry",)),
    ("src/VARIABLES.md", ("delivery",)),
    ("src/CLAUDE.md", ()),
    ("src/ARCHITECTURE.md", ()),
    ("CHANGES.md", ()),
    ("README.md", ()),
    (".claude/", ()),
    ("docs/", ()),
)


def suites_for_groups(groups) -> list[str]:
    """按 QUICK/SLOW 顺序展开组，去重。"""
    wanted = set()
    for group in groups:
        wanted.update(GROUPS[group])
    return [name for name in QUICK + SLOW if name in wanted]


def groups_for_changes(paths) -> tuple[set[str], bool]:
    """返回（组集合，是否匹配到代码路径）。"""
    groups = set()
    matched = False
    for raw in paths:
        path = raw.replace("\\", "/")
        if path.startswith("src/tests/") and path.endswith(".py"):
            suite = Path(path).stem
            matched = True
            groups.add("registry")
            groups.update(group for group, names in GROUPS.items()
                          if suite in names)
            continue
        for prefix, names in CHANGE_GROUPS:
            if path.startswith(prefix):
                matched = True
                groups.update(names)
    return groups, matched


def changed_files() -> list[str]:
    """工作树改动 + 未跟踪文件；都没有时退回 ``main...HEAD``。"""
    root = HERE.parents[1]          # .../Qaotu
    out = []
    for cmd in (
        ["git", "-C", str(root), "diff", "--name-only", "HEAD"],
        ["git", "-C", str(root), "ls-files", "--others", "--exclude-standard"],
    ):
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  errors="replace")
        except OSError:
            return []
        if proc.returncode != 0:
            return []
        out.extend(line.strip() for line in proc.stdout.splitlines() if line.strip())
    if not out:
        try:
            proc = subprocess.run(
                ["git", "-C", str(root), "diff", "--name-only", "main...HEAD"],
                capture_output=True, text=True, errors="replace")
        except OSError:
            return []
        if proc.returncode == 0:
            out = [line.strip() for line in proc.stdout.splitlines()
                   if line.strip()]
    return sorted(set(out))


def _env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in (str(PROJECTS), str(REPO), env.get("PYTHONPATH", "")) if p)
    env["PYTHONUTF8"] = "1"
    return env


def _run(name: str) -> tuple[str, float, int, str]:
    t = time.perf_counter()
    proc = subprocess.run([sys.executable, str(HERE / f"{name}.py")],
                          cwd=str(REPO), env=_env(),
                          capture_output=True, text=True, errors="replace")
    return name, time.perf_counter() - t, proc.returncode, proc.stdout + proc.stderr


def main(argv=None) -> int:
    # 失败日志可能含 GBK 编不出的字符；父进程自己也要能打印。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:                               # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--quick", action="store_true",
                    help="只跑 25 个快套件（合同/计划/回归/合并负片/守卫/只建 PF/布桥缓存/特征点重算/表示结构/GUI/变更说明/frame transform/注册表）")
    ap.add_argument("--jobs", type=int, default=0,
                    help="并行进程数；默认 min(4, CPU 数)")
    ap.add_argument("--only", nargs="*", default=None,
                    help="只跑指定套件名（不含 .py）")
    ap.add_argument("--group", nargs="*", default=None,
                    help="只跑指定组；组名见 --list-groups")
    ap.add_argument("--changed", action="store_true",
                    help="按当前 git 改动路径自动选组；未匹配的代码改动回退全量")
    ap.add_argument("--list-groups", action="store_true",
                    help="列出组和每组套件")
    args = ap.parse_args(argv)

    if args.list_groups:
        for group in GROUPS:
            print(f"{group:<15} {', '.join(GROUPS[group])}")
        return 0

    groups = set()
    if args.only:
        names = [n for n in args.only if n in QUICK + SLOW]
        missing = [n for n in args.only if n not in QUICK + SLOW]
        if missing:
            raise SystemExit(f"unknown suites: {missing}")
    elif args.group:
        missing = [g for g in args.group if g not in GROUPS]
        if missing:
            raise SystemExit(f"unknown groups: {missing}; see --list-groups")
        groups = set(args.group)
        names = suites_for_groups(groups)
    elif args.changed:
        files = changed_files()
        if not files:
            print("工作树和 main...HEAD 都没有改动，跳过", flush=True)
            return 0
        groups, matched = groups_for_changes(files)
        if not matched:
            print("改动路径未匹配门禁组，回退全量", flush=True)
            names = QUICK + SLOW
        elif not groups:
            print("只改了文档/无代码门禁组，跳过", flush=True)
            return 0
        else:
            names = suites_for_groups(groups)
    else:
        names = QUICK + ([] if args.quick else SLOW)

    if not names:
        print("没有要跑的套件", flush=True)
        return 0
    jobs = args.jobs or min(4, os.cpu_count() or 1)
    jobs = max(1, min(jobs, len(names)))

    print(f"running {len(names)} suites, jobs={jobs}"
          + (f", groups={sorted(groups)}" if groups else ""), flush=True)
    t0 = time.perf_counter()
    failed = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for name, dt, rc, out in pool.map(_run, names):
            tail = [ln for ln in out.strip().splitlines() if ln.strip()]
            verdict = "PASS" if rc == 0 and any(
                ln.startswith("RESULT: PASS") for ln in tail) else "FAIL"
            if verdict == "FAIL":
                failed.append(name)
                print(f"[{verdict}] {name:<24} {dt:6.1f}s")
                print("\n".join(tail[-25:]), flush=True)
            else:
                print(f"[{verdict}] {name:<24} {dt:6.1f}s", flush=True)
    print(f"total {time.perf_counter() - t0:.1f}s  failed={len(failed)}"
          + (f" {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
