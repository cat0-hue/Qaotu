# -*- coding: utf-8 -*-
"""build_hfss.py —— 只靠 pyaedt + 一份网表建 HFSS 模型（不需要 QM）。

网表由 ``exporters/netlist.py`` 在设计机（有 Qiskit Metal）生成；
本脚本在**只连内网、装不了 QM** 的机器上按网表构造式建模。
旧 ``--json`` 绝对坐标路径已停用。

依赖
----
* Python 3.x（纯标准库即可读网表、做自检）
* pyaedt（``pip install ansys-aedt-core``，或用离线 zip）——**只在真建时才 import**
* 网表 JSON（``u10_netlist.json``）

JSON 里有什么（单位 µm）
------------------------
``chips``   每片芯片：z、地平面范围、基底盒
``objects`` 每张 sheet：外环 + 内孔，subtract / layer
``ports``   端口 sheet 四角 + 积分线 + 阻抗

用法
----
    python build_hfss_from_json.py --check            # 只校验 JSON（不需要 AEDT）
    python build_hfss_from_json.py --dry-run          # 打印建模计划
    python build_hfss_from_json.py --fresh --ports    # 真建（只有金属 + 地平面）
    python build_hfss_from_json.py --fresh --ports --substrate --airbox   # 连衬底/空气盒一起建
    python build_hfss_from_json.py --fresh --ports --solve --port-termination lumped_rlc
        # Eigenmode：端口 sheet 保留，赋 50 Ω 集总 RLC 终端（求 loaded Q）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import time
import sys
from pathlib import Path

# Windows 控制台/重定向默认 GBK，日志里的 µm 会触发 UnicodeEncodeError。
# 统一成 UTF-8，控制台即使显示乱码也不会中断建模。
try:
    # line_buffering：重定向/堡垒机控制台下也能实时看到进度，不会“像卡住”。
    sys.stdout.reconfigure(encoding="utf-8", errors="replace",
                           line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8", errors="replace",
                           line_buffering=True)
except Exception:                                       # noqa: BLE001
    pass

HERE = Path(__file__).resolve().parent






def _env(name: str):
    """QAOTU_<name> 优先，回退旧名 QSIM8_<name>（兼容一版）。"""
    return os.environ.get(f"QAOTU_{name}") or os.environ.get(f"QSIM8_{name}")


def _env_flag(name: str, default: bool = False) -> bool:
    v = _env(name)
    if v is None or not v.strip():
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


# 无界面模式：环境变量 QAOTU_NON_GRAPHICAL=1（旧名 QSIM8_NON_GRAPHICAL 兼容），
# 或命令行 --non-graphical（--graphical 反之）
NON_GRAPHICAL_ENV = "NON_GRAPHICAL"

CONFIG = {
    "aedt_version": "2024.2",
    "project": "flip_unit_qm",
    "design": "flip_unit",
    "solution_type": "DrivenModal",
    "non_graphical": _env_flag(NON_GRAPHICAL_ENV, False),
    "new_desktop": False,
    "model_units": "um",
    "project_dir": r"D:\hch\aedt_work",
    "machine": None,
    "port": 50051,
    "unite": True,
    "arc": False,
    "spline": False,
    "audit_edges": False,
    "arc_test": False,
    "etch_poly": False,
    "keep_unite_metal": False,
    "unite_all": False,
    "fillet": False,
    "fillet_after_unite": False,
    "fillet_um": 1.5,
    "fillet_batch": 6,
    "fillet_fast_table": False,
    "unite_batch": True,
    "verify_booleans": False,
    "fillet_probe": False,
    "color": True,
    "nonmodel": False,
    "cbit_etch_primitives": True,
    "cbit_pad_primitives": True,
}

AIR_PAD_UM = 1500.0


def chip_thickness_um(data: dict, chip: str, default: float = 500.0) -> float:
    """优先用导出 JSON 的 chips.*.substrate.dz_um，缺省 500 µm。"""
    try:
        v = abs(float(data["chips"][chip]["substrate"]["dz_um"]))
        if v > 0:
            return v
    except (KeyError, TypeError, ValueError):
        pass
    return float(default)


def release_kwargs(close_desktop: bool) -> dict:
    """按 Find 建议收尾：不要调用会关掉整个桌面的裸 release_desktop()。"""
    if close_desktop:
        return dict(close_projects=True, close_desktop=True)
    return dict(close_projects=False, close_desktop=False)


def _own_desktop_cfg(cfg: dict) -> dict:
    """无界面运行：起一个**独立**的 AEDT 进程（new_desktop=True），不接管已开的带界面
    桌面；收尾只关这个自己起的进程（own_desktop=True → 存盘后 close_desktop）。"""
    if cfg.get("non_graphical"):
        cfg["new_desktop"] = True
        cfg["own_desktop"] = True
    return cfg


def finish_session(hfss, cfg: dict) -> None:
    """--netlist 收尾：自己起的无界面桌面先存盘再关；否则按 --close-desktop 只断开。"""
    if hfss is None:
        return
    own = bool(cfg.get("own_desktop"))
    if own:
        try:
            hfss.save_project()
            print("[session] 工程已保存", flush=True)
        except Exception as exc:                        # noqa: BLE001
            print(f"[session] save_project 失败 {type(exc).__name__}: {exc}", flush=True)
    release_session(hfss, close_desktop=own or bool(cfg.get("close_desktop")))


def release_session(hfss, close_desktop: bool = False) -> None:
    if hfss is None:
        return
    try:
        hfss.release_desktop(**release_kwargs(close_desktop))
    except Exception as exc:                            # noqa: BLE001
        print(f"[session] release_desktop 失败 {type(exc).__name__}: {exc}")


def exit_code_for(failures) -> int:
    """关键步骤失败时非 0 退出。"""
    return 2 if failures else 0


# ---------------------------------------------------------------- JSON
NETLIST_FORMATS = frozenset({"qaotu-netlist", "qsim8-netlist"})
#: 旧网表没有 declarations 时的兼容 kind 集合；只在 ``legacy_*`` 里使用。
LEGACY_SEGMENT_INSTANCE_KINDS = frozenset({"purcell_filter", "meander_hanger"})

#: 渲染合同 R01–R13 的机器可读清单（与 ``exporters/contract_rules.py`` 同 ID）。
#: 本文件要能单文件拷到建模机，所以不 import Qaotu；测试对照两份清单。
RENDER_RULES = (
    {"id": "R01", "check": "format_or_splice", "message": "not a qaotu netlist"},
    {"id": "R02", "check": "instances_present", "message": "missing instances"},
    {"id": "R03", "check": "splice_present", "message": "missing splice declaration"},
    {"id": "R04", "check": "ports_present", "message": "missing ports"},
    {"id": "R05", "check": "bus_host_role", "message": "missing bus_host instance"},
    {"id": "R06", "check": "no_fillet_targets", "message": "absolute fillet_targets ..."},
    {"id": "R07", "check": "units_length", "message": "units.length must be um"},
    {"id": "R08", "check": "segment_sheets", "message": "<name>: ... 实例缺 sheets"},
    {"id": "R09", "check": "port_formulas", "message": "port needs a formula, not only a baked quad"},
    {"id": "R10", "check": "features_shape", "message": "features[..] ..."},
    {"id": "R11", "check": "bridges_shape", "message": "bridges must be an object"},
    {"id": "R12", "check": "replica_groups", "message": "replica_groups ..."},
    {"id": "R13", "check": "chips_or_derived", "message": "missing chips / derived"},
)


def is_netlist(data: dict) -> bool:
    """干净网表（步骤 1 新路径），与现行绝对坐标 JSON 区分。"""
    if not isinstance(data, dict):
        return False
    if data.get("format") in NETLIST_FORMATS:
        return True
    return "splice" in data and "instances" in data






def legacy_unit_count(data: dict) -> int:
    """旧绝对坐标 JSON 从 ``trace_u{i}_res`` 推断比特数；网表路径不调用。"""
    idx = []
    for obj in data.get("objects", []):
        m = re.fullmatch(r"trace_u(\d+)_res", str(obj.get("name", "")))
        if m:
            idx.append(int(m.group(1)))
    if idx:
        return max(idx) + 1
    try:
        return int(data.get("meta", {}).get("sweep", {}).get("units", 0)) or 1
    except Exception:                                   # noqa: BLE001
        return 1


def _unit_count(data: dict) -> int:
    """兼容入口；名字解析集中在 ``legacy_unit_count``。"""
    return legacy_unit_count(data)




# ---------------------------------------------------------------- AEDT
# 材料/边界分工：Sheet 金属在几何完成后统一施加 Perfect E；
# 三维金属实体（例如空气桥桥墩）使用 pec 材料；介质实体使用真实介质材料。

PORT_FORMULA_KEYS = ("x_end_um", "y_um", "width_um", "gap_um", "orientation")


def _ports_contract(data: dict) -> list[str]:
    """端口声明：名字/挂接非空且唯一；formula 为数值键、orientation ∈ {-1, 1}。

    旧的表达式字符串（如 ``"w"``、``"-(L_bus/2 + L_ext)"``）一律拒绝，
    渲染端只解析数值，不代公式。
    """
    ports = data.get("ports")
    if not ports:
        return ["missing ports"]
    bad: list[str] = []
    seen: set[str] = set()
    for p in ports:
        if not isinstance(p, dict):
            bad.append("port is not an object")
            continue
        name = str(p.get("name") or "").strip()
        if not name:
            bad.append("port missing name")
        elif name in seen:
            bad.append(f"port name duplicated: {name}")
        seen.add(name)
        if not str(p.get("attach") or "").strip():
            bad.append(f"{name or '?'}: port missing attach")
        f = p.get("formula")
        if not isinstance(f, dict):
            bad.append(f"{name or '?'}: port missing formula")
            continue
        for key in PORT_FORMULA_KEYS:
            if key not in f:
                bad.append(f"{name or '?'}: formula missing {key}")
        for key in ("x_end_um", "y_um", "width_um", "gap_um"):
            v = f.get(key)
            if (isinstance(v, bool) or not isinstance(v, (int, float))
                    or not math.isfinite(float(v))):
                bad.append(f"{name or '?'}: formula.{key} must be numeric")
        if f.get("orientation") not in (-1, 1):
            bad.append(f"{name or '?'}: formula.orientation must be -1 or 1")
    return bad


def _declarations_map(data: dict) -> dict:
    """v2 网的实例声明表；旧网表返回空 dict，走 ``legacy_*`` 兼容分支。"""
    block = data.get("declarations")
    if not isinstance(block, dict):
        return {}
    inst = block.get("instances")
    return inst if isinstance(inst, dict) else {}


def legacy_role_for_kind(kind: str) -> str | None:
    """旧网表没有 declarations 时的角色回退。"""
    if kind == "purcell_filter":
        return "bus_host"
    return "unit_member" if kind else None


def legacy_contributor(inst: dict) -> str | None:
    """旧网表没有 contributor 时按 kind/sheets 推断几何形态。"""
    if (inst.get("sheets") is not None
            or inst.get("kind") in LEGACY_SEGMENT_INSTANCE_KINDS):
        return "segments"
    if inst.get("local_contours"):
        return "polygon"
    return None


def legacy_segment_kind(inst: dict) -> bool:
    """构造段实例没有 ``sheets`` 视为合同错误（旧网表兼容）。"""
    return inst.get("kind") in LEGACY_SEGMENT_INSTANCE_KINDS


def legacy_arm_unit(inst: dict) -> int | None:
    """旧网表从 ``u{i}_res`` 解析单元号；v2 读声明。"""
    m = re.search(r"u(\d+)_res$", str(inst.get("name") or ""))
    return int(m.group(1)) if m else None


def _declared_role(data: dict, inst: dict) -> str | None:
    """实例角色：优先 v2 声明，缺省回退旧 ``kind``。"""
    name = str(inst.get("name") or "")
    decl = _declarations_map(data).get(name)
    if isinstance(decl, dict) and decl.get("role"):
        return str(decl["role"])
    return legacy_role_for_kind(str(inst.get("kind") or ""))


def _declared_contributor(data: dict, inst: dict) -> str | None:
    """几何形态：v2 声明 ``contributor``；旧网表按兼容集合回退。"""
    name = str(inst.get("name") or "")
    decl = _declarations_map(data).get(name)
    if isinstance(decl, dict) and decl.get("contributor"):
        return str(decl["contributor"])
    return legacy_contributor(inst)


def _declared_unit(data: dict, inst: dict) -> int | None:
    """单元号：v2 声明 ``unit``；旧网表从名字解析。"""
    name = str(inst.get("name") or "")
    decl = _declarations_map(data).get(name)
    if isinstance(decl, dict) and decl.get("unit") is not None:
        return int(decl["unit"])
    return legacy_arm_unit(inst)


def _c_r01_format_or_splice(data: dict) -> list[str]:
    if data.get("format") not in NETLIST_FORMATS and "splice" not in data:
        return ["not a qaotu netlist"]
    return []


def _c_r02_instances(data: dict) -> list[str]:
    return [] if data.get("instances") else ["missing instances"]


def _c_r03_splice(data: dict) -> list[str]:
    return [] if "splice" in data else ["missing splice declaration"]


def _c_r04_ports(data: dict) -> list[str]:
    return [] if data.get("ports") else ["missing ports"]


def _c_r05_bus_host(data: dict) -> list[str]:
    for inst in data.get("instances") or []:
        if _declared_role(data, inst) == "bus_host":
            return []
    # 旧网表没有 declarations；保留历史失败信息，测试按它定位。
    if not _declarations_map(data):
        return ["missing purcell_filter instance"]
    return ["missing bus_host instance"]


def _c_r06_fillet_targets(data: dict) -> list[str]:
    bad = []
    if "fillet_targets" in data:
        bad.append("absolute fillet_targets must not be the contract")
    for name, info in (data.get("chips") or {}).items():
        if isinstance(info, dict) and "fillet_targets" in info:
            bad.append(f"{name}: absolute fillet_targets")
    return bad


def _c_r07_units(data: dict) -> list[str]:
    units = data.get("units") or {}
    return [] if units.get("length") in ("um", "µm") else ["units.length must be um"]


def _c_r08_sheets(data: dict) -> list[str]:
    bad: list[str] = []
    for inst in data.get("instances") or []:
        bad.extend(_segment_sheets_contract(
            inst, _declared_contributor(data, inst)))
    return bad


def _c_r09_port_formulas(data: dict) -> list[str]:
    return [e for e in _ports_contract(data) if e != "missing ports"]


def _c_r10_features(data: dict) -> list[str]:
    return _features_contract(data)


def _c_r11_bridges(data: dict) -> list[str]:
    if "bridges" not in data:
        return ["missing bridges"]
    bridges = data.get("bridges")
    if bridges is not None and not isinstance(bridges, dict):
        return ["bridges must be an object with seeds/runs"]
    return []


def _c_r12_replica(data: dict) -> list[str]:
    return _replica_contract(data)


def _c_r13_chips(data: dict) -> list[str]:
    return [] if (data.get("chips") or data.get("derived")) else ["missing chips / derived"]


#: R01–R13 的实现；键必须与 ``RENDER_RULES`` 的 id 一致。
RENDER_CHECKS = {
    "R01": _c_r01_format_or_splice,
    "R02": _c_r02_instances,
    "R03": _c_r03_splice,
    "R04": _c_r04_ports,
    "R05": _c_r05_bus_host,
    "R06": _c_r06_fillet_targets,
    "R07": _c_r07_units,
    "R08": _c_r08_sheets,
    "R09": _c_r09_port_formulas,
    "R10": _c_r10_features,
    "R11": _c_r11_bridges,
    "R12": _c_r12_replica,
    "R13": _c_r13_chips,
}


#: Flip 金属图元面允许的类型（静态数值，不接受变量表达式）。
FLIP_PRIMITIVE_TYPES = ("circle", "arc", "polyline", "rectangle")


def _flip_num(v):
    """数值或数值字符串 → float；否则 None（Flip 图元不接受变量表达式）。"""
    if isinstance(v, bool):
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _flip_point(v) -> bool:
    return (isinstance(v, (list, tuple)) and len(v) == 2
            and _flip_num(v[0]) is not None and _flip_num(v[1]) is not None)


def _flip_primitive_errors(prim, where: str) -> list:
    if not isinstance(prim, dict):
        return [f"{where}: 图元不是对象"]
    typ = prim.get("type")
    if typ not in FLIP_PRIMITIVE_TYPES:
        return [f"{where}: 未知图元类型 {typ!r}（支持 {FLIP_PRIMITIVE_TYPES}）"]
    bad = []
    if typ == "circle":
        if not _flip_point(prim.get("center")):
            bad.append(f"{where}: circle 缺 center")
        r = _flip_num(prim.get("r"))
        if r is None or r <= 0:
            bad.append(f"{where}: circle.r 须为正")
    elif typ == "arc":
        if not _flip_point(prim.get("center")):
            bad.append(f"{where}: arc 缺 center")
        inner = _flip_num(prim.get("inner"))
        outer = _flip_num(prim.get("outer"))
        if inner is None or outer is None:
            bad.append(f"{where}: arc 缺 inner/outer")
        elif not inner < outer:
            bad.append(f"{where}: arc 须 inner < outer")
        for key in ("start_deg", "sweep_deg"):
            if _flip_num(prim.get(key)) is None:
                bad.append(f"{where}: arc 缺数值 {key}")
    elif typ == "polyline":
        pts = prim.get("points")
        if not isinstance(pts, list) or len(pts) < 3:
            bad.append(f"{where}: polyline 至少 3 点")
        else:
            for i, p in enumerate(pts):
                if not _flip_point(p):
                    bad.append(f"{where}: polyline.points[{i}] 须是两个数值")
    else:
        if not _flip_point(prim.get("origin")):
            bad.append(f"{where}: rectangle 缺 origin")
        size = prim.get("size")
        if (not isinstance(size, (list, tuple)) or len(size) != 2
                or any((_flip_num(v) is None or float(v) <= 0) for v in size)):
            bad.append(f"{where}: rectangle.size 须是两个正数")
    if "z" in prim and _flip_num(prim.get("z")) is None:
        bad.append(f"{where}: z 须是数值")
    return bad


def check_flip_primitives(netlist: dict) -> list:
    """离线校验实例级 ``metal_primitives``；默认网表没有该键，直接通过。"""
    errs = []
    for inst in netlist.get("instances") or []:
        faces = inst.get("metal_primitives")
        if faces is None:
            continue
        name = str(inst.get("name") or "?")
        if not isinstance(faces, list) or not faces:
            errs.append(f"{name}: metal_primitives 须是非空列表")
            continue
        metal_rows = {str(r.get("row")) for r in inst.get("local_contours") or []
                      if not r.get("subtract")}
        seen = set()
        for k, face in enumerate(faces):
            where = f"{name}.metal_primitives[{k}]"
            if not isinstance(face, dict):
                errs.append(f"{where}: 面不是对象")
                continue
            row = str(face.get("row") or "")
            if not row:
                errs.append(f"{where}: 缺 row")
            elif row in seen:
                errs.append(f"{where}: 行 {row!r} 重复")
            else:
                seen.add(row)
            if row and row in metal_rows:
                errs.append(f"{name}.{row}: 同时有 metal_primitives 与"
                            " 金属 local_contours")
            radius = _flip_num(face.get("fillet_radius_um"))
            if radius is None or radius < 0:
                errs.append(f"{name}.{row}: fillet_radius_um 须为非负数")
            pts = face.get("fillet_points")
            if pts is not None:
                if not isinstance(pts, list):
                    errs.append(f"{name}.{row}: fillet_points 须是列表")
                else:
                    for i, p in enumerate(pts):
                        if not _flip_point(p):
                            errs.append(f"{name}.{row}: fillet_points[{i}]"
                                        " 须是两个数值")
            prims = face.get("primitives")
            if not isinstance(prims, list) or not prims:
                errs.append(f"{name}.{row}: primitives 须是非空列表")
                continue
            for j, prim in enumerate(prims):
                errs.extend(_flip_primitive_errors(
                    prim, f"{name}.{row}.primitives[{j}]"))
    return errs


def check_netlist(data: dict) -> list[str]:
    """网表离线合同：按机器清单 R01–R13 跑，不依赖绝对 fillet_targets。"""
    errs = []
    if not isinstance(data, dict):
        return ["not a qaotu netlist"]
    for rule in RENDER_RULES:
        errs.extend(RENDER_CHECKS[rule["id"]](data))
    # Flip 金属图元面是 opt-in 的实例级块：只在出现时校验，不占 R 规则号。
    errs.extend(check_flip_primitives(data))
    return errs


def _current_arm_runs(netlist: dict) -> dict:
    """当前设计各单元的运行段：(unit, run_k) -> (x_lo, x_hi, y_c, w, gap)。

    v2 从声明读 ``unit``；旧网表回退名字解析。不 import Qaotu。
    """
    runs = {}
    for inst in netlist.get("instances") or []:
        if not isinstance(inst, dict):
            continue
        unit = _declared_unit(netlist, inst)
        if unit is None:
            continue
        ox = float(inst.get("pos_x_um") or 0.0)
        oy = float(inst.get("pos_y_um") or 0.0)
        for seg in inst.get("segments") or []:
            if not isinstance(seg, dict) or seg.get("role") != "arm":
                continue
            sid = str(seg.get("id") or "")
            if not sid.startswith("res_run") or "x0_local_um" not in seg:
                continue
            try:
                k = int(sid[len("res_run"):])
            except ValueError:
                continue
            a = ox + float(seg["x0_local_um"])
            b = ox + float(seg["x1_local_um"])
            yc = oy + float(seg.get("y_local_um") or 0.0)
            runs.setdefault(unit, {})[k] = (
                min(a, b), max(a, b), yc,
                float(seg.get("width_um") or 0.0),
                float(seg.get("gap_um") or 0.0))
    return runs


def _current_bridge_hosts(netlist: dict) -> tuple[dict, dict]:
    """当前总线 / 支节水平段的几何：(x_lo, x_hi, y_c, w, gap)。"""
    insts = {str(i.get("name")): i for i in netlist.get("instances") or []
             if isinstance(i, dict)}
    buses, stubs = {}, {}
    for seg in netlist.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        inst = insts.get(str(seg.get("instance") or "")) or {}
        py = float(inst.get("pos_y_um") or 0.0)
        sid = str(seg.get("id") or "")
        if not sid:
            continue
        if seg.get("role") == "bus" and "x0_um" in seg and "x1_um" in seg:
            buses[sid] = (min(float(seg["x0_um"]), float(seg["x1_um"])),
                          max(float(seg["x0_um"]), float(seg["x1_um"])),
                          py + float(seg.get("y_um") or 0.0),
                          float(seg.get("width_um") or 0.0),
                          float(seg.get("gap_um") or 0.0))
        elif seg.get("role") == "stub":
            try:
                d, R = float(seg["d_um"]), float(seg["R_um"])
                length = float(seg["length_um"])
                xj, side = float(seg["xj_um"]), int(seg["side"])
                sy = float(seg.get("sy") or 0.0)
            except (KeyError, TypeError, ValueError):
                continue
            s_ctr = length - (d - min(R, d)) - 0.5 * math.pi * min(R, d)
            x0 = xj + side * min(R, d)
            x1 = xj + side * (min(R, d) + s_ctr)
            stubs[sid] = (min(x0, x1), max(x0, x1), py + sy * d,
                          float(seg.get("width_um") or 0.0),
                          float(seg.get("gap_um") or 0.0))
    return buses, stubs


# ---------------------------------------------------------------- 桥 footprint
#: 桥尺寸自洽 / 位置复查的浮点容差（µm）。
BRIDGE_TOL_UM = 1e-6
#: 种子位置经过 6 位取整；贴边座允许的几何容差。
BRIDGE_POS_TOL_UM = 1e-3


def _bridge_size_errors(key, size) -> list[str]:
    """桥尺寸自洽：桥墩 d 在顶板 a 内、桥墩 s/2+c 在顶板 b 内。"""
    try:
        a = float(size["a"])
        b = float(size["b"])
        c = float(size["c"])
        d = float(size["d"])
        s = float(size["s"])
    except (KeyError, TypeError, ValueError):
        return [f"bridges.sizes 缺 {key} 的 a/b/c/d/s"]
    errs = []
    if min(a, b, c, d, s) <= 0:
        errs.append(f"桥型 {key}: a/b/c/d/s 必须为正（{a:g}/{b:g}/{c:g}/{d:g}/{s:g}）")
    if a + BRIDGE_TOL_UM < d:
        errs.append(f"桥型 {key}: 桥墩 d={d:g} 超过顶板 a={a:g}")
    if b + BRIDGE_TOL_UM < s + 2.0 * c:
        errs.append(f"桥型 {key}: 顶板 b={b:g} 装不下桥墩 s={s:g}+2c={2.0 * c:g}")
    return errs


def _bridge_footprint(size, xc: float, yc: float):
    """一颗桥座的顶板与两个桥墩矩形 (x0, y0, x1, y1)。"""
    a = float(size["a"])
    b = float(size["b"])
    c = float(size["c"])
    d = float(size["d"])
    s = float(size["s"])
    plate = (xc - 0.5 * a, yc - 0.5 * b, xc + 0.5 * a, yc + 0.5 * b)
    lo = yc - 0.5 * s
    hi = yc + 0.5 * s
    posts = [(xc - 0.5 * d, lo - c, xc + 0.5 * d, lo),
             (xc - 0.5 * d, hi, xc + 0.5 * d, hi + c)]
    return plate, posts


def _rect_clear_of(rect, keep, edge: float) -> bool:
    """矩形与禁区保持 ``edge`` 净距（任一轴分离即可）。"""
    tol = BRIDGE_POS_TOL_UM
    return (rect[0] >= keep[2] + edge - tol
            or rect[2] <= keep[0] - edge + tol
            or rect[1] >= keep[3] + edge - tol
            or rect[3] <= keep[1] - edge + tol)


def _plan_fingerprint(seeds, axes, edge_um) -> str:
    """与 ``bridge_plan.fingerprint`` 相同的规范 sha256（含 ``sha256:``）。"""
    def canon(obj):
        if isinstance(obj, dict):
            return {k: canon(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [canon(v) for v in obj]
        if isinstance(obj, float):
            return round(obj, 6)
        return obj

    payload = {"seeds": canon(seeds), "axes": canon(axes),
               "edge_um": round(float(edge_um), 6)}
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _seed_cs_errors(netlist: dict) -> list[str]:
    """``bridges.seeds`` 与 ``splice.seed_cs`` 必须指向同一批种子。"""
    br = netlist.get("bridges") or {}
    seeds = br.get("seeds") or []
    splice = netlist.get("splice") or {}
    if "seed_cs" not in splice:
        return ["splice.seed_cs 缺失，无法与 bridges.seeds 交叉核对"]
    sc = splice.get("seed_cs")
    if not isinstance(sc, list):
        return ["splice.seed_cs 必须是数组"]
    errs = []
    if len(sc) != len(seeds):
        errs.append(f"splice.seed_cs 有 {len(sc)} 条，bridges.seeds 有 {len(seeds)} 条")
    for i, (sd, cs) in enumerate(zip(seeds, sc)):
        if not isinstance(sd, dict) or not isinstance(cs, dict):
            errs.append(f"seed[{i}] 或 seed_cs[{i}] 不是对象")
            continue
        seg = sd.get("segment") or sd.get("group")
        if str(cs.get("segment")) != str(seg):
            errs.append(f"seed_cs[{i}] segment={cs.get('segment')!r} != {seg!r}")
            continue
        for key, want in (("n", int(sd.get("n") or 0)),
                          ("pitch", sd.get("pitch"))):
            got = cs.get(key)
            if key == "pitch":
                if abs(float(got or 0.0) - float(want or 0.0)) > BRIDGE_TOL_UM:
                    errs.append(f"seed_cs[{i}] pitch={got} != {want}")
            elif int(got if got is not None else -1) != want:
                errs.append(f"seed_cs[{i}] n={got} != {want}")
        a = sd.get("seed") or {}
        b = cs.get("seed") or {}
        for key in ("s0_um", "y_um"):
            av, bv = a.get(key), b.get(key)
            if av is None and bv is None:
                continue
            if av is None or bv is None or abs(float(av) - float(bv)) > BRIDGE_TOL_UM:
                errs.append(f"seed_cs[{i}] {key}={bv} != {av}")
    return errs


def check_plan(netlist: dict) -> list[str]:
    """按当前值复查区间桥计划。没有 ``bridges.plan`` 的旧网表返回空表。

    覆盖：区间包络、``seeds`` 重算的座数与指纹、``splice.seed_cs`` 交叉核对、
    当前设计单元覆盖，以及每座桥的完整 footprint（x/y、板宽 ``b``、桥墩
    ``c/d``）是否仍在当前窗口/运行段外。
    """
    br = netlist.get("bridges") or {}
    plan = br.get("plan")
    if not plan:
        return []
    errs = []
    seeds = br.get("seeds") or []
    if not seeds:
        errs.append("bridges.seeds 为空，无法证明桥座覆盖")
    errs.extend(_seed_cs_errors(netlist))

    axes = plan.get("axes") or []
    axis = next((a for a in axes
                 if isinstance(a, dict) and a.get("param") == "L_c"), None)
    if axis is None:
        return errs + ["plan 缺 L_c 轴"]
    try:
        lo, hi = float(axis["lo_um"]), float(axis["hi_um"])
    except (KeyError, TypeError, ValueError):
        return errs + ["plan 的 L_c 轴缺 lo_um/hi_um"]

    edge = float(plan.get("edge_um") or 0.0)

    # 指纹：从 seeds + axes + edge 重算，不信任 plan 里的值。
    fp = plan.get("fingerprint")
    if not fp:
        errs.append("plan 缺 fingerprint，无法核对种子集")
    else:
        got_fp = _plan_fingerprint(seeds, axes, edge)
        if got_fp != fp:
            errs.append(f"plan.fingerprint={fp} 与 seeds 重算 {got_fp} 不一致")

    # 座数：从 seeds 重算 bus/stub/arm/total。
    bus_seeds = [s for s in seeds if s.get("grid") == "segment_fixed_pitch"]
    arm_seeds = [s for s in seeds if s.get("unit") is not None]
    stub_seeds = [s for s in seeds
                  if s.get("unit") is None
                  and s.get("grid") != "segment_fixed_pitch"]
    counts = {
        "bus": sum(int(s.get("n") or 0) for s in bus_seeds),
        "stub": sum(int(s.get("n") or 0) for s in stub_seeds),
        "arm": sum(int(s.get("n") or 0) for s in arm_seeds),
    }
    total = counts["bus"] + counts["stub"] + counts["arm"]
    seats = plan.get("seats") or {}
    for key in ("bus", "stub", "arm"):
        if int(seats.get(key, -1)) != counts[key]:
            errs.append(
                f"plan.seats.{key}={seats.get(key)} != seeds 重算 {counts[key]}")
    if int(seats.get("total", -1)) != total:
        errs.append(f"plan.seats.total={seats.get('total')} != seeds 重算 {total}")
    if seats.get("dropped") is None or int(seats["dropped"]) < 0:
        errs.append("plan.seats.dropped 缺失或为负")

    runs = _current_arm_runs(netlist)
    plan_units = {int(s["unit"]) for s in arm_seeds
                  if s.get("unit") is not None and int(s.get("n") or 0) > 0}
    for u in sorted(runs):
        if u not in plan_units:
            errs.append(f"单元 u{u} 有运行段但 plan 没有臂桥种子"
                        "（template/plan-from 设计不一致）")

    cur_vals = [float(inst["coupling_length_um"])
                for inst in netlist.get("instances") or []
                if isinstance(inst, dict)
                and inst.get("coupling_length_um") is not None]
    if not cur_vals:
        errs.append("网表实例缺 coupling_length_um，无法核对 L_c")
    tol = 1e-3                       # µm；桥座本来就贴边界，容纳浮点与 6 位取整
    for cur in cur_vals:
        if not (lo - tol <= cur <= hi + tol):
            errs.append(f"当前 L_c={cur:g} 不在区间 [{lo:g},{hi:g}]，需重导")

    sizes = br.get("sizes") or {}
    buses, stubs = _current_bridge_hosts(netlist)

    keep_rects = []
    for ko in br.get("keepouts") or []:
        if ko.get("kind") != "coupling":
            continue
        x0, x1 = sorted((float(ko["x0_um"]), float(ko["x1_um"])))
        if "y0_um" in ko and "y1_um" in ko:
            y0, y1 = sorted((float(ko["y0_um"]), float(ko["y1_um"])))
        else:
            y0, y1 = -math.inf, math.inf
        keep_rects.append((x0, y0, x1, y1))
    nodes = [(float(seg["xj_um"]), float(seg["R_um"]))
             for seg in netlist.get("segments") or []
             if isinstance(seg, dict) and seg.get("role") == "stub"
             and "xj_um" in seg and "R_um" in seg]

    size_seen: set = set()

    def _check_seed(sd, run, tag):
        key = str(sd.get("size_key") or "")
        z = sizes.get(key)
        if z is None:
            errs.append(f"bridges.sizes 缺 {key}（{sd.get('segment')}）")
            return
        if key not in size_seen:
            size_seen.add(key)
            errs.extend(_bridge_size_errors(key, z))
        seed = sd.get("seed") or {}
        try:
            n = int(sd.get("n") or 0)
            s0 = float(seed["s0_um"])
            y = float(seed["y_um"])
            p = float(sd.get("pitch") or 0.0)
        except (KeyError, TypeError, ValueError):
            if int(sd.get("n") or 0) > 0:
                errs.append(f"{tag}种子 {sd.get('segment')} 缺 s0_um/y_um")
            return
        if n <= 0:
            return
        if run is not None:
            xlo, xhi, yc, w, g = run
            if abs(y - yc) > BRIDGE_POS_TOL_UM:
                errs.append(f"{tag}桥座 y={y:.3f} 不在宿主中心线 {yc:.3f}")
            slot = w + 2.0 * g
            if float(z["b"]) + BRIDGE_TOL_UM < slot:
                errs.append(f"{tag}桥型 {key} 板宽 b={float(z['b']):g} "
                            f"盖不住宿主槽宽 {slot:g}")
            s2 = 0.5 * float(z["s"])
            if y - s2 > yc - 0.5 * w + BRIDGE_POS_TOL_UM:
                errs.append(f"{tag}桥墩内沿 y={y - s2:.3f} 落进走线")
            if y + s2 < yc + 0.5 * w - BRIDGE_POS_TOL_UM:
                errs.append(f"{tag}桥墩内沿 y={y + s2:.3f} 落进走线")
        for k in range(n):
            x = s0 + k * p
            plate, posts = _bridge_footprint(z, x, y)
            if run is not None:
                xlo, xhi = run[0], run[1]
                if plate[0] < xlo + edge - BRIDGE_POS_TOL_UM:
                    errs.append(f"{tag}桥座 {x:.2f} 左端净距 < {edge:g}"
                                f"（{sd.get('segment')}）")
                if plate[2] > xhi - edge + BRIDGE_POS_TOL_UM:
                    errs.append(f"{tag}桥座 {x:.2f} 右端净距 < {edge:g}"
                                f"（{sd.get('segment')}）")
                for pr in posts:
                    if pr[0] < xlo + edge - BRIDGE_POS_TOL_UM:
                        errs.append(f"{tag}桥墩 {x:.2f} 左端净距 < {edge:g}")
                    if pr[2] > xhi - edge + BRIDGE_POS_TOL_UM:
                        errs.append(f"{tag}桥墩 {x:.2f} 右端净距 < {edge:g}")
            for keep in keep_rects:
                if any(not _rect_clear_of(r, keep, edge) for r in (plate, *posts)):
                    errs.append(
                        f"{tag}桥座 {x:.2f} footprint 进入禁区 "
                        f"[{keep[0]:.2f},{keep[2]:.2f}]"
                        f"（{sd.get('segment')}）")
            if tag == "总线":
                for xj, r in nodes:
                    node = (xj - r, -math.inf, xj + r, math.inf)
                    if any(not _rect_clear_of(r0, node, edge)
                           for r0 in (plate, *posts)):
                        errs.append(f"{tag}桥座 {x:.2f} footprint 落在 T 结禁区"
                                    f"（{sd.get('segment')}）")

    for sd in bus_seeds:
        run = buses.get(str(sd.get("segment")))
        if run is None:
            errs.append(f"总线种子 {sd.get('segment')} 找不到当前总线段")
            continue
        _check_seed(sd, run, "总线")
    for sd in stub_seeds:
        run = stubs.get(str(sd.get("segment")))
        if run is None:
            errs.append(f"支节种子 {sd.get('segment')} 找不到当前支节水平段")
            continue
        _check_seed(sd, run, "支节")
    for sd in arm_seeds:
        seg = str(sd.get("segment") or "")
        if "_run" not in seg:
            continue
        try:
            k = int(seg.split("_run", 1)[1].split("_", 1)[0])
        except ValueError:
            continue
        iv = runs.get(sd.get("unit"), {}).get(k)
        if iv is None:
            errs.append(f"臂桥种子 {seg} 找不到当前运行段")
            continue
        _check_seed(sd, iv, "臂桥")
    return errs



# =====================================================================
# 原生扫参：arith1 表达式 + 图元配方（自包含副本）
#
# 与 Qaotu/src/toolbox_metal/native_sweep.py 由 parity 测试逐点对照。
# 本文件要能单文件拷到建模机运行，不能 import Qaotu；这里只做离线读取、
# 校验与「固定操作枚举」解释，不启动 AEDT。
#
# 渲染端是薄解释器：图元配方只认 Draw（CreateRectangle / CreateBox /
# CreatePolyline）和 DuplicateAlongLine；遇到未知类型直接报错，不回落成
# 第二套多边形分解。静态几何仍走现有 sheets / local_contours，默认路径不变。
# =====================================================================

NATIVE_SCHEMA = 1
NATIVE_GRAMMAR = {
    "name": "arith1",
    "version": 1,
    "max_len": 256,
    "max_tokens": 64,
    "max_depth": 8,
}
NATIVE_AFFINE_TOL_UM = 1e-6
#: Multi-variable joint fit residual bound (1 nm); single-axis stays 1e-6.
NATIVE_MULTI_AFFINE_TOL_UM = 1e-3
NATIVE_AXIS_RE = re.compile(r"^(arm|res_length|cl)_(\d+)$")
NATIVE_LC_RE = re.compile(r"^cl_(\d+)$")
NATIVE_COUPLING_RE = re.compile(
    r"(coupling|clength|\bcl\b|l_c(oup)?|coupling_length)", re.I)


def native_l_c_policy_error(param: str, axis: dict, allowed: bool) -> str | None:
    """``L_c``/耦合轴门禁，与 ``toolbox_metal.native_sweep`` 逐字一致。

    默认拒绝；``NATIVE_L_C_ALLOWED`` 与块内 ``policy.l_c_allowed`` 都为真，
    且轴带 ``l_c.allowed=true`` / 非空 ``l_c.validated_by`` 时才放行门禁。
    放行门禁不代表 v2.0 支持该轴，轴名/几何检查仍在后面。
    """
    if not NATIVE_COUPLING_RE.search(param) or NATIVE_AXIS_RE.match(param):
        return None
    if not allowed:
        return (f"{param}: L_c axis forbidden by default "
                "(NATIVE_L_C_ALLOWED=False)")
    cond = axis.get("l_c") if isinstance(axis, dict) else None
    if not isinstance(cond, dict) or cond.get("allowed") is not True:
        return f"{param}: L_c conditional axis requires l_c.allowed=true"
    if not str(cond.get("validated_by") or "").strip():
        return (f"{param}: L_c conditional axis requires non-empty "
                "l_c.validated_by")
    return None


def _native_l_c_allowed(block: dict) -> bool:
    policy = block.get("policy") if isinstance(block, dict) else None
    return bool(isinstance(policy, dict) and policy.get("l_c_allowed") is True)

#: 固定操作枚举：图元类型 → AEDT Draw 操作。
NATIVE_DRAW_OPS = {
    "rectangle": "CreateRectangle",
    "box": "CreateBox",
    "arc": "CreatePolyline",
    "polyline": "CreatePolyline",
}
#: 配方级操作：Draw + DuplicateAlongLine；unite/subtract 仍由现有步骤执行。
NATIVE_RECIPE_OPS = ("Draw", "DuplicateAlongLine")

NATIVE_INVARIANTS = (
    "ports", "features", "chips", "bridge_keepouts", "splice_keepouts",
    "merge_groups", "fillet_classes", "merged_etches",
)
#: 实验 L_c 下允许移动的不变量块；其余仍逐字节核对。
NATIVE_LC_MOVING = ("features", "bridge_keepouts", "splice_keepouts")

_NATIVE_TOKEN_RE = re.compile(
    r"\s*(?:(\d+(?:\.\d+)?)|([A-Za-z_][A-Za-z0-9_]*)|([-+*/()]))")
_NATIVE_PREC = {"+": 1, "-": 1, "*": 2, "/": 2}


class NativeError(ValueError):
    """原生扫参块 / 表达式 / 图元配方不合法。"""


def _native_tokenize(expr: str) -> list:
    if not isinstance(expr, str):
        raise NativeError(f"expression must be a string, got {type(expr).__name__}")
    if not expr.strip():
        raise NativeError("expression is empty")
    if len(expr) > NATIVE_GRAMMAR["max_len"]:
        raise NativeError(f"expression length {len(expr)} > {NATIVE_GRAMMAR['max_len']}")
    toks = []
    i, n = 0, len(expr)
    while i < n:
        m = _NATIVE_TOKEN_RE.match(expr, i)
        if not m or m.end() == i:
            raise NativeError(f"illegal character {expr[i]!r}")
        toks.append(m.group(1) or m.group(2) or m.group(3))
        if len(toks) > NATIVE_GRAMMAR["max_tokens"]:
            raise NativeError(f"too many tokens (> {NATIVE_GRAMMAR['max_tokens']})")
        i = m.end()
    return toks


class _NativeParser:
    def __init__(self, toks):
        self.toks = toks
        self.i = 0

    def _peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else None

    def _take(self):
        tok = self._peek()
        if tok is None:
            raise NativeError("unexpected end of expression")
        self.i += 1
        return tok

    def parse(self):
        node = self._expr(0)
        if self.i != len(self.toks):
            raise NativeError(f"trailing token {self.toks[self.i]!r}")
        return node

    def _depth(self, depth):
        if depth > NATIVE_GRAMMAR["max_depth"]:
            raise NativeError(f"nesting > {NATIVE_GRAMMAR['max_depth']}")

    def _expr(self, depth):
        self._depth(depth)
        node = self._term(depth + 1)
        while self._peek() in ("+", "-"):
            op = self._take()
            node = ("bin", op, node, self._term(depth + 1))
        return node

    def _term(self, depth):
        self._depth(depth)
        node = self._factor(depth + 1)
        while self._peek() in ("*", "/"):
            op = self._take()
            node = ("bin", op, node, self._factor(depth + 1))
        return node

    def _factor(self, depth):
        self._depth(depth)
        tok = self._take()
        if tok == "(":
            node = self._expr(depth + 1)
            if self._take() != ")":
                raise NativeError("unbalanced parenthesis")
            return node
        if tok == "-":
            return ("neg", self._factor(depth + 1))
        if tok == "+":
            return self._factor(depth + 1)
        if tok[0].isdigit():
            return ("num", float(tok))
        if tok[0].isalpha() or tok[0] == "_":
            return ("var", tok)
        raise NativeError(f"illegal token {tok!r}")


def native_parse(expr: str):
    return _NativeParser(_native_tokenize(expr)).parse()


def _native_fmt_num(v: float) -> str:
    v = float(v)
    if not math.isfinite(v):
        raise NativeError("non-finite number")
    if abs(v) < 5e-13:
        v = 0.0
    s = f"{v:.12f}".rstrip("0").rstrip(".")
    return s or "0"


def _native_render(node, parent=0, side="left", coeff=False):
    tag = node[0]
    if tag == "num":
        return _native_fmt_num(node[1]) + ("" if coeff else "um")
    if tag == "var":
        return node[1]
    if tag == "neg":
        return "-" + _native_render(node[1], 3, "right", coeff)
    _, op, left, right = node
    p = _NATIVE_PREC[op]
    if op in ("+", "-"):
        ls = _native_render(left, p, "left", False)
        rs = _native_render(right, p, "right", False)
    elif op == "*":
        ls = _native_render(left, p, "left", True)
        rs = _native_render(right, p, "right", True)
    else:
        ls = _native_render(left, p, "left", False)
        rs = _native_render(right, p, "right", True)
    if p < parent or (side == "right" and p == parent):
        return f"({ls} {op} {rs})"
    return f"{ls} {op} {rs}"


def native_to_aedt(expr: str) -> str:
    return _native_render(native_parse(expr))


def _native_eval_node(node, variables):
    tag = node[0]
    if tag == "num":
        return float(node[1])
    if tag == "var":
        name = node[1]
        if name not in variables:
            raise NativeError(f"undeclared variable {name!r}")
        try:
            v = float(variables[name])
        except (TypeError, ValueError) as exc:
            raise NativeError(f"variable {name!r} is not numeric") from exc
        if not math.isfinite(v):
            raise NativeError(f"variable {name!r} is not finite")
        return v
    if tag == "neg":
        return -_native_eval_node(node[1], variables)
    _, op, left, right = node
    a = _native_eval_node(left, variables)
    b = _native_eval_node(right, variables)
    if op == "+":
        out = a + b
    elif op == "-":
        out = a - b
    elif op == "*":
        out = a * b
    else:
        if b == 0:
            raise NativeError("division by zero")
        out = a / b
    if not math.isfinite(out):
        raise NativeError("non-finite result")
    return out


def native_eval(expr, variables: dict) -> float:
    if not isinstance(expr, str):
        return float(expr)
    return _native_eval_node(native_parse(expr), variables)


def native_expr_variables(expr: str) -> set:
    out = set()

    def walk(node):
        if node[0] == "var":
            out.add(node[1])
        elif node[0] == "neg":
            walk(node[1])
        elif node[0] == "bin":
            walk(node[2])
            walk(node[3])

    walk(native_parse(expr))
    return out


def native_affine_fit(samples) -> dict:
    pts = [(float(x), float(y)) for x, y in samples]
    if len(pts) < 2:
        raise NativeError("affine fit needs at least 2 samples")
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    if max(xs) - min(xs) <= 1e-12:
        raise NativeError("affine fit has no spread")
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in pts) / den
    a = my - b * mx
    resid = max(abs(y - (a + b * x)) for x, y in pts)
    if resid > NATIVE_AFFINE_TOL_UM:
        raise NativeError(
            f"affine residual {resid:.3g} um > {NATIVE_AFFINE_TOL_UM:g} um")
    return {"a": a, "b": b, "max_residual_um": resid}


def native_linear_expr(a: float, b: float, param: str):
    a, b = round(float(a), 12), round(float(b), 12)
    if b == 0:
        return None
    if a == 0:
        if b == 1:
            return param
        if b == -1:
            return f"-{param}"
        return f"{_native_fmt_num(b)} * {param}"
    if b == 1:
        return f"{_native_fmt_num(a)} + {param}"
    if b == -1:
        return f"{_native_fmt_num(a)} - {param}"
    if b < 0:
        return f"{_native_fmt_num(a)} - {_native_fmt_num(-b)} * {param}"
    return f"{_native_fmt_num(a)} + {_native_fmt_num(b)} * {param}"


def _native_canonical(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def _native_digest(obj) -> str:
    return "sha256:" + hashlib.sha256(
        _native_canonical(obj).encode("utf-8")).hexdigest()


def _native_vars(netlist: dict):
    doc = netlist.get("variables") or {}
    if not isinstance(doc, dict):
        raise NativeError("variables must be an object")
    official = doc.get("official") or {}
    incidental = doc.get("incidental") or {}
    if not isinstance(official, dict) or not isinstance(incidental, dict):
        raise NativeError("variables.official/incidental must be objects")

    def flat(d):
        out = {}
        for k, v in d.items():
            if isinstance(v, dict):
                v = v.get("value_um")
            try:
                out[str(k)] = float(v)
            except (TypeError, ValueError) as exc:
                raise NativeError(f"variable {k!r} missing value_um") from exc
        return out

    return flat(official), flat(incidental)


def _native_invariants(netlist: dict) -> dict:
    splice = netlist.get("splice") or {}
    return {
        "ports": netlist.get("ports"),
        "features": netlist.get("features"),
        "chips": netlist.get("chips"),
        "bridge_keepouts": (netlist.get("bridges") or {}).get("keepouts"),
        "splice_keepouts": splice.get("keepouts"),
        "merge_groups": splice.get("merge_groups"),
        "fillet_classes": (splice.get("fillet") or {}).get("classes"),
        "merged_etches": netlist.get("merged_etches"),
    }


def _native_prim_paths(prim: dict) -> list:
    typ = prim.get("type")
    if typ == "rectangle":
        return [("origin", 0), ("origin", 1), ("size", 0), ("size", 1), ("z",)]
    if typ == "box":
        return [("origin", 0), ("origin", 1), ("origin", 2),
                ("size", 0), ("size", 1), ("size", 2)]
    if typ == "arc":
        return [("center", 0), ("center", 1), ("inner",), ("outer",),
                ("start_deg",), ("sweep_deg",), ("z",)]
    if typ == "polyline":
        out = [("z",)]
        for i in range(len(prim.get("points") or [])):
            out.extend([("points", i, 0), ("points", i, 1)])
        return out
    raise NativeError(f"unknown primitive type {typ!r}")


def _native_get_path(obj: dict, path: tuple):
    cur = obj
    for key in path:
        cur = cur[key]
    return cur


def _native_anchor(prim: dict, path: tuple):
    return _native_get_path(prim.get("anchor") or {}, path)


def _native_is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _native_check_expr(expr, values, declared, where, errors):
    if not isinstance(expr, str):
        errors.append(f"{where}: parameter expression must be a string")
        return set()
    used = set()
    try:
        used = native_expr_variables(expr)
        free = used - declared
        if free:
            errors.append(f"{where}: free variables {sorted(free)}")
            return used
        native_eval(expr, values)
    except NativeError as exc:
        errors.append(f"{where}: {exc}")
    return used


def _native_check_primitive(prim, values, declared, where, errors):
    used = set()
    typ = prim.get("type")
    if typ not in NATIVE_DRAW_OPS:
        errors.append(f"{where}: unsupported primitive type {typ!r}")
        return used
    paths = _native_prim_paths(prim)
    if not isinstance(prim.get("anchor"), dict):
        errors.append(f"{where}: missing anchor values")
        return used
    for path in paths:
        expr = _native_get_path(prim, path)
        used |= _native_check_expr(
            expr, values, declared, f"{where}.{'.'.join(map(str, path))}", errors)
        try:
            want = float(_native_anchor(prim, path))
        except (KeyError, TypeError, ValueError):
            errors.append(f"{where}: anchor missing {path}")
            continue
        try:
            got = native_eval(expr, values)
        except NativeError:
            continue
        if abs(got - want) > NATIVE_AFFINE_TOL_UM:
            errors.append(
                f"{where}.{'.'.join(map(str, path))}: anchor eval {got:.9f} "
                f"!= {want:.9f}")
    if typ == "arc":
        for key in ("start_deg", "sweep_deg"):
            expr = prim.get(key)
            if isinstance(expr, str) and native_expr_variables(expr):
                errors.append(f"{where}: arc angle {key} must stay constant")
    return used


def _native_find_metal_rect(recipes, owner, run_edge):
    if run_edge is None:
        return None
    trace = next((r for r in recipes
                  if r.get("owner") == owner and r.get("name") == f"trace_{owner}"),
                 None)
    if trace is None:
        return None
    name = f"trace_{owner}_r{run_edge}"
    return next((p for p in trace.get("primitives") or []
                 if p.get("name") == name), None)


def _native_eval_points(values, axis_ranges, groups=None):
    """Bridge footprint check points: single-axis ends plus 2D corners."""
    points = []
    for param, rng in axis_ranges.items():
        for value in (rng["lo_um"], rng["hi_um"]):
            vals = dict(values)
            vals[param] = value
            points.append((f"{param}={value:g}", vals))
    for unit, params in (groups or {}).items():
        params = [p for p in params if p in axis_ranges]
        if len(params) < 2:
            continue
        combos = [({}, [])]
        for p in params:
            rng = axis_ranges[p]
            combos = [(dict(c), lab + [(p, v)])
                      for c, lab in combos
                      for v in (rng["lo_um"], rng["hi_um"])]
        for combo, lab in combos:
            vals = dict(values)
            vals.update(combo)
            tag = ",".join(f"{p}={v:g}" for p, v in lab)
            points.append((f"u{unit}:{tag}", vals))
    return points


def _native_check_bridge_footprint(rec, values, netlist, recipes,
                                   axis_ranges, edge, errors, groups=None):
    """包络两端 / 二维四角复查整座桥 footprint：x/y、板宽 b、桥墩 c/d。"""
    dup = rec.get("duplicate") or {}
    n = int(dup.get("count") or 0)
    vec = dup.get("vector") or []
    if len(vec) != 3:
        errors.append(f"bridge {rec.get('name')}: duplicate.vector must be 3 numbers")
        return
    rect = _native_find_metal_rect(recipes, rec.get("owner"), rec.get("run_edge"))
    if rect is None:
        errors.append(f"bridge {rec.get('name')}: host straight rectangle not found")
        return
    size_key = str(rec.get("size_key"))
    sizes = ((netlist.get("bridges") or {}).get("sizes") or {}).get(size_key)
    if sizes is None:
        errors.append(f"bridge {rec.get('name')}: bridges.sizes missing {size_key}")
        return
    errors.extend(_bridge_size_errors(size_key, sizes))
    a = float(sizes.get("a") or 0.0)
    b = float(sizes.get("b") or 0.0)
    c = float(sizes.get("c") or 0.0)
    d = float(sizes.get("d") or 0.0)
    owner = rec.get("owner") or ""
    inst = next((i for i in netlist.get("instances") or []
                 if isinstance(i, dict) and i.get("name") == owner), None)
    if inst is None:
        errors.append(f"bridge {rec.get('name')}: owner {owner!r} not in instances")
        return
    if abs(float(inst.get("orientation_deg") or 0.0)) > 1e-9:
        errors.append(f"bridge {rec.get('name')}: native footprint supports 0 deg only")
        return
    ox0 = float(inst.get("pos_x_um") or 0.0)
    oy0 = float(inst.get("pos_y_um") or 0.0)
    plate = rec["primitives"][0]
    boxes = [p for p in (rec.get("primitives") or [])
             if isinstance(p, dict) and p.get("type") == "box"]
    if len(boxes) != 2:
        errors.append(f"bridge {rec.get('name')}: footprint needs 2 post boxes, "
                      f"got {len(boxes)}")
        return
    for label, vals in _native_eval_points(values, axis_ranges, groups):
        try:
            ox = ox0 + native_eval(rect["origin"][0], vals)
            ow = native_eval(rect["size"][0], vals)
            oy = oy0 + native_eval(rect["origin"][1], vals)
            oh = native_eval(rect["size"][1], vals)
            px = native_eval(plate["origin"][0], vals)
            py = native_eval(plate["origin"][1], vals)
            pw = native_eval(plate["size"][0], vals)
            ph = native_eval(plate["size"][1], vals)
            pitch = (native_eval(vec[0], vals)
                     if isinstance(vec[0], str) else float(vec[0]))
            post = []
            for box in boxes:
                post.append((native_eval(box["origin"][0], vals),
                             native_eval(box["origin"][1], vals),
                             native_eval(box["size"][0], vals),
                             native_eval(box["size"][1], vals)))
        except NativeError as exc:
            errors.append(f"bridge {rec.get('name')} @{label}: {exc}")
            continue
        # 配方的板/墩尺寸必须与 bridges.sizes 一致；否则 footprint 检查在骗自己。
        if abs(pw - a) > 1e-6 or abs(ph - b) > 1e-6:
            errors.append(f"bridge {rec.get('name')} @{label}: plate size "
                          f"{pw:g}x{ph:g} != sizes a/b {a:g}x{b:g}")
        for bx, by, bw, bh in post:
            if abs(bw - d) > 1e-6 or abs(bh - c) > 1e-6:
                errors.append(f"bridge {rec.get('name')} @{label}: post size "
                              f"{bw:g}x{bh:g} != sizes d/c {d:g}x{c:g}")
        left, right = ox, ox + ow
        run_y = oy + 0.5 * oh
        plate_y0, plate_y1 = py, py + ph
        yc = py + 0.5 * ph
        if abs(yc - run_y) > 1e-6:
            errors.append(
                f"bridge {rec.get('name')} @{label}: y off run centerline {run_y:.3f}")
        for bx, by, bw, bh in post:
            if by < plate_y0 - 1e-6 or by + bh > plate_y1 + 1e-6:
                errors.append(
                    f"bridge {rec.get('name')} @{label}: post outside plate b")
                break
        lower = min(post, key=lambda q: q[1])
        upper = max(post, key=lambda q: q[1])
        if lower[1] + lower[3] > run_y - 0.5 * oh + 1e-6:
            errors.append(
                f"bridge {rec.get('name')} @{label}: lower post overlaps trace")
        if upper[1] < run_y + 0.5 * oh - 1e-6:
            errors.append(
                f"bridge {rec.get('name')} @{label}: upper post overlaps trace")
        for k in range(n):
            x0 = px + k * pitch
            x1 = x0 + pw
            if x0 < left + edge - 1e-3:
                errors.append(
                    f"bridge {rec.get('name')} @{label}: seat {x0:.2f} left < {edge:g}")
                break
            if x1 > right - edge + 1e-3:
                errors.append(
                    f"bridge {rec.get('name')} @{label}: seat {x1:.2f} right < {edge:g}")
                break
            for bx, _by, bw, _bh in post:
                bx0 = bx + k * pitch
                if bx0 < left + edge - 1e-3 or bx0 + bw > right - edge + 1e-3:
                    errors.append(
                        f"bridge {rec.get('name')} @{label}: post {bx0:.2f} "
                        f"outside run")
                    break


def _native_unit_arm(netlist: dict, unit: int) -> dict | None:
    """按声明找单元谐振器实例（不解析实例名）。"""
    for inst in netlist.get("instances") or []:
        if not isinstance(inst, dict):
            continue
        if _declared_role(netlist, inst) != "unit_member":
            continue
        if _declared_unit(netlist, inst) != unit:
            continue
        if _declared_contributor(netlist, inst) == "segments":
            return inst
    return None


def check_native(netlist: dict, allow_lc: bool = False) -> list:
    """离线校验 native_sweep 图元配方。空列表 = 通过；旧网表直接通过。

    ``allow_lc=False``（默认）拒绝实验 ``cl_i`` 块；只有
    ``--native-experimental-lc`` 才传 ``allow_lc=True``。
    """
    block = netlist.get("native_sweep")
    if not block:
        return []
    errs = []
    if not isinstance(block, dict):
        return ["native_sweep must be an object"]
    experimental = block.get("experimental")
    if experimental == "lc" and not allow_lc:
        return ["native_sweep: experimental cl axis forbidden by default"
                " (needs --native-experimental-lc)"]
    if experimental not in (None, "lc"):
        errs.append(f"native_sweep.experimental={experimental!r} not supported")
    if block.get("schema") != NATIVE_SCHEMA:
        errs.append(f"native_sweep.schema={block.get('schema')!r}, want {NATIVE_SCHEMA}")
    if block.get("grammar") != NATIVE_GRAMMAR:
        errs.append("native_sweep.grammar does not match build_hfss copy")
    if (block.get("units") or {}).get("length") not in ("um", "µm"):
        errs.append("native_sweep.units.length must be um")
    axes = block.get("axes")
    if not isinstance(axes, list) or not axes:
        return errs + ["native_sweep.axes must be non-empty"]
    recipes = block.get("recipes")
    if not isinstance(recipes, list) or not recipes:
        return errs + ["native_sweep.recipes must be non-empty"]
    has_lc = any(isinstance(ax, dict)
                 and NATIVE_LC_RE.match(str(ax.get("param") or ""))
                 for ax in axes)
    if has_lc and not allow_lc:
        return errs + ["native_sweep: experimental cl axis forbidden by default"
                       " (needs --native-experimental-lc)"]
    if has_lc and experimental != "lc":
        errs.append("native_sweep: cl axis missing experimental='lc' marker")
    if experimental == "lc" and not has_lc:
        errs.append("native_sweep: experimental='lc' without a cl axis")
    try:
        official, incidental = _native_vars(netlist)
    except NativeError as exc:
        return errs + [str(exc)]
    values = dict(incidental)
    values.update(official)
    declared = set(values)
    if block.get("variables_digest") != _native_digest(netlist.get("variables") or {}):
        errs.append("variables_digest mismatch")
    want_fp = block.get("fingerprint")
    if want_fp is not None:
        got_fp = _native_digest({k: v for k, v in block.items()
                                 if k != "fingerprint"})
        if got_fp != want_fp:
            errs.append(f"native_sweep.fingerprint mismatch: {want_fp} != {got_fp}")

    axis_params = set()
    axis_ranges = {}
    axis_groups = {}
    for ax in axes:
        if not isinstance(ax, dict):
            errs.append("axis is not an object")
            continue
        param = str(ax.get("param") or "")
        policy_err = native_l_c_policy_error(
            param, ax, _native_l_c_allowed(block))
        if policy_err:
            errs.append(policy_err)
            continue
        m = NATIVE_AXIS_RE.match(param)
        if not m:
            errs.append(f"invalid axis name {param!r}")
            continue
        if param in axis_params:
            errs.append(f"duplicate axis {param}")
        axis_params.add(param)
        kind, unit = m.group(1), int(m.group(2))
        if ax.get("kind") != kind:
            errs.append(f"{param}: kind must be {kind!r}")
        if int(ax.get("unit", -1)) != unit:
            errs.append(f"{param}: unit mismatch")
        if kind == "cl":
            if not allow_lc:
                errs.append(f"{param}: experimental cl axis forbidden by default")
                continue
            inst = _native_unit_arm(netlist, unit)
            if inst is None:
                errs.append(f"{param}: unit u{unit} not found in netlist")
            got = (inst or {}).get("coupling_length_um")
            if _native_is_num(got) and abs(float(got) - float(ax.get("anchor_um", 1e99))) > 1e-6:
                errs.append(f"{param}: anchor != netlist coupling_length_um")
            meta = netlist.get("meta") or {}
            n_units = int(meta.get("n_units") or meta.get("N") or 0)
            if n_units and unit >= n_units:
                errs.append(f"{param}: unit {unit} out of range (n_units={n_units})")
        if param not in official:
            errs.append(f"{param}: missing from variables.official")
        try:
            lo, hi = float(ax["lo_um"]), float(ax["hi_um"])
            anchor = float(ax["anchor_um"])
        except (KeyError, TypeError, ValueError):
            errs.append(f"{param}: missing lo_um/hi_um/anchor_um")
            continue
        if not lo <= anchor <= hi:
            errs.append(f"{param}: anchor outside envelope")
        samples = [float(v) for v in ax.get("samples") or []]
        if len(samples) < 3:
            errs.append(f"{param}: fewer than 3 samples")
        elif not (min(samples) <= lo + 1e-6 and max(samples) >= hi - 1e-6):
            errs.append(f"{param}: samples do not cover envelope")
        elif not any(abs(v - anchor) <= 1e-6 for v in samples):
            errs.append(f"{param}: samples miss anchor")
        if ax.get("affine_ok") is not True:
            errs.append(f"{param}: affine_ok must be true")
        tol = float(ax.get("affine_tol_um", NATIVE_AFFINE_TOL_UM))
        if tol > NATIVE_MULTI_AFFINE_TOL_UM + 1e-12:
            errs.append(f"{param}: affine_tol_um too large")
        if float(ax.get("max_residual_um", 1e9)) > tol + 1e-12:
            errs.append(f"{param}: residual too large")
        if kind != "cl" and NATIVE_COUPLING_RE.search(param):
            errs.append(f"{param}: L_c axis is forbidden")
        axis_ranges[param] = {"lo_um": lo, "hi_um": hi}
        axis_groups.setdefault(unit, []).append(param)

    for p in netlist.get("ports") or []:
        f = (p or {}).get("formula") or {}
        for key in ("x_end_um", "y_um", "width_um", "gap_um"):
            v = f.get(key)
            if _native_is_num(v) and math.isfinite(float(v)):
                continue
            errs.append(f"port {(p or {}).get('name')}: formula.{key} must be numeric")
        if "expr" in (p or {}):
            errs.append(f"port {(p or {}).get('name')}: port expressions are not allowed")
    for feat in netlist.get("features") or []:
        xy = (feat or {}).get("xy")
        if not (isinstance(xy, (list, tuple)) and len(xy) == 2
                and all(_native_is_num(v) and math.isfinite(float(v)) for v in xy)):
            errs.append(f"feature {(feat or {}).get('class')}: xy must be finite")
        if "expr" in (feat or {}):
            errs.append(f"feature {(feat or {}).get('class')}: feature expressions are not allowed")

    used = set()
    inst_names = {i.get("name") for i in netlist.get("instances") or []}
    for rec in recipes:
        if not isinstance(rec, dict):
            errs.append("recipe is not an object")
            continue
        rname = rec.get("name") or "<unnamed>"
        if rec.get("frame") not in ("local", "global"):
            errs.append(f"{rname}: frame must be local/global")
        if rec.get("frame") == "local" and rec.get("owner") not in inst_names:
            errs.append(f"{rname}: local owner {rec.get('owner')!r} "
                        "not in instances")
        if (experimental == "lc" and rec.get("frame") == "local"
                and rec.get("frame_origin") != "anchor"):
            errs.append(f"{rname}: experimental cl local recipe needs "
                        "frame_origin=anchor")
        prims = rec.get("primitives")
        if not isinstance(prims, list) or not prims:
            errs.append(f"{rname}: primitives must be non-empty")
            continue
        for pi, prim in enumerate(prims):
            if not isinstance(prim, dict):
                errs.append(f"{rname}: primitives[{pi}] is not an object")
                continue
            used |= _native_check_primitive(
                prim, values, declared, f"{rname}.{prim.get('name', pi)}", errs)

    param_count = 0
    expr_count = 0
    for rec in recipes:
        for prim in rec.get("primitives") or []:
            try:
                paths = _native_prim_paths(prim)
            except NativeError:
                continue          # 已由 _native_check_primitive 报未知类型
            for path in paths:
                param_count += 1
                expr = _native_get_path(prim, path)
                if isinstance(expr, str):
                    try:
                        if native_expr_variables(expr):
                            expr_count += 1
                    except NativeError:
                        pass          # 已由 _native_check_primitive 报错
    if int(block.get("param_count", -1)) != param_count:
        errs.append(f"param_count={block.get('param_count')} != {param_count}")
    if int(block.get("expr_count", -1)) != expr_count:
        errs.append(f"expr_count={block.get('expr_count')} != {expr_count}")
    dead = axis_params - used
    if dead:
        errs.append(f"dead variables: {sorted(dead)}")

    seeds = (netlist.get("bridges") or {}).get("seeds") or []
    seats = 0
    bridge_recipes = [r for r in recipes if r.get("frame") == "global"]
    if bridge_recipes and not seeds:
        errs.append("bridges.seeds 为空，无法证明臂桥座覆盖")
    for rec in bridge_recipes:
        dup = rec.get("duplicate") or {}
        n = int(dup.get("count") or 0)
        if n <= 0:
            errs.append(f"bridge {rec.get('name')}: duplicate.count must be positive")
            continue
        seats += n
        seg = str(rec.get("segment") or "")
        sd = next((s for s in seeds if isinstance(s, dict)
                   and str(s.get("segment")) == seg), None)
        if sd is None:
            errs.append(f"bridge {rec.get('name')}: seed {seg!r} not in netlist")
            continue
        if int(sd.get("n") or 0) != n:
            errs.append(f"bridge {rec.get('name')}: n={n} != netlist {sd.get('n')}")
        plate = rec["primitives"][0] if rec.get("primitives") else {}
        try:
            sd_seed = sd.get("seed") or {}
            got_x = (native_eval(plate["origin"][0], values)
                     + 0.5 * native_eval(plate["size"][0], values))
            got_y = (native_eval(plate["origin"][1], values)
                     + 0.5 * native_eval(plate["size"][1], values))
            if abs(got_x - float(sd_seed["s0_um"])) > 1e-6:
                errs.append(f"bridge {rec.get('name')}: anchor x {got_x:.6f} != s0")
            if abs(got_y - float(sd_seed["y_um"])) > 1e-6:
                errs.append(f"bridge {rec.get('name')}: anchor y {got_y:.6f} != y")
        except (KeyError, TypeError, ValueError, NativeError) as exc:
            errs.append(f"bridge {rec.get('name')}: anchor position eval failed {exc}")
        edge = float(block.get("bridge_edge_um") or 12.0)
        _native_check_bridge_footprint(
            rec, values, netlist, recipes, axis_ranges, edge, errs, axis_groups)

    total_seats = sum(int(sd.get("n") or 0) for sd in seeds if isinstance(sd, dict))
    seat_block = block.get("seats") or {}
    if int(seat_block.get("total", -1)) != total_seats:
        errs.append(f"seats.total={seat_block.get('total')} != netlist {total_seats}")
    if seat_block.get("unit") is not None and int(seat_block["unit"]) != seats:
        errs.append(f"seats.unit={seat_block['unit']} != bridge recipes {seats}")
    inv = _native_invariants(netlist)
    audit_keys = (tuple(k for k in NATIVE_INVARIANTS if k not in NATIVE_LC_MOVING)
                  if experimental == "lc" else NATIVE_INVARIANTS)
    for key in audit_keys:
        want = (block.get("audit") or {}).get(key)
        if want is not None and want != _native_digest(inv.get(key)):
            errs.append(f"audit.{key} mismatch")
    return errs


def native_local_recipes(netlist: dict) -> list[dict]:
    """``frame=local`` 的配方：trace/cut，替换实例预计算 sheets。"""
    block = netlist.get("native_sweep") or {}
    return [r for r in block.get("recipes") or []
            if isinstance(r, dict) and r.get("frame") == "local" and r.get("name")]


def native_local_recipe_map(netlist: dict) -> dict[str, list[dict]]:
    """owner → local 配方，保持网表声明顺序；实例构建时按 owner 就地取用。"""
    out: dict[str, list[dict]] = {}
    for rec in native_local_recipes(netlist):
        out.setdefault(rec.get("owner"), []).append(rec)
    return out


def native_bridge_recipes(netlist: dict) -> list[dict]:
    """``frame=global`` 且带 duplicate 的配方：臂桥。"""
    block = netlist.get("native_sweep") or {}
    return [r for r in block.get("recipes") or []
            if isinstance(r, dict) and r.get("frame") == "global"
            and r.get("duplicate")]


def native_covered_sheet_names(netlist: dict) -> set[str]:
    """配方覆盖的 sheet 名；``--native-build`` 时不再画预计算 sheets。"""
    return {str(r["name"]) for r in native_local_recipes(netlist)}


def native_covered_bridge_segments(netlist: dict) -> set[str]:
    """配方覆盖的桥 run；``--native-build`` 时 ``build_bridges`` 不再重复建。"""
    return {str(r.get("segment")) for r in native_bridge_recipes(netlist)
            if r.get("segment")}


def native_bridge_plate_count(netlist: dict, with_bridges: bool = True) -> int:
    if not with_bridges:
        return 0
    return sum(int((r.get("duplicate") or {}).get("count") or 0)
               for r in native_bridge_recipes(netlist))


def native_summary(netlist: dict) -> list:
    """``--dry-run`` 的原生扫参摘要 + 固定操作序列。"""
    block = netlist.get("native_sweep")
    if not block:
        return []
    out = []
    counts = {}
    for rec in block.get("recipes") or []:
        frame = rec.get("frame")
        for prim in rec.get("primitives") or []:
            op = NATIVE_DRAW_OPS.get(prim.get("type"))
            counts[op] = counts.get(op, 0) + 1
        dup = rec.get("duplicate") or {}
        out.append(
            f"[native] {rec.get('name')}: Draw {len(rec.get('primitives') or [])} 个图元"
            f"（{frame}）"
            + (f" + DuplicateAlongLine {dup.get('count')} 份" if dup else ""))
    seats = block.get("seats") or {}
    out.insert(0, f"[native] schema {block.get('schema')}  图元 {sum(counts.values())} "
                  f"（{', '.join(f'{k}x{v}' for k, v in sorted(counts.items()))}）  "
                  f"参数 {block.get('param_count')}  随变量 {block.get('expr_count')}  "
                  f"桥座 {seats.get('unit')}/{seats.get('total')}  "
                  f"指纹 {block.get('fingerprint', '')[:23]}")
    for ax in block.get("axes") or []:
        out.append(f"[native] 轴 {ax.get('param')} "
                   f"[{ax.get('lo_um'):g}, {ax.get('hi_um'):g}] 锚 {ax.get('anchor_um'):g} µm  "
                   f"残差 {ax.get('max_residual_um'):.3g} µm")
    try:
        official, incidental = _native_vars(netlist)
        values = dict(incidental)
        values.update(official)
    except NativeError:
        values = {}
    if values:
        out.append("[native] 变量 " + "  ".join(
            f"{k}={v:g}um" for k, v in sorted(values.items())))
    lc_fillet = block.get("lc_fillet") or {}
    if lc_fillet:
        units = lc_fillet.get("units") or []
        if units:
            u0 = units[0] or {}
            out.append(f"[native] 实验 L_c 倒角 {lc_fillet.get('class')} "
                       f"{len(units)} 个单元；u0 目标 {u0.get('anchor_xy')} "
                       f"表达式 {u0.get('expression')}"
                       "（离线目标，不驱动 fillet；改变量后需重选顶点）")
        else:
            out.append("[native] 实验 L_c 倒角 "
                       f"{lc_fillet.get('class')} "
                       f"目标 {lc_fillet.get('anchor_xy')} "
                       f"表达式 {lc_fillet.get('expression')}"
                       "（离线目标，不驱动 fillet）")
    out.append(f"[native] 桥配方份数 {native_bridge_plate_count(netlist)}")
    return out


def _apply_native_variables(netlist: dict, allow_lc: bool = False) -> dict:
    """离线整理 AEDT 变量；只校验，不连接 AEDT。"""
    block = netlist.get("native_sweep")
    if not block:
        return {"native": False, "ok": True, "errors": [],
                "variables": {}, "axes": [], "param_count": 0, "expr_count": 0}
    errs = check_native(netlist, allow_lc=allow_lc)
    try:
        official, incidental = _native_vars(netlist)
    except NativeError as exc:
        official, incidental = {}, {}
        errs = errs + [str(exc)]
    variables = dict(incidental)
    variables.update(official)
    return {
        "native": True,
        "ok": not errs,
        "errors": errs,
        "variables": variables,
        "axes": [{"param": a.get("param"), "lo_um": a.get("lo_um"),
                  "hi_um": a.get("hi_um"), "anchor_um": a.get("anchor_um")}
                 for a in block.get("axes") or []],
        "param_count": int(block.get("param_count") or 0),
        "expr_count": int(block.get("expr_count") or 0),
    }


# ---------------- 图元配方 → AEDT Draw（固定操作枚举） ----------------

def _native_affine_expr(offset_expr: str, b: float, scale_expr: str) -> str:
    """``offset_expr + b * scale_expr``，保持 arith1 可解析。

    ``scale_expr`` 是数值时把乘积折成一个常数项；``to_aedt`` 只给加法项补
    ``um``，留着 ``0.707 * 20`` 这种纯数字乘积会变成无量纲，弧点被 AEDT
    当成共线。变量半径才保留乘积形式。
    """
    if abs(b) < 5e-13:
        return offset_expr
    try:
        scale = float(scale_expr)
    except (TypeError, ValueError):
        scale = None
    if scale is not None:
        val = b * scale
        if abs(val) < 5e-13:
            return offset_expr
        sign = " + " if val > 0 else " - "
        return f"({offset_expr}){sign}{_native_fmt_num(abs(val))}"
    if abs(b - 1.0) < 5e-13:
        return f"({offset_expr}) + ({scale_expr})"
    if abs(b + 1.0) < 5e-13:
        return f"({offset_expr}) - ({scale_expr})"
    return f"({offset_expr}) + {_native_fmt_num(b)} * ({scale_expr})"


def _native_expr_str(value) -> str:
    """图元参数值 → arith1 表达式字符串；数值按 µm 常数格式化。"""
    return value if isinstance(value, str) else _native_fmt_num(float(value))


def _native_arc_points(prim: dict):
    """环形/扇形扇区 → ``(points, kinds)``，坐标仍是 arith1 表达式。

    环形扇区从 a1 处径向线的半径中点 M 起笔：首段必须是 Line（AEDT 对
    首段 Arc 不稳定，静态建面同样避免），随后内弧、a0 处径向线、外弧；
    ``close_surface`` 补 O(a1)→M。两段弧都保留，收口不会把弧收成弦。
    """
    cx, cy = (_native_expr_str(v) for v in prim["center"])
    ri, ro = prim["inner"], prim["outer"]
    a0 = math.radians(native_eval(prim["start_deg"], {}))
    sw = math.radians(native_eval(prim["sweep_deg"], {}))
    am = a0 + 0.5 * sw
    a1 = a0 + sw
    z = prim["z"]

    def pt(radius, ang):
        radius = _native_expr_str(radius)
        return [_native_affine_expr(cx, math.cos(ang), radius),
                _native_affine_expr(cy, math.sin(ang), radius),
                z]

    outer = [pt(ro, a0), pt(ro, am), pt(ro, a1)]
    inner_zero = abs(native_eval(ri, {})) < 5e-13
    if inner_zero:
        # 4 点：圆心 → 弧起点 → 弧中点 → 弧终点。最后一条直线由
        # close_surface 自动补回圆心；再列一段 Line 会缺一个点，pyaedt 拒建。
        return [[cx, cy, z]] + outer, ["Line", "Arc"]
    ri_v, ro_v = native_eval(ri, {}), native_eval(ro, {})
    inner = [pt(ri, a1), pt(ri, am), pt(ri, a0)]
    # 半径中点 M 落在 a1 径向线上；半径是数值时由 _native_affine_expr
    # 折成单个常数项，to_aedt 才会补 um。
    mid = pt(0.5 * (ri_v + ro_v), a1)
    pts = [mid] + inner + outer
    kinds = ["Line", "Arc", "Line", "Arc"]
    need = 1 + sum(2 if k == "Arc" else 1 for k in kinds)
    if len(pts) != need:
        raise NativeError(
            f"arc {prim.get('name')}: 点数 {len(pts)} != 1 + Σ(Line 1, Arc 2) "
            f"= {need}")
    return pts, kinds


def _native_build_primitive(hfss, recipe: dict, prim: dict,
                            name: str | None = None) -> str:
    """按固定枚举调 raw Draw；未知类型直接报错。

    ``circle`` 是 Flip 图元面专用（``CreateCircle``），不进入 native_sweep
    的固定操作枚举，``check_native`` 仍按原集合拒绝它。
    """
    typ = prim.get("type")
    if name is None:
        name = f"{recipe.get('name')}_{prim.get('name')}"
        if prim.get("name") == "plate":
            name = f"{recipe.get('name')}_plate"
    modeler = hfss.modeler
    if typ == "circle":
        # 静态整圆；参数是数值。``_create_circle_ring`` 内部走 raw
        # ``CreateCircle``（参数补 um），失败返回 None 由调用方中止，
        # 不静默折成折线。
        try:
            center = [float(prim["center"][0]), float(prim["center"][1])]
            radius = float(prim["r"])
            z = float(prim.get("z", 0.0))
        except (TypeError, ValueError, KeyError) as exc:
            raise NativeError(
                f"{recipe.get('name')}.{prim.get('name')}: circle 只支持静态数值参数"
            ) from exc
        made = _create_circle_ring(modeler, name,
                                   {"center": center, "radius": radius}, z)
        if not made:
            raise NativeError(
                f"{recipe.get('name')}.{prim.get('name')}: CreateCircle 失败")
        return made
    op = NATIVE_DRAW_OPS.get(typ)
    if op is None:
        raise NativeError(f"{recipe.get('name')}.{prim.get('name')}: "
                          f"unsupported op {typ!r}")
    if typ == "rectangle":
        return _raw_create_rectangle(
            modeler,
            [native_to_aedt(_native_expr_str(prim["origin"][0])),
             native_to_aedt(_native_expr_str(prim["origin"][1])),
             native_to_aedt(_native_expr_str(prim["z"]))],
            [native_to_aedt(_native_expr_str(prim["size"][0])),
             native_to_aedt(_native_expr_str(prim["size"][1]))],
            name)
    if typ == "box":
        return _raw_create_box(
            modeler,
            [native_to_aedt(_native_expr_str(prim["origin"][0])),
             native_to_aedt(_native_expr_str(prim["origin"][1])),
             native_to_aedt(_native_expr_str(prim["origin"][2]))],
            [native_to_aedt(_native_expr_str(prim["size"][0])),
             native_to_aedt(_native_expr_str(prim["size"][1])),
             native_to_aedt(_native_expr_str(prim["size"][2]))],
            name, prim.get("material"))
    if typ == "polyline":
        pts = [(native_to_aedt(_native_expr_str(p[0])),
                native_to_aedt(_native_expr_str(p[1])),
                native_to_aedt(_native_expr_str(prim["z"])))
               for p in prim.get("points") or []]
        made = modeler.create_polyline(pts, close_surface=bool(prim.get("closed", True)),
                                       cover_surface=True, name=name)
        return getattr(made, "name", name)
    if typ == "arc":
        pts, kinds = _native_arc_points(prim)
        # G1 已用 create_polyline 验证带单位的表达式顶点；弧段走同一入口。
        made = modeler.create_polyline(
            [tuple(native_to_aedt(v) for v in p) for p in pts],
            segment_type=kinds, cover_surface=True,
            close_surface=True, name=name)
        return getattr(made, "name", name)
    raise NativeError(f"unsupported op {typ!r}")


def _native_set_variable(hfss, name: str, value_um: float) -> None:
    """raw ChangeProperty 写本地变量；空设计先 NewProps，已有变量再 ChangedProps。

    先 ChangedProps 试探会在 Message Manager 留下
    ``Property 'arm_0' does not exist`` 的红错；新设计一律先建。
    """
    val = f"{_native_fmt_num(float(value_um))}um"
    tab = ["NAME:LocalVariableTab", ["NAME:PropServers", "LocalVariables"]]
    changed = ["NAME:AllTabs", tab + [
        ["NAME:ChangedProps", ["NAME:" + name, "Value:=", val]]]]
    created = ["NAME:AllTabs", tab + [
        ["NAME:NewProps", ["NAME:" + name, "PropType:=", "VariableProp",
                           "UserDef:=", True, "Value:=", val]]]]
    errors = []
    for label, arg in (("NewProps", created), ("ChangedProps", changed)):
        try:
            hfss.odesign.ChangeProperty(arg)
            return
        except Exception as exc:                        # noqa: BLE001
            errors.append(f"{label}: {type(exc).__name__}: {exc}")
    raise NativeError(f"native variable {name}: raw ChangeProperty failed "
                      + "; ".join(errors))


def _native_apply_variables(hfss, netlist: dict, allow_lc: bool = False) -> dict:
    """把网表 ``variables`` 写成 AEDT 本地变量；失败即停。"""
    prep = _apply_native_variables(netlist, allow_lc=allow_lc)
    if not prep.get("native"):
        return {}
    if not prep.get("ok"):
        raise NativeError("native variables check failed: "
                          + "; ".join(prep.get("errors") or [])[:8])
    for name, value in (prep.get("variables") or {}).items():
        _native_set_variable(hfss, name, value)
    return dict(prep.get("variables") or {})


def _native_instance_cs(hfss, inst: dict, z_um: float) -> str:
    """返回实例可用的相对 CS；缺才新建。切 WCS 由调用方的 ``_set_wcs`` 负责。

    不能先用 ``set_working_coordinate_system`` 试探：CS 不存在时 SetWCS 的
    gRPC 失败会把会话带坏，后续 ``GetChildNames`` / ``create_coordinate_system``
    也跟着失败。先做只读查询，再决定复用还是创建。
    """
    name = f"CS_{inst['name']}"
    try:
        raw = hfss.modeler.oeditor.GetChildNames("CoordinateSystems")
    except Exception as exc:                            # noqa: BLE001
        raise NativeError(f"native CS {name}: GetChildNames failed "
                          f"{type(exc).__name__}: {exc}") from exc
    if isinstance(raw, str):                            # 单个名字可能不包成序列
        raw = (raw,)
    if name in {str(n) for n in raw or ()}:
        return name
    return _instance_cs(hfss, inst, z_um)


def _native_build_recipe_group(hfss, rec: dict) -> str:
    """同一 recipe 的图元建完 unite 成一个对象，名字用 recipe 名。"""
    prims = rec.get("primitives") or []
    if not prims:
        raise NativeError(f"recipe {rec.get('name')}: primitives 为空")
    names = []
    for i, prim in enumerate(prims):
        name = rec["name"] if i == 0 else f"{rec['name']}__{prim.get('name') or i}"
        made = _native_build_primitive(hfss, rec, prim, name=name)
        if not made:
            raise NativeError(f"recipe {rec['name']}: 图元 "
                              f"{prim.get('name') or i} 未建出")
        names.append(made)
    if len(names) != len(prims):
        raise NativeError(f"recipe {rec['name']}: 图元数 {len(names)} != "
                          f"{len(prims)}")
    if len(names) == 1:
        return names[0]
    try:
        ok = hfss.modeler.unite(names)
    except Exception as exc:                            # noqa: BLE001
        raise NativeError(f"recipe {rec['name']}: unite 异常 "
                          f"{type(exc).__name__}: {exc}") from exc
    alive = set(_all_object_names(hfss))
    leftovers = [n for n in names[1:] if n in alive]
    if not ok or leftovers:
        raise NativeError(f"recipe {rec['name']}: unite 失败，"
                          f"残留 {leftovers[:3]}")
    if rec["name"] not in alive:
        raise NativeError(f"recipe {rec['name']}: unite 后 member 名不存在")
    print(f"[native] {rec['name']}: {len(names)} 个图元 unite 成 1 个对象",
          flush=True)
    return rec["name"]


def _native_build_bridge(hfss, rec: dict) -> list[str]:
    """按配方建顶板 + 桥墩，再走现有 DuplicateAlongLine；份数自检。"""
    prims = rec.get("primitives") or []
    if not prims:
        raise NativeError(f"bridge {rec.get('name')}: primitives 为空")
    names = []
    for prim in prims:
        name = f"{rec['name']}_{prim.get('name')}"
        made = _native_build_primitive(hfss, rec, prim, name=name)
        if not made:
            raise NativeError(f"bridge {rec.get('name')}: 图元 "
                              f"{prim.get('name')} 未建出")
        names.append(made)
    dup = rec.get("duplicate") or {}
    count = int(dup.get("count") or 0)
    if count <= 0:
        raise NativeError(f"bridge {rec.get('name')}: duplicate.count 必须为正")
    vec = [native_to_aedt(v) if isinstance(v, str) else f"{float(v):.12g}um"
           for v in dup.get("vector") or []]
    try:
        _duplicate_along_line(hfss.modeler, names, vec, count)
    except Exception as exc:                            # noqa: BLE001
        raise NativeError(f"bridge {rec.get('name')}: DuplicateAlongLine 失败 "
                          f"{type(exc).__name__}: {exc}") from exc
    prefix = f"{rec['name']}_plate"
    got = sum(1 for n in _all_object_names(hfss)
              if n == prefix or n.startswith(prefix + "_"))
    if got != count:
        raise NativeError(f"bridge {rec['name']}: 桥板 {got} != {count}")
    print(f"[native] {rec['name']}: {len(names)} 个图元 + "
          f"DuplicateAlongLine {count} 份", flush=True)
    return names


def _native_build_owner_recipes(hfss, recs, inst, metals, etches,
                                name_of) -> list[str]:
    """在当前实例 CS 里建该 owner 的全部 local 配方，并登记 subtract/unite 表。"""
    objects = []
    for rec in recs:
        obj = _native_build_recipe_group(hfss, rec)
        chip = rec.get("chip") or inst.get("chip")
        if rec.get("subtract"):
            etches.setdefault(chip, []).append(
                (obj, inst.get("etch_group") or f"etch_{chip}"))
        else:
            metals.setdefault(chip, []).append(obj)
        if rec.get("member"):
            name_of[rec["member"]] = obj
        objects.append(obj)
    return objects


def build_native_bridges(hfss, netlist: dict, with_bridges: bool = True) -> int:
    """按 ``frame=global`` 配方建臂桥并 DuplicateAlongLine，返回桥板份数。

    由渲染入口在 bridges 步调用，让 PEC 与桥面自检把原生桥板一起算。
    """
    if not with_bridges:
        return 0
    plates = 0
    for rec in native_bridge_recipes(netlist):
        _set_wcs(hfss, "Global")
        _native_build_bridge(hfss, rec)
        plates += int((rec.get("duplicate") or {}).get("count") or 0)
    _set_wcs(hfss, "Global")
    return plates


def build_native_recipes(hfss, netlist: dict, *, insts=None, metals=None,
                         etches=None, name_of=None, failures=None,
                         with_bridges: bool = True,
                         apply_variables: bool = True,
                         allow_lc: bool = False) -> dict:
    """把图元配方逐条画进 AEDT；失败即停，不回落成预计算 sheets。

    ``local`` 配方在实例相对 CS 里建，图元 unite 成 recipe 名（现有管线
    期望的对象名）；``global`` 配方（桥）在 Global 建并 DuplicateAlongLine。
    ``render_netlist`` 按实例顺序逐条调用本文件的 local 辅助函数；本函数
    保留给一次性构建与测试。返回 ``{"objects": [...], "bridge_plates": N,
    "variables": {...}}``。
    """
    block = netlist.get("native_sweep")
    if not block:
        raise NativeError("build_native_recipes: 网表没有 native_sweep")
    errs = check_native(netlist, allow_lc=allow_lc)
    if errs:
        raise NativeError("native_sweep check failed: " + "; ".join(errs[:8]))
    variables = (_native_apply_variables(hfss, netlist, allow_lc=allow_lc)
                 if apply_variables else {})
    insts = dict(insts or {i["name"]: i for i in netlist.get("instances") or []})
    metals = metals if metals is not None else {}
    etches = etches if etches is not None else {}
    name_of = name_of if name_of is not None else {}
    objects: list[str] = []

    for owner, recs in native_local_recipe_map(netlist).items():
        inst = insts.get(owner)
        if inst is None:
            raise NativeError(f"native recipe: owner {owner!r} 不在 instances")
        z = float(inst.get("z_um", 0.0))
        _set_wcs(hfss, _native_instance_cs(hfss, inst, z))
        objects.extend(_native_build_owner_recipes(
            hfss, recs, inst, metals, etches, name_of))
        _set_wcs(hfss, "Global")

    bridge_plates = build_native_bridges(hfss, netlist, with_bridges)
    return {"objects": objects, "bridge_plates": bridge_plates,
            "variables": variables}



# ---------------- replica_groups：模板 + DuplicateAlongLine ----------------
# 与 exporters/netlist.py 的同名校验保持一份独立实现：本文件要能单文件
# 拷到建模机运行，不能 import Qaotu。

REPLICA_TOL_UM = 1e-6


def _replica_hash(obj) -> str:
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _as_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _replica_contract(data: dict) -> list[str]:
    """replica_groups 只在出现时校验；缺省走原始逐实例路径。"""
    block = data.get("replica_groups")
    if block is None:
        return []
    if not isinstance(block, list):
        return ["replica_groups 须是组列表"]
    inst = {str(i.get("name")): i for i in data.get("instances") or []}
    bad: list[str] = []
    claimed: set[str] = set()
    group_names: set[str] = set()
    for g in block:
        if not isinstance(g, dict):
            bad.append("replica_groups 组不是对象")
            continue
        gid = str(g.get("group") or "?")
        if gid in group_names:
            bad.append(f"replica {gid}: 组名重复")
        group_names.add(gid)
        template = g.get("template")
        members = g.get("members")
        if not template or str(template) not in inst:
            bad.append(f"replica {gid}: 模板 {template!r} 不在 instances")
            continue
        template = str(template)
        if not isinstance(members, list) or len(members) < 2:
            bad.append(f"replica {gid}: members 至少 2 个")
            continue
        members = [str(m) for m in members]
        if len(set(members)) != len(members):
            bad.append(f"replica {gid}: members 有重复")
        if template not in members:
            bad.append(f"replica {gid}: members 不含模板")
        if members[0] != template:
            bad.append(f"replica {gid}: template 须是 +x 排序后的第一个成员")
        overlap = claimed & set(members)
        if overlap:
            bad.append(f"replica {gid}: 成员已在其他组 {sorted(overlap)[:3]}")
        claimed |= set(members)
        pitch = g.get("pitch_um")
        if not isinstance(pitch, list) or len(pitch) != 3:
            bad.append(f"replica {gid}: pitch_um 须是 [dx,dy,dz]")
            continue
        dx, dy, dz = (_as_float(v) for v in pitch)
        if dx is None or dy is None or dz is None:
            bad.append(f"replica {gid}: pitch_um 不是数字")
            continue
        if dx <= REPLICA_TOL_UM:
            bad.append(f"replica {gid}: pitch dx 须 > 0")
        if abs(dy) > REPLICA_TOL_UM or abs(dz) > REPLICA_TOL_UM:
            bad.append(f"replica {gid}: 只沿 +x 复制，pitch dy/dz 须为 0")
        base = inst[template]
        base_hash = _replica_hash(base.get("local_contours") or [])
        seg_hash = _replica_hash(base.get("segments") or [])
        prim_hash = _replica_hash(base.get("metal_primitives") or [])
        bx, by = (float(base.get("pos_x_um", 0.0)),
                  float(base.get("pos_y_um", 0.0)))
        bz = _as_float(base.get("z_um", 0.0))
        bang = _as_float(base.get("orientation_deg", 0.0))
        for idx, m in enumerate(members):
            if m not in inst:
                bad.append(f"replica {gid}: 成员 {m} 不在 instances")
                continue
            mi = inst[m]
            if (str(mi.get("kind")) != str(base.get("kind"))
                    or str(mi.get("chip")) != str(base.get("chip"))):
                bad.append(f"replica {gid}: {m} 的 kind/chip 与模板不同")
            if _replica_hash(mi.get("local_contours") or []) != base_hash:
                bad.append(f"replica {gid}: {m} 的 local_contours 与模板不同")
            if _replica_hash(mi.get("segments") or []) != seg_hash:
                bad.append(f"replica {gid}: {m} 的 segments 与模板不同")
            if _replica_hash(mi.get("metal_primitives") or []) != prim_hash:
                bad.append(f"replica {gid}: {m} 的 metal_primitives 与模板不同")
            z = _as_float(mi.get("z_um", 0.0))
            ang = _as_float(mi.get("orientation_deg", 0.0))
            if z is None or bz is None or abs(z - bz) > REPLICA_TOL_UM:
                bad.append(f"replica {gid}: {m} 的 z_um 与模板不同")
            if ang is None or bang is None or abs(ang - bang) > REPLICA_TOL_UM:
                bad.append(f"replica {gid}: {m} 的 orientation_deg 与模板不同")
            ex, ey = bx + idx * dx, by + idx * dy
            mx, my = (float(mi.get("pos_x_um", 0.0)),
                      float(mi.get("pos_y_um", 0.0)))
            if (abs(mx - ex) > REPLICA_TOL_UM
                    or abs(my - ey) > REPLICA_TOL_UM):
                bad.append(f"replica {gid}: {m} 的帧差 != {idx}*pitch")
    return bad


def replica_plan(netlist: dict) -> dict:
    """replica_groups → 渲染计划：非模板成员跳建，模板建完再复制。

    返回 ``{"groups": [...], "skip": set(非模板成员), "by_template": {...}}``。
    结构合法性由 ``check_netlist`` 里的 ``_replica_contract`` 先保证。
    """
    groups = []
    skip: set[str] = set()
    by_template: dict[str, dict] = {}
    for g in netlist.get("replica_groups") or []:
        if not isinstance(g, dict):
            continue
        template = str(g.get("template") or "")
        members = [str(m) for m in g.get("members") or []]
        if not template or template not in members:
            continue
        pitch = [float(v) for v in (g.get("pitch_um") or [0.0, 0.0, 0.0])]
        grp = {"group": str(g.get("group") or template),
               "template": template, "members": members, "pitch_um": pitch}
        groups.append(grp)
        by_template[template] = grp
        skip.update(m for m in members if m != template)
    return {"groups": groups, "skip": skip, "by_template": by_template}


def collapse_pseudo_edges(rings, threshold_um, keep_min_edge_um):
    """布尔前伪边塌缩。短于 threshold 的边被去掉；不得删 >= keep_min 的边。

    顺序扫描，默认删短边的后一个端点；但「锚点」（另一侧邻边 >= keep_min 的顶点，
    即真实直边的端点 / 弧与直边的切点）永不删除，此时改删短边另一端的弧离散点。
    这样直边端点不随遍历方向/起点漂移（否则切点被删、直边斜掉 ~0.04 µm）。
    短边两端都是锚点说明它夹在两条真实直边之间，属真实几何，报错中止。
    失败则抛错中止，不静默改几何交差。
    """
    threshold_um = float(threshold_um)
    keep_min_edge_um = float(keep_min_edge_um)
    if threshold_um >= keep_min_edge_um - 1e-15:
        raise ValueError(
            f"hygiene abort: collapse threshold {threshold_um} µm would delete "
            f"protected edges (>= {keep_min_edge_um} µm, e.g. 23° short edges)")
    if not rings:
        return []
    thr = threshold_um - 1e-15
    keep = keep_min_edge_um - 1e-15

    def _len(a, b):
        return ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5

    def _both_anchor(a, b):
        raise ValueError(
            f"hygiene abort: short edge {tuple(a)}→{tuple(b)} between two real edges "
            f"(>= {keep_min_edge_um} µm) is real geometry, not a pseudo edge")

    out = []
    for ring in rings:
        pts = [tuple(p) for p in ring]
        closed = len(pts) >= 2 and pts[0] == pts[-1]
        body = list(pts[:-1] if closed else pts)
        changed = True
        guard = 0
        while changed:
            guard += 1
            if guard > 100000:
                raise ValueError("hygiene abort: collapse did not terminate")
            changed = False
            n = len(body)
            if n < 3:
                raise ValueError("hygiene abort: ring collapsed below 3 vertices")
            kept = [body[0]]
            # kept[-1] 是锚点 ⇔ 它进入 kept 时左邻边 >= keep（或开链起点）
            anchor = [not closed or _len(body[-1], body[0]) >= keep]
            for k in range(1, n):
                p = body[k]
                a = kept[-1]
                L = _len(a, p)
                if L < thr:
                    if L >= keep:
                        raise ValueError(
                            "hygiene abort: would delete a protected edge")
                    nxt = body[k + 1] if k + 1 < n else (body[0] if closed else None)
                    p_anchor = nxt is None or _len(p, nxt) >= keep
                    if p_anchor:
                        if anchor[-1]:
                            _both_anchor(a, p)
                        kept[-1] = p          # 删弧离散点 a，留切点 p
                        anchor[-1] = True
                    changed = True
                    continue
                kept.append(p)
                anchor.append(L >= keep)
            if closed and len(kept) >= 2:
                L = _len(kept[-1], kept[0])
                if 0 < L < thr:
                    if L >= keep:
                        raise ValueError(
                            "hygiene abort: would delete a protected edge")
                    last_anchor = len(kept) >= 2 and _len(kept[-2], kept[-1]) >= keep
                    first_anchor = _len(kept[0], kept[1]) >= keep
                    if last_anchor and first_anchor:
                        _both_anchor(kept[-1], kept[0])
                    if last_anchor:
                        kept.pop(0)
                    else:
                        kept.pop()
                    changed = True
            if len(kept) < 3:
                raise ValueError("hygiene abort: ring collapsed below 3 vertices")
            body = kept
        if closed:
            body = body + [body[0]]
        out.append(body)
    return out


def legacy_primary_merge_group(merge: list):
    """旧网表没有 ``primary`` 标记时按组名/成员找主金属组。"""
    return next((g for g in merge if "stub" in str(g).lower()
                 or g.get("name") == "pf_metal"), None)


def render_plan(data: dict, with_airbox: bool = False, cfg: dict | None = None) -> dict:
    """构造式渲染的 dry-run 计划，不启动 AEDT，不依赖绝对 fillet_targets。"""
    if not is_netlist(data):
        raise ValueError("render_plan expects a clean netlist")
    splice = data.get("splice") or {}
    fillet = splice.get("fillet") or {}
    classes = (splice.get("fillet_feature_classes")
               or fillet.get("classes") or [])
    exclude = (fillet.get("exclude")
               or splice.get("already_radiused")
               or ["already_radiused"])
    merge = splice.get("merge_groups") or []
    pf_group = next((g for g in merge if g.get("primary")), None)
    if pf_group is None:
        pf_group = legacy_primary_merge_group(merge)
    unite_order = (
        (pf_group or {}).get("members")
        or (pf_group or {}).get("order")
        or splice.get("merge_order")
        or splice.get("unite_order")
        or ["stub1", "stub2", "stub3", "stub4", "bus", "ground_C_chip"]
    )
    hyg = data.get("hygiene") or splice.get("hygiene") or {}
    threshold = hyg.get("threshold_um")
    keep = hyg.get("keep_min_edge_um")
    radius = fillet.get("radius_um") or 1.5
    bridges = data.get("bridges") or {}
    seeds = bridges.get("seeds") or bridges.get("runs") or []
    native_build = bool((cfg or {}).get("native_build") and data.get("native_sweep"))
    native_step = None
    native_plates = 0
    if native_build:
        covered = native_covered_bridge_segments(data)
        seeds = [s for s in seeds
                 if str(s.get("segment") or s.get("group")) not in covered]
        local_recs = native_local_recipes(data)
        bridge_recs = native_bridge_recipes(data)
        recs = local_recs + bridge_recs
        native_plates = native_bridge_plate_count(
            data, with_bridges=bool((cfg or {}).get("with_bridges", True)))
        variables = {}
        try:
            official, incidental = _native_vars(data)
            variables.update(incidental)
            variables.update(official)
        except NativeError:
            pass
        native_step = {
            "op": "native_build",
            "method": "primitive_recipe",
            "recipes": len(recs),
            "primitives": sum(len(r.get("primitives") or []) for r in recs),
            "local_recipes": len(local_recs),
            "bridge_recipes": len(bridge_recs),
            "variables": {k: f"{v:g}um" for k, v in sorted(variables.items())},
            "bridge_plates": native_plates,
            "note": "local 配方在各自实例位置就地建；global 桥配方在 bridges 步建；"
                    "之后仍 subtract → unite → fillet → PEC",
        }
    cbit_plan = cbit_etch_recipe_plan(
        data, enabled=bool((cfg or {}).get("cbit_etch_primitives",
                                 CONFIG["cbit_etch_primitives"])),
        raw_etch=bool((cfg or {}).get("raw_etch")))
    cbit_step = None
    if cbit_plan["use"]:
        cbit_step = {
            "op": "cbit_etch_primitives",
            "method": "single_closed_contour",
            "instances": len(cbit_plan["instances"]),
            "primitives": len(cbit_plan["instances"]),
            "etch_group": cbit_plan["group"],
            "max_deviation_um": cbit_plan["max_deviation_um"],
            "feature_delta_um": cbit_plan["feature_delta_um"],
            "note": "每颗 Cbit 把圆（真弧）+ 2 矩形边界合成 1 条闭合 polyline，"
                    "在实例 CS 建 1 张 subtract 面（不 unite）；验收或建面失败"
                    "整组回退合并轮廓",
        }
    pad_plan = cbit_pad_recipe_plan(
        data, enabled=bool((cfg or {}).get("cbit_pad_primitives",
                                 CONFIG["cbit_pad_primitives"])))
    pad_step = None
    if pad_plan["use"]:
        pad_step = {
            "op": "cbit_pad_primitives",
            "method": "circle_rounded_rectangles_fillet_corners",
            "instances": len(pad_plan["instances"]),
            "primitives": sum(len(it["prims"]) for it in pad_plan["instances"]),
            "max_deviation_um": pad_plan["max_deviation_um"],
            "note": "每颗 Cbit 金属 pad 1 圆 + 2 矩形 + 6 凹角补片在实例 CS "
                    "建、unite 成 pad_<inst>，进 metals 并保留 cbit_pad_ground "
                    "成员名；验收或建面失败整组回退 pad 轮廓",
        }
    steps = [
        {"op": "construct_segments",
         "method": "constructive",
         "geometry_method": "centerline",
         "note": "相对坐标系 + 中心线 + 线宽/缝宽 + 源层转弯半径，不是只吃烤熟 polyline"},
        {"op": "hygiene",
         "method": "preboolean_collapse",
         "when": "pre_boolean",
         "threshold_um": threshold,
         "keep_min_edge_um": keep},
        {"op": "subtract_etches",
         "note": "减负片"},
        {"op": "unite",
         "order": unite_order,
         "sequence": "stub_then_bus_then_ground",
         "pairwise": True,
         "pairwise_groups": [g.get("name") for g in merge if g.get("pairwise_unite")],
         "not_united": [g.get("name") for g in merge
                        if "unite_with" in g and g.get("unite_with") is None],
         "description": "支节 → 总线 → 地；谐振器短接端 trace → 地（res_short_ground）"},
        {"op": "fillet",
         "method": "feature_class",
         "radius_um": radius,
         "classes": classes,
         "exclude": exclude,
         "note": "unite 之后沿边 1.5 µm，选边不依赖绝对坐标点列"},
        {"op": "ports",
         "method": "formula_after_fillet"},
        {"op": "bridges",
         "method": "seed_and_duplicate_along_line",
         "DuplicateAlongLine": True,
         "seeds": len(seeds),
         "native_recipes": len(native_bridge_recipes(data)) if native_build else 0,
         "native_plates": native_plates,
         "note": "每段种子桥按座数 DuplicateAlongLine，不按绝对点逐座建；"
                 "native 桥配方也在本步建，与静态桥一起赋 PEC、一起自检"},
    ]
    if native_step is not None:
        # 图元配方在 subtract 之前建；默认路径不插入该步。
        steps.insert(2, native_step)
    flip_faces = [face for inst in data.get("instances") or []
                  for face in (inst.get("metal_primitives") or [])]
    flip_step = None
    if flip_faces:
        flip_step = {
            "op": "flip_metal_primitives",
            "method": "primitive_recipe",
            "faces": len(flip_faces),
            "primitives": sum(len(f.get("primitives") or [])
                              for f in flip_faces),
            "fillet_points": sum(len(f.get("fillet_points") or [])
                                 for f in flip_faces),
            "unite_per_face": True,
            "fillet": "after_unite_on_face",
            "note": "Q_pad / C1_x 用 circle+arc+polyline 建面并逐面 unite；"
                    "1.5 µm 圆角在 unite 之后按声明的 fillet_points 后倒角",
        }
        idx = next(i for i, s in enumerate(steps)
                   if s.get("op") == "subtract_etches")
        steps.insert(idx, flip_step)
    if cbit_step is not None:
        # Cbit 图元也在 subtract 之前建；与 native 同时开启时排在 native 之后。
        idx = next(i for i, s in enumerate(steps)
                   if s.get("op") == "subtract_etches")
        steps.insert(idx, cbit_step)
    if pad_step is not None:
        idx = next(i for i, s in enumerate(steps)
                   if s.get("op") == "subtract_etches")
        steps.insert(idx, pad_step)
    bridge_step = next(s for s in steps if s.get("op") == "bridges")
    if not native_build:
        # 默认计划保持原样：不出现 native 键，note 也不提 native。
        bridge_step.pop("native_recipes", None)
        bridge_step.pop("native_plates", None)
        bridge_step["note"] = "每段种子桥按座数 DuplicateAlongLine，不按绝对点逐座建"
    by_op = {s.get("op"): s for s in steps}
    merged_groups = merged_etch_groups(data)
    _, merged_plan, _, _ = merged_etch_plan(
        data, raw_etch=bool((cfg or {}).get("raw_etch")))
    circle_sheets = [s for s in merged_plan if s.get("circle")]
    result = {
        "steps": steps,
        "geometry": {"method": "constructive", "uses_segments": True},
        "geometry_method": "constructive",
        "uses_segments": True,
        "hygiene": by_op.get("hygiene"),
        "fillet": by_op.get("fillet"),
        "already_radiused_excluded": exclude,
        "fillet_exclude": exclude,
        "bridges": by_op.get("bridges"),
        "merge_groups": merge,
        "merged_etch": {
            "mode": "prefer_merged" if merged_groups else "raw",
            "groups": len(merged_groups),
            "surfaces": (sum(len(g.get("merged_surfaces") or [])
                             for g in merged_groups if g.get("status") == "ok")
                         - (len(cbit_plan["instances"]) if cbit_step else 0)),
            "circles": len(circle_sheets),
            "circle_sheets": [{"name": s["name"],
                               "center": s["circle"]["center"],
                               "radius_um": s["circle"]["radius"],
                               "fit_max_dev_um": s["circle"]["fit_max_dev_um"],
                               "points": s["circle"]["points"]}
                              for s in circle_sheets],
            "raw_etch_fallback": "--raw-etch",
        },
        "with_airbox": with_airbox,
    }
    if native_step is not None:
        result["native_build"] = native_step
    if flip_step is not None:
        result["flip_primitives"] = flip_step
    if cbit_step is not None:
        result["cbit_etch"] = cbit_step
        result["merged_etch"]["cbit_recipe_instances"] = len(
            cbit_plan["instances"])
    if pad_step is not None:
        result["cbit_pad"] = pad_step
        result["merged_etch"]["cbit_pad_recipe_instances"] = len(
            pad_plan["instances"])
    return result


def plan_netlist(data):
    """不连 AEDT 的构造式渲染计划（步骤 1 hook）。"""
    rp = render_plan(data)
    fillet = dict(rp.get("fillet") or {})
    fillet.setdefault("mode", "feature_classes")
    hy = dict(rp.get("hygiene") or {})
    hy.setdefault("mode", "preboolean_collapse")
    if "pre_boolean" in str(hy.get("when") or ""):
        hy["when"] = "before_boolean"
    else:
        hy.setdefault("when", "before_boolean")
    br = dict(rp.get("bridges") or {})
    br.setdefault("mode", "seed_duplicate_along_line")
    return {
        "geometry_mode": "constructive",
        "order": [s.get("op") for s in rp.get("steps") or []],
        "steps": rp.get("steps"),
        "merge_groups": rp.get("merge_groups"),
        "fillet": fillet,
        "bridges": br,
        "hygiene": hy,
        "merged_etch": rp.get("merged_etch"),
        "already_radiused_excluded": rp.get("already_radiused_excluded"),
    }


# 新建图元挂在哪个坐标系上。render_netlist 在实例相对坐标系里画图时临时改成该 CS，
# 保证 PartCoordinateSystem 与当前工作坐标系一致；其余路径始终是 Global。
_PART_CS = "Global"


def _object_attributes(name=None, material=None, flags=""):

    """只负责创建时的显示属性和介质默认值，不把 Sheet 的 PEC 边界伪装成材料。"""
    name = name or "pyaedt_sheet"
    _rgb, _tr = _color_for(name)
    # 负片默认保持 model sheet + 10 µm 长度网格（etch_model_and_mesh）；
    # 只有 --gap-nonmodel 时才设 non-model（etch_nonmodel_and_mesh）。
    # 所以这里 flags 保持默认空值。
    m = (material or "").strip()
    if not m or m.lower() == "vacuum":
        if name.startswith(("Base_Silicon", "Flip_Silicon")):
            m = SUB_MATERIAL
        else:
            m = "vacuum"
    _is_pec_solid = m.lower() == "pec"
    return ["NAME:Attributes", "Name:=", name, "Flags:=", flags,
            "Color:=", "(%d %d %d)" % _rgb, "Transparency:=", _tr,
            "PartCoordinateSystem:=", _PART_CS, "SolveInside:=", not _is_pec_solid,
            "MaterialValue:=", '"%s"' % m, "UDMId:=", "",
            "SurfaceMaterialValue:=", '"Steel-oxidised-surface"',
            "ShellElement:=", False, "ShellElementThickness:=", "0mm",
            "IsMaterialEditable:=", True, "UseMaterialAppearance:=", False,
            "IsLightweight:=", False]

def _patch_material_check(modeler):
    """gRPC 下的两个必需 patch（**必须类级**，实例级对 create_rectangle 无效）：

    1. ``GeometryModeler._check_material``：否则每次建图元都走 GetVariables
       （gRPC 不支持）
    2. ``GeometryModeler._default_object_attributes``：材料/颜色/SolveInside 在
       **创建时**写进属性记录（照参考 hfss_purcell_bridge_param._attrs 的做法）

    pyaedt 1.x 里类名从 ``Primitives`` 改成了 ``GeometryModeler``
    （``Primitives3D``/``Primitives2D`` 继承它），所以不再 hardcode 导入，
    直接沿 ``type(modeler).__mro__`` 找持有这两个方法的类。
    """
    def _no_check(material=None, defaultmaterial='"vacuum"', *a, **k):
        return (material if material else defaultmaterial, False)

    # 类方法必须带 self；实例属性则不能带（Python 绑定规则不同）。
    def _no_check_cls(self, material=None, default_material='"vacuum"', *a, **k):
        return _no_check(material, default_material)

    def _attrs_cls(self, name=None, material=None, flags=""):
        return _object_attributes(name, material, flags)

    patched = []
    for cls in type(modeler).__mro__:
        if cls is object:
            continue
        if (hasattr(cls, "_check_material")
                or hasattr(cls, "_default_object_attributes")):
            try:
                cls._check_material = _no_check_cls
                cls._default_object_attributes = _attrs_cls
                patched.append(f"{cls.__module__}.{cls.__name__}")
            except Exception as exc:                    # noqa: BLE001
                print(f"[patch] {cls.__name__} 失败 {type(exc).__name__}: {exc}")
    if patched:
        print("[patch] 类级 patch: " + ", ".join(patched), flush=True)
        return

    # 老版本/特殊包装：退回实例级（对 create_rectangle 可能不生效）
    ok1 = ok2 = False
    try:
        modeler._check_material = _no_check
        ok1 = True
    except Exception:                                   # noqa: BLE001
        pass
    try:
        modeler._default_object_attributes = _object_attributes
        ok2 = True
    except Exception:                                   # noqa: BLE001
        pass
    print(f"[patch] 实例级 patch: _check_material={'OK' if ok1 else '失败'}  "
          f"_default_object_attributes={'OK' if ok2 else '失败'}")


def _dedupe(rings, tol=1e-9):
    """去掉连续重复点（含闭合点），Parasolid 会拒绝退化边。"""
    out = []
    for ring in rings:
        clean = []
        for p in ring:
            if not clean or abs(p[0] - clean[-1][0]) > tol or abs(p[1] - clean[-1][1]) > tol:
                clean.append([p[0], p[1]])
        if len(clean) > 1 and abs(clean[0][0] - clean[-1][0]) <= tol and abs(clean[0][1] - clean[-1][1]) <= tol:
            clean.pop()
        out.append(clean)
    return out


def _tame_logging(verbose: bool = False) -> None:
    """关掉 pyaedt 的 INFO 刷屏。每条日志都要走一遍 logger + 文件写入，
    几百个图元下来很可观；出问题时用 --verbose 再打开。"""
    import logging
    lvl = logging.INFO if verbose else logging.WARNING
    for name in ("pyaedt", "ansys.aedt.core", "pyedb"):
        logging.getLogger(name).setLevel(lvl)


def _import_hfss():
    """pyaedt 新旧命名空间：1.x 是 ansys.aedt.core，0.2x/0.9 是 pyaedt。"""
    try:
        import ansys.aedt.core as ac
    except ModuleNotFoundError:
        import pyaedt as ac
    return ac.Hfss, ac


def connect(cfg: dict):
    Hfss, ac = _import_hfss()

    Path(cfg["project_dir"]).mkdir(parents=True, exist_ok=True)
    proj = str(Path(cfg["project_dir"]) / (cfg["project"] + ".aedt"))
    kwargs = dict(project=proj, design=cfg["design"],
                  solution_type=cfg["solution_type"], version=cfg["aedt_version"],
                  non_graphical=cfg["non_graphical"], new_desktop=cfg["new_desktop"])
    if cfg.get("machine"):
        kwargs.update(machine=cfg["machine"], port=cfg["port"])
    print(f"[connect] 正在连接 AEDT：{proj} / {cfg['design']} ...", flush=True)
    try:
        hfss = Hfss(**kwargs)
    except RuntimeError as exc:
        if "lock" in str(exc).lower() and cfg.get("non_graphical") and cfg.get("reuse_project"):
            # 无界面 + 复用工程：该工程可能正开在用户的带界面 AEDT 里，不拆它的锁
            raise RuntimeError(f"工程 {proj} 被锁（可能正在带界面 AEDT 中打开）；无界面 + "
                               "--reuse-project 不做 remove_lock 重试。请先在 GUI 里关闭该工程，"
                               "或去掉 --reuse-project 用新工程名。") from exc
        if "lock" in str(exc).lower():
            print("[connect] project locked, retry with remove_lock", flush=True)
            hfss = Hfss(remove_lock=True, **kwargs)
        else:
            raise
    _tame_logging(bool(cfg.get("verbose")))
    hfss.modeler.model_units = cfg["model_units"]
    _patch_material_check(hfss.modeler)
    print(f"[connect] {hfss.project_name} / {hfss.design_name} "
          f"units={cfg['model_units']}  pyaedt={getattr(ac, '__version__', '?')}  "
          f"aedt={cfg['aedt_version']}", flush=True)
    return hfss


def _ring_points_and_arcs(ring):
    """ring 可以是点列（回退），也可以是带弧的 dict：{'points', 'arc_segments'}。"""
    if isinstance(ring, dict):
        points = ring.get("points") or ring.get("exterior") or []
        arcs = ring.get("arc_segments")
        return points, arcs
    return ring, None


def add_sheet(modeler, name: str, rings: list, z_um: float, circle=None):
    """一次创建外环和全部内孔，再执行一次批量 subtract。

    每个 ring 可以是点列，也可以是 ``{"points": [...], "arc_segments": [...]}``。
    ``circle``（``circle_ring_fit`` 的返回值）只在整环确认是整圆时传入：
    优先用 raw ``CreateCircle`` 建面；失败回退原生弧，再回退点列。
    同一张 sheet 的外环和孔可以各自有/没有弧。
    """
    norm = [_ring_points_and_arcs(r) for r in rings]
    if not norm or len(norm[0][0]) < 3:
        print(f"[warn] invalid outer ring: {name}")
        return None

    def _make_ring(points, arcs, obj_name, circle_fit=None):
        if circle_fit:
            made = _create_circle_ring(modeler, obj_name, circle_fit, z_um)
            if made is not None:
                return made
        if arcs:
            made = _create_arc_ring(modeler, obj_name, arcs, z_um)
            if made is not None:
                return made
            print(f"[arc] {obj_name}: 弧段建面失败，回退折线")
        # _dedupe 收的是"一组环"，这里只有单个环，包一层再取回（否则把点当环，报 float 不可下标）
        clean = _dedupe([points])[0]
        if len(clean) < 3:
            print(f"[warn] degenerate ring: {obj_name}")
            return None
        pts = [(x, y, z_um) for x, y in clean]
        return modeler.create_polyline(
            pts, close_surface=True, cover_surface=True, name=obj_name)

    outer = _make_ring(norm[0][0], norm[0][1], name, circle)
    if not outer:
        print(f"[warn] sheet NOT created: {name}")
        return None
    made = getattr(outer, "name", outer)

    # 内孔集中创建，最后只调用一次布尔减法，避免每个孔都触发一次 AEDT 操作。
    holes = []
    for i, (ring_pts, ring_arcs) in enumerate(norm[1:]):
        hobj = _make_ring(ring_pts, ring_arcs, f"{name}_h{i}")
        if not hobj:
            # 少一个孔就是错几何：整张面不要，也不留未赋 PEC 的孤儿孔。
            print(f"[warn] hole {i} failed: {name} -> sheet dropped")
            _delete_quietly(modeler, holes + [made])
            return None
        holes.append(getattr(hobj, "name", hobj))
    if holes:
        ok = False
        try:
            modeler.subtract(made, holes, keep_originals=False)
            ok = True
        except TypeError:
            try:
                modeler.subtract(made, holes)
                ok = True
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] batched hole subtract failed ({type(exc).__name__}): {name}")
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] batched hole subtract failed ({type(exc).__name__}): {name}")
        if not ok:
            # 孔没减成，面就带着实心孔；删掉整张面并让调用方记 failure。
            _delete_quietly(modeler, holes + [made])
            return None
    return made


def _delete_quietly(modeler, names) -> None:
    """尽力删除一组对象；对象已被布尔消耗或不存在时忽略。"""
    names = [n for n in names if n]
    if not names:
        return
    try:
        modeler.delete(names)
    except Exception:                                   # noqa: BLE001
        pass




def _arc_mid(s):
    """弧的中点（用于 AEDT 弧段的三点定义）。"""
    import math
    a0, a1, ccw = s["a0"], s["a1"], s["ccw"]
    d = a1 - a0
    if ccw:
        while d <= 0:
            d += 2 * math.pi
    else:
        while d >= 0:
            d -= 2 * math.pi
    a = a0 + 0.5 * d
    return [s["c"][0] + s["r"] * math.cos(a), s["c"][1] + s["r"] * math.sin(a)], d


def _segments_pts(segs, z_um):
    """段列表（``kind`` 或 ``type``）→ (pts, kinds)，供 create_polyline 使用。

    依据 PyAEDT create_polyline：segment_type 逐段；"Arc" 消耗 3 个点
    （起点/中点/终点），其余段消耗 2 个点。close_surface=True 自动闭合，
    不重复首点。列表尽量以直线开头（AEDT 对首段是 Arc 不稳定）。
    """
    segs = list(segs)

    def _kind(sg):
        return sg.get("kind") or sg.get("type")

    if segs and _kind(segs[0]) != "line" and any(_kind(sg) == "line" for sg in segs):
        k = next(i for i, sg in enumerate(segs) if _kind(sg) == "line")
        segs = segs[k:] + segs[:k]
    pts, kinds = [], []
    for k, sg in enumerate(segs):
        if _kind(sg) == "line":
            if k == 0:
                pts.append([sg["p0"][0], sg["p0"][1], z_um])
            pts.append([sg["p1"][0], sg["p1"][1], z_um])
            kinds.append("Line")
        else:
            mid, _sweep = _arc_mid(sg)
            start = [sg["c"][0] + sg["r"] * math.cos(sg["a0"]),
                     sg["c"][1] + sg["r"] * math.sin(sg["a0"])]
            end = [sg["c"][0] + sg["r"] * math.cos(sg["a1"]),
                   sg["c"][1] + sg["r"] * math.sin(sg["a1"])]
            if k == 0:
                pts.append([start[0], start[1], z_um])
            pts.append([mid[0], mid[1], z_um])
            pts.append([end[0], end[1], z_um])
            kinds.append("Arc")
    # 收口：最后一段终点回到起点时整段丢掉（弧段占 2 个点，不能只 pop 一个）。
    if len(pts) > 1 and abs(pts[-1][0] - pts[0][0]) < 1e-6 \
            and abs(pts[-1][1] - pts[0][1]) < 1e-6:
        last = kinds.pop()
        if last == "Arc":
            pts.pop()
            pts.pop()
        else:
            pts.pop()
    return pts, kinds


def _ensure_line_ends(segs):
    """把段列表旋转/切分成「首段、末段都是直线」，供 close_surface 收口。

    ``_segments_pts`` 依赖 close_surface 补上最后一段直线；若末段是弧，
    收口会变成弦，几何改变。没有相邻直线时，把一条直线在中点切成两段
    （几何完全一致），让两半分别作首末段。没有任何直线时返回 None（回退折线）。
    """
    segs = list(segs)

    def _kind(sg):
        return sg.get("kind") or sg.get("type")

    kinds = [_kind(sg) for sg in segs]
    n = len(segs)
    if not any(k == "line" for k in kinds):
        return None
    for i in range(n):
        if kinds[i] == "line" and kinds[(i - 1) % n] == "line":
            return segs[i:] + segs[:i]
    li = next(i for i, k in enumerate(kinds) if k == "line")
    s = segs[li]
    mid = [(s["p0"][0] + s["p1"][0]) / 2.0,
           (s["p0"][1] + s["p1"][1]) / 2.0]
    a = {"kind": "line", "p0": list(s["p0"]), "p1": mid}
    b = {"kind": "line", "p0": mid, "p1": list(s["p1"])}
    new = segs[:li] + [a, b] + segs[li + 1:]
    k = li + 1
    return new[k:] + new[:k]


def _create_circle_ring(modeler, name, circle, z_um):
    """raw ``CreateCircle`` 建整圆面；失败删半成品并返回 None（由调用方回退）。"""
    try:
        made = _raw_create_circle(modeler, circle["center"], circle["radius"],
                                  z_um, name)
    except Exception as exc:                            # noqa: BLE001
        print(f"[circle] {name}: CreateCircle 失败 ({type(exc).__name__}: {exc})，"
              "回退弧/折线")
        try:
            if name in list(modeler.object_names):
                modeler.delete([name])
        except Exception:                               # noqa: BLE001
            pass
        return None
    if not isinstance(made, str) or not made:
        print(f"[circle] {name}: CreateCircle 返回 {made!r}，回退弧/折线")
        return None
    if made != name:
        print(f"[circle] {name}: CreateCircle 返回名 {made!r} 与请求名不同")
    else:
        print(f"[circle] {name}: CreateCircle r={circle['radius']:.6f}um "
              f"center=({circle['center'][0]:.6f},{circle['center'][1]:.6f}) "
              f"z={z_um:g}um")
    return made


def _create_arc_ring(modeler, name, segs, z_um):
    """用原生直线/圆弧建一个闭合环；失败删半成品并返回 None（由调用方回退）。"""
    ordered = _ensure_line_ends(segs)
    if ordered is None:
        print(f"[arc] {name}: 段列表没有直线，无法安全收口，回退折线")
        return None
    pts, kinds = _segments_pts(ordered, z_um)
    try:
        return modeler.create_polyline(pts, segment_type=kinds, cover_surface=True,
                                       close_surface=True, name=name)
    except Exception as exc:                            # noqa: BLE001
        print(f"[arc] {name}: create_polyline 失败 ({type(exc).__name__})")
        try:
            if name in list(modeler.object_names):
                modeler.delete([name])
        except Exception:                               # noqa: BLE001
            pass
        return None



def _vertex_table(obj):
    """返回 [(vertex_id, [x, y, z]), ...]，每个 id 只配它**自己**的坐标。

    不能把 ``obj.vertices`` 和 ``obj.vertex_positions`` 按下标 zip：
    PyAEDT 0.26.x 在 AEDT > 2022.2 时 ``Object3d.vertices`` 会把
    GetVertexIDsFromObject 的结果倒序，而 ``vertex_positions`` 不倒序。
    两者按下标配对，第 i 个坐标对应的是另一个顶点的 id——2023.1 实测
    16 个倒角失败（以及"成功"的倒角落在别的顶点上）就是这个错位。
    """
    out = []
    for v in list(obj.vertices):
        vid = getattr(v, "id", None)
        if vid is None or vid < 0:
            continue
        try:
            p = v.position
        except Exception:                               # noqa: BLE001
            p = None
        if p is None:
            continue
        out.append((vid, [float(c) for c in p]))
    return out


def _circumcenter(a, b, c):
    """三点外接圆圆心；共线返回 None。"""
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    cx, cy = float(c[0]), float(c[1])
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    scale = max(1.0, math.hypot(bx - ax, by - ay)
                * math.hypot(cx - ax, cy - ay))
    if abs(d) <= 1e-12 * scale:
        return None
    a2 = ax * ax + ay * ay
    b2 = bx * bx + by * by
    c2 = cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    return (ux, uy)


def _edge_vertex_dirs(edge, idpos):
    """边在两个端点处、朝边内部的切向；圆弧用三点外接圆，不用端点弦。"""
    try:
        vs = list(edge.vertices)
    except Exception:                                   # noqa: BLE001
        return {}
    ids = [getattr(v, "id", None) for v in vs]
    if len(ids) != 2 or None in ids:
        return {}
    p0, p1 = idpos.get(ids[0]), idpos.get(ids[1])
    if p0 is None or p1 is None:
        return {}
    try:
        mid = edge.midpoint
    except Exception:                                   # noqa: BLE001
        mid = None
    center = None
    if mid is not None and len(mid) >= 2:
        center = _circumcenter(p0, p1, mid)
    out = {}
    for vid, other in ((ids[0], p1), (ids[1], p0)):
        vp = idpos[vid]
        d = None
        if center is not None:
            tx, ty = vp[1] - center[1], -(vp[0] - center[0])
            if mid is not None and (tx * (mid[0] - vp[0])
                                    + ty * (mid[1] - vp[1])) < 0.0:
                tx, ty = -tx, -ty
            n = math.hypot(tx, ty)
            if n > 1e-12:
                d = (tx / n, ty / n)
        if d is None:
            dx, dy = other[0] - vp[0], other[1] - vp[1]
            n = math.hypot(dx, dy)
            if n > 1e-12:
                d = (dx / n, dy / n)
        if d is not None:
            out[vid] = d
    return out


def _vertex_angles(obj, vlist, vpos=None) -> dict:
    """返回 {vertex_id: 相邻两条边在顶点处的夹角(度)}。

    ``vlist`` 可以是 ``_vertex_table`` 的 [(id, pos)]，也可以是 VertexPrimitive
    列表（此时用各自的 ``position``；``vpos`` 参数只为兼容旧调用，**不再**
    按下标与 vlist 配对）。
    真尖角 < 170°，圆弧采样点 / 相切点 ≈ 180°。

    圆弧边不能用两端点弦当方向：r6 的 bar/圆交点一侧是一条 159° 长弧，
    弦几乎水平，会把真角算成 180°。这里用端点/中点三点定圆，取外接圆在
    端点处的切线方向；直线仍用端点方向。
    """
    idpos = {}
    for item in vlist:
        if isinstance(item, tuple) and len(item) == 2:
            vid, p = item
        else:
            vid = getattr(item, "id", None)
            try:
                p = item.position
            except Exception:                           # noqa: BLE001
                p = None
        if vid is not None and p is not None:
            idpos[vid] = p
    try:
        edges = list(obj.edges)
    except Exception:                                   # noqa: BLE001
        return {}
    adj = {}
    for e in edges:
        for vid, d in _edge_vertex_dirs(e, idpos).items():
            adj.setdefault(vid, []).append(d)
    out = {}
    for vid, ds in adj.items():
        if len(ds) != 2:
            continue
        l1 = math.hypot(*ds[0])
        l2 = math.hypot(*ds[1])
        if l1 < 1e-12 or l2 < 1e-12:
            continue
        cs = max(-1.0, min(1.0,
                           (ds[0][0] * ds[1][0] + ds[0][1] * ds[1][1])
                           / (l1 * l2)))
        out[vid] = math.degrees(math.acos(cs))
    return out


FILLET_TANGENT_DEG = 170.0      # ≥ 此值视为圆弧采样点 / 相切点，不是可倒的尖角
FILLET_PICK_TOL_UM = 0.5        # 目标与真顶点的最大距离（坐标取 4 位小数，远小于此）


def pick_fillet_vertex(table, angles, target, tol_um: float = FILLET_PICK_TOL_UM,
                       tangent_deg: float = FILLET_TANGENT_DEG):
    """在 ``table=[(id, pos)]`` 里为 ``target`` 选顶点。

    规则：只看距目标 ``tol_um`` 内、夹角 < ``tangent_deg`` 的真尖角，取最近的。
    返回 (id, pos, dist, angle) 或 (None, reason)。不再"取最尖"——
    最尖的可能是邻近另一个特征。
    """
    tx, ty = float(target[0]), float(target[1])
    cands = []
    for vid, p in table:
        d = math.hypot(p[0] - tx, p[1] - ty)
        if d <= tol_um:
            cands.append((d, vid, p))
    if not cands:
        return None, f"{tol_um} µm 内没有顶点"
    cands.sort(key=lambda c: c[0])
    for d, vid, p in cands:
        a = angles.get(vid) if angles else None
        if a is not None and a >= tangent_deg:
            continue
        return (vid, p, d, a), ""
    a0 = angles.get(cands[0][1]) if angles else None
    return None, (f"附近只有相切/圆弧采样点（最近点夹角 "
                  f"{a0:.1f}°）" if a0 is not None else "附近没有尖角")


def _fresh_position(obj, vid):
    """所选 id 的**实时**坐标；id 已不存在返回 None。

    优先 oEditor.GetVertexPosition；取不到 oEditor 时重列 ``obj.vertices``
    （每次都是新的 VertexPrimitive，坐标现查），按 id 找。
    """
    ed = None
    try:
        ed = obj._primitives.oeditor if hasattr(obj, "_primitives") else None
    except Exception:                                   # noqa: BLE001
        ed = None
    if ed is not None:
        try:
            fp = [float(c) for c in ed.GetVertexPosition(vid)]
            return fp if len(fp) >= 2 else None
        except Exception:                               # noqa: BLE001
            return None
    try:
        for v in list(obj.vertices):
            if getattr(v, "id", None) == vid:
                fp = [float(c) for c in v.position]
                return fp if len(fp) >= 2 else None
    except Exception:                                   # noqa: BLE001
        return None
    return None


def _pair_ids_positions(obj, ids, pos):
    """id 列与坐标列配对；核对首/中/末 3 个 id 的实时坐标后才采用。

    先按正序与倒序两种假设各核对一次；任一探针的实时坐标缺失或与坐标列
    不符就判定该假设失败。两种假设都不成立返回 None，由调用方退回逐顶点
    ``_vertex_table``（不再相信 bulk 读取的顺序）。
    """
    def dist(a, b):
        return math.hypot(a[0] - b[0], a[1] - b[1])

    n = len(ids)
    if n == 1:
        return [(ids[0], [float(c) for c in pos[0]])]
    tol_probe = 1e-3                 # 坐标 4 位小数，恰好等于某一端
    probes = sorted({0, n // 2, n - 1})

    def matches(seq):
        for k in probes:
            fp = _fresh_position(obj, seq[k])
            if fp is None or dist(fp, pos[k]) > tol_probe:
                return False
        return True

    if matches(ids):
        seq = ids
    elif matches(ids[::-1]):
        seq = ids[::-1]
    else:
        return None
    return [(int(vid), [float(c) for c in p]) for vid, p in zip(seq, pos)]


def _vertex_table_fast(obj):
    """一次取全部顶点 id 与坐标；探测 id 顺序失败则退回逐顶点 ``_vertex_table``。

    ``obj.vertex_positions`` 不倒序，``GetVertexIDsFromObject`` 在旧版本上可能
    倒序；首/中/末三点探测把两种都接住。批量失败不回退几何，只回退读法。
    """
    name = getattr(obj, "name", None)
    try:
        ed = obj._primitives.oeditor if hasattr(obj, "_primitives") else None
    except Exception:                                   # noqa: BLE001
        ed = None
    getter = getattr(ed, "GetVertexIDsFromObject", None) if ed is not None else None
    if getter is not None and name:
        try:
            ids = [int(v) for v in getter(name)]
            pos = list(obj.vertex_positions)
        except Exception:                               # noqa: BLE001
            ids, pos = [], []
        if ids and len(ids) == len(pos):
            paired = _pair_ids_positions(obj, ids, pos)
            if paired is not None:
                return paired
    return _vertex_table(obj)


def _read_vertex_table(obj, fast: bool = False):
    """读顶点表：默认逐点 ``_vertex_table``；``--fillet-fast-table`` 才走批量读取。"""
    if fast:
        return _vertex_table_fast(obj)
    return _vertex_table(obj)


def _select_fillet_plan(obj, obj_name, table, targets, tol_um):
    """为每个目标选顶点，返回 (plan, failed)。

    夹角表整表算一次（保留日志里的夹角和真尖角检查），逐目标调
    ``pick_fillet_vertex``。plan 项为 ``(target, vid, pos, dist, angle)``。
    """
    plan = []
    failed = 0
    seen = set()
    # 夹角表一次算完：日志要保留每个目标的夹角，真尖角检查也不能省。
    angles = _vertex_angles(obj, table)
    if not angles:
        print(f"[fillet] WARN {obj_name}: 读不到边-顶点邻接，"
              f"夹角未知，只按 {tol_um} µm 容差选点")
    for t in targets:
        got, why = pick_fillet_vertex(table, angles, t, tol_um)
        if got is None:
            print(f"[fillet] {obj_name}: 目标 {tuple(t)} {why}，未倒")
            failed += 1
            continue
        vid, p, d, a = got
        if vid in seen:
            print(f"[fillet] {obj_name}: 目标 {tuple(t)} 与其他目标落在同一顶点 "
                  f"id={vid}，未倒")
            failed += 1
            continue
        seen.add(vid)
        plan.append((t, vid, p, d, a))
    return plan, failed


def _fillet_log(obj_name, t, vid, p, d, a, ok):
    a_txt = f"{a:.1f}°" if a is not None else "?"
    print(f"[fillet] {obj_name} 目标 {tuple(t)} -> 顶点 id={vid}"
          f"@({p[0]:.3f},{p[1]:.3f}) 夹角 {a_txt} "
          f"距目标 {d:.3f} µm -> {'OK' if ok else 'FAILED'}")


def _fillet_single(obj, obj_name, entry, radius_um, tol_um, fast_table=False):
    """逐点倒角（批量失败回退 / 批量后仍 stale 的路径）。

    保留原有的 stale 语义：倒之前核对所选 id 的实时坐标，不符就整表重读、
    重选该目标，再核对一次；仍不符则记失败。重读走 ``fast_table`` 同款读法，
    默认逐点 ``_vertex_table``。返回 ``(done, failed, stale, calls)``。
    """
    t, vid, p, d, a = entry
    n_stale = 0
    fp = _fresh_position(obj, vid)
    if fp is None or math.hypot(fp[0] - p[0], fp[1] - p[1]) > 1e-6:
        n_stale += 1
        old_vid = vid
        table = _read_vertex_table(obj, fast_table)
        fresh_plan, _ = _select_fillet_plan(obj, obj_name, table, [t], tol_um)
        if not fresh_plan:
            print(f"[fillet] stale id={old_vid} 目标 {tuple(t)} -> 重读后重选失败")
            return 0, 1, n_stale, 0
        t, vid, p, d, a = fresh_plan[0]
        fp2 = _fresh_position(obj, vid)
        if fp2 is None or math.hypot(fp2[0] - p[0], fp2[1] - p[1]) > 1e-6:
            where = "id 已不存在" if fp2 is None else f"实时坐标 {fp2[:2]}"
            print(f"[fillet] stale id={old_vid} 目标 {tuple(t)} -> 重选 id={vid} "
                  f"{where} 与表中 {p[:2]} 不符")
            return 0, 1, n_stale, 0
        a_txt = f"{a:.1f}°" if a is not None else "?"
        print(f"[fillet] stale id={old_vid} 目标 {tuple(t)} -> 重读后重选 id={vid}"
              f"@({p[0]:.3f},{p[1]:.3f}) 夹角 {a_txt} 距目标 {d:.3f} µm")
    try:
        ok = bool(obj.fillet(vertices=[vid], radius=f"{radius_um}um"))
    except Exception as exc:                            # noqa: BLE001
        print(f"[fillet] {obj_name} 目标 {tuple(t)} id={vid} 异常 "
              f"{type(exc).__name__}")
        return 0, 1, n_stale, 1
    _fillet_log(obj_name, t, vid, p, d, a, ok)
    return (1 if ok else 0), (0 if ok else 1), n_stale, 1


# 默认逐点：多顶点 fillet 在内网 AEDT 2024.2 / pyaedt 1.9 GUI 会话上崩溃
# （随后 GetModule("BoundarySetup") 也失败）。代码路径保留，验证后再改默认。
FILLET_BATCH_SIZE = 1


def _apply_fillet_plan(obj, obj_name, plan, radius_um, tol_um, batch_size,
                       fast_table=False):
    """按批倒角；批内任一 id stale 就整表重读重选，批量失败退回逐点。

    ``batch_size=1``（默认）时每个目标直接走 ``_fillet_single``，即旧的逐点
    路径，调用数严格等于目标数（失败的也不会重复尝试）。``fast_table`` 控制
    stale 重读用逐点表还是批量快表，默认逐点。返回
    ``(done, failed, stale, calls)``。
    """
    done = failed = n_stale = n_calls = 0
    i = 0
    replanned = False
    while i < len(plan):
        wave = plan[i:i + batch_size]
        if len(wave) == 1:
            d1, f1, s1, c1 = _fillet_single(obj, obj_name, wave[0], radius_um, tol_um,
                                            fast_table)
            done += d1
            failed += f1
            n_stale += s1
            n_calls += c1
            i += 1
            replanned = False
            continue
        stale_entry = None
        for e in wave:
            vid, p = e[1], e[2]
            fp = _fresh_position(obj, vid)
            if fp is None or math.hypot(fp[0] - p[0], fp[1] - p[1]) > 1e-6:
                stale_entry = e
                break
        if stale_entry is not None:
            n_stale += 1
            if not replanned:
                # 整表重读，重选本批及之后的所有目标。
                table = _read_vertex_table(obj, fast_table)
                new_plan, nf = _select_fillet_plan(
                    obj, obj_name, table, [entry[0] for entry in plan[i:]], tol_um)
                failed += nf
                plan = plan[:i] + new_plan
                replanned = True
                continue
            # 重读后仍 stale：本批退回逐点（逐点自带 stale 重读）。
            for e in wave:
                d1, f1, s1, c1 = _fillet_single(obj, obj_name, e, radius_um, tol_um,
                                                fast_table)
                done += d1
                failed += f1
                n_stale += s1
                n_calls += c1
            i += len(wave)
            replanned = False
            continue
        ids = [e[1] for e in wave]
        n_calls += 1
        try:
            ok = bool(obj.fillet(vertices=ids, radius=f"{radius_um}um"))
            err = None
        except Exception as exc:                        # noqa: BLE001
            ok, err = False, type(exc).__name__
        if ok:
            for e in wave:
                _fillet_log(obj_name, e[0], e[1], e[2], e[3], e[4], True)
            done += len(wave)
            i += len(wave)
            replanned = False
            continue
        # 批量失败：同一批退回逐点，不放弃整段倒角。
        why = f"异常 {err}" if err else "未成功"
        print(f"[fillet] {obj_name} 批量 {len(ids)} 个{why}，退回逐点")
        for e in wave:
            d1, f1, s1, c1 = _fillet_single(obj, obj_name, e, radius_um, tol_um,
                                            fast_table)
            done += d1
            failed += f1
            n_stale += s1
            n_calls += c1
        i += len(wave)
        replanned = False
    return done, failed, n_stale, n_calls


def fillet_after_unite(hfss, obj_name: str, targets, radius_um: float = 1.5,
                       tol_um: float = FILLET_PICK_TOL_UM,
                       batch_size: int = FILLET_BATCH_SIZE,
                       fast_table: bool = False, stats: dict | None = None):
    """unite 之后，对地面上指定特征角的顶点倒角。

    用 AEDT 的顶点倒角 API：``Object3d.fillet(vertices=[...], radius=...)``
    （2D sheet 只能用 vertices）。``batch_size`` 由 ``--fillet-batch`` 控制，
    **默认 1（逐点）**：多顶点批在内网 AEDT 2024.2 / pyaedt 1.9 GUI 会话上
    崩溃过，验证后再调大。批量调用失败仍退回逐点。

    顶点选择：
      1. 顶点表默认逐点 ``_vertex_table``；``--fillet-fast-table`` 才用批量
         读取（``GetVertexIDsFromObject`` + ``vertex_positions``，首/中/末
         三点探测倒序），探测失败仍退回逐顶点；
      2. 只接受距目标 ≤ tol 且夹角 < 170° 的真尖角；
      3. 每批倒之前核对批内每个 id 的实时坐标，不符就整表重读重选；
      4. 批量失败时逐点重试，保留原有的 stale 重读与夹角核对语义。

    ``stats`` 非空时写入 ``calls`` / ``stale`` / ``batch_size``，供 ``[perf]``
    行报告调用次数；返回值仍是 ``(done, failed)``。
    """
    try:
        obj = hfss.modeler[obj_name]
    except Exception:                                       # noqa: BLE001
        print(f"[fillet] 找不到 {obj_name}")
        return 0, len(targets)
    try:
        table = _read_vertex_table(obj, fast_table)
    except Exception as exc:                                # noqa: BLE001
        print(f"[fillet] 读取 {obj_name} 顶点失败 ({type(exc).__name__})")
        return 0, len(targets)
    if not table:
        print(f"[fillet] 读取 {obj_name} 顶点失败（空表）")
        return 0, len(targets)
    plan, failed = _select_fillet_plan(obj, obj_name, table, targets, tol_um)
    done, more_failed, n_stale, n_calls = _apply_fillet_plan(
        obj, obj_name, plan, radius_um, tol_um, batch_size, fast_table)
    failed += more_failed
    print(f"[fillet] {obj_name}: stale 重读 {n_stale} 次，fillet 调用 {n_calls} 次"
          f"（每批 {batch_size}，{'快表' if fast_table else '逐点表'}）")
    if stats is not None:
        stats.update(calls=n_calls, stale=n_stale, batch_size=batch_size,
                     fast_table=bool(fast_table))
    return done, failed











def add_polyline_segments(modeler, obj):
    """用官方 API 建「直线 + 三点圆弧」的 sheet。

    依据 PyAEDT 文档 create_polyline：
      segment_type 是逐段列表；"Arc" 段消耗 3 个点（起点/中点/终点），
      其余段消耗 2 个点；close_surface=True 自动闭合，**不要重复首点**。
    """
    pts, kinds = _segments_pts(obj["segments"], obj["z_um"])
    try:
        made = modeler.create_polyline(pts, segment_type=kinds, cover_surface=True,
                                       close_surface=True, name=obj["name"])
    except Exception as exc:                            # noqa: BLE001
        # Cbit 倒角后的边界点很密，个别单元的三点弧组合会让 AEDT 拒绝建面。
        # 回退到普通折线（add_sheet 会去重），形状不变，只是少了几条曲线边。
        print(f"[arc] {obj['name']}: create_polyline 失败 "
              f"({type(exc).__name__})，回退折线建面")
        try:
            if obj["name"] in list(modeler.object_names):
                modeler.delete([obj["name"]])
        except Exception:                               # noqa: BLE001
            pass
        return add_sheet(modeler, obj["name"], obj["rings"], obj["z_um"])
    print(f"[arc] {obj['name']}: {kinds.count('Arc')} 段弧 + "
          f"{kinds.count('Line')} 条直线（{len(pts)} 个点）→ 1 张 sheet")
    return made


def add_ground(modeler, chip: str, info: dict):
    x0, y0, x1, y1 = info["ground"]
    z = info["z_um"]
    name = f"ground_{chip}"
    modeler.create_polyline([(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)],
                            close_surface=True, cover_surface=True, name=name)
    return name


def add_ports(data: dict, hfss, boundary, cfg: dict | None = None):
    """建端口 sheet，并按求解类型赋边界。

    * DrivenModal：保持原来的 Lumped Port（激励 + 50 Ω 端口阻抗）；
    * Eigenmode  ：不能设激励，sheet 保留，改赋 50 Ω 终端边界：
        - ``port_termination="lumped_rlc"``（默认）：集总 RLC，R=50 Ω，
          物理上就是一个 50 Ω 负载，求 loaded Q 用它；
        - ``port_termination="impedance"``：阻抗边界 50 Ω/sq（与 sheet 尺寸有关，
          只有正方形时才是 50 Ω）。
    """
    cfg = cfg or {}
    eigen = "eigen" in str(hfss.solution_type).lower()
    term = str(cfg.get("port_termination", "lumped_rlc")).lower()
    ohm_override = cfg.get("port_ohm")
    made = []

    for p in data.get("ports", []):
        z = p["z_um"]
        pts = [(x, y, z) for x, y in p["quad"]]
        obj = hfss.modeler.create_polyline(pts, close_surface=True,
                                           cover_surface=True, name=p["name"])
        sheet = obj.name if obj else p["name"]
        if obj is not None:
            set_color(hfss, obj, *_color_for(p["name"]))
        start = [p["intline"]["start"][0], p["intline"]["start"][1], z]
        end = [p["intline"]["end"][0], p["intline"]["end"][1], z]
        try:
            z0 = float(ohm_override if ohm_override is not None
                       else p.get("z0_ohm", 50.0))
        except Exception:                                   # noqa: BLE001
            z0 = 50.0

        # ---------- Eigenmode：不放激励，只加 50 Ω 终端边界 ----------
        if eigen:
            if term == "impedance":
                try:
                    boundary.AssignImpedance([
                        "NAME:" + p["name"],
                        "Resistance:=", f"{z0:g}ohm",
                        "Reactance:=", "0ohm",
                        "InfGroundPlane:=", False,
                        "Objects:=", [sheet],
                    ])
                    made.append(p["name"])
                    print(f"[port] {p['name']}: Eigenmode → 阻抗边界 "
                          f"{z0:g} Ω/sq（sheet 保留）")
                except Exception as exc:        # noqa: BLE001
                    print(f"[port] {p['name']} 阻抗边界失败 "
                          f"({type(exc).__name__}: {exc})，sheet 保留")
                continue

            # 默认：集总 RLC，R=50 Ω，电流线用 JSON 里的积分线
            try:
                # 官方脚本格式：CurrentLine 是嵌套数组（和 IntLine 一样不带 key），
                # 开关名是 UseResist / UseInduct / UseCap，不是 UseResistance …
                boundary.AssignLumpedRLC([
                    "NAME:" + p["name"],
                    "Objects:=", [sheet],
                    ["NAME:CurrentLine", "Start:=", start, "End:=", end],
                    "RLC Type:=", "Parallel",
                    "UseResist:=", True, "Resistance:=", f"{z0:g}ohm",
                    "UseInduct:=", False, "Inductance:=", "0nH",
                    "UseCap:=", False, "Capacitance:=", "0pF",
                ])
                made.append(p["name"])
                print(f"[port] {p['name']}: Eigenmode → 集总 RLC "
                      f"R={z0:g} Ω（sheet 保留）")
            except Exception as exc:            # noqa: BLE001
                print(f"[port] {p['name']} 集总 RLC 失败 "
                      f"({type(exc).__name__}: {exc})，改试阻抗边界")
                try:
                    boundary.AssignImpedance([
                        "NAME:" + p["name"] + "_imp",
                        "Resistance:=", f"{z0:g}ohm",
                        "Reactance:=", "0ohm",
                        "InfGroundPlane:=", False,
                        "Objects:=", [sheet],
                    ])
                    made.append(p["name"])
                    print(f"[port] {p['name']}: 阻抗边界 {z0:g} Ω/sq")
                except Exception as exc2:       # noqa: BLE001
                    print(f"[port] {p['name']} 两种边界都失败 "
                          f"({type(exc2).__name__}: {exc2})，sheet 保留")
            continue

        # ---------- DrivenModal：原来的 Lumped Port ----------
        try:
            boundary.AssignLumpedPort([
                "NAME:" + p["name"], "Objects:=", [sheet],
                "RenormalizeAllTerminals:=", True, "DoDeembed:=", False,
                ["NAME:Modes", ["NAME:Mode1", "ModeNum:=", 1,
                                "UseIntLine:=", True,
                                ["NAME:IntLine", "Start:=", start, "End:=", end],
                                "AlignmentGroup:=", 0,
                                "CharImp:=", "Zpi", "RenormImp:=", f"{z0:g}ohm"]],
                "ShowReporterFilter:=", False, "ReporterFilter:=", [True],
                "Impedance:=", f"{z0:g}ohm"])
            made.append(p["name"])
            print(f"[port] {p['name']} z0={z0:g}ohm")
        except Exception as exc:  # noqa: BLE001
            print(f"[port] {p['name']} boundary failed ({type(exc).__name__}), sheet kept")
    return made









def _all_object_names(hfss):
    """AEDT 侧列对象（GetMatchedObjectName 不触发整模型 parse）。"""
    try:
        res = hfss.modeler.oeditor.GetMatchedObjectName("*")
        if isinstance(res, str):
            return [res] if res else []
        return list(res)
    except Exception:                                   # noqa: BLE001
        return []


def _bool_shape(hfss, name):
    """布尔前的形状指纹：raw 取面数与顶点数，不触发 pyaedt 整模型解析。

    2D sheet 挖孔后面数仍是 1（一个面带内环），顶点数才会变，所以以顶点数
    为主判据。``hfss.modeler[name]`` 会走 ``_parse_objs``，在复杂模型上可能
    要几分钟，这里一律用 oeditor 的 raw 查询。对象不存在时返回 None。
    """
    ed = hfss.modeler.oeditor
    try:
        if not ed.GetMatchedObjectName(name):
            return None
    except Exception:                                   # noqa: BLE001
        return None
    out: dict[str, int | None] = {"faces": None, "vertices": None}
    try:
        out["faces"] = len(ed.GetFaceIDs(name))
    except Exception:                                   # noqa: BLE001
        pass
    try:
        out["vertices"] = len(ed.GetVertexIDsFromObject(name))
    except Exception:                                   # noqa: BLE001
        pass
    return out


def _unite_leftovers(united_tools, alive):
    """unite 之后仍存活的工具对象名；非空说明布尔没生效。"""
    return [t for t in united_tools if t in alive]


def _object_alive(hfss, name: str) -> bool:
    """对象是否还在模型里。只走 raw 名字查询，**绝不**用 ``hfss.modeler[name]``。

    pyaedt 的 ``__getitem__`` 会触发 ``_parse_objs`` → ``object_names`` →
    ``GetObjectsInGroup("Solids")``；批量 unite 失败后这一步会抛 AEDT API
    Error 并把会话带死。旧逐对路径从不在 unite 中途查对象，这里也必须只查名字。
    """
    try:
        res = hfss.modeler.oeditor.GetMatchedObjectName(name)
    except Exception:                                   # noqa: BLE001
        return False
    if isinstance(res, str):
        return bool(res)
    return name in set(res or [])


def _unite_call(hfss, names):
    """一次 ``modeler.unite(names)``；返回 (ok, 异常类型名或 None)。"""
    try:
        return bool(hfss.modeler.unite(list(names))), None
    except Exception as exc:                            # noqa: BLE001
        return False, type(exc).__name__


def _apply_unite_batches(hfss, batches, name_of, failures):
    """按批 unite，失败退回到同一批的逐对执行。

    ``batches`` 来自 ``unite_batches``（或把成对序列包成单工具批）。返回
    ``(unite_fail, united_tools, n_calls)``。语义与逐对一致：
    ``name_of[tool]`` 在成功后指向 blank 的对象名，工具名进 ``united_tools``
    供最后的存活校验；缺对象记失败。批量返回 False / 抛错 / 结果对象缺失时，
    只对**仍存活**的工具逐对重试，不重复 union 已经并掉的对象。批量失败但
    逐对回退全部成功时只打 warn，不进 ``failures``，失败计数与逐对路径一致。
    """
    unite_fail = 0
    united_tools = []
    n_calls = 0
    for batch in batches:
        blank = batch["blank"]
        tools = list(batch["tools"])
        label = f"{blank}+{'/'.join(tools)}"
        a = name_of.get(blank)
        if not a:
            unite_fail += len(tools)
            failures.append(f"unite {label}: 对象缺失")
            continue
        pending = []
        for t in tools:
            b = name_of.get(t)
            if not b:
                unite_fail += 1
                failures.append(f"unite {blank}+{t}: 对象缺失")
                continue
            pending.append((t, b))
        if not pending:
            continue
        if len(pending) == 1:
            t, b = pending[0]
            n_calls += 1
            ok, err = _unite_call(hfss, [a, b])
            if ok:
                name_of[t] = a
                united_tools.append(b)
            else:
                unite_fail += 1
                failures.append(f"unite {blank}+{t}: {err or '失败'}")
            continue
        # 多工具批量：成功判据是 blank 还在、所有工具都不在了。
        bs = [b for _, b in pending]
        alive_before = {b for b in bs if _object_alive(hfss, b)}
        n_calls += 1
        ok, err = _unite_call(hfss, [a] + bs)
        if ok and _object_alive(hfss, a) and not any(_object_alive(hfss, b) for b in bs):
            for t, b in pending:
                name_of[t] = a
                united_tools.append(b)
            continue
        # 批量失败或结果不完整：退回逐对，只处理仍存活的工具。
        if not _object_alive(hfss, a):
            unite_fail += len(pending)
            failures.append(f"unite {label}: 合并后 {a} 消失，无法逐对回退")
            continue
        print(f"[unite] 批量 {len(pending)} 个"
              f"{('异常 ' + err) if err else '未生效'}，退回逐对")
        for t, b in pending:
            if not _object_alive(hfss, b):
                if b in alive_before:
                    # 批量已经把它并掉（部分成功），不重复 union。
                    name_of[t] = a
                    united_tools.append(b)
                else:
                    # 批量之前就不在了：与逐对路径一致，记失败。
                    unite_fail += 1
                    failures.append(f"unite {blank}+{t}: 对象缺失")
                continue
            n_calls += 1
            ok2, err2 = _unite_call(hfss, [a, b])
            if ok2:
                name_of[t] = a
                united_tools.append(b)
            else:
                unite_fail += 1
                failures.append(f"unite {blank}+{t}: {err2 or '失败'}")
    return unite_fail, united_tools, n_calls


def _subtract_failure(before, after):
    """subtract 之后的地面校验；返回错误文本，正常返回 None。

    布尔成功不能从"没抛异常"推断。优先比顶点数（挖孔必增点），
    其次面数；两项都读不到时不做臆断。
    """
    if after is None:
        return "ground 消失或无法读取"
    if before is None:
        return None
    if before["vertices"] is not None and after["vertices"] is not None:
        if after["vertices"] != before["vertices"]:
            return None
        return f"地顶点数未变 ({before['vertices']})，布尔可能未生效"
    if before["faces"] is not None and after["faces"] is not None:
        if after["faces"] == before["faces"]:
            return (f"地面数未变 ({before['faces']}->{after['faces']})，"
                    "且读不到顶点数，无法确认布尔生效")
        return None
    return None



# 各类对象的颜色（R,G,B）和透明度
_COLOR_ON = False      # 由 cfg['color'] 在渲染入口设置
COLORS = {
    # 名称关键字 -> ((R, G, B), 透明度)；按**最长关键字**匹配，避免误撞
    # 不用灰色；透明度只给需要透视的体（基底/空气盒/负片），且不超过 0.65
    "ground_C_chip": (( 45,  95, 150), 0.0),   # 基片地平面：深蓝
    "ground_Q_chip": (( 95, 150, 205), 0.0),   # 顶片地平面：中蓝
    "bus_pf":        (( 30, 110, 180), 0.0),   # PF 总线：深蓝
    "stub1_pf":      (( 60, 180, 220), 0.0),   # PF 支节1：青
    "stub2_pf":      (( 60, 200, 180), 0.0),   # PF 支节2：青绿
    "stub3_pf":      (( 80, 200, 160), 0.0),   # PF 下排支节
    "stub4_pf":      (( 40, 160, 200), 0.0),   # PF 下排支节
    "trace_u0_res":  ((220,  60,  60), 0.0),   # 谐振器：红
    "pad_u0_cbit":   ((240, 140,  40), 0.0),   # Cbit：橙
    "Q_pad_u0_unit": (( 60, 170,  90), 0.0),   # Q 盘：绿
    "C1_2_u0_unit":  ((140,  80, 200), 0.0),   # 耦合器2：紫
    "C1_3_u0_unit":  ((190,  90, 160), 0.0),   # 耦合器3：洋红
    "C1_4_u0_unit":  ((110, 130, 210), 0.0),   # 耦合器4：蓝紫
    "Port_":         ((250, 220,  60), 0.0),   # 端口：黄
    "AB_":           ((230, 170,  60), 0.0),   # 空气桥：金
    "_plate":        ((210,  60, 140), 0.0),   # 桥面：洋红
    "_post":         ((190, 110,  45), 0.0),   # 桥墩：铜色
    "Base_Silicon":  (( 55,  90, 145), 0.25),  # 基底：深蓝，低透明
    "Flip_Silicon":  (( 75, 115, 170), 0.30),  # 顶片基底
    "sub_":          (( 55,  90, 145), 0.25),  # 旧路径的 sub_<chip>
    "airbox":        ((120, 185, 230), 0.55),  # 空气盒：浅蓝，透明度降到 0.55
    "etch":          ((210,  80, 160), 0.20),  # 负片：洋红，低透明
}


def _color_for(name):
    """按最长关键字匹配颜色。name 可以是字符串或 pyaedt 对象。"""
    name = getattr(name, "name", str(name))      # 允许传对象
    hit = None
    for key in COLORS:
        if key in name and (hit is None or len(key) > len(hit)):
            hit = key
    return COLORS[hit] if hit else ((120, 170, 210), 0.0)


def set_color(hfss, obj, rgb, transparency: float = 0.0) -> None:
    """上色：优先用对象**句柄**（不触发 pyaedt 解析），字符串才回退查表。"""
    if not _COLOR_ON:          # 默认不上色：跳过所有上色 RPC
        return
    try:
        if isinstance(obj, str):
            obj = hfss.modeler[obj]
        obj.color = tuple(int(c) for c in rgb)
        # 透明度和颜色一起显式写：pyaedt 新建 sheet 的默认透明度是 0.8，
        # 只在 transparency>0 时赋值会让金属也一直是半透明。
        obj.transparency = float(transparency or 0.0)
    except Exception as exc:                            # noqa: BLE001
        print(f"[color] {obj} 上色失败 ({type(exc).__name__})")






SUB_MATERIAL = "Si_12.09"
EPS_R = 12.09025
TAN_D = 1e-6



# 全局初始网格（照参考 hfss_purcell_bridge_param.py 的 MESH_INIT）
MESH_INIT = {"level": 7, "method": "Auto",
             "curvilinear": True, "dynamic_surface": False}


def _mesh_setup_module(hfss):
    """不同 pyaedt 版本里 MeshSetup 模块的路径不一样，逐个尝试。"""
    for owner in (getattr(hfss, "mesh", None), hfss):
        try:
            mod = getattr(owner, "omeshmodule", None)
        except Exception:                               # noqa: BLE001
            mod = None
        if mod is not None and (hasattr(mod, "AssignLengthOp")
                                or hasattr(mod, "GetMeshOpNames")):
            return mod
    for owner in (getattr(hfss, "odesign", None),
                  getattr(getattr(hfss, "mesh", None), "_odesign", None)):
        if owner is None:
            continue
        try:
            mod = owner.GetModule("MeshSetup")
            if mod is not None:
                return mod
        except Exception:                               # noqa: BLE001
            pass
    return None


def _initial_mesh_state(hfss):
    """返回 (MeshSettings 对象, props dict)；读不到返回 (None, None)。"""
    mesh = getattr(hfss, "mesh", None)
    settings = getattr(mesh, "initial_mesh_settings", None)
    if settings is None:
        return None, None
    props = getattr(settings, "props", None)
    if props is None:
        props = getattr(settings, "_legacy_props", None)
    return settings, props


def _initial_mesh_matches(props) -> bool:
    if not props:
        return False
    ga = props.get("GlobalSurfApproximation") or {}
    gc = props.get("GlobalCurvilinear") or {}
    try:
        level = int(ga.get("SliderMeshSettings", -1))
    except Exception:                                   # noqa: BLE001
        level = -1
    method = str(props.get("MeshMethod", "")).strip().lower()
    curv = bool(gc.get("Apply", False))
    return (level == int(MESH_INIT["level"])
            and method == str(MESH_INIT["method"]).lower()
            and curv == bool(MESH_INIT["curvilinear"]))


def _apply_initial_mesh_props(hfss) -> bool:
    """直接写 InitialMeshSettings.props，绕过可能静默失败的滑块 API。"""
    settings, props = _initial_mesh_state(hfss)
    if settings is None or props is None:
        raise AttributeError("找不到 hfss.mesh.initial_mesh_settings.props")
    # props 可能是 MeshProps 代理；同时写底层 _legacy_props 更稳。
    for target in (props, getattr(settings, "_legacy_props", None)):
        if target is None:
            continue
        try:
            ga = target.get("GlobalSurfApproximation")
            if ga is None:
                ga = {}
                target["GlobalSurfApproximation"] = ga
            ga["CurvedSurfaceApproxChoice"] = "UseSlider"
            ga["SliderMeshSettings"] = int(MESH_INIT["level"])
            gc = target.get("GlobalCurvilinear")
            if gc is None:
                gc = {}
                target["GlobalCurvilinear"] = gc
            gc["Apply"] = bool(MESH_INIT["curvilinear"])
            target["MeshMethod"] = MESH_INIT["method"]
            target["DynamicSurfaceResolution"] = bool(MESH_INIT["dynamic_surface"])
        except Exception:                               # noqa: BLE001
            pass
    for name in ("update", "_update"):
        fn = getattr(settings, name, None)
        if callable(fn):
            fn()
            break
    return _initial_mesh_matches(_initial_mesh_state(hfss)[1])


def setup_initial_mesh(hfss):
    """Mesh → Initial Mesh Settings（Resolution 滑块 + 方法 + 曲线网格）。

    pyaedt 某些版本的 ``assign_initial_mesh_from_slider`` 会“返回成功但没写进去”
    （实测回读仍是 SliderMeshSettings=5、Curvilinear=False），所以最后一定回读
    props；不一致就直接写 props 并 update。
    """
    attempts = [
        dict(level=MESH_INIT["level"], method=MESH_INIT["method"],
             dynamic_surface=MESH_INIT["dynamic_surface"],
             curvilinear=MESH_INIT["curvilinear"]),
        dict(level=MESH_INIT["level"], method=MESH_INIT["method"],
             curvilinear=MESH_INIT["curvilinear"]),
        dict(level=MESH_INIT["level"], method=MESH_INIT["method"]),
    ]
    for kwargs in attempts:
        try:
            ok = hfss.mesh.assign_initial_mesh_from_slider(**kwargs)
            print(f"[网格] 滑块 API：{kwargs} -> {ok}")
            if ok:
                break
        except TypeError as exc:                        # 参数不被当前版本支持
            print(f"[网格] 初始网格参数不支持，换下一组：{exc}")
            continue
        except Exception as exc:                        # noqa: BLE001
            print(f"[网格] assign_initial_mesh_from_slider 失败 "
                  f"{type(exc).__name__}: {exc}")
            break

    # 回读 + 直接写 props（最可靠）
    try:
        settings, props = _initial_mesh_state(hfss)
        if props is not None and _initial_mesh_matches(props):
            print(f"[网格] 初始网格回读一致：level={MESH_INIT['level']}，"
                  f"method={MESH_INIT['method']}，"
                  f"curvilinear={MESH_INIT['curvilinear']}")
            return True
        if settings is not None and props is not None:
            ok = _apply_initial_mesh_props(hfss)
            props2 = _initial_mesh_state(hfss)[1]
            ga = (props2 or {}).get("GlobalSurfApproximation") or {}
            gc = (props2 or {}).get("GlobalCurvilinear") or {}
            print(f"[网格] 直接写 InitialMeshSettings -> {ok}；"
                  f"回读 level={ga.get('SliderMeshSettings')}，"
                  f"method={(props2 or {}).get('MeshMethod')}，"
                  f"curvilinear={gc.get('Apply')}")
            return ok
    except Exception as exc:                            # noqa: BLE001
        print(f"[网格] 直接写 InitialMeshSettings 失败 {type(exc).__name__}: {exc}")

    # 最后退化：MeshSetup.SetInitialMeshSettings（旧 API）
    try:
        mod = _mesh_setup_module(hfss)
        if mod is None or not hasattr(mod, "SetInitialMeshSettings"):
            raise AttributeError("找不到 MeshSetup.SetInitialMeshSettings")
        mod.SetInitialMeshSettings([
            "NAME:MeshSettings",
            ["NAME:GlobalSurfApproximation",
             "CurvedSurfaceApproxChoice:=", "UseSlider",
             "SliderMeshSettings:=", int(MESH_INIT["level"])],
            ["NAME:GlobalCurvilinear", "Apply:=", bool(MESH_INIT["curvilinear"])],
            "MeshMethod:=", MESH_INIT["method"],
            "DynamicSurfaceResolution:=", bool(MESH_INIT["dynamic_surface"]),
        ])
        print("[网格] 用 MeshSetup.SetInitialMeshSettings 写入")
        return True
    except Exception as exc2:                           # noqa: BLE001
        print(f"[网格] SetInitialMeshSettings 也失败 {type(exc2).__name__}: {exc2}")
        return False


def _material_property_float(material, property_name: str) -> float:
    """兼容 PyAEDT 不同版本：Material 属性通常返回 MatProperty，而非 float。"""
    prop = getattr(material, property_name)
    # 新版 PyAEDT MatProperty 提供 value；某些版本还提供 evaluated_value。
    for attr in ("value", "evaluated_value"):
        value = getattr(prop, attr, None)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                pass
    # 兼容旧版属性直接返回数值、字符串或可转换对象的情况。
    try:
        return float(prop)
    except (TypeError, ValueError):
        raise TypeError(
            f"材料属性 {property_name} 无法转换为数值；"
            f"返回类型={type(prop).__name__}, value={getattr(prop, 'value', None)!r}"
        )


def make_si_material(hfss):
    """创建/更新硅材料，并用 MatProperty.value 回读验证材料参数。"""
    mats = hfss.materials
    try:
        if mats.exists_material(SUB_MATERIAL):
            mat = mats[SUB_MATERIAL]
        else:
            try:
                mat = mats.add_material(SUB_MATERIAL)
            except Exception:
                mat = mats.duplicate_material("silicon", SUB_MATERIAL)

        # 写入材料参数。
        mat.permittivity = EPS_R
        mat.dielectric_loss_tangent = TAN_D

        # 重新从材料库取对象，再读取 MatProperty.value；不能直接 float(MatProperty)。
        check_mat = mats[SUB_MATERIAL]
        eps = _material_property_float(check_mat, "permittivity")
        loss = _material_property_float(check_mat, "dielectric_loss_tangent")
        if abs(eps - EPS_R) > 1e-4 or abs(loss - TAN_D) > 1e-8:
            raise RuntimeError(f"材料参数回读不一致：eps={eps}, tanD={loss}")
        print(f"[材料] {SUB_MATERIAL} 已验证：εr={eps}, tanδ={loss:g}")
        return SUB_MATERIAL
    except Exception as exc:
        raise RuntimeError(f"无法创建并验证 {SUB_MATERIAL}：{type(exc).__name__}: {exc}") from exc


def raw_length_op(hfss, name, objects, max_length="10um"):
    """AssignLengthOp：pyaedt 的封装会带 RefineInside，对 non-model sheet 会被拒。"""
    mod = _mesh_setup_module(hfss)
    if mod is None or not hasattr(mod, "AssignLengthOp"):
        raise AttributeError("找不到 MeshSetup.AssignLengthOp（omeshmodule/GetModule）")
    args = ["NAME:%s" % name, "RefineInside:=", False, "Enabled:=", True,
            "Objects:=", list(objects), "RestrictElem:=", False,
            "NumMaxElem:=", "1000", "RestrictLength:=", True,
            "MaxLength:=", max_length]
    mod.AssignLengthOp(args)
    return name


def etch_model_and_mesh(hfss, names, mesh="10um"):
    """负片保持 model sheet，并赋 10 µm 长度网格（默认路径）。

    pyaedt 的 ``assign_length_mesh`` 要求对象是 model sheet。负片默认就是
    model，这里显式回写一次，再逐个赋网格。
    """
    done = []
    for n in names:
        try:
            hfss.modeler[n].is_model = True
            hfss.mesh.assign_length_mesh([n], inside_selection=False,
                                         maximum_length=mesh,
                                         name=f"Gap_Mesh_{n}")
            print(f"[网格] {n}：Length Based {mesh}（model sheet）")
            done.append(n)
        except Exception as exc:                        # noqa: BLE001
            print(f"[网格] {n} 失败 {type(exc).__name__}: {exc}")
    return done


def etch_nonmodel_and_mesh(hfss, names, mesh="10um"):
    """负片设 non-model + 10 µm 长度网格（只有 ``--gap-nonmodel`` 走这里）。

    关键：pyaedt 的属性是 **``is_model = False``**（不是 ``is_non_model = True``，
    后者对 sheet 不生效）。原始 AssignLengthOp 失败时退回 model sheet。
    """
    done, failed = [], []
    for n in names:
        try:
            obj = hfss.modeler[n]
        except Exception as exc:                        # noqa: BLE001
            print(f"[etch] {n} 取对象失败 {type(exc).__name__}")
            failed.append(n)
            continue
        ok = False
        try:
            obj.is_model = False                        # ← non-model（参考写法）
            ok = (obj.is_model is False)
            print(f"[etch] {n}: is_model={obj.is_model}（non-model）")
        except Exception as exc:                        # noqa: BLE001
            print(f"[etch] {n} 设 is_model=False 失败 {type(exc).__name__}: {exc}")
        if ok:
            done.append(n)
        else:
            failed.append(n)
    if done:
        try:
            raw_length_op(hfss, "Gap_Mesh_10um", done, mesh)
            print(f"[网格] {done}：Length Based {mesh}（non-model，原始 AssignLengthOp）")
            _mod = _mesh_setup_module(hfss)
            if _mod is not None and hasattr(_mod, "GetMeshOpNames"):
                try:
                    print(f"[网格] 当前网格操作: {list(_mod.GetMeshOpNames())}")
                except Exception:                       # noqa: BLE001
                    pass
        except Exception as exc:                        # noqa: BLE001
            print(f"[网格] 原始 AssignLengthOp 失败 {type(exc).__name__}: {exc}，改回 model")
            etch_model_and_mesh(hfss, done, mesh)
    if failed:
        print(f"[etch] 未能设为 non-model: {failed}")
    return done





def _set_solid_material(hfss, object_name: str, material_name: str) -> bool:
    """给三维实体赋材料，失败返回 False。

    这里只写属性，不回读；需要验证时在调用处回读 ``material_name``。
    注意 pyaedt 1.9 的 ``create_box`` 参数名是 ``material=``，不是 ``matname=``；
    后者会落进 ``**kwargs`` 并被忽略，对象仍是 vacuum。
    """
    try:
        obj = hfss.modeler[object_name]
        obj.material_name = material_name
        return True
    except Exception as exc:
        print(f"[材料赋值] {object_name} -> {material_name} 失败 {type(exc).__name__}: {exc}")
        return False


BOUNDARY_MODULE_ATTEMPTS = 3
BOUNDARY_MODULE_DELAY_S = 0.5


def _boundary_module(hfss, attempts: int = BOUNDARY_MODULE_ATTEMPTS,
                     delay_s: float = BOUNDARY_MODULE_DELAY_S):
    """取 ``oDesign.GetModule("BoundarySetup")``，短间隔重试后仍失败就抛错。

    gRPC 会话在前一个 API 失败后会进入“GetVariables 级联”，GetModule 跟着
    失败；这里重试几次，把瞬时的会话抖动吃掉。最终失败必须带上下文抛出，
    不能吞掉——吞掉只会让后面的端口/求解以更难读的方式失败。
    """
    last = None
    n = max(1, int(attempts))
    for k in range(n):
        try:
            return hfss.odesign.GetModule("BoundarySetup")
        except Exception as exc:                        # noqa: BLE001
            last = exc
            if k + 1 < n:
                print(f"[boundary] GetModule 第 {k + 1}/{n} 次失败 "
                      f"({type(exc).__name__})，{delay_s:g}s 后重试", flush=True)
                time.sleep(delay_s)
    raise RuntimeError(
        f"取不到 BoundarySetup：GetModule 连续 {n} 次失败 "
        f"({type(last).__name__}: {last})") from last

# ---- 桥种子图元：raw oeditor 创建，失败逐调用退回 pyaedt ----
#
# pyaedt 1.9 的 create_rectangle / create_box 在 oeditor.Create* 之外还会：
#   1) _create_object -> line_names -> oeditor.GetObjectsInGroup("Lines")
#   2) Object3d.id -> oeditor.GetObjectIDByName
# 每颗种子 3 个图元就是 6 次与几何无关的往返。raw 直接调 oeditor，参数与
# pyaedt builder 逐项相同：字符串单位原样透传，属性记录复用
# _object_attributes，所以几何、命名、材料记录都不变。返回的对象名可直接
# 交给 DuplicateAlongLine 和删除。任一调用失败只退回该次调用的 pyaedt。


def _raw_create_rectangle(modeler, origin, sizes, name, material=None):
    arg_1 = ["NAME:RectangleParameters", "IsCovered:=", True,
             "XStart:=", origin[0], "YStart:=", origin[1], "ZStart:=", origin[2],
             "Width:=", sizes[0], "Height:=", sizes[1], "WhichAxis:=", "Z"]
    return modeler.oeditor.CreateRectangle(arg_1, _object_attributes(name, material))


def _raw_create_circle(modeler, center, radius, z_um, name, material=None):
    """raw ``oeditor.CreateCircle`` 建 Z 向整圆 sheet（模型单位 µm）。

    中心/半径必须带 ``um`` 字符串；传裸 float 时 AEDT 2024.2 会报
    ``invalid parameters to CreateCircle`` / ``PK_CURVE_make_wire_body_2``。
    """
    def _um(value):
        return f"{float(value):.12g}um"

    arg_1 = ["NAME:CircleParameters",
             "XCenter:=", _um(center[0]), "YCenter:=", _um(center[1]),
             "ZCenter:=", _um(z_um), "Radius:=", _um(radius),
             "WhichAxis:=", "Z"]
    return modeler.oeditor.CreateCircle(arg_1, _object_attributes(name, material))


def _raw_create_box(modeler, origin, sizes, name, material):
    arg_1 = ["NAME:BoxParameters",
             "XPosition:=", origin[0], "YPosition:=", origin[1], "ZPosition:=", origin[2],
             "XSize:=", sizes[0], "YSize:=", sizes[1], "ZSize:=", sizes[2]]
    return modeler.oeditor.CreateBox(arg_1, _object_attributes(name, material))


def _read_solid_material(modeler, name: str) -> str:
    """回读实体材料名；raw 一次 GetPropertyValue，读不到再退回 pyaedt 句柄。"""
    try:
        value = modeler.oeditor.GetPropertyValue(
            "Geometry3DAttributeTab", name, "Material")
        if value:
            return str(value).strip().strip('"').lower()
    except Exception:                                   # noqa: BLE001
        pass
    try:
        return str(modeler[name].material_name).strip().strip('"').lower()
    except Exception:                                   # noqa: BLE001
        return ""


def _assign_pec_sheets(hfss, names, boundary_name="Metal_PEC") -> bool:
    """对 Sheet 赋 Perfect E：**优先 raw 一次调用**（传名字），再退回 pyaedt。

    参考 hfss_purcell_bridge_param._assign_plates_pec()：raw AssignPerfectE
    一次给全部对象；pyaedt 的 assign_perfecte_to_sheets 会逐个解析，几百张会卡住。
    """
    alive = set(_all_object_names(hfss))
    names = list(dict.fromkeys(n for n in names if n in alive))
    if not names:
        print(f"[PEC] {boundary_name}: 没有可赋值的存活 Sheet")
        return False
    print(f"[PEC] {boundary_name}: {len(names)} 张 -> raw AssignPerfectE ...", flush=True)
    # 取 BoundarySetup 的失败不能吞：重试后仍失败就带上下文抛出。
    boundary = _boundary_module(hfss)
    try:
        boundary.AssignPerfectE(
            ["NAME:" + boundary_name, "Objects:=", names, "InfGroundPlane:=", False])
        print(f"[PEC] {boundary_name}: {len(names)} 张（raw 完成）")
        return True
    except Exception as exc:                            # noqa: BLE001
        print(f"[PEC] raw 失败 {type(exc).__name__}: {exc}；退回 pyaedt（可能较慢）")
    try:
        sheets = [hfss.modeler[n] for n in names]
        hfss.assign_perfecte_to_sheets(sheets, name=boundary_name)
        print(f"[PEC] {boundary_name}: {len(names)} 张（pyaedt 完成）")
        return True
    except Exception as exc:                            # noqa: BLE001
        print(f"[PEC] pyaedt 也失败 {type(exc).__name__}: {exc}")
        return False


def build_bridges(hfss, data, cfg, failures=None, native_plates=0):
    """空气桥：种子 + 整段复制 + 批量 PEC（照参考实现的做法）。

    每座桥 = 1 张顶板 sheet（z=h）+ 2 个桥墩 box（z=0→h）。
    每段只建 1 座，再 DuplicateAlongLine 复制 n-1 份（带边界继承），
    最后一次性给所有 AB_* 赋 PEC —— 272 座桥只需十余次 AEDT 调用。

    ``native_plates``：``--native-build`` 已按图元配方建好的桥板数。它们
    不在这里重复建，但 PEC 与自检要一起算（所有 ``AB_*_plate*`` 一次赋值）。

    自检以实际 `AB_*_plate*` 片数为准，不用乐观累加数；不一致进
    ``failures``（传入时）。
    """
    all_items = data.get("bridges") or []
    native_plates = int(native_plates or 0)
    if not all_items and native_plates <= 0:
        print("[bridge] JSON 里没有桥，跳过")
        return 0
    if failures is None:
        failures = []
    # 子阶段计时：只打印 [perf] bridges.<sub> 行，不并进 render_netlist 的
    # timings 表——聚合 bridges 已覆盖这一段，重复计入会让分项百分比失真。
    sub_t: dict[str, float] = {}
    sub_n: dict[str, int] = {}

    def _add_sub(name: str, seconds: float) -> None:
        sub_t[name] = sub_t.get(name, 0.0) + seconds

    def _add_n(name: str, n: int = 1) -> None:
        sub_n[name] = sub_n.get(name, 0) + n

    raw_create = (hasattr(hfss.modeler.oeditor, "CreateRectangle")
                  and hasattr(hfss.modeler.oeditor, "CreateBox"))

    def _make_rectangle(origin, sizes, name):
        if raw_create:
            try:
                made = _raw_create_rectangle(hfss.modeler, origin, sizes, name)
                if isinstance(made, str) and made:
                    return made
                raise RuntimeError(f"raw CreateRectangle 返回 {made!r}")
            except Exception as exc:                    # noqa: BLE001
                print(f"[bridge] raw CreateRectangle 失败 {type(exc).__name__}: {exc}；"
                      "本次调用退回 pyaedt")
        obj = hfss.modeler.create_rectangle(
            orientation="XY", origin=origin, sizes=sizes, name=name)
        if obj is False or obj is None:
            raise RuntimeError(f"pyaedt create_rectangle 返回 {obj!r}")
        return getattr(obj, "name", obj)

    def _make_box(origin, sizes, name, material):
        if raw_create:
            try:
                made = _raw_create_box(hfss.modeler, origin, sizes, name, material)
                if isinstance(made, str) and made:
                    return made
                raise RuntimeError(f"raw CreateBox 返回 {made!r}")
            except Exception as exc:                    # noqa: BLE001
                print(f"[bridge] raw CreateBox 失败 {type(exc).__name__}: {exc}；"
                      "本次调用退回 pyaedt")
        obj = hfss.modeler.create_box(origin, sizes, name=name, material=material)
        if obj is False or obj is None:
            raise RuntimeError(f"pyaedt create_box 返回 {obj!r}")
        return getattr(obj, "name", obj)

    # 模板条目（replicate）从未在网表路径生成；保留分支只会是一条死路径。
    # 遇到旧网表就显式报错，不静默少建桥。
    reps = [b for b in all_items if b.get("replicate")]
    if reps:
        msg = (f"bridge replicate/template 未实现：{len(reps)} 条模板条目被跳过；"
               "网表应给 exact 逐座桥")
        print(f"[bridge] {msg}")
        failures.append(msg)
        all_items = [b for b in all_items if not b.get("replicate")]
        if not all_items and native_plates <= 0:
            return 0
    items = all_items
    def _one_bridge(b, base):
        """建一座桥：1 张顶板 + 2 个桥墩。返回对象名列表。

        材料在建体属性记录里一次写入（pec），不再额外调
        ``_set_solid_material`` 写第二遍。建完只回读一个桥墩：两个桥墩走同一
        创建路径、同一材料，回读一个即可代表；读回不是 pec 就让本颗种子
        失败（删掉半成品、记 failure、抛错），不静默留错材料。
        """
        a, bb, c, d, h = b["a"], b["b"], b["c"], b["d"], b["h"]
        z = b.get("z_um", 0.0)
        t = time.perf_counter()
        plate = _make_rectangle(
            [f"{b['xc'] - a / 2}um", f"{b['yc'] - bb / 2}um", f"{z + h}um"],
            [f"{a}um", f"{bb}um"], f"{base}_plate")
        _add_sub("seed.create", time.perf_counter() - t)
        _add_n("seed.create")
        # 颜色由渲染入口统一处理，这里少 3 次 RPC/桥。
        posts = []
        for k, sgn in enumerate((-1, +1)):
            y0 = b["yc"] + sgn * (b["s"] / 2 + c / 2) - c / 2
            t = time.perf_counter()
            post = _make_box(
                [f"{b['xc'] - d / 2}um", f"{y0}um", f"{z}um"],
                [f"{d}um", f"{c}um", f"{h}um"], f"{base}_post{k}", "pec")
            _add_sub("seed.create", time.perf_counter() - t)
            _add_n("seed.create")
            # 桥墩是 3D Solid：材料已由创建属性记录写入（pec）。
            posts.append(post)
        outs = [plate, *posts]
        t = time.perf_counter()
        got = _read_solid_material(hfss.modeler, posts[0])
        _add_sub("seed.material", time.perf_counter() - t)
        _add_n("seed.material")
        if got != "pec":
            msg = f"bridge {base}: 回读材料 {got!r} != 'pec'"
            print(f"[bridge] FAILED {msg}", flush=True)
            failures.append(msg)
            _delete_quietly(hfss.modeler, outs)
            raise RuntimeError(msg)
        return outs

    segs = {}
    for b in items:
        segs.setdefault(b["segment"], []).append(b)
    built, seeds = 0, []

    def _split_runs(bl):
        """把一段按等间距拆成若干连续 run。

        feed_M 被耦合段打断后会变成多簇，每簇内部仍是等间距；
        逐簇 seed + DuplicateAlongLine，避免整段判成"不均"后逐个建。
        """
        runs = []
        cur = [bl[0]]
        for b in bl[1:]:
            if len(cur) == 1:
                cur.append(b)
                continue
            dx = cur[1]["xc"] - cur[0]["xc"]
            if abs((b["xc"] - cur[-1]["xc"]) - dx) <= 1e-3:
                cur.append(b)
            else:
                runs.append(cur)
                cur = [b]
        runs.append(cur)
        return runs

    for seg, bl in segs.items():
        bl.sort(key=lambda x: x["xc"])
        for gi, run in enumerate(_split_runs(bl)):
            base = f"AB_{seg}" if gi == 0 else f"AB_{seg}_g{gi}"
            t = time.perf_counter()
            try:
                names = _one_bridge(run[0], base)
            except Exception as exc:                    # noqa: BLE001
                print(f"[bridge] {seg} g{gi} 种子失败 {type(exc).__name__}: {exc}")
                continue
            finally:
                _add_sub("seed", time.perf_counter() - t)
            seeds.append((seg, run, names))
            built += 1
            if len(run) < 2:
                continue
            dx = run[1]["xc"] - run[0]["xc"]
            t = time.perf_counter()
            try:
                # AEDT 的 Numclones 是"总数（含原始对象）"，不是新增份数：
                # 要 3 座必须传 clones=3；传 2 只会得到 2 座。
                # duplicate_assignment=False：桥上还没有边界/网格赋值，
                # 让 AEDT 逐份复制赋值记录是几百次多余 RPC，桥阶段会慢一个量级。
                made = _duplicate_along_line(
                    hfss.modeler, names, [f"{dx:.6f}um", "0um", "0um"], len(run))
                if not made:
                    raise RuntimeError("DuplicateAlongLine 返回空")
                built += len(run) - 1
                print(f"[bridge] {seg:<14} g{gi} {len(run):4d} 座"
                      f"（新增 {len(run) - 1} 份，间距 {dx:.1f} µm）")
            except Exception as exc:                    # noqa: BLE001
                print(f"[bridge] {seg} g{gi} 复制失败 {type(exc).__name__}，逐个建")
                for b in run[1:]:
                    try:
                        _one_bridge(b, f"{base}_{b['name']}")
                        built += 1
                    except Exception:                   # noqa: BLE001
                        pass
            finally:
                _add_sub("duplicate", time.perf_counter() - t)

    # ---- 桥面是二维 Sheet：施加 Perfect E 边界；桥墩是三维 Solid：上面已赋 pec 材料 ----
    t = time.perf_counter()
    try:
        names = list(hfss.modeler.oeditor.GetMatchedObjectName("AB_*_plate*"))
        names = [n for n in names if n.startswith("AB_")]
        if names:
            _assign_pec_sheets(hfss, names, boundary_name="AB_Plate_PEC")
    except Exception as exc:
        print(f"[bridge] 桥面 PEC 处理失败 {type(exc).__name__}: {exc}")
    finally:
        _add_sub("pec", time.perf_counter() - t)
    # 桥墩材料只对**种子**赋过（每段 2 个），DuplicateAlongLine 复制件自动继承；
    # 不再对全部 500+ 个桥墩逐个赋值+回读（那是 1000+ 次 gRPC，纯浪费）。
    t = time.perf_counter()
    try:
        _plates = [n for n in hfss.modeler.oeditor.GetMatchedObjectName("AB_*_plate*")
                   if n.startswith("AB_")]
        expected = built + native_plates
        if native_plates:
            print(f"[bridge] 自检：桥面 {len(_plates)} 片"
                  f"（期望 {expected} = 静态 {built} + 原生 {native_plates}）")
        else:
            print(f"[bridge] 自检：桥面 {len(_plates)} 片（期望 {built}）")
        if len(_plates) != expected:
            # 实际片数是唯一真相；乐观累加数不能盖过它。
            if native_plates:
                failures.append(f"bridges selfcheck: 桥面 {len(_plates)} != expected "
                                f"{expected}（静态 {built} + 原生 {native_plates}）")
            else:
                failures.append(f"bridges selfcheck: 桥面 {len(_plates)} != built {built}")
            built = max(0, len(_plates) - native_plates)
    except Exception as exc:                            # noqa: BLE001
        print(f"[bridge] 自检失败 {type(exc).__name__}: {exc}")
        failures.append(f"bridges selfcheck: {type(exc).__name__}: {exc}")
    finally:
        _add_sub("selfcheck", time.perf_counter() - t)
    for _name in ("seed", "seed.create", "seed.material", "duplicate", "pec", "selfcheck"):
        if _name in sub_t:
            _tail = f"  n={sub_n[_name]}" if _name in sub_n else ""
            print(f"[perf] bridges.{_name:<12} {sub_t[_name]:8.1f}s{_tail}", flush=True)
    if native_plates:
        print(f"[bridge] 共 {built} 座静态桥 + {native_plates} 座原生桥，"
              f"种子 {len(seeds)} 段")
    else:
        print(f"[bridge] 共 {built} 座桥，种子 {len(seeds)} 段")
    return built



# =====================================================================
# 步骤 2：干净网表 → 构造式几何（纯 Python，不 import QM / shapely）
#
# PF / 谐振器的段图元由导出端写进实例 ``sheets``：每张片是"直线 + 真圆弧"
# 段列表（可直接交给 add_polyline_segments 画三点弧），渲染端逐张照抄，
# 不再按 kind 重算。Cbit / Flip 单元 / moat 用网表里的局部轮廓
# （local_contours），先做布尔前伪边塌缩。
# =====================================================================

NETLIST_ARC_SAGITTA_UM = 0.10      # 圆弧离散（只用于离线核对/间隙），与卫生阈值一致


def _arc_sweep(sg) -> float:
    d = sg["a1"] - sg["a0"]
    if sg["ccw"]:
        while d <= 1e-12:
            d += 2 * math.pi
    else:
        while d >= -1e-12:
            d -= 2 * math.pi
    return d


def _seg_start(sg):
    if sg["type"] == "line":
        return tuple(sg["p0"])
    return (sg["c"][0] + sg["r"] * math.cos(sg["a0"]),
            sg["c"][1] + sg["r"] * math.sin(sg["a0"]))


def _seg_end(sg):
    if sg["type"] == "line":
        return tuple(sg["p1"])
    return (sg["c"][0] + sg["r"] * math.cos(sg["a1"]),
            sg["c"][1] + sg["r"] * math.sin(sg["a1"]))


def check_closed_segments(segs, tol=1e-6):
    """段首尾相接且闭合；不闭合抛错（构造错误不得静默进 AEDT）。"""
    if not segs:
        raise ValueError("empty segment loop")
    for k, sg in enumerate(segs):
        nxt = segs[(k + 1) % len(segs)]
        gap = math.dist(_seg_end(sg), _seg_start(nxt))
        if gap > tol:
            raise ValueError(f"segment loop open at #{k}: gap {gap:.3g} µm")
    return True


def _segment_sheets_contract(inst: dict, contributor: str | None = None) -> list[str]:
    """实例图元配方 ``sheets`` 的基本形态；段式实例不得缺省。

    与 exporters/netlist._segment_sheets_contract 同一套规则：name 唯一、
    subtract 是布尔、segments 首尾相接闭合。坏块拒绝进模型。
    """
    name = inst.get("name") or "?"
    sheets = inst.get("sheets")
    if sheets is None:
        if contributor == "segments" or (
                contributor is None and legacy_segment_kind(inst)):
            return [f"{name}: {inst.get('kind')} 实例缺 sheets（渲染端不再按 kind 构造）"]
        return []
    if not isinstance(sheets, list) or not sheets:
        return [f"{name}: sheets 须是非空列表"]
    errs: list[str] = []
    seen: set[str] = set()
    for k, sh in enumerate(sheets):
        if not isinstance(sh, dict):
            errs.append(f"{name}: sheets[{k}] 不是对象")
            continue
        sname = sh.get("name")
        if not sname:
            errs.append(f"{name}: sheets[{k}] 缺 name")
            continue
        if sname in seen:
            errs.append(f"{name}: sheets 名字重复 {sname}")
        seen.add(sname)
        if not isinstance(sh.get("subtract"), bool):
            errs.append(f"{name}/{sname}: subtract 须是布尔")
        segs = sh.get("segments")
        if not isinstance(segs, list) or not segs:
            errs.append(f"{name}/{sname}: 缺 segments")
            continue
        try:
            check_closed_segments(segs)
        except ValueError as exc:
            errs.append(f"{name}/{sname}: {exc}")
    return errs


def _finite_xy(xy) -> bool:
    if not isinstance(xy, (list, tuple)) or len(xy) != 2:
        return False
    try:
        return all(math.isfinite(float(v)) for v in xy)
    except (TypeError, ValueError):
        return False


def _features_contract(data: dict) -> list[str]:
    """顶层 ``features``：class 须已声明、xy 两个有限数、chip 非空；缺省视为空。"""
    feats = data.get("features")
    splice = data.get("splice") or {}
    classes = {c.get("class") for c in
               ((splice.get("fillet") or {}).get("classes")
                or splice.get("fillet_feature_classes") or [])
               if isinstance(c, dict)}
    if classes and not feats:
        # 声明了倒角特征类却没有目标 = 渲染端会静默少倒角；按合同错误拒绝。
        return [f"缺少 features（已声明 {len(classes)} 个倒角特征类）"]
    if feats is None:
        return []
    if not isinstance(feats, list):
        return ["features 须是列表"]
    errs: list[str] = []
    for k, f in enumerate(feats):
        if not isinstance(f, dict):
            errs.append(f"features[{k}] 不是对象")
            continue
        cls = f.get("class")
        if not cls:
            errs.append(f"features[{k}] 缺 class")
        elif cls not in classes:
            errs.append(f"features[{k}]: class {cls!r} 不在 splice.fillet.classes")
        if not _finite_xy(f.get("xy")):
            errs.append(f"features[{k}]: xy 须是两个有限数值")
        if not f.get("chip"):
            errs.append(f"features[{k}] 缺 chip")
    return errs


def segments_to_ring(segs, sagitta_um: float = NETLIST_ARC_SAGITTA_UM):
    """段列表 → 折线环（不重复首点）。圆弧按弦高 ≤ sagitta 离散。"""
    pts = []
    for sg in segs:
        if sg["type"] == "line":
            pts.append(tuple(sg["p0"]))
            continue
        r = sg["r"]
        d = _arc_sweep(sg)
        if r > sagitta_um:
            step = 2.0 * math.acos(max(-1.0, 1.0 - sagitta_um / r))
            n = max(1, int(math.ceil(abs(d) / max(step, 1e-9))))
        else:
            n = 4
        for k in range(n):
            a = sg["a0"] + d * k / n
            pts.append((sg["c"][0] + r * math.cos(a), sg["c"][1] + r * math.sin(a)))
    out = []
    for p in pts:
        if not out or math.dist(p, out[-1]) > 1e-9:
            out.append(p)
    if len(out) > 1 and math.dist(out[0], out[-1]) <= 1e-9:
        out.pop()
    return out


def _xf_point(p, th, ox, oy):
    c, s = math.cos(th), math.sin(th)
    return (ox + p[0] * c - p[1] * s, oy + p[0] * s + p[1] * c)


def transform_points(pts, ang_deg=0.0, ox=0.0, oy=0.0):
    th = math.radians(float(ang_deg))
    return [_xf_point(p, th, ox, oy) for p in pts]


# ---------------- 局部轮廓实例（Cbit / Flip 单元 / moat） ----------------

def contour_rings(row: dict, hygiene: dict | None = None, inst_name: str | None = None):
    """局部轮廓 → [外环, 孔...]（局部坐标），按卫生参数塌缩伪边。"""
    hyg = hygiene or {}
    thr = float(hyg.get("threshold_um", 0.1))
    keep = float(hyg.get("keep_min_edge_um", 3.0))
    out = []
    for p_idx, lr in enumerate(row.get("local_rings") or []):
        rings = [lr["exterior"]] + list(lr.get("holes") or lr.get("interiors") or [])
        rings = [drop_needle_vertices(r, thr) for r in rings]
        for r_idx, r in enumerate(rings):
            try:
                rings[r_idx] = collapse_pseudo_edges([r], thr, keep)[0]
            except ValueError as e:
                ring_kind = "exterior" if r_idx == 0 else f"hole {r_idx - 1}"
                raise ValueError(
                    f"{inst_name or '?'} row={row.get('row')} polygon {p_idx} "
                    f"{ring_kind}: {e}") from None
        out.append(rings)
    return out


def _attach_ring_arcs(rings, local_ring):
    """把网表 ring 的 arc_segments 挂到卫生后的点列上，交给 add_sheet。

    返回的每个 ring 仍是点列（无弧）或 ``{"points": 点列, "arc_segments": 段}``。
    弧段缺失时保持点列，渲染端行为不变。
    """
    if not isinstance(local_ring, dict):
        return rings
    out = list(rings)
    ext = local_ring.get("arc_segments")
    if ext and out:
        out[0] = {"points": out[0], "arc_segments": ext}
    for hi, hole_arcs in enumerate(local_ring.get("hole_arc_segments") or []):
        if hole_arcs and hi + 1 < len(out):
            out[hi + 1] = {"points": out[hi + 1], "arc_segments": hole_arcs}
    return out


# 整圆识别：合并负片里的 Q 面是 1024 边正多边形（Shapely buffer 的离散圆），
# 只有所有顶点、所有边的矢高、面积都落在下面的阈值内才换成 CreateCircle。
# 0.05 µm 与导出端弧拟合的 ARC_GATE_DEV_UM 一致，不额外放水。
CIRCLE_FIT_TOL_UM = 0.05
CIRCLE_MIN_POINTS = 8


def _ring_body_points(ring):
    """去连续重复点、去闭合点，返回可索引的浮点点列。"""
    body = []
    for p in ring or []:
        x, y = float(p[0]), float(p[1])
        if not body or abs(x - body[-1][0]) > 1e-9 or abs(y - body[-1][1]) > 1e-9:
            body.append((x, y))
    if len(body) > 1 and abs(body[0][0] - body[-1][0]) <= 1e-9 \
            and abs(body[0][1] - body[-1][1]) <= 1e-9:
        body.pop()
    return body


def _solve3(mat, rhs):
    """3x3 高斯消元；奇异返回 None。"""
    m = [list(mat[i]) + [rhs[i]] for i in range(3)]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-18:
            return None
        m[col], m[pivot] = m[pivot], m[col]
        pv = m[col][col]
        for j in range(col, 4):
            m[col][j] /= pv
        for r in range(3):
            if r == col:
                continue
            f = m[r][col]
            if f:
                for j in range(col, 4):
                    m[r][j] -= f * m[col][j]
    return [m[i][3] for i in range(3)]


def _kasa_circle(pts):
    """Kasa 代数最小二乘圆，返回 ``(cx, cy, r)``；退化返回 None。"""
    n = len(pts)
    if n < 3:
        return None
    sx = sy = sxx = syy = sxy = sxz = syz = sz = 0.0
    for x, y in pts:
        z = x * x + y * y
        sx += x; sy += y; sxx += x * x; syy += y * y; sxy += x * y
        sxz += x * z; syz += y * z; sz += z
    sol = _solve3([[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, n]],
                  [-sxz, -syz, -sz])
    if not sol:
        return None
    d, e, f = sol
    cx, cy = -d / 2.0, -e / 2.0
    v = cx * cx + cy * cy - f
    if v <= 0:
        return None
    return cx, cy, math.sqrt(v)


def _polygon_area(pts):
    area = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
        area += x0 * y1 - x1 * y0
    return 0.5 * abs(area)


def circle_ring_fit(ring, tol_um: float = CIRCLE_FIT_TOL_UM):
    """点列外环 → 整圆参数；不是整圆返回 None。

    判据（全部满足才返回）：
    * 至少 ``CIRCLE_MIN_POINTS`` 个点；
    * 所有顶点到拟合圆的径向偏差 ≤ ``tol_um``；
    * 每条弦（相邻顶点连线）中点到拟合圆的偏差 ≤ ``tol_um``，防止把粗
      多边形（顶点都在圆上、边却是长弦）当成整圆；
    * 面积与 ``πr²`` 的差 ≤ ``2πr·tol_um``（由同一径向容差推出的面积带）。

    返回 dict：``center`` / ``radius`` / ``fit_max_dev_um`` /
    ``edge_sagitta_um`` / ``area_rel`` / ``points``。
    """
    pts = _ring_body_points(ring)
    if len(pts) < CIRCLE_MIN_POINTS:
        return None
    fit = _kasa_circle(pts)
    if fit is None:
        return None
    cx, cy, r = fit
    if r <= 0:
        return None
    dev = max(abs(math.hypot(x - cx, y - cy) - r) for x, y in pts)
    if dev > tol_um:
        return None
    sag = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
        mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        sag = max(sag, abs(math.hypot(mx - cx, my - cy) - r))
    if sag > tol_um:
        return None
    area = _polygon_area(pts)
    area_gate = 2.0 * math.pi * r * tol_um
    if abs(area - math.pi * r * r) > area_gate:
        return None
    return {"center": [cx, cy], "radius": r, "fit_max_dev_um": dev,
            "edge_sagitta_um": sag, "area_rel": area / (math.pi * r * r) - 1.0,
            "points": len(pts)}


def _arcs_on_circle(segs, fit, tol_um: float = CIRCLE_FIT_TOL_UM) -> bool:
    """弧段是否全部落在拟合圆上；任一段超出容差即返回 False。"""
    cx, cy = fit["center"]
    r = fit["radius"]
    for s in segs or []:
        kind = s.get("kind") or s.get("type")
        if kind == "line":
            for p in (s["p0"], s["p1"]):
                if abs(math.hypot(p[0] - cx, p[1] - cy) - r) > tol_um:
                    return False
            mx = 0.5 * (s["p0"][0] + s["p1"][0])
            my = 0.5 * (s["p0"][1] + s["p1"][1])
            if abs(math.hypot(mx - cx, my - cy) - r) > tol_um:
                return False
            continue
        if abs(float(s.get("r", 0.0)) - r) > tol_um:
            return False
        scx, scy = s.get("c") or (0.0, 0.0)
        if math.hypot(scx - cx, scy - cy) > tol_um:
            return False
        for p in (s.get("p0"), s.get("p1")):
            if p is None or abs(math.hypot(p[0] - cx, p[1] - cy) - r) > tol_um:
                return False
        mid, _sweep = _arc_mid(s)
        if abs(math.hypot(mid[0] - cx, mid[1] - cy) - r) > tol_um:
            return False
    return True


NEEDLE_MAX_DEG = 5.0


def drop_needle_vertices(ring, width_um: float = 0.1, max_deg: float = NEEDLE_MAX_DEG):
    """卫生：去掉零宽「回折」顶点（QM 焊盘倒角偶见 a→b→c 折回，宽 ~0.01 µm）。

    顶点 b 两侧边夹角 < max_deg 且折回形成的薄片宽度 < width_um 时删掉 b。
    23° 尖角远大于 5°，不受影响；不改任何真实边。
    """
    pts = [tuple(map(float, p)) for p in ring]
    closed = len(pts) > 1 and pts[0] == pts[-1]
    if closed:
        pts = pts[:-1]
    cos_max = math.cos(math.radians(max_deg))
    changed = True
    while changed and len(pts) > 3:
        changed = False
        n = len(pts)
        for i in range(n):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            u = (a[0] - b[0], a[1] - b[1]); v = (c[0] - b[0], c[1] - b[1])
            lu, lv = math.hypot(*u), math.hypot(*v)
            if lu == 0 or lv == 0:
                continue
            if (u[0] * v[0] + u[1] * v[1]) / (lu * lv) < cos_max:
                continue
            # 薄片宽度：短边端点到长边所在直线的距离
            (s, ls), (l, ll) = sorted(((u, lu), (v, lv)), key=lambda t: t[1])
            width = abs(s[0] * l[1] - s[1] * l[0]) / ll
            if width < width_um:
                del pts[i]
                changed = True
                break
    if closed:
        pts.append(pts[0])
    return [list(p) for p in pts]


# ---------------- 汇总：网表 → 每片芯片的局部/全局片 ----------------

def _inst_frame(inst):
    return (float(inst.get("orientation_deg", 0.0)),
            float(inst.get("pos_x_um", 0.0)), float(inst.get("pos_y_um", 0.0)))


def construct_sheets(netlist: dict, skip_names=None):
    """网表 → 构造出的 sheet 列表（局部坐标 + 帧），不碰 AEDT。

    每项：name, inst, member, chip, z_um, frame=(ang, ox, oy), subtract,
    segments（线+弧，有则优先）或 rings（局部折线，含孔）。

    ``skip_names``：``--native-build`` 时由图元配方覆盖的 sheet 名；这些
    预计算 sheets 不再进入渲染列表，改由 ``build_native_recipes`` 建。
    """
    hyg = netlist.get("hygiene") or {}
    skip = set(skip_names or ())
    sheets = []
    for inst in netlist.get("instances") or []:
        name = inst["name"]
        frame = _inst_frame(inst)
        base = dict(inst=name, chip=inst.get("chip"), z_um=float(inst.get("z_um", 0.0)),
                    frame=frame, etch_group=inst.get("etch_group"))
        if inst.get("metal_primitives"):
            # Flip Q 层金属：一面一组原生图元，渲染端 unite + 后倒角。
            for face in inst["metal_primitives"]:
                row = str(face["row"])
                sheets.append(dict(
                    base, name=f"{row}_{name}",
                    member=f"{name}.{row}",
                    subtract=False, primitives=face["primitives"],
                    fillet_points=face.get("fillet_points"),
                    fillet_radius_um=face.get("fillet_radius_um")))
        if inst.get("sheets"):
            # 图元配方由导出端声明：逐张照抄 name/member/subtract/segments，
            # 其余（inst/chip/z_um/frame）取自实例。渲染端不再按 kind 构造。
            for sh in inst["sheets"]:
                if sh["name"] in skip:
                    continue
                sheets.append(dict(base, name=sh["name"], member=sh.get("member"),
                                   subtract=bool(sh["subtract"]),
                                   segments=sh["segments"]))
            continue
        if inst.get("local_contours"):
            for row in inst["local_contours"]:
                local_rings = row.get("local_rings") or []
                for k, rings in enumerate(contour_rings(row, hyg, name)):
                    suffix = "" if k == 0 else f"_{k}"
                    sname = f"{row['row']}_{name}{suffix}"
                    if sname in skip:
                        continue
                    lr = local_rings[k] if k < len(local_rings) else {}
                    sheets.append(dict(base, name=sname,
                                       member=f"{name}.{row['row']}",
                                       subtract=bool(row.get("subtract")),
                                       rings=_attach_ring_arcs(rings, lr)))
        elif not inst.get("metal_primitives"):
            raise ValueError(f"instance {name}: 缺 sheets 与 local_contours，无法构造")
    for sh in sheets:
        if sh.get("segments"):
            check_closed_segments(sh["segments"])
    return sheets


def merged_etch_groups(netlist: dict) -> list[dict]:
    """读 ``merged_etches``：兼容组列表与 ``{"groups": [...]}`` 两种写法。"""
    block = netlist.get("merged_etches")
    groups = block.get("groups") if isinstance(block, dict) else block
    return [g for g in (groups or []) if isinstance(g, dict)]


def merged_etch_plan(netlist: dict, raw_etch: bool = False):
    """渲染端合并负片消费计划，不碰 AEDT。

    返回 ``(use_merged, merged_sheets, drop_names, failures)``。
    ``drop_names`` 恰好是要丢弃的 raw 轮廓负片；segment 原生弧负片不在其中。
    某组 ``status != "ok"`` 或面非法时，该组完全回退 raw，并记一条 failure。
    """
    groups = merged_etch_groups(netlist)
    if raw_etch or not groups:
        return False, [], set(), []
    chips = netlist.get("chips") or {}
    sheets = []
    drop: set[str] = set()
    failures: list[str] = []
    for g in groups:
        gid = str(g.get("group") or "<unnamed>")
        if g.get("status") != "ok":
            failures.append(f"merged_etch {gid}: status={g.get('status') or 'missing'}")
            continue
        surfaces = g.get("merged_surfaces") or []
        chip = g.get("chip")
        if not surfaces:
            failures.append(f"merged_etch {gid}: 空 merged_surfaces")
            continue
        if not chip or chip not in chips:
            failures.append(f"merged_etch {gid}: chip={chip} 不在 chips")
            continue
        if not (g.get("provenance") or []):
            failures.append(f"merged_etch {gid}: 缺 provenance，无法丢弃 raw 轮廓")
            continue
        z = float(g.get("z_um", (chips.get(chip) or {}).get("z_um", 0.0)))
        group_sheets = []
        ok = True
        for k, surf in enumerate(surfaces):
            rings = [[(float(x), float(y)) for x, y in surf.get("exterior") or []]]
            rings += [[(float(x), float(y)) for x, y in h]
                      for h in surf.get("holes") or []]
            if len(rings[0]) < 3:
                failures.append(f"merged_etch {gid}: surface {k} 外环退化")
                ok = False
                break
            # 整圆（无孔、点列 + 弧段都在同一圆上）标记出来，渲染端直接用
            # raw CreateCircle；任何一项不满足都保持原有弧/折线路径。
            circle = None
            if len(rings) == 1:
                circle = circle_ring_fit(rings[0])
                if circle is not None and surf.get("arc_segments") \
                        and not _arcs_on_circle(surf["arc_segments"], circle):
                    print(f"[circle] {gid} surface {k}: 弧段偏离拟合圆，回退")
                    circle = None
            # 合并面可带导出端拟合的弧段；没有或建弧失败时 add_sheet 回落点列。
            rings = _attach_ring_arcs(rings, surf)
            name = gid if len(surfaces) == 1 else f"{gid}_{k}"
            group_sheets.append({"name": name, "member": None, "chip": chip,
                                 "z_um": z, "rings": rings, "subtract": True,
                                 "etch_group": gid, "circle": circle})
        if not ok:
            continue
        sheets.extend(group_sheets)
        drop.update(str(n) for n in g.get("provenance") or [])
    return True, sheets, drop, failures


# =====================================================================
# Cbit 蚀刻原生图元配方（自包含副本，opt-in）
#
# 与 Qaotu/src/toolbox_metal/cbit_pad_recipe.py 由 parity 测试逐项对照。
# 本文件要能单文件拷到建模机运行，不能 import Qaotu。默认路径不调用本段：
# 只有 --cbit-etch-primitives 才把每颗 Cbit 的蚀刻换成
#
#   * 圆 ``r = r_pad + gap``（32 段/象限折线，与组件一致；不用 raw CreateCircle，
#     避免真圆交点与 AEDT 圆弧采样点重合导致一侧凹角并成 180°）；
#   * 横臂圆角矩形 ``(bar_length+2gap) × (bar_width+2gap)``，圆角 ``fillet``；
#   * 脖子直角矩形 ``(feed_width+2gap) × (neck_length+2gap)``，圆角 0；
#
# 三个图元在实例相对 CS 里建、unite 成一个工具，注册到同一 ``etch_group``。
# bar 与圆交界的 4 个凹角保持尖角，由导出端 ``features`` 的
# ``cbit_bar_circle_concave`` 在 unite 之后交给 HFSS fillet 1.5 µm。
# 验收线不过、AEDT 建面/unite 失败，都整组回退现有 merged_etches 轮廓并
# 打印原因；不得静默改几何。验收用图元并集的 SDF 对网表 ``etch``
# 局部环逐点求距，不需要 Shapely。
# =====================================================================

CBIT_RECIPE_MAX_DEVIATION_UM = 0.05
#: 蚀刻图元不再用 3 个 sheet + unite：AEDT unite 会在某些 AEDT 版本把输入
#: 对象全部吃掉且不留结果。改为直接把 etch 并集边界写成一条闭合 polyline
#: （圆用真弧、bar 端 1.5 弧、脖子直角），建 1 张面。
CBIT_RECIPE_MAX_FEATURE_DELTA_UM = 0.01

#: 与 qlibrary/cbit.py 的默认几何一致（单位 µm）。网表只带 r_pad/gap/
#: feed_width/neck_fillet 四个可覆盖参数；其余按默认值建，由验收逐点比对
#: 实际轮廓兜底——参数被改过就过不了偏差线，整组回退。
CBIT_RECIPE_DEFAULTS = dict(
    r_pad=55.0,
    gap=5.0,
    bar_width=12.0,
    bar_length=250.0,
    feed_width=10.0,
    neck_length=20.0,
    fillet=1.5,
    gap_fillet=1.5,
    neck_fillet=1.5,
)


class CbitRecipeError(RuntimeError):
    """Cbit 图元配方建面失败；调用方整组回退合并轮廓。"""


def _cbit_line(p0, p1):
    return {"type": "line", "p0": [float(p0[0]), float(p0[1])],
            "p1": [float(p1[0]), float(p1[1])]}


def _cbit_arc(center, radius, a0_deg, a1_deg, ccw=True):
    return {"type": "arc", "c": [float(center[0]), float(center[1])],
            "r": float(radius),
            "a0": math.radians(float(a0_deg)),
            "a1": math.radians(float(a1_deg)),
            "ccw": bool(ccw)}


def _cbit_etch_primitives(r_pad: float = CBIT_RECIPE_DEFAULTS["r_pad"],
                          gap: float = CBIT_RECIPE_DEFAULTS["gap"],
                          bar_width: float = CBIT_RECIPE_DEFAULTS["bar_width"],
                          bar_length: float = CBIT_RECIPE_DEFAULTS["bar_length"],
                          feed_width: float = CBIT_RECIPE_DEFAULTS["feed_width"],
                          neck_length: float = CBIT_RECIPE_DEFAULTS["neck_length"],
                          fillet: float = CBIT_RECIPE_DEFAULTS["fillet"],
                          gap_fillet: float = CBIT_RECIPE_DEFAULTS["gap_fillet"],
                          neck_fillet: float = CBIT_RECIPE_DEFAULTS["neck_fillet"]) -> list[dict]:
    """蚀刻图元（实例局部 µm）：圆 + 横臂圆角矩形 + 脖子直角矩形 + 4 凹角补片。"""
    positive = dict(r_pad=r_pad, gap=gap, bar_width=bar_width,
                    bar_length=bar_length, feed_width=feed_width,
                    neck_length=neck_length)
    bad = [name for name, value in positive.items() if not float(value) > 0]
    if bad:
        raise ValueError(f"Cbit 图元配方参数必须为正：{bad}")
    bad = [name for name, value in (("fillet", fillet),
                                    ("gap_fillet", gap_fillet),
                                    ("neck_fillet", neck_fillet))
           if float(value) < 0]
    if bad:
        raise ValueError(f"Cbit 图元配方圆角不能为负：{bad}")

    bar_size = [bar_length + 2.0 * gap, bar_width + 2.0 * gap]
    bar_radius = float(fillet)
    if bar_radius > 0.5 * min(bar_size):
        raise ValueError(
            f"横臂圆角 {bar_radius} µm 超过半宽/半高 {bar_size}，图元退化")

    neck_size = [feed_width + 2.0 * gap, neck_length + 2.0 * gap]
    neck_radius = 0.0

    neck_center = [0.0, -(r_pad + 0.5 * neck_length)]
    outer_r = r_pad + gap
    neck_top_y = neck_center[1] + 0.5 * neck_size[1]
    if 0.5 * neck_size[0] >= outer_r:
        raise ValueError("脖子半宽已达到/超过蚀刻圆半径，C/D 交点不存在")
    if math.hypot(0.5 * neck_size[0], neck_top_y) >= outer_r:
        raise ValueError("脖子顶角已露出蚀刻圆；该参数组合需要重新推导图元配方")

    prims = [
        {"type": "circle", "name": "etch_pad",
         "center": [0.0, 0.0], "r": outer_r},
        {"type": "rounded_rectangle", "name": "etch_bar",
         "center": [0.0, 0.0], "size": bar_size,
         "corner_radius": bar_radius},
        {"type": "rounded_rectangle", "name": "etch_neck",
         "center": neck_center, "size": neck_size,
         "corner_radius": neck_radius},
    ]
    return prims


def _cbit_patch_dict(name, corner, line_point, circle_point, arc_center,
                     fillet, outer_r):
    return {"type": "corner_fillet", "name": name,
            "corner": [float(corner[0]), float(corner[1])],
            "line_point": [float(line_point[0]), float(line_point[1])],
            "circle_point": [float(circle_point[0]), float(circle_point[1])],
            "arc_center": [float(arc_center[0]), float(arc_center[1])],
            "r": float(fillet), "outer_r": float(outer_r)}


def _cbit_horizontal_fillet(sx: int, sy: int, outer_r: float, edge: float,
                            fillet: float, prefix: str) -> dict:
    """横臂边 ``y=sy*edge`` 与圆 ``outer_r`` 交界的凹角补片。"""
    if fillet <= 0:
        raise ValueError("fillet 必须为正才能构造凹角补片")
    ay = sy * (edge + fillet)
    radicand = (outer_r + fillet) ** 2 - ay ** 2
    if radicand <= 0:
        raise ValueError("横臂边与圆没有凹角交点")
    ax = sx * math.sqrt(radicand)
    corner = (sx * math.sqrt(outer_r ** 2 - edge ** 2), sy * edge)
    line_point = (ax, sy * edge)
    arc_center = (ax, ay)
    scale = outer_r / (outer_r + fillet)
    tag = ("p" if sx > 0 else "n") + ("p" if sy > 0 else "n")
    return _cbit_patch_dict(f"{prefix}_{tag}", corner, line_point,
                            (scale * ax, scale * ay), arc_center,
                            fillet, outer_r)


def _cbit_vertical_fillet(sx: int, outer_r: float, half_width: float,
                          fillet: float, prefix: str) -> dict:
    """脖子竖边 ``x=sx*half_width`` 与圆 ``outer_r`` 交界的下方凹角补片。"""
    if fillet <= 0:
        raise ValueError("fillet 必须为正才能构造凹角补片")
    cx = sx * (half_width + fillet)
    radicand = (outer_r + fillet) ** 2 - cx ** 2
    if radicand <= 0:
        raise ValueError("脖子竖边与圆没有凹角交点")
    cy = -math.sqrt(radicand)
    corner = (sx * half_width, -math.sqrt(outer_r ** 2 - half_width ** 2))
    arc_center = (cx, cy)
    scale = outer_r / (outer_r + fillet)
    tag = "p" if sx > 0 else "n"
    return _cbit_patch_dict(f"{prefix}_{tag}", corner, (sx * half_width, cy),
                            (scale * cx, scale * cy), arc_center,
                            fillet, outer_r)


def _cbit_pad_primitives(r_pad: float = CBIT_RECIPE_DEFAULTS["r_pad"],
                         bar_width: float = CBIT_RECIPE_DEFAULTS["bar_width"],
                         bar_length: float = CBIT_RECIPE_DEFAULTS["bar_length"],
                         feed_width: float = CBIT_RECIPE_DEFAULTS["feed_width"],
                         neck_length: float = CBIT_RECIPE_DEFAULTS["neck_length"],
                         fillet: float = CBIT_RECIPE_DEFAULTS["fillet"],
                         neck_fillet: float = CBIT_RECIPE_DEFAULTS["neck_fillet"]
                         ) -> list[dict]:
    """金属 pad 图元（实例局部 µm）：圆 + 横臂 + 脖子 + 6 个凹角补片。"""
    positive = dict(r_pad=r_pad, bar_width=bar_width, bar_length=bar_length,
                    feed_width=feed_width, neck_length=neck_length)
    bad = [name for name, value in positive.items() if not float(value) > 0]
    if bad:
        raise ValueError(f"Cbit 金属配方参数必须为正：{bad}")
    bad = [name for name, value in (("fillet", fillet),
                                    ("neck_fillet", neck_fillet))
           if float(value) < 0]
    if bad:
        raise ValueError(f"Cbit 金属配方圆角不能为负：{bad}")
    bar_size = [float(bar_length), float(bar_width)]
    if float(fillet) > 0.5 * min(bar_size):
        raise ValueError(f"横臂圆角 {fillet} µm 超过半宽/半高 {bar_size}")
    half_feed = 0.5 * float(feed_width)
    sagitta = float(r_pad) - math.sqrt(float(r_pad) ** 2 - half_feed ** 2)
    y_top = -float(r_pad) + sagitta + 0.0005
    y_bottom = -(float(r_pad) + float(neck_length))
    neck_center = [0.0, 0.5 * (y_top + y_bottom)]
    neck_size = [float(feed_width), y_top - y_bottom]
    prims = [
        {"type": "circle", "name": "pad_disk",
         "center": [0.0, 0.0], "r": float(r_pad)},
        {"type": "rounded_rectangle", "name": "pad_bar",
         "center": [0.0, 0.0], "size": bar_size,
         "corner_radius": float(fillet)},
        {"type": "rounded_rectangle", "name": "pad_neck",
         "center": neck_center, "size": neck_size,
         "corner_radius": 0.0},
    ]
    if fillet > 0:
        prims.extend(
            _cbit_horizontal_fillet(sx, sy, float(r_pad),
                                    0.5 * float(bar_width), float(fillet),
                                    "pad_fillet")
            for sx in (1, -1) for sy in (1, -1))
    if neck_fillet > 0:
        prims.extend(
            _cbit_vertical_fillet(sx, float(r_pad), 0.5 * float(feed_width),
                                  float(neck_fillet), "pad_neck_fillet")
            for sx in (1, -1))
    return prims


def _cbit_translate_segments(segs, dx: float, dy: float) -> list[dict]:
    out = []
    for seg in segs:
        if seg["type"] == "line":
            out.append(_cbit_line((seg["p0"][0] + dx, seg["p0"][1] + dy),
                                  (seg["p1"][0] + dx, seg["p1"][1] + dy)))
        else:
            out.append(_cbit_arc((seg["c"][0] + dx, seg["c"][1] + dy),
                                 seg["r"], math.degrees(seg["a0"]),
                                 math.degrees(seg["a1"]), seg["ccw"]))
    return out


def _cbit_rounded_rect_segments(prim: dict) -> list[dict]:
    """圆角矩形 → 闭合的直线/圆弧段，可直接交给 ``_create_arc_ring``。"""
    if prim.get("type") != "rounded_rectangle":
        raise ValueError(f"不是 rounded_rectangle 图元：{prim.get('type')!r}")
    cx, cy = prim["center"]
    hw = 0.5 * float(prim["size"][0])
    hh = 0.5 * float(prim["size"][1])
    rad = float(prim["corner_radius"])
    if rad <= 0:
        pts = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        segs = [_cbit_line(pts[i], pts[(i + 1) % 4]) for i in range(4)]
    else:
        if rad > min(hw, hh):
            raise ValueError(f"圆角 {rad} 超过半宽/半高 {hw},{hh}")
        kx, ky = hw - rad, hh - rad
        segs = [
            _cbit_line((-kx, -hh), (kx, -hh)),
            _cbit_arc((kx, -ky), rad, -90.0, 0.0),
            _cbit_line((hw, -ky), (hw, ky)),
            _cbit_arc((kx, ky), rad, 0.0, 90.0),
            _cbit_line((kx, hh), (-kx, hh)),
            _cbit_arc((-kx, ky), rad, 90.0, 180.0),
            _cbit_line((-hw, ky), (-hw, -ky)),
            _cbit_arc((-kx, -ky), rad, 180.0, 270.0),
        ]
    if abs(cx) > 1e-15 or abs(cy) > 1e-15:
        segs = _cbit_translate_segments(segs, cx, cy)
    return segs


def _cbit_arc_between(center, radius, p0, p1) -> dict:
    """从 ``p0`` 到 ``p1`` 走短弧的 arc 段。"""
    a0 = math.atan2(p0[1] - center[1], p0[0] - center[0])
    a1 = math.atan2(p1[1] - center[1], p1[0] - center[0])
    sweep = a1 - a0
    while sweep > math.pi:
        sweep -= 2.0 * math.pi
    while sweep < -math.pi:
        sweep += 2.0 * math.pi
    return {"type": "arc", "c": [float(center[0]), float(center[1])],
            "r": float(radius), "a0": a0, "a1": a0 + sweep,
            "ccw": bool(sweep > 0)}


def _cbit_fillet_segments(prim: dict) -> list[dict]:
    """凹角补片 → 闭合段：直线 → 凹角弧 → 蚀刻圆短弧。"""
    if prim.get("type") != "corner_fillet":
        raise ValueError(f"不是 corner_fillet 图元：{prim.get('type')!r}")
    return [
        _cbit_line(prim["corner"], prim["line_point"]),
        _cbit_arc_between(prim["arc_center"], prim["r"],
                          prim["line_point"], prim["circle_point"]),
        _cbit_arc_between((0.0, 0.0), prim["outer_r"],
                          prim["circle_point"], prim["corner"]),
    ]


def _cbit_primitive_segments(prim: dict) -> list[dict]:
    """任意 Cbit 蚀刻图元 → 闭合段列表。"""
    if prim.get("type") == "rounded_rectangle":
        return _cbit_rounded_rect_segments(prim)
    if prim.get("type") == "corner_fillet":
        return _cbit_fillet_segments(prim)
    raise ValueError(f"不支持的 Cbit 配方图元：{prim.get('type')!r}")


def _cbit_feature_points(r_pad: float, feed_width: float,
                         gap: float) -> list[tuple[float, float]]:
    """``cbit_gap_CD`` 的两个解析角点（实例局部坐标）。"""
    hg = 0.5 * float(feed_width) + float(gap)
    outer_r = float(r_pad) + float(gap)
    if hg >= outer_r:
        raise ValueError("脖子侧边已达到/超过蚀刻圆半径，C/D 交点不存在")
    yg = -math.sqrt(max(outer_r ** 2 - hg * hg, 0.0))
    return [(-hg, yg), (hg, yg)]


def _cbit_arc_points(center, radius, p0, p1, n=8):
    """短弧上的采样点（不含起点，含终点）。"""
    a0 = math.atan2(p0[1] - center[1], p0[0] - center[0])
    a1 = math.atan2(p1[1] - center[1], p1[0] - center[0])
    sweep = a1 - a0
    while sweep > math.pi:
        sweep -= 2.0 * math.pi
    while sweep < -math.pi:
        sweep += 2.0 * math.pi
    return [(center[0] + radius * math.cos(a0 + sweep * k / n),
             center[1] + radius * math.sin(a0 + sweep * k / n))
            for k in range(1, n + 1)]


def _cbit_fillet_ring(prim: dict, n: int = 8) -> list[tuple[float, float]]:
    """凹角补片的闭合折线（只用于运行时验收，不建面）。"""
    ring = [tuple(prim["corner"]), tuple(prim["line_point"])]
    ring += _cbit_arc_points(prim["arc_center"], prim["r"],
                             prim["line_point"], prim["circle_point"], n)
    ring += _cbit_arc_points((0.0, 0.0), prim["outer_r"],
                             prim["circle_point"], prim["corner"], n)
    return ring


def _cbit_polygon_sdf(x: float, y: float, ring) -> float:
    """点到闭合折线的有符号距离：内部为负，外部为正。"""
    inside = False
    best = float("inf")
    n = len(ring)
    for k in range(n):
        x0, y0 = ring[k]
        x1, y1 = ring[(k + 1) % n]
        dx, dy = x1 - x0, y1 - y0
        length2 = dx * dx + dy * dy
        if length2 > 0.0:
            t = ((x - x0) * dx + (y - y0) * dy) / length2
            t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
            best = min(best, math.hypot(x - (x0 + t * dx), y - (y0 + t * dy)))
        if ((y0 > y) != (y1 > y)) and (
                x < (x1 - x0) * (y - y0) / (y1 - y0) + x0):
            inside = not inside
    return -best if inside else best


def _cbit_primitive_sdf(x: float, y: float, prim: dict) -> float:
    """有符号距离：圆用解析式，圆角矩形用 rounded-box SDF，补片按折线。"""
    if prim["type"] == "corner_fillet":
        return _cbit_polygon_sdf(x, y, _cbit_fillet_ring(prim))
    cx, cy = prim["center"]
    if prim["type"] == "circle":
        return math.hypot(x - cx, y - cy) - float(prim["r"])
    hw = 0.5 * float(prim["size"][0])
    hh = 0.5 * float(prim["size"][1])
    rad = float(prim["corner_radius"])
    qx = abs(x - cx) - (hw - rad)
    qy = abs(y - cy) - (hh - rad)
    outside = math.hypot(max(qx, 0.0), max(qy, 0.0))
    inside = min(max(qx, qy), 0.0)
    return outside + inside - rad


def _cbit_recipe_params(inst: dict) -> dict:
    """网表实例 → 配方参数；只覆盖网表实际携带的可变参数。"""
    params = dict(CBIT_RECIPE_DEFAULTS)
    for key in ("r_pad", "feed_width", "gap"):
        value = inst.get(f"{key}_um")
        if value is None:
            raise CbitRecipeError(f"{inst.get('name')}: 缺 {key}_um")
        params[key] = float(value)
    if inst.get("bar_width_um") is not None:
        params["bar_width"] = float(inst["bar_width_um"])
    if inst.get("neck_fillet_um") is not None:
        params["neck_fillet"] = float(inst["neck_fillet_um"])
    return params


def _cbit_recipe_check(inst: dict, prims: list[dict],
                       features_by_owner: dict) -> dict:
    """图元配方对网表 ``etch`` 局部环的验收（纯标准库）。

    最大偏差取并集 SDF 在每个轮廓点上的绝对值；特征点差取
    ``cbit_gap_CD`` 解析点与网表 ``features`` 的最近距离（世界坐标）。
    """
    name = str(inst.get("name"))
    rows = [r for r in inst.get("local_contours") or [] if r.get("row") == "etch"]
    rings = (rows[0].get("local_rings") if rows else None) or []
    ring = (rings[0].get("exterior") if rings else None) or []
    if len(ring) < 3:
        return {"pass": False, "max_deviation_um": float("inf"),
                "feature_delta_um": float("inf"),
                "reasons": [f"{name}: 缺 etch 局部轮廓，无法验收"]}

    worst = 0.0
    for point in ring:
        x, y = float(point[0]), float(point[1])
        worst = max(worst, abs(min(_cbit_primitive_sdf(x, y, p) for p in prims)))

    reasons = []
    if not math.isfinite(worst) or worst > CBIT_RECIPE_MAX_DEVIATION_UM:
        reasons.append(
            f"{name}: 图元 vs 蚀刻轮廓最大偏差 {worst:.6g} µm > "
            f"{CBIT_RECIPE_MAX_DEVIATION_UM} µm")

    feature_delta = 0.0
    got = features_by_owner.get(name) or []
    if got:
        params = _cbit_recipe_params(inst)
        local = _cbit_feature_points(params["r_pad"], params["feed_width"],
                                     params["gap"])
        ang, ox, oy = _inst_frame(inst)
        th = math.radians(ang)
        ca, sa = math.cos(th), math.sin(th)
        for x, y in local:
            wx = ox + x * ca - y * sa
            wy = oy + x * sa + y * ca
            feature_delta = max(
                feature_delta, min(math.hypot(wx - gx, wy - gy)
                                   for gx, gy in got))
        if not math.isfinite(feature_delta) \
                or feature_delta > CBIT_RECIPE_MAX_FEATURE_DELTA_UM:
            reasons.append(
                f"{name}: cbit_gap_CD 特征点差 {feature_delta:.6g} µm > "
                f"{CBIT_RECIPE_MAX_FEATURE_DELTA_UM} µm")

    return {"pass": not reasons, "max_deviation_um": worst,
            "feature_delta_um": feature_delta, "reasons": reasons}


def cbit_etch_recipe_plan(netlist: dict, enabled: bool = False,
                          raw_etch: bool = False) -> dict:
    """检查能否用 Cbit 图元配方替换 C 组合并轮廓；不改任何状态。

    只有 ``enabled``、``merged_etches`` 的 C 组可用、provenance 恰是这些
    Cbit 的 ``etch_<name>``、面数与实例数一致、每颗 Cbit 逐点验收通过，
    才返回 ``use=True``。任何一条不过都返回 ``use=False`` 和原因。
    """
    plan = {"use": False, "instances": [], "by_owner": {}, "group": None,
            "chip": None, "reasons": [], "max_deviation_um": None,
            "feature_delta_um": None}
    if not enabled:
        return plan
    if raw_etch:
        plan["reasons"].append("--raw-etch 指定原始轮廓，不启用图元配方")
        return plan
    cbits = [i for i in netlist.get("instances") or []
             if str(i.get("kind")) == "cbit"]
    if not cbits:
        plan["reasons"].append("网表没有 cbit 实例")
        return plan
    groups = {str(i.get("etch_group") or "") for i in cbits}
    if len(groups) != 1 or "" in groups:
        plan["reasons"].append(f"cbit 的 etch_group 不唯一：{sorted(groups)}")
        return plan
    gname = groups.pop()
    group = next((g for g in merged_etch_groups(netlist)
                  if str(g.get("group")) == gname), None)
    if group is None:
        plan["reasons"].append(f"merged_etches 缺 {gname}")
        return plan
    if group.get("status") != "ok":
        plan["reasons"].append(f"merged_etch {gname} status={group.get('status')}")
        return plan
    prov = {str(n) for n in group.get("provenance") or []}
    expect = {f"etch_{c['name']}" for c in cbits}
    if prov != expect:
        plan["reasons"].append(
            f"{gname} provenance 与 cbit 轮廓不一致：多 {sorted(prov - expect)} "
            f"缺 {sorted(expect - prov)}")
        return plan
    surfaces = group.get("merged_surfaces") or []
    if len(surfaces) != len(cbits):
        plan["reasons"].append(
            f"{gname} 面数 {len(surfaces)} != cbit 数 {len(cbits)}")
        return plan
    chips = {str(c.get("chip")) for c in cbits}
    if len(chips) != 1:
        plan["reasons"].append(f"cbit 分属多片芯片：{sorted(chips)}")
        return plan
    if group.get("chip") is not None and str(group.get("chip")) not in chips:
        plan["reasons"].append(
            f"{gname} chip={group.get('chip')} 与 cbit 芯片 {sorted(chips)} 不一致")
        return plan
    gz = float(group.get("z_um", 0.0))
    bad_z = [str(c.get("name")) for c in cbits
             if abs(float(c.get("z_um", 0.0)) - gz) > 1e-9]
    if bad_z:
        plan["reasons"].append(f"cbit z 与 {gname} 不一致：{bad_z}")
        return plan

    features_by_owner: dict[str, list[tuple[float, float]]] = {}
    for f in netlist.get("features") or []:
        if f.get("class") == "cbit_gap_CD":
            xy = f.get("xy") or (0.0, 0.0)
            features_by_owner.setdefault(str(f.get("owner")), []).append(
                (float(xy[0]), float(xy[1])))

    entries = []
    for c in cbits:
        try:
            params = _cbit_recipe_params(c)
            prims = _cbit_etch_primitives(**params)
        except (ValueError, CbitRecipeError) as exc:
            plan["reasons"].append(f"{c.get('name')}: {exc}")
            return plan
        check = _cbit_recipe_check(c, prims, features_by_owner)
        if not check["pass"]:
            plan["reasons"].extend(check["reasons"])
            return plan
        entries.append({"name": str(c["name"]), "inst": c, "params": params,
                        "prims": prims, "check": check})

    plan.update(
        use=True, group=gname, chip=chips.pop(), instances=entries,
        by_owner={e["name"]: e for e in entries},
        max_deviation_um=max(e["check"]["max_deviation_um"] for e in entries),
        feature_delta_um=max(e["check"]["feature_delta_um"] for e in entries))
    return plan


def _cbit_pad_check(inst: dict, prims: list[dict]) -> dict:
    """金属 pad 图元对网表 ``pad`` 局部环的验收（纯标准库）。"""
    name = str(inst.get("name"))
    rows = [r for r in inst.get("local_contours") or [] if r.get("row") == "pad"]
    rings = (rows[0].get("local_rings") if rows else None) or []
    ring = (rings[0].get("exterior") if rings else None) or []
    if len(ring) < 3:
        return {"pass": False, "max_deviation_um": float("inf"),
                "reasons": [f"{name}: 缺 pad 局部轮廓，无法验收"]}
    worst = 0.0
    for point in ring:
        x, y = float(point[0]), float(point[1])
        worst = max(worst, abs(min(_cbit_primitive_sdf(x, y, p) for p in prims)))
    if not math.isfinite(worst) or worst > CBIT_RECIPE_MAX_DEVIATION_UM:
        return {"pass": False, "max_deviation_um": worst,
                "reasons": [
                    f"{name}: 金属图元 vs pad 轮廓最大偏差 {worst:.6g} µm > "
                    f"{CBIT_RECIPE_MAX_DEVIATION_UM} µm"]}
    return {"pass": True, "max_deviation_um": worst, "reasons": []}


def cbit_pad_recipe_plan(netlist: dict, enabled: bool = False) -> dict:
    """检查能否用图元配方替换 Cbit 金属 pad；不改任何状态。

    只检查 ``local_contours.pad`` 的稳态轮廓；没有 ``merged_etches`` 依赖。
    """
    plan = {"use": False, "instances": [], "by_owner": {}, "reasons": [],
            "max_deviation_um": None}
    if not enabled:
        return plan
    cbits = [i for i in netlist.get("instances") or []
             if str(i.get("kind")) == "cbit"]
    if not cbits:
        plan["reasons"].append("网表没有 cbit 实例")
        return plan
    entries = []
    for c in cbits:
        try:
            params = _cbit_recipe_params(c)
            prims = _cbit_pad_primitives(
                r_pad=params["r_pad"], bar_width=params["bar_width"],
                bar_length=params["bar_length"],
                feed_width=params["feed_width"],
                neck_length=params["neck_length"],
                fillet=params["fillet"], neck_fillet=params["neck_fillet"])
        except (ValueError, CbitRecipeError) as exc:
            plan["reasons"].append(f"{c.get('name')}: {exc}")
            return plan
        check = _cbit_pad_check(c, prims)
        if not check["pass"]:
            plan["reasons"].extend(check["reasons"])
            return plan
        entries.append({"name": str(c["name"]), "inst": c, "params": params,
                        "prims": prims, "check": check})
    plan.update(use=True, instances=entries,
                by_owner={e["name"]: e for e in entries},
                max_deviation_um=max(e["check"]["max_deviation_um"]
                                     for e in entries))
    return plan


def _cbit_delete_created(modeler, names) -> None:
    """逐个删除建了一半的图元；对象已被布尔消耗时忽略该名字。"""
    for name in names:
        if not name:
            continue
        try:
            modeler.delete([name])
        except Exception:                               # noqa: BLE001
            pass


def _cbit_etch_contour_segments(prims: list[dict]) -> list[dict]:
    """etch 并集边界 → 一条闭合的直线/圆弧段。

    不再建 3 个 sheet 再 unite（AEDT 会吃掉输入且不留结果）。边界直接由
    圆（真弧）、bar 直边/1.5 端弧、脖子直边组成；bar/圆交点是**真弧端点**，
    邻接弧段很长，post-unite fillet 的 1.26 µm 切点长度有余量。
    """
    disk, bar, neck = prims[0], prims[1], prims[2]
    R = float(disk["r"])
    length, width = (float(v) for v in bar["size"])
    fr = float(bar["corner_radius"])
    nc = neck["center"]
    nw = float(neck["size"][0])
    nh = float(neck["size"][1])
    hx, hy = 0.5 * length, 0.5 * width
    ex, ey = hx - fr, hy - fr
    xi = math.sqrt(max(R * R - hy * hy, 0.0))
    hw = 0.5 * nw
    y_cd = -math.sqrt(max(R * R - hw * hw, 0.0))
    y_edge = float(nc[1]) - 0.5 * nh
    if not (0.0 < hy < R and 0.0 < hw < xi and y_edge < y_cd < -hy):
        raise ValueError("Cbit etch 轮廓参数退化")

    segs = [
        _cbit_line((-(ex if fr > 0 else hx), hy), (-xi, hy)),
        _cbit_arc_between((0.0, 0.0), R, (-xi, hy), (xi, hy)),
        _cbit_line((xi, hy), (ex if fr > 0 else hx, hy)),
    ]
    if fr > 0:
        segs += [
            _cbit_arc_between((ex, ey), fr, (ex, hy), (hx, ey)),
            _cbit_line((hx, ey), (hx, -ey)),
            _cbit_arc_between((ex, -ey), fr, (hx, -ey), (ex, -hy)),
        ]
    else:
        segs.append(_cbit_line((hx, hy), (hx, -hy)))
    segs += [
        _cbit_line((ex if fr > 0 else hx, -hy), (xi, -hy)),
        _cbit_arc_between((0.0, 0.0), R, (xi, -hy), (hw, y_cd)),
        _cbit_line((hw, y_cd), (hw, y_edge)),
        _cbit_line((hw, y_edge), (-hw, y_edge)),
        _cbit_line((-hw, y_edge), (-hw, y_cd)),
        _cbit_arc_between((0.0, 0.0), R, (-hw, y_cd), (-xi, -hy)),
        _cbit_line((-xi, -hy), (-(ex if fr > 0 else hx), -hy)),
    ]
    if fr > 0:
        segs += [
            _cbit_arc_between((-ex, -ey), fr, (-ex, -hy), (-hx, -ey)),
            _cbit_line((-hx, -ey), (-hx, ey)),
            _cbit_arc_between((-ex, ey), fr, (-hx, ey), (-ex, hy)),
        ]
    else:
        segs.append(_cbit_line((-hx, -hy), (-hx, hy)))
    return segs


def _build_cbit_etch_recipe(hfss, inst: dict, prims: list[dict]) -> str:
    """建 1 条闭合 etch 轮廓（圆真弧 + bar + 脖子），不 unite。"""
    modeler = hfss.modeler
    base = f"etch_{inst['name']}"
    try:
        segs = _cbit_etch_contour_segments(prims)
    except ValueError as exc:
        raise CbitRecipeError(f"{inst['name']}: {exc}") from exc
    made = _create_arc_ring(modeler, base, segs, 0.0)
    if made is None:
        raise CbitRecipeError(f"{inst['name']}: 蚀刻轮廓建面失败")
    return made


def _build_cbit_pad_recipe(hfss, inst: dict, prims: list[dict]) -> str:
    """在实例 CS 里建金属 pad 图元并 unite，返回金属对象名（``pad_<inst>``）。"""
    modeler = hfss.modeler
    base = f"pad_{inst['name']}"
    created: list[str] = []
    try:
        disk = prims[0]
        made = _create_circle_ring(
            modeler, base, {"center": disk["center"], "radius": disk["r"]}, 0.0)
        if made is None:
            raise CbitRecipeError(f"{inst['name']}: 金属 CreateCircle 失败")
        created.append(made)
        for prim in prims[1:]:
            name = f"{base}__{prim['name']}"
            made = _create_arc_ring(
                modeler, name, _cbit_primitive_segments(prim), 0.0)
            if made is None:
                raise CbitRecipeError(
                    f"{inst['name']}: 金属图元 {prim['name']} 建面失败")
            created.append(made)
        try:
            ok = modeler.unite(created)
        except Exception as exc:                        # noqa: BLE001
            raise CbitRecipeError(
                f"{inst['name']}: 金属 unite 异常 {type(exc).__name__}: {exc}"
            ) from exc
        alive = set(_all_object_names(hfss))
        leftovers = [n for n in created[1:] if n in alive]
        if not ok or leftovers or created[0] not in alive:
            raise CbitRecipeError(
                f"{inst['name']}: 金属 unite 失败，残留 {leftovers[:3]}")
        return created[0]
    except CbitRecipeError:
        _cbit_delete_created(modeler, created)
        raise
    except Exception as exc:                            # noqa: BLE001
        _cbit_delete_created(modeler, created)
        raise CbitRecipeError(
            f"{inst['name']}: {type(exc).__name__}: {exc}") from exc


def _cbit_disable(plan: dict, reason: str) -> dict:
    """把已通过验收的配方计划改成回退，并保留原因。"""
    plan = dict(plan)
    plan["use"] = False
    plan["reasons"] = list(plan.get("reasons") or []) + [reason]
    return plan


def negative_sheet_counts(netlist: dict, raw_etch: bool = False) -> dict:
    """离线统计负片张数：合并面 + 仍按 raw 建的 sheet。"""
    sheets = construct_sheets(netlist)
    use_merged, merged, drop, failures = merged_etch_plan(netlist, raw_etch)
    raw = [s for s in sheets if s["subtract"]
           and (not use_merged or s["name"] not in drop)]
    return {"merged": len(merged), "raw": len(raw),
            "total": len(merged) + len(raw), "failures": failures}


def sheet_global_rings(sheet: dict, sagitta_um: float = NETLIST_ARC_SAGITTA_UM):
    """构造片的全局坐标折线环（离线核对 / 间隙用）。"""
    ang, ox, oy = sheet["frame"]
    if sheet.get("segments"):
        return [transform_points(segments_to_ring(sheet["segments"], sagitta_um), ang, ox, oy)]
    out = []
    for ring in sheet["rings"]:
        pts, _arcs = _ring_points_and_arcs(ring)
        body = pts[:-1] if pts and pts[0] == pts[-1] else pts
        out.append(transform_points([tuple(p) for p in body], ang, ox, oy))
    return out


# ---------------- 特征类倒角目标（由参数算，不读烤熟坐标） ----------------

def _purcell_filter(netlist: dict) -> dict:
    """唯一的 bus_host 实例；缺失是网表合同错误，不抛 StopIteration。"""
    for i in netlist.get("instances") or []:
        if _declared_role(netlist, i) == "bus_host":
            return i
    raise ValueError("netlist contract: 缺 bus_host（purcell_filter）实例")


def feature_fillet_targets(netlist: dict):
    """把网表顶层 ``features`` 按芯片分组：``{"ground_<chip>": [{class,owner,xy}]}``。

    坐标与分组顺序由导出端写好，渲染端不再按 kind 重算。
    """
    out: dict[str, list[dict]] = {}
    for f in netlist.get("features") or []:
        xy = f.get("xy") or [0.0, 0.0]
        out.setdefault(f"ground_{f.get('chip')}", []).append(
            {"class": f.get("class"), "owner": f.get("owner"),
             "xy": [round(float(xy[0]), 6), round(float(xy[1]), 6)]})
    return out


# ---------------- 端口（公式） / 空气桥（种子） ----------------

def netlist_ports(netlist: dict):
    """按端口公式在所属实例的帧里解析端口 sheet + 积分线（全局坐标）。

    ``attach = "<实例>.<pin>"`` 指向实例；公式是数值（µm），不再读 PF 参数，
    也不认 kind。任何实例声明的端口都走同一条路径。
    """
    by_name = {i.get("name"): i for i in netlist.get("instances") or []}
    chips = netlist.get("chips") or {}
    out = []
    for p in netlist.get("ports") or []:
        f = p.get("formula") or {}
        owner = str(p.get("attach") or "").split(".", 1)[0]
        inst = by_name.get(owner)
        if inst is None:
            raise ValueError(
                f"port {p.get('name')}: attach 指向未知实例 {owner!r}")
        ang, ox, oy = _inst_frame(inst)
        o = int(f.get("orientation", 1))
        x_end = float(f["x_end_um"])
        y = float(f.get("y_um", 0.0))
        w = float(f["width_um"])
        g = float(f["gap_um"])
        xa = x_end if o > 0 else x_end - g
        xb = xa + g
        quad = transform_points(
            [(xa, y - w / 2), (xb, y - w / 2), (xb, y + w / 2), (xa, y + w / 2)],
            ang, ox, oy)
        s, e = transform_points([(x_end, y), (x_end + o * g, y)], ang, ox, oy)
        chip = p.get("chip") or inst.get("chip")
        out.append({"name": p["name"], "chip": chip,
                    "z_um": float((chips.get(chip) or {}).get("z_um", 0.0)),
                    "quad": [[round(x, 6), round(y, 6)] for x, y in quad],
                    "intline": {"start": [round(s[0], 6), round(s[1], 6)],
                                "end": [round(e[0], 6), round(e[1], 6)]},
                    "z0_ohm": float(p.get("z0_ohm", 50.0))})
    return out


def netlist_bridge_items(netlist: dict, skip_segments=None):
    """种子 → 旧 build_bridges 认的逐座条目（每颗种子一个 segment 名，
    build_bridges 内按等距 run 建 1 座 + DuplicateAlongLine）。

    ``skip_segments``：``--native-build`` 时由图元配方覆盖的桥 run；这些
    种子不再展开，避免与 ``build_native_recipes`` 重复建。
    """
    br = netlist.get("bridges") or {}
    sizes = br.get("sizes") or {}
    chips = netlist.get("chips") or {}
    skip = set(skip_segments or ())
    items, used = [], {}
    for sd in br.get("seeds") or []:
        n = int(sd.get("n") or 0)
        if n <= 0:
            continue
        seg_key = str(sd.get("segment") or sd.get("group") or "")
        if seg_key in skip:
            continue
        if str(sd.get("orientation", "x")) != "x":
            raise NotImplementedError(f"bridge seed {sd.get('segment')}: orientation "
                                      f"{sd.get('orientation')} 未支持")
        key = str(sd["size_key"])
        if key not in sizes:
            raise ValueError(f"bridges.sizes 缺 {key}")
        z = sizes[key]
        grp = str(sd.get("group") or sd["segment"])
        used[grp] = used.get(grp, 0) + 1
        segname = grp if used[grp] == 1 else f"{grp}_s{used[grp] - 1}"
        pitch = float(sd.get("pitch") or br.get("pitch_um") or 200.0)
        x0, y0 = float(sd["seed"]["s0_um"]), float(sd["seed"]["y_um"])
        chip = sd.get("chip", "C_chip")
        for k in range(n):
            items.append({"name": f"AB_{segname}_{k}", "segment": segname, "tag": segname,
                          "xc": x0 + k * pitch, "yc": y0, "key": key,
                          "a": z["a"], "b": z["b"], "c": z["c"], "d": z["d"], "s": z["s"],
                          "h": z["h"], "orient": "x", "chip": chip,
                          "z_um": float((chips.get(chip) or {}).get("z_um", 0.0))})
    return items


def legacy_merge_group_pairs(name: str, g: dict):
    """旧网表没有 ``joins`` 时的成对 unite 顺序。"""
    order = list(g.get("order") or g.get("members") or [])
    grounds = [m for m in order if str(m).startswith("ground_")]
    rest = [m for m in order if m not in grounds]
    if len(grounds) != 1:
        raise ValueError(f"merge group {g.get('name')}: 须恰有一个地成员")
    gnd = grounds[0]
    pairs = []
    if "bus" in rest:
        for m in rest:
            if m != "bus":
                pairs.append((name, "bus", m))
        pairs.append((name, gnd, "bus"))
    else:
        for m in rest:
            pairs.append((name, gnd, m))
    return pairs


def _merge_group_pairs(netlist: dict):
    """splice.merge_groups → [(group_key, blank, tool), ...]（成员名）。

    v2 组带显式 ``joins``，由组件/装配声明，渲染端只按它 unite；旧网表
    没有 ``joins`` 时走 ``legacy_merge_group_pairs``。``unite_with=None``
    的组（Q 层、Cbit 岛）不出步骤。
    """
    pairs = []
    for idx, g in enumerate((netlist.get("splice") or {}).get("merge_groups") or []):
        if not g.get("pairwise_unite"):
            continue
        # 组键带序号：组名缺失或重名时也不会让两个组的批跨组融合。
        name = f"{idx}:{g.get('name') or ''}"
        joins = g.get("joins")
        if isinstance(joins, list) and joins:
            for join in joins:
                if not isinstance(join, dict):
                    raise ValueError(f"merge group {g.get('name')}: joins 项不是对象")
                blank = str(join.get("blank") or "")
                tools = join.get("tools")
                if not blank or not isinstance(tools, list):
                    raise ValueError(f"merge group {g.get('name')}: joins 缺 blank/tools")
                pairs.extend((name, blank, str(tool)) for tool in tools)
            continue
        pairs.extend(legacy_merge_group_pairs(name, g))
    return pairs


def unite_steps(netlist: dict):
    """splice.merge_groups → 成对 unite 序列 [(blank, tool), ...]（成员名）。

    顺序合同不变；渲染端可用 ``unite_batches`` 把同组、同 blank 的连续对
    合成一次 ``modeler.unite([...])``，失败再退回本序列逐对执行。
    """
    return [(blank, tool) for _, blank, tool in _merge_group_pairs(netlist)]


def unite_batches(netlist: dict):
    """把成对序列按「同 merge group、同 blank、连续」分组为可批量 unite 的批。

    返回 ``[{"group": str, "blank": str, "tools": [str, ...]}, ...]``；
    展平后的 (blank, tool) 序列与 ``unite_steps`` 逐项相同。组边界始终断开，
    所以 PF 的 bus 批、地批和谐振器/Cbit 批不会跨组融合。
    """
    batches = []
    for group, blank, tool in _merge_group_pairs(netlist):
        last = batches[-1] if batches else None
        if last and last["group"] == group and last["blank"] == blank:
            last["tools"].append(tool)
        else:
            batches.append({"group": group, "blank": blank, "tools": [tool]})
    return batches


def _pairwise_unite_batches(steps):
    """逐对序列 → 每对一批（默认路径，等价于 ac4217d 的逐对 unite）。"""
    return [{"group": "", "blank": blank, "tools": [tool]} for blank, tool in steps]


def _unite_batch_plan(netlist: dict, steps, batch: bool):
    """默认按组/blank 合并连续对；``--no-unite-batch`` 回到逐对。"""
    return unite_batches(netlist) if batch else _pairwise_unite_batches(steps)


# =====================================================================
# 步骤 2：render_netlist —— 干净网表直接建 AEDT 模型
#   相对 CS → 构造 → 卫生（已在构造里做） → 减负片 → unite（成对，按
#   merge_groups） → 特征类 1.5 µm 倒角（修好的顶点选择） → 端口（公式）
#   → 种子桥 + DuplicateAlongLine
# =====================================================================

def _instance_cs(hfss, inst: dict, z_um: float) -> str:
    """在实例原点建相对坐标系（x 轴按 orientation 转），返回 CS 名。"""
    ang, ox, oy = _inst_frame(inst)
    th = math.radians(ang)
    name = f"CS_{inst['name']}"
    hfss.modeler.create_coordinate_system(
        origin=[ox, oy, z_um], reference_cs="Global", name=name, mode="axis",
        x_pointing=[math.cos(th), math.sin(th), 0], y_pointing=[-math.sin(th), math.cos(th), 0])
    return name


def _set_wcs(hfss, name: str):
    global _PART_CS
    hfss.modeler.set_working_coordinate_system(name)
    _PART_CS = name


def _build_primitive_face(hfss, sheet: dict):
    """Flip 金属面：图元逐个 Draw，再 unite 成一个以 sheet 名命名的对象。"""
    rec = {"name": str(sheet["name"]), "primitives": sheet["primitives"]}
    try:
        return _native_build_recipe_group(hfss, rec)
    except NativeError as exc:
        raise NativeError(f"flip face {sheet['name']}: {exc}") from exc


def _draw_local_sheet(hfss, sheet: dict):
    """在当前（实例）坐标系里画一张 sheet，z=0（CS 原点已在芯片 z）。"""
    if sheet.get("primitives"):
        return _build_primitive_face(hfss, sheet)
    if sheet.get("segments"):
        obj = {"name": sheet["name"], "segments": sheet["segments"], "z_um": 0.0,
               "rings": [[list(p) for p in segments_to_ring(sheet["segments"])]]}
        made = add_polyline_segments(hfss.modeler, obj)
    else:
        made = add_sheet(hfss.modeler, sheet["name"], sheet["rings"], 0.0)
    return getattr(made, "name", made)


def _draw_ground(hfss, chip: str, info: dict) -> str:
    x0, y0, x1, y1 = (float(v) for v in info["ground_plan_um"])
    return add_ground(hfss.modeler, chip, {"ground": [x0, y0, x1, y1],
                                           "z_um": float(info.get("z_um", 0.0))})


def _etch_names(items):
    """把负片记录归一成 AEDT 对象名列表。

    ``etches`` 里存 ``(对象名, etch_group)``（``--keep-etch`` 合并需要组名），
    而 ``subtract`` / ``delete`` 只接受对象名。纯名字原样保留，顺序不变。
    """
    return [item[0] if isinstance(item, (tuple, list)) else item
            for item in items or []]


def _draw_sheet_list(hfss, sheets, metals, etches, name_of, failures,
                     metal_fillets=None):
    """在当前 CS 里画一组 sheet；返回 [(sheet, 对象名或 None)]，顺序不变。

    负片进 ``etches`` 时记 ``(对象名, etch_group)``：``--keep-etch`` 的
    合并粒度来自网表声明，不再解析对象名。``metal_fillets`` 非 None 时，
    带 ``fillet_points`` 的金属面追加一条后倒角任务（世界坐标在切回
    Global 后算）。
    """
    drawn = []
    for sh in sheets:
        made = _draw_local_sheet(hfss, sh)
        if not made:
            failures.append(f"construct {sh['name']}")
            drawn.append((sh, None))
            continue
        if sh["subtract"]:
            etches.setdefault(sh["chip"], []).append(
                (made, sh.get("etch_group") or f"etch_{sh['chip']}"))
        else:
            metals.setdefault(sh["chip"], []).append(made)
            if metal_fillets is not None and sh.get("fillet_points"):
                metal_fillets.append({
                    "object": made,
                    "points": [list(p) for p in sh["fillet_points"]],
                    "radius_um": float(sh.get("fillet_radius_um") or 1.5),
                    "frame": tuple(sh["frame"]),
                })
        if sh.get("member"):
            name_of[sh["member"]] = made
        drawn.append((sh, made))
    return drawn


def _apply_flip_fillets(hfss, tasks, failures, batch_size: int = 1,
                        fast_table: bool = False):
    """对已 unite 的 Flip 金属面按世界坐标做后倒角；失败记入 failures。"""
    done = fail = 0
    for task in tasks or []:
        obj = task["object"]
        frame = task.get("frame") or (0.0, 0.0, 0.0)
        local = [(float(p[0]), float(p[1])) for p in task.get("points") or []]
        if not local:
            continue
        world = transform_points(local, *frame)
        d, f = fillet_after_unite(
            hfss, obj, world, radius_um=float(task.get("radius_um") or 1.5),
            batch_size=max(1, int(batch_size)), fast_table=bool(fast_table))
        done += d
        fail += f
        if f:
            failures.append(f"fillet {obj}: {f} 个后倒角未倒")
    return done, fail


def _duplicate_sheet(hfss, source: str, dx_um: float, n_total: int):
    """沿 +x 复制一张模板 sheet，返回 (新对象名列表, None) 或 (None, 原因)。

    AEDT 的 ``Numclones`` 在 2024.2 上对单对象实测是“新增份数”而不是
    “含原始的总数”（传 2 得到 2 个新对象），和桥的种子复制不同。这里不猜
    语义：用调用前后的对象名差集数实际新增数，先按 ``n_total`` 试；若多出
    一份就删掉、按 ``n_total-1`` 重试一次。多出来的复制件必须删干净，
    绝不按返回值计数。
    """
    want = int(n_total) - 1
    if want <= 0:
        return [], None
    reason = "未执行"
    for clones in (int(n_total), int(n_total) - 1):
        if clones < 1:
            break
        before = set(_all_object_names(hfss))
        try:
            _duplicate_along_line(
                hfss.modeler, [source], [f"{float(dx_um):.6f}um", "0um", "0um"],
                clones)
        except Exception as exc:                        # noqa: BLE001
            return None, f"{type(exc).__name__}: {exc}"
        new = sorted(set(_all_object_names(hfss)) - before)
        if len(new) == want:
            return new, None
        _delete_quietly(hfss.modeler, new)
        reason = f"clones={clones} 产生 {len(new)} 个新对象，应为 {want}"
        if len(new) != want + 1:
            return None, reason
    return None, reason



def _duplicate_along_line(modeler, names, vector, clones):
    """沿向量复制；旧 pyaedt 没有 ``duplicate_assignment`` 参数时退回签名。"""
    try:
        return modeler.duplicate_along_line(
            names, vector, clones=clones, duplicate_assignment=False)
    except TypeError:
        print("[dup] duplicate_assignment 不受支持，按旧签名重试", flush=True)
        return modeler.duplicate_along_line(names, vector, clones=clones)

def _perf_record(timings: dict, name: str, seconds: float, **extra) -> None:
    timings[name] = round(timings.get(name, 0.0) + seconds, 1)
    tail = " ".join(f"{k}={v}" for k, v in extra.items())
    print(f"[perf] {name:<14} {seconds:8.1f}s" + (f"  {tail}" if tail else ""), flush=True)


def _perf_print(timings: dict) -> None:
    print("[perf] ---------- stage breakdown ----------", flush=True)
    total = float(timings.get("total") or 0.0)
    for name, sec in sorted(timings.items(), key=lambda kv: kv[1], reverse=True):
        if name == "total":
            continue
        pct = (100.0 * sec / total) if total else 0.0
        print(f"[perf] {name:<14} {sec:8.1f}s {pct:5.1f}%", flush=True)
    print(f"[perf] {'total':<14} {total:8.1f}s", flush=True)


def render_netlist(netlist: dict, cfg: dict | None = None, hfss=None,
                   with_ports: bool = True, with_bridges: bool = True,
                   with_substrate: bool = False, with_airbox: bool = False,
                   fillet: bool = True, native_build: bool = False,
                   allow_lc: bool = False) -> dict:
    """干净网表 → AEDT。不连 AEDT 时（未给 hfss 且 cfg 不要求连接）只返回构造摘要。

    ``native_build=True`` 是显式 opt-in：网表必须带 ``native_sweep``；配方
    覆盖的 trace/cut sheets 与臂桥种子不再走预计算路径。local 配方在各自
    实例的位置就地建（不排到全部静态单元/replica 之后），global 桥配方在
    bridges 步建。默认路径不变。

    ``allow_lc=True`` 只放行实验 ``cl_i`` 块（``--native-experimental-lc``）；
    局部配方仍建在锚点实例 CS 里，x 表达式已吸收实例平移。

    返回 dict：failures, unite_ok, fillet_ok, bridges_ok, 以及各类计数。
    """
    global _PART_CS
    if not is_netlist(netlist):
        raise ValueError("render_netlist expects a clean netlist")
    errs = check_netlist(netlist)
    if errs:
        raise ValueError("netlist contract failed: " + "; ".join(errs))
    if native_build:
        if not netlist.get("native_sweep"):
            raise NativeError("--native-build 需要网表带 native_sweep")
        native_errs = check_native(netlist, allow_lc=allow_lc)
        if native_errs:
            raise NativeError("native_sweep check failed: "
                              + "; ".join(native_errs[:8]))
    cfg = dict(CONFIG, **(cfg or {}))
    cfg["native_build"] = bool(native_build)
    cfg["allow_lc"] = bool(allow_lc)
    cfg["with_bridges"] = bool(with_bridges)
    # 颜色开关是模块级状态：每次渲染入口按本次 cfg 重置，--no-color 才真正生效。
    global _COLOR_ON
    _COLOR_ON = bool(cfg.get("color", True))
    # 计时从构造计划开始：之前的 t_all 在 construct_sheets 之后才起，
    # 纯 Python 的计划阶段（构造片/倒角目标/端口/桥/成对 unite/渲染计划）
    # 整段时间都不在 [perf] 表里。现在统一归入 plan 阶段。
    timings: dict[str, float] = {}
    t_all = time.perf_counter()
    t = time.perf_counter()
    skip_sheets = native_covered_sheet_names(netlist) if native_build else set()
    skip_bridges = (native_covered_bridge_segments(netlist)
                    if native_build else set())
    sheets = construct_sheets(netlist, skip_names=skip_sheets)
    use_merged, merged_sheets, drop_names, merge_failures = merged_etch_plan(
        netlist, raw_etch=bool(cfg.get("raw_etch")))
    if use_merged:
        sheets = [s for s in sheets if s["name"] not in drop_names]
    cbit_plan = cbit_etch_recipe_plan(
        netlist, enabled=bool(cfg.get("cbit_etch_primitives")),
        raw_etch=bool(cfg.get("raw_etch")))
    cbit_stash = []
    if cbit_plan["use"]:
        if not use_merged:
            cbit_plan = _cbit_disable(cbit_plan, "merged_etches 未启用")
        else:
            stash = [s for s in merged_sheets
                     if str(s.get("etch_group")) == cbit_plan["group"]]
            if len(stash) != len(cbit_plan["instances"]):
                cbit_plan = _cbit_disable(
                    cbit_plan,
                    f"待替换合并面 {len(stash)} 与 cbit 实例数 "
                    f"{len(cbit_plan['instances'])} 不一致")
            else:
                cbit_stash = stash
                merged_sheets = [
                    s for s in merged_sheets
                    if str(s.get("etch_group")) != cbit_plan["group"]]
    if cfg.get("cbit_etch_primitives") and not cbit_plan["use"]:
        print("[cbit] 图元配方不启用，保持当前轮廓："
              + "；".join(cbit_plan.get("reasons") or ["未通过验收"]),
              flush=True)
    pad_plan = cbit_pad_recipe_plan(
        netlist, enabled=bool(cfg.get("cbit_pad_primitives")))
    pad_stash = []
    if pad_plan["use"]:
        pad_names = {f"pad_{it['name']}" for it in pad_plan["instances"]}
        stash = [s for s in sheets if s["name"] in pad_names]
        if len(stash) != len(pad_plan["instances"]):
            pad_plan = _cbit_disable(
                pad_plan,
                f"待替换 pad 轮廓 {len(stash)} 与 cbit 实例数 "
                f"{len(pad_plan['instances'])} 不一致")
        else:
            pad_stash = stash
            sheets = [s for s in sheets if s["name"] not in pad_names]
    if cfg.get("cbit_pad_primitives") and not pad_plan["use"]:
        print("[cbit] 金属图元配方不启用，保持 pad 轮廓："
              + "；".join(pad_plan.get("reasons") or ["未通过验收"]),
              flush=True)
    replicas = replica_plan(netlist)
    targets = feature_fillet_targets(netlist)
    ports = netlist_ports(netlist)
    bridges = (netlist_bridge_items(netlist, skip_segments=skip_bridges)
               if with_bridges else [])
    native_recs = ((native_local_recipes(netlist) + native_bridge_recipes(netlist))
                   if native_build else [])
    native_by_owner = native_local_recipe_map(netlist) if native_build else {}
    native_plates = (native_bridge_plate_count(netlist, with_bridges=with_bridges)
                     if native_build else 0)
    steps = unite_steps(netlist)
    plan = render_plan(netlist, with_airbox=with_airbox, cfg=cfg)
    _perf_record(timings, "plan", time.perf_counter() - t,
                 sheets=len(sheets) + len(merged_sheets), unite_steps=len(steps),
                 ports=len(ports), bridges=len(bridges))
    flip_faces = [face for inst in netlist.get("instances") or []
                  for face in (inst.get("metal_primitives") or [])]
    summary = {
        "plan": plan,
        "n_sheets": len(sheets) + len(merged_sheets),
        "n_metal": sum(1 for s in sheets if not s["subtract"]),
        "n_etch": sum(1 for s in sheets if s["subtract"]) + len(merged_sheets),
        "n_merged_etch": len(merged_sheets),
        "n_circle_sheets": sum(1 for s in merged_sheets if s.get("circle")),
        "n_etch_dropped": len(drop_names) if use_merged else 0,
        "n_replica_groups": len(replicas["groups"]),
        "n_replica_copies": 0,
        "n_flip_faces": len(flip_faces),
        "n_flip_primitives": sum(len(f.get("primitives") or [])
                                 for f in flip_faces),
        "n_flip_fillet_points": sum(len(f.get("fillet_points") or [])
                                    for f in flip_faces),
        "unite_steps": steps,
        "fillet_targets": {k: len(v) for k, v in targets.items()},
        "fillet_pending": [p.get("class") for p in
                           ((netlist.get("splice") or {}).get("fillet") or {}).get("pending") or []],
        "n_ports": len(ports),
        "n_bridges_expected": len(bridges),
        "n_bridge_seeds": len({b["segment"] for b in bridges}),
    }
    if cfg.get("cbit_etch_primitives"):
        summary.update(
            cbit_etch_recipe=bool(cbit_plan["use"]),
            n_cbit_recipe_instances=(len(cbit_plan["instances"])
                                     if cbit_plan["use"] else 0),
            n_cbit_recipe_primitives=(
                len(cbit_plan["instances"])
                if cbit_plan["use"] else 0))
    if cfg.get("cbit_pad_primitives"):
        summary.update(
            cbit_pad_recipe=bool(pad_plan["use"]),
            n_cbit_pad_recipe_instances=(len(pad_plan["instances"])
                                         if pad_plan["use"] else 0),
            n_cbit_pad_recipe_primitives=(
                sum(len(it["prims"]) for it in pad_plan["instances"])
                if pad_plan["use"] else 0))
    if native_build:
        summary.update(
            native_build=True,
            n_native_recipes=len(native_recs),
            n_native_primitives=sum(len(r.get("primitives") or [])
                                    for r in native_recs),
            n_native_bridge_plates=native_plates,
        )
    if hfss is None and not cfg.get("connect"):
        timings["total"] = round(time.perf_counter() - t_all, 1)
        summary.update(live=False, failures=list(merge_failures), unite_ok=None,
                       fillet_ok=None, bridges_ok=None, timings=timings)
        tail = ""
        if native_build:
            tail = (f"；原生配方 {summary['n_native_recipes']} 个 / 图元 "
                    f"{summary['n_native_primitives']} / 桥板 "
                    f"{summary['n_native_bridge_plates']}")
        if summary["n_flip_faces"]:
            tail += (f"；Flip 图元面 {summary['n_flip_faces']} / 图元 "
                     f"{summary['n_flip_primitives']} / 后倒角点 "
                     f"{summary['n_flip_fillet_points']}")
        if cbit_plan["use"]:
            tail += (f"；Cbit 图元 {len(cbit_plan['instances'])} 颗 / "
                     f"{len(cbit_plan['instances'])} 个轮廓"
                     f"（组 {cbit_plan['group']}）")
        if cfg.get("cbit_pad_primitives") and pad_plan["use"]:
            tail += (f"；Cbit 金属 {len(pad_plan['instances'])} 颗 / "
                     f"{sum(len(it['prims']) for it in pad_plan['instances'])} 个图元")
        print(f"[render] 离线：{summary['n_sheets']} 张构造片，unite {len(steps)} 步，"
              f"倒角目标 {summary['fillet_targets']}，端口 {len(ports)}，"
              f"桥 {len(bridges)} 座（{summary['n_bridge_seeds']} 颗种子）"
              f"{tail}；合并负片 {summary['n_merged_etch']} 张"
              f"（圆面 {summary['n_circle_sheets']}）。"
              "未连 AEDT（传 hfss= 或 cfg={'connect': True}）。")
        _perf_print(timings)
        return summary

    own = hfss is None
    t = time.perf_counter()
    if own:
        _own_desktop_cfg(cfg)
        hfss = connect(cfg)
    else:
        _patch_material_check(hfss.modeler)
    _perf_record(timings, "connect", time.perf_counter() - t, own=own)
    failures = list(merge_failures)
    t0 = time.perf_counter()
    chips = netlist.get("chips") or {}
    name_of = {}                       # merge 成员名 → AEDT 对象名
    metals = {c: [] for c in chips}
    etches = {c: [] for c in chips}
    etch_keep = []                     # --keep-etch：合并后的负片名（etch_C_chip / etch_Q_chip_i）
    try:
        if native_build:
            # 变量必须在任何几何之前写进 AEDT；G2 已验证变量更新后
            # unite/fillet/PEC 仍有效。
            native_vars = _native_apply_variables(hfss, netlist,
                                                  allow_lc=allow_lc)
            print(f"[native] 变量 " + "  ".join(
                f"{k}={v:g}um" for k, v in sorted(native_vars.items())), flush=True)
        # ---- 1) 地平面（Global） ----
        t = time.perf_counter()
        _set_wcs(hfss, "Global")
        for chip, info in chips.items():
            gname = _draw_ground(hfss, chip, info)
            name_of[f"ground_{chip}"] = gname
        _perf_record(timings, "ground", time.perf_counter() - t, chips=len(chips))
        # ---- 1b) Cbit 金属 pad 图元（opt-in，建在各自实例 CS） ----
        pad_created: list[tuple[str, str]] = []
        pad_fail_reason = None
        if pad_plan["use"]:
            t = time.perf_counter()
            insts_all = {i["name"]: i for i in netlist["instances"]}
            for entry in pad_plan["instances"]:
                inst = insts_all[entry["name"]]
                z = float(inst.get("z_um", (chips.get(inst.get("chip"))
                                            or {}).get("z_um", 0.0)))
                _set_wcs(hfss, _instance_cs(hfss, inst, z))
                try:
                    made = _build_cbit_pad_recipe(hfss, inst, entry["prims"])
                except CbitRecipeError as exc:
                    pad_fail_reason = str(exc)
                    break
                pad_created.append((made, f"{entry['name']}.pad"))
            _set_wcs(hfss, "Global")
            _perf_record(timings, "cbit_pad", time.perf_counter() - t,
                         objects=len(pad_created))
            if pad_fail_reason is not None:
                _cbit_delete_created(hfss.modeler,
                                     [m for m, _ in pad_created])
                sheets.extend(pad_stash)
                print("[cbit] 金属图元建面失败，回退 pad 轮廓："
                      f"{pad_fail_reason}", flush=True)
            else:
                for made, member in pad_created:
                    inst = insts_all[member.split(".")[0]]
                    metals.setdefault(inst.get("chip"), []).append(made)
                    name_of[member] = made
                print(f"[cbit] {len(pad_created)} 颗金属 pad：圆 + 2 矩形 + "
                      f"6 凹角补片 unite 成 pad_<inst>；验收偏差 "
                      f"{pad_plan['max_deviation_um']:.6g}µm", flush=True)
        if cfg.get("cbit_pad_primitives"):
            ok_pad = bool(pad_plan["use"]) and pad_fail_reason is None
            summary.update(
                cbit_pad_recipe=ok_pad,
                n_cbit_pad_recipe_instances=(len(pad_plan["instances"])
                                             if ok_pad else 0),
                n_cbit_pad_recipe_primitives=(
                    sum(len(it["prims"]) for it in pad_plan["instances"])
                    if ok_pad else 0))
        # ---- 2) 实例相对 CS + 构造（native local 配方随实例就地建） ----
        t = time.perf_counter()
        by_inst = {}
        for sh in sheets:
            by_inst.setdefault(sh["inst"], []).append(sh)
        insts = {i["name"]: i for i in netlist["instances"]}
        replica_skip = replicas["skip"]
        replica_by_template = replicas["by_template"]
        template_drawn = {}
        native_objects: list[str] = []
        native_bridge_plates = 0
        t_native_local = 0.0
        flip_fillet_done = flip_fillet_fail = 0
        cbit_by_owner = cbit_plan["by_owner"] if cbit_plan["use"] else {}
        cbit_created: list[str] = []
        cbit_fail_reason = None
        for iname, inst in insts.items():
            if iname in replica_skip:
                continue                       # 模板建完统一复制，见下面
            group = by_inst.get(iname) or []
            native_recs_here = native_by_owner.get(iname) or []
            cbit_rec_here = cbit_by_owner.get(iname)
            if not group and not native_recs_here and not cbit_rec_here:
                continue
            z = float(inst.get("z_um", (chips.get(inst.get("chip")) or {}).get("z_um", 0.0)))
            # native owner 在非 fresh 会话里可能已有 CS；先查名字再复用，
            # 不拿 SetWCS 试探（缺失名字的 SetWCS 会污染会话）。
            cs = (_native_instance_cs(hfss, inst, z)
                  if (native_recs_here or cbit_rec_here)
                  else _instance_cs(hfss, inst, z))
            _set_wcs(hfss, cs)
            face_fillets = [] if fillet else None
            drawn = (_draw_sheet_list(hfss, group, metals, etches, name_of,
                                      failures, metal_fillets=face_fillets)
                     if group else [])
            if native_recs_here:
                tn = time.perf_counter()
                native_objects.extend(_native_build_owner_recipes(
                    hfss, native_recs_here, inst, metals, etches, name_of))
                t_native_local += time.perf_counter() - tn
            if cbit_rec_here and cbit_fail_reason is None:
                try:
                    cbit_created.append(_build_cbit_etch_recipe(
                        hfss, inst, cbit_rec_here["prims"]))
                except CbitRecipeError as exc:
                    cbit_fail_reason = str(exc)
            if iname in replica_by_template:
                template_drawn[iname] = drawn
            _set_wcs(hfss, "Global")
            if face_fillets:
                # 模板面先倒角，随后的 DuplicateAlongLine 复制件继承圆角。
                d, f = _apply_flip_fillets(
                    hfss, face_fillets, failures,
                    batch_size=max(1, int(cfg.get("fillet_batch", FILLET_BATCH_SIZE))),
                    fast_table=bool(cfg.get("fillet_fast_table", False)))
                flip_fillet_done += d
                flip_fillet_fail += f
        if native_build:
            _perf_record(timings, "native", t_native_local,
                         objects=len(native_objects))
        # 模板实例建完后，在 Global 里沿 +x 复制；复制失败只对缺的成员回退。
        replicated = 0
        for tname, drawn in template_drawn.items():
            grp = replica_by_template[tname]
            members = [m for m in grp["members"] if m != tname]
            dx = float(grp["pitch_um"][0])
            missing: dict[str, list[int]] = {}
            for idx, (sh, made) in enumerate(drawn):
                if made is None:
                    for m in members:
                        missing.setdefault(m, []).append(idx)
                    continue
                copies, err = _duplicate_sheet(hfss, made, dx, len(grp["members"]))
                if copies is None:
                    failures.append(f"replica {grp['group']} {sh['name']}: {err}")
                    print(f"[replica] {grp['group']} {sh['name']} 复制失败"
                          f"（{err}），逐个成员回退", flush=True)
                    for m in members:
                        missing.setdefault(m, []).append(idx)
                    continue
                # 复制件不进 name_of：FlipUnit 不属于任何 merge 组，倒角也只在地面上。
                if sh["subtract"]:
                    group = sh.get("etch_group") or f"etch_{sh['chip']}"
                    etches.setdefault(sh["chip"], []).extend(
                        (c, group) for c in copies)
                else:
                    metals.setdefault(sh["chip"], []).extend(copies)
                replicated += len(copies)
            for m, idxs in missing.items():
                inst = insts.get(m)
                member_sheets = by_inst.get(m) or []
                if inst is None:
                    failures.append(f"replica {grp['group']}: 成员 {m} 不在 instances")
                    continue
                z = float(inst.get("z_um",
                                    (chips.get(inst.get("chip")) or {}).get("z_um", 0.0)))
                _set_wcs(hfss, _instance_cs(hfss, inst, z))
                member_fillets = [] if fillet else None
                for idx in idxs:
                    if idx >= len(member_sheets):
                        failures.append(
                            f"replica {grp['group']} {m}: 缺第 {idx} 张 sheet 定义")
                        continue
                    _draw_sheet_list(hfss, [member_sheets[idx]], metals, etches,
                                     name_of, failures,
                                     metal_fillets=member_fillets)
                _set_wcs(hfss, "Global")
                if member_fillets:
                    d, f = _apply_flip_fillets(
                        hfss, member_fillets, failures,
                        batch_size=max(1, int(cfg.get("fillet_batch",
                                                      FILLET_BATCH_SIZE))),
                        fast_table=bool(cfg.get("fillet_fast_table", False)))
                    flip_fillet_done += d
                    flip_fillet_fail += f
            print(f"[replica] {grp['group']}: 模板 {tname}，{len(members)} 个成员"
                  f"（回退 {len(missing)} 个）", flush=True)
        summary["n_replica_copies"] = replicated
        summary["n_flip_fillet_corners"] = flip_fillet_done
        summary["n_flip_fillet_failed"] = flip_fillet_fail
        # Cbit 图元：全部建成才登记成 subtract 工具；任一颗失败就删掉已建的，
        # 把 C 组合并面放回计划，几何与默认路径完全一致。
        if cbit_plan["use"]:
            if cbit_fail_reason is None \
                    and len(cbit_created) != len(cbit_plan["instances"]):
                cbit_fail_reason = (
                    f"建出 {len(cbit_created)} 颗 != 应建 "
                    f"{len(cbit_plan['instances'])} 颗")
            if cbit_fail_reason is not None:
                _cbit_delete_created(hfss.modeler, cbit_created)
                merged_sheets.extend(cbit_stash)
                print(f"[cbit] 建面失败，回退当前 180 点合并轮廓："
                      f"{cbit_fail_reason}", flush=True)
                summary.update(cbit_etch_recipe=False,
                               n_cbit_recipe_instances=0,
                               n_cbit_recipe_primitives=0)
                summary["n_merged_etch"] += len(cbit_stash)
                summary["n_sheets"] += len(cbit_stash)
                summary["n_etch"] += len(cbit_stash)
            else:
                for obj in cbit_created:
                    etches.setdefault(cbit_plan["chip"], []).append(
                        (obj, cbit_plan["group"]))
                print(f"[cbit] {len(cbit_created)} 颗 Cbit：1 条闭合 etch 轮廓 "
                      f"（圆真弧 + bar + 脖子）建 1 张面，etch_group="
                      f"{cbit_plan['group']}；验收偏差 "
                      f"{cbit_plan['max_deviation_um']:.6g}µm，"
                      f"特征点 {cbit_plan['feature_delta_um']:.3g}µm",
                      flush=True)
        # 合并负片是全局坐标面，按组自带的 z 在 Global 建一张 sheet。
        if merged_sheets:
            _set_wcs(hfss, "Global")
            for sh in merged_sheets:
                if sh["chip"] not in chips:
                    failures.append(f"construct {sh['name']}: chip 不在网表")
                    continue
                made = add_sheet(hfss.modeler, sh["name"], sh["rings"], sh["z_um"],
                                 circle=sh.get("circle"))
                if not made:
                    failures.append(f"construct {sh['name']}")
                    continue
                etches.setdefault(sh["chip"], []).append(
                    (made, sh.get("etch_group") or str(sh["name"])))
        _PART_CS = "Global"
        n_arc_sheets = sum(
            1 for s in list(sheets) + list(merged_sheets)
            if any(isinstance(r, dict) and r.get("arc_segments")
                   for r in (s.get("rings") or [])))
        _perf_record(timings, "construct", time.perf_counter() - t,
                     sheets=len(sheets) + len(merged_sheets),
                     replicas=replicated, arcs=n_arc_sheets)
        print(f"[render] 构造 {len(sheets) + len(merged_sheets)} 张"
              f"（合并负片 {len(merged_sheets)}，圆面 {summary['n_circle_sheets']}，"
              f"复制 {replicated} 张，"
              f"弧面 {n_arc_sheets} 张），"
              f"用时 {time.perf_counter() - t0:.1f}s", flush=True)
        # ---- 3) 减负片：地 − (负片 ∪ 金属)，再删负片 ----
        t_sub = t_clean = 0.0
        for chip in chips:
            gnd = name_of[f"ground_{chip}"]
            # 负片存的是 (名字, 组)；AEDT 只认名字，不能把元组直接交给 subtract。
            tools = _etch_names(etches.get(chip, [])) + metals.get(chip, [])
            if not tools:
                continue
            t = time.perf_counter()
            verify = bool(cfg.get("verify_booleans"))
            sig_before = _bool_shape(hfss, gnd) if verify else None
            try:
                hfss.modeler.subtract(gnd, tools, keep_originals=True)
            except Exception as exc:                        # noqa: BLE001
                failures.append(f"subtract {chip}: {type(exc).__name__}: {exc}")
            else:
                if verify:
                    # 形状校验会读整张地的拓扑，大模型上很慢，默认关闭。
                    msg = _subtract_failure(sig_before, _bool_shape(hfss, gnd))
                else:
                    msg = None if _object_alive(hfss, gnd) else f"ground {gnd} 消失"
                if msg:
                    failures.append(f"subtract {chip}: {msg}")
            dt_sub = time.perf_counter() - t
            t_sub += dt_sub
            print(f"[perf] subtract chip={chip} {dt_sub:.1f}s "
                  f"(tools={len(tools)})", flush=True)
            t = time.perf_counter()
            if etches.get(chip) and not cfg.get("keep_etch"):
                try:
                    hfss.modeler.delete(_etch_names(etches[chip]))
                except Exception as exc:                    # noqa: BLE001
                    failures.append(f"delete etches {chip}: {type(exc).__name__}")
            elif etches.get(chip):
                # 仍按旧粒度留片：C 一张、Q 每单元一张。合并面已做几何 union，
                # 这次 union 只是把 35 张并成 11 个对象（旧路径是 75 张），
                # 保住 58/1771 对象基线，也让 --raw-etch 与合并路径可直接对照。
                etch_keep += _merge_kept_etches(hfss, chip, etches[chip], failures)
            t_clean += time.perf_counter() - t
        _perf_record(timings, "subtract", t_sub, chips=len(chips))
        _perf_record(timings, "etch_cleanup", t_clean, kept=len(etch_keep))
        # ---- 4) unite：默认批量（失败逐对回退）；--no-unite-batch 走逐对 ----
        t = time.perf_counter()
        batches = _unite_batch_plan(netlist, steps, bool(cfg.get("unite_batch")))
        unite_fail, united_tools, unite_calls = _apply_unite_batches(
            hfss, batches, name_of, failures)
        alive = set(_all_object_names(hfss))
        # 真正的成功判据是工具对象消失，不是返回值：
        # 返回 True 但两个对象还在，说明 unite 没生效。
        leftovers = _unite_leftovers(united_tools, alive)
        if leftovers:
            unite_fail += len(leftovers)
            failures.append(f"unite: 工具对象未消失 {leftovers[:3]}")
        unite_ok = unite_fail == 0
        _perf_record(timings, "unite", time.perf_counter() - t,
                     steps=len(steps), calls=unite_calls, failed=unite_fail)
        # ---- 5) 特征类倒角（unite 之后，地面上） ----
        t = time.perf_counter()
        f_done = f_fail = f_calls = 0
        if fillet:
            radius = float(((netlist.get("splice") or {}).get("fillet") or {})
                           .get("radius_um", 1.5))
            batch_size = max(1, int(cfg.get("fillet_batch", FILLET_BATCH_SIZE)))
            for gname_key, tl in targets.items():
                obj = name_of.get(gname_key, gname_key)
                if obj not in alive:
                    f_fail += len(tl)
                    failures.append(f"fillet: {obj} 不存在")
                    continue
                stats = {}
                d, f = fillet_after_unite(
                    hfss, obj, [t["xy"] for t in tl], radius_um=radius,
                    batch_size=batch_size,
                    fast_table=bool(cfg.get("fillet_fast_table", False)),
                    stats=stats)
                f_done += d
                f_fail += f
                f_calls += int(stats.get("calls") or 0)
        fillet_ok = (f_fail == 0) if fillet else None
        _perf_record(timings, "fillet", time.perf_counter() - t,
                     targets=sum(len(v) for v in targets.values()),
                     calls=f_calls, done=f_done, failed=f_fail)
        # ---- PEC：活着的地 + 金属 sheet ----
        t = time.perf_counter()
        alive = set(_all_object_names(hfss))
        pec = [n for n in dict.fromkeys(list(name_of.values())
                                        + [m for ms in metals.values() for m in ms])
               if n in alive]
        _assign_pec_sheets(hfss, pec, boundary_name="Metal_PEC")
        _perf_record(timings, "pec", time.perf_counter() - t, objects=len(pec))
        # ---- 6) 端口（公式） ----
        t = time.perf_counter()
        made_ports = []
        if with_ports and ports:
            made_ports = add_ports({"ports": ports}, hfss, _boundary_module(hfss), cfg)
            if len(made_ports) != len(ports):
                failures.append(f"ports {len(made_ports)}/{len(ports)}")
        _perf_record(timings, "ports", time.perf_counter() - t, made=len(made_ports))
        # ---- 7) 种子桥 + DuplicateAlongLine ----
        t = time.perf_counter()
        built = 0
        if native_build and with_bridges:
            # 原生桥配方在本步建，和静态种子桥一起赋 PEC、一起自检。
            native_bridge_plates = build_native_bridges(hfss, netlist)
            if native_bridge_plates != native_plates:
                raise NativeError(
                    f"native bridge plates {native_bridge_plates} != "
                    f"expected {native_plates}")
        if native_build:
            print(f"[native] 建配方对象 {len(native_objects)} 个，"
                  f"桥板 {native_bridge_plates} 座", flush=True)
        if with_bridges and (bridges or native_bridge_plates):
            # build_bridges 只建剩余静态种子；PEC/自检把两批桥板一起算。
            built = build_bridges(hfss, {"bridges": bridges}, cfg, failures,
                                  native_plates=native_bridge_plates)
        bridges_ok = (built == len(bridges)) if with_bridges else None
        _perf_record(timings, "bridges", time.perf_counter() - t,
                     built=built, expected=len(bridges),
                     native=native_bridge_plates)
        if with_bridges and not bridges_ok:
            failures.append(f"bridges {built}/{len(bridges)}")
        # ---- 可选：衬底 / 空气盒（无辐射边界） ----
        t = time.perf_counter()
        if with_substrate or with_airbox:
            _render_boxes(hfss, netlist, with_substrate, with_airbox, failures, cfg)
        _perf_record(timings, "boxes", time.perf_counter() - t,
                     substrate=with_substrate, airbox=with_airbox)
        # ---- 负片网格（几何全部建完后，与旧路径同序） ----
        # 默认 model sheet + 10 µm 网格；只有 cfg["nonmodel"]（--gap-nonmodel）
        # 才设 non-model，可能丢网格。
        t = time.perf_counter()
        if etch_keep:
            _alive = set(_all_object_names(hfss))
            _ets = [n for n in etch_keep if n in _alive]
            if _ets:
                _mesh = f"{cfg.get('etch_mesh_um', 10.0):.0f}um"
                if cfg.get("nonmodel"):
                    etch_nonmodel_and_mesh(hfss, _ets, _mesh)
                else:
                    etch_model_and_mesh(hfss, _ets, _mesh)
        _perf_record(timings, "etch_mesh", time.perf_counter() - t, kept=len(etch_keep))
        # ---- 求解设置：Eigenmode Setup1（只建 setup，不 analyze） ----
        t = time.perf_counter()
        solve_ok = None
        if cfg.get("solve"):
            solve_ok = _netlist_eigen_setup(hfss, netlist, cfg, failures)
        _perf_record(timings, "solve_setup", time.perf_counter() - t, solve=solve_ok)
        if unite_fail:
            failures.append(f"unite failed {unite_fail}/{len(steps)}")
        if fillet and f_fail:
            failures.append(f"fillet failed {f_fail}/{f_done + f_fail}")
        summary.update(live=True, failures=failures, unite_ok=unite_ok,
                       fillet_ok=fillet_ok, fillet_done=f_done, fillet_failed=f_fail,
                       bridges_ok=bridges_ok,
                       n_bridges_built=built + native_bridge_plates,
                       n_native_bridges_built=native_bridge_plates,
                       solve_ok=solve_ok,
                       etch_kept=etch_keep, timings=timings,
                       ports_made=made_ports, seconds=round(time.perf_counter() - t0, 1))
        print(f"[render] 完成：failures={len(failures)} unite_ok={unite_ok} "
              f"fillet {f_done}/{f_done + f_fail} "
              f"bridges {built}/{len(bridges)}"
              + (f" + native {native_bridge_plates}" if native_bridge_plates else "")
              + f" 用时 {time.perf_counter() - t0:.1f}s", flush=True)
        return summary
    finally:
        _PART_CS = "Global"
        t = time.perf_counter()
        if own and cfg.get("release", False):
            finish_session(hfss, cfg)
        _perf_record(timings, "release", time.perf_counter() - t,
                     session=own and bool(cfg.get("release", False)))
        timings["total"] = round(time.perf_counter() - t_all, 1)
        _perf_print(timings)


def _render_boxes(hfss, netlist, with_substrate, with_airbox, failures, cfg=None):
    """与旧路径同名同尺寸：Base_Silicon（C 片下方）、Flip_Silicon（Q 片上方）、airbox
    （底面=Base 底面，顶面=Flip 顶面，vacuum，**不加任何边界**）。共 3 个实体。"""
    cfg = cfg or {}
    chips = netlist.get("chips") or {}
    c, q = chips.get("C_chip") or {}, chips.get("Q_chip") or {}
    t_base = float(cfg.get("substrate_t") or c.get("substrate_um", 500.0))
    t_flip = float(cfg.get("flip_substrate_t") or q.get("substrate_um", 500.0))
    z_flip = float(q.get("z_um", 0.0))
    if with_substrate:
        mat = make_si_material(hfss) or SUB_MATERIAL
        for name, info, z0, dz in (("Base_Silicon", c, float(c.get("z_um", 0.0)) - t_base, t_base),
                                   ("Flip_Silicon", q, z_flip, t_flip)):
            if not info:
                continue
            x0, y0, x1, y1 = (float(v) for v in info["ground_plan_um"])
            try:
                b = hfss.modeler.create_box([f"{x0}um", f"{y0}um", f"{z0}um"],
                                            [f"{x1 - x0}um", f"{y1 - y0}um", f"{dz}um"],
                                            name=name)
                _set_solid_material(hfss, name, mat)
                set_color(hfss, b, *_color_for(name))
                print(f"[基底] {name}: {x1 - x0:.0f}×{y1 - y0:.0f}×{dz:.0f} µm"
                      f"（z {z0:.0f} → {z0 + dz:.0f}），材料请求={mat}")
            except Exception as exc:                        # noqa: BLE001
                failures.append(f"substrate {name}: {type(exc).__name__}: {exc}")
    if with_airbox and c:
        x0, y0, x1, y1 = (float(v) for v in c["ground_plan_um"])
        z0 = float(c.get("z_um", 0.0)) - t_base
        z1 = z_flip + t_flip
        try:
            box = hfss.modeler.create_box([f"{x0}um", f"{y0}um", f"{z0}um"],
                                          [f"{x1 - x0}um", f"{y1 - y0}um", f"{z1 - z0}um"],
                                          name="airbox", matname="vacuum")
            set_color(hfss, box, *_color_for("airbox"))
            print(f"[空气盒] {x1 - x0:.0f}×{y1 - y0:.0f}×{z1 - z0:.0f} um（z {z0:.0f} → {z1:.0f}），不加边界")
        except Exception as exc:                            # noqa: BLE001
            failures.append(f"airbox: {type(exc).__name__}: {exc}")


def _merge_kept_etches(hfss, chip, items, failures) -> list:
    """--keep-etch：按网表声明的 ``etch_group`` 合并负片。

    ``items`` 是 ``(对象名, etch_group)``；C 片一张、Q 片每单元一张的粒度
    由导出端声明，渲染端不再解析对象名。返回合并后的对象名。
    """
    groups = {}
    for name, group in items:
        groups.setdefault(group or f"etch_{chip}", []).append(name)
    out = []
    for key, members in sorted(groups.items()):
        # 组名对象已经在 members 里时，用它当 unite 的 blank，结果直接保留
        # 组名；否则 unite 后再改名。不要拿别的对象改名到已存在的组名，
        # AEDT 会把它变成 etch_..._2，etch_keep 就指向不存在的旧名。
        ordered = ([key] + [m for m in members if m != key]
                   if key in members else list(members))
        obj = ordered[0]
        if len(ordered) > 1:
            try:
                ok = hfss.modeler.unite(ordered)
            except Exception as exc:                        # noqa: BLE001
                ok = False
                failures.append(f"unite etches {key}: {type(exc).__name__}: {exc}")
            if not ok:
                failures.append(f"unite etches {key}: 失败")
                continue
        if obj != key:
            try:
                hfss.modeler[obj].name = key
                obj = key
            except Exception:                               # noqa: BLE001
                pass                                        # 改名失败不影响几何
        out.append(obj)
    return out


def _netlist_eigen_setup(hfss, netlist, cfg, failures) -> bool:
    """Eigenmode Setup1（与旧路径 --solve 同参）：最低 6.5 GHz、模式数=比特数、99 passes、
    ΔF 1%、仅收敛实频。只建 setup，不 analyze。"""
    setup_initial_mesh(hfss)
    n_units = int((netlist.get("meta") or {}).get("n_units") or 1)
    try:
        for s_ in [s_ for s_ in list(getattr(hfss, "setups", []) or [])
                   if getattr(s_, "name", "") == "Setup1"]:
            try:
                s_.delete()
            except Exception:                               # noqa: BLE001
                pass
        try:
            setup = hfss.create_setup("Setup1", setup_type="Eigenmode")
        except Exception:                                   # noqa: BLE001
            setup = hfss.create_setup("Setup1")
        modes = int(cfg.get("eigen_modes") or n_units)
        min_ghz = float(cfg.get("eigen_min_ghz") or 6.5)
        passes = int(cfg.get("eigen_passes") or 99)
        delta = float(cfg.get("eigen_delta") or 1.0)
        setup.props["MinimumFrequency"] = f"{min_ghz:.3f}GHz"
        setup.props["NumModes"] = modes
        setup.props["MaximumPasses"] = passes
        setup.props["MaxDeltaFreq"] = delta
        try:
            setup.props["ConvergeOnRealFreq"] = True
        except Exception:                                   # noqa: BLE001
            pass
        setup.update()
        print(f"[求解] Setup1 (Eigenmode): 最低 {min_ghz:.1f} GHz，{modes} 个模式，"
              f"{passes} passes，ΔF {delta:g}%", flush=True)
        return True
    except Exception as exc:                                # noqa: BLE001
        failures.append(f"eigen setup: {type(exc).__name__}: {exc}")
        return False




def check_api() -> int:
    """只检查本机 pyaedt 的版本与我要用的方法是否存在——**不连 AEDT**。

    目的：在内网机器上先把"API 对不对得上"暴露出来，别等到连上 AEDT 才炸。

    注意：`create_polyline` / `create_box` / `subtract` 不在 `Modeler` 上，而在
    `Primitives` 这个混入类里（`Modeler3D` 多重继承）。所以这里在**多个候选类**里找，
    只要有一个类具备就算通过；实在找不到才报 MISMATCH。
    """
    try:
        Hfss, ac = _import_hfss()
    except ModuleNotFoundError as exc:
        print(f"[api] pyaedt NOT installed: {exc}")
        return 2

    print(f"[api] pyaedt {getattr(ac, '__version__', '?')}  ({Path(ac.__file__).parent})")
    need_hfss = ["insert_design", "create_setup", "create_linear_count_sweep",
                 "assign_perfecte_to_sheets", "assign_radiation_boundary_to_objects"]
    miss_hfss = [m for m in need_hfss if not hasattr(Hfss, m)]
    print(f"[api] Hfss methods missing: {miss_hfss or 'none'}")

    # modeler 的方法分散在若干混入类里，逐个候选找
    import importlib
    candidates = []
    for mod_name, cls_name in (
        ("ansys.aedt.core.modeler.cad.modeler", "Modeler"),
        ("ansys.aedt.core.modeler.cad.modeler_3d", "Modeler3D"),
        ("ansys.aedt.core.modeler.cad.modeler_2d", "Modeler2D"),
        ("ansys.aedt.core.modeler.cad.primitives", "Primitives"),
        ("ansys.aedt.core.modeler.cad.primitives_3d", "Primitives3D"),
    ):
        try:
            candidates.append(getattr(importlib.import_module(mod_name), cls_name))
        except Exception:  # noqa: BLE001
            continue

    need_modeler = ["create_polyline", "create_box", "subtract"]
    miss_modeler = []
    for m in need_modeler:
        where = [c.__name__ for c in candidates if hasattr(c, m)]
        if where:
            print(f"[api] modeler.{m:<16} ok  ({'/'.join(where)})")
        else:
            miss_modeler.append(m)
    if not candidates:
        print("[api] modeler classes not importable, skipped")
    elif miss_modeler:
        print(f"[api] modeler methods missing: {miss_modeler}")

    ok = not miss_hfss and not miss_modeler
    print("[api] OK" if ok else "[api] MISMATCH — 上面列出的方法本脚本会用到")
    return 0 if ok else 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="build HFSS from geometry JSON (no QM)")
    ap.add_argument("--json", default=None,
                    help="已退役：旧路径 JSON 不再支持，请用 --netlist")
    ap.add_argument("--netlist", default=None,
                    help="干净网表（缺省取 out/u10_netlist.json）→ render_netlist 构造式建模")
    ap.add_argument("--non-graphical", dest="non_graphical", action="store_true",
                    default=CONFIG["non_graphical"],
                    help=f"AEDT 无界面启动（也可设环境变量 QAOTU_{NON_GRAPHICAL_ENV}=1；"
                         f"旧名 QSIM8_{NON_GRAPHICAL_ENV}=1 兼容）")
    ap.add_argument("--graphical", dest="non_graphical", action="store_false",
                    help="强制带界面（覆盖环境变量）")
    ap.add_argument("--no-fillet", action="store_true",
                    help="仅 --netlist：跳过 unite 后的 1.5 µm 特征类倒角")
    ap.add_argument("--check", action="store_true", help="only validate the JSON")
    ap.add_argument("--check-plan", dest="check_plan", action="store_true",
                    help="按当前 L_c 复查 bridges.plan（区间/禁区/臂端净距）；旧网表直接通过")
    ap.add_argument("--check-native", dest="check_native", action="store_true",
                    help="离线校验 native_sweep 图元配方（表达式/锚点/包络/桥座）；旧网表直接通过")
    ap.add_argument("--native-build", dest="native_build", action="store_true",
                    help="opt-in：按 native_sweep 图元配方实时建动特征（需网表带 native_sweep）")
    ap.add_argument("--native-experimental-lc", dest="native_experimental_lc",
                    action="store_true",
                    help="显式允许实验 cl_i + res_length_i 块；默认仍拒绝 L_c/耦合轴")
    ap.add_argument("--require-plan", dest="require_plan", action="store_true",
                    help="要求网表带 bridges.plan，否则报错退出")
    ap.add_argument("--check-api", action="store_true",
                    help="only check the local pyaedt API (no AEDT)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, no AEDT")
    ap.add_argument("--fresh", action="store_true", help="insert a new design first")
    ap.add_argument("--ports", action="store_true",
                    help="create port sheets：Driven 下是 Lumped Port；"
                         "Eigenmode 下改赋 50 Ω 终端边界（见 --port-termination）")
    ap.add_argument("--port-termination", choices=("lumped_rlc", "impedance"),
                    default="lumped_rlc",
                    help="Eigenmode 端口终端：lumped_rlc=50 Ω 集总 RLC（推荐）；"
                         "impedance=50 Ω/sq 阻抗边界")
    ap.add_argument("--port-ohm", type=float, default=None,
                    help="覆盖 JSON 里的端口阻抗（默认取 z0_ohm，通常 50）")
    ap.add_argument("--solve", action="store_true", help="add setup + sweep")
    ap.add_argument("--eigen-min-ghz", type=float, default=None,
                    help="Eigenmode 最低频率，默认 6.5 GHz")
    ap.add_argument("--eigen-modes", type=int, default=None,
                    help="Eigenmode 模式数，默认 = 比特数")
    ap.add_argument("--eigen-passes", type=int, default=None,
                    help="Eigenmode 最大 passes，默认 99")
    ap.add_argument("--eigen-delta", type=float, default=None,
                    help="Eigenmode ΔF 百分比，默认 1.0")
    ap.add_argument("--substrate", action="store_true",
                    help="建硅衬底盒（默认不建）")
    ap.add_argument("--airbox", action="store_true",
                    help="建真空盒（不加辐射边界，默认不建）")
    ap.add_argument("--project", default=CONFIG["project"])
    ap.add_argument("--no-unite", action="store_true",
                    help="不把接触的金属并进地平面（默认会并）")
    ap.add_argument("--audit-edges", action="store_true",
                    help="建完后打印每个对象的边数与曲线边数")
    ap.add_argument("--spline", action="store_true",
                    help="整条边界建成 1 条闭合样条（AEDT 里 1 条边）")
    ap.add_argument("--arc", action="store_true",
                    help="用 Line+Arc 段建金属（弧在 AEDT 里是 1 条曲线边）")
    ap.add_argument("--fillet-after-unite", action="store_true",
                    help="unite 后按坐标对地面顶点倒角（1 µm）")
    ap.add_argument("--fillet", action="store_true",
                    help="建模后对地平面顶点倒角（2D 用 vertices）")
    ap.add_argument("--fillet-um", type=float, default=1.5,
                    help="unite 后顶点倒角半径 µm，默认 1.5（上限 2.5=缝宽/2）")
    ap.add_argument("--fillet-batch", type=int, default=CONFIG["fillet_batch"],
                    help="每次 fillet 调用处理的顶点数；默认 1（逐点）。"
                         "多顶点批在内网 AEDT 2024.2/pyaedt 1.9 上崩溃，验证后再调大")
    ap.add_argument("--fillet-fast-table", action="store_true",
                    default=CONFIG["fillet_fast_table"],
                    help="用 GetVertexIDsFromObject + vertex_positions 批量读顶点表"
                         "（默认逐点 _vertex_table，便于二分定位端口崩溃）")
    ap.add_argument("--verify-booleans", action="store_true",
                    default=CONFIG["verify_booleans"],
                    help="subtract 前后读地面/顶点数做形状校验；大模型上很慢，默认关闭")
    ap.add_argument("--unite-batch", action=argparse.BooleanOptionalAction,
                    default=CONFIG["unite_batch"],
                    help="按 merge group / blank 合并连续 unite 对；"
                         "--no-unite-batch 回到逐对")
    ap.add_argument("--fillet-probe", action="store_true",
                    help="只打印每个倒角目标附近的候选顶点，不建倒角（用于定位选点）")
    ap.add_argument("--unite-all", action="store_true",
                    help="一次性合并全部（默认逐个两两合并）")
    ap.add_argument("--keep-unite-metal", action="store_true",
                    help="不减要 unite 的金属（对比实验；默认不减会更容易共面重叠）")
    ap.add_argument("--etch-poly", action="store_true",
                    help="负片用折线（金属仍用弧段），用于隔离 unite 失败原因")
    ap.add_argument("--arc-test", action="store_true",
                    help="arc 模式只建第一个对象就退出，用于验证记录格式")
    ap.add_argument("--audit-boundaries", action="store_true",
                    help="打印 AEDT 里真实存在的边界（较慢，默认关）")
    ap.add_argument("--gap-nonmodel", action="store_true",
                    help="默认关闭；开启后负片设为 non-model，可能丢网格")
    ap.add_argument("--keep-etch", action="store_true",
                    help="相减后保留负片 sheet（默认删除）")
    ap.add_argument("--raw-etch", action="store_true",
                    help="忽略 merged_etches，按原始负片路径构造（A/B 对照/兜底）")
    ap.add_argument("--cbit-etch-primitives", dest="cbit_etch_primitives",
                    action="store_true", default=True,
                    help="默认开启：Cbit 蚀刻用 1 条闭合轮廓（圆真弧 + bar + "
                         "脖子）建 1 张面；失败整组回退 180 点轮廓")
    ap.add_argument("--no-cbit-etch-primitives", dest="cbit_etch_primitives",
                    action="store_false",
                    help="关闭 Cbit 蚀刻图元，回到 180 点合并轮廓")
    ap.add_argument("--cbit-pad-primitives", dest="cbit_pad_primitives",
                    action="store_true", default=True,
                    help="默认开启：Cbit 金属 pad 用圆 + 2 矩形 + 6 补片 "
                         "unite 成 pad_<inst>；失败整组回退 pad 轮廓")
    ap.add_argument("--no-cbit-pad-primitives", dest="cbit_pad_primitives",
                    action="store_false",
                    help="关闭 Cbit 金属 pad 图元，回到 458 点 pad 轮廓")
    ap.add_argument("--bridges", action="store_true", help="建空气桥")
    ap.add_argument("--color", dest="color", action="store_true", default=True,
                    help="启用对象上色（默认开启）")
    ap.add_argument("--no-color", dest="color", action="store_false",
                    help="关闭上色（只影响显示，不影响网格/求解）")
    ap.add_argument("--dup", action="store_true",
                    help="对同形等距的金属用 DuplicateAlongLine（默认关，先验证副本命名）")
    ap.add_argument("--verbose", action="store_true",
                    help="打开 pyaedt INFO 日志")
    ap.add_argument("--reuse-project", action="store_true",
                    help="复用已有工程（默认每次新建带时间戳的新工程，不动现有工程）")
    ap.add_argument("--design", default=CONFIG["design"])
    ap.add_argument("--project-dir", default=CONFIG["project_dir"])
    ap.add_argument("--aedt-version", default=CONFIG["aedt_version"])
    ap.add_argument("--machine", default=CONFIG["machine"], help="远端 AEDT 的 IP，本机留空")
    ap.add_argument("--port", type=int, default=CONFIG["port"], help="gRPC 端口，默认 50051")
    ap.add_argument("--close-desktop", action="store_true",
                    help="批处理收尾：release_desktop(close_projects=True, "
                         "close_desktop=True)；默认交互式只断开本工程，不关桌面")
    args = ap.parse_args(argv)

    if args.check_api:
        return check_api()

    if args.json:
        print("[错误] --json 旧路径已退役，请用 --netlist <u10_netlist.json>")
        return 2
    if not args.netlist:
        cands = sorted(HERE.glob("u*_netlist.json"))
        if not cands:
            print("[错误] 找不到网表；请用 --netlist <u10_netlist.json>")
            return 2
        args.netlist = str(cands[-1])
    return _main_netlist(args)


def _main_netlist(args) -> int:
    """``--netlist`` 入口：干净网表 → render_netlist（相对 CS 构造 → 减 → unite → 倒角 → 端口 → 种子桥）。"""
    # 外层计时：connect / release 不在 render_netlist 的内层表里（那里 own=False
    # 时两者都近似 0），单独记在这里，再加一条 main.wall 与进程墙钟对账。
    main_timings: dict[str, float] = {}
    t_wall = time.perf_counter()
    path = Path(args.netlist)
    if not path.exists():
        raise SystemExit(f"netlist not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not is_netlist(data):
        raise SystemExit(f"{path} 不是 qaotu 网表")
    errs = check_netlist(data)
    if errs:
        print(f"[check] {len(errs)} problem(s):")
        for e in errs[:40]:
            print("  -", e)
        return 1
    print(f"[check] netlist ok: {len(data['instances'])} instances")
    allow_lc = bool(getattr(args, "native_experimental_lc", False))
    native_errs = check_native(data, allow_lc=allow_lc)
    if native_errs:
        print(f"[native] {len(native_errs)} problem(s):")
        for e in native_errs[:40]:
            print("  -", e)
        return 1
    if getattr(args, "native_build", False) and not data.get("native_sweep"):
        print("[native] --native-build 需要网表带 native_sweep")
        return 2
    if getattr(args, "check_native", False):
        if data.get("native_sweep"):
            prep = _apply_native_variables(data, allow_lc=allow_lc)
            print(f"[native] ok: 变量 {sorted(prep['variables'])}  "
                  f"图元 {sum(len(r.get('primitives') or []) for r in data['native_sweep'].get('recipes') or [])}  "
                  f"参数 {prep['param_count']}  随变量 {prep['expr_count']}  "
                  f"轴 {len(prep['axes'])}")
        else:
            print("[native] 没有 native_sweep，按数值锚点建静态模型")
        return 0
    plan = (data.get("bridges") or {}).get("plan")
    plan_errs = []
    if getattr(args, "require_plan", False) and not plan:
        plan_errs.append("--require-plan：网表没有 bridges.plan")
    if plan:
        # 区间网表构建前一律按当前值复查；只读网表，不连 AEDT。
        plan_errs.extend(check_plan(data))
    if plan_errs:
        print(f"[plan] {len(plan_errs)} problem(s):")
        for e in plan_errs[:40]:
            print("  -", e)
        return 1
    if getattr(args, "check_plan", False):
        print("[plan] ok: 桥座在区间内" if plan else "[plan] 网表没有 plan，跳过")
        return 0
    if args.check:
        return 0
    if args.dry_run:
        for line in native_summary(data):
            print(line)
        try:
            render_netlist(data, cfg={"raw_etch": args.raw_etch,
                                      "fillet_batch": args.fillet_batch,
                                      "fillet_fast_table": args.fillet_fast_table,
                                      "unite_batch": args.unite_batch,
                                      "verify_booleans": args.verify_booleans,
                                      "cbit_etch_primitives":
                                          bool(args.cbit_etch_primitives),
                                      "cbit_pad_primitives":
                                          bool(args.cbit_pad_primitives)},
                           with_ports=bool(args.ports), with_bridges=bool(args.bridges),
                           with_substrate=args.substrate, with_airbox=args.airbox,
                           fillet=not args.no_fillet,
                           native_build=bool(getattr(args, "native_build", False)),
                           allow_lc=allow_lc)
        except NativeError as exc:
            print(f"[native] FAILED: {exc}")
            return 1
        _perf_record(main_timings, "main.wall", time.perf_counter() - t_wall)
        return 0
    stamp = time.strftime("%Y%m%d_%H%M%S")
    proj = args.project if args.reuse_project else f"{args.project}_{stamp}"
    cfg = dict(CONFIG, project=proj, design=args.design, verbose=args.verbose,
               project_dir=args.project_dir, aedt_version=args.aedt_version,
               machine=args.machine, port=args.port, color=args.color,
               port_termination=args.port_termination, port_ohm=args.port_ohm,
               keep_etch=args.keep_etch, raw_etch=args.raw_etch,
               nonmodel=bool(args.gap_nonmodel),
               close_desktop=args.close_desktop,
               non_graphical=bool(args.non_graphical), connect=True, release=False,
               reuse_project=bool(args.reuse_project), solve=bool(args.solve), eigen_min_ghz=args.eigen_min_ghz,
               eigen_modes=args.eigen_modes, eigen_passes=args.eigen_passes,
               eigen_delta=args.eigen_delta, fillet_batch=args.fillet_batch,
               fillet_fast_table=args.fillet_fast_table,
               unite_batch=args.unite_batch,
               verify_booleans=args.verify_booleans,
               cbit_etch_primitives=bool(args.cbit_etch_primitives),
               cbit_pad_primitives=bool(args.cbit_pad_primitives))
    if args.solve:
        cfg["solution_type"] = "Eigenmode"
    _own_desktop_cfg(cfg)
    print(f"[main] 连接 AEDT（non_graphical={cfg['non_graphical']}，"
          f"new_desktop={cfg['new_desktop']}）...", flush=True)
    hfss = None
    try:
        t = time.perf_counter()
        hfss = connect(cfg)
        _perf_record(main_timings, "main.connect", time.perf_counter() - t)
        if args.fresh:
            try:
                hfss.insert_design(cfg["design"], solution_type=cfg["solution_type"])
            except TypeError:
                hfss.insert_design(cfg["design"])
        if args.solve and "eigen" not in str(hfss.solution_type).lower():
            try:
                hfss.solution_type = "Eigenmode"
            except Exception as exc:                        # noqa: BLE001
                print(f"[求解] 设 Eigenmode 失败 {type(exc).__name__}: {exc}", flush=True)
        print(f"[求解] design solution_type = {hfss.solution_type}", flush=True)
        try:
            out = render_netlist(data, cfg=cfg, hfss=hfss, with_ports=bool(args.ports),
                                 with_bridges=bool(args.bridges),
                                 with_substrate=args.substrate, with_airbox=args.airbox,
                                 fillet=not args.no_fillet,
                                 native_build=bool(getattr(args, "native_build", False)),
                                 allow_lc=allow_lc)
        except NativeError as exc:
            print(f"[native] FAILED: {exc}", flush=True)
            return 1
        failures = list(out.get("failures") or [])
        print("=" * 72)
        if failures:
            print(f"[main] {len(failures)} 个关键步骤失败：")
            for msg in failures:
                print("  -", msg)
        return exit_code_for(failures)
    finally:
        t = time.perf_counter()
        finish_session(hfss, cfg)
        _perf_record(main_timings, "main.release", time.perf_counter() - t,
                     session=hfss is not None)
        _perf_record(main_timings, "main.wall", time.perf_counter() - t_wall)


if __name__ == "__main__":
    raise SystemExit(main())
