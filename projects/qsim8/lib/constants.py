# -*- coding: utf-8 -*-
"""qiskit-metal-main/projects/qsim8 的公共常量。"""

BASE_CHIP = "C_chip"       # base 层（谐振器 / Cbit / PF）
FLIP_CHIP = "Q_chip"       # flip 层（比特 / Moat）
FLIP_GAP = "14um"          # flip 层高度
SUBSTRATE_THICKNESS = "500um"  # 与既有 HFSS（Pi_all / 工程 B）一致；不是 Metal 默认 280 µm
MATERIAL = "silicon"       # 基底材料（JSON 里给建模端）
PORT_Z0 = 50.0             # lumped port 阻抗
BUFFER_UM = 200.0          # 地平面相对几何包围盒再外扩多少
