# 步骤 2 实现 + 测试 综合复核（Ex，只读，未开 AEDT）— 2026-11-25 00:4x（Asia/Shanghai）

基于版本：
- out/build_hfss.py **bde049f8**（00:35）、lib/netlist.py 6316f126、lib/clearance.py（新增）、assemble.py / export_ir.py（23:54）
- out/u10_netlist.json 813c305d、sample 07055b38、swapped 985bd784
- 测试见 ex-step2-tests.md

## 结论（阻断项在前）
**B1 阻断（复刻验收）：ground_plan 改成整片 die，偏离了用户原设计。没有任何来源支持这一改动。**
- 联机可以作为**冒烟/工程验证**跑（无界面、独立进程，收尾安全，见 §6）。**但不能当"复刻通过"。**
- 按现网表联机，test_render_netlist_live 预计红：参考（旧 u10_nb JSON 地面）里 C 片外框 4 个非目标真角 (±30401.46, −595/313) 会"不见了"。这是 B1 造成的已知红，不是倒角问题。
- 建议先改回 ground_plan 再联机，一次跑出可验收结果。如果 Q 想先验证 CS/倒角/unite，也可以现在跑，但要预先把这 4 角的红标成已知。

其余实现项均无阻断；测试有一个会假绿的高优先级缺口（T1，见 tests memo），正是它放过了 B1。

## 1. 461 → 571（诚实生成 ✓）
- 当前 571 = feed_L 21 + feed_M 135 + feed_R 21 + 4 个 stub 各 56 + 10 个腔 ×(4+3+4+6)=170。
- 逐座与旧 JSON 桥座坐标一致（max 差 ≤1.7e-7 µm），没有挪桥、没有硬编码。
- 用 netlist.before_step2.py 在临时副本中复现了 461：
  - stub1=0、stub3=0：stub 区间方向反了，`_spread_seeds` 得到空区间；
  - feed_M=137：feed_M 段过滤错，多了 2 座。
- Action 在 00:10 前修了这两个 bug，改成固定节距网格，与用户 bridges.seeds 的生成规则一致。Ana 说"461 不可再现"只对现码成立。

## 2. B1 ground_plan（阻断）
| | 旧 JSON（10:40 u10_nb.json / export_ir 旧路径） | 新网表 |
|---|---|---|
| C 地面 | x ±30401.46，y −595..313（几何包围盒 + 缓冲） | x ±30601.46，y −1141..859（`design.chips["C"]["size"]` 整片） |
| Q 地面 | x ±14800（Q 片按几何裁） | x ±30751.46（整片） |
| 面积 | — | C ×2.22，Q ×4.58；Flip_Silicon / airbox 随之变大 |
- spec.py、level5、原始包、VARIABLES.md、ARCHITECTURE.md 都按"几何包围盒 + 缓冲、Q 裁切"定义地面，**找不到任何地方说要整片 die**。
- 这会改变本征频率和参与比（地面/腔体边界变了），不是复刻。
- **修法**：`_chip_ground_plan_um` 改用旧 export_ir 的 extent 计算（包围盒 + 缓冲 + Q 裁切），并加 T1 几何等价离线测试。

## 3. drop_needle_vertices（✓ 只删零宽折返）
- 真实网表（drop_needle_vertices 作用于 110 行 local_rings，阈值 0.1 µm）：u10 删 6 个、sample 删 1 个、swapped 删 6 个顶点，均在局部轮廓行（Cbit/Flip 单元/moat 一类）上、为零宽回折（行未带 name，未逐行定位到具体焊盘）；面积变化合计 1.5e-6 µm²（sample 2.6e-7）。00:4x 在临时副本中实测。
- 对抗用例实测：23° 尖 3→3、4° 宽尖（宽 >0.1 µm）3→3、0.036 µm 短边 6→6、桥座 pad 4→4、构造的 0.01 µm 零宽针 7→6（只删针尖）。不吃真实几何 ✓

## 4. 旧 JSON 路径（✓ 未动）
- `main()` 的 --json 分支：除 import 新增的 helper 外，与 before_render / before_cli 行为一致。
- 旧路径 cfg 不经过 `_own_desktop_cfg`，CONFIG new_desktop=False 不变。
- 收尾仍是 `release_session(close_desktop=--close-desktop)`，见 §6 的 diff。
- 旧路径输出与 10:40 u10_nb.json 对比一致，旧测试（geometry 8 / bridge_groups 4 / regressions 15）全绿。
- 无界面优先级：`--graphical` 覆盖 `--non-graphical` / `QSIM8_NON_GRAPHICAL=1`；默认（面板）仍是带界面，不变。

