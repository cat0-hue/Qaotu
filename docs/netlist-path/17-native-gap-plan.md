# 17 · 全部原生变量化：差距清单与实施顺序

> 状态：只读审计。分支 `native-gap-audit`，基线 `6a987f5`（基于 `fix-native-arcs`）。
> 本文只写文档，不改产品代码，不连 AEDT。
> 数字取自 [15-contract-v2](15-contract-v2.md)、[16-modeling-inventory](16-modeling-inventory.md)
> 和默认网表 `src/out/u10_netlist.json`（`format=qaotu-netlist`、`version=1`）。
> 代码行号按本分支当前文件写；与旧文档不一致时以本文和当前代码为准。

## 0. 一页结论

“全部原生变量化”不是给现有配方多写几个表达式，而是三件事：

1. **覆盖**：当前 `native_sweep` 只覆盖 `uN_res` 的 `trace/cut` 和该单元的臂桥，
   轴只有 `arm_i` / `res_length_i`（`src/toolbox_metal/native_sweep.py:541-565`、
   `src/exporters/export_ir.py:373-441`）。CLI 一次只导出一个
   `--native-unit` 的轴（`export_ir.py:388-441`），其余 9 个单元仍是静态
   sheets；全阵列变量化还需要多轴导出或逐单元变量。PF、端口、Cbit、Flip、
   Moat、合并负片、总线/支节桥、地/衬底都明确不在配方里
   （`native_sweep.py:541-546`）。
2. **门禁**：任何轴只要让 `features`、`ports`、`chips`、`merged_etches` 等
   不变量发生一个数字变化，`build_block` 就会拒绝（`native_sweep.py:844-851`）；
   三份实现里的不变量清单见 `src/out/build_hfss.py:600-603`。
   所以“变量化”先要把门禁从“逐字节相同”改成“可重算且两端一致”，
   否则 L_c、L_bus、PITCH 这类轴永远进不来。
3. **运行时**：渲染入口只在开头写一次 AEDT 变量（`build_hfss.py:4647-4649`、
   `_native_apply_variables` 在 `build_hfss.py:1481-1491`），之后没有
   “更新变量 → 重算特征点/桥座/端口 → 重倒角/重赋边界”的钩子；
   unite/fillet/PEC 是否在变量更新后仍有效，只有 G2 最小探针 PASS，
   完整 u10 的内网构建和 G3 都未做（docs 15 文档头，`2026-12-02`）。

**风险排序（低到高）：** Q 层 Moat/合并负片 → 圆；端口/地/衬底保持静态；
Flip 金属保持静态；PF 保持静态（除非开 `L_bus` 轴）；特征点重算 + 倒角重倒；
L_c 条件轴；Cbit 蚀刻原生图元（精度最高、收益最大，最后做）。

---

## 1. 判定口径与全局事实

### 1.1 三种状态

本文把每个部分标成三种状态之一：

| 标记 | 含义 | 验收 |
|:--|:--|:--|
| **N** | 已有原生配方，参数可写成 `arith1` 表达式 | 端点仿射残差 ≤1e-6 µm；图元拓扑不变 |
| **S** | 轴包络内证明静态，显式列入 `native_sweep.static`（拟新增字段） | 轴两端规范哈希逐字节相同 |
| **F** | 不能原生，按当前取值回退 raw / 逐值重建 | 回退路径和 raw 合同通过 |

当前默认交付只有 N 的一部分（谐振器 trace/cut + 臂桥），其余没有声明。
“全部原生变量化”的目标是让每一部分落在 N 或 S，F 只作为显式例外。

### 1.2 全局基线数字

默认 u10：41 个实例；原始 140 张构造片，合并后 100 张；最终 AEDT 10,048 点；
桥 57 种子 / 571 座；倒角目标 82；端口 2；联机对象 58 / 1771（docs 16 §0 表）。
默认导出 `variables: {}`、没有 `native_sweep`（`netlist.py:1855`；
docs 15 §1.1、§4.1）；三份交付哈希和 571 座是硬约束（docs 15 §4.1）。

### 1.3 渲染顺序与“变量之后”

`render_netlist` 的固定顺序（`build_hfss.py:4526-4932`）：

1. 开头写变量：`_native_apply_variables`（`build_hfss.py:4647-4649`）；
2. 地平面（`4650-4656`）；
3. 实例 CS + 构造；native local 配方在实例位置就地建（`4669-4691`）；
4. 合并负片在 Global 建（`4744-4755`）；
5. 地减负片/金属（`4770-4794`），默认删除负片，`--keep-etch` 按组合并（`4796-4805`）；
6. unite（`4812-4823`）；
7. 特征类倒角（`4827-4849`）；
8. PEC（`4852-4857`）；
9. 端口（`4858-4865`）；
10. 桥（`4869-4882`）。

这条链路里，变量只影响**建几何时的表达式取值**。特征点、端口积分线、
桥座展开、倒角目标都是建模时按网表里的数值算好的；变量更新后没有重算步骤。
这是 G2/G3 要补的核心。

### 1.4 三份 native 实现与文档漂移

native 合同有三份独立实现：导出侧 `src/toolbox_metal/native_sweep.py`、
渲染侧 `src/out/build_hfss.py`（自包含，不 import Qaotu，docs 15 §4.3）、
测试/校验用的 `native_sweep.validate`。三者靠 parity 测试逐点对照
（`src/tests/test_native_sweep.py:440`）。

已知文档/代码差异（docs 16 §14，本文只列与变量化有关的）：

- docs 15 §3.2/§7 说 L_c 会平移 Cbit/Flip/Moat、移动
  `local_contours` 合并组；docs 16 §14.1 指出这个描述偏大，实测是
  L_c 200→240 只有
  `uN_res.pos_x_um` 移动 −20 µm，Cbit/Flip/Moat 位置和 `merged_etches`
  bbox 逐值相同。**在 L_c 放行前必须重新实测，不能按任一份文档假设。**
- docs 15 §3.5 的 N17 写“条件轴必须 `l_c.allowed=true` 且有 `validated_by`”，
  代码里没有这两个字段：`build_block` 无条件拒绝 L_c
  （`native_sweep.py:709-717`），`build_hfss.check_native` 也无条件拒绝
  （`build_hfss.py:1111-1112`），只有 `native_sweep.validate` 看
  `spec.NATIVE_L_C_ALLOWED`（`native_sweep.py:1156-1161`，`spec.py:135`）。
  这是一条**三处不一致的死策略**，见 §8。
- `merged_etches`/`replica_groups` 子合同不在 docs 03/07，但代码在
  `netlist.py:2062` 的 `check_netlist_contract` 中调用
  `_merged_etch_contract`（`netlist.py:2215`）和 `_replica_contract`
  （`netlist.py:1482`）。做变量化时以代码为准。
- 倒角目标 74 vs 82 仍混用（docs 16 §14.5）；本文一律用 82。

---

## 2. PF：bus / 支节 / T 结 / 地 / 负片

### 当前表示

