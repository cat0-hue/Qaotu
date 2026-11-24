# Ana 步骤 1–3 测试收紧复审（只读）

- 审查人：Ex。时间：2026-11-24 20:07–20:11（Asia/Shanghai）。
- 对照：先前覆盖备忘 `/workspace/qsim8-review/ex-step1-tests.md`；实现背景 `/workspace/qsim8-review/ex-step1-impl.md`（本轮不重新做实现验收）。
- 约束：未改产品、测试、计划或既有备忘；未设置 `QSIM8_RUN_AEDT=1`，未启动 AEDT；未向 `projects/qsim8/out/` 写入。复跑使用既有 scratch venv（`ex-review-scratch/`），`PYTHONDONTWRITEBYTECODE=1`。
- Ana 声称只改测试。本轮独立核实，不采信口头说明。

---

## 结论

**先前在 `ex-step1-tests.md` 里点名的关键假绿与门控问题，已经足够闭合，可以当作步骤 1 的测试门来用。** Ana 的六条声称经核实成立：只动了测试；步骤 2/3 缺 hook 时是 SKIP 不是 FAIL；`export_u10_netlist()` 不再回落到默认 `export_netlist()`；`new_export_sources()` 真正跟进了 `lib/netlist.py`；点名的假绿点大多已收紧；实现未改、未跑 AEDT、未为 571 改布桥。

仍有若干**次要 / 步骤 2 就绪度**问题（见「仍开放」），不构成拒收这次收紧，也**不得据此让 Action 开工步骤 2 或 3**。脚本跑步骤 2/3 时，全部 SKIP 后 `run_as_script` 仍打印 `RESULT: PASS`（exit 0）——那是「没有失败」，不要读成「步骤 2/3 已通过」。

---

## 实现有没有被改？

**没有。** 仓库无可用 git 对照，依据是 mtime、字节数，以及对本轮实现文件的 md5。与 19:47 实现审查时一致：

| 文件 | mtime（Asia/Shanghai） | 字节 | md5 |
|------|------------------------|------|-----|
| `spec.py` | 19:37:04 | 7095 | `91f2878e…` |
| `lib/hygiene.py` | 19:41:14 | 3465 | `f4ecfcc8…` |
| `lib/netlist.py` | 19:42:42 | 27490 | `d05c6cfa…` |
| `export_ir.py` | 19:42:42 | 28566 | `c5b0617f…` |
| `out/build_hfss.py` | 19:42:42 | 105814 | `efd3f6e8…` |
| `assemble.py` | 19:44:47 | 20123 | `2fb2c86b…` |
| `level5/purcell_filter.py` | 19:39:25 | 10432 | `40674830…` |
| `out/panel.py` | 10:56:27 | （未动） | — |
| `out/u10_nb.json` | 10:40:31 | 5736820 | 未重写 |

实现里仍没有 `export_u10_netlist` / `build_sample` / `build_swapped` / `apply_arm_delta` 等步骤 2/3 入口。旧 JSON 未被重生，也没有为 571 改布桥。

本轮改动只在测试（mtime 20:03–20:04）：

- 大改：`tests/arch_hooks.py`（19:40 / 56582 B → 20:04:43 / 77692 B）
- 同步改：`test_export_no_modeling.py`、`test_patches_replaced.py`、`test_source_butt_join.py`、`test_sample_one_cavity.py`、`test_u10_replica.py`、`test_swap_components.py`、`test_shared_pipeline.py`、`test_arm_variables.py`
- 未改文件本身、但受益于 hook 的：`test_netlist_contract.py`、`test_render_plan.py`（仍 19:38）；`netlist_fixtures.py` 仍 19:35，现经由 `arch_hooks.assembled_design()` 被真正使用
- 旧路径测未改：`test_geometry.py`、`test_bridge_groups.py`、`test_regressions.py`

---

## 独立复跑（20:09:35–20:10:32 Asia/Shanghai）

环境：scratch venv；`PYTHONPATH=ex-review-scratch/qm-src:/workspace/qsim8-review`；`QSIM8_RUN_AEDT` 未设置。日志在 `ex-review-scratch/step1-tests-rereview-runs/`。产品 `out/` 无新网表文件。

### 步骤 1：25/25 OK（全部 PASS）

`test_netlist_contract` 6/6，`test_source_butt_join` 2/2，`test_export_no_modeling` 4/4，`test_render_plan` 4/4，`test_patches_replaced` 9/9。与 Ana 所称一致。

### 步骤 2/3：19/19 SKIP（不是 FAIL，也不是误 OK）

| 文件 | 结果 |
|------|------|
| `test_sample_one_cavity` | 4/4 SKIP（缺 `build_sample`） |
| `test_u10_replica` | 6/6 SKIP（缺 `export_u10_netlist` / `build_u10`，文案明确禁止把默认导出当成 571 已过） |
| `test_swap_components` | 3/3 SKIP（缺 `build_swapped`） |
| `test_shared_pipeline` | 1/1 SKIP |
| `test_arm_variables` | 5/5 SKIP（先卡在缺 `export_u10_netlist`，不会拿步骤 1 的空 `variables: {}` 去倒逼绑臂长） |

