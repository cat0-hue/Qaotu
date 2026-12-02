# 15 · 合同 v2：声明式器件接入与原生 AEDT 扫参

> 状态：声明化已合 main（`6a2adba`）；native 离线层（`0e47301`）和实时接线
> `--native-build`（`ced41ef`）已合 main。G2 最小探针 PASS；完整 u10 内网构建
> 与 G3 未做（2026-12-02）。
> 当前工作路径：v1 逐值设计扫参 + 缓存；桥随腔。
> G1 已在 AEDT 2024.2 + pyaedt 1.9.0 上 PASS（表达式常数带 `um`，
> sheet/box 随变量移动）。native 几何采用“图元配方 / 一步画”。
> 基线 `main` `50846bc`。
> 来源：三个候选设计（声明式收口、版本门控、规则清单）合成。
> 默认交付不变：`version: 1`、`variables: {}`、571 座、三份网表哈希。

## 0. 一页结论

合同需要一次 v2，但不是重写。两件事分开做：

1. **设备异构**：把导出/渲染对器件 `kind` 和组件名的分派全部换成声明。
   `label` 只作诊断标签。几何分派只剩 `contributor`（`polygon` / `segments`）；
   其余能力由 `role/plane/slot/order/fit/etch/connections/merge/fillet/replica/
   chip_plan` 声明。新器件只写 `metadata["qaotu"]`，不改导出/渲染。
2. **原生 AEDT 扫参**：新增 opt-in `native_sweep` 块，默认不出现。首轴只做
   臂长/腔长 `arm_i`/`res_length_i`；`L_c` 在 v2.0 不开放，只留条件门。
   表达式放在 sidecar `expr`/`expr_arc`，不回写现有数值字段。

默认交付的硬约束不变：u10 `3456f924…`、sample `9ceedf96…`、
swapped `0de7492a…`，571 座。

## 1. 现状与审计

### 1.1 必须记住的事实

| 事实 | 位置 |
|:--|:--|
| 顶层 `variables` 恒为 `{}` | `exporters/netlist.py:1711` |
| 端口公式/积分线只收数字；特征点 `xy` 必须有限 | `netlist.py:1837-1915`、`build_hfss.py:208-246` |
| 段式 sheet 走浮点闭合校验 | `netlist.py:1826-1833`、`cpw.py:78-87` |
| `bridge_plan` 只认 `L_c` 平移轴，无 arm/cavity 轴 | `toolbox_metal/bridge_plan.py:232`、`netlist.py:1593` |
| `check_plan` 只按网表当前值复查 | `build_hfss.py:308-401` |
| `L_c` 不得进 official variables | `tests/arch_hooks.py:2288` |
| `merged_etches` 只 union `local_contours` 的 subtract 环 | `netlist.py:839-864` |
| 默认 `n_arms=4`，末端在 `x1+last_extra`，不随臂长移动 | `qlibrary/hanger_resonator.py:234-255` |
| 渲染端仍用 `u(\d+)_res$` 解析谐振器名 | `build_hfss.py:287` |

### 1.2 合同计数已经漂移

同一份合同在不同地方有 16、19、20 三个导出口径和 8、10、12 三个渲染口径。
`03-contract.md` 没有列 `merged_etches`/`replica_groups` 子合同，第 15 条
端口描述也与代码不符。v2 的第一件事是把合同写成**机器可读规则清单**，
文档和测试从清单生成，不再用数字做验收。

### 1.3 器件身份分派点

导出与渲染仍有约 20 处按 `kind` 或名字分派：PF 唯一性、`_contribution`、
`KIND_ORDER`、`_connections`、`_splice`、`_features`、`fit_policy_for`、
`REPLICA_KINDS`、`_chip_ground_extents_um`、`segment_sheets`、
`instance_features`、渲染合同的 PF 要求、`SEGMENT_INSTANCE_KINDS`、
`_current_arm_runs` 等。v2 的目标是把这些清零，兼容分支集中到 `legacy_*`。

### 1.4 桥检查的已知缺口

