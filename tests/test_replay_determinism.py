"""M4: replay must reproduce a run exactly, without touching the live world."""

from agentrr import runtime
from agentrr.tools import World

from conftest import BIG_GOAL, GOAL, LATE_GOAL, TRANSIT_GOAL

ALL_GOALS = [GOAL, LATE_GOAL, TRANSIT_GOAL, BIG_GOAL]


def test_replay_reproduces_state_hash(store):
    rec = runtime.record(store, GOAL)
    rep = runtime.replay(store, rec.run_id)
    assert rep.state_hash == rec.state_hash
    assert rep.verified


def test_replay_makes_no_live_calls_and_executes_no_side_effects(store):
    rec = runtime.record(store, GOAL)
    assert rec.live_model_calls > 0 and rec.ledger, "the recorded run really did things"

    rep = runtime.replay(store, rec.run_id)
    assert rep.live_model_calls == 0
    assert rep.live_tool_calls == 0
    assert rep.ledger == [], "replay must not touch the world"


def test_replay_is_stable_across_many_repetitions(store):
    rec = runtime.record(store, GOAL)
    hashes = {runtime.replay(store, rec.run_id).state_hash for _ in range(50)}
    assert hashes == {rec.state_hash}


def test_every_branch_of_the_agent_replays_faithfully(store):
    """Cover all four outcomes, not just the happy path."""
    outcomes = set()
    for goal in ALL_GOALS:
        rec = runtime.record(store, goal)
        rep = runtime.replay(store, rec.run_id)
        assert rep.verified, f"{goal} failed to replay"
        assert rep.outcome == rec.outcome
        outcomes.add(rec.outcome["status"])
    assert outcomes == {"REFUNDED", "ESCALATED"}


def test_recorded_journal_is_self_contained(store):
    """Replay must depend on the journal, not on the world it was recorded against."""
    rec = runtime.record(store, GOAL)
    empty = World(orders={})          # the order no longer exists anywhere
    rep = runtime.replay(store, rec.run_id, world=empty)
    assert rep.verified, "replay should not need the original world to still exist"
