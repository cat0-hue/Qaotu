# 02 · 导出层：设计 → 干净网表

> 核心模块：[`exporters/netlist.py`](../../src/exporters/netlist.py)
> 入口：[`export_netlist()`](../../src/exporters/netlist.py#L686)
> 薄包装：[`export_ir.export_netlist`](../../src/exporters/export_ir.py#L89)、
> `export_sample_netlist` / `export_u10_netlist` / `export_swapped_netlist`

## 设计原则

`exporters/netlist.py` 开头写得很直白：

> 把已摆好的源设计翻译成一份自包含网表（段、连接、拼接声明、
> 种子桥、倒角特征类、端口公式、芯片计划）。本模块不执行
> `unary_union`、Shapely 预倒角，也不靠 `simplify` / `buffer` 改源轮廓。

也就是说，导出阶段的产物**描述设计意图**，不描述“我已经替 AEDT 做完了什么”。

## 调用链

```text
export_u10_netlist(write=False)          exporters/export_ir.py:110
  └─ build_u10()                          designs/assemble.py:460
  └─ export_netlist(design, ...)          exporters/export_ir.py:89 → exporters/netlist.py:686
       ├─ _pf_instance(design)            序列化 PF：3 段总线 + n 支节
       ├─ _resonator_instance(design, i)  耦合段 + 每根横臂
       ├─ _polygon_instance(...)          Cbit / FlipUnit / Moat：局部轮廓
       ├─ _connections(design, n)         单元内部与耦合关系
       ├─ _keepouts(design, n)            每个腔的桥禁布区
       ├─ _bridge_seeds(...)              种子 + 区间 + 座数
       ├─ _splice(...)                    合并组 + 倒角特征类
       ├─ _ports(design, pf)              端口公式
       ├─ _chips(design)                  地平面范围 / z / 衬底
       └─ check_netlist_contract(data)    导出即自检，失败抛 ValueError
```

`design=None` 时，`_default_design()`（带缓存）按 `spec` 调 `build_array`。
`n_units` 从 `*_res` 组件数推断，推断不到才退回 `spec.UNITS`。

### 实际 import 关系：导出主链只有三层

```text
exporters/export_ir.py   ← 公共 hook / CLI / 旧路径（ façade ）
   └─ exporters/netlist.py
        ├─ spec.py         参数
        └─ toolbox_metal/bridges.py  布桥网格与尺寸（新旧路径共用）
```

- `toolbox_metal/hygiene.py` **不在导出调用链**：`export_netlist` 不 import 它；
  它只是测试/hook 用的伪边塌缩参考实现。网表里只写 `hygiene` 策略，
  真正执行在渲染端（`build_hfss` 的锚点版本）。
- `toolbox_metal/bridges.py` 也不是新路径专用：旧 `export_ir` 的布桥
  （[`exporters/export_ir.py:288`](../../src/exporters/export_ir.py#L288)、
  [`exporters/export_ir.py:415`](../../src/exporters/export_ir.py#L415)）和
  `analyses/bridge_stats.py` 也 import 它。抽出来是为了两条路径的
  节距/尺寸规则不漂移。
- `qlibrary` 器件由 `designs/assemble.py` 使用；`netlist.py` 只在 PF 支节布局时
  import `stub_layout`。

## 字段是怎么来的

### 1. `meta` / `units` / `variables`

- `format = "qsim8-netlist"`，`version = 1`
- `meta.units = "um"`，`units.length = "um"`
- `variables = {}`：步骤 1/2 不依赖腔臂变量；合同允许缺省或空。

### 2. `instances`（41 个）

顺序固定：PF → 每单元 `res / cbit / unit / moat`。

| kind | 数量 | 关键字段 |
|:--|--:|:--|
| `purcell_filter` | 1 | `L_bus_um`、`L_ext_um`、`w_um`、`gap_bus_um`、`w_stub_um`、`gap_stub_um`、`d_um`、`R_um`、`n_stubs`、`stub_offset_um`、`L1..L4_um`、`segments` |
| `meander_hanger` | 10 | `coupling_length_um`、`arm_length_um`、`n_arms`、`pitch_um`、`fillet_um`、`first_turn_gap_um`、`last_arm_extra_um`、`trace_width_um`、`trace_gap_um`、`bus_width_um`、`bus_gap_um`、`termination`、`ground_short`、`segments` |
| `cbit` | 10 | `local_contours`、`r_pad_um`、`feed_width_um`、`gap_um`、`already_radiused=["cbit_neck_AB"]` |
| `flip_unit` | 10 | `local_contours`、`already_radiused=False` |
| `qubit_moat` | 10 | `local_contours`、`already_radiused=False` |

所有实例都有：`name`、`kind`、`chip`、`layer`、`z_um`、`pos_x_um`、`pos_y_um`、
`orientation_deg`。多边形实例的 `local_contours` 已经用
`_world_to_local_ring()` 转回实例局部坐标，渲染端建相对坐标系后直接画。

### 3. `segments`（58 条）

- PF：`feed_L` / `feed_M` / `feed_R`（role=`bus`）+ `stub1..stub4`（role=`stub`）。
  支节段只存参数：`xj_um`、`length_um`、`side`、`sy`、`d_um`、`R_um`、
  `width_um`、`gap_um`、`butt_join="bus_edge"`。
- 谐振器：`coupling`（role=`coupling`）+ `res_run0..res_run{n-1}`（role=`arm`）。
- 展平：所有实例的段复制进顶层 `segments`，并补 `instance` 字段；
  再补一条**合成的** `bus` 段，`parts` 指向 PF 的三段总线，
  方便只看“总线”的消费者。

### 4. `connections`（20 条）

每单元两条：

```json
{"from": "u0_res.end", "to": "u0_cbit.feed", "rule": "centerline_align"}
{"from": "u0_res.coupling", "to": "pf.bus", "rule": "coupled_not_united", "gap_from": "bus"}
```

第二条的 `coupled_not_united` 明确：耦合段与总线**不合并**，保持缝宽。

### 5. `splice`：只声明，不执行

| 键 | 内容 |
|:--|:--|
| `merge_groups` | `pf_metal`（4 支节 + bus + 地，成对）、`res_short_ground`（10 条 trace + 地）、`cbit_pad_ground`（10 个焊盘 + 地）、`q_layer`（`unite_with=None`，不并地） |
| `merge_order` | PF 合并成员顺序：`stub1..4, bus, ground_C_chip` |
| `pairwise_unite` | `true` |
| `keepouts` | 每个腔的耦合禁区（`x_range_expanded` 等），供布桥剔除 |
| `seed_cs` | 种子重写成 `{segment, seed, n, pitch}`，与 `bridges.seeds` 同步 |
| `fillet` | `radius_um=1.5`、`after="unite"`、`method="feature_class"`、`classes`、`exclude` |
| `fillet_features` / `fillet_feature_classes` | 与 `fillet.classes` 同内容（兼容不同消费者） |
| `already_radiused` | `turn_fillet_25um`、`cbit_neck_AB`、`pf_stub_R` |
| `chip_extents` | 0.4 mm margin、Flip 覆盖 Base 0.15 mm、最小 2 mm 等计划数字 |

**倒角特征类**（每个都是“每单位 / 每支节 多少个”，不是坐标）：

| class | per | count_per | 说明 |
|:--|:--|--:|:--|
| `res_shorted_end_ground` | unit | 2 | 谐振器短接端、地面上 |
| `cbit_gap_CD` | unit | 2 | Cbit 脖子–圆盘缝的 C/D 角 |
| `tip_23deg` | unit | 1 | 第一转弯弧与直线缝的 23° 交点 |
| `stub_tip_ground` | stub | 2 | 支节末端短接处 |
| `stub_base_gap_CD` | stub | 2 | 支节基部缝角 |
| `pf_metal_AB` | stub | 2 | PF T 结金属角，`method="aedt_feature_edge"` |

总数 = `5N + 6n`。u10：`5×10 + 6×4 = 74`。
其中 A/B 是 `2n = 8`；其余 `5N + 4n = 66`，与旧路径的 66 个目标一致。

### 6. `bridges`：种子 + 座数

结构：

```json
{
  "mode": "seed_duplicate_along_line",
  "layout_mode": "exact",
  "pitch_um": 200.0,
  "sizes": {"24": {...}, "36": {...}},
  "seeds": [
    {"segment": "feed_L", "group": "feed_L", "interval": [x0, x1],
     "pitch": 200.0, "n": 21,
     "seed": {"s0_um": ..., "y_um": 0.0},
     "size_key": "24", "orientation": "x", "grid": "segment_fixed_pitch"}
  ],
  "keepouts": [...]
}
```

- 总线：整段按固定节距网格排座，再剔除耦合禁区（含
  `BRIDGE_KEEPOUT_MARGIN_UM=60 µm`）；连续区间分组，每组一颗种子。
- 支节水平段：区间先 `sorted()`；左侧支节 x 递减，原先直接传反向区间会得 0 座。
- 谐振器：`exact` 时每个腔按自己的臂长出种子；`template` 时只用 u0。
- u10 共 57 颗种子、571 座，逐段为：
  `feed_L 21 + feed_M 135 + feed_R 21 + 4 支节 ×56 + 10 腔 ×(4+3+4+6)`。

### 7. `ports`：公式，不是烤熟四边形

```json
{"name": "Port_pf_p1", "attach": "pf.p1", "chip": "C_chip", "z0_ohm": 50.0,
 "formula": {"x_end": "-(L_bus/2 + L_ext)", "y": 0,
             "width": "w", "gap": "gap_bus", "orientation": -1}}
```

渲染端用 PF 实例的 `L_bus_um / L_ext_um / w_um / gap_bus_um` 代公式，
算出端口 sheet 和积分线。Eigenmode 下赋 50 Ω 集总 RLC。

### 8. `chips`

- `z_um`：C 0，Q 14（来自 `qm_tables.chip_z_um`）
- `substrate_um`：500
- `ground_plan_um`：按旧路径算法（几何包围盒 + buffer，`use_die=False`），
  Q 片再裁到 `x = ±(L_bus/2 − 200 µm)`，y 与 C 片同宽。
  当前 C `[-30401.4602, -595, 30401.4602, 313]`，Q `[-14800, -595, 14800, 313]`。

### 9. `hygiene`

```json
{"method": "preboolean_collapse", "threshold_um": 0.1,
 "keep_min_edge_um": 3.0, "when": "pre_boolean"}
```

只声明策略；真正塌缩由渲染端在建局部轮廓时执行（见
[04-render-plan.md](04-render-plan.md)）。阈值在 `spec.py`：
`HYGIENE_COLLAPSE_UM = 0.10`、`HYGIENE_KEEP_EDGE_UM = 3.0`。

### 10. `derived`

`n_units`、`L_ext_um`、`L_bus_um`、`pitch_um`，方便建模机不装 QM 也能核对。

## 导出端明确不做的事

| 不做 | 原因 |
|:--|:--|
| `unary_union` 合并总线 + 支节 | 渲染端要按 splice 顺序自己并 |
| Shapely 预倒 A/B 并写绝对坐标 | 倒角改成特征类，unite 之后在 AEDT 里倒 |
| `simplify` / `buffer` 改轮廓 | 间隙卫生改为布尔前伪边塌缩 |
| 写 AEDT 命令 | 网表必须可单独拷到建模机 |
| 只给烤熟 `(xc, yc)` 桥点 | 必须给区间 + 种子 + 座数 |

## 命令

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu
set PYTHONPATH=..;../..
set PYTHONIOENCODING=utf-8

:: 从 spec 现装并导出一份网表（不写产品 out/）
..\..\.venv\Scripts\python.exe -c "from Qaotu.src.exporters.export_ir import export_u10_netlist; d=export_u10_netlist(write=False)"

:: 旧导出命令附带写网表（不取代旧 JSON 主路径）
..\..\.venv\Scripts\python.exe -m Qaotu.src.exporters.export_ir --units 10 --netlist
:: 默认在 src/out/u10_nb.netlist.json

:: 三个 hook 写盘（会改写 out/，测试里不要开）
..\..\.venv\Scripts\python.exe -c "from Qaotu.src.exporters.export_ir import export_u10_netlist as f; f(write=True)"
```

> Windows 控制台默认 GBK，导出日志里的 `µm` 会触发
> `UnicodeEncodeError`。设置 `PYTHONIOENCODING=utf-8`，或直接用
> `inspect_netlist.py`（它内部重设 stdout）。

下一步：检查这份网表合不合法，见 [03-contract.md](03-contract.md)。
