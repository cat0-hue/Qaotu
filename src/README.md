# Qaotu —— 量子比特阵列（当前 10 比特）

单排、共享一条 Purcell filter 总线的芯片。所有参数在 [spec.py](spec.py)；
器件在 [qlibrary/](qlibrary/)。

网表是唯一交付路径：`spec → assemble → export_netlist → u10_netlist.json →
build_hfss.py --netlist → AEDT`。旧路径（绝对坐标 JSON、`export_geometry`、
`arcfit`）已退役；旧交付 JSON 只作历史参照，归档在 `archive/old-path/`。

## 每单元参数（优化时直接改这两列）

| 参数 | 变量 | 说明 |
|---|---|---|
| **腔长** | `spec.RES_LENGTHS[i]` | 最终中心线总长（含末段 500 µm），逐单元独立 |
| **耦合段长度** | `spec.COUPLING_LENGTHS[i]` | 与总线平行的耦合段长度，逐单元独立 |

`TARGET_FREQS` / `TARGET_QC` 只是记录用的目标，**不参与几何**。
`cli/run.py define` 会由当前腔长按 λ/4 反算出等效频率，和目标频率并排显示，
方便判断“改腔长是否在接近目标频率”。

## 不想敲命令：双击「建模助手」

| 你在哪台机器 | 双击 |
|---|---|
| 有完整仓库（本机，装好 QM） | `projects\Qaotu\src\建模助手.bat` |
| 内网机（只拷了 `out/`） | `out\建模助手.bat` |

窗口有四页。① 参数与导出、② AEDT 建模、③ 模型检查、④ 扫参。
① 页填仿真 f 后按 `ΔL(µm) = (f_sim − f_target)/k × 1000` 算新腔长，
k 默认 1.64 GHz/mm；「采用新腔长并建模」会导出网表并同步到 AEDT。
② 页选 `*_netlist.json` 建模，默认命令就是下面的正式命令。
④ 页生成扫参包，只写网表 + 内网批处理，不自动求解。
命令行等价：`python -m Qaotu.src.cli.run gui`。

## 目录

```text
src/
├─ __main__.py               python -m Qaotu.src ...
├─ spec.py                   唯一参数源（比特数 / 间距 / 频率 / 耦合 / PF）
├─ designs/
│  └─ assemble.py            QM 装配（MeanderHanger + Cbit + FlipUnit + Moat + PF）
├─ exporters/
│  ├─ export_ir.py           导出入口：CLI + export_*_netlist hook
│  └─ netlist.py             干净网表（唯一交付格式）
├─ toolbox_metal/
│  ├─ bridges.py / clearance.py / hygiene.py
│  ├─ design_resonator.py / place_by_pin.py
│  └─ qm_tables.py / resonator_tools.py
├─ toolbox_python/
│  ├─ constants.py
│  └─ console.py             控制台编码兜底
├─ cli/
│  ├─ run.py                 define / assemble / export / build / check / gui
│  ├─ sweep.py
│  └─ sweep_compare.py
├─ tests/
├─ out/                      ★ 交付包：建模脚本 + 网表 + 日志
│  ├─ build_hfss.py
│  ├─ check_model.py
│  ├─ panel.py
│  ├─ 建模助手.bat
│  └─ u10_netlist.json
└─ 建模助手.bat              双击打开图形界面（完整仓库）
```

> `out/` 里脚本是静态的、网表/日志是生成的。清理产物时只删 `*.json` / `*.log`，
> 不要整目录删。`archive/old-path/` 是冻结的旧路径参照，不要手改。

## 命令行运行（在 qiskit-metal-main 根目录）

```bat
set PYTHONPATH=projects;.
.venv\Scripts\python.exe -m Qaotu.src.cli.run define
.venv\Scripts\python.exe -m Qaotu.src.cli.run assemble
.venv\Scripts\python.exe -m Qaotu.src.cli.run export
```

默认值全部来自 `spec.py`，不要再传 `--units`，否则会覆盖 spec。
`export` 写出 `out/u10_netlist.json`；`--out` 可改路径。临时试一组腔长/耦合长度：

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --lengths ^
    4.247899mm,4.221098mm,4.194633mm,4.168499mm,4.142687mm,4.117194mm,4.092012mm,4.067137mm,4.042562mm,4.018282mm
.venv\Scripts\python.exe -m Qaotu.src.cli.run export ^
    --coupling-lengths 200um,210um,220um,230um,240um,250um,260um,270um,280um,290um
```

阵列定位基准改成任意一颗比特（`L_bus` 不变，另一端间距由几何得到）：

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --anchor-unit 0 --anchor-gap 4000um
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --no-anchor
```

