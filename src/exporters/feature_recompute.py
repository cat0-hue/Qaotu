# -*- coding: utf-8 -*-
"""特征点重算（离线层）：从实例参数/几何算 ``features``，不读网表里写死的 xy。

网表顶层 ``features`` 是导出时算好的绝对世界坐标（82 点 / 7 类）；渲染端
``build_hfss.feature_fillet_targets`` 只按芯片分组，不重算。变量轴一动，
短接端、23° 等点不会跟着走，重倒角就失去正确目标。本模块提供纯函数：

* :func:`recompute_features` —— 给定网表与 ``arm_i`` / ``res_length_i``
  轴取值，按实例参数与几何重算全部特征点；
* :func:`feature_drift_errors` —— 把重算结果与网表写死的 ``features``
  逐项比较，手改网表或几何/特征不同步时能报出来；
* :func:`check_native_features` —— ``native_sweep`` 声明后：锚点必须与
  写死值一致（≤1e-6 µm），非锚点样本重算不得崩溃、类计数不得变化；
* :func:`movement_table` —— 轴包络内每类特征的最大位移，供实测表使用。

边界：只做离线检查，不接 AEDT、不改默认导出/渲染路径。``L_c`` 轴仍禁止；
本层遇到耦合轴名直接报错，不悄悄算出“看起来能用”的点。
"""
from __future__ import annotations

import copy
import math

from . import declarations as D
from .contribution import instance_features
from ..toolbox_metal import cpw, native_sweep as NS

#: 与 ``netlist._features`` 的默认顺序一致（``assemble`` 的 ``feature_order``）。
FEATURE_ORDER = ("resonator", "cbit", "purcell_filter")

#: 锚点/对照比较容差（µm）。网表 xy 保留 6 位小数，重算走同一舍入。
TOL_UM = 1e-6


def _parse_axis(axis: str) -> tuple[str, int]:
    param = str(axis)
    if NS.COUPLING_NAME_RE.search(param):
        raise ValueError(f"{param}: L_c/耦合轴不在特征重算层开放")
    m = NS.AXIS_PARAM_RE.match(param)
    if not m:
        raise ValueError(f"{param}: 轴名必须形如 arm_i / res_length_i")
    return m.group(1), int(m.group(2))


def _unit_instances(netlist: dict) -> list[dict]:
    insts = netlist.get("instances") or []
    if not isinstance(insts, list):
        raise ValueError("instances 必须是列表")
    return insts


def _target_instance(netlist: dict, unit: int) -> dict:
    wanted = f"u{unit}_res"
    for inst in _unit_instances(netlist):
        if isinstance(inst, dict) and inst.get("name") == wanted:
            return inst
    raise ValueError(f"网表缺谐振器实例 {wanted}")


def _axis_anchor(netlist: dict, axis: str) -> float | None:
    """从 ``native_sweep.axes`` 取该轴的锚点值；没有块返回 ``None``。"""
    block = netlist.get("native_sweep")
    if not isinstance(block, dict):
        return None
    for ax in block.get("axes") or []:
        if isinstance(ax, dict) and str(ax.get("param")) == axis:
            try:
                return float(ax["anchor_um"])
            except (KeyError, TypeError, ValueError):
                return None
    return None


def _move_arm(inst: dict, new_arm_um: float) -> None:
    """按臂长重写臂段远端；右端固定、左端移动（与导出端改选项一致）。

    几何事实：``xl = x1 - arm``。臂段里落在旧 ``xl``（或末段
    ``xl ± last_arm_extra``）上的端点整体平移 ``xl_new - xl_old``。
    """
    old_arm = float(inst["arm_length_um"])
    segs = inst.get("segments") or []
    cpl = next((s for s in segs if s.get("role") == "coupling"), None)
    if cpl is None:
        raise ValueError(f"{inst.get('name')}: 缺耦合段，无法按臂长移动")
    x1 = float(cpl["x1_local_um"])
    old_xl, new_xl = x1 - old_arm, x1 - float(new_arm_um)
    shift = new_xl - old_xl
    if shift == 0.0:
        return
    extra = float(inst.get("last_arm_extra_um") or 0.0)
    arms = [s for s in segs if s.get("role") == "arm"]
    last = max((int(s.get("index", -1)) for s in arms), default=-1)
    for seg in arms:
        targets = [old_xl]
        # 只有末段带 last_arm_extra（沿当前臂方向再延长）；其余臂端在 xl。
        if extra and int(seg.get("index", -1)) == last:
            targets += [old_xl + extra, old_xl - extra]
        for key in ("x0_local_um", "x1_local_um"):
            value = float(seg[key])
            if any(abs(value - t) <= 1e-9 for t in targets):
                seg[key] = value + shift


