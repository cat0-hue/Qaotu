# -*- coding: utf-8 -*-
"""对 Qaotu 网表做穷举的桥—禁区检查。

性质：网表放置的每一座桥都在所有耦合段禁区之外；每条总线区间等于
“跨度减去禁区”，并按 pitch 尽量排满。

范围：UNITS = 1..--max-units，耦合长度取默认值；另加一个 10 单元、
逐单元耦合长度 200..290 µm 的设计。直接跑真实管线
（build_array -> export_netlist），不建手写模型。

在 qiskit-metal 仓库根目录运行：

    set PYTHONPATH=projects;.
    set PYTHONUTF8=1
    .venv\\Scripts\\python.exe projects\\Qaotu\\.claude\\skills\\verify-bridge-keepout\\check_keepout.py

退出 0 = 在声明的范围内没有违例。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import logging
import sys
import time

EPS = 1e-6


def _interval_overlap(a0, a1, b0, b1) -> float:
    return min(a1, b1) - max(a0, b0)


def _check_bus_tiling(nl: dict, expanded, bad: list[str]) -> None:
    """每条总线段的种子区间必须铺满“跨度减去禁区”。"""
    bus: dict[str, tuple[float, float]] = {}
    for seg in nl.get("segments") or []:
        x0, x1 = seg.get("x0_um"), seg.get("x1_um")
        if seg.get("role") == "bus" and x0 is not None and x1 is not None:
            bus[seg["id"]] = (min(x0, x1), max(x0, x1))

    reported: dict[str, list[tuple[float, float]]] = {}
    for sd in (nl.get("bridges") or {}).get("seeds") or []:
        iv = sd.get("interval")
        if iv:
            reported.setdefault(sd.get("segment"), []).append((min(iv), max(iv)))

    for seg, (lo, hi) in sorted(bus.items()):
        cuts = [(a, b) for a, b, ko in expanded
                if ko.get("y0_um", 0) <= 0 <= ko.get("y1_um", 0)
                and _interval_overlap(lo, hi, a, b) > EPS]
        ivs = reported.get(seg, [])
        points = sorted({lo, hi, *(a for a, _ in cuts), *(b for _, b in cuts)})
        lost = None
        for p, q in zip(points, points[1:]):
            mid = (p + q) / 2.0
            expected = lo < mid < hi and not any(a < mid < b for a, b in cuts)
            got = any(u < mid < v for u, v in ivs)
            if expected != got:
                lost = mid
                break
        if lost is not None:
            bad.append(
                f"{seg}: bus tiling wrong at x={lost:.3f}; seed intervals {ivs} "
                f"do not equal [{lo:.3f}, {hi:.3f}] minus keepouts "
                f"{[(round(a, 3), round(b, 3)) for a, b in cuts]}")


def validate(nl: dict, units: int) -> tuple[list[str], int]:
    """返回（违例列表, 桥的总座数）。"""
    bad: list[str] = []
    block = nl.get("bridges") or {}
    seeds = block.get("seeds") or []
    keepouts = block.get("keepouts") or []
    sizes = block.get("sizes") or {}

    expanded = []
    for ko in keepouts:
        try:
            x0, x1 = ko["x_range_expanded"]
            expanded.append((min(x0, x1), max(x0, x1), ko))
        except Exception as exc:  # noqa: BLE001
            bad.append(f"keepout unit {ko.get('unit')}: bad x_range_expanded ({exc})")
        unit = ko.get("unit")
        if not isinstance(unit, int) or not 0 <= unit < units:
            bad.append(f"keepout unit {unit!r} outside 0..{units - 1}")

    total = 0
    for sd in seeds:
        seg = sd.get("segment")
        n = int(sd.get("n") or 0)
        total += n
        pitch = float(sd.get("pitch") or 0)
        interval = sd.get("interval")

        if sd.get("size_key") not in sizes:
            bad.append(f"{seg}: size_key {sd.get('size_key')!r} not in sizes")

        if n == 0:
            if sd.get("seed") is not None:
                bad.append(f"{seg}: n=0 but a seed is present")
            if interval and pitch > 0:
                span = abs(interval[1] - interval[0])
                if span >= pitch - EPS:
                    bad.append(
                        f"{seg}: n=0 but interval {interval} spans {span:.3f} "
                        f">= pitch {pitch:.3f} (a bridge was lost)")
            continue

        if pitch <= 0:
            bad.append(f"{seg}: n={n} with non-positive pitch")
            continue
        seed = sd.get("seed")
        if not isinstance(seed, dict) or "s0_um" not in seed or "y_um" not in seed:
            bad.append(f"{seg}: n={n} but seed payload is {seed!r}")
            continue

        s0 = float(seed["s0_um"])
        y = float(seed["y_um"])
        centers = [s0 + k * pitch for k in range(n)]

        if interval:
            lo, hi = min(interval), max(interval)
            for c in centers:
                if not lo - EPS <= c <= hi + EPS:
                    bad.append(f"{seg}: center x={c:.3f} outside interval [{lo:.3f}, {hi:.3f}]")
            low_gap, high_gap = s0 - lo, hi - centers[-1]
            if low_gap > pitch + EPS:
                bad.append(f"{seg}: {low_gap:.3f} um unused at the low end (>= pitch {pitch:.3f})")
            if high_gap > pitch + EPS:
                bad.append(f"{seg}: {high_gap:.3f} um unused at the high end (>= pitch {pitch:.3f})")
            for a, b, ko in expanded:
                ov = _interval_overlap(lo, hi, a, b)
                if ov > EPS:
                    bad.append(
                        f"{seg}: interval [{lo:.3f}, {hi:.3f}] overlaps keepout "
                        f"unit {ko.get('unit')} expanded [{a:.3f}, {b:.3f}] by {ov:.3f} um")

        for c in centers:
            for a, b, ko in expanded:
                if a - EPS <= c <= b + EPS and \
                        ko.get("y0_um", 0) - EPS <= y <= ko.get("y1_um", 0) + EPS:
                    bad.append(
                        f"{seg}: bridge center ({c:.3f}, {y:.3f}) is inside keepout "
                        f"unit {ko.get('unit')} "
                        f"x=[{a:.3f}, {b:.3f}] y=[{ko.get('y0_um')}, {ko.get('y1_um')}]")

    _check_bus_tiling(nl, expanded, bad)
    if total == 0:
        bad.append("netlist places no bridges at all")
    return bad, total


def build_netlist(n: int, couplings: list[str]):
    from Qaotu.src import spec
    from Qaotu.src.designs.assemble import build_array
    from Qaotu.src.exporters.netlist import export_netlist

    with contextlib.redirect_stdout(io.StringIO()):
        design = build_array(
            n,
            unit_pitch=spec.PITCH,
            freqs=spec.even_target_freqs(n),
            coupling_lengths=couplings,
            bus_width=spec.BUS_WIDTH,
            bus_gap=spec.BUS_GAP,
            pf_opts=dict(spec.PF_OPTS),
            res_length_shorten=spec.RES_LENGTH_SHORTEN,
            res_end_extension=spec.RES_END_EXTENSION,
        )
        return export_netlist(design, bridges=True, use_cache=False)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--max-units", type=int, default=12,
                    help="verify every unit count 1..N (default 12)")
    args = ap.parse_args()

    try:
        import Qaotu  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL import Qaotu: {exc}; run from the repo root with "
              f"PYTHONPATH=projects;.")
        return 2
    logging.disable(logging.INFO)

    scenarios = [(f"N={n}", n, ["200um"] * n) for n in range(1, args.max_units + 1)]
    scenarios.append(("N=10 tuned couplings 200..290 um", 10,
                      [f"{200 + 10 * i}um" for i in range(10)]))

    failures = 0
    skips = 0
    unexpected_skips = 0
    t0 = time.time()
    for label, n, couplings in scenarios:
        t = time.time()
        try:
            nl = build_netlist(n, couplings)
        except RuntimeError as exc:
            if "放不下阵列" in str(exc):
                print(f"SKIP {label}: {str(exc).splitlines()[0]}")
                skips += 1
                if not label.startswith("N=12"):
                    print("  - unexpected skip: only N=12 may exceed L_bus capacity")
                    unexpected_skips += 1
                continue
            print(f"ERROR {label}: build/export raised RuntimeError: {exc}")
            failures += 1
            continue
        except Exception as exc:  # noqa: BLE001
            print(f"ERROR {label}: build/export raised {type(exc).__name__}: {exc}")
            failures += 1
            continue
        bad, total = validate(nl, n)
        nkos = len(nl.get("bridges", {}).get("keepouts") or [])
        status = "PASS" if not bad else "FAIL"
        print(f"{status} {label}: {len(nl['bridges']['seeds'])} seeds, "
              f"{nkos} keepouts, {total} bridges ({time.time() - t:.1f}s)")
        for msg in bad[:5]:
            print(f"  - {msg}")
        if len(bad) > 5:
            print(f"  - ... {len(bad) - 5} more")
        failures += bool(bad)

    print(f"\nSUMMARY: {len(scenarios)} scenarios, {failures} failing, "
          f"{skips} skipped, {unexpected_skips} unexpected skips, "
          f"{time.time() - t0:.1f}s")
    if unexpected_skips:
        print("BRIDGE-KEEPOUT FAILED")
        return 1
    if failures:
        print("BRIDGE-KEEPOUT FAILED")
        return 1
    print("BRIDGE-KEEPOUT OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
