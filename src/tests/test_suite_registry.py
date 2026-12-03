# -*- coding: utf-8 -*-
"""测试注册表门禁：每个 ``test_*.py`` 必须进 ``run_all`` 或显式豁免。

新增测试文件后忘了登记到 ``run_all.QUICK``/``SLOW``，文件就永远不会被
并行套件跑到；``run_all`` 只认清单，不扫描目录。这类遗漏在评审里也看不
出来，所以做成门禁。

三类出口：

- ``run_all.QUICK`` / ``run_all.SLOW``：会被跑到的套件；
- ``EXEMPT``：确实不适合进并行套件的文件，必须写明理由。

同时反向检查：清单里的名字都有对应文件、QUICK/SLOW 不重名、EXEMPT 的
键都真实存在。

自证在临时目录里放一个未登记的 ``test_zzz_unlisted.py``，检查函数必须
标记它；删掉后必须通过。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_suite_registry.py
"""
from __future__ import annotations

from pathlib import Path

from Qaotu.src.tests import run_all
from Qaotu.src.tests.arch_hooks import run_as_script

TESTS = Path(__file__).resolve().parent

# 不纳入并行套件的测试文件，键是文件名，值是理由。
EXEMPT = {
    "test_arm_variables":
        "步骤 3 变量绑定，默认 skip，需要 AEDT 变量与 hook",
    "test_bridge_groups":
        "旧 JSON 路径的布桥分组，网表路径由 test_render_plan/test_replica_groups 覆盖",
    "test_geometry":
        "装配几何断言，独立运行，未纳入并行套件",
    "test_gui_component":
        "需要 PySide6/offscreen Qt",
    "test_render_netlist_live":
        "联机 AEDT 验收，QSIM8_RUN_AEDT=1 才跑",
    "test_shared_pipeline":
        "步骤 2 共享入口检查，独立运行",
}

TEMP_UNLISTED = "test_zzz_unlisted"


def suite_names() -> list[str]:
    return list(run_all.QUICK) + list(run_all.SLOW)


def scanned_stems() -> set[str]:
    return {path.stem for path in TESTS.glob("test_*.py")}


def unregistered(existing: set[str], registered: list[str],
                 exempt: dict[str, str]) -> list[str]:
    """返回既没进 run_all、也没写进 EXEMPT 的测试文件。"""
    return sorted(existing - set(registered) - set(exempt))


def test_every_test_file_is_registered():
    missing = unregistered(scanned_stems(), suite_names(), EXEMPT)
    assert not missing, (
        "这些测试文件没有注册，run_all 不会跑到：\n  "
        + "\n  ".join(missing)
        + "\n请加进 tests/run_all.py 的 QUICK 或 SLOW；"
        "确实不适合并行套件就写进本文件的 EXEMPT 并给理由。")


def test_registered_suites_have_files():
    missing = [name for name in suite_names()
               if not (TESTS / f"{name}.py").is_file()]
    assert not missing, f"run_all 清单里有不存在的文件：{missing}"


def test_no_duplicate_suites():
    names = suite_names()
    dupes = sorted({name for name in names if names.count(name) > 1})
    assert not dupes, f"run_all 的 QUICK/SLOW 有重复条目：{dupes}"


def test_exempt_entries_exist():
    missing = [name for name in EXEMPT
               if not (TESTS / f"{name}.py").is_file()]
    assert not missing, f"EXEMPT 里有不存在的文件：{missing}"
    blank = [name for name, reason in EXEMPT.items() if not reason.strip()]
    assert not blank, f"EXEMPT 条目必须写理由：{blank}"


def test_groups_reference_registered_suites():
    registered = set(suite_names())
    bad = {group: [name for name in names if name not in registered]
           for group, names in run_all.GROUPS.items()}
    bad = {group: names for group, names in bad.items() if names}
    assert not bad, f"门禁组引用了未注册套件：{bad}"


def test_every_suite_is_in_at_least_one_group():
    covered = {name for names in run_all.GROUPS.values() for name in names}
    missing = sorted(set(suite_names()) - covered)
    assert not missing, f"这些套件没有归组，--changed 会漏跑：{missing}"


def test_change_map_references_known_groups():
    bad = sorted({group for _prefix, groups in run_all.CHANGE_GROUPS
                  for group in groups if group not in run_all.GROUPS})
    assert not bad, f"CHANGE_GROUPS 引用了未定义的组：{bad}"


def test_changed_paths_select_expected_groups():
    groups, matched = run_all.groups_for_changes(["src/out/build_hfss.py"])
    assert matched, "build_hfss.py 没匹配到代码路径"
    assert {"native", "merged", "bridge", "source", "delivery"} <= groups, groups

    groups, matched = run_all.groups_for_changes(["src/qlibrary/cbit.py"])
    assert matched and {"etch", "representation", "geometry",
                        "delivery"} <= groups, groups

    groups, matched = run_all.groups_for_changes(
        ["src/qlibrary/qubit_moat.py"])
    assert matched and {"merged", "representation"} <= groups, groups

    groups, matched = run_all.groups_for_changes(
        ["docs/netlist-path/19-gate-groups.md"])
    assert matched and not groups, "只改文档不应触发代码门禁"

    groups, matched = run_all.groups_for_changes(
        ["src/tests/test_structure_representation.py"])
    assert matched and {"representation", "registry"} <= groups, groups

    groups, matched = run_all.groups_for_changes(
        ["src/tests/test_u10_replica.py"])
    assert matched and {"replica", "registry"} <= groups, groups

    groups, matched = run_all.groups_for_changes(["src/VARIABLES.md"])
    assert matched and groups == {"delivery"}, groups

    groups, matched = run_all.groups_for_changes(["CHANGES.md"])
    assert matched and not groups, "只改变更说明不应触发代码门禁"

    groups, matched = run_all.groups_for_changes(["setup.py"])
    assert not matched and not groups, "未知代码路径应回退全量"


def test_detector_flags_unlisted_file():
    """真实失败证明：临时放一个未登记文件，检查必须标记它。"""
    tmp = TESTS / f"{TEMP_UNLISTED}.py"
    assert not tmp.exists(), f"临时文件已存在：{tmp}"
    try:
        tmp.write_text("# 门禁自证用，立即删除\n", encoding="utf-8")
        flagged = unregistered(scanned_stems(), suite_names(), EXEMPT)
        assert TEMP_UNLISTED in flagged, (
            f"未登记的 {TEMP_UNLISTED}.py 没有被标记：{flagged}")
    finally:
        tmp.unlink(missing_ok=True)
    assert TEMP_UNLISTED not in unregistered(
        scanned_stems(), suite_names(), EXEMPT)


if __name__ == "__main__":
    run_as_script(globals())
