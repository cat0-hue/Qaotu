# Ana 步骤 1–3 测试覆盖审查（只读）

- 审查对象：`ana-arch-plan.md` §4 的用例清单，对照 `projects/qsim8/tests/` 下 Ana 新测与 `arch_hooks.py`、`netlist_fixtures.py`。
- 审查人：Ex。时间：2026-11-24 19:35–19:52（Asia/Shanghai）。
- 约束：未改任何产品代码、计划、既有备忘（`ex-review.md` / `ex-rereview.md` / `ex-arch-layers.md` 只读）；未设置 `QSIM8_RUN_AEDT=1`，未启动 AEDT。测试在一次性 venv（`/workspace/qsim8-review/ex-review-scratch/`）里跑，`PYTHONDONTWRITEBYTECODE=1`，未向产品树写入网表或旧 JSON。
- 实现树在审查过程中一直在改。关键 mtime（Asia/Shanghai）：`spec.py` 19:37；`lib/hygiene.py` 19:41；`export_ir.py` / `lib/netlist.py` / `out/build_hfss.py` 19:42；`assemble.py` 19:44（默认 `n_units` 改为 `spec.UNITS`）；`level5/purcell_filter.py` 与 `tests/test_geometry.py` 19:39；`arch_hooks.py` 19:40，56582 B。旧 `out/u10_nb.json` 等仍为 10:40。
- 本备忘只评**测试覆盖与假绿风险**。步骤 1 实现是否可接收，见另文 `/workspace/qsim8-review/ex-step1-impl.md`。不授权步骤 2/3 开工。

步骤 1 用例名以计划 §4 原文为准。本文已按磁盘上的测试函数名校对（6+2+4+4+9=25）。

---

## 总评（一步一行）

| 步骤 | 名称覆盖 | 质量判决 | 一句话 |
|------|----------|----------|--------|
| 步骤 1 | 25/25，与计划表一一对应 | **尚不足以把「全绿」单独当成四块补丁已从根源替换的证据** | 清单齐，多数用例确实调用了 `export_netlist` / `plan_netlist`；但源码扫描不跟进 `lib/netlist.py`，若干断言吃 mode 字符串或提前返回。Ex 后来独立跑过：实现完成后 25/25 通过，旧路径三套也通过——那是实现审查的结论，不能反过来证明测试本身已经够硬。 |
| 步骤 2 | 14/14（4+6+3+1） | **清单齐、联机门正确、未预选换件，但缺 hook 时是 FAIL 不是 skip，且有假绿/提前绿** | 联机部分仅在 `QSIM8_RUN_AEDT=1` 时跑。u10 有两条曾在不完整网上提前 OK。 |
| 步骤 3 | 5/5 | **清单齐、无 GUI、臂长/耦合边界对，但无跳过门；改耦合可被旗标单独满足；`apply_arm_delta` 非 dict 可漏检** | 必须等步骤 2 后再做。现在跑这批会因缺变量 hook 全红，不应倒逼步骤 1 绑定臂长。 |

**给 Action 的边界：现在只实现步骤 1。不要因为步骤 2/3 测试文件已经落盘就开始做 `build_sample` / `build_swapped` / 臂长变量。** 步骤 2/3 用例可以先存在，但应在缺 hook 时 skip。

---

## 步骤 1（对照 §4 步骤 1 表）

计划 5 个文件、25 个用例，全部落盘，名称与计划一致。

### 1. `test_netlist_contract.py`（6）

| 用例 | 与计划 | 是否真正打到新导出 | 评语 |
|------|--------|---------------------|------|
| `test_netlist_is_single_file_with_splice_decl` | 对齐 | 是，调用 `export_netlist()` | 要求单文件 dict，且 splice 里有 merge_groups / merge_order。 |
| `test_netlist_has_required_fields` | 对齐 | 是 | 走 `required_field_problems`（meta/段/splice/芯片/端口/桥/特征类/keepouts）。键名别名较宽，合理。 |
| `test_netlist_rejects_absolute_fillet_targets_as_contract` | 对齐意图 | 是，但断言可被旗标绕过 | 要求特征类，且 `not has_absolute_fillet_targets_contract`。后者在「已被判为特征类」时直接返回 False，即使仍残留 `fillet_targets` 也不再当合同。 |
| `test_netlist_rejects_pre_united_solids_as_only_geometry` | 对齐 | 是 | `has_separate_stub_and_bus`：要有 bus 与至少两个 stub 名。 |
| `test_netlist_has_no_aedt_commands` | 对齐 | 是 | 扫网表文本里的 pyaedt / oEditor 等。较实。 |
| `test_arm_variables_not_required` | 对齐 | 是 | 合同检查通过即可；`variables` 允许缺省或空。方向正确。 |

