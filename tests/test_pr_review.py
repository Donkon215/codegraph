from __future__ import annotations

import json

from click.testing import CliRunner

from codegraph.cli import main
from codegraph.cli.core import EXIT_VALIDATION_FAIL
from codegraph.pr_review import review_pull_request


def _build(runner, monkeypatch, root, *, introduce_cycle):
    root.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n")
    (root / "a.py").write_text(
        "from b import helper\n\ndef start():\n    return helper()\n"
        if introduce_cycle else "def start():\n    return 1\n"
    )
    (root / "b.py").write_text("from a import start\n\ndef helper():\n    return start()\n")
    (root / "tests").mkdir()
    (root / "tests" / "test_calls.py").write_text(
        "from a import start\n\ndef test_start():\n    assert start() == 1\n"
    )
    monkeypatch.chdir(root)
    result = runner.invoke(main, ["build"])
    assert result.exit_code == 0, result.output
    result = runner.invoke(main, [
        "suggest", "add", "--type", "forbidden_call",
        "--source", "a.py::start", "--target", "b.py::helper", "--reason", "Keep entry leaf-only",
    ])
    assert result.exit_code == 0, result.output


def test_review_reports_new_findings_and_uses_an_opt_in_exit_status(monkeypatch, tmp_path):
    runner = CliRunner()
    base, head = tmp_path / "base", tmp_path / "head"
    _build(runner, monkeypatch, base, introduce_cycle=False)
    _build(runner, monkeypatch, head, introduce_cycle=True)

    result = runner.invoke(main, ["pr-review", "--base", str(base), "--json"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["has_blocking_findings"]
    assert len(report["new_call_cycles"]) == 1
    assert report["new_call_cycles"][0]["nodes"] == ["a.py::start", "b.py::helper"]
    assert {tuple(edge[key] for key in ("source", "target")) for edge in
            report["new_call_cycles"][0]["edges"] if edge["introduced"]} == {
        ("a.py::start", "b.py::helper"),
    }
    assert report["new_policy_violations"][0]["rule_type"] == "forbidden_call"
    assert report["suggested_tests"] == [{
        "id": "tests/test_calls.py::test_start",
        "file": "tests/test_calls.py",
        "triggering_nodes": ["a.py::start"],
    }]

    artifact = tmp_path / "report.json"
    result = runner.invoke(main, [
        "pr-review", "--base", str(base), "--fail-on-findings", "--json-file", str(artifact),
    ])
    assert result.exit_code == EXIT_VALIDATION_FAIL
    assert "### New call cycles" in result.output
    assert "<code>a.py::start</code> → <code>b.py::helper</code> (added)" in result.output
    assert "Keep entry leaf-only" in result.output
    assert json.loads(artifact.read_text(encoding="utf-8")) == report

    same = review_pull_request(head, head)
    assert not same["has_blocking_findings"]
    assert not same["new_call_cycles"]
    assert not same["new_policy_violations"]


def test_review_asks_for_a_missing_base_build(monkeypatch, tmp_path):
    runner = CliRunner()
    base, head = tmp_path / "base", tmp_path / "head"
    base.mkdir()
    _build(runner, monkeypatch, head, introduce_cycle=False)

    result = runner.invoke(main, ["pr-review", "--base", str(base)])

    assert result.exit_code != 0
    assert "before reviewing it" in result.output
