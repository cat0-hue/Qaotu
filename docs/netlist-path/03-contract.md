# 03 · 合同：网表允许什么、禁止什么

网表有**两道**检查，职责不同：

| 检查 | 位置 | 何时跑 | 失败行为 |
|:--|:--|:--|:--|
| 导出合同 | [`exporters/netlist.check_netlist_contract`](../../src/exporters/netlist.py#L780) | `export_netlist()` 返回前 | `raise ValueError`，不产出网表 |
| 渲染合同 | [`build_hfss.check_netlist`](../../src/out/build_hfss.py#L295) | `--netlist` 入口、`render_netlist()` 开头 | 返回错误列表 / CLI 退出码 1 |

导出合同更严，是权威；渲染合同故意宽松，只拦“到了建模机才发现的硬伤”。

## 导出合同规则

> 新导出写 `format="qaotu-netlist"`；旧值 `"qsim8-netlist"` 仍被接受一版。

| # | 规则 | 失败信息（摘要） |
|--:|:--|:--|
| 1 | 必须是 dict | `网表不是对象` |
| 2 | `format == "qaotu-netlist"` | `缺 format=qaotu-netlist` |
| 3 | 必须有 `splice`，且与段同文件 | `拼接声明必须与段写在同一份文件` |
| 4 | 必须有非空 `instances` | `缺段与实例` |
| 5 | 必须有非空 `connections` | `缺连接` |
| 6 | 必须有 `bridges` | `缺种子桥` |
| 7 | 必须有非空 `ports` | `缺端口` |
| 8 | `units.length` 为 `um` / `µm` | `单位未标注为 um` |
| 9 | 顶层不得有 `fillet_targets` | `不得把绝对 fillet_targets 当作合同` |
| 10 | 芯片条目里也不得有 `fillet_targets` | `<chip> 含绝对 fillet_targets` |
| 11 | 不得有 `aedt_commands` / `modeling_steps` | `网表含建模步骤列表` |
| 12 | 必须同时看得到支节和总线/feed 段 | `不能只交付已并好的 bus_pf` |
| 13 | `splice` 必须声明倒角特征类 | `缺倒角特征类` |
| 14 | `bridges` 必须是字典，含 `seeds` 或 `runs` | `桥必须以种子+座数结构表达` |
| 15 | 每个端口必须有 `formula` 或 `attach_formula` | `端口 X 缺少公式` |
| 16 | 必须有 `chips` 或 `derived` | `缺芯片与派生参数` |
| 17 | `purcell_filter` / `meander_hanger` 实例必须有 `sheets` | `<name>: … 实例缺 sheets` |
| 18 | `features[].class` 必须在 `splice.fillet.classes` 里 | `class '…' 不在 splice.fillet.classes` |
| 19 | `features[].xy` 两个有限数、`chip` 非空 | `xy 须是两个有限数值` / `缺 chip` |

## 渲染合同规则

| # | 规则 | 失败信息 |
|--:|:--|:--|
| 1 | `format == "qaotu-netlist"` 或至少有 `splice` | `not a Qaotu netlist` |
| 2 | `instances` 非空 | `missing instances` |
| 3 | 有 `splice` | `missing splice declaration` |
| 4 | 有 `ports` | `missing ports` |
| 5 | 有 `bridges` | `missing bridges` |
| 6 | 顶层/芯片不得有绝对 `fillet_targets` | `absolute fillet_targets ...` |
| 7 | 端口必须有公式 | `port needs a formula, not only a baked quad` |
| 8 | `units.length` 为 `um` | `units.length must be um` |
| 9 | 构造段实例必须有 `sheets` | `<name>: … 实例缺 sheets` |
| 10 | `features` 形状：class 已声明、xy 有限、chip 非空 | `features[..] ...` |

> 注意：渲染合同不要求 `connections`、`derived`、支节/总线分离；
> 这些由导出合同保证。别拿渲染合同当导出验收。

## 为什么禁止绝对 `fillet_targets`

旧路径把 66 个倒角目标算成绝对坐标写进 JSON，渲染端按点找顶点。
一旦几何/芯片尺寸变化，点就漂；导出端也没法把“倒角已完成”和
“倒角待做”分开。

新路径要求：

- 网表声明**特征类**（哪一类角、半径、每单位/每支节几个）；
- 渲染端在 unite 之后，从参数重新算坐标；
- 已倒圆的特征（25 µm 转弯、Cbit 颈部、支节 R）列进
  `already_radiused`，不再参与 1.5 µm 后倒角。

## 合同测试

| 测试 | 检查 |
|:--|:--|
| [`test_netlist_contract.py`](../../src/tests/test_netlist_contract.py) | 6 条导出合同语义 |
| [`test_render_plan.py`](../../src/tests/test_render_plan.py) | 计划顺序、构造式几何、排除已倒圆 |
| [`test_export_no_modeling.py`](../../src/tests/test_export_no_modeling.py) | 不预并、不 Shapely 预倒、桥是种子、端口是公式 |
| [`test_u10_replica.py`](../../src/tests/test_u10_replica.py) | 571 桥、74 倒角、间隙、端口、对象数 |

运行方式见 [06-tests.md](06-tests.md)。
`inspect_netlist.py` 也会先跑渲染合同，再打印计划。

## 加字段时的约定

- 新增**几何意图**（段、区间、公式、特征类）→ 加合同规则。
- 新增**渲染结果**（绝对坐标、对象名、AEDT 命令）→ 不加；写到渲染端日志/汇总。
- 新增字段要让旧网表仍可读：合同只检查“必需项”，不禁止扩展字段。
- 改合同必须同步改 `arch_hooks.required_field_problems` 和对应测试，
  否则测试会拿旧规则验新网表。
