# -*- coding: utf-8 -*-
"""P2 bare-`out/` 约束：只拷 out/ 的静态脚本必须能独立运行。

三个静态文件（build_hfss.py / check_model.py / panel.py）不能 import
Qaotu 或 qiskit_metal；在只含它们的目录里，`--check`、`--dry-run` 和
panel `--selftest` 都要成功。这里把文件拷到一个隔离目录、清空 PYTHONPATH
后跑子进程，模拟内网机。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_bare_out.py
"""
from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from Qaotu.src.tests.arch_hooks import run_as_script

OUT = Path(__file__).resolve().parents[1] / "out"
STATIC = ("build_hfss.py", "check_model.py", "panel.py")
NETLIST = OUT / "sample_netlist.json"


def _bare_dir() -> Path:
    """优先用系统临时目录；被沙箱拦住时退到仓库内的 scratch。"""
    try:
        p = Path(tempfile.mkdtemp(prefix="qaotu_bare_"))
        p.mkdir(parents=True, exist_ok=True)
        return p
    except OSError:
        p = OUT / "_verify" / "scratch" / "bare_out_test"
        shutil.rmtree(p, ignore_errors=True)
        p.mkdir(parents=True)
        return p


def _clean_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONUTF8"] = "1"
    return env


def _run(cwd: Path, *args: str):
    return subprocess.run([sys.executable, *args], cwd=str(cwd), env=_clean_env(),
                          capture_output=True, text=True, errors="replace")


def _module_level_package_imports(src: str) -> list[str]:
    """只看模块顶层 import；函数内的守卫式 import（panel 的 spec）是允许的。"""
    tree = ast.parse(src)
    hits = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            hits += [a.name for a in node.names
                     if a.name.split(".")[0] in ("Qaotu", "qiskit_metal")]
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in ("Qaotu", "qiskit_metal"):
                hits.append(node.module)
    return hits


def test_static_files_do_not_import_the_package_at_module_level():
    for name in STATIC:
        src = (OUT / name).read_text(encoding="utf-8")
        hits = _module_level_package_imports(src)
        assert not hits, f"{name} 顶层 import 了包内模块: {hits}"


def test_bare_out_runs_check_and_dry_run():
    tmp = _bare_dir()
    try:
        for name in STATIC:
            shutil.copy2(OUT / name, tmp / name)
        shutil.copy2(NETLIST, tmp / NETLIST.name)

        r = _run(tmp, "build_hfss.py", "--netlist", NETLIST.name, "--check")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "netlist ok" in r.stdout, r.stdout + r.stderr

        r = _run(tmp, "build_hfss.py", "--netlist", NETLIST.name,
                 "--dry-run", "--ports", "--bridges")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "离线" in r.stdout, r.stdout + r.stderr

        r = _run(tmp, "panel.py", "--selftest")
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    run_as_script(globals())
