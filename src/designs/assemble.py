# -*- coding: utf-8 -*-
"""designs/assemble.py —— n 比特 PF 阵列的 QM 装配。

只做"把器件拼起来"，不含导出/建模逻辑：

* 每个单元 = MeanderHanger + Cbit + FlipUnit + QubitMoat
* 所有谐振器挂在同一条 PurcellFilter 总线上
* 阵列间距以 **Q 盘圆心**（``FlipUnit.pos_x``）为基准，相邻 = ``unit_pitch``
* 每个谐振器的 ``coupling_length`` 独立
* PF 的 ``L_bus`` 按所有耦合段自动放大

不再依赖 ``build_design`` / ``BusLine``：u0 直接由 MeanderHanger 创建。
"""

from __future__ import annotations

import numpy as np

from qiskit_metal.designs import DesignFlipChip
from ..qlibrary.cbit import Cbit
from ..qlibrary.flip_q import FlipUnit
from ..qlibrary.hanger_resonator import MeanderHanger
from ..qlibrary.purcell_filter import PurcellFilter
from ..qlibrary.qubit_moat import QubitMoat

from .. import spec
from ..toolbox_python.constants import BASE_CHIP, FLIP_CHIP, FLIP_GAP, SUBSTRATE_THICKNESS
from ..toolbox_metal.design_resonator import freq_for_length
from ..toolbox_metal.frame_transform import FrameTransform
from ..toolbox_metal.place_by_pin import place_by_pin
from ..toolbox_metal.resonator_tools import (_tune_resonator, _tune_resonator_length,
                                  mirror_component_x)

MIN_PITCH_UM = 1500.0        # 单元占用 ≈1.41 mm，留 90 µm 余量
CBIT_OPTS = dict(r_pad="55um", gap="5um", feed_width="10um", chip=BASE_CHIP)

# 调用方不传 anchor_* 时，用 spec.py 的值（而不是 None = 关闭）。
_USE_SPEC = object()


def _declare(comp, kind: str, unit: int | None) -> None:
    """把组件在网表里的角色声明到 ``metadata``。

    内置五类预填完整声明（schema=1）；默认导出仍走 v1，不序列化声明。
    新器件在装配层写 ``schema: 2``，导出/渲染只读声明，不按 kind 或
    组件名分支。
    """
    from ..exporters.declarations import builtin_declaration
    comp.metadata["qaotu"] = builtin_declaration(kind, unit)


def _declare_design(design, *, schema: int = 1) -> None:
    """设计级拓扑声明：特征顺序、倒角类、芯片裁切。

    内置设计的倒角类与旧导出逐项一致；默认网表不序列化本块，v2 才在
    ``declarations`` 里体现。新器件可覆盖或追加。
    """
    r = spec.POST_SPLICE_FILLET_UM

    def _cls(name, order, per, count, after="unite_ground", method=None):
        item = {"class": name, "radius_um": r, "after": after,
                "per": per, "count_per": count, "order": order}
        if method:
            item["method"] = method
        return item

    design.metadata["qaotu"] = {
        "schema": schema,
        "feature_order": ["resonator", "cbit", "purcell_filter"],
        "fillet": [
            _cls("res_shorted_end_ground", 0, "unit", 2),
            _cls("cbit_gap_CD", 1, "unit", 2),
            _cls("cbit_bar_circle_concave", 2, "unit", 4),
            _cls("tip_23deg", 3, "unit", 1),
            _cls("stub_tip_ground", 4, "stub", 2),
            _cls("stub_tip_metal", 5, "stub", 2),
            _cls("stub_base_gap_CD", 6, "stub", 2),
            _cls("pf_metal_AB", 7, "stub", 2,
                 method="aedt_feature_edge"),
        ],
        "chips": {"q_trim_inset_um": 200.0},
    }


def _declare_ports(comp, design, pins) -> None:
    """把端口公式声明到 ``metadata["qaotu"]["ports"]``（数值，µm）。

    公式在装配层按组件选项算一次；导出端原样序列化，渲染端按所属实例帧
    解析成 quad / 积分线。重建组件后须重新调用，避免沿用旧公式。
    """
    u = 1e3
    lb = float(design.parse_value(comp.options.L_bus)) * u
    le = float(design.parse_value(comp.options.L_ext)) * u
    w = float(design.parse_value(comp.options.w)) * u
    gb = float(design.parse_value(comp.options.gap_bus)) * u
    ports = []
    for _owner, tag, z0 in pins:
        sign = -1 if tag == "p1" else 1
        ports.append({
            "name": f"Port_{comp.name}_{tag}",
            "pin": tag,
            "z0_ohm": float(z0),
            "formula": {
                "x_end_um": sign * (lb / 2.0 + le),
                "y_um": 0.0,
                "width_um": w,
                "gap_um": gb,
                "orientation": sign,
            },
        })
    comp.metadata["qaotu"]["ports"] = ports


def _set_frame(comp, transform: FrameTransform) -> None:
    """把实例级 frame transform 写进声明；默认导出不序列化，仅导出端消费。"""
    meta = comp.metadata.setdefault("qaotu", {})
    meta["frame"] = transform.to_meta()


