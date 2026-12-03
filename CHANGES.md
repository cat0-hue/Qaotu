# 变更说明

## 2026-12-03 默认图元建模

- `spec.FLIP_PRIMITIVES` / `CBIT_ETCH_PRIMITIVES` / `CBIT_PAD_PRIMITIVES`
  默认改为 `True`：默认导出写 Flip `metal_primitives`，默认构建开 Cbit
  蚀刻单轮廓和 Cbit 金属 pad 图元。旧轮廓只作回退或 `--no-flip-primitives`
  / `--no-cbit-etch-primitives` / `--no-cbit-pad-primitives` 对照。
- 三份默认交付网表按 Flip 图元面重新导出：
  u10 4,638,868 B `56ccc576…`、sample 482,866 B `cce1521b…`、
  swapped 4,628,307 B `1a487b96…`。
- `--no-flip-primitives` 保留旧 4 行金属 `local_contours`；Cbit 两个 `--no-*`
  保留 180 点蚀刻轮廓和 458 点 pad 轮廓。
- `TransmonStar` 等声明为 `flip_unit` 但没有 Flip 图元参数的组件，自动回到
  普通多边形贡献，不中断 swapped 导出。
- 默认构建：u10 80 片、Cbit 蚀刻 10/10、Cbit 金属 10/90、Flip 40 面 /
  70 图元 / 240 后倒角点、122 targets。

## 2026-12-03 Flip Q 层金属：原生图元面（opt-in）

- 新增 `src/toolbox_metal/flip_sector_recipe.py`：把 `FlipUnit` 的
  `Q_pad` / `C1_2` / `C1_3` / `C1_4` 从 1339/250 点轮廓改为
  `circle` + `arc` + `polyline` 图元。`Q_pad` = 圆盘 + 两片 inner=0
  扇形（轴 45°/225°）+ 45° 引线矩形；`C1_x` = 75→137 µm 扇环。
  扇形沿用 `_native_arc_points` 的线优先约定：扇环 `[Line,Arc,Line,Arc]`、
  实心扇形 `[Line,Arc]`。
- 导出端 `export_netlist(..., flip_primitives=True)` / CLI
  `--flip-primitives`：实例写 `metal_primitives`（每面含图元、
  `fillet_radius_um`、`fillet_points`），不再写对应的金属
  `local_contours`；蚀刻行仍保留。默认关闭，三份交付网表逐字节不变。
- 渲染端 `construct_sheets` / `_draw_local_sheet`：图元逐面
  `CreateCircle` / `CreatePolyline` 后 unite 成一个对象（`Q_pad_u0_unit`
  等），再按声明的局部点（世界坐标）在 unite 之后做 1.5 µm HFSS 后倒角；
  后倒角失败记入 failures，不静默跳过。图元本身不烤圆角：扇区工具没有
  圆角参数，union 后才出现的角全部显式写进 `fillet_points`。
- 镜像走通用 frame transform：旧 `keep_frame` 换成等价 `frame` 表示，
  `mirror_x` 对 arc 做 `start_deg -> 180-start`、`sweep_deg -> -sweep`，
  对 circle/polyline 做 `x -> -x`；不调用 `mirror_component_x`，不烘焙
  镜像后的多边形。默认 `mirror=True` 时，显式整单元镜像作用在已放置的
  单元上：它与旧 FlipUnit 镜像同轴复合，Q_pad 回到规范局部几何，而
  谐振器/Cbit/Moat 仍整体镜像；相对默认镜像文件，Q_pad 的 arc/lead/
  fillet 点逐项镜像。两次镜像回到原值。
- replica：图元面在模板实例里建、倒角后由 `DuplicateAlongLine` 复制；
  10 单元顺序与 pitch 不变，成员 `metal_primitives` 逐字段一致。
- 离线验收：图元并集 + 后倒角 vs 现有轮廓，Hausdorff ≤0.016 µm
  （Q_pad 0.01597、C1 0.00562），面积等效边界偏差 ≤0.0013 µm；
  尖角版偏差 0.63 µm，证明后倒角必需。测试见
  `tests/test_flip_sector_recipe.py`（已注册 `run_all` SLOW）。
- 内网交付物（不连 AEDT）：
  `src/out/_verify/scratch/flip-sectors/u1_flip.json`
  （579,398 B，sha256 `2ac63d40…8437f`，默认 FlipUnit 镜像，引线朝左）；
  `u1_flip_mirror.json`（579,748 B，sha256 `b6fb7e17…df9d`，
  `--unit-mirror x --mirror-units 0`，与默认 FlipUnit 镜像复合后 Q_pad
  规范几何、引线朝右，谐振器在 Q 圆心右侧）。离线 `--check` / `--dry-run`
  通过（4 个图元面 / 7 个图元 / 24 个后倒角点）。扇形是否圆、Q pad 是否
  闭合、后倒角是否落在正确顶点仍需内网建模确认。

## 2026-12-03 门禁分组与表示结构门禁

- `tests/run_all.py` 新增 `GROUPS` 与 `CHANGE_GROUPS`：
  - `--group native etch` 只跑指定组；`--list-groups` 列组；
  - `--changed` 按当前工作树改动路径选组，未匹配的代码改动回退全量，
    只改 `docs/` 跳过；
  - 新增 `test_structure_representation` 到 `QUICK`（共 25 个快套件）。
- 新增 `tests/test_structure_representation.py`：只锁实例表示结构，
  不锁数值。
  - `segments`：id/kind/role 顺序、`already_radiused`；
  - `sheets`：name/member/subtract、逐段类型顺序；
  - `local_contours`：row/subtract、环数、每个环的外环/内环顶点数；
  - 三份默认交付的 golden；值变化（平移、改宽）不触发；
    拆线、弧换线、`sheets` 重排、`local_contours` 换 `sheets` 都必须红。
- `tests/test_suite_registry.py` 增加归组检查：组只能引用已注册套件、
  每个套件至少归一组、`CHANGE_GROUPS` 只引用已定义组、路径选择符合预期。
- 新增 `docs/netlist-path/19-gate-groups.md`，记录“改动 → 组 → 套件”。
- 默认交付、渲染计划和三份哈希不变。

## 2026-12-03 特征点重算离线层（O-F1/F2/F3）

- 新增 `src/exporters/feature_recompute.py`：从实例参数/几何重算网表
  `features`，不读已写死的绝对 `xy`。
  - `recompute_features(netlist, axis, value_um)` 支持 `arm_i` /
    `res_length_i`；`res_length` 的臂长按 `Δarm = Δres/n_arms` 派生，
    锚点腔长取 `native_sweep.axes[].anchor_um` 或显式参数。`L_c`/耦合轴
    仍直接报错。
  - `feature_drift_errors` 逐项对照重算值与网表写死值（≤1e-6 µm），
    手改 `xy`/owner 会报出具体下标。
  - `check_native_features`：`native_sweep` 存在时校验锚点一致、包络两端
    重算不崩溃且特征类计数不变；旧网表（无 `native_sweep`）直接通过。
  - `movement_table` / `compare_features` 输出每类特征的最大位移。
- `exporters/netlist.py` 的 `check_netlist_contract` 在 `native_sweep`
  存在时追加 `check_native_features`。默认导出没有该块，路径与字节不变。
- 实测：默认 u10 的 82 点锚点重算残差 0（逐项 ≤1e-6 µm）。`arm_i` /
  `res_length_i` 包络内 7 类特征全部不动（各 10 个单元、每轴两端）：

  | class | n | max Δx | max Δy |
  |:--|--:|--:|--:|
  | `res_shorted_end_ground` | 20 | 0 | 0 |
  | `cbit_gap_CD` | 20 | 0 | 0 |
  | `tip_23deg` | 10 | 0 | 0 |
  | `stub_tip_ground` | 8 | 0 | 0 |
  | `stub_tip_metal` | 8 | 0 | 0 |
  | `stub_base_gap_CD` | 8 | 0 | 0 |
  | `pf_metal_AB` | 8 | 0 | 0 |

  原因：短接端在耦合段近端、23° 在第一转弯缝外沿，二者都在臂端上游；
  Cbit/PF 不随谐振器臂长移动。
- 测试：新增 `tests/test_feature_recompute.py`（10 例），已登记
  `run_all.QUICK`；`tests/test_native_sweep.py` 增加真实导出对照
  （arm ±25 µm 的 5 个样本 features 与锚点逐字节相同）。覆盖锚点一致性、
  类计数、几何驱动、轴两端、手改检出、`native_sweep` 门禁、`L_c` 拒绝、
  输入不被修改。
- 未做：实时渲染重算/重倒角、`L_c` 条件轴、G2/G3 内网验证。

## 2026-12-03 桥检查补全 footprint：x/y/b/c/d、座数/指纹重算、seed_cs 与设计指纹

- `out/build_hfss.py` 的 `check_plan` / `check_native` 现在按整座桥复查：
  顶板 x/y 跨度、板宽 `b`、桥墩 `c/d` 与 `s`；板与桥墩必须在当前窗口/
  运行段外，`b` 要覆盖宿主槽宽，桥墩内沿不得进入走线。
- `check_plan` 从 `bridges.seeds` 重算 bus/stub/arm/total 座数与
  `plan.fingerprint`，空 `seeds` 直接红；核对 `plan.seats.total`，
  并要求当前设计的每个单元都有臂桥种子（template 只含 u0 时会红）。
- `bridges.seeds` 与 `splice.seed_cs` 逐条交叉核对；`merge_plan_bundle`
  随新 seeds 重写 `seed_cs`，并用 `design_fingerprint` 校验锚点与当前
  设计拓扑一致，4 支节锚点套到 2 支节设计等不一致会拒绝。
- 原生 `check_native` 同步：重算 `native_sweep.fingerprint`、拒绝空
  `bridges.seeds`、要求 2 个桥墩 box 的完整 footprint；
  `toolbox_metal/native_sweep.py` 的 `validate` 保持对等。
- 负向测试：`tests/test_bridge_range_plan.py` 覆盖空 seeds、座数、指纹、
  seed_cs、y/b/c/d 越界、template 缺单元、plan-from 设计不一致；
  `tests/test_native_sweep.py` 覆盖空 seeds、指纹、y/b/c/d 与桥墩越界。
- 默认导出/渲染不变：三份交付网表哈希与 571 座不变。
## 2026-12-03 `L_c` 实测验与三处原生策略统一

- 真实导出 u0 的 `cl=190/200/240`（其余单元 200）并做逐项 diff：
  `L_c` 只平移 `u0_res` 的实例原点、trace/cut 段和
  `res_shorted_end_ground`；Cbit/Flip/Moat 的实例位置、`local_contours`、
  `chips`、`ports` 与全部 11 组 `merged_etches` 逐字节不变；`tip_23deg`
  不动。doc 15 §3.2/§7 的“平移 Cbit/Flip/Moat、移动合并组”偏大。
  对照导出十个单元同时 240：总线 177→175、总座 569；只改 u0 时仍是 571。
- `build_block`、`validate`、`build_hfss.check_native` 改为同一门禁：
  默认拒绝；`NATIVE_L_C_ALLOWED` 为真且轴带 `l_c.allowed=true` 与非空
  `l_c.validated_by` 才放行门禁。`build_block` 在 `native_sweep` 块写
  `policy.l_c_allowed`（默认 `false`）。放行门禁不等于支持 `L_c` 轴，
  三处随后都按轴名不受支持拒绝。
