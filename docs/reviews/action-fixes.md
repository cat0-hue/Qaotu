# qsim8 Ex 审查修复说明（C1、M1–M6）

日期：2026-11-24（Asia/Shanghai）  
范围：只改共享电脑副本 `/workspace/qsim8-review/projects/qsim8/` 与 `/workspace/qsim8-review/level5/`。未改附件目录，未改 `ex-review.md`，未跑真实 AEDT。

用户已确认的设计决定均已落实：

1. 衬底统一为 500 µm（对齐 Pi_all / 工程 B），并按新厚度重算 `RES_LENGTHS`。
2. 这一轮只扫腔频和 Qc，未加集总 JJ 电感。
3. 支节金属宽度按代码和导出为 20 µm；文档里原先写 `w/2=10 µm` 的地方已改成与代码一致。
4. 官方空气盒路径仍不加辐射边界，未打开死分支里的辐射。
5. 会话收尾按 Find 建议：交互式 `release_desktop(close_projects=False, close_desktop=False)`；批处理加 `--close-desktop` 后为 `True, True`。没有调用会关掉整个桌面的裸 `release_desktop()`。

## 各问题的处理

### C1 合并后 etch 夹缝 / 测试单位错误

根因不是 36 nm 宽的走廊，而是 Cbit C/D 角上边长约 0.036 µm 的微小三角。`Polygon.minimum_clearance` 等于这条最短边。原先 `simplify(0.02)` 小于该三角形的高（约 0.031 µm），退化边会留下来。测试又把已经是 µm 的值乘了 1000，并把阈值写成 0.001（1 nm），于是把 0.036 µm 误报成 35.9 µm。

处理：把 `export_ir.py` 里对 `etch_C_chip` 的简化容差提高到 0.10 µm（仍保留约 3.5 µm 的 23° 短边）。测试改为按真实 µm 断言 `minimum_clearance > 1.0`，不再乘 1000。重新导出后实测 **1.048 µm**，断言通过。没有只放宽测试。

### M1 衬底 500 µm

- `lib/design_resonator.py`：`H_UM = 500.0`
- `lib/constants.py`：新增 `SUBSTRATE_THICKNESS = "500um"`
- `assemble.py`：创建 `DesignFlipChip` 后立刻把 `C_chip.size_z` 设为 `-500um`、`Q_chip.size_z` 设为 `500um`，不再沿用 Metal 默认 ±280 µm
- `spec.py`：按 `H_UM=500` 和原 `TARGET_FREQS` 重算 `RES_LENGTHS`（相对旧 280 µm 公式约短 0.26–0.28 µm，因为 CPW 有效介电在此厚度已经饱和）
- `out/build_hfss.py`：优先读导出 JSON 的 `chips.*.substrate.dz_um`，缺省仍为 500 µm

新导出 JSON 里 `C_chip` / `Q_chip` 的 `dz_um` 均为 500.0。腔长反算频率仍与目标频率对齐（约 7.000–7.400 GHz）。

### M2 GUI「写入 spec.py」第二次失败 / 单行过匹配

首轮把 `COUPLING_LENGTHS` 正则改成与当时 `RES_LENGTHS` 一样的「`]` 前必须有换行」写法。这对已经多行的列表有效，但官方默认 `spec.py` 仍是单行 `COUPLING_LENGTHS = ["200um"] * 10`。第一次写回就会跨过行内的 `]`，一直吃到后面 `TARGET_FREQS` 的闭合括号，静默删掉 `TARGET_FREQ_LO` / `TARGET_FREQ_HI` / `TARGET_FREQS`；`compile` 仍通过，`write_spec` 会把坏文件写盘。当时的「渲染两次」测试用的是已经多行的结果，不断言频率计划常量，所以是假绿。Ex 复审指出了这一点。

