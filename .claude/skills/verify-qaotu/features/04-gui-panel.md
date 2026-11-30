# GUI 面板（建模助手）

面向初学者的 tkinter 窗口，套在同一条管线上。人双击使用；agent 验证非交互部分
以及它调用的 CLI。

## 子功能

- 第 ① 页（需完整仓库）——参数、逐单元表、由仿真 f 算 `ΔL`、采用新腔长，
  以及导出 / 导出后建模 / 写回 `spec.py`。写 `spec.py` 会先渲染并 `exec` 校验，
  再备份后覆盖，这是唯一直接改参数源的 GUI 路径。
- 第 ② 页（裸 `out/` 也可用）——网表下拉（`*_netlist.json`，含 sample/swapped）、
  刷新、选择文件、建模前弹文件选择；构建旗标；`--check` 与 `--dry-run` 按钮。
  选中网表时按它的 `bridges` 块自动勾选“空气桥”，读不到才退回文件名里的
  `_bridges`。
- 第 ③ 页（裸 `out/` 也可用）——pyaedt API 检查与当前 AEDT 模型清点。
- 第 ④ 页（需完整仓库）——扫参三个子页：耦合长度/Qc、腔长/频率、最终复核；
  带 CSV 导入，只生成包和批处理，不自动求解。
- `--selftest`——无头检查：命令拼装（导出/建模/检查旗标）、目标频率均分、
  `u3` 命名、`Local` 时的 `render_spec` 往返（含 anchor 开/关）、以及
  `_netlist_has_bridges` 的三种返回；不建 Tk，不开窗口。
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
```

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
- 面板的多数真实动作就是功能 02/03/05 里的 CLI 命令；第 ① 页的“写入 spec.py”
  是例外，它没有 CLI 等价物。
