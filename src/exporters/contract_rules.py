# -*- coding: utf-8 -*-
"""机器可读的网表合同规则清单（合同 v2 的 P1）。

历史文档里有 16/19/20 三个导出口径和 8/10/12 三个渲染口径，数字本身
不是合同，规则才是。本模块只存 **规则元数据**；每个 ``id`` 对应的
检查函数由实现模块提供：

- 导出端：``exporters.netlist.EXPORT_CHECKS``；
- 渲染端：``out.build_hfss.RENDER_CHECKS``（单文件拷贝到建模机，不能
  import 本模块，所以那边维护同 ID 的一份清单，由
  ``tests/test_contract_registry.py`` 对照）。

``check`` 是短标识，不是可调用对象，方便文档、测试和评审引用同一条
规则而不依赖 Python 实现。默认导出（``version: 1``）的字节不受本模块
影响：它只描述已有行为。

文档生成：``render_markdown(scope)`` 输出 Markdown 表格；测试从本清单
读取 ID，不再写死 16/19/20。
"""
from __future__ import annotations

from dataclasses import dataclass

SCOPES = ("export", "render")


@dataclass(frozen=True)
class Rule:
    """一条合同规则；``default_bytes_impact`` 说明对默认网表的影响。"""

    id: str
    scope: str
    check: str
    message: str
    default_bytes_impact: str = "none"


def _r(rid: str, scope: str, check: str, message: str,
       impact: str = "none") -> Rule:
    return Rule(rid, scope, check, message, impact)


#: 导出合同（E01–E20）。``check`` 与 ``exporters.netlist.EXPORT_CHECKS`` 的键一致。
EXPORT_RULES: tuple[Rule, ...] = (
    _r("E01", "export", "netlist_is_object", "网表不是对象"),
    _r("E02", "export", "format", "缺 format=qaotu-netlist"),
    _r("E03", "export", "splice_present", "拼接声明必须与段写在同一份文件"),
    _r("E04", "export", "instances_present", "缺段与实例"),
    _r("E05", "export", "connections_present", "缺连接"),
    _r("E06", "export", "bridges_present", "缺种子桥"),
    _r("E07", "export", "units_length", "单位未标注为 um"),
    _r("E08", "export", "no_top_fillet_targets",
       "不得把绝对 fillet_targets 当作合同"),
    _r("E09", "export", "no_chip_fillet_targets", "<chip> 含绝对 fillet_targets"),
    _r("E10", "export", "no_modeling_steps", "网表含建模步骤列表"),
    _r("E11", "export", "stub_and_bus_visible", "不能只交付已并好的 bus_pf"),
    _r("E12", "export", "fillet_classes_declared", "缺倒角特征类"),
    _r("E13", "export", "bridges_shape", "桥必须以种子+座数结构表达"),
    _r("E14", "export", "chips_or_derived", "缺芯片与派生参数"),
    _r("E15", "export", "segment_sheets", "<name>: 构造段实例缺 sheets"),
    _r("E16", "export", "ports", "缺端口 / 端口公式"),
    _r("E17", "export", "feature_classes", "features class 未声明"),
    _r("E18", "export", "feature_xy", "features xy/chip 非法"),
    _r("E19", "export", "merged_etches", "merged_etches 结构非法"),
    _r("E20", "export", "replica_groups", "replica_groups 结构非法"),
)

#: 渲染合同（R01–R13）。渲染端故意比导出端宽松，只拦建模机上会崩的硬伤。
RENDER_RULES: tuple[Rule, ...] = (
    _r("R01", "render", "format_or_splice", "not a qaotu netlist"),
    _r("R02", "render", "instances_present", "missing instances"),
    _r("R03", "render", "splice_present", "missing splice declaration"),
    _r("R04", "render", "ports_present", "missing ports"),
    _r("R05", "render", "bus_host_role", "missing bus_host instance"),
    _r("R06", "render", "no_fillet_targets", "absolute fillet_targets ..."),
    _r("R07", "render", "units_length", "units.length must be um"),
    _r("R08", "render", "segment_sheets", "<name>: ... 实例缺 sheets"),
    _r("R09", "render", "port_formulas", "port needs a formula, not only a baked quad"),
    _r("R10", "render", "features_shape", "features[..] ..."),
    _r("R11", "render", "bridges_shape", "bridges must be an object"),
    _r("R12", "render", "replica_groups", "replica_groups ..."),
    _r("R13", "render", "chips_or_derived", "missing chips / derived"),
)

ALL_RULES: tuple[Rule, ...] = EXPORT_RULES + RENDER_RULES


def rules_for(scope: str) -> tuple[Rule, ...]:
    """按范围取规则；未知范围报错，避免悄悄少跑一组。"""
    if scope == "export":
        return EXPORT_RULES
    if scope == "render":
        return RENDER_RULES
    raise ValueError(f"未知合同范围 {scope!r}，只允许 {SCOPES}")


def rule_ids(scope: str) -> tuple[str, ...]:
    return tuple(r.id for r in rules_for(scope))


def render_markdown(scope: str) -> str:
    """把规则清单渲染成 Markdown 表；文档与测试共用一份来源。"""
    rows = ["| ID | 检查 | 失败信息（摘要） | 默认字节影响 |",
            "|:--|:--|:--|:--|"]
    for r in rules_for(scope):
        rows.append(f"| {r.id} | `{r.check}` | {r.message} | "
                    f"{r.default_bytes_impact} |")
    return "\n".join(rows)
