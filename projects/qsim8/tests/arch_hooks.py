# -*- coding: utf-8 -*-
"""步骤 1–3 分层改造的测试入口约定。

本模块不是测试本身。``tests/test_*.py`` 只通过这里访问「新路径」，
现行 ``export_ir.main()`` 写出的绝对坐标 JSON 可以暂时保留作对照，
但不会被当成新网表。

Action 实现时请提供以下 hook（名字按此约定；测试按语义验收，
允许少量别名，但不要改测试文件名和用例名）：

1. ``projects.qsim8.export_ir.export_netlist(design=None, **kwargs) -> dict``
   导出一份单文件、带拼接声明的干净全芯片网表。``design is None``
   时按 ``spec`` 组装默认阵列。不得在导出端对总线+支节做
   ``unary_union`` 预合并、不得用 Shapely 预倒 A/B 角并写成绝对坐标
   ``fillet_targets`` 作为倒角契约、不得只烤世界坐标 ``(xc, yc)``
   作为空气桥唯一来源、不得用 ``simplify`` / ``buffer`` 当作间隙卫生。
   PF 金属 T 结 A/B 的 1.5 µm 倒角落点仍待定：新路径禁止把导出端
   Shapely 预倒角当作已完成，但本测试不指定落点方案。

2. ``projects.qsim8.out.build_hfss.plan_netlist(data) -> dict``
   不连 AEDT 的构造式渲染计划。推荐键：

   - ``geometry_mode``: ``"constructive"``
   - ``order``: 含 ``subtract`` → ``unite`` → ``fillet``，端口与空气桥在其后
   - ``merge_groups``: 支节、总线、地平面的合并声明（与网表 splice 一致）
   - ``fillet``: ``{"mode": "feature_classes", "radius_um": 1.5,
     "classes": [...], "exclude": ["already_radiused"]}``
   - ``bridges``: ``{"mode": "seed_duplicate_along_line", ...}``
   - ``hygiene``: ``{"mode": "preboolean_collapse", "threshold_um": <spec>,
     "when": "before_boolean"}``

3. 卫生阈值写在 ``projects.qsim8.spec``：优先 ``HYGIENE_COLLAPSE_UM``
   （微米，浮点，建议默认 0.10）；或可解析的 ``HYGIENE_COLLAPSE``
   字符串（如 ``"0.10um"``）。

4. ``collapse_pseudo_edges(geom, threshold_um=None)``，按此顺序查找：
   ``projects.qsim8.lib.hygiene``、``projects.qsim8.export_ir``、
   ``out/build_hfss.py``。输入为 Shapely 几何（坐标按微米），
   返回坍缩后的几何。阈值缺省取 spec。须去掉 ~0.036 µm 伪边，
   保留 ~3.5 µm 的 23° 短边。失败应中止，不得静默改轮廓。

网表推荐字段（单文件，拼接声明写在同一份里）：

- ``meta``：``units``、单位标注等
- ``segments``：构造段，而不是只有烤熟折线
- ``connections``
- ``splice``：``merge_groups`` / ``fillet_features`` / ``keepouts`` / ``seed_cs``
  （只声明，不执行布尔/倒角，不输出已合并实体或绝对 ``fillet_targets`` 作为契约）
- ``bridges``：自由区间 + seed + 个数 + keep-out，而不是只有世界 ``(xc, yc)``
- ``ports``：按针脚/公式声明，而不是只有烤熟四边形
- ``chips``
- ``variables`` 可缺省（步骤 1、2 不依赖腔臂变量）

源码扫描（``new_export_sources``）必须跟进 ``export_netlist`` 实际调用到的
模块，尤其是 ``lib/netlist.py``，不能只扫 ``export_ir`` 薄包装。
旧路径 ``export_ir.main()`` 不在扫描范围内。

步骤 2/3 用例在对应 hook 缺失时须 skip，而不是 FAIL，以免倒逼步骤 1
去实现 ``build_sample`` / ``build_swapped`` / 臂长变量，或为让 571 先绿
而改布桥。仅步骤 1 的 25 个用例是本步必跑集合，见 ``STEP1_TEST_CASES``。

用法（仓库根目录）::

    PYTHONPATH=. python projects/qsim8/tests/test_netlist_contract.py
"""
from __future__ import annotations

import ast
import importlib.util
import inspect
import io
import json
import math
import os
import re
import sys
import textwrap
import tokenize
from pathlib import Path


REPO = Path(__file__).resolve().parents[3]
QSIM8 = Path(__file__).resolve().parents[1]
OUT_DIR = QSIM8 / "out"
BUILD_HFSS = OUT_DIR / "build_hfss.py"

# 倒角特征类（66 = 5N+4n）的语义名，实现可用等价命名。
FILLET_FEATURE_HINTS = (
    "res_short_ground",
    "cavity_short",
    "cbit_cd",
    "cbit_gap",
    "tip23",
    "line_arc",
    "stub_tip",
    "stub_base",
    "stub_cd",
)

AEDT_COMMAND_RE = re.compile(
    r"(pyaedt|Ansys\.ElectronicsDesktop|oEditor|oDesktop|"
    r"hfss\.modeler|oDesign\.|ScriptArgument|"
    r"InvokeAedt|DesktopClass)",
    re.IGNORECASE,
)

# splice 允许的声明键；出现执行式键视为把放置/布尔塞进了拼接层。
SPLICE_ALLOWED = {
    "merge_groups", "merge_order", "fillet_features", "fillet_classes",
    "keepouts", "keep_outs", "seed_cs", "already_radiused", "hygiene",
    "fillet", "bridges", "notes",
}
SPLICE_FORBIDDEN_EXEC = {
    "place_by_pin", "placements", "mirror", "assemble", "boolean",
    "unite", "subtract", "fillet_targets", "execute", "commands",
    "aedt", "pos_x", "pos_y",
}


class HookMissing(AssertionError):
    """新路径 hook 尚未提供。"""


class HookSkip(Exception):
    """步骤 2/3 的 hook 尚未提供，用例应跳过而不是失败。"""


# 仅步骤 1 必跑：计划 §4 的 25 个用例。步骤 2/3 文件另计，缺 hook 时 skip。
STEP1_TEST_MODULES = (
    "test_netlist_contract.py",
    "test_source_butt_join.py",
    "test_export_no_modeling.py",
    "test_render_plan.py",
    "test_patches_replaced.py",
)
STEP1_TEST_CASES = (
    "test_netlist_is_single_file_with_splice_decl",
    "test_netlist_has_required_fields",
    "test_netlist_rejects_absolute_fillet_targets_as_contract",
    "test_netlist_rejects_pre_united_solids_as_only_geometry",
    "test_netlist_has_no_aedt_commands",
    "test_arm_variables_not_required",
    "test_pf_stub_bus_butt_join_no_overlap",
    "test_placement_stays_in_source",
    "test_export_does_not_unary_union_bus_pf",
    "test_export_does_not_shapely_fillet_ab",
    "test_bridges_are_seeds_and_counts_not_only_world_xy",
    "test_ports_are_formulas_not_baked_quads_only",
    "test_renderer_loads_netlist_without_fillet_targets",
    "test_render_plan_follows_splice_merge_order",
    "test_constructive_plan_uses_segments_not_only_baked_polylines",
    "test_already_radiused_edges_excluded_from_post_fillet",
    "test_new_path_has_no_premerged_bus_pf",
    "test_render_plan_unites_stub_bus_ground",
    "test_new_path_has_no_shapely_prefillet_or_fillet_targets_contract",
    "test_render_fillet_plan_uses_feature_classes",
    "test_new_path_bridges_are_not_baked_world_xy",
    "test_render_plan_uses_seed_and_duplicate_along_line",
    "test_hygiene_is_preboolean_collapse_not_simplify_buffer",
    "test_hygiene_threshold_lives_in_spec",
    "test_hygiene_keeps_23deg_short_edge",
)


def skip_if_missing(fn, *args, **kwargs):
    """调用 hook；若尚未提供则 skip（pytest.skip 或 HookSkip），不要让用例 FAIL。"""
    try:
        return fn(*args, **kwargs)
    except HookMissing as exc:
        try:
            import pytest
            pytest.skip(str(exc))
        except ImportError:
            print(f"[skip] {exc}")
            raise HookSkip(str(exc)) from exc


# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------

def load_build_hfss():
    """按现有测试方式加载 ``out/build_hfss.py``，不连 AEDT。"""
    spec_mod = importlib.util.spec_from_file_location(
        "qsim8_build_hfss_arch", BUILD_HFSS)
    mod = importlib.util.module_from_spec(spec_mod)
    # 避免与已加载副本互相覆盖
    sys.modules.setdefault("qsim8_build_hfss_arch", mod)
    spec_mod.loader.exec_module(mod)
    return mod


def require_export_netlist():
    from projects.qsim8 import export_ir
    fn = getattr(export_ir, "export_netlist", None)
    if not callable(fn):
        raise HookMissing(
            "缺少 hook: projects.qsim8.export_ir.export_netlist"
            "(design=None, **kwargs) -> dict。"
            "这是步骤 1 新路径的导出入口；不要把现行烤熟 JSON "
            "（export_ir.main / out/uN_nb.json）当作新网表。"
        )
    return fn


def assembled_design():
    """步骤 1 夹具：把 spec 传入 ``build_array``，避免默认参数与现行阵列不一致。"""
    from projects.qsim8.tests.netlist_fixtures import assembled_design as _ad
    return _ad()


def export_netlist(design=None, **kwargs):
    if design is None:
        design = assembled_design()
    return require_export_netlist()(design, **kwargs)


