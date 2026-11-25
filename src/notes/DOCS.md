# 排查文档索引（qsim8）

> 目的：下次遇到问题先查这里，知道哪份是**权威**、哪份只是线索。
> 行号以 2026-11-19 的源码为准；函数名比行号更稳，优先按函数名搜。

## 0. 查询优先级

1. **本仓库 QM 源码**（`src/qiskit_metal/`）——API、参数默认值、调用顺序的唯一权威；
2. **本项目组件/工具**（`src/qlibrary/`、`src/toolbox_metal/`）；
3. **技能**（`.claude/skills/`）——已踩过的坑和正确写法；
4. **PyAEDT / AEDT 官方文档**——外部 API 语义；
5. **网络搜索**——只用来找线索，结论要回到源码/官方帮助验证。

## 1. Qiskit Metal 源码（本仓库）

| 要查什么 | 文件:位置 |
|---|---|
| 组件生命周期 `make()` | [qlibrary/core/base.py:540](../../../src/qiskit_metal/qlibrary/core/base.py#L540) |
| `rebuild()` | [qlibrary/core/base.py:751](../../../src/qiskit_metal/qlibrary/core/base.py#L751) |
| `parse_options()` | [qlibrary/core/base.py:857](../../../src/qiskit_metal/qlibrary/core/base.py#L857) |
| `add_pin()` | [qlibrary/core/base.py:900](../../../src/qiskit_metal/qlibrary/core/base.py#L900) |
| `add_qgeometry()` | [qlibrary/core/base.py:1177](../../../src/qiskit_metal/qlibrary/core/base.py#L1177) |
| 表结构 `ELEMENT_COLUMNS` | [qgeometries/qgeometries_handler.py:88](../../../src/qiskit_metal/qgeometries/qgeometries_handler.py#L88) |
| `connect_pins()` | [designs/design_base.py:385](../../../src/qiskit_metal/designs/design_base.py#L385) |
| 设计 `rebuild()` / `delete_component()` | [designs/design_base.py:542](../../../src/qiskit_metal/designs/design_base.py#L542) / [:613](../../../src/qiskit_metal/designs/design_base.py#L613) |
| FlipChip 芯片定义 | [designs/design_flipchip.py:28](../../../src/qiskit_metal/designs/design_flipchip.py#L28) |
| Ansys 渲染器入口 | [renderers/renderer_ansys_pyaedt/hfss_renderer_aedt.py:133](../../../src/qiskit_metal/renderers/renderer_ansys_pyaedt/hfss_renderer_aedt.py#L133) |
| 渲染器如何遍历表 | [renderer_ansys_pyaedt/pyaedt_base.py:277](../../../src/qiskit_metal/renderers/renderer_ansys_pyaedt/pyaedt_base.py#L277) |

**结论**：渲染器只读 `design.qgeometry.tables` 和 `design.pins`，不认器件；组件负责语义，导出/建模只负责搬运。

## 2. 本项目代码

| 模块 | 作用 | 关键函数 |
|---|---|---|
| [qlibrary/](../../../src/qlibrary/) | 5 个器件 | `PurcellFilter`、`MeanderHanger`、`Cbit`、`FlipUnit`、`QubitMoat` |
| [designs/assemble.py](../assemble.py) | 阵列装配 | `build_array`、`fit_chips` |
| [exporters/export_ir.py](../export_ir.py) | QM → JSON | 端口、倒角目标、桥、23° 倒角 |
| [toolbox_metal/bridges.py](../toolbox_metal/bridges.py) | 桥布局 | `spread`、`bridge_layout`、`resonator_bridges` |
| [toolbox_metal/qm_tables.py](../toolbox_metal/qm_tables.py) | 读 qgeometry 表 | `iterate_rows`、`pin_port_quad` |
| [exporters/export_geometry.py](../exporters/export_geometry.py) | 几何/负片/unite | `export`、`fillet_vertices_at` |
| [out/build_hfss.py](../out/build_hfss.py) | AEDT 建模 | `build_bridges`、`etch_nonmodel_and_mesh`、`_assign_pec_sheets` |
| [spec.py](../spec.py) | 唯一参数源 | `RES_LENGTHS`、`COUPLING_LENGTHS`、`BRIDGE_MODE` |
| [notes/BRIDGE_SPACING.md](BRIDGE_SPACING.md) | 布桥间距方案 | 方案 A `ceil(L/D)` vs 方案 B minimax |

## 3. 技能（已安装）

| 技能 | 什么时候查 |
|---|---|
| [aedt-pyaedt-grpc](../../../.claude/skills/aedt-pyaedt-grpc/SKILL.md) | 材料/边界/non-model/Eigenmode/PEC/`GetVariables` 报错。含"哪些写法静默失败" |
| [qiskit-metal-notes](../../../.claude/skills/qiskit-metal-notes/SKILL.md) | QM API、参数默认值、`add_pin`/`add_qgeometry` 坑；规定"先查源码再回答" |
| [chip-design](../../../.claude/skills/chip-design/SKILL.md) | 从规格到版图、分阶段 DRC、线端终结/桥/倒角规则 |
| [chip-simulation](../../../.claude/skills/chip-simulation/SKILL.md) | 求解器选择、网格收敛、对称性、耦合提取（g/χ/EPR） |
| [tutorial-notebook](../../../.claude/skills/tutorial-notebook/SKILL.md) | 写分析/教程时的结构、执行、图表检查、输出卫生 |
| [fillet](../../../.claude/skills/fillet/SKILL.md) | 倒角半径 1.5 µm 规范、QM/导出/AEDT 方法选择、顺序与夹缝/自交环排错 |

> `qiskit-metal-notes` 的定位表写的是 `D:/h_s_aotu/qm_src/qiskit_metal`（旧源码树）；
> 本仓库是 0.9.0（`src/`），两边 API 有差异，行号要对准当前树。

## 4. PyAEDT / AEDT 官方文档

| 主题 | 链接 |
|---|---|
| gRPC 客户端/服务器条件（客户端也要装 AEDT，但不占 license） | https://aedt.docs.pyansys.com/version/stable/Getting_started/ClientServer.html |
| 社区确认"两边都要装 AEDT" | https://github.com/ansys/pyaedt/discussions/6572 |
| `Desktop(machine=, port=)` API | https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.desktop.Desktop.html |
| `duplicate_along_line` API | https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.modeler.modeler_2d.Modeler2D.duplicate_along_line.html |
| **`DuplicateAlongLine` 的 `Numclones` 含原始对象** | https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v251/en/Subsystems/HFSS3DLayout/Subsystems/HFSS3DLayout%20Scripting/Content/DuplicateAlongLine.htm |
| PyAEDT 源码里的映射（`Numclones:=clones`） | https://github.com/ansys/pyaedt/blob/main/src/ansys/aedt/core/modeler/cad/primitives.py#L3788 |
| 远程启动 gRPC 服务 | `ansysedt.exe -grpcsrv <port>`（Windows） |

## 5. 归档项目文档（旧）

| 文档 | 内容 |
|---|---|
| `D:/quibte_aotu/py/pf_n/WORKFLOW.md` | 单 PF 流程总纲（单位、参数、导出 12 步、建模 17 步） |
| `D:/quibte_aotu/py/DEVLOG.md` | 踩坑清单（弧拟合、布尔、倒角、调长顺序） |
| `D:/quibte_aotu/py/FILLETS-SKILL.md` | 倒角手册（折线/AEDT 顶点/实体/补料） |
| `D:/quibte_aotu/py/PARAMETRIC-NOTES.md` | 参数化说明 |
| `D:/quibte_aotu/pf_steps/README.md` | 四步目录版说明（已归档） |

## 6. 症状 → 先查哪里

| 症状 | 先查 | 结论 |
|---|---|---|
| 桥日志写 N 座，模型只有 N-1 | 本文 §4 + `build_hfss.build_bridges` | AEDT `Numclones` **含原始对象**；传 N-1 只得到 N-1。已改为传 N |
| `Solve inside ... is unset` | aedt skill §1 | PEC 材料自动关 SolveInside，提示无害 |
| `create_box(matname="pec")` 后仍是 vacuum | aedt skill §1 | `matname` 被吞；用 `obj.material_name = "pec"` 回读 |
| `obj.is_non_model = True` 不生效 | aedt skill §2 | 用 `obj.is_model = False` |
| `create_setup` KeyError / InsertSetup None | aedt skill §3 | 设计类型必须是 Eigenmode；`setup_type="Eigenmode"` |
| `AssignPerfectE` 说对象找不到 | aedt skill §4 | unite 后重新取存活对象；raw 一次调用 |
| `GetVariables` 级联失败 | aedt skill §0 | gRPC 下要类级 patch；或禁用 `_check_material` |
| `add_qgeometry` 后几何静默丢失 | qiskit-metal-notes §5 | `kind` 写错只记日志；`TRUE_BOOLS` 只认 7 种写法 |
| `add_pin(width=...)` 宽度被覆盖 | qiskit-metal-notes §5 | `input_as_norm=False` 会用两点距离覆盖 width |
| `etch_Q_chip` 找不到 | 本文 §2 + `build_hfss` | 多比特负片叫 `etch_Q_chip_0..N`；已改为从 JSON 的 subtract 对象取 |
| `GetMeshOpNames` 无此属性 | `check_model.py` | pyaedt 版本差异；已做安全查找 |
| 桥间距 199.04 / 216.7，不是 200 | [toolbox_metal/bridges.py](../toolbox_metal/bridges.py) `spread` | 旧模式 `s=L/n`；现在 `FIXED_PITCH=True`，严格 200，余量分两端 |
| 谐振器上排只有 2 座 | 本文 §4 + `end_clear` | 旧 JSON/旧 build；最新为固定 200 + `end_clear=35`，每排 3 |
| Windows 下 `Activate.ps1` 被拒 | 非项目问题 | ExecutionPolicy Restricted；直接调 `.venv\Scripts\python.exe` |
| 远程驱动另一台 HFSS | §4 ClientServer | 客户端也要装 AEDT（DLL），不占 license；否则用 SSH/作业提交 |

## 7. 外部链接清单（可复制）

```text
https://aedt.docs.pyansys.com/version/stable/Getting_started/ClientServer.html
https://github.com/ansys/pyaedt/discussions/6572
https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.desktop.Desktop.html
https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.modeler.modeler_2d.Modeler2D.duplicate_along_line.html
https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v251/en/Subsystems/HFSS3DLayout/Subsystems/HFSS3DLayout%20Scripting/Content/DuplicateAlongLine.htm
https://github.com/ansys/pyaedt/blob/main/src/ansys/aedt/core/modeler/cad/primitives.py
https://skills.sh/vercel-labs/skills
https://github.com/vercel-labs/skills
```

> 内网机可能打不开外网文档；以 `.claude/skills/aedt-pyaedt-grpc/SKILL.md` 的
> 实测结论和本仓库源码为准。

## 8. 维护规则

解决一个新问题后，按这个格式追加到 §6：

```
症状（一句话） | 先查（文件/链接） | 结论（是否已修到代码）
```

外部文档如果会变，优先记录**函数名 + 官方链接**，不要把整段内容抄进来；
本地源码行号会漂移，写 `文件:函数名` 比纯行号稳。
