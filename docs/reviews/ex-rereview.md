# qsim8 复审报告（核对 Action 声称的修复）

审查人：Ex（只读；未改用户代码，也未改 `ex-review.md` / `action-fixes.md` / Find 笔记）  
日期：2026-11-24 10:51（Asia/Shanghai，CST，UTC+8）  
对象：`/workspace/qsim8-review/projects/qsim8/` 与 `/workspace/qsim8-review/level5/`  
对照：首轮报告 `/workspace/qsim8-review/ex-review.md`；Action 自述 `/workspace/qsim8-review/action-fixes.md`（只作线索，数字均重新测量）

---

## 1. 结论

**总体判断：尚不能交给用户，须先修 M2 新回归。**

C1 与 M1、M3、M4、M5、M6，以及用户已确认的五项设计决定，均已在当前代码、导出 JSON 和文档中独立核实。夹缝是真实几何修复，不是只放宽测试：合并后 `etch_C_chip.minimum_clearance = 1.047838 µm`（文档四舍五入为 1.048 µm），最短边同样是 1.047838 µm，已无亚微米退化边；旧几何的 0.035945 µm 在新断言 `> 1.0` 下会失败。衬底已统一为 500 µm，腔长已按该厚度重算，文档哈希与桥数与当前导出一致（571 座），无 tkinter 时可进文字菜单，建模失败会非 0 退出，`PurcellFilter.make()` 会跟随摆放。

但 M2 只做到「已经是多行列表时，第二次写入仍能 compile」，**没有覆盖当前 `spec.py` 的单行写法**。`COUPLING_LENGTHS` 的新正则在官方默认文件 `COUPLING_LENGTHS = ["200um"] * 10` 上会跨过行内的 `]`，一直吃到后面 `TARGET_FREQS` 的闭合括号。对当前 `spec.py` 做一次「写入 spec.py」（即便参数不变）会**静默删掉** `TARGET_FREQ_LO`、`TARGET_FREQ_HI`、`TARGET_FREQS` 及中间注释；`compile` 仍然通过，`write_spec` 会把坏文件写盘。新增回归测试是假绿的，测不到这件事。

因此：**几何与建模侧的原严重/较大项已经修好，但 GUI 写回参数源仍不能交付。** 修掉该正则并补上「从当前默认 `spec.py` 写一次后，频率计划常量仍在」的断言后，才建议交给用户。

一句话总评：**夹缝、衬底、桥数和建模退出码已经对上，但「写入 spec.py」会删掉目标频率，还不能交。**

---

## 2. 审查范围与限制

- 只读核对当前源码、文档和 `out/u10_nb.json`、`out/u10_nb_bridges.json`（JSON 的 `meta.created` 为 `2026-11-24T10:40:27`）。
- 环境：`PYTHONDONTWRITEBYTECODE=1`，`QISKIT_METAL_HEADLESS=1`，`MPLBACKEND=Agg`；临时 venv + `ex-review-scratch/qm-src`（其 `qlibrary/level5` 指向 canonical `level5/`）。未写入 `projects/qsim8/`、`level5/` 或 `/workspace/qiskit-metal`。`render_spec` 只在内存里对副本渲染，没有调用 `write_spec` 写盘。
- 未跑真实 AEDT / Ansys。`build_hfss.py --check` / `--dry-run` 已跑。
- `tests/test_gui_component.py` 仍写死 `parents[3]/src/qiskit_metal/qlibrary/level5`（`/workspace/qsim8-review/src/...` 不存在），与首轮一样无法在本包布局下运行，不视为本轮新回归。
- 未重新从源码导出一份对照 JSON。桥数、间隙、哈希均对**磁盘上现有导出**独立测量；与 Action 给出的 SHA256 / 大小一致。因此「源码再导一遍是否逐字节相同」未另证，但几何修复本身可由现有 JSON 与测试证明。

---

## 3. 逐项核实 C1、M1–M6

### C1. 合并负片夹缝 / 测试单位 —— **已修好**

