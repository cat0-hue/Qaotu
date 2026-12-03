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
.venv\Scripts\python.exe projects\Qaotu\src\tests\run_all.py --changed   rem 按改动选门禁组
.venv\Scripts\python.exe projects\Qaotu\src\tests\run_all.py --group native etch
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

`--flip-primitives` 默认开启：导出实例级 `metal_primitives`，渲染端逐面 unite
并按声明点后倒角；`--no-flip-primitives` 才回到 4 行金属 `local_contours`。

## Rules

- **`spec.py` is the only parameter source.** Don't hardcode dimensions in assembly/export/build.
- **Array anchoring:** default `PF_LAST_TURN_GAP` (last unit → nearest stub). `PF_FIRST_UNIT` + `PF_FIRST_TURN_GAP` override it for any unit, with `L_bus` fixed; the other end is derived and printed as `[pf] 两端`. `build_array(anchor_unit=..., anchor_gap=...)` bypasses spec; pass both `None` to disable a spec anchor.
- **Mirror:** opt-in unit mirror via `build_array(unit_mirror="x", mirror_units=[...])` or `export --unit-mirror x --mirror-units 1`; default off (`spec.UNIT_MIRROR`/`MIRROR_UNITS` are `None`). The transform is declared in `metadata["qaotu"]["frame"]` and applied once at export (`toolbox_metal/frame_transform.py`). `mirror=True` (default) only mirrors FlipUnit through the same generic path with `representation="keep_frame"` and keeps the delivered netlists byte-identical; `mirror="legacy"` is the old direct-`qgeometry` compatibility switch. Do not add per-component mirror patches.
- **Frequency plan:** `TARGET_FREQS` must have `UNITS` entries, evenly spanning `TARGET_FREQ_LO`–`TARGET_FREQ_HI` (7.0–7.4 GHz). After changing `UNITS` by hand, use `spec.even_target_freqs(UNITS)` and recompute `RES_LENGTHS` with `toolbox_metal/design_resonator.length_for`. The GUI does both automatically.
- **Sweep:** `cli/sweep.py` only generates netlists + intranet batch scripts; solving and reading f/Qc is manual. The ① page is the main tuning loop: current length + simulated f + `k` give `ΔL=(f_sim-f_target)/k`, then "adopt new length" exports/updates the design. `k = spec.FREQ_LENGTH_SLOPE_GHZ_MM` (default 1.64 GHz/mm; editable in the page). `stage1` sweeps a common coupling length for Qc; the ④ tables (or `--chosen-couplings`) carry per-unit S into `stage2`; the tables (or `--chosen-lengths`) carry per-unit L into `final`. Results CSVs can be imported into the tables. Packages under `out/sweep/` are generated and gitignored.
- After changing `spec.py` or `qlibrary`, re-export the netlist and update its hash in `VARIABLES.md`.
- `out/*netlist*.json` are generated deliverables; never hand-edit them. Static files in `out/`: `build_hfss.py`, `check_model.py`, `panel.py`, `建模助手.bat`.
- `TURN_FILLET=25 µm` is the waveguide bend radius, not the 1.5 µm fillet.
- Fillet policy: fillet is declared as feature classes in the netlist `splice.fillet`; the renderer applies it after unite. PF A/B, Cbit A/B and the 4 Cbit bar/圆凹角 stay geometry-side only where marked `already_radiused`; the bar/圆凹角是 `cbit_bar_circle_concave`，unite 后由 HFSS 倒。
- 桥离线检查：`out/build_hfss.py` 的 `check_plan` / `check_native` 必须按整座桥
  footprint 复查（x/y、板宽 `b`、桥墩 `c/d`），不能只看 x。区间网表还要从
  `bridges.seeds` 重算座数与指纹、交叉核对 `splice.seed_cs`；`--plan-from`
  的锚点与当前设计拓扑不一致（4 支节/2 支节、单元数不同）会被
  `design_fingerprint` 拒绝。默认导出仍是 `version: 1`、三份哈希、571 座。
- Cbit 蚀刻图元配方在 `toolbox_metal/cbit_pad_recipe.py`（原型）与
  `out/build_hfss.py`（自包含副本）：`build --cbit-etch-primitives` 默认开启；
  `--no-cbit-etch-primitives` 才回到 180 点合并轮廓。每颗 Cbit 把圆（真弧）+ bar + 脖子合成
  **1 条闭合轮廓**、建 1 张 subtract 面（不再 3 sheet + unite，AEDT unite
  会把输入吃掉）；注册同一 `etch_group`。bar 与圆 4 个凹角保持尖角，由特征类
  `cbit_bar_circle_concave` 在 unite 后倒 1.5 µm（u10 共 40 个，features 122）。
  验收线最大偏差 ≤0.05 µm、`cbit_gap_CD` 特征点差 ≤0.01 µm；参数漂移或
  建面失败整组回退并打印 `[cbit]` 原因。测试见 `tests/test_cbit_pad_recipe.py`。
