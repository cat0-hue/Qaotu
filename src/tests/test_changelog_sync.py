# -*- coding: utf-8 -*-
"""变更说明门禁：改代码的提交必须同时更新 ``CHANGES.md``。

``CHANGES.md`` 是 Qaotu 的对外变更记录。代理改过 ``build_hfss.py`` 这类
代码后直接提交、忘了补说明；例如 ``711d0a2``（subtract 前归一对象名）
只改了 ``build_hfss.py`` 和测试，没有 ``CHANGES.md``，事后才在
``8da39fc`` 里补上。人工核对不可靠，所以做成提交级门禁。

判定只看当前 ``HEAD`` 这次提交改了哪些文件：触碰任一代码路径就必须同时
含 ``CHANGES.md``。合并提交没有独立的文件清单，跳过并打印原因。

自证用两段真实历史：

- ``711d0a2``：改 ``build_hfss.py``、无 ``CHANGES.md`` → 必须被标记；
- ``f50d713``：改 ``build_hfss.py``、带 ``CHANGES.md`` → 必须通过。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_changelog_sync.py
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from Qaotu.src.tests.arch_hooks import HookSkip, run_as_script

ROOT = Path(__file__).resolve().parents[2]   # projects/Qaotu

# 改这些路径等于改产品行为，提交里必须带一条 CHANGES.md 说明。
CODE_PATHS = (
    "src/exporters/",
    "src/designs/",
    "src/toolbox_metal/",
    "src/qlibrary/",
    "src/cli/",
    "src/spec.py",
    "src/out/build_hfss.py",
    "src/out/panel.py",
    "src/out/check_model.py",
)

CHANGES = "CHANGES.md"

# 真实历史提交，用于证明检查器会红也会绿。
BAD_HISTORY = "711d0a2"    # 改 build_hfss.py，漏了 CHANGES.md
GOOD_HISTORY = "f50d713"   # 改 build_hfss.py，带 CHANGES.md


def _git(*args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(ROOT), *args],
        check=True, capture_output=True, text=True,
        encoding="utf-8", errors="replace")
    return proc.stdout


def commit_files(rev: str = "HEAD") -> list[str]:
    """返回某次提交改动的文件；合并提交返回空表。"""
    out = _git("show", "--name-only", "--format=", rev)
    return [line.strip() for line in out.splitlines() if line.strip()]


def parent_count(rev: str = "HEAD") -> int:
    """返回某次提交的父提交数；0 表示根提交。"""
    return len(_git("rev-list", "--parents", "-n1", rev).split()) - 1


def is_code_path(path: str) -> bool:
    for prefix in CODE_PATHS:
        if prefix.endswith("/"):
            if path.startswith(prefix):
                return True
        elif path == prefix:
            return True
    return False


def missing_changes(files: list[str]) -> list[str]:
    """返回触碰了但本提交没带 CHANGES.md 的代码文件；空表表示通过。"""
    if CHANGES in files:
        return []
    return [path for path in files if is_code_path(path)]


def test_head_commit_syncs_changes():
    if parent_count() > 1:
        raise HookSkip(
            f"HEAD 是合并提交（{parent_count()} 个父），没有独立文件清单，跳过检查")
    touched = missing_changes(commit_files())
    assert not touched, (
        "本提交改了代码但没有更新 CHANGES.md：\n  "
        + "\n  ".join(touched)
        + "\n请补一条变更说明（改了什么、为什么），"
        "然后 git commit --amend 并入本提交，或追加一个只改 CHANGES.md 的提交。")


def test_flags_the_real_past_mistake():
    """711d0a2 改了 build_hfss.py 却没写 CHANGES.md，检查必须标记它。"""
    files = commit_files(BAD_HISTORY)
    assert CHANGES not in files, f"{BAD_HISTORY} 的历史文件清单变了？"
    assert missing_changes(files) == ["src/out/build_hfss.py"], (
        f"{BAD_HISTORY} 应被标记为缺 CHANGES.md，实际：{missing_changes(files)}")


def test_passes_the_real_past_fix():
    """f50d713 同样改代码，但带了 CHANGES.md，检查必须放行。"""
    files = commit_files(GOOD_HISTORY)
    assert CHANGES in files, f"{GOOD_HISTORY} 的提交应包含 CHANGES.md"
    assert missing_changes(files) == [], (
        f"{GOOD_HISTORY} 不应被标记，实际：{missing_changes(files)}")


if __name__ == "__main__":
    run_as_script(globals())
