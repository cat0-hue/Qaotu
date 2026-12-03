# -*- coding: utf-8 -*-
"""Cbit 蚀刻原生 pad-offset 图元配方的验收与 opt-in 接线（不连 AEDT）。

* 配方由 ``toolbox_metal/cbit_pad_recipe.py`` 给出（圆 + 横臂 1.5 圆角矩形
  + 脖子直角矩形）；bar/圆 4 个凹角在组件里保持尖角，由导出端特征类
  ``cbit_bar_circle_concave`` 在 unite 后交给 HFSS 倒 1.5 µm；
* 参考是 u10 网表里 Cbit 的 ``local_contours.etch``（184 点未卫生环）与
  ``merged_etches.etch_C_chip``（每面 180 点、10 面）；
* 验收线：最大偏差 ≤ 0.05 µm，``cbit_gap_CD`` 特征点差 ≤ 0.01 µm；
  不过则 ``select_source`` 明确回退轮廓；
* ``build_hfss.py --cbit-etch-primitives`` 是显式 opt-in：每颗 Cbit 在实例
  CS 建 1 圆 + 2 矩形 + 4 凹角补片、unite 成一个 subtract 工具，注册同一
  ``etch_group``；默认路径不调用，三份交付网表哈希与 571 座桥按新设计固定；
* 假 AEDT 记录 CreateCircle / polyline / unite，并验证建面或 unite 失败时
  整组回退到现有合并轮廓。

用法（Qaotu 工作树根目录）::

    PYTHONPATH='..;.' python src/tests/test_cbit_pad_recipe.py
"""
from __future__ import annotations

import copy
import fnmatch
import hashlib
import json
import math
from pathlib import Path

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from Qaotu.src.tests.arch_hooks import load_build_hfss, run_as_script
from Qaotu.src.toolbox_metal import cbit_pad_recipe as CR
from Qaotu.src.toolbox_metal import cpw

HERE = Path(__file__).resolve().parents[2]          # .../Qaotu
SRC = HERE / "src"
OUT = SRC / "out"

DELIVERY = {
    "u10_netlist.json":
        "289e93b14d339dc4ac5178b44c24c42564f0f3d6b38c9ed8a41e44f61e191a30",
    "sample_netlist.json":
        "3ffc8cceaa0d0cf65d5cba7130e5cd8c0a9158822b9e166b72ff4e971985ebd1",
    "swapped_netlist.json":
        "a88935484577af0478825d2e54857b3f5d1e40a6d88ccdad832a96436a9d5be1",
}


def _netlist() -> dict:
    return json.loads((OUT / "u10_netlist.json").read_text(encoding="utf-8"))


def _cbit_instances(nl: dict) -> list[dict]:
    return [i for i in nl.get("instances") or [] if i.get("kind") == "cbit"]


def _raw_etch_local(inst: dict) -> Polygon:
    row = next(r for r in inst["local_contours"] if r["row"] == "etch")
    return Polygon(row["local_rings"][0]["exterior"])


def _raw_pad_local(inst: dict) -> Polygon:
    row = next(r for r in inst["local_contours"] if r["row"] == "pad")
    return Polygon(row["local_rings"][0]["exterior"])


def _merged_c_group(nl: dict) -> dict:
    return next(g for g in nl["merged_etches"] if g["group"] == "etch_C_chip")


def _merged_c_surfaces(nl: dict) -> list[Polygon]:
    group = _merged_c_group(nl)
    return [Polygon(s["exterior"], s.get("holes") or [])
            for s in group["merged_surfaces"]]


def _primitive_polygon(prim: dict,
                       circle_quad_segs: int = 2048,
                       arc_sagitta_um: float = 1e-5) -> Polygon:
    """把一个配方图元离散成闭合面；圆弧用极小弦高，近似 AEDT 的真弧。"""
    if prim["type"] == "circle":
        return Point(prim["center"]).buffer(
            prim["r"], quad_segs=circle_quad_segs)
    if prim["type"] in ("rounded_rectangle", "corner_fillet"):
        ring = cpw.segments_to_ring(CR.primitive_segments(prim),
                                    sagitta_um=arc_sagitta_um)
        return Polygon(ring)
    raise AssertionError(f"测试不处理图元类型 {prim['type']!r}")


def _recipe_polygon(prims: list[dict] | None = None) -> Polygon:
    prims = CR.etch_primitives() if prims is None else prims
    union = unary_union([_primitive_polygon(p) for p in prims])
    # 圆与补片各自离散，接缝处会留下 <1e-5 µm² 的碎洞；真实 AEDT 用
    # 真圆弧，接缝严格重合。这里按 1e-3 µm 清理离散化残差，远小于 0.05 µm
    # 验收线，不改变轮廓。
    cleaned = union.buffer(1e-3, join_style=1).buffer(-1e-3, join_style=1)
    if cleaned.geom_type == "MultiPolygon":
        cleaned = max(cleaned.geoms, key=lambda g: g.area)
    if cleaned.interiors:
        holes = [Polygon(h).area for h in cleaned.interiors]
        assert max(holes) < 1e-4, f"配方出现真实孔：{holes}"
        cleaned = Polygon(cleaned.exterior)
    return cleaned


def _world_pts(pts, inst: dict):
    return cpw.transform_points(
        pts, inst.get("orientation_deg", 0.0),
        inst.get("pos_x_um", 0.0), inst.get("pos_y_um", 0.0))


def _world_polygon(poly: Polygon, inst: dict) -> Polygon:
    return Polygon(_world_pts(list(poly.exterior.coords), inst))