## 5. A/B 74 = 66 + 8（✓ 与用户决定一致）
- 网表中 A/B 为尖角；pf_metal_AB 作为特征类倒角：`method=aedt_feature_edge`、r=1.5 µm、`after=unite_ground`；pending=[]。
- 新路径导出时没有 Shapely 预倒（旧路径仍预倒，这是旧行为，不变）。
- mock 下 u10 倒角目标 74、sample 17、swapped 62。

## 6. 00:35 无界面独立桌面（bde049f8）（✓ 符合收尾规则）
与 00:30 冻结版的 diff 只有 4 处：
- 新增 `_own_desktop_cfg`、`finish_session`；
- `_main_netlist` 与 render_netlist 自连分支各调用一次 `_own_desktop_cfg`；
- 这两处收尾改走 `finish_session`。

对照用户确认的收尾规则：
- **带界面（默认）**：own_desktop 不置位 → `release_session(close_desktop=False)` → `release_kwargs(False)` = `release_desktop(close_projects=False, close_desktop=False)` ✓
- **--close-desktop**：True, True ✓
- **无界面**：`own_desktop=True` → 先 `save_project()`，再 True, True ✓
- 所有分支都经 `release_kwargs` 带参数调用，**没有裸 `release_desktop()`** ✓

其他问题：
- **工程是否关好**：close_projects=True 关掉该进程内的工程，随后 `close_desktop()` 结束该进程 ✓。save 失败只打印、不中止，随后仍关闭；报告时 Q 要看日志里有没有 `[session] save_project 失败`。
- **save 路径**：工程名默认带时间戳，存到 `project_dir/<project>_<stamp>.aedt`，**不会覆盖用户已有工程** ✓。
  - 例外：`--reuse-project` 时会保存那个被复用的工程（用户显式选择）。
  - 残余风险（低，旧代码就有）：`connect()` 遇 lock 错误会用 `remove_lock=True` 重试。如果复用的工程正开在用户的 GUI 里，无界面进程可能拆掉其锁。建议无界面 + --reuse-project 时禁止 remove_lock 重试，或直接报错。
- **会不会关到用户的交互 AEDT**：不会。PyAEDT 0.26.3 `desktop.py` 中：
  - `new_desktop=True` → `_assign_port` 走 `_find_free_port()`；
  - 指定了 port（仅 `--machine` 时传）且被占用 → 警告并另找空闲端口（`_check_port` L2584）；
  - 所以 Hfss 一定连到自己新起的进程，`close_desktop()` 只结束这个进程。
  - 带界面路径 new_desktop=False，按旧行为可能挂到已开会话，但不关闭 ✓。
- **PyAEDT 0.26.3 参数**：`Hfss(non_graphical=…, new_desktop=…)` 是正式关键字（Desktop.__init__ L682 `new_desktop` 默认 True，以及 non_graphical）✓。`hfss.release_desktop(close_projects, close_desktop)` 在 0.26.3 已弃用但仍可用（design.py L2579）。弃用只是警告，可以以后换 `hfss.desktop_class.release_desktop`。
- **mock 忠实度**：`ex-review-scratch/mock_netlist_cli.py` 与 /tmp/s2/mock_cli.py 完全相同。我在临时副本用 bde049f8 重跑了 4 个模式，全部 rc 0：

| 模式 | 对象数 | 无界面相关 | release |
|---|---|---|---|
| 默认 | 58 | ng=False nd=False saved=False | ('release', False) |
| --bridges | 1771 | 同上 | ('release', False) |
| --non-graphical | 58 | ng=True nd=True saved=True | ('release', True) |
| --non-graphical --bridges --close-desktop | 1771 | 同上 | ('release', True) |

  四种模式都是 Eigenmode、lumped_rlc、Setup1（6.5 GHz / 10 modes / 99 passes / 1% / real freq）。
  - mock 对**编排**是忠实的：分支、cfg 置位、save 顺序、release 参数。
  - mock **不能**证明：AEDT 实际起独立进程、unite 成功、倒角选点、端口边界类型、CS 落位、合并刻蚀在 AEDT 里的命名。这些只能联机验证。
  - mock 也把 `release_session` 换掉了，所以 `release_kwargs` 的真实参数映射没有经过它测；我按源码人工核对了这一项 ✓。
- `port_ohm=None` 表示不覆盖，用网表 50 Ω，与旧路径相同 ✓。