- Cbit 金属 pad 图元（`--cbit-pad-primitives`，默认开；`--no-cbit-pad-primitives` 关闭）：圆 `r_pad` + 横臂
  `250×12` 圆角 1.5 + 脖子 `10×20`（顶部压进圆盘）+ 4 个 bar/圆凹角 + 2 个
  A/B 凹角补片，unite 成 `pad_<inst>` 进 metals，`cbit_pad_ground` 成员名不变；
  验收不过或建面失败整组回退 458 点 pad 轮廓。
- Flip Q 层金属图元面在 `toolbox_metal/flip_sector_recipe.py`，由 `export --flip-primitives`（默认开）开启：`Q_pad` = 圆盘 + 两片 pie 扇形 + 45° 引线 polyline，`C1_x` = annulus 扇环；网表写实例级 `metal_primitives`，渲染端逐面 unite 后按 `fillet_points` 做 1.5 µm HFSS 后倒角。默认开启；`--no-flip-primitives` 用于旧轮廓对照。验收见 `tests/test_flip_sector_recipe.py`。
- **`L_c` policy:** `build_block` (`toolbox_metal/native_sweep.py`), `validate` (same file) and `build_hfss.check_native` share one gate: default reject (`spec.NATIVE_L_C_ALLOWED=False`); a conditional axis needs `l_c.allowed=true` + non-empty `l_c.validated_by`. `build_block` writes `native_sweep.policy.l_c_allowed`; the renderer copy is self-contained and reads only that field. Keep the two gate functions byte-identical; `tests/test_native_sweep.py::test_l_c_policy_three_way_parity` guards all three. Gate-passing still does not mean the `L_c` axis is supported—axis-name/geometry checks remain separate.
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
| 改代码的提交必须同时更新 `CHANGES.md` | `tests/test_changelog_sync.py`（查 HEAD 提交的文件清单） |
| 新增测试必须注册进 `run_all` 或写进 `EXEMPT` 并给理由 | `tests/test_suite_registry.py`（扫 `test_*.py` 对照清单） |
| 门禁按改动类型分组，不一股脑跑全量；每个套件至少归一组 | `tests/run_all.py` 的 `GROUPS`/`CHANGE_GROUPS`；`--changed`/`--group`/`--list-groups`；`tests/test_suite_registry.py` 检查归组覆盖 |
| 实例表示结构（segments/sheets/local_contours 的种类、顺序、数量）不能悄悄变；只改数值不触发 | `tests/test_structure_representation.py`（三份交付 golden + 拆线/弧换线/重排/换表示负向自证） |
| 特性与修复在命名分支上，main 只通过合并推进 | 流程约束，代理任务必须写明分支（无静态检查） |
| `etches` 条目是 `(名字, 组)` 元组，消费前用 `_etch_names` | `tests/test_source_guards.py` |
| 文档、注释、commit message 用中文 | 流程约束 |
| AEDT 边界 API 的坐标字段（`IntLine`）只收数字；API 报错先读 Message Manager 原文，不要只改用数字几何绕过 | 文档规则（原型已验证，暂无静态门禁） |

## Common failure signatures