这些缺口属于 v2 **固定世界坐标**实验路径。设计扫参不走这条路径：每个取值
逐值导出，桥跟当前腔/走线走，座数可变，最后选设计。原生扫参也不再要求
固定世界坐标，只要求每段座数固定、位置可随变量移动。F1/F2 的检查覆盖
对原生仍需补；F3–F8 是固定世界路径的问题，退掉该路径就不阻塞设计扫参。

对抗审查在真实 v2 网表上复现了以下缺口：

1. `check_plan` 只按 x 检查。`seed.y_um`、板宽 `b`、桥墩 `c/d` 不读；
   臂桥 y 移到 5 mm 外仍返回空表。桥建出来会离走线很远，但检查通过。
2. v2 plan bundle 固定的是桥的**世界坐标**，不是桥相对窗口/臂端的几何。
   实测总线最近桥到窗口左沿从 62 µm 变到 12 µm；臂桥到运行段左端从
   114 µm 变到 101.5 µm。控制变量实验里，Qc 相关的是相对几何。
3. `merge_plan_bundle` 只换 `bridges.seeds/sizes/plan`，不更新
   `splice.seed_cs`。合并网表同时存在 583 与 571/569 两套种子视图，
   合同不交叉核对，下游读 `splice.seed_cs` 会看到旧桥集。
4. `check_plan`/sweep 不重算指纹，也不核对 `plan.seats.total`；空
   `bridges.seeds` 的网表仍能通过 `--check-plan`。`grid` 缺失时总线座
   对检查不可见。
5. `--plan-anchor` 只改禁区，臂座仍按当前 ring 排；逐值 CLI 用同一
   区间、同一锚点导出 200 和 240，臂座仍差 5 µm。
6. 固定总长的 clearance 判据仍套用 translate 的半移 `(hi-anchor)/2`，
   不是 `Δarm=(L_total-anchor)/4`；150:300 实测臂座 166、dropped 4，
   而文档预期 170、dropped 0。
7. `--bridge-mode template` 的锚点只含 u0 臂桥；10 单元计划只有 17 座臂桥，
   其余 9 个单元没有臂桥，`check_plan` 和 sweep 仍通过。
8. `--plan-from` 不校验锚点与当前设计一致；4 支节锚点套到 2 支节设计，
   224 座支节桥建在不存在/芯片外的支节上，`--check-plan` 仍通过。

合同 v2 的原生桥计划改为“固定座数 + 位置表达式”：`bridges.plan` 记录每段
固定 `n` 和 size；`native_sweep` 给 `s0`/`y` 的位置绑定；区间内座数会变的段
不能原生。`check_native_plan` 必须覆盖完整 footprint（x/y/b/c/d）、座数和
指纹重算。设计扫参继续逐值、桥随腔，不启用固定世界坐标。

## 2. 设备异构：声明式合同

### 2.1 声明 schema

`metadata["qaotu"]` 升级为（除 `schema/label` 外均可缺省）：

```json
{
  "schema": 2,
  "label": "meander_hanger",
  "unit": 0,
  "slot": "resonator",
  "order": 0,
  "role": "unit_member",
  "plane": "C",
  "contributor": "segments",
  "sheets_recipe": "cpw.meander_hanger",
  "fit": "shared",
  "etch": {"group": "etch_C_chip", "scope": "chip"},
  "extra": {"object_name": "trace_u0_res", "coupling_length_um": 200.0},
  "ports": [],
  "features": [],
  "keepouts": [],
  "bridge_spans": [],
  "bridge_sizes": {},
  "connections": [],
  "merge": [],
  "fillet": [],
  "replica": null,
  "chip_plan": null
}
```

规则：

- `label` 是标签，不参与任何几何或合同分支；`kind` 只作为它的旧名兼容。
- `contributor` 是唯一的几何形态分派：`polygon`（`local_contours`）或
  `segments`（组件给 `segments` + `sheets`）。
- `role` 只允许 `bus_host` / `unit_member` / `loose`；替代“恰好一个
  purcell_filter”。
