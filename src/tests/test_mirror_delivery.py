# -*- coding: utf-8 -*-
"""mirror 交付门禁：默认三份网表逐字节不变 + 单单元镜像合同。

默认路径（``unit_mirror=None``）的重导结果必须与已交付的三份网表逐字节
一致（LF 规范化后 sha256 相同），桥座仍是 571。``unit_mirror="x",
mirror_units=[1]`` 的 10 比特网表只把 u1 的四个成员作为刚体镜像，
通过网表合同与 replica 检查。

这是慢套件：每次重导 4 份网表。

用法（仓库根目录）::

    PYTHONPATH=.. python src/tests/test_mirror_delivery.py
"""
from __future__ import annotations

import hashlib
import json

from Qaotu.src import spec
from Qaotu.src.designs.assemble import build_array
from Qaotu.src.exporters import netlist as NL
from Qaotu.src.tests.arch_hooks import cached_export, run_as_script

#: 交付网表的 LF 规范化 sha256（与 VARIABLES.md 的 CRLF 文件内容一致）。
DELIVERY_LF_SHA = {
    "u10": "8b7ec6c4dac5073ed4c3a15961c04a4e2eba01863efb5653d6b24c4d3613dd92",
    "sample": "30a42048c8764ec85d4e7e6d5fbfd228ad271e5102d48d606fe4af4672a73133",
    "swapped": "2d4c832d4694fc7703da51cf3cbab13d7e1ef0927169272afc267ee6d94412c3",
}


def _lf_sha(data: dict) -> str:
    raw = json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def test_default_three_deliverables_unchanged():
    for name, expect in DELIVERY_LF_SHA.items():
        got = _lf_sha(cached_export(name))
        assert got == expect, f"{name}: {got} != {expect}"
    u10 = cached_export("u10")
    seats = sum(int(s.get("n") or 0) for s in u10["bridges"]["seeds"])
    assert seats == 571, seats
    assert u10["meta"]["n_units"] == 10


def test_u1_mirror_ten_unit_contract():
    base = dict(bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
                pf_opts=dict(spec.PF_OPTS),
                res_length_shorten=spec.RES_LENGTH_SHORTEN,
                res_end_extension=spec.RES_END_EXTENSION)
    design = build_array(
        spec.UNITS, spec.PITCH, res_lengths=spec.RES_LENGTHS,
        coupling_lengths=spec.COUPLING_LENGTHS,
        unit_mirror="x", mirror_units=[1], **base)
    data = NL.export_netlist(design, bridges=True)
    assert NL.check_netlist_contract(data) == []
    assert len(data["instances"]) == 4 * spec.UNITS + 1
    by_name = {i["name"]: i for i in data["instances"]}
    unit0 = by_name["u0_unit"]
    unit1 = by_name["u1_unit"]
    assert unit0["orientation_deg"] == 405.0
    # 默认 mirror=True 时，整单元镜像与旧 FlipUnit 镜像复合（同轴），
    # unit 回到规范局部几何；谐振器/Cbit/Moat 仍镜像。
    assert unit1["orientation_deg"] == 405.0
    assert unit1["local_contours"] != unit0["local_contours"]
    assert design.components["u0_unit"].metadata["qaotu"]["frame"]["representation"] == "keep_frame"
    assert "frame" not in design.components["u1_unit"].metadata["qaotu"]
    for name in ("u1_res", "u1_cbit", "u1_moat"):
        assert design.components[name].metadata["qaotu"]["frame"]["representation"] == "frame"
    assert "frame" not in design.components["u0_res"].metadata["qaotu"]
    groups = data.get("replica_groups") or []
    assert groups, "镜像后仍有可复制的单元组"
    members = {m for g in groups for m in g["members"]}
    assert "u1_unit" not in members
    for g in groups:
        assert abs(float(g["pitch_um"][1])) <= NL.REPLICA_TOL_UM
    assert data["meta"]["n_units"] == spec.UNITS


if __name__ == "__main__":
    run_as_script(globals())
