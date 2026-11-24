# -*- coding: utf-8 -*-
"""compare_bridge_ab.py —— 读 compare.csv，比较加桥 / 无桥结果。

用法（扫参包目录下）::

    python compare_bridge_ab.py compare.csv

只用标准库；不连 AEDT。填写 f_ghz / qc 后运行，输出 Δf、ΔQc 和 pass/fail，
并写一份 compare_summary.csv。
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

FREQ_LO, FREQ_HI = 7.0, 7.4
QC_MIN = 1500.0


def _float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _delta(a, b):
    return (a - b) if (a is not None and b is not None) else None


def _fmt(value, digits=4):
    return "—" if value is None else f"{value:.{digits}f}"


def _pass_text(freq, qc):
    if freq is None or qc is None:
        return "—"
    bad = []
    if not (FREQ_LO <= freq <= FREQ_HI):
        bad.append("F")
    if qc < QC_MIN:
        bad.append("Q")
    return "OK" if not bad else "".join(bad)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    path = Path(argv[0]) if argv else Path("compare.csv")
    if not path.is_file():
        print(f"找不到 {path}")
        return 2
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))

    groups = {}
    for row in rows:
        groups.setdefault((row["variant"], row["unit"]), {})[
            row["bridge"]] = row

    out_rows = []
    print(f"{'variant':18s} {'unit':4s} {'cl':>6s} "
          f"{'f_wb':>8s} {'f_nb':>8s} {'df':>8s} "
          f"{'qc_wb':>8s} {'qc_nb':>8s} {'dqc':>8s} {'pass':>5s}")
    for (variant, unit), pair in sorted(groups.items()):
        wb = pair.get("with_bridges")
        nb = pair.get("without_bridges")
        if wb is None or nb is None:
            continue
        fw, fn = _float(wb["f_ghz"]), _float(nb["f_ghz"])
        qw, qn = _float(wb["qc"]), _float(nb["qc"])
        df, dq = _delta(fw, fn), _delta(qw, qn)
        cl = wb.get("coupling_um", "")
        # pass 以加桥结果为准（最终芯片是带桥的）
        ok = _pass_text(fw, qw)
        print(f"{variant:18s} {unit:4s} {cl:>6s} "
              f"{_fmt(fw):>8s} {_fmt(fn):>8s} {_fmt(df):>8s} "
              f"{_fmt(qw, 1):>8s} {_fmt(qn, 1):>8s} {_fmt(dq, 1):>8s} "
              f"{ok:>5s}")
        out_rows.append({
            "variant": variant, "unit": unit, "coupling_um": cl,
            "f_with": "" if fw is None else f"{fw:.6f}",
            "f_without": "" if fn is None else f"{fn:.6f}",
            "delta_f": "" if df is None else f"{df:.6f}",
            "qc_with": "" if qw is None else f"{qw:.1f}",
            "qc_without": "" if qn is None else f"{qn:.1f}",
            "delta_qc": "" if dq is None else f"{dq:.1f}",
            "pass_with": ok,
        })

    if not out_rows:
        print("\n没有可比较的行：请先在 compare.csv 里填 f_ghz / qc。")
        return 1

    summary = path.with_name("compare_summary.csv")
    with summary.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0]))
        w.writeheader()
        w.writerows(out_rows)
    print(f"\n已写 {summary.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
