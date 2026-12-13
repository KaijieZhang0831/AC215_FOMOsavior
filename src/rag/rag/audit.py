"""Review of what the vector index holds: every chunk is read and checked against the content rules.

  python -m rag audit                                  the store in FOMO_CHROMA_PATH
  python -m rag audit --chroma data/vector_db          another store folder
  python -m rag audit --archive vector_db_<time>.tar.gz    a published archive (a file, or gs://...):
                                                       unpacked into a temporary folder and removed after
  ... --out report.json                                also write the whole report as JSON
  ... --examples 20                                    documents listed per rule (default 15)

The index is built from public text (READMEs, release notes, HN stories) that nobody reads before it is
indexed. This command reads every chunk of a store and counts what the rules in content_rules.py match:

  filtered   what the agent's content filter withholds from prompts and from the sources of a response
  review     broader words the filter leaves alone on purpose, for a person to look at

It runs no query and loads no embedding model: it needs neither the network nor a model. The report names
documents (id, type, title, address, repository) and the words that matched, never the text itself, so it
can be kept in the repository.

What it cannot say: a rule is a list of words. Text that is harmful without using one of them is not
found, and a match does not make a document harmful.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from chromadb.api.models.Collection import Collection

from rag.content_rules import FILTERED, REVIEW, blocked_repo

BATCH = 2000          # chunks read from the store at a time
DEFAULT_EXAMPLES = 15
TEXT_FIELDS = ("title", "section", "repo_name", "source_url")   # metadata that is shown or sent with a chunk


class _Rule:
    """Counts for one rule: chunks, the documents they belong to and the words that matched."""

    def __init__(self):
        self.chunks = 0
        self.per_doc: Counter = Counter()
        self.terms: Counter = Counter()
        self.terms_per_doc: dict[str, Counter] = defaultdict(Counter)
        self.by_doc_type: Counter = Counter()

    def add(self, doc: str, doc_type: str, terms: list[str]) -> None:
        self.chunks += 1
        self.per_doc[doc] += 1
        self.by_doc_type[doc_type] += 1
        for term in terms:
            self.terms[term] += 1
            self.terms_per_doc[doc][term] += 1

    def summary(self, documents: dict[str, dict], examples: int) -> dict:
        listed = [{**documents[doc], "chunks": n, "words": [t for t, _ in self.terms_per_doc[doc].most_common(5)]}
                  for doc, n in sorted(self.per_doc.items(), key=lambda kv: (-kv[1], kv[0]))[:examples]]
        return {"chunks": self.chunks, "documents": len(self.per_doc), "by_doc_type": dict(self.by_doc_type),
                "words": dict(self.terms.most_common(15)), "top_documents": listed}


def _matches(pattern, text: str) -> list[str]:
    """The matched words, lower-cased and with whitespace collapsed (one entry per distinct word)."""
    return sorted({" ".join(m.group(0).lower().split()) for m in pattern.finditer(text)})


def audit(collection: Collection, examples: int = DEFAULT_EXAMPLES, batch: int = BATCH) -> dict:
    """Read every chunk of `collection` and count what the content rules match (module docstring)."""
    rules: dict[str, _Rule] = {name: _Rule() for name in (*FILTERED, "blocked_repo", *REVIEW)}
    documents: dict[str, dict] = {}
    by_doc_type: Counter = Counter()
    filtered_chunks, filtered_docs = 0, set()
    total = offset = 0
    while True:
        page = collection.get(limit=batch, offset=offset, include=["documents", "metadatas"])
        ids = page["ids"]
        if not ids:
            break
        offset += len(ids)
        for chunk_id, text, meta in zip(ids, page["documents"], page["metadatas"]):
            meta = meta or {}
            total += 1
            doc = str(meta.get("doc_id") or chunk_id.split("::")[0])
            doc_type = str(meta.get("doc_type") or "unknown")
            if doc not in documents:
                documents[doc] = {"doc_id": doc, "doc_type": doc_type, "title": meta.get("title") or "",
                                  "source_url": meta.get("source_url") or "", "repo_name": meta.get("repo_name") or ""}
                by_doc_type[doc_type] += 1
            # everything of the chunk that can be shown or sent: its text and the fields stored next to it
            whole = "\n".join([text or "", *(str(meta.get(f) or "") for f in TEXT_FIELDS)])
            withheld = False
            for name, pattern in FILTERED.items():
                found = _matches(pattern, whole)
                if found:
                    rules[name].add(doc, doc_type, found)
                    withheld = True
            if blocked_repo(meta.get("repo_name")):
                rules["blocked_repo"].add(doc, doc_type, [str(meta["repo_name"]).lower()])
                withheld = True
            if withheld:
                filtered_chunks += 1
                filtered_docs.add(doc)
            for name, pattern in REVIEW.items():
                found = _matches(pattern, whole)
                if found:
                    rules[name].add(doc, doc_type, found)
    share = round(filtered_chunks / total, 5) if total else 0.0
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "collection": collection.name,
        "chunks": total,
        "documents": len(documents),
        "documents_by_type": dict(by_doc_type),
        "filtered": {"chunks": filtered_chunks, "documents": len(filtered_docs), "share_of_chunks": share,
                     "rules": {name: rules[name].summary(documents, examples) for name in (*FILTERED, "blocked_repo")}},
        "review": {name: rules[name].summary(documents, examples) for name in REVIEW},
        "patterns": {**{f"filtered.{n}": p.pattern for n, p in FILTERED.items()},
                     **{f"review.{n}": p.pattern for n, p in REVIEW.items()}},
    }


def unpack_archive(archive: str, target: Path) -> dict:
    """Unpack a published index archive (a local .tar.gz or gs://...) into `target`; what was unpacked."""
    from rag.fetch_index import fetch_index

    if archive.startswith("gs://"):
        return fetch_index(archive, target)

    def local(uri: str, dest: Path) -> None:
        try:
            os.symlink(Path(uri).resolve(), dest)   # the archive is large: read it in place
        except OSError:
            shutil.copyfile(uri, dest)
    return fetch_index(archive, target, download=local)


def format_report(report: dict) -> str:
    lines = [f"index: {report.get('index') or report['collection']}",
             f"chunks: {report['chunks']}   documents: {report['documents']}   "
             + "  ".join(f"{t}: {n}" for t, n in sorted(report["documents_by_type"].items())),
             "",
             f"FILTERED (withheld by the agent's content filter): {report['filtered']['chunks']} chunks "
             f"in {report['filtered']['documents']} documents "
             f"({report['filtered']['share_of_chunks']:.2%} of the chunks)"]

    def rows(group: dict) -> None:
        for name, r in group.items():
            words = ", ".join(f"{w} ({n})" for w, n in list(r["words"].items())[:6])
            lines.append(f"  {name:<22}{r['chunks']:>8} chunks{r['documents']:>8} documents   {words}")
    rows(report["filtered"]["rules"])
    lines += ["", "REVIEW (not withheld; for a person to look at):"]
    rows(report["review"])
    return "\n".join(lines)


def main(args) -> int:
    import json

    from rag.store import get_chroma_path, get_collection

    info, tmp = None, None
    try:
        if args.archive:
            tmp = tempfile.mkdtemp(prefix="rag-audit-")
            os.environ["FOMO_CHROMA_PATH"] = str(Path(tmp) / "vector_db")
            info = unpack_archive(args.archive, Path(tmp) / "vector_db")
        elif args.chroma:
            os.environ["FOMO_CHROMA_PATH"] = args.chroma
        collection = get_collection()
        if collection.count() == 0:
            print(f"no chunks in {get_chroma_path()}: not an indexed store")
            return 1
        report = audit(collection, examples=args.examples)
        report["index"] = args.archive or get_chroma_path()
        if info:
            report["archive"] = {"name": Path(info["uri"]).name, "bytes": info["bytes"], "sha256": info["sha256"]}
        print(format_report(report))
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"\nreport: {args.out}")
        return 0
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
