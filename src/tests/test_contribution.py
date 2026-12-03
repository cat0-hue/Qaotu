# -*- coding: utf-8 -*-
"""P3a：多边形组件贡献层必须逐字段复现旧 ``_polygon_instance``。

``exporters/contribution.py`` 只搬运数据形状，不改 v1 网表。本测试用
改动前的 ``_polygon_instance`` 实现作对照，对 Cbit / FlipUnit / QubitMoat
各比一次实例 dict（含键顺序），并钉住非 Polygon 行与默认回退的处理。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_contribution.py
"""
from __future__ import annotations

import math

import pandas as pd
from shapely.geometry import Point, Polygon

from Qaotu.src import spec
from Qaotu.src.exporters import netlist as NL
from Qaotu.src.exporters.contribution import (
    InstanceContribution,
    Part,
    pf_contribution,
    polygon_contribution,
    resonator_contribution,
    to_instance,
)
from Qaotu.src.tests.arch_hooks import run_as_script
from Qaotu.src.tests.netlist_fixtures import assembled_design


def _truthy(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in {"1", "true", "yes", "on"}
    return bool(v)


def _legacy_polygon_instance(design, name: str, kind: str, already_radiused,
                             unit=None) -> dict:
    """改动前的实现，作为等价性对照。"""
    comp = design.components[name]
    ox = NL._um(design, comp.options.pos_x)
    oy = NL._um(design, comp.options.pos_y)
    ang = NL._orient_deg(comp)
    chip = str(comp.options.chip)
    contours = []
    table = comp.qgeometry_table("poly")
    for _, row in table.iterrows():
        is_metal = not bool(row["subtract"])
        local_rings = []
        for ringinfo in NL._rings_um(row.geometry):
            lr = {
                "exterior": NL._world_to_local_ring(
                    ringinfo["exterior"], ox, oy, ang),
                "holes": [NL._world_to_local_ring(h, ox, oy, ang)
                          for h in ringinfo["holes"]],
            }
            if is_metal:
                ext_clean = NL._hygienic_metal_ring(lr["exterior"])
                ext_arcs = NL._fit_ring_arcs(ext_clean) if ext_clean else None
                if ext_arcs:
                    lr["arc_segments"] = ext_arcs
                if lr["holes"]:
                    hole_arcs = []
                    for h in lr["holes"]:
                        hclean = NL._hygienic_metal_ring(h)
                        hole_arcs.append(NL._fit_ring_arcs(hclean) if hclean else None)
                    if any(hole_arcs):
                        lr["hole_arc_segments"] = hole_arcs
            local_rings.append(lr)
        contours.append({
            "row": str(row["name"]),
            "subtract": bool(row["subtract"]),
            "local_rings": local_rings,
        })
    layer = ("Q" if "Q" in chip or "Flip" in chip
             or kind in ("flip_unit", "qubit_moat") else "C")
    inst = {
        "name": name,
        "kind": kind,
        "chip": chip,
        "layer": layer,
        "etch_group": (f"etch_{chip}_u{unit}"
                       if layer == "Q" and unit is not None else f"etch_{chip}"),
        "z_um": NL._chip_z_um(design, chip),
        "pos_x_um": ox,
        "pos_y_um": oy,
        "orientation_deg": ang,
        "already_radiused": already_radiused,
        "local_contours": contours,
        "segments": [],
    }
    if kind == "cbit":
        inst["object_name"] = name
        inst["neck_fillet_um"] = NL._opt_um(design, comp, "neck_fillet")
        for key in ("r_pad", "feed_width", "gap", "bar_width"):
            inst[f"{key}_um"] = NL._opt_um(design, comp, key)
    return inst


def _legacy_resonator_instance(design, i: int) -> dict:
    """改动前的 ``_resonator_instance``，作为等价性对照。"""
    name = f"u{i}_res"
    res = design.components[name]
    ox = NL._um(design, res.options.pos_x)
    oy = NL._um(design, res.options.pos_y)
    ang = NL._orient_deg(res)
    cl = NL._um(design, res.options.coupling_length)
    arm = NL._um(design, res.options.arm_length)
    n_arms = int(float(res.options.n_arms))
    pitch = NL._um(design, res.options.pitch)
    fillet = NL._um(design, res.options.fillet) if "fillet" in res.options else NL._um(
        design, spec.TURN_FILLET)
    first_gap = (NL._um(design, res.options.first_turn_gap)
                 if "first_turn_gap" in res.options
                 else NL._um(design, spec.FIRST_TURN_GAP))
    last_extra = (NL._um(design, res.options.last_arm_extra)
                  if "last_arm_extra" in res.options
                  else NL._um(design, spec.RES_END_EXTENSION))
    w = NL._um(design, res.options.trace_width)
    g = NL._um(design, res.options.trace_gap)
    bw = NL._um(design, res.options.bus_width)
    bg = NL._um(design, res.options.bus_gap)
    y_top = -0.5 * bw
    yc = y_top - bg - 0.5 * w
    x0, x1 = -0.5 * cl, +0.5 * cl
    xl = x1 - arm
    segments = [{
        "id": "coupling",
        "kind": "straight",
        "role": "coupling",
        "x0_local_um": x0, "x1_local_um": x1, "y_local_um": yc,
        "width_um": w, "gap_um": g,
        "already_radiused": False,
    }]
    cur_x = x1
    for k in range(1, n_arms + 1):
        y = yc - (first_gap + (k - 1) * pitch)
        x_start, x_end = cur_x, (xl if k % 2 == 1 else x1)
        if k == n_arms and last_extra:
            sign = 1.0 if x_end >= x_start else -1.0
            x_end = x_end + (1.0 if (xl if k % 2 == 1 else x1) >= cur_x else -1.0) * 0
            direction = 1.0 if x_end - x_start >= 0 else -1.0
            direction = 1.0 if (xl if k % 2 == 1 else x1) - cur_x >= 0 else -1.0
            x_end = (xl if k % 2 == 1 else x1) + direction * last_extra
        segments.append({
            "id": f"res_run{k - 1}",
            "kind": "straight",
            "role": "arm",
            "index": k - 1,
            "x0_local_um": cur_x,
            "x1_local_um": x_end,
            "y_local_um": y,
            "width_um": w, "gap_um": g,
            "already_radiused": ["turn_fillet_25um"],
        })
        cur_x = xl if k % 2 == 1 else x1
    return {
        "name": name,
        "kind": "meander_hanger",
        "object_name": f"trace_u{i}_res",
        "chip": str(res.options.chip),
        "layer": "C",
        "etch_group": f"etch_{res.options.chip}",
        "z_um": NL._chip_z_um(design, str(res.options.chip)),
        "pos_x_um": ox,
        "pos_y_um": oy,
        "orientation_deg": ang,
        "coupling_length_um": cl,
        "arm_length_um": arm,
        "n_arms": n_arms,
        "pitch_um": pitch,
        "fillet_um": fillet,
        "first_turn_gap_um": first_gap,
        "last_arm_extra_um": last_extra,
        "trace_width_um": w,
        "trace_gap_um": g,
        "bus_width_um": bw,
        "bus_gap_um": bg,
        "termination": str(res.options.get("termination", "open")),
        "ground_short": _truthy(res.options.get("ground_short", True)),
        "pin_overlap_um": NL._opt_um(design, res, "pin_overlap", 0.0) or 0.0,
        "mirror": _truthy(res.options.get("mirror", False)),
        "already_radiused": ["turn_fillet_25um"],
        "segments": segments,
    }


def _legacy_pf_instance(design) -> dict:
    """改动前的 ``_pf_instance``，作为等价性对照。"""
    from Qaotu.src.qlibrary.purcell_filter import stub_layout
    pf = design.components["pf"]
    Lb = NL._um(design, pf.options.L_bus)
    Le = NL._um(design, pf.options.L_ext)
    w = NL._um(design, pf.options.w)
    gb = NL._um(design, pf.options.gap_bus)
    ws = NL._um(design, pf.options.w_stub)
    gs = NL._um(design, pf.options.gap_stub)
    d = NL._um(design, pf.options.d)
    R = NL._um(design, pf.options.R)
    n = int(pf.options.n_stubs)
    off = NL._opt_um(design, pf, "stub_offset", 0.0) or 0.0
    L1 = NL._um(design, pf.options.L1)
    L2 = NL._um(design, pf.options.L2) if "L2" in pf.options else L1
    L3 = NL._um(design, pf.options.L3) if "L3" in pf.options else L1
    L4 = NL._um(design, pf.options.L4) if "L4" in pf.options else L2
    lay = stub_layout(Lb, L1, L2, L3, L4, off, n)
    xj1, xj2 = -0.5 * Lb, 0.5 * Lb
    xl, xr = xj1 - Le, xj2 + Le
    segments = [
        {"id": "feed_L", "kind": "straight", "role": "bus",
         "x0_um": xl, "x1_um": xj1, "y_um": 0.0,
         "width_um": w, "gap_um": gb, "already_radiused": False},
        {"id": "feed_M", "kind": "straight", "role": "bus",
         "x0_um": xj1, "x1_um": xj2, "y_um": 0.0,
         "width_um": w, "gap_um": gb, "already_radiused": False},
        {"id": "feed_R", "kind": "straight", "role": "bus",
         "x0_um": xj2, "x1_um": xr, "y_um": 0.0,
         "width_um": w, "gap_um": gb, "already_radiused": False},
    ]
    for i, (xj, side, sy, length) in enumerate(lay):
        segments.append({
            "id": f"stub{i + 1}",
            "kind": "stub",
            "role": "stub",
            "xj_um": xj,
            "length_um": length,
            "side": int(side),
            "sy": int(sy),
            "d_um": d,
            "R_um": R,
            "width_um": ws,
            "gap_um": gs,
            "butt_join": "bus_edge",
            "already_radiused": ["pf_stub_R"],
        })
    return {
        "name": "pf",
        "kind": "purcell_filter",
        "object_name": "pf",
        "chip": str(pf.options.chip),
        "layer": "C",
        "etch_group": f"etch_{pf.options.chip}",
        "z_um": NL._chip_z_um(design, str(pf.options.chip)),
        "pos_x_um": NL._opt_um(design, pf, "pos_x", 0.0) or 0.0,
        "pos_y_um": NL._opt_um(design, pf, "pos_y", 0.0) or 0.0,
        "orientation_deg": NL._orient_deg(pf),
        "L_bus_um": Lb,
        "L_ext_um": Le,
        "w_um": w,
        "gap_bus_um": gb,
        "w_stub_um": ws,
        "gap_stub_um": gs,
        "d_um": d,
        "R_um": R,
        "n_stubs": n,
        "stub_offset_um": off,
        "L1_um": L1, "L2_um": L2, "L3_um": L3, "L4_um": L4,
        "already_radiused": ["pf_stub_R"],
        "segments": segments,
    }


def _assert_kind_matches(name: str, kind: str, already_radiused):
    design = assembled_design()
    comp = design.components[name]
    got = to_instance(polygon_contribution(
        design, comp, name, kind, already_radiused, unit=0))
    exp = _legacy_polygon_instance(design, name, kind, already_radiused, unit=0)
    assert list(got) == list(exp), (name, list(got), list(exp))
    assert got == exp, f"{name}: 贡献层输出与旧实现不一致"

    contrib = polygon_contribution(
        design, comp, name, kind, already_radiused, unit=0)
    assert isinstance(contrib, InstanceContribution)
    assert contrib.parts and all(isinstance(p, Part) for p in contrib.parts)
    assert [p.row for p in contrib.parts] == [
        c["row"] for c in got["local_contours"]]
    assert to_instance(contrib) == got


def test_cbit_matches_legacy_instance():
    _assert_kind_matches("u0_cbit", "cbit", ["cbit_neck_AB"])


def test_flip_unit_matches_legacy_instance():
    _assert_kind_matches("u0_unit", "flip_unit", False)


def test_qubit_moat_matches_legacy_instance():
    _assert_kind_matches("u0_moat", "qubit_moat", False)


def test_part_defaults_to_empty_rings():
    assert Part(row="etch", subtract=True).rings == []
    assert Part(row="pad", subtract=False, rings=[{"exterior": []}]).rings


def test_contribution_extra_is_per_instance():
    design = assembled_design()
    comp = design.components["u0_cbit"]
    a = polygon_contribution(design, comp, "u0_cbit", "cbit", ["cbit_neck_AB"])
    b = polygon_contribution(design, comp, "u0_cbit", "cbit", ["cbit_neck_AB"])
    a.extra["sentinel"] = True
    assert "sentinel" not in b.extra
    assert to_instance(b).get("sentinel") is None


class _Options(dict):
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError as exc:
            raise AttributeError(key) from exc


class _Component:
    def __init__(self, options, table):
        self.options = _Options(options)
        self._table = table

    def qgeometry_table(self, _element_type):
        return self._table


class _Design:
    def __init__(self, component):
        self.components = {"poly_bad": component}
        self.chips = {"T_chip": {"size": {"size_z": "0mm"}}}

    def parse_value(self, value):
        text = str(value).strip().lower()
        if text.endswith("um"):
            return float(text[:-2]) * 1e-6
        if text.endswith("mm"):
            return float(text[:-2]) * 1e-3
        return float(text)


class _MultiDesign(_Design):
    def __init__(self, components):
        self.components = components
        self.chips = {"T_chip": {"size": {"size_z": "0mm"}}}


def _pf_options(**extra):
    opts = {
        "L_bus": "30000um", "L_ext": "4200um", "w": "10um",
        "gap_bus": "5um", "w_stub": "20um", "gap_stub": "3um",
        "d": "100um", "R": "50um", "n_stubs": 4, "L1": "11280um",
        "chip": "T_chip",
    }
    opts.update(extra)
    return opts


def _res_options(**extra):
    opts = {
        "pos_x": "0um", "pos_y": "0um", "coupling_length": "200um",
        "arm_length": "1000um", "n_arms": 2, "pitch": "50um",
        "trace_width": "10um", "trace_gap": "5um",
        "bus_width": "10um", "bus_gap": "5um", "chip": "T_chip",
    }
    opts.update(extra)
    return opts


def _exc_type(fn):
    try:
        fn()
    except Exception as exc:                            # noqa: BLE001
        return type(exc)
    return None


def test_pf_contribution_matches_legacy_instance():
    design = assembled_design()
    got = to_instance(pf_contribution(design, design.components["pf"], "pf"))
    exp = _legacy_pf_instance(design)
    assert list(got) == list(exp), (list(got), list(exp))
    assert got == exp

    contrib = pf_contribution(design, design.components["pf"], "pf")
    assert isinstance(contrib, InstanceContribution)
    assert contrib.parts == []
    assert contrib.segments == got["segments"]
    assert list(to_instance(contrib)) == list(got)
    assert to_instance(contrib) == got


def test_resonator_contribution_matches_legacy_instance():
    design = assembled_design()
    for i in (0, 1):
        got = to_instance(resonator_contribution(
            design, design.components[f"u{i}_res"], f"u{i}_res"))
        exp = _legacy_resonator_instance(design, i)
        assert list(got) == list(exp), (i, list(got), list(exp))
        assert got == exp

        contrib = resonator_contribution(
            design, design.components[f"u{i}_res"], f"u{i}_res")
        assert isinstance(contrib, InstanceContribution)
        assert contrib.parts == []
        assert contrib.segments == got["segments"]
        assert list(to_instance(contrib)) == list(got)
        assert to_instance(contrib) == got


def test_segments_default_empty():
    contrib = InstanceContribution(
        name="x", kind="cbit", chip="C_chip", layer="C", z_um=0.0,
        pos_x_um=0.0, pos_y_um=0.0, orientation_deg=0.0,
        already_radiused=False, parts=[])
    assert contrib.segments == []
    assert to_instance(contrib)["segments"] == []

    design = assembled_design()
    poly = polygon_contribution(
        design, design.components["u0_cbit"], "u0_cbit", "cbit",
        ["cbit_neck_AB"])
    assert poly.segments == []


def test_pf_missing_optional_fields_matches_legacy():
    design = _MultiDesign({"pf": _Component(_pf_options(), None)})
    got = to_instance(pf_contribution(design, design.components["pf"], "pf"))
    exp = _legacy_pf_instance(design)
    assert list(got) == list(exp) and got == exp
    assert got["L2_um"] == got["L1_um"]
    assert got["L3_um"] == got["L1_um"]
    assert got["L4_um"] == got["L2_um"]
    assert got["stub_offset_um"] == 0.0
    assert got["pos_x_um"] == 0.0 and got["pos_y_um"] == 0.0


def test_resonator_missing_optional_fields_matches_legacy():
    design = _MultiDesign({"u0_res": _Component(_res_options(), None)})
    got = to_instance(resonator_contribution(
        design, design.components["u0_res"], "u0_res"))
    exp = _legacy_resonator_instance(design, 0)
    assert list(got) == list(exp) and got == exp
    assert got["fillet_um"] == NL._um(design, spec.TURN_FILLET)
    assert got["first_turn_gap_um"] == NL._um(design, spec.FIRST_TURN_GAP)
    assert got["last_arm_extra_um"] == NL._um(design, spec.RES_END_EXTENSION)
    assert got["termination"] == "open"
    assert got["ground_short"] is True
    assert got["pin_overlap_um"] == 0.0
    assert got["mirror"] is False


def test_missing_required_field_raises_like_legacy():
    pf_opts = _pf_options()
    del pf_opts["L_bus"]
    pf_design = _MultiDesign({"pf": _Component(pf_opts, None)})
    assert _exc_type(lambda: _legacy_pf_instance(pf_design)) is AttributeError
    assert _exc_type(
        lambda: pf_contribution(
            pf_design, pf_design.components["pf"], "pf")) is AttributeError

    res_opts = _res_options()
    del res_opts["coupling_length"]
    res_design = _MultiDesign({"u0_res": _Component(res_opts, None)})
    assert _exc_type(
        lambda: _legacy_resonator_instance(res_design, 0)) is AttributeError
    assert _exc_type(
        lambda: resonator_contribution(
            res_design, res_design.components["u0_res"], "u0_res")) is AttributeError


def test_non_polygon_row_matches_legacy():
    """qgeometry 里的非 Polygon 行不产环，但行本身仍在，与旧实现一致。"""
    table = pd.DataFrame([
        {"name": "pad", "subtract": False,
         "geometry": Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])},
        {"name": "bad", "subtract": True, "geometry": Point(0, 0)},
    ])
    comp = _Component(
        {"pos_x": "0um", "pos_y": "0um", "chip": "T_chip"}, table)
    design = _Design(comp)

    got = to_instance(polygon_contribution(
        design, comp, "poly_bad", "cbit", False))
    exp = _legacy_polygon_instance(design, "poly_bad", "cbit", False)
    assert got == exp
    parts = polygon_contribution(
        design, comp, "poly_bad", "cbit", False).parts
    assert [p.row for p in parts] == ["pad", "bad"]
    assert parts[1].subtract is True and parts[1].rings == []
    assert got["neck_fillet_um"] is None and got["r_pad_um"] is None