def _world_bbox_x_um(design, name: str) -> float:
    """组件世界几何包围盒中心的 x（µm）；与旧 ``mirror_component_x`` 同一口径。"""
    comp = design.components[name]
    xs = []
    for _kind, df in design.qgeometry.tables.items():
        if not len(df):
            continue
        mask = df["component"] == comp.id
        for geom in df.loc[mask, "geometry"]:
            xs.extend([geom.bounds[0], geom.bounds[2]])
    if not xs:
        raise ValueError(f"{name}: 没有几何，无法确定镜像轴")
    return 0.5 * (min(xs) + max(xs)) * 1e3


def _resolve_unit_mirror(n_units: int, unit_mirror, mirror_units,
                         mirror) -> set[int]:
    """把 opt-in 镜像参数归一成要整单元镜像的编号集合。

    ``unit_mirror=None``（默认）关闭；``"x"`` 开启，``mirror_units`` 选单元
    （缺省全部）。``mirror='legacy'`` 与整单元镜像重叠时报错，避免二次镜像。
    """
    if unit_mirror is _USE_SPEC:
        unit_mirror = getattr(spec, "UNIT_MIRROR", None)
    if mirror_units is _USE_SPEC:
        mirror_units = getattr(spec, "MIRROR_UNITS", None)
    if unit_mirror is None:
        if mirror_units:
            raise ValueError("mirror_units 需要同时给 unit_mirror='x'")
        return set()
    if unit_mirror != "x":
        raise ValueError(f"unit_mirror 只支持 None 或 'x'，实际 {unit_mirror!r}")
    if mirror_units is None:
        units = set(range(n_units))
    else:
        units = set()
        for raw in mirror_units:
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise ValueError(f"mirror_units 须是整数编号，实际 {raw!r}")
            if not 0 <= raw < n_units:
                raise ValueError(
                    f"mirror_units 含越界单元 {raw}（有效 0..{n_units - 1}）")
            units.add(raw)
    if mirror == "legacy" and units:
        raise ValueError(
            "mirror='legacy' 与 unit_mirror 重叠会二次镜像；"
            "请用 mirror=True（通用路径）或 mirror=False")
    return units


def fit_chips(design, margin: str = "0.4mm", gap: str = "0.15mm",
              min_size: str = "2.0mm", square: bool = False) -> dict:
    """让每片芯片的尺寸/中心跟着内容走。

    尺寸 = 该芯片上所有几何的包围盒 + 两侧 margin；Q_chip 还要覆盖 C_chip 的范围
    （否则倒装层比基片小、边缘露空）。返回 {chip: (cx, cy, sx, sy)}。
    """
    from shapely.ops import unary_union as _uu

    m = float(design.parse_value(margin))
    g = float(design.parse_value(gap))
    mn = float(design.parse_value(min_size))

    per = {}
    for chip in design.chips:
        geoms = []
        for kind, df in design.qgeometry.tables.items():
            if not len(df):
                continue
            for _, run in df.iterrows():
                if str(design._components[int(run["component"])].options.chip) != chip:
                    continue
                geoms.append(run.geometry)
        if geoms:
            b = _uu(geoms).bounds
            per[chip] = [b[0], b[1], b[2], b[3]]
        else:
            per[chip] = [0.0, 0.0, 0.0, 0.0]

    # Flip 层：范围至少覆盖 base 层（+gap），保证两片对齐
    base_chips = [c for c in per if c != FLIP_CHIP]
    if FLIP_CHIP in per and base_chips:
        ax0 = min(per[c][0] for c in base_chips) - g
        ay0 = min(per[c][1] for c in base_chips) - g
        ax1 = max(per[c][2] for c in base_chips) + g
        ay1 = max(per[c][3] for c in base_chips) + g
        per[FLIP_CHIP] = [min(per[FLIP_CHIP][0], ax0), min(per[FLIP_CHIP][1], ay0),
                          max(per[FLIP_CHIP][2], ax1), max(per[FLIP_CHIP][3], ay1)]

    out = {}
    for chip, (x0, y0, x1, y1) in per.items():
        size = design.chips[chip]["size"]
        cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        sx, sy = max((x1 - x0) + 2 * m, mn), max((y1 - y0) + 2 * m, mn)
        if square:
            sx = sy = max(sx, sy)
        size["center_x"] = f"{cx:.6f}mm"
        size["center_y"] = f"{cy:.6f}mm"
        size["size_x"] = f"{sx:.6f}mm"
        size["size_y"] = f"{sy:.6f}mm"
        out[chip] = (cx, cy, sx, sy)
        print(f"[chip] {chip:8s} 中心({cx * 1e3:7.0f},{cy * 1e3:7.0f}) µm  "
              f"尺寸 {sx * 1e3:7.0f} × {sy * 1e3:7.0f} µm")
    return out


