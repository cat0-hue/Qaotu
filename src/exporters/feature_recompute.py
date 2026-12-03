# -*- coding: utf-8 -*-
"""特征点重算（离线层）：从实例参数/几何算 ``features``，不读网表里写死的 xy。

网表顶层 ``features`` 是导出时算好的绝对世界坐标；渲染端
``build_hfss.feature_fillet_targets`` 只按芯片分组。变量轴一动，短接端、
23° 等点不会跟着走，重倒角就失去正确目标。本模块提供纯函数：

* :func:`recompute_features` —— 给定 ``arm_i`` / ``res_length_i`` 或实验
  ``cl_i`` 轴取值，按实例参数与几何重算全部特征点；
* :func:`feature_drift_errors` —— 把重算结果与网表写死的 ``features``
  逐项比较；
* :func:`check_native_features` —— ``native_sweep`` 声明后：锚点必须与
  写死值一致（≤1e-6 µm），非锚点样本重算不得崩溃、类计数不得变化；
* :func:`movement_table` —— 轴包络内每类特征的最大位移；
* :func:`lc_fillet_summary` —— 实验 ``cl_i`` 轴下 ``res_shorted_end_ground``
  的仿射目标表达式（供报告与内网实验参考）。

边界：只做离线检查，不接 AEDT、不改默认导出/渲染路径。``L_c``（名字为
``L_c`` 的官方变量）仍禁止；实验轴固定叫 ``cl_i``，且只有
``allow_lc=True`` 时才接受。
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

#: 实验 L_c 只允许这两类特征点随轴移动（23° 尖角在窗口右沿，实测不动）。
LC_FILLET_CLASS = "res_shorted_end_ground"


def _parse_axis(axis: str, allow_lc: bool = False) -> tuple[str, int]:
    param = str(axis)
    lc = NS.LC_AXIS_RE.match(param)
    if lc:
        if not allow_lc:
            raise ValueError(f"{param}: 实验 L_c 轴默认禁止（需要 allow_lc=True）")
        return "cl", int(lc.group(1))
    if NS.COUPLING_NAME_RE.search(param):
        raise ValueError(f"{param}: L_c/耦合轴不在特征重算层开放")
    m = NS.AXIS_PARAM_RE.match(param)
    if not m:
        raise ValueError(f"{param}: 轴名必须形如 arm_i / res_length_i / cl_i")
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
    """按臂长重写臂段远端；右端固定、左端移动（与导出端改选项一致）。"""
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
        if extra and int(seg.get("index", -1)) == last:
            targets += [old_xl + extra, old_xl - extra]
        for key in ("x0_local_um", "x1_local_um"):
            value = float(seg[key])
            if any(abs(value - t) <= 1e-9 for t in targets):
                seg[key] = value + shift


def _instance_at_axis(inst: dict, kind: str, value_um: float,
                      anchor_axis_um: float | None) -> dict:
    """返回按轴取值更新过几何的实例副本；不改动传入实例。"""
    value = float(value_um)
    if not math.isfinite(value):
        raise ValueError(f"{inst.get('name')}: 轴取值不是有限数")
    out = copy.deepcopy(inst)
    if kind == "cl":
        if anchor_axis_um is None:
            raise ValueError(f"{out.get('name')}: cl 轴需要锚点耦合长度")
        _move_lc(out, value, float(anchor_axis_um))
        return out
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


def _move_lc(inst: dict, value: float, anchor: float) -> None:
    """实验 L_c：实例原点、耦合段、臂段端点按实测仿射关系移动。

    锚点 ``cl`` 下的局域几何：

    * 耦合段 ``x0 = -cl/2``（短接端），``x1 = +cl/2``（窗口右沿）；
    * 臂段远端 ``x_left = cl/2 - arm``，``arm = anchor_arm - Δcl/4``；
    * 末段带 ``last_arm_extra``，右端 ``x_right + extra``。

    ``Δcl = value - anchor`` 时：原点 ``-Δcl/2``；耦合左端 ``-Δcl/2``、
    右端 ``+Δcl/2``；臂远端 ``+3Δcl/4``；末段右端 ``+Δcl/2``。
    """
    dcl = float(value) - float(anchor)
    inst["pos_x_um"] = float(inst["pos_x_um"]) - 0.5 * dcl
    old_arm = float(inst["arm_length_um"])
    inst["arm_length_um"] = old_arm - 0.25 * dcl
    segs = inst.get("segments") or []
    cpl = next((s for s in segs if s.get("role") == "coupling"), None)
    if cpl is None:
        raise ValueError(f"{inst.get('name')}: 缺耦合段，无法按 cl 移动")
    x_right = float(cpl["x1_local_um"])
    x_left = float(cpl["x0_local_um"])
    cpl["x0_local_um"] = x_left - 0.5 * dcl
    cpl["x1_local_um"] = x_right + 0.5 * dcl
    extra = float(inst.get("last_arm_extra_um") or 0.0)
    arm_left = x_right - old_arm

    def _classify(x: float) -> float:
        if abs(x - x_right) <= 1e-9:
            return 0.5 * dcl
        if abs(x - arm_left) <= 1e-9:
            return 0.75 * dcl
        if extra and abs(x - (x_right + extra)) <= 1e-9:
            return 0.5 * dcl
        raise ValueError(
            f"{inst.get('name')}: 臂端点 x={x:.9f} 不在锚点几何 "
            f"x_left={arm_left:.9f} / x_right={x_right:.9f} 上")

    for seg in segs:
        if seg.get("role") != "arm":
            continue
        for key in ("x0_local_um", "x1_local_um"):
            seg[key] = float(seg[key]) + _classify(float(seg[key]))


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
                       order=FEATURE_ORDER,
                       allow_lc: bool = False) -> list[dict]:
    """从实例参数/几何重算 ``features``（``class/owner/chip/xy``）。

    ``axis`` 为空时按网表当前实例参数重算（锚点路径）。给 ``arm_i`` /
    ``res_length_i`` / ``cl_i`` 与取值时，只更新 ``u{i}_res`` 再重算；
    其余实例不动。``cl_i`` 是实验轴，必须传 ``allow_lc=True``。
    """
    # 只有目标实例会被改写；其余实例只读，不做深拷贝。
    insts = list(_unit_instances(netlist))
    if axis is None:
        if value_um is not None:
            raise ValueError("给了 value_um 但没给 axis")
    else:
        kind, unit = _parse_axis(axis, allow_lc=allow_lc)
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
    """把重算结果与网表写死的 ``features`` 逐项对照；空列表 = 一致。"""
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
    """逐类汇总 ``sample`` 相对 ``reference`` 的最大位移（µm）。"""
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
                   anchor_axis_um: float | None = None,
                   allow_lc: bool = False) -> list[dict]:
    """轴包络内的实测移动表：每个取值 × 每个特征类的最大位移。"""
    base = recompute_features(netlist)
    anchor = anchor_axis_um
    if anchor is None:
        anchor = _axis_anchor(netlist, str(axis))
    rows: list[dict] = []
    for value in values_um:
        got = recompute_features(netlist, axis, float(value),
                                 anchor_axis_um=anchor, allow_lc=allow_lc)
        for row in compare_features(base, got):
            rows.append({"axis": str(axis), "value_um": float(value), **row})
    return rows


def check_native_features(netlist: dict, *, tol: float = TOL_UM,
                          allow_lc: bool = False) -> list[str]:
    """``native_sweep`` 声明后的特征点离线门禁；空列表 = 通过。

    * 锚点：重算必须与网表 ``features`` 逐项一致（≤ ``tol``）；
    * 非锚点（``lo_um`` / ``hi_um``）：重算不得崩溃，类计数不得变化；
    * 没有 ``native_sweep`` 的旧网表直接通过。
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
            _parse_axis(param, allow_lc=allow_lc)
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
                                         anchor_axis_um=anchor,
                                         allow_lc=allow_lc)
            except Exception as exc:                    # noqa: BLE001
                errs.append(f"{param}={value:g}: 重算失败 "
                            f"{type(exc).__name__}: {exc}")
                continue
            counts = _class_counts(got)
            if counts != base_counts:
                errs.append(f"{param}={value:g}: 特征类计数变化 "
                            f"{base_counts} -> {counts}")
    return errs


