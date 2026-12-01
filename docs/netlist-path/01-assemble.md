# 01 · 装配层：先有一个摆好的设计

> 入口：[`build_array()`](../../src/designs/assemble.py#L96)
> 快捷入口：[`build_u10()`](../../src/designs/assemble.py#L460) ·
> [`build_sample()`](../../src/designs/assemble.py#L473) ·
> [`build_swapped()`](../../src/designs/assemble.py#L489)

新路径不改装配：仍把 5 类器件拼成一个 `DesignFlipChip`。
导出阶段不再给它打建模补丁，改为序列化器件和摆放参数。

## 输入

- [`spec.py`](../../src/spec.py)：`UNITS`、`PITCH`、
  `RES_LENGTHS`、`COUPLING_LENGTHS`、`PF_OPTS`、桥模式等。
- 器件层：`Qaotu.src.qlibrary.*`（PF、MeanderHanger、Cbit、
  FlipUnit、QubitMoat）。

## 输出

一个 `DesignFlipChip`，组件命名固定：

```text
pf
u0_res  u0_cbit  u0_unit  u0_moat
...
u9_res  u9_cbit  u9_unit  u9_moat
```

导出层按这些名字取组件；改名会直接触发导出合同失败。

## 三个构建入口

| 入口 | 用途 | 特征 |
|:--|:--|:--|
| `build_u10()` | 10 比特复刻 | 默认 spec；交付网表来源 |
| `build_sample()` | 单腔小样 | 1 个单元、PF 2 支节；快速验证全流程 |
| `build_swapped()` | 换组件测试 | 在 `build_u10()` 基础上换 PF 2 支节、u0 大 Moat，重新 `fit_chips` |
| `build_transmon_swap()` | 换比特结构测试 | 把 `u0_unit` 换成上游 `TransmonStar`，改名 `u0_star`，仍声明为 unit 0 的 `flip_unit` |

四个入口最终都调用 `build_array()`，所以摆放规则只有一份。

## 装配不变量（导出会隐式依赖）

| 不变量 | 为什么导出依赖它 |
|:--|:--|
| 每个组件在 `metadata["qaotu"]` 声明 `{kind, unit}` | 导出端按声明枚举与分派，不再按 `u{i}_*` 名字取组件 |
| 调腔前 `last_arm_extra=0`，调完设回 500 µm | 否则腔长短 500 µm，网表里的臂长直接错 |
| Q 盘圆心间距 = `pitch`，残差 < 1 nm | 网表只记录 `pos_x/pos_y`，不再记阵列关系 |
| Cbit 用 `place_by_pin` 挂 `res.end`，再按金属中心线修正 | 网表里 Cbit 是独立实例，位置错就整体错 |
| Moat 半径 = `jj_outer_radius + 20 µm` | Moat 作为独立负片实例导出 |
| PF 锚定规则（默认 `PF_LAST_TURN_GAP`） | 决定 `pf` 的 `pos_x` 与整条阵列平移量 |
| 镜像 FlipUnit 在所有 rebuild 之后 | `orientation_deg` 直接写入实例 |

这些规则在 [`designs/assemble.py`](../../src/designs/assemble.py) 里有断言和日志；
改装配时先跑 `test_geometry.py` / `test_regressions.py`，再看网表数字是否变化。

## 导出层从装配里取什么

| 设计里的东西 | 网表里的字段 |
|:--|:--|
| `comp.options.pos_x / pos_y / orientation / chip` | 实例的 `pos_*_um`、`orientation_deg`、`chip` |
| `comp.qgeometry_table("poly")` 的 rings | 多边形实例的 `local_contours`（转回局部坐标） |
| 谐振器 options（腔长、臂长、间距、宽度、缝） | `meander_hanger` 实例参数 + `segments` |
| PF options（`L_bus`、`L_ext`、`w`、`gap_bus`、支节参数） | `purcell_filter` 实例参数 + 段 |
| 芯片尺寸 / z / 衬底 | `chips` |
| 组件几何里已倒的角（25 µm 转弯、颈部、支节 R） | `already_radiused` 特征名 |

> 单位：设计里是 mm，网表统一 **µm**。导出时 `* 1e3`，渲染端不再换算。

## 自检

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu
set PYTHONPATH=..;../..
..\..\.venv\Scripts\python.exe -m Qaotu.src.cli.run assemble
```

日志最后应看到 `[array] 10 单元，pitch=2263 µm，按腔长`、PF 两端距离、
芯片尺寸。下一步把这些数序列化，见 [02-export.md](02-export.md)。