def _upstream_pair():
    """上游换组件的两件几何：ReadoutResFC（C 片）与 TransmonCross（Q 片）。"""
    from qiskit_metal.designs import DesignFlipChip
    from qiskit_metal.qlibrary.qubits.transmon_cross import TransmonCross
    from qiskit_metal.qlibrary.resonators.readoutres_fc import ReadoutResFC

    design = DesignFlipChip({}, overwrite_enabled=True)
    res = ReadoutResFC(design, "u0_res_up", options=dict(
        chip="C_chip", pos_x="0mm", pos_y="0mm", orientation="0"))
    qubit = TransmonCross(design, "u0_qubit_up", options=dict(
        chip="Q_chip", pos_x="0mm", pos_y="0mm", orientation="0"))
    return design, res, qubit


def _metal_row(inst: dict, row: str) -> dict:
    return next(c for c in inst["local_contours"]
                if c["row"] == row and not c["subtract"])


def test_imported_metal_ring_uses_free_arc_fit():
    """导入件金属环写出弧段，过 free 门禁；同一环在 shared 下仍被拒。"""
    design, res, _ = _upstream_pair()
    inst = to_instance(polygon_contribution(
        design, res, res.name, "readout_res_fc", False, unit=0))
    lr = _metal_row(inst, "ro")["local_rings"][0]
    segs = lr.get("arc_segments")
    assert segs, "上游 ReadoutResFC 金属环没有写出弧段"
    assert any(s["kind"] == "arc" for s in segs), "没有原生圆弧"
    clean = NL._hygienic_metal_ring(lr["exterior"])
    body = NL._ring_body(clean)
    assert len(segs) >= 2 and len(segs) * 2 <= len(body), (
        len(segs), len(body))
    orig = Polygon(body)
    recon = Polygon(NL._segments_to_points(segs))
    assert orig.is_valid and recon.is_valid
    area = abs(recon.area - orig.area) / orig.area
    sym = orig.symmetric_difference(recon).area / orig.area
    haus = orig.hausdorff_distance(recon)
    assert area <= NL.ARC_GATE_AREA_REL, area
    assert sym <= NL.ARC_GATE_SYM_REL_FREE, sym
    assert haus <= NL.ARC_GATE_HAUS_UM, haus
    # 这个环的对称差 1.3e-4 > 1e-4：旧 shared 门禁仍拒绝它。
    assert NL._fit_ring_arcs(clean, NL.FIT_SHARED) is None


