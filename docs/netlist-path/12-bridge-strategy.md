# 12 · 空气桥布桥策略（现状）

> 范围：`be26ebe` 的默认 `exact` 布桥。本文只描述现在怎么排，不写改法。
> 代码在 [`toolbox_metal/bridges.py`](../../src/toolbox_metal/bridges.py)、
> [`exporters/netlist.py`](../../src/exporters/netlist.py)、
> [`exporters/contribution.py`](../../src/exporters/contribution.py)。
> 区间桥计划见 [13-bridge-range-plan.md](13-bridge-range-plan.md)。
> 布局缓存见 [14-bridge-cache.md](14-bridge-cache.md)。

## 1. 一座桥的几何

每座桥由 1 张顶板和 2 个桥墩组成。工艺表在
[`bridges.py:21`](../../src/toolbox_metal/bridges.py#L21)：

| key | a（沿走线） | b（跨向） | c（墩跨向） | d（墩沿走线） | s（墩内沿净跨） |
|:--|--:|--:|--:|--:|--:|
| 16 | 25.0 | 52.0 | 17.0 | 14.0 | 16.0 |
| 24 | 23.0 | 62.0 | 15.0 | 15.0 | 24.0 |
| 36 | 33.0 | 92.0 | 25.0 | 24.0 | 36.0 |

桥面高度 `AB_H=2.47 µm`。

`pick_size(slot)` 按槽宽 `slot = w + 2g` 选型。所需净跨
`need = slot + 2·MIN_SG`，取第一个 `s >= need` 的 key，`MIN_SG=2.0`。
`size_of(key, w, g)` 再按两条规则收紧：

1. `s_max = b − 2c − 2·MIN_EDGE`，`MIN_EDGE=4.0`。
2. `sg = s/2 − slot/2`，小于 2.0 就报错。

当前 10 单元：

| 宿主 | 槽宽 | key | 实际 s |
|:--|--:|:--|--:|
| 总线 | 20 | 24 | 24 |
| 支节 | 26 | 36 | 34 |
| 谐振器臂 | 20 | 24 | 24 |

## 2. 总线

总线有 3 段：`feed_L [-19200, -15000]`、`feed_M [-15000, 15000]`、
`feed_R [15000, 19200]`。排座在
[`netlist.py:1054`](../../src/exporters/netlist.py#L1054)。

1. 整段按固定 200 µm 网格排点，用
   [`spread`](../../src/toolbox_metal/bridges.py#L64)：`n = ceil(L/200)`；
   剩余不足 `2·MIN_END=30` 时 `n` 减一；两端平分剩余量。
2. 用 [`_cut_intervals`](../../src/exporters/netlist.py#L500) 减去所有禁区的
   `x_range_expanded`，得到自由区间。
3. 每个自由区间保留落在区间内、且不在禁区里的网格点。不重新均分。
4. 每个自由区间写一颗种子：`n` 为点数，`seed.s0_um` 为第一个点。

不重新均分是为了和旧交付逐座一致。重新均分会把 `feed_M` 多出 2 座。

当前结果：13 颗种子，177 座。`feed_L` 21、`feed_M` 135、`feed_R` 21。
其中 `feed_M` 被 10 个禁区切成 11 段，所以种子最多。

## 3. 支节

4 根支节各有一段水平走线，排座在
[`netlist.py:1073`](../../src/exporters/netlist.py#L1073)。

令 `d=100`、`R=50`、`L_stub=11280`，水平段长度：

```text
s_ctr = L_stub − (d − min(R,d)) − 0.5π·min(R,d)
x0 = xj + side·min(R,d)
x1 = xj + side·(min(R,d) + s_ctr)
```

左侧支节的 `x1 < x0`，所以区间先排序，再交给
[`_seed_from_spread`](../../src/exporters/netlist.py#L517)。支节不做禁区剔除，
`end_clear=0`，每根 56 座，4 根共 224 座、4 颗种子。

## 4. 谐振器臂

谐振器臂的桥沿**长直段**排，180° 弯头不排。入口是
[`resonator_bridges`](../../src/toolbox_metal/bridges.py#L162)，调用在
[`netlist.py:1085`](../../src/exporters/netlist.py#L1085)。

1. 从 trace 外环找水平边：`|y1−y0| < 0.05` 且 `|x1−x0| >= 150`。
2. 配成上/下沿：两条边 `|Δy| ≈ w`、x 范围相差小于 0.5。取中心线 `y`。
3. 两端各留 `end_clear=35`。`hi−lo < 60` 的段不布桥。
4. 偶数排用 `spread`，固定 200。
5. 奇数排取上一排相邻两座的**中点**，再按 200 向右补到段末。数量允许比上一排少 1。
6. 最后用 `_blocked` 剔除落进禁区的座。禁区矩形在 x 和 y 两个方向都加
   `margin=60`。

当前每腔 4/3/4/6，共 17 座；10 腔 170 座、40 颗种子。

`end_clear=35` 是最小值，实际首座间隙由 `spread` 均分剩余量决定。偶数排通常约
94–123 µm，奇数排约 194–223 µm。这正是腔长缩短时最左一座桥离弯头还有多少余量
的来源。

## 5. 耦合禁区

禁区由谐振器贡献声明，见
[`contribution.py:321`](../../src/exporters/contribution.py#L321)：

```text
x0 = ox − cl/2
x1 = ox + cl/2
y0 = kyc − w/2 − bg
y1 = bw/2 + bg
x_range_expanded = [x0 − 60, x1 + 60]
```

当前 10 个禁区，y 范围都是 `[-22.5, 10.0]`。u0 的 x 范围是
`[-11564.678, -11364.678]`，展开后 `[-11624.678, -11304.678]`。

改 `cl` 时 `build_array` 会让 `pos_x` 左移，窗口右沿 `pos_x + cl/2` 保持不变，
窗口向左长。单值公式仍是 `ox ± cl/2`；跨取值取并集时要以右沿为锚点，不能按
中心 `±hi/2` 展开。

总线只用 `x_range_expanded`。谐振器臂用完整矩形，x/y 都加 60。因为禁区 y 范围
只到 70（含 margin），而臂排在 y ≤ −115，所以臂座实际上不会被耦合禁区剔除；
`_blocked` 主要保护总线与耦合段本身。

## 6. 种子格式与构建

一颗种子对应 `DuplicateAlongLine` 的一次等距复制：

```json
{
  "segment": "feed_M",
  "group": "feed_M",
  "interval": [-15000.0, -11624.678],
  "end_clear_um": 0.0,
  "pitch": 200.0,
  "n": 17,
  "seed": {"s0_um": -14900.0, "y_um": 0.0},
  "size_key": "24",
  "orientation": "x"
}
```

谐振器种子多两个字段：`unit` 和 `interleave`。总线种子另有
`grid: "segment_fixed_pitch"`。

渲染端在 [`netlist_bridge_items`](../../src/out/build_hfss.py#L2814) 把每颗种子
展开成 `n` 个逐座条目，再由
[`build_bridges`](../../src/out/build_hfss.py#L2154) 建顶板和桥墩。构建后自检
实际片数等于本次种子的 `n` 之和。

## 7. 当前数字

以 `out/u10_netlist.json` 为准，重新生成命令：

```bat
cd /d D:\quibte_aotu\qiskit-metal-main
set PYTHONPATH=projects;.
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10
```

| 项 | 数值 |
|:--|--:|
| 桥种子 / 桥座 | 57 / 571 |
| 总线种子 / 座 | 13 / 177 |
| 支节种子 / 座 | 4 / 224 |
| 臂种子 / 座 | 40 / 170 |
| 耦合禁区 | 10 |
| 桥尺寸 key | 总线 24、支节 36、臂 24 |
| 对象数（无桥 / 有桥） | 58 / 1771 |

## 8. 验证

**桥与禁区**：`.claude/skills/verify-bridge-keepout/check_keepout.py` 穷举
`UNITS=1..12`、默认 200 µm，以及 10 单元逐腔 200–290 µm。证明两件事：

1. 每座桥的中心不在任何 `x_range_expanded` 矩形里。
2. 每条总线的种子区间等于“跨度减禁区”，并按 pitch 尽量排满。

运行：

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1
.venv\Scripts\python.exe projects\Qaotu\.claude\skills\verify-bridge-keepout\check_keepout.py
```

其他门禁：

| 测试 | 断言 |
|:--|:--|
| `test_bridge_groups` | 每段种子等距、间距 200 |
| `test_step2_gaps` | 57 颗种子展开 571 座；逐段座数 |
| `test_u10_replica` | 571 座，桥座与旧路径逐坐标一致 |
| `test_arm_variables` | 改臂长不改桥数；改耦合长度必须重导 |
| `test_export_no_modeling` | 网表只有种子，没有建模命令 |

## 9. 已知限制

这些限制是 [13](13-bridge-range-plan.md) 的起点：

- 总线用整段全局网格，不按自由区间重新贴边。禁区两侧可能空出接近半个 pitch。
- 没有显式的 T 结/弧长禁区。当前网格相位刚好让桥座离 T 结约 100 µm，换排布就不保证。
- 60 µm 是**座位中心**余量，桥板外沿到耦合窗口约 48.5 µm（size 24）。
- 桥座随 `L_c` 跳。200 µm 是 177 座；240 µm 是 175 座。把 200 µm 排出的桥直接
  用到 240，桥会留在旧位置，桥板进入 240 的禁区；区间计划实测 20 座越界。
- 臂座随 `cl/2` 平移。改耦合长度必须重导；改臂长座数通常不变，但位置会动。
- 没有区间计划，也没有原生 AEDT 变量扫参。`sheets` 和 `merged_etches` 仍是绝对坐标。
- 布局缓存见 [14](14-bridge-cache.md)。缓存只复用同一组输入的结果，不改变上面这些限制。
