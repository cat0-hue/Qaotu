# qsim8 —— 量子比特阵列（当前 10 比特）

单排、共享一条 Purcell filter 总线的芯片。所有参数在 [spec.py](spec.py)；
器件在 `src/qlibrary/`。

## 每单元参数（优化时直接改这两列）

| 参数 | 变量 | 说明 |
|---|---|---|
| **腔长** | `spec.RES_LENGTHS[i]` | 最终中心线总长（含末段 500 µm），逐单元独立 |
| **耦合段长度** | `spec.COUPLING_LENGTHS[i]` | 与总线平行的耦合段长度，逐单元独立 |

`TARGET_FREQS` / `TARGET_QC` 只是记录用的目标，**不参与几何**。
`cli/run.py define` 会由当前腔长按 λ/4 反算出等效频率，和目标频率并排显示，
方便判断"改腔长是否在接近目标频率"。

## 不想敲命令：双击「建模助手」

| 你在哪台机器 | 双击 |
|---|---|
| 有完整仓库（本机，装好 QM） | `projects\Qaotu\src\建模助手.bat` |
| 内网机（只拷了 `out/`） | `out\建模助手.bat` |

窗口有四页：

- **① 参数与导出** —— 表格列：当前腔长 / 仿真 f / 目标 f / ΔL / 新腔长 /
  耦合长度。填仿真 f 后按
  `ΔL(µm) = (f_sim − f_target)/k × 1000` 自动算新腔长；k 默认 1.64 GHz/mm，
  表头上方可改。点「采用新腔长并建模」会把新腔长设为当前设计并导出/建模。
  改比特数会自动按 7.0–7.4 GHz 均分目标频率并初始化腔长。勾「自定义基准比特」
  后可选第几颗、填它到最近枝节的距离。选「空气桥 无桥/带桥」后点
  「采用新腔长并建模」就是改完直接同步到 AEDT；只想生成文件则点
  「只导出新腔长 JSON」。默认勾选「导出时选择文件名」，会弹保存对话框，可覆盖
  已有 JSON 或输入新文件名；不想每次选就取消勾选。点「写入 spec.py」才会永久
  写回唯一参数源；不点就只影响这一次导出（界面把上次的值记在
  `out/panel_state.json`，删掉它就回到 `spec.py` 的值）。
- **② AEDT 建模** —— 选 JSON，选项默认就是下面那条正式建模命令；点「开始建模」。
  默认勾选「建模前弹出文件选择」，点「开始建模 / 只校验 JSON / dry-run」都会先
  打开文件对话框让你自己选 JSON；不想每次选就取消勾选。「导出并建模」直接用
  刚导出的文件，不再问一次。另有「选择文件…」可随时手动选。
- **③ 模型检查** —— 检查 pyaedt API（不用 AEDT）或清点当前 AEDT 模型。
- **④ 扫参** —— 第一阶段：结果表行=单元、列=每个耦合长度，每格填 Qc，
  最后一列选每颗的耦合长度 S_i。第二阶段：每颗在自己的 S_i 下，围绕**自己的
  基准腔长 ±span** 扫描（表头是偏移，生成的 JSON/CSV 用绝对长度），填 f 并选
  L_i；表可按 Qc 门槛 / 频率自动选，也可从 `results_stage1/2.csv` 导入。
  ① 页的「采用新腔长」是主迭代；④ 第二阶段是验证/微调。扫参包写到
  `out/sweep/`，只生成 JSON + 内网批处理，不自动求解。命令行等价：
  `python -m Qaotu.src.cli.sweep stage1|stage2|final ...`。

窗口底部实时显示日志；「当前命令」栏随时给出等价的手写命令，想复制到别处也行。
没有 tkinter 的机器会自动退化成文字菜单，也可以显式
`python projects/Qaotu/src/out/panel.py --menu`。命令行入口同样保留：
`python -m Qaotu.src.cli.run gui`。

## 目录