def _instance_at_axis(inst: dict, kind: str, value_um: float,
                      anchor_axis_um: float | None) -> dict:
    """返回按轴取值更新过臂长的实例副本；不改动传入实例。"""
    value = float(value_um)
    if not math.isfinite(value):
        raise ValueError(f"{inst.get('name')}: 轴取值不是有限数")
    out = copy.deepcopy(inst)
    old_arm = out.get("arm_length_um")
    if old_arm is None:
        raise ValueError(f"{out.get('name')}: 缺 arm_length_um，无法按轴重算")
    if kind == "arm":
        new_arm = value
    else:
        if anchor_axis_um is None:
            raise ValueError(
                f"{out.get('name')}: res_length 轴需要锚点值 "
                "（native_sweep.axes[].anchor_um 或 anchor_axis_um）")
        n_arms = int(out.get("n_arms") or 4)
        if n_arms <= 0:
            raise ValueError(f"{out.get('name')}: n_arms={n_arms} 非法")
        new_arm = float(old_arm) + (value - float(anchor_axis_um)) / n_arms
    _move_arm(out, new_arm)
    out["arm_length_um"] = new_arm
    return out


def _feature_classes(netlist: dict, classes) -> set:
    """与 ``netlist._features`` 相同的类过滤；显式传入时原样使用。"""
    if classes is not None:
        return set(classes)
    splice = netlist.get("splice") or {}
    raw = ((splice.get("fillet") or {}).get("classes")
           or splice.get("fillet_feature_classes") or [])
    return {c.get("class") for c in raw
            if isinstance(c, dict) and c.get("class")}


def _declaration_map(netlist: dict) -> dict | None:
    block = netlist.get("declarations")
    if isinstance(block, dict) and isinstance(block.get("instances"), dict):
        return block["instances"]
    return None


def _feature_recipe(inst: dict, decls: dict | None) -> str | None:
    name = str(inst.get("name") or "")
    if decls is not None:
        entry = decls.get(name)
        if isinstance(entry, dict):
            return entry.get("feature_recipe")
    decl = D.legacy_decl(inst.get("kind"), None, name) or {}
    return decl.get("feature_recipe")


def recompute_features(netlist: dict, axis: str | None = None,
                       value_um: float | None = None, *,
                       anchor_axis_um: float | None = None,
                       classes=None,
                       order=FEATURE_ORDER) -> list[dict]:
    """从实例参数/几何重算 ``features``（``class/owner/chip/xy``）。

    ``axis`` 为空时按网表当前实例参数重算（锚点路径）。给 ``arm_i`` /
    ``res_length_i`` 与取值时，只更新 ``u{i}_res`` 的臂长再重算；其余实例
    不动。``res_length_i`` 的取值是腔长，锚点腔长由 ``anchor_axis_um`` 或
    网表 ``native_sweep.axes[].anchor_um`` 提供，臂长按 ``Δarm = Δres/n_arms``
    派生（与导出端一致）。

    返回值按 :data:`FEATURE_ORDER`（谐振器 → Cbit → PF）和实例顺序排列，
    与网表导出顺序一致；坐标保留 6 位小数，不读取网表写死的 ``xy``。
    """
    # 只有目标实例会被改写；其余实例只读，不做深拷贝（默认网表实例很大）。
    insts = list(_unit_instances(netlist))
    if axis is None:
        if value_um is not None:
            raise ValueError("给了 value_um 但没给 axis")
    else:
        kind, unit = _parse_axis(axis)
        idx = next((k for k, inst in enumerate(insts)
                    if isinstance(inst, dict)
                    and inst.get("name") == f"u{unit}_res"), None)
        if idx is None:
            raise ValueError(f"网表缺谐振器实例 u{unit}_res")
        anchor = anchor_axis_um
        if anchor is None:
            anchor = _axis_anchor(netlist, str(axis))
        if value_um is None:
            if kind == "arm":
                value_um = float(insts[idx]["arm_length_um"])
            elif anchor is not None:
                value_um = float(anchor)
            else:
                raise ValueError(
                    f"{axis}: 缺取值，且网表没有 native_sweep 锚点可退回")
        insts[idx] = _instance_at_axis(insts[idx], kind, value_um, anchor)

    cls = _feature_classes(netlist, classes)
    decls = _declaration_map(netlist)
    out: list[dict] = []
    for recipe in order:
        for inst in insts:
            if not isinstance(inst, dict):
                continue
            if _feature_recipe(inst, decls) != recipe:
                continue
            out.extend(instance_features(inst, cls, recipe))
    return out


def _feature_key(feat: dict) -> tuple:
    return (str(feat.get("class")), str(feat.get("owner")),
            str(feat.get("chip")))


