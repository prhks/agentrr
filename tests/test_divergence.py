"""M6: a journal must refuse to be replayed into code it no longer describes.

Without this check the failure mode is nasty and silent: you edit the agent,
replay an old run, and get a confident-looking trace that never actually
happened. Comparing request hashes turns that into a loud, located error.
"""

import json

import pytest

from agentrr import runtime
from agentrr.providers import MockModelProvider

from conftest import GOAL


class RenamedModel(MockModelProvider):
    """Stands in for 'we swapped the model out since this was recorded'."""
    name = "mock-refund-planner-v2"


def test_swapping_the_model_diverges_at_the_first_step(store):
    rec = runtime.record(store, GOAL)
    with pytest.raises(runtime.Divergence) as err:
        runtime.replay(store, rec.run_id, provider=RenamedModel())
    assert err.value.seq == 0
    assert err.value.kind == "model"


def test_tampering_with_a_recorded_response_is_caught_downstream(store):
    """Rewrite seq 0 so the agent calls a different tool than the journal expects."""
    rec = runtime.record(store, GOAL)
    run = store.load(rec.run_id)

    lines = run.journal_path.read_text("utf-8").splitlines()
    first = json.loads(lines[0])
    first["response"]["action"] = {"tool": "escalate_to_human",
                                   "args": {"order_id": "A-119", "reason": "tampered"}}
    lines[0] = json.dumps(first)
    run.journal_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(runtime.Divergence) as err:
        runtime.replay(store, rec.run_id)
    # seq 0 is served verbatim; the mismatch surfaces at the tool call it caused.
    assert err.value.seq == 1
    assert err.value.kind == "tool"


def test_divergence_message_names_the_step_and_both_hashes(store):
    rec = runtime.record(store, GOAL)
    with pytest.raises(runtime.Divergence) as err:
        runtime.replay(store, rec.run_id, provider=RenamedModel())
    msg = str(err.value)
    assert "seq 0" in msg
    assert err.value.expected in msg and err.value.actual in msg
    assert err.value.expected != err.value.actual


def test_an_intact_journal_never_diverges(store):
    rec = runtime.record(store, GOAL)
    for _ in range(10):
        runtime.replay(store, rec.run_id)     # must not raise