- **几何是真修，不是只放宽测试。** 用 Shapely 对当前两份 JSON 的 `etch_C_chip` 测量（坐标单位就是 µm，不再乘 1000）：

  | 文件 | `minimum_clearance` (µm) | 顶点数 | 面积 (µm²) |
  |:--|--:|--:|--:|
  | `out/u10_nb.json` | **1.047837850051** | 3069 | 2,898,853.193164 |
  | `out/u10_nb_bridges.json` | **1.047837850051** | 3069 | 2,898,853.193164 |

  最短边就是这条 1.047838 µm 的边，端点 `[-6278.6316, -394.9099] → [-6279.6756, -394.9995]`（Cbit 角附近 y≈−395）。边长 &lt; 0.10 µm 的 0 条，&lt; 1.0 µm 的 0 条，&lt; 1.05 µm 的仅上述 1 条。两份 JSON 的对象均 valid。

- **若只改测试、不改几何，新断言过不了。** 首轮测得旧几何为 0.035945 µm。当前测试（`tests/test_regressions.py` 第 97–108 行）断言 `pg.minimum_clearance > 1.0`，注释写明「坐标单位就是 µm，不要再乘 1000」。旧值 0.036 &lt; 1.0，必失败。本次 `test_etch_no_sliver` 通过，是因为几何已经变了。

- **导出端改动与文档一致。** `export_ir.py` 第 393–407 行把 `etch_C_chip` 的简化容差设为 `_ETCH_SIMPLIFY_UM = 0.10`（原先 0.02），并说明目的是清掉 Cbit C/D 角上约 0.036 µm 的微小三角。其余对象仍用 0.02 µm simplify。Cbit 组件本身仍保留 C/D 尖角给建模端倒角：`test_cbit_neck_fillet_applied` 通过。

- **文档不再用被放大的 35.945。** `VARIABLES.md` 写 1.048 µm，`README.md` / `ARCHITECTURE.md` 写 `minimum_clearance > 1 µm` 与 `simplify(0.10)`，与实测 1.047838（四舍五入 1.048）相符。

### M1. 衬底 500 µm + 重算腔长 —— **已修好**

- `lib/design_resonator.py`：`H_UM = 500.0`（第 15 行）。
- `lib/constants.py`：`SUBSTRATE_THICKNESS = "500um"`（第 7 行）。
- `assemble.py` 第 123–125 行：创建 `DesignFlipChip` 后立即把 `C_chip.size_z` 设为 `"-500um"`、`Q_chip.size_z` 设为 `"500um"`，不再沿用 Metal 默认 ±280 µm。
- 当前两份 JSON：`C_chip.substrate = {z0_um: -500.0, dz_um: 500.0}`，`Q_chip.substrate = {z0_um: 14.0, dz_um: 500.0}`，`Q_chip.z_um = 14.0`。
- `out/build_hfss.py`：`chip_thickness_um()`（第 98–106 行）优先读 JSON 的 `dz_um`，缺省 500；`main()` 第 2067–2068 行 `setdefault` 到 `substrate_t` / `flip_substrate_t`。`--substrate` 只是开关（`store_true`），不再在 JSON 为 500 时悄悄建成另一种厚度。正式衬底路径（第 1734–1765 行）用的就是这两个值。

- **腔长已按 500 µm 公式重算，且与 `spec.py` / 文档一致。** 当前

  `RES_LENGTHS = 4.247899, 4.221098, 4.194633, 4.168499, 4.142687, 4.117194, 4.092012, 4.067137, 4.042562, 4.018282` mm。

  用当前 `length_for` / `freq_for_length`（`H_UM=500`）对 10 个目标频率 7.000000–7.400000 GHz 反算：公式腔长与 `spec.py` 到 1e-6 mm 对齐；反算频率与 `VARIABLES.md` 表完全一致（u0 为 6.999999，u9 为 7.400001，其余与目标相同）。相对旧 280 µm 公式，新腔长缩短 0.263–0.278 µm（u0 短 0.278，u9 短 0.263），与文档「约短 0.26–0.28 µm」相符。