`pf` 是段式实例：7 条段（3 条 `role=bus` + 4 条 `role=stub`）加 10 张 `sheets`
（5 张金属 + 5 张负片），由 `segment_sheets` 调 `cpw.pf_bus_segments` /
`cpw.pf_stub_segments` 生成（`src/exporters/contribution.py:508-523`；
`src/toolbox_metal/cpw.py:161-166`、`:182-211`）。
渲染端逐张 `add_polyline_segments` 建面（`build_hfss.py:2799-2823`）；
负片参与 `ground_C_chip − (etches ∪ metals)`（`build_hfss.py:4770-4794`），
金属按 `pf_metal` 组 `stub1..4 → bus → ground` 成对 unite
（`netlist.py:1059-1072`、`build_hfss.py:4355-4361`）。
实测：10 张构造片、88 个 AEDT 点、5 步 unite（docs 16 §1 表）。

### 依赖的参数

`spec.PF_OPTS`（`src/spec.py:74-82`）：`L1..L4`、`L_bus`、`L_ext`、`d`、`R`、
`w`、`w_stub`、`gap_bus`、`gap_stub`、`stub_offset`、`n_stubs`。
装配时 `L_ext` 会自动放大到 `stub_offset + 200 µm`（`assemble.py:476-486`，
`spec.PF_BUS_EXT_MARGIN`）。
总线几何是 `L_bus + 2·L_ext` 的矩形；支节从总线边缘 `y=w/2` 起竖直、
`R` 转弯、水平到 `d`（`purcell_filter.py:187-250`、`cpw.py:169-211`）。

### 跟变量动 / 静态

| 变量轴 | PF 行为 |
|:--|:--|
| `arm_i` / `res_length_i` | 完全不动。docs 16 §1 实测两次探针逐值相同 |
| `L_c` / `L_total` | 完全不动。PF 在 x=0；docs 16 §1、§7、§8 的 bbox 实测相同 |
| `L_bus` | 总线长度、支节 `xj=±L_bus/2(+offset)`、端口 `x_end=±(L_bus/2+L_ext)`、C 地平面 x 极值全部动；整条阵列还会按 `_shift` 平移（`assemble.py:423-462`），于是 Cbit/Flip/Moat 也动 |
| `L1..L4` / `d` / `R` / `stub_offset` | 支节形状和尖端动；C 地平面极值由支节尖端主导（docs 16 §7） |

分件状态（当前 `arm_i`/`res_length_i`/`L_c`/`L_total` 轴）：

| 分件 | 当前状态 | 跟什么动 |
|:--|:--|:--|
| bus | S（静态） | `L_bus`、`L_ext` |
| 支节（4 根） | S（静态） | `L_bus`、`stub_offset`、`L1..L4`、`d`、`R`、`w_stub`、`gaps` |
| T 结 | S（静态，共边不是独立对象） | 随 bus 边缘和支节 `xj`；形状由 `butt_join` 和缝起点决定 |
| 地 `ground_C_chip` | S（静态） | `L_bus`、PF 支节尖端（bbox + 200 µm） |
| 负片 `gap_bus_pf`/`gap_stubN_pf` | S（静态，段式 raw） | 与对应 bus/支节同步；不进 `merged_etches` |

结论：对当前开放的臂长/腔长轴，PF 是**静态 S**；只有开 `L_bus` 或支节轴时
才需要 PF 原生配方，而那会同时牵动端口、地、整条阵列和合并负片，代价远大于 PF 本身。

### 能否变量化

可以，但不是当前优先项：

- 总线：`CreateRectangle`，origin `(−(L_bus/2+L_ext), −w/2)`、size `(L_bus+2L_ext, w)`；
  缝同理外扩 `gap_bus`（docs 16 §1 的迁移建议）。
- 支节：保留现有 `CreatePolyline`（6 线 + 2 弧），把 `xj`、`L1..L4`、`d`、`R`、
  `w_stub` 写成表达式；或拆成直段矩形 + 90° 环扇，图元数从 8 段降到 4–6 个，
  收益不大（docs 16 §1）。
- 负片 `gap_bus_pf`/`gap_stubN_pf` 是段式负片，不在 `merged_etches` 里
  （`netlist.py:834-840` 只并 `local_contours` 的 subtract 环），仍按 raw 建。

### 阻塞点

1. **T 结是共边，不是重叠。** 支节金属 `butt_join="bus_edge"`，支节缝从总线
   中心线 `y=0` 起切（`cpw.py:186`）；用矩形拼接必须保住这条，否则缝宽和
   短接端会变（docs 16 §1）。
2. **支节末端短接到地。** 缝不绕端头，所以末端方头金属直接压在地平面上
   （`purcell_filter.py:219-224`）；图元重建不能把缝绕过去。
3. **`L_bus` 的连带变化**：端口积分线是数字、C 地平面是 bbox、整条阵列会平移
   （`assemble.py:423-462`）、总线桥区间/座数会变（docs 16 §6）；
   这条轴不是“PF 一个器件”的变量化。
4. 当前 `native_sweep` 没有任何 PF recipe（`native_sweep.py:541-546`）。

### 需要的门禁

- **离线 O-PF1**：在锚点、lo、hi 三处比较原生段/图元与 `cpw` 段的面积对称差；
  单独断言 T 结共边、缝起点 `y=0`、支节末端方头不绕缝。
- **离线 O-PF2**：若开 `L_bus`，同时审计 `ports`、`chips`、总线桥座、整条阵列
  的 `pos_x_um`，任何一个变化都要求该部分是 F 而不是 N。
- **G2**：只有 PF 真随变量动时才需要；当前不需要。
- **G3**：不开 `L_bus` 轴就不涉及。

### 建议顺序

**低；暂不做。** 若将来开 `L_bus`，先做总线矩形表达式，支节保留 polyline；
PF 的图元化优先级低于 Q 圆和首个轴的 G2。

---

## 3. Cbit：pad / etch / 特征点

### 当前表示

纯点列多边形：`local_contours` 两行，`pad`（外环 458 点，无孔）和 `etch`
（外环 1215 点，无孔）；实例额外带 `r_pad_um`、`feed_width_um`、`gap_um`、
`neck_fillet_um`（默认网表实测；docs 16 §3）。
金属 `pad` 带 `arc_segments`，卫生后 280 点拟合为 135 段（125 线 + 10 弧），
AEDT 145 点；负片 `etch` 卫生后 528 点，无弧拟合，被合并进 `etch_C_chip`
（docs 16 §3 表）。
几何：圆盘 `r=55` + 横臂 `250×12` + 脖子 `10×20`；金属 A/B 角在组件里倒 1.5 µm，
C/D 角留给渲染端（`src/qlibrary/cbit.py:96-121`）。
C/D 特征点由参数公式算：`hg = feed_width/2 + gap`、
`yg = −sqrt((r_pad+gap)² − hg²)`（`src/exporters/contribution.py:563-575`）。

### 依赖的参数

`assemble.CBIT_OPTS`：`r_pad=55um`、`gap=5um`、`feed_width=10um`
（`src/designs/assemble.py:34`）；组件默认 `bar_width=12um`、`bar_length=250um`、
`neck_length=20um`、`fillet=1.5um`、`gap_fillet=1.5um`、`neck_fillet=1.5um`
（`cbit.py:56-67`）。
位置由谐振器末端引脚决定（`assemble.py:331-357`），然后随阵列整体平移/镜像。

### 跟变量动 / 静态

| 变量轴 | Cbit 行为 |
|:--|:--|
| `arm_i` / `res_length_i` | 不动；末端 `x1+last_extra` 不随臂长变（docs 15 §3.2） |
| `L_c` | 实测不动：`pos_x/pos_y` 和 `local_contours` 逐字节相同（docs 16 §3、§14.1） |
| `L_total` | 不动（docs 16 §3） |
| `L_bus` / `PITCH` | 随整条阵列平移（`assemble.py:423-462`） |

