# -*- coding: utf-8 -*-
"""换比特结构门禁：u0_unit 换成上游 ``TransmonStar``，导出/渲染不改。

这条比 ``test_swap_components`` 更进一步：换的是**外来组件类**（上游
qiskit_metal），不是 Qaotu 自己的类。装配改了（``build_transmon_swap``），
导出端与渲染端应当仍然工作。

已知缺口（本测试显式钉住）：导出端按 ``u{i}_unit`` / ``u{i}_cbit`` /
``u{i}_moat`` 名字枚举，不同名的 ``u0_star`` 会被静默忽略。等 P3/P4 把枚举
改成按组件声明后，把最后一条用例翻过来。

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
    return _ah.skip_if_missing(_ah.export_transmon_swap_netlist)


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


def test_u0_unit_is_now_a_star_and_still_exported():
    data = _data()
    inst = {i["name"]: i for i in data["instances"]}
    assert len(data["instances"]) == 41
    assert "u0_unit" in inst
    unit = inst["u0_unit"]
    # 导出端按名字给 kind；几何来自 TransmonStar 的 qgeometry。
    assert unit["kind"] == "flip_unit"
    rows = [c["row"] for c in unit["local_contours"]]
    assert rows == ["star", "star_etch"], rows
    assert unit["chip"] == "Q_chip"


def test_unnamed_component_is_silently_dropped_for_now():
    """现状缺口：不同名的同款组件不会进网表，也没有合同错误。"""
    data = _data()
    names = {i["name"] for i in data["instances"]}
    assert "u0_star" not in names
    assert NL.check_netlist_contract(data) == []


def test_flip_unit_special_paths_under_star():
    data = _data()
    unit = {i["name"]: i for i in data["instances"]}["u0_unit"]
    assert unit["layer"] == "Q"
    assert unit["z_um"] == data["chips"]["Q_chip"]["z_um"]

    # replica：星形与 FlipUnit 不同构，u0 自成一桶被跳过，组里只剩 u1..u9。
    members = [m for g in (data.get("replica_groups") or [])
               for m in g["members"]]
    assert "u0_unit" not in members
    assert members and all(m.endswith("_unit") for m in members)

    # unite：q_layer 不入组，任何 pair 都不含 u0_unit。
    flat = {x for pair in BH.unite_steps(data) for x in pair}
    assert "u0_unit" not in flat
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
    assert summary["fillet_targets"] == {"ground_C_chip": 82}
    assert summary["n_bridge_seeds"] == 57


if __name__ == "__main__":
    run_as_script(globals())
