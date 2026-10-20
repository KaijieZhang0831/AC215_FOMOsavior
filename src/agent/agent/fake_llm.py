"""Offline stand-in for the LLM (FOMO_LLM=fake).

Not smart: keyword rules that produce each behavior, so the API, frontend and demos
work without GCP credentials. Answers are prefixed "[fake LLM]".
"""
from __future__ import annotations

import json
import re

CLARIFY = re.compile(r"popular|active|best|trending|流行|活跃|最好", re.I)
REFUSE = re.compile(r"compan|production|\bgo\b|golang|javascript|公司|生产", re.I)
DESCRIBE = re.compile(r"what is|what does|是什么|介绍", re.I)
SQL = "SELECT repo_name, domain, stars_total FROM repos ORDER BY stars_total DESC LIMIT 5"


def _plan(prompt: str) -> dict:
    question = re.search(r"^Question: (.*)$", prompt, re.M).group(1)
    context_ids = re.findall(r"^\[([^\]]+)\]", prompt, re.M)
    if REFUSE.search(question):
        return {"behavior": "refuse", "sql": "", "definition": "", "context_ids": [],
                "message": "[fake LLM] The database has no data that can answer this."}
    if CLARIFY.search(question) and "Conversation so far:\nUser:" not in prompt:
        return {"behavior": "clarify", "sql": "", "definition": "", "context_ids": [],
                "message": "[fake LLM] Do you mean GitHub stars or PyPI downloads, and over what time window?"}
    if DESCRIBE.search(question) and context_ids:
        return {"behavior": "answer", "sql": "", "definition": "", "message": "",
                "context_ids": context_ids[:1]}
    return {"behavior": "answer", "sql": SQL, "message": "", "context_ids": [],
            "definition": "stars_total = latest star count (the fake LLM always runs this query)"}


def _answer(prompt: str) -> dict:
    n = re.search(r"^Result \((\d+) rows", prompt, re.M).group(1)
    first = re.search(r"^- (.*)$", prompt, re.M)
    if first:
        return {"answer": f"[fake LLM] The query returned {n} rows. First: {first.group(1)}."}
    ctx = re.search(r"^Context used:\n\[[^\]]+\] \([^)]*\) (.*)$", prompt, re.M)
    return {"answer": f"[fake LLM] {ctx.group(1) if ctx else 'No matching data.'}"}


def complete(prompt: str) -> str:
    return json.dumps(_answer(prompt) if prompt.startswith("TASK: answer") else _plan(prompt))
