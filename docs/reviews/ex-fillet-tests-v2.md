# 倒角测试 v2 复核（Ex，只读）— 2026-11-24 23:4x（Asia/Shanghai）

## 结论：**无阻断项。** 可以按新测试继续联机（先补跑不建桥的 pass A，再跑带桥的 pass B）。
约束遵守：未改任何项目/测试/计划文件；未跑 AEDT；未设 QSIM8_RUN_AEDT；产物都在 `ex-review-scratch/fillet-v2/`。

## 0. 文件变动（注意：不只测试文件）
| 文件 | 时间 | md5 | 说明 |
|---|---|---|---|
| out/build_hfss.py | 23:15:40 | 8f4080e2 | **实现也改了**（Action 落实我上次的 S1），见 §1 |
| tests/test_fillet_targets.py | 23:16:27 | 7a7283f0 | 从 5 例增加到 9 例 |
| tests/fillet_check.py | 23:27:23 | 7dabe696 | |
| tests/test_fillet_live.py | 23:28:03 | c8f8884d | |
| tests/aedt_fillet_readback.py | 23:28:03 | fb3842eb | |
spec / hygiene / netlist / export_ir / assemble / panel / 两份 JSON 的 md5 都没变。
笔记本 pass A 用的是 build_hfss 8f4080e2（与现在相同），但测试文件是旧版：fillet_check 115416d3、test_fillet_live 94ed3d2c、readback a99513d0。
**下一次联机前，要把 23:27/23:28 的三个测试文件同步到笔记本。**

## 1. 有没有放松（a）
- build_hfss 23:15 的改动是**收紧**：
  - stale 时整表实时重读（不再用缓存坐标）；
  - 重选时保留 170° 角度过滤；
  - 重选的 id 再核对实时坐标；
  - `fp` 长度 <2 时当作 None；
  - 打印 stale 次数，夹角未知时打 WARN。
  - 失败计数和 exit 2 不变。
- 我的 id 压测（stable / renumber_fresh / **permute** / 无 _primitives）：在新版上全部 66/66、0 次错点（旧版 permute 是 56 次错点）。
- 测试缺口都补上了。在新测试下跑变异体：
  - 关掉角度过滤 → 红；
  - 容差改成 2 µm → 红；
  - 22:56 版（不扛 permute）→ 红；
  - 19:42 旧版 → 9 例中 5 例红。
- 上次的两条建议**都加了**：
  - 两侧切点各一个，按真实边界解出来的位置比对；
  - 非目标真角 0.1 µm 内仍须有顶点（排除目标附近 t+0.2 µm 的范围）。
  - 原有的 rc==0、日志/AEDT 消息、尖角消失、58/1771 检查都保留。
- 仍然存在（低，非新增）：联机 `_assert_fillets` 对 status≠resolved 的行直接 `continue`。牛顿不收敛的行会变成 not_blendable，在联机里被**静默跳过**；离线的 `test_every_target…` 会抓到。建议联机里也断言"只有 A/B pending，其余都是 resolved"。

## 2. 牛顿求解（b）
- 初值在两条切线夹角的平分线上，距离 r/sin(θ/2)。倒角圆总在小于 180° 的那个楔形里，所以方向正确（凸角、凹角都一样）。
  最多 60 次迭代；Jacobian 奇异时退出，残差 >1e-6 时 **raise ArithmeticError**，不会悄悄返回初值。
  距离用的是到采样折线（只取到两侧真顶点前 0.98 段长）的无符号距离；伸到线段延长线上的根在这里不存在。
- 独立闭式解（23° 尖角，直线 y=−10 + R=34.999 µm 的圆弧）：圆心在直线偏移 ±r 处，且距弧心 R±r。8 个候选中**只有 1 个**
  切点同时落在实际直线段和圆弧段上（外切 R+r）。其余候选离角 0.40/0.43、6.6、29–41 µm，都在线段/弧段之外。
  - 闭式切点 (8997.8036, −10.0) / (8996.8665, −12.6712)，距角 4.7758 / 4.6766 µm；
  - 闭式 vs 读回：最大 **2e-5 µm**；
  - 牛顿 vs 闭式：最大 0.0022 µm（0.5° 采样弦高造成）；牛顿 vs 读回：0.0022。
  - Ana 说的"1e-5 吻合"是闭式解的水平，牛顿本身是 2e-3。不影响结论。
