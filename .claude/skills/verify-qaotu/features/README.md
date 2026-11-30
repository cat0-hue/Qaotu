# Qaotu 功能地图

每个用户可见功能一个文件。每个文件说明：用户怎么到达它、怎么从仓库根目录驱动它、
什么可观察的终态能证明它工作。地图是长期维护的验证来源；只驱动一个方便入口的证明，
在地图列出其他入口时不算完整。

所有命令都在 `D:\quibte_aotu\qiskit-metal-main` 执行，并设置
`PYTHONPATH=projects;.` 与 `PYTHONUTF8=1`。

| 功能 | 入口 | 证明 |
|---|---|---|
| [01 设计参数](01-design-parameters.md) | `run define`、`run assemble` | spec 表 + 10 个 Q 圆心落在 pitch 网格上 |
| [02 导出网表](02-export-json.md) | `run export` | 41 实例 / 58 段 / 82 倒角特征 / 571 桥 |
| [03 AEDT 建模与检查](03-aedt-build-check.md) | `out/build_hfss.py --netlist --check\|--dry-run` | 合同通过；dry-run 100 片 / 25 步 / 82 倒角；真实建模需要 AEDT |
| [04 GUI 面板](04-gui-panel.md) | `建模助手.bat`、`run gui --selftest` | 仓库内 `LOCAL=True`、裸 `out/` 拷贝 `LOCAL=False`，两者都 `SELFTEST OK` |
| [05 扫参](05-parameter-sweep.md) | `-m Qaotu.src.cli.sweep stage1\|stage2\|final` | 带 `meta.sweep` 的网表 + CSV + `run_builds.bat` |

四个子命令（stage1 / stage2 / final / bridge-ab）都有离线配方；只有真实的
Qc/f 读取和桥影响对照需要内网求解。

默认 10 单元设计（`spec.UNITS = 10`、4 根支节）产出
**41 实例、58 段、100 张构造片（dry-run 口径）、25 步 unite、82 个倒角目标、2 端口**，
`exact` 模式 **571 座桥（57 颗种子）**。`inspect_netlist` 打印的 140 张是
不消费合并负片的原始构造口径，见 02。

数量会随 `spec.UNITS`、`spec.PF_N_STUBS`、`PITCH` 变化；以导出与 dry-run 日志为准。
