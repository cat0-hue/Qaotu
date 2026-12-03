# -*- coding: utf-8 -*-
"""replica_groups：逐点相同的 FlipUnit 只建模板一套，沿 +x 复制。

覆盖：
  * 真实 u10 网表：10 个 FlipUnit 同组、模板 u0、pitch 2262.742 µm；
  * 复制后的世界坐标与逐实例建法逐点相同（≤1e-9 µm）；
  * 合同拒绝坏块（模板/成员缺失、成员互斥、帧差、轮廓/段哈希、z、朝向）；
  * 假 modeler：每张模板 sheet 一次 DuplicateAlongLine，不逐实例建；
  * 复制返回空/抛错/数量不对时逐成员回退，对象总数与逐实例路径一致；
  * 2 单元导出自动带上 replica_groups。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_replica_groups.py
"""
from __future__ import annotations

import contextlib
import copy
import fnmatch
import io

from Qaotu.src.exporters import netlist as NL
from Qaotu.src.tests import arch_hooks as ah
from Qaotu.src.tests.arch_hooks import load_build_hfss, run_as_script

BH = load_build_hfss()
TOL_UM = 1e-9


def _u10() -> dict:
    """真实 10 比特网表（走导出入口，缓存按源码指纹）。"""
    return ah.export_netlist(flip_primitives=False)


def _renderable(data: dict) -> dict:
    """去掉 unite 组，便于假 modeler 只验证构造/复制段。"""
    data = copy.deepcopy(data)
    data["splice"]["merge_groups"] = []
    return data


def _without_replicas(data: dict) -> dict:
    data = copy.deepcopy(data)
    data.pop("replica_groups", None)
    return data


# ---------------- 假 modeler / hfss ----------------

class _Obj:
    def __init__(self, name):
        self.name = name
        self.faces = [object()]
        self.edges = [object()]
        self.material_name = None


class _OEditor:
    def __init__(self, modeler):
        self.modeler = modeler

    def GetMatchedObjectName(self, pattern):
        return [n for n in self.modeler.objs if fnmatch.fnmatch(n, pattern)]

    def GetFaceIDs(self, name):
        return list(range(len(self.modeler.objs[name].faces)))

    def GetVertexIDsFromObject(self, name):
        return list(range(len(self.modeler.objs[name].edges)))


class _Modeler:
    """记录建面/复制调用；dup_mode 控制复制返回值。"""

    def __init__(self, dup_mode="ok"):
        self.objs: dict[str, _Obj] = {}
        self.deleted: list[str] = []
        self.oeditor = _OEditor(self)
        self.create_calls: list[str] = []
        self.duplicate_calls: list[dict] = []
        self.cs_calls: list[str] = []
        self.dup_mode = dup_mode

    def _add(self, name):
        obj = _Obj(name)
        self.objs[name] = obj
        return obj

    def create_polyline(self, pts, **kwargs):
        name = kwargs.get("name")
        self.create_calls.append(name)
        return self._add(name)

    def create_coordinate_system(self, origin=None, reference_cs=None,
                                 name=None, mode=None, x_pointing=None,
                                 y_pointing=None):
        self.cs_calls.append(name)
        return name

    def set_working_coordinate_system(self, name):
        pass

    def duplicate_along_line(self, names, vector, clones=0,
                             duplicate_assignment=True):
        src = names[0]
        self.duplicate_calls.append({
            "names": list(names), "vector": list(vector), "clones": clones,
            "duplicate_assignment": duplicate_assignment})
        if self.dup_mode == "empty":
            return []
        if self.dup_mode == "raise":
            raise RuntimeError("injected DuplicateAlongLine failure")
        if self.dup_mode == "wrong":
            return ["replica_ghost"]
        if self.dup_mode == "bool":
            return True                    # 某些 pyaedt 版本只回 True，不含对象名
        if self.dup_mode == "extra":
            # 模拟 AEDT 2024.2 单对象的实测语义：clones 是“新增份数”。
            out = []
            for k in range(1, int(clones) + 1):
                name = f"{src}__rep{k}"
                self._add(name)
                out.append(name)
            return out
        out = []
        for k in range(1, int(clones)):
            name = f"{src}__rep{k}"
            self._add(name)
            out.append(name)
        return out

    def delete(self, names):
        if isinstance(names, str):
            names = [names]
        for n in names:
            self.deleted.append(n)
            self.objs.pop(n, None)

    def subtract(self, blank, tools, keep_originals=False):
        return True

    def unite(self, names):
        return True

    @property
    def object_names(self):
        return list(self.objs)


class _Design:
    def GetModule(self, name):
        return self

    def AssignPerfectE(self, args):
        self.pec = args


class _HFSS:
    def __init__(self, modeler):
        self.modeler = modeler
        self.odesign = _Design()


