# -*- coding: utf-8 -*-
"""设备声明合同（v2 P2）：内置预填、strict 校验与负向用例。

默认导出仍 ``version: 1`` 且不含 ``declarations``；显式
``contract_v2=True`` 或组件 ``schema >= 2`` 才写 v2 块。本测试用单腔
小样（构建快）验证声明路径，不依赖 AEDT。

负向用例覆盖：缺锚点（无 bus_host）、双锚点、段式缺配方、重复 slot、
悬空 connection / merge / fillet。错误信息必须带实例名和字段名，不能
静默丢弃。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_declaration_contract.py
"""
from __future__ import annotations

from functools import lru_cache

from qiskit_metal import Dict, draw
from qiskit_metal.qlibrary.core import QComponent

from Qaotu.src.designs.assemble import build_sample
from Qaotu.src.exporters import declarations as D
from Qaotu.src.exporters import export_ir
from Qaotu.src.exporters import netlist as NL
from Qaotu.src.tests.arch_hooks import load_build_hfss, run_as_script

BH = load_build_hfss()


class ProbeTrace(QComponent):
    """测试用段式器件：只给 segments + sheets，不参与任何 kind 分支。"""

    default_options = Dict(chip="C_chip", pos_x="1.2mm", pos_y="0.6mm",
                           orientation="0")
    component_metadata = Dict(short_name="probe_trace")
    TOOLTIP = "declaration-only segment probe"

    def make(self):
        # 占位几何只用于芯片包围盒；网表几何来自 qaotu_segments/sheets。
        geom = draw.Point(0.0, 0.0).buffer(0.001)
        self.add_qgeometry("poly", {"probe_dummy": geom},
                           chip=self.options.chip)

    def qaotu_segments(self):
        return [
            {"type": "line", "p0": [0.0, 0.0], "p1": [20.0, 0.0]},
            {"type": "line", "p0": [20.0, 0.0], "p1": [20.0, 10.0]},
            {"type": "line", "p0": [20.0, 10.0], "p1": [0.0, 10.0]},
            {"type": "line", "p0": [0.0, 10.0], "p1": [0.0, 0.0]},
        ]

    def qaotu_sheets(self, segments):
        return [{"name": "probe_trace", "member": "probe_trace",
                 "subtract": False, "segments": segments}]


@lru_cache(maxsize=1)
def _v2_sample() -> dict:
    return export_ir.export_sample_netlist(write=False, use_cache=False,
                                           contract_v2=True)


@lru_cache(maxsize=1)
def _v1_sample() -> dict:
    return export_ir.export_sample_netlist(write=False, use_cache=False)


def _decl(**over) -> dict:
    base = {
        "schema": 2,
        "label": "probe",
        "role": "unit_member",
        "plane": "C",
        "contributor": "polygon",
        "slot": "probe",
        "order": 9,
        "fit": "shared",
        "etch": {"scope": "chip"},
    }
    base.update(over)
    return base


def test_builtin_declarations_are_prefilled():
    design = build_sample()
    seen = {}
    for name, comp in design.components.items():
        meta = comp.metadata.get("qaotu") or {}
        seen[name] = meta
        assert meta.get("label"), name
        assert meta.get("role") in D.VALID_ROLES, (name, meta.get("role"))
        assert meta.get("plane") in D.VALID_PLANES, (name, meta.get("plane"))
        assert meta.get("contributor") in D.VALID_CONTRIBUTORS, (name, meta)
        assert meta.get("slot"), name
        assert isinstance(meta.get("etch"), dict), name
    assert seen["pf"]["role"] == "bus_host"
    assert seen["u0_res"]["contributor"] == "segments"
    assert seen["u0_cbit"]["contributor"] == "polygon"


def test_old_kind_declaration_normalizes():
    decl = D.normalize({"kind": "cbit", "unit": 0}, "u0_cbit")
    assert decl["label"] == "cbit"
    assert decl["role"] == "unit_member"
    assert decl["plane"] == "C"
    assert decl["contributor"] == "polygon"
    assert decl["slot"] == "cbit"


def test_default_export_stays_v1_without_declarations():
    data = _v1_sample()
    assert data["version"] == 1
    assert "declarations" not in data
    assert "native_sweep" not in data


def test_v2_export_writes_declarations_and_version():
    data = _v2_sample()
    assert data["version"] == 2
    assert data["meta"]["version"] == 2
    block = data["declarations"]
    assert block["schema"] == 2
    inst = block["instances"]
    assert inst["pf"]["role"] == "bus_host"
    assert inst["u0_res"]["contributor"] == "segments"
    assert inst["u0_cbit"]["contributor"] == "polygon"
    assert inst["u0_res"]["unit"] == 0
    assert NL.check_netlist_contract(data) == []


def test_strict_v2_requires_schema_fields():
    decl = {"schema": 2, "label": "probe"}
    errs = D.check_declarations({"probe": decl}, strict=True,
                                instance_names={"probe"})
    joined = "; ".join(errs)
    for field in ("role", "plane", "contributor", "slot", "etch", "fit"):
        assert f"缺 {field}" in joined, (field, errs)


