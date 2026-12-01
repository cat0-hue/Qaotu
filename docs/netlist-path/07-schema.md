# 07 · 网表字段速查

单位一律 **µm**（长度）与 **度**（角度）。坐标分两种：

- **全局**：`pos_x_um/pos_y_um`、`chips.ground_plan_um`、桥种子 `s0_um/y_um`。
- **实例局部**：`local_contours`、`segments[].*_local_um`。渲染端先建
  `CS_<name>`（原点 = `pos`，x 轴按 `orientation_deg`），再画局部几何。

## 顶层

| 键 | 类型 | 含义 |
|:--|:--|:--|
| `format` | str | 固定 `"qaotu-netlist"`（旧值 `qsim8-netlist` 兼容一版） |
| `version` | int | 当前 `1` |
| `meta` | dict | `n_units`、`N`、`units` 等 |
| `units` | dict | `{"length": "um"}` |
| `variables` | dict | 预留；步骤 1/2 为空 |
| `instances` | list | 器件实例，见下 |
| `segments` | list | 所有实例段的展平副本 + 合成 `bus` |
| `connections` | list | 连接规则 |
| `splice` | dict | 合并、倒角特征类、禁区、芯片计划 |
| `features` | list | 倒角目标 `[{class, owner, chip, xy}]`，世界坐标；内置 kind 计算 + 组件声明，缺省视为空 |
| `bridges` | dict | 种子 + 座数 + 尺寸 + 禁区 |
| `ports` | list | 端口公式（数值；`attach` 指向实例） |
| `chips` | dict | 地平面范围、z、衬底 |
| `hygiene` | dict | 伪边塌缩策略 |
| `derived` | dict | `n_units`、`L_ext_um`、`L_bus_um`、`pitch_um` |

## 实例 `instances[]`

公共字段：

| 字段 | 含义 |
|:--|:--|
| `name` | 组件名，如 `pf`、`u0_res` |
| `kind` | 内置：`purcell_filter` / `meander_hanger` / `cbit` / `flip_unit` / `qubit_moat`；其他声明值走多边形通用路径 |
| `chip` | `C_chip` / `Q_chip` |
| `layer` | `C` / `Q` |
| `etch_group` | 负片合并组名；Q 层按单元 `etch_<chip>_u<N>`，其余 `etch_<chip>` |
| `z_um` | 该芯片的 z |
| `pos_x_um`、`pos_y_um` | 实例原点（全局） |
| `orientation_deg` | 绕 z 的角度 |
| `already_radiused` | 已倒圆特征名列表；`False` 表示无 |
| `local_contours` | 多边形实例的局部轮廓（含 `row`、`subtract`、`local_rings[{exterior, holes}]`） |
| `segments` | 段式实例的段列表 |
| `sheets` | PF / 谐振器的图元配方 `[{name, member, subtract, segments}]`；缺省是合同错误 |

### `purcell_filter` 额外字段

`L_bus_um`、`L_ext_um`、`w_um`、`gap_bus_um`、`w_stub_um`、`gap_stub_um`、
`d_um`、`R_um`、`n_stubs`、`stub_offset_um`、`L1_um`..`L4_um`。

### `meander_hanger` 额外字段

`coupling_length_um`、`arm_length_um`、`n_arms`、`pitch_um`、`fillet_um`、
`first_turn_gap_um`、`last_arm_extra_um`、`trace_width_um`、`trace_gap_um`、
`bus_width_um`、`bus_gap_um`、`termination`、`ground_short`、`pin_overlap_um`、`mirror`。

### `cbit` 额外字段

`r_pad_um`、`feed_width_um`、`gap_um`（导出端据此算 C/D 特征点）、`neck_fillet_um`。

## 段 `segments[]`

| 字段 | 出现在 | 含义 |
|:--|:--|:--|
| `id` | 全部 | 段名（`feed_L`、`stub1`、`coupling`、`res_run0`…） |
| `kind` | 全部 | `straight` / `stub` |
| `role` | 全部 | `bus` / `stub` / `coupling` / `arm` |
| `width_um`、`gap_um` | 全部 | 中心导体宽、缝宽 |
| `already_radiused` | 全部 | 该段已带圆角的特征或 `False` |
| `x0_um`、`x1_um`、`y_um` | PF 总线 | 全局 x 区间与 y |
| `xj_um`、`length_um`、`side`、`sy` | PF 支节 | 接点 x、中心线长、左右、上下面 |
| `d_um`、`R_um` | PF 支节 | 总线到支节距离、弯头半径 |
| `butt_join` | PF 支节 | `"bus_edge"`：与总线共边、不重叠 |
| `x0_local_um`、`x1_local_um`、`y_local_um` | 谐振器 | 局部中心线 |
| `index` | 谐振器臂 | 臂序号 |

顶层还含一条合成段：

```json
{"id": "bus", "name": "bus", "role": "bus",
 "parts": ["feed_L", "feed_M", "feed_R"]}
```

它不参与建面，只表示“总线由这三段组成”。

## 连接 `connections[]`

```json
{"from": "u0_res.end", "to": "u0_cbit.feed", "rule": "centerline_align"}
{"from": "u0_res.coupling", "to": "pf.bus",
 "rule": "coupled_not_united", "gap_from": "bus"}
```

- `centerline_align`：末端与引脚按中心线对齐。
- `coupled_not_united`：保持缝宽，不合并。

