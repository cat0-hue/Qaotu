# 14 · 桥布局缓存

> 状态：已实现，分支 `bridge-cache`，提交 `b92f7d1`；未合并 main。
> 缓存不改布桥规则，也不改几何。
> 当前布桥见 [12-bridge-strategy.md](12-bridge-strategy.md)。
> 区间计划见 [13-bridge-range-plan.md](13-bridge-range-plan.md)。

## 1. 目标

同一组布桥输入重复导出时，直接复用上一次的 `bridges` 块。默认导出字节不变，
`--no-cache` 可以关闭。缓存只省计算，不改变座位、尺寸和禁区。

## 2. 缓存什么

缓存 [`_resolve_bridges`](../../src/exporters/netlist.py#L1037) 的返回值：

```text
mode / layout_mode / pitch_um / sizes / seeds / keepouts
```

不是整份网表，也不是 AEDT 构建结果或仿真结果。构建端仍然只读网表。

## 3. key

key 是全部布桥输入的规范 JSON 的 sha256：

| 输入 | 说明 |
|:--|:--|
| `spans` | 总线、支节、谐振器；谐振器包含完整 `ring` 点 |
| `keepouts` | 耦合禁区矩形 |
| `size_slots` | 每类宿主的 `(w, g)` |
| `bridge_mode` | `exact` / `template` |
| `first_unit` | `template` 模式的模板单元 |
| 布桥常量 | `BR.PITCH`、`SIZES`、`AB_H`、`FIXED_PITCH`、`MIN_END`、`GAP_MIN`、`GAP_MAX`、`MIN_SG`、`MIN_EDGE` |
| spec 常量 | `BRIDGE_KEEPOUT_MARGIN_UM`、`BRIDGE_END_CLEAR_RES_UM` |
| `BRIDGE_CACHE_SCHEMA` | 改算法但没改常量时手动加一 |

浮点按 6 位小数取整，JSON 使用 `sort_keys=True`。只按长度做 key 不安全，同长度
不同腔长、支节或 PF 会得到错布局。

## 4. 存储

```text
src/out/.cache/bridges/<sha256>.json
```

Qaotu 自己的 `.gitignore` 忽略 `src/out/.cache/`。写文件用临时文件加
`os.replace`，避免半截 JSON。缓存目录不可写时只打印一次警告，导出继续。
缓存文件带 `schema`；命中返回前剥掉，导出的 `bridges` 块不带这个字段。

## 5. 行为

```text
[bridges] cache hit 7f3a…  seats=571 seeds=57
[bridges] cache miss 91c2… -> stored
```

- 命中直接返回缓存的 `bridges` 块，不再跑 `spread` / `resonator_bridges`。
  返回前剥掉缓存文件里的 `schema`，导出块与冷算逐字段一致。
- 缺失、JSON 损坏、schema 不匹配都当作 miss，不抛错。
- 写失败不阻断导出。
- `--no-cache` 绕过读写。

渲染端没有缓存逻辑。`build_hfss.py` 仍然只读网表里的 `bridges` 块。

## 6. 失效

key 包含全部输入和常量，改变耦合长度、腔长、支节、禁区余量、节距都会换 key。
只改 `bridges.py` 或 `_resolve_bridges` 的算法时，手动把 `BRIDGE_CACHE_SCHEMA`
加一。测试覆盖输入变化和 schema 不匹配。

## 7. 验证

| 用例 | 判据 |
|:--|:--|
| 冷/热导出 | 同一设计两次导出的网表 sha256 相同 |
| `--no-cache` | 与热缓存结果相同 |
| key 变化 | 改耦合长度、臂长、禁区余量、节距，key 必须变 |
| 损坏缓存 | 写坏 JSON 后导出成功，结果为新算的 |
| 命中不重算 | 第二次导出前让 `resonator_bridges` 抛错，缓存命中仍成功 |
| 交付哈希 | `test_delivery_hashes` 通过，默认交付不变 |
| 测试注册 | 新测试进 `run_all.py` 的 QUICK，`test_suite_registry` 通过 |

## 8. 和区间计划的关系

缓存和 [13](13-bridge-range-plan.md) 正交。缓存对现行规则和区间规则都有效。
缓存不能把 200 µm 的布局复用到 240 µm；不同长度是不同 key。扫参要固定桥座，
仍然需要 13 的区间计划。

代码上两边都会改 `_resolve_bridges`。缓存已提交在 `b92f7d1`，区间计划在独立
分支上 rebase 到它之后，避免同一个函数的两个钩子互相覆盖。文档可以先并行。

## 9. 不覆盖

- AEDT 构建结果或求解结果缓存。
- 面板按状态预览的摘要缓存。
- 跨机器的缓存同步。

## 10. 复现

实现后的命令：

```bat
set PYTHONPATH=projects;.
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --out out\u10_netlist.json
.venv\Scripts\python.exe -m Qaotu.src.cli.run export --units 10 --no-cache --out out\u10_nc.json
```

两次导出的网表 sha256 应相同。日志里能看到 `cache hit` / `cache miss`。
