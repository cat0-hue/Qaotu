# 11 · 网表重构全过程

> 时间范围：2026-11-24 到 2026-12-01。范围：Qaotu 从旧 JSON 路径迁到
> `qaotu-netlist` v1，并把导出端与渲染端的职责重新划清。
> 本文是过程记录。字段速查见 [07-schema.md](07-schema.md)，渲染步骤见
> [04-render-plan.md](04-render-plan.md) 和 [05-render.md](05-render.md)，
> 测试清单见 [06-tests.md](06-tests.md)。读者是接手这套流水线的维护者。
> 第 10 节的命令可以复现文中的数字。本文按提交 `8da39fc` 编写。

## 1. 起点

旧路径交给渲染端的是一份结论。导出端先用 Shapely 把 PF 总线和支节合并成
一块 `bus_pf`，把 A/B 角预先倒圆，再写出最终多边形、571 个桥座的世界坐标、
66 个绝对倒角点和烤熟的端口四边形。渲染端 `build()` 只看
`data["objects"]` 和 `data["chips"]`，照着这些坐标建面。

这份契约有三类问题。

1. 几何一改，绝对坐标就漂。倒角点和桥点是某次实现的结果，不是设计意图。
   改一个臂长或 PF 尺寸，导出端要重新算完所有点，渲染端无法判断这些点
   还是不是同一件事。
2. 导出端替 AEDT 做完了建模。合并、预倒角、桥座排布都在导出端发生。
   渲染端拿到的是已经处理过的结果，出错时无法从声明追到源头。
3. 测试只能验最终坐标。合同不描述“允许什么”，只描述“这次算出了什么”。
   一个字段改名或一次布尔顺序变化，测试很难提前发现。

2026-11-24 的评审把这套契约作为改造对象。目标不是换一种 JSON 写法，
而是把“设计意图”和“AEDT 操作”分开。

## 2. 目标：五条铁律

重构后的边界写在 [README.md](README.md) 里，共有五条。

1. 网表里没有建模命令。出现 `pyaedt`、`oEditor` 或 `hfss.modeler` 即合同失败。
   网表可以单独拷到建模机。
2. 网表里没有绝对倒角坐标。倒角以特征类、半径和每类个数声明，坐标由渲染端
   在 unite 之后按参数计算。
3. 不预合并、不预倒角。导出端不合并总线和支节，不用 Shapely 预倒 A/B 角，
   不用 `simplify` 或 `buffer` 改源轮廓。
4. 顺序固定。构造、卫生、减负片、两两 unite、沿边倒角、PEC、端口、桥、
   衬底和空气盒、负片网格、求解设置。
5. 失败中止。卫生塌缩、合同检查、联机关键步骤失败都报错，不靠“看起来差不多”
   继续。

一句话概括：**导出端只序列化，不建模。渲染端只按声明构造，不读烤熟结果。**
旧路径和新路径的逐项对比见 [00-old-vs-netlist.md](00-old-vs-netlist.md)。

## 3. 时间线