### 2. `test_source_butt_join.py`（2）

| 用例 | 与计划 | 是否真正打到源层 | 评语 |
|------|--------|------------------|------|
| `test_pf_stub_bus_butt_join_no_overlap` | 对齐 | 是，查 `design.components["pf"]` 的 qgeometry | `assert_butt_join_no_overlap`：接触、相交面积 ≤ 1e-18。这是真几何断言。 |
| `test_placement_stays_in_source` | 对齐意图，有空断言 | 部分 | 查 pf 已放置、u* 组件存在、splice 无执行键。但 `assert pf.options.get("pos_x") is not None or True` **恒真**。 |

两条都直接调用裸 `assemble.build_array()`，**没有**用已写好的 `netlist_fixtures.assembled_design()`（该夹具会把 spec 传进去）。审查前半段 `build_array` 默认仍是 8 单元 / 3000 µm 总线，两条以 `ValueError: … 6000.0 µm 必须在 (0, L_bus/2 = 1500.0 µm) 内` 失败——失败原因是默认参数，不是 butt-join 政策。`assemble.py` 于 19:44 改为默认 `spec.UNITS` 后，这两条可通过。夹具闲置仍是测试侧问题。

另：既有 `test_geometry.py`（19:39）已把 `test_pf_stubs_connected` 改成 butt、面积 ≤ 1e-18、touches。这是共享源层政策，会改变旧路径几何合同，详见实现审查。

### 3. `test_export_no_modeling.py`（4）

| 用例 | 与计划 | 是否真正打到新导出 | 评语 |
|------|--------|---------------------|------|
| `test_export_does_not_unary_union_bus_pf` | 对齐，扫描范围不够 | 输出侧是；源码扫描不是 | 先 `assert_new_export_avoids_modeling_patches()`，再查输出仍有可拼接的总线与支节。输出侧有用。 |
| `test_export_does_not_shapely_fillet_ab` | 对齐，过弱 | 源码扫描不是；输出无断言 | **只扫源码再调用一次 export，不检查输出里 A/B 是否仍被 Shapely 倒过角。** A/B 方案不在此选定，这点符合计划。 |
| `test_bridges_are_seeds_and_counts_not_only_world_xy` | 对齐 | 是 | `bridges_are_seed_counts`：要有 seed / interval / n / pitch。字典带 mode=`seed_duplicate_along_line` 也可直接过，略松，但仍会读真实网表的 bridges 字段。 |
| `test_ports_are_formulas_not_baked_quads_only` | 对齐 | 是 | 端口须带 attach/pin/formula 等，不能只有烤熟 quad。较实。 |

**必须修：** `arch_hooks.new_export_sources()` 只收集 `export_ir` 模块里的函数源码（`if mod is not export_ir: return`），**不跟进** `from .lib.netlist import export_netlist`。当前真实导出在 `lib/netlist.py`，`export_ir.export_netlist` 只是薄包装。对包装模块扫不到 `unary_union` / `fillet_vertices_at` / `simplify`，会得到**假绿**。这是步骤 1 测试最硬的漏洞。实现审查里 Ex 已手工读过 `lib/netlist.py`，确认新路径目前没有这些调用——那是实现的事实，不是测试自己证明的。

### 4. `test_render_plan.py`（4）

| 用例 | 与计划 | 是否真正打到渲染计划 | 评语 |
|------|--------|----------------------|------|
| `test_renderer_loads_netlist_without_fillet_targets` | 对齐 | 是，调用 `plan_netlist` | 先确认网表不是绝对坐标合同，再要求计划是 dict。不连 AEDT，符合本步。 |
| `test_render_plan_follows_splice_merge_order` | 对齐 | 是 | `assert_render_order` 查 steps 顺序：subtract → unite → fillet，再端口/桥；并查支节→总线→地的 unite 声明。顺序断言看 token，可被计划字段拼出来满足，但实现侧 `render_plan` 确实按这个顺序写了 steps。 |
| `test_constructive_plan_uses_segments_not_only_baked_polylines` | 对齐意图，偏弱 | 部分 | `assert_constructive_geometry`：一旦 `geometry_mode` 含 `"constructive"` 就直接返回，不再查 segments。`plan_netlist` 总会写入该字段。 |
| `test_already_radiused_edges_excluded_from_post_fillet` | 对齐 | 部分 | 计划/fillet 文本里出现 `already_radiused` 或 exclude 列表含该词即过。 |