### M2. GUI「写入 spec.py」第二次保存 —— **未修好，并引入新回归（仍为较大）**

- 正则已改成与 `RES_LENGTHS` 类似的多行形式：`out/panel.py` 第 459 行

  `r"(?ms)^COUPLING_LENGTHS = \[.*?\n[ \t]*\][^\n]*$"`。

  对**已经是多行列表**的文本，第二次 `render_spec` 可以 compile，值不变。`test_panel_command_builder` 第 249–258 行测的是这条路径，测试本身通过。

- **当前官方 `spec.py` 第 22 行仍是单行** `COUPLING_LENGTHS = ["200um"] * 10`。该正则要求 `]` 前必须有换行，因此会跳过同一行里的 `]`，非贪婪匹配一直延伸到后面 `TARGET_FREQS = [ ... ]` 的闭合括号。

- **独立复现（只读，未写盘）：** 用当前 `spec.py` 调用 `render_spec`：
  - 第一次就能 compile，但命名空间里**没有** `TARGET_FREQS`、`TARGET_FREQ_LO`、`TARGET_FREQ_HI`；`COUPLING_LENGTHS` 已被写成多行。
  - 即便 state 用官方默认（10 单元、腔长与耦合都不改），第一次写入同样删掉这三项。
  - 第二次在已残缺的文本上仍能 compile，频率计划不会自行恢复。
  - `write_spec`（第 488–496 行）只在写盘前 `compile`。这次坏结果能通过语法检查，**会覆盖 `spec.py`**。原先第二次失败时，`compile` 会拦住写盘；现在第一次就会写出坏文件，比首轮更危险。
  - `even_target_freqs()` 运行时会引用已删除的 `TARGET_FREQ_LO` / `TARGET_FREQ_HI`，随后 `NameError`。`table()` 等若读 `TARGET_FREQS` 也会坏。

- 回归测试是假绿：它断言 UNITS / RES_LENGTHS / COUPLING_LENGTHS / BRIDGES，**不断言频率计划常量是否还在**。

- **须修：** 正则应同时覆盖单行 `= [...]` 与多行列表，且不能跨越到下一个赋值；测试必须用**当前默认 `spec.py` 文本**渲染一次，并断言 `TARGET_FREQ_LO` / `TARGET_FREQ_HI` / `TARGET_FREQS` 仍在且值正确，然后再渲染第二次。

### M3. 文档 / 桥数 / 哈希 —— **已修好**

独立计算当前文件：

| 文件 | 大小 (B) | SHA256 | 对象 / 端口 / 桥 |
|:--|--:|:--|--:|
| `out/u10_nb.json` | 5,736,820 | `321BE651C0FB2F673AAB5F048628F52726E61DF6C4909E4B2CC1ED5B8E9AE9C2` | 72 / 2 / 0 |
| `out/u10_nb_bridges.json` | 5,895,969 | `32AAF094F262909F9607E3F480F5AE0A365EC87DC29ED27849B248BC974D3F60` | 72 / 2 / **571** |
| `out/build_hfss.py` | 97,699 | `27486FC375EA18D70187FD159852B512E87836D16CDD0ED9B7142427606E71D0` | — |
| `out/check_model.py` | 8,219 | `0E825B4A46255542D6105D3221A4CFCC5F07370084ECC4759F4F7704CB5A8553` | — |

与 `VARIABLES.md` 第 79–92 行及 README「当前 571 座（exact）」完全一致。首轮磁盘上的 569 座已被这次导出替换，文档不再沿用 569，也不再出现被单位错误放大的 35.945。

`tests/test_bridge_groups.py` 已去掉写死的 473 座断言；exact 模式只断言座数 &gt; 0，本次运行打印「exact 模式：571 座（无模板复制）」，另有 57 个 seed group、0 个单座，与 README 表一致。

### M4. 无 tkinter 时 panel 可导入 —— **已修好**

