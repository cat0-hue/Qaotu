# 扫参（`sweep stage1|stage2|final|bridge-ab`）

用户生成一批网表加批处理脚本，拿到内网机器求解，然后手工填回 Qc/f。
四个子命令都只生成文件，不求解；网表是唯一导出格式。

## 子功能

- `stage1`——扫一个公共耦合长度（Qc）。
- `stage1` 可加 `--coupling-range lo:hi --plan-anchor V --bridge-edge-um E`：
  先导锚点网表，后续取值通过 `--plan-from` 复用桥座，并逐个跑
  `build_hfss.py --check-plan`、断言 `bridges.plan.fingerprint` 一致。
- 其余旗标：`--bridge-state`、`--only-units`、`--stage1-csv`、`--stage2-csv`、
  `--qc-min`（只写进 README，不做筛选）。
- `stage2`——每颗比特在自己的基准腔长 ±span 下扫；耦合值来自
  `--chosen-couplings`，或从 stage1 CSV 的每单元最后一个非空值读取。
- `final`——用选定腔长/耦合生成复核网表；`--bridges` 才让批处理建桥。
- `bridge-ab`——默认 3 单元、4 个耦合（160/200/240/280um）；输出
  `with_bridges/`、`without_bridges/` 各 4 份 JSON、`compare.csv`（24 行）、
  `compare_bridge_ab.py` 和两个 `run_builds.bat`。
- GUI 第 ④ 页——同样的三张表，带 CSV 导入和自动选值。

包目录默认 `projects/Qaotu/src/out/sweep/`。stage1 / stage2 / final 的名字是
`sweep_<stage>_<tag>_<YYYYMMDD_HHMMSS>`，`tag` 默认 `qaotu`；bridge-ab 直接
拿 tag 当包名，默认 `bridge_3bit`，所以是 `sweep_bridge_3bit_<时间戳>`。
每次都带 `--no-anchor` 导出（当前 `PF_FIRST_UNIT=None`，所以它是 no-op）；
每份网表是 `qaotu-netlist`，并注入
`meta.sweep`（stage、bridge_state、扫过的值）。

注意：导出端总是声明桥（见功能 02），所以“无桥”只体现在批处理不传渲染端
`--bridges`；`meta.sweep.bridge_state` 记录的是意图。

## 怎么到达（用户视角）

CLI（`python -m Qaotu.src.cli.sweep ...`）或 GUI 第 ④ 页。

## 用 CLI 驱动

四条离线配方，1 单元即可；都从仓库根目录、带 `PYTHONPATH=projects;.`。

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1
set OUT=projects\Qaotu\src\out\_verify\scratch\sweep

.venv\Scripts\python.exe -m Qaotu.src.cli.sweep stage1 ^
    --units 1 --lengths 4.248177mm --couplings 200um --values 200um,210um --out %OUT%

.venv\Scripts\python.exe -m Qaotu.src.cli.sweep stage2 ^
    --units 1 --lengths 4.248177mm --couplings 200um --chosen-couplings 210um ^
    --span 20 --step 10 --out %OUT%

.venv\Scripts\python.exe -m Qaotu.src.cli.sweep final ^
    --units 1 --lengths 4.248177mm --couplings 200um ^
    --chosen-lengths 4.248177mm --chosen-couplings 210um --out %OUT%

.venv\Scripts\python.exe -m Qaotu.src.cli.sweep bridge-ab --out %OUT%
```

通过判据：

- stage1：`[sweep] 2 份 JSON；results_stage1.csv 2 行`；包内
  `stage1_coupling/cl200um.json`、`cl210um.json`、`results_stage1.csv`、
  `run_builds.bat`，根目录 `README.txt` 与 `build_hfss.py`/`check_model.py` 副本。
- stage2：`[sweep] 5 份 JSON；results_stage2.csv 5 行`；`stage2_length/` 下有
  `u0_L4.228177mm.json` … `u0_L4.268177mm.json` 和 `chosen_couplings.csv`。
  `--span`/`--step` 是数字（µm），带 `um` 后缀会被 argparse 拒绝。
- final：`final/final.json` 与 `final/results_final.csv`，日志里有
  `网表 ... 实例 ... 桥 ...` 一行。
- bridge-ab：包名 `sweep_bridge_3bit_<ts>`；`with_bridges/` 与
  `without_bridges/` 各 4 份 JSON，`compare.csv` 24 行，`compare_bridge_ab.py`
  存在。
- 每份网表 `format == "qaotu-netlist"`；`meta.sweep.stage` 在 stage1/stage2/
  final 是阶段名，bridge-ab 写 `bridge_ab`。

## 坑与注意

- 扫参只生成文件和批处理，不求解；Qc/f 要等人填 CSV。
- stage2 不必等 stage1 CSV：给 `--chosen-couplings` 就能离线跑。final 不能只给
  `--chosen-lengths`，必须同时给 `--chosen-lengths` 和 `--chosen-couplings`；
  GUI 也是这么拼的。
- 包目录带时间戳，重跑不会覆盖；同一秒、同 stage/tag 重跑会因
  `exist_ok=False` 抛 `FileExistsError`。
- 默认 `out/sweep/` 相对 Qaotu（`projects/Qaotu/src/out/sweep`）；验证时用
  `--out` 放 `src/out/_verify/`，免得和旧运行混在一起。
- 计时不是合同：1 单元 stage1 只导出两份网表，秒数随机器变。
