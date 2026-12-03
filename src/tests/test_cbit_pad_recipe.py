# -*- coding: utf-8 -*-
"""Cbit 蚀刻原生 pad-offset 图元配方的离线验收（设计机，不连 AEDT）。

原型只做纯几何对比，不改默认导出/渲染：

* 配方由 ``toolbox_metal/cbit_pad_recipe.py`` 给出（圆 + 两个圆角矩形）；
* 参考是 u10 网表里 Cbit 的 ``local_contours.etch``（1,215 点未卫生环）与
  ``merged_etches.etch_C_chip``（每面 528 点、10 面）；
* 验收线：最大偏差 ≤ 0.05 µm，``cbit_gap_CD`` 特征点差 ≤ 0.01 µm；
  不过则 ``select_source`` 明确回退轮廓；
* 默认三份交付网表哈希与 571 座桥不变，配方没有被接入导出/渲染路径。

用法（Qaotu 工作树根目录）::

    PYTHONPATH='..;.' python src/tests/test_cbit_pad_recipe.py
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from Qaotu.src.tests.arch_hooks import run_as_script
from Qaotu.src.toolbox_metal import cbit_pad_recipe as CR
from Qaotu.src.toolbox_metal import cpw

HERE = Path(__file__).resolve().parents[2]          # .../Qaotu
SRC = HERE / "src"
OUT = SRC / "out"

DELIVERY = {
    "u10_netlist.json":
        "3456f924bc1e5c1ad2fe553dab96c2565ddf23d5c43beee6385576b41ac08b4a",
    "sample_netlist.json":
        "9ceedf9632f611016959c5c3f3c232af6ecf3a991e67596f8f12a86155571373",
    "swapped_netlist.json":
        "0de7492ad0b439c89cabc138980297bc770f2f03bde38b558f7237b3ff709064",
}


def _netlist() -> dict:
    return json.loads((OUT / "u10_netlist.json").read_text(encoding="utf-8"))


def _cbit_instances(nl: dict) -> list[dict]:
    return [i for i in nl.get("instances") or [] if i.get("kind") == "cbit"]


def _raw_etch_local(inst: dict) -> Polygon:
    row = next(r for r in inst["local_contours"] if r["row"] == "etch")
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
    if prim["type"] == "rounded_rectangle":
        ring = cpw.segments_to_ring(CR.rounded_rect_segments(prim),
                                    sagitta_um=arc_sagitta_um)
        return Polygon(ring)
    raise AssertionError(f"测试不处理图元类型 {prim['type']!r}")


def _recipe_polygon(prims: list[dict] | None = None) -> Polygon:
    prims = CR.etch_primitives() if prims is None else prims
    return unary_union([_primitive_polygon(p) for p in prims])


def _world_pts(pts, inst: dict):
    return cpw.transform_points(
        pts, inst.get("orientation_deg", 0.0),
        inst.get("pos_x_um", 0.0), inst.get("pos_y_um", 0.0))


def _world_polygon(poly: Polygon, inst: dict) -> Polygon:
    return Polygon(_world_pts(list(poly.exterior.coords), inst))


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


def _max_radial_um(poly: Polygon, center, target_um: float,
                   band_um: float = 5.0) -> float:
    """外圆 r=target 上的最大径向偏差（只取半径落在 target±band 的点）。"""
    values = []
    for p in poly.exterior.coords:
        dr = math.dist(p, center)
        if abs(dr - target_um) <= band_um:
            values.append(abs(dr - target_um))
    return max(values) if values else 0.0


def _worst_metrics(nl: dict) -> dict:
    """逐实例比较：配方 vs 原始 1,215 点环、配方 vs 合并 528 点面。"""
    prims = CR.etch_primitives()
    recipe_local = _recipe_polygon(prims)
    instances = _cbit_instances(nl)
    surfaces = _merged_c_surfaces(nl)
    assert len(instances) == 10, f"Cbit 实例数 {len(instances)} != 10"
    assert len(surfaces) == 10, f"etch_C_chip 面数 {len(surfaces)} != 10"
    # merged_surfaces 的点列含闭合点；528 是文档口径。
    merged_group = _merged_c_group(nl)
    assert all(len(s["exterior"]) == 528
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
        # local_contours 的点列含闭合点；1215 是文档口径。
        assert len(raw_row["local_rings"][0]["exterior"]) == 1215, (
            len(raw_row["local_rings"][0]["exterior"]))
        raw_metrics.append(_compare(recipe_local, raw))
        raw_radial = max(raw_radial,
                         _max_radial_um(raw, (0.0, 0.0), outer_r))

        recipe_world = _world_polygon(recipe_local, inst)
        nearest = min(surfaces, key=lambda s: s.centroid.distance(
            recipe_world.centroid))
        assert nearest.centroid.distance(recipe_world.centroid) < 1.0, (
            f"{inst['name']}: 最近的合并面不是该单元（"
            f"{nearest.centroid.distance(recipe_world.centroid):.3g} µm）")
        merged_metrics.append(_compare(recipe_world, nearest))
        merged_radial = max(
            merged_radial,
            _max_radial_um(nearest, (inst["pos_x_um"], inst["pos_y_um"]),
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


# ---------------------------------------------------------------- 图元
def test_recipe_is_three_native_primitives_and_closes():
    prims = CR.etch_primitives()
    assert [p["type"] for p in prims] == [
        "circle", "rounded_rectangle", "rounded_rectangle"], prims
    disk, bar, neck = prims
    assert disk["r"] == 60.0 and disk["center"] == [0.0, 0.0], disk
    assert bar["size"] == [260.0, 22.0] and bar["corner_radius"] == 6.5, bar
    assert neck["size"] == [20.0, 30.0] and neck["corner_radius"] == 5.0, neck
    assert neck["center"] == [0.0, -65.0], neck

    for prim in (bar, neck):
        segs = CR.rounded_rect_segments(prim)
        cpw.check_closed_segments(segs)
        ring = cpw.segments_to_ring(segs, sagitta_um=1e-6)
        poly = Polygon(ring)
        assert poly.is_valid and poly.area > 0, prim["name"]

    recipe = _recipe_polygon(prims)
    assert recipe.geom_type == "Polygon", recipe.geom_type
    assert recipe.is_valid and recipe.area > 0
    assert not recipe.interiors, "配方不应产生孔"
    # 圆 + 横臂 + 脖子必须真连成一张面，而不是三个分离块。
    assert all(recipe.contains(Point(*p["center"])) for p in prims)


def test_recipe_segments_fit_renderer_arc_ring():
    """圆角矩形段可直接走渲染端 ``_create_arc_ring`` 的 polyline 路径。"""
    from Qaotu.src.tests.arch_hooks import load_build_hfss
    bh = load_build_hfss()
    for prim in CR.etch_primitives()[1:]:
        segs = CR.rounded_rect_segments(prim)
        ordered = bh._ensure_line_ends(segs)
        assert ordered is not None, prim["name"]
        # _ensure_line_ends 把一条直线对半切，保证收口不发生在线段中间。
        kind = lambda sg: sg.get("kind") or sg.get("type")  # noqa: E731
        assert kind(ordered[0]) == "line" and kind(ordered[-1]) == "line"
        pts, kinds = bh._segments_pts(ordered, 0.0)
        assert kinds.count("Arc") == 4, kinds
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

    # 原始未卫生环与合并后的 528 点面都要过同一条验收线；径向也算。
    assert metrics["raw"]["max_deviation_um"] <= CR.MAX_DEVIATION_UM, (
        f"配方 vs 原始轮廓最大偏差 "
        f"{metrics['raw']['max_deviation_um']:.6g} µm 超过 "
        f"{CR.MAX_DEVIATION_UM} µm")
    assert metrics["merged"]["max_deviation_um"] <= CR.MAX_DEVIATION_UM, (
        f"配方 vs 合并 528 点面最大偏差 "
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


def test_sharp_rectangles_fail_and_fall_back():
    """圆角不是可选项：直角横臂/脖子版本偏差 >2.6 µm，必须回退轮廓。"""
    import copy
    nl = _netlist()
    inst = _cbit_instances(nl)[0]
    raw = _raw_etch_local(inst)
    prims = copy.deepcopy(CR.etch_primitives())
    prims[1]["corner_radius"] = 0.0
    prims[2]["corner_radius"] = 0.0
    metrics = _compare(_recipe_polygon(prims), raw)
    decision = CR.select_source(metrics["max_deviation_um"], 0.0,
                                metrics["area_delta_um2"])
    print("直角矩形版本：", json.dumps(metrics, ensure_ascii=False))
    assert metrics["max_deviation_um"] > CR.MAX_DEVIATION_UM, metrics
    assert decision["source"] == "contour", decision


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


def test_recipe_not_wired_into_default_paths():
    """原型只存在于 toolbox_metal，导出/装配/渲染不得引用它。"""
    needles = ("cbit_pad_recipe",)
    files = []
    for sub in ("exporters", "designs", "cli"):
        files.extend((SRC / sub).rglob("*.py"))
    files.extend([SRC / "spec.py", SRC / "out" / "build_hfss.py",
                  SRC / "out" / "panel.py", SRC / "out" / "check_model.py"])
    hits = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        if any(n in text for n in needles):
            hits.append(str(path.relative_to(HERE)))
    assert not hits, f"默认路径引用了 Cbit 图元配方原型：{hits}"

    # 默认网表仍是两条轮廓：1,215 点原始 etch / 528 点合并面。
    nl = _netlist()
    inst = _cbit_instances(nl)[0]
    raw_row = next(r for r in inst["local_contours"] if r["row"] == "etch")
    assert len(raw_row["local_rings"][0]["exterior"]) == 1215
    assert len(_merged_c_group(nl)["merged_surfaces"][0]["exterior"]) == 528


if __name__ == "__main__":
    run_as_script(globals())
