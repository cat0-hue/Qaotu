# 18 · `L_c` 实测审计与三处策略统一

> 状态：离线审计 **PASS**；三处策略 **PASS**；G3 **BLOCKED（需内网）**。
> 分支 `param-lc-audit`（基于 `integration-all` `5269f5d`），2026-12-03。
> 默认交付未变：`version: 1`、`variables: {}`、571 座、三份网表哈希。
> 本文只新增，不改 [15](15-contract-v2.md)/[16](16-modeling-inventory.md)/
> [17](17-native-gap-plan.md)；冲突结论以本文实测为准。

## 0. 结论

1. **docs 15 与 docs 16 的冲突，实测站 docs 16。**
   `L_c` 只平移对应单元的 `uN_res`（实例原点、trace/cut 段、短接端特征、
   臂桥种子位置）；**Cbit/Flip/Moat 的实例位置、`local_contours`、`chips`、
   `ports` 和全部 `merged_etches` 逐字节不变**。docs 15 §3.2/§7 的
   “平移 Cbit/Flip/Moat、移动 `local_contours` 合并组”偏大。
   docs 15 §3.2 里“短接端移动”正确，“23° 特征移动”不正确：`tip_23deg`
   固定在耦合窗口右沿，实测不动。
2. **桥座数要区分口径。** 只改 u0 的 `cl`（190/200/240），总线/支节/臂座
   都是 177/224/170，总数 571 不变；十个单元一起 240 时总线 177→175，
   总数 569。docs 16 §6 的 “177→175” 是**全单元**口径，不是单单元平移。
3. **三处 `L_c` 策略已统一。** `build_block`、`validate`、`check_native` 走
   同一门禁：默认拒绝；`NATIVE_L_C_ALLOWED` 为真且轴带
   `l_c.allowed=true` + 非空 `l_c.validated_by` 才放行门禁。放行门禁仍
   不等于支持 `L_c` 轴（轴名/几何支持未实现），三处随后给出同一类
   “轴名不受支持”错误。`NATIVE_L_C_ALLOWED` 保持 `False`。
4. **G3 仍需内网。** 本轮不连 AEDT，不开 `L_c`；G3 的运行时项见 §6。

## 1. 命令与产物

工作树根目录：
`D:\quibte_aotu\qiskit-metal-main\projects\Qaotu\src\out\_verify\worktrees\param-lc-audit`

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu\src\out\_verify\worktrees\param-lc-audit
set PYTHONPATH=%CD%;D:\quibte_aotu\qiskit-metal-main
set PYTHONUTF8=1
set PY=D:\quibte_aotu\qiskit-metal-main\.venv\Scripts\python.exe

rem 基线：u0..u9 全部 200um
%PY% -m Qaotu.src.exporters.export_ir ^
  --units 10 --out Qaotu\src\out\sweep\lc_audit\base.json
```

`PYTHONPATH` 的顺序让工作树的 `Qaotu` 包优先于主树；第二个路径提供
`qiskit_metal`。

四个导出（全部 `--units 10`，其余单元 `200um`）：

| 产物 | `--coupling-lengths` | sha256 | 桥种子/座 |
|:--|:--|:--|--:|
| `base.json` | 缺省（全 200） | `3456f924…ac08b4a` | 57 / 571 |
| `cl190.json` | `190um,200um×9` | `252ba682…2f465590` | 57 / 571 |
| `cl240.json` | `240um,200um×9` | `0bf8fb02…e5176875f` | 57 / 571 |
| `cl240_all.json` | `240um×10`（对照） | `75089a7f…d095be4a` | 57 / 569 |

完整命令：

```bat
rem u0 单独 190 / 240
%PY% -m Qaotu.src.exporters.export_ir --units 10 ^
  --coupling-lengths "190um,200um,200um,200um,200um,200um,200um,200um,200um,200um" ^
  --out Qaotu\src\out\sweep\lc_audit\cl190.json
%PY% -m Qaotu.src.exporters.export_ir --units 10 ^
  --coupling-lengths "240um,200um,200um,200um,200um,200um,200um,200um,200um,200um" ^
  --out Qaotu\src\out\sweep\lc_audit\cl240.json
rem 对照：十个单元同时 240
%PY% -m Qaotu.src.exporters.export_ir --units 10 ^
  --coupling-lengths "240um,240um,240um,240um,240um,240um,240um,240um,240um,240um" ^
  --out Qaotu\src\out\sweep\lc_audit\cl240_all.json