以上文件结束时脚本打印 `RESULT: PASS`、exit 0，只表示「零失败」。不要读成步骤 2/3 验收通过。先前会提前绿的 u10 两条（端口/层、无整列复制）现在不再跑。

### 旧路径（顺便）：仍全部过

`test_geometry` 8/8，`test_bridge_groups` 4/4，`test_regressions` 15/15。本轮测试收紧没有把旧主路径跑坏。

---

## 针对先前缺口的逐条核实

### 已闭合（步骤 1 关键项）

1. **`new_export_sources()` 跟进 `lib/netlist.py`。** 不再在 `mod is not export_ir` 处停住。会解析 `from .lib.netlist import …`，把 `lib/` 下模块整文件纳入，并排除 `export_ir.main`。独立抽查：拼出的源码 67434 字符，含 `FORMAT = "qsim8-netlist"`、`_resonator_instance`、`_bridge_seeds`、`_cut_intervals` 等只存在于 `lib/netlist.py` 的符号；AST 调用里没有 `unary_union` / `fillet_vertices_at` / `simplify`。`assert_new_export_avoids_modeling_patches()` 通过。这是真跟进，不是改名或只改注释。

2. **`test_export_does_not_shapely_fillet_ab` 有输出断言。** 现调用 `assert_export_ab_not_shapely_prefilleted(data, design)`：禁止残留 `fillet_targets` 及若干预倒角产物键；A/B 若出现只能是 pending；PF 不得只有烤熟多边形、没有构造段。不选定 A/B 落点。符合计划。

3. **`or True` 空断言已删。** `test_placement_stays_in_source` 改为要求 pf 与各腔显式写出 `pos_x`/`pos_y`，且各腔 `pos_x` 在源层拉开。测试文件已改用 `assembled_design()`，不再裸调默认 `build_array()`。`arch_hooks.export_netlist()` 在 `design is None` 时也会走 `assembled_design()`。夹具闲置问题已解消。

4. **卫生阈值不只看 spec 常量。** `test_hygiene_threshold_lives_in_spec` 增加 `assert_hygiene_threshold_not_scattered_in_new_export()`，在跟进后的新导出源码里禁止散落字面量 `0.10`（引用 `spec.HYGIENE_COLLAPSE_UM` 除外；旧 `main()` 不在扫描范围）。计划侧 `assert_plan_hygiene_preboolean` 还要求 `threshold_um` 为数且与 spec 一致，不能只填 mode。夹具塌缩行为（C1 伪边、23° 短边）仍在。

5. **mode / `geometry_mode` 提前返回已堵住。** `has_absolute_fillet_targets_contract` 不再因「已是特征类」而忽略残留 `fillet_targets`。`fillet_contract_is_feature_classes` / `assert_plan_feature_fillets` 要求真正的特征类列表，空 mode 或子串 `"class"` 不算。`bridges_are_seed_counts` 与 `assert_plan_seed_duplicate` 不能只靠 mode 字符串。`assert_constructive_geometry` 即使计划写了 `geometry_mode=constructive`，仍必须在网表里看到 segments。

6. **步骤 2/3 缺 hook 时 SKIP。** `skip_if_missing` 捕获 `HookMissing`，在无 pytest 时转为 `HookSkip`；`run_as_script` 计为 SKIP 不计失败。门控条件正确：hook 缺失才 skip；hook 一旦存在，合同违反仍是 FAIL（例如 `apply_arm_delta` 返回非 dict 会在 hook 内断言失败；交接包缺网表或合同不洁是 AssertionError）。联机段仍只在 `QSIM8_RUN_AEDT=1` 时走，`render_in_aedt` 已不再回退到旧 `build()`。这组测试不再倒逼步骤 1。

7. **`export_u10_netlist()` 不再静默回落。** 只接受 `export_ir.export_u10_netlist` 或 `assemble.build_u10`（后者再交给同一份 `export_netlist`）。否则 `HookMissing`。独立调用证实：抛出 HookMissing，没有返回默认 10 腔网表。因此步骤 1 期间不会再让 u10 的部分用例提前绿，也不会因 461≠571 去逼 Action 改布桥。