- 新增 `tests/test_native_sweep.py::test_l_c_policy_three_way_parity`，
  四类输入在三处得到同一分类；套件仍 18 项全过。
- `L_c` 未开放；默认导出、三份交付哈希与 571 座不变。审计细节见
  `docs/netlist-path/18-lc-audit.md`。

## 2026-12-03 装配/导出：通用实例级镜像变换（opt-in）

- 新增 `src/toolbox_metal/frame_transform.py`：`mirror_x` 实例级 frame
  transform。导出时对贡献只应用一次，局部几何做 `x -> -x`、帧
  `orientation' = -orientation`、`pos_x' = 2*axis - pos_x`；端口公式
  `x_end`/`orientation`、特征点、禁区、桥跨度、replica 帧同步变换。
  原生图元按参数映射：rectangle/box 原点、arc 的 `start_deg`/`sweep_deg`、
  polyline 点；未知 contributor、图元类型或几何字段直接报错。
- `designs/assemble.py`：`build_array(unit_mirror="x", mirror_units=[...])`
  把选定单元的谐振器 / Cbit / FlipUnit / Moat 作为刚体关于该单元 Q 圆心
  竖线镜像；默认关闭（`spec.UNIT_MIRROR=None` / `MIRROR_UNITS=None`）。
  旧 `mirror=True` 的 FlipUnit 镜像改走同一通用路径的 `keep_frame` 表示，
  默认网表逐字节不变；`mirror="legacy"` 保留直接改 qgeometry 的兼容开关。
  已整单元镜像的单元跳过旧镜像，避免二次镜像。
- `exporters/netlist.py` / `exporters/contribution.py`：按声明里的
  `frame` 在写实例前烘焙；段式 sheets 与原生配方仍由规范朝向生成，
  水平镜像时对结果整体取镜像，避免端头构造随路径法向翻转。
  `cli/run.py` / `export_ir.py` 增加 `--unit-mirror x` / `--mirror-units`。
- 默认导出不变：三份交付网表 LF sha256 不变，u10 桥座 571。
- 测试：`tests/test_frame_transform.py`（合成未来组件覆盖 polygon /
  segments / native / port / feature / keepout / bridge span / replica，
  两次 mirror = 原几何，未知字段报错，真实 2 单元段式 sheets 与原生图元
  严格镜像）；`tests/test_mirror_delivery.py`（三份哈希 + 571 + 10 单元
  u1 镜像合同）。
- 内网交付物：`src/out/_verify/scratch/mirror-transform/u1_mirror.json`
  （7,300,144 B，sha256 `3290d14f…dbb5`，569 座；
  `--unit-mirror x --mirror-units 1`，不连 AEDT）。离线 `--check` /
  `--dry-run` 通过。镜像布局的视觉与连接仍需内网建模确认。
## 2026-12-03 Cbit 图元路径：单条闭合轮廓 + 圆弧切线夹角

- `--cbit-etch-primitives` 不再建 3 张 sheet 再 `unite`（AEDT 会把 3 个输入
  全吃掉且不留结果）。改为圆（真弧）+ bar 直边/1.5 端弧 + 脖子直边合成
  **1 条闭合轮廓**，每颗 Cbit 建 1 张 subtract 面；只开蚀刻时 construct
  90 片、`Cbit 图元 10 颗 / 10 个轮廓`。
- `_vertex_angles` 计算圆弧顶点夹角时不再用两端点弦：159° 长弧的弦接近
  水平，会把 bar/圆真角算成 180°，picker 跳过。改为两端点 + 中点定外接圆，
  取端点切线方向；直线仍用端点方向。
- 实机（AEDA 2024.2，只开蚀刻、无桥）：`failures=0`、`fillet 122/122`；
  4 个 bar/圆角算成 100.6°，C/D 99.6°。默认路径仍 122/122。
- 默认三份交付网表不变；`build_hfss.py` 295,281 B
  `6ab5fe5a2969925af7eae97afd3620e4d42eafa02951bca90bc067b963d75138`。

## 2026-12-03 Cbit 蚀刻改为法线平移 gap；bar/圆凹角走 unite 后倒角

- `qlibrary/cbit.py` 的蚀刻不再用 `pad.buffer(gap)` 做回心放大，改为：
  圆 `r_pad+gap`；横臂 `(bar_length+2gap)×(bar_width+2gap)` 圆角保留金属的
  `fillet`（1.5），四角圆心相对金属角平移 (±gap, ±gap)；脖子
  `(feed_width+2gap)×(neck_length+2gap)` 是直角矩形。C/D 的 `gap_fillet`
  opening 只作用于 C/D 附近，脖子底部两个直角不再被重新倒圆。金属 pad 不变。
- bar 与圆交界的 4 个凹角在组件 etch 里保持尖角；导出端新增特征类
  `cbit_bar_circle_concave`（每颗 4 个，u10 共 40），坐标是局部
  (±58.983, ±11.000) 经实例变换。`features` 从 82 变为 **122**，`splice.fillet`
  增加 `count_per=4` 的条目；它们在 subtract/unite 之后由 HFSS `fillet`
  1.5 µm，不在组件里预倒，也不回退组件几何。
- 三份交付网表重导：
  `u10_netlist.json` 6 419 470 B `289e93b1…`；
  `sample_netlist.json` 660 929 B `3ffc8cce…`；
  `swapped_netlist.json` 6 408 909 B `a8893548…`。
  每颗 Cbit 蚀刻局部轮廓 184 点、合并面 180 点（旧 1,215 / 528），
  u10 桥座仍 571，`cbit_gap_CD` 20 个特征点逐字节不变。
- `toolbox_metal/cbit_pad_recipe.py` 与 `out/build_hfss.py` 的蚀刻图元同步为
  3 个（圆 + 横臂 1.5 圆角矩形 + 脖子直角矩形）。u10 验收：原始/合并最大偏差
  0.0280/0.0280 µm，C/D 特征点差 1.69e-7 µm，均过 0.05/0.01 线；`--cbit-etch-primitives`
  失败仍整组回退 180 点合并轮廓。
- 内网实测 r1：`--cbit-etch-primitives` 用 raw `CreateCircle` 时，40 个
  `cbit_bar_circle_concave` 里有 20 个 post-unite fillet 选到 180° 弧采样点。
  r2 改为 32 段/象限折线圆后选点修好（两侧 99.8°），但 `Object3d.fillet`
  对 bar/圆 4 个角报 `cant_blend_vertex`：交点落在两折线顶点之间，邻弦约
  0.7 µm < 切点长度 1.26 µm。r3 把 bar/圆交点**钉成折线顶点**（组件蚀刻圆
  与蚀刻图元圆都做），邻边恢复为整段约 2.9 µm；设备端复测默认 122/122，
  但图元路径的 3 个 sheet unite 因顶点压在 bar 边上（T 接）失败、整组回退。
  r4 保留组件钉顶点，**图元折线圆改为在交点两侧各留 2.2° 弦**（交点落弦
  中段），邻边 ≈2.30 µm、弦高 ≈0.044 µm，unite 形态与 r2 成功时一致；
  r4 实测图元 unite 仍回退，r5 改为按**存活对象/新结果名**接受 unite
  结果，但 r5 实测 AEDT 把 3 个输入对象全部吃掉且不留结果。r6 不再 unite：
  把圆（真弧）+ bar 直边/1.5 端弧 + 脖子直边合成 **1 条闭合轮廓**，建
  1 张 subtract 面；bar/圆交点与 C/D 交点都是真弧端点，邻接弧段长，
  post-unite fillet 的 1.26 µm 切点有余量。设备端等待复测。
- 新增金属 pad 图元配方（opt-in `--cbit-pad-primitives`）：圆 `r_pad` + 横臂
  `250×12`（1.5 圆角）+ 脖子 `10×20`（顶部压进圆盘、底部直角）+ 4 个 bar/圆
  凹角 + 2 个 A/B 凹角补片，unite 成 `pad_<inst>` 进 metals，`cbit_pad_ground`
  成员名不变；验收 0.0198 µm。默认路径仍是 458 点 pad 轮廓。
- 同步 `VARIABLES.md`、`src/CLAUDE.md`、`arch_hooks`（122）与相关测试
  （交付哈希、`test_merged_etch` 点数、`test_step2_gaps` 计数、
  `test_cbit_pad_recipe` 图元/特征/假 AEDT 建面与回退）。
- 内网交付：`src/out/_verify/scratch/cbit-etch-handoff/`（`build_hfss.py`
  + 三份网表 + `HANDOFF.md`）与
  `src/out/_verify/scratch/cbit-etch-geometry/u1_cbit.json`（1 单元，
  `--lengths 4.247899mm --coupling-lengths 200um`，普通导出，无
  `native_sweep`），未连 AEDT。

## 2026-12-03 Cbit 蚀刻原生图元配方：渲染端 opt-in，失败整组回退

- `out/build_hfss.py` 新增 `--cbit-etch-primitives`（默认关）。开启时每颗
  Cbit 的蚀刻在实例相对 CS 里建 1 个 raw `CreateCircle`
  （`r=r_pad+gap`）+ 2 个圆角矩形 polyline（横臂
  `(bar_length+2gap)×(bar_width+2gap)` 圆角 `fillet+gap`；脖子
  `(feed_width+2gap)×(neck_length+2gap)` 圆角 `gap`），unite 成一个工具，
  注册到同一 `etch_group`（u10 为 `etch_C_chip`）。名字沿用 raw 轮廓的
  `etch_<实例>`，`--keep-etch` 仍按组并成 `etch_C_chip`。
- 图元配方在 `build_hfss.py` 内是自包含副本（单文件拷到建模机，不 import
  Qaotu），与 `toolbox_metal/cbit_pad_recipe.py` 由测试逐项对照。
- 运行时验收：对网表 `local_contours.etch` 的 1,215 点环逐点算三个图元
  并集的 SDF 最大偏差（≤0.05 µm），并比较 `cbit_gap_CD` 解析点与网表
  `features` 的最近距离（≤0.01 µm），纯标准库、不依赖 Shapely。u10 实测
  最大偏差 `0.016157 µm`、特征点差 `1.69e-7 µm`，10 颗全部通过。
- 参数漂移、`CreateCircle`/圆角矩形建面失败、unite 失败、`--raw-etch` 或
  合并组 provenance 不一致，都整组回退现有 528 点合并轮廓并打印 `[cbit]`
  原因；不会留下混合几何。
- 默认路径逐字节不变：不带开关时 `render_plan` 不含 Cbit 步骤、摘要不含
  Cbit 计数；三份交付网表哈希、571 座桥、100 片构造、82 个 C 片倒角不变。
- 测试 `tests/test_cbit_pad_recipe.py` 新增：build_hfss 副本 parity、运行时
  验收复算、参数漂移回退、dry-run 计划、假 AEDT（CreateCircle / polyline /
  unite 各 10 组）、建圆失败回退、unite 失败回退、`--keep-etch` 组名合并。
- 内网验证交付物：`src/out/_verify/scratch/cbit-wire/u1_cbit.json`
  （1 单元，`--lengths 4.247899mm --coupling-lengths 200um`，普通导出，
  无 `native_sweep`），未连 AEDT。
