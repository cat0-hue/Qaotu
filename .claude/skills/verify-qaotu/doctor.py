# -*- coding: utf-8 -*-
"""驱动 Qaotu CLI 前的只读环境自检。

在 qiskit-metal 仓库根目录运行：

    .venv\\Scripts\\python.exe projects\\Qaotu\\.claude\\skills\\verify-qaotu\\doctor.py

退出 0 表示环境值得驱动。AEDT/pyaedt 只报 INFO：内网之外本来就该缺失。
输出只用 ASCII，因此在 cp936 控制台下也能运行。
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

FAILS: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    if ok:
        print(f"PASS {name}" + (f": {detail}" if detail else ""))
    else:
        print(f"FAIL {name}" + (f": {detail}" if detail else ""))
        FAILS.append(name)


def find_root() -> Path | None:
    here = Path(__file__).resolve()
    for parent in (here, *here.parents):
        if (parent / ".venv" / "Scripts" / "python.exe").is_file() and (
            parent / "projects" / "Qaotu" / "src" / "spec.py"
        ).is_file():
            return parent
    return None


def main() -> int:
    root = find_root()
    if root is None:
        print("FAIL root: cannot find the repo root above this skill "
              "(expected .venv/Scripts/python.exe and projects/Qaotu/src/spec.py)")
        return 2
    print(f"INFO root: {root}")
    print(f"INFO cwd:  {Path.cwd()}")

    venv_py = (root / ".venv" / "Scripts" / "python.exe").resolve()
    check("interpreter", Path(sys.executable).resolve() == venv_py,
          f"{sys.executable} (want {venv_py})")

    enc = (sys.stdout.encoding or "").lower().replace("_", "-")
    if enc in ("utf-8", "utf8"):
        print("PASS utf8-stdout: stdout is utf-8")
    else:
        print(f"INFO utf8-stdout: stdout encoding {sys.stdout.encoding!r}; "
              f"CLI 有编码兜底，不可编码字符会显示为 ?；设 PYTHONUTF8=1 可正常显示")

    try:
        import qiskit_metal  # noqa: F401
        check("qiskit_metal", True, getattr(qiskit_metal, "__version__", "?"))
    except Exception as exc:  # noqa: BLE001 - report, do not raise
        check("qiskit_metal", False, f"{type(exc).__name__}: {exc}")

    try:
        import Qaotu  # noqa: F401
        check("Qaotu-import", True, "PYTHONPATH includes 'projects'")
    except Exception as exc:  # noqa: BLE001
        check("Qaotu-import", False,
              f"{type(exc).__name__}: {exc}; run from the repo root with "
              f"PYTHONPATH=projects;.")

    for rel in ("projects/Qaotu/src/spec.py",
                "projects/Qaotu/src/out/build_hfss.py",
                "projects/Qaotu/src/out/check_model.py",
                "projects/Qaotu/src/out/panel.py"):
        check(f"file {rel}", (root / rel).is_file())

    scratch = root / "projects" / "Qaotu" / "src" / "out" / "_verify"
    try:
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=scratch, prefix="doctor-", delete=True):
            pass
        check("scratch-writable", True, str(scratch))
    except Exception as exc:  # noqa: BLE001
        check("scratch-writable", False, f"{type(exc).__name__}: {exc}")

    aedt_origin = None
    for mod in ("ansys.aedt.core", "pyaedt"):
        try:
            spec = importlib.util.find_spec(mod)
        except (ImportError, ModuleNotFoundError):
            spec = None
        if spec is not None:
            aedt_origin = spec.origin
            break
    if aedt_origin is None:
        print("INFO aedt: pyaedt not installed - build/check against AEDT are "
              "unavailable here (expected off the intranet)")
    else:
        print(f"INFO aedt: pyaedt found at {aedt_origin}")

    if FAILS:
        print(f"\nDOCTOR FAILED: {len(FAILS)} check(s): {', '.join(FAILS)}")
        return 1
    print("\nDOCTOR OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
