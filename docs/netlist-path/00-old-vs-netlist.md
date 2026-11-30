# 00 · 旧路径 vs 网表路径

> 记录于 2026-11-25。本文只比较“交给渲染端的东西”，不比较芯片本身：
> 两条路径的目标设计相同，差别在**契约**。

## 一句话

**旧路径把“结论”烤熟交给 AEDT；网表路径把“做法”写清楚，让 AEDT 按步骤执行。**

- 旧：最终多边形、合并好的实体、绝对倒角坐标。
- 新：实例 + 段参数 + 拼接/倒角/布桥/端口**声明**。

## 怎么一眼区分

| 特征 | 旧路径 JSON | 网表 JSON |
|:--|:--|:--|
| 顶层键 | `meta` / `chips` / `objects` / `etches` / `ports` | `format=qaotu-netlist` + `instances` / `segments` / `splice` / `bridges` |
| 倒角 | `chips[].fillet_targets` 绝对坐标 | `splice.fillet.classes` 特征类 + 数量 |
| 几何 | `objects[].rings` 烤熟折线 | `instances[].segments` / `local_contours` + 参数 |
| 桥 | 逐座世界坐标 | `bridges.seeds[].seed + n + pitch + interval` |
| 渲染入口 | `build_hfss.py --json` | `build_hfss.py --netlist` |

`is_netlist()` 的判断就是 `format == "qaotu-netlist"`，或同时有
`splice` + `instances`（[build_hfss.py:166](../../src/out/build_hfss.py#L166)）。

## 逐项对比

| 维度 | 旧路径 | 网表新路径 | 为什么要换 |
|:--|:--|:--|:--|
| 交给渲染端的东西 | 最终多边形、合并好的实体、绝对坐标 | 实例 + 段参数 + 拼接/倒角/布桥/端口声明 | 前者是某次实现的结果快照，后者是可复核的意图 |
| 几何来源 | 导出端用 Shapely 算完 `rings`，渲染端照着画 | 渲染端用中心线 + 线宽/缝宽 + 圆弧参数现场构造（`construct_sheets`） | 几何和源层参数不再经过两次转换 |
| PF 总线/支节 | `unary_union` 预合并成 `bus_pf`（[exporters/export_ir.py:242](../../src/exporters/export_ir.py#L242)） | 保留 `feed_L/M/R` 与 `stub1..4` 独立段，`butt_join=bus_edge`（[netlist.py:262-287](../../src/exporters/netlist.py#L262-L287)） | 渲染端按 `merge_groups` 成对 unite，能控顺序、能查错 |
| 倒角 | 导出端算 66 个绝对 `fillet_targets`（[exporters/export_ir.py:595](../../src/exporters/export_ir.py#L595)），PF A/B 还在 Shapely 里预倒 | 6 个倒角特征类 + 每类个数，半径 1.5 µm；坐标由渲染端 unite 后按参数算（[netlist.py:379-395](../../src/exporters/netlist.py#L379-L395)、[build_hfss.py:2731](../../src/out/build_hfss.py#L2731)） | 几何一改，绝对点就漂；特征类只随参数变 |
| 倒角总数 | 66（5N+4n） | 82 = 66 + 8 PF A/B + 8 支节金属尖端 | A/B 与尖端不再靠导出端预倒，改在 AEDT 里沿边倒 |
| 伪边/卫生 | 导出端 `simplify(0.10)` / `buffer(0)` 改轮廓（[exporters/export_ir.py:453-505](../../src/exporters/export_ir.py#L453-L505)） | 布尔前伪边塌缩，锚点保护，失败中止（[build_hfss.py:323](../../src/out/build_hfss.py#L323)） | 不再静默改几何交差；直边切点不漂 |
| 空气桥 | 烤 571 个世界坐标 `(xc, yc)` | 57 颗种子 + 区间 + 座数 + 节距，渲染端 `DuplicateAlongLine`（[netlist.py:498](../../src/exporters/netlist.py#L498)） | 桥位规则可读、可核对；不是一堆点 |
| 端口 | 烤熟四角 + 积分线 | 公式 `x_end/width/gap/orientation`（[netlist.py:604](../../src/exporters/netlist.py#L604)） | 改 PF 尺寸后端口自动跟着走 |
| 渲染端依赖 | 只认 `objects/chips`（[build_hfss.py:1842](../../src/out/build_hfss.py#L1842)） | 只需要一份网表 + `build_hfss.py`，不装 QM | 建模机交付更干净 |
| 测试能验什么 | 多数只能验最终坐标/对象数 | 能验合同、合并顺序、特征类、种子座数、端口公式；不连 AEDT 也能 dry-run | 错误在导出/计划阶段就能暴露 |

## 例子：PF T 结

**旧路径**

1. 导出端把总线 + 4 根支节 `unary_union` 成一块 `bus_pf`。
2. 用 Shapely 把 A/B 角预倒 1.5 µm。
3. 把剩下 66 个角的绝对坐标写进 `fillet_targets`。
4. 渲染端照单建面、按点倒角。

**网表路径**

1. 网表保留 `feed_L/M/R` + `stub1..4` 七段，`butt_join=bus_edge`。
2. `splice.merge_groups` 声明 `stub → bus → ground` 两两 unite。
3. `pf_metal_AB` 声明“每根支节 2 个角、半径 1.5 µm、unite 之后倒”。
4. 渲染端自建七段、减负片、按顺序并，再从 `xj / w / w_stub`
   算出 8 个 A/B 点倒角。

结果：无桥 58 个对象、有桥 1771 个、571 座桥、82/82 倒角。
**变的是契约，不是芯片。**

## 哪些没变

- `spec.py` 仍是唯一参数源；器件层、装配层、调腔、间距规则都没变。
- 最终物理设计、对象数、桥数、地平面范围、端口 50 Ω、Eigenmode Setup1 都没变。
- 渲染端底层原语没变：`add_polyline_segments`、`subtract`、`unite`、
  `fillet_after_unite`、`add_ports`、`build_bridges`。

## 代价

- 渲染端变复杂：`build_hfss.py` 承担构造、卫生、合并顺序、特征倒角，
  约 3.5k 行；旧 `build()` 相对“傻”。
- 网表 schema 成了两端共同契约，改字段会同时影响导出、渲染和测试；
  所以有 16 条导出合同 + 8 条渲染合同。
- 新路径目前只验证到“建模型”，**还没跑 Eigenmode solve**；
  旧路径在退役前仍是唯一有完整回退链的路径。

## 相关

- 退役旧路径的分阶段计划：[09-retire-old-path.md](09-retire-old-path.md)
- 导出字段来源：[02-export.md](02-export.md)
- 渲染步骤：[04-render-plan.md](04-render-plan.md) ·
  [05-render.md](05-render.md)
