"""Load the curated domain list (config/domains.yaml)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONFIG_PATH = Path(os.environ.get("FOMO_DOMAINS", "config/domains.yaml"))


@dataclass
class Domain:
    name: str
    repos: list[str]
    packages: dict[str, str] = field(default_factory=dict)  # pypi name -> owner/repo


def load_domains(path: Path | str = CONFIG_PATH) -> list[Domain]:
    raw = yaml.safe_load(Path(path).read_text())
    return [
        Domain(name=name, repos=d.get("repos", []), packages=d.get("packages") or {})
        for name, d in raw["domains"].items()
    ]
