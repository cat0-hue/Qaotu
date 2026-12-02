# 导出网表（`export`）

用户把装配好的设计压成一份自包含网表，交给内网建模机。
网表是唯一导出格式；旧 `--json` 绝对坐标路径已退役。

## 子功能

- `run export`：默认写 `src/out/u10_netlist.json`。顶层字段：
  `format/version/meta/units/variables/instances/segments/connections/splice/
  features/bridges/ports/chips/hygiene/replica_groups/derived`，以及
  `merged_etches`（11 组、20 个合并面）。PF/谐振器实例另带 `sheets`
  （10 张 PF + 20 张谐振器，共 30 张）。每个实例带 `etch_group`（Q 层按
  单元、其余按芯片）；合并负片与 `--keep-etch` 都按它分组。u10：41 实例、
  58 段、20 连接、82 个倒角特征、57 颗种子 / 571 座桥、2 个端口。
  默认 `version: 1`、`variables: {}`，没有 `declarations` 和 `native_sweep`；
  这两个是显式开关才写的条件块。
- 桥总是随网表声明；CLI 的 `--bridges` 对导出无实际作用，渲染端再用
  `--bridges` 决定是否建。
- `--lengths`、`--coupling-lengths`、`--anchor-unit` + `--anchor-gap`、`--no-anchor`、
  `--pitch`、`--lbus`、`--bridge-mode`：与旧 CLI 相同。
- 五个 hook：`export_u10_netlist`、`export_sample_netlist`、
  `export_swapped_netlist`、`export_transmon_swap_netlist`、
  `export_pf_only_netlist`（`--design pf_only`；测试用，`write=True` 才写盘）。
  `--design` 取值：`u10`（默认）、`sample`、`swapped`、`transmon`、`pf_only`。
- 显式开关（默认都不写新块）：
  - `--contract-v2`：写 `version: 2` 和 `declarations`。
  - `--native-sweep --native-axis arm|res_length --native-unit N --native-lo --native-hi [--native-anchor]`：
    写 `native_sweep` 图元配方；只支持 u10 默认设计，需要显式 `--lengths`，
    `L_c` 轴拒绝。
  - `--coupling-range lo:hi`、`--plan-anchor`、`--plan-from`、`--bridge-edge-um`、
    `--no-cache`：区间桥计划与布局缓存。
  - `--pf-json`、`--n`、`--l-stub`、`--freq`、`--freqs`：PF 与长度覆盖。
- 五个 hook 默认 `write=False`；直接调用时 `write=True` 才写 HANDOFF_DIR。
  CLI 的 `--design` 非 u10 由 `cmd_export` 无条件写盘。

## 怎么到达（用户视角）

CLI，或 GUI 第 ① 页（“采用新腔长并建模” / “只导出新腔长 JSON”）。

## 用 CLI 驱动

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1
set RUN=%CD%\projects\Qaotu\src\out\_verify\scratch\export
mkdir "%RUN%"
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --out "%RUN%\u10_netlist.json" > "%RUN%\export.log" 2>&1
.venv\Scripts\python.exe projects\Qaotu\src\out\build_hfss.py --netlist "%RUN%\u10_netlist.json" --check
.venv\Scripts\python.exe projects\Qaotu\docs\netlist-path\inspect_netlist.py "%RUN%\u10_netlist.json"
```

通过判据：

- 导出退出 0，日志末尾 `网表 ... 7130 KB  实例 41  桥 571`。
- `--check` 打印 `netlist ok: 41 instances`。
- `inspect_netlist` 打印 `格式: qaotu-netlist v1`、实例 41、段 58、连接 20、
  特征类 7 类（期望 82）、桥 57 种子 → 571、`端口条目: 2`、`渲染合同: OK`、
  倒角目标 82、unite 25。
- 注意口径：`inspect_netlist` 的“构造片: 140（金属 65 / 负片 75）”是
  **不消费 `merged_etches` 的原始构造数**；渲染端按合并负片丢掉 60 张原始
  轮廓负片、加上 20 个合并面，净少 40，实际报 100 张。验收建模片数以 dry-run 为准。
- 网表顶层 `format == "qaotu-netlist"`，`version == 1`。

## 坑与注意

- 组件角色由装配层 `metadata["qaotu"]` 声明，导出端不解析 `u{i}_*` 名字。
  未声明的组件不进网表。新 kind 走多边形通用路径。
  例外：`export_ir.validate_contract` 的 CLI 预检仍检查默认阵列的 `pf` /
  `u{i}_res`；`export_netlist` 本身按声明分派，库入口的新器件不受影响。
- 新 kind 可在同一份 metadata 里自带 `features`（局部 xy）、`ports`（数值公式）、
  `keepouts`、`bridge_spans` / `bridge_sizes`。导出端只做实例帧变换与通用排桥；
  渲染端按 `ports[].attach` 找实例、按 `features` 分组，都不认 kind。
- 端口 `formula` 是数值（`x_end_um` / `y_um` / `width_um` / `gap_um` /
  `orientation`），合同拒绝旧表达式字符串。
- 默认 `--out` 是 `src/out/u10_netlist.json`（受版本控制）；验证时务必传 `--out`。
- `export` CLI 没有 `--json`；argparse 会直接报未知参数。`build_hfss.py` 的
  `--json` 才是“旧路径已退役”并退出 2。旧 `u10_nb*.json` 归档在
  `archive/old-path/`，不要拿来比对。
- 合同拒绝绝对 `fillet_targets` 和 `aedt_commands`/`modeling_steps` 字段；
  它不拒绝字面量 `unary_union`——导出端本来就用一次 Shapely union 生成
  `merged_etches`，这是设计的一部分。
- 导出约 20 秒、约 7.3 MB。
- 沙箱 Bash 禁止写仓库外路径；`--out` 放 `src/out/_verify/`。
