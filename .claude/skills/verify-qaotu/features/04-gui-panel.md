# GUI 面板（建模助手）

面向初学者的 tkinter 窗口，套在同一条管线上。人双击使用；agent 验证非交互部分
以及它调用的 CLI。

## 子功能

- 第 ① 页（需完整仓库）——顶部“模型”下拉选 阵列 / PF，切换下方参数区；选择写进
  `panel_state.json`，重启沿用。阵列区仍是参数、逐单元表、由仿真 f 算 `ΔL`、
  采用新腔长，以及导出 / 导出后建模 / 写回 `spec.py`。写 `spec.py` 先用
  `render_spec` 生成文本并 `compile` 校验（不执行），再备份后覆盖，这是唯一
  直接改参数源的 GUI 路径。
  - “导出当前模型”：阵列走 `export`（带 `--pf-json`），PF 走
    `export --design pf_only --pf-json`；PF 成功后自动切到第 ② 页并选中，
    阵列导出只更新日志和路径，不切页。
  - PF 区：`L_bus`/`L_ext`/`n_stubs`/`L1..L4`/`stub_offset`/`w`/`gap_bus`/
    `w_stub`/`gap_stub`/`d`/`R`，初值来自 `state["pf_params"]`（只有
    `panel_state.json` 不比 `spec.py` 新时才是 `spec.PF_OPTS`）；长度/宽度/半径必须为正，
    `n_stubs` 只能 2/4。“导出 PF 网表”写 `out/pf_only_netlist.json`；
    “应用到阵列”把 `n_stubs`/`L_bus` 同步进阵列字段，其余进 `state["pf_params"]`。
  - 固定样片（sample / swapped / transmon）不再暴露在界面，CLI 与测试保留
    `--design` 入口。
  - 每单元参数列支持批量填：统一值、含两端的等差、从剪贴板/Excel 粘贴；
    粘贴支持换行/逗号/制表符、`u3:` 指定位、`#` 注释和 `mm`/`um` 后缀，
    预览逐行列出解析结果，有错误时禁用“应用到表格”（红字只出现在底部日志）。
    目标频率列不开放批量填。
  - 阵列导出成功后把表格里的目标频率、腔长、耦合与网表逐单元实际值对比，
    日志末尾打核对块并写 `<网表名>_report.txt`；不一致只警告。PF 导出走
    `_select_pending_export`，不写 report，也不做逐单元对比。
  - “与网表一致”徽标只比比特数、pitch、PF 支节数、`L_bus` 和逐单元耦合。
- 第 ② 页（裸 `out/` 也可用）——网表下拉（`*_netlist.json`，含 sample/swapped）、
  刷新、选择文件、建模前弹文件选择；构建旗标；`--check` 与 `--dry-run` 按钮。
  选中网表时按它的 `bridges` 块自动勾选“空气桥”，读不到才退回文件名里的
  `_bridges`；如果选中的是刚导出的文件，优先用本次导出状态，不读文件。
  - 文件行下方只读网表摘要：格式/版本、比特、实例、端口、桥座/种子、特征、
    合并负片面、芯片尺寸、PF 全部参数（`L_bus`/`L_ext`/`n_stubs`/`L1..L4`/
    `stub_offset`/`w`/`gap_bus`/`w_stub`/`gap_stub`/`d`/`R`）、勾选“显示逐单元
    臂长 / 耦合”后的逐单元数据、大小/mtime/sha256 前 12 位。坏文件只显示读取失败。
    卡片末尾最多两条勾选提示（有桥未勾、无端口却勾端口、求解未勾端口），并用同目录
    `build_hfss.check_netlist` 懒加载报合同问题数；导入失败只少一行。
  - 求解设置组：`--eigen-min-ghz`、`--eigen-modes`、`--eigen-passes`、
    `--eigen-delta`、`--port-termination`、`--port-ohm`。留空用渲染端默认；
    未勾“求解”时控件不禁用，但这些旗标不进命令。值写进 `panel_state.json`。
  - “开跑前体检”依次跑 `--check`、`--dry-run`，前一步失败即停；日志末行给
    “预飞通过：合同 N 实例，计划 X 张片 / Y 步 unite / Z 个倒角目标 / P 端口 /
    B 座桥”。
  - 正式建模成功后再跑 `check_model.py`，把对象总数和前缀清点追加到 report。
  - 建模选项持久化到独立的 `out/panel_build_state.json`（不进受控制的
    `panel_state.json`），只在正式建模启动/成功时落盘；只改选项后关窗不保存。
    求解字段会同时出现在两个文件里。预设只有正式建模、快速冒烟、只建金属+地、自定义。
    “恢复正式建模默认”同时删除本地快照。
  - 死控件已清理：没有“弧段”勾选和“倒角半径”输入框；“关闭倒角 (--no-fillet)”
    实际控制 `--no-fillet`。
