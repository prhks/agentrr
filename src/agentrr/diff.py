"""Compare two runs and locate where they parted ways.

Pure data: this module decides *what* differs, and the CLI decides how to draw
it. Keeping the two apart means the interesting logic -- alignment, locating
the intervention, finding the first real behavioural divergence -- is testable
without parsing terminal output.

Two runs are aligned by sequence number rather than by content. That is sound
here because a fork shares its parent's prefix by construction: the events
before the fork point are the same events, copied verbatim.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .events import Event
from .journal import RunStore

SAME = "same"
INTERVENED = "intervened"
DIVERGED = "diverged"
ONLY_A = "only_a"
ONLY_B = "only_b"


@dataclass
class Row:
    seq: int
    status: str
    a: Event | None = None
    b: Event | None = None
    changes: list[tuple[str, Any, Any]] = field(default_factory=list)

    @property
    def renamed(self) -> bool:
        """True when the two runs called different things at this step.

        This is the most consequential kind of divergence -- the agent made a
        different decision, not merely got a different value back.
        """
        return self.a is not None and self.b is not None and self.a.name != self.b.name


@dataclass
class RunDiff:
    run_a: str
    run_b: str
    rows: list[Row]
    outcome_a: dict[str, Any]
    outcome_b: dict[str, Any]
    shared_prefix: int = 0
    intervention_seq: int | None = None
    first_divergence_seq: int | None = None

    @property
    def outcome_changed(self) -> bool:
        return self.outcome_a != self.outcome_b

    def side_effects(self, which: str) -> list[str]:
        return [getattr(r, which).name for r in self.rows
                if getattr(r, which) is not None and getattr(r, which).side_effecting]

    def summary(self) -> str:
        if self.intervention_seq is None:
            return "no intervention recorded between these runs"
        if not self.outcome_changed:
            return (f"event {self.intervention_seq} was changed, "
                    f"but the outcome held")
        return (f"event {self.intervention_seq} is causally decisive: changing it "
                f"turned {self.outcome_a.get('status')} into {self.outcome_b.get('status')}")


def changed_fields(before: Any, after: Any, prefix: str = "") -> list[tuple[str, Any, Any]]:
    """Flatten the difference between two JSON payloads into (path, old, new)."""
    if isinstance(before, dict) and isinstance(after, dict):
        out: list[tuple[str, Any, Any]] = []
        for key in sorted(set(before) | set(after)):
            path = f"{prefix}.{key}" if prefix else key
            out.extend(changed_fields(before.get(key), after.get(key), path))
        return out
    return [] if before == after else [(prefix or "(value)", before, after)]


def diff_runs(store: RunStore, run_a: str, run_b: str) -> RunDiff:
    a = store.load(run_a)
    b = store.load(run_b)

    by_seq_a = {e.seq: e for e in a.events}
    by_seq_b = {e.seq: e for e in b.events}

    rows: list[Row] = []
    for seq in sorted(set(by_seq_a) | set(by_seq_b)):
        ea, eb = by_seq_a.get(seq), by_seq_b.get(seq)
        if ea is None:
            rows.append(Row(seq, ONLY_B, None, eb))
        elif eb is None:
            rows.append(Row(seq, ONLY_A, ea, None))
        elif eb.intervened and not ea.intervened:
            rows.append(Row(seq, INTERVENED, ea, eb,
                            changed_fields(ea.response, eb.response)))
        elif ea.request_hash == eb.request_hash and ea.response == eb.response:
            rows.append(Row(seq, SAME, ea, eb))
        else:
            # Field-diffing the outputs of two *different* tools produces noise,
            # not signal: every key looks changed because the payloads are
            # unrelated. The name change is the finding; report just that.
            changes = [] if ea.name != eb.name else changed_fields(ea.response, eb.response)
            rows.append(Row(seq, DIVERGED, ea, eb, changes))

    shared_prefix = 0
    for row in rows:
        if row.status != SAME:
            break
        shared_prefix += 1

    intervention = next((r.seq for r in rows if r.status == INTERVENED), None)
    divergence = next((r.seq for r in rows
                       if r.status in (DIVERGED, ONLY_A, ONLY_B)), None)

    return RunDiff(
        run_a=a.run_id,
        run_b=b.run_id,
        rows=rows,
        outcome_a=a.meta.outcome,
        outcome_b=b.meta.outcome,
        shared_prefix=shared_prefix,
        intervention_seq=intervention,
        first_divergence_seq=divergence,
    )
