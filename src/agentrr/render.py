"""Terminal rendering. Kept apart from the logic so the logic stays testable."""

from __future__ import annotations

import os
import sys
from typing import Any

from .events import MODEL
from .events import Event

_ENABLED = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _c(code: str):
    def wrap(text: Any) -> str:
        return f"\033[{code}m{text}\033[0m" if _ENABLED else str(text)
    return wrap


dim = _c("2")
bold = _c("1")
red = _c("31")
green = _c("32")
yellow = _c("33")
blue = _c("34")
magenta = _c("35")
cyan = _c("36")

OK = green("✓")
BAD = red("✗")
WARN = yellow("⚠")


def fmt_value(value: Any, width: int = 46) -> str:
    if isinstance(value, str):
        text = value
    elif isinstance(value, bool) or value is None:
        text = str(value).lower() if isinstance(value, bool) else "null"
    else:
        text = str(value)
    return text if len(text) <= width else text[: width - 1] + "…"


def fmt_kv(payload: dict[str, Any], keys: list[str] | None = None, width: int = 46) -> str:
    items = [(k, payload[k]) for k in (keys or payload) if k in payload]
    return ", ".join(f"{dim(k)}={fmt_value(v, width)}" for k, v in items)


def render_event(event: Event, *, marker: str = " ") -> list[str]:
    """One event as one or two indented lines."""
    head = f"  {marker} {dim('seq')} {event.seq:<2}"

    if event.kind == MODEL:
        thought = event.response.get("thought", "")
        action = (event.response.get("action") or {}).get("tool", "?")
        return [f"{head} {blue('model')}  {fmt_value(thought, 62)}",
                f"       {dim('└─ decides:')} {bold(action)}"]

    flag = f"  {WARN} {yellow('side effect')}" if event.side_effecting else ""
    args = fmt_kv(event.request)
    result = fmt_kv(event.response)
    return [f"{head} {magenta('tool')}   {bold(event.name)}({args}){flag}",
            f"       {dim('└─')} {result}"]


def render_trace(events: list[Event], *, intervened_seq: int | None = None) -> str:
    lines: list[str] = []
    for event in events:
        marker = cyan("◆") if event.seq == intervened_seq or event.intervened else " "
        lines.extend(render_event(event, marker=marker))
    return "\n".join(lines)


def render_outcome(outcome: dict[str, Any]) -> str:
    status = outcome.get("status", "?")
    colour = green if status == "REFUNDED" else yellow if status == "ESCALATED" else red
    amount = outcome.get("amount", 0.0)
    return f"{bold('outcome')}  {colour(bold(status))}  {dim('amount')}={amount}"
