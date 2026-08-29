"""The two seams.

An agent run touches the outside world in exactly two ways: it asks a model
what to do, and it calls a tool. Those are the only two sources of
nondeterminism, so those are the only two things worth recording.

Deliberately absent: Clock and Rand ports. The demo agent is written not to
need wall-clock time or randomness, which keeps the boundary narrow enough to
describe in one sentence. If a future agent needs them, they become additional
implementations of the same idea -- the design has room, but the MVP does not
pay for it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable


class ModelProvider(ABC):
    """Anything that can answer "given this state, what should the agent do?".

    This is the swap point. A deterministic mock lives behind it today; a real
    LLM client would live behind it unchanged. Nothing above this interface
    knows or cares which one is installed.
    """

    name: str = "model"

    @abstractmethod
    def complete(self, request: dict[str, Any]) -> dict[str, Any]:
        """Map a request dict to a response dict. Must be a pure function of
        `request` for the mock; a real provider is free to be nondeterministic,
        which is precisely why we journal the result."""


@dataclass(frozen=True)
class Tool:
    name: str
    fn: Callable[..., dict[str, Any]]
    description: str = ""
    # Side-effecting tools change the world outside this process. They are the
    # ones replay must never re-execute.
    side_effecting: bool = False
    # Derives a stable key from the args, so a repeat call within a run can be
    # served from the ledger instead of firing twice.
    idempotency_key: Callable[[dict[str, Any]], str] | None = None

    def key_for(self, args: dict[str, Any]) -> str | None:
        return self.idempotency_key(args) if self.idempotency_key else None


class ToolRegistry:
    def __init__(self, tools: list[Tool] | None = None):
        self._tools: dict[str, Tool] = {t.name: t for t in (tools or [])}

    def add(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        if name not in self._tools:
            raise KeyError(f"unknown tool: {name}")
        return self._tools[name]

    def names(self) -> list[str]:
        return sorted(self._tools)
