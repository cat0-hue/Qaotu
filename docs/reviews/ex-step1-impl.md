# Action 步骤 1 实现审查（只读）

- 审查人：Ex。时间：2026-11-24 19:47–19:52（Asia/Shanghai）。
- 工作目录：`/workspace/qsim8-review/`。计划：`ana-arch-plan.md` 步骤 1。
- 约束：未改产品代码与计划；`PYTHONDONTWRITEBYTECODE=1`；scratch venv + `PYTHONPATH=ex-review-scratch/qm-src:/workspace/qsim8-review`；**未设置 `QSIM8_RUN_AEDT=1`，未启动 AEDT**；未向 `projects/qsim8/out/` 写入文件（旧 `u10_nb.json` / `u10_nb_bridges.json` 仍为 10:40）。
- 测试覆盖另见 `/workspace/qsim8-review/ex-step1-tests.md`。本文只判断步骤 1 **实现**能否接收。不授权、不建议现在开工步骤 2 或 3。

审查时实现文件 mtime（Asia/Shanghai）：`spec.py` 19:37；`lib/hygiene.py` 19:41；`export_ir.py` / `lib/netlist.py` / `out/build_hfss.py` 19:42；`assemble.py` 19:44；`level5/purcell_filter.py` 19:39；`tests/test_geometry.py` 19:39。`out/panel.py` 停在 10:56，不在本步窗口内。

---

## 结论

**步骤 1 实现可以接收（有条件）。** 四块硬凑补丁在新路径上是被换掉了，不是只改字段名；旧绝对坐标 JSON 主路径仍在，且仍是默认导出；否定项（无 GUI 工作、未挂臂长变量、未选定 A/B、无集总 JJ、官方空气盒路径不加辐射边界）成立。Ex 独立复跑：步骤 1 新测 25/25 PASS，旧路径 `test_geometry` 8/8、`test_bridge_groups` 4/4、`test_regressions` 15/15 全部 PASS。

条件与账本（**不构成拒收，也不得据此开工步骤 2**）：

1. 25 个新测全绿，不能单独当证明——测试源码扫描扫不到 `lib/netlist.py`。本次接收基于 Ex **直接阅读**新导出/计划实现，外加输出抽查。
2. 建模机侧目前只有 `check_netlist` / `render_plan` / `plan_netlist` 这种不连 AEDT 的校验与 dry-run 计划；`build()` 仍只吃旧 JSON 的 `objects`，还不能按干净网表在 AEDT 里真正建几何。这与步骤 1 测试范围一致，真正按网表建模型属于步骤 2 小样，现在不要做。
3. 新网表种子桥座数之和是 **461，不是 571**：`feed_L/R` 各 21 对，`feed_M` 为 137（计划 135），`stub2/stub4` 各 56，`stub1/stub3` 为 0，十腔 `4+3+4+6` 共 170。步骤 2 的 571 复刻现在就会红。不要把步骤 1 全绿理解成 10 比特已经复刻。
4. 若干计划包装（`plan_netlist` 的 `setdefault` mode、PF 实例级 `already_radiused: True`）是给步骤 2 留下的隐患，见下文。

---

## 独立复跑结果（19:47–19:48，Asia/Shanghai）

环境：`QSIM8_RUN_AEDT` 未设置；`QISKIT_METAL_HEADLESS=1`；scratch venv。日志在 `ex-review-scratch/step1-impl-runs/`。

### 步骤 1 新测（25）——全部 PASS

| 文件 | 结果 |
|------|------|
| `test_netlist_contract.py` | 6/6 OK：`test_netlist_is_single_file_with_splice_decl`，`test_netlist_has_required_fields`，`test_netlist_rejects_absolute_fillet_targets_as_contract`，`test_netlist_rejects_pre_united_solids_as_only_geometry`，`test_netlist_has_no_aedt_commands`，`test_arm_variables_not_required` |
| `test_source_butt_join.py` | 2/2 OK：`test_pf_stub_bus_butt_join_no_overlap`，`test_placement_stays_in_source` |
| `test_export_no_modeling.py` | 4/4 OK：`test_export_does_not_unary_union_bus_pf`，`test_export_does_not_shapely_fillet_ab`，`test_bridges_are_seeds_and_counts_not_only_world_xy`，`test_ports_are_formulas_not_baked_quads_only` |
| `test_render_plan.py` | 4/4 OK：`test_renderer_loads_netlist_without_fillet_targets`，`test_render_plan_follows_splice_merge_order`，`test_constructive_plan_uses_segments_not_only_baked_polylines`，`test_already_radiused_edges_excluded_from_post_fillet` |
| `test_patches_replaced.py` | 9/9 OK：`test_new_path_has_no_premerged_bus_pf`，`test_render_plan_unites_stub_bus_ground`，`test_new_path_has_no_shapely_prefillet_or_fillet_targets_contract`，`test_render_fillet_plan_uses_feature_classes`，`test_new_path_bridges_are_not_baked_world_xy`，`test_render_plan_uses_seed_and_duplicate_along_line`，`test_hygiene_is_preboolean_collapse_not_simplify_buffer`，`test_hygiene_threshold_lives_in_spec`，`test_hygiene_keeps_23deg_short_edge` |

