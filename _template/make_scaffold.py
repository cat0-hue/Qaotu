# -*- coding: utf-8 -*-
"""生成一个新项目骨架：先建目录和入口，再写实现。

用法::

    python Qaotu/_template/make_scaffold.py MyProject
    python Qaotu/_template/make_scaffold.py MyProject --root D:\\work

生成的包可以直接::

    set PYTHONPATH=D:\\work
    python -m MyProject define

不会覆盖已有非空目录，除非显式 ``--force``。
"""
from __future__ import annotations

import argparse
import keyword
import sys
from pathlib import Path

PACKAGE_DIRS = (
    "designs",
    "exporters",
    "toolbox_metal",
    "toolbox_python",
    "analyses",
    "cli",
    "_gui",
    "tests",
    "docs",
    "out",
)

INIT_BODY = '"""``{name}.{part}``。"""\n'

SPEC_TEMPLATE = '''# -*- coding: utf-8 -*-
"""``{name}`` 的唯一参数源。

先在这里放常量，再让其它模块 import 它；不要在脚本里散落数字。
"""

PROJECT_NAME = "{name}"
VERSION = "0.1.0"
'''

RUN_TEMPLATE = '''# -*- coding: utf-8 -*-
"""``{name}`` 的命令行入口。"""
from __future__ import annotations

import argparse

from .. import spec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="{name} 项目")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("define", help="打印参数源")
    args = ap.parse_args(argv)

    if args.cmd == "define":
        print(f"{{spec.PROJECT_NAME}} v{{spec.VERSION}}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
'''

MAIN_TEMPLATE = '''# -*- coding: utf-8 -*-
"""``python -m {name}`` 的入口。"""
from .cli.run import main

raise SystemExit(main())
'''

GITIGNORE = """__pycache__/
*.py[cod]
*.egg-info/
.venv/
out/*.json
out/*.log
out/*.aedt*
"""

DOCS_README = """# {name}

先写清这四件事，再写代码：

- 输入是什么（设计对象 / 参数 / 外部文件）；
- 输出是什么（JSON / 网表 / AEDT 模型 / 报告）；
- 谁调用它（CLI / GUI / 测试 / 另一个项目）；
- 哪些目录是生成的，哪些必须能独立拷贝运行。

目录约定见 `Qaotu/_template/README.md`。
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def build(root: Path, name: str, force: bool) -> Path:
    if not name.isidentifier() or keyword.iskeyword(name):
        raise SystemExit(f"包名不合法: {name!r}")
    dest = root / name
    if dest.exists() and any(dest.iterdir()) and not force:
        raise SystemExit(f"目录已存在且非空: {dest}（要覆盖请加 --force）")

    for part in PACKAGE_DIRS:
        (dest / part).mkdir(parents=True, exist_ok=True)
        if part not in ("docs", "out"):
            _write(dest / part / "__init__.py", INIT_BODY.format(name=name, part=part))

    _write(dest / "__init__.py",
           f'# -*- coding: utf-8 -*-\n"""``{name}`` 项目。"""\n\n__version__ = "0.1.0"\n')
    _write(dest / "__main__.py", MAIN_TEMPLATE.format(name=name))
    _write(dest / "spec.py", SPEC_TEMPLATE.format(name=name))
    _write(dest / "cli" / "run.py", RUN_TEMPLATE.format(name=name))
    _write(dest / "docs" / "README.md", DOCS_README.format(name=name))
    _write(dest / ".gitignore", GITIGNORE)
    (dest / "out" / ".gitkeep").write_text("", encoding="utf-8")
    return dest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成项目骨架")
    ap.add_argument("name", help="包名（Python identifier）")
    ap.add_argument("--root", default=".", help="生成到哪个目录下（默认当前目录）")
    ap.add_argument("--force", action="store_true", help="允许写入已存在的非空目录")
    args = ap.parse_args(argv)

    dest = build(Path(args.root).resolve(), args.name, args.force)
    print(f"[scaffold] {dest}")
    for p in sorted(dest.rglob("*")):
        if p.is_file():
            print("  " + str(p.relative_to(dest)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
