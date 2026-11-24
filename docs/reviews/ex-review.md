# qsim8 只读审查报告

审查人：Ex（只读；未改用户代码）  
日期：2026-11-24（Asia/Shanghai）  
对象：`/workspace/qsim8-review/projects/qsim8/` 与 `/workspace/qsim8-review/level5/`

---

## 1. 结论

**总体判断：需修改后再用。**

主数据流（`spec.py` → `assemble.py` → `export_ir.py` → `out/build_hfss.py`）分层清楚，当前 10 比特装配、腔长/间距/端口等几何断言可以跑通，现有 JSON 也能通过 `build_hfss.py --check`。项目**故意不用** Metal 自带 QRenderer，这一点不视为缺陷。

但存在 **1 个严重问题**，足以影响仿真可靠性：合并后的 `etch_C_chip` 实际最小间隙只有约 **0.036 µm（36 nm）**，而回归测试和 `VARIABLES.md` 把 JSON 单位（µm）误当成 mm，把该值乘了 1000，误报为 35.945 µm，测试因此放行。另有若干较大问题（建模衬底厚度与 QM/JSON 不一致、GUI 第二次「写入 spec.py」会失败、官方变量表与交付 JSON 哈希/桥数对不上、建模失败被吞掉仍返回 0 等）。

在上述严重/较大项修掉并重新导出、核对之前，**不建议把 HFSS 结果当作最终调腔依据**。架构本身不必推倒重来。

一句话总评：**骨架扎实、主路径能跑，但夹缝测错单位、建模厚度与文档快照漂移，必须先修再交付。**

---

## 2. 审查范围与限制

### 实际阅读

- 文档：`README.md`、`ARCHITECTURE.md`、`VARIABLES.md`、`CLAUDE.md`、`notes/DOCS.md`（及 `notes/BRIDGE_SPACING.md` 的交叉引用）。
- 工程源码：`spec.py`、`assemble.py`、`export_ir.py`、`run.py`、`sweep.py`、`sweep_compare.py`、`lib/*.py`、`out/build_hfss.py`、`out/check_model.py`、`out/panel.py`、`tests/*.py`。
- 自定义元件（压缩包中的 level5，原路径应为 `src/qiskit_metal/qlibrary/level5/`）：`__init__.py`、`cbit.py`、`flip_q.py`、`hanger_resonator.py`、`purcell_filter.py`、`qubit_moat.py`。
- 交付 JSON：`out/u10_nb.json`、`out/u10_nb_bridges.json`（只读统计与校验，未手改）。

### 实际运行（只读；`PYTHONDONTWRITEBYTECODE=1`，未写入用户树或 `/workspace/qiskit-metal`）

在临时 venv + 临时 Metal 源码副本（把压缩包里的 `level5/` 覆盖进副本的 `qlibrary/level5/`）中，用

`QISKIT_METAL_HEADLESS=1 MPLBACKEND=Agg PYTHONPATH=<scratch>/qm-src:/workspace/qsim8-review`

跑了测试和 JSON 离线检查。详见第 8 节。

### 因压缩包缺少完整 `qiskit-metal-main` 而无法核实的点

- `tests/test_gui_component.py` 把器件目录写死为仓库根下的 `src/qiskit_metal/qlibrary/level5/`（`parents[3]/src/...`）。本包里 level5 在 `/workspace/qsim8-review/level5/`，且没有 MetalGUI 图标与 PySide6，该测试在本包内无法按原路径运行。
- 无法在本环境启动 AEDT / PyAEDT 真建模，因此 **unite 是否成功、倒角 OK/FAILED、网格、Eigenmode 求解、空气桥实体** 均未实测。
- 压缩包没有 `.claude/skills/`、也没有文档中引用的参考实现 `purcell_hfss.py` / `Pi_all.aedt`，支节金属宽度「应以参考实现为准」这一点无法对照原文。
- 文档中的本机路径（`D:\quibte_aotu\qiskit-metal-main`、`D:\hch\qsim8`、`D:\hch\aedt_work`）在本环境不存在，未验证 bat / 内网工作流。
- 本审查机无 `tkinter`，`out/panel.py` 在 import 阶段即失败（见较大问题），故 `--selftest` / 图形界面未在本机完整跑通。Windows 有 tkinter 的机器上，图形页本身可能仍可用。

### 借助了我们已有的 Metal 资料（不在用户压缩包内）

