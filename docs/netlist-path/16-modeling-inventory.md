# 16 · u10 建模清单：每一部分现在怎么建

> 目的：把 `out/u10_netlist.json` 里每一类几何“在网表里长什么样、渲染端用什么
> AEDT 操作建出来、实测多少个片/点”逐项写清，作为后续把多边形负片换成原生
> AEDT 图元的依据。本文只读代码和网表，不改产品代码，不连 AEDT。
>
> 基线：`modeling-inventory` 分支，基于 `main` `30e6bec`。
> 网表：`src/out/u10_netlist.json`（`format=qaotu-netlist`，`version=1`）。
> 离线工具：`docs/netlist-path/inspect_netlist.py`、`build_hfss.construct_sheets`、
> `build_hfss.merged_etch_plan`、`build_hfss._segments_pts`。
> 联机对象数引用 [05-render.md](05-render.md) 2026-11-24 的实测，本次没有重连。

## 0. 计数口径

同一块几何有四种数量，本文每节都写到其中相关的几种，避免“点数”混口径：

| 口径 | 定义 | 怎么量 |
|:--|:--|:--|
| 网表原始点 | `instances[].local_contours[].local_rings` 的外环 + 孔点数，未做卫生 | 直接读 `u10_netlist.json` |
| 网表合并点 | `merged_etches[].merged_surfaces[].exterior` + `holes` 的点数 | 直接读 `u10_netlist.json` |
| 构造点 | `construct_sheets()` 卫生后的环点数；段式片按 `_segments_pts` 的点数计 | `build_hfss.construct_sheets` |
| AEDT 点 | `_segments_pts()` 真正交给 `create_polyline` 的点；一个 Arc 段占 3 个点 | `build_hfss._segments_pts` |
| 联机对象 | AEDT 里实际存在的 sheet / solid 数 | 引用 05-render.md 的联机实测 |

全局基线（`u10_netlist.json`）：

| 项 | 数值 |
|:--|--:|
| 实例 | 41（PF 1 + 谐振器 10 + Cbit 10 + Flip 单元 10 + Moat 10） |
| 展平段 | 58（bus 4 + stub 4 + coupling 10 + arm 40） |
| 构造片（原始） | 140 = 金属 65 + 负片 75 |
| 构造片（合并后） | 100 = 金属 65 + 合并负片 20 + 段式负片 15 |
| `local_contours` 原始点 | 79,797（110 行） |
| `construct_sheets` 构造点 | 50,418（140 张） |
| 最终 AEDT 点 | 10,048（100 张） |
| 联机对象（无桥 / 有桥） | 58（55 面 + 3 实体）/ 1771（626 面 + 1145 实体） |
| 桥种子 / 桥座 | 57 / 571 |
| 倒角目标 | 82 |
| 端口 | 2 |

联机 58 的构成可以直接离线拆出来：55 面 = 2 张地 + 40 张未被 unite 消耗的金属
+ 2 张端口面 + 11 张 `--keep-etch` 合并负片；3 实体 = 两块衬底 + 空气盒。
1771 = 58 + 571 张桥板 + 1142 个桥墩。

---

## 1. PF：bus、4 根 stub、T 结 R=50、PF 金属合并

**参数来源**

