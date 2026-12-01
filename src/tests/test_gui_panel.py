# -*- coding: utf-8 -*-
"""GUI 建模助手（``out/panel.py``）模块层纯函数测试。

不创建 Tk、不连 AEDT、不写受跟踪网表；所有落盘都在 ``tempfile`` 里。
用 importlib 从静态脚本加载模块，证明这些逻辑在裸 ``out/`` 布局下也能单测。

用法（仓库根目录）::

    PYTHONPATH=projects;. .venv\\Scripts\\python.exe projects/Qaotu/src/tests/test_gui_panel.py
"""
from __future__ import annotations

import importlib.util
import json
import math
import tempfile
from pathlib import Path

from Qaotu.src.tests.arch_hooks import run_as_script

PANEL = Path(__file__).resolve().parents[1] / "out" / "panel.py"


def _panel():
    spec = importlib.util.spec_from_file_location("qaotu_panel_under_test", PANEL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


P = _panel()


# ------------------------------------------------------------------ 合成网表
def _synth_netlist(units=3, coupling=(200.0, 210.0, 220.0),
                   lengths=(4.2, 4.1, 4.0), extra_mm=0.5,
                   bridges=(3, 4, 5), n_ports=2, features=6,
                   n_stubs=4, l_bus=30000.0, pitch_um=2262.742) -> dict:
    """按装配层的臂长公式造一份最小网表（用于摘要与核对）。"""
    instances = [{
        "name": "pf", "kind": "purcell_filter", "chip": "C_chip",
        "L_bus_um": l_bus, "L_ext_um": 4200.0, "n_stubs": n_stubs,
        "L1_um": 11280.0, "L2_um": 11280.0, "L3_um": 11280.0,
        "L4_um": 11280.0, "stub_offset_um": 4000.0, "w_um": 10.0,
        "gap_bus_um": 5.0, "w_stub_um": 20.0, "gap_stub_um": 3.0,
        "d_um": 100.0, "R_um": 50.0,
    }]
    n_arms, pitch_mm, fillet_mm, first_gap_mm = 4, 0.05, 0.025, 0.1
    total_vertical = first_gap_mm + (n_arms - 1) * pitch_mm
    corner_loss = 2.0 * n_arms * fillet_mm * (2.0 - math.pi / 2.0)
    for i in range(units):
        target_mm = lengths[i] - extra_mm
        arm_mm = ((target_mm - coupling[i] / 1000.0 - total_vertical
                   + corner_loss) / n_arms)
        instances.append({
            "name": f"u{i}_res", "kind": "meander_hanger", "chip": "C_chip",
            "coupling_length_um": float(coupling[i]),
            "arm_length_um": arm_mm * 1000.0,
            "n_arms": n_arms, "pitch_um": pitch_mm * 1000.0,
            "fillet_um": fillet_mm * 1000.0,
            "first_turn_gap_um": first_gap_mm * 1000.0,
        })
    return {
        "format": "qaotu-netlist", "version": 1,
        "meta": {"n_units": units, "units": "um"},
        "units": {"length": "um"},
        "instances": instances,
        "chips": {"C_chip": {"ground_plan_um": [-1000, -500, 1000, 500]},
                  "Q_chip": {"ground_plan_um": [-500, -400, 500, 400]}},
        "bridges": {"seeds": [{"n": n} for n in bridges]},
        "ports": [{"name": f"p{i}"} for i in range(n_ports)],
        "features": [{"i": i} for i in range(features)],
        "merged_etches": [{"status": "ok",
                           "merged_surfaces": [{"i": 0}, {"i": 1}]}],
        "derived": {"pitch_um": pitch_um},
    }


def _state(units=3, coupling=(200.0, 210.0, 220.0),
           lengths=(4.2, 4.1, 4.0), pitch_mm=2.262742,
           n_stubs=4, l_bus="30000um", targets=(7.0, 7.2, 7.4)):
    return {
        "units": units, "pitch_mm": pitch_mm, "pf_n_stubs": n_stubs,
        "pf_l_bus": l_bus, "res_lengths_mm": list(lengths),
        "coupling_um": list(coupling), "target_freqs": list(targets),
        "sim_freqs": [None] * units,
    }


# ------------------------------------------------------------------ 摘要 / 一致性
def test_summarize_netlist_reads_counts_and_pf():
    net = _synth_netlist()
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "u3_netlist.json"
        path.write_text(json.dumps(net), encoding="utf-8")
        s = P.summarize_netlist(path)
        assert s["ok"] is True, s
        assert s["units"] == 3
        assert s["instances"] == 4
        assert s["ports"] == 2
        assert s["bridges"] == 12
        assert s["bridge_seeds"] == 3
        assert s["features"] == 6
        assert s["merged_surfaces"] == 2
        assert s["pf"]["L_bus_um"] == 30000.0
        assert s["pf"]["n_stubs"] == 4
        assert s["pf"]["R_um"] == 50.0
        assert len(s["per_unit"]) == 3
        assert s["per_unit"][1]["coupling_um"] == 210.0
        assert len(s["sha256"]) == 64


def test_summarize_netlist_degrades_on_bad_file():
    with tempfile.TemporaryDirectory() as td:
        bad = Path(td) / "bad_netlist.json"
        bad.write_text("{not json", encoding="utf-8")
        s = P.summarize_netlist(bad)
        assert s["ok"] is False and s["error"]
        missing = P.summarize_netlist(Path(td) / "missing.json")
        assert missing["ok"] is False and missing["error"]


def test_consistency_diffs_counts_units_pitch_pf_and_coupling():
    net = _synth_netlist()
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "u3_netlist.json"
        path.write_text(json.dumps(net), encoding="utf-8")
        summary = P.summarize_netlist(path)

        diffs = P.consistency_diffs(_state(), summary)
        assert diffs == [], diffs

        st = _state(coupling=(200.0, 999.0, 220.0))
        diffs = P.consistency_diffs(st, summary)
        assert len(diffs) == 1 and "u1" in diffs[0], diffs

        st = _state(pitch_mm=9.999, n_stubs=2, l_bus="1um")
        assert len(P.consistency_diffs(st, summary)) == 3


def test_netlist_hints_and_contract():
    summary = P.summarize_netlist(_synth_netlist())
    hints = P.netlist_hints(
        summary, {"bridges": False, "ports": True, "solve": False})
    assert len(hints) == 1 and "桥" in hints[0], hints

    hints = P.netlist_hints(
        summary, {"bridges": False, "ports": False, "solve": True})
    assert len(hints) == 2, hints

    problems = P.netlist_contract_problems(_synth_netlist())
    assert problems is not None and any("splice" in p for p in problems)
    assert P.netlist_contract_problems("not a dict") is None
    lines = P.format_hints(summary, {"bridges": True, "ports": True,
                                     "solve": False}, [])
    assert "合同：通过" in "\n".join(lines)


# ------------------------------------------------------------------ 批量填
def test_parse_column_handles_separators_comments_and_index():
    rows = P.parse_column("200\n210\n# 注释\nu2: 230um\n", 3, P._um_from)
    assert [r["value"] for r in rows["rows"]] == [200.0, 210.0, 230.0]
    assert rows["ok"] is True, rows

    rows = P.parse_column("200, 210\t220", 3, P._um_from)
    assert [r["value"] for r in rows["rows"]] == [200.0, 210.0, 220.0]

    rows = P.parse_column("4.2mm\n4200um", 2, P._length_mm_from)
    assert [round(r["value"], 9) for r in rows["rows"]] == [4.2, 4.2]


def test_parse_column_reports_each_bad_row():
    rows = P.parse_column("200\nabc\n0\nu5: 210", 3, P._um_from)
    assert rows["ok"] is False
    assert len(rows["errors"]) == 3, rows
    bad = [r for r in rows["rows"] if not r["ok"]]
    assert len(bad) == 2, rows
    assert all(r["reason"] for r in bad), rows


def test_fill_series_uniform_and_linear():
    assert P.fill_series(3, 200) == [200.0, 200.0, 200.0]
    assert P.fill_series(3, 100, 300) == [100.0, 200.0, 300.0]
    assert P.fill_series(1, 200) == [200.0]
    assert P.fill_series(0, 200) == []
    try:
        P.fill_series(3, 100, 300, step=0)
    except ValueError:
        pass
    else:
        raise AssertionError("step=0 应报错")


# ------------------------------------------------------------------ 扫参回填 / 撤销
def test_merge_sweep_choices_counts_and_clears_sim():
    st = _state()
    st["sim_freqs"] = [7.1, 7.2, 7.3]
    new, info = P.merge_sweep_choices(st, [210.0, 230.0, None],
                                      [4.3, 4.4, None])
    assert new["coupling_um"] == [210.0, 230.0, 220.0]
    assert new["res_lengths_mm"] == [4.3, 4.4, 4.0]
    assert new["sim_freqs"] == [None, None, None]
    assert info["couplings"] == 2
    assert info["lengths"] == 2
    assert info["from_sweep"] == 2
    assert info["partial"] == 0
    assert info["kept"] == 1
    assert st["coupling_um"] == [200.0, 210.0, 220.0]  # 不改输入


def test_undo_snapshot_roundtrip_and_bad_file():
    st = _state()
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "panel_undo.json"
        P.save_undo(path, st, now="2026-12-01 12:00")
        saved = P.load_undo(path)
        assert saved["state"]["res_lengths_mm"] == [4.2, 4.1, 4.0]
        assert saved["units"] == 3
        assert "2026-12-01" in P.undo_label(saved)

        path.write_text("{broken", encoding="utf-8")
        assert P.load_undo(path) is None
        assert P.load_undo(Path(td) / "missing.json") is None


# ------------------------------------------------------------------ 建模选项
def test_normalize_build_snapshot_tolerates_legacy_and_bad_types():
    raw = {"no_fillet": "yes", "fillet_after": False, "arc": True,
           "fillet_um": "1.5", "port": "abc", "bridges": 1,
           "aedt_version": 2023, "machine": None,
           "keep_etch": 0, "substrate": "false"}
    opts = P._normalize_build_snapshot(raw)
    assert opts["no_fillet"] is True
    assert opts["port"] == P.DEFAULT_BUILD["port"]
    assert opts["bridges"] is True
    assert opts["keep_etch"] is False
    assert opts["substrate"] is False
    assert opts["aedt_version"] == "2023"
    assert opts["machine"] == ""
    assert opts["nonmodel"] is False              # 旧快照没有该键
    assert "arc" not in opts and "fillet_um" not in opts
    assert P._normalize_build_snapshot({"nonmodel": "yes"})["nonmodel"] is True
    assert P._normalize_build_snapshot({"nonmodel": 0})["nonmodel"] is False


def test_build_state_persists_nonmodel():
    """nonmodel 写进建模选项快照；旧快照缺键时按 False。"""
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "panel_build_state.json"
        P.save_build_state(path, dict(P.DEFAULT_BUILD, nonmodel=True))
        assert P.load_build_state(path)["nonmodel"] is True
        path.write_text(json.dumps({"options": {"keep_etch": True}}),
                        encoding="utf-8")
        assert P.load_build_state(path)["nonmodel"] is False


def test_build_presets_are_distinct_and_apply():
    names = list(P.BUILD_PRESETS)
    assert "正式建模" in names and "快速冒烟" in names and "只建金属+地" in names
    fast = P.BUILD_PRESETS["快速冒烟"]
    metal = P.BUILD_PRESETS["只建金属+地"]
    assert fast != metal
    assert fast["solve"] is False and fast["bridges"] is False
    assert metal["substrate"] is False and metal["airbox"] is False
    opts = P.apply_build_preset("快速冒烟")
    assert opts["solve"] is False and opts["bridges"] is False
    assert opts["fresh"] is True
    opts = P.apply_build_preset("自定义", {"solve": True})
    assert opts["solve"] is True


# ------------------------------------------------------------------ 命令拼装
def test_build_cmd_new_flags_and_no_dead_flags():
    opts = dict(P.DEFAULT_BUILD, json="u10_netlist.json", solve=True,
                eigen_min_ghz=5.5, eigen_modes=12, eigen_passes=77,
                eigen_delta=0.5, port_termination="impedance",
                port_ohm=75.0)
    cmd = P.build_cmd(opts)
    for flag in ("--eigen-min-ghz", "--eigen-modes", "--eigen-passes",
                 "--eigen-delta", "--port-termination", "--port-ohm"):
        assert flag in cmd, flag
    assert cmd[cmd.index("--eigen-modes") + 1] == "12"
    assert cmd[cmd.index("--port-ohm") + 1] == "75"
    for dead in ("--arc", "--fillet-um", "--fillet-after-unite"):
        assert dead not in cmd, dead

    off = P.build_cmd(dict(opts, solve=False))
    for flag in ("--eigen-min-ghz", "--eigen-modes", "--port-ohm",
                 "--port-termination", "--solve"):
        assert flag not in off, flag
    assert "--ports" in off  # 端口与求解分开

    assert "--no-fillet" in P.build_cmd(dict(P.DEFAULT_BUILD, json="x",
                                             no_fillet=True))
    assert "--no-fillet" not in P.build_cmd(dict(P.DEFAULT_BUILD, json="x"))

    # 负片 non-model 默认关闭，只有勾选才发 --gap-nonmodel。
    assert "--gap-nonmodel" not in P.build_cmd(dict(P.DEFAULT_BUILD, json="x"))
    assert "--gap-nonmodel" in P.build_cmd(
        dict(P.DEFAULT_BUILD, json="x", nonmodel=True))


def test_preflight_cmds_order_and_flags():
    opts = dict(P.DEFAULT_BUILD, json="u10_netlist.json", ports=True,
                bridges=True, solve=True, no_fillet=True)
    cmds = P.preflight_cmds(opts)
    assert len(cmds) == 2
    (check_cmd, check_title), (dry_cmd, dry_title) = cmds
    assert "--check" in check_cmd and "--dry-run" not in check_cmd
    assert "--dry-run" in dry_cmd
    assert "--ports" in dry_cmd and "--bridges" in dry_cmd
    assert "--no-fillet" in dry_cmd
    assert "--solve" not in dry_cmd
    assert "合同" in check_title and "计划" in dry_title


def test_sample_export_cmd_keeps_cli_designs():
    for design in ("sample", "swapped", "transmon", "pf_only"):
        out = Path("scratch") / f"{design}_netlist.json"
        cmd = P.sample_export_cmd(design, out)
        assert "export" in cmd
        assert cmd[cmd.index("--design") + 1] == design
        assert cmd[cmd.index("--out") + 1] == str(out)


def test_model_dropdown_only_array_and_pf():
    """页①模型下拉只剩 阵列 / PF；固定样片入口不再暴露。"""
    assert set(P.SAMPLE_DESIGNS) == {"array", "pf"}
    assert P.SAMPLE_DESIGNS["array"] == "阵列"
    assert P.SAMPLE_DESIGNS["pf"] == "PF"
    assert P.SAMPLE_FILES["pf"] == "pf_only_netlist.json"


def test_pf_params_defaults_come_from_spec():
    from Qaotu.src import spec

    pf = P.default_pf_params()
    assert pf["n_stubs"] in (2, 4)
    for key in P.PF_LENGTH_KEYS:
        assert pf[key].endswith("um"), (key, pf[key])
        assert P.pf_param_errors({key: pf[key]}) == [], key
    assert P._um_from(pf["L_bus"]) == P._um_from(spec.PF_OPTS["L_bus"])
    assert P._um_from(pf["w_stub"]) == P._um_from(spec.PF_OPTS["w_stub"])


def test_pf_param_validation_and_normalization():
    errors = P.pf_param_errors({"n_stubs": 3, "w_stub": "-1um", "d": "abc"})
    assert len(errors) == 3, errors
    assert any("n_stubs" in e for e in errors)
    assert any("w_stub" in e for e in errors)
    assert any("d" in e for e in errors)
    assert P.pf_param_errors({"n_stubs": 2, "L_bus": "4000um"}) == []

    pf = P.normalize_pf_params({"n_stubs": 2, "L_bus": "4mm",
                                "w_stub": "25um"})
    assert pf["n_stubs"] == 2
    assert pf["L_bus"] == "4000um"
    assert pf["w_stub"] == "25um"

    bad = P.normalize_pf_params({"n_stubs": 7, "L_bus": "-3um"})
    assert bad["n_stubs"] in (2, 4)
    assert P._um_from(bad["L_bus"]) > 0


def test_model_and_pf_params_persist_in_state():
    with tempfile.TemporaryDirectory() as td:
        saved_file = P.STATE_FILE
        P.STATE_FILE = Path(td) / "panel_state.json"
        try:
            st = P._normalize(dict(P.BUILTIN_STATE, model="pf",
                                   pf_params={"n_stubs": 2,
                                              "L_bus": "4000um",
                                              "w_stub": "25um"}))
            P.save_state(st)
            loaded = P.load_state()
        finally:
            P.STATE_FILE = saved_file
    assert loaded["model"] == "pf"
    assert loaded["pf_params"]["n_stubs"] == 2
    assert P._um_from(loaded["pf_params"]["L_bus"]) == 4000
    assert P._um_from(loaded["pf_params"]["w_stub"]) == 25


def test_export_cmd_carries_pf_override():
    st = P._normalize(_state(n_stubs=2, l_bus="4000um"))
    out = Path("scratch") / "u3_netlist.json"
    pf_json = Path("scratch") / "panel_pf_params.json"
    cmd = P.export_cmd(st, False, out, pf_json)
    assert cmd[cmd.index("--pf-json") + 1] == str(pf_json)
    assert cmd[cmd.index("--n") + 1] == "2"
    assert cmd[cmd.index("--lbus") + 1] == "4000um"
    assert cmd[cmd.index("--units") + 1] == "3"
    assert "--pf-json" not in P.export_cmd(st, False, out)


def test_pf_export_cmd_uses_pf_only_and_override():
    out = Path("scratch") / "pf_only_netlist.json"
    pf_json = Path("scratch") / "panel_pf_params.json"
    cmd = P.pf_export_cmd(out, pf_json)
    assert cmd[cmd.index("--design") + 1] == "pf_only"
    assert cmd[cmd.index("--pf-json") + 1] == str(pf_json)
    assert cmd[cmd.index("--out") + 1] == str(out)
    assert "--pf-json" not in P.pf_export_cmd(out)


def test_apply_pf_params_syncs_array_n_and_lbus():
    st = P._normalize(_state(n_stubs=4, l_bus="30000um"))
    pf = P.normalize_pf_params({"n_stubs": 2, "L_bus": "4000um",
                                "w_stub": "25um"})
    new = P.apply_pf_params_to_array(st, pf)
    assert new["pf_n_stubs"] == 2
    assert new["pf_l_bus"] == "4000um"
    assert new["pf_params"]["w_stub"] == "25um"
    cmd = P.export_cmd(new, False, Path("scratch") / "u3_netlist.json",
                       Path("scratch") / "panel_pf_params.json")
    assert cmd[cmd.index("--n") + 1] == "2"
    assert cmd[cmd.index("--lbus") + 1] == "4000um"


def test_write_pf_override_roundtrip_and_failure():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "panel_pf_params.json"
        assert P.write_pf_override({"n_stubs": 2}, path) == str(path)
        assert json.loads(path.read_text(encoding="utf-8"))["n_stubs"] == 2
        bad = Path(td) / "missing_dir" / "panel_pf_params.json"
        assert P.write_pf_override({"n_stubs": 2}, bad) is None


# ------------------------------------------------------------------ 导出一致性
def _freq_of(lengths=(4.2, 4.1, 4.0), targets=(7.0, 7.2, 7.4)):
    table = {round(float(l), 3): float(f) for l, f in zip(lengths, targets)}
    return lambda mm: table.get(round(float(mm), 3), 9.9)


def test_compare_export_ok_and_mismatches():
    net = _synth_netlist()
    st = _state()
    res = P.compare_export(st, net, extra_mm=0.5, freq_fn=_freq_of())
    assert res["ok"] is True, res["mismatches"]
    assert len(res["rows"]) == 3
    assert all(r["ok"] for r in res["rows"])

    bad = _synth_netlist(coupling=(200.0, 999.0, 220.0))
    res = P.compare_export(st, bad, extra_mm=0.5, freq_fn=_freq_of())
    assert res["ok"] is False
    assert any("u1" in m and "耦合" in m for m in res["mismatches"])

    bad = _synth_netlist()
    for inst in bad["instances"]:
        if inst["name"] == "u2_res":
            inst["arm_length_um"] += 1.0
    res = P.compare_export(st, bad, extra_mm=0.5, freq_fn=_freq_of())
    assert any("u2" in m and "腔长" in m for m in res["mismatches"])

    short = _synth_netlist(units=2)
    res = P.compare_export(st, short, extra_mm=0.5, freq_fn=_freq_of())
    assert any("缺少" in m for m in res["mismatches"])


def test_export_check_block_marks_rows_and_names_unit():
    net = _synth_netlist()
    st = _state()
    good = P.compare_export(st, net, extra_mm=0.5, freq_fn=_freq_of())
    summary = P.summarize_netlist(net)
    text = P.format_export_check(good, "u3_netlist.json",
                                 P.format_pf_params(summary))
    assert "u3_netlist.json" in text and "✓" in text and "一致" in text
    for key in ("L_bus", "L_ext", "n_stubs", "L1..L4", "stub_offset",
                "gap_bus", "w_stub", "gap_stub"):
        assert key in text, key

    bad = _synth_netlist(coupling=(200.0, 999.0, 220.0))
    res = P.compare_export(st, bad, extra_mm=0.5, freq_fn=_freq_of())
    text = P.format_export_check(res, "u3_netlist.json")
    assert "u1" in text and "设计" in text and "网表" in text


# ------------------------------------------------------------------ 建模后核对
def test_dry_run_and_build_log_parsers():
    dry = ("[render] 离线：100 张构造片，unite 25 步，"
           "倒角目标 {'ground_C_chip': 82}，端口 2，桥 571 座"
           "（57 颗种子）。未连 AEDT")
    exp = P.parse_dry_run_summary(dry)
    assert exp == {"sheets": 100, "unite_steps": 25, "fillet_targets": 82,
                   "ports": 2, "bridges": 571, "bridge_seeds": 57}
    assert P.parse_dry_run_summary("没有这一行") is None

    log = "\n".join([
        "[check] netlist ok: 41 instances",
        "[render] 构造 100 张（合并负片 10，复制 36 张，弧面 50 张），用时 1.0s",
        "[perf] unite               1.0s  steps=25 calls=4 failed=0",
        "[perf] fillet              1.0s  targets=82 calls=14 done=82 failed=0",
        "[perf] ports               0.1s  made=2",
        "[perf] bridges             1.0s  built=571 expected=571",
    ])
    act = P.parse_build_log(log)
    assert act["instances"] == 41
    assert act["sheets"] == 100
    assert act["unite_steps"] == 25
    assert act["fillet_targets"] == 82
    assert act["ports"] == 2
    assert act["bridges"] == 571


def test_compare_build_warns_on_mismatch_only():
    expected = {"sheets": 100, "unite_steps": 25, "fillet_targets": 82,
                "ports": 2, "bridges": 571, "bridge_seeds": 57}
    actual = {"sheets": 99, "unite_steps": 25, "fillet_targets": 82,
              "ports": 2, "bridges": 570, "instances": 41}
    res = P.compare_build(expected, actual)
    assert res["ok"] is False
    assert len(res["mismatches"]) == 2
    assert len(res["rows"]) == 5
    text = P.format_build_check(res, "u10_netlist.json")
    assert "构造片" in text and "桥" in text and "预期" in text
    assert text.count("✗") == 2


def test_check_model_summary_parser():
    text = ("对象总数: 1771\n按前缀统计:\n"
            "  AB            570 个   例: AB_a\n"
            "  ground          2 个   例: ground_C_chip\n")
    s = P.parse_check_model_summary(text)
    assert s["objects"] == 1771
    assert s["prefixes"]["AB"] == 570


def test_report_path_and_append_are_local():
    with tempfile.TemporaryDirectory() as td:
        netlist = Path(td) / "u10_netlist.json"
        netlist.write_text("{}", encoding="utf-8")
        report = P.report_path_for(netlist)
        assert report.name == "u10_netlist_report.txt"
        P.append_report(netlist, "第一块")
        P.append_report(netlist, "第二块")
        text = report.read_text(encoding="utf-8")
        assert "第一块" in text and "第二块" in text


if __name__ == "__main__":
    run_as_script(globals())
