# -*- coding: utf-8 -*-
"""控制台编码兜底。

中文 Windows 默认控制台是 GBK/CP936，打印 ``µ``（U+00B5）会抛
``UnicodeEncodeError``，让 ``export`` 在建完设计、写文件之前中断。
这里只把 stdout/stderr 的编码错误策略改为 ``replace``，不改变编码本身：
中文仍然正常，少数不可编码字符显示为 ``?``，但命令不再崩溃。
"""

from __future__ import annotations

import sys


def safe_console() -> None:
    """把 stdout/stderr 的编码错误策略改成 replace；重复调用无副作用。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
