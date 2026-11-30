# 05 · 联机渲染：网表 → AEDT 模型

> 入口：[`render_netlist()`](../../src/out/build_hfss.py#L2942)
> CLI：[`_main_netlist()`](../../src/out/build_hfss.py#L3486)
> 只依赖 pyaedt + 网表；**建模机不需要 QM**。

## 调用时机

```text
python build_hfss.py --netlist <网表.json> [正式旗标] [--bridges]
        │
        ├─ 读 JSON → is_netlist() → check_netlist()
        ├─ --check     只做合同检查
        ├─ --dry-run   render_netlist(data, ...) 不带 hfss → 只返回构造摘要
        └─ 否则        connect() → 可 insert_design() → render_netlist(..., hfss=hfss)
                        → finish_session()
```

`render_netlist()` 自己也能作为库函数调用；传 `hfss=` 复用它管理的会话，
不传且 `cfg["connect"]` 为真则自己连、自己收尾。

## 11 步建模顺序

| # | 步 | 实现要点 |
|--:|:--|:--|
| 1 | 读合同 | `check_netlist()`；失败直接 `ValueError` |
| 2 | 算构造数据 | `construct_sheets`、`feature_fillet_targets`、`netlist_ports`、`netlist_bridge_items`、`unite_steps` |
| 3 | 建地平面 | 每片芯片一张 `ground_*` sheet，Global 坐标 |
| 4 | 相对坐标系 + 构造 | 每个实例建 `CS_<name>`（原点 `pos`，x 轴按 orientation）；在该 CS 里画局部段/轮廓，画完切回 Global |
| 5 | 减负片 | `ground − (etches ∪ metals)`，`keep_originals=True`；默认删负片，`--keep-etch` 保留并合并 |
| 6 | 成对 unite | 按 `unite_steps()`：支节 → 总线 → 地；谐振器短接端 → 地；Cbit 焊盘 → 地 |
| 7 | 特征类倒角 | unite 之后，对存活地面按 `feature_fillet_targets` 倒 1.5 µm |
| 8 | PEC | 对 unite 后仍存活的金属 sheet 统一赋 Perfect E |
| 9 | 端口 | 按公式建 sheet + 积分线；Eigenmode 下赋 50 Ω 集总 RLC |
| 10 | 空气桥 | 每颗种子建 1 座，再 `DuplicateAlongLine` 复制 n−1 座；桥面 PEC sheet、桥墩 3D solid |
| 11 | 衬底/空气盒 → 负片网格 → 求解设置 | 几何全部完成后再设负片 non-model + 10 µm 长度网格；Eigenmode Setup1 只建不 analyze |

### 为什么用相对坐标系

- 局部几何只存一次，实例摆放靠 CS 完成；不再把每个坐标烤到全局。
- `_PART_CS` 与 `PartCoordinateSystem` 同步，避免 gRPC 下部件坐标系
  与工作坐标系不一致。
- 段（`segments`）优先用 AEDT 官方 Arc 段；建面失败时回退折线。

### 倒角选点（步骤 2 修过的联机 bug）

AEDT 2023.1 + PyAEDT 0.26.3 上，`Object3d.vertices` 的返回顺序相对
`vertex_positions` 是反的。旧实现按下标 zip，倒角会打到错误顶点。

现在的做法：

- [`_vertex_table()`](../../src/out/build_hfss.py#L742) 按真实顶点位置建表；
- [`pick_fillet_vertex()`](../../src/out/build_hfss.py#L824) 只接受
  距目标 ≤ `FILLET_PICK_TOL_UM = 0.5 µm` 且夹角 < `FILLET_TANGENT_DEG = 170°` 的尖角；
- 顶点 id 过期（stale）时重读并重选，打印 `[fillet] stale id=...`；
- 联机用 `oEditor.GetVertexPosition` 再核对。

判据：日志必须出现每个目标的 `[fillet] ... -> OK`；有 `FAILED` 就
视为失败，不能只看退出码。

### 空气桥

- 网表只给种子（起点、节距、座数、尺寸 key、区间、芯片）。
- 渲染端建 1 座标准桥，再 `DuplicateAlongLine`。
- 桥面是 PEC sheet，桥墩是 3D solid；颜色在 unite/fillet 之后统一刷。
- u10：57 颗种子 → 571 座。

### Eigenmode 设置

[`_netlist_eigen_setup()`](../../src/out/build_hfss.py#L3196)：

- `Setup1`，`Eigenmode`
- 最低 `6.5 GHz`（`--eigen-min-ghz` 可覆盖）
- 模式数 = 比特数（`--eigen-modes`）
- `99 passes`，`ΔF = 1%`，只收敛实频
- 只建 setup，不 `analyze`

端口在 Eigenmode 下没有激励是正常的：`--ports --port-termination lumped_rlc`
给端口赋 50 Ω 集总 RLC，用于 loaded Q。

## 失败语义

`render_netlist()` 返回：

```python
{"failures": [...], "unite_ok": bool, "fillet_ok": bool,
 "bridges_ok": bool, "n_sheets": ..., "fillet_targets": {...},
 "n_ports": ..., "n_bridges_expected": ..., ...}
```

- `failures` 非空 → CLI 退出码 2（`exit_code_for`）。
- unite 缺对象、倒角找不到顶点、端口数量不符、桥座数不符，都进 `failures`。
- 不因为“大部分成功”返回 0。

## 正式命令

### 建模机（不装 QM）

```bat
cd /d D:\hch\qsim8

:: 无桥
python build_hfss.py --netlist u10_netlist.json --fresh --arc ^
  --fillet-after-unite --fillet-um 1.5 --keep-etch ^
  --substrate --airbox --ports --port-termination lumped_rlc --solve

:: 带桥
python build_hfss.py --netlist u10_netlist.json --fresh --arc ^
  --fillet-after-unite --fillet-um 1.5 --keep-etch --bridges ^
  --substrate --airbox --ports --port-termination lumped_rlc --solve

:: 只检查 / 只出计划
python build_hfss.py --netlist u10_netlist.json --check
python build_hfss.py --netlist u10_netlist.json --dry-run --ports --bridges
```

说明：

- `--arc`、`--fillet-after-unite`、`--fillet-um` 是旧路径旗标；为了和面板
  `DEFAULT_BUILD` / 联机测试 `OFFICIAL_FLAGS` 保持同一条命令而保留。
  新路径的圆弧来自 `segments`，倒角半径来自 `splice.fillet.radius_um`；
  要关闭倒角用 `--no-fillet`。
- `--non-graphical` 或环境变量 `QAOTU_NON_GRAPHICAL=1` 可无界面启动；
  `--graphical` 覆盖。
- `--reuse-project` 复用同名工程，否则按时间戳新建。

### 用户机（有 QM，先生成网表）

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu
set PYTHONPATH=..;../..
set PYTHONIOENCODING=utf-8
..\..\.venv\Scripts\python.exe -c "from Qaotu.src.exporters.export_ir import export_u10_netlist as f; f(write=True)"
:: 生成 src/out/u10_netlist.json，再拷到建模机 D:\hch\qsim8
```

## 联机实测（2026-11-24，AEDT 2023 R1）

| 项 | 无桥 | 有桥 |
|:--|--:|--:|
| 退出码 | 0 | 0 |
| 倒角 | 82/82（切点偏差 ≤ 0.0156 µm） | 82/82（同左） |
| 对象数 | **58**（3 实体 + 55 面） | **1771**（1145 实体 + 626 面，`AB_` 1713） |
| 桥板 | 0 | **571** |
| 端口 | 2 × 50 Ω RLC | 2 × 50 Ω RLC |
| 求解 | 建 Setup1，未 analyze | 同左 |

> 82 = 66（5N+4n）+ 8（PF A/B）+ 8（支节金属尖端）。旧路径只有 66 个
> 目标；新路径把 A/B 与尖端也纳入，变成 82/82。
>
> 无桥 58 与有桥 1771 是 `test_render_netlist_live.py` 的验收数字；
> 改几何/桥型后要同步改测试与这里。

## 收尾

`_main_netlist()` 在 `finally` 里调用 `finish_session(hfss, cfg)`：

- 自己启动的无界面桌面：存盘再关；
- 外部会话：按 `--close-desktop` 决定是否关，否则只断开。

日志与 `out/*.aedt*` 不入 git。
