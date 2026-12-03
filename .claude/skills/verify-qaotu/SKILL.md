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

## 内网建模优先

几何和 AEDT 行为以建模机结果为准，离线 fake 替代不了真实布尔、弧段和倒角。

两种模式：

- **用户在场、能给内网反馈**：按下面 1–5，建模优先，针对性门禁。
- **用户不在场、独立开发**：不能把“待内网验证”当成完成。跑全量离线门禁
  （`--quick` + `SLOW`）再交付；每发现一个真实失败（日志、截图、探针），先把
  它固化成测试或检查（先红后绿）再修，修复后重跑全量；AEDT 行为一律标
  “未内网验证”，能写成探针的交付探针和命令。

流程：

1. 需要内网才能验证的改动，先准备**最小可验证模型**（优先 1 单元，如
   `u1_native.json`），不要先跑全量门禁。
2. 用户在内网建模，反馈现象和日志。
3. 反馈没问题：跑针对性离线门禁（live-build / native / 相关套件）；通过即完成，
   需要时再跑全量。
4. 反馈有问题：
   - 先跑针对性门禁。门禁失败 → 按失败修代码或测试，重新给最小模型。
   - 门禁通过 → 说明门禁漏了真实故障。把这次现象固化成新测试或检查
     （先红后绿），再修代码，然后重新给最小模型。
5. 最小模型通过后，才跑完整 u10 和全量门禁；全量用于合并/交付，不用于几何迭代。
   独立开发没有最小模型反馈时，直接跑全量并自动升级门禁。

## 驱动

写进 scratch 目录，避免覆盖交付网表：

```bat
set RUN=%CD%\projects\Qaotu\src\out\_verify\scratch\my-run
mkdir "%RUN%"
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --out "%RUN%\u10_netlist.json" > "%RUN%\export.log" 2>&1
```

导出约 20–40 秒、约 7.3 MB。功能细节见 [features/](features/README.md)。

离线验证：

```bat
.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py --export u10
.venv\Scripts\python.exe src\out\build_hfss.py --netlist "%RUN%\u10_netlist.json" --check
.venv\Scripts\python.exe src\out\build_hfss.py --netlist "%RUN%\u10_netlist.json" --dry-run --ports --bridges
```

快速冒烟，每次改动先跑，内网建模机约 20 多秒：

```bat
cd /d D:\hch\qsim8
python build_hfss.py --netlist sample_netlist.json --fresh --substrate --airbox --ports --bridges
```

sample 是 5 个实例、2 个端口、158 座桥；不带 `--solve`、`--keep-etch`。它同时验证
合同、构造、subtract、unite 批量、批量倒角、端口、桥和失败计数，不是几何验收。
判据：`failures=0`、`[perf] unite steps=5 calls=4`、`[perf] fillet targets=21
calls=4 done=21`、桥 158/158。完整 10 单元、82 倒角、571 桥仍按下面的门禁和验收跑。

离线门禁，改完先跑，每条都要 `RESULT: PASS`。并行跑整套：

```bat
.venv\Scripts\python.exe projects\Qaotu\src\tests\run_all.py --quick
```

套件清单只在 `run_all.py` 的 `QUICK` / `SLOW` 里维护，这里不再复制。单跑一个用：

```bat
.venv\Scripts\python.exe projects\Qaotu\src\tests\run_all.py --only test_merged_etch
```

按改动选测试，不必每次全量：

| 改动 | 跑什么 |
|:--|:--|
| 只改文档 / skill | 不用跑；最多 `test_changelog_sync`、`test_suite_registry` |
| 导出 / 合同 / 声明 | `test_netlist_contract`、`test_contract_registry`、`test_declaration_contract`、`test_contribution`、`test_delivery_hashes` |
| `build_hfss.py` / 渲染 | `test_render_plan`、`test_render_batching`、`test_build_guards`、`test_merged_etch`、`test_native_live_build`、`test_bare_out` |
| 桥 / 禁区 | `test_bridge_cache`、`test_bridge_range_plan`，加 `verify-bridge-keepout --max-units 3` |
| 面板 | `test_gui_panel` |
| `spec.py` / `qlibrary/` / 装配 | `--quick`；几何基线动了再加 `test_swap_components`、`test_swap_qubit` |
| 合 main 前 | `--quick`；共享层或交付前再跑全量 |

全量（`QUICK` + `SLOW`）留给合并门禁、交付前，或快速套件出现意外失败需要扩大范围时。

导出结果按源码内容指纹缓存在 `src/out/_verify/tests_cache/`：改 `spec.py`、
`qlibrary/`、`designs/`、`exporters/` 才失效，改渲染端或测试不失效。要强制
新鲜导出设 `QAOTU_TEST_NO_CACHE=1`。

GUI 由 agent 驱动无头自检：

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run gui --selftest
```

## 证据

一次证明分三部分，写在 `projects/Qaotu/src/out/_verify/` 下：

1. **动作日志**：`export.log`（`网表 ... 实例 41 桥 571`）。
2. **合同 + 计划**：`build_hfss --netlist --check` 输出 `netlist ok: 41 instances`；
   `--dry-run` 默认输出 `100 张构造片`（65 金属 + 20 合并负片 + 15 段负片），
   `--raw-etch` 输出 `140 张`；两者都是 unite 25 步、倒角目标 82、端口 2、桥 571。
3. **对象清点**：先打开建好的 `.aedt`（build 结束会释放 desktop，
   `check_model.py` 只连当前会话），再跑 `check_model.py`。对象总数：不建桥
   58、建桥 1771。
4. **摘要**：把关键行和网表 sha256 复制到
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
- 默认批量：`--fillet-batch` 6、`--unite-batch`（用 `--no-unite-batch` 回到
  逐对）。`--fillet-fast-table` 仍默认关闭（逐点读表）。
- `--verify-booleans` 默认关闭：subtract 前后读地拓扑做形状校验，复杂模型上
  可能耗时数分钟。默认只验“没抛异常 + 地面还在”。
- **会话中途的任何对象/几何检查都用 raw oeditor**（`GetMatchedObjectName`、
  `GetFaceIDs`、`GetVertexIDsFromObject`），不要用 `hfss.modeler[name]`：
  pyaedt 的 `__getitem__` 会触发整模型解析，复杂模型上慢到数分钟，批量 Unite
  失败后还会抛 AEDT API Error 把会话带死。
- `GetModule("BoundarySetup")` 在末尾报错时先看上一段：若 PEC 已打
  `没有可赋值的存活 Sheet`，说明会话更早就已失效，根因不在端口。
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