- `plane` 显式 C/Q；`slot` 单元内唯一；`order` 实例顺序；`fit` 弧拟合。
- `connections`、`merge`、`fillet` 由组件声明；导出端只汇总。
- `replica` 声明复制轴和分组键；`chip_plan` 声明芯片裁剪。
- 桥跨度字段从 `kind` 改名 `primitive`（`fixed_grid`/`horizontal_run`/
  `trace_ring`），与器件标签分开。

### 2.2 设计级拓扑

跨实例的顺序和全局组合放 `design.metadata["qaotu"]`：

```json
{
  "schema": 2,
  "strict_declarations": true,
  "feature_order": ["unit_member:meander", "unit_member:cbit", "bus_host"],
  "merge_groups": [
    {"name": "pf_metal", "members": ["stub1", "stub2", "bus", "ground_C_chip"],
     "joins": [{"blank": "bus", "tools": ["stub1", "stub2"]},
               {"blank": "ground_C_chip", "tools": ["bus"]}]}
  ],
  "fillet_classes": ["res_shorted_end_ground", "cbit_gap_CD", "tip_23deg",
                     "stub_tip_ground", "stub_tip_metal", "stub_base_gap_CD",
                     "pf_metal_AB"],
  "chips": {"q_trim_inset_um": 200.0}
}
```

`joins` 是渲染端 unite 顺序的唯一来源；旧网表没有 `joins` 时由
`compat_v1` 按 `order`/`ground_` 规则生成同样的对。

### 2.3 默认设计迁移

内置五类器件在装配层预填声明，默认网表逐字段不变：

| 实例 | label | role | plane | contributor | fit |
|:--|:--|:--|:--|:--|:--|
| `pf` | purcell_filter | bus_host | C | segments | shared |
| `u{i}_res` | meander_hanger | unit_member | C | segments | shared |
| `u{i}_cbit` | cbit | unit_member | C | polygon | shared |
| `u{i}_unit` | flip_unit | unit_member | Q | polygon | shared |
| `u{i}_moat` | qubit_moat | unit_member | Q | polygon | shared |

合并组、倒角类、复制组、顺序按旧实现逐项复刻。验收是三份交付哈希 +
571 座 + `test_swap_*`。

### 2.4 合同规则清单

v2 把合同改成机器可读清单，ID 为 E01–E20（导出）和 R01–R13（渲染）。
历史 16/19 的计数是旧快照，不再作为验收。清单的每条包含：

```text
id, scope(export/render), check, message, default_bytes_impact
```

文档 `03-contract.md` 与测试从清单生成；`test_contract_registry` 校验清单与
实现一致。关键迁移：

- E05/E11：不再扫 id 子串或 `kind`，按 `segments[].role` 与声明的总线角色。
- E15/R10：`segments` 非空必须有 `sheets`，不再看 `SEGMENT_KINDS`。
- E19：`merged_etches` 结构保留；原生轴移动 contour 实例时该组必须
  `fallback`。
- E20/R12：复制组从 `replica` 声明过滤，不再看 `REPLICA_KINDS`。
- R05：渲染合同要求 `role=bus_host`，不再要求 `purcell_filter`。

### 2.5 新器件路径

1. 器件层写 `QComponent`，产出 `poly` 或 `segments`，不改 exporter/renderer。
2. 装配层写 `metadata["qaotu"]`：必填 `schema/label/role/plane/contributor/
   slot/etch/fit`，按需写 ports/features/keepouts/bridge/connections/merge/
   fillet/replica/chip_plan。
3. 设计级写 `feature_order`/`merge_groups`/`fillet_classes`/`chips`（可选）。
4. 同一个 `export_netlist`；`check_declarations` 报实例名和字段名，不静默丢弃。
5. 同一个 `build_hfss.py --netlist`：`construct_sheets` 只读 `sheets` 或
   `local_contours`；端口按 `attach`；合并按 `joins`；桥按 `primitive`。
6. 两个合同都通过；新增异构探针覆盖 poly 和 segments。

### 2.6 源码守卫

扩展现有 `test_source_guards.py`：

- 禁止 `exporters/netlist.py`、`exporters/contribution.py`、
  `out/build_hfss.py` 在通用路径里比较 `kind`/`label` 字面量；
