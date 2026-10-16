"""Text cleaning: markdown in, cleaned markdown out. Deterministic, no models."""
from __future__ import annotations

import html
import re

_INLINE = r"a|b|i|em|strong|span|sup|sub|kbd|code|small|u|s"          # removed without leaving a space
_BLOCK = r"img|p|br|div|picture|source|h\d|center|details|summary|table|thead|tbody|tr|td|th|ul|ol|li|hr|blockquote"


def clean_md(text: str) -> str:
    text = text.replace("\r\n", "\n")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)                       # HTML comments
    text = re.sub(rf"</?(?:{_INLINE})\b[^>]*>", "", text, flags=re.I)          # inline tags
    text = re.sub(rf"</?(?:{_BLOCK})\b[^>]*>", " ", text, flags=re.I)          # block tags
    text = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", "", text)              # badge links
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)                           # images
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return html.unescape(text).strip()


def guess_lang(text: str) -> str:
    """Tiny heuristic: enough CJK characters -> zh, otherwise en."""
    sample = text[:4000]
    cjk = sum(1 for ch in sample if "一" <= ch <= "鿿")
    return "zh" if sample and cjk / len(sample) > 0.2 else "en"