## 2026-12-03 原生扫参：10 单元实验 cl_i + res_length_i（默认拒绝）

- `--native-axis cl --native-unit all --native-experimental-lc` 现在为每个单元
  生成两条轴：`cl_i`（190–240，锚点当前耦合长度）和 `res_length_i`（当前腔长
  ±100 µm），共 20 条。图元参数按二维仿射联合拟合写成
  `a + b·cl_i + c·res_length_i`，样本取四角 + 锚点 + 中心。
- `cl_0` 等实验轴不再限制 u0 / 单单元；`build_block`/`validate`/`check_native`
  只要求网表里存在该单元。默认路径仍拒绝，只有 `--native-experimental-lc`
  放行；默认导出与交付不变。
- 每个单元的 trace/cut/臂桥配方只引用本单元两个变量；实例 `−Δcl/2`、臂长
  `−Δcl/4 + Δres/4`、短接端 `−Δcl`、臂桥 `+Δcl/8 − Δres/8`。Cbit/Flip/Moat、
  `merged_etches`、`tip_23deg`、端口保持静态。
- 桥座仍只覆盖各单元自己的 17 座臂桥；总线/支节桥静态。全 10 单元同时改到
  240 时总线座位会变，不能当桥合同或 G3 证据。AEDT 里改 `cl_i` 后短接端
  fillet 是否跟随仍未实机验证。
- 新增 `MULTI_AFFINE_TOL_UM = 1e-3 µm` 只用于二维联合拟合；单轴仍 1e-6 µm，
  锚点由中心化最小二乘保证严格落在网表值上。

## 2026-12-03 原生扫参：实验性 cl_0 轴（默认拒绝）

- 新增单单元实验轴 `cl_0`（190–240），只在 `--native-experimental-lc` 下放行；
  `build_block`/`validate`/`check_native`/CLI 默认仍拒绝，默认导出与交付不变。
- 锚点 CS 固定，实例位移和局部几何写成 `cl_0` 表达式；短接端 fillet 目标用
  `feature_recompute` 的 L_c 分支重算。桥座仅覆盖 u0 的 17 个臂桥，总线/支节桥
  保持锚点静态，因此实验只用于看谐振器几何，不作 G3 或全区间桥座合同。
- AEDT 里改 `cl_0` 时，短接端 fillet 是否跟随仍未实机验证。

## 2026-12-02 原生扫参：CreateCircle 参数补单位

- `_raw_create_circle` 的 `XCenter/YCenter/ZCenter/Radius` 改为带 `um` 的
  字符串。传裸 float 时 AEDT 2024.2 报 `invalid parameters to CreateCircle`
  和 `PK_CURVE_make_wire_body_2`，随后回退折线。
- 测试断言四个参数都以 `um` 结尾；旧数值实现会被判红。

## 2026-12-02 原生扫参：门禁升级（独立审查发现）

- 单位测试改为逐数字字面量检查：长度字面量必须跟 `um`，紧跟 `*` 的系数
  放过；旧实现 `0.707 * 20` 现在会被判红。
- fake `ChangeProperty` 在 raise 前记录每次尝试；断言空设计第一次就是
  `NewProps`，并补“变量已存在 → NewProps 失败 → ChangedProps 成功”用例。
- keep-etch fake 记录 name 赋值；断言 blank 已经叫组名时没有任何改名。
- 默认 `render_plan` 不再下发 `native_recipes`/`native_plates`，note 也不提
  native；只有 `native_build` 才带这些键。
- `check_native` 校验 `frame=local` 的 `owner` 必须在 `instances` 里，防止
  手改网表时静默少建。

## 2026-12-02 原生扫参：全部 10 个单元

- `exporters/export_ir.py` 的 `--native-unit all` 为 u0..u9 各生成一条
  `arm_i` / `res_length_i` 轴；每个单元的样本按**自己的锚点与包络**生成，
  不再只覆盖 u0。`--native-span <µm>` 表示每个单元各自的 `anchor±span`
  半宽（与 `--native-lo/--native-hi` 互斥），`--native-steps 3|5` 选择每轴
  样本数（默认 5；3 = 两端 + 锚点）。
- 每个单元的 trace/cut/臂桥配方各自引用本单元的变量
  （`arm_i` / `res_length_i`），不会跨单元串变量。
- `cli/run.py` 同步暴露 `--native-unit all`、`--native-span`、
  `--native-steps`，其余参数原样透传。
- 渲染端 `--native-build` 按实例顺序建全部单元：local 配方在各自
  `u*_res` 的相对 CS 里建，global 臂桥配方在 bridges 步统一建；
  被覆盖的 20 张 trace/cut sheets 与 40 颗臂桥种子跳过，失败即停。
- 默认路径逐字节不变：不带 `--native-sweep` 时仍是 `variables: {}`、
  无 `native_sweep`；三份交付网表哈希与 571 座不变。
- `L_c` 仍拒绝，G3 未动。
- 测试：`tests/test_native_sweep.py` 新增 10 单元块结构（60 个配方 /
  440 个图元 / 桥座 170/571）、每单元图元与桥份数、全 unit
  `--check-native` / `--dry-run`、真实 2 单元 `--native-unit all` 导出。
- 内网验证交付物：`src/out/_verify/scratch/native-all/u10_native_all.json`
  （10 个 arm 轴，`--native-span 10 --native-steps 3`，不连 AEDT）。
  注：臂桥种子的布局坐标取整到 1e-4 µm，很小的 span 可能超过
  `NATIVE_AFFINE_TOL_UM=1e-6`；交付物用 ±10 µm / 3 样本，实测 10 个单元
  全部通过仿射与 footprint 校验。

## 2026-12-02 Q 合并负片整圆：raw CreateCircle，非整圆回退弧/折线

- `out/build_hfss.py` 的 `merged_etch_plan` 现在识别整圆：面必须只有一个
  外环、无孔；Kasa 最小二乘拟合后所有顶点径向偏差、每条弦的矢高都
  ≤ 0.05 µm，面积与 πr² 的差 ≤ 2πr·0.05 µm²，且导出端的 arc_segments
  全部落在同一圆上。满足才写 `circle` 标记；椭圆、圆角方、粗多边形、
  带孔或弧偏离的面保持原路径。
- 渲染端 `add_sheet` 优先用 raw `modeler.oeditor.CreateCircle`
  （`NAME:CircleParameters`，XCenter/YCenter/ZCenter/Radius/WhichAxis="Z"）
  建面；对象名、z、subtract 与 `etch_group` 语义不变。CreateCircle 抛错
  或返回非名字时打印原因，回退现有弧拟合/折线。
- `render_plan().merged_etch` 新增 `circles` / `circle_sheets`，dry-run
  能直接看到圆面参数；`render_netlist` 摘要新增 `n_circle_sheets`。
- u10 的 10 个 `etch_Q_chip_uN` 面识别为半径 176 µm 的整圆，拟合最大径向
  偏差约 1.3e-6 µm、矢高 8.3e-4 µm、面积相对偏差 6.3e-6；AEDT 圆面点数
  40 → 0。C 片 10 个合并非圆面不变。
- 测试：`tests/test_merged_etch.py` 新增整圆/椭圆/圆角方/带孔/弧偏离的
  识别与回退、raw CreateCircle 参数、失败回退、render_plan 圆面可见性，
  以及关闭识别前后 sheet 名单/环/z/subtract/etch_group 完全一致。
- 默认导出不变，三份交付网表哈希与 571 座不变。
## 2026-12-02 Cbit 蚀刻：原生 pad-offset 图元配方离线原型

- 新增 `src/toolbox_metal/cbit_pad_recipe.py`：由 `Cbit.make` 的构造顺序推导
  3 个图元（圆 `r=r_pad+gap=60`、横臂圆角矩形 `260×22` 圆角 `6.5`、脖子圆角
  矩形 `20×30` 圆角 `5`），并给出 `cbit_gap_CD` 的解析特征点。纯函数，不 import
  Qiskit Metal / Shapely / AEDT，不接入默认导出或渲染。
- 新增 `src/tests/test_cbit_pad_recipe.py`：逐实例与 u10 当前轮廓对比。对原始
  1,215 点环最大偏差 `0.016565 µm`（最大径向 `0.025058 µm`）、对合并后
  528 点面 `0.024829 µm`（最大径向 `0.025058 µm`，验收线 `0.05 µm`）；
  `cbit_gap_CD` 特征点差 `1.7e-7 µm`（验收线 `0.01 µm`）；
  配方面积比当前轮廓大 `3.44–3.49 µm²`，差异来自参考轮廓的 128 边形圆盘
  （`Cbit.CIRCLE_RESOLUTION=32`）与卫生后的合并面，不是配方圆角误差。
- `select_source` 在任一验收线不过时返回 `source="contour"`，保留现有轮廓
  fallback，不放宽阈值。直角矩形版本（去掉两个圆角）实测最大偏差
  `2.698411 µm`，测试确认会被回退——圆角不是可选项。
- 默认三份交付网表哈希与 571 座桥不变。
- 本原型不改 `out/build_hfss.py`，`VARIABLES.md` 无需更新。

## 2026-12-02 原生扫参：变量先建、keep-etch 不自改名

- `_native_set_variable` 改为空设计先 `NewProps`、已有变量再 `ChangedProps`。
  先 `ChangedProps` 试探会在 Message Manager 留下
  `Property 'arm_0' does not exist` 的红错。
- `_merge_kept_etches` 优先用已存在的组名对象（如 `etch_C_chip`）当 unite
  的 blank，结果直接保留组名；不再把别的对象改名到已占用的组名。否则 AEDT
  会把它变成 `etch_C_chip_2`，`etch_keep` 仍指向旧名，网格步骤漏对象。
- 测试 fake 断言变量第一次写就是 `NewProps`，且没有 `ChangedProps` 试探。

## 2026-12-02 原生扫参：弧点表达式补单位

- `_native_affine_expr` 在半径是数值时把 `b * radius` 折成一个常数项；
  `to_aedt` 只给加法项补 `um`，保留 `0.707 * 20` 这种纯数字乘积会让弧点
  无量纲，AEDT 把三点判成共线，`CreatePolyline` 报错。
- `tests/test_native_live_build.py` 新增：环形扇区所有弧点坐标都带 `um`，
  内外两段弧的三点不共线。

## 2026-12-02 原生扫参：环形扇区保留圆弧，native local 按实例顺序建

- `out/build_hfss.py` 的 `_native_arc_points`：环形扇区不再以 Arc 开头。
  从 a1 处径向线的半径中点 M 起笔，点位为
  `[M, I(a1), I(am), I(a0), O(a0), O(am), O(a1)]`，`segment_type` 为
  `["Line", "Arc", "Line", "Arc"]`；`close_surface` 补 O(a1)→M。两段
  Arc 都保留，收口不会把外弧收成弦。AEDT 对首段 Arc 不稳定，内网实测
  的菱形/六边形折线就是这条路径。`inner=0` 的扇区仍是 4 点
  `["Line", "Arc"]`。点数按 `1 + Σ(Line 1, Arc 2)` 自检。
- 半径中点 M 用 `0.5*(ri+ro)` 折成一个数值常数项；`to_aedt` 才会补 `um`。
  变量半径才保留乘积形式。
