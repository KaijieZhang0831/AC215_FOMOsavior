"""Short-term conversation memory: the last few turns per session, kept in process.

Enough for follow-ups ("and for Python?") and for answering a clarifying question.
It is lost when the process restarts; swap in a database-backed store later if needed.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass


@dataclass
class Turn:
    question: str
    behavior: str
    answer: str
    sql: str = ""
    definition: str = ""


class SessionMemory:
    def __init__(self, max_turns: int = 5, max_sessions: int = 1000):
        self.max_turns, self.max_sessions = max_turns, max_sessions
        self._sessions: OrderedDict[str, list[Turn]] = OrderedDict()
        self._lock = threading.Lock()  # the API serves requests from a thread pool

    def get(self, session_id: str) -> list[Turn]:
        with self._lock:
            return list(self._sessions.get(session_id, []))

    def add(self, session_id: str, turn: Turn) -> None:
        with self._lock:
            turns = self._sessions.pop(session_id, [])
            self._sessions[session_id] = (turns + [turn])[-self.max_turns:]
            while len(self._sessions) > self.max_sessions:  # drop the least recently used
                self._sessions.popitem(last=False)

    def clear(self, session_id: str) -> bool:
        with self._lock:
            return self._sessions.pop(session_id, None) is not None