```text
src/
├─ __main__.py               python -m Qaotu.src ...
├─ spec.py                   唯一参数源（比特数 / 间距 / 频率 / 耦合 / PF）
├─ designs/
│  └─ assemble.py            QM 装配（MeanderHanger + Cbit + FlipUnit + Moat + PF）
├─ exporters/
│  ├─ netlist.py             新路径：干净网表
│  ├─ export_ir.py           旧路径入口（过渡期保留）
│  └─ export_geometry.py     旧路径几何导出（过渡期保留）
├─ toolbox_metal/
│  ├─ arcfit.py / bridges.py / clearance.py / hygiene.py
│  ├─ design_resonator.py / place_by_pin.py
│  └─ qm_tables.py / resonator_tools.py
├─ toolbox_python/
│  └─ constants.py
├─ analyses/
│  ├─ bridge_stats.py
│  └─ variables_figure.py
├─ cli/
│  ├─ run.py                 define / assemble / export / build / check / gui
│  ├─ sweep.py
│  └─ sweep_compare.py
├─ _gui/
│  └─ panel.py               包内别名；独立源码在 out/panel.py
├─ tests/
├─ docs/                     预留；目前文档在本目录根
├─ out/                      ★ 交付包：建模脚本 + JSON + 日志
│  ├─ build_hfss.py
│  ├─ check_model.py
│  ├─ panel.py
│  ├─ 建模助手.bat
│  └─ u10_netlist.json
└─ 建模助手.bat              双击打开图形界面（完整仓库）
```

> `out/` 里脚本是静态的、JSON/日志是生成的。清理产物时只删 `*.json` / `*.log`，
> 不要整目录删。

## 命令行运行（在 qiskit-metal-main 根目录）

```bat
set PYTHONPATH=projects;.
.venv\Scripts\python.exe -m Qaotu.src.cli.run define
.venv\Scripts\python.exe -m Qaotu.src.cli.run assemble
.venv\Scripts\python.exe -m Qaotu.src.cli.run export
```

默认值全部来自 `spec.py`，不要再传 `--units`，否则会覆盖 spec。
要临时试一组腔长/耦合长度（个数必须等于 `UNITS`）：

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --lengths ^
    4.247899mm,4.221098mm,4.194633mm,4.168499mm,4.142687mm,4.117194mm,4.092012mm,4.067137mm,4.042562mm,4.018282mm
.venv\Scripts\python.exe -m Qaotu.src.cli.run export ^
    --coupling-lengths 200um,210um,220um,230um,240um,250um,260um,270um,280um,290um
```

把阵列定位基准改成任意一颗比特（`L_bus` 不变，另一端间距由几何得到）：

```bat
rem 以 u0 为基准：u0 第一转弯到最近支节 = 4000 µm
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --anchor-unit 0 --anchor-gap 4000um
rem 关闭 spec 里的基准设置，回到“最后一颗 + PF_LAST_TURN_GAP”
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --no-anchor
```

带空气桥的版本（默认无桥；加 `--bridges` 才生成，输出自动叫 `u10_nb_bridges.json`）：

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --bridges
```

当前 10 单元（spec 默认：pitch 1.6√2、`L_bus=30000`、offset 4000）：**571 座**（exact）。

`spec.BRIDGE_MODE` 决定谐振器怎么布：

| 模式 | JSON | 建模 | 误差 |
|---|---|---|---|
| `exact`（默认） | 每单元自己的桥位（当前 571 座） | 57 个 seed group | **0** |
| `template` | u0 模板 + `replicate={dx:pitch, clones:9}` | 1 次 `DuplicateAlongLine` | 有纵向复制误差，以落点检查为准 |

> 桥数量随 `UNITS` / `PITCH` / `L_bus` / 支节数变化；以 `export` 日志里的
> `[bridge] 共 N 座` 为准，不要抄旧快照。

```bat
rem exact（默认）
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --bridges
rem template（快，但有纵向偏移）
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --bridges --bridge-mode template
```

内网机（只拷 `out/` 过去）：双击 `out\建模助手.bat` 最省事；等价命令是：

```bat
cd out
rem 无桥
python build_hfss.py --json u10_nb.json --fresh --arc --fillet-after-unite ^
       --fillet-um 1.5 --keep-etch --substrate --airbox --solve
rem 带桥
python build_hfss.py --json u10_nb_bridges.json --fresh --arc --fillet-after-unite ^
       --fillet-um 1.5 --keep-etch --bridges --substrate --airbox --solve
python check_model.py
```

> Eigenmode 求解**要加** `--ports`：端口 sheet 保留，但不设激励，改赋
> 50 Ω 集总 RLC（`--port-termination lumped_rlc`，默认）。`spec.BRIDGES`
> 可以设默认是否布桥。
>
> **颜色**默认开启（`--no-color` 关闭）：地平面深蓝/中蓝、PF 总线蓝、
> 谐振器红、Cbit 橙、Q 绿、耦合器紫/洋红、桥金、负片洋红；不再使用灰色。
> 基底透明度 0.25/0.30，空气盒 0.55，负片 0.20。

## 关键约定

- **阵列间距 = Q 盘圆心距离**。`designs/assemble.py` 在每个单元放好后把
  `res/cbit/unit/moat` 作为刚体整体平移，使 `FlipUnit.pos_x` 落在
  `(i − (N−1)/2) × pitch`；残差断言 < 1 nm。
