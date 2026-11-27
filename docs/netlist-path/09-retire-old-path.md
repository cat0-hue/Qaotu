# 09 · 退役旧路径：切割计划

> 状态：**已执行（2026-11-27）**。旧导出/渲染入口已停用，旧交付 JSON 归档到
> `archive/old-path/`。前置条件 2（Eigenmode solve）由项目负责人明确接受跳过，
> 回退靠 git 历史。
> 目标：让网表路径成为唯一入口，完全停止生成/消费烤熟的
> `objects` / `chips` / 绝对 `fillet_targets` JSON。
> 下面的行号是执行前的快照记录，保留作审计；当前入口以代码为准。

## 0. 先决条件（三条都满足再删）

1. **PF 支节共边修正已本地化**
   修正现在在 `src/qlibrary/purcell_filter.py`
   （`stub_points(..., y_start=hw)`），`designs/assemble.py` 直接 import
   本地 `qlibrary`；`test_source_butt_join` 已通过。上游安装包里的
   `qiskit_metal.qlibrary.level5` 不再参与本项目装配。

2. **新路径至少完成一次 Eigenmode solve**
   现有联机结果只到“建出 58 / 1771 个对象、74/74 倒角、Setup1”，
   **没有 analyze**。旧路径在删除前是唯一可回退的建模路径。
   先解一次 10 模，与旧基线比较 f / Qc，再进入删除。

3. **冻结基准**
   记录 `out/u10_netlist.json` 的 sha256、实例/段/桥/倒角/对象数；
   把旧 `out/u10_nb*.json` 与 `tests/fixtures/u10_nb_bridges.ref.json`
   移入 `archive/`。它们是唯一的旧几何参照，不要直接删。

## 1. 阶段 A：切默认入口（不删代码）

目标：所有正式命令只产出/消费网表；旧实现暂时留着回退。

| 位置 | 改法 |
|:--|:--|
| `exporters/export_ir.py:146-638` | 重写 `main()`：保留现有 CLI 参数（`--lengths` / `--coupling-lengths` / `--anchor-*` / `--bridges` / `--bridge-mode`），body 改成 `build_array(...)` → `exporters/netlist.export_netlist()` → 写 `out/uN_netlist.json`；不再走 `unary_union` / arcfit / 绝对 `fillet_targets` |
| `out/build_hfss.py:3309-3405` | `--netlist` 改为必填/默认；`--json` 直接报错；`_main_netlist` 提升为唯一主路径 |
| `spec.py:115` | `OUT_JSON` 改为 `OUT_NETLIST = f"out/u{UNITS}_netlist.json"`；桥开关语义跟随网表 |
| `cli/run.py:96-125` | `cmd_export` 调用网表导出；`cmd_build` 传 `--netlist` |
| `cli/sweep.py:130-175` | `_export` 改网表导出；批处理 `--json` → `--netlist`；`BUILD_FLAGS` 去掉 `--arc --fillet-after-unite --fillet-um` |
| `out/panel.py:343-399` | `export_cmd` / `build_cmd` 改 `--netlist`；`DEFAULT_BUILD` 去掉 `arc/fillet_after/fillet_um`，保留 `--no-fillet` 作为关闭开关；迁移面板状态里的旧 `json` 路径 |
| 测试 `OFFICIAL_FLAGS` | 同步去掉旧旗标；否则面板、联机测试、文档三处命令不一致 |

阶段 A 结束状态：旧代码还在，但没有入口。这是最安全的回退点。

## 2. 阶段 B：删导出端旧实现

| 删除/调整 | 位置 | 说明 |
|:--|:--|:--|
| 旧 `main()` 主体 | `exporters/export_ir.py:146-638` | 约 490 行：`unary_union`、PF 预倒角、arcfit、`etches`、`fillet_targets`、旧写盘 |
| `from .lib import export_geometry as EG` | `exporters/export_ir.py:22` | 删除后模块可整体移除 |
| `exporters/export_geometry.py` | 498 行 | 仅旧 `main()` 使用（grep 已确认） |
| `toolbox_metal/arcfit.py` | 306 行 | 仅旧导出拟合弧段 |
| `validate_contract` / `REQUIRED_*` | `exporters/export_ir.py:40-84` | 新路径用 `check_netlist_contract`；确认测试不再引用后删 |
| `out/u10_nb*.json` 生成 | `out/` | 停止生成；移入 `archive/` 或 gitignore |
| `toolbox_metal/hygiene.py` | 89 行 | **不在导出调用链**；只有 `tests/arch_hooks.py` 用它。移到 `tests/support/` 或并入 `arch_hooks` |

**保留**：

- `export_ir.export_netlist()` 公共 hook（`exporters/export_ir.py:89-96`）与三个包装
  `export_sample/u10/swapped_netlist`。
- `minimum_clearance_um()`（`exporters/export_ir.py:140`）与 `toolbox_metal/clearance.py`：
  新路径测试仍在用，不是旧导出专用。
- `toolbox_metal/bridges.py`：新旧共用，继续保留。

## 3. 阶段 C：删渲染端旧实现

