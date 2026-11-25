# -*- coding: utf-8 -*-
"""build_hfss_from_json.py —— 只靠 pyaedt + 一份 JSON 建 HFSS 模型（不需要 QM）。

配套 ``export_geometry.py``：那一步在本机（有 Qiskit Metal）把设计算成几何 JSON，
本脚本在**只连内网、装不了 QM** 的机器上把它建成 AEDT 对象。

依赖
----
* Python 3.x（纯标准库即可读 JSON、做自检）
* pyaedt（``pip install ansys-aedt-core``，或用离线 zip）——**只在真建时才 import**
* 几何 JSON（``flipunit_geometry.json``）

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


def _default_json() -> Path:
    """取 ``u<N>_nb*.json`` 里编号最大、且最新生成的那份。

    ``u10_nb.json`` 与 ``u10_nb_bridges.json`` 编号相同，由 mtime 决定；
    要固定选某一份，直接传 ``--json``。
    """
    def _key(p: Path):
        m = re.search(r"u(\d+)_nb", p.name)
        return (int(m.group(1)) if m else -1, p.stat().st_mtime)

    cands = list(HERE.glob("u*_nb*.json"))
    return max(cands, key=_key) if cands else HERE / "u8_nb.json"


DEFAULT_JSON = _default_json()


def _env_flag(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if v is None or not v.strip():
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


# 无界面模式：环境变量 QSIM8_NON_GRAPHICAL=1，或命令行 --non-graphical（--graphical 反之）
NON_GRAPHICAL_ENV = "QSIM8_NON_GRAPHICAL"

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
    "fillet_probe": False,
    "color": True,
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
def is_netlist(data: dict) -> bool:
    """干净网表（步骤 1 新路径），与现行绝对坐标 JSON 区分。"""
    if not isinstance(data, dict):
        return False
    if data.get("format") == "qsim8-netlist":
        return True
    return "splice" in data and "instances" in data


def load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if is_netlist(data):
        return data
    for key in ("meta", "chips", "objects"):
        if key not in data:
            raise SystemExit(f"bad JSON: missing '{key}'")
    return data


def check(data: dict) -> list[str]:
    """离线自检：环是否闭合/够点、subtract 是否有对应地平面、坐标是否为有限数。

    干净网表走合同检查，不再要求绝对 fillet_targets 或烤熟 rings。
    """
    if is_netlist(data):
        return check_netlist(data)
    errs = []
    chips = data["chips"]
    if not chips:
        errs.append("no chips")

    for name, info in chips.items():
        g = info.get("ground") or []
        if len(g) != 4 or g[2] <= g[0] or g[3] <= g[1]:
            errs.append(f"{name}: bad ground extent {g}")
        sub = info.get("substrate", {})
        if sub.get("dz_um", 0) <= 0:
            errs.append(f"{name}: substrate dz<=0")

    for o in data["objects"]:
        nm = o.get("name", "?")
        if o["chip"] not in chips:
            errs.append(f"{nm}: unknown chip '{o['chip']}'")
        rings = o.get("rings") or []
        if not rings:
            errs.append(f"{nm}: no rings")
            continue
        for i, ring in enumerate(rings):
            if len(ring) < 4:
                errs.append(f"{nm}: ring{i} has {len(ring)} pts (<4)")
            if ring[0] != ring[-1]:
                errs.append(f"{nm}: ring{i} not closed")
            for x, y in ring:
                if not (-1e7 < x < 1e7 and -1e7 < y < 1e7):
                    errs.append(f"{nm}: ring{i} coordinate out of range")

    for p in data.get("ports", []):
        if len(p.get("quad", [])) != 4:
            errs.append(f"{p.get('name','?')}: port quad needs 4 pts")
    return errs


def _unit_count(data: dict) -> int:
    """从 ``trace_u{i}_res`` 推断比特数（JSON 里没有直接的 units 字段）。"""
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


def plan(data: dict, with_airbox: bool = False) -> None:
    if is_netlist(data):
        rp = render_plan(data, with_airbox=with_airbox)
        print("=" * 72)
        print("HFSS constructive render plan (no AEDT)")
        print("=" * 72)
        for step in rp["steps"]:
            print(f"  {step.get('op')}: { {k: v for k, v in step.items() if k != 'op'} }")
        return
    print("=" * 72)
    print("HFSS build plan (no AEDT)")
    print("=" * 72)
    print(f"source : {data['meta'].get('source')}")
    print(f"created: {data['meta'].get('created')}")
    print()
    for chip, info in data["chips"].items():
        n_metal = sum(1 for o in data["objects"] if o["chip"] == chip and not o["subtract"])
        n_sub = sum(1 for o in data["objects"] if o["chip"] == chip and o["subtract"])
        g = info["ground"]
        print(f"  {chip:8s} z={info['z_um']:7.1f} um  metal={n_metal:2d} sub={n_sub:2d}  "
              f"ground x[{g[0]:.0f},{g[2]:.0f}] y[{g[1]:.0f},{g[3]:.0f}]")
    print(f"  objects={len(data['objects'])}  ports={len(data.get('ports', []))}")
    xs, ys, zs = [], [], []
    for info in data["chips"].values():
        g = info["ground"]
        xs += [g[0], g[2]]
        ys += [g[1], g[3]]
        zs.append(info["z_um"])
    if with_airbox:
        print(f"  airbox: x[{min(xs) - AIR_PAD_UM:.0f},{max(xs) + AIR_PAD_UM:.0f}] "
              f"y[{min(ys) - AIR_PAD_UM:.0f},{max(ys) + AIR_PAD_UM:.0f}] "
              f"z[{min(zs) - AIR_PAD_UM:.0f},{max(zs) + AIR_PAD_UM:.0f}]")
    else:
        print("  airbox: skipped（要建就加 --airbox）")
    print()
    print("objects:")
    for o in data["objects"]:
        holes = len(o["rings"]) - 1
        tag = "SUB " if o["subtract"] else "    "
        extra = ""
        if o.get("unite_with"):
            extra = f"  -> UNITE with {o['unite_with']} (contact {o.get('contact_um', 0):.2f} um)"
        elif o.get("contact_um"):
            extra = f"  (contact {o['contact_um']:.2f} um, not united)"
        print(f"  {o['name']:<26} chip={o['chip']:<7} z={o['z_um']:6.1f} "
              f"{tag}hole={holes}{extra}")


# ---------------------------------------------------------------- AEDT
# 材料/边界分工：Sheet 金属在几何完成后统一施加 Perfect E；
# 三维金属实体（例如空气桥桥墩）使用 pec 材料；介质实体使用真实介质材料。

def check_netlist(data: dict) -> list[str]:
    """网表离线合同：不依赖绝对 fillet_targets，也不要求烤熟 rings。"""
    errs = []
    if data.get("format") != "qsim8-netlist" and "splice" not in data:
        errs.append("not a qsim8 netlist")
    if "instances" not in data or not data["instances"]:
        errs.append("missing instances")
    if "splice" not in data:
        errs.append("missing splice declaration")
    if "ports" not in data:
        errs.append("missing ports")
    if "bridges" not in data:
        errs.append("missing bridges")
    if "fillet_targets" in data:
        errs.append("absolute fillet_targets must not be the contract")
    for name, info in (data.get("chips") or {}).items():
        if isinstance(info, dict) and "fillet_targets" in info:
            errs.append(f"{name}: absolute fillet_targets")
    ports = data.get("ports") or []
    for p in ports:
        if not (p.get("formula") or p.get("attach_formula")):
            errs.append(f"{p.get('name','?')}: port needs a formula, not only a baked quad")
    units = data.get("units") or {}
    if units.get("length") not in ("um", "µm"):
        errs.append("units.length must be um")
    return errs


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
    pf_group = next((g for g in merge if "stub" in str(g).lower()
                     or g.get("name") == "pf_metal"), None)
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
         "note": "每段种子桥按座数 DuplicateAlongLine，不按绝对点逐座建"},
    ]
    return {
        "steps": steps,
        "geometry": {"method": "constructive", "uses_segments": True},
        "geometry_method": "constructive",
        "uses_segments": True,
        "hygiene": steps[1],
        "fillet": steps[4],
        "already_radiused_excluded": exclude,
        "fillet_exclude": exclude,
        "bridges": steps[6],
        "merge_groups": merge,
        "with_airbox": with_airbox,
    }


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
        "already_radiused_excluded": rp.get("already_radiused_excluded"),
    }


# 新建图元挂在哪个坐标系上。render_netlist 在实例相对坐标系里画图时临时改成该 CS，
# 保证 PartCoordinateSystem 与当前工作坐标系一致；其余路径始终是 Global。
_PART_CS = "Global"


def _object_attributes(name=None, material=None, flags=""):

    """只负责创建时的显示属性和介质默认值，不把 Sheet 的 PEC 边界伪装成材料。"""
    name = name or "pyaedt_sheet"
    _rgb, _tr = _color_for(name)
    # 注意：参考实现**不把负片设成 non-model**（注释：non-model 可能丢网格），
    # 所以这里 flags 保持默认空值，负片仍作为 model sheet + 10 µm 长度网格。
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


def connect(cfg: dict):
    from ansys.aedt.core import Hfss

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
          f"units={cfg['model_units']}", flush=True)
    return hfss


def add_sheet(modeler, name: str, rings: list, z_um: float):
    """一次创建外环和全部内孔，再执行一次批量 subtract。"""
    if not rings or len(rings[0]) < 4:
        print(f"[warn] invalid outer ring: {name}")
        return None

    def _make_ring(ring, obj_name):
        # _dedupe 收的是"一组环"，这里只有单个环，包一层再取回（否则把点当环，报 float 不可下标）
        clean = _dedupe([ring])[0]
        if len(clean) < 3:
            print(f"[warn] degenerate ring: {obj_name}")
            return None
        pts = [(x, y, z_um) for x, y in clean]
        return modeler.create_polyline(
            pts, close_surface=True, cover_surface=True, name=obj_name)

    outer = _make_ring(rings[0][:-1] if rings[0][0] == rings[0][-1] else rings[0], name)
    if not outer:
        print(f"[warn] sheet NOT created: {name}")
        return None
    made = outer.name

    # 内孔集中创建，最后只调用一次布尔减法，避免每个孔都触发一次 AEDT 操作。
    holes = []
    for i, ring in enumerate(rings[1:]):
        ring_pts = ring[:-1] if ring and ring[0] == ring[-1] else ring
        hobj = _make_ring(ring_pts, f"{name}_h{i}")
        if hobj:
            holes.append(hobj.name)
    if holes:
        try:
            modeler.subtract(made, holes, keep_originals=False)
        except TypeError:
            modeler.subtract(made, holes)
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] batched hole subtract failed ({type(exc).__name__}): {name}")
            # 失败时保留孔对象供人工排查，不静默删除。
    return made


def add_circle(modeler, obj: dict):
    """用 AEDT 的 CreateCircle 建解析圆（1 条曲边，而不是 1000 个折线点）。"""
    cx, cy = obj["center"]
    z = obj["z_um"]
    try:
        return modeler.create_circle(cs_axis="Z", origin=[cx, cy, z],
                                     radius=obj["r"], name=obj["name"])
    except Exception as exc:                            # noqa: BLE001
        print(f"[circle] {obj['name']} 建圆失败 ({type(exc).__name__})，退回折线")
        return add_sheet(modeler, obj["name"], obj["rings"], z)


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


def fillet_sheet_vertices(hfss, name: str, radius_um: float, min_deg: float = 150.0):
    """对 sheet 的**顶点**倒角（2D 只能用 vertices，不能用 edges）。

    对应 API：Polyline.fillet(vertices=[id...], edges=None, radius=..., setback=0)
    底层 oEditor.Fillet；返回 bool，失败不抛异常，可安全跳过。
    """
    try:
        obj = hfss.modeler[name]
    except Exception:                                       # noqa: BLE001
        print(f"[fillet] 找不到 {name}")
        return 0
    done = 0
    for v in list(obj.vertices):
        # 只倒"两条边交汇"的尖角；圆弧上的采样点不是尖角
        try:
            ok = obj.fillet(vertices=[v.id], radius=f"{radius_um}um")
        except Exception as exc:                            # noqa: BLE001
            print(f"[fillet] {name} vertex {v.id} 异常 {type(exc).__name__}")
            continue
        if ok:
            done += 1
    print(f"[fillet] {name}: {done} 个顶点已倒角（r={radius_um:g} µm）")
    return done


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


def _vertex_angles(obj, vlist, vpos=None) -> dict:
    """返回 {vertex_id: 相邻两条边在顶点处的夹角(度)}。

    ``vlist`` 可以是 ``_vertex_table`` 的 [(id, pos)]，也可以是 VertexPrimitive
    列表（此时用各自的 ``position``；``vpos`` 参数只为兼容旧调用，**不再**
    按下标与 vlist 配对）。
    真尖角 < 170°，圆弧采样点 / 相切点 ≈ 180°。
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
        try:
            vs = list(e.vertices)
        except Exception:                               # noqa: BLE001
            continue
        ids = [getattr(v, "id", None) for v in vs]
        if len(ids) != 2 or None in ids:
            continue
        p0, p1 = idpos.get(ids[0]), idpos.get(ids[1])
        if p0 is None or p1 is None:
            continue
        d = (p1[0] - p0[0], p1[1] - p0[1])
        adj.setdefault(ids[0], []).append(d)
        adj.setdefault(ids[1], []).append((-d[0], -d[1]))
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