这些用例（除纯 spec 常量与夹具塌缩外）都调用了 `arch_hooks.export_netlist()` → `export_ir.export_netlist` → **`lib.netlist.export_netlist`**，并在需要时调用 `build_hfss.plan_netlist` → `render_plan`。钩子不是返回写死通过的空壳。例外：`assert_new_export_avoids_modeling_patches` 的源码扫描**只看到** `export_ir` 薄包装，没有扫到 `lib/netlist.py`；`test_export_does_not_shapely_fillet_ab` 没有输出断言。这两条的「绿」不能单独证明补丁已换。Ex 另行读了 `lib/netlist.py` 并抽查了真实网表（见下）。

### 旧路径三套——全部 PASS

| 文件 | 结果 |
|------|------|
| `test_geometry.py` | 8/8 OK（含改写后的 `test_pf_stubs_connected`） |
| `test_bridge_groups.py` | 4/4 OK |
| `test_regressions.py` | 15/15 OK（含 `test_pf_bus_merged_and_corners`、`test_etch_no_sliver`、`test_cbit_neck_fillet_applied`、`test_ports_are_50ohm` 等） |

旧路径仍可跑，说明默认绝对坐标 JSON 流程没有被拆掉。

---

## 四块补丁：是换掉了，还是改名绕开？

判断依据：直接读 `lib/netlist.py`、`lib/hygiene.py`、`export_ir.export_netlist`（包装）、`out/build_hfss.render_plan` / `check_netlist`，并导出一份官方 10 腔网表到 scratch 做结构抽查。不采信测试源码扫描。

### 1. 预合并 `bus_pf` / `unary_union`

- **新路径：** `lib/netlist.py` 无 `unary_union` 调用（仅文档/合同文字提到并明确禁止「只交付已并好的 bus_pf」）。PF 拆成 `feed_L` / `feed_M` / `feed_R` 与 `stub1..4` 段；另有一个声明用的 `bus` 段，`parts` 指向三段 feed，不是合并后的多边形。splice.merge_groups 声明 `stub → bus → ground_C_chip` 的两两 unite。
- **源层：** `level5/purcell_filter.py` 把支节 `y_start` 设为总线导体半宽 `hw`，与总线共边、不重叠。这是共享源，旧路径几何也变成对接，但旧 `export_ir.main()` 仍会对这些多边形做 `unary_union` 并写成 `bus_pf`——旧路径保留补丁是计划允许的。
- **渲染计划：** `render_plan` 写出 `unite`，顺序来自网表 merge_groups，描述为「支节 → 总线 → 地」，不是假定金属已并好。
- **结论：新路径已替换，不是改名。** 真正在 AEDT 里执行 unite 还不在本步。

### 2. Shapely 预倒角 + 绝对 `fillet_targets` 合同

- **新路径：** 无 `fillet_vertices_at`。倒角合同是 splice 里的 5 个特征类（`res_shorted_end_ground`、`cbit_gap_CD`、`tip_23deg`、`stub_tip_ground`、`stub_base_gap_CD`），带 `radius_um=1.5` 与 `count_per`（按 `5N+4n` 加总为 66 的结构已经写在类表里，本步不核 AEDT 实倒数）。抽查网表：**顶层与 chips 都没有 `fillet_targets`**。`check_netlist` 若看到 `fillet_targets` 会报错。
- **A/B：** 明确写成 `fillet.pending = [{class: pf_metal_AB, radius_um: 1.5, status: pending}]`，**没有选定落点**，也没有用导出端 Shapely 预倒来充作完成。符合计划。
- **源层已有半径**（25 µm 转弯、Cbit 颈、支节 R）仍在源组件 / 段的 `already_radiused` 上，exclude 列表排除它们。这是允许留在源层的路径半径，不是那块被禁的导出预倒补丁。
- **旧路径：** `export_ir.main()` 仍写 `chips.C_chip.fillet_targets`，并仍调用 Shapely 倒角。允许。
- **结论：新路径已替换合同。** 注意：PF **实例**上也标了 `already_radiused: True`，而总线段本身是 `False`。若步骤 2 渲染误读实例旗标，可能把总线该倒的地切角也排除掉。建议在开工步骤 2 之前改掉实例级过宽标记，但本步不据此拒收。

