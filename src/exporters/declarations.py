# -*- coding: utf-8 -*-
"""设备声明 schema（合同 v2 的 P2）。

器件只通过 ``QComponent.metadata["qaotu"]`` 声明自己如何进入网表；导出与
渲染的通用路径不再按 ``kind`` 或组件名分派。``label`` 只是诊断标签，
几何形态由 ``contributor`` 决定（``polygon`` / ``segments``）。

本模块负责：

* 内置五类器件的预填声明（装配层调用 ``builtin_declaration``）；
* 把旧 ``{"kind", "unit"}`` 声明归一成 v2 形状；
* ``check_declarations`` 按实例名报字段错误，不静默丢弃。

默认导出仍写 ``version: 1``，不序列化本模块的任何字段；只有显式
``contract_v2=True`` 或声明 ``schema >= 2`` 才启用 v2。
"""
from __future__ import annotations

import math

SCHEMA_VERSION = 2

VALID_ROLES = frozenset({"bus_host", "unit_member", "loose"})
VALID_PLANES = frozenset({"C", "Q"})
VALID_CONTRIBUTORS = frozenset({"polygon", "segments"})
VALID_FITS = frozenset({"shared", "free"})
VALID_ETCH_SCOPES = frozenset({"chip", "unit"})
VALID_REPLICA_AXES = frozenset({"x"})

#: 内置五类的完整预填声明。``kind`` 只作旧值兼容，``label`` 是新标签。
#: 顺序与旧 ``KIND_ORDER`` 一致（谐振器 → Cbit → Flip → Moat），PF 单独。
BUILTIN_DECLARATIONS = {
    "purcell_filter": {
        "label": "purcell_filter",
        "role": "bus_host",
        "plane": "C",
        "contributor": "segments",
        "sheets_recipe": "cpw.purcell_filter",
        "slot": "bus",
        "order": 0,
        "fit": "shared",
        "etch": {"scope": "chip"},
        "feature_recipe": "purcell_filter",
        "chip_plan": {"q_trim_inset_um": 200.0, "q_trim_source": "L_bus"},
        "fillet": [
            {"class": "stub_tip_ground", "order": 3, "after": "unite_ground",
             "per": "stub", "count_per": 2},
            {"class": "stub_tip_metal", "order": 4, "after": "unite_ground",
             "per": "stub", "count_per": 2},
            {"class": "stub_base_gap_CD", "order": 5, "after": "unite_ground",
             "per": "stub", "count_per": 2},
            {"class": "pf_metal_AB", "order": 6, "after": "unite_ground",
             "per": "stub", "count_per": 2,
             "method": "aedt_feature_edge"},
        ],
    },
    "meander_hanger": {
        "label": "meander_hanger",
        "role": "unit_member",
        "plane": "C",
        "contributor": "segments",
        "sheets_recipe": "cpw.meander_hanger",
        "slot": "resonator",
        "order": 0,
        "fit": "shared",
        "etch": {"scope": "chip"},
        "feature_recipe": "resonator",
        "fillet": [
            {"class": "res_shorted_end_ground", "order": 0,
             "after": "unite_ground", "per": "unit", "count_per": 2},
            {"class": "tip_23deg", "order": 2, "after": "unite_ground",
             "per": "unit", "count_per": 1},
        ],
    },
    "cbit": {
        "label": "cbit",
        "role": "unit_member",
        "plane": "C",
        "contributor": "polygon",
        "slot": "cbit",
        "order": 1,
        "fit": "shared",
        "etch": {"scope": "chip"},
        "feature_recipe": "cbit",
        "extra_recipe": "cbit",
        "fillet": [
            {"class": "cbit_gap_CD", "order": 1, "after": "unite_ground",
             "per": "unit", "count_per": 2},
            {"class": "cbit_bar_circle_concave", "order": 2,
             "after": "unite_ground", "per": "unit", "count_per": 4},
        ],
    },
    "flip_unit": {
        "label": "flip_unit",
        "role": "unit_member",
        "plane": "Q",
        "contributor": "polygon",
        "slot": "qubit",
        "order": 2,
        "fit": "shared",
        "etch": {"scope": "unit"},
        "replica": {"axis": "x"},
        # 能力声明：opt-in 时把 Q 层金属写成原生图元面。
        "metal_recipe": "flip_sectors",
    },
    "qubit_moat": {
        "label": "qubit_moat",
        "role": "unit_member",
        "plane": "Q",
        "contributor": "polygon",
        "slot": "moat",
        "order": 3,
        "fit": "shared",
        "etch": {"scope": "unit"},
    },
}

