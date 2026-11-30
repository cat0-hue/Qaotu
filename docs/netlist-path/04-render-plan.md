# 04 · 计划与构造：不连 AEDT 也能算出要建什么

> 入口：
> [`is_netlist()`](../../src/out/build_hfss.py#L166) ·
> [`render_plan()`](../../src/out/build_hfss.py#L412) ·
> [`plan_netlist()`](../../src/out/build_hfss.py#L488) ·
> [`construct_sheets()`](../../src/out/build_hfss.py#L2672) ·
> [`unite_steps()`](../../src/out/build_hfss.py#L2874) ·
> [`feature_fillet_targets()`](../../src/out/build_hfss.py#L2731)

这一层把“网表 → 要建什么”算成普通 Python 数据，不启动 AEDT。
它是步骤 2 能安全联机的前提：所有数量、坐标、顺序先在离线对一遍。

## 0. 识别网表

```python
is_netlist(data)   # format == "qaotu-netlist" 或同时有 splice + instances
```

`load()` 遇到网表走新路径；否则要求旧 JSON 的 `meta/chips/objects`。
`check()` 对网表转调 `check_netlist()`。

## 1. `render_plan()`：七步计划

返回 `{"steps": [...], ...}`，`steps[].op` 顺序固定：

| # | op | 方法 | 要点 |
|--:|:--|:--|:--|
| 1 | `construct_segments` | `constructive` | 相对坐标系 + 中心线 + 线宽/缝宽 + 源层转弯半径，不只吃烤熟折线 |
| 2 | `hygiene` | `preboolean_collapse` | 布尔前塌缩伪边；阈值/保留边来自网表或 spec |
| 3 | `subtract_etches` | — | 负片从地面减 |
| 4 | `unite` | 成对 | `stub → bus → ground`；另含 `res_short_ground`、`cbit_pad_ground` |
| 5 | `fillet` | `feature_class` | unite 之后沿边 1.5 µm；排除 `already_radiused` |
| 6 | `ports` | `formula_after_fillet` | 由 PF 参数代公式 |
| 7 | `bridges` | `seed_and_duplicate_along_line` | 每颗种子按座数 `DuplicateAlongLine` |

计划里还带：`merge_groups`、实际 `unite.order`、`fillet.classes`、
`already_radiused_excluded`、`with_airbox`。

`plan_netlist()` 把计划再规范化一层，补 `mode`：

- `geometry_mode = "constructive"`
- `fillet.mode = "feature_classes"`
- `bridges.mode = "seed_duplicate_along_line"`
- `hygiene.mode = "preboolean_collapse"`、`when = "before_boolean"`

测试 `test_render_plan.py` 就按这些键验收，不检查具体实现。

## 2. `construct_sheets()`：140 张片

按实例分派。PF / 谐振器的段图元由导出端写进实例 `sheets`，渲染端逐张照抄；
缺 `sheets` 是合同错误，不再按 kind 重算。

| 来源 | 构造什么 | 用什么 |
|:--|:--|:--|
| 实例 `sheets`（`purcell_filter` / `meander_hanger`） | `bus_pf` + `gap_bus_pf`；每根支节 `stubN_pf` + `gap_stubN_pf`；`trace_u{i}_res` + `cut_u{i}_res` | 逐张照抄 `name/member/subtract/segments` |
| `local_contours`（`cbit` / `flip_unit` / `qubit_moat`） | 每个轮廓行 → 一张片（含孔） | `contour_rings` + `drop_needle_vertices` + `collapse_pseudo_edges` |

u10 实测：**140 张 = 65 金属 + 75 负片**。
每张片带 `inst`、`chip`、`z_um`、`frame=(ang, ox, oy)`、`subtract`，
以及 `segments`（优先）或 `rings`（局部折线含孔）。

圆弧在离线核对时按 `NETLIST_ARC_SAGITTA_UM = 0.10 µm` 离散；
联机建面用 `add_polyline_segments` 的官方 Arc 段，不先离散。

## 3. 卫生：布尔前塌缩

### 3.1 渲染端（权威）

[`build_hfss.collapse_pseudo_edges`](../../src/out/build_hfss.py#L323)：

- 短于 `threshold_um`（默认 0.1 µm）的边是伪边，删掉。
- 不得删除长度 ≥ `keep_min_edge_um`（默认 3.0 µm）的边，否则报错中止。
- **锚点保护**：若顶点另一侧邻边 ≥ keep_min（真实直边端点 / 弧与直边切点），
  这个顶点永不删除；此时改删短边另一端的弧离散点。
- 短边两端都是锚点 → 说明它是两条真实直边之间的短边，属真实几何，报错。
- 另有 [`drop_needle_vertices`](../../src/out/build_hfss.py#L2630)：
  去掉 0.1 µm 宽、夹角 < 5° 的零宽回折顶点。23° 尖角不受影响。

为什么需要锚点逻辑：旧算法按遍历方向删短边后一个端点。它会把 Cbit C/D
下角（y=−275）直边上的切点删掉，直边斜掉约 0.04 µm；联机切点偏差
0.0573 µm，超过 0.05 µm 门限。加锚点保护后偏差 ≤ 0.0156 µm。

### 3.2 导出侧辅助

[`toolbox_metal/hygiene.collapse_pseudo_edges`](../../src/toolbox_metal/hygiene.py#L71)
是更简单的 Shapely/环列表版本，供测试和 hook 使用；算法没有渲染端的
锚点保护。**联机渲染以 `build_hfss` 版本为准。**

## 4. `feature_fillet_targets()`：82 个倒角点

坐标由导出端算好写进顶层 `features`（世界坐标，6 位小数）；渲染端只按
`ground_<chip>` 分组。下表是导出端 `toolbox_metal/cpw.py` 的算法：

| class | 位置怎么算 |
|:--|:--|
| `res_shorted_end_ground` | 耦合段起点 `(x0, yc−w/2)` 与 `(x0, yc−w/2−g)` |
| `tip_23deg` | 第一转弯外沿圆弧与总线缝下沿 `y=−(bus_w/2+bus_gap)` 的交点，取靠近耦合段末端的一侧 |
| `cbit_gap_CD` | `hg=feed_width/2+gap`，`yg=−√((r_pad+gap)²−hg²)`，取 `x=±hg` 两点 |
| `stub_tip_ground` | `(xt, sy·(d±(w_stub/2+gap_stub)))` |
| `stub_tip_metal` | `(xt, sy·(d±w_stub/2))`，缝隙末端与中心导体的直角 |
| `stub_base_gap_CD` | `(xj±he, sy·(w/2+gap_bus))`，`he=w_stub/2+gap_stub` |
| `pf_metal_AB` | `(xj±w_stub/2, sy·w/2)` |

u10 合计 **82 个**，全部落在 `ground_C_chip`。渲染端只在 unite 之后、
对存活的地面对象执行倒角。已倒圆特征（25 µm 转弯、Cbit 颈部、支节 R）
不在目标里。

## 5. `unite_steps()`：25 步

把 `splice.merge_groups` 翻译成 `(blank, tool)`：

```text
pf_metal:       (bus, stub1..4) → (ground_C_chip, bus)       5 步
res_short_ground: (ground_C_chip, u{i}_res) ×10              10 步
cbit_pad_ground:  (ground_C_chip, u{i}_cbit.pad) ×10         10 步
q_layer:        unite_with=None，不出步骤
```

规则：每个成对组必须恰有一个 `ground_` 成员；有 `bus` 时先并支节，
再并总线到地。

## 6. 端口与桥

- [`netlist_ports()`](../../src/out/build_hfss.py#L2814)：
  从 PF 的 `L_bus/L_ext/w/gap_bus` 代公式，生成 quad + 积分线，
  z 取芯片 z。
- [`netlist_bridge_items()`](../../src/out/build_hfss.py#L2841)：
  每颗种子展开成 `n` 座逐座条目（`xc = s0 + k·pitch`），
  供旧 `build_bridges()` 建 1 座后 `DuplicateAlongLine`。
  u10：57 颗种子 → 571 座。

## 7. 离线自检

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu
set PYTHONPATH=..;../..
set PYTHONIOENCODING=utf-8

:: 合同 + 计划 + 构造摘要
..\..\.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py

:: 直接走产品 CLI 的 dry-run（不连 AEDT）
..\..\.venv\Scripts\python.exe src\out\build_hfss.py --netlist src\out\u10_netlist.json --dry-run --ports --bridges
```

预期输出关键行：

```text
[check] netlist ok: 41 instances
[render] 离线：100 张构造片，unite 25 步，倒角目标 {'ground_C_chip': 82}，端口 2，桥 571 座（57 颗种子）。
```

下一步：真正连 AEDT，见 [05-render.md](05-render.md)。
