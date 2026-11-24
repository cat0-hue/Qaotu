# qsim8：把关键尺寸导入成 AEDT 设计变量（PyAEDT 2024.2）

日期：2026-11-24（Asia/Shanghai）  
范围：可行性与限制，不改用户代码。空气桥在扫参范围内是否仍压在线上，由 Action 计算，本文不重复算桥坐标。

官方依据：

- 变量：[Variables](https://aedt.docs.pyansys.com/version/stable/User_guide/variables.html)、[VariableManager](https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.application.variables.VariableManager.html)、[set_variable](https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.application.variables.VariableManager.set_variable.html)
- 扫描：[Optimetrics](https://aedt.docs.pyansys.com/version/stable/API/Optimetrics.html)、[ParametricSetups.add](https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.modules.design_xploration.ParametricSetups.add.html)
- 几何：[create_rectangle](https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.modeler.modeler_3d.Modeler3D.create_rectangle.html)（`origin` / `sizes` 可收表达式）、[move](https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.modeler.modeler_3d.Modeler3D.move.html)、[create_coordinate_system](https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.modeler.modeler_3d.Modeler3D.create_coordinate_system.html)（底层 `CreateRelativeCS`）
- HFSS：只有**独立变量**能进 Optimetrics；因变量和复数变量不行。见 [Choosing a Variable to Optimize](https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v252/en/Subsystems/HFSS/Content/Variables/ChoosingaVariabletoOptimize.htm)。

工程对照：`VARIABLES.md`、`out/build_hfss.py`、`lib/bridges.py`、`sweep.py`、`lib/resonator_tools.py`、`level5/hanger_resonator.py`；几何样本为 `out/u10_nb.json` / `u10_nb_bridges.json`（2026-11-24 导出）。

---

## 1. 结论

当前模型**不能**在已建成的 sheet 上“补几个 Design Properties”就得到可靠的 Optimetrics。`build_hfss.py` 把 JSON 里的绝对坐标写成数值 polyline（再用 unite、按绝对坐标倒角），工程里没有设计变量。`VARIABLES.md` 也写明了这一点。

AEDT 变量只有写进建模历史里的尺寸或位移表达式，才会带动几何。只在变量表里添加、不挂到任何操作上，扫描不会改图。

可行路径有三条：

1. **继续走现有 `sweep.py`**：改 `spec` → 重导出 JSON（含重新布桥）→ 每点重建 HFSS。这是扫腔长、耦合长度、PF 总线/支节的稳妥做法。
2. **在现有 build 上，只把本来就是 box / 边界的量改成表达式**：衬底厚度、空气盒高度、端口阻抗。这两类立刻能进 Optimetrics，几乎不动平面金属和桥。
3. **真正的 AEDT 参数扫描**：从建模起就用矩形段 + 圆弧/倒角的构造式几何，`origin`/`sizes` 写变量名；空气桥挂在与 CPW 同一相对坐标系上。这是改 build 路径，不是给现成 1000 点 polyline 打补丁。

不建议：把已有 `trace_u*_res`（约 24 段，备用环约 1040 点）或 `bus_pf`（45 段 / 333 点）的顶点批量改成表达式。历史还在理论上可改，但后面还有对地 subtract、unite，以及 JSON 里的绝对 `fillet_targets`，重生时倒角很容易对不准。

---

## 2. 现在几何是怎么进 AEDT 的

参数源是 `spec.py`，导出时全部展开成 µm 绝对坐标，见 `VARIABLES.md` 开头说明。`build_hfss.py` 再用这些数建面：

- `add_sheet` / `add_polyline_segments`：`create_polyline` 的点是 Python 浮点，例如 `pts = [(x, y, z_um), ...]`，不是 `"x0+L"` 这类表达式。
- 衬底和空气盒是 `create_box`，尺寸已经写成带单位的字符串，但内容是 f-string 算死的数字，例如 `f"{t_base}um"`，不是变量名 `H_sub`。
- 空气桥：JSON 里每座桥有绝对 `xc`/`yc`；`build_bridges` 用 `create_rectangle` / `create_box` 建种子，坐标同样是 `f"{b['xc'] - a/2}um"` 这种字面量，再 `duplicate_along_line(..., [f"{dx:.6f}um", "0um", "0um"], clones=len(run))`。`clones` 是整数。当前 `u10_nb_bridges.json` 有 571 座桥。

正式建模还会：金属与地布尔、`--fillet-after-unite`（默认 1.5 µm，目标点是绝对坐标）、端口 sheet 也是绝对四角（当前 PF 口在 x = ±19200 µm，即 `L_bus/2 + L_ext`）。这些步骤都会把“改一个长度变量、整图跟着重生”这条路变窄。

`build_hfss.py` 里对 `GeometryModeler._check_material` 的 gRPC patch（避免每次建图元走 `GetVariables`）只影响**材料名检查**，并不表示 2024.2 gRPC 不能用设计变量。变量走的是 `ChangeProperty` / `hfss["name"] = "10um"`。

---

## 3. PyAEDT 2024.2 的官方做法

创建设计变量（局部）或项目变量（`$` 前缀）：

```text
hfss["L_arm_u0"] = "846um"
hfss["$H_sub"] = "500um"
# 或
hfss.variable_manager.set_variable("L_arm_u0", expression="846um", sweep=True)
```

`set_variable(..., sweep=True)` 的 sweep 是求解索引/后处理加速，**不是**已经加入 Optimetrics。进扫描还要再加 parametric setup。只有独立变量能扫；写成 `L_tot/4` 的因变量不能作为 Optimetrics 主变量。

几何必须在创建（或后续 Move）时吃表达式，例如：

```text
hfss.modeler.create_box(["X0", "Y0", "-H_sub"], ["W", "L", "H_sub"], name="Base_Silicon")
hfss.modeler.create_rectangle(orientation="XY", origin=["xc-a/2", "yc-b/2", "h"], sizes=["a", "b"])
hfss.modeler.move(["trace_u0_res", "AB_res_run0_u0_plate", ...], ["dX", "0", "0"])
```

相对坐标系：`hfss.modeler.create_coordinate_system(origin=["x_ref", "y_ref", "0"], reference_cs="Global", name="CS_u0")`，再在该 CS 下建桥或把桥移进去。之后只改这个 CS 原点上的变量，金属和桥一起动。

参数扫描：

```text
hfss.parametrics.add("H_sub", "500um", "280um", "20um", variation_type="LinearStep")
```

`add` 的 `variation_type` 为 `LinearCount` / `LinearStep` / `LogScale` / `SingleValue`。可按变量再补 variation。

限制（和本工程直接相关）：

- 变量不出现在历史表达式里，扫描就是空转。
- 扫参不能改拓扑：对象个数、`DuplicateAlongLine` 的 clones、转弯数、支节根数，中途都应保持不变。
- 导入体或清除过历史的对象，要先 `Modeler > Generate History` 才有可改的尺寸项；即便如此，数值点也不会自动变成变量。
- 表达式不要重复写单位（变量值已带 `um` 时，引用处只写变量名）。本工程 `model_units` 是 `um`。
- `move_face` / `move_edge` 官方有 API，但对已经 subtract/unite/fillet 的 2D 地平面，选边不稳定，不适合作为主方案。

---

## 4. 哪些尺寸适合做 AEDT 变量

判断标准：改这个量时，几何是不是“一个尺寸或一次刚体位移”，还是要重布整条中心线、倒角和桥。

| 尺寸 | 适合程度 | 说明 |
|:--|:--|:--|
| 衬底厚度 `H_sub` / flip 厚度 | 高，可在现有 build 上改 | `Base_Silicon` / `Flip_Silicon` 已是 box。把 `SizeZ` 和原点 z 改成 `H_sub`。空气盒高度应写成 `H_sub + gap + H_flip`（当前盒与两片硅外表面齐平）。平面桥位不变。 |
| 空气盒平面范围 | 中高 | 也是 box；与地平面范围绑定。若只扫高度，不必动 XY。 |
| 端口阻抗 / 集总 R | 高 | 边界参数，与几何和桥无关。 |
| 倒角半径 1.5 µm | 中 | 若 Fillet 操作的半径本身是变量，可以扫。不要靠绝对 `fillet_targets` 去“跟随”变形后的顶点。 |
| 末端延伸 `RES_END_EXTENSION`（只加长最后一臂开口） | 中，且需构造式重建 | 组件里这是 `last_arm_extra`，加在末段方向上，倒角之前。只动这一段时，前几臂和耦合段可不动，桥也比较好比齐。**但这不是当前调腔的主变量。** |
| 腔臂长 / 总腔长 `RES_LENGTHS` | 低（现模型）；构造式后仍要谨慎 | 现行装配用 `_tune_resonator_length`：先把 `last_arm_extra` 置 0，按目标总长解出**共用的** `arm_length`，再把 500 µm 加回末臂。`xl = x1 - arm_length`，四根横臂一起变长，左侧转弯整体平移。Cbit / Flip / moat 跟末臂端走。现成的一张 `trace_u*_res` 面无法用单个 Size 表达这一点。 |
| 耦合长度 `COUPLING_LENGTHS` | 低（现模型） | 局部定义是以原点为中心：`±coupling_length/2`，右端 `x1` 下转弯，且 `xl = x1 - arm_length`。改耦合长度会同时改耦合段两端、第一转弯位置、整段 meander 的 x，以及 `feed_M` 上因耦合禁布而打断的桥簇缺口。不是刚体平移。现行 `sweep.py` 的 stage1 正是扫这个量，适合重导出。 |
| PF 支节长 `L1…L4` | 中，需先拆开 | 导出后支节已并进单一对象 `bus_pf`（45 段），不能在这张面上单独拉一根支节。要变量，需在 unite 前把支节建成独立矩形或路径，长度用 `L1` 等。若只延长水平段开口、接点不动，已布桥区间可以保持不动。 |
| PF 总线 `L_bus` / `L_ext` | 低 | 改变端口位置、地平面范围、feed 三段长度、单元相对支节的对齐。feed 段桥的跨度会变，不重布就会在两端多出空段或让桥悬空。 |
| 单元间距 `PITCH_MM`、支节数、转弯半径、线宽/缝 | 不适合做连续 Optimetrics | 改的是阵列拓扑、桥型或曲线；线宽/缝还会破坏桥墩相对缝的工艺约束（`bridges.py` 的 `sg`、`m`）。 |

补充：若将来为了“好挂变量”而改成**只扫 `last_arm_extra`、臂长固定**，那是另一族几何，和现在按总长重解 `arm_length` 的优化定义不一致。是否采用要单独决定；Action 的“桥是否还在线上”也应按实际采用的那一族来算。

---

## 5. 不重布桥时，变量该怎么挂

前提：扫参范围内**不增加、不删除、不重排**桥；间距仍按导出时的 200 µm 固定间距冻住。桥还能否落在线上，留给 Action 的数值结论。下面只说挂法，避免金属动了桥还停在绝对坐标上。

原则：每段 CPW 和它自己的 `AB_*` 必须挂在**同一个相对坐标系**，或写进**同一次**带变量的 `Move` / `DuplicateAlongLine` 历史。不能出现“金属的点用变量重生、桥的 `xc`/`yc` 仍是导出时的字面量”。

建议挂法：

1. 按现有分段编组：`feed_L` / `feed_M`（可能被耦合段拆成多簇，代码里已 `_split_runs`）/ `feed_R`、`stub1…4`、`res_run*_uN`。
2. 每组一个相对 CS，原点放在该段中心线的参考点（例如该段仍会保持不动的一端，或种子桥的中心）。在该 CS 下用局部坐标建种子桥，或建完再移入该 CS。
3. 只让这个 CS 的原点（或该组共同的 `Move` 向量）成为变量。这样扫的是整段一起平移，桥相对中心线的局部 `(x, y)` 不变，横向不会离开 CPW。
4. 若只做沿走线方向的**末端延伸**（开口端变长、已布桥区间的起点和中心线 y 不变）：不要移动已布桥区间的 CS，只拉开口端的金属。已有桥的局部坐标不动，就仍压在线上。加长后超出原 200 µm 名义间距的那一截暂时没有新桥，这是工艺取舍，不是错位。
5. `DuplicateAlongLine` 的间距可以改成变量，但 `clones` 必须保持整数且扫参中不变。线段缩短时，末尾几座会伸出直段；这正是“不重布”的硬限制，不能靠 Optimetrics 自动减桥。

不重布时不要挂到 AEDT 变量上的量（会让桥离开 CPW 或离开工艺位置）：

- 线宽 / 缝（桥型 `s`、桥墩对缝的 `sg` 会坏）
- 该段中心线的 y、转弯半径、第一转弯间距
- 现行定义下的总腔长（四臂 `arm_length` 一起变，左侧端点平移，所有 `res_run*` 的布桥区间都在动）
- 耦合长度（耦合段两端和 `feed_M` 缺口一起动）
- `L_bus` / `L_ext`（feed 段长度和端口位置都变）

`BRIDGE_MODE=template`（只算 u0 再按间距复制）比 `exact` 更不适合在 AEDT 里直接扫各单元腔长；默认是 `exact`。

当前种子桥的坐标是字面量，不是表达式。要按上面挂变量，必须在 build 时改用 CS + 表达式；在已经建好的工程里事后改 571 座桥的创建坐标，不现实。

---

## 6. 重导出重建 vs 真正的 AEDT 参数扫描

现行 `sweep.py`（`stage1` 扫公共耦合长度，`stage2` 逐单元扫腔长，`bridge-ab` 做桥影响标定）只负责导出一批 JSON 和内网批处理脚本，每点调用 `build_hfss.py --fresh ...` 建一个新工程。这就是“改参 → 重导出 → 重建”。

| | 重导出 JSON 后重建 | 同一设计里的 AEDT Optimetrics |
|:--|:--|:--|
| 几何 | 每次按 Metal 公式重算中心线、蚀刻、倒角、端口、芯片范围 | 只重生历史里写了表达式的尺寸；转弯数、桥数、对象数保持不变 |
| 空气桥 | 每次按 200 µm 规则重布，数量和位置可以变（当前 10 单元带桥 571 座） | 不重布则桥数冻结；必须与金属共 CS。范围一大，就要靠 Action 的结论决定能否用 |
| 倒角 / 布尔 | 按新顶点重新 filleted | 若仍用绝对 `fillet_targets`，变形后会对不准；要用历史里的半径或随边重生的倒角 |
| 求解 | 每点完整建模、剖分、求解；不能在 GUI 里拖滑条 | 同一设计内改变量，几何更新更快，网格可尝试 morph（不保证对这种多缝 CPW 稳定），可在 GUI 微调 |
| 和现流程的关系 | 已实现，适合腔长、耦合、PF、开关桥 | 适合衬底/空气盒/阻抗；以及构造式重建之后的末臂或支节长度 |
| 成本 | 已有；每点时间长 | 要改 `build_hfss.py` 的建模方式，不是补变量表 |

两者可以并存：优化腔长和耦合长度继续用重导出；若只想在 AEDT 里扫衬底厚度或口阻抗，再在 build 里挂少数变量。不要把“变量表里出现了 `L_arm`”当成已经能扫腔。

---

## 7. 建议（给后续改建模用，本文不改代码）

1. 扫 `RES_LENGTHS`、`COUPLING_LENGTHS`、`L_bus` / `L_ext`：继续 `sweep.py` 重导出，并重新布桥。
2. 若用户主要是想在 HFSS 里微调衬底或空气盒：在 `create_box` 里改用 `H_sub`、`H_flip` 和由它们构成的空气盒高度，即可 `parametrics.add`。这是唯一可以在现有 sheet 流程上低成本补上的一类变量。
3. 若坚持同一个 `.aedt` 里扫末臂或支节：先把这些段改成矩形 + 圆弧的构造式对象，倒角走历史，unite 放在变量已经挂上之后；桥按第 5 节挂相对 CS。不要给现有绝对坐标 polyline 补变量。
4. 若采用第 3 条，调腔定义要先说清楚：是继续四臂共用 `arm_length`，还是改为只扫 `last_arm_extra`。两者对桥和对 Cbit 位置的影响不同。