`spec.PF_OPTS`（[`src/spec.py:74`](../../src/spec.py#L74)）：`L1..L4=11280um`、
`L_bus=30000um`、`L_ext=2000um`、`d=100um`、`R=50um`、`w=10um`、
`w_stub=20um`、`gap_bus=5um`、`gap_stub=3um`、`stub_offset=4000um`、
`n_stubs=4`。装配时 `L_ext` 自动放大到 `stub_offset + 200um = 4200um`，否则
下排支节落在总线外（[`src/designs/assemble.py:443`](../../src/designs/assemble.py#L443)）。
几何定义在 [`src/qlibrary/purcell_filter.py:187`](../../src/qlibrary/purcell_filter.py#L187)，
支节点列在 [`stub_points`](../../src/qlibrary/purcell_filter.py#L72)，布局在
[`stub_layout`](../../src/qlibrary/purcell_filter.py#L141)。

**网表现状**

混合形态：

- 实例 `pf` 有 7 条段（3 条 `role=bus` + 4 条 `role=stub`），只存参数：
  `x0_um/x1_um/y_um`，或 `xj_um/length_um/side/sy/d_um/R_um/butt_join="bus_edge"`。
- 实例 `pf` 有 `sheets`：10 张图元配方（`bus_pf`、`gap_bus_pf`、4 组
  `stubN_pf`/`gap_stubN_pf`），每张是 `segments` 段列表（直线 + 圆弧），
  由 [`segment_sheets`](../../src/exporters/contribution.py#L404) 调用
  [`cpw.pf_bus_segments`](../../src/toolbox_metal/cpw.py#L161) /
  [`cpw.pf_stub_segments`](../../src/toolbox_metal/cpw.py#L182) 生成。
- 没有多边形点列。

几何要点：总线是 38400 × 10 µm 的矩形（半宽 19200）。每根支节从总线边缘
`y=5` 起竖直走到 `y=50`，再以 `R=50` 的 90° 弯头转到 `y=100` 的水平段；
金属圆弧内外半径 40/60，缝圆弧内外半径 37/63。支节末端是方头，缝不绕端头，
所以支节末端短接到地。总线上没有单独的 T 结圆角：支节金属与总线
`butt_join="bus_edge"` 共边，支节缝从总线中心线 `y=0` 起切（
[`cpw.py:186`](../../src/toolbox_metal/cpw.py#L186)），这就是 T 结的实际形状。
`R=50` 指支节弯头，不是总线交点的倒角。

**渲染端怎么建**

[`construct_sheets`](../../src/out/build_hfss.py#L2750) 逐张照抄 `sheets`；
[`render_netlist`](../../src/out/build_hfss.py#L3176) 在 `CS_pf`
（[`_instance_cs`](../../src/out/build_hfss.py#L3048)，原点 0,0）里：

1. `add_polyline_segments`（[`build_hfss.py:1497`](../../src/out/build_hfss.py#L1497)）
   对每张片调用 `CreatePolyline`，`segment_type` 为 `Line`/`Arc`，
   `cover_surface=True`、`close_surface=True`。总线是 4 条直线；每根支节是
   6 线 + 2 弧。
2. 负片 `gap_bus_pf`、`gap_stubN_pf` 与金属一起作为 subtract 工具：
   `ground_C_chip − (etches ∪ metals)`，`keep_originals=True`
   （[`build_hfss.py:3370`](../../src/out/build_hfss.py#L3370)）。金属也参与减法，
   是为了让地平面不与被金属覆盖的区域重叠；金属片本身保留。
3. 地平面减完后，`pf_metal` 组按 `stub1..4 → bus → ground` 成对 `unite`
   （[`unite_steps`](../../src/out/build_hfss.py#L3005)），共 5 步。
4. PEC：unite 后仍存活的 `bus_pf`/`stubN_pf` 进 `Metal_PEC`
   （[`build_hfss.py:3440`](../../src/out/build_hfss.py#L3440)）。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 构造片 | 10（金属 5 + 负片 5） | `construct_sheets` |
| 网表段 | 7（3 bus + 4 stub） | `instances[pf].segments` |
| 每张 AEDT 点 | 总线 4；支节 10（6 线 + 2 弧） | `_segments_pts` |
| PF 合计 AEDT 点 | 88（金属 44 + 负片 44） | 10 张相加 |
| unite 步 | 5（4 支节并入 bus，bus 并入地） | `unite_steps` |
| 联机对象 | 5 张金属全部被 unite 消耗，最终并入 `ground_C_chip` | 05-render.md |

**随参数移动**

不随 `L_c`、`L_total` 移动。PF 固定在 `x=0`，几何只随 `L_bus`、`L_ext`、
`L1..L4`、`d`、`R`、`w_stub` 变。网表 `variables` 恒为 `{}`
（[`netlist.py:1711`](../../src/exporters/netlist.py#L1711)），没有原生变量。

**能否改原生图元配方**

能，而且改动很小：

- 总线：`CreateRectangle`，origin `(-hx, -w/2, z)`，sizes `(2hx, w)`；
  缝 `CreateRectangle` 用 `hx+gb`、`w/2+gb`。
- 支节：保留现有 `CreatePolyline`（2 弧 + 6 线），把 `xj`、`L1..L4`、`d`、`R`、
  `w_stub` 写成 AEDT 变量表达式；或拆成“竖直矩形 + 水平矩形 + 两个 90° 环扇 +
  缝的对应图元”，图元数会从每张 8 段变成 4–6 个，收益不大。
- 阻塞点：T 结是共边而非重叠，缝从总线中心线起切；支节末端缝不绕端头。
  用矩形拼接时必须保住这两条，否则缝宽和短接端会变。
- 节省：AEDT 点 88 → 约 30；占总 AEDT 点的 0.9%，不是点数瓶颈。

**迁移优先级：低。** 几何已经紧凑、与两个扫参轴无关，改原生的收益主要是
“不再有 10 张负片”，不是点数或速度。

---

## 2. 谐振器：直臂、耦合段、90° 弯、短接端、23° 尖角、耦合窗口

**参数来源**

`spec.RES_LENGTHS`、`COUPLING_LENGTHS`、`RES_PITCH=50um`、`TURN_FILLET=25um`、
`FIRST_TURN_GAP=100um`、`RES_LENGTH_SHORTEN=500um`、`RES_END_EXTENSION=500um`
（[`src/spec.py:18`](../../src/spec.py#L18)、[`:86`](../../src/spec.py#L86)）。
臂长由腔长反解：`arm=(L_total − cl − 竖段 + 倒角损失)/n_arms`
（[`src/toolbox_metal/resonator_tools.py:63`](../../src/toolbox_metal/resonator_tools.py#L63)）。
局部几何在 [`src/qlibrary/hanger_resonator.py:177`](../../src/qlibrary/hanger_resonator.py#L177)；
中心线倒圆在 [`_fillet_polyline`](../../src/qlibrary/hanger_resonator.py#L33)，
导出端用同一语义的 [`cpw.fillet_polyline`](../../src/toolbox_metal/cpw.py#L234)。

**网表现状**

混合形态：

- 实例 `uN_res` 有 5 条段：`coupling`（`x0_local_um=-cl/2`、`x1_local_um=+cl/2`、
  `y_local_um=-15`）+ `res_run0..3`（`x0_local_um`、`x1_local_um`、`y_local_um`、
  `index`）。只存中心线参数。
- `sheets` 2 张：`trace_uN_res`（金属）与 `cut_uN_res`（负片），每张是段列表。
  由 [`cpw.resonator_segments`](../../src/toolbox_metal/cpw.py#L315) 生成：
  中心线 → 25 µm 倒圆 → 左/右偏移 `w/2`（金属）或 `w/2+g`（缝）→ 端帽。
- 没有多边形点列。

几何：耦合段长 `cl=200`，中心线 `y=-15`；第一臂 `y=-115`（`first_turn_gap=100`），
随后每臂下移 `pitch=50`，共 4 臂，末臂再沿 +x 延 `last_arm_extra=500`。
所有转弯 25 µm 倒圆；耦合段近端 `x0=-100` 短接到地；第一转弯缝外沿与总线缝
下沿相交处是 23° 尖角（`tip_23deg` 特征）。

**渲染端怎么建**

在 `CS_uN_res` 里对 2 张片调用 `add_polyline_segments`：

- 金属环：30 段（14 线 + 16 弧），`CreatePolyline` 一次成面。
- 缝环：34 段（15 线 + 19 弧），同样一次成面。
- 负片参与 `ground − (etches ∪ metals)`；金属 trace 之后按
  `res_short_ground` 与地成对 `unite`（10 步，每腔 1 步）。
- 倒角：25 µm 转弯已含在几何里（`already_radiused=["turn_fillet_25um"]`），
  不再参与 1.5 µm 后倒角；短接端 2 点和 23° 尖角 1 点进 `features`。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 构造片 | 20（金属 10 + 负片 10） | `construct_sheets` |
| 每腔段 | 64（金属 30 + 缝 34） | `sheets[].segments` |
| 每腔 AEDT 点 | 98（金属 46 + 缝 52） | `_segments_pts` |
| 10 腔 AEDT 点 | 980（金属 460 + 缝 520） | 相加 |
| 弧段 | 金属 16、缝 19（含 3 段端帽弧） | 段列表 |
| unite 步 | 10（每腔 trace → 地） | `unite_steps` |

**随参数移动**

- `L_c`：实例 `pos_x_um` 移动 `−Δcl/2`（200→240 实测 `−20 µm`），
  局部耦合段从 `±100` 变 `±120`，耦合窗口右沿保持不动；臂长按公式
  `−Δcl/4`（实测 −10 µm），臂左端实测 `+30 µm`（`Δcl/2 + Δcl/4`）。
  Cbit/Flip/Moat 的全局位置不动（见第 3–5 节）。
- `L_total`：实例位置不动；臂长 `+ΔL/4`（+100 µm 总长实测每臂 +25 µm），
  臂左端 `−25 µm`；耦合段、第一转弯、Cbit 端都不动。
- 原生变量：无。

**能否改原生图元配方**

- 建议保留“线 + 弧”的段配方，但把坐标换成表达式：耦合段 `±cl/2`、
  每臂左端 `x1 − arm_i`、转弯弧心 `x1∓25 / xl±25`，半径固定 25。
  一个金属环 30 段、一个缝环 34 段，表达式约 60 个，体积远小于逐点折线。
- 也可拆成图元：4 个横臂矩形 + 5 个竖连接矩形 + 9 个 90° 环扇（外径 30/35、
  内径 20/15），金属和缝各一套。图元数约 18 个/环，比 30 段少，但要先 unite
  再倒角，拓扑风险更高。
- 阻塞点：缝端帽的 3 段圆弧、耦合段近端的平切、23° 尖角与总线缝的交点、
  Cbit 接入端的法向。原生重建必须和现有 `cpw.resonator_segments` 逐点对上，
  否则倒角目标会漂。
- 节省：AEDT 点不降（已经用真圆弧），价值在“能让 `L_c`/`L_total` 用表达式
  驱动”。980 点占总 AEDT 点的 9.8%。

**迁移优先级：中。** 它不是多边形负片的大头，但它是唯一同时随 `L_c` 和
`L_total` 移动的连续几何；原生扫参绕不开它。

---

## 3. Cbit（多边形 + 负片）

**参数来源**

`assemble.CBIT_OPTS`：`r_pad=55um`、`gap=5um`、`feed_width=10um`
（[`src/designs/assemble.py:34`](../../src/designs/assemble.py#L34)）；组件默认
`bar_width=12um`、`bar_length=250um`、`neck_length=20um`、`fillet=1.5um`、
`gap_fillet=1.5um`、`neck_fillet=1.5um`（[`src/qlibrary/cbit.py:56`](../../src/qlibrary/cbit.py#L56)）。
几何在 [`Cbit.make`](../../src/qlibrary/cbit.py#L72)：圆盘 `r=55` + 横臂
250×12 + 脖子 10×20；金属 A/B 角在组件里倒 1.5，缝 C/D 角留给渲染端。

**网表现状**

纯点列多边形：实例 `uN_cbit` 的 `local_contours` 2 行：

- `pad`（`subtract=false`）：外环 457–458 点，无孔。
- `etch`（`subtract=true`）：外环 1215 点，无孔。

实例额外字段 `r_pad_um`、`feed_width_um`、`gap_um`、`neck_fillet_um`，供导出端
算 `cbit_gap_CD` 特征点（[`cbit_features`](../../src/exporters/contribution.py#L470)）。

**渲染端怎么建**

在 `CS_uN_cbit` 里由 [`_draw_sheet_list`](../../src/out/build_hfss.py#L3092) →
[`add_sheet`](../../src/out/build_hfss.py#L891)：

1. `contour_rings` 先做卫生：`drop_needle_vertices` + `collapse_pseudo_edges`
   （[`build_hfss.py:535`](../../src/out/build_hfss.py#L535)）。Cbit 焊盘
   457–458→280 点；蚀刻 1215→528 点。
2. 金属 `pad` 带 `arc_segments`，走 `_create_arc_ring`：280 点拟合为 135 段
   （125 线 + 10 弧），AEDT 145 点。
3. 负片 `etch` 没有弧拟合，本来要按 528 点折线建；但默认被
   `merged_etches` 的 `etch_C_chip` 组替代，原始 `etch_uN_cbit` 在构造后丢弃
   （[`merged_etch_plan`](../../src/out/build_hfss.py#L2800)）。
4. 地平面减负片与金属后，`cbit_pad_ground` 组把每个焊盘并入地（10 步），
   只是对象合并；焊盘四周已被缝挖空，不是电气短接。
5. C/D 2 点由 `features` 提供，unite 后在 `ground_C_chip` 上倒 1.5 µm。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 构造片 | 20（金属 10 + 负片 10） | `construct_sheets` |
| 网表原始点 | 16,727（pad 4,577 + etch 12,150） | `local_contours` |
| 卫生后点 | 2,800（pad）+ 5,280（etch） | `construct_sheets` |
| 金属 AEDT 点 | 1,450（10 张 × 145） | `_segments_pts` |
| 负片 AEDT 点 | 5,280（10 面 × 528，无弧拟合） | `merged_etch_plan` |
| 联机对象 | 10 张 pad 被 unite 消耗；负片并入 `etch_C_chip` | 05-render.md |

**随参数移动**

`L_c` 200→240 和 `L_total` +100 两次导出里，`uN_cbit.pos_x_um/pos_y_um` 与
`local_contours` 逐字节相同。原因：Cbit 放在谐振器末端，末端 `x1+last_extra`
不随臂长变；`L_c` 改变时实例左移 `Δcl/2`，同时耦合段右沿固定，末端不动。
所以 Cbit 是静态几何。原生变量：无。

**能否改原生图元配方**

- 金属 pad：`CreateCircle(r=55)` ∪ `CreateRectangle(250,12)` ∪ 脖子矩形
  `10×20`，再对 A/B 两角 `Fillet(1.5)`。这是最干净的一条。
- 负片 etch：现在是 `pad.buffer(5)` 再 `buffer(-1.5).buffer(1.5)`。AEDT 没有
  等价的 2D offset 图元；只能用“放大后的圆 + 矩形 + 脖子”近似
  （圆 60、横臂 260×22、脖子 20×30），漏掉 1.5 µm 的凹角闭合。要精确，
  仍得保留一条轮廓。
- 阻塞点：5 µm 偏移、1.5 µm 凹角、横臂端部圆角、`cbit_gap_CD` 特征点
  依赖缝与圆盘的交点。任何 0.1 µm 级差异都会让 C/D 倒角选点失败。
- 节省：负片 5,280 AEDT 点 → 约 40 个图元（10 单元 × 4），是全部 AEDT 负片
  点的 99.3%（5,280 / 5,320），占总 AEDT 点的 52.5%。

**迁移优先级：高（收益）/ 中（风险）。** 它是负片点数的绝对大头，但也是
几何精度最敏感的一块。建议先写一个“图元配方 + 面积/Hausdorff 验收”的
离线原型，再决定是否替换。

---

## 4. Flip unit（Q 层）

**参数来源**

`FlipUnit` 默认选项（[`src/qlibrary/flip_q.py:219`](../../src/qlibrary/flip_q.py#L219)）：
`radius_Q=66um`、`deg_Q=12.5`、`W_JJ=4um`、`gap_Q_C=9um`、`W_C1=62um`、
`gap_50um=39um`、`sub_Q=10um`、`deg_Q_C=24`、`fillet=1.5um`。几何在
[`q_shapes`](../../src/qlibrary/flip_q.py#L66)（Q 圆盘 + 两片 ±12.5° 扇形 +
JJ 引线）与 [`coupler_shapes`](../../src/qlibrary/flip_q.py#L85)（扇环
`r=75→137`，±24°，轴 90/180/270）。装配位置由 Cbit 两臂中点与法向决定
（[`assemble.py:330`](../../src/designs/assemble.py#L330)），最后沿 yz 面镜像
（[`assemble.py:430`](../../src/designs/assemble.py#L430)）。

**网表现状**

纯点列多边形，`local_contours` 8 行/单元：

| 行 | subtract | 点数 |
|:--|:--|--:|
| `Q_pad` | false | 1,339 |
| `C1_2` / `C1_3` / `C1_4` | false | 249 / 250 / 250 |
| `Q_etch` | true | 2,099 |
| `C1_2_etch` / `C1_3_etch` / `C1_4_etch` | true | 365 ×3 |

金属行带 `arc_segments`；负片行不带。`quality` 无单独字段，全部走
`local_contours`。

**渲染端怎么建**

- 金属 4 行在 `CS_uN_unit` 里 `add_sheet`：`Q_pad` 721 点拟合 25 段
  （17 弧 + 8 线）→ AEDT 41 点；每块扇环 159 点拟合 55 段（6 弧 + 49 线）
  → AEDT 60 点。
- 负片 4 行构造后不建面，被 `merged_etches` 的 `etch_Q_chip_uN` 组替代。
- 10 个单元里只有 `u0_unit` 真建，其余 9 个由 `replica_groups` 的
  `DuplicateAlongLine` 复制（见第 12 节）。
- Q 层不参与 C 层的 unite（`q_layer.unite_with=None`）。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 网表原始点 | 52,820（金属 20,880 + 负片 31,940） | `local_contours` |
| 构造片 | 80（金属 40 + 负片 40） | `construct_sheets` |
| 金属 AEDT 点 | 2,210（10 单元 × 221） | `Q_pad 41 + 3×60` |
| 实际建面 | 模板 4 张 + 复制 36 张 | `replica_plan` |
| 负片面 | 40 张原始 → 10 张合并圆面 | `merged_etch_plan` |
| 联机对象 | 40 张金属面；负片并入 10 个 `etch_Q_chip_uN` | 05-render.md |

**随参数移动**

`L_c` 240 和 `L_total` +100 两次导出里，`uN_unit.pos_x_um/pos_y_um`、
`orientation_deg`、`local_contours` 全部不变。Q 单元静态。原生变量：无。

**能否改原生图元配方**

- `Q_pad`：`CreateCircle(66)` ∪ 两片 ±12.5° 扇形（45°/225° 轴）∪ JJ 引线
  矩形 `4×156`（绕 −45°），再 `Fillet(1.5)`。
- 三块耦合器：`CreatePolyline` 两个同心弧 + 两条径向线（4 段）即可表示一个
  扇环；或 `CreateCircle` 外圆减内圆再减两个半平面。
- 负片：不需要单独建。只要证明“Flip 的全部蚀刻都在 Moat 圆内”，Q 负片就是
  一个圆（见第 5、8 节）。当前 `Q_etch` 外沿到 JJ 端 165 µm，Moat 半径 176 µm，
  余量 11 µm。
- 阻塞点：1.5 µm 圆角、扇形并集后的顶点、镜像后的绕向。金属行已有弧拟合，
  原生主要是“少几条拟合线段”，不是点数瓶颈。
- 节省：金属 2,210 AEDT 点 → 约 8 个图元/单元；负片 31,940 网表点可不再导出。

**迁移优先级：中。** 金属本身静态、点数中等；它的最大价值是配合 Moat 把
Q 层负片整体换成圆。

---

## 5. Moat（Q 层）

**参数来源**

半径 = `FlipUnit.jj_outer_radius + spec.MOAT_CLEARANCE`。`jj_outer_radius`
在 [`q_shapes`](../../src/qlibrary/flip_q.py#L66) 里是
`radius_Q + gap_Q_C + W_C1 + gap_50um − 0.020 = 66+9+62+39−20 = 156 µm`；
加 `MOAT_CLEARANCE=20um` 得 **176 µm**。装配时由
[`assemble.py:337`](../../src/designs/assemble.py#L337) 传入
`QubitMoat`（[`src/qlibrary/qubit_moat.py:50`](../../src/qlibrary/qubit_moat.py#L50)）。

**网表现状**

纯点列多边形：`uN_moat.local_contours` 1 行 `moat`（`subtract=true`），
外环 **1,025 点**，无孔。1,025 = Shapely `buffer(resolution=256)` 的
4×256 段 + 1 个闭合点。

**渲染端怎么建**

- 原始 `moat_uN_moat` 片构造后丢弃，由 `etch_Q_chip_uN` 合并面替代
  （[`merged_etch_plan`](../../src/out/build_hfss.py#L2800)）。
- 合并面在 Global 里 `add_sheet`。`merged_surfaces[0]` 的 1,025 点被识别为
  整圆后，直接用 raw `CreateCircle`（半径 176 µm）建面；只有识别失败时才
  回退导出端拟合的 3 段（2 弧 + 1 线）或点列。
- 该面是 `subtract=true`，参与 `ground_Q_chip − (etches ∪ metals)`。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 构造片 | 10（负片） | `construct_sheets` |
| 网表原始点 | 10,250（10 × 1,025） | `local_contours` |
| 合并面 | 10 面 × 1,025 点 | `merged_etches` |
| AEDT 建面 | 10 个 `CreateCircle`（半径 176 µm） | `merged_etch_plan` / `_raw_create_circle` |
| 联机对象 | 并入 10 个 `etch_Q_chip_uN` | 05-render.md |

**随参数移动**

两次探针下 `etch_Q_chip_uN` 的 bbox 逐值相同；Moat 只随单元位置和
`MOAT_CLEARANCE` 变，而单元位置在 `L_c`/`L_total` 下不动。原生变量：无。

**能否改原生图元配方**

非常容易。合并后的 Q 负片就是**一个半径 176 µm 的圆**：

- `CreateCircle`（或 `CreateCylinder` 的 sheet 面）在单元中心，半径 176；
  用一个模板 + `DuplicateAlongLine` 复制 9 份，或逐单元建 10 个圆。
- 作为 subtract 工具与 Q 地平面一次布尔。
- 阻塞点只有一个：必须证明 Flip 的全部蚀刻轮廓都在这个圆内。当前
  `Q_etch` 外沿 165 µm、耦合器外沿 146 µm，余量 ≥11 µm；这个包含关系应写进
  合同（一旦 `MOAT_CLEARANCE` 或 `W_C1` 改动，自动检查）。
- 节省：10,250 / 15,530 = **66.0%** 的合并负片网表点；10 / 20 = 50% 的合并面；
  50 / 60 = 83% 的原始负片部件。AEDT 点只省 40（已经弧拟合过），但能删掉
  整个 10 组 `etch_Q_chip_uN` 块和 40 张 Flip 负片的构造。

**迁移优先级：高。** 几何最简单、等价性最容易证明、消除的网表点数最多。

---

## 6. 桥：总线/支节/臂、板/墩、种子 + DuplicateAlongLine、PEC

**参数来源**

工艺表 [`SIZES`](../../src/toolbox_metal/bridges.py#L21)：16/24/36 三种；
`AB_H=2.47`、`PITCH=200`、`MIN_SG=2.0`、`MIN_EDGE=4.0`
（[`bridges.py:27`](../../src/toolbox_metal/bridges.py#L27)）。选型
[`pick_size`](../../src/toolbox_metal/bridges.py#L40) / 收紧
[`size_of`](../../src/toolbox_metal/bridges.py#L49)；总线/支节种子由
[`_resolve_bridges`](../../src/exporters/netlist.py#L1041) 生成；臂种子由
[`resonator_bridges`](../../src/toolbox_metal/bridges.py#L162) 从 trace 环找
水平长边。禁区来自谐振器贡献（`contribution.py:321`），总线用
`x_range_expanded`，臂用完整矩形加 60 µm。

**网表现状**

参数配方，**没有点列**：

- `bridges.mode="seed_duplicate_along_line"`、`pitch_um=200`。
- `bridges.sizes`：`24={a23,b62,c15,d15,s24,h2.47}`、
  `36={a33,b92,c25,d24,s34,h2.47}`（36 的 `s` 被 `b−2c−2·MIN_EDGE` 收紧到 34）。
- `bridges.seeds` 57 条：`segment/group/interval/end_clear_um/pitch/n/seed{s0_um,y_um}/`
  `size_key/orientation/grid`；臂种子另有 `unit`、`interleave`。
- `bridges.keepouts` 10 条（耦合窗口，含 `x_range_expanded`）。

**渲染端怎么建**

[`netlist_bridge_items`](../../src/out/build_hfss.py#L2941) 把每颗种子展开成
`n` 个逐座条目（`xc=s0+k·pitch`），[`build_bridges`](../../src/out/build_hfss.py#L2281)：

1. 每个 segment/run 只建 1 座：`CreateRectangle` 顶板（`a×b`，z=`z+h`），
   `CreateBox` 两个桥墩（`d×c×h`，z=`z→z+h`，材料直接写 `pec`）。
2. `DuplicateAlongLine` 沿 +x 复制，`clones=len(run)`（AEDT 的 `Numclones`
   是含原始对象的总数）；复制件继承桥墩材料。
3. 所有 `AB_*_plate*` 一次性赋 `AB_Plate_PEC`
   （[`build_hfss.py:2465`](../../src/out/build_hfss.py#L2465)）。
4. 自检以实际桥板片数为准，不等于期望值就记 failure。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 种子 / 座 | 57 / 571 | `bridges.seeds` |
| 总线种子 / 座 | 13 / 177（feed_L 21、feed_M 135、feed_R 21） | 同上 |
| 支节种子 / 座 | 4 / 224（每根 56） | 同上 |
| 臂种子 / 座 | 40 / 170（每腔 4/3/4/6） | 同上 |
| 桥板 / 桥墩 | 571 / 1,142 | 联机 05-render.md |
| 联机对象 | 1,713 个 `AB_*`（1,771 − 58） | 同上 |
| AEDT 图元 | 每座 1 rectangle + 2 box；57 次 `DuplicateAlongLine` | `build_bridges` |

**随参数移动**

- `L_c` 200→240：总线座 177→175（禁区变宽，`feed_M` 少 2 座）；支节 224 不变；
  臂座 170 不变。臂座位置会动：u0 `res_run0` 第一座 x 从 `−12087.616`
  到 `−12082.616`（+5 µm），四排都一样平移。
- `L_total` +100：三类座数都不变（177/224/170）。
- 臂座位置由 trace 外环重算（[`bridges.py:162`](../../src/toolbox_metal/bridges.py#L162)），
  随 trace 移动；`L_total` +100 时位置也随臂左端重排，本次没有逐座记录。
- 原生变量：无；`DuplicateAlongLine` 的 count 在建模时固定。

**能否改原生图元配方**

已经是原生图元配方（rectangle + box + duplicate），是其余部分的目标形态。
若要原生扫参，只需把每段的 `n`、`size_key` 固定，把 `seed.s0_um/y_um` 绑定到
表达式；区间内座数会变的段不能原生（[13-bridge-range-plan.md](13-bridge-range-plan.md)）。
阻塞点：座数由“宿主跨度减联合禁区再按 pitch 取整”决定，区间一变座数就可能变；
桥板外沿净距检查当前只查 x（15-contract-v2 §1.4 已列为缺口）。

**迁移优先级：高（已完成）。** 不需要再迁移；需要补的是座数/位置的表达式绑定。

---

## 7. 地平面与芯片裁剪（C/Q extents）

**参数来源**

[`_chip_ground_extents_um`](../../src/exporters/netlist.py#L1229)：
每个芯片上所有几何的包围盒 + `BUFFER_UM`（
[`src/toolbox_python/constants.py:10`](../../src/toolbox_python/constants.py#L10) = 200 µm）；
Q 片的 x 不再用包围盒，按旧规则裁到 `x=±(L_bus/2 − FLIP_INSET_UM=200)`、
`y` 取 C 片的 y 范围。`chips[].z_um` 来自 `chip_z_um`（C 0、Q 14），
`substrate_um=500`（[`_chips`](../../src/exporters/netlist.py#L1256)）。

**网表现状**

数值矩形，每片 4 个数：

```json
"C_chip": {"z_um": 0.0, "substrate_um": 500.0,
           "ground_plan_um": [-30401.4602, -595.0, 30401.4602, 313.0]},
"Q_chip": {"z_um": 14.0, "substrate_um": 500.0,
           "ground_plan_um": [-14800.0, -595.0, 14800.0, 313.0]}
```

C 的极值来源（离线量）：

- x：PF 下排支节尖端 `±30201.460184`（`stub3`/`stub4`），不是总线
  `±19200`。
- y：Cbit 蚀刻外环下沿 `−395`；PF 缝支节上沿 `+113`。
- 加 200 µm buffer 后得到 `[-30401.4602, -595, 30401.4602, 313]`。

Q 的 x 被硬裁到 `±14800`，比 C 窄一半；y 直接复制 C。

**渲染端怎么建**

[`_draw_ground`](../../src/out/build_hfss.py#L3076) → `add_ground`：
`CreatePolyline` 4 个点、`close_surface=True`、`cover_surface=True`，在 Global
的芯片 z 上建一张矩形 sheet。然后地平面作为 blank，参与一次
`ground − (etches ∪ metals)`。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 地平面 sheet | 2（C/Q） | `render_netlist` |
| 每张点 | 4 | `add_ground` |
| 联机面 | 2 | 05-render.md |

**随参数移动**

两次探针下 `chips` 逐值相同。C 的 x 由 PF 支节尖端主导，`L_c`/`L_total`
的移动量（几十 µm）远小于到尖端的距离；Q 只由 `L_bus` 决定。若 `L_bus` 或
支节长度改到让谐振器臂超出 PF 尖端，C extents 才会变。原生变量：无。

**能否改原生图元配方**

已经是矩形，可换成 `CreateRectangle`；Q 的宽度可以直接写
`L_bus/2 − 200` 表达式。C 的 x 若也要变量化，需要把“PF 支节尖端”写成
`L_bus/2 + stub_offset + R + (L_stub − (d−R) − πR/2) + buffer`，表达式较长但
可离线审计。

**迁移优先级：低。** 2 张 4 点面，不是瓶颈；除非要做 `L_bus` 轴扫参。

---

## 8. 负片 `merged_etches`（C/Q、组数、面数、外环/内环点数）

**参数来源**

导出端 [`merge_etches`](../../src/exporters/netlist.py#L803)：只合并
`local_contours` 里的 `subtract` 环；按 `instances[].etch_group` 分组
（C 片一组 `etch_C_chip`，Q 片每单元一组 `etch_Q_chip_uN`）。组内先做与渲染端
同算法的卫生，再 `unary_union`，最后按 `FIT_SHARED`/`FIT_FREE` 拟合弧
（[`netlist.py:178`](../../src/exporters/netlist.py#L178)）。段式负片
（PF 缝、谐振器 cut）不在这里，保持 raw。

**网表现状**

点列多边形，11 组：

| 组 | 芯片 | 面数 | 外环点 | 孔点 | 原始部件 | 原始点 |
|:--|:--|--:|--:|--:|--:|--:|
| `etch_C_chip` | C | 10 | 5,280 | 0 | 10（Cbit etch） | 12,150 |
| `etch_Q_chip_u0..u9` | Q | 1 ×10 | 1,025 ×10 = 10,250 | 0 | 5 ×10 = 50 | 4,219 ×10 = 42,190 |
| **合计** | — | **20** | **15,530** | **0** | **60** | **54,340** |

复核结论：粗算的“11 组、20 个面、15,530 个外环点”**完全正确**，且内环点数为 0。
`merged_points` 字段逐组合计也是 15,530；`raw_points` 合计 54,340。

弧拟合：C 组 `status=ok` 但 `arc_segments` 全为空（`FIT_SHARED` 的
`merged_max_segments=8` 不通过，且 C 组与 `cut_uN_res` 共边 31.6 µm，不能引入
弧偏差）；Q 组每个面拟合为 3 段（2 弧 + 1 线）。渲染端把 Q 面识别为整圆后
直接 `CreateCircle`，所以 **AEDT 实际收到的合并负片点数是 5,280（C 5,280 +
Q 10 个圆，0 点）**，不是 15,530。

**渲染端怎么建**

[`merged_etch_plan`](../../src/out/build_hfss.py#L2800)：

1. 读 `merged_etches`；`status!="ok"` 的组整组回退 raw，并记 failure。
2. 每个 surface 在 Global 里 `add_sheet`（带弧的走 `_create_arc_ring`）。
3. 返回 `drop_names`：原始 `local_contours` 负片的名字，构造后从 `sheets` 里删掉。
   u10 丢弃 60 张（Cbit 10 + Flip 蚀刻 40 + Moat 10）。
4. 地平面减负片后，默认删除负片；`--keep-etch` 时
   [`_merge_kept_etches`](../../src/out/build_hfss.py#L3556) 按 `etch_group`
   再并成 11 个对象（C 1 + Q 10）。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 组 | 11（C 1 + Q 10） | `merged_etches` |
| 面 | 20（C 10 + Q 10） | 同上 |
| 网表点 | 15,530 | 外环 + 孔 |
| AEDT 点 | 5,280（C 5,280 + Q 10 个圆） | `_segments_pts` / `CreateCircle` |
| 原始部件 / 点 | 60 / 54,340 | `provenance` / `raw_points` |
| 丢弃的原始负片片 | 60 | `merged_etch_plan` |
| `--keep-etch` 后对象 | 11 | `_merge_kept_etches` |

**随参数移动**

`L_c` 240 与 `L_total` +100 两次导出下，C/Q 每组的 bbox 逐值相同（见第 3–5 节：
Cbit/Flip/Moat 位置不动）。所以当前设计里 merged_etches 是静态资产，不随两个
扫参轴移动；它只随单元位置、`PITCH`、`L_bus`、`MOAT_CLEARANCE` 等改。原生变量：无。

**能否改原生图元配方**

- Q 组：已实现——整圆面在渲染端走 raw `CreateCircle`，非整圆回退弧/折线
  （第 5 节）。10 个圆仍逐个在 Global 建，后续可换模板 + `DuplicateAlongLine`。
- C 组：10 个 Cbit 蚀刻轮廓，互不相交。要么逐单元建原生 pad-offset 图元
  （第 3 节），要么保留一条 528 点轮廓。前者省点，后者稳。
- 机制层：建议保留 `merged_etches` 作为 fallback，新增“每实例的负片图元配方”
  （`etch_recipe`），渲染端优先用图元，失败回退合并面。合同需要新增
  “图元覆盖率/包含性”检查（尤其 Q 圆 ⊇ Flip 蚀刻）。
- 阻塞点：C 组的 5 µm offset 与 1.5 µm 凹角；Q 组的包含性证明；`--keep-etch`
  的 Unite 要求合并面与段式负片严格共边。

**迁移优先级：高（Q 圆）/ 中（C 组）。** Q 圆是明确的等价替换；C 组是点数
大头但精度风险高。

---

## 9. 端口（LumpedPort 50 Ω、积分线）

**参数来源**

`spec.PORT_PINS = [("pf","p1",50.0), ("pf","p2",50.0)]`
（[`src/spec.py:122`](../../src/spec.py#L122)）。装配层
[`_declare_ports`](../../src/designs/assemble.py#L49) 按 PF 选项算数值公式：
`x_end_um = sign·(L_bus/2+L_ext) = ±19200`、`y_um=0`、`width_um=10`、
`gap_um=5`、`orientation=sign`（p1=−1，p2=+1）。

**网表现状**

数值公式，2 条：

```json
{"name":"Port_pf_p1","attach":"pf.p1","chip":"C_chip","z0_ohm":50.0,
 "formula":{"x_end_um":-19200.0,"y_um":0.0,"width_um":10.0,
            "gap_um":5.0,"orientation":-1}}
```

`formula` 全部是数字；旧的表达式字符串会被合同拒绝
（[`_ports_contract`](../../src/exporters/netlist.py#L1837)）。

**渲染端怎么建**

[`netlist_ports`](../../src/out/build_hfss.py#L2903) 在实例帧里算 quad 与积分线：

- quad：`o>0` 时 x∈[`x_end`,`x_end+g`]，否则 x∈[`x_end−g`,`x_end`]；y 方向
  `±w/2`。
- 积分线：从 `(x_end,y)` 到 `(x_end+o·g,y)`。
- [`add_ports`](../../src/out/build_hfss.py#L1533)：`CreatePolyline` 4 点成面；
  DrivenModal 下 `AssignLumpedPort` 50 Ω；Eigenmode 下默认
  `AssignLumpedRLC`（R=50 Ω），`port_termination="impedance"` 时改
  `AssignImpedance` 50 Ω/sq。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 端口 | 2 | `ports[]` |
| 端口面 | 2 张，每张 4 点 | `add_ports` |
| 积分线 | 2 条 | `intline` |
| 联机 | 2 × 50 Ω RLC（Eigenmode） | 05-render.md |

**随参数移动**

PF 固定 → 端口不随 `L_c`/`L_total` 移动；只在 `L_bus`/`L_ext` 改变时移动。
原生变量：无；积分线只接受数字。

**能否改原生图元配方**

端口面可换 `CreateRectangle`（宽 `g`、高 `w`），位置写成
`L_bus/2+L_ext` 表达式；积分线是“Start/End 两个数字”，AEDT 不接受表达式，
所以端口位置一旦变量化，必须在变量更新后重新赋边界。这是
[13](13-bridge-range-plan.md) §8.1 和 [15](15-contract-v2.md) §1.1 已记录的阻塞点。

**迁移优先级：低。** 2 张 4 点面；真正的限制是积分线，不是多边形。

---

## 10. 衬底与空气盒

**参数来源**

`chips[].z_um`（C 0、Q 14）、`chips[].substrate_um=500`、C 片
`ground_plan_um`。默认**不建**，需要 `--substrate` / `--airbox`。

**网表现状**

没有显式对象，只由 `chips` 数值推导。

**渲染端怎么建**

[`_render_boxes`](../../src/out/build_hfss.py#L3516)：

1. `Base_Silicon`：`CreateBox`，x/y 取 C 片 ground，z `−500→0`，材料
   `Si_12.09`。
2. `Flip_Silicon`：x/y 取 Q 片 ground，z `14→514`，材料同上。
3. `airbox`：x/y 取 C 片 ground，z `−500→514`，材料 `vacuum`，**不加边界**。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 实体 | 3（2 衬底 + 1 空气盒） | 05-render.md |
| 单实体图元 | 1 个 `CreateBox` | `_render_boxes` |

**随参数移动**

随 `chips` 变；两次探针下 `chips` 不变，所以不动。原生变量：无。

**能否改原生图元配方**

已经是 `CreateBox`，无需迁移；若要 `L_bus` 轴扫参，把 Q 衬底/空气盒的 x 尺寸
写成 `L_bus−400` 表达式即可。

**迁移优先级：低。**

---

## 11. 倒角目标（feature classes、数量、在什么时候算）

**参数来源**

`spec.POST_SPLICE_FILLET_UM=1.5`（[`src/spec.py:108`](../../src/spec.py#L108)）；
特征类在 [`_splice`](../../src/exporters/netlist.py#L939) 声明：

| class | per | count_per | 说明 |
|:--|:--|--:|:--|
| `res_shorted_end_ground` | unit | 2 | 耦合段近端缝外沿两点 |
| `cbit_gap_CD` | unit | 2 | Cbit 脖子–圆盘缝 C/D 两点 |
| `tip_23deg` | unit | 1 | 第一转弯缝外沿与总线缝下沿交点 |
| `stub_tip_ground` | stub | 2 | 支节末端缝外沿两点 |
| `stub_tip_metal` | stub | 2 | 支节末端金属尖端两点 |
| `stub_base_gap_CD` | stub | 2 | 支节基部缝角两点 |
| `pf_metal_AB` | stub | 2 | PF T 结金属 A/B 两点 |

**网表现状**

`features[]` 是已算好的世界坐标点列（`class/owner/chip/xy`，6 位小数），
由 [`_features`](../../src/exporters/netlist.py#L1470) 在导出时按
`instance_features` 逐实例算：谐振器 [`resonator_features`](../../src/exporters/contribution.py#L453)
（短接端 2 + 23° 1/腔）、Cbit [`cbit_features`](../../src/exporters/contribution.py#L470)
（2/腔）、PF [`pf_features`](../../src/exporters/contribution.py#L459)（8/支节）。
几何算法在 [`cpw.resonator_feature_points`](../../src/toolbox_metal/cpw.py#L367) /
[`cpw.pf_stub_feature_points`](../../src/toolbox_metal/cpw.py#L402)。

**渲染端怎么建**

[`feature_fillet_targets`](../../src/out/build_hfss.py#L2887) 只按
`ground_<chip>` 分组，不重算坐标。unite 之后
[`fillet_after_unite`](../../src/out/build_hfss.py#L1441) 在存活的地面对象上
找顶点：距离目标 ≤0.5 µm、夹角 <170° 才倒；半径 1.5 µm。已倒圆特征
（25 µm 转弯、Cbit 颈部 A/B、支节 R）不在目标里。

**实测数量**

| class | 数量 | 合计 |
|:--|--:|--:|
| `res_shorted_end_ground` | 2 ×10 | 20 |
| `cbit_gap_CD` | 2 ×10 | 20 |
| `tip_23deg` | 1 ×10 | 10 |
| `stub_tip_ground` | 2 ×4 | 8 |
| `stub_tip_metal` | 2 ×4 | 8 |
| `stub_base_gap_CD` | 2 ×4 | 8 |
| `pf_metal_AB` | 2 ×4 | 8 |
| **合计** | 5N + 8n | **82** |

82 全部落在 `ground_C_chip`；Q 层没有倒角目标。

**随参数移动**

- `L_c`：`res_shorted_end_ground` 在耦合段近端，随近端平移 `−Δcl`
  （cl 200→240 实测 `−40 µm`）；`tip_23deg` 在第一转弯弧与总线缝的交点，
  全局位置由耦合段右沿决定，保持不动；Cbit/PF 特征不动。
- `L_total`：臂长变化不影响第一转弯和末端位置，82 个特征点在 +100 µm 探针下
  全部不动。
- 原生变量：无。

**能否改原生图元配方**

倒角本身已经是原生 AEDT 操作（`oEditor.Fillet`），不是多边形。迁移的重点是
“变量更新后重新算目标并重倒”（G2）；[15](15-contract-v2.md) §3.6 已列为门禁。
建议保留特征类声明，渲染端从实例参数重算 xy，而不是长期依赖网表里的
绝对点；这符合 [03](03-contract.md) 对“特征类而非绝对坐标”的要求。

**迁移优先级：低（图元）/ 高（原生扫参门禁）。** 82 个点不是点数问题，但
变量更新后 unite/fillet 是否仍有效是原生扫参的关键风险。

---

## 12. `replica_groups`（DuplicateAlongLine 模板）

**参数来源**

[`_replica_groups`](../../src/exporters/netlist.py#L1322)：只认 `flip_unit`，
要求 `local_contours` 哈希、`segments` 哈希、`z_um`、`orientation_deg` 全部相同，
且成员帧恰好等于模板 + `index·pitch`，只沿 +x。

**网表现状**

参数配方，1 组：

```json
{"group":"replica_flip_unit_u0_unit","kind":"flip_unit","chip":"Q_chip",
 "template":"u0_unit",
 "members":["u0_unit",...,"u9_unit"],
 "pitch_um":[2262.742,0.0,0.0]}
```

**渲染端怎么建**

[`replica_plan`](../../src/out/build_hfss.py#L510)：

1. 非模板成员进入 `skip`，不建。
2. 模板的 8 张片里，4 张负片已被合并负片丢弃，只建 4 张金属片。
3. 每张金属片用 [`_duplicate_sheet`](../../src/out/build_hfss.py#L3116) →
   `DuplicateAlongLine` 复制 9 份；AEDT 对单对象的 `Numclones` 语义按实际
   新增对象数探测（先试 `n`，多一份就删掉重试 `n−1`）。
4. Q 负片不复制：10 个合并圆面仍逐单元建（第 8 节）。

**实测数量**

| 项 | 数值 | 口径 |
|:--|--:|:--|
| 组 | 1 | `replica_groups` |
| 成员 | 10 | 同上 |
| 模板建面 | 4（金属） | `construct_sheets` − drop |
| 复制件 | 36（4 ×9） | `_duplicate_sheet` |
| pitch | 2262.742 µm | `derived.pitch_um` |

**随参数移动**

模板/成员的 `pos_x` 在 `L_c`/`L_total` 探针下不动；pitch 来自 `spec.PITCH`。
原生变量：无。

**能否改原生图元配方**

已经是原生 `DuplicateAlongLine`。如果 Q 负片换成圆，可以把“模板 4 张金属 +
1 个圆”一起复制，10 个合并面就只剩 1 个模板 + 9 个复制件，进一步减少
10 次 `add_sheet`。阻塞点：负片的 `etch_group` 目前按单元命名
（`etch_Q_chip_uN`），复制后需要新的命名/分组规则；`--keep-etch` 的按单元
合并粒度也会受影响。

**迁移优先级：低（已完成）/ 中（与 Q 圆迁移合并做）。**

---

## 13. 结论

### 13.1 总表

| 部分 | 网表形态 | 主要字段 | 渲染入口 | 片 / 对象 | 网表点 | AEDT 点 | 随 `L_c` | 随 `L_total` | 原生优先级 |
|:--|:--|:--|:--|--:|--:|--:|:--|:--|:--|
| PF | 混合：段参数 + 段图元 | `segments`、`sheets` | `add_polyline_segments` | 10 片 | 10 段列表 | 88 | 不动 | 不动 | 低 |
| 谐振器 | 混合：段参数 + 段图元 | `segments`、`sheets` | `add_polyline_segments` | 20 片 | 64 段/腔 | 980 | 实例 −Δcl/2 | 臂 −ΔL/4 | 中 |
| Cbit | 点列多边形 | `local_contours` | `add_sheet` | 20 片 | 16,727 | 1,450 + 5,280 合并 | 不动 | 不动 | 高（收益）/ 中（风险） |
| Flip unit | 点列多边形 | `local_contours` | `add_sheet` | 80 原始 / 40 实建 | 52,820 | 2,210 | 不动 | 不动 | 中 |
| Moat | 点列多边形 | `local_contours` | `add_sheet` → 合并 | 10 片 | 10,250 | 40 | 不动 | 不动 | **高** |
| 桥 | 参数配方 | `bridges.sizes/seeds` | `build_bridges` | 571 板 + 1,142 墩 | 0 | 0 | 总线 177→175 | 座数不变 | 已完成 |
| 地平面 | 数值矩形 | `chips.ground_plan_um` | `add_ground` | 2 片 | 8 | 8 | 不动 | 不动 | 低 |
| merged_etches | 点列多边形 | `merged_surfaces` | `merged_etch_plan` | 20 面 | 15,530 | 5,320 | 不动 | 不动 | 高（Q）/ 中（C） |
| 端口 | 数值公式 | `ports[].formula` | `add_ports` | 2 片 | 2 公式 | 8 | 不动 | 不动 | 低 |
| 衬底/空气盒 | 由 `chips` 推导 | `chips` | `_render_boxes` | 3 实体 | 0 | 0 | 不动 | 不动 | 低 |
| 倒角目标 | 特征类 + 点列 | `splice.fillet`、`features` | `fillet_after_unite` | 82 点 | 82 | 82 | 仅短接端 −Δcl | 不动 | 低（图元）/ 高（门禁） |
| replica | 参数配方 | `replica_groups` | `_duplicate_sheet` | 4 模板 + 36 复制 | 0 | 0 | 不动 | 不动 | 已完成 |

### 13.2 最值得先换的三项

**第一：Q 层 Moat / 合并负片 → 每个单元一个 `CreateCircle`（已实现）。**

- 实测：10 个合并面，每个 1,025 点，合计 **10,250 / 15,530 = 66.0%** 的合并
  负片网表点；10 / 20 = 50% 的合并面；50 / 60 = 83% 的原始负片部件。
- 等价性：合并后的 Q 面点数正好等于 Moat 的 1,025 点，bbox 也等于半径 176 的
  圆；所有 Flip 蚀刻外沿到圆心 ≤165 µm，余量 11 µm。可以离线证明
  “Q 合并负片 = Moat 圆”。
- 收益：Q 负片从 10 条拟合折线变成 10 个圆；AEDT 点 40 → 0，同时保留网格、
  subtract 与 `--keep-etch` 语义。进一步可把 10 个圆模板化复制。
- 风险：`MOAT_CLEARANCE`/`W_C1` 改动会破坏包含关系；识别条件已按几何
  门禁写在渲染端，非整圆自动回退。

**第二：Cbit 蚀刻 → 原生 pad-offset 图元配方。**

- 实测：C 组 10 个面，每面 528 点，合计 **5,280 AEDT 点 = 100%** 的合并负片
  AEDT 点（Q 已换圆，剩 0 点），也是全部 100 张片 AEDT 点（10,048）的 **52.5%**。
- 收益：如果每个 Cbit 用一个圆 + 一个横臂矩形 + 一个脖子矩形（约 4 个图元）
  替代 528 点轮廓，C 负片的 AEDT 点数从 5,280 降到约 40–100。
- 风险：5 µm 偏移和 1.5 µm 凹角没有 AEDT 等价图元；`cbit_gap_CD` 倒角点依赖
  精确交点。建议先做离线原型，用面积、最大偏差、Hausdorff ≤0.05 µm 验收，
  不过就保留一条轮廓作为 fallback。

**第三：谐振器 trace/cut → 表达式参数化的“线 + 弧”配方。**

- 实测：每腔 64 段（金属 30 + 缝 34），10 腔 AEDT 点 **980**（金属 460 +
  缝 520），占全部 AEDT 点的 9.8%。
- 它不是点数大头，但它是唯一同时随 `L_c` 和 `L_total` 移动的连续几何：
  `L_c` 下实例左移 `Δcl/2`、耦合段变长；`L_total` 下每臂左端移 `ΔL/4`。
  不把这段表达式化，原生扫参无法移动腔体。
- 改造方式：保留现有段配方，把约 60 个段端点/弧心/半径换成 `cl`、`arm_i`
  的表达式；不需要新的图元拆分。阻塞点是缝端帽、近端平切、23° 尖角。

---

## 14. 文档与代码不一致（本次不顺手改）

以下按“文档说的”与“代码/实测”的差异列出，供后续单独修。

1. **`15-contract-v2.md` 对 `L_c` 移动范围的描述偏大。** §1.1/§2.3/§3.2/§7
   说 `L_c` 会“平移 Cbit/Flip/Moat、移动 `local_contours` 合并组”。实测
   u10（200→240 µm）只有 `uN_res.pos_x_um` 移动 −20 µm；Cbit/Flip/Moat 的
   `pos_x_um/pos_y_um`、`local_contours`、`merged_etches` bbox 全部不变。
   移动的是谐振器 trace 和短接端；23° 尖角在耦合段右沿，全局不动。
2. **`03-contract.md` 第 15 条与 `_ports_contract` 不符。** 03 写“每个端口必须
   有 `formula` 或 `attach_formula`”；代码要求数值 `formula` **且** 非空
   `attach`，不认 `attach_formula`，并且要求 `orientation ∈ {-1,1}`、四个
   长度键为有限数值（[`netlist.py:1837`](../../src/exporters/netlist.py#L1837)）。
3. **`03-contract.md` 未列 `merged_etches` / `replica_groups` 子合同。**
   代码 `check_netlist_contract` 实际调用 `_merged_etch_contract` 和
   `_replica_contract`（[`netlist.py:1796`](../../src/exporters/netlist.py#L1796)）。
4. **`07-schema.md` 的顶层字段表缺 `merged_etches` 和 `replica_groups`。**
   “渲染端实际读哪些”表也缺 `merged_etch_plan` / `replica_plan`
   （[`07-schema.md:11`](07-schema.md)、[`:197`](07-schema.md)）。
5. **倒角目标数量 74 vs 82 仍混用。** `03-contract.md`、`06-tests.md`、
   `09-retire-old-path.md`、`10-render-performance.md` 仍写 74；
   `00`、`02`、`04`、`05`、`11` 与代码是 82。`11-refactor-report.md` 已记录
   74→82，旧文档没同步。
6. **`02-export.md` 的端口示例仍是表达式字符串。** 02 写
   `"x_end": "-(L_bus/2 + L_ext)"` 并说渲染端用 PF 参数代公式
   （[`02-export.md:157`](02-export.md)）；当前网表和合同要求数值，渲染端
   只读 `formula`，不再读 PF 参数（[`07-schema.md:175`](07-schema.md)）。
7. **`00-old-vs-netlist.md` 写“6 个倒角特征类”。** 代码是 7 个（多了
   `pf_metal_AB`，[`netlist.py:949`](../../src/exporters/netlist.py#L949)）。
8. **`04-render-plan.md` 说 `netlist_ports()` 从 PF 参数代公式。** 当前实现
   从 `ports[].formula` 的数值读，不再读 PF 参数
   （[`build_hfss.py:2903`](../../src/out/build_hfss.py#L2903)）。
9. **`inspect_netlist.py` 端口摘要打印 `x_end=None width=None gap=None`。**
   它读 `f.get("x_end")/("width")/("gap")`，而字段名是
   `x_end_um/width_um/gap_um`（[`inspect_netlist.py:149`](inspect_netlist.py)）。
   只是检查器显示 bug，不影响产品。
10. **`manifest.tsv` 的“行数”列普遍过期。** 例如 `spec.py` 写 155（现 161）、
    `netlist.py` 写 836（现 1969）、`build_hfss.py` 写 2842（现 3911）、
    `assemble.py` 写 517（现 629）。本文只加一行，不改旧行。
11. **多处 `file:line` 引用已漂移。** 例如 `00-old-vs-netlist.md` 引用
    `netlist.py:262-287` 作为 PF 段，现在该行在 `_solve3`/拟合代码里。
    本文的引用按 `main` `30e6bec` 当前行号写，以本文为准。