钩子名：测试走 `require_plan_netlist`，只认 `plan_netlist`。实现先有 `render_plan`，后加了 `plan_netlist` 包装，并：

```text
fillet.setdefault("mode", "feature_classes")
hy.setdefault("mode", "preboolean_collapse")
hy.setdefault("when", "before_boolean")
br.setdefault("mode", "seed_duplicate_along_line")
geometry_mode = "constructive"
```

底层 `render_plan` 已经带有 method / classes / steps（不是空壳），setdefault 是对着测试词表加糖。测试应查计划内容（特征类列表、种子、顺序），不要让 mode 字段被填上约定词就过。

### 5. `test_patches_replaced.py`（9）——「替换而非改名」

| 用例 | 与计划 | 是否真正打到新路径 | 评语 |
|------|--------|---------------------|------|
| `test_new_path_has_no_premerged_bus_pf` | 对齐 | 输出侧是；源码扫描不是 | 源码扫描 + `has_separate_stub_and_bus`。 |
| `test_render_plan_unites_stub_bus_ground` | 对齐 | 是 | 计划顺序 + 支节/总线/地 unite 声明。 |
| `test_new_path_has_no_shapely_prefillet_or_fillet_targets_contract` | 对齐意图 | 扫描弱；合同侧有输出检查 | 源码扫描 + 特征类合同 + 无绝对坐标合同（后者可被特征类旗标短路）。A/B 不在此选定，符合计划。 |
| `test_render_fillet_plan_uses_feature_classes` | 对齐 | 部分 | `assert_plan_feature_fillets` 在 fillet JSON 里搜 `feature_class` / `along_edge`，甚至子串 `"class"`，过宽。 |
| `test_new_path_bridges_are_not_baked_world_xy` | 对齐 | 是 | 与 seed+个数断言相同。 |
| `test_render_plan_uses_seed_and_duplicate_along_line` | 对齐 | 部分 | 计划文本含 `duplicate_along_line` 或 seed+duplicate 即过。 |
| `test_hygiene_is_preboolean_collapse_not_simplify_buffer` | 对齐 | 扫描弱；塌缩有真调用 | 源码扫描 + 计划 hygiene 字段 + **对 C1 风格夹具真正调用 `collapse_pseudo_edges`**，要求 ~0.036 µm 伪边消失。夹具不是芯片几何，但函数本身被练到了。 |
| `test_hygiene_threshold_lives_in_spec` | 偏弱 | 只读 spec | 只断言阈值在 0.10 µm 量级。spec 已有常量后，**导出里若仍散落字面量，本用例也会绿**。 |
| `test_hygiene_keeps_23deg_short_edge` | 方向对 | 真调用，但是通用夹具 | 塌缩后须保留约 3.5 µm 的 23° 边。不是真实 Cbit 几何。 |

「替换而非改名」是步骤 1 的关键验收。其中若干条的源码扫描被包装模块架空；倒角合同与计划断言可被旗标/子串满足。全绿时仍须有人（如此次实现审查）去读 `lib/netlist.py`，不能只信测试。

计划里另有「旧 JSON 主路径仍在」的要求，写在步骤 1 正文，不在这 25 个函数名里。本批测试没有单独一条 `test_old_json_main_path_still_exists`；旧路径是否保留要靠实现审查和既有三套旧测来看。

### 步骤 1 钩子与夹具

- `arch_hooks.export_netlist(design=None)` 把 `None` 转给实现。实现后半已在 `lib/netlist` 于 `design is None` 时按 spec 组装默认阵列，因此合同/导出类用例确实跑到了官方 10 腔阵列的新导出。测试自己仍未显式传入 `assembled_design()`。
- `netlist_fixtures.assembled_design()` 写法正确，但**没有被这批测试文件引用**。
- `collapse_pseudo_edges` 会在 `lib.hygiene` / `export_ir` / `build_hfss` 间查找，跟进比导出源码扫描完整。23° / C1 夹具走的是这个真函数，不是空壳。
- 步骤 1 段钩子大致留在原行号；步骤 2/3 辅助从约 795 行起追加。未见步骤 1 钩子被改成直接返回一份假网表。钩子本身主要是转发 + 断言；假绿来自断言松，而不是 hook 里写死通过。
- `plan_netlist` 包装会 setdefault 测试约定词，并设置 `geometry_mode="constructive"`，削弱了若干计划类断言。

