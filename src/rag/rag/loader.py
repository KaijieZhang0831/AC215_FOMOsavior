from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any


def load_jsonl(path: str) -> list[dict[str, Any]]:
    """
    Load cleaned, versioned documents produced by the corpus.

    Only current document versions (valid_to is null) are returned.
    A path ending in .gz is read compressed (the bucket copy is docs.jsonl.gz).
    """

    file_path = Path(path)

    if not file_path.exists():
        raise FileNotFoundError(f"Document corpus not found: {file_path}")

    documents = []

    opener = gzip.open if file_path.suffix == ".gz" else open

    with opener(file_path, "rt", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue

            doc = json.loads(line)

            # Only index the current version.
            if doc.get("valid_to") is not None:
                continue

            # meta currently arrives as a JSON string in the sample.
            # Parse it here so upstream does not need to change anything.
            meta = doc.get("meta")

            if isinstance(meta, str):
                try:
                    doc["meta"] = json.loads(meta)
                except json.JSONDecodeError:
                    doc["meta"] = {}

            documents.append(doc)

    return documents