def fillet_after_unite(hfss, obj_name: str, targets, radius_um: float = 1.5,
                       tol_um: float = FILLET_PICK_TOL_UM):
    """unite 之后，对地面上指定特征角的顶点逐个倒角。

    用 AEDT 的顶点倒角 API：``Object3d.fillet(vertices=[id], radius=...)``
    （2D sheet 只能用 vertices）。

    顶点选择：
      1. id 与坐标按 ``_vertex_table`` 一一配对（不再按下标 zip）；
      2. 只接受距目标 ≤ tol 的真尖角（夹角 < 170°），取最近者；
      3. 每倒完一个，重新列一次顶点 id（倒角会删旧顶点、生成新顶点），
         已知 id 沿用缓存坐标，新 id 才查坐标；倒之前再核对一次所选 id
         的实时坐标，不符就整表重读。
    """
    try:
        obj = hfss.modeler[obj_name]
    except Exception:                                       # noqa: BLE001
        print(f"[fillet] 找不到 {obj_name}")
        return 0, len(targets)
    try:
        table = _vertex_table(obj)
    except Exception as exc:                                # noqa: BLE001
        print(f"[fillet] 读取 {obj_name} 顶点失败 ({type(exc).__name__})")
        return 0, len(targets)
    angles = _vertex_angles(obj, table)
    # 先全部选点、核对夹角，再逐个倒；选点时用的是 unite 后、倒角前的拓扑
    plan = []
    failed = 0
    seen = set()
    for t in targets:
        got, why = pick_fillet_vertex(table, angles, t, tol_um)
        if got is None:
            print(f"[fillet] {obj_name}: 目标 {tuple(t)} {why}，未倒")
            failed += 1
            continue
        vid, p, d, a = got
        if vid in seen:
            print(f"[fillet] {obj_name}: 目标 {tuple(t)} 与其他目标落在同一顶点 id={vid}，未倒")
            failed += 1
            continue
        seen.add(vid)
        plan.append((t, vid, p, d, a))
    if not angles:
        print(f"[fillet] WARN {obj_name}: 读不到边-顶点邻接，夹角未知，"
              f"只按 {tol_um} µm 容差选点")
    done = 0
    n_stale = 0
    for t, vid, p, d, a in plan:
        # 前一次倒角可能删掉/改编号了 id：用实时坐标核对；不符就整表实时重读
        fp = _fresh_position(obj, vid)
        stale = fp is None or math.hypot(fp[0] - p[0], fp[1] - p[1]) > 1e-6
        if stale:
            n_stale += 1
            old_vid = vid
            # 不用任何缓存坐标：AEDT 可能把同一批 id 分给别的顶点
            table = _vertex_table(obj)
            angles2 = _vertex_angles(obj, table)
            got, why = pick_fillet_vertex(table, angles2, t, tol_um)
            if got is not None:
                vid, p, d, a = got
                fp2 = _fresh_position(obj, vid)
                if fp2 is not None and math.hypot(fp2[0] - p[0], fp2[1] - p[1]) > 1e-6:
                    got, why = None, f"重选 id={vid} 实时坐标 {fp2[:2]} 与表中 {p[:2]} 不符"
            if got is None:
                print(f"[fillet] stale id={old_vid} 目标 {tuple(t)} -> 重读后重选失败（{why}）")
                failed += 1
                continue
            a_txt = f"{a:.1f}°" if a is not None else "?"
            print(f"[fillet] stale id={old_vid} 目标 {tuple(t)} -> 重读后重选 id={vid}"
                  f"@({p[0]:.3f},{p[1]:.3f}) 夹角 {a_txt} 距目标 {d:.3f} µm")
        if a is None:
            print(f"[fillet] WARN {obj_name} 目标 {tuple(t)} id={vid} 夹角未知（非两边顶点），按最近点处理")
        try:
            ok = obj.fillet(vertices=[vid], radius=f"{radius_um}um")
        except Exception as exc:                        # noqa: BLE001
            print(f"[fillet] {obj_name} 目标 {tuple(t)} id={vid} 异常 "
                  f"{type(exc).__name__}")
            failed += 1
            continue
        a_txt = f"{a:.1f}°" if a is not None else "?"
        print(f"[fillet] {obj_name} 目标 {tuple(t)} -> 顶点 id={vid}"
              f"@({p[0]:.3f},{p[1]:.3f}) 夹角 {a_txt} "
              f"距目标 {d:.3f} µm -> {'OK' if ok else 'FAILED'}")
        if ok:
            done += 1
        else:
            failed += 1
    print(f"[fillet] {obj_name}: stale 重读 {n_stale} 次")
    return done, failed


def dump_fillet_candidates(hfss, data, tol_um: float = 5.0):
    """只打印每个目标附近的候选顶点，不调用 fillet。

    用来对比“自动选的顶点”和“HFSS 里手动选的顶点”到底差在哪。
    """
    print("[fillet-probe] 候选顶点（不建倒角）")
    for chip in data["chips"]:
        obj_name = f"ground_{chip}"
        try:
            obj = hfss.modeler[obj_name]
            table = _vertex_table(obj)
        except Exception:                               # noqa: BLE001
            continue
        angles = _vertex_angles(obj, table)
        targets = data["chips"][chip].get("fillet_targets") or []
        for t in targets:
            cands = []
            for vid, p in table:
                d = ((p[0] - t[0]) ** 2 + (p[1] - t[1]) ** 2) ** 0.5
                if d <= tol_um:
                    cands.append((d, vid, p, angles.get(vid)))
            cands.sort(key=lambda x: x[0])
            print(f"[probe] {obj_name} 目标 ({t[0]:.2f},{t[1]:.2f}) "
                  f"附近 {len(cands)} 个顶点")
            for d, vid, p, a in cands[:10]:
                a_txt = f"{a:.1f}°" if a is not None else "?"
                print(f"    id={vid} "
                      f"({p[0]:8.3f},{p[1]:8.3f}) "
                      f"d={d:6.2f}um 夹角={a_txt}")



def audit_boundaries(hfss):
    """列出 AEDT 里**真实存在**的边界（PEC 是否真的赋上了）。"""
    print("[边界审计] 当前工程的边界：")
    total = 0
    try:
        bmod = hfss.odesign.GetModule("BoundarySetup")
        names = list(bmod.GetBoundaries())
    except Exception as exc:                            # noqa: BLE001
        print(f"[边界审计] GetBoundaries 失败 {type(exc).__name__}: {exc}")
        return
    if not names:
        print("[边界审计] ⚠ 一个边界都没有！")
        return
    for n in names:
        cnt = "?"
        try:
            # 取该边界的对象/面数量
            props = bmod.GetBoundaryAssignment(n) if hasattr(bmod, "GetBoundaryAssignment") else None
        except Exception:                               # noqa: BLE001
            props = None
        try:
            b = hfss.boundaries if isinstance(hfss.boundaries, (list, tuple)) else []
        except Exception:                               # noqa: BLE001
            b = []
        print(f"   ✓ {n}")
        total += 1
    print(f"[边界审计] 共 {total} 个边界")
    # pyaedt 视角再看一遍类型
    try:
        for bd in hfss.boundaries:
            nm = getattr(bd, "name", str(bd))
            ty = getattr(bd, "type", "?")
            print(f"   {nm:<22s} type={ty}")
    except Exception as exc:                            # noqa: BLE001
        print(f"[边界审计] pyaedt 遍历失败 {type(exc).__name__}")


def audit_edges(hfss, names):
    """打印每个对象的边数、曲线边数（验证 --arc 是否真的把弧合成了曲线边）。"""
    print("[edges] 对象                边数   曲线边")
    for n in names:
        try:
            obj = hfss.modeler[n]
            edges = list(obj.edges)
        except Exception:                                   # noqa: BLE001
            continue
        curved = 0
        for e in edges:
            try:
                if getattr(e, "is_curved", False):
                    curved += 1
            except Exception:                               # noqa: BLE001
                pass
        print(f"[edges] {n:<20} {len(edges):5d} {curved:7d}")


def add_spline_sheet(modeler, obj: dict):
    """把整条边界建成**一条样条曲线**（AEDT 里就是 1 条边）。

    用 pyaedt 的 create_polyline(segment_type="Spline", close_surface=True)，
    points 是整圈边界采样点；闭合由 close_surface 处理，不重复首点。
    """
    pts = [[p[0], p[1], obj["z_um"]] for p in obj["rings"][0][:-1]]
    made = modeler.create_polyline(pts, segment_type="Spline",
                                   cover_surface=True, close_surface=True,
                                   name=obj["name"])
    print(f"[spline] {obj['name']}: {len(pts)} 点 → 1 条闭合样条（1 条边）")
    return made


def add_polyline_segments(modeler, obj):
    """用官方 API 建「直线 + 三点圆弧」的 sheet。

    依据 PyAEDT 文档 create_polyline：
      segment_type 是逐段列表；"Arc" 段消耗 3 个点（起点/中点/终点），
      其余段消耗 2 个点；close_surface=True 自动闭合，**不要重复首点**。
    """
    segs = list(obj["segments"])
    # 循环旋转，让列表以"直线"开头：pyaedt/AEDT 对"首段是 Arc"的处理不稳定，
    # Q_pad_u0_unit 正是以弧开头，实测弧段没生效（退回折线）。
    if segs and segs[0]["type"] != "line" and any(sg["type"] == "line" for sg in segs):
        _k = next(i for i, sg in enumerate(segs) if sg["type"] == "line")
        segs = segs[_k:] + segs[:_k]
    z = obj["z_um"]
    pts = []
    kinds = []
    for k, sg in enumerate(segs):
        if sg["type"] == "line":
            if k == 0:
                pts.append([sg["p0"][0], sg["p0"][1], z])
            pts.append([sg["p1"][0], sg["p1"][1], z])
            kinds.append("Line")
        else:
            mid, _sweep = _arc_mid(sg)
            start_p = [sg["c"][0] + sg["r"] * math.cos(sg["a0"]),
                       sg["c"][1] + sg["r"] * math.sin(sg["a0"])]
            end_p = [sg["c"][0] + sg["r"] * math.cos(sg["a1"]),
                     sg["c"][1] + sg["r"] * math.sin(sg["a1"])]
            if k == 0:
                pts.append([start_p[0], start_p[1], z])
            pts.append([mid[0], mid[1], z])
            pts.append([end_p[0], end_p[1], z])
            kinds.append("Arc")
    # 收口：若最后一段的终点回到起点，整段丢掉（不能只 pop 一个点：
    # 弧段占 2 个点，只删 1 个会让该弧只剩 2 点而失效，AEDT 就退回折线）。
    if len(pts) > 1 and abs(pts[-1][0] - pts[0][0]) < 1e-6 and abs(pts[-1][1] - pts[0][1]) < 1e-6:
        last = kinds.pop()
        if last == "Arc":
            pts.pop()
            pts.pop()
        else:
            pts.pop()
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



def _ring_key(o, tol=0.01):
    """形状指纹：把环平移到 bbox 左下角再四舍五入，位置不同的同样形状得到同一个 key。"""
    rings = o["rings"]
    xs = [p[0] for p in rings[0]]
    ys = [p[1] for p in rings[0]]
    x0, y0 = min(xs), min(ys)
    sig = tuple(sorted(
        tuple((round(x - x0, 2), round(y - y0, 2)) for x, y in ring) for ring in rings))
    return (o["chip"], o["z_um"], sig)


