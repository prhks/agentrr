"""Journal event types and canonical hashing.

A recorded run is an ordered list of `Event`s. Each event is exactly one
crossing of the nondeterminism boundary -- a model call or a tool call.

Everything else the agent does (branching, formatting, bookkeeping) is
deterministic glue and is deliberately *not* recorded: it is re-derived by
re-executing the same code during replay. That is the whole trick. The journal
stays small, and replay stays honest, because anything not in the journal is
something the code can recompute.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from typing import Any

MODEL = "model"
TOOL = "tool"


def canonical_json(value: Any) -> str:
    """Serialize to a byte-stable form so hashes are comparable across runs.

    Sorted keys and no incidental whitespace: the same logical payload must
    always produce the same string, or divergence detection would fire on
    formatting noise rather than on real behavioural change.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def hash_payload(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()[:12]


def snapshot(value: Any) -> Any:
    """Deep-copy a payload into plain JSON types.

    Events are immutable records of what happened, so an Event must *own* its
    request and response rather than alias the caller's objects. The agent
    hands the same `observations` list to every model call and appends to it as
    it goes; without this copy, each recorded request would be silently
    rewritten by everything that happened after it.

    Round-tripping through JSON rather than copy.deepcopy is deliberate: it
    also enforces, at record time, that everything in an event is
    JSON-serializable -- which the journal format requires anyway. Better to
    fail on the offending event than at flush time.
    """
    return json.loads(json.dumps(value))


def request_hash(kind: str, name: str, request: Any) -> str:
    """Fingerprint of what the agent *asked for* at this step.

    Recorded at write time and re-checked at replay time. If the code or the
    prompt changed since recording, this is the value that stops us from
    silently replaying a stale response into a program that no longer matches.
    """
    return hash_payload({"kind": kind, "name": name, "request": request})


@dataclass(frozen=True)
class Event:
    seq: int
    kind: str                      # MODEL | TOOL
    name: str                      # model name, or tool name
    request: dict[str, Any]        # what the agent asked for
    response: dict[str, Any]       # what came back
    request_hash: str
    side_effecting: bool = False
    idempotency_key: str | None = None
    # True only on the single event a fork mutated. Carried in the journal so
    # `diff` and `show` can point at the intervention without extra bookkeeping.
    intervened: bool = False
    note: str = ""

    @staticmethod
    def create(
        seq: int,
        kind: str,
        name: str,
        request: dict[str, Any],
        response: dict[str, Any],
        *,
        side_effecting: bool = False,
        idempotency_key: str | None = None,
        note: str = "",
    ) -> "Event":
        request = snapshot(request)
        response = snapshot(response)
        return Event(
            seq=seq,
            kind=kind,
            name=name,
            request=request,
            response=response,
            request_hash=request_hash(kind, name, request),
            side_effecting=side_effecting,
            idempotency_key=idempotency_key,
            note=note,
        )

    def with_response(self, response: dict[str, Any]) -> "Event":
        """Return a copy carrying a mutated response, flagged as intervened.

        The request and its hash are intentionally left untouched: the agent
        asked the same question, we are changing the answer it got back.
        """
        return replace(self, response=response, intervened=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "kind": self.kind,
            "name": self.name,
            "request": self.request,
            "response": self.response,
            "request_hash": self.request_hash,
            "side_effecting": self.side_effecting,
            "idempotency_key": self.idempotency_key,
            "intervened": self.intervened,
            "note": self.note,
        }

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Event":
        return Event(
            seq=d["seq"],
            kind=d["kind"],
            name=d["name"],
            request=d["request"],
            response=d["response"],
            request_hash=d["request_hash"],
            side_effecting=d.get("side_effecting", False),
            idempotency_key=d.get("idempotency_key"),
            intervened=d.get("intervened", False),
            note=d.get("note", ""),
        )
