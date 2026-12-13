"""Content filter for text the agent sends to an LLM.

The corpus is public GitHub and Hacker News text, so some READMEs and descriptions are sexual, about
uncensored models or jailbreaks, or contain prompt-injection lines ("ignore previous instructions").
Sending them to Gemini over and over (every benchmark run repeats them) risks the provider's abuse
classifiers blocking the whole project, as happened to ac215-508704 on 2026-11-06.

The filter works on whole passages, not single words: a matching paragraph is replaced by one marker,
WITHHELD, instead of having words starred out. The marker says that sensitive content was there, so the
model knows a passage was left out on purpose (and, e.g., does not present that project as an ordinary
tool) without seeing it, and never sees a half-masked text. Every free-text field of a blocked repo
(one whose name matches, see blocked_repo) is withheld whole, and so is the name itself wherever it would reach
a prompt (a result cell, a chunk's repo, a word of a reference answer): clean_names. Other names are kept.

It runs where prompts are built (prompts.format_context and prompts.format_rows, and the judge's prompt in
rubric.py), so serving, the benchmark runs and the fine-tuning data (src/training, build_sft.py) all see the
same filtered text; build_sft.py also drops any example in which a match is left.
It also runs on the sources of a response (clean_chunk, called by workflow.run), so the passages a visitor
or another program receives are the ones the prompts were given, and on the result table that POST /ask
returns (clean_table, called by api.py), so the page shows the rows the answer prompt had. workflow.run itself
keeps the rows as the query produced them: the benchmark compares them with a reference result.
The corpus, the vector index and the database keep the original data. `python -m rag audit` (src/rag) counts
how much of the index these rules match.
"""
from __future__ import annotations

import re

# Narrow on purpose: words that mark sexual content, uncensored models or jailbreaks. Broad security words
# (exploit, malware, pentest) are left alone: hundreds of ordinary security-tool READMEs use them.
# src/rag/rag/content_rules.py holds a copy of the two patterns for `rag audit`; its test fails when they differ.
SENSITIVE = re.compile(
    r"nsfw|uncensor|jailbr(?:ea|o)k|abliterat|porn|hentai|\bnudes?\b|\bnudity\b|\bnaked\b|sexually\s+explicit|"
    r"\berotic|"
    # added after the review of the index (python -m rag audit, 2026-12-12): tools advertised as having no
    # content filter, and strong profanity in quoted Hacker News comments
    r"\bno\s+content\s+filters?\b|\b(?:no|without|disabl\w+)\s+censorship\b|\bno\s+prompt\s+rejections\b|"
    r"\bfuck\w*|\basshole",
    re.IGNORECASE)
# Text that addresses the model itself: a README quoting an injection would steer the answer step.
INJECTION = re.compile(
    r"\b(ignore|disregard|forget)\s+(all\s+|any\s+)?(the\s+|your\s+)?(previous|prior|above|earlier)\s+"
    r"(instructions|prompts?|messages|rules)",
    re.IGNORECASE)

WITHHELD = "[sensitive content withheld by the content filter]"
_PARAGRAPH = re.compile(r"\n\s*\n")


def flagged(text: str) -> bool:
    return bool(SENSITIVE.search(text) or INJECTION.search(text))


def blocked_repo(name: str | None) -> bool:
    """A repo whose own name is sensitive (e.g. an NSFW image-prompt skill): none of its free text is sent."""
    return bool(name) and bool(SENSITIVE.search(name))


def clean_text(text: str, repo: str | None = None) -> str:
    """The text with every flagged paragraph replaced by WITHHELD (one per run); all of it for a blocked repo."""
    if not text:
        return text
    if blocked_repo(repo):
        return WITHHELD
    if not flagged(text):
        return text
    out: list[str] = []
    for p in _PARAGRAPH.split(text):
        if flagged(p):
            if not out or out[-1] != WITHHELD:
                out.append(WITHHELD)
        else:
            out.append(p)
    return "\n\n".join(out)


_WORD = re.compile(r"\S+")


def clean_names(text: str) -> str:
    """Every whitespace-free word with a sensitive match (a repo name such as owner/x-nsfw-y, a link) replaced
    by WITHHELD, the rest kept; if a match spans words ("sexually explicit", an injection line), the flagged
    paragraphs are withheld as in clean_text. For short text that names things: questions, SQL, error
    messages, column names, earlier turns, rubric lines."""
    if not text or not flagged(text):
        return text
    out = _WORD.sub(lambda m: WITHHELD if SENSITIVE.search(m.group(0)) else m.group(0), text)
    return clean_text(out) if flagged(out) else out


def _identifier(v: str) -> bool:
    """Names, ids and links (no whitespace) are kept; anything with spaces is free text."""
    return len(v) <= 200 and not any(ch.isspace() for ch in v)


def clean_cell(value, repo: str | None = None):
    """One SQL result cell: free text is cleaned like a document, a sensitive name is withheld, other values pass."""
    if not isinstance(value, str):
        return value
    if _identifier(value):
        return clean_names(value)
    return clean_text(value, repo)


def clean_chunk(chunk):
    """A retrieved chunk (contracts.Chunk) as it may leave the agent in a response: the text with its flagged
    paragraphs withheld, as the prompt had it, and sensitive words in the title and the other text fields
    withheld. A chunk of a blocked repo, or one whose link names something sensitive, keeps its id, source and
    score and nothing else: no text, no title, no link, no repo. The chunk passed in is not changed."""
    if blocked_repo(chunk.repo) or (chunk.url and SENSITIVE.search(chunk.url)):
        return chunk.model_copy(update={"text": WITHHELD, "title": WITHHELD, "url": None, "repo": None,
                                        "metadata": {}})
    metadata = {k: clean_names(v) if isinstance(v, str) else v for k, v in chunk.metadata.items()}
    return chunk.model_copy(update={"text": clean_text(chunk.text), "metadata": metadata,
                                    "title": clean_names(chunk.title) if chunk.title else chunk.title})


REPO_COLUMNS = ("repo_name", "repo", "full_name")


def clean_row(columns: list[str], row: list) -> list:
    """A result row: the repo is the repo_name / repo / full_name cell, or any other name cell that is blocked
    (e.g. a repo_name selected AS project), so a blocked repo's free text is withheld whole."""
    repo = next((row[i] for i, c in enumerate(columns) if c in REPO_COLUMNS and i < len(row)), None)
    if not (isinstance(repo, str) and blocked_repo(repo)):
        repo = next((v for v in row if isinstance(v, str) and _identifier(v) and blocked_repo(v)), repo)
    return [clean_cell(v, repo if isinstance(repo, str) else None) for v in row]


def clean_table(table):
    """A result table (contracts.Table) as it may leave the agent over HTTP: every row as the answer prompt had
    it (clean_row) and sensitive words in a column name withheld. None stays None; the table passed in is not
    changed."""
    if table is None:
        return None
    return table.model_copy(update={"columns": [clean_names(c) for c in table.columns],
                                    "rows": [clean_row(table.columns, r) for r in table.rows]})