| 日期 | 提交 | 阶段 | 改了什么 | 证据 |
|:--|:--|:--|:--|:--|
| 11-24 | `f1d1ec7` | 基线 | 导入 qsim8 与 level5 快照，记录步骤 1 的架构 | `CHANGES.md` 2026-11-24 节 |
| 11-24 | `1eddb5c` | 步骤 1 | 干净网表、构造式渲染计划、四份补丁被替换 | 合同 6 + 4 + 4 + 2 + 9 项 |
| 11-24 | `8727a54` | 步骤 2 | `render_netlist` 按网表建模，571 桥种子修正 | 联机无桥 58、有桥 1771 个对象，74/74 倒角 |
| 11-25 | `71bdad0` | 布局 | qsim8 迁成 Qaotu 包布局 | 导入路径统一 |
| 11-27 | `453d6e5` | 退役 | 旧 JSON 入口停用，格式改为 `qaotu-netlist` | 仓库文件 145 → 88 |
| 11-27 | `247de20` | P1 | 合并负片精确 union，75 → 35 张负片 | dry-run 100 片，symdiff 0 |
| 11-27 | `9c406a8` 到 `17eba64` | 性能 | 批量 unite 与倒角、raw 顶点查询、FlipUnit 模板复制 | 1108.7 → 511.8 → 409.8 s |
| 11-30 | `58faf52` | 性能 | 金属轮廓弧拟合 | 边数 14,730 → 3,250，366.9 s |
| 11-30 | `24e98f6` | 性能 | 合并负片弧拟合，只对近圆面写弧 | 边数 15,530 → 1,393，217.9 s |
| 11-30 | `6a271bb` | P2 | 裸 `out/` 可运行，卫生实现双份 parity | `test_bare_out`、`test_hygiene_parity` |
| 11-30 | `967fb59`、`777aec5` | P3 | 贡献层：多边形、PF、谐振器逐类拆出 | canonical JSON sha256 不变 |
| 11-30 | `af7dc97`、`2e97d98` | P4 | 图元配方与顶层 `features`，渲染端删 kind 分支 | 四份网表逐字段等价 |
| 11-30 | `358cb4c` | 倒角 | 支节金属尖端特征类，74 → 82 | 联机 82/82 |
| 12-01 | `a3dfc95` | P5 | 装配层声明 `kind/unit`，导出端停止按名字枚举 | 去掉 `etch_group` 后逐字段相等 |
| 12-01 | `d15878f` | P6 | 新 kind 自带 features、ports、keepouts、桥跨度 | 四设计逐项等价，端口公式改数值 |
| 12-01 | `f50d713` | 负片 | 默认 model sheet 加 10 µm 网格，`--gap-nonmodel` 才非 model | 82/82、571/571、无桥 58 和有桥 1771 不变 |
| 12-01 | `16a8fb4` | 修复 | subtract 前把 `(名字, 组)` 归一成对象名 | 联机 82/82、571/571、1771 |
| 12-01 | `768cbff` | 弧拟合 | 导入件走 free 策略，内置件仍走 shared | 3274 点 → 105 段，共享边回退 |
| 12-01 | `8da39fc` | 收口 | 变更说明与验收数字同步 | 全量门禁绿 |

## 4. 第一次切割：换契约

这一步发生在退役之前。导出端先改成只写声明，渲染端再补上按声明构造的能力。
两个入口分开做，是为了在旧路径还能跑的时候逐项对照。

### 4.1 网表里写什么

网表 `qaotu-netlist` v1 由一个设计压成六类声明。

- `instances`：41 个实例。PF、10 个谐振器、10 个 Cbit、10 个 FlipUnit、
  10 个 Moat。每个实例带全局位置、朝向、芯片、层和局部几何。
- `segments`：58 条构造段。PF 的 `feed_L/M/R` 和 `stub1..4`，谐振器的
  `coupling` 和 `res_run0..3`。支节只存接点、长度、半径和 `butt_join`。
- `connections`：20 条连接规则。谐振器末端到 Cbit 按中心线对齐，耦合段到
  总线保持缝宽、不合并。
- `splice`：合并组、倒角特征类、禁区、芯片计划。倒角只写“哪个类、
  半径多少、每个单位几个”，不写坐标。
- `bridges`：57 颗种子。每颗种子给区间、首座、座距和座数，渲染端再用
  `DuplicateAlongLine` 展开成 571 座。
- `ports`：2 个端口公式。渲染端用所属实例的帧和数值公式算出四边形与积分线。

字段的完整来源见 [02-export.md](02-export.md)，速查见
[07-schema.md](07-schema.md)。

### 4.2 渲染端按什么顺序做

渲染端先离线算计划，再连 AEDT。计划阶段把“要建什么”变成普通 Python 数据，
不启动 AEDT。所有片数、unite 步数、倒角目标、端口和桥座先在离线对一遍。

顺序是固定的。构造、卫生、减负片、两两 unite、沿边倒角、PEC、端口、桥、
衬底和空气盒、负片网格、求解设置。

倒角必须在 unite 之后。台阶角是布尔之后才出现的。PF 支节到总线再到地，
按 `splice.merge_groups` 成对 unite。u10 的 25 步是这样来的：PF 5 步，
谐振器短接端 10 步，Cbit 焊盘 10 步。

### 4.3 退役

旧路径退役按 A 到 E 五段执行，计划写在
[09-retire-old-path.md](09-retire-old-path.md)。

1. 阶段 A 只切默认入口，不删代码。所有正式命令改走网表。
2. 阶段 B 删导出端的旧实现。
3. 阶段 C 删渲染端的旧实现。
4. 阶段 D 改工具、测试和文档。
5. 阶段 E 跑离线与联机验收。

退役前冻结了基准：u10 网表的 sha256、实例、段、桥、倒角、对象数，以及旧
JSON fixture。旧交付 JSON 移到 `archive/old-path/`，只作历史参照。

