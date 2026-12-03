# Qaotu 工程变量表

![Qaotu 工程变量总览](VARIABLES.png)

> 参数源：`src/spec.py`  
> 当前规格：10 单元、单排、共享一条 PF 总线  
> 本工程默认不使用 AEDT design variables；网表用实例局部坐标 + 派生参数，
> 绝对坐标由渲染端计算。原生扫参是显式 opt-in：`export --native-sweep`
> 才会写 `variables` / `native_sweep`，默认导出仍是 `variables: {}`。
> `--native-unit all --native-span <µm>` 为 u0..u9 各写一条 `arm_i` /
> `res_length_i` 轴，样本按各单元自己的锚点生成；`--native-steps 3|5`
> 控制每轴样本数（3 = 两端 + 锚点）。

## 1. 工程变量总表

| 类别 | 参数 | 当前值 | 单位 | 说明 |
|:--|:--|--:|:--:|:--|
| 阵列 | `UNITS` | 10 | 个 | Q 盘数量 |
| 阵列 | `PITCH_MM` | 2.262742 | mm | 相邻 Q 盘圆心距离（1.6√2） |
| 阵列 | `UNIT_MIRROR` | None | — | opt-in 整单元镜像；None 关闭，`"x"` 关于 Q 圆心竖线镜像 |
| 阵列 | `MIRROR_UNITS` | None | — | 整单元镜像的单元号列表；None = 全部 |
| 阵列 | `BUS_WIDTH` | 10 | µm | 总线中心导体宽度 |
| 阵列 | `BUS_GAP` | 5 | µm | 总线两侧缝隙 |
| 衬底 | `SUBSTRATE_THICKNESS` / `H_UM` | 500 | µm | 与既有 HFSS（Pi_all / 工程 B）一致；C_chip / Q_chip 的 size_z 同步为此值。不是 Metal 默认 280 µm |
| 阵列 | `TARGET_FREQ_LO` / `TARGET_FREQ_HI` | 7.0 / 7.4 | GHz | 频率计划上下限 |
| 阵列 | `TARGET_FREQS` | 7.000000–7.400000 | GHz | 由 UNITS 均分；改比特数时自动重排 |
| 阵列 | `TARGET_QC` | None | — | 待优化填写，不参与几何 |
| PF | `PF_N_STUBS` | 4 | 根 | 上 2 + 下 2 |
| PF | `PF_STUB_OFFSET` | 4000 | µm | 下排接点相对上排的 ±x 偏移 |
| PF | `PF_L_BUS` | 30000 | µm | 上排两根支节接点之间的总线长度 |
| PF | `PF_LAST_TURN_GAP` | 6000 | µm | 默认定位基准（u9 → 最近支节）；启用下一行后不生效 |
| PF | `PF_FIRST_UNIT` | None | — | 可选：基准比特编号；与下一行同时给才生效 |
| PF | `PF_FIRST_TURN_GAP` | None | µm | 可选：基准比特第一转弯到最近枝节的距离 |
| PF | `PF_BUS_EXT_MARGIN` | 200 | µm | 下排接点外总线余量 |
| PF | `L1` / `L2` / `L3` / `L4` | 11280 | µm | 4 根支节长度 |
| PF | `L_bus` | 30000 | µm | 总线长度（显式） |
| PF | `L_ext`（请求） | 2000 | µm | 支节外伸长度请求值 |
| PF | `L_ext`（实际） | 4200 | µm | 自动放大到 4000 + 200 |
| PF | `d` | 100 | µm | 支节与总线中心距参数 |
| PF | `R` | 50 | µm | PF 转弯半径 |
| PF | `w` | 10 | µm | 总线线宽 |
| PF | `w_stub` | 20 | µm | 支节线宽 |
| PF | `gap_bus` | 5 | µm | 总线缝隙 |
| PF | `gap_stub` | 3 | µm | 支节缝隙 |
| 谐振器 | `RES_LENGTH_SHORTEN` | 500 | µm | 横臂公式先减、末段再加回 |
| 谐振器 | `RES_END_EXTENSION` | 500 | µm | 末端延伸 |
| 谐振器 | `RES_PITCH` | 50 | µm | 相邻横臂中心距 |
| 谐振器 | `TURN_FILLET` | 25 | µm | 转弯半径，不是 1.5 µm 倒角 |
| 谐振器 | `FIRST_TURN_GAP` | 100 | µm | 耦合段到第一臂的中心线间距 |
| 谐振器 | `FREQ_LENGTH_SLOPE_GHZ_MM` | 1.64 | GHz/mm | 频率→腔长局部修正斜率；④ 页可改 |
| Moat | `MOAT_CLEARANCE` | 20 | µm | 相对 JJ 枝节末端的余量 |
| Moat | 实际半径 | 176 | µm | JJ 枝节 156 + 20 |
| 倒角 | 半径 | 1.5 | µm | 网表 `splice.fillet` 特征类 |
| 倒角 | 目标数 | 122 | 个 | 5×N + 8×n + 4×N（N=10, n=4；含 PF A/B 8 个、支节尖端 8 个、Cbit bar/圆凹角 40 个） |
| 倒角 | 23° 线–弧尖角 | 10 | 个 | 每单元 1 个，含在 82 内 |
| 导出 | `BRIDGES` | — | — | 网表总是声明桥；渲染端 `--bridges` 决定是否建 |
| 导出 | `BRIDGE_MODE` | exact | — | 每单元按自己的 trace 布桥 |
| 导出 | `FLIP_PRIMITIVES` | False | — | opt-in：Flip Q 层金属写 `metal_primitives`（circle/arc/polyline） |
| 导出 | `OUT_NETLIST` | `out/u10_netlist.json` | — | 唯一导出文件名 |
| 端口 | `PORT_PINS` | p1、p2 | — | PF 两个端口 |
| 端口 | 端口阻抗 | 50 | Ω | Eigenmode 下赋 50 Ω 集总 RLC |

