# qsim8 — agent guide for this subproject

> Scope: `qiskit-metal-main/src/`. Read this before changing qsim8.
> This is the qsim8-specific layer; the repo-level `qiskit-metal-main/CLAUDE.md`
> covers upstream Quantum Metal.

## Read order

1. [`VARIABLES.md`](VARIABLES.md) — current values, counts, JSON hashes
2. [`ARCHITECTURE.md`](ARCHITECTURE.md) — device / assembly / export / render layers
3. [`README.md`](README.md) — run commands and conventions
4. [`spec.py`](spec.py) — the single parameter source

## Layer map

```text
spec.py → designs/assemble.py → exporters/export_ir.py → out/build_hfss.py → AEDT
```

| Layer | File | Owns |
|:--|:--|:--|
| 参数 | `spec.py` | UNITS, pitch, RES_LENGTHS, COUPLING_LENGTHS, PF, bridge mode |
| 器件 | `src/qlibrary/` | QComponent geometry/options/pins |
| 装配 | `designs/assemble.py` | placement, tuning, Q-center pitch, PF position |
| 导出（新） | `exporters/netlist.py` | clean netlist: instances, segments, splice, bridges, ports, chips |
| 导出（旧，过渡） | `exporters/export_ir.py` | JSON polygons, etches, ports, bridges, fillet targets |
| 渲染 | `out/build_hfss.py` | AEDT sheets, booleans, unite, fillet, PEC, ports, solve |
| 校验 | `out/check_model.py` | read-only AEDT audit |
| 界面 | `out/panel.py` + `建模助手.bat` | beginner GUI: params → JSON → build → check; text-menu fallback |
| 扫参 | `cli/sweep.py` + ④ tab | stage1 common coupling (Qc) → stage2 per-unit length (frequency) → final verify; local JSON + intranet batch, no auto-solve |

## Commands

```bat
cd /d D:\quibte_aotu\qiskit-metal-main
set PYTHONPATH=projects;.
.venv\Scripts\python.exe -m Qaotu.src.cli.run gui        rem 图形界面
.venv\Scripts\python.exe -m Qaotu.src.cli.sweep stage1 --units 10 ^
    --lengths 4.248177mm,... --couplings 200um,... --bridge-state no
.venv\Scripts\python.exe -m Qaotu.src.cli.sweep stage2 --units 10 ^
    --lengths ... --couplings ... --stage1-csv <results_stage1.csv>
.venv\Scripts\python.exe -m Qaotu.src.cli.sweep final --units 10 ^
    --lengths ... --couplings ... --stage2-csv <results_stage2.csv> --bridges
.venv\Scripts\python.exe -m Qaotu.src.cli.run define
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --bridges
.venv\Scripts\python.exe projects\Qaotu\src\tests\test_geometry.py
.venv\Scripts\python.exe projects\Qaotu\src\tests\test_regressions.py
```

`out/panel.py` must keep working from a bare `out/` copy (no QM, no repo):
the ① tab disables itself when `src/cli/run.py` is absent; ②/③ still run
`build_hfss.py` / `check_model.py`. Verify with
`python projects/Qaotu/src/out/panel.py --selftest`.

Intranet:

```bat
cd /d D:\hch\qsim8
python build_hfss.py --json u10_nb_bridges.json --fresh --arc --fillet-after-unite --fillet-um 1.5 --keep-etch --bridges --substrate --airbox --ports --solve
python check_model.py
```

## Rules

- **`spec.py` is the only parameter source.** Don't hardcode dimensions in assembly/export/build.
- **Array anchoring:** default `PF_LAST_TURN_GAP` (last unit → nearest stub). `PF_FIRST_UNIT` + `PF_FIRST_TURN_GAP` override it for any unit, with `L_bus` fixed; the other end is derived and printed as `[pf] 两端`. `build_array(anchor_unit=..., anchor_gap=...)` bypasses spec; pass both `None` to disable a spec anchor.
- **Frequency plan:** `TARGET_FREQS` must have `UNITS` entries, evenly spanning `TARGET_FREQ_LO`–`TARGET_FREQ_HI` (7.0–7.4 GHz). After changing `UNITS` by hand, use `spec.even_target_freqs(UNITS)` and recompute `RES_LENGTHS` with `lib.design_resonator.length_for`. The GUI does both automatically.
- **Sweep:** `cli/sweep.py` only generates JSONs + intranet batch scripts; solving and reading f/Qc is manual. The ① page is the main tuning loop: current length + simulated f + `k` give `ΔL=(f_sim-f_target)/k`, then "adopt new length" exports/updates the design. `k = spec.FREQ_LENGTH_SLOPE_GHZ_MM` (default 1.64 GHz/mm; editable in the page). `stage1` sweeps a common coupling length for Qc; the ④ tables (or `--chosen-couplings`) carry per-unit S into `stage2`, which sweeps each unit's own base length ±span (generated JSON/CSV use absolute lengths); the tables (or `--chosen-lengths`) carry per-unit L into `final`, which builds one bridge-verification model. Results CSVs can be imported into the tables. Packages under `out/sweep/` are generated and gitignored.
- After changing `spec.py` or `qlibrary`, re-export both JSONs and update the hashes in `VARIABLES.md`.
- `out/*.json` are generated deliverables; never hand-edit them. Static files there: `build_hfss.py`, `check_model.py`, `panel.py`, `建模助手.bat`.
- `TURN_FILLET=25 µm` is the waveguide bend radius, not the 1.5 µm fillet.
- Fillet policy: PF A/B and Cbit A/B are geometry-side; C/D, short ends, stub tips/bases and 23° line–arc corners go through `fillet_targets`.
- `build_hfss.py` fillet order is fixed: build → subtract → unite (incl. PF bus→ground) → fillet → PEC.
- AOCI does not cover `qiskit-metal-main`; use `ARCHITECTURE.md` and the source, not `aoci.code.txt`, for qsim8 state.
- Keep generated logs/PNGs and `out/*.json` out of git; `build_hfss.py` and `check_model.py` are tracked.

## Common failure signatures

| Symptom | Check |
|:--|:--|
| cavity short by 500 µm / bridge count drops | `last_arm_extra` zeroed before tuning, restored after |
| bridge above coupling slot | coupling keepout in `exporters/export_ir.py`; bus bridges dropped |
| AEDT `CreatePolyline` fails | invalid JSON ring; final `buffer(0)` repair |
| `cant_blend_vertex` | target vertex has a near-degenerate edge; use `--fillet-probe` |
| `GetMeshOpNames` / `omeshmodule` missing | pyaedt version path differs; `build_hfss.py` / `check_model.py` fall back to `oDesign.GetModule("MeshSetup")` |
| Eigenmode port has no excitation | expected: `--ports` assigns 50 Ω lumped RLC |
| airbox top not flush | `--airbox` uses `z0=-t_base`, `z1=z_flip+t_flip` |

## Do not

- Do not modify upstream `src/qiskit_metal/`; project devices live in `src/qlibrary/`.
- Do not change `build_hfss.py` and `exporters/export_ir.py` together without re-running both no-bridge and bridged exports + tests.
- Do not claim a fillet worked without checking the `[fillet] ... -> OK/FAILED` log.
