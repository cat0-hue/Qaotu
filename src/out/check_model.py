# -*- coding: utf-8 -*-
"""check_model.py —— 清点当前 AEDT 工程：所有对象 / 材料 / 边界 / 网格 / 求解。

用法：在建完模型的同一台机器上执行 ``python check_model.py``（只读）。
"""

from __future__ import annotations

try:
    from ansys.aedt.core import Hfss
except ImportError:
    from pyaedt import Hfss


def _safe_attr(obj, name):
    try:
        return getattr(obj, name, None)
    except Exception:                                   # noqa: BLE001
        return None


def _mesh_setup_module(hfss):
    """不同 pyaedt 版本里 MeshSetup 模块的路径不一样，逐个尝试。"""
    for owner in (_safe_attr(hfss, "mesh"), hfss):
        mod = _safe_attr(owner, "omeshmodule") if owner is not None else None
        if mod is not None and (hasattr(mod, "GetMeshOpNames")
                                or hasattr(mod, "AssignLengthOp")):
            return mod
    for owner in (_safe_attr(hfss, "odesign"),
                  _safe_attr(_safe_attr(hfss, "mesh"), "_odesign")):
        if owner is None:
            continue
        try:
            mod = owner.GetModule("MeshSetup")
            if mod is not None:
                return mod
        except Exception:                               # noqa: BLE001
            pass
    return None