- `render_netlist` 把 native local 配方接回实例构建顺序：u0_res 的
  trace/cut 在它自己的实例位置建，不再等所有静态单元和 replica 完成；
  global 桥配方移到 bridges 步，与静态种子桥一起赋 PEC、一起自检。
  被配方覆盖的静态 sheets/桥种子跳过、失败即停、
  subtract → unite → fillet → PEC → ports 的顺序都不变。
- 测试：环形扇区首段 Line、两段 Arc、7 点几何；fake `create_polyline`
  断言点数、首段非 Arc、含 Arc、不重复首点；新增 fake 渲染的实例顺序
  测试（trace/cut 在 pf 与 u0_cbit 之间，臂桥在 PEC 之后、bridges 步）；
  新增 native cut 的 23° 尖角与 `features.tip_23deg` 的对齐测试。
- 默认导出/渲染计划不变，三份交付网表哈希与 571 座不变。

## 2026-12-02 原生扫参：内圆为零的扇区点数修复

- `out/build_hfss.py` 的 `_native_arc_points`：`inner=0` 的扇区现在返回
  4 个点（圆心 + 弧起点/中点/终点）和 `["Line", "Arc"]`，收口由
  `close_surface` 自动补回圆心。之前多列了一段 `Line` 但没有对应点，
  pyaedt 报 `position_list argument must contain at least 2 points for
  segment of type line`。
- `tests/test_native_live_build.py` 的 fake `create_polyline` 现在按
  `segment_type` 校验点数（Line 2 点、Arc 3 点），并新增内圆扇区的
  单元测试，避免只在真实 AEDT 上才暴露。

## 2026-12-02 原生扫参：实时 native build 实例坐标系复用修复

- `out/build_hfss.py` 的 `_native_instance_cs` 不再用
  `set_working_coordinate_system` 试探 CS 是否存在：先只读
  `oeditor.GetChildNames("CoordinateSystems")`，名字存在则复用，缺失才走
  `_instance_cs` 创建；切 WCS 仍由调用方 `_set_wcs` 负责。
- 内网实测的两个 gRPC 坑：
  1. 新设计里变量尚不存在时，`ChangeProperty` 的 `ChangedProps` 会报
     gRPC 错；必须有 `NewProps` 创建路径（当前先 ChangedProps、失败再
     NewProps），并用 `hfss.odesign.ChangeProperty`，不要用
     `modeler.oeditor.ChangeProperty`。
  2. 在缺失的 CS 上调用 SetWCS 会报
     `Failed to execute gRPC AEDT command: SetWCS`，且会把会话带坏；
     随后 `GetChildNames` / `create_coordinate_system` 也一起失败。
     必须先查 `GetChildNames`，再决定复用或创建，不能用 SetWCS 试探。
- `tests/test_native_live_build.py` 的 fake 记录 `create_coordinate_system`
  与 SetWCS 调用，覆盖 CS 缺失、已存在、空表三种情况，并断言全程没有在
  缺失名字上的 SetWCS；变量 NewProps 断言保留。
- 默认导出/渲染计划不变，三份交付网表哈希与 571 座不变。

## 2026-12-02 原生扫参：实时 native build 变量创建修复

- `out/build_hfss.py` 的 `_native_set_variable` 改用 `hfss.odesign.ChangeProperty`：
  先 ChangedProps，失败再 NewProps，覆盖变量尚不存在的新设计；gRPC 下
  `modeler.oeditor.ChangeProperty` 的 ChangedProps 会报错。
- `tests/test_native_live_build.py` 的 fake 改为模拟变量不存在，断言走
  NewProps；内网首次实时构建暴露的问题由该路径覆盖。

## 2026-12-02 原生扫参：实时 native build（opt-in）

- `out/build_hfss.py` 新增 `--native-build`（仅在网表带 `native_sweep` 时
  有效）：进入几何前用 raw `ChangeProperty` 写本地变量（常数带 `um`），
  再按图元配方在实例相对 CS / Global 建 rectangle / box / 弧段 polyline。
- 同一 recipe 的图元建完 `unite` 成一个对象，名字保持现有管线期望的
  `trace_u0_res` / `cut_u0_res`；cut 仍作为 subtract 工具，trace 仍按
  `res_short_ground` 并入地。臂桥按配方建顶板 + 桥墩并走现有
  `DuplicateAlongLine`，份数用配方 `duplicate.count`。
- `--native-build` 时 `construct_sheets` 跳过配方覆盖的 trace/cut sheets，
  `netlist_bridge_items` 跳过配方覆盖的臂桥 run；其余静态几何不变。
- 失败即停：配方 owner/图元/member 不存在、图元数不符、unite 失败、
  桥板份数不符都抛错，不回落成预计算 sheets。
- `--dry-run` 显示原生图元/变量/桥份数与覆盖后的构造片/桥座；
  `--check-native` 保持可用。
- G2 内网已 PASS（变量更新后 unite/fillet/PEC/DuplicateAlongLine 均有效）；
  G3 `L_c` 条件轴仍未做。
- 新增 `tests/test_native_live_build.py` 并加入 `run_all.py` 的 SLOW。
  默认导出/渲染计划逐字节/逐键不变，三份交付哈希与 571 座不变。

## 2026-12-02 原生扫参：图元配方（opt-in）

- 新增 `toolbox_metal/native_sweep.py`（纯标准库，不 import QM/AEDT）：
  `arith1` 文法、`parse` / `eval` / `to_aedt`、仿射拟合与锚点校验、
  图元配方（`rectangle` / `box` / `arc` / `polyline`）、`native_sweep`
  块与指纹。`to_aedt` 给长度常数补 `um`（如 `arm_0 + 1000um`），乘除
  系数保持无量纲（如 `0.5 * arm_0 - 1000um`）。
- 图元配方按特征落图元，不按折线点逐点变量化：谐振器直段 → 矩形，
  90° 弯 → 环形扇区（一次弧段 polyline），耦合段 → 矩形，臂桥 →
  矩形顶板 + `box` 桥墩。PF、端口、Cbit/Flip/Moat、`merged_etches`
  仍是静态几何，继续走现有 `sheets` / `local_contours`。
- `export_netlist(native_axes=..., native_samples=...)` 显式开启；
  默认仍是 `variables: {}`、无 `native_sweep`，三份交付网表逐字节不变
  （u10 `3456f924…`、sample `9ceedf96…`、swapped `0de7492a…`），
  571 座不变。第一版只开放臂长/腔长 `arm_i` / `res_length_i`；`L_c`
  轴拒绝。
- 桥：每段固定 `n` / `size_key`，位置 `s0` / `y` 写成图元参数表达式；
  `DuplicateAlongLine` 的 count 固定。离线检查覆盖包络两端座数、宿主
  直段净距和 y 中心线。
- `out/build_hfss.py` 自包含副本：`--check-native` 离线校验、
  `--dry-run` 打印固定操作枚举（Draw / DuplicateAlongLine）摘要；
  `build_native_recipes` 按 `CreateRectangle` / `CreateBox` /
  `create_polyline` 建图元，未知类型直接报错，不回落成第二套多边形分解。
- `cli/run.py`、`exporters/export_ir.py` 新增 `--native-sweep`、
  `--native-axis`、`--native-unit`、`--native-lo`、`--native-hi`、
  `--native-anchor`；与 `--contract-v2` 并存，默认导出不变。
- 导出端声明化后，native 样本仍走同一个 `export_netlist`（按
  `metadata["qaotu"]` 声明分派），不回退成按 kind 分派。
- 新增 `tests/test_native_sweep.py` 并加入 `run_all.py` 的 SLOW。
- 未做（留内网）：G2 变量更新后 unite / 倒角是否仍有效；G3 `L_c`
  条件轴。

## 2026-12-02 合同 v2 P4：渲染端按 role/sheets/joins

- `build_hfss.check_netlist` R05 已按 `role=bus_host`；`_purcell_filter`、
  `_current_arm_runs`、`_segment_sheets_contract` 读 v2 声明，旧网表走
  `legacy_*` 兼容函数（角色、contributor、单元号、单位数）。
- `construct_sheets` 只认 `sheets` / `local_contours`，不再按 kind 构造；
  `_merge_group_pairs` 优先读 `splice.merge_groups[].joins`，`render_plan`
  优先读 `primary` 组，旧网表保留原回退。
- 扩展 `test_source_guards.py`：禁止通用路径比较设备 kind/label 字面量、
  解析 `u{i}_*`/`u(\\d+)_res`、引用 `KIND_ORDER`/`SEGMENT_KINDS` 等旧清单；
  `legacy_*` 精确白名单，并用历史写法自证守卫会红。
- `test_declaration_contract` 新增 poly 新 label、段式新器件两个正例，
  只靠声明通过导出/渲染合同。
- 默认网表与四份交付逐字节不变；`VARIABLES.md` 的 `build_hfss.py`
  脚本哈希同步。

## 2026-12-02 合同 v2 P3：导出端按声明分派

- `_declared_components` 只看 `role=bus_host` 与 `unit/slot`，不再要求
  `kind`、不再按 kind 判重或枚举 PF。
- `_contribution` 按 `contributor` 与 `sheets_recipe` 分派；新增
  `segment_contribution`，声明式段器件自带 `segments + sheets`。
  `column` 多边形组件的 Cbit 附加参数改由声明的 `extra_recipe` 触发。
- `KIND_ORDER` / `REPLICA_KINDS` / `SEGMENT_KINDS` / `BUILTIN_FIT_KINDS`
  删除；顺序读 `order`，复制组读 `replica`，段式实例读 `contributor`，
  弧拟合读 `fit`。旧签名函数保留为兼容包装。
- 连接从声明的 `connections` 汇总（旧网表按 slot 回退）；合并组、
  倒角类、特征点顺序由设计/组件声明生成。v2 的 `merge_groups` 写显式
  `joins` 与 `primary`，v1 不写。
- 桥跨度字段改用 `primitive`；`bridge_plan` 同时接受旧 `kind`。
- 默认 u10 / sample / swapped / pf_only 网表逐字节不变（u10 `3456f924…`、
  571 座）。

## 2026-12-02 合同 v2 P2：设备声明 schema 与 check_declarations

- 新增 `exporters/declarations.py`：`schema/label/role/plane/contributor/
  slot/order/fit/etch/extra/ports/features/keepouts/bridge_spans/
  bridge_sizes/connections/merge/fillet/replica/chip_plan`；内置五类在
  装配层预填（`schema: 1`，默认导出仍走 v1），新器件写 `schema: 2`。
- `export_netlist(..., contract_v2=False)`：显式开关或任一组件
  `schema >= 2` 时启用声明路径，写 `version: 2` 与顶层 `declarations`；
  默认网表不写新字段。`--contract-v2` 已接入 `export_ir.main`、
  `cli/run.py export` 和四个样片导出 hook。
- `check_declarations` 按实例名报字段错误：必填项、枚举、重复 slot、
  单 bus_host 锚点、连接目标、设计级 merge joins / fillet class 悬空。
- 新增 `tests/test_declaration_contract.py`（12 例）并加入
  `run_all.QUICK`（22 个）。默认 u10 哈希 `3456f924…` 不变。

## 2026-12-02 合同 v2 P1：机器可读规则清单

