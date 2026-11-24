# 地面倒角修复复核（Ex，只读）— 2026-11-24 23:xx（Asia/Shanghai）

对象：Action 的 `out/build_hfss.py` 倒角修复（22:56:39，md5 6d418d9c）＋ Ana 的 4 个新测试文件。
约束遵守：未改任何用户/项目/测试/计划文件；未跑 AEDT；未设 QSIM8_RUN_AEDT；所有副本/变异体/日志都在
`ex-review-scratch/fillet-mutants/`、`ex-review-scratch/fillet-review-runs/`。产品树跑测前后 `find -newer` 无新增文件。

## 结论（一句话）
**可以重跑联机 AEDT（先 QSIM8_LIVE_BRIDGES=0，再带桥）。** 修复命中了已证实的根因（PyAEDT 0.26.3 在 AEDT>2022.2 时
`Object3d.vertices` 严格倒序，而 `vertex_positions` 不倒序，旧代码按下标 zip → 选错顶点）。失败契约没有放松（仍 exit 2）。
**硬性阻断项：无。** 建议重跑前顺手做 2 件便宜的事（S1、S2，见下），否则一旦 stale 分支触发，日志里看不出来。

## 1. PyAEDT 0.26.3 事实与 mock 忠实度
- 已从官方 wheel（sha256 07d14995…）核对：`Object3d.vertices`、`EdgePrimitive.vertices`、`FacePrimitive.vertices` 在
  `settings.aedt_version > "2022.2"`（字符串比较，2023.1 命中）时 `[::-1]` **严格倒序**；`vertex_positions` 只对 polyline
  有值，且是**未倒序**的 `GetVertexIDsFromObject` 顺序。地面由 `create_polyline` 建 → `vertex_positions` 非 None → 旧代码 i↔n−1−i 错配属实。
- 联机日志吻合：run2/run3 打印的坐标来自 `vertex_positions[i]`（d=0.00），实际传给 fillet 的是倒序后的 id；打印的夹角
  20.1°/160°/8.6° 出现在本应 90° 的角上 → 夹角和 id 都错配。16 = 10 个"只有圆弧采样点"跳过（y=−25）＋ 6 个 unclassified。
  两次 rc=2 都**只**来自倒角（`[main] 1 个关键步骤失败`）；validate_full_design 的崩溃发生在 inspect 包装器里，与 build 无关。
- Ana 的 FakeSheet：倒序/正序、按 id 取坐标、fillet 后删旧 id 生成新 id → 核心行为忠实。没有模拟到的：id 连续且按环序；
  无 `_primitives`（`_fresh_position` 恒为 None）；fillet 后其余顶点 id 不变；目标 0.5 µm 内没有相切/采样点。
  所以 **stale/refresh 分支、角度过滤、容差在离线测试里都没被执行到**（见 M1/M2）。

## 2. 发现（按严重度）

### M1 中 — stale 分支可能选错顶点（离线没测到，成功时静默）
`fillet_after_unite` 发现所选 id 失效后：`_refresh_table` **沿用缓存坐标**认旧 id，然后
`pick_fillet_vertex(table, None, …)` **不做角度过滤**，重选的 id **不再核对实时坐标**，并且重选成功时**不打日志**。
我用 scratch 压测（`fillet-mutants/stress_ids.py`，加了 `_primitives.oeditor` 的 FakeSheet）：
- id 不变：66/66，0 次错点；
- 每次 fillet 后全部换成新 id：66/66，0 次错点（新 id 会重新查坐标，安全）；
- **同一批 id 重新分给别的顶点**：done=10、failed=56，**56 次 fillet 落在非目标顶点**。mock 会拒绝这些调用；真实 AEDT 若对错点倒成功，就会悄悄改错几何。

AEDT 是否会复用/重分 id 没有文档。触发概率不高，但后果是"倒在错的顶点上"，正是这次要消除的问题。联机读回的"目标尖角仍在"检查能间接抓到（见 3），所以不阻断重跑。
→ **S1（建议重跑前做，改 build_hfss 几行）**：stale 时打一行 `[fillet] stale id=… → 重读`；`_refresh_table` 对所有 id
重新查坐标（不用 cache），或至少对重选的 id 再做一次 `_fresh_position` 核对；重选时重算 `_vertex_angles`，保留 170° 过滤。

### M2 中 — 离线测试没有守住容差和角度过滤（测试缺口）
在 scratch 副本里做变异：`FILLET_PICK_TOL_UM=2.0` 和 `FILLET_TANGENT_DEG=999`（关掉相切过滤）——
`test_fillet_targets` **都照样 5/5 通过**。原因是 fake sheet 的非目标点都在真顶点两侧约 20 µm 外，0.5 µm 内没有干扰点。
→ 建议 Ana 加一例：在目标 0.2–0.4 µm 处放一个约 179° 的相切点，以及一个比真角更近的共线点；同时加一例 id 重分（同 M1）。不阻断重跑。

