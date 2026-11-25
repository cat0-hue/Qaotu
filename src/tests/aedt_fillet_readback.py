# -*- coding: utf-8 -*-
"""联机读回驱动（测试用，不属于实现）。仅由 test_fillet_live.py / test_render_netlist_live.py 在
QSIM8_RUN_AEDT=1 时以子进程调用::

    python aedt_fillet_readback.py <build_hfss.py> <report.json> <build_hfss 参数...>

原样调用 ``build_hfss.main(argv)``；只在 ``release_session`` 释放桌面之前
读回：对象数（实体/面）、AB_ 空气桥对象、ground_C_chip 的顶点（id 与坐标按
``v.position`` 一一对应，不按下标 zip）、AEDT 消息窗口、设计类型 / setup / 边界，
以及调用到的渲染入口计数 ``entry_calls``（render_netlist / build_from_netlist / build）、
指定对象的包围盒 ``bboxes``（默认 3 个 Q 片金属 + Base_Silicon / Flip_Silicon / airbox，
``QSIM8_READBACK_BBOX`` 逗号列表可覆盖；单位见 ``model_units``）、存盘结果 ``save_project``
（build_hfss.finish_session 自己存盘时记录其结果；它不存盘（有界面会话）时，本驱动在读回后
调一次 hfss.save_project() 并记录 by="readback"）、点探针 ``probes``（``QSIM8_READBACK_PROBES``：
每点落在哪些体上，用于 Cbit 负片鼓包处的形状判定）。
不增删改任何几何。test_render_netlist_live.py（步骤 2 新渲染路径，``--netlist``）也用它。
"""
import json
import os
import sys
import time
import traceback

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:  # noqa: BLE001
        pass

BH, REPORT = os.path.abspath(sys.argv[1]), sys.argv[2]
sys.path.insert(0, os.path.dirname(BH))
import importlib.util  # noqa: E402
_spec = importlib.util.spec_from_file_location("build_hfss", BH)
bh = importlib.util.module_from_spec(_spec)
sys.modules["build_hfss"] = bh
_spec.loader.exec_module(bh)
_orig = bh.release_session
# 记录走的是哪条渲染入口（步骤 2 新路径 render_netlist / build_from_netlist，或旧 build）。
# 只计数、原样转调，不改参数和返回值。
_calls = {}


def _count(name, fn):
    def wrapper(*a, **k):
        _calls[name] = _calls.get(name, 0) + 1
        return fn(*a, **k)
    return wrapper


for _name in ("render_netlist", "build_from_netlist", "build"):
    if callable(getattr(bh, _name, None)):
        setattr(bh, _name, _count(_name, getattr(bh, _name)))

BBOX_NAMES = [n for n in (os.environ.get("QSIM8_READBACK_BBOX") or
                          "Q_pad_u0_unit,C1_3_u5_unit,Q_pad_u9_unit,Base_Silicon,Flip_Silicon,airbox"
                          ).split(",") if n.strip()]
_save = {}


def _record_save(hfss, by):
    """包一层 hfss.save_project：只记录返回值 / 异常，原样转调。"""
    orig = hfss.save_project

    def wrapper(*a, **k):
        try:
            ret = orig(*a, **k)
        except Exception as exc:  # noqa: BLE001
            _save.update(by=by, ok=False, error=f"{type(exc).__name__}: {exc}")
            raise
        _save.update(by=by, ok=bool(ret) if ret is not None else True, returned=repr(ret))
        return ret
    hfss.save_project = wrapper


_orig_finish = getattr(bh, "finish_session", None)
if callable(_orig_finish):
    def _finish(hfss, cfg):
        if hfss is not None:
            _record_save(hfss, "build_hfss.finish_session")
        return _orig_finish(hfss, cfg)
    bh.finish_session = _finish


