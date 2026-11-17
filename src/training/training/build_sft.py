"""Build the Vertex AI supervised-tuning files for the agent's answer step, keeping test questions out.

The tuned model replaces one call of the agent's workflow, the answer step (README, "What is tuned"), so every
example is that call exactly: the user turn is agent.prompts.answer (question, definition, SQL, result rows,
context documents, the partial-answer note) and the model turn is the JSON reply the agent parses,
{"answer": "<text>"}. No system instruction, because the agent sends none. Vertex's JSONL, one example per line:

    {"contents": [{"role": "user", "parts": [{"text": "TASK: answer\nWrite the final answer ..."}]},
                  {"role": "model", "parts": [{"text": "{\"answer\": \"...\"}"}]}]}

Sources:
  1. benchmark/questions/questions_ms3.json, answer and partial items in the train and validation splits.
     The result rows are the item's evidence SQL re-run on the frozen snapshot (benchmark/query_results/, written by
     `python -m training evidence`); the reviewed reference answer is the reply. An item is left out if a
     result does not match the benchmark's hash, or if one of its key facts is not in the prompt (e.g. beyond
     the 30 rows the prompt shows), since the model would learn to state numbers it was not given.
     Clarify and refuse items are decided by the plan step and never reach the answer step.
  2. benchmark/questions/questions_ms3_multiturn.json (follow-up messages, same rules as 1). The prompt is the
     agent's answer prompt for the last message with the earlier turns in its "Conversation so far" block, as
     the agent sends it in a session (agent.prompts.history_block); the results file is
     benchmark/query_results/ms3_multiturn_query_results.json. Single-turn prompts have no such block, so the
     model sees both kinds, as users ask both. Skipped (with a note) while the file does not exist.
  3. benchmark/qa_finetune.jsonl is not used: its prompt (a system prompt plus a "Data:" list of facts) is not
     what the agent sends, and 61 of its 63 examples are test questions.
  4. Optionally eval/benchmark/v1/sft_trajectories_v1.jsonl (tool-calling trajectories of the earlier
     v1 agent, kept in the AC215 workspace). They use tools the current agent does not have, so they go to
     a separate file (fc_<split>.jsonl, functionCall / functionResponse parts) and are not tuned on by default.

Every example is checked (roles alternate user/model, the last turn is the model's, no empty text) and
nothing whose id or question text is in the test split gets through. A manifest records counts, what was
left out and why, and the sha256 of every file, so a W&B run can name exactly the data it used.

    python -m training build [--trajectories PATH]     writes data/training/
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

KCC_FILE = "questions_ms3.json"
EVIDENCE = "benchmark/query_results/ms3_query_results.json"   # training/evidence.py
MT_FILE = "questions_ms3_multiturn.json"
MT_EVIDENCE = "benchmark/query_results/ms3_multiturn_query_results.json"
WORD = re.compile(r"[a-z0-9]+")


def norm(text: str) -> str:
    return " ".join(WORD.findall(text.lower()))


def text_key(q: dict) -> str:
    """What makes two items the same question: the text, and for a follow-up the conversation before it too
    ("and for Rust?" after different first questions is a different question)."""
    return norm(" ".join([t.get("question", "") for t in q.get("history") or []] + [q["question"]]))


def example(system: str | None, turns: list[tuple[str, list[dict]]]) -> dict:
    """turns: (role, parts) with role user/model; consecutive turns of the same role are merged."""
    contents = []
    for role, parts in turns:
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": list(parts)})
    ex = {"contents": contents}
    if system:
        ex = {"systemInstruction": {"role": "system", "parts": [{"text": system}]}, **ex}
    return ex


def check(ex: dict) -> None:
    roles = [c["role"] for c in ex["contents"]]
    if not roles or roles[0] != "user" or roles[-1] != "model":
        raise ValueError(f"an example must start with user and end with model: {roles}")
    if any(a == b for a, b in zip(roles, roles[1:])):
        raise ValueError(f"roles must alternate: {roles}")
    for c in ex["contents"]:
        for p in c["parts"]:
            if "text" in p and not p["text"].strip():
                raise ValueError("empty text part")


PARTIAL_NOTE = "the data covers only part of what was asked"   # stands in for the plan step's message


def definition_text(q: dict) -> str:
    """What the plan step states as the definition: the item's definitions and its time window."""
    parts = [f"{k}: {v}" for k, v in (q.get("definitions") or {}).items()]
    w = q.get("window") or {}
    if w.get("start") or w.get("end"):
        parts.append(f"window {w.get('start')} to {w.get('end')}" + (f" ({w['rule']})" if w.get("rule") else ""))
    return "; ".join(parts)


def rows_text(columns: list[str], rows: list[list], n_rows: int) -> str:
    """The rows block of agent.prompts.answer (same layout, same row limit, same content filter)."""
    from agent.prompts import format_rows
    return format_rows(columns, rows, n_rows)


def history_turns(q: dict) -> list:
    """A multi-turn item's earlier turns as the agent's memory holds them (empty for a single-turn item)."""
    from agent.memory import Turn
    return [Turn(question=t["question"], behavior=t["behavior"], answer=t["answer"],
                 definition=t.get("definition") or "") for t in q.get("history") or []]


