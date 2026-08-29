"""Record, replay, and fork.

The whole engine is one idea, expressed once in `ExecutionContext._resolve`:

    every time the agent crosses a seam, decide whether the answer comes from
    the journal or from the live world -- then journal it either way.

  record   nothing is pre-supplied; every answer is live and gets written down.
  replay   every answer is served from the journal; the live world is never
           touched, so side effects cannot re-fire.
  fork     answers before the fork point come from the journal, the answer *at*
           the fork point is the one we mutated, and everything after it runs
           live -- so the run genuinely re-decides its future under new facts.

Replay side-effect suppression is not a special case anywhere in this file. It
falls out of the same branch: if the answer came from the journal, the tool
function was simply never called.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .agent import run_agent
from .events import MODEL, TOOL, Event, request_hash
from .journal import COMPLETED, Run, RunStore
from .ports import ModelProvider, ToolRegistry
from .providers import MockModelProvider
from .tools import World

RECORD = "record"
REPLAY = "replay"
FORK = "fork"


class Divergence(Exception):
    """The code asked a different question than the journal recorded.

    Raised when a replayed request no longer hashes to what was recorded --
    which means the agent, the prompt or a tool signature changed since the
    recording. Serving the old answer into new code would produce a plausible
    but meaningless run, so we stop and say exactly where.
    """

    def __init__(self, seq: int, kind: str, recorded_name: str, name: str,
                 expected: str, actual: str):
        self.seq, self.kind = seq, kind
        self.recorded_name, self.name = recorded_name, name
        self.expected, self.actual = expected, actual
        detail = f"{kind} {recorded_name}"
        if recorded_name != name:
            detail = f"{kind} {recorded_name} but code asked for {kind} {name}"
        super().__init__(
            f"divergence at seq {seq}: journal recorded {detail} "
            f"(request {expected}), code produced request {actual}. "
            f"The agent or its tools changed since this run was recorded."
        )


@dataclass
class RunResult:
    run_id: str | None
    outcome: dict[str, Any]
    state_hash: str
    events: list[Event]
    live_model_calls: int = 0
    live_tool_calls: int = 0
    ledger: list[dict[str, Any]] = field(default_factory=list)
    elapsed_ms: float = 0.0
    # Replay-only comparison against what was originally recorded.
    expected_state_hash: str | None = None

    @property
    def verified(self) -> bool:
        return (self.expected_state_hash is None
                or self.expected_state_hash == self.state_hash)

    def side_effecting_events(self) -> list[Event]:
        return [e for e in self.events if e.side_effecting]


class ExecutionContext:
    """Mediates the agent's two seams and journals every crossing."""

    def __init__(self, provider: ModelProvider, registry: ToolRegistry, world: World,
                 *, sink: Run | None = None,
                 supplied: dict[int, Event] | None = None):
        self.provider = provider
        self.registry = registry
        self.world = world
        self.sink = sink                       # where new events are written (None = don't)
        self.supplied = supplied or {}         # seq -> event served from a journal
        self.seq = 0
        self.live_model_calls = 0
        self.live_tool_calls = 0

    # -- the one function that matters ------------------------------------

    def _resolve(self, kind: str, name: str, request: dict[str, Any],
                 live: Callable[[], dict[str, Any]], *,
                 side_effecting: bool = False,
                 idempotency_key: str | None = None) -> dict[str, Any]:
        seq = self.seq
        self.seq += 1

        recorded = self.supplied.get(seq)
        if recorded is not None:
            # An intervened event is one we deliberately rewrote, so its
            # response no longer matches its request by design. Every other
            # supplied event must still describe the same question.
            actual = request_hash(kind, name, request)
            if not recorded.intervened and recorded.request_hash != actual:
                raise Divergence(seq, kind, recorded.name, name,
                                 recorded.request_hash, actual)
            event, response = recorded, recorded.response
        else:
            response = live()
            event = Event.create(seq, kind, name, request, response,
                                 side_effecting=side_effecting,
                                 idempotency_key=idempotency_key)

        if self.sink is not None:
            self.sink.append(event)
        return response

    # -- the seams --------------------------------------------------------

    def model(self, request: dict[str, Any]) -> dict[str, Any]:
        def live() -> dict[str, Any]:
            self.live_model_calls += 1
            return self.provider.complete(request)

        return self._resolve(MODEL, self.provider.name, request, live)

    def tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        tool = self.registry.get(name)

        def live() -> dict[str, Any]:
            self.live_tool_calls += 1
            return self.world.execute(tool, args)

        return self._resolve(TOOL, name, args, live,
                             side_effecting=tool.side_effecting,
                             idempotency_key=tool.key_for(args))