- 克隆：`/workspace/qiskit-metal`（Quantum Metal 0.9.0）。用来核对 `QComponent.add_qgeometry` / `add_pin` **不会**自动套用 `pos_x`/`pos_y`/`orientation`；`DesignFlipChip` 默认芯片名为 `C_chip`/`Q_chip`，`C_chip` 默认 `size_z="-280um"`；`self.p` 是 `ParsedDynamicAttributes_Component`。
- Find 的 `/workspace/quantum-metal-architecture.md`：用来对照 `_check_pin_inputs` 静默失败、`overwrite_enabled`、`parse_value` 单位、junction 表等约定。本工程装配**不走** `pin_inputs` / `QRoute` / `connect_pins`，因此 Metal 静默钉死引脚的那条坑，在当前装配路径上没有直接触发（`place_by_pin` 取不到 pin 会 `KeyError`）。

---

## 3. 架构与数据流

### 文档声称

```
spec.py → assemble.py → export_ir.py → out/build_hfss.py → AEDT
```

不使用 Metal 自带 QRenderer；`build_hfss.py` 是本工程渲染层。参数唯一源是 `spec.py`。

### 代码中的实际数据流（已核对）

1. **参数**：`spec.py` 给出 `UNITS`、`PITCH`、`RES_LENGTHS`、`COUPLING_LENGTHS`、`PF_OPTS` 等。`run.py` / `export_ir.py` / GUI / `sweep.py` 读取并允许命令行覆盖。
2. **装配**：`assemble.build_array()` 新建 `DesignFlipChip(overwrite_enabled=True)`，逐单元创建 `MeanderHanger` → 调腔（先把 `last_arm_extra` 置 0，再加回 500 µm）→ `place_by_pin` 放 `Cbit` → 按两臂中点放 `FlipUnit` → 按 `jj_outer_radius + MOAT_CLEARANCE` 放 `QubitMoat` → 以 Q 圆心为基准刚体平移 → 按 `PF_LAST_TURN_GAP` 或 `PF_FIRST_UNIT` 整体再平移 → **在全部 rebuild 之后** `mirror_component_x` 镜像 Flip 层 → 放 `PurcellFilter`（`L_bus` 显式，必要时放大 `L_ext`）→ `fit_chips`。
3. **导出**：`validate_contract` 后 `lib/export_geometry.export()` 把 qgeometry 压成 µm JSON；`export_ir.py` 再合并 PF 金属并在 QM 侧倒 A/B 圆角、布桥、生成端口（**不用** `pin_port_quad`，而用已验证的 PF 公式）、写 `fillet_targets`、simplify / buffer(0) 修环。
4. **建模**：内网机只拿 `out/build_hfss.py` + JSON。流程为建 sheet → 从地平面 subtract（负片+金属）→ 按 `unite_with` 把谐振器/Cbit 并进地面 → 再把 `bus_pf` 并进地面 → `--fillet-after-unite` → PEC → 可选衬底/空气盒/桥/求解。
5. **GUI / 扫参**：`out/panel.py` ① 页起子进程调 `run.py export`；②/③ 调 `build_hfss.py` / `check_model.py`；④ 调 `sweep.py` 只生成 JSON + bat，不自动求解。

### 分层是否干净

整体是干净的：器件层不导出、装配层不写 JSON、渲染层不依赖 QM。下面几处有泄漏或文档漂移，但不构成循环依赖：

- `assemble.py` 模块文档仍写「8 比特」「`L_bus` 按耦合段自动放大」，与实现和 `spec.py` 相反（实现已改为显式 `L_bus`）。
- `build_array` 默认参数仍是 `n_units=8`、`unit_pitch="1.6mm"`、`pf_l_bus="3000um"`；从 `run.py` 走会传入 `spec`，直接调用函数则可能 silently 用旧默认值。
- 倒角半径 `1.5`、桥距 `200.0`、建模衬底 `500.0` 等数字出现在 `export_ir.py` / `build_hfss.py`，不在 `spec.py`，违反「数字不要散落」的规则。
- `mirror_component_x` 直接改 qgeometry 表，必须发生在最后一次 `rebuild` 之后；这是有意的，但把「装配后处理」和 Metal 生命周期缠在一起。
- `out/panel.py` 的 `LOCAL` 判定要求仓库根存在 `src/qiskit_metal`。若只按本压缩包的目录关系打开，① 页会被关掉（这是给「完整 monorepo」写的，本包单独解压时会对不上）。

没有发现硬编码到审查者本机的路径写进装配/导出逻辑；AEDT 工程目录默认是用户内网机的 `D:\hch\aedt_work`，可用 `--project-dir` 覆盖。

---

## 4. 分项评估

### 4.1 正确性与隐患

