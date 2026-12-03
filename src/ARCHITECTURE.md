# Qaotu 四层架构：器件 / 装配 / 导出 / 渲染

> 本文件说明 Qaotu 的职责边界、执行顺序和关键约束。  
> 参数只改 `spec.py`；各层都不要把数字散落到脚本里。
> 旧路径（绝对坐标 JSON）已退役；网表是唯一导出格式，旧交付 JSON 在
> `archive/old-path/` 只作历史参照。

## 0. 数据流

```text
spec.py ─────────────┐
                     ▼
qlibrary/*.py ───► designs/assemble.py        QM 装配
  （器件定义）        │  DesignFlipChip（器件已摆好）
                     ▼
                exporters/export_ir.py       导出入口（CLI + hook）
                     ▼
                exporters/netlist.py         干净网表
                     │  u10_netlist.json
                     ▼
                build_hfss.py --netlist      内网机渲染成 AEDT
                     │  HFSS 模型 + 边界 + 端口 + 网格 + 求解设置
                     ▼
                check_model.py               只读清点
```

| 层 | 文件 | 输入 | 输出 | 负责 |
|:--|:--|:--|:--|:--|
| 参数层 | `spec.py` | — | Python 常量 | 比特数、间距、腔长、耦合长度、PF、倒角、桥开关 |
| 器件层 | `qlibrary/` | — | `QComponent` 子类 | 器件几何、参数、引脚 |
| 装配层 | `designs/assemble.py` | `spec.py` + 器件 | `DesignFlipChip` | 器件怎么摆、怎么调腔、怎么对齐 |
| 导出入口 | `exporters/export_ir.py` | `DesignFlipChip` | 网表 dict | CLI 参数解析、`build_array`、三个 `export_*_netlist` hook |
| 网表 | `exporters/netlist.py` | 设计 | 干净网表 | 实例、段、拼接声明、桥种子、端口公式、导出合同 |
| 渲染层 | `out/build_hfss.py` | 网表 | AEDT 模型 | 建面、布尔、unite、倒角、PEC、端口、衬底、桥、求解 |
| 校验层 | `out/check_model.py` | 当前 AEDT 会话 | 清点报告 | 对象、材料、边界、网格、求解设置 |

> Qaotu **不使用 Qiskit Metal 自带的 `QRenderer` / Ansys renderer**；`build_hfss.py` 就是本工程的渲染层。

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
| 10. 镜像/芯片尺寸 | 最后写镜像声明（旧 FlipUnit / opt-in 整单元）；`fit_chips` 按内容算芯片尺寸 | 镜像必须在所有 rebuild 之后；变换由导出端应用一次 |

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
- **镜像**：装配层只写 `metadata["qaotu"]["frame"]`；导出端
  `toolbox_metal/frame_transform.py` 对贡献应用一次 `mirror_x`（局部几何
  `x -> -x`、帧取反、端口/特征/禁区/桥跨度/replica 帧同步）。旧
  `mirror=True` 用 `keep_frame` 表示保持交付网表逐字节不变；
  `unit_mirror="x"` 是 opt-in 整单元镜像，默认关闭。

装配层**不负责**：JSON、倒角目标、桥、负片合并、HFSS 对象/端口。

---

## 3. 导出层：`exporters/export_ir.py` + `exporters/netlist.py`

入口：`export_ir.main()`。解析 CLI → `build_array()` → `netlist.export_netlist()` →
写 `out/u<units>_netlist.json`。导出端只序列化，不做 `unary_union`、不预倒角、
不用 `simplify` / `buffer` 改轮廓。

| 阶段 | 做什么 | 关键点 |
|:--|:--|:--|
| 1. 参数与装配 | 解析 CLI，调用 `build_array()` | 默认值全部来自 `spec.py` |
| 2. 导出契约检查 | 组件名、PF/谐振器参数、`trace` 行 | 组件改名/改参数会立刻报错 |
| 3. 网表 | `netlist.export_netlist(design, bridges=True)` | instances / segments / connections / splice / bridges / ports / chips |
| 4. 自检 | `check_netlist_contract(data)` | 空列表 = 通过；失败中止 |
| 5. 写盘 | `json.dumps(..., indent=1)` | 默认 `out/u10_netlist.json` |

关键设计：

- **只序列化，不建模**：网表里没有 pyaedt / oEditor / hfss.modeler。
- **倒角是特征类声明**：`splice.fillet` 给类、半径、每类个数；坐标由渲染端在 unite 后算。
- **桥是种子 + 座数**：`bridges.seeds[]` 给区间、pitch、n、首座和尺寸键；渲染端再复制。
- **端口是公式**：`ports[].formula` 由 PF 参数代入，渲染端生成 quad 和积分线。
- **旧路径已退役**：绝对坐标 JSON、`export_geometry`、`arcfit` 不再存在；旧交付 JSON 在 `archive/old-path/`。

---

## 4. 渲染层：`out/build_hfss.py`

