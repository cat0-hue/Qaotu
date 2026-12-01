# Qaotu — agent guide for this subproject

> Scope: `qiskit-metal-main/projects/Qaotu/src/`. Read this before changing Qaotu.
> 网表是唯一入口。旧路径（绝对坐标 JSON、`export_geometry`、`arcfit`）已退役，
> 旧交付 JSON 只作历史参照，归档在 `archive/old-path/`。

## Read order

1. [`VARIABLES.md`](VARIABLES.md) — current values and netlist hash
2. [`ARCHITECTURE.md`](ARCHITECTURE.md) — device / assembly / export / render layers
3. [`README.md`](README.md) — run commands and conventions
4. [`spec.py`](spec.py) — the single parameter source

## Layer map

```text
spec.py → designs/assemble.py → exporters/export_ir.py → exporters/netlist.py → out/build_hfss.py → AEDT
```

| Layer | File | Owns |
|:--|:--|:--|
| 参数 | `spec.py` | UNITS, pitch, RES_LENGTHS, COUPLING_LENGTHS, PF, bridge mode |
| 器件 | `qlibrary/` | QComponent geometry/options/pins |
| 装配 | `designs/assemble.py` | placement, tuning, Q-center pitch, PF position |
| 导出入口 | `exporters/export_ir.py` | CLI → `build_array` → `export_netlist`；三个 `export_*_netlist` hook |
| 网表 | `exporters/netlist.py` | instances, segments, splice, bridges, ports, chips；导出合同 |
| 渲染 | `out/build_hfss.py` | `--netlist` → plan → construct → unite → fillet → ports → bridges → solve |
| 校验 | `out/check_model.py` | read-only AEDT audit |
| 界面 | `out/panel.py` + `建模助手.bat` | beginner GUI: params → netlist → build → check; text-menu fallback |
| 扫参 | `cli/sweep.py` + ④ tab | stage1 common coupling (Qc) → stage2 per-unit length → final verify; netlist + intranet batch, no auto-solve |

## Commands

```bat
cd /d D:\quibte_aotu\qiskit-metal-main
set PYTHONPATH=projects;.
.venv\Scripts\python.exe -m Qaotu.src.cli.run gui        rem 图形界面
.venv\Scripts\python.exe -m Qaotu.src.cli.run define
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --out out\u10_netlist.json
.venv\Scripts\python.exe -m Qaotu.src.cli.sweep stage1 --units 10 ^
    --lengths 4.248177mm,... --couplings 200um,... --bridge-state no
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
python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch --bridges --substrate --airbox --ports --solve
python check_model.py
```

`--json` 旧入口已停用，传它会报错。`--arc` / `--fillet-after-unite` / `--fillet-um`
仍被接受但不再使用；网表渲染固定用弧段，倒角在 unite 之后，半径来自网表/spec。
`--no-fillet` 关闭倒角。

## Rules