**装配主路径（当前 10 比特、spec 默认）是自洽的。** 实测：Q 圆心间距误差 0、腔长与 `RES_LENGTHS` 一致、最后一颗第一转弯到支节 6000 µm、四根支节均与总线有正面积重叠、Moat 半径 176 µm、Cbit 端面修正为 0.000 µm（文档里「约 0.8 µm」的修正量在当前几何上已不出现）。`last_arm_extra` 先清零再加回，避免了 CLAUDE.md 里写的「短 500 µm」坑。

**λ/4 短接处理在电学上说得通：** 谐振器近端 `ground_short` 把缝切平，`trace_*` 的 `unite_with=ground_C_chip`（`contact_um=10`）；Cbit 与谐振器金属重叠，也被并进同一导体。这正是「近端短路的中心导体 + 末端耦合盘」应有的接法，不是把比特垫误接到地的意外（Flip 层 Q/耦合器 `unite_with` 为空）。`lib/export_geometry.py` 里「要不要并，等用户决定」的注释已过时，容易误导下一次改动。

**PF 总线在 JSON 里 `unite_with` 为空，但 `build_hfss.py` 会在建模端把 `bus_pf` 并进地面**（支节末端短接）。这条路径依赖 AEDT unite 成功；失败只打印、不失败退出（见较大问题）。

主要隐患见第 5 节：负片 36 nm 夹缝、建模衬底 500 µm vs QM/JSON 的 280 µm、`PurcellFilter` 不变换坐标、转弯倒角收缩半径后仍用原半径画弧、以及 `mirror_component_x` 不更新 pins。

未发现 `eval` 执行用户几何；`panel.render_spec` / `write_spec` 是正则替换后再 `compile` 检查。`write_spec` 的第二次写入会让 `compile` 失败（见较大问题），因而**不会**把坏文件写盘，但功能坏了。`sweep.py` / `panel.py` 的 `subprocess` 用于起本仓库脚本，不是任意命令注入。`overwrite_enabled=True` 会覆盖重名组件，当前命名规则（`u{i}_res` 等）下风险较低。

### 4.2 测试

测试意识好：有几何、布桥分组、回归（含「修一个加一个」约定）。在本环境中：

| 套件 | 结果 |
|---|---|
| `test_geometry.py`（8） | 全部 PASS |
| `test_bridge_groups.py`（4） | 全部 PASS（exact 模式 569 座，**不断言**与文档 571 一致） |
| `test_regressions.py` | 除 `test_panel_command_builder` 因本机无 tkinter 无法 import `panel.py` 外，其余 10 个均 PASS（其中 5 个是该失败点之后单独重跑的） |
| `test_gui_component.py` | 本包路径下失败（缺 monorepo `src/.../level5`） |
| `build_hfss.py --check / --dry-run` | JSON 通过（72 对象、2 端口） |

覆盖缺口与「测错东西」：

- `test_etch_no_sliver` 把 µm 坐标当成 mm，阈值 `> 0.001` 实际上是 1 nm，放行了 36 nm 夹缝（严重问题）。
- `test_replicas` 在 exact 模式只打印座数后 return，不校验 571；template 模式仍写死 `473`，与当前文档/JSON 都不符。
- `test_component_defaults_match_spec` 断言 `FILLET_TIP_UM == 1.5`，但该常量**没有**在 `PurcellFilter.make()` 里使用；真正倒角写死在 `export_ir.py`。
- 不覆盖：衬底厚度是否进入建模、`write_spec` 第二次写入、`PurcellFilter` 平移/旋转、夹缝真实 µm 阈值、镜像后的 pins、AEDT unite/fillet 日志。

### 4.3 GUI / 扫参 / 导出 / 建模路径

