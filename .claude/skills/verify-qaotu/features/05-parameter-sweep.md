# 扫参（`sweep stage1|stage2|final`）

用户生成一批网表加批处理脚本，拿到内网机器求解，然后手工填回 Qc/f。

## 子功能

- `stage1`——扫一个公共耦合长度（Qc）。
- `stage2`——每颗比特在自己的基准腔长 ±span 下扫，用第一阶段选定的耦合；
  消费 stage1 CSV。
- `final`——用选定腔长建一个带桥复核模型。
- `bridge-ab`——3 比特桥影响标定。
- GUI 第 ④ 页——同样的表，带 CSV 导入和自动选值。

## 怎么到达（用户视角）

CLI（`python -m Qaotu.src.cli.sweep ...`）或 GUI 第 ④ 页。输出包默认写到
`out/sweep/`，已被 git 忽略。

## 用 CLI 驱动

最小 stage1（1 单元、2 个耦合值）足以证明生成器：

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1
.venv\Scripts\python.exe -m Qaotu.src.cli.sweep stage1 ^
    --units 1 --lengths 4.248177mm --couplings 200um --values 200um,210um ^
    --out projects\Qaotu\src\out\_verify\scratch\sweep1
```

通过判据，约 11 秒后退出 0：

- `[sweep] 完成：<包目录>`，带时间戳文件夹
  `sweep_stage1_qsim8_<YYYYMMDD_HHMMSS>`；
- `[sweep] 2 份 JSON；results_stage1.csv 2 行`；
- 包里有 `stage1_coupling/cl200um.json`、`cl210um.json`、
  `results_stage1.csv`，以及 `build_hfss.py` / `check_model.py` / `README.txt`
  的副本。

## 坑与注意

- 扫参只生成文件和批处理，不求解。Qc/f 要等人填 CSV。
- `stage2` 和 `final` 需要上一阶段的 CSV；在拿到之前，`stage2 --help` 是唯一
  便宜的证明。
- 包目录带时间戳，重跑不会覆盖。
- 每格是网表；改了导出器就对其中一个跑
  `build_hfss.py --netlist <文件> --check`。
- `--out` 放 `src/out/_verify/` 可以不入 git；默认 `out/sweep/` 也被忽略，
  但会和旧运行混在一起。