### 1.1 网表交付哈希（2026-12-03）

| 文件 | 字节 | sha256 |
|:--|--:|:--|
| `u10_netlist.json` | 6 419 470 | `289e93b14d339dc4ac5178b44c24c42564f0f3d6b38c9ed8a41e44f61e191a30` |
| `sample_netlist.json` | 660 929 | `3ffc8cceaa0d0cf65d5cba7130e5cd8c0a9158822b9e166b72ff4e971985ebd1` |
| `swapped_netlist.json` | 6 408 909 | `a88935484577af0478825d2e54857b3f5d1e40a6d88ccdad832a96436a9d5be1` |

## 2. 每单元独立变量

| 单元 | 腔长 `RES_LENGTHS[i]` (mm) | 耦合长度 `COUPLING_LENGTHS[i]` (µm) | 腔长反算频率 (GHz) | 目标频率 (GHz) |
|---:|---:|---:|---:|---:|
| u0 | 4.247899 | 200 | 6.999999 | 7.000000 |
| u1 | 4.221098 | 200 | 7.044444 | 7.044444 |
| u2 | 4.194633 | 200 | 7.088889 | 7.088889 |
| u3 | 4.168499 | 200 | 7.133333 | 7.133333 |
| u4 | 4.142687 | 200 | 7.177778 | 7.177778 |
| u5 | 4.117194 | 200 | 7.222222 | 7.222222 |
| u6 | 4.092012 | 200 | 7.266667 | 7.266667 |
| u7 | 4.067137 | 200 | 7.311111 | 7.311111 |
| u8 | 4.042562 | 200 | 7.355556 | 7.355556 |
| u9 | 4.018282 | 200 | 7.400001 | 7.400000 |

- 腔长是最终中心线总长，已含末段 500 µm；
- 耦合长度是与总线平行的耦合段长度；
- 反算频率只用于核对，几何以腔长为唯一依据。
- 腔长按 `H_UM = 500 µm` 由目标频率重算（相对旧的 280 µm 公式约短 0.26–0.28 µm）。

## 3. 当前导出结果

| 项目 | `u10_netlist.json` |
|:--|--:|
| 文件大小 (B) | 6,419,470 |
| 实例数 | 41 |
| 构造段 | 58 |
| 桥种子 / 桥座 | 57 / 571 |
| 构造片（默认合并负片） | 100 = 65 金属 + 20 合并负片 + 15 段原生负片 |
| 负片总数 | 35（旧原始路径 75；`--raw-etch` 回到 140 张构造片） |
| unite 步 | 25 |
| 倒角目标 | 122（顶层 `features`；含 Cbit bar/圆凹角 40） |
| 端口 | 2 |
| SHA256 | `289e93b14d339dc4ac5178b44c24c42564f0f3d6b38c9ed8a41e44f61e191a30` |

## 3.1 全单元原生扫参（opt-in）

默认导出不写 `variables` / `native_sweep`；下面参数只在显式
`--native-sweep` 时生效。

