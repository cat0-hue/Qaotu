# -*- coding: utf-8 -*-
"""bridge_cache.py —— 布桥布局缓存（纯 Python，不碰 QM / AEDT）。

同样一组布桥输入只算一次：``key`` 把 spans（谐振器含完整 ``ring`` 点）、
禁区、尺寸槽、桥模式、首单元，以及 ``bridges`` 工艺常量和 ``spec`` 的
禁区/端头余量、schema 一起做规范 JSON 的 sha256；``load``/``store`` 读写
``src/out/.cache/bridges/<key>.json``。

缓存值是 ``exporters.netlist._resolve_bridges`` 的原始返回 dict 再加
``schema``（``spec.BRIDGE_CACHE_SCHEMA``）。改布桥算法但没改输入或常量时，
手动把 schema 加一，旧缓存自然失效；读缓存失败一律当作未命中，不阻断导出。
"""

from __future__ import annotations

import hashlib
import json
import numbers
import os
import tempfile
from pathlib import Path

from .. import spec
from . import bridges as BR

SCHEMA = spec.BRIDGE_CACHE_SCHEMA
DEFAULT_DIR = Path(__file__).resolve().parent.parent / "out" / ".cache" / "bridges"


def _norm(value):
    """转成规范 JSON 值：浮点统一 6 位小数，元组当列表。"""
    if isinstance(value, dict):
        return {str(k): _norm(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_norm(v) for v in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, numbers.Real):
        return round(float(value), 6)
    raise TypeError(f"布桥输入含不可缓存类型 {type(value).__name__}")


def key(spans, keepouts, size_slots, bridge_mode, first_unit) -> str:
    """全部布桥输入的 sha256；同一输入恒等，任一输入变化即变。"""
    payload = {
        "spans": spans,
        "keepouts": keepouts,
        "size_slots": size_slots,
        "bridge_mode": bridge_mode,
        "first_unit": first_unit,
        "bridges": {
            "PITCH": BR.PITCH,
            "SIZES": BR.SIZES,
            "AB_H": BR.AB_H,
            "FIXED_PITCH": BR.FIXED_PITCH,
            "MIN_END": BR.MIN_END,
            "GAP_MIN": BR.GAP_MIN,
            "GAP_MAX": BR.GAP_MAX,
            "MIN_SG": BR.MIN_SG,
            "MIN_EDGE": BR.MIN_EDGE,
        },
        "spec": {
            "BRIDGE_KEEPOUT_MARGIN_UM": spec.BRIDGE_KEEPOUT_MARGIN_UM,
            "BRIDGE_END_CLEAR_RES_UM": spec.BRIDGE_END_CLEAR_RES_UM,
            "BRIDGE_CACHE_SCHEMA": spec.BRIDGE_CACHE_SCHEMA,
        },
    }
    text = json.dumps(_norm(payload), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _path(key: str, cache_dir=None) -> Path:
    root = Path(cache_dir) if cache_dir is not None else DEFAULT_DIR
    return root / f"{key}.json"


def load(key: str, cache_dir=None) -> dict | None:
    """读缓存；缺失、JSON 损坏、schema 不匹配都返回 None。"""
    try:
        data = json.loads(_path(key, cache_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None
    return data


def store(key: str, block: dict, cache_dir=None) -> bool:
    """原子写缓存；任何失败返回 False，不抛错。"""
    path = _path(key, cache_dir)
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{key[:8]}-", suffix=".tmp",
                                   dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({**block, "schema": SCHEMA}, fh, ensure_ascii=False)
        os.replace(tmp, path)
        return True
    except Exception:                                   # noqa: BLE001
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return False