分件状态（当前轴）：

| 分件 | 当前状态 | 目标 | 说明 |
|:--|:--|:--|:--|
| pad | S（静态） | N（仅全图元化时） | 圆 + 横臂 + 脖子 + 1.5 µm 圆角 |
| etch | S（静态） | F / 近似 N | 5 µm offset + 1.5 µm 凹角没有精确图元 |
| C/D 特征点 | S（静态） | 可重算 | 由 `r_pad/feed_width/gap` 公式算，见 §9 |

结论：对当前轴是**静态 S**；Cbit 的变量化不是“第一个轴”的必要条件，
它只在开 `L_bus`/`PITCH` 轴或做“全图元化”时才需要。

### 能否变量化

- **金属 pad：可以。** `CreateCircle(55)` ∪ `CreateRectangle(250,12)` ∪
  脖子矩形 `10×20`，再对 A/B 两角 `Fillet(1.5)`（docs 16 §3）。
- **负片 etch：不能精确。** 现在是 `pad.buffer(5)` 再
  `buffer(-1.5).buffer(1.5)`（`cbit.py:125-130`）；AEDT 没有等价的 2D offset
  图元。近似“圆 60 + 横臂 260×22 + 脖子 20×30”会漏掉 1.5 µm 凹角闭合
  （docs 16 §3）。要精确，仍得保留一条轮廓，或接受离线验收的近似图元并留 fallback。

### 阻塞点

1. **5 µm 偏移 + 1.5 µm 凹角没有 AEDT 等价图元**，这是几何精度问题，不是表达式问题。
2. **C/D 特征点依赖缝与圆盘的交点**：任何 0.1 µm 级差异都可能让倒角选点失败
   （docs 16 §3）；渲染端顶点选择容差是 `FILLET_PICK_TOL_UM=0.5`
   （`build_hfss.py:2459`）。
3. **C 组合并面与段式负片共边**：`etch_C_chip` 与 `cut_uN_res` 共边 31.6 µm，
   `merge_etches` 因此从 `FIT_FREE` 退回 `FIT_SHARED`，不引入弧偏差，
   保证 `--keep-etch` 的严格重合（docs 16 §8；`netlist.py:921-927`）。
   近似 Cbit 蚀刻会破坏这条共边。
4. **收益与风险不对称**：C 负片 5,280 AEDT 点，占合并负片 AEDT 点的 99.3%、
   全部 AEDT 点的 52.5%（docs 16 §3、§13.2）；但精度风险最高，不能先做。

### 需要的门禁

- **离线 O-C1**：图元配方 + 面积/最大偏差/Hausdorff ≤0.05 µm 验收；
  C/D 目标点误差 ≤ 0.1 µm（docs 16 §13.2 的建议）。
- **离线 O-C2**：近似配方必须与 `cut_uN_res` 保持共边，或明确放弃
  `--keep-etch` 的 C 组合并粒度，走 raw fallback。
- **G2**：只有 Cbit 随变量动时才需要；当前轴不需要。
- **G3**：若 L_c 实测真的移动 Cbit，则必须先解决 Cbit 图元/合并面跟随，
  否则 L_c 的 G3 不可能通过。

### 建议顺序

**最后；先做离线原型再决策。** 当前轴下 Cbit 是静态，优先级低于 Q 圆、
首个轴 G2、特征点重算。若原型 Hausdorff 不过 0.05 µm，保留 528 点轮廓作为
长期 fallback，不强行图元化。

---

## 4. Flip / Moat：Q 层、replica、merged etches

### 当前表示

- `uN_unit`：8 行 `local_contours`，金属 4 行（`Q_pad` 1339 点、`C1_2/3/4`
  249/250/250 点），负片 4 行（`Q_etch` 2099 点、`C1_*_etch` 365×3）。
  金属 4 行建面，负片 4 行被合并进 `etch_Q_chip_uN`（默认网表实测；docs 16 §4）。
- 10 个单元里只真建 `u0_unit` 的 4 张金属片，其余 9 个由 `replica_groups`
  的 `DuplicateAlongLine` 复制；1 组、10 成员、pitch 2262.742 µm，
  4 张模板 + 36 张复制件（docs 16 §4、§12；`netlist.py:1427`、`build_hfss.py:1764`）。
- Moat：`uN_moat.local_contours` 1 行，1025 点，`subtract=true`；
  合并后的 `etch_Q_chip_uN` 只有 1 个面 1025 点，导出端拟合为 3 段
  （2 弧 + 1 线），AEDT 只收 4 点（docs 16 §5）。
- Q 层不参与 unite（`splice.merge_groups` 的 `q_layer.unite_with=None`，
  `netlist.py:1096-1100`）。

### 依赖的参数

Flip：`radius_Q=66um`、`deg_Q=12.5`、`W_JJ=4um`、`gap_Q_C=9um`、`W_C1=62um`、
`gap_50um=39um`、`sub_Q=10um`、`deg_Q_C=24`、`fillet=1.5um`
（`src/qlibrary/flip_q.py:219-236`；几何 `flip_q.py:66-92`）。
Moat：`radius = jj_outer_radius + spec.MOAT_CLEARANCE`
（`assemble.py:371-378`、`qubit_moat.py:50-63`）；`jj_outer_radius = 156 µm`
（`flip_q.py:66-82`、`:155`），`MOAT_CLEARANCE=20um`（`spec.py:98`），
所以 R=176 µm。
位置：Cbit 两臂中点 + 法向（`assemble.py:359-369`），最后沿 yz 镜像
（`assemble.py:464-467`）。

### 跟变量动 / 静态

| 变量轴 | Flip/Moat 行为 |
|:--|:--|
| `arm_i` / `res_length_i` | 不动；单元末端固定（docs 15 §3.2） |
| `L_c` | 实测不动：`pos_x/pos_y/orientation/local_contours` 全部不变（docs 16 §4、§14.1） |
| `L_total` | 不动（docs 16 §4） |
| `L_bus` / `PITCH` | replica 的 pitch/成员位置动；Moat 圆随单元平移 |

分件状态（当前轴）：

| 分件 | 当前状态 | 目标 | 说明 |
|:--|:--|:--|:--|
| Flip 金属 4 行 | S（静态） | S（可选 N） | 图元化非必需，2,210 AEDT 点不是瓶颈 |
| Flip 负片 4 行 | 合并进 Q 组 | N（被 Moat 圆替代） | 只在圆内，不再单独建 |
| Moat | 合并面 = 圆 | N（每单元一个圆） | 半径 176，余量 ≥11 µm |
| replica | 4 张金属模板 + 36 复制 | S / 圆可一起复制 | 命名与 `--keep-etch` 粒度要重定 |

结论：对当前轴是**静态 S**；但它是“合并负片 → 圆”的最大收益点，
且圆本身在单元局部坐标里是常量，变量化成本最低。

### 能否变量化

**能，而且这是首选。**

