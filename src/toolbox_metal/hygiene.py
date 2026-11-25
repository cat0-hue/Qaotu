# -*- coding: utf-8 -*-
"""布尔前伪边塌缩。阈值来自 spec，失败则中止。"""
from __future__ import annotations

from shapely.geometry import MultiPolygon, Polygon

from .. import spec


def _threshold(threshold_um):
    if threshold_um is None:
        return float(spec.HYGIENE_COLLAPSE_UM)
    return float(threshold_um)


def _collapse_coords(coords, threshold_um, keep_min_edge_um):
    pts = [tuple(p[:2]) for p in coords]
    closed = len(pts) >= 2 and pts[0] == pts[-1]
    body = list(pts[:-1] if closed else pts)
    if threshold_um >= keep_min_edge_um - 1e-15:
        raise ValueError(
            f"hygiene abort: collapse threshold {threshold_um} µm "
            f"would delete protected edges (>= {keep_min_edge_um} µm)")
    changed = True
    guard = 0
    while changed:
        guard += 1
        if guard > 100000:
            raise ValueError("hygiene abort: collapse did not terminate")
        changed = False
        if len(body) < 3:
            raise ValueError("hygiene abort: ring collapsed below 3 vertices")
        kept = [body[0]]
        for p in body[1:]:
            a = kept[-1]
            L = ((p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2) ** 0.5
            if L < threshold_um - 1e-15:
                if L >= keep_min_edge_um - 1e-15:
                    raise ValueError("hygiene abort: would delete a protected edge")
                changed = True
                continue
            kept.append(p)
        if closed and len(kept) >= 2:
            L = ((kept[0][0] - kept[-1][0]) ** 2
                 + (kept[0][1] - kept[-1][1]) ** 2) ** 0.5
            if 0 < L < threshold_um - 1e-15:
                if L >= keep_min_edge_um - 1e-15:
                    raise ValueError("hygiene abort: would delete a protected edge")
                kept.pop()
                changed = True
        if len(kept) < 3:
            raise ValueError("hygiene abort: ring collapsed below 3 vertices")
        body = kept
    if closed:
        body = body + [body[0]]
    return body


def _collapse_polygon(poly: Polygon, threshold_um, keep_min_edge_um) -> Polygon:
    ext = _collapse_coords(poly.exterior.coords, threshold_um, keep_min_edge_um)
    holes = [
        _collapse_coords(r.coords, threshold_um, keep_min_edge_um)
        for r in poly.interiors
    ]
    out = Polygon(ext, holes)
    if out.is_empty or out.area <= 0:
        raise ValueError("hygiene abort: collapse produced empty geometry")
    return out


def collapse_pseudo_edges(geom, threshold_um=None, keep_min_edge_um=None):
    """塌缩短于阈值的伪边。输入/输出为 Shapely 几何（坐标单位 µm）。"""
    thr = _threshold(threshold_um)
    keep = float(spec.HYGIENE_KEEP_EDGE_UM if keep_min_edge_um is None
                 else keep_min_edge_um)
    if geom is None:
        raise ValueError("hygiene abort: no geometry")
    # 也接受环列表（建模机脚本）
    if isinstance(geom, (list, tuple)) and geom and not hasattr(geom, "geom_type"):
        first = geom[0]
        if isinstance(first, (list, tuple)):
            rings = [_collapse_coords(r, thr, keep) for r in geom]
            return rings
    if isinstance(geom, Polygon):
        return _collapse_polygon(geom, thr, keep)
    if isinstance(geom, MultiPolygon):
        parts = [_collapse_polygon(g, thr, keep) for g in geom.geoms]
        return MultiPolygon(parts)
    raise TypeError(f"collapse_pseudo_edges 不支持 {type(geom).__name__}")
