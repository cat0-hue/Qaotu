# 06 · 测试与验收

测试分两类：**离线门禁**（设计机，不连 AEDT）和**联机验收**
（`QAOTU_RUN_AEDT=1` 才启动 AEDT）。所有测试都能当脚本直接跑，
输出 `OK / FAIL / SKIP` 与 `RESULT:`。

按改动类型选组（不一股脑跑全量）见
[19-gate-groups.md](19-gate-groups.md)：`run_all.py --changed` / `--group`。

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu
set PYTHONPATH=..;../..
set PYTHONIOENCODING=utf-8
..\..\.venv\Scripts\python.exe src\tests\<test>.py
```

## 离线门禁

### 步骤 1 的 25 个用例

`arch_hooks.STEP1_TEST_CASES` 列了本步必跑集合，分布在 5 个文件：

| 文件 | 用例数 | 验收什么 |
|:--|--:|:--|
| [`test_netlist_contract.py`](../../src/tests/test_netlist_contract.py) | 6 | 单文件、必填字段、拒绝绝对倒角契约、拒绝预并实体、无 AEDT 命令、不依赖臂变量 |
| [`test_export_no_modeling.py`](../../src/tests/test_export_no_modeling.py) | 4 | 不 `unary_union`、不 Shapely 预倒 A/B、桥是种子+座数、端口是公式 |
| [`test_render_plan.py`](../../src/tests/test_render_plan.py) | 4 | 计划不读绝对坐标、顺序 subtract→unite→fillet、构造式几何、排除已倒圆 |
| [`test_source_butt_join.py`](../../src/tests/test_source_butt_join.py) | 2 | PF 支节与总线对头拼接（共边不重叠）、摆放仍在源层 |
| [`test_patches_replaced.py`](../../src/tests/test_patches_replaced.py) | 9 | 四项旧补丁确实被新机制替换（含卫生阈值在 spec、23° 短边保留） |

本快照实测（2026-11-25）：

| 文件 | 结果 |
|:--|:--|
| `test_netlist_contract` | PASS 6 |
| `test_export_no_modeling` | PASS 4 |
| `test_render_plan` | PASS 4 |
| `test_patches_replaced` | PASS 9 |
| `test_source_butt_join` | PASS 2 |

### 步骤 2 / 3

| 文件 | 内容 |
|:--|:--|
| [`test_u10_replica.py`](../../src/tests/test_u10_replica.py) | 571 桥逐段、74 倒角、A/B 尖角、间隙、端口、对象数、与旧 JSON 几何等价、建模机无 QM 包 |
| [`test_sample_one_cavity.py`](../../src/tests/test_sample_one_cavity.py) | 单腔全流程、同一合同、共边 unite、倒角种子、卫生、切点精度 |
| [`test_step2_gaps.py`](../../src/tests/test_step2_gaps.py) | 步骤 2 缺口预览 + 断言自检（故意把实现改坏，证明断言会红） |
| [`test_swap_components.py`](../../src/tests/test_swap_components.py) | 换 PF 2 支节 / 大 Moat 后合同仍成立 |
| [`test_bridge_groups.py`](../../src/tests/test_bridge_groups.py) | 布桥区间分组、`feed_M` 切分、模板复制 |
| [`test_geometry.py`](../../src/tests/test_geometry.py) / [`test_regressions.py`](../../src/tests/test_regressions.py) | 器件几何与既有回归；改装配/器件后必跑 |

本快照实测（2026-11-27）：`test_step2_gaps` PASS 27、`test_u10_replica` PASS 21、
`test_sample_one_cavity` PASS 8、`test_swap_components` PASS 8。

### 桥布局缓存

`test_bridge_cache.py` 注册在 `run_all.py` 的 QUICK。4 个用例，测试用临时缓存
目录，不写 `src/out/.cache`。

| 用例 | 断言 |
|:--|:--|
| key 稳定 | 同一 spans、keepouts、size_slots、mode、first_unit，key 相同 |
| key 敏感 | 改耦合长度、臂长、`BRIDGE_KEEPOUT_MARGIN_UM`、`PITCH`，key 必变 |
| 往返 | `store` 后 `load` 的 `bridges` 块与原值一致 |
| 损坏 / 旧 schema | `load` 返回 `None`，不抛错 |
| 冷 / 热导出 | 同一设计两次导出的网表 sha256 相同 |
| `--no-cache` | 与热缓存结果相同 |
| 命中不重算 | 第二次导出前让 `resonator_bridges` 抛错，缓存命中仍成功 |

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu
set PYTHONPATH=..;../..
set PYTHONIOENCODING=utf-8
..\..\.venv\Scripts\python.exe src\tests\test_bridge_cache.py
```