合并后的 Q 负片就是一个半径 176 µm 的圆：合并面 1025 点、bbox 等于圆；
Flip 全部蚀刻外沿到圆心 ≤165 µm（`Q_etch` 165、耦合器 146），
到 Moat 半径 176 还有 ≥11 µm 余量（docs 16 §5）。
可改为每个单元一个 `CreateCircle`（或模板 + `DuplicateAlongLine` 复制），
删除 10 组 `etch_Q_chip_uN` 和 40 张 Flip 负片的构造：

- 10,250 / 15,530 = **66.0%** 的合并负片网表点；
- 10 / 20 = **50%** 的合并面；
- 50 / 60 = **83%** 的原始负片部件（docs 16 §5、§13.2）。

Flip 金属也可以图元化（圆盘 + 两片 ±12.5° 扇 + JJ 引线 + 1.5 µm 倒角；
耦合器扇环 4 段），但金属本身静态、2,210 AEDT 点不是瓶颈（docs 16 §4），
优先级低于“负片换圆”。

### 阻塞点

1. **包含性证明**：必须证明 Flip 全部蚀刻轮廓都在 Moat 圆内；
   `MOAT_CLEARANCE` 或 `W_C1` 一改就可能破坏。当前余量 11 µm（docs 16 §5）。
   这条应写进合同，而不是靠注释。
2. **replica 命名/分组**：现在 Q 负片按单元命名（`etch_Q_chip_uN`），
   复制后需要新的命名与 `etch_group` 规则；`--keep-etch` 的按单元合并粒度
   会受影响（docs 16 §12）。
3. **`--keep-etch` 的 Unite 粒度**：合并圆面若与段式负片共边，必须保持严格重合；
   最近分支刚修过组名对象当 blank 的问题（`CHANGES.md` 2026-12-02；
   `build_hfss.py:4984-5017`），圆化时要复用同一规则。
4. **`merged_etches` 的静态资产属性**：换圆后仍不能在变量更新后重新 union；
   圆的中心/半径必须是表达式或静态值，不能依赖“更新后再合并”。
5. Flip 金属图元化的风险（1.5 µm 圆角、扇区并集顶点、镜像绕向）只在
   真要把金属也图元化时出现；负片换圆不需要动金属。

### 需要的门禁

- **离线 O-Q1**：对 10 个单元逐个算 `Moat circle − union(4 个 Flip etch 面)`
  的面积为 0（或所有顶点半径 ≤176−ε）；把最小余量写进合同。
- **离线 O-Q2**：圆面 vs 原合并面 bbox/面积/点数的等价报告；
  `replica` 只有一个模板时，10 个圆与模板 + 9 份复制逐一等距。
- **离线 O-Q3**：`--keep-etch` 组名、对象数（C 1 + Q 10）与默认 58/1771 基线
  的差异报告。
- **G2**：Q 层不参与 unite，倒角也不在 Q 上，理论上不需要 G2；但
  `ground_Q_chip − circle` 的 subtract 和 PEC 仍要在内网验证。
- **G3**：只有 Q 层随 L_c 真的移动时才需要；当前实测不动。

### 建议顺序

**第 1 个做。** 离线可完成等价性证明和合同检查；内网只需验证
subtract/PEC/`--keep-etch` 对象数。它是“全部原生变量化”里唯一
“收益大、几何最简单、等价性最容易证明”的一块。

---

## 5. 端口：积分线只收数字

### 当前表示

2 条端口，`ports[].formula` 全是数字：`x_end_um=±19200`、`y_um=0`、
`width_um=10`、`gap_um=5`、`orientation`（p1=−1、p2=+1；默认网表实测）。
装配层按 PF 选项算一次（`assemble.py:83-109`），导出端只序列化数值
（`netlist.py:1285-1325`），旧表达式字符串会被合同拒绝
（`netlist.py:2119-2158`）。
渲染端 `netlist_ports` 在实例帧里算 quad 和积分线
（`build_hfss.py:4228-4263`）；`add_ports` 建 4 点面，DrivenModal 下赋
`AssignLumpedPort`，Eigenmode 下默认 `AssignLumpedRLC`（R=50 Ω），
`port_termination="impedance"` 时改 `AssignImpedance` 50 Ω/sq
（`build_hfss.py:2835-2936`）。积分线的 Start/End 是 AEDT 里的两个数字。

### 依赖的参数

`L_bus`、`L_ext`（`x_end = sign·(L_bus/2+L_ext)`）、PF 的 `w`、`gap_bus`
（`assemble.py:89-108`）。不依赖 `L_c`、`L_total`、`arm_i`、`res_length_i`；
PF 固定，所以端口在当前轴下不动（docs 16 §9）。

### 跟变量动 / 静态

| 变量轴 | 端口行为 |
|:--|:--|
| `arm_i` / `res_length_i` / `L_c` / `L_total` | 不动（docs 16 §9） |
| `L_bus` / `L_ext` | `x_end` 动；端口面、积分线、C 地平面一起动 |

结论：当前轴下**静态 S**；只有开 `L_bus`/`L_ext` 轴才需要处理。

### 能否变量化

- **端口面：可以。** `CreateRectangle`（宽 `gap`、高 `width`）或用 polyline
  表达式；位置写成 `L_bus/2+L_ext`。
- **积分线：不可以。** AEDT 的 Start/End 只收数字，不接受表达式；
  N15 也明确“v2.0 不允许端口表达式”（docs 15 §3.5；
  `build_hfss.py:1115-1123`）。

### 阻塞点

1. **端口移动后必须重赋边界。** 变量更新只改变变量值；端口面若用表达式建，
   面会移动，但积分线 Start/End 仍是旧数字，边界也不会自动重建。
   必须在变量更新后删除旧端口面/边界，按新坐标重建并重赋
   （docs 16 §9；docs 15 §1.1）。
2. **`ports` 在 native 不变量里**（`build_hfss.py:600-603`）。
   `build_block` 要求轴包络内 `ports` 规范哈希完全相同
   （`native_sweep.py:844-851`）；端口一移动就会拒绝。
   所以端口移动轴要么把 `ports` 从“静态不变量”降级为“可重算”，
   要么明确不做原生。
3. **C 地平面/整条阵列会随 `L_bus` 动**，端口不是孤立问题（见 §2）。

### 需要的门禁

- **离线 O-P1**：端口面在 lo/anchor/hi 的几何与坐标；面位置表达式
  与 `L_bus/2+L_ext` 一致；端口数仍为 2。
- **离线 O-P2**：把 `ports` 从静态 digest 改成“锚点值 + 可重算公式”的合同变更；
  锚点处必须与旧数值逐位一致。
- **G2（若端口动）**：变量更新后删除并重建端口面 + 边界，
  检查 `AssignLumpedPort` / `AssignLumpedRLC` 成功、积分线端点与新面一致。
- **G3**：L_c 本身不动端口；若将来 L_c 实测移动整条阵列，则端口属于 G3 的
  “完全不动”不变量，不应重赋。

### 建议顺序

**最后；只在开 `L_bus`/`L_ext` 轴时做。** 当前轴下保持静态，不需要任何改动。

---

## 6. merged_etches：不重并的边界

### 当前表示

`merge_etches` 只合并 `local_contours` 里的 `subtract` 环，按
`instances[].etch_group` 分组；组内先做与渲染端同算法的卫生，再
`unary_union`，最后按 `FIT_SHARED`/`FIT_FREE` 拟合弧
（`netlist.py:834-947`）。段式负片（PF 缝、谐振器 cut）不在合并里，保持 raw。
默认 u10：11 组、20 个面、15,530 点；AEDT 实际收到 5,320 点
（C 5,280 + Q 40），原始部件 60 / 54,340 点（docs 16 §8 表）。

