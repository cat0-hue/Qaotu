# -*- coding: utf-8 -*-
"""换比特结构门禁：u0_unit 换成上游 ``TransmonStar``，改名 ``u0_star``。

这条比 ``test_swap_components`` 更进一步：换的是**外来组件类**（上游
qiskit_metal），且组件名不再符合 ``u{i}_unit``。装配层用
``metadata["qaotu"]`` 声明它仍是 unit 0 的 flip_unit，导出端按声明收录。
导出与渲染都不按名字分支。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_swap_qubit.py
"""
from __future__ import annotations

import Qaotu.src.tests.arch_hooks as _ah
from Qaotu.src.exporters import netlist as NL
from Qaotu.src.tests.arch_hooks import run_as_script

BH = _ah.load_build_hfss()
STRICT_CLEARANCE_UM = 1.0


def _data():
    return _ah.skip_if_missing(
        lambda: _ah.export_transmon_swap_netlist(flip_primitives=False))


def test_transmon_swap_uses_same_exporter():
    data = _data()
    fn = getattr(__import__(
        "Qaotu.src.exporters.export_ir", fromlist=["x"]), "export_transmon_swap_netlist")
    _ah.assert_uses_export_netlist(fn, "export_transmon_swap_netlist")
    assert NL.check_netlist_contract(data) == []


def test_transmon_swap_passes_render_contract():
    data = _data()
    assert BH.check_netlist(data) == []
    plan = _ah.plan_netlist(data)
    _ah.assert_render_order(plan)
    assert plan["fillet"]["mode"] == "feature_classes"
    assert plan["bridges"]["mode"] == "seed_duplicate_along_line"


def test_u0_star_is_exported_by_declaration():
    data = _data()
    inst = {i["name"]: i for i in data["instances"]}
    assert len(data["instances"]) == 41
    assert "u0_star" in inst and "u0_unit" not in inst
    unit = inst["u0_star"]
    # kind 来自装配声明；几何来自 TransmonStar 的 qgeometry。
    assert unit["kind"] == "flip_unit"
    assert unit["etch_group"] == "etch_Q_chip_u0"
    rows = [c["row"] for c in unit["local_contours"]]
    assert rows == ["star", "star_etch"], rows
    assert unit["chip"] == "Q_chip"


def test_differently_named_component_is_not_dropped():
    """改名不足以让组件消失：声明在，网表就在，合同仍通过。"""
    data = _data()
    inst = {i["name"]: i for i in data["instances"]}
    assert "u0_star" in inst
    assert "u0_unit" not in inst
    assert any(c["row"] == "star_etch"
               for c in inst["u0_star"]["local_contours"])
    assert NL.check_netlist_contract(data) == []


def test_flip_unit_special_paths_under_star():
    data = _data()
    unit = {i["name"]: i for i in data["instances"]}["u0_star"]
    assert unit["layer"] == "Q"
    assert unit["z_um"] == data["chips"]["Q_chip"]["z_um"]

    # replica：星形与 FlipUnit 不同构，u0 自成一桶被跳过，组里只剩 u1..u9。
    members = [m for g in (data.get("replica_groups") or [])
               for m in g["members"]]
    assert "u0_star" not in members
    assert members and all(m.endswith("_unit") for m in members)

    # unite：q_layer 不入组，任何 pair 都不含 u0_star。
    flat = {x for pair in BH.unite_steps(data) for x in pair}
    assert "u0_star" not in flat
    groups = [g for g in (data.get("splice") or {}).get("merge_groups") or []]
    assert "u0_unit" not in {m for g in groups for m in (g.get("order") or [])}

    # 合并负片：u0 组仍然合并，provenance 含星形刻蚀。
    g0 = [g for g in data.get("merged_etches") or []
          if g["group"] == "etch_Q_chip_u0"]
    assert len(g0) == 1 and g0[0]["status"] == "ok"
    assert any("star_etch" in p for p in g0[0]["provenance"])


def test_transmon_swap_clearance_and_offline_render():
    data = _data()
    assert _ah.minimum_clearance_um(data) > STRICT_CLEARANCE_UM
    summary = BH.render_netlist(data)
    assert summary["live"] is False
    assert summary["failures"] == []
    assert summary["n_sheets"] > 0
    assert summary["fillet_targets"] == {"ground_C_chip": 122}
    assert summary["n_bridge_seeds"] == 57


