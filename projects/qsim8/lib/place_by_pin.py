# -*- coding: utf-8 -*-
"""place_by_pin.py —— 把子器件的引脚贴到父器件的引脚上（两法线反向）。

原 ``level5_chip.place_by_pin``，从器件包挪到工程工具层；算法未改。
"""

from __future__ import annotations

import numpy as np


def um(value: float) -> str:
    """mm → ``'xxxum'`` 字符串（QM 内部长度单位是 mm）。"""
    return f"{value * 1e3:.6f}um"


def place_by_pin(design, cls, name, parent, parent_pin, child_pin, options=None,
                 offset=0.0, anchor_local=None):
    """把 ``cls`` 的 ``child_pin`` 贴到 ``parent.parent_pin`` 上，两法线反向。

    ``anchor_local``：用器件局部坐标里的哪个点去对齐，默认用 child_pin 的中点。
    传 ``(0, -r_pad)`` 就是"用圆盘边缘对齐"。

    公式::

        theta = atan2(-n_parent) - atan2(n_child_local)
        t     = middle_parent + n_parent*offset - R(theta) @ anchor_local
    """
    opts = dict(options or {})
    for key in ("pos_x", "pos_y", "orientation"):
        opts.pop(key, None)

    p = np.asarray(parent.pins[parent_pin]["middle"], dtype=float)
    n = np.asarray(parent.pins[parent_pin]["normal"], dtype=float)

    # 先在原点造一个探针，量出 child_pin 在局部坐标里的朝向
    probe = cls(
        design,
        f"{name}__probe",
        options=dict(opts, pos_x="0mm", pos_y="0mm", orientation="0"),
    )
    if anchor_local is None:
        c_mid = np.asarray(probe.pins[child_pin]["middle"], dtype=float)
    else:
        c_mid = np.asarray(anchor_local, dtype=float)
    c_nrm = np.asarray(probe.pins[child_pin]["normal"], dtype=float)
    probe.delete()

    target_n = -n
    theta = np.arctan2(target_n[1], target_n[0]) - np.arctan2(c_nrm[1], c_nrm[0])
    rot = np.array([[np.cos(theta), -np.sin(theta)],
                    [np.sin(theta), np.cos(theta)]])
    t = p + n * offset - rot @ c_mid

    comp = cls(
        design,
        name,
        options=dict(
            opts,
            pos_x=um(t[0]),
            pos_y=um(t[1]),
            orientation=float(np.degrees(theta)),
        ),
    )
    return comp, float(np.degrees(theta)), t