- 新增 `exporters/contract_rules.py`：导出规则 E01–E20、渲染规则 R01–R13，
  每条带 `id/scope/check/message/default_bytes_impact`；`render_markdown()`
  供文档生成，测试从清单读 ID，不再写死 16/19/20。
- `exporters/netlist.check_netlist_contract` 改为按清单逐条调用
  `EXPORT_CHECKS`；`out/build_hfss.check_netlist` 单文件维护同 ID 的
  `RENDER_RULES` / `RENDER_CHECKS`，测试对照两份清单。
- 新增 `tests/test_contract_registry.py` 并加入 `run_all.QUICK`（21 个）。
- 默认网表逐字节不变：u10 `3456f924…`、571 座。`VARIABLES.md` 的
  `build_hfss.py` 脚本哈希随本次修改同步。

## 2026-12-02 区间桥计划 v2（plan bundle）

- 新增 `export_ir.merge_plan_bundle` / `load_plan_netlist` 与
  `run.py export --plan-from <锚点网表>`：固定腔长 sweep 改 `L_c` 会同时改
  臂长，按当前几何重排臂座会得到不同指纹；现在只复用锚点的
  `bridges.seeds`、`bridges.sizes`、`bridges.plan`，`bridges.keepouts` 与
  `splice.keepouts` 仍保留当前取值供构建端复查。
- `cli/sweep.py` stage1 在 `--coupling-range` 下先导出一次锚点计划；锚点不在
  `--couplings` 列表时写临时网表并在结束后删除。其余取值用 `--plan-from`
  复用锚点 bundle，逐值跑 `build_hfss.py --check-plan`，失败非 0；日志打印
  锚点指纹与每值座位数，并断言各取值指纹一致。
- `tests/test_bridge_range_plan.py` 增加固定总长 190/200/240 用例：三个网表的
  seeds 与指纹相同、各自当前 `keepouts` 保留、`check_plan` 在 190/240 通过、
  锚点 200 座位 583（臂 170）。默认导出与交付哈希不变。

## 2026-12-02 区间桥计划 v1

- 新增 `toolbox_metal/bridge_plan.py`（纯几何，不 import QM/AEDT）：`apply`
  把锚点 seeds 变成覆盖 `L_c` 区间的固定座位，`fingerprint` 只哈希
  seeds + axes + edge。总线按联合禁区重排，支节原样，臂座按锚点几何固定、
  区间两端净距不足时按紧端丢座。
- 联合禁区以**耦合窗口右沿**为锚：`[right − hi − a/2 − edge, right + a/2 + edge]`。
  实际构建里窗口右沿不动、向左长；按窗口中心 ±hi/2 展开会在 hi 端把桥座
  放回真实窗口（实测 10 座越界）。
- `spec.BRIDGE_EDGE_CLEAR_UM = 12.0`、`spec.BRIDGE_PLAN_SCHEMA = 1`。
- `export_netlist` 新增 `plan_range` / `plan_anchor` / `plan_edge_um`；锚点默认
  取 `spec.COUPLING_LENGTHS`。只有 `plan_range` 非空才走区间模式，默认导出
  逐字节不变；区间模式把 `plan` 写进 `bridges` 块，`bridges.keepouts` 仍是
  当前设计禁区供构建端复查。
- `out/build_hfss.py` 新增 `check_plan(netlist)` 和 `--check-plan` /
  `--require-plan`：只读网表复查当前 `L_c` 在轴内、总线桥板在耦合/T 结禁区外、
  臂桥在当前运行段内且端距不小于 `edge_um`。有 plan 的网表构建前自动复查；
  失败非 0 退出。无 plan 的旧网表返回空表。
- `cli/run.py`、`exporters/export_ir.py` 新增 `--coupling-range lo:hi`、
  `--bridge-edge-um`、`--plan-anchor`；`cli/sweep.py` stage1 透传并断言同一
  区间、同一锚点各取值的 plan 指纹一致。
- 新增 `tests/test_bridge_range_plan.py` 加入 `run_all.py` 的 SLOW（26 个）。
- 实测 u10、`[190,240]`、`EDGE=12`：总线 189、支节 224、臂 170、总 583；
  190/200/240 三次导出的 `bridges.seeds` 与指纹相同，`check_plan` 在两端通过。

## 2026-12-02 布桥布局缓存

- 新增 `toolbox_metal/bridge_cache.py`：按全部布桥输入（spans 含谐振器完整
  `ring` 点、禁区、尺寸槽、桥模式、首单元，以及 `bridges` 工艺常量和
  `spec` 的禁区/端头余量、schema）算规范 JSON 的 sha256，缓存
  `_resolve_bridges` 的返回块到 `src/out/.cache/bridges/`。缺失、坏 JSON、
  schema 不符都按未命中；写入用临时文件 + `os.replace`，失败不阻断导出。
- `spec.BRIDGE_CACHE_SCHEMA = 1`；改布桥算法但没改输入或常量时手动加一。
- `export_netlist` / `_resolve_bridges` 新增 `use_cache`/`cache_dir`，默认开启。
  命中打印 `[bridges] cache hit <key8> seats=... seeds=...`，未命中打印
  `[bridges] cache miss <key8> -> stored`。缓存块带 `schema`，导出前剥掉，
  默认网表逐字节不变。
- `cli/run.py export` 新增 `--no-cache`，经 `export_ir.main` 透传到
  `export_netlist`；面板 UI 不变。
- 新增 `tests/test_bridge_cache.py` 并加入 `run_all.py` 的 QUICK（19 → 20）：
  key 稳定性与四类输入变化、store/load 失败分支、冷/热与 `use_cache=False`
  的网表字节一致、命中时 `BR.resonator_bridges` 抛错仍能导出。

## 2026-12-01 导入件直线与圆弧拟合

- 新增 `FitPolicy`。内置 kind 与共享边合并面走 `shared`，门禁和合并面段数 ≤8
  保持原样；导入 kind 走 `free`，点偏差 0.05 µm、面积差 1e-4、对称差 5e-4、
  Hausdorff 0.05 µm。`metadata["qaotu"].fit` 可显式覆盖。
- 上游 `ReadoutResFC` 金属环 3274 点拟合为 105 段，89 直线 + 16 弧；C 片合并面
  2385 点拟合为 103 段，87 直线 + 16 弧。直角十字没有可拟合的弧，保持点列。
- `free` 合并面若与段式负片共边则退回 `shared`。原生 u10/sample/swapped 三份
  网表逐字节不变。
- 上游网表重新导出，新增内容都是已有 schema 的 `arc_segments`。

## 2026-12-01 负片 subtract 修复

- P6 起 `etches` 存 `(对象名, 组名)` 元组，subtract 仍把元组和金属名混在一起
  交给 AEDT。AEDT 跳过元组，负片没有参与减法，只减了中心导体。新增
  `_etch_names()` 归一，subtract 和 delete 都先取对象名；旧写法加源码守卫。
- 影响：P6 之后用旧脚本建的模型没有切出缝。修复后 subtract 工具同时包含
  `etch_*` 与金属名。
- `test_build_guards` 新增 2 例，`test_source_guards` 新增 2 例；全量门禁绿。

## 2026-12-01 负片默认不再设 non-model

- `build_hfss.py` 默认把 `--keep-etch` 留下的负片保持为 model sheet，并赋 10 µm
  长度网格（`etch_model_and_mesh`）。只有 `--gap-nonmodel` 才把负片设为 non-model
  （`etch_nonmodel_and_mesh`，可能丢网格）；`cfg["nonmodel"]` 默认 False。
- `--gap-nonmodel` 以前只在 argparse 里、从未写进 cfg；现在 `cfg["nonmodel"]`
  统一决定两条路径。
- 页②“高级（一般不用改）”新增“负片 non-model（可能丢网格）”，默认关闭，
  写进 `panel_build_state.json`；旧快照缺键按 False。
- 默认模型的 82/82 倒角、571 桥、58/1771 对象数不变。内网建模后确认负片仍是
  model sheet，且日志里有 `[网格] ...（model sheet）`。

## 2026-12-01 GUI 页①模型驱动：阵列 / PF 参数区 + `--pf-json`

- 页①顶部“设计样片”改为“模型”下拉（阵列 / PF），下方只显示对应参数区；
  选择存进 `panel_state.json`，重启沿用。阵列区功能不变。
- PF 区新增 `L_bus`/`L_ext`/`n_stubs`/`L1..L4`/`stub_offset`/`w`/`gap_bus`/
  `w_stub`/`gap_stub`/`d`/`R`，默认取 `spec.PF_OPTS`；正尺寸与 2/4 支节校验；
  参数存 `state["pf_params"]`。按钮：恢复 spec 默认 / 导出 PF 网表 / 应用到阵列。
- 阵列与 PF 导出都写 `out/panel_pf_params.json` 并带 `--pf-json`；写入失败时
  降级为 spec 默认并在日志里说明。该文件已进 `.gitignore`。
- `cli/run.py export` 与 `export_ir.main` 新增 `--pf-json`，合并顺序为
  `spec.PF_OPTS` → `--pf-json` → 显式 `--n`/`--lbus`/`--l-stub`；
  `export_pf_only_netlist(pf_opts=...)` 与 `build_pf_only(pf_opts=...)` 透传。
- 固定样片入口从界面移除；CLI 与测试保留 `--design sample/swapped/transmon`。
- 槽宽没有标准桥的段（如 `w_stub=25um` + `gap 3um`）不再让整份网表导出失败，
  只跳过该段的桥声明并打印警告；默认参数导出不变。
- `test_gui_panel` 覆盖模型下拉、`pf_params` 默认/校验/持久化、两类导出命令与
  “应用到阵列”同步；`test_pf_only` 增加 `pf_opts` 覆盖回读。

## 2026-12-01 GUI 建模助手：求解设置、样片、核对与批量填

- 页②新增求解设置：`--eigen-min-ghz` / `--eigen-modes` / `--eigen-passes` /
  `--eigen-delta` / `--port-termination` / `--port-ohm`。留空用渲染端默认，
  未勾“求解”时这些旗标不进命令；值写进 `panel_state.json`。
- 页①新增“设计样片”下拉（u10 / sample / swapped / transmon）。`cli/run.py`
  `export` 新增 `--design`，默认 u10 行为不变；非 u10 调用既有
  `export_*_netlist` hook，默认文件名沿用交付名。
- 导出后按页①表格的目标频率/腔长/耦合逐单元核对网表实际值；建模后用
  dry-run 预期计数核对 build 日志，建模成功再跑 `check_model.py` 清点。
  两块都只警告，并追加到网表旁的 `<网表名>_report.txt`。
- 页②新增网表摘要卡（格式、计数、PF 全参数、逐单元臂长/耦合、sha256），
  页①新增“与网表一致 / N 处不同”徽标。
- “开跑前体检”依次跑 `--check`、`--dry-run`，前一步失败即停。
- 页①每单元参数支持统一值、等差和粘贴批量填，预览错误行并禁用应用。
- 页④最终复核支持把选用值回填到页①，回填前写 `out/panel_undo.json`，
  可撤销一级。
- 建模选项持久化到独立的 `out/panel_build_state.json`；预设只保留正式建模、
  快速冒烟、只建金属+地。`panel_state.json` 不写入建模选项。
