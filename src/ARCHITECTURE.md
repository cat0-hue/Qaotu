# qsim8 四层架构：器件 / 装配 / 导出 / 渲染

> 本文件说明 qsim8 的职责边界、执行顺序和关键约束。  
> 参数只改 `spec.py`；各层都不要把数字散落到脚本里。

## 0. 数据流

```text
spec.py ─────────────┐
                     ▼
qlibrary/*.py ───► designs/assemble.py        QM 装配
  （器件定义）        │  DesignFlipChip（器件已摆好）
                     ▼
                exporters/export_ir.py       压平成 JSON IR
                     │  u10_nb.json / u10_nb_bridges.json
                     ▼
                build_hfss.py      内网机渲染成 AEDT
                     │  HFSS 模型 + 边界 + 端口 + 网格 + 求解设置
                     ▼
                check_model.py     只读清点
```

| 层 | 文件 | 输入 | 输出 | 负责 |
|:--|:--|:--|:--|:--|
| 参数层 | `spec.py` | — | Python 常量 | 比特数、间距、腔长、耦合长度、PF、倒角、桥开关 |
| 器件层 | `src/qlibrary/` | — | `QComponent` 子类 | 器件几何、参数、引脚 |
| 装配层 | `designs/assemble.py` | `spec.py` + 器件 | `DesignFlipChip` | 器件怎么摆、怎么调腔、怎么对齐 |
| 导出层（新） | `exporters/netlist.py` | `DesignFlipChip` | 干净网表 | 实例、段、拼接声明、桥种子、端口公式 |
| 导出层（旧，过渡） | `exporters/export_ir.py` | `DesignFlipChip` | JSON | 几何多边形、负片、端口、桥位、倒角目标 |
| 渲染层 | `out/build_hfss.py` | JSON | AEDT 模型 | 建面、布尔、unite、倒角、PEC、端口、衬底、桥、求解 |
| 校验层 | `out/check_model.py` | 当前 AEDT 会话 | 清点报告 | 对象、材料、边界、网格、求解设置 |

> qsim8 **不使用 Qiskit Metal 自带的 `QRenderer` / Ansys renderer**；`build_hfss.py` 就是本工程的渲染层。

---

## 1. 器件层：`src/qlibrary/`

器件层只定义“器件长什么样、有哪些参数和引脚”，不做装配、不导出 JSON、不建 HFSS。每个器件都是 `QComponent` 子类，几何通过 `add_qgeometry` 登记。

| 器件 | 作用 | 主要几何 | 关键参数 | 引脚 |
|:--|:--|:--|:--|:--|
| `PurcellFilter` | PF 总线 + 2/4 根 L 形支节 | 直总线 + 90° 弯头支节；支节末端短接到地 | `L1..L4`、`L_bus`、`L_ext`、`n_stubs`、`stub_offset`、`d`、`R`、`w`、`gap_bus`、`gap_stub` | `bus_mid`、`p1`、`p2` |
| `MeanderHanger` | 悬挂式 CPW 蛇形谐振腔 | 耦合段 + `n_arms` 根横臂；trace 与 cut 共用中心线 | `coupling_length`、`coupling_gap`、`n_arms`、`arm_length`、`pitch`、`fillet`、`first_turn_gap`、`last_arm_extra` | `short`（耦合端）、`end`（远端，接 Cbit） |
| `Cbit` | 谐振器末端的圆盘 + 两根短臂 | 圆盘 r55 + 横向短臂 + 脖子；金属 pad + etch | `r_pad`、`bar_width`、`bar_length`、`feed_width`、`neck_length`、`gap`、`neck_fillet`、`gap_fillet` | `feed`、`arm_left`、`arm_right` |
| `FlipUnit` | Flip 层比特单元（打包版） | Q 盘 + 两片 25° 扇形 + JJ 引线 + 三块耦合器扇环 | `radius_Q`、`deg_Q`、`W_JJ`、`gap_Q_C`、`W_C1`、`deg_Q_C`、`fillet` | `pin_jj`、`pin_cpl1/2/3` |
| `QubitMoat` | 比特外围圆形挖空 | 圆形负片；`inner_radius>0` 时变圆环 | `radius`、`inner_radius`、`chip` | 无 |

`flip_q.py` 里还有两个可单独用的类：`FlipQ`（只有 Q）和 `FlipCoupler`（只画一块扇环）；`FlipUnit` 把它们打包成一个组件。

### 各器件要点