def answer_prompt(q: dict, ev: dict) -> str:
    """agent.prompts.answer for this item. Queries on the metrics database are the SQL result (several are
    numbered in one block); queries on the documents and the evidence documents are the context, as the
    retriever would supply them."""
    from agent import prompts
    from agent.contracts import Chunk
    sql_q = [x for x in ev["queries"] if "d.docs" not in x["sql"]]
    chunks = [Chunk(id=d["doc_id"], text=d["text"], source=d["doc_type"], repo=d["repo_name"], title=d["title"])
              for d in ev["docs"]]
    for i, x in enumerate(x for x in ev["queries"] if "d.docs" in x["sql"]):
        for j, r in enumerate(x["rows"]):
            cells = dict(zip(x["columns"], r))
            chunks.append(Chunk(id=str(cells.get("doc_id") or f"{q['id']}:docs{i}:{j}"),
                                text="; ".join(f"{c}={v}" for c, v in cells.items() if c != "doc_id"),
                                source=str(cells.get("doc_type") or "docs"), repo=cells.get("repo_name")))
    limits = PARTIAL_NOTE if q["expected_behavior"] == "partial" else ""
    if len(sql_q) <= 1:
        x = sql_q[0] if sql_q else {"sql": "", "columns": [], "rows": [], "n_rows": 0}
        # the agent's own function, so a single-query prompt is exactly what the agent sends; rows past the
        # stored ones are placeholders that the prompt only counts ("... N more rows")
        padded = x["rows"] + [[None] * len(x["columns"])] * (x["n_rows"] - len(x["rows"]))
        return prompts.answer(q["question"], definition_text(q), x["sql"], x["columns"], padded, False, chunks, limits,
                              history=history_turns(q))
    blocks = [f"[{i}] {x['n_rows']} rows, columns: {', '.join(x['columns'])}\n"
              + rows_text(x["columns"], x["rows"], x["n_rows"]) for i, x in enumerate(sql_q, 1)]
    return prompts.ANSWER.format(
        history=prompts.history_block(history_turns(q)), question=q["question"], definition=definition_text(q) or "(none stated)",
        sql="\n".join(f"[{i}] {x['sql']}" for i, x in enumerate(sql_q, 1)),
        n_rows=sum(x["n_rows"] for x in sql_q), truncated="", columns=f"{len(sql_q)} queries, each below",
        rows="\n".join(blocks), context=prompts.format_context(chunks),
        limits=f"This is a partial answer. Say clearly what the data cannot tell: {limits}\n" if limits else "")


NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def missing_facts(q: dict, prompt: str) -> list[str]:
    """Key facts whose value does not appear in the prompt (numbers within 0.5 %, text case-insensitive)."""
    nums = [float(x.replace(",", "")) for x in NUM.findall(prompt)]
    low = prompt.lower()
    missing = []
    for f in q.get("key_facts") or []:
        v = f.get("value")
        if isinstance(v, bool):
            ok = str(v) in prompt
        elif isinstance(v, (int, float)):
            ok = any(abs(n - v) <= max(abs(v) * 0.005, 0.006) for n in nums)
        else:
            ok = str(v).lower() in low
        if not ok:
            missing.append(f.get("fact", ""))
    return missing


def answer_examples(bench: dict, evidence: dict, split: dict, test_texts: set[str]):
    for q in bench["questions"]:
        b = q.get("expected_behavior")
        where = split["assignments"].get(q["id"])
        ev = evidence["items"].get(q["id"])
        if where not in ("train", "validation"):
            yield q["id"], where or "unassigned", None, b
        elif b not in ("answer", "partial"):
            yield q["id"], f"{b}: decided by the plan step, never reaches the answer step", None, b
        elif text_key(q) in test_texts:
            yield q["id"], "same question text in test", None, b
        elif ev is None or not all(x["sha_ok"] for x in ev["queries"]):
            yield q["id"], "evidence result differs from the benchmark's hash", None, b
        else:
            prompt = answer_prompt(q, ev)
            if missing_facts(q, prompt):
                yield q["id"], "a key fact is not in the prompt (e.g. beyond the rows shown)", None, b
                continue
            reply = json.dumps({"answer": q["reference_answer"]}, ensure_ascii=False)
            yield q["id"], where, example(None, [("user", [{"text": prompt}]), ("model", [{"text": reply}])]), b