## 7. CLI / dry-run / 联机门控
- `build_hfss.py --netlist … --dry-run`：u10 / sample / swapped 都在临时副本里跑通，rc 0，不连 AEDT、不写产品 out/。
- `--solve` → Eigenmode + Setup1；`--port-termination lumped_rlc` → 50 Ω 集总 RLC。
- 不设 QSIM8_RUN_AEDT 时，test_render_netlist_live 的 2 个联机例为门控 SKIP（4 OK + 2 SKIP），PASS 不代表联机通过。

## 8. Action 列的三项"需联机确认"——静态判断与联机必查
1. **相对 CS / PartCoordinateSystem**：可能可行。
   - 实例层 sheet 走本项目 `add_sheet` 的 oEditor 原始调用，`PartCoordinateSystem=_PART_CS`（= 当前实例 CS，由 `_set_wcs` 同步 SetWCS）。
   - 地面、盒体、桥在 Global 下画；每个实例画完回 Global，结束时把 `_PART_CS` 复位。
   - 风险：PyAEDT 自带的 create_* 一律写 "Global"，所以实例几何不能改走 PyAEDT 的 create_*（目前没有）。
   - **联机必查**：C 片地面读回顶点（已覆盖 C 片落位）；另外抽查 Q 片 2–3 个实例对象的包围盒与网表全局坐标一致（现测试**没查 Q 片**）。
2. **unite 之后 fillet_after_unite 选满 74 点**：可能可行。
   - 选点逻辑经过前两轮复核（反序顶点、0.5 µm 容差、170° 切点过滤、ID 重编号重选）。
   - A/B 在 unite_ground 之后作为地面顶点被选取。
   - **联机必查**：日志无 fillet 失败/跳过；expect_n=74 全部 resolved；两侧切点 ≤0.05 µm；非目标真角仍在（除 B1 的 4 个外框角）；AEDT 消息里没有倒角错误。
3. **ground_plan 整片 die**：**静态即可判定偏离（B1）**，不必等联机。修完后联机要查：C/Q 地面外框 = 旧 JSON 范围，Flip_Silicon/airbox 尺寸与旧路径一致。

## 9. 其他（非阻断）
- **T4（低）**：arch_hooks 的导出 hook 默认 `write=True`，跑测试会改写产品 `out/*_netlist.json`。我 00:24–00:26 在产品树里跑的一轮也因此写过 out/，之后被 Action 00:28 重新导出覆盖；后续各轮都在临时副本里跑，并用文件树快照确认产品树未被改动。建议 hook 传 `write=False`。
- **换组件**：PF n_stubs=2 + u0 Moat +10 µm 是实现自选的，未见用户确认记录。
- 全 SKIP 仍打印 RESULT: PASS（低）。
- 离线回归：步骤 1 25/25；步骤 2 全部 OK（联机 SKIP）；倒角离线 9 OK；旧路径 27 OK；test_gui_component 因缺 level5 失败（环境问题，GUI 不在范围内）。

---

## 附录 A — 00:47 修复复核（Ex，只读，未开 AEDT）— 2026-11-25 01:0x（Asia/Shanghai）

**版本（实测 md5 与 Action 声明逐个一致）**：build_hfss bd3ec9b3、lib/netlist 01c2cf97、export_ir 17ffbee3、u10_netlist 804ced98、sample 0f17cd90、swapped 9356c745。
与 `*.before_b1.py` 的 diff 只有三类：
- netlist.py 新增 `_chip_ground_extents_um` 并由 `_chips` 调用；
- build_hfss.py 在 `connect()` 加 lock 守卫，`_main_netlist` 的 cfg 带上 `reuse_project`；
- export_ir.py 三个导出入口改为 `write=False`。

assemble.py、spec.py 等其余实现文件未动。测试有 6 个文件变动（含新增 geom_equiv.py），见 A.5。
**产品树**：测试前后对全树做 mtime + size + md5 快照，**完全一致**。所有测试在 `ex-review-scratch/step2/b1/pkg` 中运行，副本前后 md5 也一致。

### 结论
- **B1 关闭 ✓。** u10 地面与 10:40 交付 JSON 逐位相等；Base / Flip / airbox 与旧路径逐值相等；sample、swapped 用同一规则。
- **T1 已由 Ana 实质补上**（geom_equiv.py + test_u10_replica 6 个几何等价用例 + 4 个自检），并非"尚未到位"。
- **联机可以作为复刻验收跑**，前提是联机两例（test_render_netlist_live 的不建桥 / 建桥）全绿。新增的联机断言（Q 片 3 个金属 + 3 个盒子的 AEDT 包围盒、save_project 成功）补上了此前"Q 片没人查"的缺口。
- 无新阻断。两项中优先级建议（A.1 静默回退）与一项低优先级建议（A.5 细条无总量上限）不影响 u10/sample/swapped 现网表。

