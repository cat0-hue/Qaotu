# -*- coding: utf-8 -*-
"""并行跑 Qaotu 离线套件。

套件本身就是独立进程，彼此只读网表/源码，可以并行。默认跑全部 34 个；
``--quick`` 只跑合同、计划、回归、合并负片、守卫、复制组、只建 PF、
布桥缓存、特征点重算、GUI 面板、变更说明、frame transform 和测试注册这 24 个。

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
]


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
                    help="只跑 24 个快套件（合同/计划/回归/合并负片/守卫/只建 PF/布桥缓存/特征点重算/GUI/变更说明/frame transform/注册表）")
    ap.add_argument("--jobs", type=int, default=0,
                    help="并行进程数；默认 min(4, CPU 数)")
    ap.add_argument("--only", nargs="*", default=None,
                    help="只跑指定套件名（不含 .py）")
    args = ap.parse_args(argv)

    names = QUICK + ([] if args.quick else SLOW)
    if args.only:
        names = [n for n in args.only if n in QUICK + SLOW]
        missing = [n for n in args.only if n not in QUICK + SLOW]
        if missing:
            raise SystemExit(f"unknown suites: {missing}")
    jobs = args.jobs or min(4, os.cpu_count() or 1)
    jobs = max(1, min(jobs, len(names)))

    print(f"running {len(names)} suites, jobs={jobs}", flush=True)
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
