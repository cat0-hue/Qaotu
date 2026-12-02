# 13 · 区间桥计划（设计与实施计划）

> 状态：v1/v2 已合并 main。v1 `966e38a`（合并 `e48dbb8`），v2 `c222a76`
> （合并 `f0c55c6`）。v1 只支持平移轴；v2 的 plan bundle 覆盖固定腔长 stage1，
> 但它是**原生/实验路径**，不是设计扫参的主路径。
> 设计扫参逐值导出，桥跟当前腔/走线走；原生只要求每段座数固定、位置可随变量移动。
> 2026-12-02：G1 PASS（表达式常数带 `um`）；native 图元配方离线层已合 main
> （`0e47301`），实时接线 `--native-build` 也已合 main（`ced41ef`）。
> G2 最小探针 PASS；完整 u10 内网构建与 G3 待做，设计保留。
> 基线 `be26ebe`，缓存 `b92f7d1`。现状布桥见 [12-bridge-strategy.md](12-bridge-strategy.md)，
> 缓存见 [14-bridge-cache.md](14-bridge-cache.md)。
> 目标：一套桥座覆盖一个扫参区间，桥层不再随参数跳，为原生 AEDT 扫参做离散层。

## 1. 问题

现在是每个参数值各排一次桥。改 `L_c`，总线座数跟着变：

| `L_c` | 总线座 | 总桥 |
|--:|--:|--:|
| 200 | 177 | 571 |
| 240 | 175 | 569 |

把 200 µm 排出的桥直接用到 240，会有 20 座进入 240 的禁区（区间计划实测）。
3 单元原生原型在 240/260 保留 165 座，桥板进入扩展禁区，原因相同：
`DuplicateAlongLine` 的座数在建模时烤死，变量只能移动实体，不能增删。

区间桥计划要解决两件事：

1. **离散层**：桥座在区间内固定，不随参数跳。
2. **可检查**：每个取值都能证明桥板不在禁区里、臂座在金属上。

连续几何（`sheets`、`merged_etches`、trace、端口）不在这份计划里。它们是
原生扫参的第二层，见第 8 节。

## 2. 决策

### 2.1 禁区口径

采用物理耦合窗口加桥板净距，不再保留 60 µm 中心余量。下表的 A、B 都是
`[190,240]` 区间计划；现行是 200 µm 单值：

| 口径 | 定义 | 总线座 | 总桥 | 桥板到耦合窗口 |
|:--|:--|--:|--:|--:|
| 现行（200 单值） | 中心 `cl/2 + 60` | 177 | 571 | 48.5 |
| A | 并集仍含 60 | 188 | 582 | 48.5 |
| B | 真实窗口 + `EDGE` | 189 | 583 | `EDGE` |

`EDGE` 默认 12 µm，允许 10–20。10、12、20 的总线座都是 189，所以取 10 还是 20
不影响座数，只影响桥板离耦合窗口多远。先按 12 实现，内网用 10 和 20 各做一次
Qc 对照后定值。

选 B 的理由：桥板贴到禁区边，满足“耦合段两端尽量近”；座数与 A 只差 1，
不存在用座数换间距的取舍。

### 2.2 两条轴

| 轴 | 参数 | 金属怎么动 | 处理 |
|:--|:--|:--|:--|
| `translate` | `L_c` | 窗口右沿固定，窗口向左长；实例左移 | 禁区取右沿并集，重排总线；臂座按锚点 |
| `clearance`（v2） | `L_total` | 每臂拉伸 `ΔL/4`，左端动、右端固定 | 座位完全不动；只查最短端的弧净距 |