- 删除死控件“弧段”和“倒角半径”；“关闭倒角 (--no-fillet)”实际控制
  `--no-fillet`。
- 纯函数进 `panel.py --selftest`；新增 `tests/test_gui_panel.py`（20 项），
  加入 `run_all.py` QUICK，离线套件 20 → 21、快套件 15 → 16。
- 新增本地文件写入 `.gitignore`：`src/out/panel_build_state.json`、
  `src/out/panel_undo.json`、`src/out/*_report.txt`。

## 2026-12-01 P6 新 kind 自带特征/端口/禁区/桥跨度

- 组件声明仍是唯一入口：`metadata["qaotu"]` 新增可选 `features`、`ports`、
  `keepouts`、`bridge_spans` / `bridge_sizes`。新 kind 不需要改导出端或渲染端。
- `features`：`_declared_features` 按实例帧把局部 xy 落到世界坐标，与内置
  kind 计算的列表合并；现有设计不声明，特征集不变。
- `ports`：`_declare_ports` 在装配层按组件选项算数值公式（µm）。导出端
  `_declared_ports` 拼 `attach = "<实例>.<pin>"`；删除 `_ports` 与
  `spec.PORT_PINS` 引用。渲染端 `netlist_ports` 按 `attach` 找实例帧解析，
  不再读 `_purcell_filter` / PF 参数。合同要求数值 `formula`，拒绝表达式字符串。
- 禁区与桥：`InstanceContribution` 新增 `keepouts` / `bridge_spans` /
  `bridge_sizes`。`resonator_contribution` 声明耦合禁区与 trace 跨度，
  `pf_contribution` 声明总线/支节跨度与尺寸槽；导出端 `_resolve_bridges`
  通用排桥，删除 `_keepouts` / `_bridge_seeds`。`bridges` 与 `splice.keepouts`
  逐字段不变。
- 等价性（`out/_verify/scratch/p6/pin.py after`）：u10 / sample / swapped /
  transmon_swap 的 features、解析端口、keepouts、bridges、倒角目标与 dry-run
  摘要全部等价；唯一有意变化是 `ports[].formula` 由表达式改为数值。
- 新增验收：`test_new_kind_can_declare_features` /
  `test_new_kind_can_declare_ports`（Q_chip 上的 `probe_probe`）。
- 源码守卫 `test_source_guards`：netlist.py 不得出现 `PORT_PINS`；
  `netlist_ports` 不得出现 `_purcell_filter` / `L_bus_um`。
- 重新导出三个交付网表，更新 `VARIABLES.md` 哈希与 `build_hfss.py` 行。

## 2026-12-01 P5 导出端只读装配声明

- 装配层给每个组件写 `metadata["qaotu"] = {kind, unit}`（`_declare`）。
  `export_netlist` 按声明枚举与分派，删掉 `u{i}_res/cbit/unit/moat` 名字
  枚举和 `_v1_compat_etch_data` 的正则分组；没有声明的组件不进网表。
- 实例新增 `etch_group`。Q 层按单元写成 `etch_<chip>_u<N>`，其余按芯片
  写成 `etch_<chip>`。`merge_etches` 与渲染端 `--keep-etch` 都读这个字段，
  不再解析对象名；`merged_etches` 组里没人消费的 `key` 字段删除。
- `build_transmon_swap` 只放改名后的 `u0_star`（上游 `TransmonStar`），
  仍声明为 unit 0 的 flip_unit。原来“不同名被静默忽略”的用例改成断言导出。
- 新增未内置 kind 的验收。声明 `{kind: probe_probe, unit: 0}` 的组件走多边形
  通用路径，导出合同与渲染计划都通过。
- 等价性：去掉 `etch_group` 和 `key` 后，u10/sample/swapped 的新旧网表逐字段
  相等，`construct_sheets` 与 `--dry-run` 摘要不变；transmon_swap 只有
  `u0_unit` 改名 `u0_star`。
- 源码守卫 `test_source_guards` 禁止导出端出现 `u{i}_*` 名字和正则解析，
  并要求 `_merge_kept_etches` 读 `etch_group`。
- 重新导出三个交付网表，更新 `VARIABLES.md` 哈希。

## 2026-11-30 支节金属尖端倒角

- 新增特征类 `stub_tip_metal`：缝隙末端与中心导体之间构成的 90° 直角，
  每根支节 2 点；u10 倒角目标 74 → 82。
- 导出端在 `cpw.pf_stub_feature_points` 生成 `(xt, sy·(d±w_stub/2))`；
  合同不变，交付网表重新导出。
- `test_render_netlist_live` 的参考表补 8 行（按参考地面真角与解析切点），
  非目标真角 178 → 170；新增 `U10_FILLET_TOTAL_MODEL = 82`，旧路径基准
  仍为 74。
- 文档计数同步（02/04/05/06/00、VARIABLES）。
- 内网全量实测：`failures=0`、**82/82** 倒角（14 次调用）、571/571 桥、
  total 219.7 s；8 个新尖端目标全部倒上，切点正常。


## 2026-11-30 P4b 渲染端只认声明

- 网表顶层新增 `features: [{class, owner, chip, xy}]`：`xy` 是世界坐标
  （保留 6 位小数），`owner` 为实例名，PF 支节用 stub id。导出端按
  谐振器 → Cbit → PF 的旧渲染顺序汇总，只写 `splice.fillet.classes` 已声明的类。
- `toolbox_metal/cpw.py` 补齐 `_inst_frame` / `transform_points` 与
  `resonator_feature_points` / `pf_stub_feature_points`：短接端、23° 尖角、
  支节末端、T 结 A/B、基部 C/D 的纯计算。Cbit C/D 仍按实例参数算。
- `build_hfss.feature_fillet_targets` 改为按 `features` 分组，不再按 kind
  重算；`construct_sheets` 删除 PF/谐振器 kind 分支，只吃 `sheets`，缺了
  直接报错。删掉随之无引用的几何构造 helper（`pf_bus_segments` /
  `pf_stub_segments` / `resonator_segments` / `fillet_polyline` /
  `resonator_centerline_points` / `_stub_params` / `offset_path` /
  `transform_segments` / `_L` / `_A` 等）。
- 合同（导出端 `check_netlist_contract` 与渲染端 `check_netlist`）：构造段实例
  缺 `sheets` 报错（带实例名）；`features.class` 须已声明、`xy` 两个有限数、
  `chip` 非空；`features` 缺省视为空。
- 等价性：u10/sample/swapped/transmon_swap 的新旧 `feature_fillet_targets`
  逐项（class/owner/xy，1e-9）相等，顺序一致；`construct_sheets` 与
  `50b76bd` 的 kind 分支逐对象一致。`--dry-run` 不变：u10 100 片/25 步/
  74 目标/2 端口/571 桥；sample 15/5/17/2/158；swapped 96/23/62/2/459。
- 三个交付网表重新导出（带 `features`），`VARIABLES.md` 哈希已更新；
  新增负向用例（缺 sheets、未声明类）。


## 2026-11-30 P4a 图元配方

- 新增 `toolbox_metal/cpw.py`：PF/谐振器的纯 CPW 段代数（bus/stub/trace、
  圆弧、偏移、闭合检查）从 `build_hfss.py` 原样搬入；`build_hfss.py` 保留
  副本（bare-out 约束），parity 测试逐段钉住。
- 网表 PF/谐振器实例新增 `sheets: [{name, member, subtract, segments}]`，
  导出端用 cpw.py 计算；合同校验名称唯一、subtract 布尔、段首尾闭合。
- 渲染端 `construct_sheets` 优先按 `sheets` 建面，无配方才走旧 kind 分支
  （分支保留到 P4b）。`feature_fillet_targets` 本轮未动。
- 等价性：四个网表新旧路径逐对象 1e-9 一致；`--dry-run` 的构造片、unite、
  74 倒角、2 端口、571 桥不变；u10/sample/swapped 重新导出，哈希已更新。


## 2026-11-30 P3b 贡献层：段实例

- `InstanceContribution` 增加 `segments`（多边形实例为空）；`to_instance`
  按 kind 显式键序序列化，PF 的 `object_name` 仍在第 3 位，参数在
  `already_radiused` / `segments` 之前。
- 新增 `pf_contribution` / `resonator_contribution`：PF 与 MeanderHanger 的
  参数、构造段从 `netlist._pf_instance` / `_resonator_instance` 原样搬入。
  两个旧函数缩成转调；枚举、端口、连接、桥仍留在 `export_netlist`（P5 再拆）。
- 等价性：u10/sample/swapped/transmon_swap 的 canonical JSON sha256 与改动前
  相同；u10 导出经 LF 归一后与 `out/u10_netlist.json` 逐字节一致
  （6,726,065 字符；交付文件在 Windows 上为 CRLF）。
- `test_contribution` 扩到 12 项：PF/谐振器贡献与旧实现逐键且键顺序相等，
  `segments` 默认空，缺省参数与缺必填字段行为与旧实现一致。

## 2026-11-30 P3a 贡献层

- 新增 `exporters/contribution.py`：`Part` / `InstanceContribution` /
  `polygon_contribution` / `to_instance`。Cbit / FlipUnit / QubitMoat 的
  世界→局部、金属环卫生与弧拟合、逐行拆 Part，从 `netlist._polygon_instance`
  原样搬入；实例序列化的键与顺序不变。
- `_polygon_instance` 缩成两行转调；枚举与 kind 赋值仍留在 `export_netlist`
  （P5 再拆）。删掉旧实现里的死表达式 `f"pad_{name}" if False else name`。
- 等价性：u10/sample/swapped/transmon_swap 的 canonical JSON sha256 与改动前
  完全相同；u10 导出与交付文件逐字节一致（6,726,065 B）。
- 新增 `tests/test_contribution.py`（6 项，含旧实现对照）；run_all 现为
  15 快 / 20 全。


## 2026-11-30 TransmonStar 换组件门禁

- 新增 `assemble.build_transmon_swap()`：在 u10 上把 `u0_unit` 换成上游
  `TransmonStar`（同名、同位置/朝向、chip=Q_chip），并放一个不同名的
  `u0_star` 记录现状。
- 新增 `export_ir.export_transmon_swap_netlist()` 与对应 arch_hooks 入口。
- 新增 `tests/test_swap_qubit.py`（6 项）：合同、渲染计划、离线构造、最小间隙
  3.96 µm、星形替换、replica/unite/合并负片/fillet 的特殊路径；并显式钉住
  “不同名组件被静默忽略”的枚举缺口。
- 不改 `out/` 交付网表与哈希；星形 JJ 在 junction 表，导出端只读 poly，
  属已知建模缺口。


## 2026-11-30 P2 bare-out 收尾

- 新增 `tests/test_bare_out.py`：把 `build_hfss.py`/`check_model.py`/`panel.py`
  拷到隔离目录、清空 `PYTHONPATH`，跑 `--check`、`--dry-run` 和 panel
  `--selftest`；并静态检查三个文件没有顶层 import `Qaotu`/`qiskit_metal`。
- 新增 `tests/test_hygiene_parity.py`：导出端与渲染端的卫生实现逐轮廓比对
  （u10/sample/swapped，>100 环，容差 1e-9），钉住 bare-out 要求的两份拷贝。