- 禁止 `u{i}_*`、`re.search(r"u(\d+)_")`、`startswith("u")` 等名字解析；
- `legacy_*` 按函数名 + 文件精确白名单，不用模糊匹配；
- 桥跨度的 `primitive` 与器件 `label` 分开，避免守卫误报；
- 守卫自证：用历史真实写法（`hfss.modeler[name]`、`u{i}_res`）证明会红。

## 3. 原生 AEDT 扫参

### 3.1 开关与默认

- 默认导出仍 `version: 1`、`variables: {}`、无 `native_sweep`。
- 显式 `--contract-v2` / `native_sweep=True` 才写 v2 块。
- 旧渲染端看不到 `native_sweep` 时按数值锚点建静态模型，这是有意的降级。

### 3.2 首轴

首轴是臂长/腔长 `arm_i` / `res_length_i`：

- 默认 `n_arms=4`，末端在 `x1+last_extra`，Cbit/Flip/Moat、短接端、
  23° 尖角、端口都不随臂长移动。
- 臂长只动各横臂左端 `xl=x1-arm`；trace/cut 的段坐标是臂长的仿射函数。
- 腔长通过 `arm=(L_total−cl−竖段+倒角损失)/n_arms` 派生；默认
  `Δarm=ΔL/4`。
- `L_c` 在 v2.0 不开放：它会平移 Cbit/Flip/Moat，移动 `local_contours`
  合并组、短接端和 23° 特征；只留条件门。

### 3.3 表达式

只允许 `arith1` 文法：

```text
expr := term (("+"|"-") term)*
term := factor (("*"|"/") factor)*
factor := number | variable | "(" expr ")" | "-" factor
```

拒绝函数、幂、取模、比较、布尔、字符串、单位、未声明变量；长度 ≤256，
token ≤64，深度 ≤8。原生几何优先用 AEDT 图元（rectangle/arc/polyline/box）
表达，一个特征一个图元；表达式挂在图元参数上，只有复杂静态多边形才用逐点
sidecar。图元配方写在 `native_sweep.primitives`，不把整条折线的每个点变量化。
进 AEDT 的每个常数必须带 `um`；G1 实测 `g1_x+1000` 失败，`g1_x+1000um` 通过。

表达式放 sidecar，不改数值字段：

```json
{"type": "line",
 "p0": [-4000.0, -5.0], "p1": [-500.0, -5.0],
 "expr": {"p0[0]": "arm_0 - 7467.123456",
          "p1[0]": "arm_0 - 3967.123456"}}
```

弧段除数值 `c/r/a0/a1` 外增加 `expr_arc` 三点侧车（`p0/pm/p1` 的表达式），
避免把三角函数带进表达式。旧渲染端忽略 sidecar，按数值锚点建静态模型。

### 3.4 仿射与不变量审计

导出时在包络取 5 个样本（含 lo/anchor/hi），用现有几何生成器重算
`sheets` 或图元配方，对每个图元参数/需要保留的坐标路径拟合 `y=a+b·var`；
最大残差 >1e-6 µm 就拒绝该轴。
同时比较 `ports/features/chips/keepouts/bridges/merge_groups/fillet_classes`
的规范哈希，任何不一致写入 `native_sweep.audit` 并拒绝（桥座由区间计划
覆盖、条件特征轴显式允许除外）。

桥：原生只要求每段桥的 `n` 和 size 固定，位置可以随变量移动。
`n` 由区间并集禁区决定：宿主跨度减去禁区，再按 pitch 取整。`bridges.plan`
记录这个座数，不记录世界种子；`native_sweep` 给 `s0`/`y` 的位置绑定；
`DuplicateAlongLine` 的 count 固定。区间内任何 segment 的座数变化就不能原生，
退回逐值设计扫参。`check_native_plan` 在两端检查座数不变、完整 footprint
（x/y、板宽 `b`、桥墩 `c/d`）仍在窗口/运行段外；合并网表断言
`bridges.seeds` 与 `splice.seed_cs` 指向同一批种子。