def build_array(n_units: int | None = None,
                unit_pitch: str | None = None,
                freqs=None,
                coupling_lengths=None,
                res_lengths=None,
                bus_width: str | None = None,
                bus_gap: str | None = None,
                gap: str = FLIP_GAP,
                flip_rotation: float = 540.0,
                mirror: bool | str = True,
                unit_mirror=_USE_SPEC,
                mirror_units=_USE_SPEC,
                pf_opts: dict | None = None,
                pf_l_bus: str | None = None,
                res_length_shorten: str | None = None,
                res_end_extension: str | None = None,
                anchor_unit=_USE_SPEC,
                anchor_gap=_USE_SPEC) -> DesignFlipChip:
    """建 N 个比特的 PF 阵列，返回 ``DesignFlipChip``。

    无参调用按 ``spec`` 组装默认阵列（UNITS / PITCH / PF_OPTS 等）。
    ``anchor_unit`` / ``anchor_gap``：阵列定位基准。默认读 ``spec.py`` 的
    ``PF_FIRST_UNIT`` / ``PF_FIRST_TURN_GAP``；都为 ``None`` 时沿用
    “最后一颗 + ``PF_LAST_TURN_GAP``” 的旧规则。显式传 ``None`` 可关闭
    spec 里的基准设置。

    ``mirror``：旧 FlipUnit 镜像。``True``（默认）把意图写进声明，
    由导出端通用 frame transform 应用（默认网表逐字节不变）；
    ``"legacy"`` 直接调用旧 ``mirror_component_x``（兼容开关）。

    ``unit_mirror`` / ``mirror_units``：新 opt-in 整单元镜像。默认关闭；
    ``unit_mirror="x"`` 把选定单元的所有成员（谐振器 / Cbit / FlipUnit /
    Moat）作为一个刚体关于该单元 Q 圆心竖线镜像，``mirror_units`` 给编号
    列表（缺省全部）。默认值读 ``spec.UNIT_MIRROR`` / ``spec.MIRROR_UNITS``。
    """
    if n_units is None:
        n_units = int(spec.UNITS)
    if unit_pitch is None:
        unit_pitch = spec.PITCH
    if bus_width is None:
        bus_width = spec.BUS_WIDTH
    if bus_gap is None:
        bus_gap = spec.BUS_GAP
    if pf_opts is None:
        pf_opts = dict(spec.PF_OPTS)
    if pf_l_bus is None:
        pf_l_bus = pf_opts.get("L_bus", getattr(spec, "PF_L_BUS", "30000um"))
    if res_length_shorten is None:
        res_length_shorten = spec.RES_LENGTH_SHORTEN
    if res_end_extension is None:
        res_end_extension = spec.RES_END_EXTENSION
    if res_lengths is None and freqs is None:
        _spec_lens = list(getattr(spec, "RES_LENGTHS", []) or [])
        if len(_spec_lens) == n_units:
            res_lengths = _spec_lens
    if coupling_lengths is None:
        _spec_cl = list(getattr(spec, "COUPLING_LENGTHS", []) or [])
        if len(_spec_cl) == n_units:
            coupling_lengths = _spec_cl
    if n_units < 1:
        raise ValueError("n_units 至少为 1")
    if mirror not in (True, False, "legacy"):
        raise ValueError(f"mirror 须为 True/False/'legacy'，实际 {mirror!r}")
    _mirror_set = _resolve_unit_mirror(n_units, unit_mirror, mirror_units,
                                       mirror)

    design = DesignFlipChip({}, overwrite_enabled=True)
    _declare_design(design)
    # Metal 默认 size_z 是 ±280 µm；这里改成与既有 HFSS 一致的 500 µm。
    design.chips[BASE_CHIP]["size"]["size_z"] = f"-{SUBSTRATE_THICKNESS}"
    design.chips[FLIP_CHIP]["size"]["size_z"] = SUBSTRATE_THICKNESS
    design.chips[FLIP_CHIP]["size"]["center_z"] = gap
    design.chips[FLIP_CHIP]["size"]["size_x"] = "8mm"
    design.chips[FLIP_CHIP]["size"]["size_y"] = "8mm"

    pitch = float(design.parse_value(unit_pitch))
    if pitch * 1e3 < MIN_PITCH_UM:
        raise ValueError(f"unit_pitch = {pitch * 1e3:.0f} µm 太小，"
                         f"单元占用约 1410 µm，建议 ≥ {MIN_PITCH_UM:.0f} µm")

    # 两种驱动方式二选一：
    #   给了 res_lengths → 直接按每单元腔长调（优化用这个）
    #   否则             → 按目标频率调（兼容旧调用）
    if res_lengths is not None:
        res_lengths = list(res_lengths)
        if len(res_lengths) != n_units:
            raise ValueError(
                f"res_lengths 给了 {len(res_lengths)} 个，但 n_units = {n_units}")
        freqs = None
    else:
        if freqs is None:
            freqs = list(np.linspace(7.0, 7.4, n_units)) if n_units > 1 else [7.2]
        freqs = list(freqs)
        if len(freqs) != n_units:
            raise ValueError(f"freqs 给了 {len(freqs)} 个，但 n_units = {n_units}")

    if coupling_lengths is None:
        coupling_lengths = [None] * n_units
    coupling_lengths = list(coupling_lengths)
    if len(coupling_lengths) != n_units:
        raise ValueError(
            f"coupling_lengths 给了 {len(coupling_lengths)} 个，但 n_units = {n_units}")

    # 单比特保持原布局（耦合段中心对准 PF 的 x=0）；多比特以 Q 盘圆心对称展开
    _symmetric = n_units > 1
    targets = ([(i - 0.5 * (n_units - 1)) * pitch for i in range(n_units)]
               if _symmetric else [None])

    base_opts = None
    for i in range(n_units):
        name = f"u{i}_res"
        if i == 0:
            res = MeanderHanger(
                design, name,
                options=dict(
                    trace_width=bus_width, trace_gap=bus_gap,
                    bus_width=bus_width, bus_gap=bus_gap,
                    pin_overlap="0um", chip=BASE_CHIP,
                    pos_x="0mm", pos_y="0mm",
                ),
            )
            base_opts = dict(res.options)
        else:
            res = MeanderHanger(design, name, options=dict(base_opts))
        _declare(res, "meander_hanger", i)

        # 每单元独立的耦合段长度：必须在 _tune_resonator 之前设置
        if coupling_lengths[i] is not None:
            _cl_i = coupling_lengths[i]
            res.options["coupling_length"] = (
                _cl_i if isinstance(_cl_i, str) else f"{_cl_i}um")
            print(f"[cl] u{i}: coupling_length = "
                  f"{float(design.parse_value(res.options['coupling_length'])) * 1e3:.1f} µm")

        res.options["pos_y"] = "0mm"
        if _symmetric:
            _x0 = targets[i]
        else:
            _cl0 = float(design.parse_value(res.options["coupling_length"]))
            _x0 = -0.5 * _cl0
        res.options["pos_x"] = f"{_x0:.9f}mm"

        for k in ("bus_width", "trace_width"):
            res.options[k] = bus_width
        for k in ("bus_gap", "trace_gap", "coupling_gap"):
            res.options[k] = bus_gap
        # 臂间距 / 转弯倒角 / 第一转弯间距全部来自 spec
        res.options["pitch"] = spec.RES_PITCH
        res.options["fillet"] = spec.TURN_FILLET
        res.options["first_turn_gap"] = spec.FIRST_TURN_GAP
        res.options["pin_overlap"] = "0um"
        res.options["gap_fillet"] = "0um"
        # 调腔目标已经减过末段 500 µm；组件默认 last_arm_extra=500，
        # 调腔时必须先关掉，否则最终腔长会短 500 µm。
        res.options["last_arm_extra"] = "0um"
        res.rebuild()

        # ① 定臂长（优先按腔长；否则按目标频率）② 末段加长回 λ/4
        _n_arms = int(float(res.options.n_arms))
        if res_lengths is not None:
            _tune_resonator_length(design, res_lengths[i], _n_arms,
                                   extra_ext=res_length_shorten, comp_name=name)
        else:
            _tune_resonator(design, freqs[i], _n_arms,
                            extra_ext=res_length_shorten, comp_name=name)
        if res_end_extension:
            res.options["last_arm_extra"] = res_end_extension
            res.rebuild()

        _L_mm = float(res.centerline_length)
        _f_eq = freq_for_length(_L_mm * 1e-3)
        _f_txt = f"{_f_eq:.4f} GHz"
        if res_lengths is None:
            _f_txt += f"（目标 {freqs[i]:.4f}）"
        print(f"[unit] u{i}: 腔长 L={_L_mm:.6f} mm  等效 f={_f_txt}  "
              f"耦合长度 cl="
              f"{float(design.parse_value(res.options['coupling_length'])) * 1e3:.1f} µm")

        # ③ Cbit 落在该谐振器的 end 引脚
        r_pad = design.parse_value("55um")
        cbit, _th, _t = place_by_pin(
            design, Cbit, f"u{i}_cbit", res, "end", "feed", dict(CBIT_OPTS),
            offset=0.0, anchor_local=(0.0, -r_pad))
        _declare(cbit, "cbit", i)

        # 中心线对齐：place_by_pin 用引脚 middle，金属末端用中心线，差 ~0.8 µm
        _tr = [g for _, rg in res.qgeometry_table("poly").iterrows()
               if not rg["subtract"] for g in [rg.geometry]][0]
        _ys = np.array([p[1] for p in _tr.exterior.coords])
        _xs = np.array([p[0] for p in _tr.exterior.coords])
        _end = _ys[np.abs(_xs - _xs.max()) < 1e-3]
        _y_metal = 0.5 * (float(_end.min()) + float(_end.max()))
        _cm = [g for _, rg in cbit.qgeometry_table("poly").iterrows()
               if not rg["subtract"] for g in [rg.geometry]][0]
        _cxs = np.array([p[0] for p in _cm.exterior.coords])
        _cys = np.array([p[1] for p in _cm.exterior.coords])
        _cend = _cys[np.abs(_cxs - _cxs.min()) < 1e-9]
        _y_pin_cbit = float(cbit.pins["feed"]["middle"][1])
        _dy = _y_metal - _y_pin_cbit
        print(f"[align] u{i}: 谐振器端面 {_y_metal * 1e3:.3f} µm, "
              f"Cbit 引脚 {_y_pin_cbit * 1e3:.3f} µm → 修正 {_dy * 1e3:+.3f} µm")
        if abs(_dy) > 1e-7:
            _py = float(design.parse_value(cbit.options.pos_y)) + _dy
            cbit.options.pos_y = f"{_py:.9f}mm"
            cbit.rebuild()

        # ④ FlipUnit：中心 = 两臂 pin 中点，朝向 = 臂法向 − 225°
        arm_l = cbit.pins["arm_left"]
        a = np.asarray(arm_l["middle"], dtype=float)
        b = np.asarray(cbit.pins["arm_right"]["middle"], dtype=float)
        center = 0.5 * (a + b)
        ang = float(np.degrees(np.arctan2(arm_l["normal"][1], arm_l["normal"][0])))
        unit = FlipUnit(design, f"u{i}_unit", options=dict(
            pos_x=f"{center[0]:.6f}mm", pos_y=f"{center[1]:.6f}mm",
            orientation=ang - 180.0 - 45.0 + float(flip_rotation),
            chip=FLIP_CHIP))
        _declare(unit, "flip_unit", i)

        # ⑤ Moat 跟随 FlipUnit：半径 = JJ 枝节末端 + clearance（不再用耦合器外径）
        _moat_r = float(unit.jj_outer_radius) + float(
            design.parse_value(spec.MOAT_CLEARANCE))
        moat = QubitMoat(design, f"u{i}_moat", options=dict(
            radius=f"{_moat_r * 1000.0:.4f}um",
            chip=FLIP_CHIP,
            pos_x=unit.options.pos_x, pos_y=unit.options.pos_y,
            orientation=unit.options.orientation))
        _declare(moat, "qubit_moat", i)
        print(f"[moat] u{i}: JJ 枝节 {float(unit.jj_outer_radius) * 1e3:.1f} µm "
              f"+ {float(design.parse_value(spec.MOAT_CLEARANCE)) * 1e3:.1f} µm "
              f"→ R={_moat_r * 1e3:.1f} µm")

        # ⑥ 间距基准 = Q 盘圆心；整条链刚体平移
        if _symmetric:
            _cx = float(design.parse_value(unit.options["pos_x"]))
            _dx = targets[i] - _cx
            if abs(_dx) > 1e-9:
                for _nm in (name, f"u{i}_cbit", f"u{i}_unit", f"u{i}_moat"):
                    _c = design.components[_nm]
                    _x = float(design.parse_value(_c.options["pos_x"])) + _dx
                    _c.options["pos_x"] = f"{_x:.9f}mm"
                    _c.rebuild()
            _cx2 = float(design.parse_value(unit.options["pos_x"]))
            print(f"[pitch] u{i}: Q 圆心 x={_cx2 * 1e3:9.3f} µm  "
                  f"目标 {targets[i] * 1e3:9.3f}  误差 {(_cx2 - targets[i]) * 1e3:+.4f} µm")
            if abs(_cx2 - targets[i]) > 1e-6:
                raise RuntimeError(
                    f"u{i}: 圆心修正失败，残差 {(_cx2 - targets[i]) * 1e3:.6f} µm")

    # ---------------------------------------------------------------- PF
    _pfkw = dict(pf_opts or {})
    # 兼容旧写法：L_stub → L1..L4
    if "L_stub" in _pfkw:
        _ls = _pfkw.pop("L_stub")
        for _k in ("L1", "L2", "L3", "L4"):
            _pfkw.setdefault(_k, _ls)

    # L_bus 是显式参数，不再按阵列自动放大
    _lbus_final = float(design.parse_value(_pfkw.get("L_bus", pf_l_bus)))
    _pfkw["L_bus"] = f"{_lbus_final * 1e3:.1f}um"

    # ---- 阵列整体平移：基准比特的第一转弯到最近支节 = 指定间距 ----
    # PF 固定在 x=0，支节接点在 ±L_bus/2。默认基准是最后一颗（旧规则）；
    # 指定 PF_FIRST_UNIT 后，L_bus 仍固定，另一端间距由几何自然得到。
    if anchor_unit is _USE_SPEC:
        anchor_unit = getattr(spec, "PF_FIRST_UNIT", None)
    if anchor_gap is _USE_SPEC:
        anchor_gap = getattr(spec, "PF_FIRST_TURN_GAP", None)
    if (anchor_unit is None) != (anchor_gap is None):
        raise ValueError("anchor_unit 和 anchor_gap 必须同时给，或同时为 None")

    _half_bus = 0.5 * _lbus_final

    def _turn_x(i: int) -> float:
        _r = design.components[f"u{i}_res"]
        return (float(design.parse_value(_r.options["pos_x"]))
                + 0.5 * float(design.parse_value(
                    _r.options["coupling_length"])))

    if anchor_unit is None:
        _anchor_unit = n_units - 1
        _anchor_gap_txt = spec.PF_LAST_TURN_GAP
        _anchor_source = "PF_LAST_TURN_GAP"
    else:
        _anchor_unit = int(anchor_unit)
        if not 0 <= _anchor_unit < n_units:
            raise ValueError(
                f"基准比特 u{_anchor_unit} 超出范围 0..{n_units - 1}")
        _anchor_gap_txt = anchor_gap
        _anchor_source = "PF_FIRST_TURN_GAP"

    _gap_anchor = float(design.parse_value(_anchor_gap_txt))
    if not 0.0 < _gap_anchor < _half_bus:
        raise ValueError(
            f"基准比特到最近支节的间距 {_gap_anchor * 1e3:.1f} µm "
            f"必须在 (0, L_bus/2 = {_half_bus * 1e3:.1f} µm) 内")

    _x_turn_anchor = _turn_x(_anchor_unit)
    _side = 1.0 if _x_turn_anchor >= 0 else -1.0
    _shift = _side * (_half_bus - _gap_anchor) - _x_turn_anchor
    if abs(_shift) > 1e-12:
        for i in range(n_units):
            for _nm in (f"u{i}_res", f"u{i}_cbit", f"u{i}_unit", f"u{i}_moat"):
                _c = design.components[_nm]
                _x = float(design.parse_value(_c.options["pos_x"])) + _shift
                _c.options["pos_x"] = f"{_x:.9f}mm"
                _c.rebuild()
        print(f"[shift] 阵列平移 {_shift * 1e3:+.3f} µm → "
              f"u{_anchor_unit} 第一转弯 x="
              f"{(_x_turn_anchor + _shift) * 1e3:.1f} µm，"
              f"到最近支节 {_gap_anchor * 1e3:.1f} µm（{_anchor_source}）")

    # 镜像必须在所有 rebuild / 平移之后：只写 frame 意图，导出端应用一次。
    # ① opt-in 整单元镜像：关于该单元 Q 圆心竖线，四个成员同一刚体变换。
    #    ``mirror=True``（默认）时 FlipUnit 本来就会先做旧 keep_frame 镜像；
    #    整单元镜像作用在“已放置”的单元上，两者复合。两轴都是 Q 圆心
    #    （``_world_bbox_x_um`` 对 FlipUnit 等于 pos_x），复合为恒等，因此
    #    unit 保持规范局部几何；谐振器/Cbit/Moat 仍按整单元镜像。
    for i in sorted(_mirror_set):
        _axis_um = float(design.parse_value(
            design.components[f"u{i}_unit"].options.pos_x)) * 1e3
        _tf = FrameTransform("mirror_x", _axis_um, "frame")
        _members = [f"u{i}_res", f"u{i}_cbit", f"u{i}_moat"]
        if mirror is True:
            _legacy_axis = _world_bbox_x_um(design, f"u{i}_unit")
            if abs(_legacy_axis - _axis_um) > 1e-6:
                raise ValueError(
                    f"u{i}_unit: 默认 FlipUnit 镜像轴 {_legacy_axis:.6f} 与 "
                    f"Q 圆心 {_axis_um:.6f} 不一致，整单元复合镜像暂不支持")
        else:
            _members.append(f"u{i}_unit")
        for _nm in _members:
            _set_frame(design.components[_nm], _tf)
    # ② 旧 FlipUnit 镜像：默认走通用路径（keep_frame 表示，网表逐字节不变）；
    #    mirror="legacy" 才直接改 qgeometry（兼容开关）。已整单元镜像的单元
    #    跳过，避免二次镜像。
    if mirror in (True, "legacy"):
        for i in range(n_units):
            if i in _mirror_set:
                continue
            _name = f"u{i}_unit"
            if mirror == "legacy":
                mirror_component_x(design, _name)
            else:
                _axis_um = _world_bbox_x_um(design, _name)
                _set_frame(design.components[_name],
                           FrameTransform("mirror_x", _axis_um, "keep_frame"))

    spans = []
    for i in range(n_units):
        _r = design.components[f"u{i}_res"]
        _px = float(design.parse_value(_r.options["pos_x"]))
        _cl = float(design.parse_value(_r.options["coupling_length"]))
        spans.append((_px - 0.5 * _cl, _px + 0.5 * _cl))

    # 4 根支节时下排接点在 ±(L_bus/2 + stub_offset)，总线必须伸到那里；
    # 否则下排两根基节会落在总线外面（unite_with=None，金属悬空）。
    if int(_pfkw.get("n_stubs", 2)) == 4:
        _off = float(design.parse_value(_pfkw.get("stub_offset", "200um")))
        _ext_need = _off + float(design.parse_value(spec.PF_BUS_EXT_MARGIN))
        _ext_cur = float(design.parse_value(_pfkw.get("L_ext", "2000um")))
        if _ext_cur < _ext_need - 1e-9:
            print(f"[pf] ⚠ L_ext={_ext_cur * 1e3:.1f} µm 盖不住下排支节 "
                  f"(stub_offset={_off * 1e3:.1f} µm)，放大到 "
                  f"{_ext_need * 1e3:.1f} µm")
            _pfkw["L_ext"] = f"{_ext_need * 1e3:.1f}um"

    _pfkw.setdefault("chip", BASE_CHIP)
    _pfkw.setdefault("pos_x", "0um")
    _pfkw.setdefault("pos_y", "0um")

    for _i, (_a, _b) in enumerate(spans):
        if _a < -_half_bus - 1e-9 or _b > _half_bus + 1e-9:
            raise RuntimeError(
                f"L_bus={_lbus_final * 1e3:.1f} µm 放不下阵列：u{_i} 耦合段 "
                f"[{_a * 1e3:.1f}, {_b * 1e3:.1f}] µm 超出 "
                f"±{_half_bus * 1e3:.1f} µm。\n"
                f"按 {_anchor_source}（u{_anchor_unit} 第一转弯 → 最近支节 "
                f"{_gap_anchor * 1e3:.1f} µm）定位；"
                f"请增大 L_bus 或减小该间距。")

    _x_turn_first = _turn_x(0)
    _x_turn_last = _turn_x(n_units - 1)
    _gap_first = _half_bus - abs(_x_turn_first)
    _gap_last_now = _half_bus - abs(_x_turn_last)

    pf = PurcellFilter(design, "pf", options=_pfkw)
    _declare(pf, "purcell_filter", None)
    _declare_ports(pf, design, spec.PORT_PINS)
    # 连接也在装配层声明：导出端只汇总，不再按 kind 合成。
    for i in range(n_units):
        _res = design.components[f"u{i}_res"]
        _cbit_name = f"u{i}_cbit"
        _cbit = (design.components[_cbit_name]
                 if _cbit_name in design.components else None)
        _conns = []
        if _cbit is not None:
            _conns.append({
                "from": f"{_res.name}.end",
                "to": f"{_cbit.name}.feed",
                "rule": "centerline_align",
            })
        _conns.append({
            "from": f"{_res.name}.coupling",
            "to": f"{pf.name}.bus",
            "rule": "coupled_not_united",
            "gap_from": "bus",
        })
        _res.metadata["qaotu"]["connections"] = _conns
    print(f"[pf] L_bus={_lbus_final * 1e3:.1f} µm；"
          f"基准 u{_anchor_unit} 第一转弯 → 最近支节 "
          f"{_gap_anchor * 1e3:.1f} µm（{_anchor_source}）")
    print(f"[pf] 两端：u0 → {_gap_first * 1e3:.1f} µm，"
          f"u{n_units - 1} → {_gap_last_now * 1e3:.1f} µm（到最近支节）")
    print(f"[pf] PurcellFilter 已放置，pos_x=0，{n_units} 个单元全部在支节之间")

    fit_chips(design)
    _mode = "按腔长" if res_lengths is not None else "按目标频率"
    print(f"[array] {n_units} 单元，pitch={pitch * 1e3:.0f} µm，{_mode}")
    return design


