# -*- coding: utf-8 -*-
"""design_resonator.py —— 由目标频率反算 λ/4 谐振腔中心线长度。

只保留装配需要的 ``lambda_g`` / ``length_for``；原来的探针、二分和 CLI 已去掉。
公式与常数来自原 ``design_resonator.py``，未改。
"""

from __future__ import annotations

from qiskit_metal.analyses.em.cpw_calculations import guided_wavelength

# 默认 CPW 与基底（与原文件一致）
W_UM = 10.0          # 中心线宽
G_UM = 5.0           # 单边间隙（5/10/5）
H_UM = 500.0         # 硅片厚度（与既有 HFSS / DesignFlipChip size_z 一致）
T_UM = 0.2           # 金属膜厚
ER = 12.09           # 硅的相对介电常数


def lambda_g(freq_ghz: float, w_um=W_UM, g_um=G_UM, h_um=H_UM, t_um=T_UM,
             er: float = ER) -> float:
    """导波波长（m）。``cpw_calculations`` 返回元组，第 0 项是 λg。"""
    ret = guided_wavelength(freq_ghz * 1e9, w_um * 1e-6, g_um * 1e-6,
                            h_um * 1e-6, t_um * 1e-6, er)
    return float(ret[0])


def length_for(freq_ghz: float, mode: str = "quarter") -> float:
    """按谐振类型给出中心线长度（m）。"""
    lg = lambda_g(freq_ghz)
    return lg / 4.0 if mode == "quarter" else lg / 2.0


def freq_for_length(length_m: float, lo: float = 2.0, hi: float = 15.0) -> float:
    """由中心线长度反算等效频率（GHz），λ/4 单模。

    长度随频率单调下降，直接二分；只用于把"腔长调参"换算回频率参考，
    不参与几何。
    """
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if length_for(mid) > length_m:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)
