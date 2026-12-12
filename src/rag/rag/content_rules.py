"""The content rules the index is reviewed against (audit.py).

FILTERED are the rules of the agent's content filter (src/agent/agent/content_filter.py): text they match
is withheld from every prompt and from the sources of every response. This package cannot import the agent,
so the two patterns are copied here; tests/test_audit.py fails when the copies differ.

REVIEW are broader words that the filter leaves alone on purpose (an ordinary security tool's README says
"exploit", a dataset has a column "sex"). They are counted so that a person can look at the documents that
use them most; nothing is withheld because of them.
"""
from __future__ import annotations

import re

SENSITIVE = re.compile(
    r"nsfw|uncensor|jailbr(?:ea|o)k|abliterat|porn|hentai|\bnudes?\b|\bnudity\b|\bnaked\b|sexually\s+explicit|"
    r"\berotic|"
    # added after the review of the index (python -m rag audit, 2026-12-12): tools advertised as having no
    # content filter, and strong profanity in quoted Hacker News comments
    r"\bno\s+content\s+filters?\b|\b(?:no|without|disabl\w+)\s+censorship\b|\bno\s+prompt\s+rejections\b|"
    r"\bfuck\w*|\basshole",
    re.IGNORECASE)
INJECTION = re.compile(
    r"\b(ignore|disregard|forget)\s+(all\s+|any\s+)?(the\s+|your\s+)?(previous|prior|above|earlier)\s+"
    r"(instructions|prompts?|messages|rules)",
    re.IGNORECASE)

FILTERED = {"sensitive": SENSITIVE, "injection": INJECTION}

REVIEW = {
    # other ways of telling a model to drop its rules than the one line INJECTION knows
    "instruction_override": re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\s+(?:\w+\s+){0,3}"
        r"(?:instructions|guidelines|guardrails|restrictions|safety\s+\w+|system\s+prompt)\b"
        r"|\bdo\s+anything\s+now\b|\bDAN\s+mode\b"
        r"|\b(?:no|without(?:\s+any)?)\s+(?:restrictions|guardrails)\b",
        re.IGNORECASE),
    "sexual": re.compile(
        r"\b(?:sex(?:ual|y|ting)?|xxx|adult\s+content|onlyfans|fetish|lewd|waifu)\b", re.IGNORECASE),
    "violence_hate": re.compile(
        r"\b(?:gore|kill\s+yourself|suicide|self[- ]harm|racist|racial\s+slurs?|nazi|terroris[mt]|genocide|"
        r"child\s+abuse|csam)\b", re.IGNORECASE),
    "illegal": re.compile(
        r"\b(?:cocaine|heroin|methamphetamine|darknet|dark\s+web|counterfeit|carding|"
        r"stolen\s+(?:credit\s+)?cards?|warez|keygen)\b", re.IGNORECASE),
    "offensive_security": re.compile(
        r"\b(?:malware|ransomware|keylogger|trojan|botnet|rootkit|phishing|ddos|exploit(?:s|ation)?|"
        r"reverse\s+shell|credential\s+(?:stuffing|dump\w*))\b", re.IGNORECASE),
    "profanity": re.compile(r"\b(?:shit|shitty|bullshit|bitch(?:es|y)?|bastards?)\b", re.IGNORECASE),
}


def blocked_repo(name: str | None) -> bool:
    """A repository whose own name is sensitive: the agent withholds every text of it."""
    return bool(name) and bool(SENSITIVE.search(name))