def feature_drift_errors(netlist: dict, *, tol: float = TOL_UM) -> list[str]:
    """把重算结果与网表写死的 ``features`` 逐项对照；空列表 = 一致。

    只读；不写回网表、不改默认路径。手改 xy、换几何但没重导出、或实例
    参数与特征点不同步都会在这里报出来。
    """
    try:
        got = recompute_features(netlist)
    except Exception as exc:                            # noqa: BLE001
        return [f"features 重算失败: {type(exc).__name__}: {exc}"]
    want = netlist.get("features") or []
    if not isinstance(want, list):
        return ["features 必须是列表"]
    bad: list[str] = []
    if len(got) != len(want):
        bad.append(f"features 数量: 重算 {len(got)} != 网表 {len(want)}")
    for i, (g, w) in enumerate(zip(got, want)):
        if not isinstance(w, dict):
            bad.append(f"features[{i}] 不是对象")
            continue
        if _feature_key(g) != _feature_key(w):
            bad.append(
                f"features[{i}] 元数据: 重算 {_feature_key(g)} != 网表 {_feature_key(w)}")
        try:
            gx, gy = (float(v) for v in g["xy"])
            wx, wy = (float(v) for v in w["xy"])
        except (KeyError, TypeError, ValueError):
            bad.append(f"features[{i}] {g.get('class')}: xy 不是两个数")
            continue
        dx, dy = abs(gx - wx), abs(gy - wy)
        if max(dx, dy) > float(tol):
            bad.append(
                f"features[{i}] {g.get('class')}/{g.get('owner')}: "
                f"重算 [{gx:.6f}, {gy:.6f}] 与网表 [{wx:.6f}, {wy:.6f}] "
                f"不符 (Δx={dx:.6g}, Δy={dy:.6g} µm)")
    return bad


def _class_counts(features: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for feat in features:
        cls = str(feat.get("class"))
        out[cls] = out.get(cls, 0) + 1
    return out


def compare_features(reference: list[dict], sample: list[dict], *,
                     tol: float = TOL_UM) -> list[dict]:
    """逐类汇总 ``sample`` 相对 ``reference`` 的最大位移（µm）。

    要求两份特征点结构一致（数量、顺序、class/owner/chip）；不一致抛错，
    避免“对不上却报 0 位移”。
    """
    if len(reference) != len(sample):
        raise ValueError(
            f"特征点数量不同: {len(reference)} != {len(sample)}")
    rows: dict[str, dict] = {}
    for i, (ref, got) in enumerate(zip(reference, sample)):
        if _feature_key(ref) != _feature_key(got):
            raise ValueError(
                f"features[{i}] 结构不同: {_feature_key(ref)} != {_feature_key(got)}")
        cls = str(ref.get("class"))
        row = rows.setdefault(cls, {
            "class": cls, "n": 0, "max_dx_um": 0.0,
            "max_dy_um": 0.0, "max_norm_um": 0.0})
        dx = float(got["xy"][0]) - float(ref["xy"][0])
        dy = float(got["xy"][1]) - float(ref["xy"][1])
        row["n"] += 1
        row["max_dx_um"] = max(row["max_dx_um"], abs(dx))
        row["max_dy_um"] = max(row["max_dy_um"], abs(dy))
        row["max_norm_um"] = max(row["max_norm_um"], math.hypot(dx, dy))
    return [rows[cls] for cls in sorted(rows)]


def movement_table(netlist: dict, axis: str,
                   values_um, *,
                   anchor_axis_um: float | None = None) -> list[dict]:
    """轴包络内的实测移动表：每个取值 × 每个特征类的最大位移。"""
    base = recompute_features(netlist)
    anchor = anchor_axis_um
    if anchor is None:
        anchor = _axis_anchor(netlist, str(axis))
    rows: list[dict] = []
    for value in values_um:
        got = recompute_features(netlist, axis, float(value),
                                 anchor_axis_um=anchor)
        for row in compare_features(base, got):
            rows.append({"axis": str(axis), "value_um": float(value), **row})
    return rows


def check_native_features(netlist: dict, *, tol: float = TOL_UM) -> list[str]:
    """``native_sweep`` 声明后的特征点离线门禁；空列表 = 通过。

    * 锚点：重算必须与网表 ``features`` 逐项一致（≤ ``tol``）；
    * 非锚点（``lo_um`` / ``hi_um``）：重算不得崩溃，类计数不得变化；
    * 没有 ``native_sweep`` 的旧网表直接通过（默认导出不受影响）。
    """
    block = netlist.get("native_sweep")
    if not block:
        return []
    if not isinstance(block, dict):
        return ["native_sweep 必须是对象"]
    errs = feature_drift_errors(netlist, tol=tol)
    try:
        base = recompute_features(netlist)
    except Exception:                                   # noqa: BLE001
        return errs                               # 已由 feature_drift_errors 报
    base_counts = _class_counts(base)
    for ax in block.get("axes") or []:
        if not isinstance(ax, dict):
            errs.append("native_sweep.axes 含非对象")
            continue
        param = str(ax.get("param") or "")
        try:
            _parse_axis(param)
        except ValueError as exc:
            errs.append(str(exc))
            continue
        try:
            anchor = float(ax["anchor_um"])
        except (KeyError, TypeError, ValueError):
            errs.append(f"{param}: 缺 anchor_um")
            continue
        for key in ("lo_um", "hi_um"):
            try:
                value = float(ax[key])
            except (KeyError, TypeError, ValueError):
                errs.append(f"{param}: 缺 {key}")
                continue
            try:
                got = recompute_features(netlist, param, value,
                                         anchor_axis_um=anchor)
            except Exception as exc:                    # noqa: BLE001
                errs.append(f"{param}={value:g}: 重算失败 "
                            f"{type(exc).__name__}: {exc}")
                continue
            counts = _class_counts(got)
            if counts != base_counts:
                errs.append(f"{param}={value:g}: 特征类计数变化 "
                            f"{base_counts} -> {counts}")
    return errs