### A.1 B1：`_chip_ground_extents_um`
- **算法与旧 export_ir 一致 ✓**：
  - 各片调用 `qm_tables.chip_extent_um(design, chip, iterate_rows(design), use_die=False)`，即几何包围盒 + BUFFER_UM 200；
  - Q 片改为 x = ±(L_bus/2 − 200)、y = C 地面 y，对应旧 export_ir L388–395 的 `_pitch=200`、`_q_new`。
- **实测值**：

| 设计 | C 地面 | Q 地面 | 独立重算（bbox+200 / L_bus） |
|---|---|---|---|
| u10 | ±30401.4602, −595..313 | ±14800, −595..313 | C 一致；L_bus 30000 → 14800 ✓ |
| sample | ±13401.4602, −595..313 | ±1800, −595..313 | C 一致；L_bus 4000 → 1800 ✓（Q 几何 1379..1731 在内） |
| swapped | ±26401.4602, −595..313 | ±14800, −595..313 | C 一致（n_stubs=2，C 记录 46 条）；L_bus 30000 ✓ |

- u10 与 `out/u10_nb.json` 的比较：C ground、Q ground、Q z_um=14 **三项逐位 `==` 相等**。
- **盒子**：旧 build() L2083–2135 与新 `_render_boxes` L3086–3123 同名同公式。

| 设计 | Base | Flip | airbox |
|---|---|---|---|
| u10（新旧都是） | 60802.9204×908×500 | 29600×908×500 | 60802.9204×908×1014，z −500→514 |
| sample | 26802.92×908×500 | 3600×908×500 | z −500→514 |
| swapped | 52802.92×908×500 | 29600×908×500 | z −500→514 |

- **整片 die 回退会不会静默触发（中，非阻断）：**
  - `_chips` 里的 `ext.get(chip) or _chip_ground_plan_um(...)` 实际上**是死代码**：ext 覆盖 `design.chips` 的每一片，值是非空 4 元列表。
  - 真正的静默回退在里面两处，我用打桩实测过：
    - (a) 某片没有几何记录时，`chip_extent_um` 自己返回整片 die（qm_tables L101–107，旧代码就这样）。C 无记录 → C = ±13601.46 / −1141..859，Q 的 y 也跟着变成整片；**无打印、无 warning**。
    - (b) 设计里没有 `pf` 组件时，`except Exception: pf=None` → Q 不裁，取 bbox+200，**同样静默**。
  - 现有三份网表都不会触发（C 记录 50 / 10 / 46，都有 pf）。
  - 建议：(a)、(b) 都改成 raise（或至少打 `[ground] WARN 回退整片 die` / `未裁 Q`）；删掉 `or _chip_ground_plan_um` 死分支，或让它也 raise。T1 的几何等价测试只对 u10 有基准，sample / swapped 若误入回退不会被测试抓到。

### A.2 T4：测试不再写产品 out/ ✓
- export_ir 三个入口默认 `write=False`；arch_hooks 还会用 `_no_write` 显式传 `write=False`（双保险）。
- `run_as_script` 新增 out 守卫：前后对 `out/*_netlist.json` 做 mtime + md5 快照，有改动就判红。另有 `test_hooks_do_not_write_out_netlists`。
- 实测：全套跑完，产品树和副本都无变化。
- 附带：export_ir 里已没有调用方传 `write=True`（`--netlist` CLI 写的是 `<out>.netlist.json`）。**重新生成交付网表要显式 `write=True`**，建议在 README 或面板里写明，免得交付网表静默过期。

### A.3 connect() lock 守卫 ✓
- 新逻辑：`lock` 错误且 `non_graphical` 且 `reuse_project` → raise 中文提示，不做 remove_lock 重试。其余组合维持原有的一次 remove_lock 重试。
- 实测：`mock_lock.py` 调用的是**真实** `connect()`（只打桩 Hfss），在临时副本里跑：
  - (ng, reuse) = (T, T) refused，重试 0 次；
  - (T, F)、(F, T)、(F, F) connected，重试 1 次。
- 我补测的三项：
  - 大写 "Project is LOCKED" 仍被拦；
  - 非 lock 错误照常抛出、不重试；
  - 旧 --json 的 cfg（`CONFIG` 无 `reuse_project` 键，L3387 也不传）走原有重试。
