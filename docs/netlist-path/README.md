# Qaotu 新路径：网表驱动的芯片建模全流程

> 本文件夹只整理**新路径**（步骤 1 + 步骤 2）：用一份自包含网表把
> 「已摆好的设计」和「AEDT 里的模型」隔开。旧路径（烤熟
> `objects` / `chips` / 绝对 `fillet_targets` 的 JSON）不在本文范围，
> 见 [ARCHITECTURE.md](../../src/ARCHITECTURE.md)。

## 一句话

**导出端只序列化，不建模；渲染端只按声明构造，不读烤熟结果。**

```text
spec.py ─► designs/assemble.py ─► export_netlist() ─► 网表 JSON ─► render_netlist() ─► AEDT
                 │              │                  │              │
            摆器件/调腔      段+拼接声明       自包含单文件      相对坐标系构造
```

## 五步流程

| 步 | 做什么 | 入口 | 产物 / 验收 | 文档 |
|:--|:--|:--|:--|:--|
| 1 | 装配：按 `spec.py` 摆好 10 个单元 | [`assemble.build_u10`](../../src/designs/assemble.py#L460) | 内存里的 `DesignFlipChip` | [01-assemble.md](01-assemble.md) |
| 2 | 导出：把设计压成干净网表 | [`exporters/netlist.export_netlist`](../../src/exporters/netlist.py#L686) | `out/u10_netlist.json` | [02-export.md](02-export.md) |
| 3 | 合同：导出即自检，渲染再自检 | [`check_netlist_contract`](../../src/exporters/netlist.py#L780)、[`check_netlist`](../../src/out/build_hfss.py#L295) | 空列表 = 通过 | [03-contract.md](03-contract.md) |
| 4 | 计划/构造：不连 AEDT 算出要建什么 | [`plan_netlist`](../../src/out/build_hfss.py#L488)、[`construct_sheets`](../../src/out/build_hfss.py#L2672) | 100 张片、25 步 unite、82 个倒角目标（原始 140 片） | [04-render-plan.md](04-render-plan.md) |
| 5 | 渲染：按计划在 AEDT 里建、并、倒、赋边界、建桥、求解设置 | [`render_netlist`](../../src/out/build_hfss.py#L2942) | 58 / 1771 个对象 | [05-render.md](05-render.md) |

## 当前实测数字（`out/u10_netlist.json`）

| 项 | 数值 |
|:--|--:|
| 实例 | 41（PF 1 + 谐振器 10 + Cbit 10 + Flip 单元 10 + Moat 10） |
| 构造段 | 58（bus 3 + 合成 bus 1 + stub 4 + 谐振器 50） |
| 连接 | 20（每单元：`res.end→cbit.feed`、`res.coupling→pf.bus`） |
| 桥种子 / 桥座 | 57 / **571** |
| 构造片 | 100（金属 65 + 合并负片 20 + 段式负片 15；原始口径 140） |
| unite 步 | 25（PF 5 + 谐振器短接端 10 + Cbit 焊盘 10，见下注） |
| 倒角目标 | **82** = 5N + 8n（N=10, n=4；含 PF A/B 8 个与支节金属尖端 8 个） |
| 端口 | 2（`Port_pf_p1` / `Port_pf_p2`，50 Ω） |
| 地平面 | C `[-30401.4602, -595, 30401.4602, 313]`；Q `[-14800, -595, 14800, 313]` |

> `unite_steps()` 实测 25 步，构成如下：
> `pf_metal` 4 支节 → 总线、总线 → 地（5 步），`res_short_ground` 10 步，
> `cbit_pad_ground` 10 步，合计 25；Q 层 `unite_with=None` 不出步骤。

单腔样片 `sample_netlist.json`：5 实例、15 片（原始 19）、17 个倒角目标（2 支节）、
158 座桥。换组件样片 `swapped_netlist.json`：41 实例、96 片（原始 136）、
62 个倒角目标、459 座桥。

## 五条铁律

1. **网表里没有建模命令**：出现 `pyaedt` / `oEditor` / `hfss.modeler`
   即合同失败。网表可以单独拷到建模机。
2. **网表里没有绝对倒角坐标**：倒角以「特征类 + 半径 + 每类个数」声明；
   坐标由渲染端在 unite 之后按参数算。
3. **不预合并、不预倒角**：导出端不做 `unary_union`、不用 Shapely 倒 A/B、
   不用 `simplify` / `buffer` 当间隙卫生。总线和支节必须仍是可拼接的段。
4. **顺序固定**：构造 → 卫生 → 减负片 → 两两 unite → 沿边倒角 → PEC →
   端口 → 桥 → 衬底/空气盒 → 负片网格 → 求解设置。倒角必须在 unite 之后。
5. **失败中止，不静默改几何**：卫生塌缩、合同、联机关键步骤失败都报错，
   不靠“看起来差不多”继续。

## 快速开始（离线，不连 AEDT）

在仓库根目录（本快照为 `projects/Qaotu/`）：

```bat
set PYTHONPATH=..;../..

:: 1) 检查器：读现有网表，跑合同 + 计划 + 构造摘要
..\..\.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py

:: 2) 从 spec 现场装配并导出（内存，不写盘）
..\..\.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py --export u10

:: 3) 看完整渲染计划
..\..\.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py --plan
```

`inspect_netlist.py` 调用的是产品代码本身（`export_ir`、`build_hfss`），
不是复制品；它只打印，不修改 `out/`。

> 本快照的 `.venv` 在上一层 `qiskit-metal-main\`，所以命令用
> `..\..\.venv\Scripts\python.exe`。完整仓库里把 `.venv` 放回仓库根后，
> 换成 `.venv\Scripts\python.exe` 即可。

## 目录

| 文件 | 内容 |
|:--|:--|
| [00-old-vs-netlist.md](00-old-vs-netlist.md) | 旧 JSON 路径与网表路径的逐项对比 |
| [01-assemble.md](01-assemble.md) | 装配层：输入、不变量、三个构建入口 |
| [02-export.md](02-export.md) | 导出层：网表每个字段是怎么来的 |
| [03-contract.md](03-contract.md) | 合同：允许什么、禁止什么、谁检查 |
| [04-render-plan.md](04-render-plan.md) | 计划/构造：离线能算出哪些数 |
| [05-render.md](05-render.md) | 联机渲染：11 个步骤与关键实现 |
| [06-tests.md](06-tests.md) | 门禁、联机验收、预期数字、怎么加测试 |
| [07-schema.md](07-schema.md) | 网表字段速查（含真实片段） |
| [08-commands.md](08-commands.md) | 命令、环境、排错签名 |
| [09-retire-old-path.md](09-retire-old-path.md) | 退役旧路径的切割计划（已执行，2026-11-27） |
| [10-render-performance.md](10-render-performance.md) | 渲染耗时的实测账与优化计划（后续分阶段执行，结果见 11） |
| [11-refactor-report.md](11-refactor-report.md) | 网表重构全过程：起点、阶段、失败、验证与结果 |
| [12-bridge-strategy.md](12-bridge-strategy.md) | 当前布桥策略：尺寸、总线/支节/臂、禁区、种子与验证 |
| [13-bridge-range-plan.md](13-bridge-range-plan.md) | 区间桥计划：设计、规则、实施步骤与原生扫参路线 |
| [14-bridge-cache.md](14-bridge-cache.md) | 桥布局缓存：key、存储、命中行为与验证 |
| [15-contract-v2.md](15-contract-v2.md) | 合同 v2 设计：声明式器件接入与原生 AEDT 扫参 |
| [16-modeling-inventory.md](16-modeling-inventory.md) | u10 每一部分怎么建模：网表形态、渲染操作、实测点数与原生图元迁移建议 |
| [19-gate-groups.md](19-gate-groups.md) | 门禁按改动类型分组：改什么跑哪组、表示结构门禁、`--changed` 用法 |
| [inspect_netlist.py](inspect_netlist.py) | 离线检查器 |
| [manifest.tsv](manifest.tsv) | 文件清单：层、角色、行数、是否生成 |

## 状态与注意

- 步骤 1（干净网表 + 构造计划）与步骤 2（`render_netlist` 联机建模）
  已完成；**步骤 3 尚未开始**。见 [CHANGES.md](../../CHANGES.md)。
- 布桥现状见 [12-bridge-strategy.md](12-bridge-strategy.md)。布局缓存
  [14-bridge-cache.md](14-bridge-cache.md) 和区间计划
  [13-bridge-range-plan.md](13-bridge-range-plan.md) v1/v2 都已合并 main。
- 合同 v2 见 [15-contract-v2.md](15-contract-v2.md)：声明化已合并 main；
  native 离线层和实时接线 `--native-build` 已合并。G2 最小探针 PASS，
  完整 u10 内网构建与 G3 待做；G1 已过（表达式常数带 `um`）。
- 联机结果记录于 2026-11-24（AEDT 2023 R1、PyAEDT 0.26.3）：
  无桥 58 个对象、有桥 1771 个对象、571 座桥板、74/74 倒角、
  Eigenmode Setup1、50 Ω RLC 端口；**未跑求解**。
- 器件层现在在仓库内的 `src/qlibrary/`，`designs/assemble.py` 和
  `exporters/netlist.py` 直接 import 本地 `Qaotu.src.qlibrary`，
  不再依赖安装包里的 `qiskit_metal.qlibrary.level5`。
- `out/*.json` 是生成交付物，**不要手改**。改 `spec.py` 或 `qlibrary/` 后
  重新导出，并更新 `VARIABLES.md` 里的哈希。