| 参数 | 说明 |
|:--|:--|
| `--native-unit all` | 为 u0..u9 各生成一条轴；`N` 仍是单单元 |
| `--native-axis arm` | 轴名 `arm_i`；`res_length` 对应 `res_length_i` |
| `--native-axis cl` | 实验：每单元 `cl_i` + `res_length_i` 两条轴，需 `--native-experimental-lc`；见 §3.2 |
| `--native-span <µm>` | 每个单元各自的包络半宽，即 `anchor±span`；与 `--native-lo/--native-hi` 互斥（cl 轴指 cl 半宽） |
| `--native-res-span <µm>` | 仅 cl 实验：`res_length_i` 半宽，默认 100 |
| `--native-steps 3\|5` | 每轴样本数，默认 5；3 = 两端 + 锚点（cl 实验固定四角+锚点+中心，忽略本项） |
| `--native-anchor <µm>` | 仅单单元使用；all 模式按各单元自己的臂长/腔长（cl 实验锚点固定为当前值） |

导出（10 个 arm 轴，不连 AEDT）：

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 ^
    --native-sweep --native-axis arm --native-unit all ^
    --native-span 10 --native-steps 3 ^
    --out projects\Qaotu\src\out\_verify\scratch\native-all\u10_native_all.json
```

- 每个单元的 trace/cut/臂桥配方只引用本单元的变量；臂桥份数固定
  （u0..u9 各 17 座，共 170）。
- 渲染端 `build --native-build` 按实例顺序建全部 `u*_res`，跳过配方
  覆盖的 trace/cut sheets 与 40 颗臂桥种子；失败即停。
- `L_c` 轴仍拒绝；`build_block` / `validate` / `check_native` 共用同一门禁，
  块内 `policy.l_c_allowed=false`（`NATIVE_L_C_ALLOWED=False`）；G3 未开放。
  实测验与“只动 `uN_res`、不动 Cbit/Flip/Moat/合并负片”的结论见
  `docs/netlist-path/18-lc-audit.md`。

## 3.2 桥离线检查（区间 / 原生）

- `build_hfss.py --check-plan` 从 `bridges.seeds` 重算 bus/stub/arm/total
  座数与 `plan.fingerprint`，空 seeds 拒绝；`bridges.seeds` 与
  `splice.seed_cs` 必须逐条一致。
- `--check-native` 重算 `native_sweep.fingerprint`，空 `bridges.seeds`
  拒绝；桥配方必须有 2 个桥墩 box。
- 两条检查都按整座桥 footprint 复查窗口/运行段：x/y、板宽 `b`、桥墩
  `c/d`；`b` 覆盖宿主槽宽、桥墩内沿不进入走线。
- 默认导出不变：`version: 1`、`variables: {}`、57 颗种子 / 571 座、
  三份交付网表 sha256 与上表一致。

## 3.3 单单元镜像（opt-in）

默认导出不启用；下面参数只在显式 `--unit-mirror x --mirror-units` 时生效。
镜像在导出端只应用一次：选定单元的谐振器 / Cbit / FlipUnit / Moat 作为
刚体关于该单元 Q 圆心竖线反射，端口 / 特征 / 禁区 / 桥跨度 / replica
帧同步变换。旧 `mirror=True` 的 FlipUnit 镜像仍在默认路径，但改走同一
通用路径（`keep_frame`），三份交付网表不变。

| 参数 | 说明 |
|:--|:--|
| `--unit-mirror x` | 开启整单元镜像 |
| `--mirror-units 1` | 只镜像 u1；逗号分隔可给多个，缺省全部 |
| `spec.UNIT_MIRROR` / `MIRROR_UNITS` | 等价的参数层默认值，默认 None |

导出（10 比特、只镜像 u1，不连 AEDT）：

```bat
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 ^
    --unit-mirror x --mirror-units 1 ^
    --out projects\Qaotu\src\out\_verify\scratch\mirror-transform\u1_mirror.json
