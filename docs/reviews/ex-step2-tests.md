# 步骤 2 测试复核（Ex，只读）— 2026-11-25 00:4x（Asia/Shanghai）

对象：Ana 00:17 的测试改动（新增 live_checks.py、test_render_netlist_live.py、test_step2_gaps.py；
修改 arch_hooks / fillet_check / test_fillet_live / aedt_fillet_readback / test_u10_replica /
test_sample_one_cavity / test_swap_components / test_shared_pipeline）。对照基线是 `ex-review-scratch/tests_backup_2345/`：
其中 fillet_check md5 7dabe696，与我 23:3x 复核的版本一致。
实现按最新版跑：build_hfss bde049f8、netlist 6316f126、三份网表 813c305d / 07055b38 / 985bd784。

## 结论：测试本身**无阻断项**，但有一个**会假绿的缺口（高）**，正是它放过了 ground_plan 偏离
- **高（T1）复刻验收不比几何。** test_u10_replica 的 9 例只核对计数和类：
  - 571 逐段座数、74 倒角类、A/B 尖、already_radiused、间隙、端口/层、对象数含义、入口。
  - **没有任何一例**把网表几何与用户交付的旧 JSON 比较：没有芯片/地面范围、没有逐对象对称差、没有桥座坐标。
  - 结果：ground_plan 由包围盒换成整片 die（C 面积 ×2.22，Q 面积 ×4.58，Flip_Silicon 随之变大），全部离线用例仍然绿。
  - 我做的几何对比证明可以做到：除 ground 与 A/B 外，C/Q 金属与负片和旧 JSON 的差别全是 ≤0.06 µm 的细条（旧路径 simplify 0.10 造成）；571 座桥逐座坐标差 ≤1.7e-7 µm。
  - 建议加入：① chips 地面范围 = 旧 JSON ground（或 = 网表 chip_extents 计划算出的范围）；② C/Q 金属、负片并集对称差 < 阈值（按细条宽 ≤0.1 µm 判）；③ 桥座逐座坐标一致。
- **中（T2）"同一设计"检查太弱。** `test_netlist_matches_reference_design` 只比 8 个 A/B 点和单元数。
  我把 u3_res 平移 300 µm、u5_cbit 平移 −40 µm、C 地面改成 ±99999，它**仍然 PASS**。
  - 联机时，C 片目标角和非目标真角的读回能抓到大部分 C 片错位（老 JSON 的 4 个外框角会"不见了"→红）。
  - 但 Q 片几何、Flip_Silicon/airbox 尺寸、端口位置都没人查。
  - 用旧 JSON 当期望几何本身可以接受：66 个非 A/B 目标与网表逐点一致（0.0000 µm），A/B 按网表段参数一致。前提是 T1 那种几何等价离线检查存在；否则就是把新路径锁在"只要倒角点对就算复刻"。
- **低（T3）test_step2_gaps 的 preview 用例。** 它们跑在 `netlist_fixtures.sample_netlist(True)`（默认 export_netlist 设计）上。docstring 写明"不是复刻已通过的证明"，但输出就是普通的 `OK test_preview_*` + `RESULT: PASS`，容易被过度解读。
  建议：标题行或每行前缀加"[preview，非验收]"，或在 hook 已就位时改为 SKIP 并指向 test_u10_replica。
- **低（T4）测试会写产品 out/。** arch_hooks 的 `export_u10_netlist/export_sample_netlist/export_swapped_netlist` 调用 `export_ir.export_*_netlist()` 时默认 `write=True`，会改写 `out/*_netlist.json`。
  我 00:24–00:26 那一轮在产品树里跑时也因此写了 out/（见 §5），后来改在临时副本里跑。建议 hook 传 `write=False`。

## 自检是否真的会红
- test_step2_gaps 的 4 个 selfcheck 都跑了、都绿：
  - 461 形态 → 断言红，并逐段指出 stub1/stub3=0、feed_M=137；
  - A/B pending 或带预倒参数 → 红；
  - 整颗 already_radiused=True → 红；列表里混进要倒的类 → 红。
- test_render_netlist_live 的 `test_live_asserts_catch_unfilleted_ab_offline`：A/B 未倒 → 红；误倒非目标角 → 红；正确读回 → 绿。
- 571 的自检用的是旧 461 分布。我用 pre-step-2 的 netlist.py（ex-review-scratch/netlist.before_step2.py）在临时副本中**实际复现了 461**：
  - feed_L 21、feed_M 137、feed_R 21、stub1 0、stub2 56、stub3 0、stub4 56、腔 170。
  - Ana 说"461 不可再现"只对当前代码成立。

## 旧未结项
| 项 | 现状 |
|---|---|
| 72 vs 58 命名 | 已改：U10_JSON_OBJECTS=72、U10_AEDT_OBJECTS_NOBRIDGE=58 等分名 ✓ |
| already_radiused 字面检查 | 已改为按特征判 + 自检 ✓ |
| 牛顿不收敛在联机被静默跳过 | 已修：live_checks 断言"除允许状态外全部 resolved"+ expect_n=74 ✓ |
| 全 SKIP 打印 RESULT: PASS | **仍在**（test_arm_variables 5 SKIP → PASS）。低 |
| 换组件不预先指定 | 测试仍不指定；实现选了 PF n_stubs=2 + u0 Moat +10 µm。**用户是否认可这对组合未见记录**，请 Q 确认 |
| A/B 新路径特征类、无预倒 | 网表 A/B 尖角、pf_metal_AB 类 method=aedt_feature_edge、pending=[] ✓；旧路径仍预倒（不变）✓ |
| 联机门控 QSIM8_RUN_AEDT=1 | ✓（新联机 2 例离线 SKIP，缺入口时联机红） |
| 不挂臂长变量（步骤 3） | ✓ test_arm_variables 全 SKIP |

## 运行（临时副本 `ex-review-scratch/step2/pkgcopy`，实现为 2caa2226 / 6316f126，未设 QSIM8_RUN_AEDT）
| 套件 | 结果 |
|---|---|
| test_step2_gaps | 11 OK |
| test_render_netlist_live | 4 OK + 2 SKIP（联机 2 例为门控 SKIP） |
| test_u10_replica 9 / test_sample_one_cavity 4 / test_swap_components 4 / test_shared_pipeline 1 | 全部 OK |
| 步骤 1：patches_replaced 9 + netlist_contract 6 + render_plan 4 + export_no_modeling 4 + source_butt_join 2 | 25/25 OK |
| 倒角离线：fillet_targets 9 OK；fillet_live 1 OK + 6 SKIP | ✓ |
| 步骤 3：arm_variables | 5 SKIP |
| 旧路径：geometry 8、bridge_groups 4、regressions 15 | ✓ |
00:35 的 bde049f8 只加了无界面收尾（§review），不影响上述离线结果。