## 拼接 `splice`

| 键 | 含义 |
|:--|:--|
| `merge_groups[]` | 每组 `{name, description, pairwise_unite, members, order}`；`q_layer` 的 `unite_with=None` |
| `merge_order` | PF 合并成员顺序 |
| `pairwise_unite` | 是否两两并 |
| `keepouts[]` | `{kind, unit, x0_um, x1_um, y0_um, y1_um, margin_um, x_range_expanded}` |
| `seed_cs[]` | `{segment, seed, n, pitch}`，与桥种子同步 |
| `fillet` | 见下 |
| `fillet_features` / `fillet_feature_classes` | 与 `fillet.classes` 相同 |
| `already_radiused` | 三个全局特征名 |
| `chip_extents` | 0.4 mm margin、Flip 覆盖 0.15 mm、最小 2 mm、顶片内缩标记 |
| `n_stubs`、`n_units` | 冗余计数，便于核对 |

`fillet`：

```json
{"radius_um": 1.5, "after": "unite", "method": "feature_class",
 "classes": [
   {"class": "res_shorted_end_ground", "radius_um": 1.5,
    "after": "unite_ground", "per": "unit", "count_per": 2}
 ],
 "pending": [],
 "exclude": ["already_radiused", "turn_fillet_25um",
             "cbit_neck_AB", "pf_stub_R"]}
```

`pf_metal_AB` 额外带 `"method": "aedt_feature_edge"`。

## 桥 `bridges`

```json
{"mode": "seed_duplicate_along_line",
 "layout_mode": "exact",
 "pitch_um": 200.0,
 "sizes": {"24": {"a": 23.0, "b": 62.0, "c": 15.0,
                   "d": 15.0, "s": 24.0, "h": 2.47}},
 "seeds": [ ... ],
 "keepouts": [ ... ]}
```

种子：

| 字段 | 含义 |
|:--|:--|
| `segment` | 段名（`feed_L`、`stub3`、`u4_res:res_run1`…） |
| `group` | 复制分组名 |
| `interval` | 允许布桥的区间（全局 x） |
| `end_clear_um` | 区间两端避让 |
| `pitch` | 座距 |
| `n` | 座数 |
| `seed` | `{s0_um, y_um}` 第一座中心；`n=0` 时为 `null` |
| `size_key` | 取 `sizes` 的键（`24` / `36`） |
| `orientation` | 当前只支持 `x` |
| `grid` | `segment_fixed_pitch` 等，说明座是网格排的 |
| `side` | 支节种子额外字段 |

## 端口 `ports[]`

端口由组件在 `metadata["qaotu"]["ports"]` 里声明；导出端把声明写成顶层
`ports`。**实例 metadata 本身不进网表**。`attach = "<实例>.<pin>"` 指向
声明的实例，渲染端在该实例的帧（`pos_*` + `orientation_deg`）里解析。

| 字段 | 含义 |
|:--|:--|
| `name` | 端口名，非空且唯一 |
| `attach` | `<实例名>.<pin>`，如 `pf.p1` |
| `chip` | 端口所在芯片 |
| `z0_ohm` | 50 |
| `formula.x_end_um` | 端口中心 x（实例局部，µm，带符号） |
| `formula.y_um` | 端口中心 y（实例局部，µm） |
| `formula.width_um` | 中心导体宽（µm） |
| `formula.gap_um` | 缝宽（µm） |
| `formula.orientation` | `-1` / `1`，决定 sheet 与积分线朝外方向 |

公式是数值；渲染端只用它们和实例帧算 quad 与积分线，不再读 PF 参数。
旧网表里的表达式字符串（`"w"`、`"-(L_bus/2 + L_ext)"`）会被合同拒绝。

## 芯片 `chips`

| 字段 | 含义 |
|:--|:--|
| `z_um` | C 0 / Q 14 |
| `substrate_um` | 500 |
| `ground_plan_um` | `[x0, y0, x1, y1]` 地平面范围 |

## 卫生 `hygiene`

```json
{"method": "preboolean_collapse", "threshold_um": 0.1,
 "keep_min_edge_um": 3.0, "when": "pre_boolean"}
```

## 派生 `derived`

`n_units`、`L_ext_um`、`L_bus_um`、`pitch_um`。

## 渲染端实际读哪些

| 渲染函数 | 读的字段 |
|:--|:--|
| `construct_sheets` | `instances[].kind/chip/z/pos/orientation/etch_group`、`sheets`（PF/谐振器）、`local_contours`（多边形）、`hygiene` |
| `feature_fillet_targets` | 顶层 `features`（class/owner/chip/xy） |
| `netlist_ports` | `ports[].attach/formula`、`instances[].pos/orientation`（所属实例帧）、`chips[].z_um` |
| `netlist_bridge_items` | `bridges.sizes/seeds/pitch_um`、`chips[].z_um` |
| `unite_steps` | `splice.merge_groups` |
| `_render_boxes` | `chips[].z_um/substrate_um/ground_plan_um` |
| `_netlist_eigen_setup` | `meta.n_units`（旧网表无此字段时回退 1） |

> 兼容性：新增字段不会破坏旧读取；但改名/删字段会同时破坏导出合同、
> 渲染合同和至少 3 个测试。改字段前先看 [03-contract.md](03-contract.md)。
