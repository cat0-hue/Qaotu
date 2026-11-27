# 08 · 命令与排错

## 环境

### 用户机（有 QM，负责装配 + 导出）

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu
set PYTHONPATH=..;../..
set PYTHONIOENCODING=utf-8
```

Python：`..\..\.venv\Scripts\python.exe`（本快照的 `.venv` 在上一层
`qiskit-metal-main\`；完整仓库里就是仓库根的 `.venv\Scripts\python.exe`）。
`PYTHONIOENCODING=utf-8` 可选；CLI 已加编码兜底，GBK 控制台不再崩，
但 `µm` 会显示成 `?`。

### 建模机（只有 pyaedt + 网表）

```bat
cd /d D:\hch\qsim8
python build_hfss.py --netlist u10_netlist.json ...
```

不需要 QM、不需要本仓库的 `src` 包，只需要：

- `build_hfss.py`
- 一份 `*netlist*.json`

## 全流程命令

### 1. 看参数 / 装配

```bat
..\..\.venv\Scripts\python.exe -m Qaotu.src.cli.run define
..\..\.venv\Scripts\python.exe -m Qaotu.src.cli.run assemble
```

### 2. 导出网表

```bat
:: 三个 hook（write=False 不写产品 out/）
..\..\.venv\Scripts\python.exe -c "from Qaotu.src.exporters.export_ir import export_u10_netlist as f; print(f()['meta'])"
..\..\.venv\Scripts\python.exe -c "from Qaotu.src.exporters.export_ir import export_sample_netlist as f; print(f()['meta'])"
..\..\.venv\Scripts\python.exe -c "from Qaotu.src.exporters.export_ir import export_swapped_netlist as f; print(f()['meta'])"

:: 真正写盘（会更新 out/u10_netlist.json）
..\..\.venv\Scripts\python.exe -c "from Qaotu.src.exporters.export_ir import export_u10_netlist as f; f(write=True)"

:: 正式导出命令（生成 out/u10_netlist.json）
..\..\.venv\Scripts\python.exe -m Qaotu.src.exporters.export_ir --units 10
```

### 3. 离线检查

```bat
:: 读现有网表：合同 + 计划 + 构造摘要
..\..\.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py

:: 指定文件
..\..\.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py src\out\sample_netlist.json

:: 现场装配 + 导出 + 检查（不写盘）
..\..\.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py --export u10
..\..\.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py --export sample
..\..\.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py --export swapped

:: 打印完整七步计划
..\..\.venv\Scripts\python.exe docs\netlist-path\inspect_netlist.py --plan
```

产品的 dry-run（走 `build_hfss.py` 自己的 CLI）：

```bat
..\..\.venv\Scripts\python.exe src\out\build_hfss.py ^
  --netlist src\out\u10_netlist.json --dry-run --ports --bridges
```

### 4. 联机渲染

```bat
:: 只检查
python build_hfss.py --netlist u10_netlist.json --check

:: 正式：无桥
python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch ^
  --substrate --airbox --ports --port-termination lumped_rlc --solve

:: 正式：带桥
python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch --bridges ^
  --substrate --airbox --ports --port-termination lumped_rlc --solve

:: 无界面
python build_hfss.py --netlist u10_netlist.json --non-graphical ...
:: 或 set QAOTU_NON_GRAPHICAL=1
```

### 5. 测试

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu
set PYTHONPATH=..;../..
set PYTHONIOENCODING=utf-8

..\..\.venv\Scripts\python.exe src\tests\test_netlist_contract.py
..\..\.venv\Scripts\python.exe src\tests\test_export_no_modeling.py
..\..\.venv\Scripts\python.exe src\tests\test_render_plan.py
..\..\.venv\Scripts\python.exe src\tests\test_patches_replaced.py
..\..\.venv\Scripts\python.exe src\tests\test_source_butt_join.py
..\..\.venv\Scripts\python.exe src\tests\test_u10_replica.py

:: 联机验收（会连 AEDT）
set QAOTU_RUN_AEDT=1
set QAOTU_NETLIST_JSON=D:\hch\qsim8\u10_netlist.json
..\..\.venv\Scripts\python.exe src\tests\test_render_netlist_live.py
```

（完整仓库里 `.venv` 在仓库根，把上面的 `..\..\.venv` 换成 `.venv`。）

## 排错签名

| 现象 | 先查 |
|:--|:--|
| `UnicodeEncodeError: 'gbk' codec` | 设 `PYTHONIOENCODING=utf-8`，或改用 `inspect_netlist.py` |
| `网表合同失败: ...`（导出） | `check_netlist_contract` 的 16 条规则，见 [03-contract.md](03-contract.md) |
| `netlist contract failed: ...`（渲染） | `check_netlist` 的 8 条规则；确认不是把旧 JSON 传给 `--netlist` |
| `--netlist ... 不是 Qaotu 网表` | 文件须有 `format=qaotu-netlist`（旧值 `qsim8-netlist` 兼容一版）；`--json` 已停用 |
| `cant_blend_vertex` | 目标顶点附近有接近退化的边；先看 `--fillet-probe` / 日志里的 `[fillet]` |
| 倒角切点偏 0.05 µm | 卫生锚点逻辑是否被改；见 [04-render-plan.md](04-render-plan.md) |
| 桥数不对 | 先核对 `bridges.seeds[].n` 逐段：feed_L/R 21、feed_M 135、支节各 56、每腔 4+3+4+6 |
| 腔短 500 µm | `last_arm_extra` 调腔前是否清零、调完是否恢复 |
| 耦合段上方有桥 | `keepouts` 的 `x_range_expanded` 是否生效 |
| `GetMeshOpNames` / `omeshmodule` 缺失 | pyaedt 版本路径不同；`build_hfss.py` 会退回 `oDesign.GetModule("MeshSetup")` |
| Eigenmode 端口无激励 | 正常：`--ports` 赋 50 Ω 集总 RLC |
| 空气盒顶不齐 | `--airbox` 的 z 范围应等于 Flip 顶面 |

## 本快照特有的一个红（已修复）

`tests/fixtures/u10_nb_bridges.ref.json` 和 `tests/fixtures/build_hfss_bd3ec9b3.py`
曾在 Windows 上被转成 CRLF，导致 md5 守卫失败。2026-11-27 已统一为 LF，
并在 `.gitattributes` 钉住 `eol=lf`。直接跑 `test_u10_replica` 应为 **21/21**，
`test_step2_gaps` 的快照自检也应通过。旧的 `QAOTU_REF_JSON` 覆盖仍然可用。

器件层已经本地化到 `qlibrary/`，`designs/assemble.py` 直接 import
本地组件，因此 PF 共边测试（`test_source_butt_join`、`test_geometry`）
不再因为安装包里的旧版 `qiskit_metal.qlibrary.level5` 而红。

## 不要做

- 不要手改 `out/*.json`（含网表）；改 `spec.py` / `qlibrary/` 后重新导出。
- 不要用 `--netlist` 读旧路径 JSON；旧路径已退役，旧 JSON 在 `archive/old-path/`。
- 不要在测试里 `write=True`；会改写产品 `out/`。
- 不要在没看 `[fillet] ... -> OK` 的情况下声称倒角成功。
- 不要把导出端和渲染端一起改而不重跑网表测试（无桥 / 有桥各一遍）。
