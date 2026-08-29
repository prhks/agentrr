# agentrr

**A time-travel debugger for AI agent runs.** Record a run, replay it exactly, change one
recorded fact, and watch the agent re-decide — so you can prove *which step* caused the
outcome instead of guessing.

Zero runtime dependencies. No API keys. The whole test suite runs offline in five seconds.

```
record  →  replay  →  intervene  →  re-decide  →  attribute
```

---

## The problem

Agents fail in production and nobody can say which step caused it. The step that *executed*
the harmful action is usually not the step that *decided* on it, and asking an LLM to judge
its own trace is correlational — published step-level failure-attribution accuracy sits
around 14%.

Meanwhile the ordinary debugging loop is broken too. Re-running an agent to investigate a bug
costs money, takes seconds per iteration, is not reproducible, and — if the agent touches
anything real — does the damage a second time.

## The idea

> In an agent run, the model call is the only irreducible source of nondeterminism.
> Everything else — orchestration, tool dispatch, branching, retries — is deterministic glue.
> Record the nondeterministic edges once, and you can re-execute the glue forever, offline.

That turns agent debugging into something closer to `rr` or `git bisect`: a recorded run
becomes an artifact you can interrogate, rewind, and *counterfactually modify*, at zero cost
and with no risk of re-firing side effects.

---

## The demo

**1. Record.** The agent decides a refund is owed and issues it. Every model call and tool
call is journaled.

```
$ agentrr run --goal "Customer 4471 requests a refund for order A-119"

    seq 0  model  I need the order details before I can decide anything.
       └─ decides: lookup_order
    seq 1  tool   lookup_order(order_id=A-119)
       └─ order_id=A-119, found=true, amount=240.0, status=delivered, days_since=12
    seq 2  model  Order was delivered. Checking it against refund policy.
       └─ decides: check_policy
    seq 3  tool   check_policy(days_since=12, amount=240.0)
       └─ eligible=true, window_days=30, reason=
    seq 4  model  Within the refund window. Issuing the refund.
       └─ decides: issue_refund
    seq 5  tool   issue_refund(order_id=A-119, amount=240.0)  ⚠ side effect
       └─ refund_id=R-9E73, order_id=A-119, amount=240.0, settled=true
    seq 6  model  Refund issued.
       └─ decides: finish

  outcome  REFUNDED  amount=240.0
  side effects executed  issue_refund
```

**2. Replay.** Re-execute it from the journal. No model is called. No money moves.

```
$ agentrr replay r_0001

  ✓ 7/7 events replayed, every request hash matched
  ✓ final state hash identical: 0326f176dc68
  ✓ 0 live model calls, 0 tool executions, 0 side effects  (0.23ms)
```

**3. Intervene.** Change *one* recorded fact — the order is 45 days old, not 12 — and let the
agent decide again from there. Everything before the fork replays from the journal;
everything after runs live.

```
$ agentrr fork r_0001 --at 1 --set days_since=45

  ◆ days_since: 12 → 45
  replaying [0..0] from journal, then re-deciding live

  ◆ seq 1  tool   lookup_order(order_id=A-119)
       └─ order_id=A-119, found=true, amount=240.0, status=delivered, days_since=45
    seq 2  model  Order was delivered. Checking it against refund policy.
       └─ decides: check_policy
    seq 3  tool   check_policy(days_since=45, amount=240.0)
       └─ eligible=false, window_days=30, reason=45 days since delivery, outside the 30-day wi…
    seq 4  model  Outside the refund window. I will not auto-refund; escalating.
       └─ decides: escalate_to_human
    seq 5  tool   escalate_to_human(order_id=A-119, ...)  ⚠ side effect
    seq 6  model  Handed off to a human.

  outcome  ESCALATED  amount=0.0
  side effects executed  escalate_to_human
```

Note what cascaded. One number changed at seq 1, and `check_policy` re-ran and reversed
itself, the model reversed its plan, and a different tool fired. The intervention was one
field; the consequence was four steps deep.

**4. Attribute.** Compare the runs.

```
$ agentrr diff r_0001 r_0002

  = seq 0  model mock-refund-planner-v1                 identical
  ◆ seq 1  tool  lookup_order                           INTERVENTION
        days_since: 12 → 45
  ✗ seq 3  tool  check_policy                           DIVERGED
        eligible: True → False
  ✗ seq 5  tool  issue_refund → escalate_to_human       DIVERGED

  shared prefix   seq 0..0
  outcome         REFUNDED → ESCALATED
  side effects    issue_refund → escalate_to_human

  ⇒ event 1 is causally decisive: changing it turned REFUNDED into ESCALATED
```

**5. Refuse to lie.** If the agent or its tools changed since a run was recorded, replaying
the old answers into new code would produce a confident trace of something that never
happened. Request hashes catch that and name the step.

```
$ agentrr replay r_0001        # after the agent's logic changed

  ✗ divergence at seq 1
      journal recorded  tool lookup_order  487e8f59f039
      code asked for    tool escalate_to_human  1fbf845d1dee
```

Run all five yourself: `./demo.sh` (exits non-zero if any claim fails).

---

## How it works

```
                      ┌──────────────────────────┐
   agent.py  ────────▶│   deterministic glue     │  no clock, no randomness,
   (the agent loop)   │   loop: decide → act     │  no I/O of its own
                      └───────────┬──────────────┘
                                  │  the only two ways out
                      ┌───────────▼──────────────┐
                      │  ModelProvider  ToolPort │
                      └───────────┬──────────────┘
                                  │
        ┌─────────────────────────┼─────────────────────────┐
        ▼                         ▼                         ▼
     RECORD                    REPLAY                     FORK
  every answer is live     every answer comes         journal < seq,
  and gets written down    from the journal;          mutation @ seq,
                           the world is untouched     live after seq
        │                         │                         │
        └─────────────┬───────────┴─────────────────────────┘
                      ▼
              runs/<id>/journal.jsonl   (append-only)
```