- 全部 132 个切点 vs 读回：最大 **0.0141**、平均 0.0024 µm（与 Ana 的 0.014 一致）。

## 3. 0.05 µm 是否有意义（c）
- 噪声：最大 0.014，余量约 3.5 倍。
- 错误情况都会大幅超出：
  - 直线公式误差 0.59 / 0.68 µm；
  - 另一分支 ≥0.4 µm；
  - 倒错顶点 → 尖角还在，加上切点偏差达微米级。
- 在 passA 读回上做的负对照全部变红：
  - 切点平移 0.06 µm → 红；
  - 90° 角半径 1.4 代替 1.5（切点偏 0.1 µm）→ 红；
  - 目标尖角放回 → 红；
  - 删掉一个非目标真角 → 红（同一点会报两次，是 corners 重复，属外观问题）。
- 新的 `_assert_fillets` 跑在 passA 读回 + 日志上：**PASS**（66 OK，`stale 重读 0 次`，非目标真角 178 个全在）。

## 4. Eigenmode + setup + 集总 RLC（d）
- 面板 `DEFAULT_BUILD` 是 port_termination=lumped_rlc、solve=True。离线新增的 `test_live_command_matches_panel_default` 通过；它去掉机器相关项后，按排序比较命令。
- build_hfss：`--solve` → `solution_type=Eigenmode`，建 Setup1；端口 sheet 保留，赋 50 Ω 并联集总 RLC，这在 Eigenmode 下是合理的。
  不加 `--solve` 时是 DrivenModal（上一轮 pass A 就是这种）。
- 断言**读的是 AEDT**：readback 新增 `hfss.solution_type`、`hfss.setup_names`、`hfss.boundaries`（名字和类型），不是只查命令字符串。
  端口名 Port_pf_p1/p2 与 JSON 一致；类型判断用 `"RLC" in type`，宽松但方向是"可能误红"，不会误绿。
- **`--solve` 不会求解**：全文没有 analyze 调用，只设 Eigenmode + 建 Setup1。耗时基本不变，不会跑几十分钟。
  代码注释提到同名 Setup1 已存在时 create_setup 可能弹窗或久等，所以用 `--fresh` 新工程（命令里已有）。
- 面板默认是 aedt_version=2024.2、project_dir=D:\hch\aedt_work，这两项被当作机器项去掉了。笔记本必须设 `QSIM8_AEDT_VERSION=2023.1`（及工程目录）。
- passA 的旧读回没有 solution_type，所以新的 `test_live_nobridge_object_counts_58`（内含 eigen 断言）在旧数据上会红。**必须重跑 pass A 才能出结论**。

## 5. 回归（e）
- 离线倒角测试 9/9 OK；联机文件里 1 OK（命令对照）+ 6 SKIP。
- 步骤 1：25/25 OK。步骤 2/3：19 SKIP。旧路径：geometry 8、bridge_groups 4、regressions 15，全部 OK。

## 6. 给 Q 的联机要点
1. 同步三个新测试文件；设 `QSIM8_AEDT_VERSION=2023.1`；先跑 `QSIM8_LIVE_BRIDGES=0`。
2. 期望：
   - rc=0；
   - 66 行 OK，`stale 重读 N 次`（上次是 0）；
   - Eigenmode、Setup1、2 个 RLC 端口；
   - 58/3/55；
   - 切点偏差 ≤0.05（预期约 0.014）；
   - 非目标角全在。
3. pass A 全绿后再跑带桥：1771/1145/626，AB_ 1713。
（提醒：Action 只做步骤 1 范围；不要据此启动步骤 2/3。）
