# -*- coding: utf-8 -*-
"""生成 qsim8 工程变量总览图（不改设计，只读 spec.py）。

运行：
    .venv\\Scripts\\python.exe projects/qsim8/analysis/variables_figure.py
输出：
    projects/qsim8/VARIABLES.png
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, FancyArrowPatch, FancyBboxPatch

from projects.qsim8 import spec

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Arial"]
plt.rcParams["axes.unicode_minus"] = False

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "VARIABLES.png"
JSON = ROOT / "out" / "u10_nb.json"

BLUE = "#2f6fb3"
RED = "#c0392b"
ORANGE = "#e67e22"
GREEN = "#27ae60"
GRAY = "#7f8c8d"
LIGHT = "#eaf2fb"

pitch_mm = spec._to_mm(spec.PITCH)
n = spec.UNITS
xq = [(i - (n - 1) / 2) * pitch_mm for i in range(n)]

# 总线端点：优先从 JSON 读，读不到用当前值
bus_half = 30.2014602
q_y_top, q_y_bot = -120.0, -390.0
if JSON.exists():
    data = json.loads(JSON.read_text(encoding="utf-8"))
    bus = next((o for o in data["objects"] if o["name"] == "bus_pf"), None)
    if bus:
        xs = [x for r in bus["rings"] for x, _ in r]
        bus_half = max(abs(min(xs)), abs(max(xs))) / 1000.0

fig = plt.figure(figsize=(18, 11), dpi=200, facecolor="white")
gs = fig.add_gridspec(
    2, 2, height_ratios=[0.95, 1.25], hspace=0.32, wspace=0.18,
    left=0.05, right=0.97, top=0.90, bottom=0.09)
axA = fig.add_subplot(gs[0, :])
axB = fig.add_subplot(gs[1, 0])
axC = fig.add_subplot(gs[1, 1])

fig.suptitle("qsim8 工程变量总览（10 单元 Purcell filter 阵列）",
             fontsize=20, fontweight="bold", y=0.975)
fig.text(0.5, 0.935,
         "参数源 spec.py    ·    倒角 1.5 µm    ·    无桥版 u10_nb.json",
         ha="center", fontsize=11, color=GRAY)

# ---------------------------------------------------------------- A 阵列
axA.set_xlim(-bus_half - 1.2, bus_half + 1.2)
axA.set_ylim(-2.25, 1.15)
axA.axis("off")
axA.set_title("(a) 阵列与 PF 总线（横向按 x 比例，纵向为示意）",
              loc="left", fontsize=13, fontweight="bold")

axA.add_patch(FancyBboxPatch(
    (-bus_half, -0.06), 2 * bus_half, 0.12,
    boxstyle="round,pad=0.0,rounding_size=0.03",
    fc=BLUE, ec=BLUE, alpha=0.9, zorder=2))
axA.text(0, 0.22, f"PF 总线（总长 ≈{2 * bus_half:.1f} mm）", ha="center",
         fontsize=11, color=BLUE, fontweight="bold")

up_x = [-15.0, 15.0]
dn_x = [-11.0, 11.0]
for x in up_x:
    axA.plot([x, x], [0.06, 0.62], color=BLUE, lw=3, zorder=2)
    axA.plot([x, x], [-0.06, -0.62], color=BLUE, lw=3, zorder=2)
for x in dn_x:
    axA.plot([x, x], [0.06, 0.42], color=BLUE, lw=3, zorder=2)
    axA.plot([x, x], [-0.06, -0.42], color=BLUE, lw=3, zorder=2)
axA.text(-15.0, 0.70, "上排支节 ×2", ha="center", fontsize=9, color=BLUE)
axA.text(-11.0, -0.72, "下排支节 ×2", ha="center", fontsize=9, color=BLUE)

# L_bus 标注
axA.annotate("", xy=(-15, 0.92), xytext=(15, 0.92),
             arrowprops=dict(arrowstyle="<->", color=GRAY, lw=1.2))
axA.text(0, 1.00, "PF_L_BUS = 30 000 µm", ha="center", fontsize=10, color=GRAY)

# stub offset 标注
axA.annotate("", xy=(-11, 0.50), xytext=(-15, 0.50),
             arrowprops=dict(arrowstyle="<->", color=ORANGE, lw=1.1))
axA.text(-13, 0.55, "offset 4 000", ha="center", fontsize=9, color=ORANGE)

for i, x in enumerate(xq):
    axA.plot([x, x], [-0.72, -1.02], color=GRAY, lw=1.2, ls="--", zorder=1)
    axA.add_patch(Circle((x, -1.18), 0.18, fc=GREEN, ec="white",
                         lw=1.0, zorder=3))
    axA.text(x, -1.52, f"u{i}", ha="center", va="top",
             fontsize=9, color="white",
             bbox=dict(boxstyle="round,pad=0.15", fc=GREEN, ec="none"))
    axA.add_patch(Circle((x - 0.62, -1.18), 0.075, fc=ORANGE,
                         ec="white", lw=0.8, zorder=4))

# pitch
axA.annotate("", xy=(xq[0], -1.85), xytext=(xq[1], -1.85),
             arrowprops=dict(arrowstyle="<->", color=GRAY, lw=1.1))
axA.text((xq[0] + xq[1]) / 2, -1.98,
         "PITCH = 2.262742 mm\n(Q 圆心距)", ha="center", va="top",
         fontsize=9, color=GRAY)

# last turn gap
axA.annotate("", xy=(9.0, -0.42), xytext=(15.0, -0.42),
             arrowprops=dict(arrowstyle="<->", color=RED, lw=1.1))
axA.text(12.0, -0.36, "u9 第一转弯 → 右支节\n6 000 µm", ha="center",
         fontsize=9, color=RED)

axA.text(-bus_half + 0.2, 0.36,
         f"总线范围 ±{bus_half:.1f} mm\nL_ext 实际 4 200 µm",
         ha="left", fontsize=9, color=GRAY)

# 图例
axA.scatter([], [], s=80, c=GREEN, label="Q 单元（10 个）")
axA.scatter([], [], s=35, c=ORANGE, label="Cbit")
axA.legend(loc="lower right", fontsize=9, frameon=False, ncol=2)

# ---------------------------------------------------------------- B 腔长
rows = spec.table()
us = [r["unit"] for r in rows]
Ls = [r["res_length_mm"] for r in rows]
fs = [r["target_freq"] for r in rows]
bars = axB.bar(us, Ls, color=RED, alpha=0.82, width=0.62, label="腔长")
axB.set_xticks(us)
axB.set_xticklabels([f"u{i}" for i in us], fontsize=9)
axB.set_ylabel("腔长 (mm)", color=RED)
axB.set_ylim(3.95, 4.30)
axB.tick_params(axis="y", colors=RED)
axB.grid(axis="y", ls=":", lw=0.6, alpha=0.6)
axB.set_title("(b) 每单元腔长与目标频率", loc="left",
              fontsize=13, fontweight="bold")
for b, L in zip(bars, Ls):
    axB.text(b.get_x() + b.get_width() / 2, L + 0.004, f"{L:.3f}",
             ha="center", va="bottom", fontsize=7.5, color=RED)
axB2 = axB.twinx()
axB2.plot(us, fs, "o-", color=BLUE, lw=1.6, ms=5, label="目标频率")
axB2.set_ylabel("目标频率 (GHz)", color=BLUE)
axB2.set_ylim(6.96, 7.44)
axB2.tick_params(axis="y", colors=BLUE)
axB2.set_title("", loc="left")
axB2.legend(loc="upper right", fontsize=9, frameon=False)

# ---------------------------------------------------------------- C 单元示意
axC.set_xlim(0, 10)
axC.set_ylim(0, 10)
axC.axis("off")
axC.set_title("(c) 单元参数示意（不按比例）", loc="left",
              fontsize=13, fontweight="bold")

# 耦合段
axC.add_patch(FancyBboxPatch((0.8, 7.4), 4.2, 0.35,
                             boxstyle="round,pad=0.02,rounding_size=0.12",
                             fc=RED, ec=RED, alpha=0.85))
axC.text(2.9, 8.05, "耦合段 200 µm", ha="center", fontsize=9, color=RED)

# 蛇形
pts = [(5.0, 7.4), (5.0, 6.4), (2.0, 6.4), (2.0, 5.4),
       (5.0, 5.4), (5.0, 4.4), (2.0, 4.4), (2.0, 3.4),
       (5.0, 3.4), (5.0, 2.4)]
axC.plot([p[0] for p in pts], [p[1] for p in pts],
         color=RED, lw=3, solid_capstyle="round")
axC.text(6.0, 5.0, "谐振器\n4.0185–4.2482 mm", ha="left", va="center",
         fontsize=9, color=RED)
axC.annotate("转弯 R25\n(不是倒角)", xy=(5.0, 6.4), xytext=(7.0, 7.2),
             fontsize=9, color=GRAY,
             arrowprops=dict(arrowstyle="->", color=GRAY, lw=1))

# Cbit
axC.add_patch(Circle((2.2, 1.25), 0.50, fc=ORANGE, ec="white", lw=1.2))
axC.text(2.2, 1.25, "Cbit", ha="center", va="center",
         fontsize=8, color="white", fontweight="bold")
axC.annotate("Cbit 脖子/缝隙\nA/B 几何倒角\nC/D 地面倒角", xy=(1.75, 1.05),
             xytext=(0.15, 0.28), fontsize=7.5, color=ORANGE,
             arrowprops=dict(arrowstyle="->", color=ORANGE, lw=1))

# Moat
axC.add_patch(Circle((2.2, 1.25), 0.90, fill=False, ec=GREEN,
                     lw=1.4, ls="--"))
axC.annotate("Moat R176", xy=(3.1, 1.25), xytext=(3.55, 1.25),
             ha="left", va="center", fontsize=9, color=GREEN,
             arrowprops=dict(arrowstyle="->", color=GREEN, lw=1))

# 倒角说明
axC.text(7.0, 3.0,
         "倒角 1.5 µm\n地面目标 66 个\n含 23° 线–弧角 10 个",
         ha="left", va="center", fontsize=9, color=BLUE,
         bbox=dict(boxstyle="round,pad=0.4", fc=LIGHT, ec=BLUE, lw=1))
axC.text(7.0, 1.2,
         "23° 角：直线缝上沿 ×\n第一转弯 R35 弧交点",
         ha="left", va="center", fontsize=8, color=GRAY)

# ---------------------------------------------------------------- 页脚
fig.text(0.5, 0.025,
         "UNITS = 10    ·    PITCH = 2.262742 mm    ·    PF = 4 stubs, L_bus = 30 000 µm    ·    "
         "L_ext = 4 200 µm    ·    Moat R = 176 µm    ·    Fillet 1.5 µm × 66    ·    "
         "对象 72 / 端口 2 / 桥 571（带桥版）",
         ha="center", fontsize=9.5, color="#2c3e50",
         bbox=dict(boxstyle="round,pad=0.5", fc="#f4f6f7", ec="#d5dbdb"))

OUT.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(OUT, bbox_inches="tight", facecolor="white")
print(f"图已生成: {OUT}")