def _render(data: dict, dup_mode="ok", cfg=None):
    cfg = dict(cfg or {})
    cfg.setdefault("cbit_etch_primitives", False)
    cfg.setdefault("cbit_pad_primitives", False)
    modeler = _Modeler(dup_mode)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        summary = BH.render_netlist(data, cfg=cfg, hfss=_HFSS(modeler),
                                    with_ports=False, with_bridges=False,
                                    fillet=False)
    return modeler, summary, out.getvalue()


def _construct_draws(modeler: _Modeler) -> int:
    return sum(1 for n in modeler.create_calls
               if n and not str(n).startswith("ground_"))


# ---------------- 1) 导出端：真实 u10 网表 ----------------

def test_u10_flip_units_form_one_replica_group():
    """10 个 FlipUnit 轮廓/段/朝向/z 相同，帧恰差 index*pitch，进同一组。"""
    data = _u10()
    groups = data.get("replica_groups") or []
    assert len(groups) == 1, groups
    g = groups[0]
    assert g["kind"] == "flip_unit" and g["chip"] == "Q_chip", g
    assert g["template"] == "u0_unit", g
    assert g["members"] == [f"u{i}_unit" for i in range(10)], g["members"]
    assert abs(g["pitch_um"][0] - 2262.742) < 1e-6, g["pitch_um"]
    assert g["pitch_um"][1:] == [0.0, 0.0], g["pitch_um"]
    # Cbit / moat 不因局部轮廓碰巧相同而进组。
    assert all(m.endswith("_unit") for m in g["members"]), g["members"]


def test_u10_replica_block_passes_contract():
    data = _u10()
    assert NL.check_netlist_contract(data) == []
    assert BH.check_netlist(data) == []


def test_legacy_netlist_without_block_still_passes():
    """旧网表（无 replica_groups）合同照过，渲染计划为空。"""
    data = _without_replicas(_u10())
    assert "replica_groups" not in data
    assert NL.check_netlist_contract(data) == []
    assert BH.check_netlist(data) == []
    assert BH.replica_plan(data)["groups"] == []


def test_u10_replica_world_rings_match_instances():
    """复制件 = 模板环 + index*pitch；与逐实例建法的世界坐标逐点相同。"""
    data = _u10()
    group = data["replica_groups"][0]
    pitch = group["pitch_um"][0]
    sheets = BH.construct_sheets(data)
    by_inst: dict[str, list] = {}
    for sh in sheets:
        by_inst.setdefault(sh["inst"], []).append(sh)
    template_sheets = by_inst[group["template"]]
    worst = 0.0
    for idx, member in enumerate(group["members"]):
        if member == group["template"]:
            continue
        member_sheets = by_inst[member]
        assert len(member_sheets) == len(template_sheets), member
        for tsh, msh in zip(template_sheets, member_sheets):
            assert tsh["subtract"] == msh["subtract"]
            for t_ring, m_ring in zip(BH.sheet_global_rings(tsh),
                                      BH.sheet_global_rings(msh)):
                assert len(t_ring) == len(m_ring)
                for (tx, ty), (mx, my) in zip(t_ring, m_ring):
                    worst = max(worst, abs(tx + idx * pitch - mx), abs(ty - my))
    assert worst <= TOL_UM, f"复制路径与逐实例路径最大偏差 {worst} µm"


def test_contract_rejects_broken_replica_blocks():
    """坏块必须被拒：缺模板/成员、成员互斥、帧差、轮廓/段、z、朝向。"""
    base = _u10()

    def errs(mutate):
        data = copy.deepcopy(base)
        mutate(data)
        return NL.check_netlist_contract(data)

    def block(data):
        return data["replica_groups"][0]

    cases = {
        "template missing": lambda d: block(d).__setitem__("template", "u99_unit"),
        "member missing": lambda d: block(d)["members"].append("u99_unit"),
        "template not first": lambda d: block(d).__setitem__(
            "members", block(d)["members"][1:] + block(d)["members"][:1]),
        "duplicate member": lambda d: block(d)["members"].append(
            block(d)["members"][1]),
        "pitch wrong": lambda d: block(d)["pitch_um"].__setitem__(0, 2262.742 + 1.0),
        "pitch dy": lambda d: block(d)["pitch_um"].__setitem__(1, 1.0),
        "frame off": lambda d: _set_inst(
            d, "u3_unit", "pos_x_um",
            _get_inst(d, "u3_unit")["pos_x_um"] + 1.0),
        "z off": lambda d: _set_inst(d, "u2_unit", "z_um", 99.0),
        "orientation off": lambda d: _set_inst(d, "u1_unit", "orientation_deg", 0.0),
        "contour off": lambda d: _set_inst(
            d, "u4_unit", "local_contours",
            _get_inst(d, "u0_unit")["local_contours"][:3]),
        "segments off": lambda d: _set_inst(d, "u5_unit", "segments", [{"id": "x"}]),
        "overlap": lambda d: d["replica_groups"].append(
            dict(block(d), group="replica_other")),
        "not a list": lambda d: d.__setitem__("replica_groups", {"a": 1}),
    }
    for label, mutate in cases.items():
        got = errs(mutate)
        assert any("replica" in e for e in got), (label, got)