def lc_fillet_summaries(netlist: dict, params) -> dict:
    """多个 ``cl_i`` 轴的短接端重算摘要。

    单轴时返回与 :func:`lc_fillet_summary` 相同的结构（兼容旧块）；多轴
    时返回 ``{"class": ..., "units": [每单元摘要, ...]}``，每单元自己按
    ``cl_i`` 重算，不共用 u0 的目标。
    """
    params = [str(p) for p in (params or [])]
    if len(params) == 1:
        return lc_fillet_summary(netlist, params[0])
    return {
        "class": LC_FILLET_CLASS,
        "units": [lc_fillet_summary(netlist, p) for p in params],
        "note": ("离线重算：每单元短接端 x 随本单元 −Δcl_i；AEDT fillet 在"
                 "变量更新后仍需按新目标重选顶点，内网验证"),
    }


def lc_fillet_summary(netlist: dict, param: str = "cl_0") -> dict:
    """实验 ``cl_i`` 轴下 ``res_shorted_end_ground`` 的仿射目标。

    短接端全局 x 随 ``−Δcl`` 移动，y 不动；23° 尖角在窗口右沿不动。
    返回的 ``expression`` 与锚点网表一致，供报告/内网实验核对；AEDT 的
    fillet 仍是建模型时按顶点选一次，变量更新后是否自动跟随需内网验证。
    """
    kind, unit = _parse_axis(param, allow_lc=True)
    if kind != "cl":
        raise ValueError(f"{param}: 不是 cl 轴")
    anchor = _axis_anchor(netlist, param)
    if anchor is None:
        raise ValueError(f"{param}: 网表 native_sweep 缺锚点")
    anchor_feats = [
        f for f in recompute_features(netlist)
        if f.get("class") == LC_FILLET_CLASS and f.get("owner") == f"u{unit}_res"
    ]
    if not anchor_feats:
        raise ValueError(f"{param}: 找不到 {LC_FILLET_CLASS} 特征点")
    xs = [float(f["xy"][0]) for f in anchor_feats]
    ys = [float(f["xy"][1]) for f in anchor_feats]
    expr = NS._linear_expr(xs[0] + anchor, -1.0, param)
    points = []
    for value in (float(anchor) - 10.0, float(anchor), float(anchor) + 40.0):
        feats = [
            f for f in recompute_features(netlist, param, value,
                                          anchor_axis_um=anchor,
                                          allow_lc=True)
            if f.get("class") == LC_FILLET_CLASS
            and f.get("owner") == f"u{unit}_res"
        ]
        points.append({
            "cl_um": value,
            "xy": [f["xy"] for f in feats],
        })
    return {
        "unit": unit,
        "class": LC_FILLET_CLASS,
        "param": param,
        "anchor_um": float(anchor),
        "anchor_xy": [[float(x), float(y)] for x, y in zip(xs, ys)],
        "expression": expr,
        "delta_x_per_um": -1.0,
        "samples": points,
        "note": ("离线重算：短接端 x 随 −Δcl；AEDT fillet 在变量更新后"
                 "仍需按新目标重选顶点，内网验证"),
    }