渲染端 `merged_etch_plan` 在 Global 建面并返回 `drop_names`
（`build_hfss.py:4125-4176`）；`--keep-etch` 再按 `etch_group` 并成 11 个对象
（`build_hfss.py:4984-5017`）。

### 依赖的参数

单元位置/朝向、`PITCH`、`L_bus`、`MOAT_CLEARANCE`、Cbit 的
`r_pad/gap/feed_width`、Flip 的几何参数。
对 `L_c` 200→240 和 `L_total` +100，docs 16 §8 实测 C/Q 每组 bbox 逐值相同，
所以当前轴下是**静态 S**。

### 跟变量动 / 静态

| 变量轴 | merged_etches |
|:--|:--|
| `arm_i` / `res_length_i` | 不动 |
| `L_c` / `L_total` | 实测不动（docs 16 §8、§14.1） |
| `L_bus` / `PITCH` | 随单元位置/地平面变；C 组和 Q 组都要动 |
| Cbit/Flip 几何参数 | C 组/Q 组动 |

### 能否变量化 / 不重并的边界

- **Q 组**：替换为 Moat 圆（§4），不再 union。
- **C 组**：10 个 Cbit 蚀刻轮廓互不相交；要么逐单元原生 pad-offset 图元，
  要么保留一条 528 点轮廓（§3）。
- **机制层建议**：保留 `merged_etches` 作为 fallback，新增“每实例的负片配方”
  （`etch_recipe`）或“静态资产清单”；渲染端优先用图元，失败回退合并面。
- **不重并的边界**：
  1. 只有 `local_contours` 的 subtract 环会被合并；段式负片永远 raw
     （`netlist.py:834-840`）。
  2. 变量更新后**不重新 union**。如果某个轴移动了组内任一实例，
     该组必须整组 `fallback`（N13/E19，docs 15 §2.4、§3.5），
     而不是拿旧合并面去 subtract。
  3. `--keep-etch` 要求合并面与段式负片严格共边；C 组与 `cut_uN_res`
     共边 31.6 µm，`FIT_FREE` 会退 `FIT_SHARED`（`netlist.py:921-927`；
     docs 16 §8）。
  4. Q 组的包含性证明（Flip etch ⊆ Moat 圆）是合同，不是注释。

### 阻塞点

1. **绝对世界坐标 + 不重并**：如果轴移动组内实例，现在的
   `check_native` 只比较 `audit.merged_etches` 的 digest
   （`build_hfss.py:1217-1221`），`build_block` 直接拒绝变化
   （`native_sweep.py:844-851`）；但渲染端没有“fallback”实现，
   仍会用合并面 subtract（`build_hfss.py:4568-4571`、`4744-4755`）。
   一旦有人绕过导出检查，就是静默错几何。
2. **N13 只有文档，没有实现**：需要显式的“轴 → 组内实例”映射和
   `fallback` 分支。
3. **C 组精度**：Cbit 5 µm offset / 1.5 µm 凹角（§3）。
4. **Q 组包含性**：`MOAT_CLEARANCE`/`W_C1` 改动会破坏。
5. **`--keep-etch` 粒度**：11 个对象（C 1 + Q 10）是联机基线；
   Q 圆化/复制后命名规则要重定。

### 需要的门禁

- **离线 O-M1**：轴包络两端比较 `merged_etches` 的每个组：
  成员实例的 `pos/orientation/local_contours` 是否变化；
  变化则该组必须标 `fallback`，不参与原生。
- **离线 O-M2**：Q 圆包含性；C 组与段式负片共边检查。
- **离线 O-M3**：`--keep-etch` 合并后的对象数/组名与 11 个对象的对照。
- **G2**：`ground − merged` 的 subtract 在变量更新后仍有效；
  `--keep-etch` unite 不产生 `_2` 名字（最近分支刚修，`CHANGES.md` 2026-12-02）。
- **G3**：L_c 若真的移动 Cbit/Flip/Moat，必须先有 fallback，再谈 G3。

### 建议顺序

**第 1 步与 Q 圆一起做**（Q 组换圆、C 组保留 raw fallback）；
C 组图元化排在 Cbit 原型之后。任何时候都不在变量更新后重新 union。

---

## 7. 桥：固定座数、位置表达式、区间计划

### 当前表示

参数配方，无点列：57 颗种子 / 571 座；总线 13/177、支节 4/224、臂 40/170
（docs 16 §6 表）。工艺表 `SIZES` 16/24/36、`AB_H=2.47`、`PITCH=200`、
`MIN_SG=2.0`、`MIN_EDGE=4.0`（`src/toolbox_metal/bridges.py:21-31`）。
总线/支节种子由 `_resolve_bridges` 生成（`netlist.py:1143-1282`），
臂种子由 `resonator_bridges` 从 trace 外环找水平长边（`bridges.py:162`）。
渲染端 `netlist_bridge_items` 把种子展开成逐座（`build_hfss.py:4266-4304`），
`build_bridges` 每段建 1 座（1 顶板 + 2 桥墩），再 `DuplicateAlongLine`
复制 `n−1` 份（`build_hfss.py:3583` 起）。
native 侧只把臂桥写成 `frame=global` 配方：固定 `duplicate.count=n`，
`plate origin/size` 是表达式（`native_sweep.py:489-538`；
`build_hfss.py:1549-1614`）。

### 依赖的参数

- 总线：`L_bus`、`L_ext`、支节位置、耦合窗口（`L_c`）→ 自由区间和座数。
- 支节：`d`、`R`、`L1..L4`、`w_stub`、`gap_stub` → 水平段位置。
- 臂：trace 外环、臂长、`L_c`、`L_total` → 运行段位置和座数。
- 尺寸：`SIZES` + `size_of` 的 `s` 收紧 + `pick_size`。

### 跟变量动 / 静态

| 变量轴 | 座数 | 位置 |
|:--|:--|:--|
| `arm_i` / `res_length_i` | 不变（170 臂座） | 臂座随臂左端移动；native 已用表达式 |
| `L_c` | 总线 177→175（`feed_M` 少 2 座），支节 224、臂 170 不变（docs 16 §6） | 臂座平移（u0 `res_run0` 首座 +5 µm），总线座随禁区变 |
| `L_total` | 177/224/170 不变 | 臂座随 arm 重排（docs 16 §6） |
| `L_bus` | 总线区间变，座数会变 | 全部 x 位置变 |

### 能否变量化

- **位置表达式：能。** 臂桥已经这样做：每段固定 `n`/`size`，
  `s0`/`y` 通过仿射拟合写成变量表达式（`native_sweep.py:794-825`）。
- **固定座数：必须。** `DuplicateAlongLine` 的 count 在建模时烤死，
  变量只能移动实体，不能增删；区间内任何段座数变化就不能原生
  （docs 15 §3.4、docs 13 §8.1）。
- **总线/支节桥**：当前 native 没有配方（`_bridge_recipes` 只收
  `sd.get("unit")==unit` 的臂桥，`native_sweep.py:495-497`）。
  对 `arm_i`/`res_length_i` 轴它们不动，所以保持静态 S；
  对 `L_c` 轴，总线座数会变，必须走区间计划或回退逐值，不能直接原生。