有一条前置条件被明确豁免：新路径没有先完成一次 Eigenmode solve。旧路径是
当时唯一有完整回退链的建模路径。为了尽快让网表成为唯一入口，团队选择跳过
这次求解，回退依赖 git 历史。这条决定要记住：**重构证明的是能建出模型，
不是能解出频率。**

## 5. 第二次切割：换所有权

契约换完之后，代码的所有权仍然混在几个大函数里。P2 到 P6 把这部分拆开。
每一阶段都要求上一阶段的输出逐字节或逐字段不变，所以拆的是代码位置，
不是设计。

### 5.1 P2：渲染端能单独运行

渲染端要去内网建模机，不能依赖 Qiskit Metal 或 `toolbox_metal`。P2 把
`build_hfss.py`、`check_model.py` 和 `panel.py` 拷到空目录，清掉
`PYTHONPATH`，跑 `--check`、`--dry-run` 和面板自检。同时用
`test_hygiene_parity` 钉住导出端和渲染端两份卫生实现的逐轮廓一致性。

### 5.2 P3：贡献层

P3 新增 `exporters/contribution.py`。Cbit、FlipUnit、Moat 的世界到局部
变换、金属环卫生和弧拟合，以及 PF、谐振器的参数与构造段，从 `netlist.py`
搬进各自的贡献函数。`netlist.py` 只负责汇总。

验收方式是 canonical JSON 的 sha256。u10、sample、swapped、transmon_swap
四份网表在改动前后逐字节相同。P3a 和 P3b 分两次提交，每次都比对一次。

### 5.3 P4：图元配方与特征声明

P4a 让导出端用 `toolbox_metal/cpw.py` 算出 PF 和谐振器的 `sheets` 配方，
每张片给名字、成员、是否减料和段列表。渲染端先按配方建面，旧的 kind 分支
暂时保留。

P4b 删掉 kind 分支。网表新增顶层 `features`，每个倒角目标写类、所属实例、
芯片和世界坐标。渲染端按 `features` 分组，不再按 kind 重算。缺 `sheets`
的 PF 或谐振器实例由合同直接拒绝，带实例名。

验收是对比四个设计的 `feature_fillet_targets` 和 `construct_sheets`。
新旧结果逐项相等，容差 1e-9，`--dry-run` 的片数、unite、倒角、端口、桥
全部不变。

### 5.4 P5：只读装配声明

P5 之前，导出端按 `u{i}_res`、`u{i}_cbit` 这类名字枚举组件。组件一改名，
导出端就静默漏掉。P5 让装配层给每个组件写
`metadata["qaotu"] = {kind, unit}`，导出端只按声明分派，没有声明的组件
不进网表。

实例新增 `etch_group`。Q 层按单元写 `etch_<chip>_u<N>`，其余按芯片写
`etch_<chip>`。负片合并和渲染端的 `--keep-etch` 都读这个字段，不再解析
对象名。

源码守卫禁止 `netlist.py` 再出现 `u{i}_*` 名字枚举和正则分组。

### 5.5 P6：新 kind 自带声明

P6 把同一套思路推到组件层。组件可以在 `metadata["qaotu"]` 里声明
`features`、`ports`、`keepouts`、`bridge_spans` 和 `bridge_sizes`。导出端
只做实例帧变换和通用排桥，渲染端按 `ports[].attach` 找实例、按 `features`
分组，都不认 kind。

新增验收用一个未内置的 `probe_probe` 组件，在 Q 片上声明特征和端口，
导出合同与渲染计划都通过。加一个新器件不需要改导出端或渲染端。

P6 也带来一次回归。`etches` 从对象名改成 `(名字, 组)` 元组后，subtract 仍把
元组和金属名一起交给 AEDT。AEDT 跳过元组，只减了中心导体，负片和中心导体
看起来是反的。修复见第 7 节。

## 6. 第三次切割：压性能

新路径一开始比旧路径慢得多。旧路径只建 72 个对象，负片在导出端已经合并成
11 个。新路径建 140 张片，其中 75 张是原始负片，60 张局部负片合计 54,340 个
点。负片从导出端的 Shapely 并集挪到 AEDT 的 Parasolid 布尔和倒角阶段，
ground 的 B-rep 变复杂，subtract、unite、倒角和顶点表都跟着变慢。

第一版全量 1108.7 s。旧路径是 200 到 300 s。即使关掉倒角和桥，新路径仍要
596.9 s。

优化按影响面排序，分四步落地。

