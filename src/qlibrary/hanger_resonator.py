# -*- coding: utf-8 -*-
"""谐振器组件 MeanderHanger：悬挂式 CPW 蛇形谐振腔（半波 / 四分之一波）。

相对原来的 ``meander_hanger.py``，这里把几何全部提成参数：

* 原来写死的 ``x_right = 0.45``、``arm_long = 0.6748``、4 根臂，
  现在由 ``n_arms``、``arm_length``、``pitch``、``coupling_length`` 决定；
* 原来只有"半波长、两端开路"一种，现在 ``termination`` 可选
  ``'open'``（两端开路，半波）或 ``'short'``（远端短路，四分之一波）；
* 局部坐标原点固定在**总线中心线、耦合段中点**：
  ``pos_y`` 直接填总线的 y，``pos_x`` 填耦合段中点的 x，耦合缝自然就对上了。

谐振器与总线之间是纯几何耦合（不画连接、不出 pin），HFSS 里会渲染成
``cut_resonator`` 这条缝。器件本身只负责几何；放在哪个总线旁边、耦合段
中点对齐到哪里，由装配脚本（``designs/assemble.py``）决定。

注意：qlib 内部长度单位是 **mm**（``parse_value('10um') == 0.01``），
所以代码里所有 ``*1e3`` 是把 mm 换成 um 用于打印/传参。

.. image::
    hanger_resonator.png

.. meta::
    :description: Meander Hanger
"""

import numpy as np

from qiskit_metal import Dict, draw
from qiskit_metal.qlibrary.core import QComponent


def _fillet_polyline(points, radius, n=64):
    """把折线的每个转角替换成圆弧上的点（n=64：弦高 0.003 µm，视觉上就是圆）。

    圆弧直接写进中心线，trace 和 cut 共用同一条圆角路径，
    避免渲染器只圆了其中一条、另一条变成直角。
    """
    pts = [np.asarray(p, dtype=float) for p in points]
    out = [pts[0]]

    for i in range(1, len(pts) - 1):
        p0, p1, p2 = pts[i - 1], pts[i], pts[i + 1]
        v0 = p0 - p1
        v2 = p2 - p1
        l0 = np.linalg.norm(v0)
        l2 = np.linalg.norm(v2)
        if l0 < 1e-12 or l2 < 1e-12:
            out.append(p1)
            continue
        v0 = v0 / l0
        v2 = v2 / l2

        cosang = np.clip(np.dot(v0, v2), -1.0, 1.0)
        ang = np.arccos(cosang)
        if ang < 1e-9 or abs(ang - np.pi) < 1e-9:
            out.append(p1)
            continue

        # 切线长不够时**收缩半径**，而不是放弃倒角：
        # 原来的写法在 t > 半边长时直接留直角，末端就会出现尖角。
        t = radius * np.tan(ang / 2.0)
        t_max = 0.5 * min(l0, l2)
        if t > t_max:
            t = t_max
        r_eff = t / np.tan(ang / 2.0)
        if r_eff < 1e-9:
            out.append(p1)
            continue

        t0 = p1 + v0 * t
        t2 = p1 + v2 * t

        bis = v0 + v2
        bis = bis / np.linalg.norm(bis)
        center = p1 + bis * (r_eff / np.sin(ang / 2.0))

        a0 = np.arctan2(t0[1] - center[1], t0[0] - center[0])
        a2 = np.arctan2(t2[1] - center[1], t2[0] - center[0])
        da = (a2 - a0 + np.pi) % (2 * np.pi) - np.pi

        out.append(t0)
        for a in np.linspace(a0, a0 + da, n + 1)[1:-1]:
            out.append(center + radius * np.array([np.cos(a), np.sin(a)]))
        out.append(t2)

    out.append(pts[-1])
    return out