```

交付物：`src/out/_verify/scratch/mirror-transform/u1_mirror.json`

| 项目 | 值 |
|:--|:--|
| 文件大小 (B) | 7,300,144 |
| sha256 | `3290d14f1a271660f393c95b3fd517766cc343265553027e93ab2de4c2f3dbb5` |
| 实例 / 构造段 | 41 / 58 |
| 桥种子 / 桥座 | 57 / 569 |
| 端口 / 倒角目标 | 2 / 82 |
| 离线 `--check` / `--dry-run` | 通过（100 张构造片、25 步 unite） |

相对默认 u10，镜像只改了 u1：`u1_res` 耦合中心
`-9201.936 → -7891.936 µm`，`u1_unit` 朝向 `405° → -405°`，
`u1_cbit / u1_unit / u1_moat` 的 Q 圆心不变；u1 内部
`res ↔ cbit` 距离仍 706.576 µm。桥座 571 → 569 是 u1 耦合禁区
移到 Q 圆心另一侧后，总线自由区间少两颗桥座。

镜像布局的视觉与连接需内网建模确认；离线只证明几何/合同。

## 3.4 Flip Q 层金属图元面（opt-in）

默认导出仍是 4 行金属 `local_contours`（Q_pad 1339 点、C1 各 249/250 点）。
显式 `--flip-primitives` 才把 Q_pad / C1_2 / C1_3 / C1_4 写成实例级
`metal_primitives`：

- `Q_pad`：`circle` r=66 + 两片 inner=0 扇形（轴 45°/225°，r=127，±12.5°）
  + 45° 引线 `polyline`（4 × 156 µm）；
- `C1_x`：`arc` 扇环 75→137 µm，±24°，轴 90°/180°/270°；
- 扇形线优先：扇环 `[Line,Arc,Line,Arc]`、实心扇形 `[Line,Arc]`；
- 每面带 1.5 µm 后倒角点（Q_pad 12、C1 各 4），渲染端在 unite 之后按
  世界坐标做 HFSS 后倒角；图元本身不烤圆角；
- 镜像走通用 frame transform：arc `start_deg -> 180-start`、
  `sweep_deg -> -sweep`，circle/polyline `x -> -x`；不调用
  `mirror_component_x`。默认 `mirror=True` 时整单元镜像与旧 FlipUnit
  镜像同轴复合，Q_pad 回到规范几何，相对默认镜像文件逐项镜像。
- replica：模板图元面倒角后由 `DuplicateAlongLine` 复制，10 单元顺序不变。

离线验收（`tests/test_flip_sector_recipe.py`）：图元并集 + 后倒角 vs 现有
轮廓 Hausdorff ≤0.016 µm，面积等效边界偏差 ≤0.0013 µm；尖角版 0.63 µm。

内网交付物（不连 AEDT，1 单元）：

| 文件（scratch） | 字节 | sha256 |
|:--|--:|:--|
| u1_flip.json | 579,398 | `2ac63d40ab01b875a84ba0d1733740f87feddae959d653a0c18938f70568437f` |
| u1_flip_mirror.json | 579,748 | `b6fb7e17e9b56f3fd9750a8e88ef7c346c3413ea274e31a4ea0e64593c94df9d` |

`u1_flip.json` 用默认 FlipUnit 镜像（引线朝左，远端 x≈−108.9 µm，谐振器在
Q 圆心左侧）；`u1_flip_mirror.json` 用 `--unit-mirror x --mirror-units 0`，
整单元镜像与默认 FlipUnit 镜像复合后 Q_pad 为规范几何（引线朝右，远端
x≈+108.9 µm），谐振器在 Q 圆心右侧，大空档随谐振器换到右侧。离线
`--check` / `--dry-run` 通过（4 个图元面 / 7 个图元 / 24 个后倒角点）。
内网需看扇形是否圆、Q pad 是否闭合、后倒角是否落在正确顶点。
- 单纯 `L_c` 轴仍拒绝；G3 未开放。

### 3.2 实验：10 单元 cl_i + res_length_i（默认拒绝）

只用于内网看谐振器几何，不开放交付、不声称 G3。必须显式加
`--native-experimental-lc`；不加时导出端、`--check-native`、
`--native-build` 一律拒绝。

```bat
rem 10 单元锚点模型：20 条轴（cl_i 190–240，res_length_i 当前腔长 ±100 µm）
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 ^
    --native-sweep --native-axis cl --native-unit all ^
    --native-experimental-lc --no-cache ^
    --out projects\Qaotu\src\out\_verify\scratch\lc-all-units\u10_lc_res.json

rem 只给一个单元做实验（例如 u3）
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 ^
    --native-sweep --native-axis cl --native-unit 3 ^
    --native-experimental-lc --out ...\u3_lc_res.json
```

内网建模机（`build_hfss.py` 单文件）：

```bat
python build_hfss.py --netlist u10_lc_res.json --check-native --native-experimental-lc
python build_hfss.py --netlist u10_lc_res.json --fresh --keep-etch --substrate ^
    --airbox --ports --bridges --native-build --native-experimental-lc