1. 合并负片。P1 把 60 张轮廓负片按芯片或单元 union 成 20 个面，总负片
   75 降到 35。构造片从 140 降到 100。symdiff 为 0。
2. 模板复制。10 个 FlipUnit 的局部几何哈希相同，帧只差整数倍 pitch。
   只建 u0 一套，再用 `DuplicateAlongLine` 复制。构造从 100 张降到
   64 次建面加 4 次复制。
3. 批量和 raw 查询。unite 从 25 次成对调用降到 4 次，倒角按 6 个一批。
   会话中途的顶点检查改用 raw `oEditor`，不用 `hfss.modeler[name]`。
   后者会触发 pyaedt 整模型解析，复杂模型上会卡几分钟，批量失败后还会把
   会话带死。
4. 弧拟合。金属轮廓 50 个环全部过门禁，边数 14,730 降到 3,250。合并负片
   的 20 个面过门禁，边数 15,530 降到 1,393。地面 B-rep 顶点上限从约
   89,900 降到 43,600，桥和倒角阶段一起变快。

实测总时间：1108.7 → 777.5 → 511.8 → 409.8 → 366.9 → 217.9 s。加上
8 个支节金属尖端倒角后是 219.7 s。最后两个数字来自 2026-11-30 的内网全量，
`failures=0`、74/74（后来 82/82）、571/571。硬件没有记录，这些数字只用于
同机对比。

弧拟合有一条重要限制。拟合后的弧不能破坏与相邻负片的共边。C 片合并面与
`cut_uN_res` 共享 31.56 µm 边界，弧偏差会让 `--keep-etch` 的
`unite etches etch_C_chip` 失去严格重合。所以合并面只对“拟合后不超过 8 段”
的近圆面写弧。C 片退回折线，Q 片的 10 个近圆面保留弧。

2026-12-01 又加了一档 `free` 策略给导入组件。内置 kind 和共享边合并面仍走
`shared`，对称差上限 1e-4，合并面段数不超过 8。导入组件走 `free`，点偏差
0.05 µm、面积 1e-4、对称差 5e-4、Hausdorff 0.05 µm，不限段数。上游
`ReadoutResFC` 金属环 3274 点拟合为 105 段，其中 89 条直线、16 段弧。C 片
合并面 2385 点拟合为 103 段，87 条直线、16 段弧。直角十字没有可拟合的弧，
保持点列。`free` 合并面如果与段式负片共边，退回 `shared`。

## 7. 收口：三个线上缺陷

重构后期有三个缺陷是由真实 AEDT 会话暴露的。它们决定了后来加的守卫。

### 7.1 倒角顶点顺序

在 AEDT 2023.1 和 PyAEDT 0.26.3 上，`Object3d.vertices` 的返回顺序相对
`vertex_positions` 是反的。旧 `fillet_after_unite` 按同一下标 zip，倒角会
打到错误顶点。修复是 `_vertex_table` 按真实坐标建表，`pick_fillet_vertex`
只接受距目标 0.5 µm 内、夹角小于 170° 的真尖角。顶点 id 过期时重读重选。
联机后用 `oEditor.GetVertexPosition` 复核。

### 7.2 负片元组被跳过

P6 把 `etches` 改成 `(对象名, 组名)` 元组。subtract 仍然把元组和金属名混在
一起交给 AEDT。AEDT 跳过元组，负片没有参与减法，只减了中心导体。修复是
新增 `_etch_names()`，subtract 和 delete 都先取对象名。`test_build_guards`
和 `test_source_guards` 各加两例，禁止再把元组直接交给 AEDT。

这次事故的教训写进了 `src/CLAUDE.md`：`etches` 的每一项都是元组，任何
subtract 或 delete 之前必须先归一。

### 7.3 `--gap-nonmodel` 是死开关

`--gap-nonmodel` 以前只在 argparse 里，从未写进 `cfg`。默认路径一直把负片
设为 non-model，可能丢网格。修复后默认把 `--keep-etch` 留下的负片保持为
model sheet，并赋 10 µm 长度网格。只有 `--gap-nonmodel` 才设为 non-model。
`cfg["nonmodel"]` 默认 False，GUI 快照缺键按 False。

另外两个缺陷也在这段时间修掉。

- 桥种子反向区间。左侧支节 x 递减，原先把反向区间直接交给铺座会得到 0 座。
  改为先排序。`feed_M` 的过滤错误曾多出 2 座，改为整段固定节距网格再剔除
  耦合禁区。571 座是逐段算出来的，不是凑总数。