# ---------------------------------------------------------------------------
# 步骤 2：三个设计入口（10 比特复刻 / 单腔小样 / 换组件）
# 三者只在“摆了哪些实例”上不同，导出都走 export_ir.export_netlist，
# 渲染都走 out/build_hfss.render_netlist。
# ---------------------------------------------------------------------------

#: 单腔小样的 PF 参数（相对 spec.PF_OPTS 的改动）：一段总线 + 一对上排对接支节
SAMPLE_PF_OVERRIDES = dict(n_stubs=2, L_bus="4000um", L_ext="1000um")
#: 小样里唯一那颗比特第一转弯到最近支节的距离
SAMPLE_ANCHOR_GAP = "1000um"
#: 换组件：u0 的 Moat 半径在原值上再加多少
SWAP_MOAT_EXTRA = "10um"
#: 换组件：PF 换成 2 支节（拓扑变化，倒角计数不再是 66）
SWAP_PF_OVERRIDES = dict(n_stubs=2)


def build_u10() -> DesignFlipChip:
    """用户这份 10 比特：完全按 spec 默认值组装（与 export_netlist(design=None) 同参）。"""
    return build_array(
        spec.UNITS, spec.PITCH,
        res_lengths=spec.RES_LENGTHS,
        coupling_lengths=spec.COUPLING_LENGTHS,
        bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
        pf_opts=dict(spec.PF_OPTS),
        res_length_shorten=spec.RES_LENGTH_SHORTEN,
        res_end_extension=spec.RES_END_EXTENSION,
    )