def test_missing_bus_host_anchor_is_rejected():
    decls = {"u0": _decl()}
    errs = D.check_declarations(decls, strict=True, instance_names={"u0"})
    assert any("bus_host" in e for e in errs), errs


def test_two_bus_host_anchors_are_rejected():
    decls = {
        "pf_a": _decl(label="pf_a", role="bus_host", slot="bus"),
        "pf_b": _decl(label="pf_b", role="bus_host", slot="bus2"),
    }
    errs = D.check_declarations(decls, strict=True,
                                instance_names=set(decls))
    assert any("恰好声明一个 role=bus_host" in e and "2" in e for e in errs), errs


def test_segment_contributor_requires_sheets_recipe():
    decl = _decl(contributor="segments")
    errs = D.check_declarations({"probe": decl}, strict=True,
                                instance_names={"probe"})
    assert any("sheets_recipe" in e for e in errs), errs


def test_duplicate_slot_in_same_unit_is_rejected():
    decls = {
        "pf": _decl(label="pf", role="bus_host", slot="bus"),
        "a": _decl(label="a", slot="probe"),
        "b": _decl(label="b", slot="probe"),
    }
    errs = D.check_declarations(decls, strict=True,
                                instance_names=set(decls))
    assert any("slot 'probe'" in e and "重复" in e for e in errs), errs


def test_dangling_connection_target_is_rejected():
    decl = _decl(connections=[{
        "from": "ghost.end", "to": "pf.bus", "rule": "centerline_align"}])
    decls = {
        "pf": _decl(label="pf", role="bus_host", slot="bus"),
        "probe": decl,
    }
    errs = D.check_declarations(decls, strict=True,
                                instance_names=set(decls))
    assert any("ghost" in e and "未知实例" in e for e in errs), errs


def test_dangling_merge_join_is_rejected():
    design_meta = {"merge_groups": [{
        "name": "pf_metal", "members": ["pf"],
        "joins": [{"blank": "ghost", "tools": ["pf"]}]}]}
    decls = {"pf": _decl(label="pf", role="bus_host", slot="bus")}
    errs = D.check_declarations(decls, strict=True, instance_names={"pf"},
                                design_meta=design_meta)
    assert any("blank 'ghost'" in e and "悬空" in e for e in errs), errs


def test_dangling_fillet_class_is_rejected():
    design_meta = {"fillet_classes": ["res_shorted_end_ground"]}
    decl = _decl(fillet=[{"class": "ghost_class"}])
    decls = {
        "pf": _decl(label="pf", role="bus_host", slot="bus"),
        "probe": decl,
    }
    errs = D.check_declarations(decls, strict=True,
                                instance_names=set(decls),
                                design_meta=design_meta)
    assert any("ghost_class" in e and "悬空" in e for e in errs), errs


def test_new_polygon_device_uses_only_declaration():
    """新 label + 新名字的 polygon 器件：导出/渲染都只读声明。"""
    from Qaotu.src.qlibrary.qubit_moat import QubitMoat

    design = build_sample()
    probe = QubitMoat(design, "probe_poly", options=dict(
        radius="20um", chip="Q_chip", pos_x="1.4mm", pos_y="0.8mm",
        orientation="0"))
    probe.metadata["qaotu"] = {
        "schema": 2, "label": "probe_poly", "role": "loose",
        "plane": "Q", "contributor": "polygon", "slot": "probe_poly",
        "order": 9, "fit": "free", "etch": {"scope": "chip"},
    }
    data = export_ir.export_netlist(design, bridges=False, contract_v2=True)
    inst = {i["name"]: i for i in data["instances"]}
    assert inst["probe_poly"]["kind"] == "probe_poly"
    assert inst["probe_poly"]["local_contours"]
    assert data["declarations"]["instances"]["probe_poly"]["role"] == "loose"
    assert NL.check_netlist_contract(data) == []
    assert BH.check_netlist(data) == []
    summary = BH.render_netlist(data)
    assert summary["live"] is False
    assert summary["failures"] == []


def test_new_segments_device_uses_only_declaration():
    """段式新器件：组件给 segments + sheets，导出/渲染不按 kind 构造。"""
    design = build_sample()
    probe = ProbeTrace(design, "probe_trace")
    probe.metadata["qaotu"] = {
        "schema": 2, "label": "probe_trace", "role": "loose",
        "plane": "C", "contributor": "segments",
        "sheets_recipe": "declared", "slot": "probe_trace",
        "order": 9, "fit": "shared", "etch": {"scope": "chip"},
    }
    data = export_ir.export_netlist(design, bridges=False, contract_v2=True)
    inst = {i["name"]: i for i in data["instances"]}
    assert inst["probe_trace"]["kind"] == "probe_trace"
    assert inst["probe_trace"]["sheets"][0]["name"] == "probe_trace"
    assert data["declarations"]["instances"]["probe_trace"][
        "contributor"] == "segments"
    assert NL.check_netlist_contract(data) == []
    assert BH.check_netlist(data) == []
    sheets = BH.construct_sheets(data)
    assert any(s["name"] == "probe_trace" for s in sheets)
    summary = BH.render_netlist(data)
    assert summary["live"] is False
    assert summary["failures"] == []


if __name__ == "__main__":
    run_as_script(globals())
