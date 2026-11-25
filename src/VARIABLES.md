# qsim8 工程变量表

![qsim8 工程变量总览](VARIABLES.png)

> 参数源：`src/spec.py`  
> 当前规格：10 单元、单排、共享一条 PF 总线  
> 本工程不使用 AEDT design variables；导出时所有尺寸展开为 JSON 绝对坐标。

## 1. 工程变量总表

| 类别 | 参数 | 当前值 | 单位 | 说明 |
|:--|:--|--:|:--:|:--|
| 阵列 | `UNITS` | 10 | 个 | Q 盘数量 |
| 阵列 | `PITCH_MM` | 2.262742 | mm | 相邻 Q 盘圆心距离（1.6√2） |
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
| 倒角 | 半径 | 1.5 | µm | 所有 `fillet_targets` |
| 倒角 | 地面目标数 | 66 | 个 | 5×N + 4×n，含 23° 10 个 |
| 倒角 | 23° 线–弧尖角 | 10 | 个 | 每单元 1 个，含在 66 内 |
| 导出 | `BRIDGES` | False | — | 默认无空气桥 |
| 导出 | `BRIDGE_MODE` | exact | — | 每单元按自己的 trace 布桥 |
| 导出 | `OUT_JSON` | `out/u10_nb.json` | — | 无桥输出文件名 |
| 端口 | `PORT_PINS` | p1、p2 | — | PF 两个端口 |
| 端口 | 端口阻抗 | 50 | Ω | Eigenmode 下赋 50 Ω 集总 RLC |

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

| 项目 | 无桥 `u10_nb.json` | 带桥 `u10_nb_bridges.json` |
|:--|--:|--:|
| 文件大小 (B) | 5,736,820 | 5,895,969 |
| 对象数 | 72 | 72 |
| 端口数 | 2 | 2 |
| 桥数 | 0 | 571 |
| 地面倒角目标 | 66 | 66 |
| `minimum_clearance` (µm) | 1.048 | 1.048 |
| SHA256 | `321BE651C0FB2F673AAB5F048628F52726E61DF6C4909E4B2CC1ED5B8E9AE9C2` | `32AAF094F262909F9607E3F480F5AE0A365EC87DC29ED27849B248BC974D3F60` |

## 4. 建模脚本

| 文件 | 大小 (B) | SHA256 |
|:--|--:|:--|
| `build_hfss.py` | 97,699 | `27486FC375EA18D70187FD159852B512E87836D16CDD0ED9B7142427606E71D0` |
| `check_model.py` | 8,219 | `0E825B4A46255542D6105D3221A4CFCC5F07370084ECC4759F4F7704CB5A8553` |

正式建模参数：

| 参数 | 当前值 |
|:--|:--|
| 倒角 | `--fillet-after-unite --fillet-um 1.5` |
| 端口 | `--ports`（Eigenmode 50 Ω 终端） |
| 求解 | `--solve` |
| 无桥命令 | `python build_hfss.py --json u10_nb.json --fresh --arc --fillet-after-unite --fillet-um 1.5 --keep-etch --substrate --airbox --ports --solve` |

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