def build_sample() -> DesignFlipChip:
    """单腔小样：一颗比特 + 一段总线 + 一对对接支节（同一套组件与组装逻辑）。"""
    pf_opts = dict(spec.PF_OPTS)
    pf_opts.update(SAMPLE_PF_OVERRIDES)
    return build_array(
        1, spec.PITCH,
        res_lengths=[spec.RES_LENGTHS[0]],
        coupling_lengths=[spec.COUPLING_LENGTHS[0]],
        bus_width=spec.BUS_WIDTH, bus_gap=spec.BUS_GAP,
        pf_opts=pf_opts,
        res_length_shorten=spec.RES_LENGTH_SHORTEN,
        res_end_extension=spec.RES_END_EXTENSION,
        anchor_unit=0, anchor_gap=SAMPLE_ANCHOR_GAP,
    )


def build_swapped() -> DesignFlipChip:
    """换两个组件：PF 换成 2 支节版本、u0 的 Moat 换成更大半径。

    其余实例与 build_u10 完全相同；换完重新 fit_chips。
    """
    design = build_u10()

    # ① PF：同一组件类，n_stubs 4 → 2（拓扑变化）
    old_pf = design.components["pf"]
    pf_meta = dict(old_pf.metadata["qaotu"])
    pf_opts = {k: v for k, v in dict(old_pf.options).items()
               if k not in ("_default_connection_pads", "connection_pads")}
    pf_opts.update(SWAP_PF_OVERRIDES)
    design.delete_component("pf", force=True)
    new_pf = PurcellFilter(design, "pf", options=pf_opts)
    new_pf.metadata["qaotu"] = pf_meta
    _declare_ports(new_pf, design, spec.PORT_PINS)

    # ② u0 的 Moat：半径 + SWAP_MOAT_EXTRA，位置/朝向不变
    old_moat = design.components["u0_moat"]
    moat_meta = dict(old_moat.metadata["qaotu"])
    moat_opts = {k: v for k, v in dict(old_moat.options).items()
                 if k not in ("_default_connection_pads", "connection_pads")}
    r_new = float(design.parse_value(moat_opts["radius"])) + float(
        design.parse_value(SWAP_MOAT_EXTRA))
    moat_opts["radius"] = f"{r_new * 1000.0:.4f}um"
    design.delete_component("u0_moat", force=True)
    new_moat = QubitMoat(design, "u0_moat", options=moat_opts)
    new_moat.metadata["qaotu"] = moat_meta
    print(f"[swap] pf → n_stubs={SWAP_PF_OVERRIDES['n_stubs']}；"
          f"u0_moat → R={r_new * 1e3:.1f} µm")

    fit_chips(design)
    return design


