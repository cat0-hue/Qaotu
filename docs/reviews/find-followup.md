# qsim8 补查（Ex 报告第 7 节）

**Audience:** Q（转述给 Res / Ex）。只查事实，**未改用户代码**。  
对照材料：`/workspace/qsim8-review/`（含 `ex-review.md`、level5、projects/qsim8）、既有 AEDT 解析 `/workspace/aedt-parse/`（工程 A = `Pi_all`，工程 B 为导入 layout，清单见 `inventory.md`）、PyAEDT 官方文档（2026-11-24 查阅）。审查包、Q 附件和 `/workspace` 里都 **没有** `purcell_hfss.py` / `Pi_all.aedt` 原文件名副本；Pi_all 用的是已解析的工作副本 `project_A.aedt`。

---

## 1. 支节金属宽度：权威值无法从参考源码直接给出；交付几何是 20 µm，文档写的是 10 µm

**结论：** 参考实现 `purcell_hfss.py` 在本机/共享材料中找不到，不能对 `_stub_polygon` 做源码级核对。现行代码和导出几何的支节金属宽度是 **`w_stub` = 20 µm**。组件文档和 `ARCHITECTURE.md` 写的是参考实现用总线半宽 **`w/2` = 10 µm**，且声称「本组件照此实现」——与代码不符。Pi_all（工程 A）没有这套 PF 支节，不能当权威值。工程 B 虽有 `bus_pf1` / `bus_pf2`，但是无尺寸的 NativeBody，文本清单里读不出宽度。

**依据：**

- `level5/purcell_filter.py` 文件头（约 34–40 行）写：参考实现 `_stub_polygon` 金属侧传 **`w/2`**，gap 侧传 `w_stub/2 + gap_stub`，「`w_stub` 只影响 gap 外轮廓……本组件照此实现」。`ARCHITECTURE.md` 第 52 行是同一句话。
- `make()` 实际是 `hw_s = float(p.w_stub) / 2.0`，金属和 gap 都传 `hw_s` / `hw_s + gs`（约 197、210、221 行）。`spec.PF_OPTS` 为 `w="10um"`, `w_stub="20um"`。Ex 已核实导出 `bus_pf` 的 y 范围 ±110 µm（`d + w_stub/2` = 100+10），与代码一致。
- `/workspace`、qsim8 压缩包、level5 包和可访问附件中均无 `purcell_hfss.py`（也没有 `hfss_purcell_bridge_param.py`，尽管 `lib/bridges.py` 提到它）。
- 工程 A `Pi_all` 的设计变量没有 `w_stub` / PF 支节；谐振器宽度是 `W_res=12um`，几何族是 `res1`–`res4`，与 qsim8 这根 L 形 PF 支节不是同一套零件。
- 工程 B 有 `bus_pf1`（28 顶点单面）、`bus_pf2`（20 顶点单面），操作只有 `NativeBody`，指向临时 `*.sm3` / 嵌入的 `0000039.sab`、`0000098.sab`，没有宽度参数。不打开 AEDT 或解析 sab，无法量出 10 还是 20。

**给用户的建议：** 交付几何的权威值是 **20 µm**。文档里的 10 µm 是作者对缺失参考的书面回忆，尚未被源码或可量模型证实。请用户确认工艺意图：若应对齐文档所述参考，金属应改回 `w/2` 并改测试/文档；若 20 µm 是有意加宽，只需改文档和组件说明。在参考文件或工程 B 的 `bus_pf` 被打开测量之前，不要把 10 µm 当成已核实的历史值。

---

## 2. 衬底厚度：既有 HFSS 模型是 500 µm；280 µm 来自 Metal 默认（对应 M1）

**结论：** 手头能核对的既有 HFSS 模型（`Pi_all` 和工程 B）衬底厚度都是字面量 **500 µm**（base 与 flip 各 500）。**280 µm 不是从这些模型来的**，而是 `DesignFlipChip` 的默认 `size_z`（`C_chip` 为 `"-280um"`），被导出写进 JSON，又被 `lib/design_resonator.py` 的 `H_UM = 280.0` 用于 λ/4 估算。没有晶圆图纸，不能把「物理晶圆」说死；若目标是对齐既有 HFSS / 当前 `build_hfss.py` 默认，应统一为 **500 µm**，并同步芯片 `size_z`、JSON `dz_um` 和 `H_UM` 后重算腔长。

**依据：**

- `inventory.md`：`Pi_all` 的 `Flip_silicon` 尺寸 `ZSize=500um`，`Base_silicon` 为 `-500um`（原点 z 在 `-14um`，与间隙 `h` 同数值但是字面量）。工程 B 的 `si_flip` / `si_base` 同样是字面量 500 µm；`air` 盒高 **1014 µm** = 500 + 14 + 500，从 base 底到 flip 顶。
- `build_hfss.py` 约 1681–1721 行：注释就写「flip 上方（Si, 500 µm）」；`--substrate` 用 `cfg["substrate_t"]` / `flip_substrate_t`，默认 500，**不读** JSON 的 `chips.*.substrate.dz_um`。
- JSON / `fit_chips` 只改了平面范围，`size_z` 沿用 Metal 默认 ±280 µm（见已交的 `find-qm-notes.md` §2.12、§5）。`H_UM = 280.0` 只用于把腔长反算成参考频率，不参与画几何，但会让「公式频率」和 500 µm 的 HFSS 模型系统偏差。

