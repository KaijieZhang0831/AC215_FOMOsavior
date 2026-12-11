"""Load the area list (config/areas.yaml). People define areas; the program picks the projects."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONFIG_PATH = Path(os.environ.get("FOMO_AREAS", "config/areas.yaml"))


@dataclass
class Area:
    name: str
    description: str = ""
    topics: list[str] = field(default_factory=list)
    seeds: list[str] = field(default_factory=list)   # owner/name, always members
    keywords: list[str] = field(default_factory=list)  # phrases searched in name/description (the topics, de-hyphenated, are always used)


def load_areas(path: Path | str = CONFIG_PATH) -> list[Area]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return [Area(name=name, description=a.get("description", "") or "", topics=list(a.get("topics") or []),
                 seeds=list(a.get("seeds") or []), keywords=list(a.get("keywords") or []))
            for name, a in raw["areas"].items()]