本轮修正：抽出 `_list_assign_pattern(name)`，按 `(?ms)^NAME = \[.*?\][^\n]*$` 匹配，单行和多行都在**第一个** `]` 处结束，不会跨到下一个赋值。`RES_LENGTHS`、`COUPLING_LENGTHS`、`TARGET_FREQS` 都改用这一条，避免同类漏洞。没有改 `spec.py` 里的几何参数，也没有重导 JSON。

回归：新增 `test_render_spec_keeps_freq_plan_on_default_spec`，必须用当前默认 `spec.py`（并断言 `COUPLING_LENGTHS` 仍是单行），按文件自身的值渲染一次后，三个频率计划名字仍在且值与原文一致，再渲染第二次仍可 compile。同一用例还覆盖已经多行的 `COUPLING_LENGTHS`。`test_panel_command_builder` 在改成 2 比特写回时，也改为断言 `TARGET_FREQ_LO` / `HI` 仍为 7.0 / 7.4，且 `TARGET_FREQS == [7.0, 7.4]`。

### M3 文档哈希 / 桥数 / 过期座数断言

审查当时磁盘上的带桥 JSON 是 569 座；按当前源码重新导出后，带桥版实测为 **571 座**（exact，无模板复制）。文档按这次新导出更新，不再沿用审查时的 569，也不再使用被单位错误放大的 clearance 35.945。

`tests/test_bridge_groups.py` 去掉了写死的 473 座断言；exact 模式只断言座数 > 0，具体数目以导出结果和 `VARIABLES.md` 为准。

### M4 无 tkinter 时文字菜单进不去

`ScrollTable` 继承 `ttk.Frame`，在没有 tkinter 时会在 import 阶段崩溃。已把它放到 `if HAVE_TK:` 里。`PanelApp` 不在类定义时引用 ttk，import 不再失败。新增 `test_panel_imports_without_tkinter`：子进程屏蔽 `tkinter` 后模块可导入，`HAVE_TK is False`，且 `text_menu` 存在。

### M5 `build_hfss.py` 关键步骤失败仍 exit 0

`build()` 现在收集 unite / 倒角 / 衬底 / 空气盒 / 求解设置等失败，经 `failures` 返回；`main()` 若有失败则退出码 2。交互/批处理收尾见上文。新增不连 AEDT 的 `test_build_hfss_helpers`（厚度读取、`release_kwargs`、退出码）。`--airbox` 的帮助文本改为「建真空盒（不加辐射边界）」。

### M6 `PurcellFilter.make()` 不变换摆放

`level5/purcell_filter.py` 在 `add_qgeometry` / `add_pin` 之前按 `pos_x` / `pos_y` / `orientation` 做 `draw.rotate` + `draw.translate`（与 hanger / Cbit 同一方式）。文档改为：支节末端短接到地；金属宽度用 `w_stub`（20 µm）。新增 `test_purcell_filter_follows_placement`：位移 `(200, -50) µm` 时包围盒跟着移动。

## 改了哪些文件

| 文件 | 内容 |
|:--|:--|
| `projects/qsim8/lib/constants.py` | `SUBSTRATE_THICKNESS` |
| `projects/qsim8/lib/design_resonator.py` | `H_UM = 500` |
| `projects/qsim8/spec.py` | 按 500 µm 重算 `RES_LENGTHS` |
| `projects/qsim8/assemble.py` | 同步 `C_chip` / `Q_chip` 的 `size_z` |
| `projects/qsim8/export_ir.py` | `etch_C_chip` 简化容差 0.10 µm |
| `projects/qsim8/out/panel.py` | `_list_assign_pattern`（单行/多行列表赋值，不跨下一个赋值）；`ScrollTable` 放入 `if HAVE_TK`；兜底腔长与新 `RES_LENGTHS` 对齐 |
| `projects/qsim8/out/build_hfss.py` | 失败非 0 退出；JSON 厚度；会话收尾；空气盒帮助文本 |
| `projects/qsim8/out/u10_nb.json` | 重新导出 |
| `projects/qsim8/out/u10_nb_bridges.json` | 重新导出 |
| `projects/qsim8/tests/test_regressions.py` | C1 断言、默认 spec 写回保留频率计划、无 tkinter 导入、build 辅助函数、PF 位移 |
| `projects/qsim8/tests/test_bridge_groups.py` | 去掉过期座数断言 |
| `projects/qsim8/VARIABLES.md` | 衬底、腔长表、哈希、大小、clearance、简化说明 |
| `projects/qsim8/README.md` | 腔长示例、窗口「四页」、桥数以新导出为准 |
| `projects/qsim8/ARCHITECTURE.md` | 支节宽度 20 µm；`simplify(0.10)` |
| `level5/purcell_filter.py` | 摆放变换；短接/线宽文档 |