- panel：网表下拉改为 `*_netlist.json`（sample/swapped 可见）；空气桥默认
  勾选改为读网表的 `bridges` 块，不再靠文件名里的 `_bridges`；文字菜单提示
  同步；`--selftest` 覆盖 bridges 判定。


## 2026-11-30 Q 近圆合并面弧拟合的实测

- 内网全量：366.9 → **217.9 s**。subtract 95.3 → **35.7**（Q 片 59.8 → **0.6**，
  C 35.5 → 35.2）；construct 37.0 → 24.2；bridges 151.8 → 97.2（seed 52.3、
  duplicate 44.2）；fillet 31.8 → 24.6。
- 地面 B-rep 顶点上限 64,000 → 43,600，桥和倒角阶段跟着变快。
- `failures=0`、74/74、571/571；相对最初的 1108.7 s 已降到 19.7%。


## 2026-11-30 合并负片弧拟合

- 对 `merged_etches` 的每个合并面外环/孔做弧拟合，门禁与金属轮廓相同
  （偏差 ≤0.05 µm、面积 ≤0.01%、对称差、Hausdorff）；整环失败不写，
  渲染回退点列。
- 字段沿用 `local_rings` schema：`merged_surfaces[].arc_segments` 与
  `hole_arc_segments`，`exterior`/`holes` 原样保留。
- u10 合并负片边数 15,530 → 1,393（C 5,280 → 1,363、Q 10,250 → 30，Q 面是
  近圆，压成 2 弧 + 1 短线）；20/20 面过门禁，最坏偏差 0.0046 µm、面积变化
  0.0038%。
- 渲染端 `merged_etch_plan` 复用 `_attach_ring_arcs`；`弧面` 计数包含合并面。
- 导出多约 9 秒离线拟合开销；三个交付网表重新导出。
- 修正：合并面只对“近圆”（拟合后 ≤8 段）写弧。C 片合并面与 `cut_uN_res`
  共享 31.56 µm 边界，弧偏差会让 `--keep-etch` 的 `unite etches etch_C_chip`
  失去严格重合而失败；C 退回折线，Q 的 10 个近圆面保留弧（10,250 → 30）。


## 2026-11-30 金属轮廓弧拟合

- 金属 `local_contours` 的每个环在导出端拟合直线/圆弧，整环门禁：点偏差
  ≤0.05 µm、面积变化 ≤0.01%、对称差 ≤0.01%、Hausdorff ≤0.05 µm；任一不过
  该环不写，渲染回退原点列。
- 网表新增 `arc_segments`（外环）与 `hole_arc_segments`（孔，逐项对齐），
  `exterior`/`holes` 原样保留。
- 渲染端 `add_sheet` 支持闭合弧环（首末段保证为直线以便收口），失败删半成品
  回退点列；`[render] 构造` 行新增 `弧面 N 张`。
- u10：金属环 50 个全部过门禁；渲染边数 14,730 → 3,250（Q 11,940 → 1,900，
  Q_pad 28.8x、C1 2.87x、Cbit 2.07x）；最大点偏差 0.0043 µm、面积变化 0.0012%。
- 导出多约 3 秒离线开销；三个交付网表重新导出。
- 合并负片未做（需先合并再拟合），留待下一单元。
- 内网全量实测：409.8 → **366.9 s**；subtract 112.9 → **95.3**（C 35.5、
  Q 59.8）、construct 44.2 → 37.0、fillet 31.8 → 28.4；`failures=0`、
  74/74、571/571。地面顶点 id 上限从 ~89,900 降到 ~64,000。


## 2026-11-27 修复复制份数判定

- 内网 2 单元实测：pyaedt 1.9 的 `duplicate_along_line` 对单对象传
  `clones=2` 返回 2 个新对象，是“新增份数”语义；桥的多对象种子复制则是
  “含原始的总数”。不能按返回值猜。
- 复制改为统计调用前后的对象名差集：数量正好就采用；多出一份就删掉并按
  `clones-1` 重试一次；其余不符直接回退逐成员建。
- `test_replica_groups` 增加“新增份数”语义用例（10 项）。

## 2026-11-27 FlipUnit 模板复制

- 网表新增附加块 `replica_groups`：十个 FlipUnit 的 `local_contours` /
  `segments` 哈希、`z_um`、朝向完全一致，帧只差整数倍 2262.742 µm。导出端
  逐项校验后才入组；合同与渲染前检查各有一份独立实现（建模机要能单文件运行）。
- 渲染端只建模板一套，再在 Global 沿 +x `DuplicateAlongLine` 复制；复制件按
  `subtract` 回填 `metals`/`etches`。复制失败（返回空/抛错/数量不符）逐成员
  回退建，对象数不变。
- u10 构造：100 张 → 64 次建面 + 4 次复制（36 张复制件）；`--raw-etch` 140 →
  68 + 8。对象总数仍是 58/1771（待内网复核）。
- 新增 `tests/test_replica_groups.py`（9 项）；三个交付网表重新导出，
  `VARIABLES.md` 的哈希已更新。
- 已知边界：`--raw-etch --keep-etch` 下复制出的负片名字不含 `_uN_`，
  `_merge_kept_etches` 可能并入 `etch_Q_chip`；默认合并负片路径不受影响。
- 内网全量实测：total 511.8 → **409.8 s**，construct 84.0 → **44.2 s**（100 张，
  复制 36 张，回退 0）；`failures=0`、74/74、571/571。

## 2026-11-27 subtract 形状校验改为可选

- 全量在 Q 片 subtract 之后仍会长时间停顿：形状校验要读整张地的拓扑
  （`GetFaceIDs` / `GetVertexIDsFromObject`），大模型上很慢。
- 默认不再做形状校验：subtract 只验“没抛异常 + 地面还在”（raw 名字查询）。
  `--verify-booleans` 打开原来的面数/顶点数比对。
- `_bool_shape`/`_subtract_failure` 保留，仅在该开关下调用。

## 2026-11-27 批量倒角与 unite 默认开启

- 内网 sample 验证通过：`unite steps=5 calls=4 failed=0`、`fillet targets=17
  calls=3 done=17 failed=0`、桥 158/158、`failures=0`，总 23.1 s（逐点/逐对时
  26.8 s）。
- 默认改为 `fillet_batch=6`、`unite_batch=True`；`--fillet-batch 1` 与
  `--no-unite-batch` 可回到逐点/逐对。`--fillet-fast-table` 仍默认关闭。
- 崩溃根因已排除批量本身（是 `_object_alive` 的 pyaedt 解析）。
- 全量实测（u10，2026-11-27）：**511.8 s**（上一版 777.5，原始 1108.7）。
  bridges 203.8（seed 124.6、duplicate 76.9）、subtract 114.6、construct 84.0、
  fillet 37.8（13 次调用，74/74）、unite 15.3（4 次调用，25 对）、
  `failures=0`、桥 571/571。

## 2026-11-27 subtract 校验改 raw 查询

- `_bool_shape` 不再用 `hfss.modeler[name]`（会触发 pyaedt 整模型解析，复杂
  模型上可能耗时数分钟），改为 `GetFaceIDs` + `GetVertexIDsFromObject`。
- 判定改以顶点数为主（2D sheet 挖孔后顶点必增，面数仍是 1），面数只做兜底。

## 2026-11-27 桥种子减少 AEDT 往返

- 桥种子图元改用 raw `oeditor.CreateRectangle` / `CreateBox`，逐一调用失败时
  回退 pyaedt；几何参数、命名和 `_object_attributes` 与 pyaedt builder 相同。
- 桥墩材料在创建属性记录里写一次，不再在 `create_box` 之后二次赋值；每颗
  种子回读一次，读回不是 `pec` 时打印 FAILED、删除半成品、记 failure。
- 新增 `[perf] bridges.seed.create` / `bridges.seed.material` 子计时与调用数。
- 默认路径未变：桥数、对象数、执行顺序不变；raw 路径未在实机验证，靠逐调用
  回退兜底。

## 2026-11-27 unite 批量与快表改为显式开启

- 崩溃根因：`_object_alive` 用 `hfss.modeler[name]` 探测，触发 pyaedt 整模型
  解析；批量 Unite 失败后该解析抛 AEDT API Error，会话随之失效，后续端口
  `GetModule` 只是症状。改为 raw `GetMatchedObjectName`，unite 路径不再做
  `modeler[...]` 查询。
- `--unite-batch`（`unite_batch`）默认 False，默认逐对；`--fillet-fast-table`
  （`fillet_fast_table`）默认 False，默认逐点读表。`--fillet-batch` 仍默认 1。
- 默认路径的 unite 调用数回到 25（u10）/ 5（sample），fillet 74 / 17 次。
- `test_render_batching.py` 扩到 22 项（默认逐对/逐点表、开关切换、批量失败
  不做 `modeler[...]` 查询）。

## 2026-11-27 倒角批量默认关闭（内网回归）

- 内网全量在 P8b 版本上于端口阶段崩：`GetModule("BoundarySetup")` 抛
  `GrpcApiError`。现场只有多顶点批量倒角、没有单点版本复现，默认批大小改回
  1（逐点），批量路径保留为 `--fillet-batch N`（cfg `fillet_batch`）。
- 顶点 id 与坐标的批量配对改为首/中/末三点探针，任一不符就退回逐点读表。
- `GetModule("BoundarySetup")` 抽成 `_boundary_module()`，3 次短重试；PEC 与
  端口都走它，最终失败带上下文抛出，不吞。
- `test_render_batching.py` 扩到 19 项（默认逐点、显式批量、配对污染回退、
  重试成功/失败）。

## 2026-11-27 倒角与 unite 批量化（P8b）

- unite：按 merge group 把同 blank 的连续对合成一次 `modeler.unite`。u10 的
  25 次成对调用降到 4 次（PF bus 一次、地与 bus 一次、谐振器 10 根一次、
  Cbit 10 个焊盘一次）。批量失败只对仍存活的工具退回逐对，不重复合并。
- 倒角：74 次单点 `fillet` 按 6 个一批（约 13 次）。批前核对批内每个 id 的
  实时坐标，stale 时整表重读重选；批次失败退回逐点，夹角日志和真尖角检查保留。
- 顶点表改为一次 `GetVertexIDsFromObject` + `vertex_positions`，锚点探测 id
  倒序，探测失败退回逐点读法。
- `[perf] unite` 增加 `calls=`，`[perf] fillet` 增加 `calls=`；新增
  `tests/test_render_batching.py`（13 项）。
- 内网复核：74/74、571、58/1771 不变；比较 `[perf] fillet`/`unite` 的 `calls`
  与秒数。

## 2026-11-27 渲染端正确性守卫（C1）

- 颜色：`cfg["color"]` 在渲染入口写入 `_COLOR_ON`；`--no-color` 不再是死开关。
- 桥：`DuplicateAlongLine` 返回空/失败时逐个回退；自检以实际 `AB_*_plate*` 片数为准，
  与乐观累加数不一致时记 `failures` 并把计数改成实际值。
- 桥模板：网表路径从未生成 `replicate` 条目；遇到时显式报“未实现”，不再静默少桥。
- `subtract`：地对象必须存活，面积（读不到时退回边数）必须变化，否则记 `failures`。
  2D sheet 挖孔后面数仍是 1，所以不以面数作判据。