### 3.5 合同 N 系列

新增 `check_native_sweep`（导出与渲染各一份实现）至少包含：

| ID | 规则 |
|:--|:--|
| N01 | `native_sweep` 只在显式请求时出现；默认无 `expr` |
| N02–N03 | 块形状、schema、轴类型、单位 µm |
| N04–N07 | 轴名唯一、过 `ARM_NAME_RE`、不进 `COUPLING_NAME_RE`；per_unit 不缺变量 |
| N08–N10 | 表达式白名单、变量闭包、无死变量、无自由变量 |
| N11 | 仿射审计 `ok`，采样覆盖 lo/anchor/hi |
| N12 | 端口/特征/芯片/禁区/合并组/倒角类/末端引脚在包络内不变 |
| N13 | 轴移动 `local_contours` 实例时，该 `merged_etches` 组必须 `fallback` |
| N14 | 有桥必须有 `bridges.plan`，包络在 `arm_margin_um` 内，端点 `check_native_plan` 通过 |
| N15 | 端口仍是数值；v2.0 不允许端口表达式 |
| N16 | 特征 `xy` 数值且审计不变 |
| N17 | `L_c` 轴默认禁止；条件轴必须 `l_c.allowed=true` 且有 `validated_by` |

### 3.6 渲染端与内网门禁

`build_hfss.py` 自包含实现：写 AEDT 变量、按 `expr`/`expr_arc` 建几何、
变量更新后检查对象存活、倒角类计数、桥座端点；失败即停，不静默继续。
Optimetrics 线性扫参只在 `--solve-sweep` 显式开启时创建。

三个内网门禁：

- **G1**：已 PASS（AEDT 2024.2 + pyaedt 1.9.0，2026-12-02）。
  `create_polyline`/`CreateBox` 接受带 `um` 的表达式顶点；变量更新后
  sheet/box 移动 1000 µm。无单位常数会报 AEDT API error。native 暂停，
  图元配方设计保留。
- **G2**：变量更新后 unite/fillet/PEC 是否仍有效。
- **G3**：`L_c` 条件轴：实例 CS 原点表达式、短接端/23° 特征、合并组
  fallback、桥座端点、unite/fillet 运行时全部通过。

## 4. 兼容与验证

### 4.1 默认不变

| 项 | 值 |
|:--|:--|
| u10 网表 sha256 | `3456f924bc1e5c1ad2fe553dab96c2565ddf23d5c43beee6385576b41ac08b4a` |
| sample 网表 sha256 | `9ceedf9632f611016959c5c3f3c232af6ecf3a991e67596f8f12a86155571373` |
| swapped 网表 sha256 | `0de7492ad0b439c89cabc138980297bc770f2f03bde38b558f7237b3ff709064` |
| 桥种子 / 座 | 57 / 571 |

默认导出不写 `native_sweep`、不写声明新字段；`variables: {}`。
`test_delivery_hashes`、`test_bridge_range_plan` 的默认导出断言保持绿。

### 4.2 测试

- `test_contract_registry`：清单与实现一致，16/19/20 漂移消失。
- `test_declaration_contract`：新 poly/segments 器件、缺锚点、双锚点、
  悬空 merge/fillet/connection、重复 slot、未声明组件。
- `test_native_sweep_contract`：18 个负向用例（表达式/锚点/包络/合并组/
  端口/特征/L_c 政策/裸 out）。
- `test_native_default_invariance`：原生导出删掉 `native_sweep` 与
  `variables` 后与默认逐字节相同。
- 源码守卫扩展；守卫自证用历史 bug。
- 新测试注册进 `run_all`；`CHANGES.md`、`VARIABLES.md` 同步。

### 4.3 裸 `out/`

`native_sweep` 的读取/校验/求值在 `build_hfss.py` 内自包含；不 import
Qaotu/qiskit_metal。导出端与渲染端各一份实现，用 parity 测试逐点对照。
旧 `sample_netlist.json` 无 `native_sweep` 仍能 `--check`/`--dry-run`/建桥。

## 5. 落地顺序