网表总是声明空气桥；渲染端再用 `--bridges` 决定是否建。当前 10 单元
（spec 默认：pitch 1.6√2、`L_bus=30000`、offset 4000）：**571 座**（exact）。

`spec.BRIDGE_MODE` 决定谐振器怎么布：

| 模式 | 网表种子 | 建模 | 误差 |
|---|---|---|---|
| `exact`（默认） | 每单元自己的桥位（当前 571 座） | 57 个 seed group | **0** |
| `template` | u0 模板 + 复制 | 1 次 `DuplicateAlongLine` | 有纵向复制误差，以落点检查为准 |

> 桥数量随 `UNITS` / `PITCH` / `L_bus` / 支节数变化；以 `export` 日志里的
> `[bridge] 共 N 座` 为准，不要抄旧快照。

内网机（只拷 `out/` 过去）：双击 `out\建模助手.bat` 最省事；等价命令是：

```bat
cd out
python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch ^
       --substrate --airbox --ports --port-termination lumped_rlc --solve
python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch --bridges ^
       --substrate --airbox --ports --port-termination lumped_rlc --solve
python check_model.py
```

> Eigenmode 求解**要加** `--ports`：端口 sheet 保留，但不设激励，改赋
> 50 Ω 集总 RLC（`--port-termination lumped_rlc`，默认）。
> `--json` 旧入口已停用；`--arc` / `--fillet-after-unite` / `--fillet-um`
> 仍被接受但不再使用，`--no-fillet` 可关闭倒角。

## 关键约定

- **阵列间距 = Q 盘圆心距离**。`designs/assemble.py` 在每个单元放好后把
  `res/cbit/unit/moat` 作为刚体整体平移，使 `FlipUnit.pos_x` 落在
  `(i − (N−1)/2) × pitch`；残差断言 < 1 nm。
- **单比特保持原布局**（`--units 1` 时耦合段中心仍对准 x=0）。
- **PF 位置**：`PF_L_BUS` 显式决定上排支节接点间距，PF 固定在 `x=0`。
  阵列平移默认满足 `PF_LAST_TURN_GAP`；也可设 `PF_FIRST_UNIT` +
  `PF_FIRST_TURN_GAP`，`L_bus` 不变，另一端间距由几何得到，日志里的
  `[pf] 两端` 会打印实际值。`L_ext` 不够时自动放大到
  `PF_STUB_OFFSET + PF_BUS_EXT_MARGIN`。
- **倒角**：网表 `splice.fillet` 以特征类声明（`5×N + 6×n`，含 PF A/B 8 个），
  渲染端在 unite 之后按半径 1.5 µm 倒。PF A/B、Cbit A/B 在源几何里已倒圆。
- **端口**：PF 的 p1/p2 引脚线跨的是缝、不是导体宽度，因此按已验证的
  PF 几何公式生成。
- **不预合并、不预倒角**：导出端只序列化；合并与倒角都在渲染端。

## 文档索引

- [CLAUDE.md](CLAUDE.md)：Qaotu 子项目的 agent 入口（读取顺序、命令、规则、常见故障）。
- [ARCHITECTURE.md](ARCHITECTURE.md)：器件 / 装配 / 导出 / 渲染四层的职责、顺序和关键约束。
- [VARIABLES.md](VARIABLES.md)：当前工程变量表（阵列 / 每单元腔长 / PF / 谐振器 / 倒角 / 网表哈希）。
- [../docs/netlist-path/README.md](../docs/netlist-path/README.md)：网表路径的完整说明、合同、字段与联机命令。

## 验证

```bat
rem 本机 venv 没装 pytest，直接跑脚本
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_netlist_contract.py
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_export_no_modeling.py
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_render_plan.py
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_patches_replaced.py
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_source_butt_join.py
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_geometry.py
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_bridge_groups.py
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_regressions.py
.venv\Scripts\python.exe projects/Qaotu/src/out/build_hfss.py --netlist src/out/u10_netlist.json --check
.venv\Scripts\python.exe projects/Qaotu/src/out/build_hfss.py --netlist src/out/u10_netlist.json --dry-run --ports --bridges
```

> **约定**：每修一个具体问题，在 `tests/test_regressions.py` 里加一个
> `test_<症状>` 用例，断言当时的判据，不要只把结论留在聊天记录里。

判据（10 比特、4 支节、spec 默认）：示例 41、构造片 **140**、unite **25**、
倒角目标 **74**、端口 2、桥 **571**。以 `--dry-run` 输出为准。