#: 旧网表没有 declaration 时的兼容集合，由内置声明推导，不再手写 kind 清单。
LEGACY_SEGMENT_KINDS = frozenset(
    kind for kind, decl in BUILTIN_DECLARATIONS.items()
    if decl.get("contributor") == "segments")
LEGACY_REPLICA_KINDS = frozenset(
    kind for kind, decl in BUILTIN_DECLARATIONS.items()
    if decl.get("replica"))
#: 旧网表里必须带 connections 的单元成员（不含总线宿主）。
LEGACY_CONNECTION_KINDS = frozenset(
    kind for kind, decl in BUILTIN_DECLARATIONS.items()
    if decl.get("role") == "unit_member"
    and decl.get("slot") == "resonator")

#: 除 ``label`` 外允许缺省的字段；缺失时按这里补默认值。
DEFAULT_FIELDS = {
    "unit": None,
    "slot": None,
    "order": 0,
    "fit": "shared",
    "sheets_recipe": None,
    "etch": {"scope": "chip"},
    "extra": {},
    "ports": [],
    "features": [],
    "keepouts": [],
    "bridge_spans": [],
    "bridge_sizes": {},
    "connections": [],
    "merge": [],
    "fillet": [],
    "replica": None,
    "chip_plan": None,
}

#: strict v2 必填字段（``unit`` 可为 None，但键应由归一化补上）。
REQUIRED_V2 = ("label", "role", "plane", "contributor", "slot",
               "etch", "fit")


def schema_of(meta: dict | None) -> int:
    """声明的 schema；缺省按 1（旧 ``{"kind", "unit"}``）。"""
    if not isinstance(meta, dict):
        return 1
    raw = meta.get("schema", meta.get("schema_version", 1))
    try:
        return int(raw)
    except (TypeError, ValueError):
        return -1


def is_v2(meta: dict | None) -> bool:
    return schema_of(meta) >= SCHEMA_VERSION


def builtin_declaration(kind: str, unit: int | None) -> dict:
    """装配层预填声明：schema=1，保证默认导出仍走 v1。

    新器件在装配层自己写 ``schema: 2``；``--contract-v2`` 可强制内置声明
    也走声明路径。预填内容不序列化进默认网表。
    """
    base = BUILTIN_DECLARATIONS.get(kind)
    if base is None:
        raise ValueError(f"没有内置声明 {kind!r}")
    decl = {"schema": 1, "kind": kind, "unit": unit}
    decl.update(_copy_value(base))
    for key, value in DEFAULT_FIELDS.items():
        decl.setdefault(key, _copy_value(value))
    return decl


def _copy_value(value):
    """浅拷贝容器，避免多个实例共享同一份默认列表/字典。"""
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, list):
        return list(value)
    return value


def normalize(meta: dict | None, name: str | None = None) -> dict | None:
    """把旧/新声明归一成完整形状；``meta`` 为空返回 None。

    ``kind`` 保留在结果里只作旧值回显；分派只看 ``role/contributor/
    sheets_recipe`` 等能力字段。
    """
    if not meta:
        return None
    decl = _copy_value(meta)
    kind = str(decl.get("kind") or "")
    base = BUILTIN_DECLARATIONS.get(kind, {})
    for key, value in base.items():
        decl.setdefault(key, _copy_value(value))
    # 旧导入组件没有内置声明：保持旧行为（fit=free、plane 由芯片推断）。
    if "fit" not in decl:
        decl["fit"] = "shared" if base else "free"
    for key, value in DEFAULT_FIELDS.items():
        if key == "fit":
            continue
        decl.setdefault(key, _copy_value(value))
    decl.setdefault("schema", schema_of(meta))
    if not decl.get("label"):
        decl["label"] = kind or (name or "component")
    if not decl.get("slot"):
        # 未声明 slot 的旧组件：用 label 兜底，保证同单元唯一性可检查。
        decl["slot"] = str(decl["label"])
    if not decl.get("role"):
        unit = decl.get("unit")
        decl["role"] = ("bus_host" if kind == "purcell_filter"
                        else "unit_member" if unit is not None else "loose")
    if not decl.get("plane") and base:
        decl["plane"] = base.get("plane")
    if not decl.get("contributor"):
        decl["contributor"] = ("segments"
                               if decl.get("sheets_recipe") else "polygon")
    return decl


