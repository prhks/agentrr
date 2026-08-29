"""M7: forking must replay a prefix, change one answer, and re-decide the rest."""

import pytest

from agentrr import runtime

from conftest import GOAL


def test_fork_flips_the_outcome_from_the_single_changed_fact(store):
    """The headline claim: one recorded number changes, the refund stops."""
    rec = runtime.record(store, GOAL)
    assert rec.outcome["status"] == "REFUNDED"

    forked = runtime.fork(store, rec.run_id, at=1, mutations={"days_since": 45})

    assert forked.outcome["status"] == "ESCALATED"
    assert forked.outcome["amount"] == 0.0


def test_fork_suppresses_the_side_effect_entirely(store):
    rec = runtime.record(store, GOAL)
    forked = runtime.fork(store, rec.run_id, at=1, mutations={"days_since": 45})

    assert [e.name for e in rec.side_effecting_events()] == ["issue_refund"]
    assert [e.name for e in forked.side_effecting_events()] == ["escalate_to_human"]
    assert not any(e["tool"] == "issue_refund" for e in forked.ledger)


def test_prefix_is_byte_identical_and_the_intervention_is_marked(store):
    rec = runtime.record(store, GOAL)
    forked = runtime.fork(store, rec.run_id, at=1, mutations={"days_since": 45})

    assert forked.events[0].to_dict() == rec.events[0].to_dict()
    assert forked.events[1].intervened and not rec.events[1].intervened
    assert forked.events[1].response["days_since"] == 45
    # The question asked is unchanged -- only the answer was rewritten.
    assert forked.events[1].request_hash == rec.events[1].request_hash


def test_only_the_post_fork_suffix_runs_live(store):
    rec = runtime.record(store, GOAL)
    forked = runtime.fork(store, rec.run_id, at=1, mutations={"days_since": 45})
    # seq 0 and 1 came from the journal; everything from seq 2 on was re-decided.
    assert forked.live_model_calls == 3
    assert forked.live_tool_calls == 2


def test_a_fork_is_a_first_class_run_that_can_be_replayed_and_reforked(store):
    rec = runtime.record(store, GOAL)
    forked = runtime.fork(store, rec.run_id, at=1, mutations={"days_since": 45})

    assert runtime.replay(store, forked.run_id).verified
    again = runtime.fork(store, forked.run_id, at=1, mutations={"days_since": 5})
    assert again.outcome["status"] == "REFUNDED", "reverting the fact restores the refund"


def test_fork_records_its_lineage(store):
    rec = runtime.record(store, GOAL)
    forked = runtime.fork(store, rec.run_id, at=1, mutations={"days_since": 45})
    meta = store.load(forked.run_id).meta
    assert meta.parent_run_id == rec.run_id
    assert meta.forked_at_seq == 1


def test_fork_at_an_out_of_range_seq_is_rejected(store):
    rec = runtime.record(store, GOAL)
    with pytest.raises(IndexError):
        runtime.fork(store, rec.run_id, at=99, mutations={"days_since": 45})


def test_intervening_directly_on_the_policy_decision_also_works(store):
    """A different, blunter intervention: flip the eligibility flag itself."""
    rec = runtime.record(store, GOAL)
    forked = runtime.fork(store, rec.run_id, at=3,
                          mutations={"eligible": False, "reason": "manual hold"})
    assert forked.outcome["status"] == "ESCALATED"


@pytest.mark.parametrize("expr,expected", [
    ("days_since=45", ("days_since", 45)),
    ("eligible=false", ("eligible", False)),
    ("amount=12.5", ("amount", 12.5)),
    ("reason=outside the window", ("reason", "outside the window")),
    ("action.tool=finish", ("action.tool", "finish")),
])
def test_set_expressions_parse_json_values_with_a_string_fallback(expr, expected):
    assert runtime.parse_set(expr) == expected


def test_apply_mutations_walks_dotted_paths():
    out = runtime.apply_mutations({"action": {"tool": "a", "args": {}}},
                                  {"action.tool": "b"})
    assert out["action"]["tool"] == "b"