```

逐项 diff 用临时脚本 `Qaotu\src\out\sweep\lc_audit\compare_lc.py`
（在 `sweep/` 下，已 gitignore，不提交）。diff 覆盖顶层键、实例
`pos/segments/sheets/local_contours`、`merged_etches`、`features`、
`bridges.seeds/keepouts/sizes/plan`、`chips/ports/splice`。

## 2. 三值逐项实测

### 2.1 实例位置与臂长（只有 `u0_res` 变）

| 量 | cl=190 | cl=200（基线） | cl=240 |
|:--|--:|--:|--:|
| `u0_res.pos_x_um` | −11459.678 | −11464.678 | −11484.678 |
| `u0_res.arm_length_um` | 848.436673 | 845.936913 | 835.936680 |
| `coupling` 局域 x0/x1 | −95 / +95 | −100 / +100 | −120 / +120 |
| `res_run0` 局域 x0/x1 | +95 / −753.436673 | +100 / −745.936913 | +120 / −715.936680 |
| 短接端全局 x | −11554.678 | −11564.678 | −11604.678 |
| 臂左端中心线全局 x | −12213.114673 | −12210.614913 | −12200.614680 |
| 耦合窗口右沿全局 x | −11364.678 | −11364.678 | −11364.678 |

规律（Δcl = cl − 200）：

- 实例 `pos_x` = 窗口右沿 − cl/2，即移动 **−Δcl/2**。
- 臂长 = 845.936913 − Δcl/4：190 时 +2.5，240 时 −10。
- 短接端全局 x 移动 **−Δcl**（190 时 +10，240 时 −40）。
- 局域臂左端移动 **+3Δcl/4**（190 时 −7.5，240 时 +30）。
- 臂左端**全局**移动 **+Δcl/4**（190 时 −2.5，240 时 +10），右端不动。
  docs 16 §2 的 “臂左端实测 +30 µm” 是局域值；全局是 +10 µm。
- 实例数 41→41；`u1..u9_res` 及全部 Cbit/Flip/Moat 实例逐字节不变。

`features`（每个单元两个 `res_shorted_end_ground` 点）：

| cl | u0 两个特征点 x | 变化 |
|--:|:--|:--|
| 190 | −11554.678（y=−20/−25） | +10 = −Δcl |
| 200 | −11564.678 | — |
| 240 | −11604.678 | −40 = −Δcl |

全部 82 个 feature 记录里，只变化这 2 条；`tip_23deg`（u0..u9，各 1 点）
和 `cbit_gap_CD`（各 2 点）逐字节不变。

### 2.2 `local_contours`：不动

`u0_cbit`（pad 458、etch 1215 点）、`u0_unit`（8 行：Q_pad 1339、
扇环 249/250/250、Q_etch 2099、C1_*_etch 365×3）、`u0_moat`（1025 点）
以及其他 9 个单元的同名行，在 190/200/240 三份导出里**逐字节相同**
（`local_contours` 的规范化哈希一致）。`pos_x_um/pos_y_um/
orientation_deg` 也全部不变。

原因：Cbit 在谐振器末端 `x1+last_extra`，该全局端点在 `L_c` 下不动；
Cbit/Flip/Moat 的位置由 Cbit 端点和 Q 盘圆心决定，与 `cl` 无关。

### 2.3 `sheets`：段数不变，x 坐标整体平移

| 实例 | 片 | 段数 | 变化的段 | 不变字段 |
|:--|:--|--:|--:|:--|
| `u0_res` | `trace_u0_res` | 30 | 30/30（x 全变） | `y`、弧半径、起止角、`ccw` |
| `u0_res` | `cut_u0_res` | 34 | 34/34（x 全变） | 同上 |

局域 x 的三类平移：

- 耦合段左端/短接端帽：**−Δcl/2**（190 时 +5，240 时 −20）；
- 耦合段右端、转弯弧心、竖段：**+Δcl/2**（190 时 −5，240 时 +20）；
- 横臂远端 `xl=x1−arm`：**+3Δcl/4**（190 时 −7.5，240 时 +30）；
- 末臂右端：**+Δcl/2**（全局固定）。

全局 bbox（把实例原点加回去）：

| 片 | cl=190 | cl=200 | cl=240 |
|:--|:--|:--|:--|
| trace | `[-12218.114673, -270, -10864.678, -10]` | `[-12215.614913, -270, -10864.678, -10]` | `[-12205.614680, -270, -10864.678, -10]` |
| cut | `[-12223.114673, -275, -10859.678, -5]` | `[-12220.614913, -275, -10859.678, -5]` | `[-12210.614680, -275, -10859.678, -5]` |

只有 bbox 左沿随臂左端移动；右沿（耦合窗口/末端）不动。其余 10 个实例
的 `sheets` 不变。

### 2.4 `merged_etches`：11 组、20 面全部不动

三份导出（含全单元 240 对照）的 `merged_etches` **逐字节相同**：

| 组 | 面 | 外环点 | bbox 例 |
|:--|--:|--:|:--|
| `etch_C_chip` | 10 | 5,280 | `[-10889.678, -395, 9614.998984, -135]` |
| `etch_Q_chip_u0` | 1 | 1,025 | `[-10985.677999, -440.999999, -10633.678001, -89.000001]` |
| `etch_Q_chip_u9` | 1 | 1,025 | `[9379.000001, -440.999999, 9730.999999, -89.000001]` |

合计 11 组 / 20 面 / 15,530 点；`raw_points=54,340` 也不变。Cbit/Flip/
Moat 的负片本来就在这些合并组里，实例不动，组自然不动。因此 docs 15
§3.2/§7 的“移动合并组”在当前设计下不成立，N13 的 `fallback` 不是
`L_c` 的触发项（仍应保留给其它会移动 `local_contours` 的轴）。

### 2.5 `bridges`：种子 57 不变；单单元改 cl 座数不变

单单元（只改 u0）：

| 量 | cl=190 | cl=200 | cl=240 |
|:--|:--|:--|:--|
| 种子 / 座 | 57 / 571 | 57 / 571 | 57 / 571 |
| 总线座（feed_L/M/R） | 21/135/21 | 21/135/21 | 21/135/21 |
| 支节座 | 224 | 224 | 224 |
| 臂座 | 170 | 170 | 170 |
| u0 臂桥 `s0_um`（run0/2） | −12088.86565 | −12087.61575 | −12082.61565 |
| u0 臂桥 `s0_um`（run1/3） | −11988.86565 | −11987.61575 | −11982.61565 |
| u0 耦合禁区 `x0/x1` | −11554.678 / −11364.678 | −11564.678 / −11364.678 | −11604.678 / −11364.678 |
| `feed_M` 首段区间 | `[-15000, -11614.678]` | `[-15000, -11624.678]` | `[-15000, -11664.678]` |

- 臂座 `s0` 随臂左端重排：190 时 **−1.25 µm**，240 时 **+5 µm**；
  四个 run 同向平移，座数不变。
- `feed_M` 的区间左/右沿随禁区移动，但首段长度仍落在 200 µm pitch 的
  同一取整格，`n=17` 不变。
- 只有 u0 的 1 条 `coupling` keepout 变（`x0_um` 与 `x_range_expanded`）。
  `bridges.sizes`、`mode`、`plan`（默认 null）不变。
- `splice.keepouts` 与 `splice.seed_cs` 是 `bridges` 的镜像，也跟着变；
  `bridges.seeds` 与 `splice.seed_cs` 仍指向同一批 57 个种子。

**对照：十个单元同时 240** → 57 种子 / **569 座**：

- 总线 177→175：两个 `feed_M` 段各少 1 座（`s0=-8900` 的 10→9、
  `s0=6900` 的 10→9），其余 feed_M 段区间缩短但座数不变；
- 支节 224、臂 170 不变；臂桥 `s0` 十个单元一律 +5 µm；
- 10 条 coupling keepout 全部变；`sizes/mode` 不变；
- `splice.keepouts/seed_cs` 同步变。

所以 docs 16 §6 的“总线 177→175”只在**全单元**改 `L_c` 时成立；单单元
`L_c` 轴（native 的典型场景）在 190–240 包络内座数不变，但种子位置/
区间必须用表达式绑定。区间再拉宽或跨多个单元同时改时，座数仍可能变，
`DuplicateAlongLine` 的固定 count 不能依赖“这次实测没变”。

### 2.6 其余块：不动

| 块 | 结论 |
|:--|:--|
| `chips` | 逐字节相同：C `[-30401.4602,-595,30401.4602,313]`、Q `[-14800,-595,14800,313]` |
| `ports` | 逐字节相同（2 条，PF 两端） |
| `hygiene` / `replica_groups` / `derived` / `variables` | 逐字节相同 |
| 顶层 `instances`/`segments` | 仅对应 `uN_res` 变；单单元时只有 `u0_res` |
| 顶层 `features` | 仅 `res_shorted_end_ground` 变；单单元 2 条，全单元 20 条 |
| `splice` | 只有 `keepouts`/`seed_cs` 两组镜像变 |

## 3. 冲突结论（逐条）

| 文档 | 原文/含义 | 实测结论 |
|:--|:--|:--|
| docs 15 §3.2 | `L_c` 平移 Cbit/Flip/Moat | **否**。三者实例与 `local_contours` 逐字节不变 |
| docs 15 §3.2/§7 | `L_c` 移动 `local_contours` 合并组/Q 层/合并面 | **否**。11 组 `merged_etches` 逐字节不变 |
| docs 15 §3.2 | `L_c` 移动短接端 | **是**。`res_shorted_end_ground` 移动 −Δcl（240 时 −40） |
| docs 15 §3.2 | `L_c` 移动 23° 特征 | **否**。`tip_23deg` 在窗口右沿，逐字节不变 |
| docs 15 §3.4 N12/N16 | 特征哈希必须不变 | 对 `res_shorted_end_ground` **不成立**；必须改成“可重算 + 端点一致”或对 `L_c` 轴显式豁免该类 |
| docs 15 §3.4 N13 | 轴移动 `local_contours` 时该组合并组必须 `fallback` | 当前 `L_c` **不触发**；保留给其它轴 |
| docs 15 §3.6 G3 | CS 原点、短接端/23°、合并 fallback、桥座端点、unite/fillet | 合并 fallback 在 `L_c` 下不是必需；其余仍需内网 |
| docs 16 §2 | 200→240 臂左端 +30 µm | 局域 +30，**全局 +10** |
| docs 16 §6 | 总线 177→175 | **全单元** 240 时成立；单单元 u0 240 仍 177 |
| docs 16 §14.1 | docs 15 的 `L_c` 移动范围描述偏大 | **确认** |
| docs 17 §8/O-L1 | 三处导出逐字节比较 `features/chips/merged_etches/bridge seeds` | 本轮完成：190/200/240 + 全单元 240 对照；结论同上 |

doc 15 §1.1/§2.3/§3.4 没有直接写“Cbit 随 `L_c` 平移”的断言；与本次冲突的
是 §3.2 与 §7 的移动范围。§3.6 的 G3 条目需要按上表收缩范围，但**不删除**
内网验收。

## 4. 三处 `L_c` 策略统一

### 4.1 之前的问题

| 实现 | 位置 | 行为 |
|:--|:--|:--|
| `build_block` | `toolbox_metal/native_sweep.py` | 轴名命中 `COUPLING_NAME_RE` 就无条件拒绝，不看 `NATIVE_L_C_ALLOWED` |
| `validate` | 同上 | 先过 `AXIS_PARAM_RE`；`L_c` 不匹配就 `continue`，后面的 `NATIVE_L_C_ALLOWED` 分支**不可达** |
| `check_native` | `out/build_hfss.py` | 无条件拒绝；同样在轴名正则处提前 `continue` |

也就是说，`NATIVE_L_C_ALLOWED` 在旧代码里对 `L_c` 从未实际生效，三份实现
只是“碰巧都拒绝”，没有统一门禁，也没有 `l_c.allowed`/`validated_by` 字段。

### 4.2 现在

两份自包含实现各有一个**逐字相同**的门禁函数：

- `toolbox_metal.native_sweep.l_c_policy_error(param, axis, allowed)`
- `out.build_hfss.native_l_c_policy_error(param, axis, allowed)`

判定顺序：

1. 非耦合轴 → `None`（继续走原有 `arm_i`/`res_length_i` 校验）；
2. `allowed=False` → `"<param>: L_c axis forbidden by default (NATIVE_L_C_ALLOWED=False)"`；
3. 无 `l_c.allowed=true` → `"<param>: L_c conditional axis requires l_c.allowed=true"`；
4. `l_c.validated_by` 为空 → `"<param>: L_c conditional axis requires non-empty l_c.validated_by"`；
5. 全部满足 → `None`，门禁放行，随后三处都因轴名不受支持而拒绝
   （`build_block`: “必须形如 arm_i / res_length_i”；`validate`: “轴名非法”；
   `check_native`: “invalid axis name”）。

`allowed` 的来源：

- `build_block`：`spec.NATIVE_L_C_ALLOWED`；
- `validate`：`spec.NATIVE_L_C_ALLOWED and block.policy.l_c_allowed is True`；
- `check_native`：`block.policy.l_c_allowed is True`（渲染端不 import Qaotu，
  只读网表里的策略声明）。

`build_block` 在块里新增：

```json
"policy": {"l_c_allowed": false}
```

默认导出不写 `native_sweep`，所以这个字段不影响默认字节；只有显式
`--native-sweep` 的块才带。`NATIVE_L_C_ALLOWED` 仍为 `False`。

### 4.3 负向测试矩阵

`tests/test_native_sweep.py::test_l_c_policy_three_way_parity` 对三处同时断言：

| 案例 | spec 开关 | 轴 `l_c` | 三处分类 |
|:--|:--|:--|:--|
| 默认 | False | 无 | `default`（含 `NATIVE_L_C_ALLOWED=False`） |
| 开关开、缺 `allowed` | True | 无 | `missing_allowed` |
| 缺 `validated_by` | True | `{allowed: true}` | `missing_validated_by` |
| 条件齐全但轴不支持 | True | `{allowed: true, validated_by: "O-L1"}` | `unsupported` |

四个案例里 `build_block`、`validate`、`check_native` 的分类**完全一致**；
默认块（`arm_i` 轴）三处都通过。测试用临时修改
`spec.NATIVE_L_C_ALLOWED` 的方式覆盖条件分支，不改变默认值。

## 5. 测试与默认不变

```bat
cd /d D:\quibte_aotu\qiskit-metal-main
set PYTHONPATH=D:\quibte_aotu\qiskit-metal-main\projects\Qaotu\src\out\_verify\worktrees\param-lc-audit;D:\quibte_aotu\qiskit-metal-main
set PYTHONUTF8=1
.venv\Scripts\python.exe projects\Qaotu\src\out\_verify\worktrees\param-lc-audit\Qaotu\src\tests\test_native_sweep.py
rem RESULT: PASS (18 ok, 0 skip)
```

- `test_native_sweep` 18 项全过（含新增的 `test_l_c_policy_three_way_parity`）。
  该套件已注册在 `tests/run_all.py` 的 `SLOW`，无需新增套件。
- 默认交付：u10 `3456f924…ac08b4a`、sample `9ceedf96…`、
  swapped `0de7492a…`；57 种子 / 571 座；`variables: {}`。
- 代码改动只在 opt-in 的 `native_sweep` 路径：`policy` 字段与门禁。
  默认导出/渲染未改。
- 临时产物在 `src/out/sweep/lc_audit/`（gitignore），不进入提交。

## 6. G3 仍需内网的部分

本轮**不开放** `L_c`，以下全部待内网 AEDT 验证：

1. **实例 CS 原点表达式**：`uN_res` 原点随 `cl` 移动 −Δcl/2，CS 原点/对象
   是否在变量更新后保持正确。
2. **短接端特征重算**：`res_shorted_end_ground` 随 −Δcl 移动；必须在变量
   更新后重算并在 unite 后重新倒角，不能只用导出时的绝对 xy。
3. **23° 尖角**：实测全局不动，但要确认变量更新后它仍与总线缝交点一致。
4. **合并负片**：实测 `merged_etches` 不随 `L_c` 动；G3 仍需确认
   `Cbit/Flip/Moat` 的静态合并面在 `uN_res` 移动后不被误伤（不应有 fallback
   触发，但要有断言）。
5. **桥座端点**：单单元 190–240 座数不变，但臂桥 `s0` 随 `cl` 移动
   （240 时 +5 µm）、`feed_M` 区间移动；`check_native_plan` 的完整 footprint
   （x/y/b/c/d、座数、指纹）要在内网两端复查。全单元 240 会 177→175，
   这类区间必须走区间计划或退回逐值导出。
6. **unite/fillet 运行时**：变量更新后 unite 边界、倒角目标、对象存活。
7. **完整 u10**：先在臂长/腔长轴上过 G2，再按 docs 17 的顺序做 `L_c`；
   `L_c` 轴名/几何支持本身也还未实现（门禁放行 ≠ 能建）。

## 7. 后续建议

- 若要真正打开 `L_c` 条件轴，按本实测把 G3 范围收缩为：
  “短接端特征重算 + 桥座位置/座数 + unite/fillet”，不再把
  Cbit/Flip/Moat/`merged_etches` 列为阻塞项；但仍需内网断言语义。
- 文档侧只需在 [16](16-modeling-inventory.md) §6 补一句“177→175 是全单元
  口径”，在 [17](17-native-gap-plan.md) §8 同口径注明；本轮按任务要求
  不修改 15/16/17。
- `L_c` 原生轴实现时，单单元与全单元的座数行为不同，建议默认按“每段座数
  在包络内固定；变了就退回逐值”处理，不把本轮 190–240 的 571 当作合同。