顺手改了同一处文档里的过时说法（N4 相关）：README「窗口只有三页」改为「窗口有四页」；`--airbox` 帮助不再写辐射边界；PF 开路/线宽描述已对齐代码。较小项其余未专门开做。

测试时把 `ex-review-scratch/qm-src/.../level5` 换成了指向 canonical `level5/` 的符号链接，以便 PYTHONPATH 看到本次修改。未改 `/workspace/qiskit-metal`。

## 导出结果（2026-11-24 10:40，Asia/Shanghai）

| 项目 | `u10_nb.json` | `u10_nb_bridges.json` |
|:--|--:|--:|
| 大小 (B) | 5,736,820 | 5,895,969 |
| 对象 / 端口 | 72 / 2 | 72 / 2 |
| 桥数 | 0 | 571 |
| `etch_C_chip` 顶点数 | 3069 | 3069 |
| `minimum_clearance` (µm) | 1.048 | 1.048 |
| `dz_um`（C/Q） | 500.0 / 500.0 | 500.0 / 500.0 |
| SHA256 | `321BE651C0FB2F673AAB5F048628F52726E61DF6C4909E4B2CC1ED5B8E9AE9C2` | `32AAF094F262909F9607E3F480F5AE0A365EC87DC29ED27849B248BC974D3F60` |

新的 `RES_LENGTHS`（mm）：

`4.247899, 4.221098, 4.194633, 4.168499, 4.142687, 4.117194, 4.092012, 4.067137, 4.042562, 4.018282`

## 测试（均在 `/workspace/qsim8-review`，未连 AEDT）

环境：`ex-review-scratch/venv` + `PYTHONPATH=ex-review-scratch/qm-src:qsim8-review`，`QISKIT_METAL_HEADLESS=1`，`MPLBACKEND=Agg`。

| 命令 | 结果 |
|:--|:--|
| `projects/qsim8/tests/test_geometry.py` | RESULT: PASS（8 项） |
| `projects/qsim8/tests/test_bridge_groups.py` | RESULT: PASS（4 项；exact 模式 571 座） |
| `projects/qsim8/tests/test_regressions.py` | 首轮 14 项通过；M2 复修后 RESULT: PASS（15 项，含 `test_render_spec_keeps_freq_plan_on_default_spec`） |
| `out/panel.py --selftest` | SELFTEST OK（本环境 `LOCAL=False`，自检里的写回段会跳过；写回由上面的回归覆盖） |
| `out/build_hfss.py --check` | `[check] JSON ok: 72 objects, 2 ports` |
| `out/build_hfss.py --dry-run` | 正常打印建模计划；未连 AEDT |

首轮 `build_hfss.py --check` / `--dry-run` 已通过；本轮未重导 JSON，也未重跑建模检查。

## M2 复修（2026-11-24 10:57，Asia/Shanghai）

对照 `ex-rereview.md`。只改了 `out/panel.py` 与 `tests/test_regressions.py`，并更新本说明。未改 `spec.py` 几何参数，未重导 JSON，未改审查报告 / Find 笔记，未跑真实 AEDT。可以交给 Ex 只复核 M2。