### 步骤 1 实测

- 审查前半（约 19:41，当时 `export_netlist(None)` 尚未组装、`build_array` 仍默认 8 单元）：导出/计划/补丁类几乎全因 `design=None` 失败；butt-join 2/2 因错误默认参数失败；卫生阈值与 23° 夹具已可 OK。
- 实现补完后，Ex 于 19:47–19:48 在同一 scratch venv 独立重跑（未设 `QSIM8_RUN_AEDT`）：**步骤 1 五份文件 25/25 全部 PASS**。这不改变本节对测试硬度的判断。旧路径结果见实现审查。

---

## 步骤 2（对照 §4.2）

计划顺序：先小样本构造路径，再精确 10 腔复刻，再换 1–2 个组件走同一管线。步骤 2 **不要求**臂长 AEDT 变量；A/B 落点仍开放（只记录可点性，不决策）。换哪 1–2 个组件留到实现时再定，测试不得预选。

四个文件、14 个计划用例，名称全部存在。

### 6. `test_sample_one_cavity.py`（4）

| 用例 | 与计划 | 评语 |
|------|--------|------|
| `test_sample_exports_with_same_contract` | 对齐 | 小样本须走同一净表合同。依赖 `build_sample` hook。 |
| `test_sample_butt_join_unites_in_aedt` | 对齐，门控正确 | 设计机侧可查声明；**联机 unite 仅在 `skip_live_aedt` 放行后运行**。默认路径不需要活 Ansys。 |
| `test_sample_fillet_along_edges_and_seed_bridges` | 对齐意图 | 沿边倒角 + 种子桥；计数断言的松紧见钩子。 |
| `test_sample_hygiene_keeps_23deg_edge_and_clearance` | 方向对，几何错位 | 23° 短边仍走**通用夹具**，不是 sample 真实几何；间隙可能读 `derived` 烤熟数。 |

缺 `assemble.build_sample` / `export_ir.build_sample` 时 4/4 以 `HookMissing` **失败**（约 19:44 实测），不会 skip。

### 7. `test_u10_replica.py`（6）

| 用例 | 与计划 | 评语 |
|------|--------|------|
| `test_u10_export_bridge_count_571` | 对齐，分组统计偏松 | 要求桥座合计 571。当时实测合计为 0 或结构对不上则红。实现审查时新网表种子座数之和为 **461**（stub1/stub3 为 0，feed_M 为 137 而非 135），本条在步骤 2 必然会红——这是复刻账，不是步骤 1 出口。 |
| `test_u10_fillet_feature_count_66` | 对齐，可被单数字段满足 | `fillet_feature_total` 可以接受一个裸 `count: 66`，不一定真有按类识别的 66。 |
| `test_u10_minimum_clearance` | 对齐，来源风险 | 合同 > 1 µm。`minimum_clearance_um` 若只读烤熟 `derived`，实现可写死数字。 |
| `test_u10_ports_objects_and_layers` | **弱于计划** | 计划写「对象名与层归属可对照现行 72 个对象」。本用例只查端口 50 Ω、Q 金属不与地 unite、C/Q 芯片存在，**没有断言 72 个对象**。审查后半在步骤 1 网表已能导出时，本条已提前 **OK**。 |
| `test_u10_no_column_duplicate_after_fillet` | 对齐意图，几乎是负向字符串检查 | 计划里不出现 `duplicate_column` 即过，没有正向「按腔独立识别」。后半已提前 **OK**。 |
| `test_u10_handoff_package_renders_without_qm` | 对齐，网表合同未复查 | 要求 `out/` 有 `build_hfss.py` + `*netlist*.json`，代码不 import qiskit_metal。当时因还没有 `*netlist*.json`（旧文件仍是 `u10_nb.json`）失败。钩子没有对交付网表再跑干净合同；导入检查还接受旧入口 `build`。 |

这组会走 `export_u10_netlist`，缺省回落到已能默认组装的 `export_netlist()`，所以**不必等 `build_sample` 就会在步骤 1 期间跑起来**。