- `ScrollTable` 已放到 `if HAVE_TK:` 内（`out/panel.py` 第 509 行起）。本机无 tkinter。
- 直接 `import`：`HAVE_TK is False`，存在 `text_menu`，不存在 `ScrollTable`（类体不会在 import 时碰 `ttk.Frame`）。
- `python projects/qsim8/out/panel.py --selftest` → `SELFTEST OK`，退出码 0。
- 向 `panel.py` 传入 `0` 回车：打印「没有 tkinter，改用文字菜单。」，文字菜单标题与 1–6 / 0 选项出现，选 0 后退出码 0。不再在 class body 崩溃。
- `test_panel_imports_without_tkinter` 通过（子进程屏蔽 tkinter）。

### M5. `build_hfss.py` 关键失败须非 0 退出 —— **已修好**（控制流；未连 AEDT）

- `build()` 收集 `failures`，unite / 倒角 / 衬底 / 空气盒 / 求解设置失败走 `_fail()`（约第 1471–1473、1612、1618、1636、1665、1673、1692–1695、1749、1765、1786、1864 行）。
- `main()` 第 2095–2100 行：若有失败则打印并 `return exit_code_for(failures)`；`exit_code_for`（第 125–127 行）在非空时返回 2，否则 0。
- 独立检查 `test_build_hfss_helpers`：空列表退出 0，`["[unite] FAILED"]` 退出 2；测试通过。
- 真实 unite / 倒角在 AEDT 里是否会失败，本环境仍无法实测；能确认的是「失败后不再默默 exit 0」。

### M6. `PurcellFilter` 摆放变换 —— **已修好**

- `level5/purcell_filter.py` 第 232–243 行：在 `add_qgeometry` / `add_pin` 之前按 `pos_x` / `pos_y` / `orientation` 做 `draw.rotate` + `draw.translate`，几何和 pins 都走 `_place`。
- `test_purcell_filter_follows_placement` 用位移 `(200, -50) µm` 断言包围盒跟随移动，本次通过。结合首轮已核对的「`add_qgeometry` 不会自动套用 pose」，这是组件自己做变换，不是依赖 Metal 隐式行为。

---

## 4. 用户已确认事项

1. **衬底统一 500 µm，并重算 `RES_LENGTHS`。** 属实，见 M1。源码、`DesignFlipChip.size_z`、JSON `dz_um`、建模默认与腔长公式已对齐。
2. **本轮只扫腔频和 Qc，不加集总 JJ 电感。** 属实。在 `build_hfss.py` / `spec.py` / `export_ir.py` 中未发现 lumped JJ / Josephson 电感路径；端口仍是 50 Ω 集总 RLC（`test_ports_are_50ohm` 通过）。缺席是有意的，本轮不视为缺陷。
3. **支节金属宽度按代码/导出为 20 µm，文档已对齐。** 属实。`PurcellFilter` 默认 `w_stub="20um"`，文档明确「不是总线半宽 `w/2`」。`VARIABLES.md` 写 `w_stub = 20 µm`，`ARCHITECTURE.md` 已改。对合并后 `bus_pf` 做剖面：出现大量 20.0 µm 宽的支节段（约 900 处）和 10.0 µm 的总线段（`BUS_WIDTH=10`，不是旧的支节 `w/2=10` 误说）。
4. **官方空气盒路径仍不加辐射边界。** 属实。`cfg.get("airbox")` 路径（第 1768–1786 行）只建真空盒，注释与打印均为「不加边界」；`--airbox` 帮助为「建真空盒（不加辐射边界，默认不建）」。`main()` 把旧参数 `with_airbox=False` 写死。死分支 `if with_airbox:`（第 1714–1725 行）仍调用 `assign_radiation_boundary_to_objects`，官方入口走不到；与用户决定一致，建议以后删掉以免误用（属建议项，不是本轮必须修）。
5. **会话收尾按 Find 建议。** 属实。`release_kwargs(False) → close_projects=False, close_desktop=False`；`True → True, True`。唯一调用是第 120 行 `hfss.release_desktop(**release_kwargs(close_desktop))`，没有裸 `release_desktop()`。`--close-desktop` 开关存在；`main()` 的 `finally` 调用 `release_session`。`test_build_hfss_helpers` 覆盖了这两种 kwargs。