def legacy_decl(kind: str, unit: int | None, name: str | None = None) -> dict:
    """旧签名调用（测试/兼容层）构造声明；新路径不调用。"""
    return normalize({"kind": kind, "unit": unit, "label": kind}, name)


def declaration_payload(declarations: dict[str, dict]) -> dict:
    """v2 网表的 ``declarations`` 块；默认导出不调用。"""
    return {
        "schema": SCHEMA_VERSION,
        "instances": {name: normalize(decl) for name, decl in declarations.items()
                      if decl},
    }


def _is_number(v) -> bool:
    return (not isinstance(v, bool) and isinstance(v, (int, float))
            and math.isfinite(float(v)))


def _finite_xy(xy) -> bool:
    return (isinstance(xy, (list, tuple)) and len(xy) == 2
            and all(_is_number(v) for v in xy))


def _check_one(name: str, decl: dict, strict: bool,
               instance_names: set[str] | None) -> list[str]:
    bad: list[str] = []
    p = f"{name}: "

    if not isinstance(decl, dict):
        return [p + "声明不是对象"]
    schema = schema_of(decl)
    if schema not in (1, SCHEMA_VERSION):
        bad.append(p + f"schema 须为 1 或 {SCHEMA_VERSION}，实际 {schema!r}")
    label = str(decl.get("label") or "").strip()
    if not label:
        bad.append(p + "缺 label")
    role = decl.get("role")
    if role is not None and role not in VALID_ROLES:
        bad.append(p + f"role 须为 {sorted(VALID_ROLES)}，实际 {role!r}")
    plane = decl.get("plane")
    if plane is not None and plane not in VALID_PLANES:
        bad.append(p + f"plane 须为 {sorted(VALID_PLANES)}，实际 {plane!r}")
    contributor = decl.get("contributor")
    if contributor is not None and contributor not in VALID_CONTRIBUTORS:
        bad.append(p + f"contributor 须为 {sorted(VALID_CONTRIBUTORS)}，"
                       f"实际 {contributor!r}")
    fit = decl.get("fit")
    if fit is not None and fit not in VALID_FITS:
        bad.append(p + f"fit 须为 {sorted(VALID_FITS)}，实际 {fit!r}")
    unit = decl.get("unit")
    if unit is not None and (isinstance(unit, bool)
                             or not isinstance(unit, int)):
        bad.append(p + "unit 须是整数或 None")
    order = decl.get("order")
    if order is not None and (isinstance(order, bool)
                              or not isinstance(order, int)):
        bad.append(p + "order 须是整数")
    etch = decl.get("etch")
    if etch is not None:
        if not isinstance(etch, dict):
            bad.append(p + "etch 须是对象")
        else:
            if etch.get("group") is not None and not str(etch.get("group")):
                bad.append(p + "etch.group 不能为空")
            scope = etch.get("scope", "chip")
            if scope not in VALID_ETCH_SCOPES:
                bad.append(p + f"etch.scope 须为 {sorted(VALID_ETCH_SCOPES)}")
    if contributor == "segments" and strict and not decl.get("sheets_recipe"):
        bad.append(p + "contributor=segments 须声明 sheets_recipe")

    if strict:
        for key in REQUIRED_V2:
            if key not in decl or decl.get(key) in (None, ""):
                bad.append(p + f"v2 声明缺 {key}")

    ports = decl.get("ports")
    if ports is not None:
        if not isinstance(ports, list):
            bad.append(p + "ports 须是列表")
        else:
            seen = set()
            for k, port in enumerate(ports):
                if not isinstance(port, dict):
                    bad.append(p + f"ports[{k}] 不是对象")
                    continue
                pn = str(port.get("name") or "").strip()
                if not pn:
                    bad.append(p + f"ports[{k}] 缺 name")
                elif pn in seen:
                    bad.append(p + f"端口名重复 {pn}")
                seen.add(pn)
                if not str(port.get("pin") or "").strip():
                    bad.append(p + f"端口 {pn or '?'} 缺 pin")
                f = port.get("formula")
                if not isinstance(f, dict):
                    bad.append(p + f"端口 {pn or '?'} 缺 formula")
                else:
                    for key in ("x_end_um", "width_um", "gap_um",
                                "orientation"):
                        if key not in f:
                            bad.append(p + f"端口 {pn or '?'} formula 缺 {key}")

    feats = decl.get("features")
    if feats is not None:
        if not isinstance(feats, list):
            bad.append(p + "features 须是列表")
        else:
            for k, feat in enumerate(feats):
                if not isinstance(feat, dict):
                    bad.append(p + f"features[{k}] 不是对象")
                    continue
                if not feat.get("class"):
                    bad.append(p + f"features[{k}] 缺 class")
                if not _finite_xy(feat.get("xy")):
                    bad.append(p + f"features[{k}] xy 须是两个有限数")

    keepouts = decl.get("keepouts")
    if keepouts is not None:
        if not isinstance(keepouts, list):
            bad.append(p + "keepouts 须是列表")
        else:
            for k, ko in enumerate(keepouts):
                if not isinstance(ko, dict):
                    bad.append(p + f"keepouts[{k}] 不是对象")
                    continue
                for key in ("x0_um", "x1_um"):
                    if not _is_number(ko.get(key)):
                        bad.append(p + f"keepouts[{k}].{key} 须是数值")

    spans = decl.get("bridge_spans")
    if spans is not None:
        if not isinstance(spans, list):
            bad.append(p + "bridge_spans 须是列表")
        else:
            for k, span in enumerate(spans):
                if not isinstance(span, dict):
                    bad.append(p + f"bridge_spans[{k}] 不是对象")
                    continue
                primitive = span.get("primitive", span.get("kind"))
                if primitive not in ("bus", "stub", "resonator"):
                    bad.append(p + f"bridge_spans[{k}] 缺 primitive"
                                  "（bus/stub/resonator）")
                if not span.get("size_key"):
                    bad.append(p + f"bridge_spans[{k}] 缺 size_key")

    sizes = decl.get("bridge_sizes")
    if sizes is not None and not isinstance(sizes, dict):
        bad.append(p + "bridge_sizes 须是对象")

    conns = decl.get("connections")
    if conns is not None:
        if not isinstance(conns, list):
            bad.append(p + "connections 须是列表")
        else:
            for k, c in enumerate(conns):
                if not isinstance(c, dict):
                    bad.append(p + f"connections[{k}] 不是对象")
                    continue
                for key in ("from", "to", "rule"):
                    if not str(c.get(key) or "").strip():
                        bad.append(p + f"connections[{k}] 缺 {key}")
                for key in ("from", "to"):
                    owner = str(c.get(key) or "").split(".", 1)[0]
                    if (strict and instance_names is not None
                            and owner and owner not in instance_names):
                        bad.append(p + f"connections[{k}].{key} 指向未知实例 "
                                       f"{owner!r}")

    for key in ("merge", "fillet"):
        val = decl.get(key)
        if val is not None and not isinstance(val, list):
            bad.append(p + f"{key} 须是列表")

    replica = decl.get("replica")
    if replica is not None:
        if not isinstance(replica, dict):
            bad.append(p + "replica 须是对象或 null")
        elif replica.get("axis") not in VALID_REPLICA_AXES:
            bad.append(p + f"replica.axis 须为 {sorted(VALID_REPLICA_AXES)}")

    plan = decl.get("chip_plan")
    if plan is not None and not isinstance(plan, dict):
        bad.append(p + "chip_plan 须是对象或 null")

    extra = decl.get("extra")
    if extra is not None and not isinstance(extra, dict):
        bad.append(p + "extra 须是对象")
    return bad