- **导出 IR：** 契约检查、PF 合并、端口公式、倒角目标计数（66 = 5×10+4×4）与现有 JSON 一致。`data["etches"]` 坐标是 **mm**，`data["objects"]` 是 **µm**（见较小问题）；`build_hfss.py` 用的是 `objects`，建模不受影响。
- **GUI：** ①→④ 页设计与文档后半部分一致（README 开头仍写「只有三页」）。`render_spec` 第一次写入合法；第二次会把 `COUPLING_LENGTHS` 写成非法 Python。无 tkinter 时模块级 `ScrollTable(ttk.Frame)` 直接崩溃，文字菜单进不去。`LOCAL` 依赖 monorepo 的 `src/qiskit_metal`。
- **扫参：** `sweep.py` 只生成 JSON + 内网 bat，与文档一致。辅助函数测试通过。未在本环境跑完整 stage1/2 导出（会改 `out/sweep/`，且耗时）；逻辑从代码看是「本地打包、求解手动」。
- **建模：** 离线 `--check` 通过。默认 `solution_type` 是 `DrivenModal`，加 `--solve` 才改成 Eigenmode（正式命令有 `--solve`）。`--substrate` **不读 JSON 里的 280 µm**，默认建 500 µm 硅（较大问题）。unite/倒角/衬底失败多处 `except: print` 后继续，`main()` 仍 `return 0`。脚本结束**不** `release_desktop`（可能是有意把 AEDT 留给用户看，但异常路径也没有 `finally`）。工程锁冲突时会 `remove_lock=True` 重开，有抢会话风险。空气盒在正式路径（`cfg["airbox"]`）上「只建体、不加辐射边界」；另一段带辐射边界的 `with_airbox` 分支在 `main()` 里被写死为 False，等于死代码。

### 4.4 自定义元件（level5）

总体遵循 `make()` → `add_qgeometry` / `add_pin`，几何进 poly 表，选项以单位字符串为主。没有直接写 qgeometry、没有在器件里做 Q3D、没有硬编码本机路径。JJ 是几何引线（`W_JJ=4um`），不是 Metal `junction` 表元件；若目标只是腔频/Qc，这样说得通。

问题：

- **`PurcellFilter`** 的 `make()` 不按 `pos_x`/`pos_y`/`orientation` 变换几何和 pins。对照 Metal 0.9.0 源码，`add_qgeometry` 只把几何原样登记。当前装配把 PF 固定在原点，所以现行 10 比特导出是对的；一旦改 `pos_x` 会静默画错。文件头还写「支节末端开路」，`make()` 注释则是短接到地。
- **支节宽度：** 代码金属侧传 `hw_s = w_stub/2`（20 µm 宽）。文档（组件说明和 `ARCHITECTURE.md`）写「金属侧用总线半宽 `w/2`，`w_stub` 只影响 gap」。导出倒角、JSON 里 `bus_pf` 的 y 范围 ±110 µm（= 100+10）都与**代码**一致。这是文档与代码的矛盾，不是 JSON 内部不一致。是否与历史 HFSS 参考一致，请 Find / 用户对照参考实现。
- **`MeanderHanger._fillet_polyline`：** 切线不够时算出了 `r_eff`，弧点却仍用原来的 `radius`。当前 `fillet=25um`、`pitch=50um` 正好卡在 `t == t_max`，尚未触发；再改小 pitch 或加大 fillet 就会画错弧。
- **`Cbit`：** A/B 在组件内 `neck_fillet` 倒圆，C/D 留给 `fillet_targets`，回归测过。`gap_fillet` 默认 1.5 µm（opening），倒的是 etch 的凸角，不是 C/D。
- **`FlipUnit` / `QubitMoat`：** `jj_outer_radius` 与装配 Moat 公式一致（156+20=176）。`q_shapes` 里有一行被立即覆盖的死计算。镜像在装配层做，器件本身不负责。

### 4.5 文档与可维护性

文档比多数同类项目完整（有 VARIABLES / ARCHITECTURE / CLAUDE / 症状表），对人和 AI 都友好。但**官方变量表已经和交付物对不上**：JSON 体积与对象数对，SHA256 不对；桥数写 571，文件是 569；`minimum_clearance` 单位错了三个数量级。CLAUDE.md 要求改 `spec`/level5 后重导并更新哈希，这一步没跟上。

改比特数：GUI 会重排目标频率并重算腔长；手改 `spec.UNITS` 时，`COUPLING_LENGTHS = ["200um"] * 10` 和 `RES_LENGTHS` 不会自动变长，`table()` / `export` 会在长度检查处失败或（只改 UNITS、列表更长时）静默只用前 N 项。`build_array` 的旧默认值也增加了误用风险。把 N 从 10 改掉并不难，但必须同时改四份列表，并重导两份 JSON、更新 VARIABLES。

---

## 5. 分级发现

### 严重 (critical)

#### C1. 合并负片存在约 36 nm 夹缝；测试和 VARIABLES 把单位弄错，反而报「35.945 µm 合格」

