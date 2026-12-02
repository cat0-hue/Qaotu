# 设计参数（`define` / `assemble`）

用户查看当前芯片参数，并确认阵列按预期的逐单元腔长、耦合长度和位置装配。
这是调谐循环的第一步，也是最便宜的冒烟测试。

## 子功能

- `define` 打印 `spec.py`：比特数、pitch、总线宽/缝、PF 支节数与 offset、
  PF 基准、`bridges` 布尔值、默认网表路径，然后每个单元一行
  （腔长 / 耦合 / 等效 f / 目标 f）。它不打印 `BRIDGE_MODE`。
- `assemble` 在内存里构建 `QDesign`，打印每单元的耦合长度和 Q 盘圆心 x。
- `--pitch` / `--lengths` / `--coupling-lengths` 不改 `spec.py` 就能构建变体。
  `--units N` 必须同时给 N 个长度**和** N 个耦合长度；只改 `--units` 会因默认
  列表仍是 10 项而失败。只有 N=10（默认）能不带覆盖值跑；N=1 必然走频率模式
  （`--freq` 默认 7.2），所以总需要恰好一项 `--coupling-lengths`，给 `--lengths`
  也一样。

## 怎么到达（用户视角）

在仓库根目录：

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1
.venv\Scripts\python.exe -m Qaotu.src.cli.run define
.venv\Scripts\python.exe -m Qaotu.src.cli.run assemble
```

## 用 CLI 驱动

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1
.venv\Scripts\python.exe -m Qaotu.src.cli.run define
.venv\Scripts\python.exe -m Qaotu.src.cli.run assemble
```

通过判据，两条都退出 0：

- `define` 打印 `units      = 10`、`out netlist = out/u10_netlist.json` 和 10 行表；
  u0 行含两个 `7.0000`（列宽 10，两值之间有 6 个空格）。还会打印 PF opts 和
  总线外延余量；`TARGET_QC` 非空时多一行目标 Qc。
- `assemble` 打印 `[array] 10 单元，pitch=2263 µm` 和 10 行
  `u<i>: cl= 200.0 µm  Q 圆心 x= ...`，以及 `[pf] ⚠ L_ext=2000.0 µm ... 放大到
  4200.0 µm` 这类警告。
- Q 圆心 x 按 `pitch` 均匀间隔（默认 2262.742 µm），整体以 0 为中心
  （偏差不超过半个 pitch；当前约 −627 µm）。

`assemble` 约 5 秒，`define` 约 1 秒。

变体边界（当前真实行为）：只给 `--units 8` 会抛
`ValueError: res_lengths 给了 10 个，但 n_units = 8`，退出 1。要用 8 单元必须
同时给 8 个 `--lengths` 和 8 个 `--coupling-lengths`。ValueError 实际在
`assemble.py:236-240` 抛出，`run.py:78-91` 只是 10 项缺省的来源。

## 坑与注意

- 必须从仓库根目录跑。`PYTHONPATH=projects;.` 才能导入 `Qaotu.src...`。
- 不设 `PYTHONUTF8=1` 也不会崩：CLI 入口调用 `safe_console()` 兜底，GBK
  终端里 `µ` 显示成 `?`；设 UTF-8 只是日志更好读。
- `assemble` 只打印，不写文件；它证明 QDesign 能构建，不证明网表正确。
  要产物证明就接着跑 `export`。
- `--freqs` 会覆盖 `--lengths`；频率计划只通过换算出的腔长影响几何。
  λ/4 规则见 `src/CLAUDE.md`。
- `define` 的值来自 `spec.py`；`out/panel_state.json` 更新时 GUI 用保存值，
  但 `define` 不读它。