- `DuplicateAlongLine` 的份数语义。pyaedt 1.9 对单对象传 `clones=2` 返回
  2 个新对象，是“新增份数”。桥的多对象种子复制是“含原始的总数”。不能按
  返回值猜。改为统计调用前后的对象名差集，数量正好就采用，多出一份就删掉
  并按 `clones-1` 重试，其余不符回退逐成员建。

## 8. 验证体系

重构的每一步都靠同一套证据链收口。

### 8.1 两份合同

导出端有 `check_netlist_contract`，16 条规则。渲染端有 `check_netlist`，
8 条规则。两份实现独立，因为渲染端要能单文件拷到建模机，不能 import 导出端。

合同检查的是声明，不是坐标。必填字段、负片分组的形状、倒角类的声明、
端口公式必须是数值、桥种子的区间与座数、缺失的 `sheets`、绝对倒角坐标、
`pyaedt` 命令，全部在合同里。

### 8.2 冻结基准与哈希

退役前冻结了 u10 网表和旧 JSON fixture。后来加了多层哈希。

- `VARIABLES.md` 记三份交付网表的字节数和 sha256，由
  `test_delivery_hashes` 解析并与实际文件比对。
- `test_merged_etch` 去掉 `merged_etches` 和弧提示后，对语义字段做 sha256。
  语义哈希不变，说明合并负片和弧拟合只是渲染优化。
- 冻结 fixture 的行尾统一为 LF，`.gitattributes` 钉住。Windows checkout
  的 CRLF 不会再让 md5 红。

### 8.3 离线口径

`build_hfss.py --netlist ... --check` 和 `--dry-run` 是不连 AEDT 的 oracle。
u10 的当前口径是：41 实例、58 段、20 连接、100 张构造片、25 步 unite、
82 个倒角目标、2 个端口、571 座桥（57 颗种子）。`--raw-etch` 报 140 片。

样片和换组件样片也走同一套合同。sample 是 15 片、5 步 unite、17 个倒角、
2 个端口、158 座桥。swapped 是 96 片、23 步、62 个倒角、2 个端口、459 座桥。

### 8.4 联机验收

内网跑 `test_render_netlist_live.py`，`QAOTU_RUN_AEDT=1` 才启动 AEDT。
记录的数字是：无桥 58 个对象，有桥 1771 个对象，571 座桥板，82/82 倒角，
切点偏差不超过 0.0156 µm，170 个非目标真角保留，Eigenmode Setup1 建好，
2 个 50 Ω 集总 RLC 端口，未跑 analyze。

### 8.5 源码守卫

有些错误不会让测试红，但会在下一次改动中复发。源码守卫专管这类。

- 导出端不得按 `u{i}_*` 名字枚举组件。
- `--keep-etch` 必须读网表的 `etch_group`。
- `netlist.py` 不得出现 `PORT_PINS`，`netlist_ports` 不得读 PF 参数。
- 长会话中途的对象和几何检查只能用 raw `oEditor`，禁止 `hfss.modeler[name]`。
- subtract 和 delete 之前必须调用 `_etch_names`。
- 离线套件清单只在 `run_all.py` 的 `QUICK` 和 `SLOW` 里维护。

### 8.6 测试运行

`run_all.py` 并行跑离线套件，`--quick` 是每次改动先跑的集合。导出结果按
源码内容指纹缓存在 `_verify/tests_cache/`，改 `spec.py`、`qlibrary/`、
`designs/` 或 `exporters/` 才失效。要强制新鲜导出，设
`QAOTU_TEST_NO_CACHE=1`。

项目内还有两个验证技能。`verify-qaotu` 驱动 CLI、合同、计划和面板自检，
带功能地图。`verify-bridge-keepout` 穷举每个网表的桥座，证明没有桥落在
耦合禁区里，每条总线区间等于跨度减禁区。两者都是本机可跑的。

## 9. 结果

重构完成后，四层边界是清楚的。

- `spec.py` 是唯一参数源。
- 器件层只定义几何、参数和引脚。
- 装配层只摆器件和调腔。
- 导出层只序列化声明，不建模。
- 渲染层只按声明构造，不重算计划。

设计本身没有变。地面范围、无桥 58 和有桥 1771 个对象、571 座桥、82 个倒角、2 个端口、
50 Ω 端接和 Setup1 都与旧路径一致。变的是契约和所有权。

收益有三点。

