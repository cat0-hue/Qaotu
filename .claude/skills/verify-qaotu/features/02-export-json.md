# 导出网表（`export`）

用户把装配好的设计压成一份自包含网表，交给内网建模机。
网表是唯一导出格式；旧 `--json` 绝对坐标路径已退役。

## 子功能

- `run export`：写 `out/u10_netlist.json`。网表含 instances（41）、segments（58）、
  connections（20）、splice（合并组、倒角特征类、禁区、seed_cs）、bridges（57 颗种子 /
  571 座）、ports（2 个公式）、chips、hygiene、derived。
- `--lengths`、`--coupling-lengths`、`--anchor-unit` + `--anchor-gap`、`--no-anchor`、
  `--pitch`、`--lbus`、`--bridge-mode`：与旧 CLI 相同。
- 桥随网表声明；渲染端再用 `--bridges` 决定是否建。
- 三个 hook：`export_u10_netlist`、`export_sample_netlist`、`export_swapped_netlist`
  （测试用，`write=True` 才写盘）。

## 怎么到达（用户视角）

CLI，或 GUI 第 ① 页（“采用新腔长并建模” / “只导出新腔长网表”）。

## 用 CLI 驱动

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1
set RUN=%CD%\projects\Qaotu\src\out\_verify\scratch\export
mkdir "%RUN%"
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --out "%RUN%\u10_netlist.json" > "%RUN%\export.log" 2>&1
.venv\Scripts\python.exe src\out\build_hfss.py --netlist "%RUN%\u10_netlist.json" --check
.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py "%RUN%\u10_netlist.json"
```

通过判据：

- 导出退出 0，日志末尾 `网表 ... 实例 41  桥 571`。
- `--check` 打印 `netlist ok: 41 instances`。
- `inspect_netlist` 打印构造片 140、unite 25、倒角目标 74、端口 2、桥 571。
- 网表顶层 `format == "qaotu-netlist"`，`version == 1`。

## 坑与注意

- 默认 `--out` 是 `src/out/u10_netlist.json`（受版本控制）；验证时务必传 `--out`。
- `--json` 已停用；旧 `u10_nb*.json` 归档在 `archive/old-path/`，不要拿来比对。
- 网表不该出现 `unary_union`、绝对 `fillet_targets`、`pyaedt`/`oEditor` 字符串；
  合同会拒绝。
- 导出约 15 秒、约 5.2 MB。
- 沙箱 Bash 禁止写仓库外路径；`--out` 放 `src/out/_verify/`。