**建议：** 与 Ex 的 M1 一致——先按 500 对齐历史仿真和建模脚本；若用户拿出 280 µm 晶圆规格，再改 `build_hfss.py` 去读 JSON，并说明旧 AEDT 模型用的是 500。请用户用晶圆规格做最终确认。

---

## 3. Eigenmode 空气盒：无辐射边界 = PEC 封闭腔；这与他们既有 HFSS 模型一致，像是有意的

**结论：** Ex 的物理判断是对的：HFSS 对未赋边界的外表面默认 Perfect E，真空盒只建体、不加辐射，就是封闭金属腔。正式路径注释写明「按要求……不加边界条件」，因此这不是疏忽漏写，而是选定做法。既有 `Pi_all`（已求解的 Eigenmode）和工程 B 的提取结果里 **都没有 Radiation / PML**，空气区域同样从 base 底齐到 flip 顶。所以这很像他们想要的本征模边界：盒内求腔模 + 端口加载，而不是开放辐射。

**依据：**

- `build_hfss.py` 约 1715–1732 行：空气盒 XY 用 C_chip 地平面，Z 从 `-t_base` 到 `z_flip + t_flip`，「顶面与 Flip_Silicon 齐平，不加边界」。同文件里 `assign_radiation_boundary_to_objects("airbox")` 的分支在 `main()` 被写死 `with_airbox=False`，是死代码。
- 工程 A `Pi_all` 边界只有 `LumpRLC1`–`4` 和 `PerfE1`/`PerfE2`，提取中 Radiation/PML/Absorb 计数为 0。`Setup1` 为 `HfssEigen`，`NumModes=4`，且已求解。真空体是 `SweepFaceAlongNormalFrom`，不是带辐射的 Open Region。
- 工程 B 边界只有 Perfect E 和两个 50 Ω Lumped Port；`air` 盒同样是 1014 µm 高、与两块硅外表面齐平，无辐射。

**风险（即使是有意的也要知道）：**

- 盒模可能进本征谱，需要靠场图/参与比把芯片模和腔模分开。
- 得不到辐射 Q；加载 Q 只来自他们赋的 50 Ω lumped RLC 端口（这与官方 Metal Eigenmode 端口做法一致，见 `find-qm-notes.md` §6）。
- 空气盒与两块硅同外廓，脚本未见把硅从空气盒中 subtract；工程 B 也是同一外廓。宜在 AEDT 里确认有没有体积冲突。
- 硅外没有额外空气垫（脚本里另有 `AIR_PAD_UM = 1500` 和带辐射的死分支）。若以后要封装辐射或开放空间，应加 Radiation/PML，并在硅外留垫层。

**建议：** 若本轮只要腔频和端口 Qc，保持「只建体、PEC 外壁」与历史模型一致即可。不要在未确认的情况下打开死分支的辐射边界，否则和旧结果不可比。若用户其实想要开放空间，再改，并重对基准。

---

## 4. 集总 JJ：对齐 Pi_all 本征模才需要；只扫腔频/Qc 不必。请用户确认本轮目标

**结论：** 不能从代码单独断定「必须加」或「一定不加」。既有 **Pi_all Eigenmode 流程是加了集总电感的**：四个并联 LumpRLC，电感 12.5 / 12.7 / 12.9 / 13.1 nH，模式数 4（与当时 4 个比特一致）。qsim8 的 Flip 层只保留了 `W_JJ=4um` 几何引线（与 Pi_all 变量同名同值），建模路径没有 `junction` 表，也没有 JJ 处的 lumped L。若本轮只扫 hanger/PF 的腔频和 Qc，可以不加；若要跨导 g、比特频率，或要对齐 Pi_all 那种带比特的本征模，就需要在 JJ 处加电感。

**依据：**

- `inventory.md`：`Pi_all` 的 `LumpRLC1`–`LumpRLC4`，「Lumped RLC，Parallel，只用电感」。
- qsim8：`build_hfss.py` 默认 `NumModes = eigen_modes or _n_units`，即默认等于单元/比特数；这既等于比特数，也等于腔数，不能用来推断求解目标。50 Ω 端口 RLC 是为加载 Qc 准备的，不是 JJ。
- 此前笔记已指出：官方 `QHFSSRenderer` 会把 `junction` + `hfss_inductance` 收成本征模里的 lumped L；qsim8 这条路径不会自动做这件事。

**建议：** 请用户明确本轮扫的是「腔频 + Qc」还是「比特模 / g」。拿不准时不要默认加上电感（会把腔模谱和比特模混在一起），但要在结论里写明：这与已求解的 Pi_all Eigenmode 流程不同。若要加，电感值应来自他们的 Lj 设计（Pi_all 用的是约 12.5–13.1 nH 这一档），不要留空或用几何引线代替。