`L_total` 解到臂长的公式在
[`resonator_tools.py:63`](../../src/toolbox_metal/resonator_tools.py#L63)：
`arm = (L_total − cl − 竖段 + 倒角损失) / n_arms`。所以总长缩短 `ΔL`，横臂缩短
`ΔL/4`。

### 2.3 开关

默认导出不变，只有显式传区间才走区间计划。建议的开关：

```text
--coupling-range lo:hi
--cavity-range lo:hi
--bridge-edge-um 12
--plan-anchor 200
```

### 2.4 锚点

臂座必须按一个**固定锚点**算，不能按每次导出的当前值算。否则 190、200、240 三次
导出会得到三套不同的臂座，指纹对不上。

锚点默认取设计当前值。同一区间的所有取值必须传同一个 `--plan-anchor`。总线座由
联合禁区决定，与锚点无关；臂座由锚点几何决定，与当前导出值无关。渲染时桥建在
锚点位置，当前几何只用于检查。

v2 用 plan bundle：锚点导出一次，其他取值通过 `--plan-from` 只替换
`bridges.seeds`、`bridges.sizes`、`bridges.plan`，保留各自当前
`bridges.keepouts` 和 `splice.keepouts`。v1 只覆盖臂长不变的平移轴；固定腔长
stage1 用 v2。

**但设计扫参不用这条路径。** 设计扫参每个取值单独导出/建模，桥跟着当前腔和
走线排；座数可以随设计变，最后选一个设计。v2 的固定世界坐标只是原生/实验
路径。原生真正需要的是：每段桥的 `n` 和 size 固定，位置可以随变量移动。
每段座数不是单独选的，是由区间并集禁区决定的：宿主跨度减禁区，再按 pitch
取整。区间并集定下，座数就定下；每个取值的实际窗口/臂长在并集内移动，
位置用表达式跟着走，座数不变。区间内座数会变的段不能原生，退回逐值设计扫参。

计划块把锚点写进每条轴：

```json
{"param": "L_c", "kind": "translate", "lo_um": 190.0, "hi_um": 240.0,
 "anchor_um": 200.0}
```

## 3. 规则

### 3.1 禁区

所有禁区按**桥板外沿**加 `a/2 + EDGE`，得到座位中心的允许域。

| 禁区 | x 范围 | 说明 |
|:--|:--|:--|
| 耦合 | `[right − hi − a/2 − EDGE, right + a/2 + EDGE]` | `right = pos_x + cl/2`，构建时固定；取区间内最大 `hi` |
| T 结 | `±15000、±19000 ± (50 + a/2 + EDGE)` | 支节根部 R=50 弧 |
| 腔转弯 | 运行段端点 ±(25 + a/2 + EDGE) | 只用于端点检查 |

实际构建里 `pos_x` 随 `cl` 左移，窗口右沿 `pos_x + cl/2` 不变，窗口向左长。
所以联合禁区以右沿为锚点，不是中心 ±hi/2。按中心展开会在 `hi` 端把桥座放回
真实窗口内，`check_plan` 会红（u10 实测 10 座）。T 结位置与参数无关。

### 3.2 总线

1. 每条总线减去所有禁区，得到自由区间。
2. 每个自由区间内首末座落在允许域边界，板边距禁区正好 `EDGE`。
3. 节距 `p = L/(n−1)`，取最接近 200 且落在 150–250 的 `n`。
4. 每个区间写一颗种子，`n` 和 `s0` 全区间固定。

`[190,240]`、`EDGE=12` 的总线节距约 195–204 µm。

### 3.3 支节

几何与 `L_c`、`L_total` 都无关，保持现状：4 根，每根 56 座，共 224 座。

### 3.4 臂桥

保持锚点 seeds 不动，不重排。从锚点 seeds 取所有单元、所有排的最小
“板边到运行段端点”距离 `d0`。v1 实测（u10、锚点 200）最紧是 u9 偶数排：

```text
d0 = 57.77 µm
```

早期按座位中心间隙 94.3 µm 减板半宽得到的 82.8 µm 是另一种端点口径；实现以
57.77 µm 为准。

下面 `L0` 指锚点值。

判据：

| 轴 | 缩短/平移量 | 判据 |
|:--|:--|:--|
| 腔长（v2） | `Δarm = (L0_total − lo_total)/4` | `Δarm + EDGE ≤ d0` |
| `L_c` 左端 | `(cl_hi − L0)/2` | `shift + EDGE ≤ d0` |
| `L_c` 右端 | `(L0 − cl_lo)/2` | `shift + EDGE ≤ d0` |
| 两轴同时（v2） | 左端 `(cl_hi−L0)/2 + Δarm`，右端 `(L0−cl_lo)/2` | 分别判 |

v1 的 `L_c` 判据用窗口半移 `(hi−anchor)/2`，偏保守；固定总长时臂座实际只移
`Δcl/8`。u10 `[190,240]` 实测 `arm_margin_um` 是 25.77（锚点 200）和 20.77
（240 固定总长）。

`EDGE=12`、`d0=57.77` 时，偶数排允许臂缩短 45.77 µm，对应总长缩短约 183 µm；
奇数排约 583 µm。`L_c` 两端各允许 45.77 µm，按 v1 的半移口径约 91.5 µm 跨度。

### 3.5 丢座

判据不过时，从**该排的紧端**丢座，丢整个区间，不按值重排。丢一座后重算下一座
的间隙；通常丢一座就够。受影响的是每一排，不是整个平面只丢一座。计划块记录
`dropped` 和丢座后的座数。

预期数字：

| 总长缩短 | 受影响排 | 每单元丢座 | 臂座总数 |
|--:|:--|--:|--:|
| ≤ 约 180 µm | 无 | 0 | 170 |
| 180–580 µm | 偶数排 | 2 | 约 150 |
| > 580 µm | 四排 | 4 | 约 130 |

## 4. 架构

区间计划是**锚点 seeds 的后处理**，不是第二套排桥器。锚点几何仍由
`_resolve_bridges` 算，默认路径一行不改。

```text
spec.py 基准参数
      │
      ▼
_resolve_bridges（现有，不动）──► 锚点 seeds（按 --plan-anchor）
      │
      ▼  只有区间模式
bridge_plan.apply(anchor_seeds, spans, features, axes, edge)
      │  1. 总线：按联合禁区重排
      │  2. 支节：原样
      │  3. 臂：原样，按紧端丢座
      │  4. 指纹 + plan
      ▼
网表 bridges.seeds + bridges.plan
      │
      ├──► build_hfss.py：check_plan，按当前值复查
      └──► sweep.py：断言各取值指纹一致
```

### 4.1 模块

新增 `src/toolbox_metal/bridge_plan.py`，纯几何，不 import QM/AEDT：

```python
def apply(anchor_seeds, spans, features, axes, edge) -> tuple[list[dict], dict]
def fingerprint(seeds, axes, edge) -> str
def check(seats, plan, geometry) -> list[str]
```

`anchor_seeds` 来自现有 `_resolve_bridges`，按锚点构造。`features` 是耦合禁区加
T 结/弧长声明。渲染端不 import 这个模块；`build_hfss.py` 自己读 `plan` 做轻量
校验。当前几何只用于 `check`，不参与排座。

### 4.2 计划块

```json
"plan": {
  "schema": 1,
  "kind": "bridge_range",
  "edge_um": 12.0,
  "axes": [
    {"param": "L_c",     "kind": "translate", "lo_um": 190.0, "hi_um": 240.0,
     "anchor_um": 200.0},
    {"param": "L_total", "kind": "clearance", "lo_um": 4017.194, "hi_um": 4217.194,
     "anchor_um": 4117.194}
  ],
  "seats": {"bus": 189, "stub": 224, "arm": 170, "dropped": 0, "total": 583},
  "arm_margin_um": 50.8,
  "outside": "reexport",
  "fingerprint": "sha256:..."
}
```

`fingerprint` 只哈希 `seeds + axes + edge + dropped`。同一区间、同一锚点下，
不同当前值导出的指纹必须相同。

`L_total` 轴示例取 u5 的 ±100 µm；其他单元按各自的 `RES_LENGTHS` 写。

### 4.3 渲染端

`build_hfss.py` 增加 `check_plan`：

1. 当前取值在 `axes` 内，否则报“区间外，需要重导”。
2. 每座总线桥板在当前耦合/T 结禁区外，板边净距不小于 `EDGE`。
3. 每座臂桥在当前运行段内，板边到端点不小于 `EDGE`。
4. 没有 `plan` 的旧网表按原行为，不报错。

构建仍用 `bridges.seeds`，不重排、不半重建。

## 5. 文件改动

| 文件 | 改动 |
|:--|:--|
| [`spec.py`](../../src/spec.py) | `BRIDGE_EDGE_CLEAR_UM=12.0`、节距上下限、schema |
| `bridge_plan.py`（新） | 并集、贴边排布、臂检查/丢座、指纹 |
| [`contribution.py`](../../src/exporters/contribution.py) | PF 声明 T 结禁区；谐振器声明弧长禁区；加 `scope` |
| [`netlist.py`](../../src/exporters/netlist.py) | `export_netlist(range=...)`；委托；写 `plan`；合同校验 |
| [`run.py`](../../src/cli/run.py)、[`export_ir.py`](../../src/exporters/export_ir.py) | 四个新开关：`--coupling-range`、`--cavity-range`、`--bridge-edge-um`、`--plan-anchor` |
| [`sweep.py`](../../src/cli/sweep.py) | 传区间；日志打指纹；断言一致 |
| [`build_hfss.py`](../../src/out/build_hfss.py) | `check_plan`、`--check-plan`、`--require-plan` |
| [`panel.py`](../../src/out/panel.py) | 摘要显示区间、座位、`arm_margin_um` |
| `test_bridge_plan.py`（新） | 纯几何 + 集成 |
| [verify-bridge-keepout](../../.claude/skills/verify-bridge-keepout/SKILL.md) | 区间模式的区间性质要加节点切割与贴边排布 |

## 6. 验证

| 用例 | 判据 |
|:--|:--|
| 默认导出不变 | u10/sample/swapped 的 sha256 不变，仍是 571 座 |
| 指纹一致 | 平移轴和固定腔长 v2（`--plan-from`）下，190/200/240 的 `seeds` 与 `plan` 指纹相同 |
| 座数 | 总线 189、支节 224、臂 170、总 583 |
| 总线贴边 | 每个自由区间首末座板边距禁区 12 µm |
| 端点检查 | `check_plan` 在 190、240 都通过；手改一座必须失败 |
| 臂端净距 | `arm_margin_um` 不小于 `EDGE`；缩短超限时按排丢座 |
| 旧网表 | 无 `plan` 仍能 `--check`、`--dry-run`、建桥 |
| 内网 | 190、240 各建一次，`failures=0`，桥自检 583，无桥板压禁区 |

## 7. 实测数字

u10、`[190,240]`、`EDGE=12`：

| 项 | 数值 |
|:--|--:|
| 总线座 | 189 |
| 支节座 | 224 |
| 臂座 | 170 |
| 总桥 | 583 |
| 总线节距 | 195–204 µm |
| 最紧臂端 `d0` | 57.77 µm（u9 偶数排） |
| 窗口动作 | 右沿固定；hi 端左沿移动 40 µm |
| `arm_margin_um` | 25.77（锚点 200）/ 20.77（240 固定总长） |
| 指纹（锚点 200） | `sha256:9932bedd…` |

现行交付是 571 座。区间计划多 12 座，来自总线在禁区两侧重新贴边排满。

固定腔长 v2 实测：190/200/240 的 `bridges.seeds` 规范 JSON sha256 都是
`67cf466415fcad15`，`plan.fingerprint` 都是 `sha256:9932bedd…`。v1 的 240 指纹
`sha256:c7990c85…` 是未复用锚点的对照。

v2 的 sweep 在锚点（默认 spec 公共耦合长度，或 `--plan-anchor`）导出一次，其余
取值通过 `--plan-from` 复用锚点 bundle，逐值跑 `check_plan`；锚点不在取值列表时
写临时网表，结束后删除。

## 8. 原生 AEDT 扫参路线

区间计划是三层里的第一层，不是终点。

| 层 | 解决什么 | 状态 |
|:--|:--|:--|
| L1 离散层 | 桥座随参数跳、桥进禁区 | v1 已实现（平移轴） |
| L2 连续层 | `sheets`、`merged_etches`、trace、端口不跟变量 | 下一步审计 |
| L3 原生模式 | 建一次模型，改 AEDT 变量扫参 | L2 之后 |

### 8.1 L2 审计

先审计，不直接写原生。逐项列出依赖参数、当前形态、能否表达式化：

| 对象 | 依赖 | 当前形态 | 风险 |
|:--|:--|:--|:--|
| `sheets` 负片多边形 | `L_c`、`L_total` | 绝对坐标 | 必须表达式化 |
| `merged_etches` | 合并结果 | 绝对坐标 + 拓扑 | 变量更新后不会重并 |
| 谐振器 trace | `L_c`、`L_total` | 绝对坐标 | 必须表达式化 |
| 端口面/积分线 | 位置 | 面可表达式，积分线只收数字 | 位置移动时要重赋或锚定 |
| unite / 倒角 / PEC | 拓扑 | 建时一次性 | 变量更新后可能失效 |
| 臂桥 | `L_c`、`L_total` | L1 已固定 | 区间内不用动 |

审计输出 go/no-go：

- 哪些轴可以原生，大概率是臂长/腔长。
- `L_c` 原生取决于 `sheets`、`merged_etches`、unite 和倒角能否在变量更新后保持正确。
- 不能原生的轴继续走“重导 + 整套 `--fresh`”。

### 8.2 L3 门禁

原生模式放行要同时满足：

1. 命中 1D 轴。
2. 区间完整，端点检查通过。
3. `sheets` 和 `merged_etches` 都是表达式。
4. `check_plan` 通过。

任一不满足就回退重导。最终交付永远走默认整套重建；原生只用于趋势和调值。

## 9. 开放决策

1. `EDGE` 取 10 还是 20。先按 12 实现，用内网 Qc 对照定值。
2. 区间按公共值还是逐单元。v1 只做公共值；逐单元以后加。
3. 多轴是独立 1D 还是二维盒子。v1 用 1D 轴列表，二维只查角点。
4. 丢座是“每排丢一座”还是“丢到通过为止”。v1 用后者，通常只丢一座。
5. 区间模式是否升为默认。建议保持显式开关，默认交付字节不变。
6. 固定腔长 stage1 的臂锚点。v2 已实现 plan bundle：sweep 在锚点导出一次，
   其余取值 `--plan-from` 复用，保留当前 `keepouts`，逐值 `check_plan`。
   **设计扫参不启用这条路径**：逐值导出，桥随当前腔/走线，座数可变。
   原生只要求每段座数固定、位置用表达式随变量移动；区间内座数会变的段
   不能原生。

## 10. 复现

现状测量脚本在 `src/out/_verify/scratch/keepout_range/`（未入库）。实现后的命令：

```bat
set PYTHONPATH=projects;.
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 ^
    --coupling-range 190:240 --bridge-edge-um 12 --plan-anchor 200 ^
    --out out\u10_range.json
.venv\Scripts\python.exe projects\Qaotu\src\out\build_hfss.py ^
    --netlist out\u10_range.json --check-plan --require-plan
```

固定腔长 stage1 用 v2：锚点网表导出一次，其余取值 `--plan-from anchor.json`。
`sweep stage1` 在 `--coupling-range`/`--plan-anchor` 下自动做这件事，并逐值跑
`build_hfss.py --check-plan`。指纹断言由 `sweep.py` 在每个取值导出后自动执行。

**这是原生/实验路径，不是设计扫参主路径。** 设计扫参直接逐值导出，桥跟着
当前腔/走线走，最后选设计；不传 `--coupling-range`/`--plan-anchor`/
`--plan-from`。缓存复用相同输入的布局。

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 ^
    --coupling-range 190:240 --plan-anchor 200 --out out\anchor.json
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 ^
    --coupling-lengths 240um,... --plan-from out\anchor.json --out out\cl240.json
.venv\Scripts\python.exe projects\Qaotu\src\out\build_hfss.py ^
    --netlist out\cl240.json --check-plan
```
