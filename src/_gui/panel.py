# -*- coding: utf-8 -*-
"""开发入口：真正可独立拷贝的 panel 仍在 ``out/panel.py``。

``out/`` 必须能单独拷到内网机运行，所以 panel 的完整源码保留在
``out/panel.py``；这里只提供一个包内别名，方便
``python -m Qaotu.src._gui.panel``。改代码请改 ``out/panel.py``。
"""
from __future__ import annotations

import runpy
from pathlib import Path

_TARGET = Path(__file__).resolve().parents[1] / "out" / "panel.py"
runpy.run_path(str(_TARGET), run_name="__main__")