### M3 中 — 联机读回能抓"目标没倒"，但不能证明"没有别处被倒"
`test_fillet_live._assert_fillets` 断言：rc==0；日志无 `[fillet]…跳过/未倒/FAILED/异常/失败/找不到`；AEDT 消息无
`cant_blend`；每个非 A/B 目标 0.3·t 内无顶点（尖角消失）；且**任一**顶点距目标≈t（±max(0.05, 0.1t)）。
- 能抓：选错点 → 目标尖角还在 → `sharp` 失败。每个目标只倒一次，所以"倒在错点"必然留下尖角，这条是有效的主防线。
- 不能抓：非目标真角被额外倒圆（例如 stale 重选后倒到邻近另一个角，而目标碰巧也被倒了）；切点只要求"某个方向上有一个点距离≈t"，
  不要求两侧各一个、沿两条边方向。
→ 建议（只改测试）：① 对离线 `true_corners` 里离所有目标 >5 µm 的真角，断言读回里 0.05 µm 内仍有顶点（没被倒圆）；
② 切点要求两侧各一，方向与相邻边一致；③（可选）记录倒角前的顶点数，断言倒角后 = 倒角前 + 已倒数。不阻断重跑，但 ① 很便宜，建议这次就加。

### L1 低 — 夹角未知（None）一律接受；旧的多边形顺序回退已删除
不是正好 2 条边的顶点（unite 后的非流形点、边里取不到 id），以及 `obj.edges` 整体失败时，`_vertex_angles` 返回 {}，
等于不做角度过滤，而且没有告警。0.5 µm 容差 + 取最近，降低了风险。建议 angles 为空或所选点 a=None 时打 WARN。

### L2 低 — 用弦方向算夹角（`--arc` 下边是真圆弧）
我用 JSON segments 核对了 66 个目标：46 个是直线/直线，弦角 = 切线角 = 90°（4 个是 89.94°）；
20 个 Cbit C/D：切线 99.6°，弦 134.5°；10 个 23° 尖角处：切线 31.0°，弦 60.4°。**全部 <170°，不会被误当成相切点。**
目标两两最小间距 5.000 µm。C/D 处 0.5 µm 内只有一个源顶点（离目标 0.0148/0.0212 µm；直线终点与圆弧起点相差约 0.01 µm，
但 `add_polyline_segments` 让每段都从上一段的终点接续，**不会产生 0.036 µm 伪边**——那种小三角已被 export 的 simplify(0.10) 清掉）。
与联机日志 d≈0.01–0.02 µm 一致。单位：model_units=um，目标和坐标都是 µm。

### L3 低 — `_fresh_position` 的边界情况
用的是私有 `obj._primitives.oeditor`（0.26.3 存在）。如果 `GetVertexPosition` 返回空序列而不是抛异常，`fp[0]` 会 IndexError →
被调用处 `except` → `_fail` → exit 2：会大声失败，但剩下的目标不再倒。建议 `len(fp) < 2` 时当作 None。
1e-6 µm 的 stale 阈值没问题（缓存坐标与实时坐标来自同一个 `GetVertexPosition`）。

### 信息 — 契约没有放松（M5 类问题未复发）
容差从 2.0 收紧到 0.5 µm；没选到点、重复 id、异常、fillet 返回 False 都计入 failed → `_fail` → `exit_code_for` = 2；
函数整体异常也被 `_fail`。`fillet_after_unite` 在 cfg 里默认关闭，仍由 CLI/面板显式打开；面板命令带 `--fillet-after-unite`（测试已断言）。

## 3. 读回强度与对象数
- 58 已从交付 JSON 核实：72 个对象 = C_chip 21 个并入地（20 根 unite_with + bus_pf）+ etch_C_chip 1 + Q_chip 40 金属 + 10 负片。
  72 − 21 + 2（两片地面）+ 2（端口面）+ 3（Base_Si、Flip_Si、airbox）= **58** = 55 面 + 3 实体，与 inspect_nobridge（58/3/55）一致。
  计划里的"72"应改称"JSON 对象数"，Ana 的说明是对的。
- 1771 = 58 + 3×571（每座桥 2 个 `AB_*_post` 实体 + 1 个 `AB_*_plate` 面）；实体 3+1142=1145、面 55+571=626；
  与 run2 inspect 的 1771 / 1145 / 626 / n_bridge_like 1713 完全一致。`u10_nb_bridges.json` 的 bridges = 571（主路径 JSON）。
  之前提过的"seeds 合计 461≠571"是**新网表路径**的 seeds 字段问题，与这里无关，旧 JSON 是 571。
