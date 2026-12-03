# 19 门禁分组：改什么，跑哪组

门禁按**改动类型**分组，不再把结构、合同、渲染、桥、倒角全塞进一个套件。
`run_all.py` 是唯一清单；本文只解释分组和选择规则。

## 原则

1. 一个套件可以属于多个组，因为一次改动可能同时碰到合同和表示层。
2. 每个套件至少属于一个组，`test_suite_registry.py` 会检查；新增套件忘了归组会红。
3. `--changed` 只按当前工作树改动选组；未匹配的代码路径回退全量；只改
   `docs/` 直接跳过。改 `src/tests/test_*.py` 时自动跑该套件所属组加
   `registry`。
4. 组内只锁这个组的承诺。例如表示结构门禁不锁坐标，调参不会误报。

## 组清单

| 组 | 套件 | 锁什么 |
|:--|:--|:--|
| `contract` | `test_netlist_contract`、`test_contract_registry`、`test_declaration_contract`、`test_export_no_modeling`、`test_hygiene_parity` | 网表合同、声明、导出端不建模、卫生一致 |
| `representation` | `test_structure_representation`、`test_source_butt_join` | 实例怎么表示（segments/sheets/local_contours）、拼接 |
| `replica` | `test_replica_groups`、`test_u10_replica` | 复制组与 u10 整体复刻（571 桥、倒角、几何等价） |
| `merged` | `test_merged_etch` | 合并负片、圆拟合、`CreateCircle` 回退 |
| `native` | `test_native_sweep`、`test_native_live_build` | 原生配方结构、文法、变量、实时构建 |
| `etch` | `test_cbit_pad_recipe` | Cbit 蚀刻图元配方（圆 + 两个圆角矩形） |
| `frame` | `test_frame_transform`、`test_mirror_delivery` | 镜像/坐标变换、端口/特征/桥同步 |
| `flip` | `test_flip_sector_recipe` | Flip Q 层金属图元面、后倒角、镜像与 replica |
| `splice` | `test_render_plan`、`test_render_batching`、`test_contribution`、`test_feature_recompute` | 拼接、倒角特征类、构造顺序、特征点重算 |
| `bridge` | `test_bridge_range_plan`、`test_bridge_cache` | 桥座数/指纹/禁区/缓存 |
| `geometry` | `test_regressions`、`test_pf_only`、`test_sample_one_cavity`、`test_step2_gaps` | 装配几何与回归数字 |
| `swap` | `test_swap_components`、`test_swap_qubit` | 换组件类后仍共用导出/渲染 |
| `delivery` | `test_delivery_hashes` | 三份默认交付逐字节哈希 |
| `source` | `test_source_guards`、`test_build_guards`、`test_patches_replaced` | AEDT 边界、导出端不按名字枚举、旧路径不回潮 |
| `gui` | `test_gui_panel`、`test_bare_out` | 面板与裸 `out/` 自检 |
| `registry` | `test_changelog_sync`、`test_suite_registry` | 变更说明与套件注册 |

## 改动 → 组

| 改动 | 组 |
|:--|:--|
| `src/qlibrary/` | `representation`、`replica`、`geometry`、`delivery` |
| `src/qlibrary/cbit.py` | `etch`、`representation`、`replica`、`geometry`、`delivery` |
| `src/qlibrary/qubit_moat.py` | `merged`、`representation`、`replica`、`geometry`、`delivery` |
| `src/designs/` | `geometry`、`representation`、`replica`、`flip`、`delivery` |
| `src/exporters/netlist.py` | `contract`、`representation`、`replica`、`splice`、`bridge`、`flip`、`delivery` |
| `src/exporters/export_ir.py` | `contract`、`representation`、`replica`、`frame`、`flip`、`delivery` |
| `src/exporters/contribution.py` | `splice`、`flip`、`delivery` |
| `src/toolbox_metal/native_sweep.py` | `native` |
| `src/toolbox_metal/frame_transform.py` | `frame`、`flip` |
| `src/toolbox_metal/cbit_pad_recipe.py` | `etch` |
| `src/toolbox_metal/flip_sector_recipe.py` | `flip`、`representation`、`delivery` |
| `src/toolbox_metal/bridges.py` / `bridge_*.py` | `bridge`、`delivery` |
| `src/toolbox_metal/cpw.py` | `splice`、`geometry` |
| `src/out/build_hfss.py` | `native`、`merged`、`splice`、`bridge`、`source`、`flip`、`delivery` |
| `src/spec.py` | `delivery`、`representation`、`replica`、`bridge`、`geometry` |
| `src/VARIABLES.md` | `delivery` |
| `docs/`、`CHANGES.md`、`README.md`、`src/CLAUDE.md`、`src/ARCHITECTURE.md`、`.claude/` | 不跑代码门禁 |

## 表示结构门禁

`test_structure_representation.py` 只锁结构，不锁数值：

- `segments`：id/kind/role 顺序、`already_radiused` 标记；
- `sheets`：name/member/subtract、逐段类型顺序；
- `local_contours`：row/subtract、环数、每个环的外环/内环顶点数；
- 实例的 `kind`、`chip`、`etch_group`、表示种类。

负向自证：一条线拆成两条、弧换成线、`sheets` 重排、`local_contours`
换成 `sheets`，指纹都必须变化。正向自证：只平移坐标或改宽度，指纹不变。

交付网表的 golden 在测试文件顶部的 `GOLDENS`。改的是有意的图元拆分或
表示切换才更新 golden；只调参数不应更新。

## 命令

```bat
rem 按当前工作树改动自动选组
..\..\.venv\Scripts\python.exe src\tests\run_all.py --changed

rem 手动选组
..\..\.venv\Scripts\python.exe src\tests\run_all.py --group native merged
..\..\.venv\Scripts\python.exe src\tests\run_all.py --group representation etch

rem 看组清单
..\..\.venv\Scripts\python.exe src\tests\run_all.py --list-groups
```

## 不覆盖

- 值域（长度、宽度、耦合）由各组自己的数值断言和交付哈希管；
- 实时 AEDT 行为仍要内网联机；离线组只证明网表/计划/构造参数；
- `--changed` 先看工作树，空了再比 `main...HEAD`；在 `main` 上直接提交的改动
  仍要按组手动选。
