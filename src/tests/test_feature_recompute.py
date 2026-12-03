# -*- coding: utf-8 -*-
"""特征点重算离线层（O-F1/F2/F3）门禁。

覆盖：

* 锚点：从实例参数重算的 122 个特征点与网表写死的 ``features`` 逐项一致
  （含 class/owner/chip/顺序，偏差 ≤1e-6 µm）；
* 类计数：``9N + 8n`` = 122，八类一个不少；
* ``arm_i`` / ``res_length_i``：包络内重算不崩溃，且 8 类全部不动
  （实测表见 :func:`test_axis_movement_table_all_zero`）；
* 重算由几何驱动：移动实例帧后特征点跟着移动，证明没有回读写死 xy；
* 手改网表 ``features`` 能被 :func:`feature_recompute.feature_drift_errors`
  报出来；
* ``native_sweep`` 声明后锚点一致、非锚点样本可重算；
* ``L_c`` 轴仍拒绝；重算不修改输入网表（默认导出/渲染不受影响）。

用法（Qaotu 工作树根目录）::

    PYTHONPATH='..' python src/tests/test_feature_recompute.py
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from Qaotu.src.exporters import feature_recompute as FR
from Qaotu.src.tests.arch_hooks import run_as_script

HERE = Path(__file__).resolve().parents[2]          # .../Qaotu
OUT = HERE / "src" / "out"
U10 = OUT / "u10_netlist.json"

CLASS_COUNTS = {
    "res_shorted_end_ground": 20,
    "cbit_gap_CD": 20,
    "cbit_bar_circle_concave": 40,
    "tip_23deg": 10,
    "stub_tip_ground": 8,
    "stub_tip_metal": 8,
    "stub_base_gap_CD": 8,
    "pf_metal_AB": 8,
}


def _u10() -> dict:
    return json.loads(U10.read_text(encoding="utf-8"))


def _res(netlist: dict, unit: int) -> dict:
    return next(i for i in netlist["instances"]
                if i.get("name") == f"u{unit}_res")


def _counts(features: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for feat in features:
        out[feat["class"]] = out.get(feat["class"], 0) + 1
    return out


def test_anchor_matches_baked_features():
    netlist = _u10()
    got = FR.recompute_features(netlist)
    want = netlist["features"]
    assert len(got) == len(want) == 122
    for i, (g, w) in enumerate(zip(got, want)):
        assert (g["class"], g["owner"], g["chip"]) == \
            (w["class"], w["owner"], w["chip"]), i
        dx = abs(g["xy"][0] - w["xy"][0])
        dy = abs(g["xy"][1] - w["xy"][1])
        assert max(dx, dy) <= FR.TOL_UM, (i, g, w)
    assert FR.feature_drift_errors(netlist) == []


def test_class_counts_formula():
    got = FR.recompute_features(_u10())
    assert _counts(got) == CLASS_COUNTS
    assert len(got) == 9 * 10 + 8 * 4


def test_recompute_is_geometry_driven():
    """移动 u0_res 实例帧 +100 µm：只有它的 3 个特征点移动。"""
    netlist = _u10()
    base = FR.recompute_features(netlist)
    moved = copy.deepcopy(netlist)
    _res(moved, 0)["pos_x_um"] += 100.0
    rows = {r["class"]: r for r in
            FR.compare_features(base, FR.recompute_features(moved))}
    assert rows["res_shorted_end_ground"]["max_dx_um"] == 100.0
    assert rows["tip_23deg"]["max_dx_um"] == 100.0
    for cls in ("cbit_gap_CD", "cbit_bar_circle_concave",
                "stub_tip_ground", "stub_tip_metal",
                "stub_base_gap_CD", "pf_metal_AB"):
        assert rows[cls]["max_dx_um"] == 0.0
        assert rows[cls]["max_dy_um"] == 0.0


def test_axis_movement_table_all_zero():
    """arm_i / res_length_i 包络内 7 类特征点全部不动（实测）。"""
    netlist = _u10()
    for kind in ("arm", "res_length"):
        for unit in range(10):
            inst = _res(netlist, unit)
            arm = float(inst["arm_length_um"])
            if kind == "arm":
                values = (arm - 50.0, arm + 50.0)
                anchor = None
            else:
                # 腔长锚点取 4×臂长只为让 Δarm = Δres/n_arms 有整数样本；
                # res_length 轴的真实锚点由 native_sweep.axes[].anchor_um 给。
                anchor = 4.0 * arm
                values = (anchor - 400.0, anchor + 400.0)
            rows = FR.movement_table(
                netlist, f"{kind}_{unit}", values, anchor_axis_um=anchor)
            assert len(rows) == 2 * len(CLASS_COUNTS)
            assert {r["class"] for r in rows} == set(CLASS_COUNTS)
            worst = max(r["max_norm_um"] for r in rows)
            assert worst <= 1e-9, (kind, unit, worst)


def test_non_anchor_samples_do_not_crash():
    netlist = _u10()
    base_counts = _counts(FR.recompute_features(netlist))
    for unit in range(10):
        arm = float(_res(netlist, unit)["arm_length_um"])
        for axis, value, anchor in (
                (f"arm_{unit}", arm - 125.0, None),
                (f"arm_{unit}", arm + 125.0, None),
                (f"res_length_{unit}", 4.0 * arm - 500.0, 4.0 * arm),
                (f"res_length_{unit}", 4.0 * arm + 500.0, 4.0 * arm)):
            got = FR.recompute_features(
                netlist, axis, value, anchor_axis_um=anchor)
            assert len(got) == 122, (axis, value)
            assert _counts(got) == base_counts, (axis, value)


def test_manual_edit_is_reported():
    netlist = _u10()
    edited = copy.deepcopy(netlist)
    edited["features"][2]["xy"][0] += 1.0
    errs = FR.feature_drift_errors(edited)
    assert errs and "features[2]" in errs[0], errs
    assert "tip_23deg" in errs[0]

    # 改 owner/class 同样要报，而不是只看坐标。
    renamed = copy.deepcopy(netlist)
    renamed["features"][0]["owner"] = "u9_res"
    assert FR.feature_drift_errors(renamed)


def test_native_axis_anchor_and_samples():
    netlist = _u10()
    assert FR.check_native_features(netlist) == []      # 旧网表直接通过
    netlist = copy.deepcopy(netlist)
    axes = []
    for unit in range(10):
        arm = float(_res(netlist, unit)["arm_length_um"])
        axes.append({"param": f"arm_{unit}", "kind": "arm", "unit": unit,
                     "lo_um": arm - 50.0, "anchor_um": arm,
                     "hi_um": arm + 50.0})
    netlist["native_sweep"] = {"axes": axes}
    assert FR.check_native_features(netlist) == []

    # res_length 轴的锚点是腔长；包络两端重算必须仍一致通过。
    netlist2 = _u10()
    netlist2["native_sweep"] = {"axes": [
        {"param": "res_length_3", "kind": "res_length", "unit": 3,
         "lo_um": 4.0 * float(_res(netlist2, 3)["arm_length_um"]) - 400.0,
         "anchor_um": 4.0 * float(_res(netlist2, 3)["arm_length_um"]),
         "hi_um": 4.0 * float(_res(netlist2, 3)["arm_length_um"]) + 400.0}]}
    assert FR.check_native_features(netlist2) == []

    # 手改锚点 features 后，native 门禁要能报出来。
    netlist["features"][0]["xy"][1] += 0.5
    assert FR.check_native_features(netlist)


def test_l_c_axis_rejected():
    netlist = _u10()
    for name in ("L_c_0", "coupling_0"):
        try:
            FR.recompute_features(netlist, name, 200.0)
        except ValueError as exc:
            assert "L_c" in str(exc) or "耦合" in str(exc)
        else:
            raise AssertionError(f"{name} 应被拒绝")


def test_res_length_requires_anchor():
    netlist = _u10()
    arm = float(_res(netlist, 0)["arm_length_um"])
    try:
        FR.recompute_features(netlist, "res_length_0", 4.0 * arm + 400.0)
    except ValueError as exc:
        assert "锚点" in str(exc)
    else:
        raise AssertionError("res_length 非锚点取值缺锚点时应报错")


def test_recompute_does_not_mutate_netlist():
    netlist = _u10()
    before = json.dumps(netlist, sort_keys=True, ensure_ascii=False)
    FR.recompute_features(netlist, "arm_0",
                          float(_res(netlist, 0)["arm_length_um"]) + 50.0)
    FR.recompute_features(netlist)
    FR.feature_drift_errors(netlist)
    after = json.dumps(netlist, sort_keys=True, ensure_ascii=False)
    assert before == after


if __name__ == "__main__":
    run_as_script(globals())