def test_imported_cross_keeps_polyline():
    """TransmonCross 是 12 点直角十字：没有可拟合的弧，保持点列不报错。"""
    design, _, qubit = _upstream_pair()
    inst = to_instance(polygon_contribution(
        design, qubit, qubit.name, "transmon_cross", False, unit=0))
    lr = _metal_row(inst, "cross")["local_rings"][0]
    assert "arc_segments" not in lr
    clean = NL._hygienic_metal_ring(lr["exterior"])
    assert NL._fit_ring_arcs(clean, NL.FIT_FREE) is None
    assert len(NL._ring_body(clean)) == 12


def test_fit_policy_selection_and_override():
    assert NL.fit_policy_for("cbit") is NL.FIT_SHARED
    assert NL.fit_policy_for("readout_res_fc") is NL.FIT_FREE
    assert NL.fit_policy_for("cbit", {"fit": "free"}) is NL.FIT_FREE
    assert NL.fit_policy_for("readout_res_fc", {"fit": "shared"}) is NL.FIT_SHARED
    assert _exc_type(
        lambda: NL.fit_policy_for("cbit", {"fit": "loose"})) is ValueError


def test_out_of_tolerance_ring_rejected_by_both_policies():
    """锯齿环超差：free 与 shared 都拒绝，不会硬写弧。"""
    ring = []
    for k in range(360):
        a = 2.0 * math.pi * k / 360.0
        r = 100.0 + (0.5 if k % 2 else -0.5)
        ring.append([r * math.cos(a), r * math.sin(a)])
    ring.append(ring[0])
    assert NL._fit_ring_arcs(ring, NL.FIT_FREE) is None
    assert NL._fit_ring_arcs(ring, NL.FIT_SHARED) is None


if __name__ == "__main__":
    run_as_script(globals())