### 阻塞点

1. **座数变化**：`L_c` 200→240 总线 177→175（docs 16 §6），
   `feed_M` 至少两段变座；任何一段变座都不能用当前“固定 count”的 native 配方。
2. **区间计划只支持 L_c 平移轴**：`bridge_plan.apply` 只认 `param=="L_c"`
   （`bridge_plan.py:232-237`），臂座净距用的是半移 `(hi−anchor)/2`，
   不是 `Δarm=(L_total−anchor)/4`（docs 15 §1.4 第 6 条、docs 13 §3.4）。
3. **`check_native` 的桥 footprint 只查了 x/y**：`_native_check_bridge_footprint`
   读 `a`、`b`，检查板中心 x 在宿主直段内、y 在运行中线；**没有检查
   `c`/`d` 桥墩、也没有检查板宽 `b` 与走线/禁区的关系**
   （`build_hfss.py:977-1038`）。docs 15 §1.4 第 1 条、§3.4 要求完整
   footprint x/y/b/c/d。
4. **`DuplicateAlongLine` 的克隆语义**：桥板用 `Numclones` 含原始总数，
   sheet 复制用“新增数”并探测（`build_hfss.py:4466-4482`）；
   两套语义不同，变量化后自检仍要按实际对象数。
5. **`bridge_plan` 与 native 是两条路径**：前者固定世界坐标，
   后者要求位置随变量移动；不能把 `plan` 的绝对 seeds 直接当 native 表达式。

### 需要的门禁

- **离线 O-B1**：`check_native_plan` 的完整 footprint：x/y、板宽 `b`、
  桥墩 `c/d`；在轴两端都检查座数不变、桥板/桥墩在窗口/运行段外。
- **离线 O-B2**：从 seeds 重算指纹和 `seats.total`；空 seeds/缺 grid 拒绝
  （docs 15 §1.4 第 3/4 条）。
- **离线 O-B3**：`L_c` 的区间计划与 native 的关系：若某段座数变，
  该段标 F；若不变，给出 `s0/y` 的仿射表达式。
- **G2**：变量更新后位置表达式移动，但 `DuplicateAlongLine` 的 count
  不变；检查没有桥座进入禁区/离开运行段。
- **G3**：L_c 条件下总线座数变化与臂座端点；必须与区间计划/回退一起过。

### 建议顺序

**臂桥已完成，保持。** 总线/支节桥在开 `L_c`/`L_bus` 轴前，先补
O-B1/O-B2 的离线检查，再决定哪些段能固定座数。L_c 原生必须排在
区间计划、座数固定和 G3 之后。

---

## 8. L_c：G3 条件轴，当前为什么拒绝

### 当前表示

- `spec.NATIVE_L_C_ALLOWED=False`（`spec.py:135`）；
- `build_block` 只要轴名命中 `COUPLING_NAME_RE` 就直接报错
  “L_c/耦合轴，v1 禁止原生”，**不看** `NATIVE_L_C_ALLOWED`
  （`native_sweep.py:709-717`）；
- `build_hfss.check_native` 也无条件拒绝（`build_hfss.py:1111-1112`）；
- 只有 `native_sweep.validate` 看 flag（`native_sweep.py:1156-1161`）。
- docs 15 的 N17 说“条件轴必须 `l_c.allowed=true` 且有 `validated_by`”，
  但代码里没有这两个字段。

### 依赖的参数 / 会动什么

`L_c` 改的是耦合段长度 `cl`。按 docs 16 的实测（200→240）：

- `uN_res.pos_x_um` 移动 −20 µm；局部耦合段 `±100 → ±120`，窗口右沿固定；
- 臂长按公式 `−Δcl/4` 变短（docs 16 §2）；
- `res_shorted_end_ground` 特征点随近端平移 −40 µm（docs 16 §11）；
- `tip_23deg` 在第一转弯弧与总线缝交点，全局位置保持不动；
- Cbit/Flip/Moat 位置、`local_contours`、`merged_etches` bbox 实测不变
  （docs 16 §3、§4、§5、§8、§14.1）；
- 总线桥 177→175，支节/臂座数不变（docs 16 §6）。

几何上，谐振器 trace/cut 的段端点对 `cl` 是仿射的（耦合段 `±cl/2`，
臂左端 `x1−arm`，`arm=(L_total−cl−竖段+倒角)/n_arms` → `3cl/4 + 常数`），
所以“表达式化”本身不是难点。难点在下面五条。

### 当前为什么拒绝（按门禁顺序）

1. **轴名硬门**：三份实现不一致，`build_block` 和 `check_native` 都无条件
   拒绝（`native_sweep.py:709-717`、`build_hfss.py:1111-1112`）；
   `NATIVE_L_C_ALLOWED` 只在 `validate` 生效（`native_sweep.py:1156-1161`）。
   这不是“条件轴”，是“硬禁止 + 一个死 flag”。
2. **不变量门禁（最实质）**：`_native_invariants` 含 `features`、`ports`、
   `chips`、`merged_etches` 等（`build_hfss.py:865-876`、`:600-603`）；
   `build_block` 要求轴样本的规范哈希逐字节相同（`native_sweep.py:844-851`）。
   L_c 让 `res_shorted_end_ground` 移动 −40 µm，`features` 哈希必变，
   所以即使轴名放行也会被 N12/N16 拒绝。
3. **桥座数**：总线 `feed_M` 177→175（docs 16 §6）；`DuplicateAlongLine`
   的 count 固定，任何段座数变化都不能原生（docs 15 §3.4）。
   臂座数 170 不变，但位置要随 `cl` 重新拟合；当前 native 桥配方只覆盖臂桥，
   且 `check_native` 的 footprint 不完整（§7）。
4. **`merged_etches` 的结论未定**：docs 15 说 L_c 会平移 Cbit/Flip/Moat
   并移动合并组（docs 15 §3.2、§7；docs 16 §14.1 指出该描述偏大）；
   docs 16 的实测说不动
   （docs 16 §14.1）。在重新实测前，无法判断 N13 是需要 fallback 还是不需要。
   若真移动，当前渲染端没有 fallback（§6），会静默用旧合并面。
5. **运行时 unite/fillet**：短接端和它对应的 unite 边界移动，
   倒角目标也移动；G3 要求变量更新后 unite/fillet 仍有效、目标重算。
   当前没有更新后重算/重倒（§1.3、§9），只有 G2 最小探针 PASS，
   完整 u10 未做（docs 15 文档头）。

另外，C 地平面 x 极值由 PF 支节尖端主导（docs 16 §7），L_c 的几十 µm
移动不会改变 chips；但这是“当前设计”的结论，不是合同保证。

### 能否变量化

**有条件能。** 一旦满足：

- 轴名策略三处统一，条件块 `l_c.allowed` + `validated_by` 真正实现；
- `features` 从“静态 digest”升级为“可重算 + 端点一致”（短接端/23°）；
- 总线桥座数在区间内固定（区间计划）或该段回退；臂桥位置表达式 + 完整 footprint；
- `merged_etches` 的组内实例是否移动有实测结论，移动则整组 fallback；
- unite/fillet 在变量更新后仍有效（G3）。

### 需要的门禁

- **离线 O-L1**：在 cl=200/220/240（或包络）三处导出，逐字节比较
  `features/chips/merged_etches/bridge seeds`，给出“动/不动”的确定结论，
  解决 docs 15 vs docs 16 的冲突。
