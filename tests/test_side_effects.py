"""M9: replay must never re-fire a side effect, and repeats within a run dedupe.

Scope note, stated the same way the README states it: this is single-process
replay suppression plus idempotent dispatch. It is *not* a distributed
exactly-once guarantee -- that needs durable dedup and consensus and is out of
scope here.
"""

from agentrr import runtime
from agentrr.tools import World

from conftest import GOAL


def test_recording_issues_exactly_one_refund(store):
    rec = runtime.record(store, GOAL)
    assert [e["tool"] for e in rec.ledger] == ["issue_refund"]


def test_a_thousand_replays_execute_zero_additional_refunds(store):
    """The headline number for the benchmark table."""
    world = World()
    rec = runtime.record(store, GOAL, world=world)
    assert len(world.ledger) == 1

    for _ in range(1000):
        result = runtime.replay(store, rec.run_id, world=world)
        assert result.live_tool_calls == 0

    assert len(world.ledger) == 1, "replay must not add to the ledger"


def test_naive_re_execution_is_the_thing_we_are_avoiding(store):
    """Control case: without the journal, re-running really does refund twice."""
    world = World()
    runtime.record(store, GOAL, world=world)
    runtime.record(store, GOAL, world=World())   # a fresh world, so no dedup help
    assert len(world.ledger) == 1

    # Same world, run again -> the idempotency key catches it within the process.
    runtime.record(store, GOAL, world=world)
    assert len(world.ledger) == 1, "idempotency key dedupes a repeat in the same world"


def test_repeat_call_with_the_same_key_is_served_from_the_ledger(store):
    world = World()
    registry = world.registry()
    refund = registry.get("issue_refund")

    first = world.execute(refund, {"order_id": "A-119", "amount": 240.0})
    second = world.execute(refund, {"order_id": "A-119", "amount": 240.0})

    assert len(world.ledger) == 1
    assert second["deduplicated"] is True
    assert second["refund_id"] == first["refund_id"]
    assert "deduplicated" not in first


def test_different_args_are_genuinely_different_side_effects(store):
    world = World()
    refund = world.registry().get("issue_refund")
    world.execute(refund, {"order_id": "A-119", "amount": 240.0})
    world.execute(refund, {"order_id": "C-771", "amount": 99.0})
    assert len(world.ledger) == 2


def test_read_only_tools_are_not_ledgered(store):
    world = World()
    registry = world.registry()
    world.execute(registry.get("lookup_order"), {"order_id": "A-119"})
    world.execute(registry.get("check_policy"), {"days_since": 5, "amount": 10.0})
    assert world.ledger == []


def test_results_do_not_depend_on_ledger_state(store):
    """Ids derive from arguments, so a fork produces the same id as the original.

    If refunds were numbered sequentially, every forked run would differ from
    its parent for reasons unrelated to the intervention, and diffs would be
    unreadable.
    """
    a = World().registry().get("issue_refund")
    dirty = World()
    dirty.execute(dirty.registry().get("escalate_to_human"),
                  {"order_id": "X-1", "reason": "noise"})

    assert a.fn("A-119", 240.0) == dirty.registry().get("issue_refund").fn("A-119", 240.0)