### 3. 把 571 座桥烤成世界 `(xc, yc)`

- **新路径：** `bridges.mode = seed_duplicate_along_line`，结构是自由区间 + seed（`s0_um`/`y_um`）+ `n` + `pitch` + keepouts，不是 571 个世界坐标点列。谐振器种子仍借助现行 `BR.resonator_bridges` 从源轮廓布点，再压缩成 seed+n——这是用旧算法生成种子，交付合同已不是「逐座世界坐标」。
- **渲染计划：** `method: seed_and_duplicate_along_line`，`DuplicateAlongLine: True`，按种子条数记录，不按绝对点逐座建。
- **数字还对不上 571**（见结论第 3 条）。本步不要求复刻数字。
- **结论：合同已替换。** 座数算法的对错留给步骤 2，现在不要去改。

### 4. 导出端 `simplify` / `buffer` 卫生

- **新路径：** `lib/netlist.py` 无 `.simplify(` / `buffer(0)`。卫生字段来自 spec：`method=preboolean_collapse`，`threshold_um=0.10`，`keep_min_edge_um=3.0`，`when=pre_boolean`。真算法在 `lib/hygiene.collapse_pseudo_edges`：短于阈值的伪边被去掉，试图删 ≥ 保护边长则抛错中止，不是静默改轮廓。`out/build_hfss.py` 里有一份面向环列表的同名实现（阈值由调用方传入）。步骤 1 测试用夹具跑过塌缩（C1 风格 0.036 µm 伪边去掉，3.5 µm / 23° 边保留）。
- **旧路径：** `export_ir.main()` 仍有 `simplify`（含 0.02 与蚀刻卫生）。允许。
- **结论：新路径已替换。** 塌缩尚未接到按网表执行的 `build()`（因为还没有这条执行路径）。

---

## 导出 / 拼接 / 渲染职责

- **导出：** `export_ir.export_netlist` 只转调 `lib.netlist.export_netlist`。产出单文件 `format=qsim8-netlist`，含 instances（41：pf + 10×(res/cbit/unit/moat)）、segments、connections、splice（合并组、倒角特征类、keepouts、seed_cs）、bridges、ports（公式附着 `pf.p1/p2`，50 Ω）、chips（衬底 500 µm，ground 计划数字）、hygiene、derived。`variables: {}` 预留但为空。导出过程不做合并、预倒角、simplify。Cbit / Flip / Moat 以局部多边形进网表，谐振器与 PF 以构造段（中心线 + 线宽/缝宽 + 已标注的源层半径）。这与计划一致。
- **拼接：** 只声明，写在同一份网表的 `splice` 里，没有执行键。
- **渲染：** `is_netlist` / `load` / `check` 能区分并校验干净网表，不再要求绝对 `fillet_targets` 或烤熟 rings。`render_plan` / `plan_netlist` 给出不连 AEDT 的构造式步骤：construct_segments → hygiene → subtract_etches → unite → fillet → ports → bridges。计划内容从网表抄来特征类、合并顺序、卫生阈值、种子条数，不是一份完全空的旗标文件；但 `plan_netlist` 仍会 `setdefault` 测试约定词，并写死 `geometry_mode="constructive"`。
- **`build()` 仍只走旧对象列表。** 官方 CLI 把 `with_airbox=False`，空气盒走 `cfg["airbox"]`。若有人把新网表丢给现行 `build()`，会在 `data['objects']` 上崩掉。小样之前这不是步骤 1 拒收项，但交接时不要假装「拷了网表就能在建模机 build」。`plan()` 对网表会打印构造式计划，这条 dry-run 是通的。

### 旧主路径仍在

`export_ir.main()` 默认仍写出绝对坐标 JSON（`--out`，含 `fillet_targets`、unary_union 等旧补丁）。`--netlist` 是可选附加，默认 `None`，**不取代**主路径。旧 JSON 文件未被本步重写。符合「小样跑通之前保留现行绝对坐标 JSON 主路径」。

`assemble.build_array` 在 19:44 把默认 `n_units` 改成 `spec.UNITS`（不再是 8）。这是对准官方阵列，也让裸 `build_array()` 的新测能过。旧测本身多用 spec，15+8+4 仍绿。

---

## 钩子有没有当空壳让测试空过？

没有发现 hook 直接 return 假数据让步骤 1 全绿。`export_netlist`、`plan_netlist`、`collapse_pseudo_edges` 都打到了真实模块。测试全绿是因为实现已经按钩子约定填了网表和计划。

但测试有两处会「看起来像验证了替换、其实没看到实现」：