def _get_inst(data, name):
    return next(i for i in data["instances"] if i["name"] == name)


def _set_inst(data, name, key, value):
    _get_inst(data, name)[key] = value


# ---------------- 2) 渲染端：只建模板 + 一次复制 ----------------

def _baseline_render():
    return _without_replicas(_renderable(_u10()))


def test_render_builds_template_then_duplicates():
    data = _renderable(_u10())
    baseline, base_summary, _ = _render(_baseline_render())
    modeler, summary, _ = _render(data)

    assert summary["failures"] == [], summary["failures"]
    assert summary["n_replica_groups"] == 1
    assert summary["n_replica_copies"] == 36, summary["n_replica_copies"]
    assert len(modeler.duplicate_calls) == 4, modeler.duplicate_calls
    for call in modeler.duplicate_calls:
        assert len(call["names"]) == 1 and call["names"][0].endswith("_u0_unit"), call
        assert call["vector"] == ["2262.742000um", "0um", "0um"], call["vector"]
        assert call["clones"] == 10 and call["duplicate_assignment"] is False
    # 36 张非模板 FlipUnit sheet 不再逐张建。
    assert _construct_draws(modeler) == _construct_draws(baseline) - 36, (
        _construct_draws(modeler), _construct_draws(baseline))
    # 对象总数与逐实例路径一致。
    assert len(modeler.objs) == len(baseline.objs), (
        len(modeler.objs), len(baseline.objs))
    assert base_summary["n_sheets"] == summary["n_sheets"] == 100


def test_render_raw_etch_replicates_etch_sheets_too():
    """--raw-etch：模板的 4 张金属 + 4 张负片都复制，复制件按 subtract 分别归档。"""
    cfg = {"raw_etch": True}
    baseline, _, _ = _render(_baseline_render(), cfg=cfg)
    modeler, summary, _ = _render(_renderable(_u10()), cfg=cfg)
    assert summary["failures"] == [], summary["failures"]
    assert len(modeler.duplicate_calls) == 8, modeler.duplicate_calls
    assert summary["n_replica_copies"] == 72, summary["n_replica_copies"]
    assert _construct_draws(modeler) == _construct_draws(baseline) - 72, (
        _construct_draws(modeler), _construct_draws(baseline))
    assert len(modeler.objs) == len(baseline.objs), (
        len(modeler.objs), len(baseline.objs))


def test_render_falls_back_per_member_when_duplicate_fails():
    """返回空 / 抛错 / 数量不对 / 只回 True：逐成员回退，不少对象。"""
    data = _renderable(_u10())
    baseline, _, _ = _render(_baseline_render())
    for mode in ("empty", "raise", "wrong", "bool"):
        modeler, summary, log = _render(data, dup_mode=mode)
        assert len(modeler.duplicate_calls) == 4, (mode, modeler.duplicate_calls)
        assert any("replica" in f for f in summary["failures"]), (
            mode, summary["failures"])
        assert "逐个成员回退" in log, mode
        # 回退把 36 张成员 sheet 全建回来，总数与逐实例路径一致。
        assert _construct_draws(modeler) == _construct_draws(baseline), (
            mode, _construct_draws(modeler), _construct_draws(baseline))
        assert len(modeler.objs) == len(baseline.objs), (
            mode, len(modeler.objs), len(baseline.objs))


def test_render_retries_when_aedt_adds_one_extra_copy():
    """Numclones 表示“新增份数”时：多出一份就删掉，按 clones-1 重试一次。"""
    data = _renderable(_u10())
    baseline, _, _ = _render(_baseline_render())
    modeler, summary, log = _render(data, dup_mode="extra")
    assert summary["failures"] == [], summary["failures"]
    assert summary["n_replica_copies"] == 36, summary["n_replica_copies"]
    assert len(modeler.duplicate_calls) == 8, modeler.duplicate_calls
    assert len(modeler.objs) == len(baseline.objs), (
        len(modeler.objs), len(baseline.objs))


# ---------------- 3) 导出集成：2 单元 ----------------

def test_two_unit_export_carries_replica_group():
    from Qaotu.src.designs.assemble import build_array
    data = NL.export_netlist(build_array(2))
    groups = data.get("replica_groups") or []
    assert len(groups) == 1, groups
    g = groups[0]
    assert g["template"] == "u0_unit"
    assert g["members"] == ["u0_unit", "u1_unit"], g["members"]
    assert abs(g["pitch_um"][0] - 2262.742) < 1e-6, g["pitch_um"]
    assert NL.check_netlist_contract(data) == []


if __name__ == "__main__":
    run_as_script(globals())
