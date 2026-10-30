"""Build the Vertex AI supervised-tuning files from the benchmark, keeping test questions out.

Sources, each turned into Vertex's JSONL format (one example per line):

    {"systemInstruction": {"role": "system", "parts": [{"text": ...}]},
     "contents": [{"role": "user", "parts": [{"text": ...}]}, {"role": "model", "parts": [{"text": ...}]}]}

  1. benchmark/qa_finetune.jsonl (63 chat examples). 61 of them are benchmark questions that the split
     puts in test, so only the rest can be trained on.
  2. benchmark/record/questions_ms3_kaijie_cc.json, train and validation splits only: the question plus a
     "Data:" section built from the item's verified key facts, window and definitions (the same layout as
     qa_finetune.jsonl), and the reviewed reference answer as the model turn. Clarify items have no Data
     section, which is how the system prompt tells the model to ask instead of answer.
  3. Optionally eval/benchmark/v1/sft_trajectories_v1.jsonl (tool-calling trajectories of the earlier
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

KCC_FILE = "questions_ms3_kaijie_cc.json"
WORD = re.compile(r"[a-z0-9]+")


def norm(text: str) -> str:
    return " ".join(WORD.findall(text.lower()))


def system_prompt(qa_finetune: list[dict]) -> str:
    """The system prompt of qa_finetune.jsonl, so every source trains the same instruction."""
    prompts = {m["content"] for r in qa_finetune for m in r["messages"] if m["role"] == "system"}
    if len(prompts) != 1:
        raise ValueError(f"expected one system prompt in qa_finetune.jsonl, found {len(prompts)}")
    return prompts.pop()


def example(system: str, turns: list[tuple[str, list[dict]]]) -> dict:
    """turns: (role, parts) with role user/model; consecutive turns of the same role are merged."""
    contents = []
    for role, parts in turns:
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": list(parts)})
    return {"systemInstruction": {"role": "system", "parts": [{"text": system}]}, "contents": contents}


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


def data_section(q: dict, as_of: str) -> str:
    """The 'Data:' block of qa_finetune.jsonl, filled from a benchmark item's verified fields."""
    facts = q.get("key_facts") or []
    if not facts:
        return ""
    sqls = q.get("evidence_sql") or []

    def from_docs(f):
        i = f.get("sql_index")
        return isinstance(i, int) and 0 <= i < len(sqls) and "d.docs" in sqls[i]

    w = q.get("window") or {}
    lines = ["Data:", f"as_of: {as_of}; window: {w.get('start')} to {w.get('end')}"
             + (f" ({w['rule']})" if w.get("rule") else "")]
    if q.get("definitions"):
        lines.append("Definitions: " + "; ".join(f"{k} = {v}" for k, v in q["definitions"].items()))
    metric = [f["fact"] for f in facts if not from_docs(f)]
    docs = [f["fact"] for f in facts if from_docs(f)]
    if metric:
        lines += ["Facts from the metrics database:"] + [f"- {x}" for x in metric]
    if docs:
        lines += ["Facts from the documents (README, release notes, Hacker News):"] + [f"- {x}" for x in docs]
    return "\n".join(lines)


def kcc_examples(bench: dict, system: str, split: dict, test_texts: set[str]):
    as_of = bench["snapshot_date"]
    for q in bench["questions"]:
        where = split["assignments"].get(q["id"])
        if where not in ("train", "validation"):
            yield q["id"], where or "unassigned", None, q.get("expected_behavior")
            continue
        if norm(q["question"]) in test_texts:
            yield q["id"], "same question text in test", None, q.get("expected_behavior")
            continue
        data = data_section(q, as_of)
        user = q["question"] + (f"\n\n{data}" if data else "")
        yield q["id"], where, example(system, [("user", [{"text": user}]), ("model", [{"text": q["reference_answer"]}])]), \
            q.get("expected_behavior")


def qa_finetune_examples(rows: list[dict], system: str, split: dict, test_texts: set[str]):
    for r in rows:
        where = split["assignments"].get(r["id"], "train")   # ids that are not benchmark questions may be trained on
        user = next(m["content"] for m in r["messages"] if m["role"] == "user")
        if where == "test" or norm(user.split("\n\nData:")[0]) in test_texts:
            yield r["id"], "test", None, r["metadata"].get("behavior")
            continue
        turns = [("user" if m["role"] == "user" else "model", [{"text": m["content"]}])
                 for m in r["messages"] if m["role"] != "system"]
        yield r["id"], where, example(system, turns), r["metadata"].get("behavior")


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


def build(root: Path, split: dict, out_dir: Path, trajectories: Path | None = None) -> dict:
    record = root / "benchmark/record"
    qa_rows = [json.loads(l) for l in (root / "benchmark/qa_finetune.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    system = system_prompt(qa_rows)
    test_texts = set()
    for path in record.glob("questions_*.json"):
        for q in json.loads(path.read_text(encoding="utf-8"))["questions"]:
            if split["assignments"].get(q["id"]) == "test":
                test_texts.add(norm(q["question"]))

    sources = {"qa_finetune": qa_finetune_examples(qa_rows, system, split, test_texts),
               "kaijie_cc": kcc_examples(json.loads((record / KCC_FILE).read_text(encoding="utf-8")), system, split, test_texts)}
    files = {"sft": {"train": [], "validation": []}, "fc": {"train": [], "validation": []}}
    used, left_out = Counter(), []
    behaviours = Counter()
    for name, gen in sources.items():
        for item_id, where, ex, behaviour in gen:
            if ex is None:
                left_out.append({"source": name, "id": item_id, "reason": where})
                continue
            check(ex)
            files["sft"][where].append(ex)
            used[f"{name}/{where}"] += 1
            behaviours[f"{where}/{behaviour}"] += 1
    if trajectories:
        rows = [json.loads(l) for l in trajectories.read_text(encoding="utf-8").splitlines() if l.strip()]
        for item_id, where, ex, behaviour in trajectory_examples(rows, split, test_texts):
            if ex is None:
                left_out.append({"source": "trajectories_v1", "id": item_id, "reason": where})
                continue
            check(ex)
            files["fc"][where].append(ex)
            used[f"trajectories_v1/{where}"] += 1

    out_dir.mkdir(parents=True, exist_ok=True)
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
                "format": "Vertex AI supervised tuning JSONL (systemInstruction + contents, roles user/model)"}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8", newline="\n")
    return manifest
