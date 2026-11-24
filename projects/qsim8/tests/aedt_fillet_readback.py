# -*- coding: utf-8 -*-
"""联机读回驱动（测试用，不属于实现）。仅由 test_fillet_live.py 在
QSIM8_RUN_AEDT=1 时以子进程调用::

    python aedt_fillet_readback.py <build_hfss.py> <report.json> <build_hfss 参数...>

原样调用 ``build_hfss.main(argv)``；只在 ``release_session`` 释放桌面之前
读回：对象数（实体/面）、AB_ 空气桥对象、ground_C_chip 的顶点（id 与坐标按
``v.position`` 一一对应，不按下标 zip）、AEDT 消息窗口。不增删改任何几何。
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