- **依据：** 对 `out/u10_nb.json` 中 `etch_C_chip` 用 Shapely 测量，`minimum_clearance = 0.035945…`。JSON `objects` 的单位是 µm（见 `lib/export_geometry.py` 的 `_rings()`，坐标乘了 1000）。因此真实间隙约为 **0.036 µm = 36 nm**。  
  `VARIABLES.md` 第 82 行写成 `35.945` µm。  
  `tests/test_regressions.py` 第 97–107 行：`assert pg.minimum_clearance > 0.001`，注释还写「1 µm，当前约 41 µm」，报错信息用了 `minimum_clearance * 1e3`——这是把 µm 再乘 1000。阈值 0.001 µm（1 nm）无法拦住 36 nm 夹缝。  
  README 写「没有零宽夹缝（`minimum_clearance > 1 µm`）」，与事实不符。
- **为什么重要：** 这个回归本身就是为了防止「约 0.58 µm 细线」破坏 AEDT 布尔/网格。现在夹缝比当年担心的还窄两个数量级，测试却是绿的。36 nm 退化边很容易变成 `cant_blend_vertex`、网格爆炸或不可重复的布尔结果。
- **建议修法：** 按 µm 断言，例如 `minimum_clearance > 1.0`（1 µm）；在图上定位这处窄缝并改几何或导出端修复；更正 `VARIABLES.md` / README；重新导出后再测。

### 较大 (major)

#### M1. 正式建模命令的衬底厚度是 500 µm，与 QM / JSON / 解析公式的 280 µm 不一致

- **依据：** `DesignFlipChip` 默认 `C_chip.size_z = "-280um"`（Metal 0.9.0 源码）。导出 JSON：`chips.C_chip.substrate.dz_um = 280`，`Q_chip` 同为 280，`z_um = 14`。`lib/design_resonator.py` 的 `H_UM = 280.0`，λ/4 腔长按此计算。  
  但 `out/build_hfss.py` 第 1686 行附近：`t_base = cfg.get("substrate_t", 500.0)`，空气盒同样用这个 500，**没有读 JSON 的 `dz_um`**。正式命令带 `--substrate`。
- **为什么重要：** CPW 有效介电常数随衬底厚度变。用 500 µm 去仿真、再用 280 µm 公式估 ΔL，系统偏差会进每一轮调腔。这也违反「参数只来自 spec / 导出物」。
- **建议修法：** 建模端默认用 JSON 的 `substrate.dz_um`（280）；若晶圆其实是 500 µm，则应同步改 `spec`、Design 芯片厚度和 `H_UM`，并重算 `RES_LENGTHS`。请在「请 Find 补查」中确认设计意图。

#### M2. GUI「写入 spec.py」第二次会因 `COUPLING_LENGTHS` 替换正则过窄而 SyntaxError

- **依据：** `out/panel.py` 第 457–459 行，`RES_LENGTHS` / `TARGET_FREQS` 用了多行正则，`COUPLING_LENGTHS` 却是 `r"(?m)^COUPLING_LENGTHS = .*$"`（只替一行）。当前 `spec.py` 是单行 `["200um"] * 10`，第一次写入会变成多行列表（`compile` 通过）；第二次再写，只替换 `COUPLING_LENGTHS = [` 那一行，旧列表残余留在下面。本审查用同一函数连续渲染两次，第二次 `compile` 失败：`unexpected indent`。`write_spec` 在写盘前 `compile`，因此**不会破坏已写入的文件**，但按钮会失败。`test_panel_command_builder` 只渲染一次，测不到。
- **为什么重要：** 「写入 spec.py」是把界面调参固化成唯一参数源的步骤；第一次成功、第二次失败，很难排查。
- **建议修法：** 与 `RES_LENGTHS` 使用相同的 `(?ms)^COUPLING_LENGTHS = \[.*?\n[ \t]*\]` 正则；加「渲染两次仍可 compile」的回归。

#### M3. `VARIABLES.md` / README 与交付 JSON 不一致（哈希、桥数）

- **依据：**  
  | 项 | VARIABLES.md | 实际文件 |  
  |---|---|---|  
  | `u10_nb.json` 大小 | 6,397,798 | 6,397,798（相同） |  
  | SHA256 | `45EDEF38…F43688` | `A817B18B…E3826CA` |  
  | `u10_nb_bridges.json` 大小 | 6,566,561 | 6,566,610 |  
  | SHA256 | `DDC26AA9…E5AD4F` | `875D9EA0…AEDAA9` |  
  | 桥数 | 571 | **569**（`test_bridge_groups` 亦打印 569；57 个 seed group 与 README 一致） |  
  `build_hfss.py` / `check_model.py` 的哈希与 VARIABLES 一致。