### 8. `test_swap_components.py`（3）

| 用例 | 与计划 | 评语 |
|------|--------|------|
| `test_swapped_design_uses_same_exporter` | 对齐，未预选组件 | hook 文案写明「换哪 1–2 个组件由实现时再定，本测试不预先指定，也不选定 A/B」。测试文件里没有写死组件名。 |
| `test_swapped_design_uses_same_renderer` | 对齐 | 同一渲染入口。`render_entry` 查找 `render_netlist` / `build_from_netlist` / `plan_netlist`。 |
| `test_swapped_design_passes_contract_and_clearance` | 对齐 | 同一合同 + 间隙。 |

3/3 因缺 `build_swapped` 以 HookMissing 失败。未预选组件，A/B 未决策，符合计划。

### 9. `test_shared_pipeline.py`（1）

| 用例 | 与计划 | 评语 |
|------|--------|------|
| `test_sample_u10_and_swapped_share_entry_points` | 对齐 | 小样本、U10、换件必须走同一导出/渲染入口。缺 `build_sample` 即整条 HookMissing 失败。 |

### 步骤 2 与联机 AEDT、跳过门

- 所有联机断言都经过 `skip_live_aedt`（`QSIM8_RUN_AEDT`）。未设置时联机段直接返回。**合格。**
- 设计机侧没有模块级 skip。跑这些文件 = 步骤 2 的设计机部分被当成必须项。
- A/B 只观察、不锁定。合格。步骤 2 不要求臂长变量。合格。
- 约 19:44 实测（未设 `QSIM8_RUN_AEDT`）：sample 4/4 FAIL；u10 4/6 FAIL、2/6 OK；swap 3/3 FAIL；shared pipeline 1/1 FAIL。未启动 AEDT。

### 步骤 2 假绿风险

`arch_hooks.py` 后半在缺 hook 时抛 `HookMissing`，没有内置一份让全组绿的假网表。需要防的是断言太松 + 实现写旗标/烤熟字段：

1. `fillet_feature_total` 接受裸 `count: 66`。
2. `minimum_clearance_um` 可能读 `derived` 而不算几何。
3. 23° 边用通用夹具，与 sample/u10 真实短边脱节。
4. 未断言 72 个对象。
5. 「禁止倒角后整列复制」几乎只扫字面——已提前 OK。
6. 交接包不复查干净网表合同。
7. 联机 hook `render_in_aedt` 的回退名单含旧 `build()`。若有人在步骤 2 尚未提供 `render_netlist` 时设置 `QSIM8_RUN_AEDT=1`，可能误调旧入口。

步骤 1 期间也不应去补 `build_sample` / `build_swapped` 来消红。

---

## 步骤 3（对照 §4.3）

计划：仅在步骤 2 之后；把各腔臂长绑成 AEDT 变量；耦合长度保持固定 / 改了必须重导出；无 GUI。5 个用例全部在 `test_arm_variables.py`。

| 用例 | 与计划 | 评语 |
|------|--------|------|
| `test_only_arm_lengths_are_bound` | 对齐 | 名单非空，官方变量只能是臂长；耦合名、衬底/空气盒/端口若出现须列入 incidental。 |
| `test_coupling_length_not_in_variable_list` | 对齐 | 耦合不得进设计变量 / Optimetrics 主变量。 |
| `test_arm_change_keeps_fillet_feature_counts` | 对齐，有漏检 | `apply_arm_delta(..., ±50 µm)` 后倒角计数不变。**若 hook 返回的不是 dict，设计机侧计数比较整段跳过**，然后 `skip_live_aedt` 直接 return——可在未检查时绿。 |
| `test_arm_change_keeps_bridge_n` | 同上 | 桥座数保持；同样的非 dict 漏检。 |
| `test_coupling_change_requires_reexport` | 对齐意图，旗标可单独满足 | 先确认耦合不在变量里，再接受 `COUPLING_CHANGE_REQUIRES_REEXPORT = True`。只立旗、不做行为检查，可以假绿。 |

无 GUI 用例，未把臂长变量提前要求到步骤 1/2 文件里。顺序意图正确。联机段走 `skip_live_aedt`。合格。

