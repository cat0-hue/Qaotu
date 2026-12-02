# -*- coding: utf-8 -*-
"""cli/sweep.py —— qaotu 参数扫描包生成器（本地导出，内网批处理）。

子命令
------
``bridge-ab``
    3 比特桥影响标定：加桥 / 不加桥 × u1 耦合长度 4 点，共 8 份 JSON。

``stage1``
    第一阶段：扫**公共耦合长度**（所有单元同一个值），生成一批 JSON 和
    ``results_stage1.csv``。你在 AEDT 里填 f / Qc / chosen_coupling_um。

``stage2``
    第二阶段：读 ``results_stage1.csv`` 的 chosen_coupling_um，逐单元扫腔长，
    生成一批 JSON 和 ``results_stage2.csv``。你填 f / Qc / chosen_length_mm。

``final``
    最终复核：读 ``results_stage2.csv`` 的 chosen_length_mm，生成 1 份完整
    设计（建议带桥），确认 Qc 仍 ≥ 1500。

所有子命令都只负责“导出 JSON + 生成内网批处理”；不连 AEDT、不自动求解。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .. import spec
from ..toolbox_python.console import safe_console

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parents[2]                  # 含 Qaotu 包的目录
OUT = HERE.parent / "out"


def _find_repo(start: Path) -> Path:
    for p in [start, *start.parents]:
        if (p / ".venv").is_dir() or (p / "src" / "qiskit_metal").is_dir():
            return p
    return start.parent


REPO = _find_repo(HERE)                         # 含 .venv / src/qiskit_metal

BUILD_FLAGS = (
    "--fresh --keep-etch --substrate --airbox "
    "--ports --port-termination lumped_rlc --solve"
)


# ---------------------------------------------------------------- 基础
def _python() -> str:
    for rel in ("Scripts/python.exe", "bin/python"):
        exe = REPO / ".venv" / rel
        if exe.is_file():
            return str(exe)
    return sys.executable


def _env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(PROJECT_ROOT), str(REPO)])
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _um(value) -> float:
    s = str(value).strip().lower()
    if s.endswith("um"):
        return float(s[:-2])
    if s.endswith("nm"):
        return float(s[:-2]) * 1e-3
    if s.endswith("mm"):
        return float(s[:-2]) * 1e3
    return float(s)


def _um_str(value) -> str:
    return f"{_um(value):g}um"


def _mm_str(value) -> str:
    return f"{_um(value) / 1e3:.6f}mm"


def _slug(text: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in text)


def _steps(start: float, stop: float, step: float) -> list[float]:
    if step <= 0:
        raise ValueError("步长必须 > 0")
    out, v = [], float(start)
    while v <= float(stop) + 1e-9:
        out.append(round(v, 6))
        v += step
    return out


def _csv_list(text: str) -> list[str]:
    return [x.strip() for x in str(text).split(",") if x.strip()]


def _units_filter(text: str, units: int) -> list[int]:
    text = str(text or "").strip()
    if not text or text.lower() == "all":
        return list(range(units))
    out = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        i = int(part)
        if not 0 <= i < units:
            raise ValueError(f"单元 u{i} 超出 0..{units - 1}")
        out.append(i)
    return sorted(set(out))


def _make_pkg(out_root: str, name: str) -> Path:
    root = Path(out_root).resolve()
    pkg = root / f"sweep_{name}_{time.strftime('%Y%m%d_%H%M%S')}"
    pkg.mkdir(parents=True, exist_ok=False)
    return pkg


def _copy_scripts(pkg: Path) -> None:
    for name in ("build_hfss.py", "check_model.py"):
        shutil.copy2(OUT / name, pkg / name)


def _parse_range(text):
    if not text:
        return None
    lo_s, hi_s = str(text).split(":")
    lo, hi = float(lo_s), float(hi_s)
    if not lo < hi:
        raise ValueError(f"区间需要 lo<hi，收到 {text!r}")
    return (lo, hi)


def _same_um(a, b) -> bool:
    """两个 µm 值是否同一个锚点取值。"""
    return abs(float(a) - float(b)) <= 1e-9


def _plan_anchor_um(plan_anchor, values) -> float:
    """区间计划锚点：显式 ``--plan-anchor`` 优先，否则取 spec 的公共耦合长度。"""
    if plan_anchor is not None:
        return float(plan_anchor)
    vals = [_um(v) for v in (spec.COUPLING_LENGTHS or [])]
    distinct = sorted({round(v, 6) for v in vals})
    if len(distinct) == 1:
        return distinct[0]
    if not distinct and values:
        return float(values[0])
    raise SystemExit(
        "区间计划默认锚点要求各单元耦合长度相同；请显式传 --plan-anchor")


def _check_plan_file(path: Path) -> tuple[bool, str]:
    """用 build_hfss.py 的只读 ``--check-plan`` 复查一份网表。"""
    cmd = [_python(), str(OUT / "build_hfss.py"),
           "--netlist", str(path), "--check-plan"]
    r = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=_env(),
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def _export(*, units, lengths, coupling_lengths, bridges, out_path,
            pitch, n_stubs, lbus, bridge_mode,
            plan_range=None, plan_edge_um=None, plan_anchor=None,
            plan_from=None) -> None:
    cmd = [
        _python(), "-m", "Qaotu.src.cli.run", "export",
        "--units", str(units),
        "--pitch", pitch,
        "--n", str(n_stubs),
        "--lbus", lbus,
        "--lengths", ",".join(lengths),
        "--coupling-lengths", ",".join(coupling_lengths),
        "--bridge-mode", bridge_mode,
        "--no-anchor",
        "--out", str(out_path),
    ]
    if bridges:
        cmd.append("--bridges")
    if plan_range:
        cmd += ["--coupling-range", f"{plan_range[0]:g}:{plan_range[1]:g}",
                "--bridge-edge-um", str(plan_edge_um)]
        if plan_anchor is not None:
            cmd += ["--plan-anchor", str(plan_anchor)]
    if plan_from:
        cmd += ["--plan-from", str(plan_from)]
    print(f"[sweep] 导出 {out_path.name} ...", flush=True)
    r = subprocess.run(cmd, cwd=str(PROJECT_ROOT), env=_env())
    if r.returncode != 0:
        raise RuntimeError(f"export failed rc={r.returncode}: {out_path}")


def _tag_json(path: Path, meta: dict) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("meta", {})["sweep"] = meta
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def _write_bat(folder: Path, prefix: str, pattern: str, bridges: bool) -> None:
    bridge_arg = " --bridges" if bridges else ""
    text = f"""@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist "aedt_work" mkdir "aedt_work"
