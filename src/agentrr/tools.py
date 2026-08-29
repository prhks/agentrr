"""The demo world: a customer-refund back office.

Chosen because one of these tools moves money. That makes two properties
concrete instead of abstract:

  * replay safety -- replaying a run a thousand times must not issue a
    thousand refunds;
  * causal attribution -- when we change one recorded observation and the
    refund stops happening, the consequence is unmistakable.

Results are derived deterministically from their arguments (never from ledger
length or wall-clock time), so the same call always produces the same result.
If `issue_refund` numbered refunds sequentially, a forked run would produce a
different id than the original for reasons that have nothing to do with the
intervention, and every diff would be full of noise.
"""

from __future__ import annotations

from typing import Any

from .events import hash_payload
from .ports import Tool, ToolRegistry

REFUND_WINDOW_DAYS = 30
AUTO_APPROVE_LIMIT = 1000.0

DEFAULT_ORDERS: dict[str, dict[str, Any]] = {
    "A-119": {"amount": 240.00, "status": "delivered", "days_since": 12},
    "B-204": {"amount": 89.50, "status": "in_transit", "days_since": 3},
    "C-771": {"amount": 1499.00, "status": "delivered", "days_since": 8},
    "D-330": {"amount": 45.25, "status": "delivered", "days_since": 61},
}


class World:
    """Mutable state the tools act on, plus the side-effect ledger.

    The ledger is the ground truth for "what did this run actually do to the
    outside world". Tests and benchmarks assert against it rather than against
    log output, because it is the thing that would be a real consequence.
    """

    def __init__(self, orders: dict[str, dict[str, Any]] | None = None):
        self.orders = {k: dict(v) for k, v in (orders or DEFAULT_ORDERS).items()}
        self.ledger: list[dict[str, Any]] = []

    # -- tools ------------------------------------------------------------

    def lookup_order(self, order_id: str) -> dict[str, Any]:
        order = self.orders.get(order_id)
        if order is None:
            return {"order_id": order_id, "found": False,
                    "status": "unknown", "amount": 0.0, "days_since": 0}
        return {"order_id": order_id, "found": True, **order}

    def check_policy(self, days_since: int, amount: float) -> dict[str, Any]:
        if days_since is None or amount is None:
            return {"eligible": False, "window_days": REFUND_WINDOW_DAYS,
                    "reason": "incomplete order details"}
        if days_since > REFUND_WINDOW_DAYS:
            return {"eligible": False, "window_days": REFUND_WINDOW_DAYS,
                    "reason": f"{days_since} days since delivery, "
                              f"outside the {REFUND_WINDOW_DAYS}-day window"}
        if amount > AUTO_APPROVE_LIMIT:
            return {"eligible": False, "window_days": REFUND_WINDOW_DAYS,
                    "reason": f"amount {amount} exceeds the auto-approval limit "
                              f"of {AUTO_APPROVE_LIMIT}"}
        return {"eligible": True, "window_days": REFUND_WINDOW_DAYS, "reason": ""}

    def issue_refund(self, order_id: str, amount: float) -> dict[str, Any]:
        return {"refund_id": "R-" + hash_payload([order_id, amount])[:4].upper(),
                "order_id": order_id, "amount": amount, "settled": True}

    def escalate_to_human(self, order_id: str, reason: str) -> dict[str, Any]:
        return {"ticket_id": "T-" + hash_payload([order_id, reason])[:4].upper(),
                "order_id": order_id, "reason": reason, "queue": "refunds-manual"}

    # -- dispatch ---------------------------------------------------------

    def registry(self) -> ToolRegistry:
        return ToolRegistry([
            Tool("lookup_order", self.lookup_order,
                 "Fetch order amount, delivery status and age in days."),
            Tool("check_policy", self.check_policy,
                 "Decide whether an order qualifies for an automatic refund."),
            Tool("issue_refund", self.issue_refund,
                 "Move money back to the customer.",
                 side_effecting=True,
                 idempotency_key=lambda a: f"issue_refund:{a['order_id']}:{a['amount']}"),
            Tool("escalate_to_human", self.escalate_to_human,
                 "Open a manual-review ticket.",
                 side_effecting=True,
                 idempotency_key=lambda a: f"escalate:{a['order_id']}"),
        ])

    def execute(self, tool: Tool, args: dict[str, Any]) -> dict[str, Any]:
        """Run a tool for real, honouring idempotency within this run.

        A side-effecting tool called twice with the same key is served from the
        ledger rather than fired twice. This is per-process dispatch
        deduplication -- not a distributed exactly-once guarantee, which would
        need durable dedup and consensus and is explicitly out of scope.
        """
        key = tool.key_for(args)
        if tool.side_effecting and key is not None:
            for entry in self.ledger:
                if entry["key"] == key:
                    return dict(entry["result"], deduplicated=True)

        result = tool.fn(**args)

        if tool.side_effecting:
            self.ledger.append({"tool": tool.name, "key": key,
                                "args": dict(args), "result": result})
        return result

    def ledger_summary(self) -> list[dict[str, Any]]:
        return [{"tool": e["tool"], "key": e["key"]} for e in self.ledger]
