# -*- coding: utf-8 -*-
"""resonator_tools.py —— 与器件无关、但装配要用的工具。

* ``_tune_resonator``        目标频率 → arm_length（旧接口，保留兼容）
* ``_tune_resonator_length`` 目标腔长 → arm_length（优化时用这个）
* ``mirror_component_x``     沿 yz 面镜像组件（直接改 qgeometry 表）

两个调腔函数最终都调用 ``_set_arm_for_target``，几何逻辑只有一份。
"""

from __future__ import annotations

import math

from .design_resonator import length_for


def mirror_component_x(design, name: str, axis=None) -> float:
    """把某个组件沿 **yz 面**镜像（x -> 2*axis - x），直接改 QM 的 qgeometry 表。"""
    from shapely import affinity

    comp = design.components[name]
    tables = design.qgeometry.tables
    geoms = []
    for kind in tables:
        df = tables[kind]
        if not len(df):
            continue
        mask = df["component"] == comp.id
        geoms.extend(df.loc[mask, "geometry"].tolist())
    if not geoms:
        raise ValueError(f"{name}: 没有几何可镜像")
    if axis is None:
        xs = [g.bounds[0] for g in geoms] + [g.bounds[2] for g in geoms]
        axis = 0.5 * (min(xs) + max(xs))

    for kind in tables:
        df = tables[kind]
        if not len(df):
            continue
        mask = df["component"] == comp.id
        if not mask.any():
            continue
        df.loc[mask, "geometry"] = df.loc[mask, "geometry"].apply(
            lambda g: affinity.scale(g, xfact=-1.0, yfact=1.0, origin=(axis, 0.0)))
    return float(axis)


def _set_arm_for_target(comp, target_m: float, n_arms: int) -> float:
    """把臂长解到使 ``centerline_length == target_m``（米）。返回最终长度（mm）。"""
    if "coupling_length" not in comp.options:
        raise ValueError("comp 不是 MeanderHanger")
    po = comp.parse_options()
    cl = float(po["coupling_length"])
    pitch_mm = float(po["pitch"])
    fillet_mm = float(po["fillet"])
    first_gap = (float(po["first_turn_gap"])
                 if "first_turn_gap" in po and float(po["first_turn_gap"]) > 0
                 else pitch_mm)
    # 第一臂用 first_turn_gap，其余用 pitch；倒角损失按所有角计
    total_vertical = first_gap + (n_arms - 1) * pitch_mm
    corner_loss = 2.0 * n_arms * fillet_mm * (2.0 - math.pi / 2.0)
    arm_mm = (target_m * 1e3 - cl - total_vertical + corner_loss) / n_arms
    if arm_mm <= 0:
        raise ValueError(f"解出的 arm_length = {arm_mm * 1e3:.1f} µm ≤ 0，检查目标长度")
    comp.options["arm_length"] = f"{arm_mm:.9f}mm"

    comp.rebuild()
    # 1 nm 容差：长度是优化变量，日志里应和 spec 写在同一位上
    if abs(float(comp.centerline_length) * 1e-3 - target_m) > 1e-9:
        lo, hi = 1e-5, 20e-3
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            comp.options["arm_length"] = f"{mid * 1e3:.9f}mm"
            comp.rebuild()
            got = float(comp.centerline_length) * 1e-3
            if abs(got - target_m) < 1e-9:
                break
            if got < target_m:
                lo = mid
            else:
                hi = mid
    comp.rebuild()
    return float(comp.centerline_length)


def _tune_resonator(design, f_ghz: float, n_arms: int,
                    pitch_um: float = 20.5, gap_um: float = 5.0,
                    width_um: float = 10.0, extra_ext=None,
                    comp_name: str = "resonator") -> float:
    """目标频率 → 臂长（λ/4，近端短接到地）。返回最终 centerline_length（mm）。"""
    comp = design.components[comp_name]
    ext_m = float(design.parse_value(extra_ext)) * 1e-3 if extra_ext else 0.0
    target_m = length_for(f_ghz, "quarter") - ext_m
    if target_m <= 0:
        raise ValueError(f"res_freq_ghz={f_ghz}: 减去末端 {ext_m * 1e6:.0f} um 后长度非正")
    print(f"[tune] f0={f_ghz} GHz 总长={length_for(f_ghz, 'quarter') * 1e6:.1f} um "
          f"- 末端 {ext_m * 1e6:.0f} um = 枝节可用 {target_m * 1e6:.1f} um")
    return _set_arm_for_target(comp, target_m, n_arms)


def _tune_resonator_length(design, length, n_arms: int,
                           extra_ext=None, comp_name: str = "resonator") -> float:
    """目标腔长（最终中心线总长）→ 臂长。返回最终 centerline_length（mm）。

    这是优化时用的入口：直接给每单元的腔长，不再经过频率。
    """
    comp = design.components[comp_name]
    ext_m = float(design.parse_value(extra_ext)) * 1e-3 if extra_ext else 0.0
    L_mm = float(design.parse_value(length))
    target_m = L_mm * 1e-3 - ext_m
    if target_m <= 0:
        raise ValueError(f"目标腔长 {L_mm:.6f} mm 减去末端后非正")
    print(f"[tune] 目标腔长={L_mm:.6f} mm - 末端 {ext_m * 1e6:.0f} um "
          f"= 枝节可用 {target_m * 1e6:.1f} um")
    return _set_arm_for_target(comp, target_m, n_arms)