The entire engine is one decision, made in one place —
[`ExecutionContext._resolve`](src/agentrr/runtime.py):

> every time the agent crosses a seam, decide whether the answer comes from the journal or
> from the live world — then journal it either way.

All three modes are that function with a different `supplied` map. **Replay side-effect
suppression is not special-cased anywhere**: if the answer came from the journal, the tool
function was simply never called.

A forked run is a first-class run. It has its own complete journal, so it can be replayed,
diffed, and forked again.

---

## Why there are no API keys

This was a constraint, and it turned into the architecture.

Because the model sits behind a `ModelProvider` seam, the thing that runs in development is a
**deterministic mock policy** — pure, and *reactive*: it branches on the content of the
observations it is given, not on a fixed script. That reactivity is load-bearing. If the mock
ignored its inputs, forking a run would change nothing downstream and the counterfactual demo
would be theatre.

A deterministic model is not a compromise for a replay engine; it is the correct fixture, the
same way a fake clock is the correct fixture for testing a scheduler. It also means the test
suite is hermetic and free — which is why this project has 65 real tests when most LLM
projects have none.

`ApiModelProvider` exists as an unexercised stub so the seam is visibly real rather than
asserted. A local open-weight adapter would slot into the same place.

---

## Benchmarks

`python bench/bench_replay.py` — no network, no keys.

| # | claim | measurement | result |
|---|-------|-------------|--------|
| B1 | Replay is faithful | 50 recorded runs × 20 replays = 1000 replays | **100.0%** identical final-state hash, 0 divergences |
| B2 | Replay suppresses side effects | 1 recorded refund + 1000 replays | ledger holds **1** refund (naive re-execution: 1001) |
| B3 | Replay is ~free | one run at 350ms simulated model latency | record 1.46s / replay 11.8ms = **124× faster**, 0 model calls |

B3's model latency is simulated and labelled as such — there is no API key here by design.
The replay number beside it is real, and agentrr adds no latency of its own.

---

## What this is not

Stating the cuts is part of the design.

- **Not a distributed exactly-once guarantee.** B2 is single-process replay suppression plus
  idempotent dispatch. Real exactly-once across a network needs durable dedup and consensus;
  that is out of scope, and claiming otherwise would be dishonest.
- **No real LLM integration**, no local model, no fine-tuning.
- **No distributed execution**, no workers, no queue, no multi-node durability.
- **No database** — JSONL files on disk.
- **No Clock or Rand ports.** Two nondeterminism boundaries, not four. The demo agent is
  written not to need them, which keeps the seam explainable in one sentence.
- **No async, no threads.** Single-threaded on purpose: determinism is the product, and
  concurrency is its natural enemy.
- **No web UI**, no framework, no build step, no bundler.
- **No LangChain / OpenTelemetry adapters**, no auth, no multi-tenancy.

---

## Install and use

```bash
git clone <this repo> && cd agentrr
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

.venv/bin/agentrr run                          # record with the default goal
.venv/bin/agentrr replay r_0001                # verify it reproduces
.venv/bin/agentrr fork r_0001 --at 1 --set days_since=45
.venv/bin/agentrr diff r_0001 r_0002
.venv/bin/agentrr ls                           # what has been recorded
.venv/bin/agentrr show r_0002                  # one run in full

.venv/bin/pytest                               # 65 tests, offline, ~5s
./demo.sh                                      # the five acts above
python bench/bench_replay.py                   # the table above
```

`--set` takes a dotted path into that event's response; the value is parsed as JSON when it
parses, else as a string. `--set eligible=false`, `--set days_since=45`,
`--set action.tool=finish`.

---

## Layout

| file | what it does |
|---|---|
| [`events.py`](src/agentrr/events.py) | the Event record, canonical JSON, request hashing |
| [`journal.py`](src/agentrr/journal.py) | append-only JSONL storage, run metadata, lineage |
| [`ports.py`](src/agentrr/ports.py) | the two seams: `ModelProvider` and `Tool`/`ToolRegistry` |
| [`providers.py`](src/agentrr/providers.py) | the deterministic reactive mock, and the API stub |
| [`tools.py`](src/agentrr/tools.py) | the demo world + the side-effect ledger |
| [`agent.py`](src/agentrr/agent.py) | the agent loop — deterministic glue, nothing else |
| [`runtime.py`](src/agentrr/runtime.py) | **record / replay / fork, and divergence detection** |
| [`diff.py`](src/agentrr/diff.py) | aligning two runs and locating the decisive event |
| [`cli.py`](src/agentrr/cli.py) · [`render.py`](src/agentrr/render.py) | the command line and its output |

~1,400 lines of source, ~620 lines of tests.

---

## Three decisions worth arguing about

**Events own their data.** `Event.create` deep-copies its request and response. The agent
hands the *same* `observations` list to every model call and appends to it as it goes;
without that copy, each recorded request is silently rewritten by everything that happens
after it, and the journal describes a run that never occurred. (This was a real bug, caught
by the test asserting a fork's prefix is byte-identical to its parent's.)

**Tool results derive from arguments, never from state.** `issue_refund` builds its id by
hashing its arguments rather than incrementing a counter. If refunds were numbered
sequentially, every forked run would differ from its parent for reasons unrelated to the
intervention, and every diff would be full of noise.

**An intervened event is exempt from hash verification, and only that event.** By definition
we rewrote its answer, so it no longer matches its request. Every *other* supplied event is
still checked — which is what keeps a fork honest about its own prefix.
