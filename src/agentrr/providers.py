"""Model providers.

`MockModelProvider` is the one that actually runs. It is a *pure, reactive*
policy: its output depends only on the request it is handed, and it branches on
the **content of the observations** rather than following a fixed script.

That reactivity is not a detail, it is the load-bearing property of this whole
project. If the mock ignored its inputs and replayed a canned sequence, then
forking a recorded run and mutating an observation would change nothing
downstream, and the counterfactual demo would be theatre. Because it genuinely
branches, changing a recorded tool result changes what the agent decides next --
which is the behaviour a real LLM would exhibit, reproduced deterministically.
"""

from __future__ import annotations

import re
from typing import Any

from .ports import ModelProvider

ORDER_RE = re.compile(r"\b([A-Z]{1,3}-\d+)\b")


def _last_result(observations: list[dict[str, Any]], tool: str) -> dict[str, Any] | None:
    for obs in reversed(observations):
        if obs.get("tool") == tool:
            return obs.get("result") or {}
    return None


def _act(thought: str, tool: str, **args: Any) -> dict[str, Any]:
    return {"thought": thought, "action": {"tool": tool, "args": args}}


class MockModelProvider(ModelProvider):
    """A deterministic stand-in for an LLM planning a refund workflow.

    Request:  {"goal": str, "observations": [{"tool", "args", "result"}, ...]}
    Response: {"thought": str, "action": {"tool": str, "args": dict}}

    The pseudo-tool "finish" terminates the run; every other tool name is
    dispatched through the ToolRegistry.
    """

    name = "mock-refund-planner-v1"

    def complete(self, request: dict[str, Any]) -> dict[str, Any]:
        goal: str = request.get("goal", "")
        obs: list[dict[str, Any]] = request.get("observations", [])

        match = ORDER_RE.search(goal)
        order_id = match.group(1) if match else "UNKNOWN"

        # 1. Nothing known yet -> look the order up.
        order = _last_result(obs, "lookup_order")
        if order is None:
            return _act("I need the order details before I can decide anything.",
                        "lookup_order", order_id=order_id)

        # 2. An order that never arrived is not a refund decision to automate.
        if order.get("status") != "delivered":
            escalated = _last_result(obs, "escalate_to_human")
            if escalated is None:
                return _act(f"Order status is {order.get('status')!r}, not delivered. "
                            "This needs a human.",
                            "escalate_to_human", order_id=order_id,
                            reason=f"order status is {order.get('status')}")
            return _act("Handed off to a human.", "finish",
                        status="ESCALATED", amount=0.0,
                        summary=f"Escalated {order_id}: not delivered.")

        # 3. Delivered -> does it fall inside the refund window?
        policy = _last_result(obs, "check_policy")
        if policy is None:
            return _act("Order was delivered. Checking it against refund policy.",
                        "check_policy",
                        days_since=order.get("days_since"),
                        amount=order.get("amount"))

        # 4. The branch the demo turns on: eligibility decides refund vs escalate.
        if policy.get("eligible"):
            refund = _last_result(obs, "issue_refund")
            if refund is None:
                return _act("Within the refund window. Issuing the refund.",
                            "issue_refund", order_id=order_id,
                            amount=order.get("amount"))
            return _act("Refund issued.", "finish",
                        status="REFUNDED", amount=order.get("amount"),
                        summary=f"Refunded {order.get('amount')} for {order_id} "
                                f"(refund {refund.get('refund_id')}).")

        escalated = _last_result(obs, "escalate_to_human")
        if escalated is None:
            return _act("Outside the refund window. I will not auto-refund; escalating.",
                        "escalate_to_human", order_id=order_id,
                        reason=policy.get("reason", "outside refund window"))
        return _act("Handed off to a human.", "finish",
                    status="ESCALATED", amount=0.0,
                    summary=f"Escalated {order_id}: outside refund window.")


class ApiModelProvider(ModelProvider):
    """Placeholder for a real hosted model.

    Present so the seam is visibly real rather than asserted, and never
    exercised: this project is built and tested without API keys on purpose.
    A local open-weight adapter would slot in here the same way.
    """

    name = "api"

    def __init__(self, model: str = "unset"):
        self.model = model

    def complete(self, request: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError(
            "ApiModelProvider is a stub. agentrr is designed to run without API "
            "keys; use MockModelProvider. See README 'Non-goals'."
        )
