# -*- coding: utf-8 -*-
"""只建 PF 门禁：一个 PurcellFilter、没有单元、芯片只留 C_chip。

设计里没有任何 MeanderHanger / Cbit / FlipUnit / Moat，所以导出的网表
只有 1 个实例、0 个单元、空 connections；桥只来自 PF 总线和支节，
禁区为空，倒角特征与端口也只来自 PF。新网表要过两份合同，且离线
``--check`` / ``--dry-run`` 通过；现有三份交付网表相对 ``main`` 不变。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_pf_only.py
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import Qaotu.src.tests.arch_hooks as _ah
from Qaotu.src import spec
from Qaotu.src.exporters import netlist as NL
from Qaotu.src.tests.arch_hooks import run_as_script

BH = _ah.load_build_hfss()
OUT = Path(__file__).resolve().parents[1] / "out"
REPO = Path(__file__).resolve().parents[2]
SCRATCH = OUT / "_verify" / "scratch" / "pf-only"

_DATA = None


def _data():
    global _DATA
    if _DATA is None:
        from Qaotu.src.exporters import export_ir

        _DATA = _ah.skip_if_missing(export_ir.export_pf_only_netlist)
    return _DATA


def test_pf_only_uses_same_exporter():
    from Qaotu.src.exporters import export_ir

    fn = getattr(export_ir, "export_pf_only_netlist")
    _ah.assert_uses_export_netlist(fn, "export_pf_only_netlist")
    data = _data()
    assert NL.check_netlist_contract(data) == []
    assert BH.check_netlist(data) == []


def test_single_pf_instance_on_c_chip_only():
    data = _data()
    assert len(data["instances"]) == 1
    inst = data["instances"][0]
    assert inst["kind"] == "purcell_filter"
    assert inst["name"] == "pf"
    assert inst["chip"] == "C_chip"
    assert list(data["chips"]) == ["C_chip"], list(data["chips"])
    assert data["meta"]["n_units"] == 0
    assert data["meta"]["N"] == 0


def test_ports_and_fillets_come_only_from_pf():
    data = _data()
    assert [p["attach"] for p in data["ports"]] == ["pf.p1", "pf.p2"]
    assert len(data["ports"]) == 2
    # PF 的 4 根支节各 8 个特征点：末端 ground/metal、T 结 A/B、基部 C/D。
    assert len(data["features"]) == 32, len(data["features"])
    assert {f["owner"] for f in data["features"]} == {
        "stub1", "stub2", "stub3", "stub4"}
    assert {f["class"] for f in data["features"]} == {
        "stub_tip_ground", "stub_tip_metal", "pf_metal_AB", "stub_base_gap_CD"}
    assert {f["chip"] for f in data["features"]} == {"C_chip"}
    print(f"[pf-only] features={len(data['features'])} "
          f"classes={sorted({f['class'] for f in data['features']})}")


def test_zero_units_no_connections_or_unit_merge_groups():
    data = _data()
    assert data["connections"] == []
    assert [g["name"] for g in data["splice"]["merge_groups"]] == [
        "pf_metal", "q_layer"]
    assert data["splice"]["n_units"] == 0
    assert NL.check_netlist_contract(data) == []


def test_bridges_only_from_pf():
    data = _data()
    seeds = data["bridges"]["seeds"]
    assert len(seeds) == 7, len(seeds)
    assert {s.get("segment") for s in seeds} == {
        "feed_L", "feed_M", "feed_R", "stub1", "stub2", "stub3", "stub4"}
    assert sum(int(s.get("n") or 0) for s in seeds) == 416
    # 没有谐振器耦合段，禁区为空。
    assert data["bridges"]["keepouts"] == []
    assert data["splice"]["keepouts"] == []


def test_render_dry_run():
    data = _data()
    assert _ah.minimum_clearance_um(data) > 1.0
    summary = BH.render_netlist(data)
    assert summary["live"] is False
    assert summary["failures"] == []
    assert summary["n_sheets"] == 10
    assert summary["fillet_targets"] == {"ground_C_chip": 32}
    assert summary["n_ports"] == 2
    assert summary["n_bridge_seeds"] == 7
    assert summary["n_bridges_expected"] == 416
    assert len(summary["unite_steps"]) == 5


def test_check_and_dry_run_cli():
    data = _data()
    SCRATCH.mkdir(parents=True, exist_ok=True)
    path = SCRATCH / "pf_only_netlist.json"
    from Qaotu.src.exporters import export_ir
    export_ir._write_json(data, path)

    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    build = OUT / "build_hfss.py"

    r = subprocess.run([sys.executable, str(build), "--netlist", str(path),
                        "--check"], cwd=str(REPO), env=env,
                       capture_output=True, text=True, errors="replace")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "netlist ok" in r.stdout, r.stdout + r.stderr

    r = subprocess.run([sys.executable, str(build), "--netlist", str(path),
                        "--dry-run", "--ports", "--bridges"], cwd=str(REPO),
                       env=env, capture_output=True, text=True, errors="replace")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "离线" in r.stdout, r.stdout + r.stderr


def test_pf_opts_override_reaches_instance_fields():
    """pf_opts 覆盖后，网表里 PF 实例的 n_stubs / L_bus / w_stub 确实变了。"""
    from Qaotu.src.exporters import export_ir

    opts = dict(spec.PF_OPTS, n_stubs=2, L_bus="4000um", w_stub="25um")
    data = export_ir.export_pf_only_netlist(pf_opts=opts)
    inst = data["instances"][0]
    assert inst["kind"] == "purcell_filter"
    assert inst["n_stubs"] == 2
    assert inst["L_bus_um"] == 4000.0
    assert inst["w_stub_um"] == 25.0
    assert data["derived"]["L_bus_um"] == 4000.0
    assert NL.check_netlist_contract(data) == []
    assert BH.check_netlist(data) == []


def test_existing_three_deliverables_match_git_main():
    """三份旧网表的 LF 规范化字节与 ``git show main:...`` 逐字节相同。"""
    for name in ("u10_netlist.json", "sample_netlist.json",
                 "swapped_netlist.json"):
        raw = (OUT / name).read_bytes()
        # core.autocrlf=true 时工作区是 CRLF，main 的 blob 是 LF。
        normalized = raw.replace(b"\r\n", b"\n")
        blob = subprocess.run(
            ["git", "show", f"main:src/out/{name}"], cwd=str(REPO),
            capture_output=True)
        assert blob.returncode == 0, blob.stderr.decode(errors="replace")
        assert (hashlib.sha256(normalized).hexdigest()
                == hashlib.sha256(blob.stdout).hexdigest()), name


if __name__ == "__main__":
    run_as_script(globals())