- **为什么重要：** 该表被当作「当前规格」和验收基准。哈希和桥数对不上，就无法判断交付 JSON 是否就是文档所描述的那一份。
- **建议修法：** 以当前导出为准更新 VARIABLES/README，或重新导出并写回哈希；`test_replicas` 在 exact 模式应断言座数，不要写死过期的 473。

#### M4. 无 tkinter 时 `panel.py` 在 import 阶段崩溃，文档承诺的文字菜单进不去

- **依据：** 第 45–52 行捕获了 tkinter 导入失败并设 `HAVE_TK=False`，但第 509 行 `class ScrollTable(ttk.Frame):` 仍在模块顶层执行。本机 `import tkinter` 失败时，`--menu` / `--selftest` / `test_panel_command_builder` 都在 import 时报 `AttributeError`。`main()` 里「没有 tkinter 则 text_menu()」根本走不到。
- **为什么重要：** README / CLAUDE 明确说无 tkinter 自动退化成文字菜单，内网/无显示器环境会直接不可用。
- **建议修法：** 把依赖 ttk/tk 的类放到 `if HAVE_TK:` 内，或延迟到 GUI 启动再定义；给 `--selftest` 一条不依赖 Tk 的路径。

#### M5. 建模脚本在 unite / 倒角 / 衬底失败后仍返回成功

- **依据：** `build_hfss.py` 约 1562–1625、1642–1643、1696–1697、1811–1814 行：`modeler.unite`、`fillet_after_unite`、建硅盒、建 Eigenmode setup 失败时多是 `print` 后继续。`main()` 在 `build()` 之后无条件 `return 0`。PF 短路（`ground_* + bus_pf`）正走这条 unite。
- **为什么重要：** 内网批处理或「导出并建模」看到退出码 0，会以为支节已接地、倒角已做完。日志里的 `FAILED` 很容易被刷掉。
- **建议修法：** 关键 unite / 倒角 / setup 失败累计后以非 0 退出；GUI 根据退出码标红。

#### M6. `PurcellFilter` 忽略 `pos_x` / `pos_y` / `orientation`

- **依据：** `level5/purcell_filter.py` 的 `make()` 在局部坐标直接 `add_qgeometry` / `add_pin`，没有 `draw.rotate` / `draw.translate`。Metal 0.9.0 的 `QComponent.add_qgeometry`（`qlibrary/core/base.py` 约 1177 行）不会自动套用位置选项。当前 `assemble.py` 把 PF 固定在原点，现行导出碰巧正确。
- **为什么重要：** 作为 QComponent，这违反「选项即位姿」的约定；以后只要把 PF 挪开或旋转，几何和端口公式（`export_ir.py` 按 options 的 `L_bus`/`L_ext` 在原点两侧算）会一起错，而且没有报错。
- **建议修法：** 与其他 level5 器件一样，在 `make()` 末尾变换几何和 pins；并加「非零 pos 时包围盒跟着移动」的测试。

### 较小 (minor)

#### N1. `_fillet_polyline` 在收缩半径后仍用原 `radius` 采样圆弧

`level5/hanger_resonator.py` 第 62–85 行：`t` 被钳到 `t_max` 后计算了 `r_eff` 和圆心，但 `center + radius * (cos, sin)` 仍用原半径。本审查用短边（边长 20、半径 25）复现：弧中点到圆心距离是 25 而不是 `r_eff=10`。当前 `fillet=25um`、`pitch=50um` 时 `t == t_max`，尚未触发。建议改成 `r_eff`，并加钳位用例。

#### N2. `export_ir.py` 的 `data["etches"]` 单位是 mm，与 `objects` 的 µm 不一致

第 312–323 行把 qgeometry 坐标（mm）直接 `round` 进 JSON；同文件对象已是 µm。样例：`cut_u0_res` 首点 `[-11.3889, -0.005]`。建模不用该字段，但若有人拿 `etches` 做检查或二次建模，会错 1000 倍。应乘 1000，或明确标注并在契约测试里锁单位。

#### N3. `assemble.py` / `run.py` 文档和函数默认值仍停留在 8 比特 / 自动拉长 `L_bus`

模块头第 2、10 行；`build_array` 第 96–107 行默认 `n_units=8`、`unit_pitch="1.6mm"`、`pf_l_bus="3000um"`。实现已是显式 30 mm 总线、10 比特。直接调用 `build_array()` 会得到错误阵列。

#### N4. 文档多处过时或内部矛盾