- **单比特保持原布局**（`--units 1` 时耦合段中心仍对准 x=0），
  以免改动已验证的单比特设计。
- **PF 位置**：`PF_L_BUS` 显式决定上排支节接点间距，PF 固定在 `x=0`。
  阵列平移默认满足 `PF_LAST_TURN_GAP`（最后一颗第一转弯到最近支节），
  左端距离自然确定。也可以设 `PF_FIRST_UNIT` + `PF_FIRST_TURN_GAP`，
  改成任意一颗比特为基准：`L_bus` 不变，另一端间距由几何得到，
  `export` / `assemble` 日志里的 `[pf] 两端` 会打印实际值。
  `L_ext` 不够时自动放大到 `PF_STUB_OFFSET + PF_BUS_EXT_MARGIN`。
- **倒角**：地面 `fillet_targets` 共 `5×N + 4×n` 个（短接端 2N、Cbit C/D 2N、
  23° 线-弧尖角 1N、支节末端 2n、支节基部 2n）；PF 的 A/B 两个金属角在
  QM 几何里直接倒圆 1.5 µm。Cbit 的 A/B 也由组件 `neck_fillet=1.5um` 倒圆，
  C/D 和 23° 尖角都写进 `fillet_targets` 由建模端倒。23° 的一侧是
  第一转弯缝隙外沿的 R35 圆弧，但交点本身仍有约 31° 尖角。倒角规范见
  `../../.claude/skills/fillet/SKILL.md`。
- **PF 金属合并**：总线 + 4 根支节在 QM 侧 `unary_union` 成一个 `bus_pf`，
  避免 HFSS 对共面重叠 sheet 做 unite。
- **端口**：PF 的 p1/p2 引脚线跨的是缝、不是导体宽度，不符合
  `pin_port_quad` 的标准约定，因此导出端按已验证的 PF 几何公式生成。

## 文档索引

- [CLAUDE.md](CLAUDE.md)：qsim8 子项目的 agent 入口（读取顺序、命令、规则、常见故障）。
- [ARCHITECTURE.md](ARCHITECTURE.md)：器件 / 装配 / 导出 / 渲染四层的职责、顺序和关键约束。
- [VARIABLES.md](VARIABLES.md)：当前工程变量表（阵列 / 每单元腔长 / PF / 谐振器 / 倒角 / JSON 哈希）。
- [notes/DOCS.md](notes/DOCS.md)：排查时"症状 → 先查哪里"、本地源码行号、PyAEDT/AEDT 官方链接、技能入口。
- [notes/BRIDGE_SPACING.md](notes/BRIDGE_SPACING.md)：布桥间距方案 A（`ceil(L/D)`，一个规格）与 B（minimax）的对比和推荐。

## 分析

- `analyses/bridge_stats.py`：桥数量的参数化统计（N / pitch / cl / 桥距 / 支节数 / 支节长度）
- `analyses/bridge_counts.md`：对应的分析报告（基线分布、偏差、结论）

```bat
.venv\Scripts\python.exe projects/Qaotu/src/analyses/bridge_stats.py
```

## 验证

```bat
rem 本机 venv 没装 pytest，直接跑脚本
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_geometry.py
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_bridge_groups.py
.venv\Scripts\python.exe projects/Qaotu/src/tests/test_regressions.py
.venv\Scripts\python.exe projects/Qaotu/src/out/build_hfss.py --check
.venv\Scripts\python.exe projects/Qaotu/src/out/build_hfss.py --dry-run
```

> **约定**：每修一个具体问题，在 `tests/test_regressions.py` 里加一个
> `test_<症状>` 用例，断言当时的判据（面积 / valid / 顶点 / 默认值），
> 不要只把结论留在聊天记录里。当前已覆盖：
>
> - Cbit 脖子 A/B 金属角 1.5 µm 倒角真实改变面积且无尖角，C/D 仍保留给 HFSS；
> - 合并后的 `etch_C_chip` 没有零宽夹缝（`minimum_clearance > 1 µm`）；
> - 导出 JSON 的所有环 valid（防 AEDT `CreatePolyline` 拒绝自交环）；
> - PF 总线+支节合并、A/B 顶点存在、无 `fillet_metal_targets`；
> - 组件 `default_options` 与 `spec.py` 当前值一致；
> - 端口 `z0_ohm=50`。

判据（10 比特、4 支节、无桥、spec 默认）：对象 **72**、端口 2、桥 0、
地面倒角目标 **66**（含 23° 尖角 10 处）。带桥版另外有 571 座桥。

> 对象数会随 PF 结构变化（总线+支节已合并）；以导出日志的 `对象 N` 为准。
