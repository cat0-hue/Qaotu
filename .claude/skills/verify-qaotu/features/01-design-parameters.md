# 设计参数（`define` / `assemble`）

用户查看当前芯片参数，并确认阵列按预期的逐单元腔长、耦合长度和位置装配。
这是调谐循环的第一步，也是最便宜的冒烟测试。

## 子功能

- `define` 打印 `spec.py`：比特数、pitch、总线宽/缝、PF 支节数与 offset、
  PF 基准、布桥模式，然后每个单元一行（腔长 / 耦合 / 等效 f / 目标 f）。
- `assemble` 在内存里构建 `QDesign`，打印每单元的耦合长度和 Q 盘圆心 x。
- `assemble --units N` / `--pitch` / `--lengths` / `--coupling-lengths` 不改
  `spec.py` 就能构建变体；`define` 始终显示 spec 值。

## 怎么到达（用户视角）

在仓库根目录，照 README：

```bat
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

- `define` 打印 `units      = 10` 和 10 行表；u0 行是 `7.0000  7.0000`
  （等效 f 等于目标 f）。
- `assemble` 打印 `[array] 10 单元，pitch=2263 µm` 和 10 行
  `u<i>: cl= 200.0 µm  Q 圆心 x= ...`。
- Q 圆心 x 按 `pitch` 均匀间隔（默认 2262.742 µm），整体以 0 为中心
  （偏差不超过半个 pitch）。

`assemble` 约 5 秒，`define` 约 1 秒。

## 坑与注意

- 必须从仓库根目录跑。`PYTHONPATH=projects;.` 才能导入 `Qaotu.src...`。
- 不设 `PYTHONUTF8=1` 时，后面的 `export` 会因 `µ` 崩溃；`define`/`assemble`
  碰巧能活，因为输出都能用 GBK 编码。
- `assemble` 只打印，不写文件；它证明 QDesign 能构建，不证明网表正确。
  要产物证明就接着跑 `export`。
- `--freqs` 会覆盖 `--lengths`；频率计划只通过换算出的腔长影响几何。
  λ/4 规则见 `src/CLAUDE.md`。