def require_plan_netlist():
    bh = load_build_hfss()
    fn = getattr(bh, "plan_netlist", None)
    if not callable(fn):
        raise HookMissing(
            "缺少 hook: out/build_hfss.plan_netlist(data) -> dict。"
            "须返回结构化构造计划（不连 AEDT）；"
            "现行只打印的 plan() 不满足本契约。"
        )
    return fn


def plan_netlist(data):
    plan = require_plan_netlist()(data)
    assert isinstance(plan, dict), (
        f"plan_netlist 须返回 dict，实际是 {type(plan).__name__}")
    return plan


def hygiene_threshold_um():
    from projects.qsim8 import spec
    if hasattr(spec, "HYGIENE_COLLAPSE_UM"):
        val = float(spec.HYGIENE_COLLAPSE_UM)
    elif hasattr(spec, "HYGIENE_COLLAPSE"):
        raw = spec.HYGIENE_COLLAPSE
        if isinstance(raw, (int, float)):
            val = float(raw)
        else:
            m = re.search(r"([0-9.]+)\s*(um|µm)?", str(raw), re.I)
            assert m, f"无法解析 spec.HYGIENE_COLLAPSE={raw!r}"
            val = float(m.group(1))
    else:
        raise HookMissing(
            "卫生阈值必须写在 projects.qsim8.spec："
            "请提供 HYGIENE_COLLAPSE_UM（微米，建议 0.10）"
            "或可解析的 HYGIENE_COLLAPSE（如 '0.10um'）。"
        )
    assert 0 < val < 1.5, (
        f"卫生阈值 {val} µm 应远小于 1.5 µm 倒角半径，"
        f"且远小于 ~3.5 µm 的 23° 短边；建议 0.10 µm 量级。"
    )
    return val


def collapse_pseudo_edges(geom, threshold_um=None):
    if threshold_um is None:
        threshold_um = hygiene_threshold_um()
    candidates = []
    try:
        from projects.qsim8.lib import hygiene as _hy
        candidates.append(getattr(_hy, "collapse_pseudo_edges", None))
    except ImportError:
        pass
    try:
        from projects.qsim8 import export_ir as _ex
        candidates.append(getattr(_ex, "collapse_pseudo_edges", None))
    except ImportError:
        pass
    bh = load_build_hfss()
    candidates.append(getattr(bh, "collapse_pseudo_edges", None))
    fn = next((f for f in candidates if callable(f)), None)
    if fn is None:
        raise HookMissing(
            "缺少 collapse_pseudo_edges(geom, threshold_um=None)。"
            "请放在 projects.qsim8.lib.hygiene、export_ir 或 "
            "out/build_hfss.py。"
        )
    return fn(geom, threshold_um=threshold_um)


# ---------------------------------------------------------------------------
# 网表字段
# ---------------------------------------------------------------------------

def _first_key(data, keys, default=None):
    if not isinstance(data, dict):
        return default
    for k in keys:
        if k in data and data[k] is not None:
            return data[k]
    return default


def splice_decl(netlist: dict):
    splice = _first_key(netlist, ("splice", "splice_decl", "assembly"))
    assert isinstance(splice, dict) and splice, (
        "网表必须在同一文件内带 splice / splice_decl 拼接声明"
        f"（现有顶层键: {sorted(netlist)}）"
    )
    return splice


def segments_of(netlist: dict):
    segs = _first_key(netlist, ("segments", "paths", "instances"))
    return segs if segs is not None else []


def objects_of(netlist: dict):
    return netlist.get("objects") or []


def pf_metal_names(netlist: dict) -> list[str]:
    """新路径里 PF 金属应仍能看到总线和各支节，而不是只剩预合并的 bus_pf。"""
    names = []
    for item in list(segments_of(netlist)) + list(objects_of(netlist)):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("id") or "")
        if not name:
            continue
        chip = str(item.get("chip") or item.get("layer") or "")
        if item.get("subtract"):
            continue
        if chip and "Q_chip" in chip:
            continue
        low = name.lower()
        if low in {"bus", "bus_pf"} or low.startswith("stub"):
            names.append(name)
    # 也允许写在 splice.merge_groups 成员里
    splice = _first_key(netlist, ("splice", "splice_decl", "assembly")) or {}
    groups = _first_key(splice, ("merge_groups", "merge_order", "groups")) or []
    for g in groups if isinstance(groups, list) else [groups]:
        members = []
        if isinstance(g, dict):
            members = g.get("members") or g.get("items") or g.get("parts") or []
        elif isinstance(g, (list, tuple)):
            members = g
        elif isinstance(g, str):
            members = re.split(r"[\s,>+-]+", g)
        for m in members:
            s = str(m)
            low = s.lower()
            if low in {"bus", "bus_pf"} or low.startswith("stub"):
                names.append(s)
    return names


def has_separate_stub_and_bus(netlist: dict) -> bool:
    names = [n.lower() for n in pf_metal_names(netlist)]
    has_bus = any(n in {"bus", "bus_pf"} or "bus" in n for n in names)
    stubs = [n for n in names if n.startswith("stub") or "stub" in n]
    return has_bus and len(set(stubs)) >= 2


def _feature_class_items(features) -> list[dict]:
    """取出真正的特征类条目。空 mode / 子串 class / 仅旗标一律不算。"""
    items = []
    if isinstance(features, dict):
        items = features.get("classes") or features.get("features") or features.get("items") or []
        # pending 不是已完成的倒角合同
    elif isinstance(features, list):
        items = features
    out = []
    for item in items or []:
        if isinstance(item, str) and item.strip() and item.strip().lower() not in {"class", "feature_class", "feature_classes"}:
            out.append({"class": item.strip()})
            continue
        if not isinstance(item, dict):
            continue
        name = str(item.get("class") or item.get("feature") or item.get("kind") or item.get("name") or "").strip()
        pointish = any(k in item for k in ("x", "xc", "coords", "target", "xy"))
        if pointish and not name:
            continue
        if not name:
            continue
        if name.lower() in {"class", "feature", "mode"}:
            continue
        out.append(item)
    return out


def fillet_contract_is_feature_classes(netlist: dict) -> bool:
    splice = splice_decl(netlist)
    features = _first_key(splice, (
        "fillet_features", "fillet_classes", "fillet"))
    items = _feature_class_items(features)
    return len(items) > 0


def has_absolute_fillet_targets_contract(netlist: dict) -> bool:
    """绝对坐标 fillet_targets 是否仍出现在网表里。

    即使已经声明特征类，残留的 fillet_targets 仍视为合同污染，
    不得因「已被判为特征类」而提前返回 False。
    """
    if "fillet_targets" in netlist and netlist["fillet_targets"]:
        return True
    chips = netlist.get("chips") or {}
    if isinstance(chips, dict):
        for info in chips.values():
            if isinstance(info, dict) and info.get("fillet_targets"):
                return True
    splice = _first_key(netlist, ("splice", "splice_decl", "assembly")) or {}
    if isinstance(splice, dict) and splice.get("fillet_targets"):
        return True
    return False


def bridges_are_seed_counts(netlist: dict) -> bool:
    """空气桥以区间 / seed / 个数 / 节距描述，而不是只有世界坐标点列。"""
    bridges = netlist.get("bridges")
    splice = _first_key(netlist, ("splice", "splice_decl", "assembly")) or {}
    if not bridges:
        bridges = (splice or {}).get("bridges")
    if not bridges:
        return False
    items = bridges
    if isinstance(bridges, dict):
        # 不得只靠 mode 字符串通过；必须看到 seed / 区间 / 个数。
        items = (bridges.get("seeds") or bridges.get("groups") or bridges.get("runs")
                 or bridges.get("items") or bridges.get("segments") or [])
        if not items and any(k in bridges for k in ("seed", "n", "count", "pitch_um", "pitch")):
            items = [bridges]
    if not isinstance(items, list) or not items:
        return False
    seedish = 0
    baked_only = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        has_seed = any(k in it for k in (
            "seed", "seed_cs", "start", "interval", "span",
            "n", "count", "n_clones", "pitch", "pitch_um",
        ))
        coords = it.get("xy") or it.get("points") or it.get("coords")
        has_only_xy = (
            ("xc" in it and "yc" in it and not has_seed)
            or (isinstance(coords, list) and coords and not has_seed)
        )
        if has_seed:
            seedish += 1
        elif has_only_xy:
            baked_only += 1
    return seedish > 0 and baked_only == 0


def ports_are_formulas(netlist: dict) -> bool:
    ports = netlist.get("ports") or []
    if not ports:
        return False
    formulaish = 0
    baked_only = 0
    for p in ports:
        if not isinstance(p, dict):
            continue
        has_formula = any(k in p for k in (
            "formula", "attach", "pin", "width", "gap", "orientation",
            "ref", "cs", "expression",
        ))
        has_quad = isinstance(p.get("quad"), list) and len(p.get("quad") or []) == 4
        if has_formula:
            formulaish += 1
        elif has_quad:
            baked_only += 1
    return formulaish == len(ports) and baked_only == 0


def netlist_mentions_aedt(netlist: dict) -> bool:
    blob = json.dumps(netlist, ensure_ascii=False)
    return bool(AEDT_COMMAND_RE.search(blob))


