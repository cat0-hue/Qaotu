# 变更说明（2026-11-24）

本文记录截至 2026-11-24 评审时的主要变化。路径均相对于本仓库根目录。

## 1. 步骤 1 架构

目标是先把「整片网表导出」和「构造式渲染计划」做干净，再在步骤 2 里按网表真正建模。

- **整片网表导出**：`projects/qsim8/lib/netlist.py` 实现 `export_netlist`；`projects/qsim8/export_ir.py` 提供同名 hook `export_netlist`（转调 lib 实现）。新路径是干净导出：不 unary_union 预合并总线+支节，不以绝对 `fillet_targets` 作为倒角契约。
- **构造式渲染计划**：`projects/qsim8/out/build_hfss.py` 中的 `plan_netlist`、`render_plan`、`check_netlist`。计划按 splice 顺序生成：先 subtract，再两两 unite，再沿边倒 1.5 µm（排除 already_radiused），然后才是端口和空气桥。
- **卫生**：`projects/qsim8/lib/hygiene.py` 的 `collapse_pseudo_edges`；阈值集中在 `projects/qsim8/spec.py`：`HYGIENE_COLLAPSE_UM = 0.10`。方法是布尔前伪边坍缩（网表字段 `hygiene.method = preboolean_collapse`），不是在导出端用 simplify/buffer 改源轮廓。约 3.5 µm 的 23° 短边会保留。

根上替换的四项补丁（见 `projects/qsim8/tests/test_patches_replaced.py`）：

1. **PF 支节/总线精确对接**：`level5/purcell_filter.py` 里支节 `y_start` 取总线导体半宽，与总线共边、不重叠。验收见 `projects/qsim8/tests/test_source_butt_join.py`。
2. **新导出路径不再用 Shapely 预倒角**：不以 Shapely 预倒 A/B 角、也不把绝对 `fillet_targets` 当作合同；倒角改为 unite 之后按特征类沿边进行。
3. **种子桥 + DuplicateAlongLine**：网表 `bridges.mode = seed_duplicate_along_line`（seed + 个数 + 节距/区间），渲染计划用种子桥再 `DuplicateAlongLine`，而不是只烤世界坐标点列。
4. **布尔前伪边坍缩**：见上，卫生在布尔运算之前做 false-edge collapse。

**已知缺口**：现有 `out/build_hfss.py` 的 `build()` 仍按旧的烤熟 `data["objects"]` / `data["chips"]` 建模，还不能按新网表构造式建模。这是步骤 2。

## 2. 联机发现的倒角 bug（AEDT 2023.1）

在 AEDT 2023.1、PyAEDT 0.26.3 上确认：`Object3d.vertices` 的返回顺序相对 `vertex_positions` 是反的（`GetVertexIDsFromObject` 结果倒序，而 `vertex_positions` 不倒序）。旧的 `fillet_after_unite` 按同一下标 zip，倒角会打到错误顶点。

修复在 `projects/qsim8/out/build_hfss.py`：

- `_vertex_table`：按真实顶点位置建表，不再把 `vertices` 与 `vertex_positions` 按下标 zip
- `pick_fillet_vertex`：只接受距目标 ≤ `FILLET_PICK_TOL_UM`（0.5 µm）且夹角 < `FILLET_TANGENT_DEG`（170°）的真尖角
- 联机用 `oEditor.GetVertexPosition` 再核对顶点位置
- 若顶点 id 已过期（stale），重读后重选，并用 `print` 记录（`[fillet] stale id=...`；结束时打印 stale 重读次数）

## 3. 新增测试

步骤 1 门禁（设计机，不连 AEDT）：

- `projects/qsim8/tests/test_netlist_contract.py`
- `projects/qsim8/tests/test_source_butt_join.py`
- `projects/qsim8/tests/test_export_no_modeling.py`
- `projects/qsim8/tests/test_render_plan.py`
- `projects/qsim8/tests/test_patches_replaced.py`

倒角测试：

- `projects/qsim8/tests/fillet_check.py`
- `projects/qsim8/tests/test_fillet_targets.py`（9 个 `test_*` 用例）
- `projects/qsim8/tests/test_fillet_live.py` 与 `projects/qsim8/tests/aedt_fillet_readback.py`：仅当 `QSIM8_RUN_AEDT=1` 时运行，否则跳过

步骤 2/3 测试在对应 hook 尚不存在时 skip，不 FAIL（见 `projects/qsim8/tests/arch_hooks.py` 的 `HookSkip` / `HookMissing` 约定）。

## 4. 用户笔记本上的联机结果

- 时间：2026-11-24 23:30–23:39（Asia/Shanghai）
- 环境：AEDT 2023 R1
- 无桥：退出码 0，66/66 倒角成功，58 个对象
- 有桥：退出码 0，1771 个对象，571 座桥板
- Eigenmode Setup1，50 Ω RLC 端口
- 无辐射边界，无约瑟夫森结（JJ），未跑求解

## 未决事项

- PF A/B 倒角落点尚未决定（测试中为 pending，不作为断言）
- 步骤 2、步骤 3 尚未完成
