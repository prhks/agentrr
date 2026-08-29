"""M5: the CLI surface, including the exit codes demo.sh depends on."""

import json

from agentrr.cli import main

from conftest import GOAL


def run_cli(tmp_path, *argv):
    return main(["--runs", str(tmp_path / "runs"), *argv])


def test_run_records_and_reports(tmp_path, capsys):
    assert run_cli(tmp_path, "run", "--goal", GOAL) == 0
    out = capsys.readouterr().out
    assert "REFUNDED" in out
    assert "issue_refund" in out
    assert "side effect" in out


def test_replay_verifies_and_exits_zero(tmp_path, capsys):
    run_cli(tmp_path, "run", "--goal", GOAL)
    assert run_cli(tmp_path, "replay", "r_0001") == 0
    out = capsys.readouterr().out
    assert "0 live model calls" in out
    assert "identical" in out


def test_replay_of_a_tampered_journal_exits_nonzero(tmp_path, capsys):
    run_cli(tmp_path, "run", "--goal", GOAL)
    journal = tmp_path / "runs" / "r_0001" / "journal.jsonl"
    lines = journal.read_text().splitlines()
    first = json.loads(lines[0])
    first["response"]["action"] = {"tool": "escalate_to_human",
                                   "args": {"order_id": "A-119", "reason": "x"}}
    lines[0] = json.dumps(first)
    journal.write_text("\n".join(lines) + "\n")

    assert run_cli(tmp_path, "replay", "r_0001") == 1, "divergence must fail loudly"
    out = capsys.readouterr().out
    assert "divergence" in out and "seq 1" in out


def test_fork_then_diff_end_to_end(tmp_path, capsys):
    run_cli(tmp_path, "run", "--goal", GOAL)
    assert run_cli(tmp_path, "fork", "r_0001", "--at", "1", "--set", "days_since=45") == 0
    assert "ESCALATED" in capsys.readouterr().out

    assert run_cli(tmp_path, "diff", "r_0001", "r_0002") == 0
    out = capsys.readouterr().out
    assert "INTERVENTION" in out
    assert "REFUNDED → ESCALATED" in out
    assert "causally decisive" in out


def test_fork_without_set_is_a_usage_error(tmp_path):
    run_cli(tmp_path, "run", "--goal", GOAL)
    assert run_cli(tmp_path, "fork", "r_0001", "--at", "1") == 2


def test_fork_at_bad_seq_is_a_usage_error(tmp_path):
    run_cli(tmp_path, "run", "--goal", GOAL)
    assert run_cli(tmp_path, "fork", "r_0001", "--at", "99", "--set", "x=1") == 2


def test_unknown_run_id_is_a_usage_error(tmp_path):
    assert run_cli(tmp_path, "replay", "r_9999") == 2


def test_ls_and_show(tmp_path, capsys):
    run_cli(tmp_path, "run", "--goal", GOAL)
    run_cli(tmp_path, "fork", "r_0001", "--at", "1", "--set", "days_since=45")
    capsys.readouterr()

    assert run_cli(tmp_path, "ls") == 0
    out = capsys.readouterr().out
    assert "r_0001" in out and "fork of r_0001@1" in out

    assert run_cli(tmp_path, "show", "r_0002") == 0
    assert "forked from r_0001@1" in capsys.readouterr().out


def test_ls_on_an_empty_store_is_not_an_error(tmp_path, capsys):
    assert run_cli(tmp_path, "ls") == 0
    assert "no runs yet" in capsys.readouterr().out