缺 hook 时 5/5 HookMissing 失败（约 19:44 实测），不是 skip。若步骤 1 导出带上空的 `variables: {}`（当前实现正是如此），`bound_variable_names` 可能不再 HookMissing，而改成「须至少绑定各腔臂长」失败——仍会在「跑全库」时倒逼步骤 1。这正是需要跳过门的原因。

---

## 必须修（测试侧）

按优先级。都不要求现在写步骤 2/3 的产品代码。

1. **`new_export_sources()` 必须跟进 `lib.netlist`（以及实际被调用的导出模块）**，不能只扫 `export_ir` 薄包装。
2. **收紧旗标型断言**：特征类 mode 存在时仍须确认没有残留 `fillet_targets`；禁止 `geometry_mode` 含 `constructive` 就提前返回；空 mode / 子串 `"class"` 不得视为特征类合同；计划字段不要靠 `setdefault("mode", 约定词)` 就能过。
3. **`test_export_does_not_shapely_fillet_ab` 必须查输出**，不能只扫源码再调用一次 export。
4. **butt-join / 放置用例改用 `assembled_design()`（或等价地把 spec 传入）**；删掉 `or True` 空断言。
5. **`test_hygiene_threshold_lives_in_spec` 应加一条：新导出路径不再散落字面量 `0.10`**。
6. **步骤 2/3 测试在对应 hook 缺失时应 skip，而不是 FAIL**。u10 里已经能跑通的两条也建议标明为步骤 2 验收，或把「仅步骤 1 必跑」的集合写清楚。
7. **步骤 3：`apply_arm_delta` 非 dict 不得视为通过**；`COUPLING_CHANGE_REQUIRES_REEXPORT` 不能只靠旗标。

## 建议修（可选）

- 明确 `plan_netlist` ↔ `render_plan` 的官方名字，不要靠实现去填测试词表。
- 23° 短边用例改用 sample / 真实 Cbit 几何。
- `fillet_feature_total` 要求按类列举，不接受单一 `count: 66`。
- `minimum_clearance_um` 必须从几何算，不采信单独的烤熟 `derived`。
- u10 按计划补「72 个对象」对照，或写明计划撤回该数字。
- 「禁止倒角后整列复制」加正向 per-cavity 识别。
- 交接包里的 `*netlist*.json` 应再跑干净合同；联机 hook 不要把旧 `build()` 当作回退。
- 步骤 1 测试可补一条「旧 JSON 主路径仍由 `export_ir.main()` 默认写出」，与计划正文一致。
- 导出类用例显式传入 design。

## 不必改 / 已合格的点

- 步骤 1–3 计划中的测试函数名都已存在，没有漏用例名。
- 默认路径不连 AEDT；联机仅 `QSIM8_RUN_AEDT=1`。本轮未设置该变量，也未启动 AEDT。
- 换件测试未预选组件，未提前锁定 A/B 倒角落点。
- 步骤 1/2 测试不要求臂长 AEDT 变量；无 GUI 自动化用例。
- `arch_hooks.py` 扩写后，步骤 2/3 段在缺 hook 时抛 `HookMissing`，尚未内置一份让后步全绿的假网表。风险主要在断言松、以及实现往测试词表上靠。

---

## 给 Q 的口述要点（测试覆盖）

1. 三步用例名都齐（25 + 14 + 5），与计划表一致。问题不在漏写名字，在断言和门控。
2. 步骤 1：多数用例确实调用了新的 `export_netlist` / `plan_netlist`，不是空跑。但源码扫描不跟进 `lib/netlist.py`，加上 mode 字符串 / 提前返回，**不能把全绿单独当成「四块补丁已替换」的证明**。实现完成后 Ex 独立复跑 25/25 已过，证明力在实现审查，不在测试硬度。
3. 步骤 2：联机 AEDT 门是对的，换件未预选，A/B 未锁，不要求臂长变量。但缺 hook 是 FAIL 不是 skip；u10 有两条已提前绿。`count: 66`、烤熟间隙、不查 72 个对象，都是假绿点。
4. 步骤 3：范围对，可是改耦合可以只立旗，臂长 hook 若返回非 dict 会漏检；同样没有 skip 门。
5. **不要让 Action 现在开工步骤 2/3。** 先给步骤 2/3 加上 skip 门，步骤 1 测试的扫描范围和假绿可并行收紧。
6. 本文：`/workspace/qsim8-review/ex-step1-tests.md`。实现审查：`/workspace/qsim8-review/ex-step1-impl.md`。