| 步 | 内容 | 验收 |
|--:|:--|:--|
| P0 | 冻结三份哈希、571、默认导出逐字节 | 基线全绿 |
| P1 | 机器可读规则清单 + 文档/测试生成 | 16/19/20 漂移消失 |
| P2 | 声明 schema + `check_declarations`；默认不写新字段 | 三份哈希不变；新声明探针通过 |
| P3 | 导出端 kind/名字分支迁到声明；`joins`/connections/chips/features | `test_contribution`、`test_swap_*` 全绿 |
| P4 | 渲染端 kind/名字分支迁到 `role/unit/joins`；源码守卫 | `test_bare_out`、`test_render_plan` 全绿 |
| P5 | `native_sweep` 合同 + 离线审计；不接 AEDT | 负向测试全绿；默认字节不变 |
| P6 | 臂长/腔长轴导出 + 仿射探针 + 桥固定座数/位置绑定 | 包络两端 `check_native_plan` 座数不变、位置合法 |
| P7 | 渲染端表达式透传 + G2 内网最小验证 | live 最小扫参；失败回退重导 |
| P8 | `L_c` 条件轴（仅当决策允许） | G3 全过；政策测试更新；默认 false |

前五步不依赖 AEDT，先把声明式重构独立落地；G1 已过，native 暂停，前五步仍然独立有价值。

## 6. 风险与开放决策

| 风险 | 缓解 |
|:--|:--|
| G1 表达式顶点 | 已 PASS；常数必须带 `um`；剩余风险是图元/表达式体积 |
| G2 变量更新后 unite/fillet 失效 | 臂长轴按不变量设计；运行时自检；失败停 |
| G3 `L_c` 运行时失效 | 默认 `allowed=false`；条件块 + 运行时门禁 |
| `merged_etches` 绝对坐标 | N13 强制 fallback；不重 union |
| 桥座随臂长缩短掉落 | arm 轴按最短端丢座；端点检查 |
| 桥检查只查 x、seed_cs 不一致 | 完整 footprint 检查 + seed_cs 一致性门禁；见 1.4 |
| 指纹/座位不重算 | `check_native_plan` 从 seeds 重算 fingerprint 和 seats；空 seeds 拒绝 |
| template / plan-from 设计不一致 | 区间模式拒绝 template；锚点做设计指纹校验 |
| 控制变量只固定世界坐标 | 明确相对几何方案；不能把“桥不动”当作相对几何不变 |
| 声明改变序列化顺序 | 声明只作输入；默认不写新字段 |
| 源码守卫误报/漏报 | 区分器件/图元标签；`legacy_*` 精确白名单 |
| 文档计数漂移 | 规则清单机器可读；不再用数字验收 |
| 政策冲突 | 新增 `assert_native_sweep_policy`；L_c 条件轴显式决策 |

开放决策：

1. v2 网表版本：默认 `version:1`，新器件 `version:2`，还是尽快统一？
   建议前者。
2. 首轴：臂长 `arm_i` 还是腔长 `res_length_i`？建议两者同一套机制，
   先臂长后腔长。
3. `L_c` 原生是否允许？建议 v2.0 不允许，留条件门。
4. 原生是否用于最终交付？不允许；最终交付整套重导。
5. 包络谁定？显式写在 `native_sweep`，不从值列表猜。
6. 合同清单维护：代码清单为单一来源，文档/测试生成。
7. 第三方段配方：首版只允许已注册配方。

## 7. 设计取舍

- 设备接入用**声明 + 能力标签**，不用“kind → handler 注册表”。注册表仍要
  改导出端，达不到只靠声明。
- 声明只作输入，不序列化进默认网表；默认字节不变。v2 只在显式开关下写
  `declarations`/`native_sweep`。
- 原生表达式放 sidecar，不改数值字段；旧渲染端可降级建静态模型。
- 首轴选臂长/腔长，不选 `L_c`；`L_c` 会动 Cbit/Q 层和合并面，风险高。
- 不重并 `merged_etches`；改用冻结资产证明 + fallback。
- 合同计数改为机器清单，不再维护 16/19/20 三个数字。