---

## 5. PyAEDT 会话释放（AEDT 2024.2 + gRPC）

**结论：** 2024 R2 官方推荐接口就是 gRPC（COM 已弃用）。交互式「建完留给用户看」可以不关桌面，但脚本结束（包括异常）仍应在 `finally` 里 **显式** `release_desktop`，把 gRPC 客户端从会话上卸掉。裸调用 `release_desktop()` 的默认是关掉工程并关掉桌面，会把用户正要看的 GUI 一起关了，也把许可还掉。应按模式选参数。

**官方依据（PyAEDT Desktop sessions / `release_desktop`，2026-11-24）：**

- [Desktop sessions](https://aedt.docs.pyansys.com/version/stable/User_guide/desktop_sessions.html)
- [`Desktop.release_desktop`](https://aedt.docs.pyansys.com/version/stable/API/_autosummary/ansys.aedt.core.desktop.Desktop.release_desktop.html)
- [Versions and interfaces](https://aedt.docs.pyansys.com/version/stable/Getting_started/versioning.html)：2024 R2 推荐 gRPC。

User Guide 的显式收尾示例：

```python
d.release_desktop(close_projects=False, close_desktop=False)
```

这会释放 Python/gRPC 连接，但留下工程和 GUI。API 页仍把第二个参数写成正在弃用的别名 `close_on_exit`（默认 `True`）；源码提示改用 `close_desktop` / `close_desktop()`。两种名字都要意识到，**不要**写无参数的 `release_desktop()`，除非确实要关桌面、还许可。

自动行为（未显式设 `close_on_exit` 时）：

- `with Desktop(...)`：离开上下文时默认关掉 AEDT。
- 脚本启动了**新**桌面（`new_desktop=True`）：解释器退出时默认关桌面。
- 接到**已有**桌面（`new_desktop=False`）：解释器退出时默认不关。

qsim8 的 `connect()`：`aedt_version="2024.2"`，`non_graphical=False`，`new_desktop=False`，连上后 `main()` 直接 `return 0`，没有 `try/finally`，也没有 `release_desktop`。正常交互接已有 GUI、建完留给用户看，与「接到已有会话则不关」的默认一致，这一意图说得通。缺口是：

- 异常路径同样不释放 gRPC，可能留下锁或僵死客户端。
- 一旦实际拉起了新桌面（端口/版本冲突时 PyAEDT 会把 `new_desktop` 改成 True，见 User Guide 的 session precedence），进程退出前若没释放，会继续占许可。
- `--non_graphical` 或批处理若仍不释放，许可更容易被占住。
- `remove_lock=True` 重开仍有抢别人会话的风险（Ex N8）。

**推荐收尾：**

| 场景 | 收尾 |
| --- | --- |
| 交互、留下 GUI 给用户看（当前默认） | `try/finally` 里 `hfss.release_desktop(close_projects=False, close_desktop=False)`（或等价的 `close_on_exit=False`）。先 `save_project()`。不关桌面，许可仍由 GUI 占用，这是预期。 |
| 批处理 / 无界面 / 新桌面、要还许可 | `hfss.release_desktop(close_projects=True, close_desktop=True)`，或 `with Desktop(new_desktop=True, non_graphical=True) as d:`（离开时默认关）。 |
| 不要做的 | 无参数 `release_desktop()`（默认全关）；异常时什么都不做；用 `remove_lock=True` 当常规手段。 |

此前 Pi_all 骨架 `pi_all/session.py` 的 `_release_hfss` 用的是 `release_desktop(close_projects=True, close_desktop=True)`，那是脚本化重建、跑完即走的路径，和 qsim8「留给用户看」不是同一场景，不要照抄到交互建模上。

---

## 转述要点（给用户的短版）

1. **支节宽：** 参考 `purcell_hfss.py` 找不到。现在画出来的是 20 µm（`w_stub`）；文档说参考是 10 µm（`w/2`），但无法核实。请确认工艺；Pi_all 本身没有这根支节，工程 B 的 `bus_pf` 要打开 AEDT 才能量。
2. **衬底：** 既有 HFSS（Pi_all、工程 B）是 500 µm；280 µm 是 Metal 默认漏进 JSON/公式的。没有晶圆图纸。要对齐旧仿真，应统一成 500 并改 `H_UM`。
3. **空气盒：** 不加辐射就是 PEC 封闭腔；这与已求解的 Pi_all / 工程 B 一致，注释也写了「按要求不加边界」，像是有意的。代价是盒模和没有辐射 Q。
4. **JJ：** Pi_all 的 Eigenmode 加了约 12.5–13.1 nH 的集总 L；qsim8 没有。只扫腔频/Qc 可以不加；要比特频率或 g 就要加。请确认本轮目标。
5. **会话：** 留下 GUI 可以，但要在 `finally` 里 `release_desktop(close_projects=False, close_desktop=False)` 卸掉 gRPC；批处理再改成全关以还许可。不要调用无参数的 `release_desktop()`。