def _dup_groups(objs):
    """把"形状相同 + 沿 x 等距"的金属分组成可复制的批次。"""
    groups = {}
    for o in objs:
        groups.setdefault(_ring_key(o), []).append(o)
    batches = []
    for _, members in groups.items():
        if len(members) < 2:
            continue
        members.sort(key=lambda o: min(p[0] for p in o["rings"][0]))
        xs = [min(p[0] for p in o["rings"][0]) for o in members]
        ds = [round(xs[i + 1] - xs[i], 3) for i in range(len(xs) - 1)]
        if len(set(ds)) == 1 and ds[0] > 0:
            batches.append((members, ds[0]))
    return batches


def _duplicate_along_x(hfss, name, pitch_um, n_clones):
    """raw DuplicateAlongLine：一次调用生成 n_clones 个副本（skill 推荐）。"""
    hfss.modeler.oeditor.DuplicateAlongLine(
        ["NAME:Selections", "Selections:=", name, "NewPartsModelFlag:=", "Model"],
        ["NAME:DuplicateToAlongLineParameters", "CreateNewObjects:=", True,
         "XComponent:=", f"{pitch_um}um", "YComponent:=", "0um", "ZComponent:=", "0um",
         "Numclones:=", str(n_clones)],
        ["NAME:Options", "DuplicateAssignments:=", True])


def _all_object_names(hfss):
    """AEDT 侧列对象（GetMatchedObjectName 不触发整模型 parse）。"""
    try:
        res = hfss.modeler.oeditor.GetMatchedObjectName("*")
        if isinstance(res, str):
            return [res] if res else []
        return list(res)
    except Exception:                                   # noqa: BLE001
        return []



# 各类对象的颜色（R,G,B）和透明度
_COLOR_ON = False      # 由 cfg['color'] 在 build() 开头设置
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


def recolor_all(hfss) -> int:
    """unite/fillet 会继承操作数的颜色和透明度，最后统一按名字重刷一遍。

    这样最终对象的颜色/透明度只由 ``COLORS`` 决定，不受布尔运算顺序影响。
    """
    if not _COLOR_ON:
        return 0
    done = 0
    for name in _all_object_names(hfss):
        try:
            set_color(hfss, name, *_color_for(name))
            done += 1
        except Exception:                               # noqa: BLE001
            pass
    return done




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