| Symptom | Check |
|:--|:--|
| cavity short by 500 µm / bridge count drops | `last_arm_extra` zeroed before tuning, restored after |
| bridge above coupling slot | netlist `bridges.keepouts[].x_range_expanded`; bus bridges dropped |
| netlist contract fails | `check_netlist_contract` 16 rules; see `docs/netlist-path/03-contract.md` |
| `--netlist ... 不是 qaotu 网表` | file must have `format=qaotu-netlist` (old `qsim8-netlist` accepted) |
| `cant_blend_vertex` | target vertex has a near-degenerate edge; check the `[fillet]` log |
| `GetMeshOpNames` / `omeshmodule` missing | pyaedt version path differs; fall back to `oDesign.GetModule("MeshSetup")` |
| `GrpcApiError: Failed to execute gRPC AEDT command: SetWCS`，随后 `GetChildNames` / `create_coordinate_system` 也报错 | CS 名可能不存在。先用只读的 `oeditor.GetChildNames("CoordinateSystems")` 查名字：存在才 SetWCS，缺失走 `_instance_cs` 创建。SetWCS 试探失败会污染会话，之后在同一会话重试仍会失败，不能用来探测存在性 |
| 新设计上 `ChangeProperty` 的 `ChangedProps` 报 gRPC 错 | 变量尚不存在。空设计先 `NewProps`，已有变量才 `ChangedProps`；用 `hfss.odesign.ChangeProperty`。先 ChangedProps 试探会在 Message Manager 留 `Property 'arm_0' does not exist` 的红错 |
| `Part Attributes: Name etch_C_chip is already used, use name etch_C_chip_2` | `_merge_kept_etches` 对已经用组名命名的对象又改名到自己。`obj == key` 时跳过改名；否则 AEDT 自动加 `_2`，`etch_keep` 指向不存在的旧名，网格步骤漏对象 |
| `position_list argument must contain at least 2 points for segment of type line` | `create_polyline` 的 `segment_type` 是逐段计数：Line 消耗 2 点，Arc 消耗 3 点（起点/中点/终点），总点数 = 1 + Σ；`close_surface=True` 自动收口。`inner=0` 的扇区是 4 点（圆心 + 弧三点）两段 `["Line","Arc"]`，不要再列一段没有点的 Line |
| native 的圆弧在 AEDT 里画成尖折线（菱形/六边形） | `_native_arc_points` 的环形扇区首段不能是 Arc。从 a1 径向线的半径中点 M 起笔：`[M, I(a1), I(am), I(a0), O(a0), O(am), O(a1)]` + `["Line","Arc","Line","Arc"]`，收口由 `close_surface` 补 O(a1)→M；两段 Arc 必须保留，不能靠收口把弧变成弦。点数 = 1 + Line×1 + Arc×2 = 7 |
| Q 合并负片仍是 polyline/弧，没走 `CreateCircle` | 只有 `merged_etch_plan` 标记了 `circle` 的面才走圆。条件是单一外环、无孔、`circle_ring_fit` 通过（Kasa 拟合后顶点径向偏差 ≤ `CIRCLE_FIT_TOL_UM`=0.05 µm、每条弦矢高 ≤0.05 µm、面积与 πr² 差 ≤2πr·0.05 µm²），且弧段的圆心/半径/端点/中点也落在同一圆上。任一条不满足就按设计回退，不要放宽阈值来“凑”圆 |
| `[circle] ... CreateCircle 失败/返回非名字，回退弧/折线` | 先看 Message Manager：`invalid parameters to CreateCircle` 或 `PK_CURVE_make_wire_body_2` 说明中心/半径传了裸 float。`XCenter/YCenter/ZCenter/Radius` 必须是带 `um` 的字符串。对象名、z、subtract 不变，几何退到导出端弧段再退到折线；不要改用 pyaedt `create_circle` 绕过 |
| `[cbit] 图元配方不启用，保持当前轮廓：...` | `--cbit-etch-primitives` 开启但验收不过：看最大偏差/特征点差/合并组 provenance。网表 Cbit 参数与默认配方不一致时逐点 SDF 会超 0.05 µm，属预期回退，不是几何错误 |
| `[cbit] 建面失败，回退当前 180 点合并轮廓` | 折线圆、矩形/补片 polyline 或 unite 失败；本次已建对象已删、C 组合并面已放回，构建可继续。先看 Message Manager 的原始报错，不要放宽验收线 |
| `[cbit] 金属图元建面失败，回退 pad 轮廓：...` | `--cbit-pad-primitives` 的圆/矩形/补片建面或 unite 失败；已建 pad 图元已删，10 张 458 点 pad 轮廓已放回。不要改回组件预倒凹角 |
| AEDT 报 `Arc points are collinear` 或 `CreatePolyline` 失败 | 弧点表达式里有纯数字乘积（如 `0.707 * 20`）没有 `um`，AEDT 按无量纲处理，三点被当成共线。半径是数值时先把乘积折成一个常数项，`to_aedt` 才会补 `um`；变量半径才保留乘积 |
| native u0_res 最后才建，排在静态单元和 replica 之后 | local 配方必须随 `instances` 顺序就地建（实例 CS 里先画静态 sheets、再画该 owner 的 native 配方）；只有 global 桥配方留到 bridges 步。`render_netlist` 的实例循环不能只遍历 `by_inst`，native-only 实例也要在位置上出现 |
| Eigenmode port has no excitation | expected: `--ports` assigns 50 Ω lumped RLC |
| airbox top not flush | `--airbox` uses `z0=-t_base`, `z1=z_flip+t_flip` |
| `AssignLumpedPort` 报 `Length of port lines must be greater than zero` | `IntLine` 只收数字；变量名/算术表达式不会被求值。面可以表达式建，积分线在赋值时用活的设计值数值化；端口位置若随扫描变量移动，更新后要重新赋端口或锚在变量无关位置。证据（内网 AEDT 2024.2 实测）：数字面/数字积分线与表达式面/数字积分线通过；积分线用变量名或算术表达式全部失败；同一张面只换数字积分线重试通过 |

AEDT API 抛 `GrpcApiError` 时，包装异常本身没有信息；原始错误在 Message Manager / `GetMessages`，先拿原文再下结论。

## Do not

- Do not modify upstream `src/qiskit_metal/`; project devices live in `qlibrary/`.
- Do not reintroduce the old `--json` render path or `exporters/export_geometry.py`.
- Do not claim a fillet worked without checking the `[fillet] ... -> OK/FAILED` log.
- Do not edit `archive/old-path/`; it is the frozen historical reference.