预期 `RESULT: OK`；导出日志出现 `[bridges] cache hit` 或 `cache miss`。
本机实测（2026-12-02）：4/4 PASS，13.6 s；quick 20/20，81.2 s。缓存规则见
[14-bridge-cache.md](14-bridge-cache.md)。

### 区间桥计划

`test_bridge_range_plan.py` 注册在 SLOW。8 个用例，覆盖总线贴边、T 结切割、
臂端丢座、指纹稳定、190/200/240 平移轴一致性、固定总长 v2 复用锚点 bundle、
默认导出不变、`check_plan` 正反例。

```bat
cd /d D:\quibte_aotu\qiskit-metal-main\projects\Qaotu
set PYTHONPATH=..;../..
set PYTHONIOENCODING=utf-8
..\..\.venv\Scripts\python.exe src\tests\test_bridge_range_plan.py
```

本机实测（2026-12-02）：8/8 PASS，约 90 s。固定腔长 stage1 的锚点复用已由
v2 覆盖，见 [13-bridge-range-plan.md](13-bridge-range-plan.md)。

缺 hook 时用 `HookSkip` / `HookMissing`：**skip，不 fail**。这样步骤 1
期间就不必为了“先绿”去改布桥或提前实现步骤 2。

### 本快照实测（`test_u10_replica`）

| 条件 | 结果 |
|:--|:--|
| 直接跑（fixture 已 LF，`.gitattributes` 钉住） | **21/21** |

21 条通过包含：571 桥逐段、74 特征类、A/B 尖角、already_radiused 按特征、
最小间隙、端口/对象数、Cbit 轮廓与 QM 原始一致、切点方向不变性、
无 QM 交付包可渲染，以及冻结基准守卫本身。fixture 行尾问题见
[08-commands.md](08-commands.md) 的“本快照特有的一个红（已修复）”。

## 联机验收

| 文件 | 何时跑 | 验什么 |
|:--|:--|:--|
| [`test_render_netlist_live.py`](../../src/tests/test_render_netlist_live.py) | `QAOTU_RUN_AEDT=1` | `--netlist` 入口、82/82 倒角、切点 ≤0.05 µm、170 个非目标角保留、58/1771 对象、Eigenmode + 50 Ω RLC、无辐射边界、无 JJ |
| [`aedt_fillet_readback.py`](../../src/tests/aedt_fillet_readback.py) | 由 live 调用 | 从 AEDT 读回实际顶点与倒角结果 |

环境变量：

```bat
set QAOTU_RUN_AEDT=1
set QAOTU_NETLIST_JSON=D:\hch\qsim8\u10_netlist.json
set QAOTU_AEDT_VERSION=2023.1
set QAOTU_AEDT_PROJECT_DIR=D:\hch\qsim8
set QAOTU_NON_GRAPHICAL=1
set QAOTU_PYTHON=<建模机 Python>
```

不设 `QAOTU_RUN_AEDT=1` 时，联机用例 SKIP，但**离线断言仍跑**
（例如“命令里必须出现 `--netlist` 和正式旗标”）。

### 联机预期数字（2026-11-24 记录）

| 项 | 值 |
|:--|--:|
| 倒角目标 | 82 = 66 + 8 A/B + 8 支节尖端 |
| 切点偏差 | ≤ 0.0156 µm（门限 0.05） |
| 非目标真角 | 178 个原样保留 |
| 无桥对象 | 58 |
| 有桥对象 | 1771（含 571 座桥） |
| 端口 | 2 × 50 Ω RLC |
| 求解 | Setup1 建好，未 analyze |

## 加测试的规矩

1. 新能力先在 `arch_hooks.py` 加 hook 语义，再写 `test_*.py` 用例；
   不要在测试里 import 具体实现的私有函数。
2. 缺 hook → `HookSkip`，不 FAIL。
3. 数字型断言（571、74、58、1771）必须附“怎么算出来的”注释；
   改几何/桥型后同步改测试和文档。
4. 想证明断言有效，用 `test_step2_gaps.py` 的做法：复制网表，故意改坏，
   断言必须红；再改回，断言必须绿。
5. 测试默认 `write=False`，不得改写 `out/` 产品文件。