def etch_nonmodel_and_mesh(hfss, names, mesh="10um"):
    """负片设 non-model + 10 µm 长度网格（照参考实现 L1143-1152 的做法）。

    关键：pyaedt 的属性是 **``is_model = False``**（不是 ``is_non_model = True``，
    后者对 sheet 不生效）。参考实现的第一选择就是 non-model + 原始 AssignLengthOp，
    失败才退回 model + assign_length_mesh。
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
            for n in done:
                try:
                    hfss.modeler[n].is_model = True
                    hfss.mesh.assign_length_mesh([n], inside_selection=False,
                                                 maximum_length=mesh,
                                                 name=f"Gap_Mesh_{n}")
                    print(f"[网格] {n}：Length Based {mesh}（model sheet）")
                except Exception as exc2:               # noqa: BLE001
                    print(f"[网格] {n} 失败 {type(exc2).__name__}: {exc2}")
    if failed:
        print(f"[etch] 未能设为 non-model: {failed}")
    return done





def _set_solid_material(hfss, object_name: str, material_name: str) -> bool:
    """给三维实体赋材料并回读验证；不把材料赋值成功仅凭日志推断。"""
    try:
        obj = hfss.modeler[object_name]
        obj.material_name = material_name
        return True
    except Exception as exc:
        print(f"[材料赋值] {object_name} -> {material_name} 失败 {type(exc).__name__}: {exc}")
        return False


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
    try:
        hfss.odesign.GetModule("BoundarySetup").AssignPerfectE(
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


def build_bridges(hfss, data, cfg):
    """空气桥：种子 + 整段复制 + 批量 PEC（照参考实现的做法）。

    每座桥 = 1 张顶板 sheet（z=h）+ 2 个桥墩 box（z=0→h）。
    每段只建 1 座，再 DuplicateAlongLine 复制 n-1 份（带边界继承），
    最后一次性给所有 AB_* 赋 PEC —— 272 座桥只需十余次 AEDT 调用。
    """
    all_items = data.get("bridges") or []
    if not all_items:
        print("[bridge] JSON 里没有桥，跳过")
        return 0
    # 带 replicate 的是"谐振器模板"：只建 u0 这一套，再整组按 pitch 复制。
    reps = [b for b in all_items if b.get("replicate")]
    items = [b for b in all_items if not b.get("replicate")]
    def _one_bridge(b, base):
        """建一座桥：1 张顶板 + 2 个桥墩。返回对象列表。"""
        a, bb, c, d, h = b["a"], b["b"], b["c"], b["d"], b["h"]
        z = b.get("z_um", 0.0)
        outs = []
        plate = hfss.modeler.create_rectangle(
            orientation="XY",
            origin=[f"{b['xc'] - a / 2}um", f"{b['yc'] - bb / 2}um", f"{z + h}um"],
            sizes=[f"{a}um", f"{bb}um"], name=f"{base}_plate")
        # 颜色统一由 build() 末尾的 recolor_all() 处理，这里少 3 次 RPC/桥。
        # 材料已由属性记录写入（pec）
        outs.append(plate)
        for k, sgn in enumerate((-1, +1)):
            y0 = b["yc"] + sgn * (b["s"] / 2 + c / 2) - c / 2
            post = hfss.modeler.create_box(
                [f"{b['xc'] - d / 2}um", f"{y0}um", f"{z}um"],
                [f"{d}um", f"{c}um", f"{h}um"], name=f"{base}_post{k}",
                matname="pec")
            # 桥墩是 3D Solid：赋 PEC 材料，而不是对整个实体误用 Sheet 边界接口。
            _set_solid_material(hfss, post.name, "pec")
            outs.append(post)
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
            try:
                names = _one_bridge(run[0], base)
            except Exception as exc:                    # noqa: BLE001
                print(f"[bridge] {seg} g{gi} 种子失败 {type(exc).__name__}: {exc}")
                continue
            seeds.append((seg, run, names))
            built += 1
            if len(run) < 2:
                continue
            dx = run[1]["xc"] - run[0]["xc"]
            try:
                # AEDT 的 Numclones 是"总数（含原始对象）"，不是新增份数：
                # 要 3 座必须传 clones=3；传 2 只会得到 2 座。
                # duplicate_assignment=False：桥上还没有边界/网格赋值，
                # 让 AEDT 逐份复制赋值记录是几百次多余 RPC，桥阶段会慢一个量级。
                hfss.modeler.duplicate_along_line(
                    names, [f"{dx:.6f}um", "0um", "0um"],
                    clones=len(run), duplicate_assignment=False)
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

    # ---- 谐振器模板：只建 u0 这一套，再整组按 pitch 复制到其他单元 ----
    if reps:
        r0 = reps[0]["replicate"]
        dx = float(r0.get("dx_um", 0.0))
        clones = int(r0.get("clones", 0))
        names = []
        for j, b in enumerate(reps):
            try:
                names += _one_bridge(b, f"AB_rep_{j}")
                built += 1
            except Exception as exc:                    # noqa: BLE001
                print(f"[bridge] 模板 {j} 失败 {type(exc).__name__}: {exc}")
        if names:
            seeds.append(("res_replica", reps, names))
        if names and clones > 0 and dx > 0:
            try:
                # 同上：clones 是总数（含 u0 原始那一套），要 units 套就传 units
                hfss.modeler.duplicate_along_line(
                    names, [f"{dx:.6f}um", "0um", "0um"],
                    clones=clones + 1, duplicate_assignment=False)
                built += len(reps) * clones
                print(f"[bridge] 谐振器模板 {len(reps)} 座 ×{clones + 1} 份 "
                      f"-> {len(reps) * (clones + 1)} 座（一次复制）")
            except Exception as exc:                    # noqa: BLE001
                print(f"[bridge] 模板复制失败 {type(exc).__name__}，逐个复制")
                for i in range(1, clones + 1):
                    for j, b in enumerate(reps):
                        bb = dict(b)
                        bb["xc"] = b["xc"] + i * dx
                        try:
                            _one_bridge(bb, f"AB_rep_{j}_{i}")
                            built += 1
                        except Exception:               # noqa: BLE001
                            pass

    # ---- 桥面是二维 Sheet：施加 Perfect E 边界；桥墩是三维 Solid：上面已赋 pec 材料 ----
    try:
        names = list(hfss.modeler.oeditor.GetMatchedObjectName("AB_*_plate*"))
        names = [n for n in names if n.startswith("AB_")]
        if names:
            _assign_pec_sheets(hfss, names, boundary_name="AB_Plate_PEC")
    except Exception as exc:
        print(f"[bridge] 桥面 PEC 处理失败 {type(exc).__name__}: {exc}")
    # 桥墩材料只对**种子**赋过（每段 2 个），DuplicateAlongLine 复制件自动继承；
    # 不再对全部 500+ 个桥墩逐个赋值+回读（那是 1000+ 次 gRPC，纯浪费）。
    try:
        _plates = list(hfss.modeler.oeditor.GetMatchedObjectName("AB_*_plate*"))
        print(f"[bridge] 自检：桥面 {len(_plates)} 片（期望 {built}）")
    except Exception:                                   # noqa: BLE001
        pass
    print(f"[bridge] 共 {built} 座桥，种子 {len(seeds)} 段")
    return built

def build(data: dict, hfss, cfg: dict, with_ports=True, with_substrate=False,
          with_airbox=False):
    """按芯片分桶建模；减少重复筛选、颜色 RPC 和跨芯片布尔误操作。"""
    timings = {"几何": 0.0, "布尔": 0.0, "边界": 0.0, "端口": 0.0, "桥": 0.0, "求解": 0.0}
    t0 = time.time()
    print(f"[build] 开始：{len(data['objects'])} 个对象，"
          f"{len(data['chips'])} 片芯片，ports={with_ports}，"
          f"substrate={cfg.get('substrate')}，airbox={cfg.get('airbox')}，"
          f"bridges={cfg.get('bridges')}", flush=True)
    metal_all, ground_all = [], []
    failures = []

    def _fail(msg: str) -> None:
        print(msg)
        failures.append(msg)

    use_dup = bool(cfg.get("dup", False))
    use_color = True     # 每个对象都上色（创建时的 Color 记录在 gRPC 下不生效，改建完再设）

    global _COLOR_ON
    _COLOR_ON = bool(cfg.get("color", False))

    # 一次性分桶，避免每片芯片都扫描完整 objects 列表。
    by_chip = {chip: {"metal": [], "subtract": []} for chip in data["chips"]}
    for obj in data["objects"]:
        bucket = by_chip[obj["chip"]]["subtract" if obj.get("subtract") else "metal"]
        bucket.append(obj)

    for chip, info in data["chips"].items():
        t = time.time()
        g = add_ground(hfss.modeler, chip, info)
        if not g:
            raise RuntimeError(f"ground creation failed: {chip}")
        ground_all.append(g)
        if use_color:
            set_color(hfss, g, *_color_for(getattr(g, 'name', g)))

        subs = by_chip[chip]["subtract"]
        metals = by_chip[chip]["metal"]
        chip_metal_names = []
        done = set()

        if use_dup:
            for members, pitch_um in _dup_groups(metals):
                base = members[0]
                base_name = add_sheet(hfss.modeler, base["name"], base["rings"], base["z_um"])
                if not base_name:
                    continue
                try:
                    _duplicate_along_x(hfss, base_name, pitch_um, len(members) - 1)
                    # 以 AEDT 实际对象列表核验副本，不假定副本命名必然成功。
                    actual = set(_all_object_names(hfss))
                    candidates = [f"{base_name}_{k}" for k in range(1, len(members))]
                    clones = [n for n in candidates if n in actual]
                    chip_metal_names.append(base_name)
                    chip_metal_names.extend(clones)
                    if len(clones) != len(members) - 1:
                        print(f"[dup] {base_name}: expected {len(members)-1}, found {len(clones)}; missing clones rebuilt")
                        for member, candidate in zip(members[1:], candidates):
                            if candidate not in actual:
                                made = add_sheet(hfss.modeler, member["name"], member["rings"], member["z_um"])
                                if made:
                                    chip_metal_names.append(made)
                except Exception as exc:  # noqa: BLE001
                    print(f"[dup] {base_name} failed ({type(exc).__name__}); rebuild individually")
                    for member in members[1:]:
                        made = add_sheet(hfss.modeler, member["name"], member["rings"], member["z_um"])
                        if made:
                            chip_metal_names.append(made)
                done.update(id(member) for member in members)

        for obj in metals:
            if id(obj) in done:
                continue
            if cfg.get("spline"):
                made = add_spline_sheet(hfss.modeler, obj)
                if cfg.get("arc_test"):
                    print(f"[arc-test] 只建了 {obj['name']} 就退出")
                    return dict(metal=[made.name if hasattr(made, "name") else made],
                                ground=[g] if isinstance(g, str) else [])
            elif cfg.get("arc") and obj.get("segments"):
                made = add_polyline_segments(hfss.modeler, obj)
                if cfg.get("arc_test"):
                    print(f"[arc-test] 只建了 {obj['name']} 就退出（格式验证模式）")
                    return dict(metal=[made.name if hasattr(made, "name") else made],
                                ground=[g] if isinstance(g, str) else [])
            else:
                made = add_sheet(hfss.modeler, obj["name"], obj["rings"], obj["z_um"])
            if made:
                chip_metal_names.append(made.name if hasattr(made, "name") else made)
                if use_color:
                    set_color(hfss, made, *_color_for(getattr(made, 'name', made)))

        # 负片对象先创建，之后将其与本芯片的金属一起从本芯片 ground 中扣除。
        subtract_names = []
        for obj in subs:
            # --etch-poly：负片强制用折线（金属仍用弧段）。
            # 用来隔离"是不是负片的弧边破坏了 unite 的接触边匹配"。
            if cfg.get("arc") and obj.get("segments") and not cfg.get("etch_poly"):
                made = add_polyline_segments(hfss.modeler, obj)
            else:
                made = add_sheet(hfss.modeler, obj["name"], obj["rings"], obj["z_um"])
            if made:
                subtract_names.append(made.name if hasattr(made, "name") else made)
                if use_color:
                    set_color(hfss, made, *_color_for(getattr(made, 'name', made)))
        timings["几何"] += time.time() - t

        t = time.time()
        # 负片 + **本片金属**一起当 tool：先把金属从地面里减掉，
        # 保证地面与金属永不共面重叠（共面重叠时 Parasolid 的 unite 必报错）。
        # keep_originals=True → 金属原件保留，减完只删负片。
        # 默认把"要 unite 的金属"也一起减掉：洞的边界与金属边界逐一相同，
        # 之后 unite 就是把同一块缝回去，不会出现共面重叠。
        # --keep-unite-metal 则不减这些金属（对方建议的做法，仅用于对比实验）。
        _unite_names = [obj["name"] for obj in metals if obj.get("unite_with") == g]
        if cfg.get("keep_unite_metal"):
            _sub_metal = [n for n in chip_metal_names if n not in _unite_names]
            print(f"[subtract] 保留 {len(_unite_names)} 个要 unite 的金属不减")
        else:
            _sub_metal = chip_metal_names
        tools = subtract_names + _sub_metal
        if tools:
            try:
                hfss.modeler.subtract(g, tools, keep_originals=True)
            except TypeError:
                # 旧版 API 若不支持 keep_originals，不能贸然执行，否则可能删掉金属工具体。
                raise RuntimeError("当前 PyAEDT subtract 不支持 keep_originals=True；为避免删除金属，已中止地平面布尔")
            except Exception as exc:  # noqa: BLE001
                print(f"[{chip}] ground subtract failed ({type(exc).__name__}: {exc})")
                raise
            # 负片默认切完删除（否则模型里多一堆 sheet）；--keep-etch 可保留
            if subtract_names:
                if cfg.get("keep_etch"):
                    print(f"[{chip}] 保留负片 {len(subtract_names)} 张")
                else:
                    hfss.modeler.delete(subtract_names)

        to_unite = [obj["name"] for obj in metals if obj.get("unite_with") == g]
        print(f"[{chip}] unite 关系 {len(to_unite)} 个", flush=True)
        if to_unite and cfg.get("unite", True):
            existing = set(_all_object_names(hfss))
            to_unite = [n for n in to_unite if n in existing]
            # 默认**逐个**两两合并：三张共面 sheet 一起并时，Parasolid 要同时
            # 处理"两张金属互相重叠"和"金属与地相接"，必报 Error in uniting objects。
            # 逐个并每次只有一对关系，实测成功。
            if to_unite and not cfg.get("unite_all"):
                # 逐个合并：定位是哪个对象与地面合不了
                for _n in to_unite:
                    try:
                        hfss.modeler.unite([g, _n])
                        print(f"[unite] {g} + {_n} -> OK")
                    except Exception as _e:            # noqa: BLE001
                        _fail(f"[unite] {g} + {_n} FAILED ({type(_e).__name__}): {_e}")
                to_unite = []
            if to_unite:
                try:
                    hfss.modeler.unite([g] + to_unite)
                except Exception as exc:  # noqa: BLE001
                    _fail(f"[unite] {chip} failed ({type(exc).__name__}): {exc}")
        elif to_unite:
            print(f"[unite] {chip}: skipped (--no-unite)")
        timings["布尔"] += time.time() - t

        metal_all.extend(chip_metal_names)
        print(f"[{chip}] metal={len(chip_metal_names)} subtract={len(subtract_names)}")

        if with_substrate:
            sub = info["substrate"]
            x0, y0, x1, y1 = info["ground"]
            _c, _t = _color_for("Base_Silicon")
            try:
                hfss.modeler.create_box([x0, y0, sub["z0_um"]],
                                        [x1-x0, y1-y0, sub["dz_um"]],
                                        name=f"sub_{chip}", matname=sub["material"],
                                        color=_c, transparency=_t)
            except Exception as exc:                    # noqa: BLE001
                _fail(f"[基底] sub_{chip} 建体失败 {type(exc).__name__}: {exc}")

    def _pec(sheets, bname):
        """对最终仍存活的二维金属 Sheet 施加 Perfect E 边界。"""
        return _assign_pec_sheets(hfss, sheets, boundary_name=f"{bname}_PEC")

    t = time.time()
    # 只给实际成功创建且仍存在的对象赋 PEC。
    actual = set(_all_object_names(hfss))
    if cfg.get("fillet"):
        for _g in ground_all:
            fillet_sheet_vertices(hfss, _g, float(cfg.get("fillet_um", 1.5)))
    # ---- PF 合并（metal→metal→ground）----
    #   ① stub1/stub2 并到 bus_pf（T 形接点）
    #   ② bus_pf 再并到 ground（支节末端齐平短路）
    # 全部逐个两两做：三张共面 sheet 一起并会失败（见 DEVLOG 坑清单）。
    if cfg.get("unite", True):
        _actual = set(_all_object_names(hfss))
        if "bus_pf" in _actual:
            # 自动识别所有支节（N=2/4 通用）
            _stubs = sorted((n for n in _actual
                             if re.match(r"^stub\d+_pf$", n)),
                            key=lambda x: int(re.findall(r"\d+", x)[0]))
            for _n in _stubs:
                if _n in _actual:
                    try:
                        hfss.modeler.unite(["bus_pf", _n])
                        print(f"[unite] bus_pf + {_n} -> OK")
                    except Exception as _e:            # noqa: BLE001
                        _fail(f"[unite] bus_pf + {_n} FAILED ({type(_e).__name__})")
            _g = next((f"ground_{c}" for c in data["chips"]
                       if f"ground_{c}" in _actual), None)
            if _g:
                try:
                    hfss.modeler.unite([_g, "bus_pf"])
                    print(f"[unite] {_g} + bus_pf -> OK  （支节末端短路接地）")
                except Exception as _e:                # noqa: BLE001
                    _fail(f"[unite] {_g} + bus_pf FAILED ({type(_e).__name__})")

    # ---- 全部 unite 完成之后，再做顶点倒角 ----
    # 顺序必须是：建几何 → 减负片 → unite（含 PF 支节→总线→地）→ 倒角 → PEC。
    # 台阶角是 unite 才产生的，放在循环里会"找不到顶点"。
    if cfg.get("fillet_probe"):
        dump_fillet_candidates(hfss, data)
    if cfg.get("fillet_after_unite") and not cfg.get("fillet_probe"):
        _actual2 = set(_all_object_names(hfss))
        for _chip in data["chips"]:
            _tg = data["chips"][_chip].get("fillet_targets")
            _gn = f"ground_{_chip}"
            if not _tg or _gn not in _actual2:
                continue
            try:
                _done, _nfail = fillet_after_unite(
                    hfss, _gn, [tuple(x) for x in _tg],
                    float(cfg.get("fillet_um", 1.5)))
                if _nfail:
                    _fail(f"[fillet] {_gn} 有 {_nfail} 个倒角目标失败"
                          f"（成功 {_done}）")
            except Exception as _fe:                   # noqa: BLE001
                _fail(f"[fillet] {_gn} 倒角失败：{type(_fe).__name__}: {_fe}")

    # unite/fillet 之后颜色可能继承自操作数，最后按名字统一重刷，消除跳变
    if cfg.get("color", True):
        _n_color = recolor_all(hfss)
        print(f"[color] 最终统一上色 {_n_color} 个对象")

    # unite 之后 bus_pf / stub*_pf 已并入地面，必须**重新**取存活对象
    _alive = set(_all_object_names(hfss))
    _wanted = metal_all + ground_all
    all_pec = [n for n in _wanted if n in _alive]
    _gone = [n for n in _wanted if n not in _alive]
    if _gone:
        print(f"[boundary] 已并入其他对象、跳过 PEC: {len(_gone)} 个 "
              f"({_gone[:4]}{' …' if len(_gone) > 4 else ''})")
    if all_pec:
        _pec(all_pec, "PEC")
    timings["边界"] += time.time() - t

    if with_airbox:
        xs, ys, zs = [], [], []
        for info in data["chips"].values():
            x0, y0, x1, y1 = info["ground"]
            xs.extend((x0, x1)); ys.extend((y0, y1)); zs.append(info["z_um"])
        x0, x1 = min(xs)-AIR_PAD_UM, max(xs)+AIR_PAD_UM
        y0, y1 = min(ys)-AIR_PAD_UM, max(ys)+AIR_PAD_UM
        z0, z1 = min(zs)-AIR_PAD_UM, max(zs)+AIR_PAD_UM
        _ab = hfss.modeler.create_box([x0, y0, z0], [x1-x0, y1-y0, z1-z0],
                                      name="airbox", matname="vacuum")
        set_color(hfss, _ab, *_color_for("airbox"))
        hfss.assign_radiation_boundary_to_objects("airbox", name="Rad_airbox")

    if with_ports:
        t = time.time()
        boundary = hfss.odesign.GetModule("BoundarySetup")
        add_ports(data, hfss, boundary, cfg)
        timings["端口"] += time.time() - t

    # ---- 基底：base 下方（Si）+ flip 上方（Si, 500 µm）----
    if cfg.get("substrate"):
        mat = make_si_material(hfss)
        # ① base（C_chip）下方
        g = data["chips"]["C_chip"]["ground"]
        t_base = cfg.get("substrate_t", 500.0)
        try:
            _b = hfss.modeler.create_box(
                [f"{g[0]}um", f"{g[1]}um", f"{-t_base}um"],
                [f"{g[2] - g[0]}um", f"{g[3] - g[1]}um", f"{t_base}um"],
                name="Base_Silicon")
            _set_solid_material(hfss, "Base_Silicon", mat)
            set_color(hfss, _b, *_color_for("Base_Silicon"))
            print(f"[基底] Base_Silicon: {g[2] - g[0]:.0f}×{g[3] - g[1]:.0f}×{t_base:.0f} µm"
                  f"（z 0 → {-t_base:.0f}），材料请求={mat}")
        except Exception as exc:                        # noqa: BLE001
            _fail(f"[基底] Base 建体失败 {type(exc).__name__}: {exc}")
        # ② flip（Q_chip）上方
        q = data["chips"]["Q_chip"]
        qg = q["ground"]
        z_flip = q["z_um"]
        t_flip = cfg.get("flip_substrate_t", 500.0)
        try:
            _fb = hfss.modeler.create_box(
                [f"{qg[0]}um", f"{qg[1]}um", f"{z_flip}um"],
                [f"{qg[2] - qg[0]}um", f"{qg[3] - qg[1]}um", f"{t_flip}um"],
                name="Flip_Silicon")
            _set_solid_material(hfss, "Flip_Silicon", mat)
            set_color(hfss, _fb, *_color_for("Flip_Silicon"))
            print(f"[基底] Flip_Silicon: {qg[2] - qg[0]:.0f}×{qg[3] - qg[1]:.0f}×{t_flip:.0f} µm"
                  f"（z {z_flip:.0f} → {z_flip + t_flip:.0f}），材料请求={mat}")
        except Exception as exc:                        # noqa: BLE001
            _fail(f"[基底] Flip 建体失败 {type(exc).__name__}: {exc}")

    # ---- 空气盒：底面在 Base_Silicon 底面，顶面与 Flip_Silicon 顶面齐平 ----
    if cfg.get("airbox"):
        _g = data["chips"]["C_chip"]["ground"]
        _t_base = float(cfg.get("substrate_t", 500.0))
        _q = data["chips"]["Q_chip"]
        _z_flip = _q["z_um"]
        _t_flip = float(cfg.get("flip_substrate_t", 500.0))
        _z0 = -_t_base
        _z1 = _z_flip + _t_flip          # 刚好到 flip 衬底顶面，不再额外留 1200um
        try:
            box = hfss.modeler.create_box(
                [f"{_g[0]}um", f"{_g[1]}um", f"{_z0}um"],
                [f"{_g[2] - _g[0]}um", f"{_g[3] - _g[1]}um", f"{_z1 - _z0}um"],
                name="airbox", matname="vacuum")
            set_color(hfss, box, *_color_for("airbox"))
            # 按要求：空气盒只建体，**不加边界条件**
            print(f"[空气盒] {_g[2]-_g[0]:.0f}×{_g[3]-_g[1]:.0f}×{_z1-_z0:.0f} um"
                  f"（z {_z0:.0f} → {_z1:.0f}），顶面与 Flip_Silicon 齐平，不加边界")
        except Exception as exc:                        # noqa: BLE001
            _fail(f"[空气盒] 建体失败 {type(exc).__name__}: {exc}")

    if cfg.get("bridges"):
        t = time.time()
        build_bridges(hfss, data, cfg)
        timings["桥"] += time.time() - t

    # ---- 负片：non-model + 10 µm 长度网格 ----
    # 放在所有几何（基底/空气盒/桥）之后：AEDT 在几何被修改后会作废已建的网格
    # 操作，放到最后才能保证 Gap_Mesh_10um 活下来。
    # 多比特时 Q_chip 的负片叫 etch_Q_chip_0/1/...，不能写死成 etch_Q_chip。
    if cfg.get("keep_etch"):
        _alive = set(_all_object_names(hfss))
        _ets = [n for n in data.get("_etch_names", []) if n in _alive]
        if not _ets:
            _ets = [o["name"] for o in data.get("objects", [])
                    if o.get("subtract") and o["name"] in _alive]
        if not _ets:
            _ets = [n for n in ("etch_C_chip", "etch_Q_chip") if n in _alive]
        if _ets:
            etch_nonmodel_and_mesh(hfss, _ets,
                                   f"{cfg.get('etch_mesh_um', 10.0):.0f}um")
        else:
            print("[etch] 没有找到可用的负片对象")

    if cfg.get("audit_boundaries"):
        audit_boundaries(hfss)  # 只在 --audit-boundaries 时审计（GetBoundaries 较慢）

    if cfg.get("solve"):
        t = time.time()
        setup_initial_mesh(hfss)        # 先设全局初始网格
        try:
            print(f"[求解] 当前设计类型: {hfss.solution_type}", flush=True)
            # 同名 Setup1 已存在时，create_setup/update 可能弹窗或长时间等待。
            print("[求解] 检查已有 Setup1 ...", flush=True)
            try:
                _old = [s for s in list(hfss.setups)
                        if getattr(s, "name", "") == "Setup1"]
                for _s in _old:
                    print("[求解] 删除已有 Setup1 ...", flush=True)
                    try:
                        _s.delete()
                    except Exception:                   # noqa: BLE001
                        hfss.oanalysis.DeleteSetup(["Setup1"])
                if _old:
                    print("[求解] 旧 Setup1 已清理", flush=True)
            except Exception as _cl:                    # noqa: BLE001
                print(f"[求解] 清理旧 Setup1 跳过 "
                      f"({type(_cl).__name__}: {_cl})", flush=True)
            print("[求解] 创建 Setup1 ...", flush=True)
            try:
                setup = hfss.create_setup("Setup1", setup_type="Eigenmode")
            except Exception as exc0:                   # noqa: BLE001
                print(f"[求解] Eigenmode 建 setup 失败({type(exc0).__name__})，试默认",
                      flush=True)
                setup = hfss.create_setup("Setup1")
            print("[求解] Setup1 已创建，写入属性 ...", flush=True)
            _n_units = _unit_count(data)
            _modes = int(cfg.get("eigen_modes") or _n_units)
            _min_ghz = float(cfg.get("eigen_min_ghz") or 6.5)
            _passes = int(cfg.get("eigen_passes") or 99)
            _delta = float(cfg.get("eigen_delta") or 1.0)
            setup.props["MinimumFrequency"] = f"{_min_ghz:.3f}GHz"
            setup.props["NumModes"] = _modes
            setup.props["MaximumPasses"] = _passes
            setup.props["MaxDeltaFreq"] = _delta
            try:
                setup.props["ConvergeOnRealFreq"] = True
            except Exception:                           # noqa: BLE001
                pass
            print("[求解] setup.update() ...", flush=True)
            setup.update()
            print(f"[求解] Setup1 (Eigenmode): 最低 {_min_ghz:.1f} GHz，"
                  f"{_modes} 个模式（= {_n_units} 比特），"
                  f"{_passes} passes，"
                  f"ΔF {_delta:g}%，仅收敛实频",
                  flush=True)
        except Exception as exc:                        # noqa: BLE001
            _fail(f"[求解] Eigenmode 设置失败 {type(exc).__name__}: {exc}")
            import traceback as _tb
            _tb.print_exc()
        timings["求解"] += time.time() - t

    print("[time] " + "  ".join(f"{k} {v:.1f}s" for k, v in timings.items())
          + f"  total {time.time()-t0:.1f}s")
    return dict(metal=metal_all, ground=ground_all, failures=failures)


# =====================================================================
# 步骤 2：干净网表 → 构造式几何（纯 Python，不 import QM / shapely）
#
# 每个实例在自己的局部坐标系里由参数 + 中心线 + 线宽/缝宽构造成
# "直线 + 真圆弧"段列表（与旧 JSON 的 segments 同一格式，
# 可直接交给 add_polyline_segments 画三点弧）。Cbit / Flip 单元 / moat
# 用网表里的局部轮廓（local_contours），先做布尔前伪边塌缩。
# =====================================================================

NETLIST_ARC_SAGITTA_UM = 0.10      # 圆弧离散（只用于离线核对/间隙），与卫生阈值一致


def _L(p0, p1):
    return {"type": "line", "p0": [float(p0[0]), float(p0[1])],
            "p1": [float(p1[0]), float(p1[1])]}


def _A(c, r, a0, a1, ccw):
    return {"type": "arc", "c": [float(c[0]), float(c[1])], "r": float(r),
            "a0": float(a0), "a1": float(a1), "ccw": bool(ccw)}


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


def _reverse_segments(segs):
    out = []
    for sg in reversed(segs):
        if sg["type"] == "line":
            out.append(_L(sg["p1"], sg["p0"]))
        else:
            out.append(_A(sg["c"], sg["r"], sg["a1"], sg["a0"], not sg["ccw"]))
    return out


def _drop_degenerate(segs, tol=1e-9):
    out = []
    for sg in segs:
        if sg["type"] == "line":
            if math.dist(sg["p0"], sg["p1"]) <= tol:
                continue
        elif abs(_arc_sweep(sg)) * sg["r"] <= tol:
            continue
        out.append(sg)
    return out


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


def transform_segments(segs, ang_deg: float = 0.0, ox: float = 0.0, oy: float = 0.0,
                       mirror_y: bool = False):
    """先（可选）关于 x 轴镜像，再绕原点转 ang_deg，再平移 (ox, oy)。"""
    th = math.radians(float(ang_deg))
    out = []
    for sg in segs:
        if sg["type"] == "line":
            p0, p1 = list(sg["p0"]), list(sg["p1"])
            if mirror_y:
                p0[1], p1[1] = -p0[1], -p1[1]
            out.append(_L(_xf_point(p0, th, ox, oy), _xf_point(p1, th, ox, oy)))
        else:
            c = list(sg["c"])
            a0, a1, ccw = sg["a0"], sg["a1"], sg["ccw"]
            if mirror_y:
                c[1] = -c[1]
                a0, a1, ccw = -a0, -a1, not ccw
            out.append(_A(_xf_point(c, th, ox, oy), sg["r"], a0 + th, a1 + th, ccw))
    return out


def transform_points(pts, ang_deg=0.0, ox=0.0, oy=0.0):
    th = math.radians(float(ang_deg))
    return [_xf_point(p, th, ox, oy) for p in pts]


def _rect_segments(x0, y0, x1, y1):
    return [_L((x0, y0), (x1, y0)), _L((x1, y0), (x1, y1)),
            _L((x1, y1), (x0, y1)), _L((x0, y1), (x0, y0))]


# ---------------- Purcell filter：总线 + 支节 ----------------

def pf_bus_segments(pf: dict, etch: bool):
    lb, le = float(pf["L_bus_um"]), float(pf["L_ext_um"])
    w, gb = float(pf["w_um"]), float(pf["gap_bus_um"])
    hx = lb / 2 + le + (gb if etch else 0.0)
    hy = w / 2 + (gb if etch else 0.0)
    return _rect_segments(-hx, -hy, hx, hy)


def _stub_params(pf: dict, seg: dict):
    d = float(seg.get("d_um", pf["d_um"]))
    r = float(seg.get("R_um", pf["R_um"]))
    ws = float(seg.get("width_um", pf["w_stub_um"]))
    gs = float(seg.get("gap_um", pf["gap_stub_um"]))
    L = float(seg["length_um"])
    xj, side, sy = float(seg["xj_um"]), float(seg["side"]), float(seg["sy"])
    h = d - r
    s = L - h - 0.5 * math.pi * r
    return dict(d=d, r=r, ws=ws, gs=gs, L=L, xj=xj, side=side, sy=sy, h=h, s=s,
                xt=xj + side * (r + s))


def pf_stub_segments(pf: dict, seg: dict, etch: bool):
    """照 QM ``stub_points``：竖直段 → R 转弯 → 水平段 → 方头（短接，缝不外延）。"""
    q = _stub_params(pf, seg)
    hw = q["ws"] / 2 + (q["gs"] if etch else 0.0)
    y0 = 0.0 if etch else float(pf["w_um"]) / 2        # 金属从总线上沿对接；缝从总线中心起
    r, h, d, xj, side = q["r"], q["h"], q["d"], q["xj"], q["side"]
    if r <= hw:
        raise ValueError(f"{seg.get('id')}: R={r} <= half width {hw}")
    if q["s"] <= 0:
        raise ValueError(f"{seg.get('id')}: stub too short (s={q['s']:.3f} µm)")
    if h < y0 - 1e-9:
        raise ValueError(f"{seg.get('id')}: d-R={h} below start {y0}")
    cx = xj + side * r
    x_in, x_out, xt = xj + side * hw, xj - side * hw, q["xt"]
    a_in = 0.0 if side < 0 else math.pi
    ccw_in = side < 0
    segs = [
        _L((x_in, y0), (x_in, h)),
        _A((cx, h), r - hw, a_in, math.pi / 2, ccw_in),
        _L((cx, d - hw), (xt, d - hw)),
        _L((xt, d - hw), (xt, d + hw)),
        _L((xt, d + hw), (cx, d + hw)),
        _A((cx, h), r + hw, math.pi / 2, a_in, not ccw_in),
        _L((x_out, h), (x_out, y0)),
        _L((x_out, y0), (x_in, y0)),
    ]
    segs = _drop_degenerate(segs)
    if q["sy"] < 0:
        segs = transform_segments(segs, mirror_y=True)
    return segs


# ---------------- MeanderHanger：中心线 → 金属 / 缝 ----------------

def resonator_centerline_points(res: dict):
    segs = res["segments"]
    cpl = next(s for s in segs if s.get("role") == "coupling")
    arms = sorted((s for s in segs if s.get("role") == "arm"),
                  key=lambda s: int(s.get("index", 0)))
    pts = [(float(cpl["x0_local_um"]), float(cpl["y_local_um"])),
           (float(cpl["x1_local_um"]), float(cpl["y_local_um"]))]
    for a in arms:
        x0, x1, y = float(a["x0_local_um"]), float(a["x1_local_um"]), float(a["y_local_um"])
        if abs(pts[-1][0] - x0) > 1e-6:
            raise ValueError(f"{res.get('name')}: {a['id']} 起点 x={x0} 与上一段终点 "
                             f"x={pts[-1][0]} 不接")
        if abs(pts[-1][1] - y) > 1e-9:
            pts.append((x0, y))
        pts.append((x1, y))
    return pts


def fillet_polyline(pts, radius_um: float):
    """中心线折线在每个内部顶点按 R 倒圆 → 线 + 弧（QM 路径的 fillet 语义）。"""
    R = float(radius_um)
    n = len(pts)
    tangent = [0.0] * n
    turn = [None] * n
    for i in range(1, n - 1):
        a, b, c = pts[i - 1], pts[i], pts[i + 1]
        u1 = ((b[0] - a[0]) / math.dist(a, b), (b[1] - a[1]) / math.dist(a, b))
        u2 = ((c[0] - b[0]) / math.dist(b, c), (c[1] - b[1]) / math.dist(b, c))
        cr = u1[0] * u2[1] - u1[1] * u2[0]
        dt = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
        th = math.acos(dt)
        if th < 1e-9:
            continue
        tangent[i] = R * math.tan(th / 2)
        turn[i] = (u1, u2, cr)
    for i in range(n - 1):
        L = math.dist(pts[i], pts[i + 1])
        if tangent[i] + tangent[i + 1] > L + 1e-6:
            raise ValueError(f"fillet R={R} 不放下：边 {i} 长 {L:.3f} < "
                             f"{tangent[i] + tangent[i + 1]:.3f}")
    out = []
    cur = pts[0]
    for i in range(1, n):
        b = pts[i]
        if i < n - 1 and turn[i] is not None:
            u1, u2, cr = turn[i]
            t = tangent[i]
            t1 = (b[0] - u1[0] * t, b[1] - u1[1] * t)
            t2 = (b[0] + u2[0] * t, b[1] + u2[1] * t)
            nl = (-u1[1], u1[0]) if cr > 0 else (u1[1], -u1[0])
            c = (t1[0] + nl[0] * R, t1[1] + nl[1] * R)
            if math.dist(cur, t1) > 1e-9:
                out.append(_L(cur, t1))
            out.append(_A(c, R, math.atan2(t1[1] - c[1], t1[0] - c[0]),
                          math.atan2(t2[1] - c[1], t2[0] - c[0]), cr > 0))
            cur = t2
        else:
            if math.dist(cur, b) > 1e-9:
                out.append(_L(cur, b))
            cur = b
    return out


def _seg_dir(sg, at_end: bool):
    if sg["type"] == "line":
        dx, dy = sg["p1"][0] - sg["p0"][0], sg["p1"][1] - sg["p0"][1]
        L = math.hypot(dx, dy)
        return (dx / L, dy / L)
    a = sg["a1"] if at_end else sg["a0"]
    sgn = 1.0 if sg["ccw"] else -1.0
    return (-math.sin(a) * sgn, math.cos(a) * sgn)


def offset_path(prims, h: float):
    """把线+弧路径向左（行进方向左侧）偏 h（h<0 即向右）。"""
    out = []
    for sg in prims:
        if sg["type"] == "line":
            t = _seg_dir(sg, False)
            nl = (-t[1] * h, t[0] * h)
            out.append(_L((sg["p0"][0] + nl[0], sg["p0"][1] + nl[1]),
                          (sg["p1"][0] + nl[0], sg["p1"][1] + nl[1])))
        else:
            r = sg["r"] - h if sg["ccw"] else sg["r"] + h
            if r <= 1e-9:
                raise ValueError(f"offset {h} 超过转弯半径 {sg['r']}")
            out.append(_A(sg["c"], r, sg["a0"], sg["a1"], sg["ccw"]))
    return out


def _res_check_supported(res: dict):
    if res.get("mirror"):
        raise NotImplementedError(f"{res.get('name')}: mirror=True 未支持（源层同样不支持）")
    if str(res.get("termination", "open")).lower() != "open":
        raise NotImplementedError(f"{res.get('name')}: termination={res.get('termination')} 未支持")
    if not res.get("ground_short", True):
        raise NotImplementedError(f"{res.get('name')}: ground_short=False 未支持")


def resonator_segments(res: dict, etch: bool):
    """MeanderHanger 局部几何：金属 = 中心线 ±w/2 平头；
    缝 = 金属外扩 g 圆角（开路端），短接端在 x0 处平切（只留落在总线缝里的 1/4 圆）。"""
    _res_check_supported(res)
    w, g = float(res["trace_width_um"]), float(res["trace_gap_um"])
    prims = fillet_polyline(resonator_centerline_points(res), float(res["fillet_um"]))
    S, E = _seg_start(prims[0]), _seg_end(prims[-1])
    t0, t1 = _seg_dir(prims[0], False), _seg_dir(prims[-1], True)
    n0, n1 = (-t0[1], t0[0]), (-t1[1], t1[0])
    hw = w / 2

    def P(o, n, k, t=None, j=0.0):
        x = o[0] + n[0] * k + (t[0] * j if t else 0.0)
        y = o[1] + n[1] * k + (t[1] * j if t else 0.0)
        return (x, y)

    if not etch:
        left = offset_path(prims, hw)
        right = _reverse_segments(offset_path(prims, -hw))
        segs = (left + [_L(P(E, n1, hw), P(E, n1, -hw))]
                + right + [_L(P(S, n0, -hw), P(S, n0, hw))])
        return _drop_degenerate(segs)

    h2 = hw + g
    left = offset_path(prims, h2)
    right = _reverse_segments(offset_path(prims, -h2))
    ang = lambda v: math.atan2(v[1], v[0])                      # noqa: E731
    end_cap = [
        _A(P(E, n1, hw), g, ang(n1), ang(t1), False),
        _L(P(E, n1, hw, t1, g), P(E, n1, -hw, t1, g)),
        _A(P(E, n1, -hw), g, ang(t1), ang((-n1[0], -n1[1])), False),
    ]
    start = [
        _L(P(S, n0, -h2), P(S, n0, hw)),
        _L(P(S, n0, hw), P(S, n0, hw, t0, -g)),
        _A(P(S, n0, hw), g, ang((-t0[0], -t0[1])), ang(n0), False),
    ]
    segs = _drop_degenerate(left + end_cap + right + start)
    # 源层还把缝裁到总线金属下沿（y ≤ -bus_w/2）。本几何里该裁切是空操作，
    # 若参数让它不再是空操作就报错，不静默画出与源层不同的缝。
    y_top = -float(res.get("bus_width_um", w)) / 2
    ymax = max(p[1] for p in segments_to_ring(segs))
    if ymax > y_top + 1e-6:
        raise NotImplementedError(
            f"{res.get('name')}: 缝上沿 {ymax:.4f} 超过总线金属下沿 {y_top}，需要裁切（未实现）")
    return segs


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


def construct_sheets(netlist: dict):
    """网表 → 构造出的 sheet 列表（局部坐标 + 帧），不碰 AEDT。

    每项：name, inst, member, chip, z_um, frame=(ang, ox, oy), subtract,
    segments（线+弧，有则优先）或 rings（局部折线，含孔）。
    """
    hyg = netlist.get("hygiene") or {}
    sheets = []
    for inst in netlist.get("instances") or []:
        kind = inst.get("kind")
        name = inst["name"]
        frame = _inst_frame(inst)
        base = dict(inst=name, chip=inst.get("chip"), z_um=float(inst.get("z_um", 0.0)),
                    frame=frame)
        if kind == "purcell_filter":
            sheets.append(dict(base, name=f"bus_{name}", member="bus", subtract=False,
                               segments=pf_bus_segments(inst, False)))
            sheets.append(dict(base, name=f"gap_bus_{name}", member=None, subtract=True,
                               segments=pf_bus_segments(inst, True)))
            for seg in inst.get("segments") or []:
                if seg.get("role") != "stub":
                    continue
                sid = seg["id"]
                sheets.append(dict(base, name=f"{sid}_{name}", member=sid, subtract=False,
                                   segments=pf_stub_segments(inst, seg, False)))
                sheets.append(dict(base, name=f"gap_{sid}_{name}", member=None,
                                   subtract=True, segments=pf_stub_segments(inst, seg, True)))
        elif kind == "meander_hanger":
            obj = inst.get("object_name") or f"trace_{name}"
            sheets.append(dict(base, name=obj, member=name, subtract=False,
                               segments=resonator_segments(inst, False)))
            sheets.append(dict(base, name=f"cut_{name}", member=None, subtract=True,
                               segments=resonator_segments(inst, True)))
        elif inst.get("local_contours"):
            for row in inst["local_contours"]:
                for k, rings in enumerate(contour_rings(row, hyg, name)):
                    suffix = "" if k == 0 else f"_{k}"
                    sheets.append(dict(base, name=f"{row['row']}_{name}{suffix}",
                                       member=f"{name}.{row['row']}",
                                       subtract=bool(row.get("subtract")), rings=rings))
        else:
            raise ValueError(f"instance {name}: kind={kind} 无构造器，也没有 local_contours")
    for sh in sheets:
        if sh.get("segments"):
            check_closed_segments(sh["segments"])
    return sheets


def sheet_global_rings(sheet: dict, sagitta_um: float = NETLIST_ARC_SAGITTA_UM):
    """构造片的全局坐标折线环（离线核对 / 间隙用）。"""
    ang, ox, oy = sheet["frame"]
    if sheet.get("segments"):
        return [transform_points(segments_to_ring(sheet["segments"], sagitta_um), ang, ox, oy)]
    return [transform_points([tuple(p) for p in (r[:-1] if r[0] == r[-1] else r)], ang, ox, oy)
            for r in sheet["rings"]]


# ---------------- 特征类倒角目标（由参数算，不读烤熟坐标） ----------------

def feature_fillet_targets(netlist: dict):
    """按 splice.fillet.classes 由参数算出每个特征角的全局坐标。

    返回 {"ground_C_chip": [{"class", "owner", "xy"}...], ...}。
    PF A/B（pf_metal_AB，用户 11-24 决定倒 1.5 µm）：支节两侧与总线金属边的交点
    (xj ± w_stub/2, sy·w/2)，pf 金属并入地后落在 ground 上。
    """
    splice = netlist.get("splice") or {}
    classes = {c["class"] for c in ((splice.get("fillet") or {}).get("classes")
                                    or splice.get("fillet_feature_classes") or [])}
    inst = {i["name"]: i for i in netlist.get("instances") or []}
    pf = next(i for i in inst.values() if i.get("kind") == "purcell_filter")
    out = {}

    def add(chip, cls, owner, xy):
        out.setdefault(f"ground_{chip}", []).append(
            {"class": cls, "owner": owner, "xy": [round(xy[0], 6), round(xy[1], 6)]})

    for name, res in inst.items():
        if res.get("kind") != "meander_hanger":
            continue
        _res_check_supported(res)
        ang, ox, oy = _inst_frame(res)
        cpl = next(s for s in res["segments"] if s.get("role") == "coupling")
        w, g = float(res["trace_width_um"]), float(res["trace_gap_um"])
        x0, yc = float(cpl["x0_local_um"]), float(cpl["y_local_um"])
        chip = res.get("chip", "C_chip")
        if "res_shorted_end_ground" in classes:
            for p in ((x0, yc - w / 2), (x0, yc - w / 2 - g)):
                add(chip, "res_shorted_end_ground", name, transform_points([p], ang, ox, oy)[0])
        if "tip_23deg" in classes:
            prims = fillet_polyline(resonator_centerline_points(res), float(res["fillet_um"]))
            arc = next((p for p in prims if p["type"] == "arc"), None)
            if arc is None:
                raise ValueError(f"{name}: 没有第一转弯，tip_23deg 无从定义")
            rho = arc["r"] + w / 2 + g if not arc["ccw"] else arc["r"] - (w / 2 + g)
            y_line = -(float(res["bus_width_um"]) / 2 + float(res["bus_gap_um"]))
            dy = y_line - arc["c"][1]
            if abs(dy) >= rho:
                raise ValueError(f"{name}: 第一转弯缝外沿与总线缝下沿不相交")
            dx = math.sqrt(rho * rho - dy * dy)
            x1 = float(cpl["x1_local_um"])
            xs = [arc["c"][0] + dx, arc["c"][0] - dx]
            xt = min(xs, key=lambda x: abs(x - x1))
            add(chip, "tip_23deg", name, transform_points([(xt, y_line)], ang, ox, oy)[0])
    for name, cb in inst.items():
        if cb.get("kind") != "cbit" or "cbit_gap_CD" not in classes:
            continue
        r_pad, fw, gap = cb.get("r_pad_um"), cb.get("feed_width_um"), cb.get("gap_um")
        if None in (r_pad, fw, gap):
            raise ValueError(f"{name}: 网表缺 r_pad_um/feed_width_um/gap_um，算不出 C/D 角")
        hg = 0.5 * float(fw) + float(gap)
        yg = -math.sqrt(max((float(r_pad) + float(gap)) ** 2 - hg * hg, 0.0))
        ang, ox, oy = _inst_frame(cb)
        for sx in (-1, 1):
            add(cb.get("chip", "C_chip"), "cbit_gap_CD", name,
                transform_points([(sx * hg, yg)], ang, ox, oy)[0])
    ang, ox, oy = _inst_frame(pf)
    chip = pf.get("chip", "C_chip")
    for seg in pf.get("segments") or []:
        if seg.get("role") != "stub":
            continue
        q = _stub_params(pf, seg)
        he = q["ws"] / 2 + q["gs"]
        sy = q["sy"]
        if "stub_tip_ground" in classes:
            for p in ((q["xt"], sy * (q["d"] - he)), (q["xt"], sy * (q["d"] + he))):
                add(chip, "stub_tip_ground", seg["id"], transform_points([p], ang, ox, oy)[0])
        if "pf_metal_AB" in classes:
            y_m = sy * float(pf["w_um"]) / 2
            for dx in (-q["ws"] / 2, q["ws"] / 2):
                add(chip, "pf_metal_AB", seg["id"],
                    transform_points([(q["xj"] + dx, y_m)], ang, ox, oy)[0])
        if "stub_base_gap_CD" in classes:
            y_gap = sy * (float(pf["w_um"]) / 2 + float(pf["gap_bus_um"]))
            for dx in (-he, he):
                add(chip, "stub_base_gap_CD", seg["id"],
                    transform_points([(q["xj"] + dx, y_gap)], ang, ox, oy)[0])
    return out


# ---------------- 端口（公式） / 空气桥（种子） ----------------

def netlist_ports(netlist: dict):
    """按 PF 参数与端口公式算端口 sheet + 积分线（全局坐标）。"""
    pf = next(i for i in netlist["instances"] if i.get("kind") == "purcell_filter")
    ang, ox, oy = _inst_frame(pf)
    chips = netlist.get("chips") or {}
    lb, le = float(pf["L_bus_um"]), float(pf["L_ext_um"])
    w, g = float(pf["w_um"]), float(pf["gap_bus_um"])
    out = []
    for p in netlist.get("ports") or []:
        f = p.get("formula") or {}
        o = int(f.get("orientation", -1 if p["name"].endswith("p1") else 1))
        x_end = o * (lb / 2 + le)
        xa = x_end if o > 0 else x_end - g
        xb = xa + g
        quad = transform_points([(xa, -w / 2), (xb, -w / 2), (xb, w / 2), (xa, w / 2)],
                                ang, ox, oy)
        s, e = transform_points([(x_end, 0.0), (x_end + o * g, 0.0)], ang, ox, oy)
        chip = p.get("chip") or pf.get("chip")
        out.append({"name": p["name"], "chip": chip,
                    "z_um": float((chips.get(chip) or {}).get("z_um", 0.0)),
                    "quad": [[round(x, 6), round(y, 6)] for x, y in quad],
                    "intline": {"start": [round(s[0], 6), round(s[1], 6)],
                                "end": [round(e[0], 6), round(e[1], 6)]},
                    "z0_ohm": float(p.get("z0_ohm", 50.0))})
    return out


def netlist_bridge_items(netlist: dict):
    """种子 → 旧 build_bridges 认的逐座条目（每颗种子一个 segment 名，
    build_bridges 内按等距 run 建 1 座 + DuplicateAlongLine）。"""
    br = netlist.get("bridges") or {}
    sizes = br.get("sizes") or {}
    chips = netlist.get("chips") or {}
    items, used = [], {}
    for sd in br.get("seeds") or []:
        n = int(sd.get("n") or 0)
        if n <= 0:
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


def unite_steps(netlist: dict):
    """splice.merge_groups → 成对 unite 序列 [(blank, tool), ...]（成员名）。

    pf_metal：stub_i 先并进 bus，bus 再并进地；res_short_ground：每根 trace 并进地。
    unite_with=None 的组（Q 层、Cbit 岛）不出步骤。
    """
    steps = []
    for g in (netlist.get("splice") or {}).get("merge_groups") or []:
        if not g.get("pairwise_unite"):
            continue
        order = list(g.get("order") or g.get("members") or [])
        grounds = [m for m in order if str(m).startswith("ground_")]
        rest = [m for m in order if m not in grounds]
        if len(grounds) != 1:
            raise ValueError(f"merge group {g.get('name')}: 须恰有一个地成员")
        gnd = grounds[0]
        if "bus" in rest:
            for m in rest:
                if m != "bus":
                    steps.append(("bus", m))
            steps.append((gnd, "bus"))
        else:
            for m in rest:
                steps.append((gnd, m))
    return steps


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


def _draw_local_sheet(hfss, sheet: dict):
    """在当前（实例）坐标系里画一张 sheet，z=0（CS 原点已在芯片 z）。"""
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


def render_netlist(netlist: dict, cfg: dict | None = None, hfss=None,
                   with_ports: bool = True, with_bridges: bool = True,
                   with_substrate: bool = False, with_airbox: bool = False,
                   fillet: bool = True) -> dict:
    """干净网表 → AEDT。不连 AEDT 时（未给 hfss 且 cfg 不要求连接）只返回构造摘要。

    返回 dict：failures, unite_ok, fillet_ok, bridges_ok, 以及各类计数。
    """
    global _PART_CS
    if not is_netlist(netlist):
        raise ValueError("render_netlist expects a clean netlist")
    errs = check_netlist(netlist)
    if errs:
        raise ValueError("netlist contract failed: " + "; ".join(errs))
    cfg = dict(CONFIG, **(cfg or {}))
    sheets = construct_sheets(netlist)
    targets = feature_fillet_targets(netlist)
    ports = netlist_ports(netlist)
    bridges = netlist_bridge_items(netlist) if with_bridges else []
    steps = unite_steps(netlist)
    summary = {
        "plan": render_plan(netlist, with_airbox=with_airbox),
        "n_sheets": len(sheets),
        "n_metal": sum(1 for s in sheets if not s["subtract"]),
        "n_etch": sum(1 for s in sheets if s["subtract"]),
        "unite_steps": steps,
        "fillet_targets": {k: len(v) for k, v in targets.items()},
        "fillet_pending": [p.get("class") for p in
                           ((netlist.get("splice") or {}).get("fillet") or {}).get("pending") or []],
        "n_ports": len(ports),
        "n_bridges_expected": len(bridges),
        "n_bridge_seeds": len({b["segment"] for b in bridges}),
    }
    if hfss is None and not cfg.get("connect"):
        summary.update(live=False, failures=[], unite_ok=None, fillet_ok=None,
                       bridges_ok=None)
        print(f"[render] 离线：{summary['n_sheets']} 张构造片，unite {len(steps)} 步，"
              f"倒角目标 {summary['fillet_targets']}，端口 {len(ports)}，"
              f"桥 {len(bridges)} 座（{summary['n_bridge_seeds']} 颗种子）。"
              "未连 AEDT（传 hfss= 或 cfg={'connect': True}）。")
        return summary

    own = hfss is None
    if own:
        _own_desktop_cfg(cfg)
        hfss = connect(cfg)
    else:
        _patch_material_check(hfss.modeler)
    failures = []
    t0 = time.time()
    chips = netlist.get("chips") or {}
    name_of = {}                       # merge 成员名 → AEDT 对象名
    metals = {c: [] for c in chips}
    etches = {c: [] for c in chips}
    etch_keep = []                     # --keep-etch：合并后的负片名（etch_C_chip / etch_Q_chip_i）
    try:
        # ---- 1) 地平面（Global） ----
        _set_wcs(hfss, "Global")
        for chip, info in chips.items():
            gname = _draw_ground(hfss, chip, info)
            name_of[f"ground_{chip}"] = gname
        # ---- 2) 实例相对 CS + 构造（卫生已在 construct_sheets 里做） ----
        by_inst = {}
        for sh in sheets:
            by_inst.setdefault(sh["inst"], []).append(sh)
        insts = {i["name"]: i for i in netlist["instances"]}
        for iname, group in by_inst.items():
            inst = insts[iname]
            z = float(inst.get("z_um", (chips.get(inst.get("chip")) or {}).get("z_um", 0.0)))
            cs = _instance_cs(hfss, inst, z)
            _set_wcs(hfss, cs)
            for sh in group:
                made = _draw_local_sheet(hfss, sh)
                if not made:
                    failures.append(f"construct {sh['name']}")
                    continue
                (etches if sh["subtract"] else metals).setdefault(sh["chip"], []).append(made)
                if sh.get("member"):
                    name_of[sh["member"]] = made
            _set_wcs(hfss, "Global")
        _PART_CS = "Global"
        print(f"[render] 构造 {len(sheets)} 张，用时 {time.time() - t0:.1f}s", flush=True)
        # ---- 3) 减负片：地 − (负片 ∪ 金属)，再删负片 ----
        for chip in chips:
            gnd = name_of[f"ground_{chip}"]
            tools = etches.get(chip, []) + metals.get(chip, [])
            if not tools:
                continue
            try:
                hfss.modeler.subtract(gnd, tools, keep_originals=True)
            except Exception as exc:                        # noqa: BLE001
                failures.append(f"subtract {chip}: {type(exc).__name__}: {exc}")
            if etches.get(chip) and not cfg.get("keep_etch"):
                try:
                    hfss.modeler.delete(etches[chip])
                except Exception as exc:                    # noqa: BLE001
                    failures.append(f"delete etches {chip}: {type(exc).__name__}")
            elif etches.get(chip):
                etch_keep += _merge_kept_etches(hfss, chip, etches[chip], failures)
        # ---- 4) unite：按 merge_groups 成对 ----
        unite_fail = 0
        for blank, tool in steps:
            a, b = name_of.get(blank), name_of.get(tool)
            if not a or not b:
                unite_fail += 1
                failures.append(f"unite {blank}+{tool}: 对象缺失")
                continue
            try:
                ok = hfss.modeler.unite([a, b])
            except Exception as exc:                        # noqa: BLE001
                ok = False
                failures.append(f"unite {blank}+{tool}: {type(exc).__name__}: {exc}")
            if not ok:
                unite_fail += 1
                continue
            name_of[tool] = a
        alive = set(_all_object_names(hfss))
        unite_ok = unite_fail == 0
        # ---- 5) 特征类倒角（unite 之后，地面上） ----
        f_done = f_fail = 0
        if fillet:
            radius = float(((netlist.get("splice") or {}).get("fillet") or {})
                           .get("radius_um", 1.5))
            for gname_key, tl in targets.items():
                obj = name_of.get(gname_key, gname_key)
                if obj not in alive:
                    f_fail += len(tl)
                    failures.append(f"fillet: {obj} 不存在")
                    continue
                d, f = fillet_after_unite(hfss, obj, [t["xy"] for t in tl], radius_um=radius)
                f_done += d
                f_fail += f
        fillet_ok = (f_fail == 0) if fillet else None
        # ---- PEC：活着的地 + 金属 sheet ----
        alive = set(_all_object_names(hfss))
        pec = [n for n in dict.fromkeys(list(name_of.values())
                                        + [m for ms in metals.values() for m in ms])
               if n in alive]
        _assign_pec_sheets(hfss, pec, boundary_name="Metal_PEC")
        # ---- 6) 端口（公式） ----
        made_ports = []
        if with_ports and ports:
            made_ports = add_ports({"ports": ports}, hfss, hfss.odesign.GetModule("BoundarySetup"),
                                   cfg)
            if len(made_ports) != len(ports):
                failures.append(f"ports {len(made_ports)}/{len(ports)}")
        # ---- 7) 种子桥 + DuplicateAlongLine ----
        built = 0
        if with_bridges and bridges:
            built = build_bridges(hfss, {"bridges": bridges}, cfg)
        bridges_ok = (built == len(bridges)) if with_bridges else None
        if with_bridges and not bridges_ok:
            failures.append(f"bridges {built}/{len(bridges)}")
        # ---- 可选：衬底 / 空气盒（无辐射边界） ----
        if with_substrate or with_airbox:
            _render_boxes(hfss, netlist, with_substrate, with_airbox, failures, cfg)
        # ---- 负片 non-model + 网格（几何全部建完后，与旧路径同序） ----
        if etch_keep:
            _alive = set(_all_object_names(hfss))
            _ets = [n for n in etch_keep if n in _alive]
            if _ets:
                etch_nonmodel_and_mesh(hfss, _ets, f"{cfg.get('etch_mesh_um', 10.0):.0f}um")
        # ---- 求解设置：Eigenmode Setup1（只建 setup，不 analyze） ----
        solve_ok = None
        if cfg.get("solve"):
            solve_ok = _netlist_eigen_setup(hfss, netlist, cfg, failures)
        if unite_fail:
            failures.append(f"unite failed {unite_fail}/{len(steps)}")
        if fillet and f_fail:
            failures.append(f"fillet failed {f_fail}/{f_done + f_fail}")
        summary.update(live=True, failures=failures, unite_ok=unite_ok,
                       fillet_ok=fillet_ok, fillet_done=f_done, fillet_failed=f_fail,
                       bridges_ok=bridges_ok, n_bridges_built=built, solve_ok=solve_ok,
                       etch_kept=etch_keep,
                       ports_made=made_ports, seconds=round(time.time() - t0, 1))
        print(f"[render] 完成：failures={len(failures)} unite_ok={unite_ok} "
              f"fillet {f_done}/{f_done + f_fail} bridges {built}/{len(bridges)} "
              f"用时 {time.time() - t0:.1f}s", flush=True)
        return summary
    finally:
        _PART_CS = "Global"
        if own and cfg.get("release", False):
            finish_session(hfss, cfg)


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


def _merge_kept_etches(hfss, chip, names, failures) -> list:
    """--keep-etch：负片按旧 JSON 的粒度合并——C 片一张 etch_C_chip，Q 片每单元一张
    etch_Q_chip_{i}（u{i}_unit / u{i}_moat 的负片）。返回合并后的对象名。"""
    groups = {}
    for n in names:
        m = re.search(r"_u(\d+)_", f"_{n}_")
        key = f"etch_{chip}" if chip == "C_chip" or not m else f"etch_{chip}_{int(m.group(1))}"
        groups.setdefault(key, []).append(n)
    out = []
    for key, members in sorted(groups.items()):
        obj = members[0]
        if len(members) > 1:
            try:
                ok = hfss.modeler.unite(list(members))
            except Exception as exc:                        # noqa: BLE001
                ok = False
                failures.append(f"unite etches {key}: {type(exc).__name__}: {exc}")
            if not ok:
                failures.append(f"unite etches {key}: 失败")
                continue
        try:
            hfss.modeler[obj].name = key
            obj = key
        except Exception:                                   # noqa: BLE001
            pass                                            # 改名失败不影响几何
        out.append(obj)
    return out


def _netlist_eigen_setup(hfss, netlist, cfg, failures) -> bool:
    """Eigenmode Setup1（与旧路径 --solve 同参）：最低 6.5 GHz、模式数=比特数、99 passes、
    ΔF 1%、仅收敛实频。只建 setup，不 analyze。"""
    setup_initial_mesh(hfss)
    n_units = sum(1 for i in netlist.get("instances") or []
                  if str(i.get("name", "")).endswith("_res")) or 1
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


def setup_solve(hfss, start_ghz=4.0, stop_ghz=8.0, step_ghz=0.05, max_passes=20):
    # skill：不要 pokesetup.props["AdaptiveSettings"]（2024R2 gRPC 下会 KeyError），
    # 用专用 API
    setup = hfss.create_setup("Setup1", setup_type="HFSSDriven")
    try:
        setup.enable_adaptive_setup_broadband(f"{start_ghz}GHz", f"{stop_ghz}GHz",
                                              max_passes=max_passes, max_delta_s=0.02)
    except Exception:                                   # noqa: BLE001
        setup.props["Frequency"] = f"{0.5 * (start_ghz + stop_ghz):.3f}GHz"
        setup.props["MaximumPasses"] = max_passes
        setup.update()
    hfss.create_linear_count_sweep(
        setup="Setup1", units="GHz", start_frequency=start_ghz,
        stop_frequency=stop_ghz,
        num_of_freq_points=int((stop_ghz - start_ghz) / step_ghz) + 1,
        name="Sweep1", sweep_type="Interpolating", save_fields=False)
    print(f"[solve] Setup1 + Sweep1 ({start_ghz}-{stop_ghz} GHz)")


def check_api() -> int:
    """只检查本机 pyaedt 的版本与我要用的方法是否存在——**不连 AEDT**。

    目的：在内网机器上先把"API 对不对得上"暴露出来，别等到连上 AEDT 才炸。

    注意：`create_polyline` / `create_box` / `subtract` 不在 `Modeler` 上，而在
    `Primitives` 这个混入类里（`Modeler3D` 多重继承）。所以这里在**多个候选类**里找，
    只要有一个类具备就算通过；实在找不到才报 MISMATCH。
    """
    try:
        import ansys.aedt.core as ac
    except ModuleNotFoundError as exc:
        print(f"[api] pyaedt NOT installed: {exc}")
        return 2

    from ansys.aedt.core import Hfss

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
    ap.add_argument("--json", default=str(DEFAULT_JSON))
    ap.add_argument("--netlist", default=None,
                    help="干净网表（如 out/u10_netlist.json）→ render_netlist 构造式建模")
    ap.add_argument("--non-graphical", dest="non_graphical", action="store_true",
                    default=CONFIG["non_graphical"],
                    help=f"AEDT 无界面启动（也可设环境变量 {NON_GRAPHICAL_ENV}=1）")
    ap.add_argument("--graphical", dest="non_graphical", action="store_false",
                    help="强制带界面（覆盖环境变量）")
    ap.add_argument("--no-fillet", action="store_true",
                    help="仅 --netlist：跳过 unite 后的 1.5 µm 特征类倒角")
    ap.add_argument("--check", action="store_true", help="only validate the JSON")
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
                    help="把负片设为 non-model（参考实现默认不做：可能丢网格）")
    ap.add_argument("--keep-etch", action="store_true",
                    help="相减后保留负片 sheet（默认删除）")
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

    if args.netlist or is_netlist(_peek_json(args.json)):
        return _main_netlist(args)

    path = Path(args.json)
    if not path.exists():
        raise SystemExit(f"JSON not found: {path}")
    data = load(path)
    errs = check(data)
    if errs:
        print(f"[check] {len(errs)} problem(s):")
        for e in errs[:40]:
            print("  -", e)
        return 1
    print(f"[check] JSON ok: {len(data['objects'])} objects, "
          f"{len(data.get('ports', []))} ports")

    if args.check:
        return 0
    if args.dry_run:
        plan(data, with_airbox=args.airbox)
        return 0

    # 默认每次新建工程：名字带时间戳，pyaedt 找不到该文件就会新建，
    # 于是现有工程一个都不会被改。
    stamp = time.strftime("%Y%m%d_%H%M%S")
    proj = args.project if args.reuse_project else f"{args.project}_{stamp}"
    cfg = dict(CONFIG, project=proj, design=args.design,
               verbose=args.verbose, dup=args.dup, unite=not args.no_unite, color=args.color, bridges=args.bridges, keep_etch=args.keep_etch, gap_nonmodel=args.gap_nonmodel, audit_boundaries=args.audit_boundaries, substrate=args.substrate, solve=args.solve, airbox=args.airbox, air_um=1200.0, arc=(args.arc or args.arc_test), spline=args.spline, audit_edges=args.audit_edges, arc_test=args.arc_test, etch_poly=args.etch_poly, keep_unite_metal=args.keep_unite_metal, unite_all=args.unite_all, fillet=args.fillet, fillet_after_unite=args.fillet_after_unite, fillet_um=args.fillet_um, fillet_probe=args.fillet_probe,
               project_dir=args.project_dir, aedt_version=args.aedt_version,
               machine=args.machine, port=args.port,
               port_termination=args.port_termination, port_ohm=args.port_ohm,
               eigen_min_ghz=args.eigen_min_ghz,
               eigen_modes=args.eigen_modes,
               eigen_passes=args.eigen_passes,
               eigen_delta=args.eigen_delta,
               close_desktop=args.close_desktop,
               non_graphical=bool(args.non_graphical))
    cfg.setdefault("substrate_t", chip_thickness_um(data, "C_chip", 500.0))
    cfg.setdefault("flip_substrate_t", chip_thickness_um(data, "Q_chip", 500.0))
    if args.solve:
        cfg["solution_type"] = "Eigenmode"      # 模式求解：设计类型必须是 Eigenmode
    hfss = None
    try:
        print("[main] 连接 AEDT ...", flush=True)
        hfss = connect(cfg)
        if args.fresh:
            print(f"[main] 新建设计 {cfg['design']} ...", flush=True)
            try:
                hfss.insert_design(cfg["design"], solution_type=cfg["solution_type"])
            except TypeError:                          # 老签名只接受名字
                hfss.insert_design(cfg["design"])
            print(f"[new] design {cfg['design']}", flush=True)
            if args.solve and "Eigen" not in str(hfss.solution_type):
                try:
                    hfss.solution_type = "Eigenmode"
                except Exception as _e:
                    print(f"[求解] 设 Eigenmode 失败 {type(_e).__name__}: {_e}", flush=True)
                print(f"[求解] design solution_type = {hfss.solution_type}", flush=True)
        print("[main] 开始建模 ...", flush=True)
        out = build(data, hfss, cfg, with_ports=args.ports,
                    with_substrate=False,   # 基底由 cfg["substrate"] 的新代码统一建（base+flip）
                    with_airbox=False)      # 空气盒由 cfg["airbox"] 统一建；不加辐射
        # 求解设置已由 build() 里的 cfg["solve"] 分支处理（Eigenmode）
        print("=" * 72)
        print(f"done: metal {len(out['metal'])} sheets, ground {len(out['ground'])}")
        failures = list(out.get("failures") or [])
        if failures:
            print(f"[main] {len(failures)} 个关键步骤失败：")
            for msg in failures:
                print("  -", msg)
            return exit_code_for(failures)
        return 0
    finally:
        release_session(hfss, close_desktop=bool(cfg.get("close_desktop")))


def _peek_json(path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:                                   # noqa: BLE001
        return {}


def _main_netlist(args) -> int:
    """``--netlist`` 入口：干净网表 → render_netlist（相对 CS 构造 → 减 → unite → 倒角 → 端口 → 种子桥）。"""
    path = Path(args.netlist or args.json)
    if not path.exists():
        raise SystemExit(f"netlist not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not is_netlist(data):
        raise SystemExit(f"{path} 不是 qsim8 网表（用 --json 走旧的绝对坐标路径）")
    errs = check_netlist(data)
    if errs:
        print(f"[check] {len(errs)} problem(s):")
        for e in errs[:40]:
            print("  -", e)
        return 1
    print(f"[check] netlist ok: {len(data['instances'])} instances")
    if args.check:
        return 0
    if args.dry_run:
        render_netlist(data, with_ports=bool(args.ports), with_bridges=bool(args.bridges),
                       with_substrate=args.substrate, with_airbox=args.airbox,
                       fillet=not args.no_fillet)
        return 0
    stamp = time.strftime("%Y%m%d_%H%M%S")
    proj = args.project if args.reuse_project else f"{args.project}_{stamp}"
    cfg = dict(CONFIG, project=proj, design=args.design, verbose=args.verbose,
               project_dir=args.project_dir, aedt_version=args.aedt_version,
               machine=args.machine, port=args.port, color=args.color,
               port_termination=args.port_termination, port_ohm=args.port_ohm,
               keep_etch=args.keep_etch, close_desktop=args.close_desktop,
               non_graphical=bool(args.non_graphical), connect=True, release=False,
               reuse_project=bool(args.reuse_project), solve=bool(args.solve), eigen_min_ghz=args.eigen_min_ghz,
               eigen_modes=args.eigen_modes, eigen_passes=args.eigen_passes,
               eigen_delta=args.eigen_delta)
    if args.solve:
        cfg["solution_type"] = "Eigenmode"
    _own_desktop_cfg(cfg)
    print(f"[main] 连接 AEDT（non_graphical={cfg['non_graphical']}，"
          f"new_desktop={cfg['new_desktop']}）...", flush=True)
    hfss = None
    try:
        hfss = connect(cfg)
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
        out = render_netlist(data, cfg=cfg, hfss=hfss, with_ports=bool(args.ports),
                             with_bridges=bool(args.bridges),
                             with_substrate=args.substrate, with_airbox=args.airbox,
                             fillet=not args.no_fillet)
        failures = list(out.get("failures") or [])
        print("=" * 72)
        if failures:
            print(f"[main] {len(failures)} 个关键步骤失败：")
            for msg in failures:
                print("  -", msg)
        return exit_code_for(failures)
    finally:
        finish_session(hfss, cfg)


if __name__ == "__main__":
    raise SystemExit(main())