def required_field_problems(netlist: dict) -> list[str]:
    bad = []
    if not isinstance(netlist, dict):
        return ["网表不是 dict"]
    if "meta" not in netlist:
        bad.append("缺 meta")
    else:
        meta = netlist["meta"] or {}
        if not (meta.get("units") or meta.get("n_units") or meta.get("N")):
            # units 也可以在顶层
            if "units" not in netlist:
                bad.append("meta 或缺顶层 units（比特数）")
    if _first_key(netlist, ("segments", "paths", "instances")) in (None, [], {}):
        bad.append("缺 segments / paths / instances（构造段，不能只靠烤熟 objects）")
    try:
        splice_decl(netlist)
    except AssertionError as exc:
        bad.append(str(exc))
    else:
        splice = splice_decl(netlist)
        if _first_key(splice, ("merge_groups", "merge_order", "groups")) in (None, [], {}):
            bad.append("splice 缺 merge_groups / merge_order")
        if not fillet_contract_is_feature_classes(netlist):
            bad.append("splice 缺 fillet_features / fillet_classes（特征类声明）")
        if _first_key(splice, ("keepouts", "keep_outs")) in (None,):
            # 允许空列表，但不允许键缺失且 bridges 也没有 keep-out
            bad.append("splice 缺 keepouts（可为空列表）")
        if _first_key(splice, ("seed_cs", "seeds")) in (None, [], {}) and not bridges_are_seed_counts(netlist):
            bad.append("splice 缺 seed_cs，且 bridges 也不是 seed+个数描述")
    if "chips" not in netlist:
        bad.append("缺 chips")
    if not netlist.get("ports"):
        bad.append("缺 ports")
    if netlist.get("bridges") is None and not (
        isinstance(_first_key(netlist, ("splice", "splice_decl", "assembly")), dict)
        and "bridges" in (_first_key(netlist, ("splice", "splice_decl", "assembly")) or {})
    ):
        bad.append("缺 bridges（应用 seed+个数描述；允许写在 splice 里）")
    return bad


def assert_clean_netlist_contract(netlist: dict):
    assert isinstance(netlist, dict), "export_netlist 须返回 dict"
    problems = required_field_problems(netlist)
    assert not problems, "网表缺必填字段：\n  - " + "\n  - ".join(problems)
    assert not has_absolute_fillet_targets_contract(netlist), (
        "倒角契约不能是绝对坐标 fillet_targets；须在 splice 里声明特征类。"
        "调试快照可以保留，但不能作为唯一倒角依据。"
    )
    assert has_separate_stub_and_bus(netlist), (
        "新路径不得把总线+支节预合并成唯一金属实体；"
        "网表须保留可拼接的总线与支节，由渲染端按 splice 声明 unite。"
    )
    assert not netlist_mentions_aedt(netlist), (
        "网表不得包含 AEDT / pyaedt / oEditor 等建模命令。"
    )


# ---------------------------------------------------------------------------
# 源码检查（只看新路径入口及其同模块被调函数，不要求删除旧路径）
# ---------------------------------------------------------------------------

def _call_names(src: str) -> set[str]:
    names = set()
    try:
        tree = ast.parse(textwrap.dedent(src))
    except SyntaxError:
        return names
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            names.add(func.id)
        elif isinstance(func, ast.Attribute):
            names.add(func.attr)
    return names


def _is_project_export_module(mod) -> bool:
    """只跟进导出实现：export_ir 与 lib/ 下模块，不跟进 assemble / 旧 main。"""
    path = getattr(mod, "__file__", None)
    if not path:
        return False
    try:
        rel = Path(path).resolve().relative_to(QSIM8.resolve())
    except ValueError:
        return False
    if "tests" in rel.parts:
        return False
    if rel.name == "export_ir.py":
        return True
    if rel.parts[0] == "lib":
        return True
    return False


def _strip_comments_and_strings(src: str) -> str:
    """去掉注释与字符串字面量，避免文档里提到旧补丁名造成误判。"""
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type in (tokenize.COMMENT, tokenize.STRING):
                out.append(" ")
            else:
                out.append(tok.string)
    except tokenize.TokenError:
        lines = []
        for ln in src.splitlines():
            s = ln.lstrip()
            if s.startswith("#"):
                continue
            if "#" in ln:
                ln = ln[:ln.index("#")]
            lines.append(ln)
        return "\n".join(lines)
    return " ".join(out)


def new_export_sources() -> str:
    """``export_netlist`` 以及它实际调用到的导出模块源码。

    必须跟进 ``lib/netlist.py`` 等真实实现，不能只扫 ``export_ir`` 薄包装。
    不把 ``export_ir.main`` 及其旧路径辅助函数算进新路径。
    """
    from projects.qsim8 import export_ir
    fn = require_export_netlist()
    seen_funcs = set()
    seen_files = set()
    chunks = []
    followed_files = []

    def add_module_file(mod):
        path = Path(inspect.getfile(mod)).resolve()
        if path in seen_files:
            return
        try:
            rel = path.relative_to(QSIM8.resolve())
        except ValueError:
            return
        # 整文件纳入：lib 下的导出实现（netlist / hygiene 等）
        if rel.parts[0] == "lib":
            seen_files.add(path)
            chunks.append(path.read_text(encoding="utf-8"))
            followed_files.append(str(rel).replace("\\", "/"))

    def resolve_from(func, name):
        if not name:
            return None
        mod = inspect.getmodule(func)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
        g = getattr(func, "__globals__", None) or {}
        return g.get(name)

    def add_func(f):
        if not callable(f) or f in seen_funcs:
            return
        # 明确排除旧路径入口
        if getattr(f, "__name__", "") == "main" and inspect.getmodule(f) is export_ir:
            return
        seen_funcs.add(f)
        try:
            src = inspect.getsource(f)
        except (OSError, TypeError):
            return
        chunks.append(src)
        mod = inspect.getmodule(f)
        if mod is None or not _is_project_export_module(mod):
            return
        add_module_file(mod)
        try:
            tree = ast.parse(textwrap.dedent(src))
        except SyntaxError:
            return
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name):
                    helper = resolve_from(f, func.id)
                    if callable(helper):
                        add_func(helper)
                elif isinstance(func, ast.Attribute):
                    helper = None
                    if isinstance(func.value, ast.Name):
                        obj = resolve_from(f, func.value.id)
                        if obj is not None:
                            helper = getattr(obj, func.attr, None)
                    if not callable(helper) and mod is not None:
                        helper = getattr(mod, func.attr, None)
                    if callable(helper):
                        add_func(helper)
            elif isinstance(node, ast.ImportFrom):
                # from .lib.netlist import export_netlist as _export
                if not node.module:
                    continue
                parts = node.module.split(".")
                target = None
                if "netlist" in parts or node.module.endswith("lib.netlist"):
                    try:
                        from projects.qsim8.lib import netlist as _nl
                        target = _nl
                    except ImportError:
                        target = None
                if target is None and node.module in {"lib.netlist", "projects.qsim8.lib.netlist", ".lib.netlist"}:
                    try:
                        from projects.qsim8.lib import netlist as _nl
                        target = _nl
                    except ImportError:
                        target = None
                if target is not None:
                    add_module_file(target)
                    for alias in node.names:
                        helper = getattr(target, alias.name, None)
                        if callable(helper):
                            add_func(helper)

    add_func(fn)
    assert chunks, "无法读取 export_netlist 源码"
    wrapper = inspect.getsource(fn)
    follows_lib = any(p.replace("\\", "/").endswith("lib/netlist.py") or p.endswith("lib/netlist.py")
                      for p in followed_files)
    if re.search(r"lib\.netlist|from \.lib(?:\.netlist)? import|lib import netlist", wrapper):
        assert follows_lib, (
            "new_export_sources() 必须跟进真实导出模块 lib/netlist.py，"
            "不能只扫 export_ir 薄包装。"
            f" 已跟随文件: {followed_files}"
        )
    return "\n\n".join(chunks)


def _call_attrs_in_source(src: str) -> set[str]:
    names = set()
    try:
        tree = ast.parse(textwrap.dedent(src))
    except SyntaxError:
        return names
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            names.add(func.id)
        elif isinstance(func, ast.Attribute):
            names.add(func.attr)
    return names


def assert_new_export_avoids_modeling_patches():
    src = new_export_sources()
    calls = _call_attrs_in_source(src)
    # 再按块解析，避免整份拼接语法失败时漏检
    # new_export_sources 可能含完整模块；用 AST 调用来判定，文档字符串不算。
    if "unary_union" in calls:
        raise AssertionError(
            "export_netlist 新路径仍调用 unary_union。"
            "总线+支节预合并须改为源层对头拼接，由渲染端按声明 unite。"
            "扫描已跟进 lib/netlist 等实际导出模块。"
        )
    if "fillet_vertices_at" in calls:
        raise AssertionError(
            "export_netlist 新路径仍调用 fillet_vertices_at（Shapely 预倒 A/B）。"
            "A/B 落点仍待定，但不得把导出端 Shapely 预倒角当作已完成。"
        )
    if "simplify" in calls or "buffer" in calls:
        # buffer/simplify 若出现在调用里，视为旧卫生补丁
        code = _strip_comments_and_strings(src)
        if re.search(r"\.simplify\s*\(", code) or re.search(r"\.buffer\s*\(\s*0\s*\)", code) or re.search(r"\bbuffer\s*\(\s*0\s*\)", code):
            raise AssertionError(
                "export_netlist 新路径仍用 simplify / buffer(0) 做间隙卫生。"
                "卫生须改为布尔前的伪边坍缩，阈值写在 spec.py。"
            )


def assert_hygiene_threshold_not_scattered_in_new_export():
    """新导出路径须引用 spec 常量，不得再散落字面量 0.10。旧路径 main() 不在范围内。"""
    src = new_export_sources()
    code = _strip_comments_and_strings(src)
    code = re.sub(r"spec\.HYGIENE_COLLAPSE(_UM)?", "", code)
    # 0.10 或 0.1，避免误伤 0.15 / 10.10
    if re.search(r"(?<![\d.])0\.10?(?![\d])", code):
        raise AssertionError(
            "新导出路径仍散落卫生阈值字面量 0.10。"
            "须引用 spec.HYGIENE_COLLAPSE_UM，不要在 export / lib/netlist 里再写死。"
        )


