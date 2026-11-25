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
`PYTHONIOENCODING=utf-8` 是为了避免 Windows 控制台 GBK 下日志里的
`µm` 触发 `UnicodeEncodeError`。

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

:: 旧导出命令附带写网表（生成 out/u10_nb.netlist.json）
..\..\.venv\Scripts\python.exe -m Qaotu.src.exporters.export_ir --units 10 --netlist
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
python build_hfss.py --netlist u10_netlist.json --fresh --arc ^
  --fillet-after-unite --fillet-um 1.5 --keep-etch ^
  --substrate --airbox --ports --port-termination lumped_rlc --solve

:: 正式：带桥
python build_hfss.py --netlist u10_netlist.json --fresh --arc ^
  --fillet-after-unite --fillet-um 1.5 --keep-etch --bridges ^
  --substrate --airbox --ports --port-termination lumped_rlc --solve

:: 无界面
python build_hfss.py --netlist u10_netlist.json --non-graphical ...
:: 或 set QSIM8_NON_GRAPHICAL=1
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
set QSIM8_RUN_AEDT=1
set QSIM8_NETLIST_JSON=D:\hch\qsim8\u10_netlist.json
..\..\.venv\Scripts\python.exe src\tests\test_render_netlist_live.py
```

（完整仓库里 `.venv` 在仓库根，把上面的 `..\..\.venv` 换成 `.venv`。）

## 排错签名

| 现象 | 先查 |
|:--|:--|
| `UnicodeEncodeError: 'gbk' codec` | 设 `PYTHONIOENCODING=utf-8`，或改用 `inspect_netlist.py` |
| `网表合同失败: ...`（导出） | `check_netlist_contract` 的 16 条规则，见 [03-contract.md](03-contract.md) |
| `netlist contract failed: ...`（渲染） | `check_netlist` 的 8 条规则；确认不是把旧 JSON 传给 `--netlist` |
| `--netlist ... 不是 qsim8 网表` | 旧路径 JSON 用 `--json`；新路径文件须有 `format=qsim8-netlist` |
| `cant_blend_vertex` | 目标顶点附近有接近退化的边；先看 `--fillet-probe` / 日志里的 `[fillet]` |
| 倒角切点偏 0.05 µm | 卫生锚点逻辑是否被改；见 [04-render-plan.md](04-render-plan.md) |
| 桥数不对 | 先核对 `bridges.seeds[].n` 逐段：feed_L/R 21、feed_M 135、支节各 56、每腔 4+3+4+6 |
| 腔短 500 µm | `last_arm_extra` 调腔前是否清零、调完是否恢复 |
| 耦合段上方有桥 | `keepouts` 的 `x_range_expanded` 是否生效 |
| `GetMeshOpNames` / `omeshmodule` 缺失 | pyaedt 版本路径不同；`build_hfss.py` 会退回 `oDesign.GetModule("MeshSetup")` |
| Eigenmode 端口无激励 | 正常：`--ports` 赋 50 Ω 集总 RLC |
| 空气盒顶不齐 | `--airbox` 的 z 范围应等于 Flip 顶面 |

## 本快照特有的一个红

在这份 `projects/Qaotu/` 评审快照里，直接跑测试会看到一类非代码失败：

1. **fixture 行尾**：`tests/fixtures/u10_nb_bridges.ref.json` 在 Windows 上
   是 CRLF，而 `geom_equiv.REF_MD5` 钉的是 LF 文件的 md5。
   把该文件按 LF 存回，或临时用一份 LF 副本：
   ```bat
   set QSIM8_REF_JSON=D:\path\to\u10_nb_bridges_lf.json
   ```
   `test_u10_replica` 会从 9/21 变成 20/21：只剩“冻结基准被改”这条守卫
   仍按磁盘上的 CRLF 文件判定。

器件层已经本地化到 `src/qlibrary/`，`designs/assemble.py` 直接 import
本地组件，因此 PF 共边测试（`test_source_butt_join`、`test_geometry`）
不再因为安装包里的旧版 `qiskit_metal.qlibrary.level5` 而红。

## 不要做

- 不要手改 `out/*.json`（含网表）；改 `spec.py` / `qlibrary/` 后重新导出。
- 不要用 `--netlist` 读旧路径 JSON，也不要用 `--json` 读网表。
- 不要在测试里 `write=True`；会改写产品 `out/`。
- 不要在没看 `[fillet] ... -> OK` 的情况下声称倒角成功。
- 不要把导出端和渲染端一起改而不重跑无桥 + 有桥两套导出与测试。