| 删除/调整 | 位置 | 说明 |
|:--|:--|:--|
| 旧 JSON 自动选择 | `out/build_hfss.py:54-68` | `_default_json()` / `DEFAULT_JSON` |
| 旧 `load()` / `check()` 分支 | `out/build_hfss.py:175-242` | 保留网表分支 |
| 旧 `plan()` | `out/build_hfss.py:243-294` | 新路径用 `plan_netlist` / `render_plan` |
| 旧 `build()` | `out/build_hfss.py:1842-约2250` | 按 `data["objects"]` / `data["chips"]` 建模型的整段 |
| 旧 CLI 旗标与分派 | `out/build_hfss.py:3309-3405` | `--json`、`--arc`、`--fillet-after-unite`、`--fillet-um`；`_main_netlist` 改名 `main` |
| 旧快照 fixture | `tests/fixtures/build_hfss_bd3ec9b3.py` | 若 `test_step2_gaps` 仍用它做“改坏实现”自检则保留；否则删 |

**共享原语不可删**（新路径在用）：

`add_sheet`、`add_polyline_segments`、`segments_to_ring`、`add_ground`、
`add_ports`、`build_bridges`、`fillet_after_unite`、`_vertex_table` /
`pick_fillet_vertex`、`connect` / `finish_session`、`check_api`、
`etch_nonmodel_and_mesh`、`_render_boxes`、`_netlist_eigen_setup`。

`check_model.py` 与路径无关，保留。

## 4. 阶段 D：工具、测试、文档

| 类别 | 要做的事 |
|:--|:--|
| `analyses/bridge_stats.py` | 现读 `out/u10_nb.json`；改读网表 `bridges.seeds`，或移为历史脚本 |
| `analyses/variables_figure.py` | 现读 `objects`；改读网表 `instances/segments` |
| `tests/test_fillet_live.py` | 旧路径联机测试，删或归档 |
| `tests/test_fillet_targets.py` | 基于旧交付 JSON 的 66 目标测试；改写为网表 74 特征类，或归档 |
| `tests/test_regressions.py` | 拆开旧 JSON 用例（`test_etch_no_sliver`、`test_export_rings_valid`、`test_pf_bus_merged_and_corners`、`test_ports_are_50ohm`）与组件/装配回归 |
| `tests/test_geometry.py` | 只有 `test_export_counts_if_present` 吃旧 JSON，删该用例即可 |
| `tests/geom_equiv.py` + `test_u10_replica.py` | 与旧 JSON 的等价对照改为“对冻结基准的历史回归”；基准移 `tests/fixtures/archive/`，并给网表钉 sha256。不要把唯一 oracle 一起删 |
| `tests/fixtures/u10_nb_bridges.ref.json` | 行尾统一 LF，或改用归一化后 md5；当前 Windows CRLF 会让 12 条用例红 |
| 文档 | `ARCHITECTURE.md` 旧渲染章节、`CLAUDE.md` 旧旗标/命令、`README.md`、`VARIABLES.md`、`notes/DOCS.md`、`notes/BRIDGE_SPACING.md`、`CHANGES.md` 全部改网表口径 |
| 面板/扫参测试 | `test_panel_command_builder`、`test_sweep_helpers` 按新命令重写，否则仍断言 `--json` |

## 5. 阶段 E：验收门

按顺序跑，全绿再删最后一行旧代码：

```bat
:: 离线
test_netlist_contract        (6)
test_export_no_modeling      (4)
test_render_plan             (4)
test_patches_replaced        (9)
test_source_butt_join        (2，需 src 已合入 PF 修正)
test_sample_one_cavity
test_swap_components
test_step2_gaps
test_u10_replica             (21，需 LF 基准)

:: 联机
set QAOTU_RUN_AEDT=1
test_render_netlist_live.py
:: 无桥 / 有桥各一遍：74/74 倒角、58/1771 对象、571 桥、Setup1
:: 再真正 analyze，导出 10 个模频，与旧基线比
check_model.py
```

最后：

- 给 `u10_netlist.json` 钉哈希，写进 `VARIABLES.md`；
- 旧 JSON 移入 `archive/`，README 注明“只作历史参照，不再生成”；
- 在 CHANGES 里写一步“旧路径退役”，列出删除的模块与新的唯一入口。

## 6. 已知风险

| 风险 | 处理 |
|:--|:--|
| 新路径尚未 solve | 先完成前置条件 2；否则保留旧路径作为回退 |
| 删除 fixture 导致失去几何 oracle | 先归档，再改测试；网表也钉哈希 |
| 只改一处旗标 | `OFFICIAL_FLAGS`、`panel.DEFAULT_BUILD`、`sweep.BUILD_FLAGS`、文档必须同时改，或让旧旗标保留一版“接受但忽略” |
| `minimum_clearance_um` 被误删 | 它依赖 `toolbox_metal/clearance.py`，新路径测试仍在用 |
| 面板状态文件残留旧 `json` 路径 | 加载时迁移/忽略，别让它覆盖新 `netlist` 路径 |
| `export_ir.export_netlist` 公开 hook 被删 | 新路径测试与外部脚本依赖，签名保持不变 |

## 7. 建议的第一步

只做**阶段 A**：切入口、双跑一版、不删任何代码。
确认 `cli/run.py`、`cli/sweep.py`、`panel.py` 三条命令都只走网表后，再进入删除阶段。

---

相关文档：[README](README.md) · [02-export](02-export.md) ·
[05-render](05-render.md) · [06-tests](06-tests.md) ·
[08-commands](08-commands.md) · [10-render-performance](10-render-performance.md)
