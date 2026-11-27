# GUI 面板（建模助手）

面向初学者的 tkinter 窗口，套在同一条管线上。人双击使用；agent 验证非交互部分
以及它调用的 CLI。

## 子功能

- 第 ① 页——参数、逐单元表、由仿真 f 算 `ΔL`、采用新腔长
  （导出 / 建模 / 写回 `spec.py`）。
- 第 ② 页——选 JSON 并在 AEDT 里建模。
- 第 ③ 页——pyaedt API 检查与当前模型清点。
- 第 ④ 页——扫参表（第一阶段耦合、第二阶段腔长）。
- `--selftest`——无头检查面板能否找到脚本和 JSON。
- `--menu` / 自动退化——没有 tkinter 时用文字菜单。

## 怎么到达（用户视角）

双击 `projects\Qaotu\src\建模助手.bat`（完整仓库），或
`out\建模助手.bat`（内网机上只有 `out/` 拷贝时）。CLI 等价入口：

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run gui
```

## 用 CLI 驱动

agent 驱动自检，不驱动窗口：

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1
.venv\Scripts\python.exe -m Qaotu.src.cli.run gui --selftest
```

通过判据：退出 0，且输出

```
[selftest] LOCAL=True  HERE=...\projects\Qaotu\src\out
[selftest] JSON 文件 N 个
SELFTEST OK
```

面板的真实动作就是功能 02/03/05 里的 CLI 命令；证明那些，面板后端就覆盖了。
窗口本身由人判断。

## 坑与注意

- 面板必须能从裸 `out/` 拷贝运行（没有 QM、没有仓库）：`src/cli/run.py` 不存在时
  第 ① 页自禁用，②/③ 仍能跑 `build_hfss.py` / `check_model.py`。
  在 `out/` 目录里用 `python projects/Qaotu/src/out/panel.py --selftest` 验这个布局。
- `--selftest` 只查文件存在，不证明某个页能渲染、按钮能用、对话框能弹。
- 不要用脚本点 tkinter；仓库的 GUI 规则和父级 `CLAUDE.md` 里记录的 Qt 崩溃史
  让这件事对批处理工具不划算。
- `out/panel_state.json` 记住上次 GUI 的值；删掉它才回到 `spec.py` 的值。
  依赖默认值的验证不要假设它不存在。
- 第 ① 页的“写入 spec.py”是唯一会改参数源的 GUI 路径；验证运行时不要点它。
