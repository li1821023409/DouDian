#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""解开 MCP `evaluate` 的返回，处理「5000 字节截断」这个坑。

背景（2026-10-29 实测）
----------------------
browseros-neo 的 evaluate 结果**超过 5000 字节就会被截断**，并在末尾追加一段提示：

    "st
    Evaluate result truncated at 5000 bytes. Full result (5276 bytes) saved to:
    \\?\\C:\\Users\\...\\.browseros\\tool-output\\evaluate-1793...txt

中文视频名一个字 3 字节，所以列表里只要有 1600 多个汉字就会触发。
被截断的 JSON 拿去 json.loads 会报：

    Invalid control character at: line 1 column 2609 (char 2608)

因为截断提示里有裸换行。这曾导致上传脚本在第 4 批直接崩掉、`confirm()`
根本没执行，整批白传，而外层却以为「上传完成」。

处理办法
--------
1. 看到截断提示就从它给的落盘文件读完整结果（文件里是完整的）；
2. 落盘文件读不到时**抛 TruncatedResult**，绝不静默返回半截 JSON——
   静默半截会让「库内已有」基准偏小，进而重复上传。
"""
import json
import re
from pathlib import Path

# 提示跨两行，用 \s* 兼容换行；路径可能带 \\?\ 扩展长度前缀
TRUNC_RE = re.compile(
    r"Evaluate result truncated at \d+ bytes\.\s*"
    r"Full result \(\d+ bytes\) saved to:\s*(.+?)\s*$",
    re.MULTILINE)

_EXT_PREFIX = ("\\\\?\\", "\\\\.\\")


class TruncatedResult(RuntimeError):
    """结果被截断且拿不到完整内容 —— 必须让调用方失败，不能当空数据用。"""


def _clean_path(raw: str) -> str:
    p = raw.strip().strip('"').strip("'")
    for pref in _EXT_PREFIX:
        if p.startswith(pref):
            p = p[len(pref):]
            break
    return p


def _read_spill(raw: str):
    """按提示里的路径读完整结果。读不到返回 None。"""
    m = TRUNC_RE.search(raw)
    if not m:
        return None
    p = Path(_clean_path(m.group(1)))
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def strip_markers(text: str) -> str:
    """去掉 MCP 套的 untrusted 标记行。"""
    keep = [ln for ln in text.split("\n")
            if not ln.startswith("[UNTRUSTED") and not ln.startswith("[END_UNTRUSTED")]
    return "\n".join(keep).strip()


def unwrap(raw: str) -> str:
    """返回完整的结果文本（必要时改读落盘文件）。"""
    if not raw:
        return ""
    if "Evaluate result truncated at" in raw:
        full = _read_spill(raw)
        if full is None:
            path = TRUNC_RE.search(raw)
            raise TruncatedResult(
                "evaluate 结果超过 5000 字节被截断，且落盘文件读不到："
                f"{path.group(1).strip() if path else '?'}")
        return strip_markers(full)
    return strip_markers(raw)


def loads(raw: str):
    """unwrap + json.loads，一步到位。"""
    return json.loads(unwrap(raw))


def looks_truncated(raw: str) -> bool:
    return bool(raw) and "Evaluate result truncated at" in raw