- **离线 O-L2**：谐振器 trace/cut 的表达式仿射拟合（`3cl/4 + 常数`），
  残差 ≤1e-6 µm；短接端特征点重算公式与几何端点一致。
- **离线 O-L3**：总线桥区间计划固定座数，或标 F；臂桥 footprint x/y/b/c/d。
- **G3（必须内网）**：实例 CS 原点表达式、短接端/23° 特征、合并组 fallback、
  桥座端点、unite/fillet 运行时全部通过（docs 15 §3.6）。
- **G2 先行**：完整的 u10 臂长轴 G2 必须先 PASS；G3 不能跳过 G2。

### 建议顺序

**最后；第 8 步。** 前七步（Q 圆、首个轴 G2、特征重算、桥 footprint、
合并 fallback、Cbit 决策、PF 静态确认）没有完成前，不打开 L_c。

---

## 9. 倒角：82 个目标在变量更新后的重算/存活

### 当前表示

7 个特征类、82 个点 = 5N + 8n（N=10, n=4）：

| class | 数量 | 来源 |
|:--|--:|:--|
| `res_shorted_end_ground` | 2×10 | 耦合段近端缝外沿两点 |
| `cbit_gap_CD` | 2×10 | Cbit 脖子–圆盘缝 C/D 两点 |
| `tip_23deg` | 1×10 | 第一转弯缝外沿与总线缝下沿交点 |
| `stub_tip_ground` / `stub_tip_metal` | 2×4 / 2×4 | 支节末端缝/金属 |
| `stub_base_gap_CD` / `pf_metal_AB` | 2×4 / 2×4 | 支节基部/ T 结金属 |

（docs 16 §11 表；默认网表 `features` 实测 82 条，按类计数一致。）

`features[]` 是导出时算好的世界坐标点列（`netlist.py:1580-1596`；
`contribution.py:539-575`），渲染端 `feature_fillet_targets` 只按
`ground_<chip>` 分组，不重算（`build_hfss.py:4212-4223`）。
unite 之后 `fillet_after_unite` 在存活地面上找顶点：距离目标 ≤0.5 µm、
夹角 <170° 才倒，半径 1.5 µm（`build_hfss.py:2459`、`:2743-2787`）。

### 依赖的参数

- `res_shorted_end_ground`：随 `L_c` 近端平移 −Δcl（docs 16 §11）。
- `tip_23deg`：全局位置由耦合段右沿决定，L_c 下不动（docs 16 §11）。
- `cbit_gap_CD`：随 Cbit 参数（r_pad/feed_width/gap），当前轴下不动。
- PF 四类：随 PF 参数，当前轴下不动。
- `L_total`：82 个点在 +100 µm 探针下全部不动（docs 16 §11）。

### 能否变量化

倒角本身已经是原生 AEDT 操作（`oEditor.Fillet`），不是多边形迁移问题。
变量化要解决的是：

1. **目标点重算**：从实例参数重算 xy，而不是长期依赖网表里的绝对点；
2. **变量更新后重倒**：unite 后的地面拓扑可能变，旧倒角可能失效或
   目标漂移；需要“更新 → 重算目标 → 重倒”。

### 阻塞点

1. **features 是不变量**：`NATIVE_INVARIANTS` 含 `features`
   （`build_hfss.py:600-603`），`build_block` 要求包络内逐字节相同
   （`native_sweep.py:844-851`）。L_c 一动短接端就拒绝（§8）。
2. **没有更新后重倒**：`fillet_after_unite` 只在建模时调用一次
   （`build_hfss.py:4827-4849`）；变量更新后没有二次入口。
3. **0.5 µm 选点容差**：目标点若漂移超过 0.5 µm，找不到顶点；
   若附近有另一个尖角，可能选错（夹角检查降低风险但不消除）。
4. **unite 拓扑**：短接端/ Cbit 焊盘与地的 unite 边界移动后，
   倒角顶点是否仍存在，必须 G3 实测。
5. **Cbit C/D 与蚀刻精度绑定**：若 Cbit 蚀刻图元化，C/D 点必须同步重算（§3）。

### 需要的门禁

- **离线 O-F1**：从实例参数重算 82 个点，与锚点网表的 `features` 逐点比较
  （≤1e-6 µm）；在轴两端重算，短接端按 `−Δcl`、23° 按右沿固定。
- **离线 O-F2**：把 `features` 从“静态 digest”改成“锚点值 + 重算函数”
  的合同变更；锚点必须逐位一致，否则默认导出字节会变。
- **离线 O-F3**：目标类计数仍为 82（或按 N/n 的公式），类不能丢。
- **G2（必须内网）**：变量更新 → unite 仍有效 → 82 个目标重算 →
  fillet 成功计数与锚点一致；失败即停，不静默跳过。
- **G3（必须内网）**：L_c 下短接端移动、23° 不动、unite/fillet 全链路。

### 建议顺序

**第 3 步（在 Q 圆和第 1 轴 G2 之后，L_c 之前）。**
对臂长/腔长轴，82 个点全部不动，可以先只做 O-F1/O-F2 的离线重算证明；
对 L_c，必须在打开轴之前完成重算 + 重倒 + G3。

---

## 10. 总表

| 部分 | 当前网表形态 | 当前 native 覆盖 | 依赖参数 | 目标状态 | 主要阻塞 | 门禁 | 顺序 |
|:--|:--|:--|:--|:--|:--|:--|--:|
| PF bus/支节/负片 | 段参数 + 10 张 sheets | 无 | `L_bus/L_ext/L1..4/d/R/w_stub/gaps/stub_offset` | S（当前轴）/ N（仅 L_bus） | T 结共边、缝起点 y=0、末端短接；L_bus 连带阵列 | 离线 O-PF1/2；G2 仅 L_bus | 8 |
| 谐振器 trace/cut | 段参数 + 2 张 sheets | **N**（单个 `--native-unit`，arm/res_length） | `L_total/L_c/arm/fillet` | N（全阵列需多轴） | 缝端帽、近端平切、23° 尖角；单轴限制 | G2（已最小探针）/ G3（L_c） | 2 |
| Cbit pad | 点列 458 点 | 无 | `r_pad/bar/neck/fillet` | N 或 S | 金属可图元，1.5 µm 圆角 | 离线 O-C1 | 6 |
| Cbit etch | 点列 1215→528 点，合并 | 无 | `gap/feed_width/r_pad` | F / 近似 N | 5 µm offset + 1.5 µm 凹角；C/D 点；共边 | O-C1/O-C2；G2 仅移动 | 6 |
| Flip 金属 | 点列 4 行/单元，replica | 无 | Flip 参数 | S | 图元化非必需；镜像/圆角 | 离线 O-Q2（仅换圆时） | 5 |
| Flip 负片 + Moat | 点列 4+1 行 → 合并圆 | 无 | `MOAT_CLEARANCE/W_C1`、单元位置 | **N（圆）/ S** | 包含性、replica 命名、keep-etch | O-Q1/Q2/Q3；G2 subtract | **1** |
| 端口 | 数值 formula | 无 | `L_bus/L_ext/w/gap` | S / 条件 N | 积分线只收数字；移动后重赋 | O-P1/P2；G2 仅移动 | 7 |
| merged_etches | 11 组 20 面 | 无 | 单元位置、Cbit/Flip 参数 | S + Q 圆；C 组 F | 不重并；N13 未实现；C 组精度 | O-M1/M2/M3；G2/G3 | 1/6 |
| 总线/支节桥 | seeds 57 座 571 | 无 | `L_bus/L_ext/L_c/PF` | S（当前轴）/ F（L_c 座变） | 座数变化、区间计划只 L_c | O-B1/B2/B3；G2/G3 | 3 |
| 臂桥 | seeds → native 配方 | **N**（arm/res_length） | `arm/L_c/L_total` | N | footprint 不全（c/d/b） | O-B1；G2/G3 | 3 |
| 地/衬底/空气盒 | 数值矩形 | 无 | `L_bus`、chips | S | 仅 L_bus 时随 C 极值 | 离线 O-PF2 | 8 |
| 倒角 82 点 | 特征类 + 绝对 xy | 部分（建模时） | `L_c` 短接端、Cbit/PF 参数 | S / 可重算 | features 不变量；无更新后重倒 | O-F1/F2/F3；G2/G3 | 3 |