for %%f in ({pattern}) do (
  echo ==== %%~nf ====
  python "..\\build_hfss.py" --netlist "%%f" {BUILD_FLAGS} --project "sweep_{prefix}_%%~nf" --project-dir "%~dp0aedt_work"{bridge_arg} >> "%%~nf.log" 2>&1
)
echo done
pause
"""
    (folder / "run_builds.bat").write_text(text, encoding="ascii",
                                            newline="\r\n")


def _write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def _read_csv(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _last_per_unit(rows: list[dict], units: int, column: str,
                   fallback: list[float]) -> list[float]:
    """按 unit 取最后一个非空的 column 值；缺省用 fallback。"""
    out = list(fallback)
    for row in rows:
        u = str(row.get("unit", "")).strip()
        if not u.startswith("u"):
            continue
        try:
            i = int(u[1:])
        except ValueError:
            continue
        if not 0 <= i < units:
            continue
        raw = str(row.get(column, "") or "").strip()
        if raw:
            out[i] = _um(raw)
    return out


def _base_args(args, _units: int) -> dict:
    """公共导出参数（units 由调用方显式传，避免和 **kwargs 重名）。"""
    return dict(
        pitch=args.pitch,
        n_stubs=args.n_stubs,
        lbus=args.lbus,
        bridge_mode=args.bridge_mode,
    )


# ---------------------------------------------------------------- bridge-ab
def bridge_ab(args) -> int:
    units = int(args.units)
    lengths = _csv_list(args.lengths)
    if len(lengths) != units:
        raise SystemExit(f"--lengths 给了 {len(lengths)} 个，但 --units={units}")
    if not 0 <= args.coupling_unit < units:
        raise SystemExit(f"--coupling-unit 必须在 0..{units - 1}")
    couplings = [_um(x) for x in _csv_list(args.couplings)]
    if not couplings:
        raise SystemExit("--couplings 不能为空")
    base_coupling = _um(args.base_coupling)
    tag = _slug(args.tag)
    pkg = _make_pkg(args.out, tag)
    print(f"[sweep] 生成 {pkg}", flush=True)
    _copy_scripts(pkg)
    shutil.copy2(HERE / "sweep_compare.py", pkg / "compare_bridge_ab.py")

    rows = []
    states = (("with_bridges", True, "wb"), ("without_bridges", False, "nb"))
    for state, bridges, prefix in states:
        folder = pkg / state
        folder.mkdir()
        for cl in couplings:
            coupling_lengths = [_um_str(base_coupling)] * units
            coupling_lengths[args.coupling_unit] = _um_str(cl)
            name = f"u{args.coupling_unit}_cl{cl:g}um.json"
            out_path = folder / name
            _export(units=units, lengths=lengths,
                    coupling_lengths=coupling_lengths, bridges=bridges,
                    out_path=out_path, **_base_args(args, units))
            _tag_json(out_path, {
                "experiment": tag, "stage": "bridge_ab",
                "bridge_state": "with" if bridges else "without",
                "units": units, "res_lengths": lengths,
                "coupling_lengths": coupling_lengths,
                "coupling_unit": args.coupling_unit,
                "swept_coupling_um": cl,
            })
            variant = f"u{args.coupling_unit}_cl{cl:g}um"
            for i in range(units):
                cl_um = cl if i == args.coupling_unit else base_coupling
                rows.append([state, variant, f"u{i}", f"{cl_um:g}",
                             f"{_um(lengths[i]) / 1e3:.6f}",
                             "", "", "", "", "", ""])
        _write_bat(folder, prefix, f"u{args.coupling_unit}_cl*.json", bridges)

    _write_csv(pkg / "compare.csv",
               ["bridge", "variant", "unit", "coupling_um", "length_mm",
                "f_ghz", "qc", "pass_freq_7_7p4", "pass_qc_ge1500",
                "delta_f_vs_nobridge", "delta_qc_vs_nobridge"], rows)
    (pkg / "README.txt").write_text(
        "qaotu 桥影响标定包\n"
        "====================\n"
        "运行 with_bridges\\run_builds.bat 和 without_bridges\\run_builds.bat。\n"
        "在 AEDT 里手动 Run Setup1，填 compare.csv 的 f_ghz/qc，\n"
        "再运行 python compare_bridge_ab.py compare.csv。\n",
        encoding="utf-8-sig")
    print(f"[sweep] 完成：{pkg}", flush=True)
    return 0


# ---------------------------------------------------------------- stage 1
def stage1(args) -> int:
    units = int(args.units)
    lengths = _csv_list(args.lengths)
    if len(lengths) != units:
        raise SystemExit(f"--lengths 给了 {len(lengths)} 个，但 --units={units}")
    base_couplings = [_um(x) for x in _csv_list(args.couplings)]
    if len(base_couplings) != units:
        raise SystemExit(f"--couplings 给了 {len(base_couplings)} 个，"
                         f"但 --units={units}")
    if args.values:
        values = [_um(x) for x in _csv_list(args.values)]
    else:
        values = _steps(float(args.start), float(args.stop), float(args.step))
    if not values:
        raise SystemExit("第一阶段没有耦合长度取值")
    bridges = args.bridge_state == "yes"
    plan_range = _parse_range(getattr(args, "coupling_range", None))
    plan_edge_um = getattr(args, "bridge_edge_um", None)
    plan_anchor = getattr(args, "plan_anchor", None)
    use_plan = bool(plan_range)
    if use_plan and not bridges:
        raise SystemExit("--coupling-range 需要带桥（--bridge-state yes）")
    anchor_um = _plan_anchor_um(plan_anchor, values) if use_plan else None
    anchor_in_values = use_plan and any(_same_um(anchor_um, v) for v in values)
    plan_fps = []
    pkg = _make_pkg(args.out, f"stage1_{_slug(args.tag)}")
    _copy_scripts(pkg)
    folder = pkg / "stage1_coupling"
    folder.mkdir()

    anchor_path = None
    if use_plan:
        name = (f"cl{anchor_um:g}um.json" if anchor_in_values
                else f"_anchor_cl{anchor_um:g}um.json")
        anchor_path = folder / name
        print(f"[sweep] 锚点 cl={anchor_um:g}um → {name}", flush=True)
        _export(units=units, lengths=lengths,
                coupling_lengths=[_um_str(anchor_um)] * units,
                bridges=bridges, out_path=anchor_path,
                plan_range=plan_range, plan_edge_um=plan_edge_um,
                plan_anchor=anchor_um, **_base_args(args, units))

    rows = []
    try:
        for cl in values:
            coupling_lengths = [_um_str(cl)] * units
            out_path = folder / f"cl{cl:g}um.json"
            if not (use_plan and _same_um(anchor_um, cl)):
                _export(units=units, lengths=lengths,
                        coupling_lengths=coupling_lengths, bridges=bridges,
                        out_path=out_path,
                        plan_from=anchor_path if use_plan else None,
                        **_base_args(args, units))
            plan_fp = None
            if use_plan:
                data = json.loads(out_path.read_text(encoding="utf-8"))
                plan = (data.get("bridges") or {}).get("plan") or {}
                plan_fp = plan.get("fingerprint")
                if not plan_fp:
                    raise SystemExit(
                        f"{out_path.name} 没有 plan 指纹（区间模式）")
                seats = plan.get("seats") or {}
                ok, msg = _check_plan_file(out_path)
                if not ok:
                    raise SystemExit(
                        f"{out_path.name} check_plan 失败：\n{msg}")
                plan_fps.append((out_path.name, plan_fp, seats))
                print(f"[sweep] {out_path.name} plan {plan_fp} "
                      f"座位 bus={seats.get('bus')} stub={seats.get('stub')} "
                      f"arm={seats.get('arm')} dropped={seats.get('dropped')} "
                      f"total={seats.get('total')}", flush=True)
            _tag_json(out_path, {
                "experiment": _slug(args.tag), "stage": "stage1",
                "bridge_state": "with" if bridges else "without",
                "units": units, "res_lengths": lengths,
                "coupling_lengths": coupling_lengths,
                "swept_coupling_um": cl,
                "plan_fingerprint": plan_fp,
            })
            variant = f"cl{cl:g}um"
            for i in range(units):
                rows.append([variant, f"{cl:g}", f"u{i}", "", "", "", ""])
    finally:
        if anchor_path is not None and not anchor_in_values:
            anchor_path.unlink(missing_ok=True)
    if use_plan and len({fp for _, fp, _ in plan_fps}) > 1:
        detail = "\n".join(f"  {name}: {fp}" for name, fp, _ in plan_fps)
        raise SystemExit(
            "区间桥计划指纹不一致（同一区间、同一锚点必须相同）：\n" + detail)
    if use_plan:
        print(f"[sweep] 锚点 cl={anchor_um:g}um 指纹 "
              f"{plan_fps[0][1]}；{len(values)} 个取值一致", flush=True)
    _write_bat(folder, "s1_wb" if bridges else "s1_nb", "cl*.json", bridges)
    _write_csv(folder / "results_stage1.csv",
               ["variant", "coupling_um", "unit", "f_ghz", "qc",
                "pass_qc", "chosen_coupling_um"], rows)
    (pkg / "README.txt").write_text(
        "qaotu 扫参第一阶段：公共耦合长度\n"
        "================================\n"
        f"耦合长度取值：{', '.join(f'{v:g}um' for v in values)}\n"
        f"Qc 门槛：{args.qc_min:g}\n"
        "1. 运行 stage1_coupling\\run_builds.bat\n"
        "2. AEDT 里手动 Run Setup1，填 results_stage1.csv 的 f_ghz/qc\n"
        "3. 对每个单元填 chosen_coupling_um（选满足 Qc 的最小值，留余量）\n"
        "4. 用 ④ 扫参页选择这个 CSV 生成第二阶段\n",
        encoding="utf-8-sig")
    print(f"[sweep] 完成：{pkg}", flush=True)
    print(f"[sweep] {len(values)} 份 JSON；"
          f"results_stage1.csv {len(rows)} 行", flush=True)
    return 0


# ---------------------------------------------------------------- stage 2
def stage2(args) -> int:
    units = int(args.units)
    base_lengths = _csv_list(args.lengths)
    if len(base_lengths) != units:
        raise SystemExit(f"--lengths 给了 {len(base_lengths)} 个，"
                         f"但 --units={units}")
    base_couplings = [_um(x) for x in _csv_list(args.couplings)]
    if len(base_couplings) != units:
        raise SystemExit(f"--couplings 给了 {len(base_couplings)} 个，"
                         f"但 --units={units}")
    stage1_csv = None
    if args.chosen_couplings:
        vals = [_um(x) for x in _csv_list(args.chosen_couplings)]
        if len(vals) != units:
            raise SystemExit(f"--chosen-couplings 给了 {len(vals)} 个，"
                             f"但 --units={units}")
        chosen_couplings = vals
        if args.stage1_csv:
            stage1_csv = Path(args.stage1_csv)
    else:
        if not args.stage1_csv:
            raise SystemExit("需要 --stage1-csv 或 --chosen-couplings")
        stage1_csv = Path(args.stage1_csv)
        if not stage1_csv.is_file():
            raise SystemExit(f"找不到 --stage1-csv: {stage1_csv}")
        chosen_couplings = _last_per_unit(
            _read_csv(stage1_csv), units, "chosen_coupling_um",
            base_couplings)
    offsets = _steps(-float(args.span), float(args.span), float(args.step))
    if not offsets:
        raise SystemExit("腔长扫描没有取值")
    units_to_run = _units_filter(args.only_units, units)
    bridges = args.bridge_state == "yes"
    pkg = _make_pkg(args.out, f"stage2_{_slug(args.tag)}")
    _copy_scripts(pkg)
    if stage1_csv is not None:
        shutil.copy2(stage1_csv, pkg / "stage1_results_used.csv")
    folder = pkg / "stage2_length"
    folder.mkdir()

    rows = []
    for u in units_to_run:
        base_mm = _um(base_lengths[u]) / 1e3
        for off in offsets:
            length_mm = base_mm + off / 1e3
            lengths = list(base_lengths)
            lengths[u] = f"{length_mm:.6f}mm"
            coupling_lengths = [f"{v:g}um" for v in chosen_couplings]
            variant = f"u{u}_L{length_mm:.6f}mm"
            out_path = folder / f"{variant}.json"
            _export(units=units, lengths=lengths,
                    coupling_lengths=coupling_lengths, bridges=bridges,
                    out_path=out_path, **_base_args(args, units))
            _tag_json(out_path, {
                "experiment": _slug(args.tag), "stage": "stage2",
                "bridge_state": "with" if bridges else "without",
                "units": units, "res_lengths": lengths,
                "coupling_lengths": coupling_lengths,
                "swept_unit": u, "swept_length_mm": round(length_mm, 6),
            })
            rows.append([variant, f"u{u}", f"{length_mm:.6f}",
                         f"{chosen_couplings[u]:g}", "", "", "", "", ""])
    _write_bat(folder, "s2_wb" if bridges else "s2_nb", "u*_L*.json", bridges)
    _write_csv(folder / "results_stage2.csv",
               ["variant", "unit", "length_mm", "coupling_um", "f_ghz", "qc",
                "pass_freq", "pass_qc", "chosen_length_mm"], rows)
    # 只扫部分单元时，最终模型仍需要所有单元的 chosen coupling。
    _write_csv(folder / "chosen_couplings.csv",
               ["unit", "coupling_um"],
               [[f"u{i}", f"{chosen_couplings[i]:g}"] for i in range(units)])
    (pkg / "README.txt").write_text(
        "qaotu 扫参第二阶段：逐单元腔长\n"
        "==============================\n"
        "chosen_coupling_um 来自 stage1_results_used.csv\n"
        f"腔长：每颗基准 ±{args.span:g} µm，步长 {args.step:g} µm\n"
        f"扫的单元：{', '.join(f'u{i}' for i in units_to_run)}\n"
        "1. 运行 stage2_length\\run_builds.bat\n"
        "2. AEDT 里手动 Run Setup1，填 results_stage2.csv 的 f_ghz/qc\n"
        "3. 对每个单元填 chosen_length_mm（频率落在 7.0–7.4 GHz）\n"
        "4. 用 ④ 扫参页选择这个 CSV 生成最终复核模型\n",
        encoding="utf-8-sig")
    print(f"[sweep] 完成：{pkg}", flush=True)
    print(f"[sweep] {len(rows)} 份 JSON；"
          f"results_stage2.csv {len(rows)} 行", flush=True)
    return 0


# ---------------------------------------------------------------- final
def final(args) -> int:
    units = int(args.units)
    base_lengths = _csv_list(args.lengths)
    if len(base_lengths) != units:
        raise SystemExit(f"--lengths 给了 {len(base_lengths)} 个，"
                         f"但 --units={units}")
    base_couplings = [_um(x) for x in _csv_list(args.couplings)]
    if len(base_couplings) != units:
        raise SystemExit(f"--couplings 给了 {len(base_couplings)} 个，"
                         f"但 --units={units}")
    stage2_csv = None
    if args.chosen_lengths or args.chosen_couplings:
        if not (args.chosen_lengths and args.chosen_couplings):
            raise SystemExit("--chosen-lengths 和 --chosen-couplings 要同时给")
        lens = [_um(x) for x in _csv_list(args.chosen_lengths)]
        cpl = [_um(x) for x in _csv_list(args.chosen_couplings)]
        if len(lens) != units or len(cpl) != units:
            raise SystemExit(f"chosen 列表长度必须都是 {units}")
        chosen_mm = [v / 1e3 for v in lens]
        chosen_um = cpl
        if args.stage2_csv:
            stage2_csv = Path(args.stage2_csv)
    else:
        if not args.stage2_csv:
            raise SystemExit("需要 --stage2-csv 或 "
                             "--chosen-lengths/--chosen-couplings")
        stage2_csv = Path(args.stage2_csv)
        if not stage2_csv.is_file():
            raise SystemExit(f"找不到 --stage2-csv: {stage2_csv}")
        rows_in = _read_csv(stage2_csv)
        chosen_mm = _last_per_unit(rows_in, units, "chosen_length_mm",
                                   [_um(x) / 1e3 for x in base_lengths])
        # 第二阶段只扫部分单元时，完整 coupling 在 chosen_couplings.csv 里。
        meta_csv = stage2_csv.parent / "chosen_couplings.csv"
        coupling_rows = _read_csv(meta_csv) if meta_csv.is_file() else rows_in
        chosen_um = _last_per_unit(coupling_rows, units, "coupling_um",
                                   base_couplings)
    lengths = [f"{v:.6f}mm" for v in chosen_mm]
    coupling_lengths = [f"{v:g}um" for v in chosen_um]
    pkg = _make_pkg(args.out, f"final_{_slug(args.tag)}")
    _copy_scripts(pkg)
    if stage2_csv is not None:
        shutil.copy2(stage2_csv, pkg / "stage2_results_used.csv")
    folder = pkg / "final"
    folder.mkdir()
    out_path = folder / "final.json"
    _export(units=units, lengths=lengths,
            coupling_lengths=coupling_lengths, bridges=args.bridges,
            out_path=out_path, **_base_args(args, units))
    _tag_json(out_path, {
        "experiment": _slug(args.tag), "stage": "final",
        "bridge_state": "with" if args.bridges else "without",
        "units": units, "res_lengths": lengths,
        "coupling_lengths": coupling_lengths,
    })
    _write_bat(folder, "final_wb" if args.bridges else "final_nb",
               "final.json", args.bridges)
    rows = []
    for i in range(units):
        rows.append(["final", f"u{i}", f"{chosen_mm[i]:.6f}",
                     f"{chosen_um[i]:g}", "", "", "", ""])
    _write_csv(folder / "results_final.csv",
               ["variant", "unit", "length_mm", "coupling_um", "f_ghz",
                "qc", "pass_freq_7_7p4", "pass_qc_ge1500"], rows)
    (pkg / "README.txt").write_text(
        "qaotu 最终复核\n"
        "==============\n"
        f"桥状态：{'带桥' if args.bridges else '无桥'}\n"
        "1. 运行 final\\run_builds.bat\n"
        "2. AEDT 里手动 Run Setup1\n"
        "3. 检查结果：所有腔频率 7.0–7.4 GHz，所有 Qc ≥ 1500\n",
        encoding="utf-8-sig")
    print(f"[sweep] 完成：{pkg}", flush=True)
    return 0


# ---------------------------------------------------------------- CLI
def _add_common(ap):
    ap.add_argument("--units", type=int, required=True)
    ap.add_argument("--lengths", required=True,
                    help="逗号分隔的基准腔长，如 4.248177mm,...")
    ap.add_argument("--couplings", required=True,
                    help="逗号分隔的基准耦合长度，如 200um,...")
    ap.add_argument("--pitch", default=spec.PITCH)
    ap.add_argument("--n-stubs", type=int, default=spec.PF_OPTS["n_stubs"])
    ap.add_argument("--lbus", default=spec.PF_OPTS["L_bus"])
    ap.add_argument("--bridge-mode", choices=("exact", "template"),
                    default="exact")
    ap.add_argument("--tag", default="qaotu")
    ap.add_argument("--out", default=str(OUT / "sweep"))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="qaotu 扫参包生成器")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("bridge-ab", help="3 比特桥影响标定")
    p.add_argument("--units", type=int, default=3)
    p.add_argument("--lengths",
                   default="4.248177mm,4.130172mm,4.018545mm")
    p.add_argument("--coupling-unit", type=int, default=1)
    p.add_argument("--couplings", default="160,200,240,280")
    p.add_argument("--base-coupling", default="200um")
    p.add_argument("--pitch", default=spec.PITCH)
    p.add_argument("--n-stubs", type=int, default=spec.PF_OPTS["n_stubs"])
    p.add_argument("--lbus", default=spec.PF_OPTS["L_bus"])
    p.add_argument("--bridge-mode", choices=("exact", "template"),
                   default="exact")
    p.add_argument("--tag", default="bridge_3bit")
    p.add_argument("--out", default=str(OUT / "sweep"))
    p.set_defaults(func=bridge_ab)

    p = sub.add_parser("stage1", help="第一阶段：公共耦合长度")
    _add_common(p)
    p.add_argument("--start", type=float, default=150.0)
    p.add_argument("--stop", type=float, default=300.0)
    p.add_argument("--step", type=float, default=10.0)
    p.add_argument("--values", default="",
                   help="也可直接给逗号分隔的耦合长度，覆盖 start/stop/step")
    p.add_argument("--qc-min", type=float, default=1600.0)
    p.add_argument("--bridge-state", choices=("no", "yes"), default="no")
    p.add_argument("--coupling-range", default=None,
                   help="lo:hi，显式开启区间桥计划；各取值导出后断言指纹一致")
    p.add_argument("--bridge-edge-um", type=float,
                   default=spec.BRIDGE_EDGE_CLEAR_UM,
                   help="区间计划的桥板到禁区净距 µm，默认 12")
    p.add_argument("--plan-anchor", type=float, default=None,
                   help="区间计划的锚点 L_c µm；缺省取 spec.COUPLING_LENGTHS")
    p.set_defaults(func=stage1)

    p = sub.add_parser("stage2", help="第二阶段：逐单元腔长")
    _add_common(p)
    p.add_argument("--stage1-csv", default="",
                   help="第一阶段结果 CSV；给了 --chosen-couplings 可省略")
    p.add_argument("--chosen-couplings", default="",
                   help="逗号分隔的每单元耦合长度，如 200,220,240")
    p.add_argument("--span", type=float, default=50.0,
                   help="相对每颗基准腔长的 ±µm")
    p.add_argument("--step", type=float, default=10.0,
                   help="腔长扫描步长 µm")
    p.add_argument("--only-units", default="",
                   help="逗号分隔的单元编号，空=全部")
    p.add_argument("--bridge-state", choices=("no", "yes"), default="no")
    p.set_defaults(func=stage2)

    p = sub.add_parser("final", help="最终复核模型")
    _add_common(p)
    p.add_argument("--stage2-csv", default="",
                   help="第二阶段结果 CSV；给了 chosen 列表可省略")
    p.add_argument("--chosen-lengths", default="",
                   help="逗号分隔的每单元腔长，如 4.130172mm,...")
    p.add_argument("--chosen-couplings", default="",
                   help="逗号分隔的每单元耦合长度")
    p.add_argument("--bridges", action="store_true",
                   help="最终复核带桥（推荐）")
    p.set_defaults(func=final)
    return ap


def main(argv=None) -> int:
    safe_console()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