```

预期（改单个 `cl_i`，其它单元不动）：

| 项 | 变化 |
|:--|:--|
| 实例 `u{i}_res` | `pos_x − Δcl/2` |
| 臂长 `arm_length` | `− Δcl/4 + Δres/4` |
| 短接端 `res_shorted_end_ground` | `x − Δcl`（y 不动） |
| 耦合禁区左沿 | `x0 − Δcl`（右沿不动） |
| 本单元 4 组臂桥 `s0` | `+ Δcl/8 − Δres/8`（座数不变） |
| 同单元 `res_length_i` 轴 | 只动臂长与臂桥；短接端/禁区不动 |

已知限制：

- 桥只覆盖各单元的 17 座臂桥。总线/支节桥按锚点静态；**全 10 单元同时
  改到 240 时总线座位会变**，这份网表不能当桥合同或 G3 证据。
- AEDT 的 1.5 µm fillet 是建模时按顶点选一次；变量更新后短接端能否自动
  跟随需内网实测。`native_sweep.lc_fillet` 只给出离线目标表达式。
- 二维联合拟合残差上限 1e-3 µm；实际值写在每条轴的
  `max_residual_um`。单轴仍是 1e-6 µm。

## 4. 建模脚本

| 文件 | 大小 (B) | SHA256 |
|:--|--:|:--|
| `build_hfss.py` | 329,218 | `5fb25d881fcd7e7104da7c6b242abb585b4b8873ba145b041873be21b28e3117` |
| `check_model.py` | 8,427 | `C296319E32A95C24A691F7ACA8578FD3F3B6F017B63A4B6BEEECBD571449C3B9` |

正式建模参数：

| 参数 | 当前值 |
|:--|:--|
| 输入 | `--netlist u10_netlist.json`（`--json` 已停用） |
| 倒角 | unite 后按网表特征类，半径 1.5 µm；`--no-fillet` 关闭 |
| Cbit 蚀刻图元（opt-in） | `--cbit-etch-primitives`，默认关；验收或建面失败整组回退合并轮廓 |
| Cbit 金属图元（opt-in） | `--cbit-pad-primitives`，默认关；验收或建面失败整组回退 pad 轮廓 |
| 端口 | `--ports`（Eigenmode 50 Ω 终端） |
| 求解 | `--solve` |
| 无桥命令 | `python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch --substrate --airbox --ports --solve` |
| 带桥命令 | 同上，加 `--bridges` |

## 5. 修改入口

> 不想敲命令：双击 `建模助手.bat`，在「① 参数与导出」改完点「导出并建模」即可。
> 界面上的修改默认只影响本次导出；要点「写入 spec.py」才会改回唯一参数源。

| 要改什么 | 改哪里 |
|:--|:--|
| 比特数 / 阵列间距 | `spec.py` 的 `UNITS` / `PITCH_MM`（界面改比特数会自动重排目标频率并重算腔长） |
| 单腔腔长 | `spec.py` 的 `RES_LENGTHS[i]` |
| 单腔耦合长度 | `spec.py` 的 `COUPLING_LENGTHS[i]` |
| PF 支节数 / 偏移 | `spec.py` 的 `PF_N_STUBS` / `PF_STUB_OFFSET` |
| PF 总线 / 阵列相对位置 | `PF_L_BUS` / `PF_LAST_TURN_GAP`，或 `PF_FIRST_UNIT` + `PF_FIRST_TURN_GAP` |
| 谐振器转弯 / Moat | `TURN_FILLET` / `MOAT_CLEARANCE` |
| 桥开关 / 布桥方式 | `BRIDGES` / `BRIDGE_MODE` |
| 倒角半径 | `build_hfss.py --fillet-um`，默认 1.5 µm |

改完 `spec.py` 后重新导出：

```bat
set PYTHONPATH=projects;.
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --bridges
```

> `TURN_FILLET=25 µm` 是波导转弯半径；倒角统一为 1.5 µm。  
> Cbit C/D 角在导出端对 `etch_C_chip` 做 0.10 µm simplify，清掉布尔合并留下的约 0.036 µm 微小三角，使 `minimum_clearance > 1 µm`，并避免 AEDT `cant_blend_vertex`。  
> Cbit 蚀刻改为按外法线平移 gap 构造（不回心放大）：横臂端部 1.5 弧、脖子底部直角；bar 与圆 4 个凹角在组件里保持尖角，导出为 `cbit_bar_circle_concave`，在 subtract/unite 后由 HFSS 倒 1.5 µm。
