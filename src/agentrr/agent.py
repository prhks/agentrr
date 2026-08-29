"""The agent loop -- deterministic glue, and nothing else.

This function contains no I/O, no clock, no randomness and no global state. It
reaches the outside world only through `ctx.model(...)` and `ctx.tool(...)`,
which are the two recorded seams.

That restriction is what makes replay sound. Given the same goal and the same
sequence of responses at those two seams, this function must walk the same
path and reach the same final state -- not by convention, but because there is
no other input it could vary on.
"""

from __future__ import annotations

from typing import Any, Protocol

from .events import hash_payload

MAX_STEPS = 12
FINISH = "finish"


class Context(Protocol):
    """What the agent is allowed to do. Implemented by runtime.ExecutionContext."""

    def model(self, request: dict[str, Any]) -> dict[str, Any]: ...
    def tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]: ...


def final_state_hash(goal: str, observations: list[dict[str, Any]],
                     outcome: dict[str, Any]) -> str:
    """Fingerprint of everything the run concluded.

    Replay is considered faithful when this value is identical. Note what is
    absent: no timestamps, no ids drawn from a counter, nothing that could vary
    between two runs for reasons unrelated to behaviour.
    """
    return hash_payload({"goal": goal, "observations": observations, "outcome": outcome})


def run_agent(ctx: Context, goal: str) -> dict[str, Any]:
    """Drive the plan/act loop until the model says it is finished.

    Returns a dict with the outcome, the observation trail, and the state hash.
    """
    observations: list[dict[str, Any]] = []

    for _ in range(MAX_STEPS):
        response = ctx.model({"goal": goal, "observations": observations})
        action = response.get("action") or {}
        tool_name = action.get("tool")
        args = action.get("args") or {}

        if tool_name == FINISH:
            outcome = dict(args)
            return {
                "outcome": outcome,
                "observations": observations,
                "state_hash": final_state_hash(goal, observations, outcome),
            }

        result = ctx.tool(tool_name, args)
        observations.append({"tool": tool_name, "args": args, "result": result})

    # Falling out of the loop is a real failure mode worth surfacing rather
    # than papering over: the agent never converged on a decision.
    outcome = {"status": "TRUNCATED", "amount": 0.0,
               "summary": f"no decision after {MAX_STEPS} steps"}
    return {
        "outcome": outcome,
        "observations": observations,
        "state_hash": final_state_hash(goal, observations, outcome),
    }