def test_new_kind_component_uses_generic_polygon_path():
    """未内置的 kind：只要组件声明了 ``metadata['qaotu']``，导出/渲染都不改。"""
    from Qaotu.src.designs.assemble import build_sample
    from Qaotu.src.exporters import export_ir
    from Qaotu.src.qlibrary.qubit_moat import QubitMoat

    design = build_sample()
    probe = QubitMoat(design, "probe", options=dict(
        radius="20um", chip="Q_chip", pos_x="1.2mm", pos_y="0.6mm",
        orientation="0"))
    # 装配层的声明是唯一入口；kind 不在导出端的任何清单里。
    probe.metadata["qaotu"] = {"kind": "probe_probe", "unit": 0}

    data = export_ir.export_netlist(design, bridges=False)
    inst = {i["name"]: i for i in data["instances"]}
    assert "probe" in inst, sorted(inst)
    assert inst["probe"]["kind"] == "probe_probe"
    assert inst["probe"]["local_contours"]
    assert inst["probe"]["etch_group"] == "etch_Q_chip_u0"
    assert NL.check_netlist_contract(data) == []
    assert BH.check_netlist(data) == []
    summary = BH.render_netlist(data)
    assert summary["live"] is False
    assert summary["failures"] == []
    assert summary["n_sheets"] > 0


def _probe(design):
    from Qaotu.src.qlibrary.qubit_moat import QubitMoat

    return QubitMoat(design, "probe", options=dict(
        radius="20um", chip="Q_chip", pos_x="1.2mm", pos_y="0.6mm",
        orientation="0"))


def test_new_kind_can_declare_features():
    """新 kind 自带倒角特征：导出端只做坐标变换，不认 kind。"""
    from Qaotu.src.designs.assemble import build_sample
    from Qaotu.src.exporters import export_ir

    design = build_sample()
    probe = _probe(design)
    probe.metadata["qaotu"] = {
        "kind": "probe_probe",
        "unit": 0,
        "features": [{"class": "res_shorted_end_ground", "xy": [20.0, 0.0]}],
    }

    data = export_ir.export_netlist(design, bridges=False)
    feats = [f for f in data["features"] if f.get("owner") == "probe"]
    assert len(feats) == 1, feats
    assert feats[0]["class"] == "res_shorted_end_ground"
    assert feats[0]["xy"] == [1220.0, 600.0], feats[0]["xy"]
    assert NL.check_netlist_contract(data) == []
    assert BH.check_netlist(data) == []


def test_new_kind_can_declare_ports():
    """新 kind 自带端口公式：渲染端按实例帧解析，不认 kind。"""
    from Qaotu.src.designs.assemble import build_sample
    from Qaotu.src.exporters import export_ir

    design = build_sample()
    probe = _probe(design)
    probe.metadata["qaotu"] = {
        "kind": "probe_probe",
        "unit": 0,
        "ports": [{"name": "Port_probe", "pin": "probe", "z0_ohm": 50.0,
                   "formula": {"x_end_um": 20.0, "y_um": 0.0,
                               "width_um": 20.0, "gap_um": 5.0,
                               "orientation": 1}}],
    }

    data = export_ir.export_netlist(design, bridges=False)
    port = next(p for p in data["ports"] if p["name"] == "Port_probe")
    assert port["attach"] == "probe.probe"
    assert port["chip"] == "Q_chip"
    assert port["formula"]["x_end_um"] == 20.0

    resolved = {p["name"]: p for p in BH.netlist_ports(data)}
    assert resolved["Port_probe"]["quad"] == [
        [1220.0, 590.0], [1225.0, 590.0], [1225.0, 610.0], [1220.0, 610.0]]
    assert resolved["Port_probe"]["intline"] == {
        "start": [1220.0, 600.0], "end": [1225.0, 600.0]}
    assert NL.check_netlist_contract(data) == []
    assert BH.check_netlist(data) == []


if __name__ == "__main__":
    run_as_script(globals())