- README 第 24 行「窗口只有三页」，下面列出 ①–④ 四页。  
- `PurcellFilter` 文件头「支节末端开路」，`make()` 为短接。  
- `ARCHITECTURE.md` / 组件说明写支节金属用 `w/2`，代码与 JSON 用 `w_stub`。  
- `MeanderHanger` 文档写默认半波开路，实际 `ground_short=True` 把近端短接成 λ/4；并仍提到已不存在的 `build_level5.py`。  
- `lib/export_geometry.py` 文档写端口由 `pin_port_quad` 生成，实际由 `export_ir.py` 的 PF 公式生成。  
- `ARCHITECTURE.md` 第 7 节行号（如 `build_hfss.py:1705`）已漂移。  
- CLAUDE / ARCHITECTURE 里的 `D:\quibte_aotu\...`（拼写即为 quibte）是用户历史路径，不是本包结构。

#### N5. `COUPLING_LENGTHS` / `TARGET_QC` 写成 `* 10` 而不是 `* UNITS`；手改比特数易漏

`spec.py` 第 22、34 行。GUI 会重写这些块；纯文本改 `UNITS` 不会自动对齐。`export_ir` 有长度检查（退出码 2），`table()` 在列表更短时会 `IndexError`。

#### N6. `mirror_component_x` 只改 qgeometry，不改 pins；之后再 `rebuild` 会丢镜像

`lib/resonator_tools.py` 第 18–46 行。导出走的是已经镜像的多边形，现行 JSON 不受影响。若后续用 `pin_jj` 等做连接，或有人对 FlipUnit 再 `rebuild()`，几何会回到未镜像状态。更稳的做法是用 `orientation` 表达镜像，或镜像后同步 pins，并禁止之后 rebuild。

#### N7. 其它测试/默认值问题

- `FILLET_TIP_UM` 未被 `make()` 使用，倒角半径写死 `1.5`。  
- `test_gui_component.py` 绑定 monorepo 路径，本包跑不了。  
- `build_hfss._default_json()` 找不到文件时回退到 `u8_nb.json`；`out/` 里确实还留着一份旧的 `u8_nb.json`。  
- `--fillet-after-unite` 的 help 写「1 µm」，默认 `--fillet-um` 是 1.5。  
- `export_ir` / `run` 的 `--bridges` 是 `store_true` 且 `default=spec.BRIDGES`：一旦 spec 改成 `True`，命令行无法关掉。  
- 顶片地面宽度把桥距写死为 `200.0`（`export_ir.py` 第 331 行），与 `lib/bridges.PITCH` 重复。  
- `overwrite_enabled=True` 无碰撞警告。

#### N8. AEDT 会话卫生

`connect()` 成功后，`main()` 无 `try/finally`，也不调用 `release_desktop`。正常交互「建完留给用户看」可以理解；崩溃或批处理反复跑时可能留下锁/许可占用。工程已锁定时 `remove_lock=True` 会抢别人的会话。

#### N9. `panel.LOCAL` 要求仓库根下有 `src/qiskit_metal`

只解压本包（`projects/qsim8` + 顶层 `level5`）时，即使有 `run.py`，① 页也会被禁用。应在文档中写清「必须放在 qiskit-metal-main 里」，或让 LOCAL 也能接受独立的 level5 安装。

### 建议 (nit)

- `flip_q.py` 的 `q_shapes` 里第一行 `r_tab = ... - 0.010 + 0.010` 立即被下一行覆盖，可删。  
- `export_geometry.py` 第 428–429 行 `if False else None` 是死代码。  
- `run.py` / `export_ir.py` 用法示例仍写 `--units 8`。  
- Cbit 的 `fillet` 选项与 `neck_fillet` 并存，注释略混。  
- `QubitMoat` 默认半径公式写了一长串再「−20+20」，不如直接写 `jj 156 + clearance 20`。  
- 调腔二分在日志里会先打出 40 mm 之类的中间值，易误读；可只在收敛后打印。  
- `build()` 里两套空气盒逻辑并存，死分支可删，以免以后改错。  
- `notes/DOCS.md` 的源码行号以 2026-11-19 为准，已可能过期；应继续以函数名为准。

---

## 6. 严重性计数

| 级别 | 数量 |
|---|---|
| 严重 (critical) | 1 |
| 较大 (major) | 6 |
| 较小 (minor) | 9 |
| 建议 (nit) | 8 |

阻塞交付的是 **C1**，以及与仿真可信度直接相关的 **M1、M3、M5**。M2、M4、M6 应在下一轮一并修，以免工具链在「写入参数 / 无界面环境 / 移动 PF」时踩坑。

---

## 7. 请 Find 补查

