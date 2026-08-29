"""M8: the diff must locate the intervention and the divergence it caused."""

from agentrr import runtime
from agentrr.diff import DIVERGED, INTERVENED, SAME, changed_fields, diff_runs

from conftest import GOAL


def make_pair(store):
    rec = runtime.record(store, GOAL)
    forked = runtime.fork(store, rec.run_id, at=1, mutations={"days_since": 45})
    return rec, forked, diff_runs(store, rec.run_id, forked.run_id)


def test_shared_prefix_stops_at_the_intervention(store):
    _, _, d = make_pair(store)
    assert d.shared_prefix == 1
    assert d.rows[0].status == SAME
    assert d.intervention_seq == 1


def test_intervention_row_reports_the_changed_field(store):
    _, _, d = make_pair(store)
    row = d.rows[1]
    assert row.status == INTERVENED
    assert ("days_since", 12, 45) in row.changes


def test_first_divergence_is_after_the_intervention(store):
    _, _, d = make_pair(store)
    assert d.first_divergence_seq is not None
    assert d.first_divergence_seq > d.intervention_seq
    assert d.rows[d.first_divergence_seq].status == DIVERGED


def test_side_effect_lists_differ_between_the_runs(store):
    _, _, d = make_pair(store)
    assert d.side_effects("a") == ["issue_refund"]
    assert d.side_effects("b") == ["escalate_to_human"]


def test_outcome_change_is_reported(store):
    _, _, d = make_pair(store)
    assert d.outcome_changed
    assert d.outcome_a["status"] == "REFUNDED"
    assert d.outcome_b["status"] == "ESCALATED"
    assert "causally decisive" in d.summary()


def test_a_run_diffed_against_itself_is_entirely_shared(store):
    rec = runtime.record(store, GOAL)
    d = diff_runs(store, rec.run_id, rec.run_id)
    assert all(r.status == SAME for r in d.rows)
    assert d.intervention_seq is None
    assert not d.outcome_changed


def test_an_intervention_that_does_not_change_the_outcome_says_so(store):
    """Changing a fact that the decision does not depend on must not claim causality."""
    rec = runtime.record(store, GOAL)
    forked = runtime.fork(store, rec.run_id, at=1, mutations={"days_since": 3})
    d = diff_runs(store, rec.run_id, forked.run_id)
    assert d.outcome_a["status"] == d.outcome_b["status"] == "REFUNDED"
    assert not d.outcome_changed
    assert "outcome held" in d.summary()


def test_changed_fields_walks_nested_payloads():
    assert changed_fields({"a": {"b": 1, "c": 2}}, {"a": {"b": 9, "c": 2}}) == [("a.b", 1, 9)]
    assert changed_fields({"x": 1}, {"x": 1}) == []
    assert changed_fields({"x": 1}, {"y": 2}) == [("x", 1, None), ("y", None, 2)]