8. **其它已点名的假绿，多数已收紧：**
   - `fillet_feature_total` 拒绝裸 `count: 66`，须按类列出 `count` / `count_per` 再求和。
   - `minimum_clearance_um` 不再采信单独的 `derived` 数字，缺几何计算函数则 HookMissing。
   - 交接包在确认文件存在后，会再跑 `assert_clean_netlist_contract`；无 QM 导入检查也不再把旧 `build` 当合格入口。
   - 「禁止倒角后整列复制」补了正向要求：特征类须 `per='unit'`（或按腔列举），且至少两个不同臂长。
   - 步骤 3：空 `variables: {}` 视为 hook 未就绪（HookMissing → skip），不倒逼步骤 1；`apply_arm_delta` 必须返回 dict，否则失败；改耦合不能只靠 `COUPLING_CHANGE_REQUIRES_REEXPORT = True`，须有可调用的政策函数或 `apply_coupling_delta`，并且耦合长度已烤进网表几何。

### 仍开放（次要 / 步骤 2 就绪，不拒收本次收紧）

1. **`_bridge_items()` / `bridge_total()` 不读 `bridges.seeds`。** 当前网表结构是 `bridges.seeds[].n`（独立抽查：种子座数之和 461，但 `bridge_total()` 为 0）。步骤 2 一旦提供 `export_u10_netlist`，`test_u10_export_bridge_count_571` 会先看到 0 再失败——这是假红，不是假绿。建议在步骤 2 开工前把 `seeds` 列入读取，以免实现对照时被误导。分项核对里对 `v==0` 的支节分组是放过的，总和断言仍在；先把总数读对更重要。

2. **计划中的「72 个对象」仍未断言。** `test_u10_ports_objects_and_layers` 只查 2×50 Ω 公式端口、Q 不与地 unite、存在 C/Q chips。本轮因缺 hook 而 SKIP，步骤 1 期间不会提前绿；但 hook 就位后这条仍可能在未对照 72 个对象时通过。计划原文尚未撤回该数字。

3. **`assert_already_radiused_excluded` 仍偏松：** 计划/fillet 文本里出现 `already_radiused` 一词即可。比以前好有限。建议仍要求 exclude 列表里真有该项。

4. **23° 短边仍多用通用夹具**，不是 sample / 真实 Cbit 几何。方向一直对，精度仍有限。

5. **改耦合政策函数若只是 `return True`，仍带一点旗标味道**，但已强制耦合长度烤进几何，并禁止仅设模块常量。比上次硬得多，可接受。

6. **全部 SKIP 时脚本打印 `RESULT: PASS`。** 向 Q 汇报时应以 SKIP 计数为准，不要把 exit 0 说成步骤 2 已过。

这些都不动摇「步骤 1 测试门已经可用」，也不构成现在开工步骤 2/3 的理由。

---

## 对 Ana 六条声称的对照

| 声称 | 核实 |
|------|------|
| 步骤 2/3 缺 hook 时 skip，不是 FAIL | 成立。19/19 SKIP。 |
| `export_u10_netlist()` 不再回落默认导出 | 成立。代码与独立调用均 HookMissing。 |
| `new_export_sources()` 跟进 `lib/netlist.py` | 成立。源码拼接近 67 KB，含 lib 独有符号。 |
| 先前假绿点已收紧 | 大体成立。关键项已闭；上节「仍开放」为次要/步骤 2 就绪。 |
| 实现未改；未跑 AEDT；未为 571 改布桥 | 成立。实现 mtime/md5 未变；本轮未设 `QSIM8_RUN_AEDT`；旧 JSON 未动。 |
| 用 Ex 的 scratch venv：步骤 1 的 25 条 OK，步骤 2/3 全 SKIP | 成立。Ex 独立复跑结果相同（步骤 1 25 OK；步骤 2/3 19 SKIP）。 |

---

## 给 Action 的边界（再次）

**不要开工步骤 2 或 3。** 测试收紧的目的，正是让步骤 2/3 文件可以留在树上、却不倒逼实现。种子座数仍是 461 不是 571，那是以后复刻的账，现在不要为了测试去改布桥。步骤 1 实现审查（`ex-step1-impl.md`）仍然有效：本步实现可以接收；按网表在 AEDT 里真正建模，留给以后由 Q 明确下达。

---

## 给 Q 的口述要点

1. Ana 这次测试收紧是真的，而且对症。先前最硬的几条（扫描不到 `lib/netlist.py`、u10 回落默认导出导致提前绿、2/3 缺 hook 就 FAIL、若干 mode 旗标 / 空断言）已经补上。
2. Ex 独立复跑（20:09–20:10，Asia/Shanghai，无 AEDT）：步骤 1 新测 25/25 过；步骤 2/3 十九条全部 SKIP；旧路径 8+4+15 仍过。实现文件未动。
3. 步骤 1 测试门现在可以用。剩下的是次要问题（`bridge_total` 还没读 `seeds`、仍不查 72 个对象、already_radiused 字面检查偏松）。不要把步骤 2/3 脚本的 `RESULT: PASS` 读成验收通过。
4. **不要让 Action 开工步骤 2/3。**
5. 本文：`/workspace/qsim8-review/ex-step1-tests-rereview.md`。未覆盖先前的 `ex-step1-tests.md` / `ex-step1-impl.md`。