1. 建模机只需要 `build_hfss.py` 和一份网表。不装 Qiskit Metal，不读源码。
2. 新器件可以在组件里声明特征、端口、禁区和桥跨度。导出端和渲染端不用改。
3. 错误在导出或计划阶段就能暴露。合同、dry-run、源码守卫和冻结哈希把大部分
   回归挡在连 AEDT 之前。

代价也要写清楚。`build_hfss.py` 现在约 3.5k 行，承担构造、卫生、合并顺序、
特征倒角和桥。网表 schema 是两端共同契约，改字段会同时影响导出、渲染和
测试。所以每加一个字段，都要同时改合同、测试和文档。

性能从 1108.7 s 降到 217.9 s，是原始时间的 19.7%，接近旧路径的 200 到
300 s 量级。这是合并负片、模板复制、批量化、raw 查询和弧拟合共同的结果，
不是单项优化。

## 10. 复现命令

以下命令在仓库根目录 `D:\quibte_aotu\qiskit-metal-main` 执行。

```bat
set PYTHONPATH=projects;.
set PYTHONUTF8=1

:: 参数与装配
.venv\Scripts\python.exe -m Qaotu.src.cli.run define
.venv\Scripts\python.exe -m Qaotu.src.cli.run assemble

:: 导出到 scratch，不覆盖交付网表
mkdir projects\Qaotu\src\out\_verify\scratch\refactor
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --out projects\Qaotu\src\out\_verify\scratch\refactor\u10_netlist.json

:: 合同、计划、构造摘要
.venv\Scripts\python.exe projects\Qaotu\docs\netlist-path\inspect_netlist.py projects\Qaotu\src\out\_verify\scratch\refactor\u10_netlist.json
.venv\Scripts\python.exe projects\Qaotu\src\out\build_hfss.py --netlist projects\Qaotu\src\out\_verify\scratch\refactor\u10_netlist.json --check
.venv\Scripts\python.exe projects\Qaotu\src\out\build_hfss.py --netlist projects\Qaotu\src\out\_verify\scratch\refactor\u10_netlist.json --dry-run --ports --bridges

:: 离线套件
.venv\Scripts\python.exe projects\Qaotu\src\tests\run_all.py --quick
```

dry-run 的关键行应当是：

```text
[check] netlist ok: 41 instances
[render] 离线：100 张构造片，unite 25 步，倒角目标 {'ground_C_chip': 82}，端口 2，桥 571 座（57 颗种子）。
```

内网建模：

```bat
cd /d D:\hch\qsim8
python build_hfss.py --netlist u10_netlist.json --fresh --keep-etch --bridges --substrate --airbox --ports --port-termination lumped_rlc
python check_model.py
```

`--solve` 加不加取决于这次是否要跑 Eigenmode。重构的验收数字只覆盖建模，
不覆盖 solve。

## 11. 未完成与边界

- 旧路径退役时没有先完成一次 Eigenmode solve。回退依赖 git 历史。这是
  有意接受的缺口。分析结果不是这次重构的验收项。
- 2026-12-01 之后另有一个原生 AEDT 变量的原型。它证明连续几何可以由
  设计变量驱动，但桥的座数不能增删。3 单元阵列在 L_c 等于 178、240、315
  时出现 165 到 164 到 163 座的跳变。变量只能移动已建桥体。跨区间时必须
  重建桥层。这个结论不属于网表重构，但它约束了后续扫参方案。
- 网表 schema 的字段改名仍会同时破坏导出合同、渲染合同和至少三个测试。
  改字段前先读 [03-contract.md](03-contract.md)。

## 12. 读哪里

- 旧路径与新路径的逐项对比：[00-old-vs-netlist.md](00-old-vs-netlist.md)
- 装配：[01-assemble.md](01-assemble.md)
- 导出字段来源：[02-export.md](02-export.md)
- 合同：[03-contract.md](03-contract.md)
- 离线计划与构造：[04-render-plan.md](04-render-plan.md)
- 联机渲染：[05-render.md](05-render.md)
- 测试与验收：[06-tests.md](06-tests.md)
- 字段速查：[07-schema.md](07-schema.md)
- 命令与排错：[08-commands.md](08-commands.md)
- 退役计划与执行记录：[09-retire-old-path.md](09-retire-old-path.md)
- 渲染性能实测与优化计划：[10-render-performance.md](10-render-performance.md)
- 变更说明：[CHANGES.md](../../CHANGES.md)
- 四层架构：[ARCHITECTURE.md](../../src/ARCHITECTURE.md)
- 当前交付数值：[VARIABLES.md](../../src/VARIABLES.md)