- 注意：58/1771 的期望值是由同一次实测反推的（循环论证风险）。它们和 JSON 结构推导一致，所以我接受，但它只证明"没多建/少建对象"，不证明倒角对。

## 4. 回归（scratch venv，QSIM8_RUN_AEDT 未设置，PYTHONDONTWRITEBYTECODE=1）
| 套件 | 结果 |
|---|---|
| test_fillet_targets | 5/5 OK |
| test_fillet_live | 6/6 SKIP（未开联机） |
| 步骤 1：patches_replaced 9 + netlist_contract 6 + render_plan 4 + export_no_modeling 4 + source_butt_join 2 | **25/25 OK** |
| 步骤 2/3：arm_variables 5、u10_replica 6、sample_one_cavity 4、swap_components 3、shared_pipeline 1 | 19 SKIP（符合预期） |
| 旧路径：test_geometry 8、test_bridge_groups 4、test_regressions 15 | 全 OK |
| test_gui_component | rc=1：环境缺 `src/qiskit_metal/qlibrary/level5`（文件 11-19 未改，此前也没纳入）；不是回归 |

- **Ana 的"旧实现必红"属实**：在 `fillet-mutants/out_backup/` 副本里换入 backup（md5 efd3f6e8 = 19:42 版本）→
  reversed 用例 FAIL：done=0、failed=66/66，65 次 fillet 落在非目标顶点；forward 用例仍 OK（符合预期）。修复版 5/5 绿。
- Action 的 `check_pick.py`：修复版 66/66、misplaced 0；backup 版缺 `_vertex_table`，无法运行（不是有效对照，以 Ana 的为准）。
- 文件变动（对照 20:09 表）：20:09 之后只有 `out/build_hfss.py`（22:56）和 4 个新测试文件（23:02–23:04）。
  spec/hygiene/netlist/export_ir/assemble/panel/两份 JSON 的 md5 都不变。

## 5. PF A/B（标记，不阻断）
- **旧 JSON 主路径**（`export_ir.main()` → `u10_nb*.json` → build_hfss，这次联机走的就是这条）：PF T 形接点 A/B 仍在 export 阶段
  由 Shapely **预倒圆**（bus_pf unary_union 后），所以 A/B 不在 `fillet_targets` 里（离线核对：当前 JSON 中 A/B 目标 0 个）。
  66 个地面目标全部是地面缝隙角，不包括 A/B。
- **新网表路径**（`lib/netlist.py` + `render_plan`，目前只能 dry-run，`build()` 不消费）：A/B 是 `pending`、没有预倒圆。
- 所以这次重跑只验证主路径的 66 个地面角；A/B 的最终落点仍待用户决定，不能拿这次结果当 A/B 已解决。

## 6. 重跑前（建议，非硬阻断）
- S1（Action，改 build_hfss）：stale 分支打日志；重读时查实时坐标或对重选 id 再核对；保留角度过滤。`fp` 长度 <2 视为 None。
- S2（Ana，只改测试）：联机读回加"非目标真角未被倒圆"；切点要求两侧各一。离线测试加相切干扰点 + id 重分用例。
- 如果不做 S1/S2 就重跑：仍然安全且有意义；只要 `sharp` 检查绿就说明 66 个目标都倒了，但不能排除额外误倒。

## 7. 联机跑必须看的
1. 先 `QSIM8_LIVE_BRIDGES=0`：rc=0；对象 58/3/55；无 AB_。
2. 日志中 66 行 `[fillet] … -> 顶点 id=… 夹角 … 距目标 … -> OK`：夹角应为 ~90°（46 个，含 89.94°）/ 弦角 ~134.5°（20 个 C/D）/ ~60°（10 个尖角）；
   距目标 ≤0.03 µm；没有 `跳过/未倒/FAILED/重找失败`；如果加了 S1，统计 stale 行数（判断 AEDT 是否改 id）。
3. AEDT 消息里无 `PK_ERROR_cant_blend_vertex`、无 "unclassified"。
4. 读回：66 个目标 0.3·t 内无顶点、≈t 处有切点；（若加了 S2）非目标真角都还在；顶点数增量 = 66。
5. 再跑带桥：rc=0；1771/1145/626；AB_ 1713（post 1142、plate 571）；倒角检查同上。
6. 失败时保留 `qsim8_fillet_live_*/build.log` + `readback.json` 回传；别用 run2/run3 的"OK"行做对照（那些 id 是错配的）。

（提醒：Action 只做步骤 1 范围内的修补；不要据此启动步骤 2/3。）