def _world_to_local_pts(pts, inst: dict):
    th = -math.radians(inst.get("orientation_deg", 0.0))
    c, s = math.cos(th), math.sin(th)
    ox, oy = inst.get("pos_x_um", 0.0), inst.get("pos_y_um", 0.0)
    out = []
    for x, y in pts:
        dx, dy = x - ox, y - oy
        out.append((dx * c - dy * s, dx * s + dy * c))
    return out


def _max_dist(coords, geom) -> float:
    try:
        from shapely import distance as sh_distance
        from shapely import points as sh_points
        return float(max(sh_distance(sh_points(coords), geom.boundary)))
    except Exception:                                   # noqa: BLE001
        return max(geom.boundary.distance(Point(p)) for p in coords)


def _compare(a: Polygon, b: Polygon) -> dict:
    forward = _max_dist(list(a.exterior.coords), b)
    reverse = _max_dist(list(b.exterior.coords), a)
    return {
        "hausdorff_um": a.hausdorff_distance(b),
        "forward_um": forward,
        "reverse_um": reverse,
        "max_deviation_um": max(a.hausdorff_distance(b), forward, reverse),
        "area_delta_um2": a.area - b.area,
    }


def _max_radial_um(points, target_um: float, band_um: float = 5.0,
                   bar_half_um: float = 11.0, neck_half_um: float = 10.0,
                   margin_um: float = 2.0) -> float:
    """外圆 r=target 上的最大径向偏差。

    bar 两侧的凹角补片和脖子接点会伸出/缩进外圆（半径 59–61）；它们不是
    圆盘误差，按局部坐标排除后再算径向。
    """
    values = []
    for p in points:
        dr = math.hypot(p[0], p[1])
        if abs(dr - target_um) > band_um:
            continue
        if abs(p[1]) <= bar_half_um + margin_um:
            continue
        if p[1] < 0 and abs(p[0]) <= neck_half_um + margin_um:
            continue
        values.append(abs(dr - target_um))
    return max(values) if values else 0.0


def _worst_metrics(nl: dict) -> dict:
    """逐实例比较：配方 vs 原始 184 点环、配方 vs 合并 180 点面。"""
    prims = CR.etch_primitives()
    recipe_local = _recipe_polygon(prims)
    instances = _cbit_instances(nl)
    surfaces = _merged_c_surfaces(nl)
    assert len(instances) == 10, f"Cbit 实例数 {len(instances)} != 10"
    assert len(surfaces) == 10, f"etch_C_chip 面数 {len(surfaces)} != 10"
    # merged_surfaces 的点列含闭合点；180 是文档口径。
    merged_group = _merged_c_group(nl)
    assert all(len(s["exterior"]) == 180
               for s in merged_group["merged_surfaces"]), \
        [len(s["exterior"]) for s in merged_group["merged_surfaces"]]

    raw_metrics = []
    merged_metrics = []
    outer_r = prims[0]["r"]
    raw_radial = 0.0
    merged_radial = 0.0
    for inst in instances:
        raw = _raw_etch_local(inst)
        raw_row = next(r for r in inst["local_contours"] if r["row"] == "etch")
        # local_contours 的点列含闭合点；184 是文档口径。
        assert len(raw_row["local_rings"][0]["exterior"]) == 184, (
            len(raw_row["local_rings"][0]["exterior"]))
        raw_metrics.append(_compare(recipe_local, raw))
        raw_radial = max(raw_radial, _max_radial_um(raw.exterior.coords,
                                                    outer_r))

        recipe_world = _world_polygon(recipe_local, inst)
        nearest = min(surfaces, key=lambda s: s.centroid.distance(
            recipe_world.centroid))
        assert nearest.centroid.distance(recipe_world.centroid) < 1.0, (
            f"{inst['name']}: 最近的合并面不是该单元（"
            f"{nearest.centroid.distance(recipe_world.centroid):.3g} µm）")
        merged_metrics.append(_compare(recipe_world, nearest))
        merged_radial = max(
            merged_radial,
            _max_radial_um(
                _world_to_local_pts(list(nearest.exterior.coords), inst),
                outer_r))

    def worst(items):
        return max(items, key=lambda m: m["max_deviation_um"])

    return {
        "raw": worst(raw_metrics),
        "merged": worst(merged_metrics),
        "radial_raw_um": raw_radial,
        "radial_merged_um": merged_radial,
        "area_delta_raw_um2": max(abs(m["area_delta_um2"])
                                  for m in raw_metrics),
        "area_delta_merged_um2": max(abs(m["area_delta_um2"])
                                     for m in merged_metrics),
    }


def _feature_delta(nl: dict) -> dict:
    """配方特征点 vs 网表 ``features.cbit_gap_CD``（世界坐标）。"""
    by_owner: dict[str, list[tuple[float, float]]] = {}
    for f in nl.get("features") or []:
        if f.get("class") == "cbit_gap_CD":
            by_owner.setdefault(str(f["owner"]), []).append(tuple(f["xy"]))
    worst = 0.0
    recipe_local = _recipe_polygon()
    boundary_to_feature = 0.0
    for inst in _cbit_instances(nl):
        local = CR.feature_points(inst["r_pad_um"], inst["feed_width_um"],
                                  inst["gap_um"])
        world = _world_pts(local, inst)
        got = by_owner.get(inst["name"])
        assert got and len(got) == 2, f"{inst['name']}: cbit_gap_CD 特征点缺失"
        for point in world:
            worst = max(worst, min(math.dist(point, g) for g in got))
        world_poly = _world_polygon(recipe_local, inst)
        for point in world:
            boundary_to_feature = max(
                boundary_to_feature,
                world_poly.boundary.distance(Point(point)))
    return {"feature_delta_um": worst,
            "feature_to_recipe_boundary_um": boundary_to_feature}