def main() -> int:
    hfss = Hfss()
    print("=" * 70)
    print(f"project={hfss.project_name}  design={hfss.design_name}  "
          f"solution_type={hfss.solution_type}")

    # ---------------- 对象清单 ----------------
    print("-" * 70)
    try:
        names = list(hfss.modeler.object_names)
    except Exception as exc:                            # noqa: BLE001
        print("取对象列表失败:", exc)
        names = []
    print(f"对象总数: {len(names)}")
    buckets = {}
    for n in sorted(names):
        try:
            o = hfss.modeler[n]
            mat = getattr(o, "material_name", "?")
            _im = getattr(o, "is_model", None)
            nm = "?" if _im is None else (not bool(_im))
            kind = "sheet" if getattr(o, "is3d", False) is False else "solid"
        except Exception:                               # noqa: BLE001
            mat, nm, kind = "?", "?", "?"
        key = n.split("_")[0]
        buckets.setdefault(key, []).append(n)
        if len(names) <= 60:
            print(f"  {n:<26s} {kind:<6s} mat={mat:<12s} non_model={nm}")
    print("-" * 70)
    print("按前缀统计:")
    for k, v in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        print(f"  {k:<14s} {len(v):4d} 个   例: {v[0]}")

    # ---------------- 材料 ----------------
    print("-" * 70)
    print("材料:")
    for name in ("Si_12.09", "silicon", "vacuum", "pec"):
        try:
            if hfss.materials.exists_material(name):
                m = hfss.materials[name]
                print(f"  {name:12s} 存在  εr={m.permittivity}")
        except Exception:                               # noqa: BLE001
            pass

    # ---------------- 边界 ----------------
    print("-" * 70)
    print("边界:")
    try:
        for bd in hfss.boundaries:
            print(f"  {getattr(bd, 'name', '?'):<24s} type={getattr(bd, 'type', '?')}")
    except Exception as exc:                            # noqa: BLE001
        print("  读取失败:", exc)

    # ---------------- 网格 ----------------
    print("-" * 70)
    try:
        import ansys.aedt.core as _core
    except ImportError:
        try:
            import pyaedt as _core
        except ImportError:
            _core = None
    if _core is not None:
        print("pyaedt:", getattr(_core, "__version__", "?"))

    _mod = _mesh_setup_module(hfss)
    _ops = None
    if _mod is not None and hasattr(_mod, "GetMeshOpNames"):
        try:
            _ops = list(_mod.GetMeshOpNames())
            print("网格操作:", _ops)
            for _n in _ops:
                if hasattr(_mod, "GetMeshOpProps"):
                    try:
                        _p = _mod.GetMeshOpProps(_n)
                        print(f"  {_n}: {_p}")
                        if isinstance(_p, dict) and _p.get("Objects"):
                            print(f"    objects: {_p['Objects']}")
                    except Exception:                   # noqa: BLE001
                        pass
        except Exception as exc:                        # noqa: BLE001
            print("网格操作读取失败:", exc)
    if _ops is None:
        # 新 pyaedt 的 Mesh 对象提供 meshoperations 列表
        _mesh = _safe_attr(hfss, "mesh")
        _list = _safe_attr(_mesh, "meshoperations")
        if _list is not None:
            print("网格操作 (mesh.meshoperations):")
            for _op in _list:
                print(f"  {getattr(_op, 'name', _op)}  "
                      f"type={getattr(_op, 'type', '?')}  "
                      f"props={getattr(_op, 'properties', '?')}")
                _objs = getattr(_op, "objects", None)
                if _objs is None:
                    _p = (getattr(_op, "props", None)
                          or getattr(_op, "properties", None) or {})
                    if isinstance(_p, dict):
                        _objs = _p.get("Objects")
                if _objs:
                    print(f"    objects: {_objs}")
        else:
            print("网格操作读取失败: 找不到 MeshSetup.GetMeshOpNames / mesh.meshoperations")
            if _mesh is not None:
                _names = sorted(a for a in dir(_mesh)
                                if "mesh" in a.lower() or "op" in a.lower())
                print("  hfss.mesh 相关属性:", _names)

    # 初始网格设置：优先读 MeshSetup 模块的原始设置（包含 level/method/curvilinear）
    _init = None
    try:
        if _mod is not None and hasattr(_mod, "GetInitialMeshSettings"):
            _init = _mod.GetInitialMeshSettings()
            print("初始网格 (MeshSetup):", _init)
    except Exception as exc:                            # noqa: BLE001
        print("初始网格 (MeshSetup) 读取失败:", exc)
    if _init is None:
        try:
            _mesh = _safe_attr(hfss, "mesh")
            _obj = _safe_attr(_mesh, "initial_mesh_settings")
            if callable(_obj):
                _obj = _obj()
            if _obj is not None:
                print("初始网格 (pyaedt):", _obj)
                print("  type:", type(_obj).__name__)
                _d = getattr(_obj, "__dict__", None)
                if _d:
                    print("  __dict__:", _d)
                for _attr in ("level", "resolution", "method", "curvilinear",
                              "dynamic_surface", "props", "properties"):
                    _v = _safe_attr(_obj, _attr)
                    if _v is not None and not callable(_v):
                        print(f"  {_attr}: {_v}")
        except Exception as exc:                        # noqa: BLE001
            print("初始网格读取失败:", exc)

    # ---------------- 求解 ----------------
    print("-" * 70)
    try:
        setups = hfss.oanalysis.GetSetups()
        print("setups:", setups)
        for s in setups:
            try:
                print("   ", s, "->", hfss.oanalysis.GetSetupProps(s))
            except Exception:                           # noqa: BLE001
                pass
    except Exception as exc:                            # noqa: BLE001
        print("setups 读取失败:", exc)

    # ---------------- 关键对象抽查 ----------------
    print("-" * 70)
    _key = ["Base_Silicon", "Flip_Silicon", "airbox",
            "ground_C_chip", "ground_Q_chip"]
    _key += sorted(n for n in names if n.startswith("etch_"))
    for obj_name in _key:
        try:
            o = hfss.modeler[obj_name]
            _im = getattr(o, "is_model", None)
            _nm = "?" if _im is None else (not bool(_im))
            print(f"  {obj_name:16s} 存在  mat={o.material_name}  "
                  f"non_model={_nm}  bbox={getattr(o, 'bounding_box', '?')}")
        except Exception:                               # noqa: BLE001
            print(f"  {obj_name:16s} 不存在")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
