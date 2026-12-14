"""The corpus's areas as the website names them: for the planner's schema notes (schema_context.py) and for the
fixed queries of fastpath.py.

config/areas.yaml is the one place where areas are defined. The agent image is built from src/agent alone, so
the file is copied, unchanged, to agent/data/areas.yaml; tests/test_areas.py fails when the copy differs from
config/areas.yaml (copy it again then: `cp config/areas.yaml src/agent/agent/data/areas.yaml`) and when a name
differs from the one the website shows (src/frontend/src/domains.json, written by training/domains.py from the
same file).

An area has an id (the value of repo_trends.area and repos.domain), a name (what the website shows: the
description up to " - ", the rule of training/domains.py) and a description (the whole line).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

AREAS_FILE = Path(__file__).resolve().parent / "data" / "areas.yaml"
log = logging.getLogger("agent.areas")


@dataclass(frozen=True)
class Area:
    id: str
    name: str
    description: str

    @property
    def detail(self) -> str:
        """The description after the name ("" when it has none)."""
        return self.description.split(" - ", 1)[1].strip() if " - " in self.description else ""


def page_name(area_id: str, description: str) -> str:
    """The name the website shows for an area (training/domains.py): its description up to " - "."""
    return description.split(" - ")[0].strip() or area_id.replace("-", " ")


def parse(text: str) -> tuple[Area, ...]:
    """The areas of an areas.yaml text, in the file's order."""
    found = (yaml.safe_load(text) or {}).get("areas") or {}
    out = []
    for area_id, cfg in found.items():
        description = ((cfg or {}).get("description") or "").strip()
        out.append(Area(str(area_id), page_name(str(area_id), description), description))
    return tuple(out)


@lru_cache(maxsize=None)
def load(path: str | None = None) -> tuple[Area, ...]:
    """The areas of agent/data/areas.yaml (or `path`). () if the file is missing: the agent then answers as before,
    with the bare ids the data holds, and says so in its log."""
    p = Path(path) if path else AREAS_FILE
    try:
        return parse(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.warning("no area names: %s is missing (copy config/areas.yaml there)", p)
        return ()


def by_id() -> dict[str, Area]:
    return {a.id: a for a in load()}