class MeanderHanger(QComponent):
    r"""悬挂式 CPW 蛇形谐振腔。

    局部坐标（未旋转/平移时，单位 mm）:

    * 原点 ``(0, 0)`` 在**总线中心线**上、**耦合段中点**处；
    * 耦合段的**上缝由总线提供**：导体上沿停在
      ``y_top = -bus_width/2 - coupling_gap``，谐振器 cut 在这条线以上被裁掉，
      所以耦合缝就是总线的那条缝（``g_bus ≠ g_res`` 时也成立）；
    * 耦合段中心线 ``y = -(bus_width/2 + coupling_gap + trace_width/2)``，
      长 ``coupling_length``，从 ``-coupling_length/2`` 到 ``+coupling_length/2``；
    * 从右端往下拐，随后 ``n_arms`` 根横臂左右来回折，臂间距 ``pitch``，
      横臂长 ``arm_length``（``n_arms`` 为偶数时远端在右侧，奇数时在左侧）；
    * 所有折角用 ``fillet`` 半径倒圆，圆弧直接写进中心线；
    * 耦合段末端（和其它自由端）按 ``tip_fillet`` 倒圆角。

    端接 ``termination``:

    * ``'open'``（默认）—— 半波长，两端开路：trace 停在中心线两端，
      cut 两端各向外多伸 ``termination_gap``，保证断口是干净的缝；
    * ``'short'`` —— 四分之一波，远端短路：cut 在远端收住，
      trace 继续向外伸 ``short_overlap`` 接到地上。近端仍开路。

    Pins:

    * ``short`` —— 耦合端接地点（法线朝 −x），`short_pin=True` 时生成；
    * ``end`` —— 远端开路端（法线沿末段朝外），`end_pin=True` 时生成，
      供 Cbit 用 ``connect_pins`` 接入。

    默认选项:

    * ``trace_width``: '10um' —— 中心导体宽
    * ``trace_gap``: '5um' —— 谐振器自己的缝宽（耦合段上缝除外）
    * ``bus_width``: '10um' —— 总线的导体宽（用来定位耦合段上沿）
    * ``bus_gap``: '5um' —— 总线的缝宽（耦合段的上缝就用它）
    * ``coupling_length``: '200um' —— 与总线平行的耦合段长度
    * ``coupling_gap``: '5um' —— 耦合段到总线导体的缝宽（默认=bus_gap）
    * ``n_arms``: '4' —— 横臂根数
    * ``arm_length``: '0.846007mm' —— 横臂长度（对应 u0 当前腔长）
    * ``last_arm_extra``: '500um' —— 末段额外加长（倒角前延长）
    * ``pitch``: '50um' —— 相邻横臂中心线间距（50 = 转弯就是 50 µm 直径半圆）
    * ``first_turn_gap``: '100um' —— 耦合段到第一臂的中心线间距
    * ``fillet``: '25um' —— 转角圆角半径
    * ``gap_fillet``: '0um' —— 缝的全局倒角（阵列里关闭）
    * ``termination``: 'open' —— 'open' 或 'short'
    * ``termination_gap``: '6um' —— 开路端 cut 向外延伸量
    * ``short_overlap``: '11um' —— 短路端 trace 向外延伸量（应 >= trace_gap + trace_width/2）
    * ``mirror``: 'False' —— 沿 y 轴镜像
    * ``add_etch``: 'True' —— 是否画蚀刻缝
    * ``layer``: '1' —— 层号
    * ``pos_x`` / ``pos_y`` / ``orientation`` —— 公共选项
    """

    default_options = Dict(
        trace_width="10um",
        trace_gap="5um",
        bus_width="10um",
        bus_gap="5um",
        coupling_length="200um",
        coupling_gap="5um",
        n_arms="4",
        arm_length="0.846007mm",   # 当前 u0 腔长 4.248177mm 对应的臂长
        last_arm_extra="500um",   # 末段单独加长（总长 = 各段之和，含此段）
        pitch="50um",
        first_turn_gap="100um",  # 耦合段中心线到第一臂中心线；0 = 用 pitch
        fillet="25um",
        gap_fillet="0um",
        termination="open",
        termination_gap="6um",
        short_overlap="11um",
        ground_short=True,
        ground_overlap="10um",
        short_pin=True,
        pin_overlap="0um",
        end_pin=True,
        mirror=False,
        add_etch=True,
        layer="1",
    )
    """默认绘图选项。"""

    component_metadata = Dict(short_name="hanger", _qgeometry_table_poly="True")
    """组件元数据。"""

    TOOLTIP = "Meander hanger CPW resonator, coupled to a straight bus."

    def make(self):
        """按 options 生成中心线，并同时画 trace 与 cut。"""
        p = self.parse_options()

        w = float(p.trace_width)
        g = float(p.trace_gap)
        bw = float(p.bus_width)
        bg = float(p.bus_gap)
        cgap = float(p.coupling_gap)
        coupling_length = float(p.coupling_length)
        n_arms = int(float(p.n_arms))
        arm_length = float(p.arm_length)
        last_extra = float(p.last_arm_extra)
        pitch = float(p.pitch)
        first_gap = float(p.first_turn_gap) if "first_turn_gap" in p else 0.0
        if first_gap <= 0:
            first_gap = pitch
        fillet = float(p.fillet)
        gap_fillet = float(p.gap_fillet)
        term = str(p.termination).strip().lower()

        if w <= 0 or g <= 0 or bw <= 0 or bg <= 0:
            raise ValueError(f"{self.name}: trace/bus 的宽度和缝宽必须为正")
        if n_arms < 1:
            raise ValueError(f"{self.name}: n_arms 至少为 1，收到 {n_arms}")
        if coupling_length <= 0 or arm_length <= 0 or pitch <= 0:
            raise ValueError(
                f"{self.name}: coupling_length / arm_length / pitch 必须为正"
            )
        if term not in ("open", "short"):
            raise ValueError(
                f"{self.name}: termination 只能是 'open' 或 'short'，收到 {term!r}"
            )
        if cgap < bg - 1e-12:
            self.logger.warning(
                f"{self.name}: coupling_gap = {cgap * 1e3:g} um 小于总线缝 "
                f"{bg * 1e3:g} um；耦合缝不可能比总线缝更窄，实际按总线缝算。"
            )

        # 相邻两根横臂的 cut 会连在一起（中心距 < 线宽 + 2*缝宽）
        if pitch <= w + 2.0 * g:
            self.logger.warning(
                f"{self.name}: pitch = {pitch * 1e3:g} um 小于 "
                f"trace_width + 2*trace_gap = {(w + 2 * g) * 1e3:g} um，"
                "相邻横臂的蚀刻缝会连成一片。"
            )
        # 圆角半径大于半间距时，上下相邻的圆弧会互相咬
        if fillet > 0.5 * pitch:
            self.logger.warning(
                f"{self.name}: fillet = {fillet * 1e3:g} um 超过 pitch/2 = "
                f"{0.5 * pitch * 1e3:g} um，相邻圆弧可能相交。"
            )

        # ---- 耦合段：上沿贴总线导体下沿，上缝由总线提供 ----
        y_top = -0.5 * bw                 # 总线导体下沿 = 谐振器 cut 的上边界
        yc = y_top - cgap - 0.5 * w       # 耦合段中心线

        x0 = -0.5 * coupling_length          # 近端（开路端）
        x1 = +0.5 * coupling_length          # 耦合段远端，向下拐弯
        xl = x1 - arm_length                 # 横臂左端

        pts = [(x0, yc), (x1, yc)]
        cur_x = x1
        for k in range(1, n_arms + 1):
            # 第一臂用 first_turn_gap；后续臂保持 pitch，相当于整排平移
            y = yc - (first_gap + (k - 1) * pitch)
            pts.append((cur_x, y))
            cur_x = xl if k % 2 == 1 else x1
            pts.append((cur_x, y))

        if p.mirror:
            pts = [(-x, y) for (x, y) in pts]

        if last_extra > 0:
            # 必须在倒角**之前**延长：方向取最后一段直线（未倒角）的方向，
            # 新拐角才会被 _fillet_polyline 倒圆，不留尖角。
            _d = np.asarray(pts[-1]) - np.asarray(pts[-2])
            _d = _d / np.linalg.norm(_d)
            pts.append(tuple(np.asarray(pts[-1]) + _d * last_extra))
        pts = _fillet_polyline(pts, fillet)

        # ---- 金属：中心线 offset；短路端再向外伸 ----
        last_dir = np.asarray(pts[-1]) - np.asarray(pts[-2])
        last_dir = last_dir / np.linalg.norm(last_dir)
        trace_pts = [tuple(q) for q in pts]
        if term == "short":
            overlap = float(p.short_overlap)
            trace_pts.append(tuple(np.asarray(pts[-1]) + last_dir * overlap))
            if overlap < g + 0.5 * w:
                self.logger.warning(
                    f"{self.name}: short_overlap = {overlap * 1e3:g} um 小于 "
                    f"trace_gap + trace_width/2 = {(g + 0.5 * w) * 1e3:g} um，"
                    "短路端可能够不到地。"
                )

        metal = draw.LineString(trace_pts).buffer(w / 2.0, cap_style=2, join_style=2)

        # 耦合段左端：加一个 pin，并把这点和地连起来。
        # 做法：需要搭接时让金属在端头往地里多伸 pin_overlap（默认 0，纯共边），
        # 缝仍然在 x0 收平（下面 trim），所以伸出去的那 2 µm 一定落在地里，
        # 与地有正面积重叠 —— 电学上就接通了。
        if p.short_pin and float(p.pin_overlap) > 0:
            ov = float(p.pin_overlap)
            metal = metal.union(
                draw.rectangle(ov, w, x0 - ov / 2.0, yc)
            )

        # ---- 蚀刻缝：沿未延伸的中心线 offset，再裁掉耦合段上半部 ----
        cut = draw.LineString(list(pts)).buffer(
            w / 2.0, cap_style=2, join_style=2
        ).buffer(g, join_style=1)
        cut = cut.intersection(draw.box(-1e3, -1e3, 1e3, y_top))

        # 端头不留缝：把缝在 x0 左边、耦合段那条带内的一段切掉
        # （GDS 侧用：缝不能伸出导体端面）
        trim_full = None
        trim_top = None
        if p.ground_short:
            # 只切到"总线缝下沿"为止（y_top - bus_gap），别把总线缝填上
            y_slot_bottom = y_top - bg
            trim_full = draw.box(
                x0 - 0.012,
                yc - (0.5 * w + g) - 0.005,
                x0,
                y_slot_bottom,
            )
            # 导出时重新切平用：只切上半段，保留下端圆角
            trim_top = draw.box(
                x0 - 0.012,
                yc - 0.5 * w,
                x0,
                y_slot_bottom,
            )
            cut = cut.difference(trim_full)

        # 倒角只加在缝（地）上：缝端、裁切线的拐角
        if gap_fillet > 0:
            cut = cut.buffer(-gap_fillet, join_style=1).buffer(
                gap_fillet, join_style=1
            )

        metal, cut = draw.rotate([metal, cut], p.orientation, origin=(0.0, 0.0))
        metal, cut = draw.translate([metal, cut], xoff=p.pos_x, yoff=p.pos_y)

        # 记下"和地 unite 处"的切平区域（全局坐标），导出时倒完角再切一次
        self.cut_trims = []
        if trim_top is not None:
            tr = draw.rotate(trim_top, p.orientation, origin=(0.0, 0.0))
            tr = draw.translate(tr, xoff=p.pos_x, yoff=p.pos_y)
            self.cut_trims.append(tr)

        self.add_qgeometry("poly", {"trace": metal}, layer=p.layer)
        if p.add_etch:
            self.add_qgeometry("poly", {"cut": cut}, subtract=True, layer=p.layer)

        # 耦合端的 pin（连接点）：它落在地与导体的接缝上
        if p.short_pin:
            pin = draw.LineString(
                [(x0, yc - 0.5 * w), (x0, yc + 0.5 * w)]
            )
            pin = draw.rotate(pin, p.orientation, origin=(0.0, 0.0))
            pin = draw.translate(pin, xoff=p.pos_x, yoff=p.pos_y)
            self.add_pin(
                "short", points=np.array(pin.coords), width=w, gap=g
            )

        # 远端（开路端）的 pin：法线沿末段方向朝外，供 Cbit 接入
        if p.end_pin:
            end_pin = draw.LineString(
                [
                    (pts[-1][0] - last_dir[0] * w, pts[-1][1] - last_dir[1] * w),
                    (pts[-1][0], pts[-1][1]),
                ]
            )
            end_pin = draw.rotate(end_pin, p.orientation, origin=(0.0, 0.0))
            end_pin = draw.translate(end_pin, xoff=p.pos_x, yoff=p.pos_y)
            self.add_pin(
                "end",
                points=np.array(end_pin.coords),
                width=w,
                gap=g,
                input_as_norm=True,
            )

        self.centerline_length = draw.LineString(list(pts)).length

        # 远端（开路端）的全局位置和方向，供装配时贴 Cbit 用
        theta = np.radians(float(p.orientation))
        rot = np.array([[np.cos(theta), -np.sin(theta)],
                        [np.sin(theta), np.cos(theta)]])
        self.end_point = rot @ np.asarray(pts[-1]) + np.array(
            [float(p.pos_x), float(p.pos_y)]
        )
        self.end_dir = rot @ last_dir

        self.logger.info(
            "%s: 谐振腔中心线长度 = %.4f mm（n_arms=%d, term=%s）",
            self.name,
            self.centerline_length,
            n_arms,
            term,
        )