def check_declarations(declarations: dict[str, dict], *,
                       strict: bool = False,
                       instance_names: set[str] | None = None,
                       design_meta: dict | None = None,
                       known_members: set[str] | None = None) -> list[str]:
    """检查实例声明；返回带实例名和字段名的错误列表。

    同单元 ``slot`` 唯一；strict 模式下要求 v2 必填字段齐全。旧
    ``{"kind", "unit"}`` 声明在非 strict 模式仍然合法。
    """
    bad: list[str] = []
    if not declarations:
        return bad
    if instance_names is None:
        instance_names = set(declarations)
    seen: dict[tuple, str] = {}
    normalized: dict[str, dict] = {}
    for name, raw in declarations.items():
        if strict:
            if not isinstance(raw, dict) or "schema" not in raw:
                bad.append(f"{name}: v2 声明缺 schema")
            for key in REQUIRED_V2:
                if not isinstance(raw, dict) or key not in raw:
                    bad.append(f"{name}: v2 声明缺 {key}")
        decl = normalize(raw, name)
        if decl is None:
            continue
        normalized[name] = decl
        bad.extend(_check_one(name, decl, strict, instance_names))
        unit = decl.get("unit")
        slot = decl.get("slot")
        if slot is not None:
            key = (unit, str(slot))
            if key in seen:
                bad.append(f"{name}: slot {slot!r} 在 unit={unit} 重复"
                           f"（已用于 {seen[key]}）")
            else:
                seen[key] = name
    if strict:
        hosts = [name for name, decl in normalized.items()
                 if decl.get("role") == "bus_host"]
        if len(hosts) != 1:
            bad.append(f"须恰好声明一个 role=bus_host（锚点），实际 {len(hosts)} 个"
                       + (f"：{hosts}" if hosts else ""))
    if design_meta:
        bad.extend(_check_design_meta(design_meta, instance_names, normalized,
                                      known_members))
    return bad