- **PurcellFilter**：默认 4 根支节，上排接点 `±L_bus/2`，下排 `±(L_bus/2 + stub_offset)`；支节末端短接到地，缝隙不绕端头。下排支节镜像后**反转点序**，保证绕向一致。支节金属宽度用 `w_stub`（默认 20 µm），不是总线半宽 `w/2`；缝的外轮廓半宽是 `w_stub/2 + gap_stub`。
- **MeanderHanger**：局部原点在总线中心线、耦合段中点；耦合段上缝由总线提供。所有转弯用 `_fillet_polyline()` 把圆弧写进中心线，trace 和 cut 共用同一条圆角路径。`last_arm_extra` 必须在倒角前延长。组件记录 `centerline_length`、`end_point`、`end_dir` 供装配用。
- **Cbit**：脖子–圆盘金属 A/B 两个凹角由 `neck_fillet` 在组件里用局部 buffer closing 倒圆；缝隙 C/D 不在组件里倒，写进 JSON 的 `fillet_targets`，避免 etch 里产生零宽夹缝。`gap=5um` 与谐振器 `trace_gap` 一致。
- **FlipUnit**：Q 盘 r66 + 两片 25° 扇形 + JJ 引线；三块耦合器扇环轴 90°/180°/270°。`jj_outer_radius` 记录 JJ 枝节末端到 Q 圆心距离，Moat 半径直接用它加 clearance。
- **QubitMoat**：只画圆形（或圆环）负片，`subtract=True`；默认 176 µm = JJ 枝节 156 + 20 µm clearance。装配时按实际 `FlipUnit.jj_outer_radius` 重算。

### 器件层统一约定

- 单位是 **mm**：`parse_value("10um") == 0.01`，打印时才乘 1e3 换成 µm。
- `chip` 选项决定层：C 层用 `BASE_CHIP`，Flip 层用 `FLIP_CHIP` / `Q_chip`。
- 金属 `subtract=False`，蚀刻缝 `subtract=True`。
- 器件只负责局部几何和引脚；放在哪、怎么对齐、怎么调腔由 `designs/assemble.py` 负责。
- 器件层不放装配、JSON、桥、倒角目标计算、HFSS 布尔；这些在 `src/`。
- `__init__.py` 只导出器件类；GUI 缩略图和模块说明字符串在各自文件顶部。

---

## 2. 装配层：`designs/assemble.py`

