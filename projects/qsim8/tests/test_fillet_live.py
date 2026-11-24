# -*- coding: utf-8 -*-
"""地面倒角 + 对象数：联机验收（仅 QSIM8_RUN_AEDT=1 时运行，否则 SKIP）。

用正式命令（--fresh --arc --fillet-after-unite --fillet-um 1.5 --keep-etch --substrate
--airbox --ports --port-termination lumped_rlc --solve [--bridges]；与面板默认 DEFAULT_BUILD
一致，离线用例会核对），经 ``aedt_fillet_readback.py`` 原样跑
``build_hfss.main``，在释放 AEDT 前读回，断言：

  * 进程退出码 0；
  * 日志里没有任何倒角"跳过 / 未倒 / FAILED / 异常"，AEDT 消息里没有
    PK_ERROR_cant_blend_vertex / fillet 失败；
  * 读回 ground_C_chip 顶点：每个非 A/B 目标处原来的尖角顶点已消失
    （距真角 < 0.3·切长 内没有顶点），且两条邻边上沿边各走切长处**各有一个**切点；
  * 其余（非目标）真角全部原样还在（≤ 0.1 µm 内有顶点）——没有误倒；
  * 不建桥：58 个对象 = 3 实体 + 55 面；
  * 建桥：AB_ 对象 = 3 × 571（每桥 2 个 AB_*_post 实体 + 1 个 AB_*_plate 面），
    总数 58 + 1713 = 1771（实体 3 + 1142 = 1145，面 55 + 571 = 626，与 11-24 实测一致）。

58 与"计划 72"的对账：72 是**交付 JSON 的对象数**（C_chip 20 根并入地的金属 +
bus_pf + etch_C_chip = 22；Q_chip 40 金属 + 10 负片 = 50），不是 AEDT 里的对象数。
AEDT 中：72 − 21（20 根金属与 bus_pf 被 unite 进 ground_C_chip）+ 2（两片地面）
+ 2（端口面）+ 3（Base_Silicon、Flip_Silicon、airbox）= 58。所以 58 是对的，
计划里的 72 应改称"JSON 对象数"。

用法（建模机，仓库根目录）::

    set QSIM8_RUN_AEDT=1
    python projects/qsim8/tests/test_fillet_live.py
可选：QSIM8_AEDT_VERSION=2023.1、QSIM8_AEDT_PROJECT_DIR=<工程目录>、
QSIM8_AEDT_CLOSE_DESKTOP=1（跑完关桌面）、QSIM8_PYTHON=<带 pyaedt 的 python>、
QSIM8_FILLET_JSON=<交付 JSON>、QSIM8_LIVE_BRIDGES=0（只跑不建桥那一遍）。
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from projects.qsim8.tests.arch_hooks import HookSkip, live_aedt_enabled, run_as_script
from projects.qsim8.tests import fillet_check as fc

HERE = Path(__file__).resolve().parent
BRIDGES = 571
N_OBJ_NOBRIDGE = 58
N_SOLID_NOBRIDGE, N_SHEET_NOBRIDGE = 3, 55
TANGENT_TOL_UM = 0.05          # 读回切点与解析切点的最大偏差（11-24 实测最大 0.014）
NONTARGET_TOL_UM = 0.1         # 非目标真角：读回里须有顶点离它 ≤ 此值
PER_BRIDGE = 3                       # 2 桥墩（实体）+ 1 桥面（面）
FAIL_PAT = re.compile(r"\[fillet\].*(跳过|未倒|FAILED|异常|失败|找不到)")
AEDT_BAD = re.compile(r"PK_ERROR_cant_blend|cant_blend_vertex|[Ff]illet.*(fail|error)")

_cache: dict = {}


def _need_live():
    if not live_aedt_enabled():
        raise HookSkip("未设置 QSIM8_RUN_AEDT=1，不启动 AEDT")


def _json_path() -> Path:
    js = fc.delivered_jsons()
    if not js:
        raise AssertionError("out/ 下没有交付 JSON")
    return js[0]


# 正式建模命令的旗标：与 11-24 正式实跑一致（Eigenmode + 50 Ω 集总 RLC 端口终端 +
# Setup1），也与面板默认 DEFAULT_BUILD 生成的一致（见 test_live_command_matches_panel_default）。
OFFICIAL_FLAGS = ["--fresh", "--arc", "--fillet-after-unite", "--fillet-um", "1.5",
                  "--keep-etch", "--substrate", "--airbox",
                  "--ports", "--port-termination", "lumped_rlc", "--solve"]
# 机器相关的旗标不进比较，由环境变量给
MACHINE_FLAGS = ("--aedt-version", "--machine", "--port", "--project-dir")


def _official_cmd(bridges: bool) -> list[str]:
    """python build_hfss.py --json <交付 JSON> + OFFICIAL_FLAGS [+ --bridges] + 机器相关项。

    环境变量：QSIM8_AEDT_VERSION（如 2023.1）、QSIM8_AEDT_PROJECT_DIR（不设则用
    build_hfss 自己的默认目录，而不是面板里写死的 D:\\hch\\aedt_work）、
    QSIM8_AEDT_CLOSE_DESKTOP=1（批处理收尾关桌面，默认不关）、QSIM8_PYTHON。
    """
    cmd = [os.environ.get("QSIM8_PYTHON") or sys.executable, str(fc.OUT / "build_hfss.py"),
           "--json", str(_json_path())] + OFFICIAL_FLAGS
    if bridges:
        cmd.append("--bridges")
    if os.environ.get("QSIM8_AEDT_VERSION"):
        cmd += ["--aedt-version", os.environ["QSIM8_AEDT_VERSION"]]
    if os.environ.get("QSIM8_AEDT_PROJECT_DIR"):
        cmd += ["--project-dir", os.environ["QSIM8_AEDT_PROJECT_DIR"]]
    if os.environ.get("QSIM8_AEDT_CLOSE_DESKTOP") == "1":
        cmd.append("--close-desktop")
    return cmd


def _strip_machine(cmd: list[str]) -> list[str]:
    out, skip = [], False
    for a in cmd[2:]:
        if skip:
            skip = False
            continue
        if a in MACHINE_FLAGS:
            skip = True
            continue
        if a in ("--json", "--close-desktop", "--no-color"):
            skip = a == "--json"
            continue
        out.append(a)
    return out


def test_live_command_matches_panel_default():
    """离线也跑：联机用的命令 = 面板默认（DEFAULT_BUILD）生成的命令，去掉机器相关项。
    防止再出现"测试自己拼了个 Driven Modal、无 setup 的命令"。"""
    sys.path.insert(0, str(fc.OUT))
    import panel  # noqa: E402  只取命令行，不开 GUI
    for bridges in (False, True):
        want = _strip_machine(panel.build_cmd({"json": "X", "bridges": bridges}))
        got = _strip_machine(_official_cmd(bridges))
        assert sorted(got) == sorted(want), f"bridges={bridges}: 测试 {got} ≠ 面板默认 {want}"
        assert "--solve" in got and "lumped_rlc" in got


def _run(bridges: bool) -> dict:
    if bridges in _cache:
        return _cache[bridges]
    cmd = _official_cmd(bridges)
    bh = os.environ.get("QSIM8_BUILD_HFSS") or cmd[1]
    if os.environ.get("QSIM8_PYTHON"):
        cmd[0] = os.environ["QSIM8_PYTHON"]
    report = Path(tempfile.mkdtemp(prefix="qsim8_fillet_live_")) / "readback.json"
    full = [cmd[0], str(HERE / "aedt_fillet_readback.py"), bh, str(report)] + cmd[2:]
    print(f"      运行：{' '.join(full)}")
    p = subprocess.run(full, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    log = p.stdout + "\n" + p.stderr
    (report.parent / "build.log").write_text(log, encoding="utf-8")
    rb = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
    _cache[bridges] = dict(rc=p.returncode, log=log, rb=rb, dir=report.parent)
    return _cache[bridges]


def _assert_fillets(res):
    assert res["rb"], f"没有读回报告（见 {res['dir']}/build.log）"
    bad = [ln for ln in res["log"].splitlines() if FAIL_PAT.search(ln)]
    assert not bad, f"{len(bad)} 条倒角失败/跳过：" + " | ".join(bad[:6])
    msgs = [m for m in res["rb"].get("aedt_messages", []) if AEDT_BAD.search(m)]
    assert not msgs, f"AEDT 消息有倒角错误：" + " | ".join(msgs[:6])
    verts = [p for _, p in res["rb"].get("ground_vertices", [])]
    assert verts, f"读不到 ground_C_chip 顶点：{res['rb'].get('ground_error')}"
    res = fc.resolve_targets(fc.load_json(_json_path()))
    rows = res["rows"]
    # 除 A/B 待定外，每个目标都必须解出期望（找到真角、倒角圆牛顿迭代收敛），不许静默跳过
    unsolved = [(tuple(r["target"]), r["status"], r.get("why", ""))
                for r in rows if r["status"] not in ("resolved", "pending_user_decision_AB")]
    assert not unsolved, f"{len(unsolved)} 个目标解不出期望切点：{unsolved[:6]}"
    sharp, no_tan = [], []
    done_corners = []
    for r in rows:
        if r["status"] != "resolved":
            continue                      # 只剩 A/B 待定，不断言
        c, t = r["corner"]["p"], r["tangent_um"]
        done_corners.append((c, t))
        ds = [math.dist(c, v) for v in verts]
        if min(ds) < 0.3 * t:
            sharp.append(tuple(r["target"]))
            continue
        # 两侧各一个切点：位置按真实边界（直线/圆弧）解倒角圆得到（fc.fillet_tangents），
        # 不用直线公式 r·tan(φ/2)——线-弧角（23° 尖角）那样会算成 5.36 µm，实为 4.78/4.68
        miss = [k for k, q in zip(("前", "后"), r["tangent_pts"])
                if min(math.dist(q, v) for v in verts) > TANGENT_TOL_UM]
        if miss:
            no_tan.append((tuple(r["target"]), "/".join(miss)))
    assert not sharp, f"{len(sharp)} 个目标处尖角仍在（未倒）：{sharp[:8]}"
    assert not no_tan, f"{len(no_tan)} 个目标缺少一侧切点（应两侧各一）：{no_tan[:8]}"
    # 非目标真角必须原样还在（没有被误倒）
    gone = []
    for k in res["corners"]:
        p = k["p"]
        if any(math.dist(p, c) < t + 0.2 for c, t in done_corners):
            continue
        if min(math.dist(p, v) for v in verts) > NONTARGET_TOL_UM:
            gone.append(tuple(round(x, 3) for x in p))
    assert not gone, (f"{len(gone)} 个非目标真角在读回中不见了（疑似误倒）："
                      f"{gone[:8]}")


def test_live_nobridge_exit_code_zero():
    _need_live()
    r = _run(False)
    assert r["rc"] == 0, f"build_hfss 退出码 {r['rc']}（日志 {r['dir']}/build.log）"


def test_live_nobridge_all_ground_fillets_succeed():
    _need_live()
    _assert_fillets(_run(False))


def test_live_nobridge_object_counts_58():
    """58 = 72 JSON 对象 − 21 并入地 + 2 地面 + 2 端口面 + 3 实体。"""
    _need_live()
    rb = _run(False)["rb"]
    assert rb.get("n_objects") == N_OBJ_NOBRIDGE, rb.get("n_objects")
    assert rb.get("n_solids") == N_SOLID_NOBRIDGE, rb.get("n_solids")
    assert rb.get("n_sheets") == N_SHEET_NOBRIDGE, rb.get("n_sheets")
    assert not rb.get("ab_objects"), "不建桥时不应有 AB_ 对象"
    _assert_eigen_setup(rb)
    d = fc.load_json(_json_path())
    n_json = len(d["objects"])
    n_united = sum(1 for o in d["objects"]
                   if o["chip"] == "C_chip" and (o.get("unite_with") or o["name"] == "bus_pf"))
    assert n_json - n_united + 2 + 2 + 3 == N_OBJ_NOBRIDGE, (n_json, n_united)


def _assert_eigen_setup(rb):
    """正式命令应建 Eigenmode + Setup1，端口为 50 Ω 集总 RLC（不是 Driven 的 Lumped Port）。"""
    st = str(rb.get("solution_type", ""))
    assert "eigen" in st.lower(), f"设计类型 {st!r}，应为 Eigenmode"
    assert rb.get("setups"), "没有求解 setup（缺 --solve？）"
    ports = [b for b in rb.get("boundaries", []) if str(b[0]).startswith("Port_")]
    assert len(ports) == 2 and all("RLC" in str(b[1]) for b in ports), f"端口边界 {ports}"


def _bridges_on():
    if os.environ.get("QSIM8_LIVE_BRIDGES", "1") == "0":
        raise HookSkip("QSIM8_LIVE_BRIDGES=0，跳过建桥那一遍")


def test_live_bridges_exit_code_zero():
    _need_live(); _bridges_on()
    r = _run(True)
    assert r["rc"] == 0, f"build_hfss --bridges 退出码 {r['rc']}（日志 {r['dir']}/build.log）"


def test_live_bridges_all_ground_fillets_succeed():
    _need_live(); _bridges_on()
    _assert_fillets(_run(True))


def test_live_bridges_571_ab():
    """571 座桥 × (2 桥墩 + 1 桥面) = 1713 个 AB_ 对象；总数 1771。"""
    _need_live(); _bridges_on()
    rb = _run(True)["rb"]
    ab = rb.get("ab_objects") or []
    assert len(fc.load_json(_json_path()).get("bridges", [])) == BRIDGES
    assert len(ab) == PER_BRIDGE * BRIDGES, len(ab)
    posts = [n for n in ab if "_post" in n]
    plates = [n for n in ab if "_plate" in n]
    assert len(posts) == 2 * BRIDGES, f"桥墩 {len(posts)} 个，应为 {2 * BRIDGES}"
    assert len(plates) == BRIDGES, f"桥面 {len(plates)} 个，应为 {BRIDGES}"
    assert rb.get("n_solids") == N_SOLID_NOBRIDGE + 2 * BRIDGES, rb.get("n_solids")
    assert rb.get("n_sheets") == N_SHEET_NOBRIDGE + BRIDGES, rb.get("n_sheets")
    assert rb.get("n_objects") == N_OBJ_NOBRIDGE + PER_BRIDGE * BRIDGES, rb.get("n_objects")
    _assert_eigen_setup(rb)


if __name__ == "__main__":
    run_as_script(globals(), "地面倒角 + 对象数（联机，QSIM8_RUN_AEDT=1）")