---

## 11. 三个“下一步最该做”的项

### 第 1 项：Q 层 Moat / 合并负片 → 每个单元一个圆（先做）

- **为什么**：66.0% 的合并负片网表点、50% 的合并面、83% 的原始负片部件
  （docs 16 §5、§13.2）；合并后就是半径 176 的圆，Flip 蚀刻到圆边还有
  ≥11 µm 余量（docs 16 §5）。
- **离线可做**：O-Q1 包含性、O-Q2 圆等价、O-Q3 `--keep-etch` 组名/对象数；
  合同新增“Moat 圆 ⊇ Flip etch”检查。
- **内网必须验证**：subtract、PEC、`--keep-etch` 的 11 对象命名/Unite；
  对象数从 58 基线如何变化要写进报告。**这一步的几何证明可离线完成，
  联机验收必须等内网。**

### 第 2 项：首个轴（arm_i / res_length_i）的完整 G2

- **为什么**：这是当前唯一已实现的连续几何变量轴（`native_sweep.py:541-565`）；
  不把它在完整 u10 上跑通，后面的 L_c、特征重算、桥 footprint 都没有基线。
  注意当前 CLI 一次只导出一个 `--native-unit` 的轴（`export_ir.py:388-441`），
  完整 u10 的 G2 要么先补多轴导出，要么明确“只扫一个腔”的验收范围。
- **离线可做**：`check_native` + `--dry-run` + 配方与 sheets 的面积/端点对照
  （已有 `test_native_sweep.py:277-330`）；82 个特征点、571 座、2 端口的
  静态数字核对。
- **内网必须验证**：变量写入 → 建几何 → subtract → unite → fillet → PEC →
  端口 → 桥；确认 unite/fillet 在变量更新后仍有效、桥座数不变、
  对象数符合预期。**这是纯内网门禁，离线不能替代。**
  docs 15 目前只记录“G2 最小探针 PASS，完整 u10 未做”。

### 第 3 项：特征点重算 + 变量更新后重倒 + 桥 footprint 全字段

- **为什么**：L_c 的所有拒绝理由里，最实质的是 `features` 不变量
  （短接端 −40 µm）和桥座数/ footprint；不解决这两条，L_c 不可能通过 G3。
- **离线可做**：O-F1/F2/F3（82 点重算、合同从 digest 改为重算）、
  O-B1/B2（x/y/b/c/d、座数、指纹重算）、O-L1（L_c 实际动什么的实测表）。
- **内网必须验证**：G2 扩展（更新后重倒、桥座不进禁区）、
  然后才是 G3（L_c 条件轴）。**重倒和桥座端点必须在内网做；
  O-L1 的“Cbit/Flip/Moat 是否随 L_c 动”也必须用内网导出定论，
  因为 docs 15 和 docs 16 目前冲突。**

### 三个下一步的依赖关系

```text
Q 圆（离线证明 + 内网 subtract/keep-etch）
        │
        ▼
首个轴 G2（内网，完整 u10）
        │
        ├──► 特征点重算 / 重倒（离线 + G2 扩展）
        ├──► 桥 footprint 全字段（离线 + G2 扩展）
        │
        ▼
L_c 条件轴 G3（内网；需先解决 docs 15/16 的 L_c 冲突）
```

---

## 12. 必须等内网 / 可以现在离线做

### 必须等内网（离线无法证明）

1. 变量更新后 unite/fillet/PEC 是否仍有效（G2 完整 u10）。
2. `--keep-etch` 的 Unite 组名/对象数（最近修过，`CHANGES.md` 2026-12-02）。
3. 变量更新后 subtract 的几何结果与端口重赋边界（G2/G3）。
4. L_c 条件轴的全部运行时（G3：CS 原点、短接端/23°、合并 fallback、桥座端点）。
5. 最终交付只能用默认整套重建；原生只用于趋势/调值（docs 15 §6 开放决策 4）。

### 现在可以离线做

1. Q 圆包含性/等价性合同（O-Q1/Q2/Q3）。
2. 82 个特征点的重算函数与端点对照（O-F1/F2/F3）。
3. 桥 footprint x/y/b/c/d + 座数/指纹重算（O-B1/B2）。
4. L_c 三值导出对比，解决 docs 15/16 的 “动不动” 冲突（O-L1）。
5. Cbit 蚀刻图元原型的面积/Hausdorff 验收（O-C1，决定 F 还是 N）。
6. 三份 native 实现的 L_c 策略统一（`build_block` / `validate` /
   `check_native` 的 allowed 语义），先做成负向测试，不接 AEDT。

### 不应现在做

1. **不要把 Cbit 蚀刻近似图元直接替掉 528 点轮廓**：Hausdorff 和 C/D 点
   没有离线验收前，收益不值风险。
2. **不要在变量更新后重新 union `merged_etches`**：这会改变拓扑和共边，
   必须走“静态资产 + fallback”。
3. **不要先开 L_c 再补 G3**：docs 15/16 对 L_c 的移动范围还没有一致结论；
   先做 O-L1。
4. **不要把 PF 图元化当成第一批**：当前轴下 PF 完全静态，收益只有
   “少 10 张负片”，远小于 Q 圆和首个轴 G2。

---

## 13. 引用基线

- docs 15：`15-contract-v2.md`（G1 PASS、G2 最小探针 PASS、G3 未做；
  N01–N17；三份默认哈希与 571 座）。
- docs 16：`16-modeling-inventory.md`（§0 全局计数、§1 PF、§3 Cbit、
  §4 Flip、§5 Moat、§6 桥、§8 merged_etches、§9 端口、§11 倒角、
  §12 replica、§13.1 总表、§13.2 三项建议、§14 文档漂移）。
- 默认网表：`src/out/u10_netlist.json`（v1；41 实例、82 features、
  11 个 merged 组、57 seeds/571 座、2 端口）。
- 关键代码：`src/toolbox_metal/native_sweep.py`、`src/out/build_hfss.py`、
  `src/exporters/netlist.py`、`src/exporters/export_ir.py`、
  `src/designs/assemble.py`、`src/spec.py`、`src/qlibrary/cbit.py`、
  `src/qlibrary/flip_q.py`、`src/qlibrary/qubit_moat.py`、
  `src/toolbox_metal/bridges.py`、`src/toolbox_metal/bridge_plan.py`。
