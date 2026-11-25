# -*- coding: utf-8 -*-
"""联机验收共用断言（只读读回报告，不连 AEDT、不改几何）。

``test_fillet_live.py``（旧 ``--json`` 路径）与 ``test_render_netlist_live.py``
（步骤 2 新渲染路径）共用。区别只在期望几何：旧路径 A/B 待定（``include_ab=False``），
新路径 A/B 作为普通目标（``include_ab=True``，见 ``fillet_check.resolve_targets``）。
"""
from __future__ import annotations

import math
import re

TANGENT_TOL_UM = 0.05          # 读回切点与解析切点的最大偏差（11-24 实测最大 0.014）
NONTARGET_TOL_UM = 0.1         # 非目标真角：读回里须有顶点离它 ≤ 此值
FAIL_PAT = re.compile(r"\[fillet\].*(跳过|未倒|FAILED|异常|失败|找不到)")
AEDT_BAD = re.compile(r"PK_ERROR_cant_blend|cant_blend_vertex|[Ff]illet.*(fail|error)")
JJ_PAT = re.compile(r"(^|[_\W])(jj|josephson|junction_jj)([_\W]|$)", re.IGNORECASE)
RADIATION_PAT = re.compile(r"radiat|\bpml\b|fe-?bi", re.IGNORECASE)


def assert_ground_fillets(log: str, rb: dict, resolved: dict, where="", expect_n=None):
    """倒角全部成功：日志/AEDT 消息无失败；每个应倒目标处尖角消失、两侧各有切点
    （按真实边界解出的 ``fillet_tangents``，固定 TANGENT_TOL_UM）；非目标真角原样还在。

    ``resolved`` = ``fillet_check.resolve_targets(...)``。``include_ab=False`` 时
    A/B 行为 ``pending_user_decision_AB``，不断言；``include_ab=True`` 时 A/B 与其余目标一样。
    ``expect_n``：应倒（resolved）目标数，给了就核对（步骤 2 为 74）。
    """
    assert rb, f"没有读回报告（见 {where}/build.log）"
    bad = [ln for ln in log.splitlines() if FAIL_PAT.search(ln)]
    assert not bad, f"{len(bad)} 条倒角失败/跳过：" + " | ".join(bad[:6])
    msgs = [m for m in rb.get("aedt_messages", []) if AEDT_BAD.search(m)]
    assert not msgs, "AEDT 消息有倒角错误：" + " | ".join(msgs[:6])
    verts = [p for _, p in rb.get("ground_vertices", [])]
    assert verts, f"读不到 ground_C_chip 顶点：{rb.get('ground_error')}"
    rows = resolved["rows"]
    allowed = ("resolved",) if resolved.get("include_ab") else (
        "resolved", "pending_user_decision_AB")
    # 每个目标都必须解出期望（找到真角、倒角圆收敛），不许静默跳过；新路径连 A/B 也不许
    unsolved = [(tuple(r["target"]), r["status"], r.get("why", ""))
                for r in rows if r["status"] not in allowed]
    assert not unsolved, f"{len(unsolved)} 个目标解不出期望切点：{unsolved[:6]}"
    n_res = sum(r["status"] == "resolved" for r in rows)
    if expect_n is not None:
        assert n_res == expect_n, f"应倒目标 {n_res} 个，期望 {expect_n}"
    sharp, no_tan, done = [], [], []
    for r in rows:
        if r["status"] != "resolved":
            continue                      # 只剩旧路径 A/B 待定，不断言
        c, t = r["corner"]["p"], r["tangent_um"]
        done.append((c, t))
        if min(math.dist(c, v) for v in verts) < 0.3 * t:
            sharp.append(tuple(r["target"]))
            continue
        miss = [k for k, q in zip(("前", "后"), r["tangent_pts"])
                if min(math.dist(q, v) for v in verts) > TANGENT_TOL_UM]
        if miss:
            no_tan.append((tuple(r["target"]), "/".join(miss)))
    assert not sharp, f"{len(sharp)} 个目标处尖角仍在（未倒）：{sharp[:8]}"
    assert not no_tan, f"{len(no_tan)} 个目标缺少一侧切点（应两侧各一）：{no_tan[:8]}"
    gone = []
    for k in resolved["corners"]:
        p = k["p"]
        if any(math.dist(p, c) < t + 0.2 for c, t in done):
            continue
        if min(math.dist(p, v) for v in verts) > NONTARGET_TOL_UM:
            gone.append(tuple(round(x, 3) for x in p))
    assert not gone, f"{len(gone)} 个非目标真角在读回中不见了（疑似误倒）：{gone[:8]}"
    return dict(resolved=n_res, nontarget=len(resolved["corners"]) - len(done))


def max_tangent_residual(rb: dict, resolved: dict) -> float:
    verts = [p for _, p in rb.get("ground_vertices", [])]
    worst = 0.0
    for r in resolved["rows"]:
        for q in r.get("tangent_pts") or []:
            worst = max(worst, min(math.dist(q, v) for v in verts))
    return worst


def assert_eigen_rlc(rb: dict):
    """正式命令应建 Eigenmode + ≥1 个 setup，两个 Port_ 边界都是 50 Ω 集总 RLC。"""
    st = str(rb.get("solution_type", ""))
    assert "eigen" in st.lower(), f"设计类型 {st!r}，应为 Eigenmode"
    assert rb.get("setups"), "没有求解 setup（缺 --solve？）"
    ports = [b for b in rb.get("boundaries", []) if str(b[0]).startswith("Port_")]
    assert len(ports) == 2 and all("RLC" in str(b[1]) for b in ports), f"端口边界 {ports}"


def assert_no_radiation_no_jj(rb: dict):
    """本模型不设辐射边界（由 airbox + PEC 封闭），也不放 JJ（结在后续步骤）。"""
    bnds = rb.get("boundaries")
    assert bnds is not None, f"读回里没有 boundaries：{rb.get('setup_error')}"
    rad = [b for b in bnds if RADIATION_PAT.search(f"{b[0]} {b[1]}")]
    assert not rad, f"不应有辐射/PML 边界：{rad}"
    jj_b = [b for b in bnds if JJ_PAT.search(str(b[0]))]
    jj_o = [n for n in rb.get("object_names", []) if JJ_PAT.search(str(n))]
    assert not jj_b and not jj_o, f"不应有 JJ：边界 {jj_b[:4]} 对象 {jj_o[:4]}"