def _arc_sample_dev(poly: Polygon, center, radius: float,
                    a0_deg: float, a1_deg: float, n: int = 40) -> float:
    """检查 ``poly`` 边界上存在一段圆心/半径给定的短弧。"""
    vals = []
    for k in range(n + 1):
        a = math.radians(a0_deg + (a1_deg - a0_deg) * k / n)
        p = Point(center[0] + radius * math.cos(a),
                  center[1] + radius * math.sin(a))
        vals.append(poly.boundary.distance(p))
    return max(vals)


def _short_arc_angles(center, p0, p1):
    a0 = math.degrees(math.atan2(p0[1] - center[1], p0[0] - center[0]))
    a1 = math.degrees(math.atan2(p1[1] - center[1], p1[0] - center[0]))
    sweep = a1 - a0
    while sweep > 180:
        sweep -= 360
    while sweep < -180:
        sweep += 360
    return a0, a0 + sweep


# ---------------------------------------------------------------- 图元
def test_recipe_is_three_primitives_and_closes():
    prims = CR.etch_primitives()
    assert [p["type"] for p in prims] == [
        "circle", "rounded_rectangle", "rounded_rectangle"], prims
    disk, bar, neck = prims
    assert disk["r"] == 60.0 and disk["center"] == [0.0, 0.0], disk
    # 横臂端部圆角 = 金属的 1.5，不是 6.5；四角圆心 = 金属角 + (±5, ±5)。
    assert bar["size"] == [260.0, 22.0] and bar["corner_radius"] == 1.5, bar
    # 脖子底部直角，不是 5 µm 圆角。
    assert neck["size"] == [20.0, 30.0] and neck["corner_radius"] == 0.0, neck
    assert neck["center"] == [0.0, -65.0], neck

    for prim in prims[1:]:
        segs = CR.primitive_segments(prim)
        cpw.check_closed_segments(segs)
        ring = cpw.segments_to_ring(segs, sagitta_um=1e-6)
        poly = Polygon(ring)
        assert poly.is_valid and poly.area > 0, prim["name"]

    recipe = _recipe_polygon(prims)
    assert recipe.geom_type == "Polygon", recipe.geom_type
    assert recipe.is_valid and recipe.area > 0
    assert not recipe.interiors, "配方不应产生孔"
    # 圆 + 横臂 + 脖子必须真连成一张面。
    assert all(recipe.contains(Point(*p["center"])) for p in prims)


def test_recipe_segments_fit_renderer_arc_ring():
    """图元段可直接走渲染端 ``_create_arc_ring`` 的 polyline 路径。"""
    from Qaotu.src.tests.arch_hooks import load_build_hfss
    bh = load_build_hfss()
    for prim in CR.etch_primitives()[1:]:
        segs = CR.primitive_segments(prim)
        ordered = bh._ensure_line_ends(segs)
        assert ordered is not None, prim["name"]
        # _ensure_line_ends 把一条直线对半切，保证收口不发生在线段中间。
        kind = lambda sg: sg.get("kind") or sg.get("type")  # noqa: E731
        assert kind(ordered[0]) == "line" and kind(ordered[-1]) == "line"
        pts, kinds = bh._segments_pts(ordered, 0.0)
        if prim["type"] == "corner_fillet":
            assert kinds.count("Arc") == 2, kinds
        else:
            expected = 4 if prim["corner_radius"] > 0 else 0
            assert kinds.count("Arc") == expected, kinds
        expect = 1 + sum(1 if k == "Line" else 2 for k in kinds)
        assert len(pts) == expect, (prim["name"], len(pts), expect)
        assert all(len(p) == 3 for p in pts)


def test_recipe_matches_current_etch_contour():
    nl = _netlist()
    metrics = _worst_metrics(nl)
    features = _feature_delta(nl)
    report = dict(metrics, **features)
    worst_dev = max(metrics["merged"]["max_deviation_um"],
                    metrics["radial_merged_um"])
    report = dict(report, decision=CR.select_source(
        worst_dev,
        features["feature_delta_um"],
        metrics["area_delta_merged_um2"]))
    print("Cbit 图元配方验收：")
    print(json.dumps(report, ensure_ascii=False, indent=2))

    # 原始未卫生环与合并后的 180 点面都要过同一条验收线；径向也算。
    assert metrics["raw"]["max_deviation_um"] <= CR.MAX_DEVIATION_UM, (
        f"配方 vs 原始轮廓最大偏差 "
        f"{metrics['raw']['max_deviation_um']:.6g} µm 超过 "
        f"{CR.MAX_DEVIATION_UM} µm")
    assert metrics["merged"]["max_deviation_um"] <= CR.MAX_DEVIATION_UM, (
        f"配方 vs 合并 180 点面最大偏差 "
        f"{metrics['merged']['max_deviation_um']:.6g} µm 超过 "
        f"{CR.MAX_DEVIATION_UM} µm")
    assert metrics["radial_raw_um"] <= CR.MAX_DEVIATION_UM, (
        f"配方 vs 原始轮廓最大径向偏差 {metrics['radial_raw_um']:.6g} µm "
        f"超过 {CR.MAX_DEVIATION_UM} µm")
    assert metrics["radial_merged_um"] <= CR.MAX_DEVIATION_UM, (
        f"配方 vs 合并面最大径向偏差 {metrics['radial_merged_um']:.6g} µm "
        f"超过 {CR.MAX_DEVIATION_UM} µm")
    assert features["feature_delta_um"] <= CR.MAX_FEATURE_DELTA_UM, (
        f"cbit_gap_CD 特征点差 {features['feature_delta_um']:.6g} µm 超过 "
        f"{CR.MAX_FEATURE_DELTA_UM} µm")
    assert report["decision"]["source"] == "recipe", report["decision"]


