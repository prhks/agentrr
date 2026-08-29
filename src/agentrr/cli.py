"""Command line interface.

    agentrr run   --goal "..."             record a fresh run
    agentrr replay <run>                   re-execute it from the journal and verify
    agentrr fork   <run> --at N --set k=v  change one recorded answer, re-decide the rest
    agentrr diff   <a> <b>                 show where two runs parted ways
    agentrr ls | show <run>                browse what has been recorded
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from . import runtime
from .diff import DIVERGED, INTERVENED, ONLY_A, ONLY_B, SAME, diff_runs
from .journal import RunStore
from .render import (BAD, OK, WARN, bold, cyan, dim, fmt_kv, green, magenta,
                     red, render_outcome, render_trace, yellow)
from .runtime import Divergence

DEFAULT_GOAL = "Customer 4471 requests a refund for order A-119"


def _store(args: argparse.Namespace) -> RunStore:
    return RunStore(args.runs)


# -- commands -------------------------------------------------------------


def cmd_run(args: argparse.Namespace) -> int:
    result = runtime.record(_store(args), args.goal)
    print(f"\n{bold('recording')} {cyan(result.run_id)}  {dim(args.goal)}\n")
    print(render_trace(result.events))
    print(f"\n  {render_outcome(result.outcome)}")
    print(f"  {dim('side effects executed')}  "
          f"{', '.join(e['tool'] for e in result.ledger) or dim('none')}")
    print(f"  {dim('run id')}  {cyan(result.run_id)}   "
          f"{dim('events')} {len(result.events)}   "
          f"{dim('live model calls')} {result.live_model_calls}\n")
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    store = _store(args)
    try:
        result = runtime.replay(store, args.run)
    except Divergence as exc:
        print(f"\n  {BAD} {red('divergence')} at seq {bold(exc.seq)}")
        print(f"      {dim('journal recorded')}  {exc.kind} {bold(exc.recorded_name)}"
              f"  {dim(exc.expected)}")
        print(f"      {dim('code asked for  ')}  {exc.kind} {bold(exc.name)}"
              f"  {dim(exc.actual)}")
        why = "The agent or its tools changed since this run was recorded."
        stopped = "Replaying old answers into new code would be meaningless, so this stopped."
        print("\n  " + dim(why))
        print("  " + dim(stopped) + "\n")
        return 1

    n = len(result.events)
    print(f"\n{bold('replaying')} {cyan(result.run_id)}\n")
    if args.trace:
        print(render_trace(result.events) + "\n")
    print(f"  {OK} {n}/{n} events replayed, every request hash matched")
    mark = OK if result.verified else BAD
    print(f"  {mark} final state hash {'identical' if result.verified else 'DIFFERS'}: "
          f"{result.state_hash}")
    print(f"  {OK} {result.live_model_calls} live model calls, "
          f"{result.live_tool_calls} tool executions, "
          f"{len(result.ledger)} side effects  "
          f"{dim(f'({result.elapsed_ms:.2f}ms)')}\n")
    return 0 if result.verified else 1


def cmd_fork(args: argparse.Namespace) -> int:
    store = _store(args)
    mutations = dict(runtime.parse_set(expr) for expr in args.set)
    if not mutations:
        print(f"{BAD} fork needs at least one --set path=value", file=sys.stderr)
        return 2

    source = store.load(args.run)
    target = source.events[args.at] if args.at < len(source.events) else None
    if target is None:
        print(f"{BAD} seq {args.at} out of range for {source.run_id}", file=sys.stderr)
        return 2

    print(f"\n{bold('forking')} {cyan(source.run_id)} "
          f"{dim('at seq')} {args.at} {dim('(' + target.kind + ' ' + target.name + ')')}")
    for path, value in mutations.items():
        old = target.response.get(path, dim("(absent)"))
        print(f"  {cyan('◆')} {path}: {yellow(old)} {dim('→')} {green(value)}")
    prefix = f"[0..{args.at - 1}]" if args.at else "nothing"
    print("  " + dim(f"replaying {prefix} from journal, then re-deciding live") + "\n")

    result = runtime.fork(store, args.run, args.at, mutations)
    print(render_trace(result.events, intervened_seq=args.at))
    print(f"\n  {render_outcome(result.outcome)}")
    print(f"  {dim('side effects executed')}  "
          f"{', '.join(e['tool'] for e in result.ledger) or dim('none')}")
    print(f"  {dim('run id')}  {cyan(result.run_id)}   "
          f"{dim('forked from')} {source.run_id}@{args.at}\n")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    d = diff_runs(_store(args), args.run_a, args.run_b)
    print(f"\n{bold('diff')}  {cyan(d.run_a)} {dim('→')} {cyan(d.run_b)}\n")

    glyph = {SAME: dim("  ="), INTERVENED: cyan("  ◆"), DIVERGED: red("  ✗"),
             ONLY_A: red("  −"), ONLY_B: green("  +")}
    label = {SAME: dim("identical"), INTERVENED: cyan("INTERVENTION"),
             DIVERGED: red("DIVERGED"), ONLY_A: red("only in " + d.run_a),
             ONLY_B: green("only in " + d.run_b)}

    for row in d.rows:
        event = row.b or row.a
        name = event.name
        if row.renamed:
            name = f"{row.a.name} → {row.b.name}"
        print(f"{glyph[row.status]} {dim('seq')} {row.seq:<2} "
              f"{event.kind:5} {name:<38} {label[row.status]}")
        for path, before, after in row.changes[:4]:
            print(f"        {dim(path)}: {yellow(before)} {dim('→')} {green(after)}")

    print(f"\n  {dim('shared prefix')}   seq 0..{d.shared_prefix - 1}"
          if d.shared_prefix else f"\n  {dim('shared prefix')}   none")
    print(f"  {dim('outcome')}         {d.outcome_a.get('status')} "
          f"{dim('→')} {d.outcome_b.get('status')}")
    print(f"  {dim('side effects')}    "
          f"{', '.join(d.side_effects('a')) or 'none'} {dim('→')} "
          f"{', '.join(d.side_effects('b')) or 'none'}")
    print(f"\n  {bold('⇒ ' + d.summary())}\n")
    return 0


def cmd_ls(args: argparse.Namespace) -> int:
    runs = _store(args).list()
    if not runs:
        print(f"{dim('no runs yet — try: agentrr run')}")
        return 0
    header = f"{'RUN':<9}{'STATUS':<12}{'OUTCOME':<12}{'EVENTS':<8}{'SIDE EFFECTS':<20}ORIGIN"
    print("\n" + bold(header))
    for meta in runs:
        effects = ", ".join(e["tool"] for e in meta.side_effects) or "-"
        origin = "-"
        if meta.parent_run_id:
            origin = f"fork of {meta.parent_run_id}@{meta.forked_at_seq}"
        status = meta.outcome.get("status", "-")
        row = (cyan(f"{meta.run_id:<9}") + f"{meta.status:<12}{status:<12}"
               f"{meta.event_count:<8}{effects:<20}" + dim(origin))
        print(row)
    print()
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    run = _store(args).load(args.run)
    print(f"\n{bold(run.run_id)}  {dim(run.meta.goal)}")
    if run.meta.parent_run_id:
        print(f"  {dim('forked from')} {run.meta.parent_run_id}"
              f"@{run.meta.forked_at_seq}")
    print(f"  {dim('state hash')} {run.meta.final_state_hash}\n")
    print(render_trace(run.events))
    print(f"\n  {render_outcome(run.meta.outcome)}\n")
    return 0


# -- wiring ---------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentrr",
        description="Record, deterministically replay, and intervene on agent runs.")
    parser.add_argument("--runs", default="runs", metavar="DIR",
                        help="where runs are stored (default: ./runs)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="record a fresh agent run")
    p.add_argument("--goal", default=DEFAULT_GOAL)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("replay", help="re-execute a run from its journal and verify it")
    p.add_argument("run")
    p.add_argument("--trace", action="store_true", help="also print the replayed trace")
    p.set_defaults(func=cmd_replay)

    p = sub.add_parser("fork", help="change one recorded answer and re-decide the rest")
    p.add_argument("run")
    p.add_argument("--at", type=int, required=True, metavar="SEQ")
    p.add_argument("--set", action="append", default=[], metavar="PATH=VALUE",
                   help="rewrite a field of that event's response (repeatable)")
    p.set_defaults(func=cmd_fork)

    p = sub.add_parser("diff", help="compare two runs")
    p.add_argument("run_a")
    p.add_argument("run_b")
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("ls", help="list recorded runs")
    p.set_defaults(func=cmd_ls)

    p = sub.add_parser("show", help="print one run in full")
    p.add_argument("run")
    p.set_defaults(func=cmd_show)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (KeyError, IndexError, ValueError) as exc:
        print(f"{BAD} {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