- **`spec.py` is the only parameter source.** Don't hardcode dimensions in assembly/export/build.
- **Array anchoring:** default `PF_LAST_TURN_GAP` (last unit → nearest stub). `PF_FIRST_UNIT` + `PF_FIRST_TURN_GAP` override it for any unit, with `L_bus` fixed; the other end is derived and printed as `[pf] 两端`. `build_array(anchor_unit=..., anchor_gap=...)` bypasses spec; pass both `None` to disable a spec anchor.
- **Frequency plan:** `TARGET_FREQS` must have `UNITS` entries, evenly spanning `TARGET_FREQ_LO`–`TARGET_FREQ_HI` (7.0–7.4 GHz). After changing `UNITS` by hand, use `spec.even_target_freqs(UNITS)` and recompute `RES_LENGTHS` with `toolbox_metal/design_resonator.length_for`. The GUI does both automatically.
- **Sweep:** `cli/sweep.py` only generates netlists + intranet batch scripts; solving and reading f/Qc is manual. The ① page is the main tuning loop: current length + simulated f + `k` give `ΔL=(f_sim-f_target)/k`, then "adopt new length" exports/updates the design. `k = spec.FREQ_LENGTH_SLOPE_GHZ_MM` (default 1.64 GHz/mm; editable in the page). `stage1` sweeps a common coupling length for Qc; the ④ tables (or `--chosen-couplings`) carry per-unit S into `stage2`; the tables (or `--chosen-lengths`) carry per-unit L into `final`. Results CSVs can be imported into the tables. Packages under `out/sweep/` are generated and gitignored.
- After changing `spec.py` or `qlibrary`, re-export the netlist and update its hash in `VARIABLES.md`.
- `out/*netlist*.json` are generated deliverables; never hand-edit them. Static files in `out/`: `build_hfss.py`, `check_model.py`, `panel.py`, `建模助手.bat`.
- `TURN_FILLET=25 µm` is the waveguide bend radius, not the 1.5 µm fillet.
- Fillet policy: fillet is declared as feature classes in the netlist `splice.fillet`; the renderer applies it after unite. PF A/B and Cbit A/B stay geometry-side.
- `build_hfss.py` fillet order is fixed: construct → hygiene → subtract → unite → fillet → PEC → ports → bridges.
- AOCI does not cover `qiskit-metal-main`; use `ARCHITECTURE.md` and the source, not `aoci.code.txt`, for Qaotu state.
- Keep generated logs/PNGs and `out/*netlist*.json` out of git unless they are the checked-in deliverable.

### 规则与强制方式

| 规则 | 强制在哪 |
|:--|:--|
| 重导网表或改 `build_hfss.py`/`check_model.py` 后，同步 `VARIABLES.md` 的字节数与 sha256 | `tests/test_delivery_hashes.py`（解析表格并和实际文件比对） |
| 长 AEDT 会话中途的对象/几何检查只用 `hfss.modeler.oeditor`，禁止 `hfss.modeler[name]`（pyaedt 会整模型解析，能把会话带死） | `tests/test_source_guards.py`（AST 检查受守卫函数） |
| 组件角色由装配层写进 `metadata["qaotu"]`；导出端不得按 `u{i}_*` 名字枚举，`--keep-etch` 读网表 `etch_group` | `tests/test_source_guards.py`（`test_exporter_does_not_enumerate_component_names`、`test_keep_etch_uses_declared_group`） |
| 离线套件清单只在 `tests/run_all.py` 的 `QUICK`/`SLOW` 维护 | 架构：SKILL/runbook 只引用命令，不再复制清单 |

## Common failure signatures

| Symptom | Check |
|:--|:--|
| cavity short by 500 µm / bridge count drops | `last_arm_extra` zeroed before tuning, restored after |
| bridge above coupling slot | netlist `bridges.keepouts[].x_range_expanded`; bus bridges dropped |
| netlist contract fails | `check_netlist_contract` 16 rules; see `docs/netlist-path/03-contract.md` |
| `--netlist ... 不是 qaotu 网表` | file must have `format=qaotu-netlist` (old `qsim8-netlist` accepted) |
| `cant_blend_vertex` | target vertex has a near-degenerate edge; check the `[fillet]` log |
| `GetMeshOpNames` / `omeshmodule` missing | pyaedt version path differs; fall back to `oDesign.GetModule("MeshSetup")` |
| Eigenmode port has no excitation | expected: `--ports` assigns 50 Ω lumped RLC |
| airbox top not flush | `--airbox` uses `z0=-t_base`, `z1=z_flip+t_flip` |

## Do not

- Do not modify upstream `src/qiskit_metal/`; project devices live in `qlibrary/`.
- Do not reintroduce the old `--json` render path or `exporters/export_geometry.py`.
- Do not claim a fillet worked without checking the `[fillet] ... -> OK/FAILED` log.
- Do not edit `archive/old-path/`; it is the frozen historical reference.
