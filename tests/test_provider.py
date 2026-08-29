"""M2: the mock model must be pure AND genuinely reactive.

Purity gives us deterministic replay. Reactivity is what makes an intervention
propagate -- without it, forking would change nothing and the demo would be a
puppet show.
"""

from agentrr.providers import ApiModelProvider, MockModelProvider

import pytest

GOAL = "Customer 4471 requests a refund for order A-119"


def act(observations):
    return MockModelProvider().complete({"goal": GOAL, "observations": observations})["action"]


def delivered(days_since=12, amount=240.0, status="delivered"):
    return {"tool": "lookup_order", "args": {"order_id": "A-119"},
            "result": {"order_id": "A-119", "amount": amount,
                       "status": status, "days_since": days_since}}


def policy(eligible=True, reason=""):
    return {"tool": "check_policy", "args": {},
            "result": {"eligible": eligible, "window_days": 30, "reason": reason}}


def test_is_pure_same_request_same_response():
    req = {"goal": GOAL, "observations": [delivered()]}
    m = MockModelProvider()
    assert m.complete(req) == m.complete(req) == MockModelProvider().complete(req)


def test_first_step_looks_up_the_order_parsed_from_the_goal():
    assert act([]) == {"tool": "lookup_order", "args": {"order_id": "A-119"}}


def test_eligible_policy_leads_to_refund():
    assert act([delivered(), policy(eligible=True)])["tool"] == "issue_refund"


def test_ineligible_policy_leads_to_escalation_not_refund():
    """The intervention the demo performs must actually flip the branch."""
    assert act([delivered(), policy(eligible=False)])["tool"] == "escalate_to_human"


def test_undelivered_order_escalates_before_policy_is_even_checked():
    assert act([delivered(status="in_transit")])["tool"] == "escalate_to_human"


def test_run_terminates_after_refund():
    obs = [delivered(), policy(True),
           {"tool": "issue_refund", "args": {}, "result": {"refund_id": "R-88"}}]
    action = act(obs)
    assert action["tool"] == "finish" and action["args"]["status"] == "REFUNDED"


def test_run_terminates_after_escalation():
    obs = [delivered(), policy(False),
           {"tool": "escalate_to_human", "args": {}, "result": {"ticket": "T-1"}}]
    action = act(obs)
    assert action["tool"] == "finish" and action["args"]["status"] == "ESCALATED"


def test_api_provider_is_an_unexercised_stub():
    with pytest.raises(NotImplementedError):
        ApiModelProvider().complete({})