入口：[`build_array()`](designs/assemble.py#L96)。只做“把 5 类器件拼成一个 `DesignFlipChip`”，不导出、不建模。

| 阶段 | 做什么 | 关键约束 |
|:--|:--|:--|
| 1. 建设计 | 新建 `DesignFlipChip`，设置 Flip 层初始尺寸/z 间距 | 不依赖旧的 `build_design` / `BusLine` |
| 2. 逐单元建谐振器 | 每单元一个 `MeanderHanger`；u0 作为模板，其余复制 options | 每单元 `coupling_length` 独立，必须在调腔前设置 |
| 3. 调腔 | 按 `res_lengths[i]` 或目标频率调臂长 | 调之前 `last_arm_extra=0`，调完再加回 500 µm |
| 4. 放 Cbit | `place_by_pin` 挂到谐振器 `end` 引脚 | 再按金属中心线修正约 0.8 µm 的引脚偏差 |
| 5. 放 FlipUnit | 中心取 Cbit 两臂 pin 中点，朝向由臂法向计算 | `ang - 180 - 45 + flip_rotation` |
| 6. 放 Moat | 半径 = `unit.jj_outer_radius + MOAT_CLEARANCE` | 不是耦合器外径；当前 156 + 20 = 176 µm |
| 7. 阵列间距 | 整条链 `res/cbit/unit/moat` 刚体平移 | 基准是 **Q 盘圆心** `FlipUnit.pos_x` |
| 8. PF 定位 | PF 固定在 `x=0`，按 `L_bus` 放支节 | 默认最后一颗第一转弯到最近支节 = `PF_LAST_TURN_GAP`；可选 `PF_FIRST_UNIT` + `PF_FIRST_TURN_GAP` 换成任意一颗 |
| 9. 整体平移 | 平移整个阵列满足第 8 条 | 基准比特的间距固定，另一端距离由几何得到 |
| 10. 镜像/芯片尺寸 | 最后镜像 FlipUnit；`fit_chips` 按内容算芯片尺寸 | 镜像必须在所有 rebuild 之后 |

关键实现：

- **间距基准是 Q 圆心**：每个单元放好后，`u{i}_res / cbit / unit / moat` 一起平移，使 `FlipUnit.pos_x = (i − (N−1)/2) × pitch`，并断言残差 < 1 nm（[designs/assemble.py:279](designs/assemble.py#L279)）。
- **调腔前后 `last_arm_extra`**：调腔前设 `0um`，调完设回 `500um`；否则腔长短 500 µm（[designs/assemble.py:205](designs/assemble.py#L205)）。
- **Cbit 对齐**：`place_by_pin` 用引脚 middle，金属末端用中心线，代码会打印 `[align]` 并修正（[designs/assemble.py:235](designs/assemble.py#L235)）。
- **Moat 跟随 JJ 枝节**：`jj_outer_radius + 20 µm`（[designs/assemble.py:268](designs/assemble.py#L268)）。
- **基准比特可选**：`PF_FIRST_UNIT` + `PF_FIRST_TURN_GAP` 同时给时，阵列平移让该比特第一转弯到最近支节等于给定值；`L_bus` 不变，另一端间距自然得到（日志 `[pf] 两端`）。两者都不给则沿用 `PF_LAST_TURN_GAP`（最后一颗）。
- **`L_bus` 显式，`L_ext` 自动放大**：4 支节时 `L_ext ≥ stub_offset + 200 µm`，当前 4200 µm（[designs/assemble.py:373](designs/assemble.py#L373)）。
- **单比特特殊**：`n_units=1` 时耦合段中心仍对准 x=0。
- **放不下直接报错**：耦合段超出 `±L_bus/2` 会提示增大 `L_bus` 或减小基准间距（[designs/assemble.py:387](designs/assemble.py#L387)）。
- **芯片尺寸**：`fit_chips()` 按几何包围盒加 0.4 mm margin，最小 2 mm；Flip 层覆盖 Base + 0.15 mm（[designs/assemble.py:40](designs/assemble.py#L40)）。

装配层**不负责**：JSON、倒角目标、桥、负片合并、HFSS 对象/端口。

---

## 3. 导出层：`exporters/export_ir.py`

入口：`main()`。把装配结果压平成一份与渲染器无关的 JSON。

| 阶段 | 做什么 | 关键点 |
|:--|:--|:--|
| 1. 参数与装配 | 解析 CLI，调用 `build_array()` | 默认值全部来自 `spec.py` |
| 2. 导出契约检查 | 检查组件名、PF/谐振器参数、`trace` 行 | 组件改名/改参数会立刻报错（[exporters/export_ir.py:58](exporters/export_ir.py#L58)） |
| 3. 原始几何 | `EG.export(design, use_die=False)` | 得到 chips / objects 的 rings |
| 4. PF 合并 | 总线 + 支节 `unary_union` 成一个 `bus_pf` | 避免 HFSS 对共面重叠 sheet 做 unite |
| 5. PF A/B 倒圆 | 合并后的总线做 1.5 µm 几何倒角 | A/B 在 HFSS 里检测不到顶点，不能交给 AEDT |
| 6. 空气桥 | 总线桥 + 谐振器桥；`exact` 或 `template` | 耦合段上方总线桥剔除；桥墩不落禁布区 |
| 7. 负片 | 逐个保留原始负片到 `etches` | 建模仍用合并后的 subtract |
| 8. 顶片尺寸 | 重算 `Q_chip.ground` 范围 | 宽 = base 宽；x = `±L_bus/2` 各内缩 200 µm；检查 moat 洞 |
| 9. 23° 检测 | 扫描 `etch_C_chip`，收集 <60° 的线–弧交点 | 只写 `fillet_targets`，不改多边形 |
| 10. 清退化三角 | `etch_C_chip.simplify(0.10)` | 去掉 Cbit C/D 的约 0.036 µm 小三角，使 `minimum_clearance > 1 µm`，并避免 `cant_blend_vertex` |
| 11. 弧段拟合 | 单环对象 → `arcfit.fit_and_check` | 验证通过才写 `segments` |
| 12. 简化 | 没有 `segments` 的对象做 0.02 µm simplify | 有弧段的对象不动，避免环和 segments 不一致 |
| 13. 端口 | 按 PF 几何公式生成 p1/p2 quad + 积分线 | 不用 `pin_port_quad`，PF 引脚跨的是缝 |
| 14. 倒角目标 | 短接端、Cbit C/D、支节末端/基部、23° | 共 66 个 = 5N + 4n |
| 15. 环修复 | 取整后自交的环 `buffer(0)` | 仍无效则保留浮点坐标；删对应 `segments` |
| 16. 写 JSON | `json.dumps(... indent=1)` | 默认 `out/u10_nb.json` |

关键设计：

- **A/B 在 QM 里倒，C/D 交给 AEDT**：PF 支节–总线连接处的金属角直接在 `bus_pf` 上倒 1.5 µm；地面 C/D 写入 `fillet_targets`。
- **Cbit C/D 坐标是算出来的**：由 `r_pad`、`feed_width`、`gap`、`orientation`、`pos` 反算（[exporters/export_ir.py:474](exporters/export_ir.py#L474)）。
- **23° 角只给目标，不改 etch**：它是直线缝上沿和第一转弯 R35 弧的交点。
- **`segments` 与环必须一致**：一旦写了 `segments`，后续 simplify 跳过；最终修复改环时删除 `segments`。
- **端口不是从 pin 自动生成**：PF p1/p2 引脚线跨缝，按 `w/g/L_bus/L_ext` 直接算。

JSON 结构：

```text
chips    每片芯片的 ground 范围、z、fillet_targets
objects  金属/负片 sheet：rings、subtract、unite_with、segments
etches   原始负片（不合并）
ports    端口 quad、积分线、z0_ohm
bridges  桥位、桥型、replicate
```

---

## 4. 渲染层：`out/build_hfss.py`

入口：`main()` → `build()`。只认 JSON，用 pyaedt 把模型落到 AEDT，不需要 QM。

| 阶段 | 做什么 | 关键点 |
|:--|:--|:--|
| 1. 连接/建 design | 连 AEDT gRPC，新建 HFSS design，单位 µm | 可接已有会话；`--fresh` 新建 |
| 2. 读 JSON/检查 | `load()`、`check()`、`plan()`、`--dry-run` | 不启动 AEDT 也能校验 |
| 3. 建 ground | 每片芯片先建一块地平面 sheet | 后续负片都从这块地减 |
| 4. 建金属/负片 | 金属 sheet、负片 sheet；`--arc` 用 `segments` | 弧段建面失败回退折线 |
| 5. 布尔减 | 负片 + 本片金属一起从 ground 减，`keep_originals=True` | 避免地面与金属共面重叠 |
| 6. unite | 每个金属逐个与 ground 合并 | 三张共面 sheet 一起并会失败 |
| 7. PF 合并 | `stub → bus_pf`，再 `bus_pf → ground` | 支节末端齐平短路接地 |
| 8. 倒角 | unite 后按 `fillet_targets` 对地面顶点 fillet | 顺序：建 → 减 → 并 → 倒 → PEC |
| 9. PEC | 对最终仍存活的金属 sheet 赋 Perfect E | unite 后对象名会变，要重新取存活对象 |
| 10. 端口 | 建端口 sheet + 积分线 | Eigenmode 下不建激励，赋 50 Ω 集总 RLC |
| 11. 衬底/空气盒 | Base/Flip 各 500 µm Si；空气盒顶面与 Flip 顶面齐平 | 空气盒只建体，不加边界 |
| 12. 空气桥 | seed 桥 + `DuplicateAlongLine` 复制 | 桥面 PEC sheet，桥墩 3D solid |
| 13. 负片网格 | 负片设 non-model + 10 µm 长度网格 | 放在所有几何之后 |
| 14. 求解 | Eigenmode Setup：6.5 GHz 起，10 modes，99 passes | 只收敛实频 |
| 15. 收尾 | 统一重上色、计时、审计 | unite/fillet 后重刷颜色 |

关键设计：

- **倒角必须最后做**：台阶角是 unite 之后才出现的（[build_hfss.py:1461](out/build_hfss.py#L1461)）。
- **布尔顺序**：先把负片和要 unite 的金属一起从 ground 减掉，再逐个把金属并回去；洞边界和金属边界一一对应，不会共面重叠。
- **PF 再并一次**：导出层已合成 `bus_pf`，渲染层再把 `bus_pf` 并到 ground。
- **弧段可回退**：`add_polyline_segments` 失败回退 `add_sheet`。
- **颜色最后刷**：gRPC 下创建时 Color 不生效；`recolor_all()` 在 unite/fillet 后统一设置，并总是写透明度。
- **端口是 50 Ω 终端**：Eigenmode 保留端口 sheet，赋集总 RLC `R=50 Ω`；求 loaded Q 用这个。
- **只读模式**：`--check/--check-api/--dry-run` 不建模型；`check_model.py` 清点现有会话。

渲染层**不修改 JSON**；内网机只要 `build_hfss.py` + 一份 JSON 就能复现。

---

## 5. 四层边界与顺序铁律

1. 器件几何、参数、引脚 → **器件层**。
2. 器件摆放、调腔、Q 圆心间距 → **装配层**。
3. 哪些角要倒、倒角目标坐标、端口位置、桥位 → **导出层**。
4. 建面、布尔、unite、真正倒角、PEC、网格、求解 → **渲染层**。
5. HFSS 里顺序必须是：

   ```text
   建几何 → 减负片 → unite（含 PF 支节→总线→地）→ 倒角 → PEC
   ```

6. 倒角分工：

   - PF 支节–总线 A/B：导出层在合并后的 `bus_pf` 上做几何倒圆；
   - Cbit 脖子 A/B：组件内部 `neck_fillet` 几何倒圆；
   - 地面上的短接端、Cbit C/D、支节末端/基部、23° 线–弧角：写 `fillet_targets`，渲染层倒；
   - 23° 角的一侧是 R35 圆弧，但交点是约 31° 的真尖角。

6. `TURN_FILLET=25 µm` 是波导转弯半径，不是 1.5 µm 倒角。

---

## 6. 常用命令

```bat
cd /d D:\quibte_aotu\qiskit-metal-main
set PYTHONPATH=projects;.

:: 看参数
.venv\Scripts\python.exe -m Qaotu.src.cli.run define

:: 只装配（内存，不写文件）
.venv\Scripts\python.exe -m Qaotu.src.cli.run assemble

:: 导出无桥 / 带桥
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --bridges
```

内网机：

```bat
cd /d D:\hch\qsim8

:: 无桥
python build_hfss.py --json u10_nb.json --fresh --arc --fillet-after-unite --fillet-um 1.5 --keep-etch --substrate --airbox --ports --solve

:: 带桥
python build_hfss.py --json u10_nb_bridges.json --fresh --arc --fillet-after-unite --fillet-um 1.5 --keep-etch --bridges --substrate --airbox --ports --solve

python check_model.py
```

倒角选点定位：

```bat
python build_hfss.py --json u10_nb_bridges.json --fresh --arc --fillet-after-unite --fillet-probe --keep-etch --bridges --substrate --airbox --ports --solve > probe.log 2>&1
```

---

## 7. 代码索引

| 内容 | 位置 |
|:--|:--|
| 参数源 | [`spec.py`](spec.py) |
| PF 器件 | [`purcell_filter.py`](qlibrary/purcell_filter.py) |
| 谐振器器件 | [`hanger_resonator.py`](qlibrary/hanger_resonator.py) |
| Cbit 器件 | [`cbit.py`](qlibrary/cbit.py) |
| Flip 单元 | [`flip_q.py`](qlibrary/flip_q.py) |
| Moat | [`qubit_moat.py`](qlibrary/qubit_moat.py) |
| 装配入口 | [`designs/assemble.py:96`](designs/assemble.py#L96) |
| 芯片尺寸 | [`designs/assemble.py:40`](designs/assemble.py#L40) |
| 导出入口 | [`exporters/export_ir.py:89`](exporters/export_ir.py#L89) |
| 契约检查 | [`exporters/export_ir.py:58`](exporters/export_ir.py#L58) |
| PF 合并 | [`exporters/export_ir.py:162`](exporters/export_ir.py#L162) |
| 弧段拟合 | [`toolbox_metal/arcfit.py`](toolbox_metal/arcfit.py) |
| 端口生成 | [`exporters/export_ir.py:430`](exporters/export_ir.py#L430) |
| 倒角目标 | [`exporters/export_ir.py:459`](exporters/export_ir.py#L459) |
| 渲染入口 | [`out/build_hfss.py:1705`](out/build_hfss.py#L1705) |
| 建模主流程 | [`out/build_hfss.py:1258`](out/build_hfss.py#L1258) |
| 桥 | [`out/build_hfss.py:1108`](out/build_hfss.py#L1108) |
| 倒角选点 | [`out/build_hfss.py:396`](out/build_hfss.py#L396) |
| 清点 | [`out/check_model.py`](out/check_model.py) |
| 当前数值 | [`VARIABLES.md`](VARIABLES.md) |

## 相关文档

- [README.md](README.md)
- [VARIABLES.md](VARIABLES.md)
- [notes/DOCS.md](notes/DOCS.md)
- [notes/BRIDGE_SPACING.md](notes/BRIDGE_SPACING.md)