# -- modes ----------------------------------------------------------------


def _execute(goal: str, ctx: ExecutionContext, run: Run | None) -> RunResult:
    started = time.perf_counter()
    result = run_agent(ctx, goal)
    elapsed = (time.perf_counter() - started) * 1000

    if run is not None:
        run.finish(COMPLETED, result["outcome"], result["state_hash"],
                   ctx.world.ledger_summary())

    return RunResult(
        run_id=run.run_id if run else None,
        outcome=result["outcome"],
        state_hash=result["state_hash"],
        events=list(ctx.sink.events) if ctx.sink else _supplied_events(ctx),
        live_model_calls=ctx.live_model_calls,
        live_tool_calls=ctx.live_tool_calls,
        ledger=ctx.world.ledger_summary(),
        elapsed_ms=elapsed,
    )


def _supplied_events(ctx: ExecutionContext) -> list[Event]:
    return [ctx.supplied[s] for s in sorted(ctx.supplied) if s < ctx.seq]


def record(store: RunStore, goal: str, *,
           provider: ModelProvider | None = None,
           world: World | None = None) -> RunResult:
    """Run the agent for real and write every seam crossing to a new journal."""
    world = world or World()
    run = store.create(goal)
    ctx = ExecutionContext(provider or MockModelProvider(), world.registry(), world,
                           sink=run)
    return _execute(goal, ctx, run)


def replay(store: RunStore, run_id: str, *,
           provider: ModelProvider | None = None,
           world: World | None = None) -> RunResult:
    """Re-execute a recorded run entirely from its journal.

    Writes no new run and touches nothing live. A successful replay ends with
    `live_model_calls == 0`, `live_tool_calls == 0`, an empty ledger, and a
    state hash identical to the recorded one.
    """
    source = store.load(run_id)
    world = world or World()
    ctx = ExecutionContext(provider or MockModelProvider(), world.registry(), world,
                           sink=None,
                           supplied={e.seq: e for e in source.events})
    result = _execute(source.meta.goal, ctx, None)
    result.run_id = source.run_id
    result.expected_state_hash = source.meta.final_state_hash
    return result


def fork(store: RunStore, run_id: str, at: int, mutations: dict[str, Any], *,
         provider: ModelProvider | None = None,
         world: World | None = None) -> RunResult:
    """Replay a prefix, rewrite one recorded answer, then let the run continue live.

    The result is a new, first-class run: it has its own complete journal and
    can itself be replayed or forked again.
    """
    source = store.load(run_id)
    if not 0 <= at < len(source.events):
        raise IndexError(f"seq {at} out of range for {source.run_id} "
                         f"(0..{len(source.events) - 1})")

    target = source.events[at]
    mutated = target.with_response(apply_mutations(target.response, mutations))

    supplied = {e.seq: e for e in source.events[:at]}
    supplied[at] = mutated

    world = world or World()
    run = store.create(source.meta.goal, parent_run_id=source.run_id, forked_at_seq=at)
    ctx = ExecutionContext(provider or MockModelProvider(), world.registry(), world,
                           sink=run, supplied=supplied)
    return _execute(source.meta.goal, ctx, run)


# -- mutation paths -------------------------------------------------------


def parse_set(expr: str) -> tuple[str, Any]:
    """Parse `path.to.field=value`; the value is JSON if it parses, else a string."""
    if "=" not in expr:
        raise ValueError(f"--set expects path=value, got {expr!r}")
    path, raw = expr.split("=", 1)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        value = raw
    return path.strip(), value


def apply_mutations(response: dict[str, Any], mutations: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of `response` with dotted paths overwritten."""
    out = json.loads(json.dumps(response))          # cheap deep copy of plain JSON
    for path, value in mutations.items():
        parts = path.split(".")
        cursor = out
        for part in parts[:-1]:
            if not isinstance(cursor.get(part), dict):
                cursor[part] = {}
            cursor = cursor[part]
        cursor[parts[-1]] = value
    return out