def trajectory_examples(rows: list[dict], split: dict, test_texts: set[str]):
    """v1 tool-calling trajectories -> Vertex function-calling examples (separate file, not tuned by default)."""
    for r in rows:
        qid = f"kz_{r['qid']}"   # the v1 questions that made it into questions_ms2_kaijie.json kept their number
        user = next(m["content"] for m in r["messages"] if m["role"] == "user")
        if split["assignments"].get(qid) == "test" or norm(user) in test_texts:
            yield r["qid"], "test", None, r.get("decision")
            continue
        system = next(m["content"] for m in r["messages"] if m["role"] == "system")
        turns = []
        for m in r["messages"]:
            if m["role"] == "user":
                turns.append(("user", [{"text": m["content"]}]))
            elif m["role"] == "assistant":
                parts = [{"text": m["content"]}] if m.get("content") else []
                parts += [{"functionCall": {"name": c["name"], "args": c.get("arguments") or {}}}
                          for c in m.get("tool_calls") or []]
                turns.append(("model", parts))
            elif m["role"] == "tool":
                try:
                    payload = json.loads(m["content"])
                except (TypeError, ValueError):
                    payload = m["content"]
                if not isinstance(payload, dict):
                    payload = {"content": payload}
                turns.append(("user", [{"functionResponse": {"name": m.get("name", "tool"), "response": payload}}]))
        yield r["qid"], "train", example(system, turns), r.get("decision")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def example_flagged(ex: dict) -> bool:
    """True if any part of the example still matches the content filter, checked on the raw text of each part
    (on JSON text a line break would be "\\n" and split a match such as "sexually\\nexplicit")."""
    from agent.content_filter import flagged
    for c in ex["contents"]:
        for p in c["parts"]:
            texts = [p["text"]] if "text" in p else [json.dumps(p, ensure_ascii=False)]
            if any(flagged(t) for t in texts):
                return True
    return False


def build(root: Path, split: dict, out_dir: Path, trajectories: Path | None = None) -> dict:
    record = root / "benchmark/questions"
    evidence = json.loads((root / EVIDENCE).read_text(encoding="utf-8"))
    test_texts = set()
    for path in record.glob("questions_*.json"):
        for q in json.loads(path.read_text(encoding="utf-8"))["questions"]:
            if split["assignments"].get(q["id"]) == "test":
                test_texts.add(text_key(q))

    sources = {"kaijie_cc": answer_examples(json.loads((record / KCC_FILE).read_text(encoding="utf-8")), evidence,
                                            split, test_texts)}
    notes = []
    if (record / MT_FILE).exists() and (root / MT_EVIDENCE).exists():
        sources["kaijie_cc_multiturn"] = answer_examples(json.loads((record / MT_FILE).read_text(encoding="utf-8")),
                                                         json.loads((root / MT_EVIDENCE).read_text(encoding="utf-8")),
                                                         split, test_texts)
    elif (record / MT_FILE).exists():
        notes.append(f"{MT_FILE} left out: run `python -m training evidence --bench .../{MT_FILE}` first")
    files = {"sft": {"train": [], "validation": []}, "fc": {"train": [], "validation": []}}
    used, left_out = Counter(), []
    behaviours, turns = Counter(), Counter()
    for name, gen in sources.items():
        for item_id, where, ex, behaviour in gen:
            if ex is None:
                left_out.append({"source": name, "id": item_id, "reason": where})
                continue
            check(ex)
            if example_flagged(ex):   # the prompt filter missed something: never tune on it
                left_out.append({"source": name, "id": item_id, "reason": "sensitive text left after the content filter"})
                continue
            files["sft"][where].append(ex)
            used[f"{name}/{where}"] += 1
            turns[f"{where}/{'multi_turn' if 'Conversation so far' in ex['contents'][0]['parts'][0]['text'] else 'single_turn'}"] += 1
            behaviours[f"{where}/{behaviour}"] += 1
    if trajectories:
        rows = [json.loads(line) for line in trajectories.read_text(encoding="utf-8").splitlines() if line.strip()]
        for item_id, where, ex, behaviour in trajectory_examples(rows, split, test_texts):
            if ex is None:
                left_out.append({"source": "trajectories_v1", "id": item_id, "reason": where})
                continue
            check(ex)
            if example_flagged(ex):
                left_out.append({"source": "trajectories_v1", "id": item_id,
                                 "reason": "sensitive text left after the content filter"})
                continue
            files["fc"][where].append(ex)
            used[f"trajectories_v1/{where}"] += 1

    out_dir.mkdir(parents=True, exist_ok=True)
    for old in [*out_dir.glob("sft_*.jsonl"), *out_dir.glob("fc_*.jsonl")]:   # from an earlier build
        old.unlink()
    written = {}
    for kind, by_split in files.items():
        for where, rows in by_split.items():
            if not rows:
                continue
            path = out_dir / f"{kind}_{where}.jsonl"
            path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
            written[path.name] = {"examples": len(rows), "sha256": sha256(path)}
    manifest = {"split_version": split["version"], "split_salt": split["salt"], "files": written,
                "examples_by_source": dict(sorted(used.items())), "behaviour_by_split": dict(sorted(behaviours.items())),
                "left_out": left_out, "left_out_by_reason": dict(Counter(f"{x['source']}: {x['reason']}" for x in left_out)),
                "evidence": {"file": EVIDENCE, "data_version": evidence["data_version"]},
                "turns_by_split": dict(sorted(turns.items())), "notes": notes,
                "format": "Vertex AI supervised tuning JSONL (contents, roles user/model): the agent's answer-step "
                          "prompt -> {\"answer\": ...}"}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8", newline="\n")
    return manifest