- `unite`：工具对象必须消失，否则记 `failures`。
- PF：`check_netlist` 要求 `purcell_filter` 实例；内部取 PF 抛 `ValueError`，不再 `StopIteration`。
- `add_sheet`：任一孔建不出或孔减法失败时删除整张面并返回 `None`，不留孤儿孔/实心孔。
- 新增 `tests/test_build_guards.py`（9 项），本地全绿。

## 2026-11-27 合并负片（P1）

- 网表新增附加块 `merged_etches`：把 `local_contours` 的 subtract 轮廓负片按芯片/单元分组，
  用一次 `shapely.ops.unary_union` 做精确合并。u10 的 60 张轮廓负片并成 20 个面
  （C 10、Q 10），每组合并前后 `symdiff = 0`；15 张 `SegmentLoop` 原生弧负片保持 raw，
  总负片 75 → 35。
- 渲染端优先消费合并面，并按组丢弃被覆盖的轮廓负片；`--raw-etch`、块缺失或单组失败
  回落原始路径，失败进 `failures`。`--dry-run` 默认报 100 张构造片，`--raw-etch` 报 140。
- `--keep-etch` 仍按旧粒度留片（C 一张、Q 每单元一张），在线对象数保持 58/1771。
- 新增 `tests/test_merged_etch.py`（9 项）；`test_export_no_modeling` 把 `unary_union`
  白名单限定在 `merge_etches`。
- 三个交付网表重新导出，`VARIABLES.md` 的字节数与 sha256 已更新。

## 2026-11-27 网表唯一入口 / Qaotu 改名

- 导出 CLI 只写 `out/u10_netlist.json`；旧 `export_geometry.py`、`arcfit.py` 删除。
- `build_hfss.py` 只接受 `--netlist`，`--json` 报错。
- 网表 `format` 改为 `qaotu-netlist`，旧值 `qsim8-netlist` 兼容一版；环境变量
  `QAOTU_*` 为主，`QSIM8_*` 兼容一版。
- 旧交付 JSON 归档到 `archive/old-path/`；`docs/reviews/`、`out/view/`、
  `_template/`、`analyses/`、`_gui/`、`notes/` 删除。
- 删除以旧 JSON 为输入的用例；测试 fixture 统一为 LF。
- 仓库文件数 145 → 88。

## 2026-11-24 评审

本文记录截至 2026-11-24 评审时的主要变化。路径均相对于本仓库根目录。

## 1. 步骤 1 架构

目标是先把「整片网表导出」和「构造式渲染计划」做干净，再在步骤 2 里按网表真正建模。

- **整片网表导出**：`projects/Qaotu/lib/netlist.py` 实现 `export_netlist`；`projects/Qaotu/export_ir.py` 提供同名 hook `export_netlist`（转调 lib 实现）。新路径是干净导出：不 unary_union 预合并总线+支节，不以绝对 `fillet_targets` 作为倒角契约。
- **构造式渲染计划**：`projects/Qaotu/out/build_hfss.py` 中的 `plan_netlist`、`render_plan`、`check_netlist`。计划按 splice 顺序生成：先 subtract，再两两 unite，再沿边倒 1.5 µm（排除 already_radiused），然后才是端口和空气桥。
- **卫生**：`projects/Qaotu/lib/hygiene.py` 的 `collapse_pseudo_edges`；阈值集中在 `projects/Qaotu/spec.py`：`HYGIENE_COLLAPSE_UM = 0.10`。方法是布尔前伪边坍缩（网表字段 `hygiene.method = preboolean_collapse`），不是在导出端用 simplify/buffer 改源轮廓。约 3.5 µm 的 23° 短边会保留。

根上替换的四项补丁（见 `projects/Qaotu/tests/test_patches_replaced.py`）：

1. **PF 支节/总线精确对接**：`level5/purcell_filter.py` 里支节 `y_start` 取总线导体半宽，与总线共边、不重叠。验收见 `projects/Qaotu/tests/test_source_butt_join.py`。
2. **新导出路径不再用 Shapely 预倒角**：不以 Shapely 预倒 A/B 角、也不把绝对 `fillet_targets` 当作合同；倒角改为 unite 之后按特征类沿边进行。
3. **种子桥 + DuplicateAlongLine**：网表 `bridges.mode = seed_duplicate_along_line`（seed + 个数 + 节距/区间），渲染计划用种子桥再 `DuplicateAlongLine`，而不是只烤世界坐标点列。
4. **布尔前伪边坍缩**：见上，卫生在布尔运算之前做 false-edge collapse。

**已知缺口**：现有 `out/build_hfss.py` 的 `build()` 仍按旧的烤熟 `data["objects"]` / `data["chips"]` 建模，还不能按新网表构造式建模。这是步骤 2。

## 2. 联机发现的倒角 bug（AEDT 2023.1）

在 AEDT 2023.1、PyAEDT 0.26.3 上确认：`Object3d.vertices` 的返回顺序相对 `vertex_positions` 是反的（`GetVertexIDsFromObject` 结果倒序，而 `vertex_positions` 不倒序）。旧的 `fillet_after_unite` 按同一下标 zip，倒角会打到错误顶点。

修复在 `projects/Qaotu/out/build_hfss.py`：

- `_vertex_table`：按真实顶点位置建表，不再把 `vertices` 与 `vertex_positions` 按下标 zip
- `pick_fillet_vertex`：只接受距目标 ≤ `FILLET_PICK_TOL_UM`（0.5 µm）且夹角 < `FILLET_TANGENT_DEG`（170°）的真尖角
- 联机用 `oEditor.GetVertexPosition` 再核对顶点位置
- 若顶点 id 已过期（stale），重读后重选，并用 `print` 记录（`[fillet] stale id=...`；结束时打印 stale 重读次数）

## 3. 新增测试

步骤 1 门禁（设计机，不连 AEDT）：

- `projects/Qaotu/tests/test_netlist_contract.py`
- `projects/Qaotu/tests/test_source_butt_join.py`
- `projects/Qaotu/tests/test_export_no_modeling.py`
- `projects/Qaotu/tests/test_render_plan.py`
- `projects/Qaotu/tests/test_patches_replaced.py`

倒角测试：

- `projects/Qaotu/tests/fillet_check.py`
- `projects/Qaotu/tests/test_fillet_targets.py`（9 个 `test_*` 用例）
- `projects/Qaotu/tests/test_fillet_live.py` 与 `projects/Qaotu/tests/aedt_fillet_readback.py`：仅当 `QAOTU_RUN_AEDT=1` 时运行，否则跳过

步骤 2/3 测试在对应 hook 尚不存在时 skip，不 FAIL（见 `projects/Qaotu/tests/arch_hooks.py` 的 `HookSkip` / `HookMissing` 约定）。

## 4. 用户笔记本上的联机结果

- 时间：2026-11-24 23:30–23:39（Asia/Shanghai）
- 环境：AEDT 2023 R1
- 无桥：退出码 0，66/66 倒角成功，58 个对象
- 有桥：退出码 0，1771 个对象，571 座桥板
- Eigenmode Setup1，50 Ω RLC 端口
- 无辐射边界，无约瑟夫森结（JJ），未跑求解

## 5. 步骤 2

步骤 1 留下的缺口（`build()` 还不能按新网表建模）在本步补上：渲染器按干净网表构造式建模。步骤 1 未决的「PF A/B 倒角落点」也一并定下。

- **新入口 `render_netlist`**：`projects/Qaotu/out/build_hfss.py` 的模块级 `render_netlist(netlist, ...)`。命令行用 `--netlist <网表.json>`（例如 `out/u10_netlist.json`），不带 `--json`。正式旗标与联机测试 `OFFICIAL_FLAGS`（及面板默认 `DEFAULT_BUILD`）一致：

      python build_hfss.py --netlist out/u10_netlist.json --fresh --arc --fillet-after-unite --fillet-um 1.5 --keep-etch --substrate --airbox --ports --port-termination lumped_rlc --solve [--bridges]

  另支持 `--non-graphical`（或环境变量 `QAOTU_NON_GRAPHICAL=1`）无界面启动，`--graphical` 可覆盖；这一项不在 `OFFICIAL_FLAGS` 里，是独立开关。

- **组装与导出 hook**：`projects/Qaotu/assemble.py` 提供 `build_sample` / `build_u10` / `build_swapped`。`projects/Qaotu/export_ir.py` 对应 `export_sample_netlist` / `export_u10_netlist` / `export_swapped_netlist`，均默认 `write=False`（测试不改写产品 `out/`）；`write=True` 时才分别写 `out/sample_netlist.json`、`out/u10_netlist.json`、`out/swapped_netlist.json`。

- **571 座桥诚实生成**：按段为 feed_L 21 + feed_M 135 + feed_R 21 + 4 根支节各 56 + 10 个腔 ×(4+3+4+6)=170，合计 571，与旧路径桥座坐标逐座一致（不是凑总数或硬编码）。修了两个生成 bug：① 支节水平段区间方向——左侧支节 x 递减，原先把反向区间直接交给铺座会得到 0 座，现按从小到大排序；② `feed_M` 过滤错误曾多出 2 座（137 而非 135），改为整段固定节距网格再剔除耦合禁区，不重新均分。见 `lib/netlist.py` 的 `_bridge_seeds`。

- **A/B 在 AEDT 内按特征类倒 1.5 µm**：网表特征类 `pf_metal_AB`（`method=aedt_feature_edge`，半径 `spec.POST_SPLICE_FILLET_UM` = 1.5 µm），unite 之后沿边倒，不再 pending、也不在导出端 Shapely 预倒。倒角目标 74 = 66（5N+4n，步骤 1 / 旧路径地面目标）+ 8（2n 个 PF T 结 A/B）。这关闭了步骤 1 的未决项「PF A/B 倒角落点」。

- **地面范围与旧 `export_ir` 一致**：`lib/netlist.py` 的 `_chip_ground_extents_um` 按旧路径算法（几何包围盒 + 缓冲，Q 片按几何裁，`use_die=False`），不是整片 die。当前 `out/u10_netlist.json` 中 C 地面 `[-30401.4602, -595.0, 30401.4602, 313.0]`、Q 地面 `[-14800.0, -595.0, 14800.0, 313.0]`，与旧 `out/u10_nb.json` 相同。

- **渲染卫生不再删除直边切点**：`build_hfss.collapse_pseudo_edges` 把「另一侧邻边 ≥ keep_min 的顶点」（真实直边端点 / 弧与直边切点）当作锚点保留，短边改删另一端的弧离散点。旧算法按遍历方向删短边后一个端点，会把 Cbit C/D 下角（y=−275）直边上的切点删掉，直边斜掉、联机 A 遍切点偏差 0.0573 µm（超过 0.05 µm 门限）。函数文档写的是斜掉约 0.04 µm。

- **用户笔记本联机结果**（AEDT 2023.1）：无桥 58 个对象；有桥 1771 个对象；74/74 倒角切点偏差 ≤ 0.0156 µm；Eigenmode Setup1，50 Ω RLC 端口；未跑求解。

## 未决事项

- PF A/B 倒角落点已在步骤 2 定为：AEDT 内按特征类 `pf_metal_AB` 倒 1.5 µm（见上）。
- 步骤 2 已完成（按网表的 `render_netlist` 路径）。
- 步骤 3 尚未完成