- 第 ③ 页（裸 `out/` 也可用）——pyaedt API 检查与当前 AEDT 模型清点。
- 第 ④ 页（需完整仓库）——扫参三个子页：耦合长度/Qc、腔长/频率、最终复核；
  带 CSV 导入，只生成包和批处理，不自动求解。最终复核子页可把选用耦合与
  腔长回填到第 ① 页，回填前写 `out/panel_undo.json`；“撤销上次采用”恢复一级，
  撤销后不删除快照，重复点击恢复的是同一级。
- `--selftest`——无头检查：命令拼装（导出/建模/检查旗标；求解设置只在
  solve=True 时拼进命令）、目标频率均分、`u3` 命名、`Local` 时的 `render_spec` 往返
  （含 anchor 开/关）、`_netlist_has_bridges` 三种返回，以及新增纯函数：
  `summarize_netlist`、`consistency_diffs`、`parse_column`、`fill_series`、
  `merge_sweep_choices`、撤销快照、`_normalize_build_snapshot`、
  `preflight_cmds`、导出/建模核对块解析与对比；不建 Tk，不开窗口。
- `--summary [网表 …]`——打印网表摘要（缺省列出 `out/` 里所有
  `*_netlist.json`）；无显式路径且 `out/` 没有网表返回 2；显式坏文件继续
  处理其余文件并最终返回 1。
- `--menu` / 自动退化——没有 tkinter 时用文字菜单。

## 怎么到达（用户视角）

双击 `projects\Qaotu\src\建模助手.bat`（完整仓库），或
`out\建模助手.bat`（内网机上只有 `out/` 拷贝时）。CLI 等价入口：

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run gui
```

## 用 CLI 驱动

agent 驱动自检，不驱动窗口。

完整仓库：

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1
.venv\Scripts\python.exe -m Qaotu.src.cli.run gui --selftest
.venv\Scripts\python.exe projects\Qaotu\src\out\panel.py --summary projects\Qaotu\src\out\u10_netlist.json
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --design sample --out projects\Qaotu\src\out\scratch\sample_netlist.json
```

`--design` 取 u10 / sample / swapped / transmon / pf_only；默认 u10，与不带该旗标
逐字节一致。`--pf-json <path>` 读一个 PF 选项字典，合并顺序为
`spec.PF_OPTS` → `--pf-json` → 显式 `--n`/`--lbus`/`--l-stub`。
`test_gui_panel.py` 用 importlib 加载 `panel.py` 的模块层纯函数，不建 Tk、
不连 AEDT、不写受跟踪网表。

裸 `out/` 布局（唯一真正走到裸分支的证明）：把 `panel.py`、`build_hfss.py`、
`check_model.py`、`建模助手.bat` 和一个 `*_netlist.json` 拷到空目录，清掉
`PYTHONPATH` 后运行：

```bat
cd /d D:\scratch\out-copy
python panel.py --selftest
```

通过判据：退出 0，仓库内打印 `[selftest] LOCAL=True`，裸拷贝打印
`[selftest] LOCAL=False`；两者都打印 `[selftest] JSON 文件 N 个` 与
`SELFTEST OK`。裸拷贝不执行 `render_spec` 往返（需要 `spec.py`）。

## 坑与注意

- `LOCAL` 要两个条件同时成立：`<Qaotu>/src/cli/run.py` 是文件，且找到的仓库根
  有 `src/qiskit_metal`。只拷 `out/` 时两项都不成立，第 ① 和 ④ 页都被禁用，
  界面自动切到第 ② 页；②/③ 用本机 `build_hfss.py` / `check_model.py` 照常跑。
- `--selftest` 证明命令拼装与 `render_spec`，**不证明**某个页能渲染、按钮能用、
  对话框能弹。窗口本身由人判断。
- 不要用脚本点 tkinter；仓库的 GUI 规则和父级 `CLAUDE.md` 里记录的 Qt 崩溃史
  让这件事对批处理工具不划算。
- `out/panel_state.json` 只在比 `spec.py` 新（或 `spec.py` 缺失）时被采用，且只
  恢复部分键（`target_freqs` 不恢复）。删掉文件或点“恢复 spec 默认”才回到
  `spec.py` 的值；依赖默认值的验证不要假设它不存在。
- 新增落盘文件都已被 `.gitignore` 覆盖：`src/out/panel_build_state.json`、
  `src/out/panel_undo.json`、`src/out/panel_pf_params.json`、
  `src/out/*_report.txt`。`panel_state.json` 仍受版本控制，不要在验证里改写它。
- report 写在网表旁边（`<网表名>_report.txt`），导出核对与建模核对追加到同一份。
- 面板的多数真实动作就是功能 02/03/05 里的 CLI 命令；第 ① 页的“写入 spec.py”
  是例外，它没有 CLI 等价物。
