# -*- coding: utf-8 -*-
"""level5：本项目自研的器件（只有 ``QComponent``）。

器件清单：

====================  ==========================================
``PurcellFilter``     总线 + 2/4 根 L 形支节
``MeanderHanger``     蛇形 λ/4 谐振器
``Cbit``              谐振器末端与比特之间的耦合电容
``FlipUnit``          flip 层比特（Q 盘 + 3 个耦合器），另有 ``FlipQ``/``FlipCoupler``
``QubitMoat``         比特外围的圆形挖空
====================  ==========================================

装配、导出、建模等**不属于器件**的代码在 ``projects/qsim8/``，
不要放到这个包里。
"""

from .purcell_filter import PurcellFilter
from .hanger_resonator import MeanderHanger
from .cbit import Cbit
from .flip_q import FlipCoupler, FlipQ, FlipUnit
from .qubit_moat import QubitMoat

__all__ = [
    "PurcellFilter",
    "MeanderHanger",
    "Cbit",
    "FlipQ",
    "FlipCoupler",
    "FlipUnit",
    "QubitMoat",
]
