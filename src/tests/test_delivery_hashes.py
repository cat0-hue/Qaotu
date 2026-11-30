# -*- coding: utf-8 -*-
"""交付文件哈希守卫：``VARIABLES.md`` 的字节数与 sha256 必须和实际文件一致。

重导网表或改 ``build_hfss.py`` 后都要同步这张表。这一版里它被漏改过多次，
手工核对不可靠，所以做成门禁。

用法（仓库根目录）::

    PYTHONPATH=projects python projects/Qaotu/src/tests/test_delivery_hashes.py
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from Qaotu.src.tests.arch_hooks import run_as_script

SRC = Path(__file__).resolve().parents[1]
VARIABLES = SRC / "VARIABLES.md"

# | `name` | 7 153 862 | `sha256` |
ROW = re.compile(
    r"^\|\s*`([^`]+)`\s*\|\s*([\d][\d\s,]*)\s*\|\s*`([0-9a-fA-F]{64})`\s*\|\s*$",
    re.M)
SUMMARY_SIZE = re.compile(r"^\|\s*文件大小 \(B\)\s*\|\s*([\d][\d,]*)\s*\|", re.M)
SUMMARY_SHA = re.compile(r"^\|\s*SHA256\s*\|\s*`([0-9a-fA-F]{64})`\s*\|", re.M)


def _num(text: str) -> int:
    return int(re.sub(r"[\s,]", "", text))


def test_variables_hashes_match_files():
    text = VARIABLES.read_text(encoding="utf-8")
    rows = ROW.findall(text)
    assert rows, "VARIABLES.md 里没有找到 `文件名 | 字节 | sha256` 行"
    bad = []
    for name, size_txt, sha in rows:
        path = SRC / "out" / name
        if not path.is_file():
            bad.append(f"{name}: 文件不存在 {path}")
            continue
        data = path.read_bytes()
        real_size, real_sha = len(data), hashlib.sha256(data).hexdigest()
        if _num(size_txt) != real_size:
            bad.append(f"{name}: 字节 {_num(size_txt)} != 实际 {real_size}")
        if sha.lower() != real_sha:
            bad.append(f"{name}: sha256 {sha[:8]}… != 实际 {real_sha[:8]}…")
    assert not bad, "VARIABLES.md 与文件不一致：" + "；".join(bad)


def test_summary_matches_u10_delivery_row():
    """“当前导出结果”表是 u10 的另一份副本，不能漂。"""
    text = VARIABLES.read_text(encoding="utf-8")
    m = re.search(
        r"^\|\s*`u10_netlist\.json`\s*\|\s*([\d][\d\s,]*)\s*\|\s*`([0-9a-fA-F]{64})`\s*\|",
        text, re.M)
    assert m, "缺 u10_netlist.json 的交付行"
    size_txt, sha = m.groups()
    s = SUMMARY_SIZE.search(text)
    h = SUMMARY_SHA.search(text)
    assert s and h, "缺“当前导出结果”的 文件大小/SHA256 行"
    assert _num(s.group(1)) == _num(size_txt), (s.group(1), size_txt)
    assert h.group(1).lower() == sha.lower(), (h.group(1), sha)


if __name__ == "__main__":
    run_as_script(globals())