def _readback(hfss):
    r = {"t0": time.time()}
    m = hfss.modeler
    names = list(m.object_names)
    r["n_objects"] = len(names)
    r["n_solids"] = len(m.solid_names)
    r["n_sheets"] = len(m.sheet_names)
    r["object_names"] = names
    r["ab_objects"] = [n for n in names if n.startswith("AB_")]
    try:
        r["solution_type"] = str(hfss.solution_type)
        r["setups"] = list(hfss.setup_names or [])
        r["boundaries"] = [[b.name, b.type] for b in hfss.boundaries]
    except Exception as exc:  # noqa: BLE001
        r["setup_error"] = repr(exc)
    try:
        g = m["ground_C_chip"]
        r["ground_vertices"] = [[v.id, [float(c) for c in v.position][:2]]
                                for v in list(g.vertices)]
    except Exception as exc:  # noqa: BLE001
        r["ground_error"] = repr(exc)
    try:
        msgs = hfss.odesktop.GetMessages(hfss.project_name, hfss.design_name, 0)
        r["aedt_messages"] = [str(x) for x in msgs]
    except Exception as exc:  # noqa: BLE001
        r["aedt_messages_error"] = repr(exc)
    r["entry_calls"] = dict(_calls)
    try:
        r["model_units"] = str(m.model_units)
    except Exception as exc:  # noqa: BLE001
        r["model_units_error"] = repr(exc)
    r["bboxes"] = {}
    for n in BBOX_NAMES:
        try:
            r["bboxes"][n] = [float(v) for v in m[n].bounding_box] if n in names else None
        except Exception as exc:  # noqa: BLE001
            r["bboxes"][n] = repr(exc)
    # 点探针：QSIM8_READBACK_PROBES=[{"id","z","inside":[x,y],"bulge":[x,y]}, ...]（µm）。
    # 记录每个点落在哪些体上（GetBodyNamesByPosition，含非模型体——--keep-etch 的 etch_C_chip 是非模型）。
    # 每点原样记录（Ex 要求：探针不灵时也能看到 AEDT 实际回了什么）：
    #   raw_pyaedt  = modeler.get_bodynames_from_position 的返回值 repr（pyaedt 出错时会回 False）
    #   raw_oeditor = 直接 oEditor.GetBodyNamesByPosition 的返回值 repr
    #   bodies      = 两者之一是 list/tuple 时转成的名字列表，否则 None；error = 异常 repr
    r["probes"] = {}
    for pr in json.loads(os.environ.get("QSIM8_READBACK_PROBES") or "[]"):
        for k in ("inside", "bulge"):
            key = f"{pr['id']}:{k}"
            rec = {"xyz_um": [float(pr[k][0]), float(pr[k][1]), float(pr.get("z", 0.0))]}
            x, y, z = rec["xyz_um"]
            try:
                ret = m.get_bodynames_from_position([x, y, z], units="um")
                rec["raw_pyaedt"] = repr(ret)
                if isinstance(ret, (list, tuple)):
                    rec["bodies"] = [str(b) for b in ret]
            except Exception as exc:  # noqa: BLE001
                rec["error_pyaedt"] = repr(exc)
            try:
                ret2 = m.oeditor.GetBodyNamesByPosition(
                    ["NAME:Parameters", "XPosition:=", f"{x}um", "YPosition:=", f"{y}um",
                     "ZPosition:=", f"{z}um"])
                rec["raw_oeditor"] = repr(ret2)
                if "bodies" not in rec and isinstance(ret2, (list, tuple)):
                    rec["bodies"] = [str(b) for b in ret2]
            except Exception as exc:  # noqa: BLE001
                rec["error_oeditor"] = repr(exc)
            rec.setdefault("bodies", None)
            r["probes"][key] = rec
    if not _save:                       # build_hfss 没存盘（有界面会话）：读回后自己存一次
        _record_save(hfss, "readback")
        try:
            hfss.save_project()
        except Exception:  # noqa: BLE001
            pass
    r["save_project"] = dict(_save)
    try:
        r["project_file"] = os.path.join(str(hfss.project_path), str(hfss.project_name) + ".aedt")
    except Exception:  # noqa: BLE001
        pass
    r["readback_s"] = round(time.time() - r.pop("t0"), 1)
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1, default=str)
    print(f"[readback] report written: {REPORT}", flush=True)


def _hooked(hfss, close_desktop=False):
    if hfss is not None:
        try:
            _readback(hfss)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    return _orig(hfss, close_desktop=close_desktop)


bh.release_session = _hooked
rc = bh.main(sys.argv[3:])
print(f"[readback] build_hfss.main() returned {rc}", flush=True)
raise SystemExit(rc or 0)