def _check_design_meta(meta: dict, instance_names: set[str],
                       declarations: dict[str, dict],
                       known_members: set[str] | None = None) -> list[str]:
    """设计级拓扑：feature_order / merge_groups / fillet_classes / chips。"""
    bad: list[str] = []
    known_fillet = {str(c) for c in meta.get("fillet_classes") or []}
    known_fillet |= {
        str(item.get("class")) for item in meta.get("fillet") or []
        if isinstance(item, dict) and item.get("class")}
    groups = meta.get("merge_groups")
    if groups is not None:
        if not isinstance(groups, list):
            bad.append("design: merge_groups 须是列表")
        else:
            for k, g in enumerate(groups):
                if not isinstance(g, dict):
                    bad.append(f"design: merge_groups[{k}] 不是对象")
                    continue
                if not g.get("name"):
                    bad.append(f"design: merge_groups[{k}] 缺 name")
                for key in ("members", "order", "joins"):
                    val = g.get(key)
                    if val is not None and not isinstance(val, list):
                        bad.append(f"design: merge_groups[{k}].{key} 须是列表")
                for kk, join in enumerate(g.get("joins") or []):
                    if not isinstance(join, dict):
                        bad.append(f"design: merge_groups[{k}].joins[{kk}] 不是对象")
                        continue
                    blank = str(join.get("blank") or "").strip()
                    if not blank:
                        bad.append(f"design: merge_groups[{k}].joins[{kk}] 缺 blank")
                    elif not _known_member(blank, instance_names, known_members):
                        bad.append(f"design: merge_groups[{k}].joins[{kk}] "
                                   f"blank {blank!r} 悬空")
                    tools = join.get("tools")
                    if not isinstance(tools, list) or not tools:
                        bad.append(f"design: merge_groups[{k}].joins[{kk}] 缺 tools")
                    elif known_members is not None:
                        for tool in tools:
                            if not _known_member(str(tool), instance_names,
                                                 known_members):
                                bad.append(f"design: merge_groups[{k}].joins[{kk}] "
                                           f"tool {tool!r} 悬空")
    order = meta.get("feature_order")
    if order is not None and not isinstance(order, list):
        bad.append("design: feature_order 须是列表")
    chips = meta.get("chips")
    if chips is not None and not isinstance(chips, dict):
        bad.append("design: chips 须是对象")
    if known_fillet:
        for name, decl in declarations.items():
            for k, item in enumerate(decl.get("fillet") or []):
                cls = (item.get("class") if isinstance(item, dict)
                       else str(item))
                if cls not in known_fillet:
                    bad.append(f"{name}: fillet[{k}] class {cls!r} 悬空"
                               "（不在 design.fillet_classes）")
    return bad


def _known_member(name: str, instance_names: set[str],
                  known_members: set[str] | None = None) -> bool:
    """合并成员可以是实例名、``<实例>.<行>``、总线或 ``ground_*``。"""
    if not name:
        return False
    if name.startswith("ground_") or name in ("bus", "bus_pf"):
        return True
    if known_members is not None and name in known_members:
        return True
    owner = name.split(".", 1)[0]
    return owner in instance_names