1. **支节金属宽度：** 参考实现 `purcell_hfss.py` / `Pi_all` 在金属侧用的是总线半宽 `w/2` 还是 `w_stub/2`？本仓库代码与导出几何是 `w_stub`（20 µm），`ARCHITECTURE.md` 和组件文档写的是 `w/2`（10 µm）。请对照参考源码或 AEDT 模型给出权威值。文件：`level5/purcell_filter.py` 约 206–214 行；`ARCHITECTURE.md` 「各器件要点」第 52 行。
2. **衬底厚度：** 用户晶圆 / 既有 HFSS 模型是 280 µm 还是 500 µm？`build_hfss.py` 默认 500，QM 芯片与 JSON、`design_resonator.H_UM` 是 280。请确认哪边是设计意图。
3. **Eigenmode 空气盒：** 正式路径建真空盒但不赋辐射边界。HFSS 对外表面默认 PEC，等于封闭金属腔。这是否就是他们想要的本征模边界？`out/build_hfss.py` 约 1715–1732 行。
4. **是否需要集总 JJ：** 本工程 Eigenmode 模式数默认 = 比特数，但 Flip 层只有几何引线、JSON/建模路径未见 lumped inductance。若扫描目标只是腔频和 Qc，可能不必；若要跨导/比特频率，需要在 JJ 处加电感。请按他们既有仿真流程确认。
5. **PyAEDT 会话释放：** `Hfss(...)` 建完后不 `release_desktop()`、异常也无 `finally`，在 2024.2 gRPC 下推荐的收尾方式是什么（留下 GUI vs 释放许可）？本项不影响几何审查，但与 M5/N8 相关。

其余 Metal API（`add_qgeometry` 不自动变换、`DesignFlipChip` 芯片名与默认 280 µm、`self.p` 语义）已在 `/workspace/qiskit-metal` 0.9.0 源码中核对，无需再查。

---

## 8. 测试运行记录

环境：临时 venv（scratch，含 shapely/geopandas 等）；临时 Metal 0.9.0 源码副本 + 本包 `level5` 覆盖；未改用户树、未改 `/workspace/qiskit-metal`。工作目录：`/workspace/qsim8-review`。

```text
export QISKIT_METAL_HEADLESS=1 MPLBACKEND=Agg PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH=<scratch>/qm-src:/workspace/qsim8-review
```

| 命令 | 退出码 | 结果 |
|---|---:|---|
| `python projects/qsim8/tests/test_geometry.py` | 0 | 8/8 PASS（pitch、耦合段在总线内、单元不重叠、腔长、PF 间距、支节相连、Moat、已有 JSON 计数） |
| `python projects/qsim8/tests/test_bridge_groups.py` | 0 | 4/4 PASS；exact 模式打印 **569** 座、57 个 seed group、0 个单座 |
| `python projects/qsim8/tests/test_regressions.py` | 1 | 在 `test_panel_command_builder` 处因本机无 tkinter、`panel.py` import 失败；此前 5 项已 OK |
| 单独重跑 `test_sweep_helpers`、`test_build_initial_mesh_direct_write`、`test_spec_even_target_freqs`、`test_array_anchor_unit`、`test_ports_are_50ohm` | 0 | 全部 PASS（含 3 比特锚点：u0→4000 µm） |
| `python projects/qsim8/tests/test_gui_component.py` | 1 | 断言失败：`/workspace/qsim8-review/src/qiskit_metal/qlibrary/level5` 不存在 |
| `python projects/qsim8/out/build_hfss.py --json .../u10_nb.json --check` | 0 | `JSON ok: 72 objects, 2 ports` |
| 同上 `--dry-run` | 0 | 计划打印正常；`trace_*`/`pad_*_cbit` 标记 unite 到 `ground_C_chip` |
| 带桥 JSON `--check` | 0 | 同样 72 对象、2 端口 |

补充测量（非项目测试，只读脚本）：

- `etch_C_chip.minimum_clearance ≈ 0.035945`（µm）→ 见 C1。  
- `render_spec` 连续两次：第一次 compile OK，第二次 SyntaxError → 见 M2。  
- `_fillet_polyline` 在钳位情形下弧半径不收缩 → 见 N1。

未跑：真实 AEDT 建模 / `--solve`、完整 `sweep stage1/2`、有 tkinter 的 GUI `--selftest`、`test_gui_component` 的图标与参数窗（缺 monorepo 与 PySide6）。

---

*本审查只读。用户代码路径 `/workspace/qsim8-review/projects/qsim8/` 与 `/workspace/qsim8-review/level5/` 未被修改。临时文件仅在 `/workspace/qsim8-review/ex-review-scratch/`。*
