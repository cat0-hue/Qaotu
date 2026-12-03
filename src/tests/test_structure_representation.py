# -*- coding: utf-8 -*-
"""表示层结构门禁：几何等价、图元拆分不同时必须红。

只锁“怎么表示”，不锁数值：

* 每个实例的表示种类（``local_contours`` / ``sheets`` / ``segments``）；
* ``segments`` 的 id/kind/role 顺序与已倒角标记；
* ``sheets`` 的 name/member/subtract 与逐段类型顺序；
* ``local_contours`` 的 row/subtract、环数和每个环的顶点数。

故意排除坐标、宽度、长度等数值。调参（例如改 ``arm_length``）只改数值，
本门禁必须仍然绿；把一条线拆成两条、把弧换成线、换表示种类、重排
``sheets`` 等结构变化必须红。

这个门禁只管“表示层”。native 配方、Cbit 蚀刻配方、合并负片、桥、倒角
各自有专门的组，见 ``run_all.py`` 的 ``GROUPS`` 和
``docs/netlist-path/19-gate-groups.md``。

用法（Qaotu 工作树根目录）::

    PYTHONPATH='..;.' python src/tests/test_structure_representation.py
    PYTHONPATH='..;.' python src/tests/test_structure_representation.py --dump
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

from Qaotu.src.tests.arch_hooks import run_as_script

HERE = Path(__file__).resolve().parents[2]          # .../Qaotu
OUT = HERE / "src" / "out"

DELIVERIES = ("u10_netlist.json", "sample_netlist.json", "swapped_netlist.json")

# 由 --dump 生成；改表示结构时显式更新这里，不能靠坐标变化带过。
GOLDENS = {
    "u10_netlist.json":
        "sha256:0c569c8fafa562a941ab2b129c3b84294629795438a752b8dd65f45d09c7a3e0",
    "sample_netlist.json":
        "sha256:9dc6086c3110d97ee67a9a84b63efe6c04d1b5e2b0edc106e476a18de9234675",
    "swapped_netlist.json":
        "sha256:62d4d19e64dfa935e72734a8fba2b6e12c25614906328055c7c9ba705af2247f",
}


def _flag(value):
    """把 already_radiused 的 bool/列表/dict 统一成可哈希的稳定形状。"""
    if isinstance(value, dict):
        return ("dict", ) + tuple(sorted(str(k) for k in value))
    if isinstance(value, (list, tuple, set)):
        return tuple(sorted(str(v) for v in value))
    return bool(value)


def _seg_type(seg):
    return seg.get("type") or seg.get("kind")


def _ring_shape(ring):
    return (len(ring.get("exterior") or []),
            len(ring.get("interiors") or []))


def _instance_structure(inst: dict) -> dict:
    segments = inst.get("segments") or []
    sheets = inst.get("sheets") or []
    contours = inst.get("local_contours") or []

    if contours:
        representation = "local_contours"
    elif sheets:
        representation = "sheets"
    elif segments:
        representation = "segments"
    else:
        representation = "none"

    return {
        "kind": inst.get("kind"),
        "chip": inst.get("chip"),
        "etch_group": inst.get("etch_group"),
        "representation": representation,
        "segments": [
            (seg.get("id"), seg.get("kind"), seg.get("role"),
             _flag(seg.get("already_radiused")))
            for seg in segments
        ],
        "sheets": [
            (sheet.get("name"), sheet.get("member"),
             bool(sheet.get("subtract")),
             tuple(_seg_type(seg) for seg in (sheet.get("segments") or [])))
            for sheet in sheets
        ],
        "contours": [
            (contour.get("row"), bool(contour.get("subtract")),
             tuple(_ring_shape(ring)
                   for ring in (contour.get("local_rings") or [])))
            for contour in contours
        ],
    }


def structure(netlist: dict) -> dict:
    """返回只含表示结构的稳定字典；坐标/尺寸等数值全部排除。"""
    return {
        "instances": {
            inst["name"]: _instance_structure(inst)
            for inst in netlist.get("instances") or []
        }
    }


def fingerprint(netlist: dict) -> str:
    payload = json.dumps(structure(netlist), sort_keys=True,
                         ensure_ascii=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _load(name: str) -> dict:
    return json.loads((OUT / name).read_text(encoding="utf-8"))


def _pf_netlist() -> dict:
    return copy.deepcopy(_load("u10_netlist.json"))


def _pf(data: dict) -> dict:
    return next(inst for inst in data["instances"] if inst["name"] == "pf")


# ---------------------------------------------------------------- 正向
def test_delivery_representation_goldens():
    for name in DELIVERIES:
        got = fingerprint(_load(name))
        assert GOLDENS[name], f"{name} 的 golden 未填；先跑 --dump"
        assert got == GOLDENS[name], (
            f"{name} 的表示结构变了：\n  got  {got}\n  want {GOLDENS[name]}\n"
            "如果这是有意的图元拆分/表示切换，更新 GOLDENS；"
            "如果只改了数值，说明结构指纹把数值也锁进去了。")


def test_value_change_does_not_trip_representation_gate():
    """坐标/宽度变化不是结构变化：门禁必须仍然绿。"""
    data = _pf_netlist()
    before = fingerprint(data)
    pf = _pf(data)
    sheet = next(s for s in pf["sheets"] if s["name"] == "bus_pf")
    line = next(s for s in sheet["segments"] if s["type"] == "line")
    line["p0"][0] += 1.0
    line["p1"][1] -= 1.0
    pf["segments"][0]["width_um"] += 0.5
    assert fingerprint(data) == before, "只改数值却触发了表示结构门禁"


# ---------------------------------------------------------------- 负向
def test_split_line_trips_gate():
    data = _pf_netlist()
    before = fingerprint(data)
    sheet = next(s for s in _pf(data)["sheets"] if s["name"] == "bus_pf")
    line = next(s for s in sheet["segments"] if s["type"] == "line")
    p0, p1 = list(line["p0"]), list(line["p1"])
    mid = [(p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0]
    line["p1"] = mid
    sheet["segments"].insert(
        sheet["segments"].index(line) + 1,
        {"type": "line", "p0": mid, "p1": p1})
    assert fingerprint(data) != before, "一条线拆成两条，结构门禁没红"


def test_arc_to_line_trips_gate():
    data = _pf_netlist()
    before = fingerprint(data)
    res = next(i for i in data["instances"] if i["name"] == "u0_res")
    sheet = res["sheets"][0]
    idx = next(i for i, s in enumerate(sheet["segments"]) if s["type"] == "arc")
    arc = sheet["segments"][idx]
    sheet["segments"][idx] = {
        "type": "line",
        "p0": [arc["c"][0] + arc["r"], arc["c"][1]],
        "p1": [arc["c"][0], arc["c"][1] + arc["r"]],
    }
    assert fingerprint(data) != before, "弧换成线，结构门禁没红"


def test_sheet_reorder_trips_gate():
    data = _pf_netlist()
    before = fingerprint(data)
    pf = _pf(data)
    pf["sheets"].reverse()
    assert fingerprint(data) != before, "sheets 重排，结构门禁没红"


def test_representation_switch_trips_gate():
    data = _pf_netlist()
    before = fingerprint(data)
    cbit = next(i for i in data["instances"] if i["name"] == "u0_cbit")
    cbit["local_contours"] = []
    cbit["sheets"] = [{
        "name": "synthetic_cbit",
        "member": "u0_cbit",
        "subtract": False,
        "segments": [{"type": "line", "p0": [0, 0], "p1": [1, 0]}],
    }]
    assert fingerprint(data) != before, "local_contours 换成 sheets，门禁没红"


def _dump() -> None:
    for name in DELIVERIES:
        print(f'{name}: {fingerprint(_load(name))!r},')


if __name__ == "__main__":
    if "--dump" in sys.argv:
        _dump()
    else:
        run_as_script(globals())
