"""Text cleaning: markdown in, cleaned markdown out. Deterministic, no models.

What counts as HTML residue is defined once here (RESIDUE) and used by the contract, the metrics and
the checks, so they cannot disagree: a complete <img ...> tag or a complete <!-- ... --> comment.
`<imgui.h>` in a C++ release note or a bare "<!--" quoted in prose are content, not residue.
"""
from __future__ import annotations

import html
import re

_INLINE = r"a|b|i|em|strong|span|sup|sub|kbd|code|small|u|s"          # removed without leaving a space
_BLOCK = r"img|p|br|div|picture|source|h\d|center|details|summary|table|thead|tbody|tr|td|th|ul|ol|li|hr|blockquote"
_ATTRS = r"""(?:"[^"]*"|'[^']*'|[^'">])*"""                               # attributes, allowing '>' inside quotes
_INLINE_TAG = re.compile(rf"</?(?:{_INLINE})\b{_ATTRS}>", re.I)
_BLOCK_TAG = re.compile(rf"</?(?:{_BLOCK})\b{_ATTRS}>", re.I)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_BADGE = re.compile(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
RESIDUE = re.compile(rf"<img\s{_ATTRS}>|<!--.*?-->", re.I | re.S)


def _pass(text: str) -> str:
    text = _COMMENT.sub("", text)
    text = _INLINE_TAG.sub("", text)
    text = _BLOCK_TAG.sub(" ", text)
    text = _BADGE.sub("", text)
    text = _IMAGE.sub("", text)
    return text


def clean_md(text: str) -> str:
    text = text.replace("\r\n", "\n")
    for _ in range(3):                      # removing a tag can expose another one ('<i<img x>mg y>'); repeat until stable
        new = _pass(text)
        if new == text:
            break
        text = new
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return html.unescape(text).strip()


def has_html_residue(text: str) -> bool:
    return bool(RESIDUE.search(text))


def guess_lang(text: str) -> str:
    """Tiny heuristic: enough CJK characters -> zh, otherwise en."""
    sample = text[:4000]
    cjk = sum(1 for ch in sample if 0x4E00 <= ord(ch) <= 0x9FFF)
    return "zh" if sample and cjk / len(sample) > 0.2 else "en"