---

## 5. 测试记录

均在 `/workspace/qsim8-review`，`PYTHONPATH=ex-review-scratch/qm-src:/workspace/qsim8-review`，未连 AEDT。

| 命令 | 结果 |
|:--|:--|
| `projects/qsim8/tests/test_geometry.py` | RESULT: PASS（8/8），退出码 0 |
| `projects/qsim8/tests/test_bridge_groups.py` | RESULT: PASS（4/4），exact 模式打印 **571** 座，退出码 0 |
| `projects/qsim8/tests/test_regressions.py` | RESULT: PASS（14/14，含新增 3 项），退出码 0。其中 `test_panel_command_builder` 为假绿，见 M2 |
| `projects/qsim8/out/panel.py --selftest` | SELFTEST OK，退出码 0 |
| 无 tkinter 启动 `out/panel.py` 并选 0 退出 | 文字菜单出现，退出码 0 |
| `out/build_hfss.py --json out/u10_nb.json --check` | `[check] JSON ok: 72 objects, 2 ports`，退出码 0 |
| 同上 `--dry-run` | 打印建模计划，未连 AEDT，退出码 0 |
| `out/u10_nb_bridges.json --check` | `[check] JSON ok: 72 objects, 2 ports`，退出码 0 |
| `tests/test_gui_component.py` | 退出码 1：组件目录写死为不存在的 monorepo 路径。与首轮相同，本包无法核实 |

---

## 6. 较小项抽查与本轮新问题

本轮不扩大成完整架构重审。抽查首轮较小/建议项：

| 项 | 现状 |
|:--|:--|
| N1 `_fillet_polyline` 钳位后仍用原 `radius` 采样 | **仍在**（`hanger_resonator.py` 第 62–84 行，`center + radius * (cos, sin)`） |
| N2 `data["etches"]` 单位仍是 mm | **仍在**（`cut_u0_res` 首点 `[-11.3889, -0.005]`） |
| N3 `assemble.py` 文档/默认仍是 8 比特、`unit_pitch="1.6mm"`、`pf_l_bus="3000um"` | **仍在**（第 2、96–107 行） |
| N4 文档过时 | **部分已修**：README「窗口有四页」；PF 改为短接、`w_stub` 20 µm。`MeanderHanger` 默认 `termination="open"` 但 `ground_short=True` 等旧述仍在 |
| N5 `COUPLING_LENGTHS = ["200um"] * 10` 未改成 `* UNITS` | **仍在**；且正是 M2 新回归的触发形态 |
| N6 `mirror_component_x` 不更新 pins | 未在本轮看到修复 |
| N7 `test_gui_component` 路径、`--fillet-after-unite` 帮助仍写「1 µm」等 | 仍在 |
| N8 会话收尾 | **已按用户确认修好**，见第 4 节第 5 项 |
| 死分支空气盒带辐射边界 | 仍在，官方路径不用 |

**本轮新的必须修复只有 M2 正则过匹配。** 未发现衬底/间隙/哈希方面的新错误。测试套件本身全绿，但 M2 相关断言不够，不能当作写回功能已安全的证据。

---

## 7. 严重性计数

就「当前是否还能拦住交付」而言：

| 级别 | 数量 | 说明 |
|---|---|:--|
| 严重 (critical) | 0 | 原 C1 已修 |
| 较大 (major) | 1 | M2：从官方默认 `spec.py` 写回会删掉目标频率，测试假绿 |
| 较小 (minor) | 若干仍在 | 见第 6 节，不是本轮交门槛 |
| 建议 (nit) | 若干仍在 | 死分支辐射边界等 |

阻塞交付的是 **M2**。C1、M1、M3–M6 不再构成门槛。

---

## 8. 仍无法核实

