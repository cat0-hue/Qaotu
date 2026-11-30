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

四个页签
--------
① 参数与导出 —— 填每颗的仿真 f，按 k 算 ΔL 和新腔长；采用新腔长后导出 JSON
                （可选弹出保存对话框，覆盖或新建文件）。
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
import json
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
)

DEFAULT_BUILD = dict(
    fresh=True,
    arc=True,
    fillet_after=True,
    fillet_um=1.5,
    keep_etch=True,
    substrate=True,
    airbox=True,
    ports=True,
    port_termination="lumped_rlc",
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
                            "res_lengths_mm", "coupling_um", "bridges",
                            "bridge_mode", "anchor_on", "anchor_unit",
                            "anchor_gap", "ask_export_path",
                            "ask_build_json", "sim_freqs",
                            "slope_ghz_mm"):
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


def export_cmd(st: dict, bridges: bool, out_path: Path) -> list[str]:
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
    if st.get("anchor_on") and st.get("anchor_gap"):
        cmd += ["--anchor-unit", str(int(st.get("anchor_unit", 0))),
                "--anchor-gap", str(st["anchor_gap"])]
    else:
        cmd.append("--no-anchor")
    if bridges:
        cmd.append("--bridges")
    return cmd


def build_cmd(opts: dict) -> list[str]:
    opts = dict(DEFAULT_BUILD, **opts)
    cmd = [_python(), str(HERE / "build_hfss.py"), "--netlist", str(opts["json"])]
    if opts.get("fresh"):
        cmd.append("--fresh")
    if not opts.get("fillet_after", True):
        cmd.append("--no-fillet")
    if opts.get("keep_etch"):
        cmd.append("--keep-etch")
    if opts.get("bridges"):
        cmd.append("--bridges")
    if opts.get("substrate"):
        cmd.append("--substrate")
    if opts.get("airbox"):
        cmd.append("--airbox")
    if opts.get("ports"):
        cmd += ["--ports", "--port-termination", opts.get("port_termination", "lumped_rlc")]
    if opts.get("solve"):
        cmd.append("--solve")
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

        self._setup_style()
        self._build_ui()
        self._refresh_json_list()
        self._refresh_cmd_preview()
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
        self.root.geometry("1000x820")
        self.root.minsize(880, 660)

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

        top = ttk.LabelFrame(outer, text="阵列", padding=8)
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

        table = ttk.LabelFrame(outer, text="每单元参数（可直接改）", padding=8)
        table.pack(fill="both", expand=True, pady=8)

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

        self.param_status = ttk.Label(outer, text="", style="Hint.TLabel")
        self.param_status.pack(anchor="w")
        self._update_param_status()

        buttons = ttk.Frame(outer)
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
            res_lengths_mm=lengths, coupling_um=coupling))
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
        if not self._adopt_new_lengths():
            return
        save_state(self.state)
        out = self._export_target(bridges)
        if out is None:
            return
        self._last_export = out
        self._last_export_bridges = bridges
        self.v_json.set(str(out))
        cmd = export_cmd(self.state, bridges, out)
        self.run(cmd, f"导出 {'带桥' if bridges else '无桥'} JSON")

    def do_export_and_build(self):
        """改完参数一步到位：导出 JSON → 直接进 AEDT 建模。"""
        if self.proc is not None:
            messagebox.showwarning("正在运行",
                                   "当前还有任务没结束，等它完成再点“导出并建模”。")
            return
        if not self._adopt_new_lengths():
            return
        save_state(self.state)
        bridges = self._export_bridges()
        out = self._export_target(bridges)
        if out is None:
            return
        self._last_export = out
        self._last_export_bridges = bridges
        self.v_json.set(str(out))
        opts = self._build_opts()
        opts["json"] = str(out)
        opts["bridges"] = bridges
        self._build_vars["bridges"].set(bridges)
        self._pending = [
            (export_cmd(self.state, bridges, out),
             f"导出 {'带桥' if bridges else '无桥'} JSON"),
            (build_cmd(opts), "AEDT 建模"),
        ]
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

        opts = ttk.LabelFrame(outer, text="建模选项", padding=8)
        opts.pack(fill="x", pady=(0, 8))
        checks = [
            ("fresh", "新建设计 (--fresh)"),
            ("arc", "弧段 (--arc)"),
            ("fillet_after", "统一后倒角 (--fillet-after-unite)"),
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
                            command=self._refresh_cmd_preview).grid(
                row=idx // 3, column=idx % 3, sticky="w", padx=6, pady=2)

        fillet_row = ttk.Frame(opts)
        fillet_row.grid(row=(len(checks) + 2) // 3, column=0, columnspan=3,
                        sticky="w", pady=(6, 0))
        ttk.Label(fillet_row, text="倒角半径 (µm)").pack(side="left", padx=6)
        self.v_fillet = tk.StringVar(value="1.5")
        ttk.Entry(fillet_row, textvariable=self.v_fillet, width=8).pack(side="left")
        self.v_fillet.trace_add("write", lambda *_a: self._refresh_cmd_preview())

        adv = ttk.LabelFrame(outer, text="高级（一般不用改）", padding=8)
        adv.pack(fill="x")
        self.v_aedt = tk.StringVar(value=DEFAULT_BUILD["aedt_version"])
        self.v_machine = tk.StringVar(value="")
        self.v_port = tk.StringVar(value=str(DEFAULT_BUILD["port"]))
        self.v_pdir = tk.StringVar(value=DEFAULT_BUILD["project_dir"])
        self.v_reuse = tk.BooleanVar(value=False)
        for col, (label, var, width) in enumerate((
                ("AEDT 版本", self.v_aedt, 10),
                ("远端 IP（本机留空）", self.v_machine, 16),
                ("gRPC 端口", self.v_port, 8),
                ("工程目录", self.v_pdir, 28))):
            ttk.Label(adv, text=label).grid(row=0, column=col * 2, sticky="w",
                                            padx=(2, 4), pady=2)
            ttk.Entry(adv, textvariable=var, width=width).grid(
                row=0, column=col * 2 + 1, sticky="w", padx=(0, 10))
            var.trace_add("write", lambda *_a: self._refresh_cmd_preview())
        ttk.Checkbutton(adv, text="复用已有工程 (--reuse-project)",
                        variable=self.v_reuse,
                        command=self._refresh_cmd_preview).grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="恢复正式建模默认",
                   command=self.reset_build_opts).pack(side="left", padx=2)
        ttk.Button(buttons, text="只校验 JSON (--check)",
                   command=self.check_json).pack(side="left", padx=2)
        ttk.Button(buttons, text="dry-run（不连 AEDT）",
                   command=self.dry_run).pack(side="left", padx=2)
        ttk.Button(buttons, text="开始建模", style="Big.TButton",
                   command=self.start_build).pack(side="right", padx=2)

    def _build_opts(self, overrides=None) -> dict:
        opts = {key: var.get() for key, var in self._build_vars.items()}
        opts["json"] = self.v_json.get().strip()
        try:
            opts["fillet_um"] = float(self.v_fillet.get())
        except Exception:                               # noqa: BLE001
            opts["fillet_um"] = DEFAULT_BUILD["fillet_um"]
        opts["aedt_version"] = self.v_aedt.get().strip()
        opts["machine"] = self.v_machine.get().strip()
        try:
            opts["port"] = int(self.v_port.get())
        except Exception:                               # noqa: BLE001
            opts["port"] = DEFAULT_BUILD["port"]
        opts["project_dir"] = self.v_pdir.get().strip()
        opts["reuse_project"] = bool(self.v_reuse.get())
        if overrides:
            opts.update(overrides)
        return opts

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
        self._refresh_cmd_preview()

    def _browse_json(self):
        path = filedialog.askopenfilename(
            parent=self.root, title="选择几何 JSON", initialdir=str(HERE),
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")])
        if path:
            p = Path(path)
            self.v_json.set(p.name if p.parent == HERE else str(p))
            self._on_json_selected()

    def reset_build_opts(self):
        for key, value in DEFAULT_BUILD.items():
            if key in self._build_vars:
                self._build_vars[key].set(value)
        self.v_fillet.set(f"{DEFAULT_BUILD['fillet_um']:g}")
        self._on_json_selected()
        self.status("已恢复正式建模的默认选项。")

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
                self.log(line.rstrip("\r\n"), self._line_tag(line))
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
            elif self._pending:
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
        if LOCAL and self.state["units"] != getattr(self, "_shown_units", None):
            self._rebuild_rows()
        if self._last_title.startswith("导出"):
            self._refresh_json_list()
        if self._last_title.startswith("扫参"):
            self._update_sweep_summary()
        self._refresh_cmd_preview()

    def _refresh_cmd_preview(self):
        tab = None
        try:
            tab = self.nb.index(self.nb.select())
        except Exception:                               # noqa: BLE001
            pass
        if tab == 0 and LOCAL:
            out = export_name(self.state, False)
            self.cmd_var.set(self._quote_cmd(export_cmd(self.state, False, out)))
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
        self.log(text, "bad" if bad else "ok")
        if LOCAL:
            try:
                self.param_status.configure(text=text)
            except Exception:                           # noqa: BLE001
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

    print(f"[selftest] LOCAL={LOCAL}  HERE={HERE}")
    print(f"[selftest] JSON 文件 {len(_json_files())} 个")
    print("SELFTEST OK")
    return 0


# ================================================================== 入口
def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if "--selftest" in argv:
        return selftest()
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
