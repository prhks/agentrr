"""Append-only run storage.

Layout on disk, one directory per run:

    runs/<run_id>/journal.jsonl    one Event per line, append-only, never rewritten
    runs/<run_id>/meta.json        run-level summary, rewritten as the run progresses

The journal is the source of truth. meta.json is a derived convenience file for
`ls`/`show`; if it were deleted, everything that matters could be rebuilt by
replaying the journal.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .events import Event

DEFAULT_ROOT = Path("runs")

RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"


@dataclass
class RunMeta:
    run_id: str
    goal: str
    status: str = RUNNING
    outcome: dict[str, Any] = field(default_factory=dict)
    final_state_hash: str = ""
    event_count: int = 0
    side_effects: list[dict[str, Any]] = field(default_factory=list)
    # Set only on runs produced by `fork`, so a run can always name its origin.
    parent_run_id: str | None = None
    forked_at_seq: int | None = None
    # Wall clock, used only to order `ls` output. Deliberately never exposed to
    # the agent and never part of final_state_hash -- if it were, replay could
    # not be deterministic and we would need a Clock port to fix it.
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "RunMeta":
        return RunMeta(**d)


class Run:
    """One run directory: its metadata plus its append-only event journal."""

    def __init__(self, path: Path, meta: RunMeta, events: list[Event] | None = None):
        self.path = path
        self.meta = meta
        self.events: list[Event] = events or []

    @property
    def run_id(self) -> str:
        return self.meta.run_id

    @property
    def journal_path(self) -> Path:
        return self.path / "journal.jsonl"

    def append(self, event: Event) -> Event:
        """Append one event to the journal and flush it immediately.

        Written through on every event rather than buffered to the end: a run
        that crashes mid-flight should still leave behind everything that
        happened up to the crash, which is exactly the run you most want to
        replay afterwards.
        """
        with self.journal_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
        self.events.append(event)
        self.meta.event_count = len(self.events)
        return event

    def next_seq(self) -> int:
        return len(self.events)

    def save_meta(self) -> None:
        (self.path / "meta.json").write_text(
            json.dumps(self.meta.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def finish(self, status: str, outcome: dict[str, Any], final_state_hash: str,
               side_effects: list[dict[str, Any]]) -> None:
        self.meta.status = status
        self.meta.outcome = outcome
        self.meta.final_state_hash = final_state_hash
        self.meta.side_effects = side_effects
        self.meta.event_count = len(self.events)
        self.save_meta()


class RunStore:
    """Creates, lists and loads runs under a root directory."""

    def __init__(self, root: Path | str = DEFAULT_ROOT):
        self.root = Path(root)

    def _next_run_id(self) -> str:
        existing = [p.name for p in self.root.glob("r_*") if p.is_dir()]
        n = 0
        for name in existing:
            try:
                n = max(n, int(name.split("_", 1)[1]))
            except (IndexError, ValueError):
                continue
        return f"r_{n + 1:04d}"

    def create(self, goal: str, *, parent_run_id: str | None = None,
               forked_at_seq: int | None = None) -> Run:
        self.root.mkdir(parents=True, exist_ok=True)
        run_id = self._next_run_id()
        path = self.root / run_id
        path.mkdir()
        meta = RunMeta(
            run_id=run_id,
            goal=goal,
            parent_run_id=parent_run_id,
            forked_at_seq=forked_at_seq,
            created_at=time.time(),
        )
        run = Run(path, meta)
        run.save_meta()
        return run

    def resolve(self, run_id: str) -> str:
        """Accept an exact id, a bare number, or an unambiguous prefix.

        Run ids are zero-padded so they sort correctly, but nobody wants to
        type `r_0001` twenty times while poking at a run by hand. `1`, `r_1`
        and `r_0001` all resolve to the same run.
        """
        if (self.root / run_id).is_dir():
            return run_id

        digits = run_id[2:] if run_id.startswith("r_") else run_id
        if digits.isdigit():
            padded = f"r_{int(digits):04d}"
            if (self.root / padded).is_dir():
                return padded
        matches = sorted(p.name for p in self.root.glob(f"{run_id}*") if p.is_dir())
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise KeyError(f"no such run: {run_id}")
        raise KeyError(f"ambiguous run id {run_id!r}, matches: {', '.join(matches)}")

    def load(self, run_id: str) -> Run:
        run_id = self.resolve(run_id)
        path = self.root / run_id
        meta = RunMeta.from_dict(json.loads((path / "meta.json").read_text("utf-8")))
        return Run(path, meta, list(read_events(path)))

    def list(self) -> list[RunMeta]:
        out = []
        for p in sorted(self.root.glob("r_*")):
            meta_file = p / "meta.json"
            if meta_file.is_file():
                out.append(RunMeta.from_dict(json.loads(meta_file.read_text("utf-8"))))
        return out


def read_events(run_path: Path) -> Iterator[Event]:
    journal = run_path / "journal.jsonl"
    if not journal.is_file():
        return
    with journal.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield Event.from_dict(json.loads(line))
