# -*- coding: utf-8 -*-
"""panel.py —— Qaotu 图形建模助手（给不想敲命令行的人）。

用法
----
双击 ``projects\\Qaotu\\src\\建模助手.bat``（完整仓库）或
``out\\建模助手.bat``（只拷 out/ 的内网机）。

命令行等价写法::

    python projects/src/out/panel.py          # 有 tkinter 就开窗口，否则文字菜单
    python projects/src/out/panel.py --menu   # 强制文字菜单
    python projects/src/out/panel.py --selftest
    python projects/src/out/panel.py --summary out/u10_netlist.json

四个页签
--------
① 参数与导出 —— 顶部选“阵列”或“PF”，切换对应参数区。
                阵列：填每颗的仿真 f，按 k 算 ΔL 和新腔长；采用新腔长后导
                出 JSON（可选弹出保存对话框，覆盖或新建文件）。
                PF：整套 PF 参数，可导出 PF 网表或应用到阵列。
                需要完整仓库（spec.py + Qiskit Metal）；只拷 out/ 时自动禁用。
② AEDT 建模  —— 选 JSON（可每次弹出文件选择），勾选项（默认就是正式建模那串
                参数），看实时日志。
③ 模型检查  —— 清点 AEDT 模型；或只检查 pyaedt API（不需要 AEDT）。
④ 扫参      —— 两阶段：公共耦合长度（Qc）→ 逐单元腔长（频率）→ 最终复核；
                结果表按“单元 × 扫参范围”填 Qc / 频率并选最终值；
                生成自包含 JSON + 内网批处理，不自动求解。

这个文件是**静态脚本**，和 build_hfss.py / check_model.py 一起拷到内网机即可。
它不 import qiskit_metal；导出那一步是另起子进程调用 ``cli/run.py``。
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    HAVE_TK = True
except Exception:                                       # noqa: BLE001
    tk = ttk = messagebox = filedialog = None
    HAVE_TK = False

# ------------------------------------------------------------------ 路径
HERE = Path(__file__).resolve().parent          # src/out
QSIM8 = HERE.parent                             # src
PROJECT_ROOT = QSIM8.parent.parent              # 含 Qaotu 包的目录（本快照 projects/Qaotu）
SPEC_PATH = QSIM8 / "spec.py"
STATE_FILE = HERE / "panel_state.json"
# 建模选项与撤销快照单独落盘：不进受版本控制的 panel_state.json。
BUILD_STATE_FILE = HERE / "panel_build_state.json"
UNDO_FILE = HERE / "panel_undo.json"

# 页①的模型：阵列 / PF 两个参数区。sample / swapped / transmon 只在 CLI
# 和测试里保留，界面不再暴露。
SAMPLE_DESIGNS = {
    "array": "阵列",
    "pf": "PF",
}
SAMPLE_FILES = {
    "array": "u10_netlist.json",
    "pf": "pf_only_netlist.json",
}
# 页①阵列/PF 导出共用的临时 PF 覆盖文件（不进 git）。
PF_OVERRIDE_FILE = HERE / "panel_pf_params.json"
PF_EXPORT_FILE = HERE / "pf_only_netlist.json"

# PF 选项：字段名与 spec.PF_OPTS / 网表实例字段一致。
PF_FIELDS = (
    ("L_bus", "总线 L_bus"), ("L_ext", "总线外延 L_ext"),
    ("n_stubs", "支节数 n_stubs"), ("stub_offset", "下排偏移 stub_offset"),
    ("L1", "支节 L1"), ("L2", "支节 L2"),
    ("L3", "支节 L3"), ("L4", "支节 L4"),
    ("w", "总线宽 w"), ("gap_bus", "总线间隙 gap_bus"),
    ("w_stub", "支节宽 w_stub"), ("gap_stub", "支节间隙 gap_stub"),
    ("d", "支节末端 d"), ("R", "支节末端半径 R"),
)
PF_LENGTH_KEYS = tuple(key for key, _ in PF_FIELDS if key != "n_stubs")

# spec.py 读不到时的兜底值（与当前 spec.PF_OPTS 一致）。
BUILTIN_PF_OPTS = dict(
    n_stubs=4,
    L1="11280um", L2="11280um", L3="11280um", L4="11280um",
    L_bus="30000um", L_ext="2000um",
    d="100um", R="50um",
    w="10um", w_stub="20um",
    gap_bus="5um", gap_stub="3um",
    stub_offset="4000um",
)


def _find_repo(start: Path) -> Path:
    """向上找含 .venv 或 src/qiskit_metal 的仓库根。"""
    for p in [start, *start.parents]:
        if (p / ".venv").is_dir() or (p / "src" / "qiskit_metal").is_dir():
            return p
    return start.parent


REPO = _find_repo(QSIM8)                        # qiskit-metal-main

# 只拷 out/ 到内网机时：QSIM8/cli/run.py 不存在，LOCAL 为 False。
LOCAL = (QSIM8 / "cli" / "run.py").is_file() and (REPO / "src" / "qiskit_metal").is_dir()

# spec.py 读不到时的兜底值（与当前 spec.py 一致，腔长按 500 µm 衬底重算）。
BUILTIN_STATE = dict(
    units=10,
    pitch_mm=1.6 * 2 ** 0.5,
    pf_n_stubs=4,
    pf_l_bus="30000um",
    model="array",
    pf_params=dict(BUILTIN_PF_OPTS),
    res_lengths_mm=[4.247899, 4.221098, 4.194633, 4.168499, 4.142687,
                    4.117194, 4.092012, 4.067137, 4.042562, 4.018282],
    coupling_um=[200.0] * 10,
    bridges=False,
    bridge_mode="exact",
    anchor_on=False,
    anchor_unit=0,
    anchor_gap="",
    ask_export_path=True,
    ask_build_json=True,
    target_freqs=[7.0, 7.044444, 7.088889, 7.133333, 7.177778,
                  7.222222, 7.266667, 7.311111, 7.355556, 7.4],
    target_qc=[None] * 10,
    sim_freqs=[None] * 10,
    slope_ghz_mm=1.64,
    eigen_min_ghz=None,
    eigen_modes=None,
    eigen_passes=None,
    eigen_delta=None,
    port_termination="lumped_rlc",
    port_ohm=None,
)

DEFAULT_BUILD = dict(
    fresh=True,
    no_fillet=False,
    keep_etch=True,
    nonmodel=False,
    substrate=True,
    airbox=True,
    ports=True,
    solve=True,
    bridges=False,
    color=True,
    dry_run=False,
    check_only=False,
    aedt_version="2024.2",
    machine="",
    port=50051,
    project_dir=r"D:\hch\aedt_work",
    reuse_project=False,
)

# 预设只放真正不同的几组；“自定义”表示不合任何预设。
BUILD_PRESETS = {
    "正式建模": dict(DEFAULT_BUILD),
    "快速冒烟": dict(no_fillet=True, keep_etch=False, substrate=False,
                    airbox=False, ports=False, solve=False, bridges=False),
    "只建金属+地": dict(no_fillet=False, keep_etch=False, substrate=False,
                       airbox=False, ports=False, solve=False, bridges=False),
}
PRESET_NAMES = list(BUILD_PRESETS) + ["自定义"]

_FREQ_CODE = (
    "import json,sys\n"
    "from Qaotu.src.toolbox_metal.design_resonator import freq_for_length\n"
    "f=[freq_for_length(float(x)*1e-3) for x in sys.argv[1:]]\n"
    "print('__FREQ__'+json.dumps(f))\n"
)

_LEN_CODE = (
    "import json,sys\n"
    "from Qaotu.src.toolbox_metal.design_resonator import length_for\n"
    "l=[length_for(float(x))*1e3 for x in sys.argv[1:]]\n"
    "print('__LEN__'+json.dumps(l))\n"
)


# ------------------------------------------------------------------ 小工具
def _python() -> str:
    """优先用仓库 venv，找不到就用当前解释器。"""
    if LOCAL:
        for rel in ("Scripts/python.exe", "bin/python"):
            exe = REPO / ".venv" / rel
            if exe.is_file():
                return str(exe)
    return sys.executable


def _env() -> dict:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    if LOCAL:
        env["PYTHONPATH"] = os.pathsep.join(
            [str(PROJECT_ROOT), str(REPO)])
    return env


def _um_from(value) -> float:
    """'4.2mm' / '4200um' / 4200 -> µm。"""
    s = str(value).strip().lower()
    if s.endswith("um"):
        return float(s[:-2])
    if s.endswith("nm"):
        return float(s[:-2]) * 1e-3
    if s.endswith("mm"):
        return float(s[:-2]) * 1e3
    return float(s)


def _mm_from(value) -> float:
    return _um_from(value) * 1e-3


def _length_mm_from(value) -> float:
    """表格里的腔长是 mm；裸数字按 mm 解释，'4130um' 也接受。"""
    s = str(value).strip().lower()
    if s.endswith("mm"):
        return float(s[:-2])
    if s.endswith("um"):
        return float(s[:-2]) * 1e-3
    if s.endswith("nm"):
        return float(s[:-2]) * 1e-6
    return float(s)


def _float_or_none(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _positive_float_or_none(value):
    v = _float_or_none(value)
    return v if v is not None and math.isfinite(v) and v > 0 else None


def _positive_int_or_none(value):
    try:
        v = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def _choice_or_default(value, choices, default):
    return value if value in choices else default


def normalize_solve_opts(data: dict) -> dict:
    """求解设置归一化；空值表示交给渲染端默认。"""
    data = data or {}
    return {
        "eigen_min_ghz": _positive_float_or_none(data.get("eigen_min_ghz")),
        "eigen_modes": _positive_int_or_none(data.get("eigen_modes")),
        "eigen_passes": _positive_int_or_none(data.get("eigen_passes")),
        "eigen_delta": _positive_float_or_none(data.get("eigen_delta")),
        "port_termination": _choice_or_default(
            data.get("port_termination"), ("lumped_rlc", "impedance"),
            "lumped_rlc"),
        "port_ohm": _positive_float_or_none(data.get("port_ohm")),
    }


def _length_by_slope(length_mm, f_sim, f_target, slope_ghz_mm=1.64):
    """局部线性修正：ΔL(mm) = (f_sim - f_target) / (GHz/mm)。"""
    return (float(length_mm)
            + (float(f_sim) - float(f_target)) / float(slope_ghz_mm))


def _pad(values, n, fill):
    values = list(values)
    if len(values) >= n:
        return values[:n]
    return values + [fill] * (n - len(values))


def _json_files() -> list[Path]:
    """out/ 里的导出网表，按修改时间从新到旧（含 sample/swapped）。"""
    files = [p for p in HERE.glob("*_netlist.json") if p.is_file()]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def _netlist_has_bridges(path: Path | None) -> bool | None:
    """读网表的 bridges 块判断要不要默认勾选空气桥；读不了返回 None。"""
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                   # noqa: BLE001
        return None
    block = data.get("bridges")
    if isinstance(block, dict):
        if block.get("seeds"):
            return True
        if block.get("items"):
            return True
        return bool(block.get("count"))
    return bool(block)


def _load_spec_module():
    if not LOCAL or not SPEC_PATH.is_file():
        return None
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    try:
        from Qaotu.src import spec
        return spec
    except Exception as exc:                            # noqa: BLE001
        print(f"[panel] 读取 spec.py 失败：{exc}")
        return None


def _even_freqs(n: int) -> list[float]:
    """n 个比特的目标频率，均匀铺在 spec 的 [LO, HI]（默认 7.0–7.4 GHz）。"""
    spec = _load_spec_module()
    lo = float(getattr(spec, "TARGET_FREQ_LO", 7.0)) if spec else 7.0
    hi = float(getattr(spec, "TARGET_FREQ_HI", 7.4)) if spec else 7.4
    if n <= 0:
        return []
    if n == 1:
        return [round(0.5 * (lo + hi), 6)]
    step = (hi - lo) / (n - 1)
    return [round(lo + i * step, 6) for i in range(n)]


def spec_pf_opts() -> dict:
    """spec.PF_OPTS；没有 spec 时用内置兜底值。"""
    spec = _load_spec_module()
    opts = getattr(spec, "PF_OPTS", None) if spec is not None else None
    return dict(opts or BUILTIN_PF_OPTS)


def normalize_pf_params(raw, defaults=None) -> dict:
    """PF 参数归一化：正尺寸统一成 ``<n>um``，n_stubs 只留 2/4。

    坏值或缺失的键退回 ``defaults``（默认 spec.PF_OPTS）。
    """
    raw = raw if isinstance(raw, dict) else {}
    fallback = dict(BUILTIN_PF_OPTS)
    fallback.update(defaults if defaults is not None else spec_pf_opts())
    out = {}
    try:
        n_stubs = int(float(raw.get("n_stubs", fallback.get("n_stubs", 4))))
    except Exception:                                   # noqa: BLE001
        n_stubs = 4
    out["n_stubs"] = 4 if n_stubs == 4 else 2
    for key in PF_LENGTH_KEYS:
        try:
            um = _um_from(raw.get(key, fallback.get(key)))
        except Exception:                               # noqa: BLE001
            um = None
        if um is None or not math.isfinite(um) or um <= 0:
            try:
                um = _um_from(fallback.get(key, BUILTIN_PF_OPTS[key]))
            except Exception:                           # noqa: BLE001
                um = _um_from(BUILTIN_PF_OPTS[key])
        out[key] = f"{um:g}um"
    return out


def default_pf_params() -> dict:
    """PF 面板默认值：spec.PF_OPTS 归一化后的副本。"""
    return normalize_pf_params({})


def pf_param_errors(raw) -> list[str]:
    """校验 PF 面板的输入；返回中文错误列表（空 = 通过）。"""
    raw = raw if isinstance(raw, dict) else {}
    errors = []
    if "n_stubs" in raw:
        try:
            n_stubs = int(float(raw["n_stubs"]))
        except Exception:                               # noqa: BLE001
            n_stubs = None
        if n_stubs not in (2, 4):
            errors.append(f"n_stubs 只能是 2 或 4（当前 {raw['n_stubs']!r}）")
    for key in PF_LENGTH_KEYS:
        if key not in raw:
            continue
        try:
            um = _um_from(raw[key])
        except Exception:                               # noqa: BLE001
            um = None
        if um is None or not math.isfinite(um) or um <= 0:
            errors.append(f"{key} 必须是正的尺寸（如 4000um）")
    return errors


def apply_pf_params_to_array(st: dict, pf_params: dict) -> dict:
    """把 PF 面板的 n_stubs / L_bus 同步到阵列页，其余参数进 pf_params。"""
    pf = normalize_pf_params(pf_params)
    new = dict(st)
    new["pf_params"] = pf
    new["pf_n_stubs"] = int(pf["n_stubs"])
    new["pf_l_bus"] = pf["L_bus"]
    return new


def _state_from_spec() -> dict:
    spec = _load_spec_module()
    if spec is None:
        return _normalize(dict(BUILTIN_STATE))
    _fu = getattr(spec, "PF_FIRST_UNIT", None)
    _fg = getattr(spec, "PF_FIRST_TURN_GAP", None)
    st = dict(
        units=int(spec.UNITS),
        pitch_mm=_mm_from(spec.PITCH),
        pf_n_stubs=int(spec.PF_N_STUBS),
        pf_l_bus=str(spec.PF_L_BUS),
        model="array",
        pf_params=spec_pf_opts(),
        res_lengths_mm=[_mm_from(v) for v in spec.RES_LENGTHS],
        coupling_um=[_um_from(v) for v in spec.COUPLING_LENGTHS],
        bridges=bool(spec.BRIDGES),
        bridge_mode=str(spec.BRIDGE_MODE),
        anchor_on=(_fu is not None and _fg is not None),
        anchor_unit=int(_fu) if _fu is not None else 0,
        anchor_gap=str(_fg) if _fg is not None else "",
        target_freqs=list(getattr(spec, "TARGET_FREQS", [])),
        target_qc=list(getattr(spec, "TARGET_QC", [])),
        sim_freqs=[None] * int(spec.UNITS),
        slope_ghz_mm=float(getattr(spec, "FREQ_LENGTH_SLOPE_GHZ_MM",
                                  1.64)),
    )
    return _normalize(st)


def _normalize(st: dict) -> dict:
    st = dict(st)
    try:
        st["units"] = max(1, min(64, int(st.get("units", 10))))
    except Exception:                                   # noqa: BLE001
        st["units"] = 10
    try:
        st["pitch_mm"] = float(st.get("pitch_mm", 1.6 * 2 ** 0.5))
    except Exception:                                   # noqa: BLE001
        st["pitch_mm"] = 1.6 * 2 ** 0.5
    try:
        st["pf_n_stubs"] = 4 if int(st.get("pf_n_stubs", 4)) == 4 else 2
    except Exception:                                   # noqa: BLE001
        st["pf_n_stubs"] = 4
    st["pf_l_bus"] = str(st.get("pf_l_bus", "30000um"))
    st["bridge_mode"] = st.get("bridge_mode") if st.get("bridge_mode") in ("exact", "template") else "exact"
    st["bridges"] = bool(st.get("bridges", False))
    st["anchor_on"] = bool(st.get("anchor_on", False))
    try:
        st["anchor_unit"] = int(st.get("anchor_unit", 0))
    except Exception:                                   # noqa: BLE001
        st["anchor_unit"] = 0
    st["anchor_unit"] = max(0, min(st["units"] - 1, st["anchor_unit"]))
    st["anchor_gap"] = str(st.get("anchor_gap", "") or "").strip()
    st["ask_export_path"] = bool(st.get("ask_export_path", True))
    st["ask_build_json"] = bool(st.get("ask_build_json", True))
    st["model"] = "pf" if st.get("model") == "pf" else "array"
    st["pf_params"] = normalize_pf_params(st.get("pf_params"))

    base = BUILTIN_STATE
    lengths = st.get("res_lengths_mm") or base["res_lengths_mm"]
    coupling = st.get("coupling_um") or base["coupling_um"]
    st["res_lengths_mm"] = _pad([float(v) for v in lengths], st["units"],
                                float(lengths[-1]) if lengths else 4.0)
    st["coupling_um"] = _pad([float(v) for v in coupling], st["units"],
                             float(coupling[-1]) if coupling else 200.0)
    targets = list(st.get("target_freqs") or base.get("target_freqs", []))
    if len(targets) != st["units"]:
        st["_needs_replan"] = True
        targets = _even_freqs(st["units"])
    st["target_freqs"] = [float(v) for v in targets][:st["units"]]
    qc = list(st.get("target_qc") or base.get("target_qc", []))
    st["target_qc"] = (qc + [None] * st["units"])[:st["units"]]
    sims = list(st.get("sim_freqs") or [])
    st["sim_freqs"] = (sims + [None] * st["units"])[:st["units"]]
    try:
        st["slope_ghz_mm"] = float(st.get("slope_ghz_mm") or 1.64)
    except Exception:                                   # noqa: BLE001
        st["slope_ghz_mm"] = 1.64
    st.update(normalize_solve_opts(st))
    return st


def load_state() -> dict:
    """spec.py 为基准；界面状态比 spec 新时用界面状态。"""
    st = _state_from_spec()
    src = "spec.py" if LOCAL else "内置默认值"
    if STATE_FILE.is_file():
        try:
            saved = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            newer = (not SPEC_PATH.is_file()
                     or STATE_FILE.stat().st_mtime > SPEC_PATH.stat().st_mtime)
            if newer and isinstance(saved, dict):
                for key in ("units", "pitch_mm", "pf_n_stubs", "pf_l_bus",
                            "model", "pf_params",
                            "res_lengths_mm", "coupling_um", "bridges",
                            "bridge_mode", "anchor_on", "anchor_unit",
                            "anchor_gap", "ask_export_path",
                            "ask_build_json", "sim_freqs",
                            "slope_ghz_mm", "eigen_min_ghz", "eigen_modes",
                            "eigen_passes", "eigen_delta",
                            "port_termination", "port_ohm"):
                    if key in saved:
                        st[key] = saved[key]
                src = "界面上次保存"
        except Exception as exc:                        # noqa: BLE001
            print(f"[panel] 读取界面状态失败：{exc}")
    st = _normalize(st)
    st["_source"] = src
    return st


def save_state(st: dict) -> None:
    data = {k: v for k, v in st.items() if not k.startswith("_")}
    try:
        STATE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    except Exception as exc:                            # noqa: BLE001
        print(f"[panel] 保存界面状态失败：{exc}")


# ------------------------------------------------------------------ 命令拼装
def export_name(st: dict, bridges: bool) -> Path:
    return HERE / f"u{st['units']}_netlist.json"


def export_cmd(st: dict, bridges: bool, out_path: Path,
               pf_json: Path | str | None = None) -> list[str]:
    lengths = ",".join(f"{v:.6f}mm" for v in st["res_lengths_mm"])
    coupling = ",".join(f"{v:g}um" for v in st["coupling_um"])
    cmd = [
        _python(), "-m", "Qaotu.src.cli.run", "export",
        "--units", str(st["units"]),
        "--pitch", f"{st['pitch_mm']:.6f}mm",
        "--n", str(st["pf_n_stubs"]),
        "--lbus", str(st["pf_l_bus"]),
        "--lengths", lengths,
        "--coupling-lengths", coupling,
        "--bridge-mode", st.get("bridge_mode", "exact"),
        "--out", str(out_path),
    ]
    if pf_json:
        cmd += ["--pf-json", str(pf_json)]
    if st.get("anchor_on") and st.get("anchor_gap"):
        cmd += ["--anchor-unit", str(int(st.get("anchor_unit", 0))),
                "--anchor-gap", str(st["anchor_gap"])]
    else:
        cmd.append("--no-anchor")
    if bridges:
        cmd.append("--bridges")
    return cmd


def sample_export_cmd(design: str, out_path: Path) -> list[str]:
    """固定样片走 CLI 的 --design（界面已不暴露，保留给测试和调试）。"""
    return [_python(), "-m", "Qaotu.src.cli.run", "export",
            "--design", design, "--out", str(out_path)]


def pf_export_cmd(out_path: Path, pf_json: Path | str | None = None) -> list[str]:
    """页①“导出 PF 网表”：只建 PF 的样片 + 当前 PF 参数覆盖。"""
    cmd = [_python(), "-m", "Qaotu.src.cli.run", "export",
           "--design", "pf_only", "--out", str(out_path)]
    if pf_json:
        cmd += ["--pf-json", str(pf_json)]
    return cmd


def write_pf_override(pf_params: dict,
                      path: Path = PF_OVERRIDE_FILE) -> str | None:
    """把 PF 参数写成导出端读的 JSON；失败返回 None，调用方降级。"""
    try:
        path.write_text(json.dumps(pf_params, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return str(path)
    except Exception as exc:                            # noqa: BLE001
        print(f"[panel] 写 PF 覆盖文件失败：{path}：{exc}")
        return None


def build_cmd(opts: dict) -> list[str]:
    opts = dict(DEFAULT_BUILD, **opts)
    cmd = [_python(), str(HERE / "build_hfss.py"), "--netlist", str(opts["json"])]
    if opts.get("fresh"):
        cmd.append("--fresh")
    if opts.get("no_fillet"):
        cmd.append("--no-fillet")
    if opts.get("keep_etch"):
        cmd.append("--keep-etch")
    if opts.get("nonmodel"):
        cmd.append("--gap-nonmodel")
    if opts.get("bridges"):
        cmd.append("--bridges")
    if opts.get("substrate"):
        cmd.append("--substrate")
    if opts.get("airbox"):
        cmd.append("--airbox")
    if opts.get("ports"):
        cmd.append("--ports")
    if opts.get("solve"):
        cmd.append("--solve")
        sol = normalize_solve_opts(opts)
        cmd += ["--port-termination", sol["port_termination"]]
        for flag, key, integer in (
                ("--eigen-min-ghz", "eigen_min_ghz", False),
                ("--eigen-modes", "eigen_modes", True),
                ("--eigen-passes", "eigen_passes", True),
                ("--eigen-delta", "eigen_delta", False),
                ("--port-ohm", "port_ohm", False)):
            value = sol[key]
            if value is None:
                continue
            cmd += [flag, str(int(value)) if integer else f"{float(value):g}"]
    if not opts.get("color", True):
        cmd.append("--no-color")
    if opts.get("dry_run"):
        cmd.append("--dry-run")
    if opts.get("check_only"):
        cmd.append("--check")
    if opts.get("reuse_project"):
        cmd.append("--reuse-project")
    for flag, key in (("--aedt-version", "aedt_version"),
                      ("--machine", "machine"),
                      ("--port", "port"),
                      ("--project-dir", "project_dir")):
        value = opts.get(key)
        if value not in (None, ""):
            cmd += [flag, str(value)]
    return cmd


def preflight_cmds(opts: dict) -> list[tuple[list[str], str]]:
    """开跑前体检：先合同，再 dry-run；后一步只在前面成功时执行。"""
    check = build_cmd(dict(opts, check_only=True, dry_run=False))
    dry_opts = dict(opts, solve=False, dry_run=True, check_only=False)
    for key in ("eigen_min_ghz", "eigen_modes", "eigen_passes",
                "eigen_delta", "port_ohm"):
        dry_opts[key] = None
    dry = build_cmd(dry_opts)
    return [(check, "预飞：校验合同"), (dry, "预飞：dry-run 计划")]


def check_model_cmd() -> list[str]:
    return [_python(), str(HERE / "check_model.py")]


def check_api_cmd() -> list[str]:
    return [_python(), str(HERE / "build_hfss.py"), "--check-api"]


# ------------------------------------------------------------------ 写回 spec.py
def _spec_block(name: str, values, fmt, per_line: int = 5, comment: str = "") -> str:
    rows, cur = [], []
    for value in values:
        cur.append(f'"{fmt(value)}"')
        if len(cur) == per_line:
            rows.append("    " + ", ".join(cur) + ",")
            cur = []
    if cur:
        rows.append("    " + ", ".join(cur) + ",")
    tail = f"  # {comment}" if comment else ""
    return f"{name} = [\n" + "\n".join(rows) + f"\n]{tail}"


def _spec_num_block(name: str, values, per_line: int = 5,
                    comment: str = "") -> str:
    rows, cur = [], []
    for value in values:
        cur.append(f"{float(value):.6f}")
        if len(cur) == per_line:
            rows.append("    " + ", ".join(cur) + ",")
            cur = []
    if cur:
        rows.append("    " + ", ".join(cur) + ",")
    tail = f"  # {comment}" if comment else ""
    return f"{name} = [\n" + "\n".join(rows) + f"\n]{tail}"


def _list_assign_pattern(name: str) -> str:
    """匹配顶层 ``NAME = [...]``，单行或多行都行，在第一个 ``]`` 处结束。

    不能写成要求 ``]`` 前必须有换行的写法：那样
    ``COUPLING_LENGTHS = ["200um"] * 10`` 会跨过行内的 ``]``，
    一直吃到后面 ``TARGET_FREQS`` 的闭合括号，把频率计划常量删掉。
    """
    return rf"(?ms)^{name} = \[.*?\][^\n]*$"


def render_spec(text: str, st: dict) -> str:
    """把 state 写进 spec.py 文本；保留其余注释和格式。"""
    length_block = _spec_block("RES_LENGTHS", st["res_lengths_mm"],
                               lambda v: f"{v:.6f}mm", 5, "长度 = UNITS")
    coupling_block = _spec_block("COUPLING_LENGTHS", st["coupling_um"],
                                 lambda v: f"{v:g}um", 5, "长度 = UNITS")
    text = re.sub(r"(?m)^UNITS = \d+", f"UNITS = {st['units']}", text, count=1)
    text = re.sub(
        r"(?m)^PITCH_MM = [^\n#]*(\s*#.*)?$",
        lambda m: (f"PITCH_MM = {st['pitch_mm']:.6f}"
                   + (("  " + m.group(1).lstrip()) if m.group(1) else "")),
        text, count=1)
    text = re.sub(_list_assign_pattern("RES_LENGTHS"), length_block,
                  text, count=1)
    text = re.sub(_list_assign_pattern("COUPLING_LENGTHS"), coupling_block, text, count=1)
    text = re.sub(r"(?m)^BRIDGES = \w+", f"BRIDGES = {bool(st['bridges'])}",
                  text, count=1)
    text = re.sub(r'(?m)^BRIDGE_MODE = ".*?"',
                  f'BRIDGE_MODE = "{st.get("bridge_mode", "exact")}"', text, count=1)
    text = re.sub(r"(?m)^PF_N_STUBS = \d+", f"PF_N_STUBS = {st['pf_n_stubs']}",
                  text, count=1)
    text = re.sub(r'(?m)^PF_L_BUS = ".*?"', f'PF_L_BUS = "{st["pf_l_bus"]}"',
                  text, count=1)
    target_block = _spec_num_block("TARGET_FREQS",
                                   st.get("target_freqs") or [], 5, "GHz")
    text = re.sub(_list_assign_pattern("TARGET_FREQS"),
                  target_block, text, count=1)
    qc = list(st.get("target_qc") or [])
    qc_line = (f"TARGET_QC = [None] * {len(qc)}"
               if all(v is None for v in qc)
               else "TARGET_QC = " + repr(qc))
    text = re.sub(r"(?m)^TARGET_QC = .*$", qc_line, text, count=1)
    if st.get("anchor_on") and st.get("anchor_gap"):
        fu_line = f"PF_FIRST_UNIT = {int(st.get('anchor_unit', 0))}"
        fg_line = f'PF_FIRST_TURN_GAP = "{st["anchor_gap"]}"'
    else:
        fu_line = "PF_FIRST_UNIT = None"
        fg_line = "PF_FIRST_TURN_GAP = None"
    text = re.sub(r"(?m)^PF_FIRST_UNIT = .*$", fu_line, text, count=1)
    text = re.sub(r"(?m)^PF_FIRST_TURN_GAP = .*$", fg_line, text, count=1)
    return text


def write_spec(st: dict) -> Path:
    old = SPEC_PATH.read_text(encoding="utf-8")
    new = render_spec(old, st)
    compile(new, str(SPEC_PATH), "exec")                 # 语法不过就不写
    backup = (Path(tempfile.gettempdir())
              / f"qaotu_spec_{time.strftime('%Y%m%d_%H%M%S')}.py")
    backup.write_text(old, encoding="utf-8")
    SPEC_PATH.write_text(new, encoding="utf-8")
    return backup


def _numeric_steps(start: float, stop: float, step: float) -> list[float]:
    if step <= 0:
        return []
    out, v = [], float(start)
    while v <= float(stop) + 1e-9:
        out.append(round(v, 6))
        v += step
    return out


# ================================================================== 纯函数层
# GUI 只取值和显示；下面这些函数进 --selftest 和 tests/test_gui_panel.py。
def netlist_hints(summary: dict, opts: dict) -> list[str]:
    """最多两条勾选提示；不阻断。"""
    if not summary or not summary.get("ok"):
        return []
    hints = []
    if summary.get("bridges") and not opts.get("bridges"):
        hints.append("网表有桥，但未勾选空气桥 (--bridges)")
    if summary.get("ports") == 0 and opts.get("ports"):
        hints.append("网表没有端口，但勾选了端口 (--ports)")
    if opts.get("solve") and not opts.get("ports"):
        hints.append("勾选了求解，但未勾选端口 (--ports)")
    return hints[:2]


_HFSS_MODULE = None


def netlist_contract_problems(data: dict):
    """用同目录 build_hfss.check_netlist 做合同检查；导入失败返回 None。"""
    global _HFSS_MODULE
    if not isinstance(data, dict):
        return None
    try:
        if _HFSS_MODULE is None:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "qaotu_panel_build_hfss", HERE / "build_hfss.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _HFSS_MODULE = module
        return list(_HFSS_MODULE.check_netlist(data))
    except Exception:                                   # noqa: BLE001
        return None


def format_hints(summary: dict, opts: dict, problems) -> list[str]:
    lines = []
    if problems is not None:
        if problems:
            lines.append(f"合同：{len(problems)} 条问题（首条：{problems[0]}）")
        else:
            lines.append("合同：通过")
    hints = netlist_hints(summary, opts)
    if hints:
        lines.append("提示：" + "；".join(hints))
    return lines


def _res_unit(inst: dict):
    m = re.match(r"^u(\d+)_", str(inst.get("name") or ""))
    return int(m.group(1)) if m else None


def _merged_surface_count(block) -> int:
    if isinstance(block, dict):
        block = block.get("groups") or []
    total = 0
    for group in block or []:
        if isinstance(group, dict) and group.get("status") == "ok":
            total += len(group.get("merged_surfaces") or [])
    return total


def _chip_sizes(chips: dict) -> list[dict]:
    out = []
    for name, info in (chips or {}).items():
        plan = (info or {}).get("ground_plan_um")
        if not isinstance(plan, (list, tuple)) or len(plan) != 4:
            continue
        try:
            x0, y0, x1, y1 = (float(v) for v in plan)
        except (TypeError, ValueError):
            continue
        out.append({"name": name, "w_um": abs(x1 - x0),
                    "h_um": abs(y1 - y0)})
    return out


def summarize_netlist(source) -> dict:
    """网表摘要；``source`` 可以是路径或已解析的 dict。坏文件不抛异常。"""
    path = None
    try:
        if isinstance(source, dict):
            data = source
        else:
            path = Path(source)
            data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("网表不是 JSON 对象")
    except Exception as exc:                            # noqa: BLE001
        return {"ok": False, "path": str(path) if path else "",
                "error": f"{type(exc).__name__}: {exc}"}

    instances = data.get("instances") or []
    pf = next((i for i in instances
               if i.get("kind") == "purcell_filter"), {})
    res = sorted(
        ((u, i) for i in instances
         for u in [_res_unit(i)] if i.get("kind") == "meander_hanger"
         and u is not None),
        key=lambda pair: pair[0])
    bridges = data.get("bridges") or {}
    seeds = bridges.get("seeds") or bridges.get("runs") or []
    seats = sum(int(s.get("n") or 0) for s in seeds
                if isinstance(s, dict))
    summary = {
        "ok": True,
        "path": str(path) if path else "",
        "name": path.name if path else "",
        "format": data.get("format"),
        "version": data.get("version"),
        "units": int((data.get("meta") or {}).get("n_units")
                     or (data.get("splice") or {}).get("n_units")
                     or len(res)),
        "instances": len(instances),
        "ports": len(data.get("ports") or []),
        "features": len(data.get("features") or []),
        "bridges": seats,
        "bridge_seeds": len(seeds),
        "merged_surfaces": _merged_surface_count(data.get("merged_etches")),
        "chips": _chip_sizes(data.get("chips") or {}),
        "pitch_um": _float_or_none((data.get("derived") or {}).get("pitch_um")
                                   or (res[0][1].get("pitch_um")
                                       if res else None)),
        "pf": {key: pf.get(key) for key in (
            "L_bus_um", "L_ext_um", "n_stubs", "L1_um", "L2_um", "L3_um",
            "L4_um", "stub_offset_um", "w_um", "gap_bus_um", "w_stub_um",
            "gap_stub_um", "d_um", "R_um")},
        "per_unit": [{
            "unit": u,
            "name": inst.get("name"),
            "arm_length_um": _float_or_none(inst.get("arm_length_um")),
            "coupling_um": _float_or_none(inst.get("coupling_length_um")),
        } for u, inst in res],
        "size": 0,
        "mtime": "",
        "sha256": "",
    }
    if path is not None and path.is_file():
        st = path.stat()
        summary["size"] = st.st_size
        summary["mtime"] = time.strftime("%Y-%m-%d %H:%M:%S",
                                         time.localtime(st.st_mtime))
        summary["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return summary


def format_pf_params(summary: dict) -> str:
    pf = (summary or {}).get("pf") or {}
    return (
        f"PF: L_bus={_fmt_num(pf.get('L_bus_um'))} "
        f"L_ext={_fmt_num(pf.get('L_ext_um'))} n_stubs={pf.get('n_stubs')} "
        f"stub_offset={_fmt_num(pf.get('stub_offset_um'))}\n"
        "    L1..L4=" + "/".join(_fmt_num(pf.get(k)) for k in
                               ("L1_um", "L2_um", "L3_um", "L4_um"))
        + f"   w={_fmt_num(pf.get('w_um'))} "
          f"gap_bus={_fmt_num(pf.get('gap_bus_um'))} "
          f"w_stub={_fmt_num(pf.get('w_stub_um'))} "
          f"gap_stub={_fmt_num(pf.get('gap_stub_um'))} "
          f"d={_fmt_num(pf.get('d_um'))} R={_fmt_num(pf.get('R_um'))} (µm)")


def format_summary(summary: dict, per_unit: bool = True) -> str:
    if not summary or not summary.get("ok"):
        return "网表摘要：读取失败（" + str((summary or {}).get("error", "未知")) + "）"
    lines = [
        f"格式: {summary.get('format')} v{summary.get('version')}",
        f"比特: {summary['units']}   实例: {summary['instances']}   "
        f"端口: {summary['ports']}",
        f"桥: {summary['bridges']} 座 / {summary['bridge_seeds']} 颗种子   "
        f"特征: {summary['features']}   合并负片面: {summary['merged_surfaces']}",
    ]
    if summary.get("chips"):
        lines.append("芯片: " + "; ".join(
            f"{c['name']} {c['w_um']:.1f}×{c['h_um']:.1f} µm"
            for c in summary["chips"]))
    lines.extend(format_pf_params(summary).splitlines())
    if per_unit:
        for row in summary.get("per_unit") or []:
            lines.append(
                f"  u{row['unit']}: arm={_fmt_num(row['arm_length_um'])} µm  "
                f"coupling={_fmt_num(row['coupling_um'])} µm")
    if summary.get("sha256"):
        lines.append(
            f"文件: {summary['size'] / 1024:.0f} KB  mtime={summary['mtime']}  "
            f"sha256={summary['sha256'][:12]}")
    return "\n".join(lines)


def _fmt_num(value) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return str(value)


def consistency_diffs(state: dict, summary: dict) -> list[str]:
    """页①当前设计 vs 已选网表：只比单位、pitch、支节数、L_bus、逐单元耦合。"""
    if not summary or not summary.get("ok"):
        return []
    diffs = []
    units = int(state.get("units") or 0)
    if units != int(summary.get("units") or 0):
        diffs.append(f"比特数 设计 {units} / 网表 {summary.get('units')}")
    pitch_um = float(state.get("pitch_mm") or 0) * 1000.0
    net_pitch = summary.get("pitch_um")
    if net_pitch is not None and abs(pitch_um - float(net_pitch)) > 1e-3:
        diffs.append(f"pitch 设计 {pitch_um:.3f} / 网表 {float(net_pitch):.3f} µm")
    pf = summary.get("pf") or {}
    if int(state.get("pf_n_stubs") or 0) != int(pf.get("n_stubs") or 0):
        diffs.append(f"PF 支节数 设计 {state.get('pf_n_stubs')} / "
                     f"网表 {pf.get('n_stubs')}")
    try:
        lbus_um = _um_from(state.get("pf_l_bus"))
    except Exception:                                   # noqa: BLE001
        lbus_um = None
    if lbus_um is not None and pf.get("L_bus_um") is not None:
        if abs(lbus_um - float(pf["L_bus_um"])) > 1e-3:
            diffs.append(f"L_bus 设计 {lbus_um:g} / 网表 {pf['L_bus_um']:g} µm")
    net_cpl = {row["unit"]: row.get("coupling_um")
               for row in summary.get("per_unit") or []}
    for i, value in enumerate(state.get("coupling_um") or []):
        net = net_cpl.get(i)
        if net is not None and abs(float(value) - float(net)) > 1e-6:
            diffs.append(f"u{i} 耦合 设计 {float(value):g} / 网表 {float(net):g} µm")
    return diffs


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _as_int(value, default: int) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _as_text(value, default: str) -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _normalize_build_snapshot(data: dict) -> dict:
    """建模选项落盘/恢复：坏值退回默认，旧键（arc/fillet_after/fillet_um）忽略。"""
    data = data if isinstance(data, dict) else {}
    opts = dict(DEFAULT_BUILD)
    for key, default in DEFAULT_BUILD.items():
        if key not in data:
            continue
        value = data[key]
        if isinstance(default, bool):
            opts[key] = _as_bool(value)
        elif isinstance(default, int):
            opts[key] = _as_int(value, default)
        else:
            opts[key] = _as_text(value, default)
    if "fillet_after" in data and "no_fillet" not in data:
        opts["no_fillet"] = not _as_bool(data["fillet_after"])
    return opts


def apply_build_preset(name: str, current: dict | None = None) -> dict:
    opts = _normalize_build_snapshot(current or {})
    preset = BUILD_PRESETS.get(name)
    if preset:
        for key, value in preset.items():
            if key in opts:
                opts[key] = value
    return opts


def load_build_state(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        return _normalize_build_snapshot(data.get("options") or data)
    except Exception:                                   # noqa: BLE001
        return None


def save_build_state(path: Path, opts: dict, success: dict | None = None) -> None:
    old = {}
    try:
        if Path(path).is_file():
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            old = data if isinstance(data, dict) else {}
    except Exception:                                   # noqa: BLE001
        old = {}
    try:
        payload = {"version": 1,
                   "options": _normalize_build_snapshot(opts),
                   "last_success": (success if success is not None
                                    else old.get("last_success"))}
        Path(path).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except Exception as exc:                            # noqa: BLE001
        print(f"[panel] 保存建模选项失败：{exc}")


def save_undo(path: Path, state: dict, now: str | None = None) -> dict:
    """回填前深拷贝设计状态到 out/panel_undo.json（只保留一级）。"""
    payload = {
        "saved_at": now or time.strftime("%Y-%m-%d %H:%M:%S"),
        "units": int(state.get("units") or 0),
        "state": json.loads(json.dumps(
            {k: v for k, v in state.items() if not k.startswith("_")},
            ensure_ascii=False)),
    }
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    return payload


def load_undo(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        if not isinstance(data.get("state"), dict):
            return None
        data.setdefault("units", data["state"].get("units"))
        data.setdefault("saved_at", "")
        return data
    except Exception:                                   # noqa: BLE001
        return None


def undo_label(undo: dict | None) -> str:
    if not undo:
        return "撤销上次采用（无快照）"
    return (f"撤销上次采用（{undo.get('saved_at') or '—'}，"
            f"{undo.get('units')} 单元）")


def merge_sweep_choices(state: dict, couplings, lengths):
    """页④选用值 → 页①设计状态；空值沿用当前值，清空仿真 f。"""
    new = json.loads(json.dumps(state))
    n = int(new.get("units") or 0)
    cpl = list(new.get("coupling_um") or [])
    lens = list(new.get("res_lengths_mm") or [])
    cpl = (cpl + [cpl[-1] if cpl else 200.0] * n)[:n]
    lens = (lens + [lens[-1] if lens else 4.0] * n)[:n]
    touched_c = touched_l = 0
    from_sweep = partial = kept = 0
    for i in range(n):
        c = couplings[i] if couplings and i < len(couplings) else None
        ln = lengths[i] if lengths and i < len(lengths) else None
        if c is not None:
            cpl[i] = float(c)
            touched_c += 1
        if ln is not None:
            lens[i] = float(ln)
            touched_l += 1
        if c is not None and ln is not None:
            from_sweep += 1
        elif c is not None or ln is not None:
            partial += 1
        else:
            kept += 1
    new["coupling_um"] = cpl
    new["res_lengths_mm"] = lens
    new["sim_freqs"] = [None] * n
    return new, {"couplings": touched_c, "lengths": touched_l,
                 "from_sweep": from_sweep, "partial": partial, "kept": kept}


def fill_series(count: int, start: float, stop: float | None = None,
                step: float | None = None) -> list[float]:
    """统一值（stop=None）或含两端的等差序列。"""
    n = int(count)
    if n < 0:
        raise ValueError("单元数不能为负")
    a = float(start)
    if not math.isfinite(a):
        raise ValueError("起点不是有限数字")
    if step is not None:
        s = float(step)
        if not math.isfinite(s) or s <= 0:
            raise ValueError("步长必须是正数")
        if stop is None:
            raise ValueError("给了步长就要给终点")
        out, v = [], a
        while v <= float(stop) + 1e-9 and len(out) < n:
            out.append(round(v, 9))
            v += s
        return out
    if stop is None:
        return [a] * n
    b = float(stop)
    if not math.isfinite(b):
        raise ValueError("终点不是有限数字")
    if n == 0:
        return []
    if n == 1:
        return [a]
    return [round(a + (b - a) * i / (n - 1), 9) for i in range(n)]


def _fill_rows(values) -> list[dict]:
    return [{"unit": i, "raw": f"{v:g}", "value": float(v), "ok": True,
             "reason": "", "line": i + 1}
            for i, v in enumerate(values)]


def parse_column(text: str, count: int, converter) -> dict:
    """每单元参数列解析：换行 / 逗号 / 制表符、``u3:`` 指定位、``#`` 注释。

    返回 ``{"ok", "rows", "values", "errors"}``；错误行带原文与原因。
    """
    n = int(count)
    errors: list[str] = []
    slots: list[dict | None] = [None] * n
    items: list[tuple[int, int | None, str]] = []
    for lineno, line in enumerate(str(text or "").splitlines(), 1):
        body = line.split("#", 1)[0].strip()
        if not body:
            continue
        for part in re.split(r"[,;\t]+", body):
            part = part.strip()
            if not part:
                continue
            m = re.match(r"^u(\d+)\s*[:：]\s*(.+)$", part, re.I)
            if m:
                items.append((lineno, int(m.group(1)), m.group(2).strip()))
            else:
                items.append((lineno, None, part))

    cursor = 0
    for lineno, unit, raw in items:
        if unit is None:
            while cursor < n and slots[cursor] is not None:
                cursor += 1
            if cursor >= n:
                errors.append(f"第 {lineno} 行 {raw!r}：超出单元数 {n}")
                continue
            target = cursor
        else:
            if not 0 <= unit < n:
                errors.append(f"第 {lineno} 行 {raw!r}：单元号 u{unit} 超出范围")
                continue
            if slots[unit] is not None:
                errors.append(f"第 {lineno} 行 {raw!r}：u{unit} 重复指定")
                continue
            target = unit
        try:
            value = float(converter(raw))
            if not math.isfinite(value):
                raise ValueError
            if value <= 0:
                raise ValueError
        except Exception:                               # noqa: BLE001
            slots[target] = {"unit": target, "raw": raw, "value": None,
                             "ok": False, "reason": "不是正数",
                             "line": lineno}
            errors.append(f"第 {lineno} 行 {raw!r}：不是正数")
        else:
            slots[target] = {"unit": target, "raw": raw, "value": value,
                             "ok": True, "reason": "", "line": lineno}
            cursor = target + 1
    rows = []
    for i in range(n):
        row = slots[i]
        if row is None:
            row = {"unit": i, "raw": "", "value": None, "ok": False,
                   "reason": "缺少", "line": 0}
            errors.append(f"u{i}：缺少值")
        rows.append(row)
    return {"ok": not errors, "rows": rows,
            "values": [r["value"] for r in rows], "errors": errors}


def report_path_for(netlist_path) -> Path:
    path = Path(netlist_path)
    return path.with_name(path.stem + "_report.txt")


def append_report(netlist_path, text: str) -> Path:
    path = report_path_for(netlist_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.is_file() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8") as fh:
        if new:
            fh.write(f"# 核对报告：{Path(netlist_path).name}\n")
        fh.write(text.rstrip() + "\n")
    return path


def _reconstruct_length_mm(inst: dict, extra_mm: float) -> float:
    """由网表的臂长 / 耦合 / 转弯参数反推设计腔长（与装配层公式一致）。"""
    n = int(inst.get("n_arms") or 1)
    arm_mm = float(inst.get("arm_length_um") or 0.0) / 1000.0
    cl_mm = float(inst.get("coupling_length_um") or 0.0) / 1000.0
    pitch_mm = float(inst.get("pitch_um") or 0.0) / 1000.0
    fillet_mm = float(inst.get("fillet_um") or 0.0) / 1000.0
    first_gap = float(inst.get("first_turn_gap_um") or 0.0) / 1000.0
    if first_gap <= 0:
        first_gap = pitch_mm
    total_vertical = first_gap + (n - 1) * pitch_mm
    corner_loss = 2.0 * n * fillet_mm * (2.0 - math.pi / 2.0)
    return arm_mm * n + cl_mm + total_vertical - corner_loss + extra_mm


def compare_export(state: dict, netlist: dict, extra_mm: float = 0.5,
                   freq_fn=None) -> dict:
    """页①设计值（目标 f / 腔长 / 耦合）vs 刚导出网表的逐单元实际值。"""
    units = int(state.get("units") or 0)
    res = {}
    for inst in netlist.get("instances") or []:
        if inst.get("kind") != "meander_hanger":
            continue
        u = _res_unit(inst)
        if u is not None:
            res[u] = inst
    rows, mismatches = [], []
    tol_f, tol_l, tol_c = 1e-3, 1e-4, 1e-6
    for i in range(units):
        inst = res.get(i)
        targets = state.get("target_freqs") or []
        lens = state.get("res_lengths_mm") or []
        cpls = state.get("coupling_um") or []
        target_f = (float(targets[i]) if i < len(targets)
                    and targets[i] is not None else None)
        target_l = float(lens[i]) if i < len(lens) else None
        target_c = float(cpls[i]) if i < len(cpls) else None
        if inst is None:
            mismatches.append(f"u{i}：网表缺少该单元")
            rows.append({"unit": i, "ok": False})
            continue
        actual_l = _reconstruct_length_mm(inst, float(extra_mm))
        actual_c = _float_or_none(inst.get("coupling_length_um"))
        actual_f = None
        if freq_fn is not None:
            try:
                actual_f = float(freq_fn(actual_l))
            except Exception:                       # noqa: BLE001
                actual_f = None
        checks = {}
        if target_f is not None and actual_f is not None:
            checks["目标频率"] = (target_f, actual_f, tol_f, "GHz")
        if target_l is not None:
            checks["腔长"] = (target_l, actual_l, tol_l, "mm")
        if target_c is not None and actual_c is not None:
            checks["耦合"] = (target_c, actual_c, tol_c, "µm")
        row = {"unit": i, "ok": True, "values": {}}
        for label, (design, actual, tol, unit) in checks.items():
            good = abs(design - actual) <= tol
            row["ok"] = row["ok"] and good
            row["values"][label] = {"design": design, "netlist": actual,
                                    "unit": unit, "ok": good}
            if not good:
                mismatches.append(
                    f"u{i} {label}：设计 {design:.6f} / 网表 {actual:.6f} {unit}")
        rows.append(row)
    return {"ok": not mismatches, "rows": rows, "mismatches": mismatches}


def format_export_check(result: dict, netlist_name: str,
                        pf_text: str = "") -> str:
    lines = [f"[核对] 导出 → {netlist_name}"]
    if pf_text:
        lines.extend("  " + ln for ln in pf_text.splitlines())
    for row in result.get("rows") or []:
        mark = "✓" if row.get("ok") else "✗"
        body = "  ".join(
            f"{label} {v['design']:.6f}/{v['netlist']:.6f}"
            for label, v in (row.get("values") or {}).items())
        lines.append(f"  u{row['unit']}  {body}  {mark}")
    if result.get("mismatches"):
        lines.append(f"  不一致 {len(result['mismatches'])} 项：")
        lines.extend("    " + m for m in result["mismatches"])
        lines.append("  结论：不一致（设计值与网表实际值不同）")
    else:
        lines.append("  结论：一致")
    return "\n".join(lines)


def parse_dry_run_summary(text: str) -> dict | None:
    m = re.search(
        r"离线：(\d+) 张构造片，unite (\d+) 步，倒角目标 (\{[^}]*\})，"
        r"端口 (\d+)，桥 (\d+) 座（(\d+) 颗种子）", str(text or ""))
    if not m:
        return None
    fillet = sum(int(v) for v in re.findall(r":\s*(\d+)", m.group(3)))
    return {"sheets": int(m.group(1)), "unite_steps": int(m.group(2)),
            "fillet_targets": fillet, "ports": int(m.group(4)),
            "bridges": int(m.group(5)), "bridge_seeds": int(m.group(6))}


def parse_check_line(text: str) -> int | None:
    m = re.search(r"\[check\] netlist ok:\s*(\d+) instances", str(text or ""))
    return int(m.group(1)) if m else None


def parse_build_log(text: str) -> dict:
    text = str(text or "")
    out = {}
    instances = parse_check_line(text)
    if instances is not None:
        out["instances"] = instances
    patterns = {
        "sheets": r"\[render\] 构造 (\d+) 张",
        "unite_steps": r"\[perf\] unite\s+[^\n]*?steps=(\d+)",
        "fillet_targets": r"\[perf\] fillet\s+[^\n]*?targets=(\d+)",
        "ports": r"\[perf\] ports\s+[^\n]*?made=(\d+)",
        "bridges": r"\[perf\] bridges\s+[^\n]*?built=(\d+)",
    }
    for key, pattern in patterns.items():
        m = re.search(pattern, text)
        if m:
            out[key] = int(m.group(1))
    return out


_BUILD_LABELS = {
    "sheets": "构造片",
    "unite_steps": "unite 步",
    "fillet_targets": "倒角目标",
    "ports": "端口",
    "bridges": "桥座数",
}


def compare_build(expected: dict, actual: dict) -> dict:
    mismatches, rows = [], []
    for key, label in _BUILD_LABELS.items():
        if key not in (expected or {}):
            continue
        want = expected.get(key)
        got = (actual or {}).get(key)
        if got is None:
            mismatches.append(f"{label}：预期 {want} / 日志未读到")
            rows.append({"label": label, "expected": want, "actual": None,
                         "ok": False})
        elif int(got) != int(want):
            mismatches.append(f"{label}：预期 {want} / 实际 {got}")
            rows.append({"label": label, "expected": want, "actual": got,
                         "ok": False})
        else:
            rows.append({"label": label, "expected": want, "actual": got,
                         "ok": True})
    return {"ok": not mismatches, "mismatches": mismatches, "rows": rows}


def format_build_check(result: dict, netlist_name: str) -> str:
    lines = [f"[核对] 建模 → {netlist_name}（dry-run 预期 vs build 日志）"]
    for row in result.get("rows") or []:
        actual = "未读到" if row.get("actual") is None else row["actual"]
        lines.append(f"  {row['label']}: 预期 {row['expected']} / 实际 {actual}"
                     f"  {'✓' if row.get('ok') else '✗'}")
    if result.get("mismatches"):
        lines.append(f"  结论：不一致 {len(result['mismatches'])} 项（仅警告）")
    else:
        lines.append("  结论：一致")
    return "\n".join(lines)


def parse_check_model_summary(text: str) -> dict:
    text = str(text or "")
    m = re.search(r"对象总数:\s*(\d+)", text)
    prefixes = {}
    for name, count in re.findall(r"^\s+(\S+)\s+(\d+)\s+个", text, re.M):
        prefixes[name] = int(count)
    return {"objects": int(m.group(1)) if m else None,
            "prefixes": prefixes}


def format_check_model_block(summary: dict) -> str:
    if not summary or summary.get("objects") is None:
        return "[核对] 模型清点：未读到对象总数"
    lines = [f"[核对] 模型清点：对象总数 {summary['objects']}"]
    for name, count in sorted((summary.get("prefixes") or {}).items(),
                              key=lambda kv: -kv[1])[:8]:
        lines.append(f"  {name}: {count}")
    return "\n".join(lines)


if HAVE_TK:
    class ScrollTable(ttk.Frame):
        """带横/纵滚动条的表格容器；扫参矩阵列数多时需要。"""

        def __init__(self, master):
            super().__init__(master)
            self.canvas = tk.Canvas(self, highlightthickness=0, height=250)
            self.xbar = ttk.Scrollbar(self, orient="horizontal",
                                      command=self.canvas.xview)
            self.ybar = ttk.Scrollbar(self, orient="vertical",
                                      command=self.canvas.yview)
            self.canvas.configure(xscrollcommand=self.xbar.set,
                                  yscrollcommand=self.ybar.set)
            self.inner = ttk.Frame(self.canvas)
            self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
            self.inner.bind(
                "<Configure>",
                lambda _e: self.canvas.configure(
                    scrollregion=self.canvas.bbox("all")))
            self.canvas.grid(row=0, column=0, sticky="nsew")
            self.ybar.grid(row=0, column=1, sticky="ns")
            self.xbar.grid(row=1, column=0, sticky="ew")
            self.rowconfigure(0, weight=1)
            self.columnconfigure(0, weight=1)


    class FillDialog(tk.Toplevel):
        """统一值 / 等差 / 粘贴三种入口共用一套解析与范围校验。"""

        def __init__(self, master, title: str, count: int, converter,
                     on_apply):
            super().__init__(master)
            self.title(title)
            self.count = int(count)
            self.converter = converter
            self.on_apply = on_apply
            self.result = None
            self.resizable(True, True)
            self.mode = tk.StringVar(value="uniform")
            self.v_start = tk.StringVar(value="")
            self.v_stop = tk.StringVar(value="")

            body = ttk.Frame(self, padding=10)
            body.pack(fill="both", expand=True)
            modes = ttk.Frame(body)
            modes.pack(fill="x")
            for value, text in (("uniform", "统一值"), ("linear", "等差"),
                                ("paste", "粘贴 / Excel")):
                ttk.Radiobutton(modes, text=text, value=value,
                                variable=self.mode,
                                command=self._refresh).pack(side="left",
                                                            padx=(0, 12))
            values = ttk.Frame(body)
            values.pack(fill="x", pady=(6, 0))
            ttk.Label(values, text="起点 / 统一值").pack(side="left")
            ttk.Entry(values, textvariable=self.v_start,
                      width=12).pack(side="left", padx=(4, 12))
            ttk.Label(values, text="终点（等差）").pack(side="left")
            ttk.Entry(values, textvariable=self.v_stop,
                      width=12).pack(side="left", padx=(4, 0))
            self.v_start.trace_add("write", lambda *_a: self._refresh())
            self.v_stop.trace_add("write", lambda *_a: self._refresh())

            ttk.Label(body, text="粘贴区（换行 / 逗号 / 制表符；u3: 7.123；"
                                 "# 注释；mm / um 后缀）",
                      style="Hint.TLabel").pack(anchor="w", pady=(8, 2))
            self.text = tk.Text(body, height=7, wrap="word",
                                font=("Consolas", 9))
            self.text.pack(fill="x")
            self.text.bind("<KeyRelease>", lambda _e: self._refresh())

            ttk.Label(body, text="预览：单元 | 原文 | 解析值 | 结果",
                      style="Hint.TLabel").pack(anchor="w", pady=(8, 2))
            self.preview = tk.Text(body, height=10, wrap="none", state="disabled",
                                   font=("Consolas", 9),
                                   background="#f4f6f8")
            self.preview.pack(fill="both", expand=True)

            buttons = ttk.Frame(body)
            buttons.pack(fill="x", pady=(8, 0))
            self.apply_btn = ttk.Button(buttons, text="应用到表格",
                                        command=self._apply, state="disabled")
            self.apply_btn.pack(side="right")
            ttk.Button(buttons, text="取消",
                       command=self.destroy).pack(side="right", padx=(0, 6))
            self._refresh()

        def _result(self):
            if self.mode.get() == "paste":
                return parse_column(self.text.get("1.0", "end"),
                                    self.count, self.converter)
            try:
                start = float(self.v_start.get())
                stop = (None if self.mode.get() == "uniform"
                        else float(self.v_stop.get()))
                values = fill_series(self.count, start, stop)
            except Exception as exc:                    # noqa: BLE001
                return {"ok": False, "rows": [], "values": [],
                        "errors": [str(exc) or "参数不是数字"]}
            bad = [i for i, v in enumerate(values) if v <= 0]
            if bad:
                return {"ok": False, "rows": _fill_rows(values), "values": [],
                        "errors": [f"u{i}：必须大于 0" for i in bad]}
            return {"ok": True, "rows": _fill_rows(values), "values": values,
                    "errors": []}

        def _refresh(self, *_args):
            res = self._result()
            lines = []
            for row in res.get("rows") or []:
                value = ("—" if row.get("value") is None
                         else f"{row['value']:.6g}")
                lines.append(f"u{row['unit']:<3d} | {row['raw']:<16s} | "
                             f"{value:<12s} | "
                             f"{'OK' if row.get('ok') else row.get('reason')}")
            for err in res.get("errors") or []:
                lines.append("错误：" + err)
            self.preview.configure(state="normal")
            self.preview.delete("1.0", "end")
            self.preview.insert("1.0", "\n".join(lines) or "（没有值）")
            self.preview.configure(state="disabled")
            self.apply_btn.configure(
                state="normal" if res.get("ok") and res.get("values")
                else "disabled")

        def _apply(self):
            res = self._result()
            if not res.get("ok"):
                return
            self.on_apply(res["values"])
            self.destroy()


# ================================================================== 图形界面
class PanelApp:
    def __init__(self, root):
        self.root = root
        self.state = load_state()
        self.proc = None
        self._queue = None
        self._last_export = None
        self._last_export_bridges = None
        self._replan_gen = 0
        self._replanning = False
        self._s1_current_vals = []
        self._s2_current_vals = []
        self.s1_matrix_vars = {}
        self.s2_matrix_vars = {}
        self._entry_widgets_len = []
        self._entries_len = []
        self._entries_cpl = []
        self._freq_labels = []
        self._build_vars = {}
        self._last_title = ""
        self._pending = []
        # 新增：摘要缓存、导出一致性、建模核对、持久化。
        self._summary_cache = {}
        self._last_export_state = None
        self._run_lines = []
        self._expected_counts = None
        self._last_build_json = None
        self._pending_select_json = None
        self._preflight_instances = None
        self._applying_preset = False
        self._undo = load_undo(UNDO_FILE)
        self._build_snapshot = load_build_state(BUILD_STATE_FILE)

        self._setup_style()
        self._build_ui()
        if self._build_snapshot is not None:
            self._applying_preset = True
            self._apply_build_opts(self._build_snapshot)
            self._applying_preset = False
        self._refresh_json_list()
        self._refresh_cmd_preview()
        self._update_consistency_badge()
        self._update_undo_button()
        if LOCAL and self.state.get("_needs_replan"):
            # 上次保存的比特数与目标频率列表不一致：启动后自动重算腔长。
            self.root.after(300, self._start_replan)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------------------------------------------------------- 外观
    def _setup_style(self):
        if os.name == "nt":
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:                           # noqa: BLE001
                pass
            try:
                import tkinter.font as tkfont
                for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont",
                             "TkHeadingFont"):
                    tkfont.nametofont(name).configure(family="Microsoft YaHei UI",
                                                      size=10)
            except Exception:                           # noqa: BLE001
                pass
        style = ttk.Style(self.root)
        if os.name == "nt":
            for theme in ("vista", "winnative", "clam"):
                if theme in style.theme_names():
                    style.theme_use(theme)
                    break
        style.configure("Hint.TLabel", foreground="#555555")
        style.configure("Big.TButton", padding=(12, 6))
        style.configure("Ok.TLabel", foreground="#0a7a2f")
        style.configure("Bad.TLabel", foreground="#b00020")

    # ---------------------------------------------------------- 总布局
    def _build_ui(self):
        self.root.title("Qaotu 建模助手 — Quantum Metal")
        self.root.geometry("1040x900")
        self.root.minsize(900, 700)

        self.nb = ttk.Notebook(self.root)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(8, 4))

        self.tab_params = ttk.Frame(self.nb)
        self.tab_build = ttk.Frame(self.nb)
        self.tab_check = ttk.Frame(self.nb)
        self.tab_sweep = ttk.Frame(self.nb)
        self.nb.add(self.tab_params, text="① 参数与导出")
        self.nb.add(self.tab_build, text="② AEDT 建模")
        self.nb.add(self.tab_check, text="③ 模型检查")
        self.nb.add(self.tab_sweep, text="④ 扫参")
        self.nb.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self._build_params_tab()
        self._build_build_tab()
        self._build_check_tab()
        self._build_sweep_tab()
        self._build_bottom()
        if not LOCAL:
            self.nb.tab(0, state="disabled")
            self.nb.tab(3, state="disabled")
            self.nb.select(1)

    def _build_bottom(self):
        bottom = ttk.Frame(self.root)
        bottom.pack(fill="both", padx=8, pady=(0, 8))

        row = ttk.Frame(bottom)
        row.pack(fill="x", pady=(0, 4))
        ttk.Label(row, text="当前命令：").pack(side="left")
        self.cmd_var = tk.StringVar()
        ttk.Entry(row, textvariable=self.cmd_var, state="readonly").pack(
            side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="停止", command=self.stop).pack(side="left", padx=2)
        ttk.Button(row, text="清空日志", command=self.clear_log).pack(side="left", padx=2)
        ttk.Button(row, text="打开 out 文件夹",
                   command=self.open_out).pack(side="left", padx=2)

        box = ttk.Frame(bottom)
        box.pack(fill="both", expand=True)
        self.log_text = tk.Text(box, height=11, wrap="word", state="disabled",
                                font=("Consolas", 9), background="#111418",
                                foreground="#d9e0e8", insertbackground="#d9e0e8")
        bar = ttk.Scrollbar(box, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=bar.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.log_text.tag_configure("ok", foreground="#7ddc9a")
        self.log_text.tag_configure("bad", foreground="#ff8a8a")
        self.log_text.tag_configure("cmd", foreground="#9cc4ff")

    # ---------------------------------------------------------- ① 参数
    def _build_params_tab(self):
        outer = ttk.Frame(self.tab_params, padding=10)
        outer.pack(fill="both", expand=True)

        if not LOCAL:
            ttk.Label(
                outer,
                text=("这一页需要完整仓库（含 src/spec.py 与 Qiskit Metal）。\n\n"
                      "内网机只拷了 out/ 时：直接用 ② AEDT 建模 和 ③ 模型检查；\n"
                      "参数和 JSON 请在有 QM 的本机生成后一起拷过来。"),
                style="Hint.TLabel", justify="left").pack(anchor="w", pady=8)
            return

        ttk.Label(outer,
                  text=("填每颗的仿真 f → 按 k 自动算 ΔL 和新腔长 → "
                        "点“采用新腔长并建模”。② 页里会自动出现新 JSON。"),
                  style="Hint.TLabel").pack(anchor="w", pady=(0, 8))

        self.consistency_label = ttk.Label(outer, text="", style="Hint.TLabel")
        self.consistency_label.pack(anchor="w", pady=(0, 6))

        model = ttk.LabelFrame(outer, text="模型", padding=6)
        model.pack(fill="x", pady=(0, 8))
        ttk.Label(model, text="模型").pack(side="left")
        self.v_model = tk.StringVar(
            value=SAMPLE_DESIGNS.get(self.state.get("model", "array"),
                                     SAMPLE_DESIGNS["array"]))
        self.cmb_model = ttk.Combobox(
            model, textvariable=self.v_model, state="readonly",
            width=10, values=list(SAMPLE_DESIGNS.values()))
        self.cmb_model.pack(side="left", padx=(4, 10))
        self.cmb_model.bind("<<ComboboxSelected>>", self._on_model_changed)
        ttk.Button(model, text="导出当前模型",
                   command=self.do_export_model).pack(side="left")
        ttk.Label(model, text="阵列 / PF 切换下方参数区；选择会保存，下次启动沿用",
                  style="Hint.TLabel").pack(side="left", padx=(10, 0))

        self.array_area = ttk.Frame(outer)
        self.array_area.pack(fill="both", expand=True)

        top = ttk.LabelFrame(self.array_area, text="阵列", padding=8)
        top.pack(fill="x")

        self.v_units = tk.StringVar(value=str(self.state["units"]))
        self.v_pitch = tk.StringVar(value=f"{self.state['pitch_mm']:.6f}")
        self.v_nstubs = tk.StringVar(value=str(self.state["pf_n_stubs"]))
        self.v_lbus = tk.StringVar(value=str(self.state["pf_l_bus"]))
        self.v_bridge_mode = tk.StringVar(
            value=self.state.get("bridge_mode", "exact"))

        ttk.Label(top, text="比特数").grid(row=0, column=0, sticky="w")
        sp = ttk.Spinbox(top, from_=1, to=64, width=6, textvariable=self.v_units,
                         command=self._on_units_changed)
        sp.grid(row=0, column=1, sticky="w", padx=(4, 16))
        sp.bind("<Return>", lambda _e: self._on_units_changed())
        sp.bind("<FocusOut>", self._on_units_focus_out)
        ttk.Label(top, text="阵列间距 (mm)").grid(row=0, column=2, sticky="w")
        ttk.Entry(top, textvariable=self.v_pitch, width=12).grid(
            row=0, column=3, sticky="w", padx=(4, 16))
        ttk.Label(top, text="PF 支节数").grid(row=0, column=4, sticky="w")
        ttk.Combobox(top, textvariable=self.v_nstubs, values=("2", "4"),
                     state="readonly", width=5).grid(row=0, column=5,
                                                     sticky="w", padx=(4, 16))
        ttk.Label(top, text="PF 总线 L_bus").grid(row=1, column=0, sticky="w",
                                                  pady=(4, 0))
        ttk.Entry(top, textvariable=self.v_lbus, width=12).grid(
            row=1, column=1, sticky="w", padx=(4, 16), pady=(4, 0))
        ttk.Label(top, text="布桥方式").grid(row=1, column=2, sticky="w",
                                             pady=(4, 0))
        ttk.Combobox(top, textvariable=self.v_bridge_mode,
                     values=("exact", "template"), state="readonly",
                     width=10).grid(row=1, column=3, sticky="w",
                                    padx=(4, 16), pady=(4, 0))

        self.v_anchor_on = tk.BooleanVar(
            value=bool(self.state.get("anchor_on", False)))
        self.v_anchor_unit = tk.StringVar(
            value=str(self.state.get("anchor_unit", 0)))
        self.v_anchor_gap = tk.StringVar(
            value=str(self.state.get("anchor_gap", "")))
        ttk.Checkbutton(top, text="自定义基准比特",
                        variable=self.v_anchor_on,
                        command=self._toggle_anchor).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(top, text="第几颗").grid(row=2, column=2, sticky="w",
                                           pady=(6, 0))
        self.sp_anchor = ttk.Spinbox(
            top, from_=0, to=max(0, self.state["units"] - 1), width=6,
            textvariable=self.v_anchor_unit)
        self.sp_anchor.grid(row=2, column=3, sticky="w", padx=(4, 16),
                            pady=(6, 0))
        ttk.Label(top, text="第一转弯 → 最近枝节").grid(
            row=2, column=4, sticky="w", pady=(6, 0))
        self.entry_anchor = ttk.Entry(top, textvariable=self.v_anchor_gap,
                                      width=12)
        self.entry_anchor.grid(row=2, column=5, sticky="w", padx=(4, 4),
                               pady=(6, 0))
        ttk.Label(top, text="如 4000um", style="Hint.TLabel").grid(
            row=2, column=6, sticky="w", pady=(6, 0))
        ttk.Label(top, text="频率-腔长斜率 k (GHz/mm)").grid(
            row=3, column=0, sticky="w", pady=(6, 0))
        self.v_slope = tk.StringVar(
            value=f"{float(self.state.get('slope_ghz_mm', 1.64)):g}")
        ttk.Entry(top, textvariable=self.v_slope, width=8).grid(
            row=3, column=1, sticky="w", padx=(4, 16), pady=(6, 0))
        self.v_slope.trace_add("write", lambda *_a: self._update_all_dl())
        ttk.Label(top,
                  text="ΔL(µm) = (f_sim − f_target) / k × 1000；"
                       "导出时把“新腔长”作为当前设计",
                  style="Hint.TLabel").grid(
            row=3, column=2, columnspan=5, sticky="w", pady=(6, 0))
        self._sync_anchor_widgets()

        table = ttk.LabelFrame(self.array_area, text="每单元参数（可直接改）",
                               padding=8)
        table.pack(fill="both", expand=True, pady=8)

        fillbar = ttk.Frame(table)
        fillbar.pack(fill="x", pady=(0, 6))
        ttk.Label(fillbar, text="批量填").pack(side="left")
        self.v_fill_col = tk.StringVar(value="腔长 (mm)")
        ttk.Combobox(fillbar, textvariable=self.v_fill_col, state="readonly",
                     width=14,
                     values=("腔长 (mm)", "耦合长度 (µm)")).pack(
            side="left", padx=(4, 6))
        ttk.Button(fillbar, text="统一值 / 等差 / 粘贴…",
                   command=self.open_fill_dialog).pack(side="left")
        ttk.Label(fillbar, text="目标频率列不开放批量填",
                  style="Hint.TLabel").pack(side="left", padx=(10, 0))

        self.rows_canvas = tk.Canvas(table, highlightthickness=0, height=300)
        scroll = ttk.Scrollbar(table, orient="vertical",
                               command=self.rows_canvas.yview)
        self.rows_canvas.configure(yscrollcommand=scroll.set)
        self.rows_canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.rows_frame = ttk.Frame(self.rows_canvas)
        self.rows_canvas.create_window((0, 0), window=self.rows_frame, anchor="nw")
        self.rows_frame.bind(
            "<Configure>",
            lambda _e: self.rows_canvas.configure(
                scrollregion=self.rows_canvas.bbox("all")))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.rows_canvas.bind(seq, self._on_wheel)

        self._rebuild_rows()

        self.param_status = ttk.Label(self.array_area, text="",
                                      style="Hint.TLabel")
        self.param_status.pack(anchor="w")
        self._update_param_status()

        buttons = ttk.Frame(self.array_area)
        buttons.pack(fill="x", pady=(6, 0))
        ttk.Button(buttons, text="恢复 spec 默认",
                   command=self.reset_params).pack(side="left", padx=2)
        ttk.Button(buttons, text="写入 spec.py",
                   command=self.do_write_spec).pack(side="left", padx=2)
        self.v_ask_path = tk.BooleanVar(
            value=bool(self.state.get("ask_export_path", True)))
        ttk.Checkbutton(buttons, text="导出时选择文件名",
                        variable=self.v_ask_path).pack(side="left", padx=(12, 2))

        ttk.Button(buttons, text="采用新腔长并建模", style="Big.TButton",
                   command=self.do_export_and_build).pack(side="right", padx=2)
        ttk.Button(buttons, text="只导出新腔长 JSON",
                   command=self.do_export_choice).pack(side="right", padx=2)
        self.v_export_bridge = tk.StringVar(value="无桥")
        ttk.Combobox(buttons, textvariable=self.v_export_bridge,
                     values=("无桥", "带桥"), state="readonly", width=6).pack(
            side="right", padx=(8, 2))
        ttk.Label(buttons, text="空气桥").pack(side="right", padx=(8, 2))

        self.pf_area = ttk.LabelFrame(outer, text="PF", padding=8)
        self._build_pf_area(self.pf_area)
        self._show_model(self.state.get("model", "array"))

    def _build_pf_area(self, area):
        params = self.state.get("pf_params") or default_pf_params()
        self.v_pf = {}
        for i, (key, text) in enumerate(PF_FIELDS):
            row, col = divmod(i, 2)
            ttk.Label(area, text=text).grid(row=row, column=col * 2,
                                            sticky="w", pady=2)
            if key == "n_stubs":
                var = tk.StringVar(value=str(params.get("n_stubs", 4)))
                widget = ttk.Combobox(area, textvariable=var, values=("2", "4"),
                                      state="readonly", width=12)
            else:
                var = tk.StringVar(value=str(params.get(key, "")))
                widget = ttk.Entry(area, textvariable=var, width=16)
            widget.grid(row=row, column=col * 2 + 1, sticky="w",
                        padx=(4, 24), pady=2)
            self.v_pf[key] = var

        hint_row = (len(PF_FIELDS) + 1) // 2
        ttk.Label(area,
                  text=("尺寸可写 4000um / 4mm；长度/宽度/半径必须为正，"
                        "n_stubs 只能 2 或 4。导出写到 out/pf_only_netlist.json。"),
                  style="Hint.TLabel").grid(row=hint_row, column=0,
                                            columnspan=4, sticky="w",
                                            pady=(6, 4))

        bar = ttk.Frame(area)
        bar.grid(row=hint_row + 1, column=0, columnspan=4, sticky="w")
        ttk.Button(bar, text="恢复 spec 默认",
                   command=self.reset_pf_params).pack(side="left", padx=2)
        ttk.Button(bar, text="导出 PF 网表",
                   command=self.do_export_pf).pack(side="left", padx=2)
        ttk.Button(bar, text="应用到阵列",
                   command=self.apply_pf_to_array).pack(side="left", padx=2)

        self.pf_status = ttk.Label(area, text="", style="Hint.TLabel")
        self.pf_status.grid(row=hint_row + 2, column=0, columnspan=4,
                            sticky="w")

    def _current_model(self) -> str:
        var = getattr(self, "v_model", None)
        if var is None:
            return self.state.get("model", "array")
        return next((k for k, v in SAMPLE_DESIGNS.items()
                     if v == var.get()), "array")

    def _show_model(self, key: str):
        if key == "pf":
            self.array_area.pack_forget()
            self.pf_area.pack(fill="both", expand=True)
        else:
            self.pf_area.pack_forget()
            self.array_area.pack(fill="both", expand=True)

    def _on_model_changed(self, _event=None):
        self._collect_params(tolerant=True)
        self._collect_pf_params(tolerant=True)
        key = self._current_model()
        self.state["model"] = key
        self._show_model(key)
        save_state(self.state)
        self._refresh_cmd_preview()
        self.status(f"当前模型：{SAMPLE_DESIGNS[key]}。")

    def _collect_pf_params(self, tolerant=False) -> bool:
        """把 PF 面板的值收回 state；tolerant=True 时坏值保留旧值。"""
        if not getattr(self, "v_pf", None):
            return True
        raw = {key: var.get().strip() for key, var in self.v_pf.items()}
        errors = pf_param_errors(raw)
        if errors and not tolerant:
            messagebox.showwarning("PF 参数有误", "\n".join(errors))
            return False
        merged = dict(self.state.get("pf_params") or {})
        for key, value in raw.items():
            if not pf_param_errors({key: value}):
                merged[key] = value
        self.state["pf_params"] = normalize_pf_params(merged)
        return not errors

    def _sync_pf_vars(self):
        params = self.state.get("pf_params") or default_pf_params()
        for key, var in getattr(self, "v_pf", {}).items():
            var.set(str(params.get(key, "")))

    def reset_pf_params(self):
        self.state["pf_params"] = default_pf_params()
        self._sync_pf_vars()
        save_state(self.state)
        self.status("PF 参数已恢复 spec 默认值。")

    def apply_pf_to_array(self):
        if not self._collect_pf_params():
            return
        self.state = apply_pf_params_to_array(
            self.state, self.state["pf_params"])
        self.v_nstubs.set(str(self.state["pf_n_stubs"]))
        self.v_lbus.set(str(self.state["pf_l_bus"]))
        self._collect_params(tolerant=True)
        save_state(self.state)
        self._refresh_cmd_preview()
        self.status(f"PF 参数已应用到阵列：n_stubs={self.state['pf_n_stubs']}，"
                    f"L_bus={self.state['pf_l_bus']}。")

    def do_export_model(self):
        if self._current_model() == "pf":
            self.do_export_pf()
        else:
            self.do_export_choice()

    def do_export_pf(self):
        """页① PF：按当前参数导出 out/pf_only_netlist.json。"""
        if not LOCAL:
            return
        if self.proc is not None:
            messagebox.showwarning(
                "正在运行", "当前还有任务没结束，等它完成再导出 PF 网表。")
            return
        if not self._collect_pf_params():
            return
        save_state(self.state)
        pf_json = write_pf_override(self.state["pf_params"])
        if pf_json is None:
            self.log("[PF] 覆盖文件写入失败：本次导出使用 spec 默认 PF 参数。",
                     "bad")
        self._pending_select_json = PF_EXPORT_FILE
        self.run(pf_export_cmd(PF_EXPORT_FILE, pf_json), "导出 PF 网表")

    def _on_wheel(self, event):
        if getattr(event, "num", None) == 4:
            delta = -1
        elif getattr(event, "num", None) == 5:
            delta = 1
        else:
            delta = -1 if event.delta > 0 else 1
        self.rows_canvas.yview_scroll(delta, "units")

    def _rebuild_rows(self):
        for child in self.rows_frame.winfo_children():
            child.destroy()
        self._entries_len = []
        self._entries_cpl = []
        self._sim_freq_vars = []
        self._entry_widgets_len = []
        self._dl_labels = []
        self._new_len_labels = []

        headers = ("单元", "当前腔长 (mm)", "仿真 f (GHz)", "目标 f (GHz)",
                   "ΔL (µm)", "新腔长 (mm)", "耦合长度 (µm)")
        for col, text in enumerate(headers):
            ttk.Label(self.rows_frame, text=text).grid(
                row=0, column=col, sticky="w", padx=6, pady=(0, 4))

        n = self.state["units"]
        self._shown_units = n
        targets = self.state.get("target_freqs") or []
        sims = self.state.get("sim_freqs") or []
        for i in range(n):
            ttk.Label(self.rows_frame, text=f"u{i}").grid(
                row=i + 1, column=0, sticky="w", padx=6)
            v_len = tk.StringVar(value=f"{self.state['res_lengths_mm'][i]:.6f}")
            sim = sims[i] if i < len(sims) else None
            v_sim = tk.StringVar(value="" if sim is None else f"{float(sim):.6f}")
            v_cpl = tk.StringVar(value=f"{self.state['coupling_um'][i]:g}")

            w_len = ttk.Entry(self.rows_frame, textvariable=v_len, width=12)
            w_len.grid(row=i + 1, column=1, sticky="w", padx=6, pady=1)
            w_sim = ttk.Entry(self.rows_frame, textvariable=v_sim, width=10)
            w_sim.grid(row=i + 1, column=2, sticky="w", padx=6, pady=1)
            target = (f"{targets[i]:.6f}" if i < len(targets)
                      and targets[i] is not None else "—")
            ttk.Label(self.rows_frame, text=target, width=10).grid(
                row=i + 1, column=3, sticky="w", padx=6)
            dl_lbl = ttk.Label(self.rows_frame, text="+0.00", width=9)
            dl_lbl.grid(row=i + 1, column=4, sticky="w", padx=6)
            new_lbl = ttk.Label(self.rows_frame, text="", width=12)
            new_lbl.grid(row=i + 1, column=5, sticky="w", padx=6)
            ttk.Entry(self.rows_frame, textvariable=v_cpl, width=10).grid(
                row=i + 1, column=6, sticky="w", padx=6, pady=1)

            self._entries_len.append(v_len)
            self._entries_cpl.append(v_cpl)
            self._sim_freq_vars.append(v_sim)
            self._entry_widgets_len.append(w_len)
            self._dl_labels.append(dl_lbl)
            self._new_len_labels.append(new_lbl)
            v_len.trace_add("write", lambda *_a, idx=i: self._update_dl_row(idx))
            v_sim.trace_add("write", lambda *_a, idx=i: self._update_dl_row(idx))

        self._update_all_dl()
        if getattr(self, "param_status", None) is not None:
            self._update_param_status()
        if getattr(self, "sp_anchor", None) is not None:
            self._sync_anchor_widgets()

    def _update_dl_row(self, i: int):
        if i >= len(self._dl_labels):
            return
        try:
            length = float(self._entries_len[i].get())
        except Exception:                               # noqa: BLE001
            return
        try:
            slope = float(self.v_slope.get())
            if slope <= 0:
                raise ValueError
        except Exception:                               # noqa: BLE001
            slope = 1.64
        targets = self.state.get("target_freqs") or []
        target = (targets[i] if i < len(targets)
                  and targets[i] is not None else None)
        freq = _float_or_none(self._sim_freq_vars[i].get())
        if freq is None or target is None:
            dl_um = 0.0
        else:
            dl_um = (freq - target) / slope * 1000.0
        self._dl_labels[i].configure(text=f"{dl_um:+.2f}")
        self._new_len_labels[i].configure(
            text=f"{length + dl_um / 1000.0:.6f}")

    def _update_all_dl(self):
        for i in range(len(self._entries_len)):
            self._update_dl_row(i)

    def open_fill_dialog(self):
        n = self.state["units"]
        if self.v_fill_col.get().startswith("腔长"):
            column, converter = "len", _length_mm_from
            title = "批量填腔长 (mm)"
        else:
            column, converter = "cpl", _um_from
            title = "批量填耦合长度 (µm)"
        FillDialog(self.root, title, n, converter,
                   lambda values: self._apply_fill_column(column, values))

    def _apply_fill_column(self, column: str, values):
        vars_ = self._entries_len if column == "len" else self._entries_cpl
        for i, value in enumerate(values):
            if i >= len(vars_):
                break
            if column == "len":
                vars_[i].set(f"{float(value):.6f}")
            else:
                vars_[i].set(f"{float(value):g}")
        self._collect_params(tolerant=True)
        self._update_all_dl()
        self._refresh_cmd_preview()
        self.status(f"已批量填 {min(len(values), len(vars_))} 个"
                    f"{'腔长' if column == 'len' else '耦合长度'}；"
                    "没有自动导出。")

    def _update_param_status(self):
        if self.state.get("anchor_on") and self.state.get("anchor_gap"):
            anchor = (f"基准 u{self.state['anchor_unit']} → "
                      f"{self.state['anchor_gap']}")
        else:
            anchor = "基准 = 最后一颗"
        self.param_status.configure(
            text=f"参数来源：{self.state.get('_source', '—')}；"
                 f"共 {self.state['units']} 个单元；{anchor}。"
                 f"填仿真 f 后按 k 算 ΔL 和新腔长。")

    def _on_units_focus_out(self, _event=None):
        try:
            new = int(float(self.v_units.get()))
        except Exception:                               # noqa: BLE001
            return
        if new != self.state["units"]:
            self._on_units_changed()

    def _on_units_changed(self):
        old_units = self.state["units"]
        self._collect_params(tolerant=True)
        changed = self.state["units"] != old_units
        self._rebuild_rows()
        if hasattr(self, "s1_rows"):
            self._rebuild_sweep_tables(preserve=True)
        if changed:
            self._start_replan()

    def _run_background(self, work, on_done):
        """后台线程跑 work()，主线程轮询队列取结果。

        Tk 不是线程安全的：不能在后台线程里直接调 ``root.after``。
        """
        q = queue.Queue()

        def runner():
            try:
                q.put(("ok", work()))
            except Exception as exc:                    # noqa: BLE001
                q.put(("err", exc))

        threading.Thread(target=runner, daemon=True).start()

        def poll():
            try:
                kind, payload = q.get_nowait()
            except queue.Empty:
                try:
                    self.root.after(100, poll)
                except Exception:                       # noqa: BLE001
                    pass
                return
            on_done(kind, payload)

        self.root.after(100, poll)

    def _start_replan(self):
        """比特数变了：目标频率已均分，后台按新目标重算全部腔长。"""
        n = self.state["units"]
        self._replan_gen += 1
        gen = self._replan_gen
        self._replanning = True
        self._set_length_entry_state("disabled")
        f0 = self.state["target_freqs"][0]
        f1 = self.state["target_freqs"][-1]
        self.status(f"已按 {n} 个比特重排目标频率 {f0:.3f}–{f1:.3f} GHz，"
                    f"正在重算腔长…")
        freqs = list(self.state["target_freqs"])

        def done(kind, payload):
            if gen != self._replan_gen:
                return
            if kind == "ok":
                self._apply_lengths(payload, gen)
            else:
                self._apply_lengths_failed(payload, gen)

        self._run_background(lambda: self._compute_lengths(freqs), done)

    def _compute_lengths(self, freqs):
        proc = subprocess.run(
            [_python(), "-c", _LEN_CODE] + [f"{f:.6f}" for f in freqs],
            cwd=str(PROJECT_ROOT), env=_env(), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180)
        lengths = None
        for line in proc.stdout.splitlines():
            if line.startswith("__LEN__"):
                lengths = json.loads(line[len("__LEN__"):])
        if lengths is None:
            tail = (proc.stderr or proc.stdout)[-800:]
            raise RuntimeError(tail.strip() or f"返回码 {proc.returncode}")
        return lengths

    def _apply_lengths(self, lengths, gen):
        if gen != self._replan_gen:
            return
        n = self.state["units"]
        vals = [float(v) for v in lengths][:n]
        if len(vals) != n:
            self._apply_lengths_failed(
                f"返回 {len(vals)} 个腔长，但当前是 {n} 个比特", gen)
            return
        self.state["res_lengths_mm"] = vals
        self.state["sim_freqs"] = [None] * n
        self.state["_needs_replan"] = False
        self._rebuild_rows()
        if hasattr(self, "s1_rows"):
            self._rebuild_sweep_tables(preserve=True)
        self._replanning = False
        self._set_length_entry_state("normal")
        self._refresh_cmd_preview()
        f0 = self.state["target_freqs"][0]
        f1 = self.state["target_freqs"][-1]
        self.status(f"已按 {f0:.3f}–{f1:.3f} GHz 重算 {n} 个腔长。")

    def _apply_lengths_failed(self, exc, gen):
        if gen != self._replan_gen:
            return
        self._replanning = False
        self._set_length_entry_state("normal")
        self.status(f"按目标频率重算腔长失败：{exc}")

    def _set_length_entry_state(self, state):
        for widget in getattr(self, "_entry_widgets_len", []):
            try:
                widget.configure(state=state)
            except Exception:                           # noqa: BLE001
                pass

    def _units_pending(self) -> bool:
        try:
            return int(float(self.v_units.get())) != self.state["units"]
        except Exception:                               # noqa: BLE001
            return False

    def _units_ready(self) -> bool:
        if self._units_pending():
            self._on_units_changed()
        if self._replanning:
            messagebox.showwarning(
                "正在重算",
                "正在按新的比特数重算目标频率和腔长，\n"
                "请等状态栏提示完成后再操作。")
            return False
        if self.state.get("_needs_replan"):
            messagebox.showwarning(
                "腔长未初始化",
                "目标频率已经按新比特数重排，但腔长还没初始化。\n"
                "请稍等自动重算，或点「恢复 spec 默认」重新加载。")
            return False
        return True

    def _toggle_anchor(self):
        if self.v_anchor_on.get() and not self.v_anchor_gap.get().strip():
            self.v_anchor_gap.set("4000um")
            self.status("基准间距先填了 4000um，可改成你要的值。")
        self._sync_anchor_widgets()
        self._collect_params(tolerant=True)
        self._refresh_cmd_preview()

    def _sync_anchor_widgets(self):
        if getattr(self, "sp_anchor", None) is None:
            return
        n = self.state["units"]
        self.sp_anchor.configure(from_=0, to=max(0, n - 1))
        try:
            u = int(float(self.v_anchor_unit.get()))
        except Exception:                               # noqa: BLE001
            u = 0
        u = max(0, min(n - 1, u))
        self.v_anchor_unit.set(str(u))
        state = "normal" if self.v_anchor_on.get() else "disabled"
        self.sp_anchor.configure(state=state)
        self.entry_anchor.configure(state=state)

    def _collect_params(self, tolerant=False) -> bool:
        """把界面上的值收回 state；tolerant=True 时坏值保留旧值。"""
        old = self.state
        try:
            units = max(1, min(64, int(float(self.v_units.get()))))
        except Exception:                               # noqa: BLE001
            if tolerant:
                units = old["units"]
            else:
                messagebox.showwarning("参数有误", "比特数必须是 1–64 的整数。")
                return False
        try:
            pitch = float(self.v_pitch.get())
        except Exception:                               # noqa: BLE001
            if tolerant:
                pitch = old["pitch_mm"]
            else:
                messagebox.showwarning("参数有误", "阵列间距必须是数字（mm）。")
                return False

        lengths = _pad(list(old["res_lengths_mm"]), units,
                       old["res_lengths_mm"][-1] if old["res_lengths_mm"] else 4.0)
        coupling = _pad(list(old["coupling_um"]), units,
                        old["coupling_um"][-1] if old["coupling_um"] else 200.0)
        for i, var in enumerate(self._entries_len[:units]):
            try:
                lengths[i] = float(var.get())
            except Exception:                           # noqa: BLE001
                if not tolerant:
                    messagebox.showwarning("参数有误", f"u{i} 的腔长不是数字。")
                    return False
        for i, var in enumerate(self._entries_cpl[:units]):
            try:
                coupling[i] = float(var.get())
            except Exception:                           # noqa: BLE001
                if not tolerant:
                    messagebox.showwarning("参数有误", f"u{i} 的耦合长度不是数字。")
                    return False

        sims = _pad(list(old.get("sim_freqs") or []), units, None)
        for i, var in enumerate(getattr(self, "_sim_freq_vars", [])[:units]):
            raw = var.get().strip()
            if not raw:
                sims[i] = None
                continue
            try:
                sims[i] = float(raw)
            except Exception:                           # noqa: BLE001
                if not tolerant:
                    messagebox.showwarning(
                        "参数有误", f"u{i} 的仿真频率不是数字。")
                    return False
                sims[i] = None
        try:
            slope = float(self.v_slope.get())
            if slope <= 0:
                raise ValueError
        except Exception:                               # noqa: BLE001
            if not tolerant:
                messagebox.showwarning(
                    "参数有误", "频率-腔长斜率 k 必须是正数（GHz/mm）。")
                return False
            slope = float(old.get("slope_ghz_mm") or 1.64)

        anchor_on = bool(self.v_anchor_on.get())
        try:
            anchor_unit = int(float(self.v_anchor_unit.get()))
        except Exception:                               # noqa: BLE001
            anchor_unit = int(old.get("anchor_unit", 0))
        anchor_unit = max(0, min(units - 1, anchor_unit))
        anchor_gap = self.v_anchor_gap.get().strip()
        if anchor_on:
            if not anchor_gap:
                if not tolerant:
                    messagebox.showwarning(
                        "参数有误",
                        "勾选“自定义基准比特”后，要填写它到最近枝节的间距\n"
                        "（如 4000um）。")
                    return False
                anchor_gap = str(old.get("anchor_gap", ""))
            else:
                try:
                    gap_um = _um_from(anchor_gap)
                    if gap_um <= 0:
                        raise ValueError
                except Exception:                       # noqa: BLE001
                    if not tolerant:
                        messagebox.showwarning(
                            "参数有误", f"基准间距 {anchor_gap!r} 不是正的尺寸\n"
                                       "（可写 4000um / 4mm）。")
                        return False
                    anchor_gap = str(old.get("anchor_gap", ""))
                else:
                    anchor_gap = f"{gap_um:g}um"

        targets = list(old.get("target_freqs") or [])
        if units != old["units"] or len(targets) != units:
            targets = _even_freqs(units)
        targets = [float(v) for v in targets][:units]
        qc_targets = list(old.get("target_qc") or [])
        qc_targets = (qc_targets + [None] * units)[:units]
        solve = self._solve_from_vars()

        self.state = _normalize(dict(
            old, units=units, pitch_mm=pitch,
            pf_n_stubs=(4 if self.v_nstubs.get() == "4" else 2),
            pf_l_bus=self.v_lbus.get().strip() or old["pf_l_bus"],
            bridge_mode=self.v_bridge_mode.get(),
            anchor_on=anchor_on, anchor_unit=anchor_unit,
            anchor_gap=anchor_gap,
            ask_export_path=bool(self.v_ask_path.get()),
            ask_build_json=bool(self.v_ask_build.get()),
            target_freqs=targets, target_qc=qc_targets,
            sim_freqs=sims, slope_ghz_mm=slope,
            res_lengths_mm=lengths, coupling_um=coupling,
            **solve))
        self.state["_source"] = "界面编辑"
        self.v_units.set(str(self.state["units"]))
        self.v_pitch.set(f"{self.state['pitch_mm']:.6f}")
        self.v_nstubs.set(str(self.state["pf_n_stubs"]))
        self.v_lbus.set(str(self.state["pf_l_bus"]))
        self.v_bridge_mode.set(self.state.get("bridge_mode", "exact"))
        self.v_anchor_on.set(bool(self.state.get("anchor_on", False)))
        self.v_anchor_unit.set(str(self.state.get("anchor_unit", 0)))
        self.v_anchor_gap.set(str(self.state.get("anchor_gap", "")))
        self.v_ask_path.set(bool(self.state.get("ask_export_path", True)))
        self.v_ask_build.set(bool(self.state.get("ask_build_json", True)))
        self.v_slope.set(f"{self.state.get('slope_ghz_mm', 1.64):g}")
        self._sync_anchor_widgets()
        if not tolerant:
            self.param_status.configure(
                text=f"参数来源：界面编辑；共 {units} 个单元。"
                     f"填仿真 f 后按 k 算 ΔL 和新腔长。")
        return True

    def reset_params(self):
        if not LOCAL:
            return
        # 取消可能在跑的后台重算，避免旧结果落到新表格上。
        self._replan_gen += 1
        self._replanning = False
        self.state = _state_from_spec()
        try:
            STATE_FILE.unlink()
        except FileNotFoundError:
            pass
        except Exception:                               # noqa: BLE001
            pass
        self.v_units.set(str(self.state["units"]))
        self.v_pitch.set(f"{self.state['pitch_mm']:.6f}")
        self.v_nstubs.set(str(self.state["pf_n_stubs"]))
        self.v_lbus.set(str(self.state["pf_l_bus"]))
        self.v_bridge_mode.set(self.state.get("bridge_mode", "exact"))
        self.v_anchor_on.set(bool(self.state.get("anchor_on", False)))
        self.v_anchor_unit.set(str(self.state.get("anchor_unit", 0)))
        self.v_anchor_gap.set(str(self.state.get("anchor_gap", "")))
        self.v_ask_path.set(bool(self.state.get("ask_export_path", True)))
        self.v_ask_build.set(bool(self.state.get("ask_build_json", True)))
        self.v_slope.set(f"{self.state.get('slope_ghz_mm', 1.64):g}")
        self._set_solve_vars_from_state()
        self._rebuild_rows()
        if hasattr(self, "s1_rows"):
            self._rebuild_sweep_tables(preserve=False)
        self._refresh_cmd_preview()
        self.status("已恢复 spec.py 的值。")

    def replan_lengths(self):
        """手动按当前目标频率重算全部腔长（λ/4）。"""
        if not self._units_ready():
            return
        if not self._collect_params():
            return
        f0 = self.state["target_freqs"][0]
        f1 = self.state["target_freqs"][-1]
        if not messagebox.askyesno(
                "重算腔长",
                f"按目标频率 {f0:.3f}–{f1:.3f} GHz 重算全部腔长？\n"
                f"当前表格里的腔长会被覆盖。"):
            return
        self._start_replan()

    def _new_lengths_mm(self):
        n = self.state["units"]
        slope = float(self.state.get("slope_ghz_mm") or 1.64)
        out = []
        sims = self.state.get("sim_freqs") or []
        targets = self.state.get("target_freqs") or []
        for i in range(n):
            length = self.state["res_lengths_mm"][i]
            freq = sims[i] if i < len(sims) else None
            target = targets[i] if i < len(targets) else None
            if freq is None or target is None:
                out.append(length)
            else:
                out.append(length + (float(freq) - float(target)) / slope)
        return out

    def _adopt_new_lengths(self) -> bool:
        """把 新腔长 = 当前腔长 + (f_sim - f_target)/k 设为当前设计。"""
        if not self._units_ready():
            return False
        if not self._collect_params():
            return False
        self.state["res_lengths_mm"] = self._new_lengths_mm()
        self.state["sim_freqs"] = [None] * self.state["units"]
        self.state["_source"] = "界面编辑"
        save_state(self.state)
        self._rebuild_rows()
        if hasattr(self, "s1_rows"):
            self._rebuild_sweep_tables(preserve=True)
        self._refresh_cmd_preview()
        return True

    def _compute_freqs(self, lengths):
        proc = subprocess.run(
            [_python(), "-c", _FREQ_CODE] + [f"{v:.6f}" for v in lengths],
            cwd=str(PROJECT_ROOT), env=_env(), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180)
        freqs = None
        for line in proc.stdout.splitlines():
            if line.startswith("__FREQ__"):
                freqs = json.loads(line[len("__FREQ__"):])
        if freqs is None:
            tail = (proc.stderr or proc.stdout)[-800:]
            raise RuntimeError(tail.strip() or f"返回码 {proc.returncode}")
        return freqs

    def compute_freqs(self):
        if not self._units_ready():
            return
        if not self._collect_params():
            return
        lengths = list(self.state["res_lengths_mm"])
        self.status("计算等效频率中（首次导入 Qiskit Metal 可能要几秒）…")

        def done(kind, payload):
            if kind == "ok":
                self._apply_freqs(payload)
            else:
                self.status(f"频率计算失败：{payload}")

        self._run_background(lambda: self._compute_freqs(lengths), done)

    def _apply_freqs(self, freqs):
        for lbl, value in zip(self._freq_labels, freqs):
            lbl.configure(text=f"{value:.4f}")
        self.status("等效频率已更新。")

    def _export_bridges(self) -> bool:
        return self.v_export_bridge.get() == "带桥"

    def do_export_choice(self):
        self.do_export(self._export_bridges())

    def _choose_export_path(self, bridges: bool) -> Path | None:
        """保存对话框：可覆盖已有 JSON，也可输入新文件名。"""
        default = export_name(self.state, bridges)
        chosen = filedialog.asksaveasfilename(
            parent=self.root,
            title="保存几何 JSON（可覆盖已有文件，也可新建）",
            initialdir=str(default.parent),
            initialfile=default.name,
            defaultextension=".json",
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")],
            confirmoverwrite=True)
        if not chosen:
            self.status("已取消导出。")
            return None
        return Path(chosen)

    def _export_target(self, bridges: bool) -> Path | None:
        if self.state.get("ask_export_path", True):
            return self._choose_export_path(bridges)
        return export_name(self.state, bridges)

    def do_export(self, bridges: bool):
        self._collect_pf_params(tolerant=True)
        if not self._adopt_new_lengths():
            return
        save_state(self.state)
        out = self._export_target(bridges)
        if out is None:
            return
        self._last_export = out
        self._last_export_bridges = bridges
        self._last_export_state = json.loads(json.dumps(self.state))
        self.v_json.set(str(out))
        pf_json = write_pf_override(self.state.get("pf_params") or {})
        if pf_json is None:
            self.log("[PF] 覆盖文件写入失败：本次阵列导出使用 spec 默认 PF 参数。",
                     "bad")
        cmd = export_cmd(self.state, bridges, out, pf_json)
        self.run(cmd, f"导出 {'带桥' if bridges else '无桥'} JSON")

    def do_export_and_build(self):
        """改完参数一步到位：导出 JSON → 直接进 AEDT 建模。"""
        if self.proc is not None:
            messagebox.showwarning("正在运行",
                                   "当前还有任务没结束，等它完成再点“导出并建模”。")
            return
        self._collect_pf_params(tolerant=True)
        if not self._adopt_new_lengths():
            return
        save_state(self.state)
        bridges = self._export_bridges()
        out = self._export_target(bridges)
        if out is None:
            return
        self._last_export = out
        self._last_export_bridges = bridges
        self._last_export_state = json.loads(json.dumps(self.state))
        self.v_json.set(str(out))
        pf_json = write_pf_override(self.state.get("pf_params") or {})
        if pf_json is None:
            self.log("[PF] 覆盖文件写入失败：本次阵列导出使用 spec 默认 PF 参数。",
                     "bad")
        opts = self._build_opts()
        opts["json"] = str(out)
        opts["bridges"] = bridges
        self._build_vars["bridges"].set(bridges)
        self._pending = [
            (export_cmd(self.state, bridges, out, pf_json),
             f"导出 {'带桥' if bridges else '无桥'} JSON"),
            (build_cmd(opts), "AEDT 建模"),
        ]
        self._start_next()

    # ---------------------------------------------------------- 核对块
    @staticmethod
    def _load_netlist_dict(path) -> dict | None:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:                               # noqa: BLE001
            return None

    def _export_extra_mm(self) -> float:
        spec = _load_spec_module()
        if spec is not None:
            try:
                return _mm_from(spec.RES_LENGTH_SHORTEN)
            except Exception:                           # noqa: BLE001
                pass
        return 0.5

    @staticmethod
    def _freq_fn():
        if not LOCAL:
            return None
        try:
            from Qaotu.src.toolbox_metal.design_resonator import freq_for_length
        except Exception:                               # noqa: BLE001
            return None
        return lambda mm: freq_for_length(float(mm) * 1e-3)

    def _verify_export_block(self):
        path, state = self._last_export, self._last_export_state
        if path is None or state is None:
            return
        data = self._load_netlist_dict(path)
        if data is None:
            self.log(f"[核对] 读取网表失败：{path}", "bad")
            return
        result = compare_export(state, data, self._export_extra_mm(),
                                self._freq_fn())
        summary = summarize_netlist(data)
        block = format_export_check(
            result, Path(path).name,
            format_pf_params(summary) if summary.get("ok") else "")
        self.log(block, "ok" if result["ok"] else "bad")
        try:
            append_report(path, block)
        except Exception as exc:                        # noqa: BLE001
            self.log(f"[核对] 写报告失败：{exc}", "bad")
        self._refresh_summary_card()
        self._update_consistency_badge()

    def _verify_build_block(self):
        path = self._last_build_json
        if path is None:
            return
        actual = parse_build_log("\n".join(self._run_lines))
        if self._expected_counts is None:
            self.log("[核对] 没有取到 dry-run 预期计数，跳过建模核对。", "bad")
            return
        result = compare_build(self._expected_counts, actual)
        block = format_build_check(result, Path(path).name)
        self.log(block, "ok" if result["ok"] else "bad")
        try:
            append_report(path, block)
        except Exception as exc:                        # noqa: BLE001
            self.log(f"[核对] 写报告失败：{exc}", "bad")

    def _append_check_model_block(self):
        summary = parse_check_model_summary("\n".join(self._run_lines))
        block = format_check_model_block(summary)
        self.log(block, "ok" if summary.get("objects") is not None else "bad")
        if self._last_build_json is not None:
            try:
                append_report(self._last_build_json, block)
            except Exception as exc:                    # noqa: BLE001
                self.log(f"[核对] 写报告失败：{exc}", "bad")

    def _preflight_pass(self):
        plan = parse_dry_run_summary("\n".join(self._run_lines))
        instances = self._preflight_instances
        if not plan:
            self.log("预飞：没有解析到 dry-run 摘要。", "bad")
            return
        self.log(
            f"预飞通过：合同 {instances if instances is not None else '—'} 实例，"
            f"计划 {plan['sheets']} 张片 / {plan['unite_steps']} 步 unite / "
            f"{plan['fillet_targets']} 个倒角目标 / {plan['ports']} 端口 / "
            f"{plan['bridges']} 座桥", "ok")

    def _expected_counts_for(self, path: Path, opts: dict) -> dict | None:
        cmd = build_cmd(dict(opts, json=str(path), dry_run=True,
                             solve=False, check_only=False))
        try:
            proc = subprocess.run(
                cmd, cwd=str(PROJECT_ROOT if LOCAL else HERE), env=_env(),
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=180)
        except Exception:                               # noqa: BLE001
            return None
        return parse_dry_run_summary((proc.stdout or "") + (proc.stderr or ""))

    def _select_pending_export(self):
        path = self._pending_select_json
        self._pending_select_json = None
        if path is None or not Path(path).is_file():
            return
        path = Path(path)
        self.v_json.set(path.name if path.parent == HERE else str(path))
        try:
            self.nb.select(1)
        except Exception:                               # noqa: BLE001
            pass
        self._on_json_selected()

    def preflight(self):
        path = self._json_path()
        if path is None or not path.is_file():
            messagebox.showwarning(
                "找不到 JSON",
                "请先在 ① 页导出 JSON，或在 ② 页点“选择文件…”选一个 JSON。")
            return
        opts = self._build_opts()
        opts["json"] = str(path)
        self._preflight_instances = None
        self._pending = preflight_cmds(opts)
        self._start_next()

    def do_write_spec(self):
        if not self._adopt_new_lengths():
            return
        if not messagebox.askyesno(
                "写入 spec.py",
                "将把当前界面的比特数 / 间距 / 每单元腔长 / 耦合长度\n"
                "写回 src/spec.py（会先备份到系统临时目录）。\n\n"
                "确定写入吗？"):
            return
        try:
            backup = write_spec(self.state)
        except Exception as exc:                        # noqa: BLE001
            messagebox.showerror("写入失败", str(exc))
            return
        save_state(self.state)
        self.state["_source"] = "spec.py（已写入）"
        self.status(f"已写入 spec.py；原文件备份在 {backup}")

    # ---------------------------------------------------------- ② 建模
    def _build_build_tab(self):
        outer = ttk.Frame(self.tab_build, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer,
                  text="① 选 JSON　② 选项已经按正式建模配好（一般不用动）　③ 点“开始建模”",
                  style="Hint.TLabel").pack(anchor="w", pady=(0, 8))

        file_row = ttk.Frame(outer)
        file_row.pack(fill="x", pady=(0, 8))
        ttk.Label(file_row, text="几何 JSON").pack(side="left")
        self.v_json = tk.StringVar()
        self.cmb_json = ttk.Combobox(file_row, textvariable=self.v_json,
                                     state="readonly", width=46)
        self.cmb_json.pack(side="left", padx=6)
        self.cmb_json.bind("<<ComboboxSelected>>", lambda _e: self._on_json_selected())
        ttk.Button(file_row, text="刷新", command=self._refresh_json_list).pack(
            side="left", padx=2)
        ttk.Button(file_row, text="选择文件…", command=self._browse_json).pack(
            side="left", padx=2)

        self.v_ask_build = tk.BooleanVar(
            value=bool(self.state.get("ask_build_json", True)))
        ttk.Checkbutton(
            outer,
            text="建模前弹出文件选择（“导出并建模”直接用刚导出的文件）",
            variable=self.v_ask_build).pack(anchor="w", pady=(0, 8))

        card = ttk.LabelFrame(outer, text="网表摘要", padding=6)
        card.pack(fill="x", pady=(0, 8))
        self.summary_text = tk.Text(card, height=8, wrap="none", state="disabled",
                                    font=("Consolas", 9), background="#f4f6f8")
        self.summary_text.pack(fill="x")
        self.v_summary_units = tk.BooleanVar(value=False)
        ttk.Checkbutton(card, text="显示逐单元臂长 / 耦合",
                        variable=self.v_summary_units,
                        command=self._refresh_summary_card).pack(
            anchor="w", pady=(4, 0))

        opts = ttk.LabelFrame(outer, text="建模选项", padding=8)
        opts.pack(fill="x", pady=(0, 8))
        preset_row = ttk.Frame(opts)
        preset_row.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        ttk.Label(preset_row, text="预设").pack(side="left")
        self.v_preset = tk.StringVar(value="自定义")
        self.cmb_preset = ttk.Combobox(
            preset_row, textvariable=self.v_preset, state="readonly",
            width=12, values=PRESET_NAMES)
        self.cmb_preset.pack(side="left", padx=(4, 0))
        self.cmb_preset.bind("<<ComboboxSelected>>",
                             lambda _e: self._on_preset_selected())
        checks = [
            ("fresh", "新建设计 (--fresh)"),
            ("no_fillet", "关闭倒角 (--no-fillet)"),
            ("keep_etch", "保留负片 (--keep-etch)"),
            ("substrate", "硅基底 (--substrate)"),
            ("airbox", "空气盒 (--airbox)"),
            ("ports", "端口 (--ports)"),
            ("solve", "求解 (--solve)"),
            ("bridges", "空气桥 (--bridges)"),
            ("color", "彩色显示"),
        ]
        for idx, (key, text) in enumerate(checks):
            var = tk.BooleanVar(value=DEFAULT_BUILD.get(key, False))
            self._build_vars[key] = var
            ttk.Checkbutton(opts, text=text, variable=var,
                            command=self._on_build_option_changed).grid(
                row=idx // 3 + 1, column=idx % 3, sticky="w",
                padx=6, pady=2)

        solve_box = ttk.LabelFrame(outer, text="求解设置（留空 = 渲染端默认）",
                                   padding=6)
        solve_box.pack(fill="x", pady=(0, 8))
        st = self.state
        self.v_eigen_min = tk.StringVar(
            value="" if st.get("eigen_min_ghz") is None
            else f"{float(st['eigen_min_ghz']):g}")
        self.v_eigen_modes = tk.StringVar(
            value="" if st.get("eigen_modes") is None
            else str(int(st["eigen_modes"])))
        self.v_eigen_passes = tk.StringVar(
            value="" if st.get("eigen_passes") is None
            else str(int(st["eigen_passes"])))
        self.v_eigen_delta = tk.StringVar(
            value="" if st.get("eigen_delta") is None
            else f"{float(st['eigen_delta']):g}")
        self.v_port_term = tk.StringVar(
            value=_choice_or_default(st.get("port_termination"),
                                     ("lumped_rlc", "impedance"),
                                     "lumped_rlc"))
        self.v_port_ohm = tk.StringVar(
            value="" if st.get("port_ohm") is None
            else f"{float(st['port_ohm']):g}")
        for col, (label, var, width, values) in enumerate((
                ("最低频率 (GHz)", self.v_eigen_min, 8, None),
                ("模式数", self.v_eigen_modes, 6, None),
                ("passes", self.v_eigen_passes, 6, None),
                ("ΔF (%)", self.v_eigen_delta, 6, None))):
            ttk.Label(solve_box, text=label).grid(
                row=0, column=col * 2, sticky="w", padx=(2, 4))
            ttk.Entry(solve_box, textvariable=var, width=width).grid(
                row=0, column=col * 2 + 1, sticky="w", padx=(0, 10))
            var.trace_add("write", lambda *_a: self._on_build_option_changed())
        ttk.Label(solve_box, text="端口终端").grid(
            row=1, column=0, sticky="w", padx=(2, 4), pady=(4, 0))
        ttk.Combobox(solve_box, textvariable=self.v_port_term,
                     values=("lumped_rlc", "impedance"), state="readonly",
                     width=12).grid(row=1, column=1, sticky="w", pady=(4, 0))
        ttk.Label(solve_box, text="端口阻抗 (Ω)").grid(
            row=1, column=2, sticky="w", padx=(10, 4), pady=(4, 0))
        ttk.Entry(solve_box, textvariable=self.v_port_ohm, width=8).grid(
            row=1, column=3, sticky="w", pady=(4, 0))
        ttk.Label(solve_box,
                  text="默认：6.5 GHz / 模式数=比特数 / 99 passes / ΔF 1.0% / "
                       "阻抗取网表 z0；未勾选“求解”时这些旗标不进命令",
                  style="Hint.TLabel").grid(
            row=2, column=0, columnspan=6, sticky="w", pady=(6, 0))

        adv = ttk.LabelFrame(outer, text="高级（一般不用改）", padding=8)
        adv.pack(fill="x")
        self.v_aedt = tk.StringVar(value=DEFAULT_BUILD["aedt_version"])
        self.v_machine = tk.StringVar(value="")
        self.v_port = tk.StringVar(value=str(DEFAULT_BUILD["port"]))
        self.v_pdir = tk.StringVar(value=DEFAULT_BUILD["project_dir"])
        self.v_reuse = tk.BooleanVar(value=False)
        self.v_nonmodel = tk.BooleanVar(value=False)
        for col, (label, var, width) in enumerate((
                ("AEDT 版本", self.v_aedt, 10),
                ("远端 IP（本机留空）", self.v_machine, 16),
                ("gRPC 端口", self.v_port, 8),
                ("工程目录", self.v_pdir, 28))):
            ttk.Label(adv, text=label).grid(row=0, column=col * 2, sticky="w",
                                            padx=(2, 4), pady=2)
            ttk.Entry(adv, textvariable=var, width=width).grid(
                row=0, column=col * 2 + 1, sticky="w", padx=(0, 10))
            var.trace_add("write", lambda *_a: self._on_build_option_changed())
        ttk.Checkbutton(adv, text="复用已有工程 (--reuse-project)",
                        variable=self.v_reuse,
                        command=self._on_build_option_changed).grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Checkbutton(adv, text="负片 non-model（可能丢网格）",
                        variable=self.v_nonmodel,
                        command=self._on_build_option_changed).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(4, 0))

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="恢复正式建模默认",
                   command=self.reset_build_opts).pack(side="left", padx=2)
        ttk.Button(buttons, text="只校验 JSON (--check)",
                   command=self.check_json).pack(side="left", padx=2)
        ttk.Button(buttons, text="dry-run（不连 AEDT）",
                   command=self.dry_run).pack(side="left", padx=2)
        ttk.Button(buttons, text="开跑前体检",
                   command=self.preflight).pack(side="left", padx=2)
        ttk.Button(buttons, text="开始建模", style="Big.TButton",
                   command=self.start_build).pack(side="right", padx=2)

    def _build_opts(self, overrides=None) -> dict:
        opts = {key: var.get() for key, var in self._build_vars.items()}
        opts["json"] = self.v_json.get().strip()
        opts.update(self._solve_from_vars())
        opts["aedt_version"] = self.v_aedt.get().strip()
        opts["machine"] = self.v_machine.get().strip()
        try:
            opts["port"] = int(self.v_port.get())
        except Exception:                               # noqa: BLE001
            opts["port"] = DEFAULT_BUILD["port"]
        opts["project_dir"] = self.v_pdir.get().strip()
        opts["reuse_project"] = bool(self.v_reuse.get())
        opts["nonmodel"] = bool(self.v_nonmodel.get())
        if overrides:
            opts.update(overrides)
        return opts

    def _solve_from_vars(self) -> dict:
        data = {
            "eigen_min_ghz": self.v_eigen_min.get(),
            "eigen_modes": self.v_eigen_modes.get(),
            "eigen_passes": self.v_eigen_passes.get(),
            "eigen_delta": self.v_eigen_delta.get(),
            "port_termination": self.v_port_term.get(),
            "port_ohm": self.v_port_ohm.get(),
        }
        sol = normalize_solve_opts(data)
        for key, value in sol.items():
            self.state[key] = value
        return sol

    def _set_solve_vars_from_state(self) -> None:
        st = self.state
        self.v_eigen_min.set(
            "" if st.get("eigen_min_ghz") is None
            else f"{float(st['eigen_min_ghz']):g}")
        self.v_eigen_modes.set(
            "" if st.get("eigen_modes") is None else str(int(st["eigen_modes"])))
        self.v_eigen_passes.set(
            "" if st.get("eigen_passes") is None
            else str(int(st["eigen_passes"])))
        self.v_eigen_delta.set(
            "" if st.get("eigen_delta") is None
            else f"{float(st['eigen_delta']):g}")
        self.v_port_term.set(_choice_or_default(
            st.get("port_termination"), ("lumped_rlc", "impedance"),
            "lumped_rlc"))
        self.v_port_ohm.set(
            "" if st.get("port_ohm") is None else f"{float(st['port_ohm']):g}")

    def _apply_build_opts(self, opts: dict) -> None:
        for key, var in self._build_vars.items():
            if key in opts:
                var.set(bool(opts[key]))
        self.v_aedt.set(str(opts.get("aedt_version",
                                     DEFAULT_BUILD["aedt_version"])))
        self.v_machine.set(str(opts.get("machine", "")))
        self.v_port.set(str(opts.get("port", DEFAULT_BUILD["port"])))
        self.v_pdir.set(str(opts.get("project_dir",
                                     DEFAULT_BUILD["project_dir"])))
        self.v_reuse.set(bool(opts.get("reuse_project", False)))
        self.v_nonmodel.set(bool(opts.get("nonmodel", False)))
        self.v_preset.set(self._detect_preset(opts))

    @staticmethod
    def _detect_preset(opts: dict) -> str:
        for name, preset in BUILD_PRESETS.items():
            if all(opts.get(key) == value for key, value in preset.items()):
                return name
        return "自定义"

    def _on_preset_selected(self):
        name = self.v_preset.get()
        if name == "自定义":
            return
        self._applying_preset = True
        self._apply_build_opts(apply_build_preset(name, self._build_opts()))
        self._applying_preset = False
        self._refresh_cmd_preview()
        self.status(f"已套用预设：{name}")

    def _on_build_option_changed(self, *_args):
        if not self._applying_preset:
            self.v_preset.set("自定义")
        self._refresh_cmd_preview()

    def _json_path(self) -> Path | None:
        name = self.v_json.get().strip()
        if not name:
            return None
        path = Path(name)
        return path if path.is_file() else HERE / name

    def _refresh_json_list(self):
        files = _json_files()
        names = [p.name for p in files]
        self.cmb_json.configure(values=names)
        last = self._last_export
        if last is not None and last.parent == HERE and last.name in names:
            current = last.name
        elif last is not None and Path(last).is_file():
            current = str(last)
        elif self.v_json.get() in names:
            current = self.v_json.get()
        elif self.v_json.get() and Path(self.v_json.get()).is_file():
            current = self.v_json.get()
        elif names:
            current = names[0]
        else:
            current = ""
        self.v_json.set(current)
        self._on_json_selected()

    def _on_json_selected(self):
        name = self.v_json.get()
        if name and "bridges" in self._build_vars:
            is_last = (self._last_export is not None
                       and (name == str(self._last_export)
                            or (self._last_export.parent == HERE
                                and name == self._last_export.name)))
            if is_last and self._last_export_bridges is not None:
                bridges = bool(self._last_export_bridges)
            else:
                p = HERE / name if (HERE / name).is_file() else Path(name)
                found = _netlist_has_bridges(p)
                bridges = found if found is not None else ("_bridges" in name)
            self._build_vars["bridges"].set(bridges)
        self._refresh_summary_card()
        self._update_consistency_badge()
        self._refresh_cmd_preview()

    def _selected_summary(self) -> dict | None:
        path = self._json_path()
        if path is None or not path.is_file():
            return None
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return None
        cached = self._summary_cache.get("selected")
        if cached and cached[0] == path and cached[1] == mtime:
            return cached[2]
        summary = summarize_netlist(path)
        self._summary_cache["selected"] = (path, mtime, summary)
        return summary

    def _selected_netlist_data(self):
        path = self._json_path()
        if path is None or not path.is_file():
            return None
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return None
        cached = self._summary_cache.get("data")
        if cached and cached[0] == path and cached[1] == mtime:
            return cached[2]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:                               # noqa: BLE001
            data = None
        self._summary_cache["data"] = (path, mtime, data)
        return data

    def _refresh_summary_card(self):
        if getattr(self, "summary_text", None) is None:
            return
        summary = self._selected_summary()
        if summary is None:
            text = "先在上方选一个网表。"
        else:
            text = format_summary(summary, bool(self.v_summary_units.get()))
            lines = format_hints(
                summary, self._build_opts(),
                netlist_contract_problems(self._selected_netlist_data()))
            if lines:
                text += "\n" + "\n".join(lines)
        self.summary_text.configure(state="normal")
        self.summary_text.delete("1.0", "end")
        self.summary_text.insert("1.0", text)
        self.summary_text.configure(state="disabled")

    def _update_consistency_badge(self):
        label = getattr(self, "consistency_label", None)
        if label is None or not LOCAL:
            return
        summary = self._selected_summary()
        if summary is None:
            label.configure(text="")
            return
        diffs = consistency_diffs(self.state, summary)
        name = summary.get("name") or "网表"
        if diffs:
            label.configure(
                text=f"⚠ 与网表 {name} 有 {len(diffs)} 处不同（改过未导出）",
                style="Bad.TLabel")
        else:
            label.configure(text=f"✓ 与网表 {name} 一致", style="Ok.TLabel")

    def _browse_json(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="选择几何 JSON", initialdir=str(HERE),
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")])
        if path:
            p = Path(path)
            self.v_json.set(p.name if p.parent == HERE else str(p))
            self._on_json_selected()

    def reset_build_opts(self):
        try:
            BUILD_STATE_FILE.unlink()
        except FileNotFoundError:
            pass
        except Exception:                               # noqa: BLE001
            pass
        self._build_snapshot = None
        self._applying_preset = True
        self._apply_build_opts(apply_build_preset("正式建模"))
        self._applying_preset = False
        self._on_json_selected()
        self.status("已恢复正式建模的默认选项，并清空本地建模选项快照。")

    def _choose_build_json(self, current: Path | None) -> Path | None:
        """打开文件对话框选 JSON；选 out/ 里的文件时保持下拉框短名字。"""
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="选择要建模的几何 JSON",
            initialdir=str(current.parent if current is not None else HERE),
            initialfile=current.name if current is not None else "",
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")])
        if not chosen:
            self.status("已取消建模。")
            return None
        path = Path(chosen)
        self.v_json.set(path.name if path.parent == HERE else str(path))
        self._on_json_selected()
        return path

    def _run_build(self, overrides, title):
        path = self._json_path()
        if self.state.get("ask_build_json", True):
            path = self._choose_build_json(path)
            if path is None:
                return
        if path is None or not path.is_file():
            messagebox.showwarning(
                "找不到 JSON",
                "请先在 ① 页导出 JSON，或在 ② 页点“选择文件…”选一个 JSON。")
            return
        opts = self._build_opts(overrides)
        opts["json"] = str(path)
        live = not overrides.get("check_only") and not overrides.get("dry_run")
        if live:
            self._last_build_json = path
            self._expected_counts = self._expected_counts_for(path, opts)
            save_build_state(BUILD_STATE_FILE, opts)
            save_state(self.state)
            self._build_snapshot = _normalize_build_snapshot(opts)
        self.run(build_cmd(opts), title)

    def start_build(self):
        self._run_build({}, "AEDT 建模")

    def check_json(self):
        self._run_build(dict(check_only=True), "只校验 JSON")

    def dry_run(self):
        self._run_build(dict(dry_run=True), "dry-run（不连 AEDT）")

    # ---------------------------------------------------------- ③ 检查
    def _build_check_tab(self):
        outer = ttk.Frame(self.tab_check, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer,
                  text=("“检查 API”只验证本机 pyaedt 装得对不对，不启动 AEDT；\n"
                        "“清点模型”只在刚建完模型的同一台机器上跑，列出对象 / 材料 / 边界。"),
                  style="Hint.TLabel", justify="left").pack(anchor="w", pady=(0, 12))
        ttk.Button(outer, text="检查 pyaedt API（不需要 AEDT）",
                   command=self.check_api).pack(anchor="w", pady=4)
        ttk.Button(outer, text="清点当前 AEDT 模型（需要 AEDT）",
                   command=self.check_model).pack(anchor="w", pady=4)

    def check_api(self):
        self.run(check_api_cmd(), "检查 pyaedt API")

    def check_model(self):
        self.run(check_model_cmd(), "清点 AEDT 模型")

    # ---------------------------------------------------------- ④ 扫参
    def _on_tab_changed(self, _event=None):
        self._refresh_cmd_preview()
        self._update_sweep_summary()
        try:
            if LOCAL and self.nb.index(self.nb.select()) == 3:
                self._rebuild_sweep_tables(preserve=True)
        except Exception:                               # noqa: BLE001
            pass

    def _build_sweep_tab(self):
        outer = ttk.Frame(self.tab_sweep, padding=10)
        outer.pack(fill="both", expand=True)
        if not LOCAL:
            ttk.Label(
                outer,
                text=("扫参页需要完整仓库（spec.py + Qiskit Metal），"
                      "内网机只拷 out/ 时不可用。"),
                style="Hint.TLabel").pack(anchor="w")
            return

        ttk.Label(
            outer,
            text=("两阶段：① 扫公共耦合长度（先保证 Qc）→ ② 逐单元扫腔长"
                  "（频率 7.0–7.4 GHz）→ ③ 最终复核。\n"
                  "仿真结果直接填在下方表格里；只生成 JSON + 内网批处理，"
                  "不自动求解；扫参包写到 out/sweep/。"),
            style="Hint.TLabel", justify="left").pack(anchor="w", pady=(0, 8))
        self.sweep_summary = ttk.Label(outer, text="", style="Hint.TLabel")
        self.sweep_summary.pack(anchor="w", pady=(0, 8))

        self.sweep_nb = ttk.Notebook(outer)
        self.sweep_nb.pack(fill="both", expand=True)
        self.sweep_stage1_tab = ttk.Frame(self.sweep_nb)
        self.sweep_stage2_tab = ttk.Frame(self.sweep_nb)
        self.sweep_final_tab = ttk.Frame(self.sweep_nb)
        self.sweep_nb.add(self.sweep_stage1_tab, text="① 耦合长度（Qc）")
        self.sweep_nb.add(self.sweep_stage2_tab, text="② 腔长（频率）")
        self.sweep_nb.add(self.sweep_final_tab, text="③ 最终复核")
        self._build_sweep_stage1_sub()
        self._build_sweep_stage2_sub()
        self._build_sweep_final_sub()
        self._rebuild_sweep_tables(preserve=False)
        self._update_sweep_summary()

    def _build_sweep_stage1_sub(self):
        f = ttk.Frame(self.sweep_stage1_tab, padding=8)
        f.pack(fill="both", expand=True)
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="桥状态").pack(side="left")
        self.v_sweep_bridge = tk.StringVar(value="无桥")
        ttk.Combobox(row, textvariable=self.v_sweep_bridge,
                     values=("无桥", "带桥"), state="readonly",
                     width=6).pack(side="left", padx=(4, 16))
        ttk.Label(row, text="耦合长度").pack(side="left")
        self.v_s1_start = tk.StringVar(value="150")
        self.v_s1_stop = tk.StringVar(value="300")
        self.v_s1_step = tk.StringVar(value="10")
        for label, var in (("起", self.v_s1_start), ("止", self.v_s1_stop),
                           ("步", self.v_s1_step)):
            ttk.Label(row, text=label).pack(side="left", padx=(4, 2))
            ttk.Entry(row, textvariable=var, width=7).pack(side="left")
        ttk.Label(row, text="µm").pack(side="left", padx=(2, 16))
        ttk.Label(row, text="Qc 门槛").pack(side="left")
        self.v_s1_qc = tk.StringVar(value="1600")
        ttk.Entry(row, textvariable=self.v_s1_qc, width=8).pack(
            side="left", padx=(4, 16))
        ttk.Button(row, text="生成第一阶段扫参包", style="Big.TButton",
                   command=self.sweep_stage1).pack(side="right")
        ttk.Button(row, text="刷新表格",
                   command=lambda: self._rebuild_sweep_tables(preserve=True)
                   ).pack(side="right", padx=(0, 6))

        ttk.Label(f,
                  text="列 = 耦合长度扫描值；每格填该单元在该耦合长度下的 Qc，"
                       "最后一列选每颗用的耦合长度（空=保持当前值）。",
                  style="Hint.TLabel").pack(anchor="w", pady=(6, 4))
        self.s1_table = ScrollTable(f)
        self.s1_table.pack(fill="both", expand=True)
        self.s1_rows = self.s1_table.inner
        bottom = ttk.Frame(f)
        bottom.pack(fill="x", pady=(6, 0))
        ttk.Button(bottom, text="从 results_stage1.csv 导入",
                   command=self._import_stage1_csv).pack(side="left")
        ttk.Button(bottom, text="按 Qc 门槛自动选",
                   command=self._auto_stage1).pack(side="left", padx=(8, 0))

    def _build_sweep_stage2_sub(self):
        f = ttk.Frame(self.sweep_stage2_tab, padding=8)
        f.pack(fill="both", expand=True)
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="基准 ±").pack(side="left")
        self.v_s2_span = tk.StringVar(value="50")
        self.v_s2_step = tk.StringVar(value="10")
        ttk.Entry(row, textvariable=self.v_s2_span, width=7).pack(
            side="left", padx=(4, 2))
        ttk.Label(row, text="µm，步长").pack(side="left")
        ttk.Entry(row, textvariable=self.v_s2_step, width=7).pack(
            side="left", padx=(4, 2))
        ttk.Label(row, text="µm").pack(side="left", padx=(2, 4))
        ttk.Button(row, text="按斜率定 span",
                   command=self._auto_span_stage2).pack(
            side="left", padx=(4, 16))
        ttk.Label(row, text="只扫单元").pack(side="left")
        self.v_s2_units = tk.StringVar(value="")
        ttk.Entry(row, textvariable=self.v_s2_units, width=12).pack(
            side="left", padx=(4, 2))
        ttk.Label(row, text="空=全部，如 0,1,2",
                  style="Hint.TLabel").pack(side="left", padx=(2, 16))
        ttk.Button(row, text="生成第二阶段扫参包", style="Big.TButton",
                   command=self.sweep_stage2).pack(side="right")
        ttk.Button(row, text="刷新表格",
                   command=lambda: self._rebuild_sweep_tables(preserve=True)
                   ).pack(side="right", padx=(0, 6))

        row2 = ttk.Frame(f)
        row2.pack(fill="x", pady=(6, 0))
        _spec = _load_spec_module()
        _slope = (float(getattr(_spec, "FREQ_LENGTH_SLOPE_GHZ_MM", 1.64))
                  if _spec is not None else 1.64)
        self.v_s2_slope = tk.StringVar(value=f"{_slope:g}")
        ttk.Label(row2, text="局部斜率 k (GHz/mm)").pack(side="left")
        ttk.Entry(row2, textvariable=self.v_s2_slope, width=8).pack(
            side="left", padx=(4, 12))
        ttk.Button(row2, text="按斜率算腔长",
                   command=self._apply_slope_stage2).pack(side="left")
        ttk.Label(row2, text="用 0 偏移附近的仿真 f 直接估每颗腔长",
                  style="Hint.TLabel").pack(side="left", padx=(8, 0))

        ttk.Label(f,
                  text="列 = 腔长偏移；每格填该单元在该偏移下的频率，"
                       "最后一列选每颗用的腔长（空=保持当前值）。",
                  style="Hint.TLabel").pack(anchor="w", pady=(6, 4))
        self.s2_table = ScrollTable(f)
        self.s2_table.pack(fill="both", expand=True)
        self.s2_rows = self.s2_table.inner
        bottom = ttk.Frame(f)
        bottom.pack(fill="x", pady=(6, 0))
        ttk.Button(bottom, text="从 results_stage2.csv 导入",
                   command=self._import_stage2_csv).pack(side="left")
        ttk.Button(bottom, text="按频率自动选",
                   command=self._auto_stage2).pack(side="left", padx=(8, 0))

    def _build_sweep_final_sub(self):
        f = ttk.Frame(self.sweep_final_tab, padding=8)
        f.pack(fill="both", expand=True)
        ttk.Label(
            f,
            text=("读取上表每颗的「选用腔长」和第一阶段「选用耦合」，"
                  "生成 1 份最终模型。\n"
                  "建议带桥复核：所有腔频率 7.0–7.4 GHz，所有 Qc ≥ 1500。"),
            style="Hint.TLabel", justify="left").pack(anchor="w", pady=(0, 8))
        self.v_final_bridges = tk.BooleanVar(value=True)
        ttk.Checkbutton(f, text="最终复核带桥",
                        variable=self.v_final_bridges).pack(anchor="w")
        ttk.Button(f, text="生成最终复核模型", style="Big.TButton",
                   command=self.sweep_final).pack(anchor="w", pady=8)
        ttk.Button(f, text="从 results_stage2.csv 导入",
                   command=self._import_stage2_csv).pack(anchor="w")

        ttk.Label(f, text="选用值回填（回填前写 out/panel_undo.json）",
                  style="Hint.TLabel").pack(anchor="w", pady=(12, 4))
        ttk.Button(f, text="选用值回填到 ①",
                   command=self.backfill_sweep).pack(anchor="w")
        self.btn_undo = ttk.Button(f, text=undo_label(self._undo),
                                   command=self.undo_backfill)
        self.btn_undo.pack(anchor="w", pady=(6, 0))
        self._update_undo_button()

    def _update_sweep_summary(self):
        if not LOCAL or getattr(self, "sweep_summary", None) is None:
            return
        st = self.state
        lens = st["res_lengths_mm"]
        cpl = st["coupling_um"]
        self.sweep_summary.configure(
            text=f"当前 ① 参数：{st['units']} 比特；"
                 f"腔长 {min(lens):.6f}–{max(lens):.6f} mm；"
                 f"耦合 {min(cpl):g}–{max(cpl):g} µm。"
                 f"扫参包写到 out/sweep/。")

    def _sweep_table_values(self):
        out = {"qc": {}, "s1_chosen": {}, "s2_f": {}, "s2_chosen": {}}
        for key, var in getattr(self, "s1_matrix_vars", {}).items():
            out["qc"][key] = var.get().strip()
        for i, var in enumerate(getattr(self, "s1_chosen_vars", [])):
            out["s1_chosen"][i] = var.get().strip()
        for key, var in getattr(self, "s2_matrix_vars", {}).items():
            out["s2_f"][key] = var.get().strip()
        for i, var in enumerate(getattr(self, "s2_chosen_vars", [])):
            out["s2_chosen"][i] = var.get().strip()
        return out

    def _s1_columns(self):
        try:
            return _numeric_steps(float(self.v_s1_start.get()),
                                  float(self.v_s1_stop.get()),
                                  float(self.v_s1_step.get()))
        except Exception:                               # noqa: BLE001
            return list(getattr(self, "_s1_cols", []))

    def _s2_columns(self):
        try:
            span = float(self.v_s2_span.get())
            step = float(self.v_s2_step.get())
            return _numeric_steps(-span, span, step)
        except Exception:                               # noqa: BLE001
            return list(getattr(self, "_s2_cols", []))

    def _rebuild_sweep_tables(self, preserve=True):
        if not LOCAL or not hasattr(self, "s1_rows"):
            return
        old = self._sweep_table_values() if preserve else {}
        old_cpl = list(getattr(self, "_s1_current_vals", []))
        old_len = list(getattr(self, "_s2_current_vals", []))
        n = self.state["units"]
        lens = self.state["res_lengths_mm"]
        cpl = self.state["coupling_um"]
        s1_cols = self._s1_columns()
        s2_cols = self._s2_columns()
        for frame in (self.s1_rows, self.s2_rows):
            for child in frame.winfo_children():
                child.destroy()
        self.s1_matrix_vars = {}
        self.s1_chosen_vars = []
        self.s2_matrix_vars = {}
        self.s2_chosen_vars = []

        ttk.Label(self.s1_rows, text="单元").grid(
            row=0, column=0, sticky="w", padx=6, pady=(0, 4))
        for j, cl in enumerate(s1_cols):
            ttk.Label(self.s1_rows, text=f"{cl:g}").grid(
                row=0, column=1 + j, sticky="w", padx=3, pady=(0, 4))
        ttk.Label(self.s1_rows, text="选用耦合 (µm)").grid(
            row=0, column=1 + len(s1_cols), sticky="w", padx=6, pady=(0, 4))

        ttk.Label(self.s2_rows, text="单元").grid(
            row=0, column=0, sticky="w", padx=6, pady=(0, 4))
        ttk.Label(self.s2_rows, text="目标 f (GHz)").grid(
            row=0, column=1, sticky="w", padx=6, pady=(0, 4))
        ttk.Label(self.s2_rows, text="基准腔长 (mm)").grid(
            row=0, column=2, sticky="w", padx=6, pady=(0, 4))
        for j, off in enumerate(s2_cols):
            ttk.Label(self.s2_rows,
                      text=("0" if abs(off) < 1e-9 else f"{off:+g}")).grid(
                row=0, column=3 + j, sticky="w", padx=3, pady=(0, 4))
        ttk.Label(self.s2_rows, text="选用腔长 (mm)").grid(
            row=0, column=3 + len(s2_cols), sticky="w", padx=6, pady=(0, 4))

        for i in range(n):
            ttk.Label(self.s1_rows, text=f"u{i}").grid(
                row=i + 1, column=0, sticky="w", padx=6)
            for j, cl in enumerate(s1_cols):
                var = tk.StringVar(value=old.get("qc", {}).get((i, cl), ""))
                ttk.Entry(self.s1_rows, textvariable=var, width=6).grid(
                    row=i + 1, column=1 + j, sticky="w", padx=2, pady=1)
                self.s1_matrix_vars[(i, cl)] = var
            old_s1 = old.get("s1_chosen", {}).get(i, "")
            old_s1_default = (f"{old_cpl[i]:g}" if i < len(old_cpl) else "")
            s1_text = (old_s1 if old_s1 and old_s1 != old_s1_default
                       else f"{cpl[i]:g}")
            s1_var = tk.StringVar(value=s1_text)
            ttk.Entry(self.s1_rows, textvariable=s1_var, width=10).grid(
                row=i + 1, column=1 + len(s1_cols), sticky="w", padx=6,
                pady=1)
            self.s1_chosen_vars.append(s1_var)

            ttk.Label(self.s2_rows, text=f"u{i}").grid(
                row=i + 1, column=0, sticky="w", padx=6)
            targets = self.state.get("target_freqs") or []
            tgt = (f"{targets[i]:.4f}" if i < len(targets)
                   and targets[i] is not None else "—")
            ttk.Label(self.s2_rows, text=tgt).grid(
                row=i + 1, column=1, sticky="w", padx=6)
            ttk.Label(self.s2_rows, text=f"{lens[i]:.6f}").grid(
                row=i + 1, column=2, sticky="w", padx=6)
            for j, off in enumerate(s2_cols):
                var = tk.StringVar(
                    value=old.get("s2_f", {}).get((i, off), ""))
                ttk.Entry(self.s2_rows, textvariable=var, width=7).grid(
                    row=i + 1, column=3 + j, sticky="w", padx=2, pady=1)
                self.s2_matrix_vars[(i, off)] = var
            old_s2 = old.get("s2_chosen", {}).get(i, "")
            old_s2_default = (f"{old_len[i]:.6f}" if i < len(old_len) else "")
            s2_text = (old_s2 if old_s2 and old_s2 != old_s2_default
                       else f"{lens[i]:.6f}")
            s2_var = tk.StringVar(value=s2_text)
            ttk.Entry(self.s2_rows, textvariable=s2_var, width=12).grid(
                row=i + 1, column=3 + len(s2_cols), sticky="w", padx=6,
                pady=1)
            self.s2_chosen_vars.append(s2_var)
        self._s1_cols = list(s1_cols)
        self._s2_cols = list(s2_cols)
        self._s1_current_vals = list(cpl)
        self._s2_current_vals = list(lens)

    def _auto_stage1(self):
        try:
            threshold = float(self.v_s1_qc.get() or 1600)
        except Exception:                               # noqa: BLE001
            messagebox.showwarning("参数有误", "Qc 门槛不是数字。")
            return
        if not self.s1_matrix_vars:
            messagebox.showwarning("没有 Qc", "请先在表里填每个单元的 Qc。")
            return
        filled = 0
        for i in range(self.state["units"]):
            chosen = None
            for cl in self._s1_cols:
                var = self.s1_matrix_vars.get((i, cl))
                qc = _float_or_none(var.get() if var else "")
                if qc is not None and qc >= threshold:
                    chosen = cl
                    break
            if chosen is not None:
                self.s1_chosen_vars[i].set(f"{chosen:g}")
                filled += 1
        self.status(f"按 Qc ≥ {threshold:g} 自动选了 {filled} 个单元。")

    def _auto_stage2(self):
        if not self.s2_matrix_vars:
            messagebox.showwarning("没有频率",
                                   "请先在表里填每个单元的仿真频率。")
            return
        targets = self.state.get("target_freqs") or []
        filled = 0
        for i in range(self.state["units"]):
            target = (targets[i] if i < len(targets)
                      and targets[i] is not None else 7.2)
            best, best_d = None, None
            for off in self._s2_cols:
                var = self.s2_matrix_vars.get((i, off))
                freq = _float_or_none(var.get() if var else "")
                if freq is None or not (7.0 <= freq <= 7.4):
                    continue
                dist = abs(freq - target)
                if best is None or dist < best_d:
                    best, best_d = off, dist
            if best is not None:
                self.s2_chosen_vars[i].set(
                    f"{self.state['res_lengths_mm'][i] + best / 1e3:.6f}")
                filled += 1
        self.status(f"按 7.0–7.4 GHz 自动选了 {filled} 个单元。")

    def _auto_span_stage2(self):
        try:
            k = float(self.v_s2_slope.get() or 1.64)
            if k <= 0:
                raise ValueError
        except Exception:                               # noqa: BLE001
            messagebox.showwarning("参数有误",
                                   "局部斜率 k 必须是正数（GHz/mm）。")
            return
        sims = self.state.get("sim_freqs") or []
        targets = self.state.get("target_freqs") or []
        dev = 0.0
        for i in range(self.state["units"]):
            freq = sims[i] if i < len(sims) else None
            target = targets[i] if i < len(targets) else None
            if freq is None or target is None:
                continue
            dev = max(dev, abs(float(freq) - float(target)))
        span = max(50.0, dev / k * 1000.0 + 20.0)
        self.v_s2_span.set(f"{span:.1f}")
        self._rebuild_sweep_tables(preserve=True)
        self.status(f"按最近仿真偏差把 span 设为 ±{span:.1f} µm。")

    def _apply_slope_stage2(self):
        try:
            k = float(self.v_s2_slope.get() or 1.64)
            if k <= 0:
                raise ValueError
        except Exception:                               # noqa: BLE001
            messagebox.showwarning("参数有误",
                                   "局部斜率 k 必须是正数（GHz/mm）。")
            return
        if not self.s2_matrix_vars:
            messagebox.showwarning("没有频率",
                                   "请先在表里填仿真频率。")
            return
        targets = self.state.get("target_freqs") or []
        filled = 0
        for i in range(self.state["units"]):
            base_mm = self.state["res_lengths_mm"][i]
            target = (targets[i] if i < len(targets)
                      and targets[i] is not None else 7.2)
            # 取离 0 偏移最近的、已填频率的那一列作为参考点
            ref_off = ref_f = None
            for off in sorted(self._s2_cols, key=abs):
                var = self.s2_matrix_vars.get((i, off))
                freq = _float_or_none(var.get() if var else "")
                if freq is not None:
                    ref_off, ref_f = off, freq
                    break
            if ref_f is None:
                continue
            l_ref = base_mm + ref_off / 1e3
            l_new = _length_by_slope(l_ref, ref_f, target, k)
            self.s2_chosen_vars[i].set(f"{l_new:.6f}")
            filled += 1
        self.status(f"按 k={k:g} GHz/mm 和每颗目标频率算了 {filled} 个腔长。")

    def _sweep_prepare(self):
        if not self._units_ready():
            return None
        if not self._collect_params():
            return None
        self._rebuild_sweep_tables(preserve=True)
        st = self.state
        lengths = ",".join(f"{v:.6f}mm" for v in st["res_lengths_mm"])
        couplings = ",".join(f"{v:g}um" for v in st["coupling_um"])
        pitch = f"{st['pitch_mm']:.6f}mm"
        return st, lengths, couplings, pitch

    def _sweep_chosen_couplings(self):
        vals = []
        for i in range(self.state["units"]):
            raw = (self.s1_chosen_vars[i].get().strip()
                   if i < len(self.s1_chosen_vars) else "")
            if not raw:
                vals.append(self.state["coupling_um"][i])
                continue
            try:
                vals.append(_um_from(raw))
            except Exception:                           # noqa: BLE001
                messagebox.showwarning("参数有误",
                                       f"u{i} 的选用耦合长度不是数字。")
                return None
        return vals

    def _sweep_chosen_lengths(self):
        vals = []
        for i in range(self.state["units"]):
            raw = (self.s2_chosen_vars[i].get().strip()
                   if i < len(self.s2_chosen_vars) else "")
            if not raw:
                vals.append(self.state["res_lengths_mm"][i])
                continue
            try:
                vals.append(_length_mm_from(raw))
            except Exception:                           # noqa: BLE001
                messagebox.showwarning("参数有误",
                                       f"u{i} 的选用腔长不是数字。")
                return None
        return vals

    @staticmethod
    def _sweep_base_cmd(st, lengths, couplings, pitch, stage):
        return [_python(), "-m", "Qaotu.src.cli.sweep", stage,
                "--units", str(st["units"]),
                "--lengths", lengths,
                "--couplings", couplings,
                "--pitch", pitch,
                "--n-stubs", str(st["pf_n_stubs"]),
                "--lbus", str(st["pf_l_bus"])]

    def _sweep_bridge_arg(self):
        return "yes" if self.v_sweep_bridge.get() == "带桥" else "no"

    def _sweep_stage1_cmd(self):
        st = self.state
        lengths = ",".join(f"{v:.6f}mm" for v in st["res_lengths_mm"])
        couplings = ",".join(f"{v:g}um" for v in st["coupling_um"])
        pitch = f"{st['pitch_mm']:.6f}mm"
        cmd = self._sweep_base_cmd(st, lengths, couplings, pitch, "stage1")
        cmd += ["--start", self.v_s1_start.get().strip() or "150",
                "--stop", self.v_s1_stop.get().strip() or "300",
                "--step", self.v_s1_step.get().strip() or "10",
                "--qc-min", self.v_s1_qc.get().strip() or "1600",
                "--bridge-state", self._sweep_bridge_arg()]
        return cmd

    def sweep_stage1(self):
        ready = self._sweep_prepare()
        if ready is None:
            return
        self.run(self._sweep_stage1_cmd(), "扫参第一阶段（耦合长度）")

    def sweep_stage2(self):
        ready = self._sweep_prepare()
        if ready is None:
            return
        chosen = self._sweep_chosen_couplings()
        if chosen is None:
            return
        st, lengths, couplings, pitch = ready
        cmd = self._sweep_base_cmd(st, lengths, couplings, pitch, "stage2")
        cmd += ["--chosen-couplings",
                ",".join(f"{v:g}um" for v in chosen),
                "--span", self.v_s2_span.get().strip() or "50",
                "--step", self.v_s2_step.get().strip() or "10",
                "--only-units", self.v_s2_units.get().strip(),
                "--bridge-state", self._sweep_bridge_arg()]
        self.run(cmd, "扫参第二阶段（腔长）")

    def sweep_final(self):
        ready = self._sweep_prepare()
        if ready is None:
            return
        lens = self._sweep_chosen_lengths()
        cpl = self._sweep_chosen_couplings()
        if lens is None or cpl is None:
            return
        st, lengths, couplings, pitch = ready
        cmd = self._sweep_base_cmd(st, lengths, couplings, pitch, "final")
        cmd += ["--chosen-lengths",
                ",".join(f"{v:.6f}mm" for v in lens),
                "--chosen-couplings",
                ",".join(f"{v:g}um" for v in cpl)]
        if self.v_final_bridges.get():
            cmd.append("--bridges")
        self.run(cmd, "扫参最终复核")

    def _update_undo_button(self):
        self._undo = load_undo(UNDO_FILE)
        btn = getattr(self, "btn_undo", None)
        if btn is not None:
            btn.configure(text=undo_label(self._undo),
                          state="normal" if self._undo else "disabled")

    def backfill_sweep(self):
        if not LOCAL:
            return
        ready = self._sweep_prepare()
        if ready is None:
            return
        couplings = self._sweep_chosen_couplings()
        lengths = self._sweep_chosen_lengths()
        if couplings is None or lengths is None:
            return
        new_state, info = merge_sweep_choices(self.state, couplings, lengths)
        if not messagebox.askyesno(
                "回填选用值",
                f"用扫参选用值覆盖 ① 页：\n"
                f"  完整来自扫参：{info['from_sweep']} 颗\n"
                f"  只回填一项：{info['partial']} 颗\n"
                f"  沿用当前值：{info['kept']} 颗\n\n"
                f"回填会清空仿真 f，并先把当前设计写到\n{UNDO_FILE}\n"
                "继续吗？"):
            return
        try:
            self._undo = save_undo(UNDO_FILE, self.state)
        except Exception as exc:                        # noqa: BLE001
            messagebox.showerror("写撤销快照失败", str(exc))
            return
        self.state = _normalize(new_state)
        self.state["_source"] = "扫参回填"
        save_state(self.state)
        self._rebuild_rows()
        if hasattr(self, "s1_rows"):
            self._rebuild_sweep_tables(preserve=True)
        self._set_solve_vars_from_state()
        self._refresh_cmd_preview()
        self._update_undo_button()
        self.nb.select(0)
        self.status(f"已回填扫参选用值；撤销快照 {UNDO_FILE}")

    def undo_backfill(self):
        undo = load_undo(UNDO_FILE)
        if not undo:
            messagebox.showwarning("没有快照", "还没有可撤销的回填。")
            return
        self.state = _normalize(dict(undo["state"]))
        self.state["_source"] = "撤销回填"
        save_state(self.state)
        self._rebuild_rows()
        if hasattr(self, "s1_rows"):
            self._rebuild_sweep_tables(preserve=True)
        self._set_solve_vars_from_state()
        self._refresh_cmd_preview()
        self.nb.select(0)
        self.status(f"已撤销到 {undo.get('saved_at')} 的设计状态。")

    def _import_stage1_csv(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="导入第一阶段结果",
            initialdir=str(HERE / "sweep"),
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
        except Exception as exc:                        # noqa: BLE001
            messagebox.showerror("导入失败", str(exc))
            return
        last_ch, hit = {}, 0
        for row in rows:
            u = str(row.get("unit", "")).strip()
            if not u.startswith("u"):
                continue
            try:
                i = int(u[1:])
            except ValueError:
                continue
            if not 0 <= i < self.state["units"]:
                continue
            cl = _float_or_none(row.get("coupling_um"))
            qc = str(row.get("qc", "") or "").strip()
            if cl is not None and qc and getattr(self, "_s1_cols", None):
                col = min(self._s1_cols, key=lambda x: abs(x - cl))
                if abs(col - cl) < 1e-6:
                    var = self.s1_matrix_vars.get((i, col))
                    if var is not None:
                        var.set(qc)
                        hit += 1
            ch = str(row.get("chosen_coupling_um", "") or "").strip()
            if ch:
                last_ch[i] = ch
        for i, val in last_ch.items():
            self.s1_chosen_vars[i].set(val)
        self.status(f"从 {Path(path).name} 导入 Qc {hit} 格、"
                    f"选用耦合 {len(last_ch)} 个。")

    def _import_stage2_csv(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="导入第二阶段结果",
            initialdir=str(HERE / "sweep"),
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
        except Exception as exc:                        # noqa: BLE001
            messagebox.showerror("导入失败", str(exc))
            return
        last_len, hit = {}, 0
        for row in rows:
            u = str(row.get("unit", "")).strip()
            if not u.startswith("u"):
                continue
            try:
                i = int(u[1:])
            except ValueError:
                continue
            if not 0 <= i < self.state["units"]:
                continue
            length_mm = _float_or_none(row.get("length_mm"))
            freq = str(row.get("f_ghz", "") or "").strip()
            if (length_mm is not None and freq
                    and getattr(self, "_s2_cols", None)):
                off = ((length_mm - self.state["res_lengths_mm"][i])
                       * 1e3)
                col = min(self._s2_cols, key=lambda x: abs(x - off))
                if abs(col - off) < 1e-3:
                    var = self.s2_matrix_vars.get((i, col))
                    if var is not None:
                        var.set(freq)
                        hit += 1
            ln = str(row.get("chosen_length_mm", "") or "").strip()
            if ln:
                last_len[i] = ln
        for i, val in last_len.items():
            self.s2_chosen_vars[i].set(val)
        self.status(f"从 {Path(path).name} 导入频率 {hit} 格、"
                    f"选用腔长 {len(last_len)} 个。")

    # ---------------------------------------------------------- 运行 / 日志
    def _start_next(self):
        if not self._pending:
            return
        cmd, title = self._pending.pop(0)
        self.run(cmd, title)

    def run(self, cmd, title):
        if self.proc is not None:
            self._pending = []
            messagebox.showwarning("正在运行", "上一个任务还没结束，请等它结束或点“停止”。")
            return
        self._last_title = title
        self._run_lines = []
        self.cmd_var.set(self._quote_cmd(cmd))
        self.log("")
        self.log("=" * 78, "cmd")
        self.log(f"{title}", "cmd")
        self.log(f"$ {self._quote_cmd(cmd)}", "cmd")
        self.log("=" * 78, "cmd")

        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            self.proc = subprocess.Popen(
                cmd, cwd=str(PROJECT_ROOT if LOCAL else HERE), env=_env(),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=flags)
        except Exception as exc:                        # noqa: BLE001
            self.proc = None
            self.log(f"[错误] 启动失败：{exc}", "bad")
            messagebox.showerror("启动失败", str(exc))
            return
        self._queue = queue.Queue()
        threading.Thread(target=self._reader,
                         args=(self.proc, self._queue), daemon=True).start()
        self.root.after(80, self._poll)

    @staticmethod
    def _reader(proc, q):
        try:
            for line in proc.stdout:
                q.put(line)
        finally:
            proc.wait()
            q.put(None)

    def _poll(self):
        finished = False
        try:
            while True:
                line = self._queue.get_nowait()
                if line is None:
                    finished = True
                    break
                text = line.rstrip("\r\n")
                self._run_lines.append(text)
                self.log(text, self._line_tag(line))
        except queue.Empty:
            pass
        except AttributeError:
            self.proc = None
            return

        if finished:
            rc = self.proc.returncode if self.proc else -1
            self.proc = None
            self.log(f"[结束] {self._last_title} 返回码 {rc}",
                     "ok" if rc == 0 else "bad")
            if rc == 0:
                self._after_success()
                if self._pending:
                    self.root.after(120, self._start_next)
            else:
                if self._last_title.startswith("导出"):
                    self._pending_select_json = None
                if self._pending:
                    self.log("[链] 上一步失败，后续步骤已取消。", "bad")
                    self._pending = []
            return
        if self.proc is not None:
            self.root.after(80, self._poll)

    @staticmethod
    def _line_tag(line: str) -> str | None:
        low = line.lower()
        if any(word in low for word in ("traceback", "error", "failed", "错误",
                                        "失败", "exception")):
            return "bad"
        return None

    def _after_success(self):
        title = self._last_title
        if LOCAL and self.state["units"] != getattr(self, "_shown_units", None):
            self._rebuild_rows()
        if title.startswith("导出"):
            self._refresh_json_list()
        if title.startswith("扫参"):
            self._update_sweep_summary()
        if title.startswith("导出") and self._pending_select_json is not None:
            self._select_pending_export()
        elif title.startswith("导出"):
            self._verify_export_block()
        elif title == "AEDT 建模":
            self._verify_build_block()
            save_build_state(
                BUILD_STATE_FILE, self._build_opts(),
                success={"at": time.strftime("%Y-%m-%d %H:%M:%S"),
                         "json": (str(self._last_build_json)
                                  if self._last_build_json else "")})
            self._pending.append((check_model_cmd(), "清点模型"))
        elif title.startswith("预飞：校验合同"):
            self._preflight_instances = parse_check_line(
                "\n".join(self._run_lines))
        elif title.startswith("预飞：dry-run"):
            self._preflight_pass()
        elif title.startswith("清点模型"):
            self._append_check_model_block()
        self._refresh_cmd_preview()

    def _refresh_cmd_preview(self):
        tab = None
        try:
            tab = self.nb.index(self.nb.select())
        except Exception:                               # noqa: BLE001
            pass
        if tab == 0 and LOCAL:
            if self._current_model() == "pf":
                self.cmd_var.set(self._quote_cmd(
                    pf_export_cmd(PF_EXPORT_FILE, PF_OVERRIDE_FILE)))
            else:
                out = export_name(self.state, False)
                self.cmd_var.set(self._quote_cmd(
                    export_cmd(self.state, False, out, PF_OVERRIDE_FILE)))
        elif tab == 1:
            path = self._json_path()
            opts = self._build_opts()
            opts["json"] = str(path) if path else "<先选 JSON>"
            self.cmd_var.set(self._quote_cmd(build_cmd(opts)))
        elif tab == 2:
            self.cmd_var.set(self._quote_cmd(check_model_cmd()))
        elif tab == 3 and LOCAL:
            try:
                self.cmd_var.set(self._quote_cmd(self._sweep_stage1_cmd()))
            except Exception:                           # noqa: BLE001
                self.cmd_var.set("（扫参页：点按钮生成）")
        if tab == 0 and LOCAL:
            self._update_consistency_badge()

    @staticmethod
    def _quote_cmd(cmd) -> str:
        out = []
        for part in cmd:
            s = str(part)
            out.append(f'"{s}"' if " " in s else s)
        return " ".join(out)

    def log(self, text: str, tag: str | None = None):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n", (tag,) if tag else ())
        # 控制日志长度，避免跑很久后越来越慢
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 4000:
            self.log_text.delete("1.0", f"{lines - 3000}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def status(self, text: str):
        bad = any(word in text for word in ("失败", "错误", "取消"))
        tag = "bad" if bad else "ok"
        self.log(text, tag)
        if LOCAL:
            for label in (getattr(self, "param_status", None),
                          getattr(self, "pf_status", None)):
                if label is None:
                    continue
                try:
                    label.configure(text=text)
                except Exception:                       # noqa: BLE001
                    pass

    def stop(self):
        self._pending = []
        if self.proc is None:
            self.status("当前没有在运行的任务。")
            return
        self.log("[停止] 正在终止子进程…", "bad")
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)],
                               capture_output=True)
            else:
                self.proc.terminate()
        except Exception as exc:                        # noqa: BLE001
            self.log(f"[停止] 失败：{exc}", "bad")

    def open_out(self):
        try:
            if os.name == "nt":
                os.startfile(str(HERE))                 # noqa: S606
            else:
                subprocess.Popen(["xdg-open", str(HERE)])
        except Exception as exc:                        # noqa: BLE001
            messagebox.showerror("打开失败", str(exc))

    def on_close(self):
        if self.proc is not None:
            if not messagebox.askyesno("仍在运行", "任务还没结束，确定退出并终止吗？"):
                return
            self.stop()
        if LOCAL:
            try:
                self._collect_params(tolerant=True)
                save_state(self.state)
            except Exception:                           # noqa: BLE001
                pass
        else:
            try:
                self._solve_from_vars()
                save_state(self.state)
            except Exception:                           # noqa: BLE001
                pass
        self.root.destroy()


# ================================================================== 文字菜单
def text_menu() -> int:
    print("=" * 70)
    print("Qaotu 建模助手（文字模式）")
    print(f"目录：{HERE}")
    print("=" * 70)

    def pick_json() -> Path | None:
        files = _json_files()
        if not files:
            print("out/ 里没有 *_netlist.json，请先把网表拷过来。")
            return None
        for i, path in enumerate(files, 1):
            print(f"  {i}) {path.name}  ({path.stat().st_size / 1024:.0f} KB)")
        raw = input(f"选 JSON [1-{len(files)}，直接回车=1]：").strip() or "1"
        try:
            return files[int(raw) - 1]
        except Exception:                               # noqa: BLE001
            print("编号无效。")
            return None

    def run_cmd(cmd, title):
        print()
        print("=" * 70)
        print(title)
        print("$ " + PanelApp._quote_cmd(cmd))
        print("=" * 70)
        try:
            input("回车执行，Ctrl+C 取消…")
        except KeyboardInterrupt:
            print("\n已取消。")
            return
        subprocess.run(cmd, cwd=str(HERE), env=_env())

    while True:
        print()
        print("1) 正式建模（全部选项，需要 AEDT）")
        print("2) 只校验 JSON（不需要 AEDT）")
        print("3) dry-run：打印建模计划（不需要 AEDT）")
        print("4) 清点当前 AEDT 模型（需要 AEDT）")
        print("5) 检查 pyaedt API（不需要 AEDT）")
        print("6) 列出 out/ 里的 JSON")
        print("0) 退出")
        try:
            choice = input("选择 [1-6, 0]：").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if choice == "0":
            return 0
        if choice == "6":
            for path in _json_files():
                print(f"  {path.name}  {path.stat().st_size / 1024:.0f} KB")
            continue
        if choice == "1":
            path = pick_json()
            if path:
                opts = dict(DEFAULT_BUILD, json=str(path),
                            bridges=("_bridges" in path.name))
                run_cmd(build_cmd(opts), f"正式建模：{path.name}")
        elif choice == "2":
            path = pick_json()
            if path:
                run_cmd(build_cmd(dict(DEFAULT_BUILD, json=str(path),
                                       check_only=True)), f"校验 JSON：{path.name}")
        elif choice == "3":
            path = pick_json()
            if path:
                run_cmd(build_cmd(dict(DEFAULT_BUILD, json=str(path),
                                       dry_run=True)), f"dry-run：{path.name}")
        elif choice == "4":
            run_cmd(check_model_cmd(), "清点 AEDT 模型")
        elif choice == "5":
            run_cmd(check_api_cmd(), "检查 pyaedt API")
        else:
            print("请输入 0–6。")


def summary_cli(argv) -> int:
    """``--summary [网表 ...]``：打印摘要；缺省列出 out/ 里所有 *_netlist.json。"""
    try:
        start = argv.index("--summary") + 1
    except ValueError:
        start = len(argv)
    explicit = [a for a in argv[start:] if not a.startswith("--")]
    paths = [Path(a) for a in explicit] if explicit else _json_files()
    if not paths:
        print("[summary] 没有网表；请给路径或把 *_netlist.json 放到 out/。")
        return 2
    failed = 0
    for path in paths:
        print("=" * 68)
        print(f"== {path} ==")
        summary = summarize_netlist(path)
        print(format_summary(summary, per_unit=True))
        if not summary.get("ok"):
            failed += 1
    print("=" * 68)
    return 1 if failed else 0


# ================================================================== 自检
def selftest() -> int:
    st = _normalize(dict(BUILTIN_STATE, units=3,
                         res_lengths_mm=[4.2, 4.1, 4.0],
                         coupling_um=[200, 210, 220], bridges=True,
                         anchor_on=True, anchor_unit=1,
                         anchor_gap="4000um"))
    assert st["target_freqs"] == [7.0, 7.2, 7.4], st["target_freqs"]
    fr8 = _even_freqs(8)
    assert len(fr8) == 8 and fr8[0] == 7.0 and fr8[-1] == 7.4
    out = export_name(st, True)
    assert out.name == "u3_netlist.json", out.name
    cmd = export_cmd(st, True, out)
    for flag in ("--units", "--pitch", "--lengths", "--coupling-lengths",
                 "--bridge-mode", "--bridges", "--out",
                 "--anchor-unit", "--anchor-gap"):
        assert flag in cmd, flag
    assert cmd[cmd.index("--units") + 1] == "3"
    assert cmd[cmd.index("--anchor-unit") + 1] == "1"
    assert cmd[cmd.index("--anchor-gap") + 1] == "4000um"
    assert cmd[cmd.index("--lengths") + 1] == "4.200000mm,4.100000mm,4.000000mm"
    assert "--no-anchor" in export_cmd(dict(st, anchor_on=False), False, out)

    # 页①模型：阵列 / PF 两区，PF 参数归一化、校验、持久化与命令拼装。
    assert set(SAMPLE_DESIGNS) == {"array", "pf"}, SAMPLE_DESIGNS
    pf_defaults = default_pf_params()
    assert pf_defaults["n_stubs"] in (2, 4), pf_defaults
    assert all(pf_defaults[k].endswith("um") for k in PF_LENGTH_KEYS)
    assert pf_param_errors(pf_defaults) == []
    assert len(pf_param_errors({"n_stubs": 3, "w_stub": "-1um",
                                "d": "abc"})) == 3
    pf_override = normalize_pf_params({"n_stubs": 2, "L_bus": "4mm",
                                       "w_stub": "25um"})
    assert pf_override["n_stubs"] == 2
    assert pf_override["L_bus"] == "4000um"
    assert pf_override["w_stub"] == "25um"
    st_pf = apply_pf_params_to_array(st, pf_override)
    assert st_pf["pf_n_stubs"] == 2 and st_pf["pf_l_bus"] == "4000um"
    pf_cmd = export_cmd(st_pf, False, out, PF_OVERRIDE_FILE)
    assert pf_cmd[pf_cmd.index("--pf-json") + 1] == str(PF_OVERRIDE_FILE)
    assert pf_cmd[pf_cmd.index("--n") + 1] == "2"
    assert pf_cmd[pf_cmd.index("--lbus") + 1] == "4000um"
    assert "--pf-json" not in export_cmd(st, False, out)
    only_cmd = pf_export_cmd(PF_EXPORT_FILE, PF_OVERRIDE_FILE)
    assert only_cmd[only_cmd.index("--design") + 1] == "pf_only"
    assert only_cmd[only_cmd.index("--pf-json") + 1] == str(PF_OVERRIDE_FILE)
    with tempfile.TemporaryDirectory() as td:
        override_path = Path(td) / "panel_pf_params.json"
        assert write_pf_override(pf_override, override_path) == str(override_path)
        assert json.loads(override_path.read_text(
            encoding="utf-8"))["n_stubs"] == 2
        assert write_pf_override(pf_override,
                                 Path(td) / "no_dir" / "x.json") is None
        old_state_file = globals()["STATE_FILE"]
        globals()["STATE_FILE"] = Path(td) / "panel_state.json"
        try:
            save_state(_normalize(dict(st, model="pf",
                                       pf_params=pf_override)))
            loaded = load_state()
        finally:
            globals()["STATE_FILE"] = old_state_file
        assert loaded["model"] == "pf", loaded.get("model")
        assert loaded["pf_params"]["n_stubs"] == 2, loaded["pf_params"]
        assert loaded["pf_params"]["L_bus"] == "4000um"
        assert loaded["pf_params"]["w_stub"] == "25um"

    bopts = dict(DEFAULT_BUILD, json=str(out))
    bcmd = build_cmd(bopts)
    for flag in ("--netlist", "--fresh", "--keep-etch",
                 "--substrate", "--airbox", "--ports", "--solve"):
        assert flag in bcmd, flag
    assert bcmd[bcmd.index("--port-termination") + 1] == "lumped_rlc"
    assert check_model_cmd()[-1].endswith("check_model.py")
    assert check_api_cmd()[-1] == "--check-api"

    if LOCAL:
        text = SPEC_PATH.read_text(encoding="utf-8")
        new = render_spec(text, st)
        ns = {}
        exec(compile(new, "rendered_spec", "exec"), ns)   # noqa: S102
        assert ns["UNITS"] == 3, ns["UNITS"]
        assert len(ns["RES_LENGTHS"]) == 3, ns["RES_LENGTHS"]
        assert len(ns["COUPLING_LENGTHS"]) == 3, ns["COUPLING_LENGTHS"]
        assert abs(_mm_from(ns["RES_LENGTHS"][0]) - 4.2) < 1e-9
        assert abs(_um_from(ns["COUPLING_LENGTHS"][2]) - 220) < 1e-9
        assert ns["BRIDGES"] is True
        assert ns["BRIDGE_MODE"] == "exact"
        assert ns["PF_N_STUBS"] == 4
        assert ns["PF_L_BUS"] == "30000um"
        assert ns["PF_FIRST_UNIT"] == 1
        assert ns["PF_FIRST_TURN_GAP"] == "4000um"
        assert ns["PITCH"] == f"{st['pitch_mm']:.6f}mm"
        assert len(ns["TARGET_FREQS"]) == 3
        assert ns["TARGET_FREQS"][:2] == [7.0, 7.2]
        assert ns["TARGET_FREQS"][-1] == 7.4
        assert ns["TARGET_QC"] == [None] * 3
        ns_off = {}
        exec(compile(render_spec(text, dict(st, anchor_on=False)),
                     "rendered_spec_off", "exec"), ns_off)  # noqa: S102
        assert ns_off["PF_FIRST_UNIT"] is None
        assert ns_off["PF_FIRST_TURN_GAP"] is None

    # 网表 bridges 块决定空气桥默认勾选，不再靠文件名猜。
    with tempfile.TemporaryDirectory() as td:
        probe = Path(td) / "probe_netlist.json"
        probe.write_text('{"bridges": {"seeds": [{"segment": "x"}]}}',
                         encoding="utf-8")
        assert _netlist_has_bridges(probe) is True
        probe.write_text('{"bridges": {"seeds": []}}', encoding="utf-8")
        assert _netlist_has_bridges(probe) is False
        assert _netlist_has_bridges(probe.with_name("missing.json")) is None

    # 批量填 / 粘贴。
    assert fill_series(3, 100, 300) == [100.0, 200.0, 300.0]
    assert fill_series(2, 200) == [200.0, 200.0]
    parsed = parse_column("200\n210\n# 注释\nu2: 230um", 3, _um_from)
    assert parsed["ok"] and [r["value"] for r in parsed["rows"]] == [
        200.0, 210.0, 230.0], parsed
    parsed_bad = parse_column("200\nabc\n0\nu5: 210", 3, _um_from)
    assert not parsed_bad["ok"] and len(parsed_bad["errors"]) == 3
    # 扫参回填与撤销快照。
    merged, info = merge_sweep_choices(st, [210, 230, None], [4.3, 4.4, None])
    assert merged["sim_freqs"] == [None] * 3
    assert info["from_sweep"] == 2 and info["kept"] == 1, info
    with tempfile.TemporaryDirectory() as td:
        undo_path = Path(td) / "panel_undo.json"
        save_undo(undo_path, st, now="2026-12-01 12:00")
        assert load_undo(undo_path)["units"] == 3
        assert "2026-12-01" in undo_label(load_undo(undo_path))
        undo_path.write_text("{broken", encoding="utf-8")
        assert load_undo(undo_path) is None
    # 建模选项归一化 / 预设 / 体检命令。
    snap = _normalize_build_snapshot(
        {"no_fillet": "yes", "fillet_after": False, "port": "bad",
         "arc": True, "fillet_um": "1.5"})
    assert snap["no_fillet"] is True and snap["port"] == DEFAULT_BUILD["port"]
    assert snap["nonmodel"] is False
    assert "arc" not in snap and "fillet_um" not in snap
    assert "--gap-nonmodel" not in build_cmd(dict(DEFAULT_BUILD, json="x.json"))
    assert "--gap-nonmodel" in build_cmd(
        dict(DEFAULT_BUILD, json="x.json", nonmodel=True))
    fast = apply_build_preset("快速冒烟")
    assert fast["solve"] is False and fast["bridges"] is False
    assert apply_build_preset("只建金属+地")["substrate"] is False
    pc = preflight_cmds(dict(DEFAULT_BUILD, json="x.json", bridges=True))
    assert "--check" in pc[0][0] and "--dry-run" in pc[1][0]
    assert "--solve" not in pc[1][0]
    sample_cmd = sample_export_cmd("sample", HERE / "sample_netlist.json")
    assert sample_cmd[sample_cmd.index("--design") + 1] == "sample"
    for dead in ("--arc", "--fillet-um", "--fillet-after-unite"):
        assert dead not in build_cmd(dict(DEFAULT_BUILD, json="x.json"))

    # 摘要 / 一致性 / 导出核对 / 建模核对。
    n_arms, pitch_um, fillet_um, fg_um = 4, 50.0, 25.0, 100.0
    tv_mm = (fg_um + (n_arms - 1) * pitch_um) / 1000.0
    corner_mm = 2.0 * n_arms * fillet_um / 1000.0 * (2.0 - math.pi / 2.0)
    insts = [{"name": "pf", "kind": "purcell_filter",
              "L_bus_um": 30000.0, "n_stubs": 4}]
    for i in range(3):
        arm_mm = ((st["res_lengths_mm"][i] - 0.5
                   - st["coupling_um"][i] / 1000.0 - tv_mm
                   + corner_mm) / n_arms)
        insts.append({"name": f"u{i}_res", "kind": "meander_hanger",
                      "arm_length_um": arm_mm * 1000.0,
                      "coupling_length_um": st["coupling_um"][i],
                      "n_arms": n_arms, "pitch_um": pitch_um,
                      "fillet_um": fillet_um, "first_turn_gap_um": fg_um})
    net = {"format": "qaotu-netlist", "version": 1,
           "meta": {"n_units": 3},
           "derived": {"pitch_um": st["pitch_mm"] * 1000.0},
           "instances": insts, "bridges": {"seeds": [{"n": 2}]},
           "ports": [{}, {}], "features": [{}, {}], "merged_etches": []}
    summary = summarize_netlist(net)
    assert summary["ok"] and summary["units"] == 3 and summary["bridges"] == 2
    assert len(netlist_hints(summary, {"bridges": False, "ports": True,
                                       "solve": False})) == 1
    problems = netlist_contract_problems(net)
    assert problems is not None and any("splice" in p for p in problems)
    assert consistency_diffs(st, summary) == [], consistency_diffs(st, summary)
    freq_table = {round(l, 3): f for l, f in
                  zip(st["res_lengths_mm"], st["target_freqs"])}
    ok_check = compare_export(
        st, net, 0.5,
        lambda mm: freq_table.get(round(float(mm), 3), 9.9))
    assert ok_check["ok"], ok_check["mismatches"]
    bad_net = json.loads(json.dumps(net))
    bad_net["instances"][2]["coupling_length_um"] += 50.0
    assert not compare_export(st, bad_net, 0.5,
                              lambda mm: 7.0)["ok"]
    dry_line = ("[render] 离线：4 张构造片，unite 2 步，"
                "倒角目标 {'ground_C_chip': 6}，端口 2，桥 2 座"
                "（1 颗种子）。未连 AEDT")
    assert parse_dry_run_summary(dry_line)["fillet_targets"] == 6
    build_log = "\n".join([
        "[check] netlist ok: 4 instances",
        "[render] 构造 4 张（合并负片 0，复制 0 张，弧面 0 张），用时 0.1s",
        "[perf] unite  0.1s  steps=2 calls=1 failed=0",
        "[perf] fillet 0.1s  targets=6 calls=1 done=6 failed=0",
        "[perf] ports  0.1s  made=2",
        "[perf] bridges 0.1s  built=2 expected=2",
    ])
    build_actual = parse_build_log(build_log)
    assert compare_build(parse_dry_run_summary(dry_line),
                         build_actual)["ok"]
    assert not compare_build(parse_dry_run_summary(dry_line),
                             dict(build_actual, sheets=3))["ok"]
    assert parse_check_model_summary("对象总数: 7\n")["objects"] == 7
    with tempfile.TemporaryDirectory() as td:
        net_path = Path(td) / "u3_netlist.json"
        net_path.write_text(json.dumps(net), encoding="utf-8")
        assert report_path_for(net_path).name == "u3_netlist_report.txt"
        append_report(net_path, "核对块")

    print(f"[selftest] LOCAL={LOCAL}  HERE={HERE}")
    print(f"[selftest] JSON 文件 {len(_json_files())} 个")
    print("SELFTEST OK")
    return 0


# ================================================================== 入口
def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if "--selftest" in argv:
        return selftest()
    if "--summary" in argv:
        return summary_cli(argv)
    force_menu = "--menu" in argv
    if not force_menu:
        if not HAVE_TK:
            print("[panel] 没有 tkinter，改用文字菜单。")
            return text_menu()
        root = None
        try:
            root = tk.Tk()
            PanelApp(root)
            root.mainloop()
            return 0
        except Exception as exc:                        # noqa: BLE001
            if root is not None:
                try:
                    root.destroy()
                except Exception:                       # noqa: BLE001
                    pass
            if "--gui" in argv:
                raise
            print(f"[panel] 图形界面不可用（{exc}），改用文字菜单。")
    return text_menu()


if __name__ == "__main__":
    raise SystemExit(main())
