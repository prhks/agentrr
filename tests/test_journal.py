"""M1: the journal must round-trip exactly and hash stably."""

from agentrr.events import MODEL, TOOL, Event, canonical_json, request_hash
from agentrr.journal import RunStore, read_events


def test_canonical_json_is_key_order_independent():
    assert canonical_json({"b": 1, "a": 2}) == canonical_json({"a": 2, "b": 1})


def test_request_hash_is_stable_and_sensitive():
    a = request_hash(TOOL, "check_policy", {"days_since": 12})
    b = request_hash(TOOL, "check_policy", {"days_since": 12})
    c = request_hash(TOOL, "check_policy", {"days_since": 45})
    assert a == b, "same request must hash identically across calls"
    assert a != c, "a changed request must change the hash"


def test_event_round_trips_through_json(tmp_path):
    e = Event.create(0, MODEL, "mock-1", {"prompt": "hi"}, {"text": "yo"})
    assert Event.from_dict(e.to_dict()) == e


def test_intervention_changes_response_but_not_request_hash():
    e = Event.create(3, TOOL, "check_policy", {"days_since": 12}, {"eligible": True})
    f = e.with_response({"eligible": False})
    assert f.request_hash == e.request_hash
    assert f.intervened and not e.intervened
    assert f.response == {"eligible": False}


def test_run_append_and_reload(tmp_path):
    store = RunStore(tmp_path)
    run = store.create("refund A-119")
    for i in range(3):
        run.append(Event.create(i, TOOL, f"t{i}", {"i": i}, {"ok": True}))
    run.finish("completed", {"result": "done"}, "abc123", [])

    reloaded = store.load(run.run_id)
    assert [e.to_dict() for e in reloaded.events] == [e.to_dict() for e in run.events]
    assert reloaded.meta.final_state_hash == "abc123"
    assert reloaded.meta.event_count == 3


def test_journal_is_append_only(tmp_path):
    """Appending must never rewrite earlier lines."""
    store = RunStore(tmp_path)
    run = store.create("g")
    run.append(Event.create(0, MODEL, "m", {"a": 1}, {"b": 2}))
    first_line = run.journal_path.read_text("utf-8").splitlines()[0]
    run.append(Event.create(1, MODEL, "m", {"a": 2}, {"b": 3}))
    lines = run.journal_path.read_text("utf-8").splitlines()
    assert lines[0] == first_line and len(lines) == 2


def test_run_ids_increment_and_resolve_by_prefix(tmp_path):
    store = RunStore(tmp_path)
    a, b = store.create("one"), store.create("two")
    assert (a.run_id, b.run_id) == ("r_0001", "r_0002")
    assert store.resolve("r_0002") == "r_0002"
    assert store.load("r_0001").meta.goal == "one"


def test_fork_metadata_is_persisted(tmp_path):
    store = RunStore(tmp_path)
    store.create("orig")
    child = store.create("orig", parent_run_id="r_0001", forked_at_seq=3)
    child.save_meta()
    assert store.load(child.run_id).meta.parent_run_id == "r_0001"
    assert store.load(child.run_id).meta.forked_at_seq == 3


def test_event_does_not_alias_caller_mutable_state():
    """Regression: the agent reuses one observations list across every model call.

    If an Event aliased it, each recorded request would be retroactively
    rewritten by everything that happened afterwards, and the journal would
    describe a run that never occurred.
    """
    observations: list = []
    e = Event.create(0, MODEL, "m", {"observations": observations}, {"ok": True})
    observations.append({"tool": "later"})
    assert e.request["observations"] == [], "event must own a snapshot of its request"


def test_event_response_is_also_snapshotted():
    response = {"items": []}
    e = Event.create(0, TOOL, "t", {}, response)
    response["items"].append("mutated")
    assert e.response["items"] == []


def test_run_ids_resolve_from_shorthand(tmp_path):
    """Nobody wants to type r_0001 twenty times while poking at a run by hand."""
    store = RunStore(tmp_path)
    store.create("one")
    for shorthand in ("r_0001", "r_1", "1"):
        assert store.resolve(shorthand) == "r_0001"


def test_unknown_run_id_still_raises(tmp_path):
    store = RunStore(tmp_path)
    store.create("one")
    for missing in ("r_0009", "9", "nope"):
        try:
            store.resolve(missing)
        except KeyError:
            continue
        raise AssertionError(f"{missing} should not have resolved")