def test_acceptance_falls_back_when_out_of_tolerance():
    assert CR.select_source(0.05, 0.01)["source"] == "recipe"
    assert CR.select_source(0.0166, 1e-12)["source"] == "recipe"

    over_dev = CR.select_source(0.0500001, 0.0)
    assert over_dev["source"] == "contour" and over_dev["reasons"], over_dev

    over_feature = CR.select_source(0.0, 0.0100001)
    assert over_feature["source"] == "contour" and over_feature["reasons"], \
        over_feature

    not_finite = CR.select_source(float("nan"), 0.0)
    assert not_finite["source"] == "contour", not_finite


def test_sharp_bar_corners_fail_and_fall_back():
    """圆角不是可选项：直角横臂版本过不了验收线，必须回退轮廓。"""
    import copy
    nl = _netlist()
    inst = _cbit_instances(nl)[0]
    raw = _raw_etch_local(inst)
    sharp = copy.deepcopy(CR.etch_primitives())
    sharp[1]["corner_radius"] = 0.0
    metrics = _compare(_recipe_polygon(sharp), raw)
    decision = CR.select_source(metrics["max_deviation_um"], 0.0,
                                metrics["area_delta_um2"])
    print("直角横臂：", json.dumps(metrics, ensure_ascii=False))
    assert metrics["max_deviation_um"] > CR.MAX_DEVIATION_UM, metrics
    assert decision["source"] == "contour", decision


def test_component_etch_keeps_bar_circle_sharp_and_neck_flat():
    """组件 etch：bar/圆 4 个凹角保持尖角；脖子底部直角。

    这 4 个角由导出端特征类 ``cbit_bar_circle_concave`` 在 unite 后交给
    HFSS 倒角，不在组件几何里预倒。
    """
    nl = _netlist()
    inst = _cbit_instances(nl)[0]
    etch = _raw_etch_local(inst)
    outer_r = CR.DEFAULTS["r_pad"] + CR.DEFAULTS["gap"]
    edge = 0.5 * CR.DEFAULTS["bar_width"] + CR.DEFAULTS["gap"]
    corner_x = math.sqrt(outer_r ** 2 - edge ** 2)
    fillet = CR.DEFAULTS["fillet"]
    for sx in (1, -1):
        for sy in (1, -1):
            p = (sx * corner_x, sy * edge)
            assert etch.boundary.distance(Point(p)) < 1e-6, p
            # 尖角：1.5 凹角弧的位置不在蚀刻边界上（不存在预倒的补片）。
            ay = sy * (edge + fillet)
            ax = sx * math.sqrt((outer_r + fillet) ** 2 - ay ** 2)
            line_point = (ax, sy * edge)
            circle_point = (outer_r / (outer_r + fillet) * ax,
                            outer_r / (outer_r + fillet) * ay)
            a0, a1 = _short_arc_angles((ax, ay), line_point, circle_point)
            assert _arc_sample_dev(etch, (ax, ay), fillet, a0, a1) > 0.05, (
                "bar/圆凹角被预倒了，应在 unite 后交给 HFSS")
    # 脖子底部保持直角：两个顶点就在 (±(feed/2+gap), -(r+neck+gap))。
    neck_half = 0.5 * CR.DEFAULTS["feed_width"] + CR.DEFAULTS["gap"]
    bottom = -(CR.DEFAULTS["r_pad"] + CR.DEFAULTS["neck_length"]
               + CR.DEFAULTS["gap"])
    assert min(math.dist(p, (neck_half, bottom))
               for p in etch.exterior.coords) < 1e-6
    assert min(math.dist(p, (-neck_half, bottom))
               for p in etch.exterior.coords) < 1e-6


def test_bar_circle_features_are_exported():
    """4 个 bar/圆凹角写成 cbit_bar_circle_concave（每颗 4 个，u10 共 40）。"""
    nl = _netlist()
    feats = [f for f in nl.get("features") or []
             if f.get("class") == "cbit_bar_circle_concave"]
    assert len(feats) == 40, len(feats)
    expected = {(f"u{i}_cbit") for i in range(10)}
    by_owner = {}
    for f in feats:
        by_owner.setdefault(str(f.get("owner")), []).append(f)
    assert set(by_owner) == expected, sorted(by_owner)
    outer_r = CR.DEFAULTS["r_pad"] + CR.DEFAULTS["gap"]
    edge = 0.5 * CR.DEFAULTS["bar_width"] + CR.DEFAULTS["gap"]
    corner_x = math.sqrt(outer_r ** 2 - edge ** 2)
    for inst in _cbit_instances(nl):
        got = by_owner[inst["name"]]
        local = _world_to_local_pts([f["xy"] for f in got], inst)
        want = {(sx * corner_x, sy * edge)
                for sx in (-1, 1) for sy in (-1, 1)}
        for p in local:
            assert min(math.dist(p, w) for w in want) < 1e-6, (inst["name"], p)
    # 总倒角特征数：原 82 + 4×10。
    assert len(nl["features"]) == 122, len(nl["features"])


