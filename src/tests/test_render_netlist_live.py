# -*- coding: utf-8 -*-
"""步骤 2：从干净网表走**新渲染路径**建模的联机验收（仅 QSIM8_RUN_AEDT=1 时连 AEDT）。

不是旧的 ``build_hfss.py --json <烤熟 JSON>``。假定的新入口（Action 实现时按此提供；
缺失时离线 SKIP 并写明原因，联机 FAIL）：

  * CLI：``python build_hfss.py --netlist <netlist.json> <正式旗标> [--bridges]``，
    正式旗标见 `OFFICIAL_FLAGS`（--fresh --keep-etch --substrate --airbox --ports
    --port-termination lumped_rlc --solve），机器相关项由 QAOTU_AEDT_VERSION /
    QAOTU_AEDT_PROJECT_DIR / QAOTU_AEDT_CLOSE_DESKTOP=1 / QAOTU_PYTHON 给出
    （旧名 QSIM8_* 兼容一版）；不带 ``--json``。
  * ``main()`` 收到 ``--netlist`` 时调用模块级 ``render_netlist(netlist: dict, ...)``
    （或 ``build_from_netlist``），收尾仍经 ``release_session(hfss, close_desktop=...)``
    释放——读回驱动 ``aedt_fillet_readback.py`` 就挂在这里，并记录入口调用次数。
  * 网表文件：QSIM8_NETLIST_JSON，否则 out/ 交付包里的 ``*netlist*.json``
    （``arch_hooks.handoff_netlist_path``）。建模机不装 QM，不在这里现场导出。

期望几何（网表按合同不带绝对倒角坐标）：取同一 spec 的交付 JSON（fillet_check.delivered_jsons，
QSIM8_FILLET_JSON 可覆盖）重建 C_chip 地面，``resolve_targets(include_ab=True)``——
PF A/B 还原为尖角并作为普通目标。离线先核对网表与该 JSON 是同一设计（A/B 点位逐点一致）。

断言（与 test_fillet_live 相同，另加 A/B）：
  * 退出码 0，日志无倒角失败行，AEDT 消息无 cant_blend；入口是 render_netlist，不是旧 build；
  * 74 个目标（66 = 5N+4n，+ 8 个 PF A/B）全部解出、尖角消失、两侧切点在
    TANGENT_TOL_UM = 0.05 µm 内（fillet_check 精确切点；A/B 为 1.5/1.5），A/B 一个都不许跳过；
  * 178 个非目标真角原样还在；
  * Eigenmode、≥1 个 setup、Port_pf_p1/p2 为 Lumped RLC；无辐射边界；无 JJ；
  * 对象数：不建桥 58（3 实体 + 55 面），建桥 1771（1145 实体 + 626 面，AB_ 1713）。

用法（建模机，仓库根目录）::

    set QSIM8_RUN_AEDT=1
    set QSIM8_NETLIST_JSON=D:\\hch\\Qaotu\\u10_netlist.json
    python src/tests/test_render_netlist_live.py
可选：QSIM8_LIVE_BRIDGES=0（只跑不建桥那一遍）、QSIM8_BUILD_HFSS=<别的 build_hfss.py>。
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

from Qaotu.src.tests import arch_hooks as ah
from Qaotu.src.tests import fillet_check as fc
from Qaotu.src.tests import live_checks as lc
from Qaotu.src.tests.arch_hooks import HookMissing, HookSkip, live_aedt_enabled, run_as_script

# 网表正式旗标（旧 test_fillet_live 已删除）。
OFFICIAL_FLAGS = [
    "--fresh", "--keep-etch", "--substrate", "--airbox",
    "--ports", "--port-termination", "lumped_rlc", "--solve",
]

HERE = Path(__file__).resolve().parent
TANGENT_TOL_UM = lc.TANGENT_TOL_UM
NEW_ENTRIES = ("render_netlist", "build_from_netlist")

_cache: dict = {}


# ---------------------------------------------------------------- 接口探测（离线）

def _renderer_path() -> Path:
    return Path(os.environ.get("QSIM8_BUILD_HFSS") or (fc.OUT / "build_hfss.py"))


def new_render_path_problems() -> list[str]:
    """新渲染路径入口是否就位（只读源码 + 载入模块，不连 AEDT）。"""
    probs = []
    path = _renderer_path()
    src = path.read_text(encoding="utf-8")
    if '"--netlist"' not in src and "'--netlist'" not in src:
        probs.append(f"{path.name} 的 main() 没有 --netlist 参数")
    bh = fc.load_renderer() if not os.environ.get("QSIM8_BUILD_HFSS") else ah.load_build_hfss()
    if not any(callable(getattr(bh, n, None)) for n in NEW_ENTRIES):
        probs.append(f"{path.name} 没有 render_netlist(netlist, ...)（或 build_from_netlist）")
    return probs


def _require_new_render_path():
    probs = new_render_path_problems()
    if not probs:
        return
    msg = ("步骤 2 新渲染路径尚未提供：" + "；".join(probs)
           + "。假定接口：build_hfss.py --netlist <netlist.json> + 正式旗标，main() 调 "
             "render_netlist(netlist, ...)，收尾经 release_session 释放。")
    if live_aedt_enabled():
        raise AssertionError(msg)        # 联机验收时缺入口就是红
    raise HookSkip(msg)


def netlist_path() -> Path:
    env = os.environ.get("QSIM8_NETLIST_JSON")
    if env:
        return Path(env)
    try:
        return ah.handoff_netlist_path()
    except HookMissing as exc:
        raise HookMissing(f"找不到干净网表文件：设 QSIM8_NETLIST_JSON，或 {exc}") from exc


def _load_netlist() -> dict:
    p = netlist_path()
    assert p.is_file(), f"网表文件不存在: {p}"
    data = json.loads(p.read_text(encoding="utf-8"))
    ah.assert_clean_netlist_contract(data)
    return data


def _ref_json() -> dict:
    """期望几何的来源：geom_equiv 的冻结、过来源守卫的旧路径 JSON（不直接读 out/，基准不会悄悄变）。"""
    from Qaotu.src.tests import geom_equiv as ge
    return ge.reference()


def _add_stub_tip_metal(ref: dict, data: dict) -> None:
    """P4b 新增的支节金属尖端：old-path 基准没有这 8 个目标，按参考地面的真角补行。"""
    pts = [f["xy"] for f in data.get("features") or []
           if f.get("class") == "stub_tip_metal"]
    have = {tuple(r["corner"]["p"]) for r in ref["rows"] if r.get("corner")}
    for p in pts:
        near = [c for c in ref["corners"] if math.dist(c["p"], p) <= fc.PICK_TOL_UM]
        assert near, f"支节尖端 {p} 在参考地面上没有真顶点"
        c = min(near, key=lambda c: math.dist(c["p"], p))
        if c["p"] in have:
            continue
        g = fc.fillet_tangents(c)
        ref["rows"].append(dict(
            target=list(p), status="resolved", corner=c,
            tangent_um=min(g["d_prev"], g["d_next"]), tangent_pts=g["pts"], fillet=g))


def _reference() -> dict:
    ref = fc.resolve_targets(_ref_json(), include_ab=True)
    _add_stub_tip_metal(ref, _load_netlist())
    return ref


def new_cmd(bridges: bool, netlist: Path | str = "X") -> list[str]:
    cmd = [os.environ.get("QSIM8_PYTHON") or sys.executable, str(_renderer_path()),
           "--netlist", str(netlist)] + OFFICIAL_FLAGS
    if bridges:
        cmd.append("--bridges")
    if os.environ.get("QSIM8_AEDT_VERSION"):
        cmd += ["--aedt-version", os.environ["QSIM8_AEDT_VERSION"]]
    if os.environ.get("QSIM8_AEDT_PROJECT_DIR"):
        cmd += ["--project-dir", os.environ["QSIM8_AEDT_PROJECT_DIR"]]
    if os.environ.get("QSIM8_AEDT_CLOSE_DESKTOP") == "1":
        cmd.append("--close-desktop")
    return cmd


# ---------------------------------------------------------------- 离线用例

def test_new_cmd_uses_netlist_and_official_flags():
    """离线：新路径命令 = --netlist + 与旧正式命令相同的旗标；不带 --json。"""
    for b in (False, True):
        cmd = new_cmd(b)
        assert "--json" not in cmd and cmd[2] == "--netlist", cmd
        for f in OFFICIAL_FLAGS:
            assert f in cmd, f"缺 {f}: {cmd}"
        assert ("--bridges" in cmd) == b


def test_reference_expectations_with_ab():
    """离线：期望几何 74 个目标全部解出（A/B 不 pending），A/B 切点 1.5/1.5，
    23° 尖角 4.78/4.68；非目标真角 178 个；与旧路径（66 + A/B pending）互不影响。"""
    d = _ref_json()
    ref = _reference()
    rows = ref["rows"]
    assert fc.expected_fillet_count_with_ab(d) == ah.U10_FILLET_TOTAL_STEP2 == 74
    assert len(rows) == ah.U10_FILLET_TOTAL_MODEL == 82
    assert len(ref["ab"]) == 8 and len(set(ref["ab"])) == 8, ref["ab"]
    assert [r["status"] for r in rows].count("resolved") == 82, \
        {r["status"] for r in rows}
    for r in rows:
        if any(math.dist(r["target"], p) < 1e-6 for p in ref["ab"]):
            g = r["fillet"]
            assert abs(r["corner"]["interior"] - 270.0) < 0.5, r["corner"]["interior"]
            assert abs(g["d_prev"] - 1.5) < 1e-3 and abs(g["d_next"] - 1.5) < 1e-3, g
    tips = [r for r in rows if abs(r["corner"]["interior"] - 31.26) < 1.0]
    assert len(tips) == 10, len(tips)
    for r in tips:
        g = r["fillet"]
        assert abs(g["d_prev"] - 4.776) < 0.01 and abs(g["d_next"] - 4.676) < 0.01, g
    done = [r["corner"]["p"] for r in rows]
    nt = [k for k in ref["corners"] if not any(math.dist(k["p"], c) < 1e-6 for c in done)]
    assert len(nt) == 170, len(nt)
    old = fc.resolve_targets(d)
    assert sum(r["status"] == "pending_user_decision_AB" for r in old["rows"]) == 0
    assert sum(r["status"] == "resolved" for r in old["rows"]) == 66


def _fake_readback(ref, keep_sharp=(), drop_nontarget=0):
    """由期望几何合成读回：去掉目标尖角、补上两侧切点；用于证明断言会抓住漏倒。"""
    verts = []
    for ring in fc._rings(ref["ground"]):
        verts += [tuple(p) for p in list(ring.coords)[:-1]]
    keep = {tuple(p) for p in keep_sharp}
    for r in ref["rows"]:
        c, t = r["corner"]["p"], r["tangent_um"]
        if any(math.dist(c, k) < 1e-6 for k in keep):
            continue
        verts = [v for v in verts if math.dist(v, c) >= 0.3 * t]
        verts += [tuple(q) for q in r["tangent_pts"]]
    if drop_nontarget:
        done = [r["corner"]["p"] for r in ref["rows"]]
        nts = [k["p"] for k in ref["corners"] if not any(math.dist(k["p"], c) < 1e-6 for c in done)]
        for p in nts[:drop_nontarget]:
            verts = [v for v in verts if math.dist(v, p) > 0.2]
    return {"ground_vertices": [[i, list(v)] for i, v in enumerate(verts)], "aedt_messages": []}


def test_live_asserts_catch_unfilleted_ab_offline():
    """离线：同一套联机断言对"A/B 没倒"和"误倒非目标角"必红，对正确结果必绿。"""
    ref = _reference()
    lc.assert_ground_fillets("", _fake_readback(ref), ref, expect_n=ah.U10_FILLET_TOTAL_MODEL)
    for kw, why in ((dict(keep_sharp=ref["ab"][:1]), "尖角仍在"),
                    (dict(drop_nontarget=1), "非目标真角")):
        try:
            lc.assert_ground_fillets("", _fake_readback(ref, **kw), ref, expect_n=ah.U10_FILLET_TOTAL_MODEL)
        except AssertionError as exc:
            assert why in str(exc), exc
        else:
            raise AssertionError(f"{kw} 应被判红")


def test_netlist_matches_reference_design():
    """网表与期望几何所用 JSON 是同一设计：A/B 点位逐点一致、单元数一致，且几何等价
    （geom_equiv：地面 / 盒子 / metal·etch 对称差 / 571 桥座 / Q 包围盒）。缺网表文件则 SKIP。"""
    try:
        data = _load_netlist()
    except HookMissing as exc:
        raise HookSkip(str(exc)) from exc
    d = _ref_json()
    got = sorted(ah.netlist_pf_ab_points(data))
    want = sorted(fc.ab_points(d))
    assert len(got) == len(want) and all(math.dist(a, b) < 1e-6 for a, b in zip(got, want)), (
        f"网表 A/B {got} ≠ 参考 JSON A/B {want}")
    assert ah._netlist_n_units_stubs(data)[0] == fc.n_units(d)
    # Ex 复核 T2：上面只比 A/B 点和单元数，地面/形状被改也照绿。补上完整几何等价。
    from Qaotu.src.tests import geom_equiv as ge
    ge.assert_same_design(data)          # 基准 = 带桥的旧交付 JSON（u10_nb_bridges.json）


# ---------------------------------------------------------------- 联机

def _need_live():
    if not live_aedt_enabled():
        raise HookSkip("未设置 QSIM8_RUN_AEDT=1，不启动 AEDT")
    _require_new_render_path()


def _run(bridges: bool) -> dict:
    if bridges in _cache:
        return _cache[bridges]
    cmd = new_cmd(bridges, netlist_path())
    report = Path(tempfile.mkdtemp(prefix="Qaotu_netlist_live_")) / "readback.json"
    full = [cmd[0], str(HERE / "aedt_fillet_readback.py"), cmd[1], str(report)] + cmd[2:]
    print(f"      运行：{' '.join(full)}")
    from Qaotu.src.tests import geom_equiv as ge
    probes = ge.bulge_probes(_load_netlist())
    p = subprocess.run(full, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8",
                                                  QSIM8_READBACK_PROBES=json.dumps(probes)))
    log = p.stdout + "\n" + p.stderr
    (report.parent / "build.log").write_text(log, encoding="utf-8")
    rb = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
    _cache[bridges] = dict(rc=p.returncode, log=log, rb=rb, dir=report.parent, probes=probes)
    return _cache[bridges]


def _bridges_on():
    if os.environ.get("QSIM8_LIVE_BRIDGES", "1") == "0":
        raise HookSkip("QSIM8_LIVE_BRIDGES=0，跳过建桥那一遍")


def _assert_common(r):
    assert r["rc"] == 0, f"退出码 {r['rc']}（日志 {r['dir']}/build.log）"
    calls = r["rb"].get("entry_calls") or {}
    assert any(calls.get(n) for n in NEW_ENTRIES), f"没走新渲染入口：{calls}"
    assert not calls.get("build"), f"新路径不应调用旧 build()：{calls}"
    lc.assert_ground_fillets(r["log"], r["rb"], _reference(), where=r["dir"],
                             expect_n=ah.U10_FILLET_TOTAL_MODEL)
    lc.assert_eigen_rlc(r["rb"])
    lc.assert_no_radiation_no_jj(r["rb"])
    assert_saved(r["rb"])
    assert_readback_bboxes(r["rb"])
    assert_bulge_probes(r["probes"], r["rb"].get("probes") or {})


def assert_bulge_probes(probes, probe_rb):
    """u0/u1 Cbit 负片三处 9 µm 直边：AEDT 里是网表直边，不是旧 arcfit 的 0.333 µm 鼓包。
    控制点（网表负片内 0.20 µm）必须在 etch_C_chip 上；鼓包半深点（网表直边外 0.17 µm、
    拟合弧内 ≈0.16 µm）必须不在。"""
    from Qaotu.src.tests import geom_equiv as ge
    probs = ge.bulge_probe_problems(probes, probe_rb)
    assert not probs, "Cbit 负片鼓包处 AEDT 形状不对：\n  - " + "\n  - ".join(probs)


LIVE_BBOX_TOL_UM = 0.15   # 0.05 µm 数值 + --arc 真弧与 JSON 折线的弦高差 ≤0.1 µm（NETLIST_ARC_SAGITTA_UM）
_UNIT_UM = {"um": 1.0, "mm": 1000.0, "nm": 1e-3, "meter": 1e6, "m": 1e6, "mil": 25.4}


def expected_bboxes() -> dict:
    """期望包围盒（µm）：Q 片金属取旧交付 JSON 轮廓（xy），三个盒子取旧 build() 公式（xyz）。"""
    from Qaotu.src.tests import geom_equiv as ge
    ref = ge.reference()
    exp = {n: ("xy", ge.object_bbox_old(ref, n)) for n in ge.Q_BBOX_SHEETS}
    for n, (x0, y0, z0, dx, dy, dz) in ge.boxes_old(ref).items():
        exp[n] = ("xyz", (x0, y0, z0, x0 + dx, y0 + dy, z0 + dz))
    return exp


def readback_bbox_problems(rb: dict) -> list[str]:
    k = _UNIT_UM.get(str(rb.get("model_units", "um")).strip().lower())
    if k is None:
        return [f"未知模型单位 {rb.get('model_units')!r}"]
    got_all, out = rb.get("bboxes") or {}, []
    for name, (kind, exp) in expected_bboxes().items():
        got = got_all.get(name)
        if not isinstance(got, list) or len(got) != 6:
            out.append(f"{name}: 没读回包围盒（{got!r}）")
            continue
        g = [v * k for v in got]                          # AEDT: [xmin, ymin, zmin, xmax, ymax, zmax]
        g = (g[0], g[1], g[3], g[4]) if kind == "xy" else (g[0], g[1], g[2], g[3], g[4], g[5])
        if any(abs(a - b) > LIVE_BBOX_TOL_UM for a, b in zip(g, exp)):
            out.append(f"{name}: AEDT {tuple(round(v, 3) for v in g)} ≠ 期望 {tuple(round(v, 3) for v in exp)}")
    return out


def assert_readback_bboxes(rb: dict):
    probs = readback_bbox_problems(rb)
    assert not probs, "AEDT 读回包围盒与旧路径不一致：\n  - " + "\n  - ".join(probs)


def assert_saved(rb: dict):
    sv = rb.get("save_project") or {}
    assert sv.get("ok") is True, f"save_project 未成功：{sv or '没有记录'}"


def test_live_bbox_and_save_asserts_offline():
    """离线自检：按期望值造的读回 → 绿；地面整片 die / Q 金属偏 300 µm / 存盘失败 → 各自红。"""
    exp = expected_bboxes()
    good = {"model_units": "mm", "save_project": {"by": "build_hfss.finish_session", "ok": True}, "bboxes": {}}
    for n, (kind, e) in exp.items():
        bb = (e[0], e[1], 14.0, e[2], e[3], 14.0) if kind == "xy" else e
        good["bboxes"][n] = [v / 1000.0 for v in bb]
    assert_saved(good)
    assert_readback_bboxes(good)
    bad = json.loads(json.dumps(good))
    bad["bboxes"]["Flip_Silicon"] = [-30.75146, -1.141, 0.014, 30.75146, 0.859, 0.514]
    bad["bboxes"]["Q_pad_u9_unit"][0] += 0.3
    probs = readback_bbox_problems(bad)
    assert len(probs) == 2 and probs[0].startswith("Q_pad_u9_unit") and probs[1].startswith("Flip_Silicon"), probs
    for sv in ({}, {"by": "readback", "ok": False, "error": "x"}):
        try:
            assert_saved({"save_project": sv})
        except AssertionError:
            continue
        raise AssertionError(f"存盘失败应判红：{sv}")


def test_live_bulge_probe_asserts_offline():
    """离线自检：由网表几何造的探针读回 → 绿；由旧 arcfit segments 造的 → 三处都红在"旧拟合弧"；
    没读回 → 红；探针不灵时失败信息原样打印每点的原始返回值。缺网表文件则 SKIP。"""
    from Qaotu.src.tests import geom_equiv as ge
    try:
        data = _load_netlist()
    except (HookMissing, AssertionError) as exc:
        raise HookSkip(str(exc)) from exc
    probes = ge.bulge_probes(data)
    assert_bulge_probes(probes, ge.synthetic_probe_readback(probes, ge._new_union(data, "C_chip", True)))
    fitted = ge._old_union(ge.reference(), "C_chip", True, ref_arc=True)
    probs = ge.bulge_probe_problems(probes, ge.synthetic_probe_readback(probes, fitted))
    assert len(probs) == len(ge.BULGE["spots"]) and all("旧拟合弧" in m for m in probs), probs
    assert all("没读回" in m for m in ge.bulge_probe_problems(probes, {}))
    # 探针不灵（pyaedt 回 False、oEditor 抛错）：失败信息必须原样带出每点的原始返回
    broken = {f"{p['id']}:{k}": {"xyz_um": p[k] + [0.0], "raw_pyaedt": "False",
                                 "error_oeditor": "com_error('GetBodyNamesByPosition')", "bodies": None}
              for p in probes for k in ("inside", "bulge")}
    msgs = ge.bulge_probe_problems(probes, broken)
    assert len(msgs) == len(probes) and all("raw_pyaedt=False" in m and "error_oeditor=com_error" in m
                                            for m in msgs), msgs


def test_live_netlist_nobridge():
    """不建桥：rc 0、新入口、74 倒角（含 A/B）全部到位、Eigenmode+RLC、无 JJ/辐射、对象 58、
    save_project 成功、3 个 Q 片金属 + 三个盒子的 AEDT 包围盒 = 旧路径期望、
    u0/u1 Cbit 负片三处是网表直边（非旧拟合弧鼓包）。"""
    _need_live()
    r = _run(False)
    _assert_common(r)
    rb = r["rb"]
    assert (rb.get("n_objects"), rb.get("n_solids"), rb.get("n_sheets")) == (
        ah.U10_AEDT_OBJECTS_NOBRIDGE, ah.U10_AEDT_SOLIDS_NOBRIDGE, ah.U10_AEDT_SHEETS_NOBRIDGE), rb
    assert not rb.get("ab_objects")


def test_live_netlist_bridges():
    """建桥：同上，另 AB_ = 3×571（post 1142 + plate 571），对象 1771 = 1145 实体 + 626 面。"""
    _need_live(); _bridges_on()
    r = _run(True)
    _assert_common(r)
    rb = r["rb"]
    ab = rb.get("ab_objects") or []
    assert sum("_post" in n for n in ab) == 2 * ah.U10_BRIDGE_TOTAL, len(ab)
    assert sum("_plate" in n for n in ab) == ah.U10_BRIDGE_TOTAL, len(ab)
    assert (rb.get("n_objects"), rb.get("n_solids"), rb.get("n_sheets")) == (
        ah.U10_AEDT_OBJECTS_BRIDGES, ah.U10_AEDT_SOLIDS_BRIDGES, ah.U10_AEDT_SHEETS_BRIDGES), rb


if __name__ == "__main__":
    run_as_script(globals(), "步骤 2 新渲染路径（--netlist）联机验收（QSIM8_RUN_AEDT=1）")