1. `new_export_sources()` 在 `mod is not export_ir` 时停止，源码扫描看不到 `lib/netlist.py`。
2. `plan_netlist` 的 mode setdefault 与 `geometry_mode="constructive"` 让部分计划断言提早满足。底层 `render_plan` 倒是有真实 steps / classes。

这两条是测试硬度问题，已在覆盖备忘里列为必须修。实现侧不需要为了过测试再加旗标。

---

## 否定项核查

| 声明 | 核查 |
|------|------|
| 无 GUI 改动 | `out/panel.py` mtime 10:56，不在步骤 1 窗口；`tests/test_gui_component.py` 仍为 11-19，未扩展。成立。 |
| 未挂臂长 AEDT 变量 | 网表 `variables: {}`；臂长只作为实例上的数 `arm_length_um`。`test_arm_variables_not_required` 通过。成立。 |
| 未单方面选定 A/B 落点 | `pf_metal_AB` 为 `pending`，未进正式特征类执行名单。成立。 |
| 无集总 JJ | 新网表不含 Josephson / lumped JJ。`build_hfss` 里的 lumped 是既有端口 50 Ω RLC 终端，不是结。成立。 |
| 空气盒仍不加辐射边界 | 官方 `main` 调用 `build(..., with_airbox=False)`，空气盒由 `cfg["airbox"]` 建体，注释与代码均为不加边界。`with_airbox=True` 的旧分支里仍有 `assign_radiation_boundary_to_objects("airbox")`，但官方入口不走它。与既有政策一致，本步未改坏。 |

无新 GUI、无步骤 3 变量绑定、无步骤 2 的 `build_sample` / `build_swapped`。良好。

---

## `test_geometry.py` 改写

`test_pf_stubs_connected` 从「与总线正重叠」改为：相交面积 ≤ 1e-18，且 `touches` 或距离 < 1e-12。这是按计划把源层政策改成对头拼接，**不是把旧合同偷偷放宽**——重叠不再被接受，接触仍是硬条件。其余用例（间距、耦合在总线内、单元不重叠、腔长、最后转弯到支节、moat 半径、若存在则检查旧 JSON 计数）断言未看到放宽。8/8 通过。

因为 `purcell_filter.py` 是共享源，旧导出路径拿到的也是对接后的支节；旧路径随后仍会 `unary_union`。`test_regressions.test_pf_bus_merged_and_corners` 仍绿，说明旧补丁在旧路径上还在工作。

---

## 抽查到的网表要点（scratch，未写进产品 out/）

- `format=qsim8-netlist`，`units.length=um`，`check_netlist` 返回空错误列表。
- 2 个端口：`Port_pf_p1/p2`，`attach=pf.p1/p2`，公式含 `L_bus`/`L_ext`/`w`/`gap_bus`，`z0_ohm=50`。
- 卫生阈值 0.10 / 保护边 3.0，来自 spec。
- 倒角 5 类，`count_per` 结构对应 66；A/B pending。
- 芯片计划：C 衬底 500 µm、Q 14 µm 高度 + 500 µm 衬底。
- 种子：57 条，座数之和 461（见上）。步骤 2 才会作为失败项出现。不要在步骤 1 收尾时顺手改布桥算法。

---

## 实现侧：本步不必再改 / 建议记下

**不必再为步骤 1 改产品代码。可以接收。**

建议记下、留给步骤 2 之前处理（现在不要开工）：

- `build()` 不能吃干净网表；CLI 若被喂网表会崩。小样实现时应走明确的 `render_netlist` 入口，并避免回退到旧 `build()`。
- 种子座数 461 ≠ 571，`stub1/stub3` 为 0，`feed_M` 多 2。这是复刻账。
- PF 实例级 `already_radiused: True` 过宽。
- `plan_netlist` 不要靠 setdefault 迎合测试词表；测试应收紧（Ana）。
- `lib/hygiene.py` 与 `build_hfss.collapse_pseudo_edges` 两份实现，后续应避免行为分叉。
- 卫生阈值测试目前只看 spec 常量；新路径本身已引用 spec，旧路径字面量仍在（允许）。

---

## 给 Q 的口述要点（实现）

1. **步骤 1 实现可以接收。** 四块补丁在新路径是换掉了；旧 JSON 主路径仍是默认；否定项成立。
2. Ex 独立复跑（无 AEDT）：新测 25/25 过，旧路径 8+4+15 过。测试有扫描漏洞，但源码与抽查网表支持「不是假绿空壳」。
3. 还没有按网表在 AEDT 里真正建模；桥座数也还不是 571。这都是步骤 2 的事。**现在不要让 Action 开工步骤 2/3。**
4. 全文：`/workspace/qsim8-review/ex-step1-impl.md`。测试覆盖：`/workspace/qsim8-review/ex-step1-tests.md`。