def test_etch_polyline_circle_keeps_bar_corners_blendable():
    """蚀刻图元的折线圆在 bar/圆交点两侧留 2.2° 弦，邻边够 1.5 µm fillet。

    - 交点落在折线顶点上（压在 bar 直边上）会让 AEDT unite 的 T 接失败；
    - 交点离某顶点太近（r2 的 0.7 µm 邻弦）会让 fillet 报
      cant_blend_vertex（1.5/tan(99.8/2)=1.26 µm）。
    这里交点落在弦中段：邻边 ≈2.3 µm，弦高 ≈0.044 µm。
    """
    bh = load_build_hfss()
    prims = CR.etch_primitives()
    disk, bar = prims[0], prims[1]
    cross_pts = bh._cbit_bar_circle_intersections(disk, bar, float(disk["r"]))
    pts = bh._cbit_polyline_circle((0.0, 0.0), 60.0, avoid_points=cross_pts)
    assert len(pts) > 120
    # 没有顶点正好落在 bar 边 y=11 上（留出弦，避免 T 接）。
    assert all(abs(p[1] - 11.0) > 0.5 for p in pts)
    # 每条与 y=11 相交的弦：交点到两端都 > 1.26；交点离真圆 <0.05。
    checked = 0
    for k in range(len(pts)):
        a, b = pts[k], pts[(k + 1) % len(pts)]
        if (a[1] - 11.0) * (b[1] - 11.0) <= 0 and abs(a[1] - b[1]) > 1e-12:
            t = (11.0 - a[1]) / (b[1] - a[1])
            x = a[0] + (b[0] - a[0]) * t
            crossing = (x, 11.0)
            assert math.dist(crossing, a) > 1.26, (a, b)
            assert math.dist(crossing, b) > 1.26, (a, b)
            assert abs(math.hypot(*crossing) - 60.0) <= 0.05, crossing
            checked += 1
    assert checked == 2, checked
    # 与组件/feature 目标 (±58.983, ±11) 差 ≤0.05。
    assert min(math.dist(cross_pts[0], (sx * 58.98304841223451, sy * 11.0))
               for sx in (1, -1) for sy in (1, -1)) < 1e-9


