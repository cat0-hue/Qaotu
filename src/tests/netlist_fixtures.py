# -*- coding: utf-8 -*-
"""步骤 1 测试共用夹具：装配一次、导出一次干净网表。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import importlib.util

from Qaotu.src import spec
from Qaotu.src.designs.assemble import build_array


@lru_cache(None)
def assembled_design():
    return build_array(
        spec.UNITS, spec.PITCH,
        res_lengths=spec.RES_LENGTHS,
        coupling_lengths=spec.COUPLING_LENGTHS,
        bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
        pf_opts=dict(spec.PF_OPTS),
        res_length_shorten=spec.RES_LENGTH_SHORTEN,
        res_end_extension=spec.RES_END_EXTENSION,
    )


@lru_cache(None)
def sample_netlist(bridges: bool = True):
    from Qaotu.src.exporters.export_ir import export_netlist
    # 本 fixture 服务旧轮廓/卫生断言；默认图元面由 flip 套件覆盖。
    return export_netlist(assembled_design(), bridges=bridges,
                          flip_primitives=False)


def load_build_hfss():
    path = Path(__file__).resolve().parents[1] / "out" / "build_hfss.py"
    mod_spec = importlib.util.spec_from_file_location("Qaotu_build_hfss_step1", path)
    mod = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(mod)
    return mod


def call_names(func) -> set[str]:
    import ast
    import inspect
    src = inspect.getsource(func)
    tree = ast.parse(src)
    names = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Name):
                names.add(n.func.id)
            elif isinstance(n.func, ast.Attribute):
                names.add(n.func.attr)
    return names