def assert_export_ab_not_shapely_prefilleted(netlist: dict, design=None):
    """输出侧：不得把 Shapely 预倒 A/B 当作已完成。本断言不选定落点方案。"""
    assert not has_absolute_fillet_targets_contract(netlist), (
        "网表仍带绝对 fillet_targets，不能把导出端预倒角当作已完成"
    )
    assert has_separate_stub_and_bus(netlist), (
        "A/B 输出检查：须保留可拼接的总线与支节，而不是预倒角后的合并实体"
    )
    splice = splice_decl(netlist)
    fillet = _first_key(splice, ("fillet", "fillet_features", "fillet_classes")) or {}
    entries = []
    if isinstance(fillet, dict):
        for key in ("pending", "classes", "features", "items"):
            entries.extend(fillet.get(key) or [])
    elif isinstance(fillet, list):
        entries.extend(fillet)
    for item in entries:
        if not isinstance(item, dict):
            continue
        name = str(item.get("class") or item.get("feature") or item.get("kind")
                   or item.get("name") or "").lower()
        if "ab" not in name and "tjunction" not in name and "t_junction" not in name:
            continue
        status = str(item.get("status") or item.get("state") or "").lower()
        method = str(item.get("method") or item.get("by") or "").lower()
        assert status in {"", "pending", "undecided", "open", "todo"}, (
            f"A/B 倒角落点仍待定，不得在导出网表里标成已完成: {item}"
        )
        assert "shapely" not in method and "fillet_vertices" not in method, (
            f"不得用 Shapely 预倒 A/B 当作已完成: {item}"
        )
    forbidden_keys = {
        "fillet_targets", "prefillet_ab", "shapely_fillet_ab",
        "filleted_ab", "ab_fillet_vertices",
    }

    def walk(obj, path=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                lk = str(k).lower()
                if lk in forbidden_keys and v:
                    raise AssertionError(
                        f"网表输出仍含导出端 A/B 预倒角产物 {path}.{k}。"
                        "落点方案不在此选定，但不得把 Shapely 预倒角当作已完成。"
                    )
                walk(v, f"{path}.{k}")
        elif isinstance(obj, list):
            for i, v in enumerate(obj[:80]):
                walk(v, f"{path}[{i}]")

    walk(netlist)
    if design is not None:
        for inst in netlist.get("instances") or []:
            if not isinstance(inst, dict):
                continue
            kind = str(inst.get("kind") or inst.get("name") or "").lower()
            if kind not in {"purcell_filter", "pf"} and inst.get("name") != "pf":
                continue
            contours = inst.get("local_contours") or inst.get("polygons") or []
            segs = inst.get("segments") or []
            if contours and not segs:
                raise AssertionError(
                    "PF 在网表里只有烤熟多边形、没有构造段；"
                    "无法排除这些多边形已经 Shapely 预倒过 A/B。"
                    "请导出总线/支节构造段；A/B 落点待定，不要在导出端预倒。"
                )


# ---------------------------------------------------------------------------
# 渲染计划语义
# ---------------------------------------------------------------------------

def _flatten_order(plan: dict) -> list[str]:
    raw = _first_key(plan, ("order", "steps", "sequence", "pipeline"))
    if raw is None:
        return []
    out = []
    for item in raw:
        if isinstance(item, str):
            out.append(item.lower())
        elif isinstance(item, dict):
            name = str(item.get("op") or item.get("step") or item.get("name") or "")
            out.append(name.lower())
        else:
            out.append(str(item).lower())
    return out


def _index_kind(order: list[str], *kinds) -> int | None:
    for i, token in enumerate(order):
        for kind in kinds:
            if kind in token:
                return i
    return None


def assert_render_order(plan: dict):
    order = _flatten_order(plan)
    assert order, (
        "plan_netlist 须给出 order/steps（subtract → unite → fillet，"
        "然后才是端口和空气桥）"
    )
    i_sub = _index_kind(order, "subtract")
    i_uni = _index_kind(order, "unite", "union", "boolean")
    i_fil = _index_kind(order, "fillet")
    i_port = _index_kind(order, "port")
    i_br = _index_kind(order, "bridge")
    assert i_sub is not None, f"计划缺 subtract：{order}"
    assert i_uni is not None, f"计划缺 unite：{order}"
    assert i_fil is not None, f"计划缺 fillet：{order}"
    assert i_sub < i_uni < i_fil, (
        f"合并顺序应为 subtract → unite → fillet，实际 {order}"
    )
    if i_port is not None:
        assert i_fil < i_port, f"端口须在倒角之后，实际 {order}"
    if i_br is not None:
        assert i_fil < i_br, f"空气桥须在倒角之后，实际 {order}"


def assert_plan_unites_stub_bus_ground(plan: dict, netlist: dict | None = None):
    blob = json.dumps(plan, ensure_ascii=False).lower()
    groups = _first_key(plan, ("merge_groups", "merge_order", "unites", "groups"))
    if groups is None and netlist is not None:
        splice = _first_key(netlist, ("splice", "splice_decl", "assembly")) or {}
        groups = _first_key(splice, ("merge_groups", "merge_order", "groups"))
    text = json.dumps(groups, ensure_ascii=False).lower() if groups is not None else blob
    has_stub = "stub" in text
    has_bus = "bus" in text
    has_gnd = any(s in text for s in ("ground", "gnd", "ground_c_chip", "c_chip"))
    assert has_stub and has_bus and has_gnd, (
        "渲染计划 / splice.merge_groups 须声明支节、总线与地平面的 unite，"
        f"而不是导出端已经并好。当前: {groups!r}"
    )


def assert_plan_feature_fillets(plan: dict):
    fillet = _first_key(plan, ("fillet", "fillets", "fillet_plan"))
    assert fillet, "plan_netlist 须包含 fillet 计划"
    # 不得靠 mode 被 setdefault 成约定词、或 JSON 里出现子串 "class" 就过。
    items = _feature_class_items(fillet)
    # 也允许写在 steps 的 fillet 步
    if not items:
        for step in plan.get("steps") or plan.get("order") or []:
            if isinstance(step, dict) and "fillet" in str(step.get("op") or step.get("name") or "").lower():
                items = _feature_class_items(step) or _feature_class_items({"classes": step.get("classes")})
                if items:
                    fillet = step
                    break
    assert items, (
        "渲染倒角须给出特征类列表（每类有名称），"
        "不能只填 mode=feature_classes / 或文本里出现 class。"
        f"当前: {fillet!r}"
    )
    radius = None
    if isinstance(fillet, dict):
        radius = fillet.get("radius_um") or fillet.get("radius")
    if radius is not None:
        assert abs(float(radius) - 1.5) <= 0.05, (
            f"后倒角半径应为 1.5 µm，实际 {radius}"
        )


def assert_already_radiused_excluded(plan: dict):
    fillet = _first_key(plan, ("fillet", "fillets", "fillet_plan")) or {}
    blob = json.dumps(fillet, ensure_ascii=False).lower()
    plan_blob = json.dumps(plan, ensure_ascii=False).lower()
    excluded = False
    if isinstance(fillet, dict):
        ex = fillet.get("exclude") or fillet.get("excluded") or fillet.get("skip") or []
        if isinstance(ex, str):
            ex = [ex]
        excluded = any("already_radiused" in str(x).lower() or "radiused" in str(x).lower()
                       for x in ex)
        if fillet.get("exclude_already_radiused") is True:
            excluded = True
    if "already_radiused" in blob or "already_radiused" in plan_blob:
        excluded = True
    assert excluded, (
        "1.5 µm 后倒角必须排除 already_radiused 边"
        "（源层 25 µm 路径半径、PF 支节 R、Cbit 颈金属 neck_fillet 等）。"
    )


def assert_plan_seed_duplicate(plan: dict):
    br = _first_key(plan, ("bridges", "bridge_plan", "airbridges")) or {}
    # 不得只靠 mode=seed_duplicate_along_line 通过；须有种子内容。
    seeds = []
    if isinstance(br, dict):
        seeds = br.get("seeds") or br.get("groups") or br.get("runs") or br.get("items") or []
        method = str(br.get("method") or br.get("mode") or "").lower()
        dup = br.get("DuplicateAlongLine") is True or "duplicate_along_line" in method or "duplicatealongline" in method
    else:
        method, dup = "", False
    # seeds 允许是列表，或已经汇总的个数
    has_seeds = False
    if isinstance(seeds, int):
        has_seeds = seeds > 0
    elif isinstance(seeds, list) and seeds:
        has_seeds = True
    if not has_seeds:
        for step in plan.get("steps") or []:
            if not isinstance(step, dict):
                continue
            if "bridge" not in str(step.get("op") or "").lower():
                continue
            seeds = step.get("seeds") or step.get("groups") or []
            method = str(step.get("method") or "").lower()
            dup = step.get("DuplicateAlongLine") is True or "duplicate_along_line" in method
            if isinstance(seeds, int):
                has_seeds = seeds > 0
            elif isinstance(seeds, list) and seeds:
                has_seeds = True
    assert has_seeds and (dup or "duplicate" in method), (
        "空气桥渲染计划须同时给出种子（seeds/groups 或座数）以及 DuplicateAlongLine，"
        f"不能只靠 mode 字符串。当前: {br or list(plan)!r}"
    )


def assert_constructive_geometry(plan: dict, netlist: dict):
    """geometry_mode 含 constructive 不得提前返回；必须真有构造段。"""
    mode = str(plan.get("geometry_mode") or plan.get("mode") or plan.get("geometry_method") or "").lower()
    if mode:
        assert "constructive" in mode or mode in {"segments", "cs", "relative", "centerline"}, (
            f"geometry_mode 应为 constructive，实际 {mode!r}"
        )
    segs = segments_of(netlist)
    uses_segments = False
    geom = plan.get("geometry") if isinstance(plan.get("geometry"), dict) else {}
    uses_segments = bool(plan.get("uses_segments") or geom.get("uses_segments"))
    assert segs, (
        "构造式计划须使用 segments（相对坐标系上的段），"
        "不能只依赖烤熟折线 objects，也不能只把 geometry_mode 写成 constructive。"
    )
    # 计划侧也要能对上段，而不是只写了旗标
    assert uses_segments or any(
        isinstance(step, dict) and "segment" in json.dumps(step, ensure_ascii=False).lower()
        for step in (plan.get("steps") or [])
    ) or segs, (
        "渲染计划未表明使用 segments"
    )


def assert_plan_hygiene_preboolean(plan: dict):
    hy = _first_key(plan, ("hygiene", "cleanup", "preprocess")) or {}
    assert isinstance(hy, dict) and hy, (
        "计划须包含 hygiene 字段，不能只靠整份计划文本里出现约定词"
    )
    method = str(hy.get("method") or hy.get("mode") or "").lower()
    when = str(hy.get("when") or "").lower()
    method_ok = "collapse" in method or "preboolean" in method or "pre_boolean" in method or "pre-boolean" in method
    when_ok = any(s in when for s in ("before", "pre_boolean", "preboolean", "pre-boolean", "pre"))
    # 阈值必须是数，且应与 spec 一致——不得只写 mode
    thr = hy.get("threshold_um")
    assert method_ok and (when_ok or "collapse" in method), (
        "卫生须是布尔前的伪边坍缩，而不是导出端 simplify/buffer。"
        f"当前: {hy}"
    )
    assert isinstance(thr, (int, float)) and thr > 0, (
        f"hygiene.threshold_um 须给出数值，不能只填 mode。当前: {hy}"
    )
    try:
        expected = hygiene_threshold_um()
        assert abs(float(thr) - float(expected)) <= 1e-9, (
            f"计划里的卫生阈值 {thr} 须引用 spec 中的 {expected}，不要另写一份"
        )
    except HookMissing:
        pass


# ---------------------------------------------------------------------------
# 源层几何：支节 / 总线对头拼接
# ---------------------------------------------------------------------------

def pf_metal_polys(design):
    pf = design.components["pf"]
    metal = {}
    for _, row in pf.qgeometry_table("poly").iterrows():
        if row["subtract"]:
            continue
        metal[str(row["name"])] = row["geometry"]
    return metal


def assert_butt_join_no_overlap(design, area_tol=1e-18):
    """支节与总线应对头相接、共面不重叠（相交面积约为 0），但必须接触。

    ``area_tol`` 按设计坐标（QM 默认米制：1e-18 m² ≈ 1e-6 µm²）。
    """
    metal = pf_metal_polys(design)
    bus = metal.get("bus")
    assert bus is not None, f"PF 没有名为 bus 的金属，现有: {sorted(metal)}"
    stubs = {k: v for k, v in metal.items() if k.startswith("stub")}
    assert stubs, f"PF 没有支节金属，现有: {sorted(metal)}"
    for name, geom in sorted(stubs.items()):
        area = geom.intersection(bus).area
        assert area <= area_tol, (
            f"{name} 与总线仍有共面重叠（面积 {area}），"
            "源层须改为对头拼接、不要共面交叠。"
        )
        touching = (
            geom.touches(bus)
            or geom.distance(bus) <= 1e-15
            or geom.boundary.intersects(bus.boundary)
        )
        assert touching, f"{name} 与总线不相接（对头拼接失败）"


# ---------------------------------------------------------------------------
# 卫生夹具
# ---------------------------------------------------------------------------

def fixture_c1_sliver():
    """带 ~0.036 µm 伪尖刺的多边形（C1 风格伪边，应被坍缩掉）。"""
    from shapely.geometry import Polygon
    h = 0.036  # µm
    return Polygon([
        (0.0, 0.0), (20.0, 0.0), (20.0, 10.0),
        (10.02, 10.0), (10.0, 10.0 + h), (9.98, 10.0),
        (0.0, 10.0),
    ])


def fixture_23deg_short_edge():
    """含一条长约 3.5 µm、夹角约 23° 的短边，卫生不得删掉它。"""
    from shapely.geometry import Polygon
    length = 3.5
    ang = math.radians(23.0)
    p0 = (0.0, 0.0)
    p1 = (length * math.cos(ang), length * math.sin(ang))
    p2 = (p1[0] + 25.0, p1[1] + 2.0)
    p3 = (30.0, -8.0)
    return Polygon([p0, p1, p2, p3]), (p0, p1), length


def boundary_edge_lengths(geom) -> list[float]:
    from shapely.geometry import LineString, MultiLineString
    rings = []
    if geom.geom_type == "Polygon":
        rings = [geom.exterior, *geom.interiors]
    elif geom.geom_type == "MultiPolygon":
        for g in geom.geoms:
            rings.extend([g.exterior, *g.interiors])
    else:
        rings = [geom]
    lengths = []
    for ring in rings:
        coords = list(ring.coords)
        for a, b in zip(coords, coords[1:]):
            lengths.append(LineString([a, b]).length)
    return lengths


def has_edge_near(geom, length, tol=0.2) -> bool:
    return any(abs(L - length) <= tol for L in boundary_edge_lengths(geom))


# ---------------------------------------------------------------------------
# 脚本运行器（与现有 test_geometry.py 一样可直接 python 跑）
# ---------------------------------------------------------------------------

def run_as_script(namespace: dict, title: str | None = None):
    tests = [
        v for k, v in namespace.items()
        if k.startswith("test_") and callable(v)
    ]
    tests.sort(key=lambda f: f.__code__.co_firstlineno)
    if title:
        print(title)
    failed = 0
    for fn in tests:
        try:
            fn()
        except HookSkip as exc:
            print(f"SKIP  {fn.__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001 — 脚本模式要打印每个失败
            failed += 1
            print(f"FAIL  {fn.__name__}: {type(exc).__name__}: {exc}")
        else:
            print(f"OK  {fn.__name__}")
    if failed:
        print(f"RESULT: FAIL ({failed}/{len(tests)})")
        raise SystemExit(1)
    print("RESULT: PASS")


# ---------------------------------------------------------------------------
# 步骤 2 / 3：小样、复刻、换组件、臂长变量
# ---------------------------------------------------------------------------

AEDT_ENV = "QSIM8_RUN_AEDT"

# 10 比特对照（结构断言，不是再抄旧坐标）
U10_BRIDGE_TOTAL = 571
U10_BRIDGE_GROUPS = {
    "feed_L": 21,
    "feed_R": 21,
    "feed_M": 135,
    "stub": 56,          # 四根支节各 56
    "cavity": (4, 3, 4, 6),  # 每腔四段
}
U10_FILLET_TOTAL = 66  # 5N+4n, N=10, n=4
U10_PORT_COUNT = 2
U10_PORT_Z0 = 50.0
MIN_CLEARANCE_UM = 1.0


def live_aedt_enabled() -> bool:
    return os.environ.get(AEDT_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def skip_live_aedt(reason: str = "") -> bool:
    """未设置 QSIM8_RUN_AEDT=1 时不启动 AEDT。返回 True 表示应跳过联机部分。"""
    if live_aedt_enabled():
        return False
    extra = f" {reason}" if reason else ""
    print(f"[skip] 未设置 {AEDT_ENV}=1，不启动 AEDT。{extra}")
    return True


def build_sample():
    """单腔 + 一段总线（可含一对对接支节）。"""
    from projects.qsim8 import assemble
    from projects.qsim8 import export_ir
    for mod in (assemble, export_ir):
        fn = getattr(mod, "build_sample", None)
        if callable(fn):
            return fn()
    raise HookMissing(
        "缺少 hook: projects.qsim8.assemble.build_sample() "
        "（或 export_ir.build_sample）。"
        "应返回单腔 + 一段总线的 design，可含一对对接支节。"
    )


def export_sample_netlist(**kwargs):
    from projects.qsim8 import export_ir
    fn = getattr(export_ir, "export_sample_netlist", None)
    if callable(fn):
        return fn(**kwargs)
    return export_netlist(build_sample(), **kwargs)


def export_u10_netlist(**kwargs):
    """步骤 2 的 10 比特复刻入口。

    不再回落到默认 ``export_netlist()``，以免步骤 1 期间跑 571 复刻
    或让部分用例提前绿。实现步骤 2 时请提供
    ``export_ir.export_u10_netlist`` 或 ``assemble.build_u10``
    （前者须调用同一份 ``export_netlist``）。不要为让 571 先绿而改布桥。
    """
    from projects.qsim8 import assemble
    from projects.qsim8 import export_ir
    fn = getattr(export_ir, "export_u10_netlist", None)
    if callable(fn):
        return fn(**kwargs)
    build = getattr(assemble, "build_u10", None) or getattr(export_ir, "build_u10", None)
    if callable(build):
        return export_netlist(build(), **kwargs)
    raise HookMissing(
        "步骤 2 的 10 比特复刻尚未声明入口："
        "请提供 export_ir.export_u10_netlist 或 assemble.build_u10。"
        "不要把步骤 1 的默认 export_netlist 当成 571/66 复刻已通过，"
        "也不要为了让 571 先绿而改布桥实现。"
    )


def build_swapped():
    """换一两个组件后的 design。换哪几个由实现时再定，测试不预先指定。"""
    from projects.qsim8 import assemble
    from projects.qsim8 import export_ir
    for mod in (assemble, export_ir):
        fn = getattr(mod, "build_swapped", None)
        if callable(fn):
            return fn()
    raise HookMissing(
        "缺少 hook: assemble.build_swapped() 或 export_ir.build_swapped。"
        "换哪 1–2 个组件由实现时再定，本测试不预先指定，也不选定 A/B 倒角落点。"
    )


def export_swapped_netlist(**kwargs):
    from projects.qsim8 import export_ir
    fn = getattr(export_ir, "export_swapped_netlist", None)
    if callable(fn):
        return fn(**kwargs)
    return export_netlist(build_swapped(), **kwargs)


def same_callable(a, b) -> bool:
    if a is b:
        return True
    try:
        import inspect
        return inspect.unwrap(a) is inspect.unwrap(b)
    except Exception:  # noqa: BLE001
        return False


def assert_uses_export_netlist(fn, label: str):
    """``fn`` 须是 export_netlist 本身，或其源码调用 export_netlist。"""
    import inspect
    from projects.qsim8 import export_ir
    base = require_export_netlist()
    if same_callable(fn, base):
        return
    try:
        src = inspect.getsource(fn)
    except (OSError, TypeError) as exc:
        raise AssertionError(
            f"{label} 须走同一导出入口 export_ir.export_netlist，"
            f"且无法读取其源码: {exc}"
        ) from exc
    if "export_netlist" not in src:
        raise AssertionError(
            f"{label} 未调用 export_ir.export_netlist，不能另写一套导出。"
            f"入口须是同一 hook。"
        )


def render_entry():
    """同一渲染入口：优先 build_hfss.render_netlist，否则 plan_netlist。"""
    bh = load_build_hfss()
    for name in ("render_netlist", "build_from_netlist", "plan_netlist"):
        fn = getattr(bh, name, None)
        if callable(fn):
            return bh, name, fn
    raise HookMissing(
        "缺少渲染入口：out/build_hfss.render_netlist 或 plan_netlist"
    )


def minimum_clearance_um(netlist, stage: str = "after_hygiene"):
    """卫生后 / 倒角前后的最小间隙，单位 µm。须 > 1。"""
    from projects.qsim8 import export_ir
    for mod, attr in (
        (export_ir, "minimum_clearance_um"),
        (None, None),
    ):
        fn = getattr(export_ir, "minimum_clearance_um", None)
        if callable(fn):
            return float(fn(netlist, stage=stage))
    try:
        from projects.qsim8.lib import hygiene as _hy
        fn = getattr(_hy, "minimum_clearance_um", None)
        if callable(fn):
            return float(fn(netlist, stage=stage))
    except ImportError:
        pass
    bh = load_build_hfss()
    fn = getattr(bh, "minimum_clearance_um", None)
    if callable(fn):
        return float(fn(netlist, stage=stage))
    # 不得采信单独烤熟的 derived 数字。间隙必须由几何计算函数给出。
    raise HookMissing(
        "缺少从几何计算的 minimum_clearance_um(netlist, stage=...)。"
        "请放在 export_ir、lib.hygiene 或 out/build_hfss.py；"
        "stage 取 after_hygiene / before_fillet / after_fillet。"
        "不能只写 derived.minimum_clearance_um。"
    )


def _bridge_items(netlist: dict) -> list[dict]:
    bridges = netlist.get("bridges")
    splice = _first_key(netlist, ("splice", "splice_decl", "assembly")) or {}
    if not bridges:
        bridges = (splice or {}).get("bridges")
    if isinstance(bridges, dict):
        items = (bridges.get("groups") or bridges.get("runs")
                 or bridges.get("items") or bridges.get("segments") or [])
        if not items and any(k in bridges for k in ("n", "count", "seed")):
            items = [bridges]
        return [it for it in items if isinstance(it, dict)]
    if isinstance(bridges, list):
        return [it for it in bridges if isinstance(it, dict)]
    return []


def _bridge_n(item: dict) -> int:
    for k in ("n", "count", "n_clones", "n_bridges"):
        if k in item and item[k] is not None:
            return int(item[k])
    return 0


def _bridge_group_name(item: dict) -> str:
    return str(item.get("group") or item.get("segment") or item.get("name")
               or item.get("id") or item.get("run") or "").lower()


def bridge_group_counts(netlist: dict) -> dict[str, int]:
    """各自由区间座数。名称按 feed_L / feed_R / feed_M / stub* / 腔段 归类。"""
    counts: dict[str, int] = {}
    for it in _bridge_items(netlist):
        name = _bridge_group_name(it)
        counts[name] = counts.get(name, 0) + _bridge_n(it)
    return counts


def bridge_total(netlist: dict) -> int:
    return sum(_bridge_n(it) for it in _bridge_items(netlist))


def assert_u10_bridge_breakdown(netlist: dict):
    total = bridge_total(netlist)
    assert total == U10_BRIDGE_TOTAL, (
        f"空气桥座数之和为 {total}，应为 {U10_BRIDGE_TOTAL}"
    )
    counts = bridge_group_counts(netlist)
    blob = {k: v for k, v in counts.items()}

    def _sum(pred):
        return sum(v for k, v in counts.items() if pred(k))

    left = _sum(lambda k: k in {"feed_l", "feed_left"} or k.endswith("feed_l")
                or "feed_l" in k)
    right = _sum(lambda k: k in {"feed_r", "feed_right"} or "feed_r" in k)
    mid = _sum(lambda k: k in {"feed_m", "feed_mid", "feed_middle"} or "feed_m" in k)
    stubs = [(k, v) for k, v in counts.items() if "stub" in k]
    cavities = [(k, v) for k, v in counts.items()
                if any(s in k for s in ("cav", "res", "trace", "arm", "u0", "unit"))]
    # 宽松匹配：若实现用了标准名，按标准名核对；否则至少总和与 4 支节/10 腔结构对得上
    if left:
        assert left == 21, f"feed_L 座数为 {left}，应为 21；分组={blob}"
    if right:
        assert right == 21, f"feed_R 座数为 {right}，应为 21；分组={blob}"
    if mid:
        assert mid == 135, f"feed_M 座数为 {mid}，应为 135；分组={blob}"
    if stubs:
        # 四根各 56，或合计 224
        if len(stubs) >= 4:
            for k, v in stubs:
                if v not in (0,) and "keep" not in k:
                    assert v == 56 or v == 224, (
                        f"支节桥分组 {k}={v}，期望每根 56（或合计 224）"
                    )
        else:
            assert sum(v for _, v in stubs) == 56 * 4, (
                f"支节桥合计 {sum(v for _, v in stubs)}，应为 224"
            )
    cav_sum = sum(v for _, v in cavities)
    # 每腔 4+3+4+6=17，十腔 170。若腔段没单独命名，只要总分已是 571 且喂线/支节对得上即可。
    if cav_sum and left and right and mid and stubs:
        assert cav_sum == 170, (
            f"腔上桥合计 {cav_sum}，应为 10×(4+3+4+6)=170；分组={blob}"
        )
    # 标准名都找不到时，仍要求总和 571，并给出分组便于实现对照
    if not (left and right and mid):
        assert total == U10_BRIDGE_TOTAL, (
            f"未能按 feed_L/R/M 分项核对，且总和 {total} != 571；分组={blob}"
        )


def _netlist_n_units_stubs(netlist: dict) -> tuple[int, int]:
    meta = netlist.get("meta") or {}
    n_units = int(meta.get("n_units") or meta.get("N") or 0)
    splice = splice_decl(netlist) if "splice" in netlist or "splice_decl" in netlist else {}
    n_stubs = int((splice or {}).get("n_stubs") or 0)
    if not n_units:
        n_units = sum(1 for inst in (netlist.get("instances") or [])
                      if isinstance(inst, dict) and "res" in str(inst.get("name") or inst.get("kind") or ""))
    if not n_stubs:
        names = pf_metal_names(netlist)
        n_stubs = len({n for n in names if "stub" in n.lower()})
    return n_units, n_stubs


def fillet_feature_total(netlist: dict) -> int:
    """按类列举后求和。不接受只有一个裸 count: 66。"""
    splice = splice_decl(netlist)
    features = _first_key(splice, ("fillet_features", "fillet_classes", "fillet"))
    items = _feature_class_items(features)
    if isinstance(features, dict) and "count" in features and not items:
        raise AssertionError(
            "fillet 只有一个 count 字段、没有按类列举，不能当作 5N+4n 已识别。"
            f"当前: {features!r}"
        )
    if not items:
        raise HookMissing(
            "无法从 splice.fillet_features 读出按类列举的倒角。"
            "请在每个特征类上给出 count 或 count_per（按 unit/stub），"
            "不要只写 count: 66。"
        )
    n_units, n_stubs = _netlist_n_units_stubs(netlist)
    total = 0
    numbered = False
    for it in items:
        if not isinstance(it, dict):
            continue
        if "count" in it or "n" in it:
            total += int(it.get("count") or it.get("n") or 0)
            numbered = True
            continue
        if "count_per" in it or "per_count" in it:
            per_n = int(it.get("count_per") or it.get("per_count") or 0)
            per = str(it.get("per") or "unit").lower()
            if per in {"unit", "cavity", "resonator", "res"}:
                total += per_n * n_units
            elif per in {"stub"}:
                total += per_n * n_stubs
            else:
                total += per_n
            numbered = True
            continue
    if not numbered:
        raise AssertionError(
            "每个特征类须给出 count 或 count_per，不能只给类名。"
            f"当前: {items!r}"
        )
    return total


def assert_u10_fillet_count(netlist: dict):
    from projects.qsim8 import spec
    n_units = int(getattr(spec, "UNITS", 10))
    n_stubs = int(spec.PF_OPTS.get("n_stubs", 4))
    expect = 5 * n_units + 4 * n_stubs
    assert expect == U10_FILLET_TOTAL or n_units != 10, (
        f"默认 10 比特 4 支节应为 66，计算得 {expect}"
    )
    got = fillet_feature_total(netlist)
    assert got == expect, (
        f"地面 1.5 µm 倒角按特征类计数为 {got}，应为 5N+4n={expect}；"
        "不核绝对点列，但不得漏类、不得把 already_radiused 边再倒一次。"
    )


def assert_q_metal_not_united_with_ground(netlist: dict, plan: dict | None = None):
    blob = json.dumps({
        "splice": _first_key(netlist, ("splice", "splice_decl", "assembly")),
        "plan": plan,
    }, ensure_ascii=False).lower()
    # Q 层金属不得与地 unite：计划/声明里不应把 q_chip 金属并进 ground
    suspicious = False
    groups = []
    splice = _first_key(netlist, ("splice", "splice_decl", "assembly")) or {}
    for src in (splice, plan or {}):
        g = _first_key(src or {}, ("merge_groups", "merge_order", "groups", "unites"))
        if g is not None:
            groups.append(g)
    text = json.dumps(groups, ensure_ascii=False).lower() if groups else blob
    # 若同一 merge 成员同时含 q 层金属与 ground，则失败
    grouped_lists = []
    raw = groups or []
    for g in raw:
        if isinstance(g, list):
            for item in g:
                if isinstance(item, (list, tuple)):
                    grouped_lists.append([str(x).lower() for x in item])
                elif isinstance(item, dict):
                    members = item.get("members") or item.get("items") or item.get("parts") or []
                    grouped_lists.append([str(x).lower() for x in members])
        elif isinstance(g, dict):
            members = g.get("members") or g.get("items") or g.get("parts") or []
            if members:
                grouped_lists.append([str(x).lower() for x in members])
    for members in grouped_lists:
        has_q = any(("q_chip" in m or m.startswith("q_") or "qubit" in m) and "ground" not in m
                    for m in members)
        has_gnd = any("ground" in m or m.startswith("gnd") for m in members)
        if has_q and has_gnd:
            suspicious = True
    assert not suspicious, (
        f"Q 层金属不得与地 unite。合并声明: {groups!r}"
    )


def assert_ports_formula_50ohm(netlist: dict, n: int = U10_PORT_COUNT):
    ports = netlist.get("ports") or []
    assert len(ports) == n, f"端口数为 {len(ports)}，应为 {n}"
    assert ports_are_formulas(netlist), "端口须由公式/针脚落到 PF 命名端点，不能只有烤熟 quad"
    for p in ports:
        z0 = p.get("z0_ohm") or p.get("z0") or p.get("impedance")
        assert z0 is not None and float(z0) == U10_PORT_Z0, (
            f"端口 {p.get('name', '?')} 的 z0 为 {z0}，应为 {U10_PORT_Z0} Ω"
        )


def assert_no_column_duplicate_after_fillet(plan: dict, netlist: dict):
    """十个腔长不同：倒角按腔独立识别，不得倒完一颗再整列复制。"""
    blob = json.dumps(plan, ensure_ascii=False).lower()
    fillet = _first_key(plan, ("fillet", "fillets", "fillet_plan")) or {}
    fblob = json.dumps(fillet, ensure_ascii=False).lower()
    # DuplicateAlongLine 只允许用于等间距桥，不得用于倒角后的腔列复制
    if "duplicate" in fblob and any(s in fblob for s in ("cavity", "column", "resonator", "腔")):
        raise AssertionError(
            "倒角计划里出现了对腔/列的 Duplicate，十个腔长不同，须按腔独立识别。"
        )
    notes = (plan.get("notes") or plan.get("fillet_strategy") or "")
    if isinstance(fillet, dict):
        mode = str(fillet.get("cavity_mode") or fillet.get("column") or "").lower()
        assert mode not in {"duplicate", "duplicate_column", "copy_column"}, (
            f"倒角不得整列复制: {mode!r}"
        )
        if fillet.get("duplicate_column") is True:
            raise AssertionError("fillet.duplicate_column 不得为 True")
    if "copy_column" in blob or "duplicate_column" in blob:
        raise AssertionError("渲染计划不得在倒角后整列复制腔体")
    # 正向：倒角特征类须按腔识别（per=unit / 按腔列举），且各腔臂长不同
    splice = splice_decl(netlist) if isinstance(netlist, dict) else {}
    items = _feature_class_items(
        _first_key(splice, ("fillet_features", "fillet_classes", "fillet"))
    )
    per_cavity = False
    for it in items:
        if not isinstance(it, dict):
            continue
        per = str(it.get("per") or it.get("scope") or "").lower()
        if per in {"unit", "cavity", "resonator", "res", "per_cavity"}:
            per_cavity = True
        if it.get("unit") is not None or it.get("units") or it.get("by_unit"):
            per_cavity = True
    arm_vals = []
    for inst in (netlist.get("instances") or []):
        if not isinstance(inst, dict):
            continue
        if "arm_length_um" in inst:
            arm_vals.append(float(inst["arm_length_um"]))
    distinct_arms = len({round(v, 6) for v in arm_vals})
    assert per_cavity, (
        "倒角特征类须按腔独立识别（例如 per='unit' 或按腔列举），"
        "不能只靠计划里没有 duplicate_column 字样。"
    )
    if len(arm_vals) >= 2:
        assert distinct_arms >= 2, (
            f"十个腔长应不同，才能证明不是倒完一颗再整列复制；当前臂长 {arm_vals}"
        )


def handoff_package_dir() -> Path:
    from projects.qsim8 import export_ir
    hook = getattr(export_ir, "HANDOFF_DIR", None) or getattr(export_ir, "handoff_dir", None)
    if callable(hook):
        return Path(hook())
    if hook:
        return Path(hook)
    # 约定：建模机只拿 out/
    return OUT_DIR


def handoff_netlist_path() -> Path:
    from projects.qsim8 import export_ir
    hook = getattr(export_ir, "HANDOFF_NETLIST", None) or getattr(export_ir, "handoff_netlist_path", None)
    if callable(hook):
        return Path(hook())
    if hook:
        return Path(hook)
    d = handoff_package_dir()
    for name in (f"u{10}_netlist.json", "netlist.json", "u10_netlist.json"):
        p = d / name
        if p.exists():
            return p
    # 也接受实现写出的默认名
    candidates = sorted(d.glob("*netlist*.json"))
    if candidates:
        return candidates[0]
    raise HookMissing(
        f"交付包里找不到网表文件。请把干净网表写到 {d}/ 下"
        "（建议 u10_netlist.json），或设置 export_ir.HANDOFF_NETLIST。"
    )


def assert_handoff_package_without_qm(package_dir: Path | None = None):
    """建模机只拿 out/（网表 + build_hfss.py 等），导入渲染器不得依赖 Qiskit Metal。"""
    d = Path(package_dir) if package_dir else handoff_package_dir()
    assert d.is_dir(), f"交付目录不存在: {d}"
    renderer = d / "build_hfss.py"
    assert renderer.is_file(), f"交付包缺 {renderer.name}"
    netlist = None
    try:
        netlist = handoff_netlist_path()
    except HookMissing:
        netlist = None
    assert netlist and netlist.is_file(), (
        f"交付包缺干净网表。请在 {d} 写入 *netlist*.json"
    )
    src = renderer.read_text(encoding="utf-8")
    # 允许注释里提到 QM；代码不得 import qiskit_metal
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
    assert "qiskit_metal" not in code, (
        "out/build_hfss.py 的代码不得 import qiskit_metal；建模机不安装 QM"
    )
    # 再做一次隔离导入
    import subprocess, sys as _sys
    script = (
        "import builtins, importlib.util, sys\n"
        "from pathlib import Path\n"
        "_real = builtins.__import__\n"
        "def _imp(name, *a, **k):\n"
        "    if name == 'qiskit_metal' or name.startswith('qiskit_metal.'):\n"
        "        raise ModuleNotFoundError('blocked qiskit_metal')\n"
        "    return _real(name, *a, **k)\n"
        "builtins.__import__ = _imp\n"
        f"path = Path({str(renderer)!r})\n"
        "spec = importlib.util.spec_from_file_location('qsim8_build_hfss_noqm', path)\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "assert hasattr(mod, 'plan_netlist') or hasattr(mod, 'render_netlist')\n"
        "print('NO_QM_IMPORT_OK')\n"
    )
    proc = subprocess.run([_sys.executable, "-c", script], capture_output=True, text=True)
    assert proc.returncode == 0 and "NO_QM_IMPORT_OK" in proc.stdout, (
        "在屏蔽 qiskit_metal 后无法导入 out/build_hfss.py：\n"
        f"stdout={proc.stdout}\nstderr={proc.stderr}"
    )
    # 交付网表再跑一遍干净合同，不能只确认文件在
    payload = json.loads(netlist.read_text(encoding="utf-8"))
    assert_clean_netlist_contract(payload)


def render_in_aedt(netlist, **kwargs):
    """建模机联机渲染。仅当 QSIM8_RUN_AEDT=1 时由用例调用。

    不回退到旧入口 ``build()``，以免步骤 2 尚未提供新渲染器时误调旧路径。
    """
    bh = load_build_hfss()
    for name in ("render_netlist", "build_from_netlist"):
        fn = getattr(bh, name, None)
        if callable(fn):
            return fn(netlist, **kwargs)
    raise HookMissing(
        "缺少联机渲染 hook：out/build_hfss.render_netlist(netlist) "
        "（或 build_from_netlist）。不要回退到旧的 build()。"
        f"仅在建模机设置 {AEDT_ENV}=1 时调用。"
    )


# ---------- 步骤 3：臂长变量 ----------

ARM_NAME_RE = re.compile(
    r"(arm|res_length|cavity_length|l_arm|length_u\d+|res_l|l_res|arm_len)",
    re.I,
)
COUPLING_NAME_RE = re.compile(
    r"(coupling|clength|\bcl\b|l_c(oup)?|coupling_length)",
    re.I,
)
INCIDENTAL_VAR_RE = re.compile(
    r"(substrate|airbox|thickness|port|z0|impedance|vacuum)",
    re.I,
)


def bound_variable_names(netlist: dict) -> list[str]:
    """步骤 3 绑定的 AEDT 独立变量名单。"""
    from projects.qsim8 import export_ir
    fn = getattr(export_ir, "bound_variable_names", None)
    if callable(fn):
        return list(fn(netlist))
    bh = load_build_hfss()
    fn = getattr(bh, "bound_variable_names", None) or getattr(bh, "design_variable_names", None)
    if callable(fn):
        return list(fn(netlist))
    variables = netlist.get("variables") or (netlist.get("meta") or {}).get("variables")
    names = []
    if isinstance(variables, dict):
        official = variables.get("official") or variables.get("arm") or variables.get("stage2")
        if official:
            if isinstance(official, dict):
                names = list(official)
            else:
                names = [str(x) for x in official]
        else:
            inc = set(map(str, variables.get("incidental") or variables.get("optional") or []))
            skip = {"official", "arm", "stage2", "incidental", "optional", "notes",
                    "coupling_policy", "reexport_for", "policy"}
            names = [k for k in variables if k not in skip and k not in inc]
    elif isinstance(variables, list):
        for it in variables:
            if isinstance(it, str):
                names.append(it)
            elif isinstance(it, dict):
                names.append(str(it.get("name") or it.get("id")))
    else:
        raise HookMissing(
            "缺少臂长变量名单。请在网表 variables 中列出，"
            "或提供 export_ir.bound_variable_names(netlist) / "
            "build_hfss.bound_variable_names。"
        )
    # 空的 variables: {} 不是步骤 3 已完成；应 skip，不要倒逼步骤 1 绑定臂长。
    if not names:
        raise HookMissing(
            "步骤 3 尚未绑定各腔臂长为 AEDT 独立变量"
            f"（当前 variables={variables!r}）。"
            "步骤 1/2 允许 variables 为空；本 hook 缺失时步骤 3 用例应 skip。"
        )
    return names


def incidental_variable_names(netlist: dict) -> list[str]:
    variables = netlist.get("variables") or (netlist.get("meta") or {}).get("variables") or {}
    if isinstance(variables, dict):
        inc = variables.get("incidental") or variables.get("optional") or []
        return [str(x) for x in inc]
    return []


def assert_only_arm_lengths_bound(netlist: dict):
    names = bound_variable_names(netlist)
    assert names, "步骤 3 须绑定各腔臂长为 AEDT 独立变量"
    incidental = set(incidental_variable_names(netlist))
    bad = []
    for n in names:
        if n in incidental:
            continue
        if COUPLING_NAME_RE.search(n) and not ARM_NAME_RE.search(n):
            bad.append(n)
        elif INCIDENTAL_VAR_RE.search(n) and n not in incidental:
            bad.append(f"{n}（衬底/空气盒/端口若顺手绑定，须列入 variables.incidental，不得算进这一批）")
        elif not ARM_NAME_RE.search(n) and n not in incidental:
            # 允许 u0_L / L0 这种短名，如果列表明确是 official arm 批
            if re.fullmatch(r"(u\d+_?l|l_?u?\d+|length_\d+)", n, re.I):
                continue
            bad.append(n)
    assert not bad, (
        "这一批官方变量只能是各腔臂长，不得包含耦合长度；"
        f"可疑名称: {bad}。全名单: {names}"
    )


def assert_coupling_not_in_variables(netlist: dict):
    names = list(bound_variable_names(netlist)) + list(incidental_variable_names(netlist))
    # 也扫网表 variables 全文
    blob_names = names[:]
    variables = netlist.get("variables") or {}
    if isinstance(variables, dict):
        blob_names.extend(map(str, variables.keys()))
        for v in variables.values():
            if isinstance(v, dict):
                blob_names.extend(map(str, v.keys()))
            elif isinstance(v, list):
                blob_names.extend(map(str, v))
    coupled = [n for n in blob_names if COUPLING_NAME_RE.search(str(n)) and not ARM_NAME_RE.search(str(n))]
    assert not coupled, (
        f"耦合长度不得进入设计变量 / Optimetrics 主变量: {coupled}"
    )


def _coupling_lengths_baked(netlist: dict) -> list[float]:
    vals = []
    for inst in netlist.get("instances") or []:
        if not isinstance(inst, dict):
            continue
        for key in ("coupling_length_um", "coupling_um", "cl_um"):
            if key in inst and inst[key] is not None:
                vals.append(float(inst[key]))
        for seg in inst.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            role = str(seg.get("role") or seg.get("id") or "").lower()
            if "coupling" in role and "length" in json.dumps(seg):
                if "length_um" in seg:
                    vals.append(float(seg["length_um"]))
    for seg in netlist.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        if "coupling" in str(seg.get("role") or seg.get("id") or "").lower():
            if "length_um" in seg:
                vals.append(float(seg["length_um"]))
            span = None
            if "x0_local_um" in seg and "x1_local_um" in seg:
                span = abs(float(seg["x1_local_um"]) - float(seg["x0_local_um"]))
            elif "x0_um" in seg and "x1_um" in seg:
                span = abs(float(seg["x1_um"]) - float(seg["x0_um"]))
            if span:
                vals.append(span)
    return vals


def assert_coupling_change_requires_reexport(netlist: dict):
    """改耦合必须重导出：不能只立旗标。"""
    assert_coupling_not_in_variables(netlist)
    baked = _coupling_lengths_baked(netlist)
    assert baked, (
        "耦合长度须烤进网表几何/实例（例如 instances[].coupling_length_um 或 role=coupling 的段），"
        "不能只靠变量名单或政策旗标说明「改了要重导出」。"
    )
    from projects.qsim8 import export_ir
    # 若提供了就地改耦合的 hook，它必须拒绝、或真正调用 export_netlist。
    changer = (
        getattr(export_ir, "apply_coupling_delta", None)
        or getattr(export_ir, "change_coupling_length", None)
    )
    if callable(changer):
        src = ""
        try:
            src = inspect.getsource(changer)
        except (OSError, TypeError):
            src = ""
        raised = False
        try:
            result = changer(netlist, delta_um=1.0)
        except HookMissing:
            raise
        except Exception as exc:  # noqa: BLE001
            msg = str(exc).lower()
            assert "reexport" in msg or "re-export" in msg or "重导出" in msg, (
                f"改耦合的 hook 若失败，须明确要求重导出，实际: {type(exc).__name__}: {exc}"
            )
            raised = True
        else:
            assert "export_netlist" in src, (
                "apply_coupling_delta / change_coupling_length 若返回新网表，"
                "必须走 export_netlist 重导出，不能只改 AEDT 变量或就地改数字。"
            )
            assert isinstance(result, dict), (
                "改耦合若成功返回，须是重导出后的 dict 网表"
            )
        return

    policy_fn = getattr(export_ir, "coupling_change_requires_reexport", None)
    assert callable(policy_fn), (
        "不能只设 COUPLING_CHANGE_REQUIRES_REEXPORT = True。"
        "请提供可调用的 export_ir.coupling_change_requires_reexport(netlist)，"
        "或提供 apply_coupling_delta 在未重导出时抛出「须重导出」。"
        "耦合长度已须烤进网表几何。"
    )
    assert policy_fn(netlist) is True, (
        "export_ir.coupling_change_requires_reexport(netlist) 须返回 True："
        "改耦合长度不能只靠改 AEDT 变量，必须走设计机重导出。"
    )


def apply_arm_delta(netlist, delta_um: float = 50.0):
    """耦合固定、只改臂长（官方 stage 2 量级 ±50 µm）。不连 AEDT 时返回更新后的计划/计数。"""
    from projects.qsim8 import export_ir
    fn = getattr(export_ir, "apply_arm_delta", None)
    if callable(fn):
        result = fn(netlist, delta_um=delta_um)
        assert isinstance(result, dict), (
            f"apply_arm_delta 必须返回 dict（含 fillet_feature_count / bridge_n 或 netlist），"
            f"实际是 {type(result).__name__}，不能当作通过。"
        )
        return result
    bh = load_build_hfss()
    fn = getattr(bh, "apply_arm_delta", None)
    if callable(fn):
        result = fn(netlist, delta_um=delta_um)
        assert isinstance(result, dict), (
            f"apply_arm_delta 必须返回 dict（含 fillet_feature_count / bridge_n 或 netlist），"
            f"实际是 {type(result).__name__}，不能当作通过。"
        )
        return result
    raise HookMissing(
        "缺少 apply_arm_delta(netlist, delta_um=50)。"
        "应在不改耦合长度的前提下调整臂长，并返回仍可检查倒角计数与桥座数的结果"
        "（dict，建议含 fillet_feature_count、bridge_n）。"
    )
