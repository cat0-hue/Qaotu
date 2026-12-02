---
name: verify-bridge-keepout
description: 穷举验证 Qaotu 网表里的每一座桥都不落在耦合段禁区（coupling keepout）内，并验证每条总线区间等于“跨度减禁区”且按 pitch 填满。改 bridges.py、netlist.py 的种子/禁区逻辑、spec 的 UNITS/PITCH/COUPLING_LENGTHS，或任何会移动桥的导出后使用。
---

# 验证桥与耦合禁区（bridge keepout）

## 被证明的性质

**没有任何一座桥落在耦合段禁区里；每条总线的可布桥区间等于“总线跨度减去禁区”，
并且区间内按 pitch 尽量排满。**

危害：桥压到耦合段会改变比特与 PF 的耦合，芯片静默失谐；漏掉一段区间则会少放桥，
地平面在该处不连通。两者都不会让导出失败，所以只能靠检查产物发现。

## 工具选择与理由

Python 没有能验证浮点几何的证明器。这里不建手写模型，而是**在明确限定的离散范围内
穷举**，直接跑真实管线 `build_array -> export_netlist`：

- 每个场景从公开网表 `bridges.seeds`、`bridges.keepouts`、`segments` 读数据；
- 用独立的区间采样基准（不是照抄 `_cut_intervals` 的实现）判断
  “禁区外的点是否都被种子区间覆盖”；
- 检查每个种子：中心落在区间内、相邻中心间距等于 pitch、两端剩余小于 pitch、
  禁区矩形内没有桥中心、`n=0` 只在区间短于 pitch 时允许。

只导入公开的 `spec`、`build_array`、`export_netlist`，符合仓库
“测试不 import 私有实现函数”的约定。

## 验证范围

- `UNITS = 1..12`，耦合长度取默认 200 µm。`N=12` 因 `L_bus=30000 µm` 放不下阵列
  而 `SKIP`——这是设计前提，不是性质失败。
- `N=10`，逐单元耦合长度 200..290 µm（调谐范围）。
- 只验证 `exact` 布桥模式（默认）。
- 假设 `x_range_expanded` 是禁区的权威排除范围；耦合禁区只约束穿过总线中心线
  （y=0）的桥。产品总线切段只看 `x_range_expanded`，不按禁区 y 过滤；检查也
  只把穿过 y=0 的禁区算作 cut。当前所有禁区都穿过 y=0，所以等价。
- 覆盖的是网表**输出**，不覆盖 AEDT 里桥的实际几何，也不覆盖所有实数参数。

## 覆盖记录

| 文件 | 函数 / 段落 | 行号 |
|:--|:--|--:|
| `src/exporters/netlist.py` | `_cut_intervals`（区间减禁区） | 508 |
| `src/exporters/netlist.py` | `_seed_from_spread`（区间内布点） | 525 |
| `src/exporters/contribution.py` | `feed_L/feed_M/feed_R` 段定义 | 190–198 |
| `src/exporters/contribution.py` | 禁区构造 | 351–364 |
| `src/exporters/netlist.py` | 禁区聚合 | 1787 |
| `src/exporters/netlist.py` | `_resolve_bridges`（种子 + 禁区剔除） | 1143（总线 1171–1194，谐振器 1214–1219） |
| `src/exporters/netlist.py` | `export_netlist` 的 bridges 接线 | 1726、1787–1808、1861 |

同步提交：`453d6e5`（2026-11-27，技能与检查脚本新增时）。当前 main 到
`5461fca`，上面的行号按 5461fca 复核；没有未提交的网表改名/退役改动。

## 运行

```bat
cd /d D:\quibte_aotu\qiskit-metal-main
set PYTHONPATH=projects;.
set PYTHONUTF8=1
.venv\Scripts\python.exe projects\Qaotu\.claude\skills\verify-bridge-keepout\check_keepout.py
```

默认约 145 秒。快速模式：`--max-units 3` 约 34 秒；它仍有 4 个场景
（N=1..3 加 tuned N=10），不是只跑 3 个。

期望：每个场景一行 `PASS`，`N=12` 一行 `SKIP`，最后
`SUMMARY: 13 scenarios, 0 failing, 1 skipped, 0 unexpected skips` 和
`BRIDGE-KEEPOUT OK`，退出 0。
默认 10 单元当前是 571 座桥（57 个种子、10 个禁区），但检查不写死这个数字。

检查默认 `use_cache=False`，直接验证当前布桥代码；除 `N=12` 外的任何 `SKIP`
都算失败，避免 N=10 回归被静默跳过。

## 怎么读结果

- `FAIL` 行用代码的语言给出反例，例如
  `feed_M: interval [...] overlaps keepout unit 3 expanded [...]` 或
  `bus tiling wrong at x=...; seed intervals ... do not equal ...`。
  这是真实缺陷：不要放宽检查、也不要改模型让它变绿。
- `SKIP N=12` 是 `L_bus` 容量的前提不满足，不是缺陷。
- 如果报错是字段缺失或 `KeyError`，先判断是不是“检查过期”：
  `bridges.seeds`、`interval`、`x_range_expanded`、`segments[].role == "bus"`
  这些公开字段变了，就更新本检查；不要改产品代码。

## 负向对照（证明检查会红）

临时改 `projects/Qaotu/src/exporters/netlist.py` 的 `_cut_intervals`，任选一种：

1. 不切禁区：把 `if b <= u or a >= v:`（当前 514 行）改成 `if True:`；
2. 丢掉禁区右侧：把 `if b < v:`（当前 519 行）改成 `if False:`。

跑 `--max-units 3` 应看到 `FAIL`：第一种报 interval overlap / bridge center，
第二种报 `bus tiling wrong`；退出 1。然后
`git checkout -- projects/Qaotu/src/exporters/netlist.py` 还原，再跑一次应恢复
`BRIDGE-KEEPOUT OK`。两种破坏均已在 2026-11-27 实测。

## 不覆盖

- AEDT 里桥的实际几何、桥与总线/地平面的布尔关系；
- `template` 布桥模式（u0 模板 + `DuplicateAlongLine`）；
- `L_bus` 不足时自动放大的行为；
- 上述耦合长度之外的连续参数空间。

维护：改动后如果本检查没有重跑，用
`/pstack:maintain-formal-verification-skill` 把它拉回与代码同步。