- PyAEDT 0.26.3 真实报错是 `RuntimeError("Project is locked. Close or remove the lock before proceeding.")`（design.py L1298/L1327，desktop.py L1604），能被 `"lock" in str(exc).lower()` 命中 ✓。
- **旧 --json 路径未动**（按要求）：它即使 `--non-graphical --reuse-project` 也仍会 remove_lock 重试。但旧路径不起独立桌面、默认带界面，这是既有行为。

### A.4 换组件选择
assemble.py 未变：仍是 PF n_stubs=2 + u0 Moat +10 µm（swapped 网表桥 459、倒角 62）。**仍待用户确认。**

### A.5 合同与计数，以及 T1 覆盖
- **没有放松任何合同**：6 个改动的测试文件里，被删的行只有 docstring / 标题、`failed = 0`、`return fn(**kwargs)`（改为 `_no_write`）、`RESULT: PASS`（改为带计数；全 SKIP 时打印 `RESULT: SKIPPED`，此前的低项已修）。断言只增不减。
- **计数**（mock + 网表）：
  - u10 桥 571；倒角 74（66 + A/B 8）；对象 58（不建桥）/ 1771（建桥）；
  - 有界面 release(False)，无界面 release(True)；
  - sample 桥 158、倒角 17；swapped 桥 459、倒角 62。
- **离线全套**（副本，未设 QSIM8_RUN_AEDT）：

| 套件 | 结果 |
|---|---|
| step2_gaps | 16 OK |
| render_netlist_live | 5 OK + 2 SKIP（联机门控） |
| u10_replica | 15 OK |
| sample / swap / shared | 4 / 4 / 1 OK |
| 步骤 1 | 25/25 |
| fillet_targets | 9 OK |
| fillet_live | 1 OK + 6 SKIP |
| arm_variables | SKIPPED 5/5 |
| 旧路径 geometry / bridge_groups / regressions | 8 / 4 / 15 |

- **T1 实际覆盖**（geom_equiv.py，以 `u10_nb_bridges.json` 为基准）：
  - 地面范围（1e-3 µm）；
  - 3 个盒子 (x0, y0, z0, dx, dy, dz)；
  - C/Q 两片 metal、etch 并集对称差：只允许宽 ≤0.1 µm 的细条和 8 处 A/B 腹板（≤0.513 µm²，在 A/B 点 2 µm 内），且 A/B 腹板数必须为 8；
  - 571 座逐座坐标（1e-3 µm）；
  - 3 个 Q 片金属包围盒（0.05 µm）；
  - 联机读回再核对同一组包围盒 + save_project 成功。
  - 自检：u3_res 平移 300 µm → [metal]/[etch] 红；地面 ±99999 → [ground]+[boxes] 红；桥种子挪 0.5 µm → [seats] 红。
- 我补做的变异：u3_res 的 trace_gap −0.08、trace_width −0.08、trace_gap −0.5 µm **都红**。0.08 叠加原有 ~0.06 µm 的 simplify 细条后超过 0.1，被识别为未知差块。
- **T1 仍建议补的（低）：**
  1. 细条类没有总量上限（基线 etch 细条 4607 块、2309 µm²；metal 4866 块、421 µm²）。≤~0.04 µm 的系统性线宽变化理论上可能漏过。建议对 n_thin / thin_area 设"基线 + 少量裕量"的上限。
  2. sample / swapped 没有旧路径基准，只靠计数类断言。建议至少断言其地面 = "bbox+200 / Q 按 L_bus 裁"规则的重算值（防 A.1 的回退）。
  3. 端口位置 / 尺寸没有逐个对旧 JSON。
- 附带（低）：联机读回驱动在**有界面**会话里会自己调一次 `hfss.save_project()`（by="readback"）。它保存的是本次构建新建的带时间戳工程，不碰用户已有工程，可以接受。

### 联机必查（更新）
联机两例全绿即算复刻验收，其中包括：
- 74 个倒角全部 resolved，两侧切点 ≤0.05 µm，非目标真角都在。按新地面，B1 那 4 个外框角此时应该**存在**，不再是已知红。
- Eigenmode + Setup1 + 50 Ω Lumped RLC，无 JJ、无辐射边界。
- 对象数 58 / 1771。
- Q 片 3 个金属 + Base / Flip / airbox 的 AEDT 包围盒等于旧路径期望。
- save_project ok。
- 无界面时日志里有 `[session] 工程已保存`，结束后没有残留的 AEDT 进程。
