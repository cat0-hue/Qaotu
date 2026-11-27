# AEDT 建模与检查（`build` / `check`）

用户把网表变成 HFSS 模型并审计。真实建模需要 Ansys AEDT + pyaedt，
只在内网机器上有；内网之外只能验证合同和渲染计划。

## 子功能

- `build_hfss.py --netlist X --check`：只校验网表合同。
- `build_hfss.py --netlist X --dry-run`：打印渲染计划，不启动 AEDT。
- `build_hfss.py --check-api`：报告本地 pyaedt API 是否可用。
- 真实建模：`--netlist X --fresh --keep-etch [--bridges] --substrate --airbox
  --ports --port-termination lumped_rlc --solve`。
- `check_model.py`：对 AEDT 里已打开的模型做只读清点。
- GUI 第 ② 页（建模）与第 ③ 页（API 检查 / 模型清点）。

## 怎么到达（用户视角）

内网机器，在 `out/` 目录：

```bat
python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch ^
       --substrate --airbox --ports --solve
python check_model.py
```

或双击 `out\建模助手.bat`，用第 ② / ③ 页。

## 用 CLI 驱动

本机（无 AEDT）验证合同和计划：

```bat
.venv\Scripts\python.exe projects\Qaotu\src\out\build_hfss.py --netlist "%RUN%\u10_netlist.json" --check
.venv\Scripts\python.exe projects\Qaotu\src\out\build_hfss.py --netlist "%RUN%\u10_netlist.json" --dry-run --ports --bridges
```

通过判据：`netlist ok: 41 instances`；dry-run 打印 `140 张构造片，unite 25 步，
倒角目标 74，端口 2，桥 571 座`，1 秒内退出 0。

`--check-api` 在本机退出 2，报 `pyaedt NOT installed: No module named 'ansys'`。
这是环境事实，不是缺陷。

## 坑与注意

- `--json` 已停用；传它会报 `旧路径已退役`。
- `--arc` / `--fillet-after-unite` / `--fillet-um` 仍被接受但不再使用；倒角固定
  在 unite 后按网表特征类做，`--no-fillet` 关闭。
- 内网之外无法证明 AEDT 模型正确。`--check` 证明合同，`--dry-run` 证明计划。
- 倒角是否成功只看 AEDT 日志的 `[fillet] ... -> OK/FAILED`。
- 不要因为 GUI 日志是绿的就说模型检查通过；证据是 `check_model.py` 输出或 AEDT 日志。