def build_transmon_swap() -> DesignFlipChip:
    """换比特结构：``u0_unit`` 换成上游 ``TransmonStar``，改名 ``u0_star``。

    组件类与名字都变了；装配层用 ``metadata["qaotu"]`` 声明它仍是 unit 0
    的 ``flip_unit``，导出端按声明收录，不再按 ``u{i}_unit`` 枚举。
    """
    from qiskit_metal.qlibrary.qubits.transmon_star import TransmonStar

    design = build_u10()
    old = design.components["u0_unit"]
    unit = int(old.metadata["qaotu"]["unit"])
    old_frame = old.metadata["qaotu"].get("frame")
    placement = dict(pos_x=old.options.pos_x,
                     pos_y=old.options.pos_y,
                     orientation=old.options.orientation,
                     chip=old.options.chip)
    design.delete_component("u0_unit", force=True)
    star_opts = dict(placement, num_points=4, arm_width="20um",
                     arm_length="120um", arm_gap="20um")
    star = TransmonStar(design, "u0_star", options=star_opts)
    _declare(star, "flip_unit", unit)
    if old_frame is not None:
        # 整单元镜像等 frame 意图随替换保留，避免新组件漏掉同一个变换。
        star.metadata["qaotu"]["frame"] = dict(old_frame)
    print("[swap] u0_unit → u0_star（TransmonStar，声明 unit=0 的 flip_unit）")

    fit_chips(design)
    return design


