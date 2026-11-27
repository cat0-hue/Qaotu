---
name: verify-qaotu
description: 在 qiskit-metal 仓库根目录驱动 Qaotu 的网表流程并证明改动有效——CLI 的 define/assemble/export、网表合同与渲染计划、build --netlist 的 check/dry-run、面板自检、扫参。改 spec.py、designs/、exporters/netlist.py、export_ir.py、qlibrary/ 或 out/build_hfss.py 时使用。
---

# 验证 Qaotu

Qaotu（`projects/Qaotu/src`）是批处理工具，不是服务：用户跑命令、读日志、检查
网表。网表是唯一导出格式；旧 `--json` 绝对坐标路径已退役。

以下命令都在**仓库根目录** `D:\quibte_aotu\qiskit-metal-main` 执行
（cmd 里 `cd /d %REPO%`，bash 里 `cd /d/quibte_aotu/qiskit-metal-main`）。

## 启动

没有常驻进程。每条驱动命令独立运行。

```bat
cd /d D:\quibte_aotu\qiskit-metal-main
set PYTHONPATH=projects;.
set PYTHONUTF8=1
.venv\Scripts\python.exe -m Qaotu.src.cli.run define
```

`PYTHONUTF8=1` 推荐设置。CLI 已有编码兜底：GBK 控制台下不可编码的 `µ`
显示成 `?`，不再崩溃；设了 UTF-8 日志更好读。

就绪判据：`define` 打印 spec 表和 `out netlist = out/u10_netlist.json`，退出 0。

## 自检

```bat
.venv\Scripts\python.exe projects\Qaotu\.claude\skills\verify-qaotu\doctor.py
```

检查仓库根、venv 解释器、`qiskit_metal`/`Qaotu` 导入、stdout 编码、静态脚本、
`src/out/_verify/` 可写。pyaedt/AEDT 只报 INFO。

## 驱动

写进 scratch 目录，避免覆盖交付网表：

```bat
set RUN=%CD%\projects\Qaotu\src\out\_verify\scratch\my-run
mkdir "%RUN%"
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --out "%RUN%\u10_netlist.json" > "%RUN%\export.log" 2>&1
```

导出约 15 秒、约 5.2 MB。功能细节见 [features/](features/README.md)。

离线验证：

```bat
.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py --export u10
.venv\Scripts\python.exe src\out\build_hfss.py --netlist "%RUN%\u10_netlist.json" --check
.venv\Scripts\python.exe src\out\build_hfss.py --netlist "%RUN%\u10_netlist.json" --dry-run --ports --bridges
```

快速冒烟，每次改动先跑，内网建模机约 17 秒（2026-11-27 实测 17.2 s）：

```bat
cd /d D:\hch\qsim8
python build_hfss.py --netlist sample_netlist.json --fresh --substrate --airbox --ports --no-fillet
```

sample 是 5 个实例、19 张构造片、2 个端口；不带 `--bridges`、`--solve`、`--keep-etch`。它验证合同、构造、subtract、unite、端口和失败计数，不是几何验收。完整 10 单元、74 倒角、571 桥仍按下面的门禁和验收跑。

离线门禁，改完先跑，每条都要 `RESULT: PASS`。并行跑整套：

```bat
.venv\Scripts\python.exe projects\Qaotu\src\tests\run_all.py --quick
```

逐个跑：

```bat
.venv\Scripts\python.exe src\tests\test_netlist_contract.py
.venv\Scripts\python.exe src\tests\test_export_no_modeling.py
.venv\Scripts\python.exe src\tests\test_render_plan.py
.venv\Scripts\python.exe src\tests\test_patches_replaced.py
.venv\Scripts\python.exe src\tests\test_source_butt_join.py
.venv\Scripts\python.exe src\tests\test_regressions.py
.venv\Scripts\python.exe src\tests\test_merged_etch.py
.venv\Scripts\python.exe src\tests\test_build_guards.py
.venv\Scripts\python.exe src\tests\test_render_batching.py
```

GUI 由 agent 驱动无头自检：

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run gui --selftest
```

## 证据

一次证明分三部分，写在 `projects/Qaotu/src/out/_verify/` 下：

1. **动作日志**：`export.log`（`网表 ... 实例 41 桥 571`）。
2. **合同 + 计划**：`build_hfss --netlist --check` 输出 `netlist ok: 41 instances`；
   `--dry-run` 默认输出 `100 张构造片`（65 金属 + 20 合并负片 + 15 段负片），
   `--raw-etch` 输出 `140 张`；两者都是 unite 25 步、倒角目标 74、端口 2、桥 571。
3. **摘要**：把关键行和网表 sha256 复制到
   `_verify/evidence/<时间戳>/summary.txt`。

证明标准：

- 走用户路径（`python -m Qaotu.src.cli.run ...`），不调内部 setter。
- 用 `--out` 写 scratch；默认 `--out` 会覆盖 `src/out/u10_netlist.json`（受版本控制）。
- 检查网表与渲染计划，而不只是退出 0。
- 不要拿 `archive/old-path/` 的旧 JSON 当基准；它只作历史参照。
- 内网之外无法验证 AEDT 建模；`--check`/`--dry-run` 只证明合同和计划。

## 清理

```bat
rmdir /s /q projects\Qaotu\src\out\_verify\scratch\my-run
```

只删本次创建的目录。不要删 `src/out/*_netlist.json`、静态脚本或 `_verify/evidence/`。

## 辅助脚本

- `doctor.py`：只读环境自检；退出 0 表示值得驱动。

网表合同和计划由产品代码自己检查：`netlist.check_netlist_contract`（导出时）、
`build_hfss.check_netlist` + `plan_netlist`（渲染前），用上面的 `--check`/`--dry-run`
调用。

## 注意

- `--json` 已停用，传它会报错；只能用 `--netlist`。
- `--arc` / `--fillet-after-unite` / `--fillet-um` 仍被接受但不再使用；倒角固定
  在 unite 后按网表特征类做，`--no-fillet` 关闭。
- 提速开关默认关闭：`--unite-batch`（默认逐对）、`--fillet-fast-table`
  （默认逐点读表）、`--fillet-batch N`（默认 1）。开之前先用 sample 验证。
- **不要在 unite 路径里用 `hfss.modeler[name]`**：pyaedt 的 `__getitem__` 会
  触发整模型解析；批量 Unite 失败后这一步抛 AEDT API Error，gRPC 会话随之
  失效，后续 `GetModule` 只是症状。对象存活用 `GetMatchedObjectName`。
- 网表 `format` 是 `qaotu-netlist`；旧值 `qsim8-netlist` 兼容一版。
- Claude Code 沙箱 Bash 禁止写仓库外路径；产物放 `src/out/_verify/`。
- `build_hfss.py --check-api` 在本机退出 2，报缺 pyaedt，是环境事实。
- 冻结基准的 md5 按 LF 钉住（`tests/fixtures/*.ref.json`、
  `build_hfss_bd3ec9b3.py`）。Windows checkout 可能转 CRLF，先看 `.gitattributes`
  的 `eol=lf`；红了先查行尾，不要改 md5 或放宽断言。
- 删旧模块或旧测试前，先 grep `from <module> import` 和属性调用
  （如 `bh.check_netlist(`），再删；删后重跑上面的门禁。删掉
  `test_fillet_live` 时就是漏了这一步，`test_render_netlist_live` 的导入才暴露。

维护：应用变化后用 `/pstack:maintain-verification-skill` 更新功能地图。
