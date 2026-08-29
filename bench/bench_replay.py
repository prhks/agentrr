#!/usr/bin/env python3
"""Measure the three claims agentrr makes. Prints a markdown table for the README.

    python bench/bench_replay.py

B1  replay fidelity        -- does replay reproduce the recorded run, every time?
B2  side-effect suppression -- does replaying re-fire anything?
B3  replay cost            -- what does a debugging iteration cost?

B3 needs a model with realistic latency to be meaningful, and this project has
no API key by design. So the mock is given a configurable think-time to stand in
for one. That number is simulated and labelled as such; the replay time next to
it is real, and agentrr adds no latency of its own.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentrr import runtime                                    # noqa: E402
from agentrr.journal import RunStore                           # noqa: E402
from agentrr.providers import MockModelProvider                # noqa: E402
from agentrr.tools import World                                # noqa: E402

GOALS = [
    "Customer 4471 requests a refund for order A-119",   # refunded
    "Customer 8802 requests a refund for order D-330",   # too old   -> escalate
    "Customer 1200 requests a refund for order B-204",   # in transit-> escalate
    "Customer 5150 requests a refund for order C-771",   # too large -> escalate
]

RUNS = 50
REPLAYS_EACH = 20
SUPPRESSION_REPLAYS = 1000
SIMULATED_MODEL_LATENCY_S = 0.35


class SlowModel(MockModelProvider):
    """The same deterministic policy, with a real model's latency simulated."""

    def complete(self, request):
        time.sleep(SIMULATED_MODEL_LATENCY_S)
        return super().complete(request)


def b1_replay_fidelity(store: RunStore) -> dict:
    recorded = []
    for i in range(RUNS):
        result = runtime.record(store, GOALS[i % len(GOALS)], world=World())
        recorded.append((result.run_id, result.state_hash))

    total = matched = divergences = 0
    for run_id, expected in recorded:
        for _ in range(REPLAYS_EACH):
            total += 1
            try:
                replayed = runtime.replay(store, run_id, world=World())
            except runtime.Divergence:
                divergences += 1
                continue
            matched += replayed.state_hash == expected

    return {"runs": len(recorded), "replays": total, "matched": matched,
            "divergences": divergences,
            "pct": 100.0 * matched / total if total else 0.0}


def b2_side_effect_suppression(store: RunStore) -> dict:
    world = World()
    rec = runtime.record(store, GOALS[0], world=world)
    after_record = len(world.ledger)

    for _ in range(SUPPRESSION_REPLAYS):
        runtime.replay(store, rec.run_id, world=world)

    return {"replays": SUPPRESSION_REPLAYS,
            "ledger_after_record": after_record,
            "ledger_after_replays": len(world.ledger),
            "naive_would_be": after_record * (SUPPRESSION_REPLAYS + 1)}


def b3_replay_cost(store: RunStore) -> dict:
    slow = SlowModel()

    start = time.perf_counter()
    rec = runtime.record(store, GOALS[0], provider=slow, world=World())
    record_s = time.perf_counter() - start

    start = time.perf_counter()
    rep = runtime.replay(store, rec.run_id, provider=slow, world=World())
    replay_s = time.perf_counter() - start

    return {"record_s": record_s, "replay_s": replay_s,
            "speedup": record_s / replay_s if replay_s else float("inf"),
            "record_model_calls": rec.live_model_calls,
            "replay_model_calls": rep.live_model_calls}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="agentrr-bench-"))
    try:
        store = RunStore(tmp / "runs")
        print("running benchmarks (no network, no API keys)...\n")

        b1 = b1_replay_fidelity(store)
        b2 = b2_side_effect_suppression(store)
        b3 = b3_replay_cost(store)

        print("| # | claim | measurement | result |")
        print("|---|-------|-------------|--------|")
        print(f"| B1 | Replay is faithful | {b1['runs']} recorded runs x "
              f"{REPLAYS_EACH} replays = {b1['replays']} replays | "
              f"**{b1['pct']:.1f}%** identical final-state hash, "
              f"{b1['divergences']} divergences |")
        print(f"| B2 | Replay suppresses side effects | 1 recorded refund + "
              f"{b2['replays']} replays | ledger holds "
              f"**{b2['ledger_after_replays']}** refund "
              f"(naive re-execution: {b2['naive_would_be']}) |")
        print(f"| B3 | Replay is ~free | one run at "
              f"{SIMULATED_MODEL_LATENCY_S * 1000:.0f}ms simulated model latency | "
              f"record {b3['record_s']:.2f}s / replay {b3['replay_s'] * 1000:.1f}ms = "
              f"**{b3['speedup']:.0f}x faster**, "
              f"{b3['replay_model_calls']} model calls |")

        print(f"\nB1 detail: {b1['matched']}/{b1['replays']} replays matched.")
        print(f"B2 detail: ledger {b2['ledger_after_record']} after record, "
              f"{b2['ledger_after_replays']} after {b2['replays']} replays.")
        print(f"B3 detail: {b3['record_model_calls']} live model calls to record, "
              f"{b3['replay_model_calls']} to replay.")

        ok = (b1["pct"] == 100.0 and b1["divergences"] == 0
              and b2["ledger_after_replays"] == b2["ledger_after_record"]
              and b3["replay_model_calls"] == 0)
        print("\n" + ("all claims held." if ok else "A CLAIM FAILED."))
        return 0 if ok else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