- 未跑真实 AEDT，unite / 倒角 / 网格 / Eigenmode / 空气桥实体、以及失败退出码在真建模中的表现，均未实测。
- 未从当前源码再导出一份临时 JSON 做逐字节对照；现有导出的哈希、桥数、间隙已独立测量，并与文档一致。
- `test_gui_component.py` 依赖的 monorepo `src/qiskit_metal/.../level5` 与 MetalGUI / PySide6 仍不在本包中。
- 压缩包仍无参考实现 `purcell_hfss.py` / `Pi_all.aedt`；支节 20 µm 已按代码与导出几何核实，无法再对原文。

---

## 9. 建议的下一步（供主持 / Q）

1. 先修 `panel.render_spec` 的 `COUPLING_LENGTHS` 正则，避免从单行 `["200um"] * 10` 吞掉后续赋值；用当前默认 `spec.py` 加回归（频率计划常量必须保留，第二次写入仍 compile）。
2. 修完后不必重做完整架构审查；复核 M2 即可。C1 / 衬底 / 哈希无需因 M2 而重导，除非写回流程又改了 `spec.py` 里的几何参数。

---

## 补记：M2 复核（2026-11-24 11:00，Asia/Shanghai，CST，UTC+8）

**结论：M2 已修好。可以交给用户。** 本轮只复核写回路径，未重测间隙 / 衬底 / 哈希（当前 `spec.py` 仍是 10:35 那份几何参数，官方默认仍为单行 `COUPLING_LENGTHS = ["200um"] * 10`）。首轮留下的较小项与建议项仍在，但不构成交门槛。

### 证据

- 实际模式在 `out/panel.py` 第 445–452、467–481 行：`_list_assign_pattern(name)` 为 `(?ms)^NAME = \[.*?\][^\n]*$`，用于 `RES_LENGTHS`、`COUPLING_LENGTHS`、`TARGET_FREQS`。非贪婪 `.*?` 在**第一个** `]` 处结束；不再要求 `]` 前必须有换行。
- 对当前默认 `spec.py` 独立量匹配范围（只读，未写盘）：
  - `COUPLING_LENGTHS` 整段匹配就是 `COUPLING_LENGTHS = ["200um"] * 10`，第一个 `]` 之后仅剩 ` * 10`，未进入 `TARGET_FREQ_*`。
  - `RES_LENGTHS`、`TARGET_FREQS` 的匹配止于各自列表的第一个 `]` 及同行注释，其后的 `TARGET_QC` / `even_target_freqs` 仍在。
- 用当前默认文本在内存里 `render_spec`：
  - 参数不变时，写一次、再写一次都能 compile；`TARGET_FREQ_LO=7.0`、`TARGET_FREQ_HI=7.4`、`TARGET_FREQS` 十元列表与原文一致，腔长与耦合长度也保持原值。第一次写回只是把耦合列表展开成多行，频率计划注释与赋值都还在。
  - 改成 2 比特写回（腔长 4.2/4.1 mm、耦合 200/210 µm）一次及二次后，`LO/HI` 仍为 7.0/7.4，`TARGET_FREQS == [7.0, 7.4]`。
  - 把官方单行先改成多行列表再渲染，三个频率计划名字仍然正确。同行尾注释不会让匹配跨到下一赋值。
- 测试不再是假绿：`test_render_spec_keeps_freq_plan_on_default_spec` 读取**当前** `spec.py`，并断言 `COUPLING_LENGTHS` 仍是单行，然后按文件自身的值渲染一次、再渲染一次，断言三个名字的值与原文相同；另覆盖已是多行的耦合列表。`test_panel_command_builder` 在 2 比特写回的第一次和第二次都断言 `LO/HI` 仍为 7.0/7.4 且 `TARGET_FREQS == [7.0, 7.4]`。
- 实测：上述两项单独运行通过；`tests/test_regressions.py` **RESULT: PASS（15/15）**，退出码 0。未调用 `write_spec` 写真实 `spec.py`，未跑 AEDT。

未发现写回路径上的新必须修复项。若列表元素里将来出现 `]`，该非贪婪模式会提前结束，当前官方列表没有这种写法，不构成交付门槛。