def build_pf_only(pf_opts: dict | None = None) -> DesignFlipChip:
    """只建 PurcellFilter：一个 PF 实例，芯片只留 C_chip。

    ``DesignFlipChip`` 默认带 C_chip / Q_chip 两片；这份设计没有 Q 层内容，
    直接把 Q_chip 从 ``design.chips`` 删掉。导出端随后只看到 C_chip 的地，
    渲染端也只建 C_chip 的地面。PF 参数默认取 ``spec.PF_OPTS``（与
    ``build_u10`` 的 PF 同一套值），``pf_opts`` 用来覆盖单个选项；4 支节时
    同样把 L_ext 放大到能盖住下排支节，保证下排两根不会被落在总线外。
    """
    design = DesignFlipChip({}, overwrite_enabled=True)
    _declare_design(design)
    design.chips[BASE_CHIP]["size"]["size_z"] = f"-{SUBSTRATE_THICKNESS}"
    design.chips.pop(FLIP_CHIP, None)

    opts = dict(spec.PF_OPTS)
    if pf_opts:
        opts.update(pf_opts)
    if int(opts.get("n_stubs", 2)) == 4:
        _off = float(design.parse_value(opts.get("stub_offset", "200um")))
        _need = _off + float(design.parse_value(spec.PF_BUS_EXT_MARGIN))
        _cur = float(design.parse_value(opts.get("L_ext", "2000um")))
        if _cur < _need - 1e-9:
            print(f"[pf-only] L_ext={_cur * 1e3:.1f} µm 盖不住下排支节 "
                  f"(stub_offset={_off * 1e3:.1f} µm)，放大到 {_need * 1e3:.1f} µm")
            opts["L_ext"] = f"{_need * 1e3:.1f}um"
    opts.setdefault("chip", BASE_CHIP)
    opts.setdefault("pos_x", "0um")
    opts.setdefault("pos_y", "0um")

    pf = PurcellFilter(design, "pf", options=opts)
    _declare(pf, "purcell_filter", None)
    _declare_ports(pf, design, spec.PORT_PINS)
    fit_chips(design)
    print(f"[pf-only] PurcellFilter，n_stubs={opts.get('n_stubs')}，"
          f"L_bus={opts.get('L_bus')}，L_ext={opts.get('L_ext')}；仅 C_chip")
    return design
