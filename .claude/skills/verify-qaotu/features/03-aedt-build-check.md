# AEDT 建模与检查（`build` / `check`）

用户把网表变成 HFSS 模型并审计。真实建模需要 Ansys AEDT + pyaedt，
只在内网机器上有；内网之外只能验证合同和渲染计划。

## 子功能

- `build_hfss.py --netlist X --check`：跑渲染端 `check_netlist`；导出端合同
  在导出时已跑过，这里不重复。之后还会无条件跑 `check_native`，网表带
  `bridges.plan` 时再跑 `check_plan`；u10 没有这两块，输出不变。
- `build_hfss.py --netlist X --dry-run`：打印计划摘要（片数 / unite / 倒角 /
  端口 / 桥），不启动 AEDT。`--ports` / `--bridges` 是 opt-in；不带时摘要报
  端口 0、桥 0 座。加 `--raw-etch` 打印 140 张构造片（默认 100 张，合并负片口径）。
  加 `--native-build` 时摘要会显示原生变量、图元数和桥配方份数，静态片和桥
  相应减少。
- `build_hfss.py --check-api`：报告本地 pyaedt API 是否可用。
- `build_hfss.py --check-native`：检查网表的 `native_sweep` 块；没有块时打印
  `[native] 没有 native_sweep，按数值锚点建静态模型` 并退出 0。
- `build_hfss.py --check-plan` / `--require-plan`：检查 `bridges.plan`；
  `--require-plan` 要求网表必须带 plan。
- `build_hfss.py --native-build`：opt-in 实时构建 native 配方；要求网表带
  `native_sweep`。先写变量，再建图元并 unite，被配方覆盖的 sheets 和桥种子
  跳过；失败即停，不回落成预计算 sheets。默认不传时路径不变。
- 真实建模：`--netlist X --fresh --keep-etch [--bridges] --substrate --airbox
  --ports --port-termination lumped_rlc --solve`。可加 `--raw-etch`、
  `--no-fillet`、`--fillet-batch N`、`--no-unite-batch`、`--verify-booleans`、
  `--gap-nonmodel`。
- `check_model.py`：对 AEDT 里已打开的模型做只读清点，固定返回 0；
  58/1771 等对象数是人工比对，不是脚本断言。
- GUI 第 ② 页（建模）与第 ③ 页（API 检查 / 模型清点）。

## 怎么到达（用户视角）

内网机器，在 `out/` 目录：

```bat
python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch ^
       --bridges --substrate --airbox --ports --port-termination lumped_rlc --solve
python check_model.py
```

或双击 `out\建模助手.bat`，用第 ② / ③ 页。

## 用 CLI 驱动

本机（无 AEDT）验证合同和计划：

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1
.venv\Scripts\python.exe projects\Qaotu\src\out\build_hfss.py --netlist projects\Qaotu\src\out\u10_netlist.json --check
.venv\Scripts\python.exe projects\Qaotu\src\out\build_hfss.py --netlist projects\Qaotu\src\out\u10_netlist.json --dry-run --ports --bridges
```

通过判据：`netlist ok: 41 instances`；dry-run 打印
`100 张构造片，unite 25 步，倒角目标 {'ground_C_chip': 82}，端口 2，桥 571 座（57 颗种子）`，
1 秒内退出 0。

`--check-api` 在本机退出 2，消息随环境变化（先试 `ansys.aedt.core`，再退回
`pyaedt`；本机是 `No module named 'pyaedt'`）。这是环境事实，不是缺陷。

## 坑与注意

- `--json` 已停用；传它会报 `旧路径已退役`。
- 旧旗标（`--arc`、`--fillet-after-unite`、`--fillet-um` 等）仍被 argparse
  接受，但主流程不读取；倒角固定在 unite 后按网表 `features` 做，
  `--no-fillet` 关闭。
- 内网之外无法证明 AEDT 模型正确。`--check` 证明合同，`--dry-run` 证明计划。
- 负片默认保持 model sheet 并赋 10 µm 长度网格；`--gap-nonmodel` 才设为
  non-model，可能丢网格。内网建模后看日志确认 `[网格] ...（model sheet）`。
- 倒角验收是 **82/82**（66 基础 + 8 PF A/B + 8 支节金属尖端）；非目标真角
  170 个。看 AEDT 日志的 `[fillet] ... -> OK/FAILED`。
- 建模完桌面会释放；跑 `check_model.py` 前先重新打开建好的 `.aedt`。对象数
  不建桥 58、建桥 1771。
- 不要因为 GUI 日志是绿的就说模型检查通过；证据是 `check_model.py` 输出或 AEDT 日志。