def test_default_delivery_untouched():
    for name, want in DELIVERY.items():
        data = (OUT / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == want, f"{name} 交付哈希变了"
        doc = json.loads(data.decode("utf-8"))
        assert doc.get("variables") == {}, f"{name} 默认 variables 不是空对象"
        assert "native_sweep" not in doc, f"{name} 默认不应有 native_sweep"
    u10 = json.loads((OUT / "u10_netlist.json").read_text(encoding="utf-8"))
    seats = sum(int(s.get("n") or 0) for s in u10["bridges"]["seeds"])
    assert seats == 571, f"u10 桥座 {seats} != 571"


def test_default_render_path_ignores_recipe():
    """默认路径不调用图元配方；导出/装配/CLI 仍不引用原型模块。"""
    for sub in ("exporters", "designs", "cli"):
        for path in (SRC / sub).rglob("*.py"):
            assert "cbit_pad_recipe" not in path.read_text(encoding="utf-8"), (
                f"{path.relative_to(HERE)} 不应引用 Cbit 图元配方原型")
    # build_hfss.py 是自包含副本，不能 import Qaotu。
    text = (SRC / "out" / "build_hfss.py").read_text(encoding="utf-8")
    assert not any(line.strip().startswith(("import Qaotu", "from Qaotu"))
                   for line in text.splitlines())

    bh = load_build_hfss()
    nl = _netlist()
    assert bh.cbit_etch_recipe_plan(nl)["use"] is False
    plan = bh.render_plan(nl)
    assert "cbit_etch" not in plan
    assert [s["op"] for s in plan["steps"]] == [
        "construct_segments", "hygiene", "subtract_etches", "unite",
        "fillet", "ports", "bridges"]
    assert plan["merged_etch"]["surfaces"] == 20
    assert "cbit_recipe_instances" not in plan["merged_etch"]

    summary = bh.render_netlist(nl)
    assert summary["live"] is False
    assert summary["n_sheets"] == 100
    assert summary["n_merged_etch"] == 20
    assert "cbit_etch_recipe" not in summary

    # 默认网表仍是两条轮廓：184 点原始 etch / 180 点合并面。
    inst = _cbit_instances(nl)[0]
    raw_row = next(r for r in inst["local_contours"] if r["row"] == "etch")
    assert len(raw_row["local_rings"][0]["exterior"]) == 184
    assert len(_merged_c_group(nl)["merged_surfaces"][0]["exterior"]) == 180


def test_build_hfss_copy_parity_and_runtime_acceptance():
    """build_hfss 的自包含副本与原型逐项一致；运行时验收复算偏差/特征点。"""
    bh = load_build_hfss()
    assert bh._cbit_etch_primitives(**CR.DEFAULTS) == CR.etch_primitives()
    for prim in CR.etch_primitives()[1:]:
        assert bh._cbit_primitive_segments(prim) == \
            CR.primitive_segments(prim), prim["name"]

    nl = _netlist()
    plan = bh.cbit_etch_recipe_plan(nl, enabled=True)
    assert plan["use"], plan["reasons"]
    metrics = _worst_metrics(nl)
    features = _feature_delta(nl)
    assert plan["max_deviation_um"] <= CR.MAX_DEVIATION_UM
    # 运行时按 SDF 取轮廓顶点；多边形对比用细圆做参考，两者量的是不同误差
    # （0.0175 vs 0.028），不再要求 0.01 内。
    assert abs(plan["max_deviation_um"]
               - metrics["raw"]["max_deviation_um"]) < 0.02
    assert plan["feature_delta_um"] <= CR.MAX_FEATURE_DELTA_UM
    assert abs(plan["feature_delta_um"]
               - features["feature_delta_um"]) < 1e-12
    assert abs(metrics["area_delta_raw_um2"] - 3.876348822883301) < 1e-9

    sharp = copy.deepcopy(CR.etch_primitives())
    sharp[1]["corner_radius"] = 0.0
    got = bh._cbit_recipe_check(_cbit_instances(nl)[0], sharp, {})
    assert not got["pass"], got
    assert got["max_deviation_um"] > CR.MAX_DEVIATION_UM, got


def test_opt_in_plan_falls_back_when_instance_params_drift():
    """网表参数与默认配方不一致时，验收线拦下并回退当前轮廓。"""
    bh = load_build_hfss()
    bad = copy.deepcopy(_netlist())
    _cbit_instances(bad)[0]["r_pad_um"] = 60.0
    plan = bh.cbit_etch_recipe_plan(bad, enabled=True)
    assert plan["use"] is False
    assert plan["reasons"] and "最大偏差" in plan["reasons"][0], plan["reasons"]

    raw = bh.cbit_etch_recipe_plan(bad, enabled=True, raw_etch=True)
    assert raw["use"] is False and "--raw-etch" in raw["reasons"][0]


def test_dry_run_plan_exposes_cbit_step_only_when_enabled():
    bh = load_build_hfss()
    nl = _netlist()
    plan = bh.render_plan(nl, cfg={"cbit_etch_primitives": True})
    step = plan["cbit_etch"]
    assert step["instances"] == 10 and step["primitives"] == 30
    assert step["etch_group"] == "etch_C_chip"
    ops = [s["op"] for s in plan["steps"]]
    assert ops.index("cbit_etch_primitives") < ops.index("subtract_etches")
    assert plan["merged_etch"]["surfaces"] == 10
    assert plan["merged_etch"]["cbit_recipe_instances"] == 10


# ---------------------------------------------------------------- 金属 pad
def test_pad_recipe_is_nine_primitives_and_matches_contour():
    prims = CR.pad_primitives()
    assert [p["type"] for p in prims] == [
        "circle", "rounded_rectangle", "rounded_rectangle",
        "corner_fillet", "corner_fillet", "corner_fillet", "corner_fillet",
        "corner_fillet", "corner_fillet"], prims
    disk, bar, neck = prims[:3]
    assert disk["r"] == 55.0 and disk["center"] == [0.0, 0.0], disk
    assert bar["size"] == [250.0, 12.0] and bar["corner_radius"] == 1.5, bar
    assert neck["size"][0] == 10.0 and neck["corner_radius"] == 0.0, neck
    # 脖子顶部压进圆盘，高度略大于标称 20。
    assert 20.0 < neck["size"][1] < 20.3, neck
    # 4 个 bar/圆凹角（圆心 ±56, ±7.5）+ 2 个脖子 A/B 凹角（圆心 ±6.5）。
    bar_patches = prims[3:7]
    neck_patches = prims[7:]
    assert all(abs(abs(p["arc_center"][0]) - 56.0) < 1e-9
               and abs(abs(p["arc_center"][1]) - 7.5) < 1e-9
               for p in bar_patches), bar_patches
    assert all(abs(abs(p["arc_center"][0]) - 6.5) < 1e-9
               and abs(p["arc_center"][1] + 56.124860801609124) < 1e-9
               for p in neck_patches), neck_patches

    bh = load_build_hfss()
    params = {k: CR.DEFAULTS[k] for k in (
        "r_pad", "bar_width", "bar_length", "feed_width", "neck_length",
        "fillet", "neck_fillet")}
    assert bh._cbit_pad_primitives(**params) == prims
    for prim in prims[1:]:
        segs = CR.primitive_segments(prim)
        cpw.check_closed_segments(segs)
        assert bh._cbit_primitive_segments(prim) == segs
        assert Polygon(cpw.segments_to_ring(segs, sagitta_um=1e-5)).is_valid

    recipe = _recipe_polygon(prims)
    assert recipe.geom_type == "Polygon" and recipe.is_valid
    assert not recipe.interiors
    pad = _raw_pad_local(_cbit_instances(_netlist())[0])
    metrics = _compare(recipe, pad)
    print("金属 pad 配方验收：", json.dumps(metrics, ensure_ascii=False))
    assert metrics["max_deviation_um"] <= CR.MAX_DEVIATION_UM, metrics

    # 金属两个脖子底角是直角，不在配方里预倒。
    for sx in (-1, 1):
        # _recipe_polygon 的 1e-3 µm 离散清理会略微磨损直角；1.5 倒角会差 0.44。
        assert recipe.boundary.distance(Point(sx * 5.0, -75.0)) < 5e-3


def test_pad_plan_and_default_path():
    bh = load_build_hfss()
    nl = _netlist()
    assert bh.cbit_pad_recipe_plan(nl)["use"] is False
    plan = bh.render_plan(nl, cfg={"cbit_pad_primitives": True})
    step = plan["cbit_pad"]
    assert step["instances"] == 10 and step["primitives"] == 90
    assert step["max_deviation_um"] <= CR.MAX_DEVIATION_UM
    assert "cbit_pad" not in bh.render_plan(nl)

    # 默认仍是 458 点 pad 轮廓，10 张 pad sheet。
    sheets = bh.construct_sheets(nl)
    pads = [s for s in sheets if s["name"].startswith("pad_")]
    assert len(pads) == 10, len(pads)
    assert all(s["member"].endswith(".pad") and not s["subtract"]
               for s in pads)
    assert len(_raw_pad_local(_cbit_instances(nl)[0]).exterior.coords) == 458
    summary = bh.render_netlist(nl)
    assert "cbit_pad_recipe" not in summary


# ---------------------------------------------------------------- 假 AEDT
class _Obj:
    def __init__(self, name):
        self.name = name


class _FakeOeditor:
    def __init__(self, modeler):
        self.modeler = modeler

    def CreateCircle(self, arg, attrs):
        name = attrs[2]
        self.modeler.history.append(("circle", name))
        if any(name.startswith(p) for p in self.modeler.fail_circle_prefixes):
            raise RuntimeError("injected CreateCircle failure")
        self.modeler.add(name)
        return name

    def GetMatchedObjectName(self, pattern):
        return [n for n in self.modeler.objs if fnmatch.fnmatch(n, pattern)]

    def GetChildNames(self, kind):
        if kind == "CoordinateSystems":
            return sorted(self.modeler.cs)
        return []


class _FakeModeler:
    def __init__(self):
        self.objs: dict[str, _Obj] = {}
        self.cs = {"Global"}
        self.wcs = "Global"
        self.history: list[tuple[str, str]] = []
        self.unite_calls: list[list[str]] = []
        self.unite_fail_prefixes: tuple[str, ...] = ()
        self.unite_rename_prefixes: tuple[str, ...] = ()
        self.fail_circle_prefixes: tuple[str, ...] = ()
        self.fail_polyline_prefixes: tuple[str, ...] = ()
        self.subtract_tools: dict[str, list[str]] = {}
        self.oeditor = _FakeOeditor(self)

    def add(self, name):
        self.objs[name] = _Obj(name)
        return name

    def create_polyline(self, pts, **kwargs):
        name = kwargs.get("name")
        self.history.append(("polyline", name))
        if name and any(name.startswith(p) for p in self.fail_polyline_prefixes):
            raise RuntimeError("injected create_polyline failure")
        self.add(name)
        return name

    def create_coordinate_system(self, origin=None, reference_cs=None,
                                 name=None, mode=None, x_pointing=None,
                                 y_pointing=None):
        self.cs.add(name)
        return name

    def set_working_coordinate_system(self, name):
        self.wcs = name

    def unite(self, names):
        names = list(names)
        self.unite_calls.append(names)
        if any(name.startswith(p) for name in names
               for p in self.unite_rename_prefixes):
            for n in names:
                self.objs.pop(n, None)
            self.add(names[0] + "_united")
            return False
        if any(name.startswith(p) for name in names
               for p in self.unite_fail_prefixes):
            return False
        for n in names[1:]:
            self.objs.pop(n, None)
        return True

    def subtract(self, blank, tools, keep_originals=False):
        self.subtract_tools[blank] = [
            t for t in tools if not isinstance(t, (list, tuple))]
        return True

    def delete(self, names):
        if isinstance(names, str):
            names = [names]
        for n in names:
            self.objs.pop(n, None)

    def duplicate_along_line(self, names, vector, clones=2,
                             duplicate_assignment=False):
        out = []
        for name in names:
            for k in range(1, int(clones)):
                nn = f"{name}__rep{k}"
                self.add(nn)
                out.append(nn)
        return out

    @property
    def object_names(self):
        return list(self.objs)


class _FakeDesign:
    def __init__(self):
        self.pec = None

    def GetModule(self, name):
        return self

    def AssignPerfectE(self, args):
        self.pec = args


class _FakeHfss:
    def __init__(self, modeler):
        self.modeler = modeler
        self.odesign = _FakeDesign()


def _renderable(data: dict) -> dict:
    """去掉 unite 组，假 AEDT 只验证 Cbit 图元与构造/回退段。"""
    data = copy.deepcopy(data)
    data.setdefault("splice", {})["merge_groups"] = []
    return data


def _live_render(modeler, cfg=None):
    bh = load_build_hfss()
    opts = {"cbit_etch_primitives": True}
    opts.update(cfg or {})
    summary = bh.render_netlist(
        _renderable(_netlist()), cfg=opts,
        hfss=_FakeHfss(modeler), with_ports=False, with_bridges=False,
        fillet=False)
    return summary


def test_fake_aedt_builds_one_primitive_group_per_cbit():
    bh = load_build_hfss()
    modeler = _FakeModeler()
    summary = _live_render(modeler)
    assert summary["failures"] == [], summary["failures"]
    assert summary["cbit_etch_recipe"] is True
    assert summary["n_cbit_recipe_instances"] == 10
    assert summary["n_cbit_recipe_primitives"] == 30

    for i in range(10):
        base = f"etch_u{i}_cbit"
        base_polys = [n for kind, n in modeler.history
                      if kind == "polyline" and n == base]
        rects = [n for kind, n in modeler.history
                 if kind == "polyline" and n.startswith(base + "__")]
        unites = [c for c in modeler.unite_calls if c and c[0] == base]
        assert len(base_polys) == 1, (i, base_polys)
        assert len(rects) == 2, (i, rects)
        assert len(unites) == 1 and len(unites[0]) == 3, (i, unites)

    # C 组合并面不再建；Cbit 的 10 个工具进 C_chip 的 subtract 列表。
    assert not [n for kind, n in modeler.history
                if kind == "polyline" and n.startswith("etch_C_chip")]
    tools = modeler.subtract_tools["ground_C_chip"]
    got = sorted(t for t in tools if t.startswith("etch_u") and t.endswith("_cbit"))
    assert got == sorted(f"etch_u{i}_cbit" for i in range(10)), got
    assert bh._cbit_etch_primitives() == CR.etch_primitives()


def test_fake_aedt_falls_back_when_etch_polyline_fails():
    modeler = _FakeModeler()
    modeler.fail_polyline_prefixes = ("etch_u0_cbit",)
    summary = _live_render(modeler)
    assert summary["failures"] == [], summary["failures"]
    assert summary["cbit_etch_recipe"] is False
    assert summary["n_cbit_recipe_instances"] == 0
    # 回退路径建了 C 组合并轮廓。
    c_sheets = [n for kind, n in modeler.history
                if kind == "polyline" and n.startswith("etch_C_chip")]
    assert c_sheets, "回退时没有建 C 组合并轮廓"
    # 没有残留半成品图元。
    assert not [n for n in modeler.objs if "__" in n and n.startswith("etch_u")]


def test_fake_aedt_falls_back_when_unite_fails():
    modeler = _FakeModeler()
    modeler.unite_fail_prefixes = ("etch_u0_cbit",)
    summary = _live_render(modeler)
    assert summary["failures"] == [], summary["failures"]
    assert summary["cbit_etch_recipe"] is False
    c_sheets = [n for kind, n in modeler.history
                if kind == "polyline" and n.startswith("etch_C_chip")]
    assert c_sheets, "unite 失败后没有建 C 组合并轮廓"
    assert not [n for n in modeler.objs if "__" in n and n.startswith("etch_u")]


def test_fake_aedt_builds_metal_pad_primitives():
    modeler = _FakeModeler()
    summary = _live_render(
        modeler, cfg={"cbit_etch_primitives": False,
                      "cbit_pad_primitives": True})
    assert summary["failures"] == [], summary["failures"]
    assert summary["cbit_pad_recipe"] is True
    assert summary["n_cbit_pad_recipe_instances"] == 10
    assert summary["n_cbit_pad_recipe_primitives"] == 90
    for i in range(10):
        base = f"pad_u{i}_cbit"
        circles = [n for kind, n in modeler.history
                   if kind == "circle" and n == base]
        polys = [n for kind, n in modeler.history
                 if kind == "polyline" and n.startswith(base + "__")]
        unites = [c for c in modeler.unite_calls if c and c[0] == base]
        assert len(circles) == 1, (i, circles)
        assert len(polys) == 8, (i, polys)
        assert len(unites) == 1 and len(unites[0]) == 9, (i, unites)
    # 金属 pad 进 metals（随后被 ground subtract 再按 cbit_pad_ground unite）。
    tools = modeler.subtract_tools["ground_C_chip"]
    assert sorted(t for t in tools if t.startswith("pad_u")) == \
        sorted(f"pad_u{i}_cbit" for i in range(10))


def test_fake_aedt_pad_falls_back_when_create_circle_fails():
    modeler = _FakeModeler()
    modeler.fail_circle_prefixes = ("pad_u0_cbit",)
    summary = _live_render(
        modeler, cfg={"cbit_etch_primitives": False,
                      "cbit_pad_primitives": True})
    assert summary["failures"] == [], summary["failures"]
    assert summary["cbit_pad_recipe"] is False
    assert summary["n_cbit_pad_recipe_instances"] == 0
    # 回退路径把 10 张 pad 轮廓画回来，没有残留图元（history 含已删的临时对象）。
    pads = [n for n in modeler.objs if n.startswith("pad_u") and "__" not in n]
    assert len(pads) == 10, sorted(modeler.objs)
    assert not [n for n in modeler.objs if n.startswith("pad_u") and "__" in n]


def test_fake_aedt_pad_falls_back_when_unite_fails():
    modeler = _FakeModeler()
    modeler.unite_fail_prefixes = ("pad_u0_cbit",)
    summary = _live_render(
        modeler, cfg={"cbit_etch_primitives": False,
                      "cbit_pad_primitives": True})
    assert summary["failures"] == [], summary["failures"]
    assert summary["cbit_pad_recipe"] is False
    pads = [n for n in modeler.objs if n.startswith("pad_u") and "__" not in n]
    assert len(pads) == 10, sorted(modeler.objs)
    assert not [n for n in modeler.objs if n.startswith("pad_u") and "__" in n]


def test_fake_aedt_accepts_unite_renamed_result():
    """pyaedt unite 返回 False/新名字时，按存活对象接受合并结果，不误回退。"""
    modeler = _FakeModeler()
    modeler.unite_rename_prefixes = ("etch_u0_cbit",)
    summary = _live_render(modeler)
    assert summary["failures"] == [], summary["failures"]
    assert summary["cbit_etch_recipe"] is True
    assert summary["n_cbit_recipe_instances"] == 10
    # 合并结果用了新名字；工具在 subtract 后按默认路径被清理，查 subtract 列表。
    assert "etch_u0_cbit_united" in modeler.subtract_tools["ground_C_chip"]
    assert not [n for n in modeler.objs if n.startswith("etch_u0_cbit__")]


def test_keep_etch_merges_cbit_tools_into_group_name():
    """--keep-etch：10 个 Cbit 工具按 etch_group 并成 etch_C_chip。"""
    bh = load_build_hfss()
    names = [f"etch_u{i}_cbit" for i in range(10)]

    class _KeepModeler:
        def __init__(self):
            self.objs = {n: _Obj(n) for n in names}
            self.united = []

        def unite(self, items):
            items = list(items)
            self.united.append(items)
            for n in items[1:]:
                self.objs.pop(n, None)
            return True

        def __getitem__(self, name):
            return next(o for o in self.objs.values() if o.name == name)

    class _KeepHfss:
        def __init__(self, modeler):
            self.modeler = modeler

    modeler = _KeepModeler()
    failures = []
    out = bh._merge_kept_etches(
        _KeepHfss(modeler), "C_chip",
        [(n, "etch_C_chip") for n in names], failures)
    assert out == ["etch_C_chip"], out
    assert not failures, failures
    assert len(modeler.united) == 1 and len(modeler.united[0]) == 10
    assert {o.name for o in modeler.objs.values()} == {"etch_C_chip"}


if __name__ == "__main__":
    run_as_script(globals())