入口：`main()` → `_main_netlist()` → `render_netlist()`。只认网表（`--netlist`）；
`--json` 已停用。离线 `--check` / `--dry-run` 不连 AEDT。

| 阶段 | 做什么 | 关键点 |
|:--|:--|:--|
| 1. 读网表/合同 | `check_netlist()` | 空列表 = 通过 |
| 2. 连接/建 design | gRPC 连 AEDT，新建 design，单位 µm | `--fresh` |
| 3. 构造片 | `construct_sheets()` | 实例局部坐标 → CS 变换 → 140 张片 |
| 4. 卫生 | `collapse_pseudo_edges` | 布尔前伪边坍缩 |
| 5. 减负片 | 负片从 ground 减，`keep_originals` | 避免共面重叠 |
| 6. unite | 按 `splice.merge_groups` 两两并 | 25 步 |
| 7. 倒角 | `fillet_after_unite` 按特征类 | unite 之后；半径 1.5 µm |
| 8. PEC | 存活金属赋 Perfect E | unite 后重新取存活对象 |
| 9. 端口 | 公式 → quad + 积分线 | Eigenmode 赋 50 Ω 集总 RLC |
| 10. 桥 | 种子 + `DuplicateAlongLine` | `--bridges` 控制 |
| 11. 衬底/空气盒/负片网格/求解 | | 空气盒只建体，不加边界 |

关键设计：

- **网表不烤绝对坐标**：渲染端先建构造坐标系 `CS_<name>`，再按实例原点/朝向算。
- **倒角必须最后做**：台阶角是 unite 之后才出现的。
- **弧段可回退**：`add_polyline_segments` 失败回退 `add_sheet`。
- **颜色最后刷**：gRPC 下创建时 Color 不生效；`recolor_all()` 在 unite/fillet 后统一设置。
- **端口是 50 Ω 终端**：Eigenmode 保留端口 sheet，赋集总 RLC `R=50 Ω`。

渲染层**不修改网表**；内网机只要 `build_hfss.py` + 一份网表就能复现。

---

## 5. 四层边界与顺序铁律

1. 器件几何、参数、引脚 → **器件层**。
2. 器件摆放、调腔、Q 圆心间距 → **装配层**。
3. 哪些角要倒、端口公式、桥种子 → **导出层**（特征类声明，不烤绝对坐标）。
4. 建面、布尔、unite、真正倒角、PEC、网格、求解 → **渲染层**。
5. HFSS 里顺序必须是：

   ```text
   构造 → 卫生 → 减负片 → unite（含 PF 支节→总线→地）→ 倒角 → PEC
   ```

6. 倒角分工：

   - PF 支节–总线 A/B：源几何里已倒圆；
   - Cbit 脖子 A/B：组件内部 `neck_fillet` 几何倒圆；
   - 短接端、Cbit C/D、支节末端/基部、23° 线–弧角：网表 `splice.fillet`
     按特征类声明，渲染端在 unite 之后倒；
   - 23° 角的一侧是 R35 圆弧，但交点是约 31° 的真尖角。

7. `TURN_FILLET=25 µm` 是波导转弯半径，不是 1.5 µm 倒角。

---

## 6. 常用命令

```bat
cd /d D:\quibte_aotu\qiskit-metal-main
set PYTHONPATH=projects;.

:: 看参数
.venv\Scripts\python.exe -m Qaotu.src.cli.run define

:: 只装配（内存，不写文件）
.venv\Scripts\python.exe -m Qaotu.src.cli.run assemble

:: 导出网表（桥随网表声明）
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10
```

内网机：

```bat
cd /d D:\hch\qsim8

:: 无桥
python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch --substrate --airbox --ports --solve

:: 带桥
python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch --bridges --substrate --airbox --ports --solve

python check_model.py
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
| 导出 CLI | [`exporters/export_ir.py:140`](exporters/export_ir.py#L140) |
| 网表 | [`exporters/netlist.py:688`](exporters/netlist.py#L688) |
| 网表合同 | [`exporters/netlist.py:782`](exporters/netlist.py#L782) |
| 渲染入口 | [`out/build_hfss.py:3426`](out/build_hfss.py#L3426) |
| 渲染计划 | [`out/build_hfss.py:497`](out/build_hfss.py#L497) |
| 构造片 | [`out/build_hfss.py:2681`](out/build_hfss.py#L2681) |
| 联机渲染 | [`out/build_hfss.py:2951`](out/build_hfss.py#L2951) |
| 桥 | [`out/build_hfss.py:1701`](out/build_hfss.py#L1701) |
| 倒角选点 | [`out/build_hfss.py:833`](out/build_hfss.py#L833) |
| 清点 | [`out/check_model.py`](out/check_model.py) |
| 当前数值 | [`VARIABLES.md`](VARIABLES.md) |

## 相关文档

- [README.md](README.md)
- [VARIABLES.md](VARIABLES.md)
- [../docs/netlist-path/README.md](../docs/netlist-path/README.md)
- [../docs/netlist-path/09-retire-old-path.md](../docs/netlist-path/09-retire-old-path.md)（退役记录）
