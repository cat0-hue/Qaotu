# -*- coding: utf-8 -*-
"""GUI 组件入口自检：Library 面板点开 level5 的每个器件都要能建参数窗。

回归的问题（Windows 中文环境）：

    Path(filepath).read_text()

没有指定编码，默认走系统 locale（cp936/GBK）。上游组件源码是纯 ASCII，
所以看不出问题；本项目组件带中文注释，UTF-8 字节按 GBK 解码直接
``UnicodeDecodeError``，GUI 里表现为点组件弹 "Error while trying to
instantiate object"。

在仓库根目录运行（无需显示器，走 Qt offscreen）::

    .venv\\Scripts\\python.exe projects/qsim8/tests/test_gui_component.py
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

COMPONENT_DIR = (Path(__file__).resolve().parents[3]
                 / "src" / "qiskit_metal" / "qlibrary" / "level5")


def test_component_sources_are_utf8():
    """每个组件文件都必须能按 UTF-8 读回（GUI 源码页/参数窗都这么读）。"""
    files = sorted(p for p in COMPONENT_DIR.glob("*.py") if p.name != "__init__.py")
    assert files, f"{COMPONENT_DIR} 下没有组件文件"
    for p in files:
        p.read_text(encoding="utf-8")


def test_library_icons():
    """Library 树的图标/显示名来自源码里的 ``.. image::`` / ``.. meta::``。"""
    import qiskit_metal

    imgs = Path(qiskit_metal.__file__).parent / "_gui" / "_imgs" / "components"
    from qiskit_metal._gui.utility.utils import findProperty

    files = sorted(p for p in COMPONENT_DIR.glob("*.py") if p.name != "__init__.py")
    for path in files:
        image = findProperty(str(path), r"\.\. image::[\r\n]+([^\r\n]+)")
        assert image, f"{path.name}: 缺少 '.. image::' 指令"
        png = imgs / image[0].lstrip()
        assert png.is_file(), f"{path.name}: 图标不存在 {png}"

        desc = findProperty(
            str(path), r"\.\. meta::[\r\n]+[ \t]*:description:\s*([^\r\n]+)")
        assert desc, f"{path.name}: 缺少 '.. meta:: :description:'"
        print(f"[icon] {path.name:24s} -> {png.name}  \"{desc[0].lstrip()}\"")


def test_parameter_entry_window():
    """走 GUI 的真实路径：绝对文件路径 → 类 → ParameterEntryWindow。"""
    from PySide6.QtWidgets import QApplication

    from qiskit_metal.designs import DesignFlipChip
    from qiskit_metal._gui.utility.utils import class_from_abs_file_path
    from qiskit_metal._gui.widgets.create_component_window.parameter_entry_window import (
        ParameterEntryWindow,
    )
    from qiskit_metal.qlibrary.core import QComponent

    app = QApplication.instance() or QApplication([])  # noqa: F841
    design = DesignFlipChip({}, overwrite_enabled=True)

    files = sorted(p for p in COMPONENT_DIR.glob("*.py") if p.name != "__init__.py")
    for path in files:
        cls = class_from_abs_file_path(str(path))
        assert cls is not None, f"{path.name}: 解析不到 QComponent 子类"
        assert issubclass(cls, QComponent), f"{path.name}: {cls} 不是 QComponent"

        window = ParameterEntryWindow(cls, design)
        try:
            window.setup_pew()      # 读源码 + 生成参数树
        finally:
            window.close_window()
        print(f"[gui] {path.name:24s} -> {cls.__name__}")


if __name__ == "__main__":
    test_component_sources_are_utf8()
    print("OK  test_component_sources_are_utf8")
    test_library_icons()
    print("OK  test_library_icons")
    test_parameter_entry_window()
    print("OK  test_parameter_entry_window")
    print("RESULT: PASS")
