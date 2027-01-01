"""Rebuild and compare a source preview, with opt-in execution of trusted project code."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from codegraph.annotator import load_graph1
from codegraph.architecture_graph import ArchitectureGraph
from codegraph.extractor import load_graph0
from codegraph.graphify_search import _metrics, current_snapshot
from codegraph.move_simulation import call_snapshot
from codegraph.move_source import UnsupportedMoveError, rewrite_copy
from codegraph.pr_review import review_pull_request
from codegraph.suggest import find_dangling_rules, load_suggested_workflow
from codegraph.utils.file_discovery import discover_source_files

_CONFIG = (
    ".gitignore",
    "pyproject.toml",
    "pytest.ini",
    "setup.cfg",
    "tox.ini",
    "mypy.ini",
    ".mypy.ini",
    ".codegraph/config.yaml",
    ".codegraph/workflow/suggested_workflow.json",
)


def _copy_inputs(root, target):
    # No symlinks, Git metadata, old indexes, virtual environments or arbitrary dotfiles.
    (target / ".codegraph").mkdir(parents=True)
    sources = discover_source_files(
        root, [".py", ".pyi", ".js", ".ts", ".mjs", ".cjs", ".tsx", ".jsx"]
    )
    for path in sources + [root / name for name in _CONFIG if (root / name).exists()]:
        if not path.is_file() or path.resolve() != path:
            raise UnsupportedMoveError(
                f"Cannot copy linked or special input {path.relative_to(root)}."
            )
        dest = target / path.relative_to(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)


def _run(root, args, timeout):
    # Avoid the caller's PYTHONPATH, Git overrides, plugin autoload and user site.
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "PATHEXT", "COMSPEC", "LANG", "LC_ALL"}
    }
    home = root / ".preview-home"
    home.mkdir(exist_ok=True)
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        TMP=str(home),
        TEMP=str(home),
        TMPDIR=str(home),
        PYTHONUTF8="1",
        PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    with tempfile.TemporaryFile() as output:
        try:
            proc = subprocess.run(
                [sys.executable, *args],
                cwd=root,
                env=env,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
        except subprocess.TimeoutExpired:
            return {"status": "timeout"}
        result = {"status": "passed" if proc.returncode == 0 else "failed", "exit": proc.returncode}
        if proc.returncode:
            output.seek(max(0, output.tell() - 2000))
            result["output"] = output.read().decode("utf-8", errors="replace")
        return result


def _build(root, timeout):
    # Do not import a target project's codegraph.py or sitecustomize.py during a static preview.
    entry = (
        "import sys; sys.path.insert(0, sys.argv.pop(1)); from codegraph.cli import main; main()"
    )
    result = _run(
        root,
        [
            "-I",
            "-B",
            "-X",
            "utf8",
            "-c",
            entry,
            str(Path(__file__).resolve().parents[1]),
            "--quiet",
            "build",
            "--no-cache",
        ],
        timeout,
    )
    if result["status"] != "passed":
        raise UnsupportedMoveError(f"Rebuild {result['status']}. {result.get('output', '')}")
    return ArchitectureGraph.load(root)


def _pytest(root, files, timeout):
    xml = root.parent / f"{root.name}.xml"
    result = _run(
        root,
        [
            "-m",
            "pytest",
            "-q",
            "-o",
            "addopts=",
            "-o",
            "junit_logging=out-err",
            "-o",
            "junit_log_passing_tests=true",
            f"--junitxml={xml}",
            "--",
            *files,
        ],
        timeout,
    )
    if not xml.is_file() or result["status"] == "timeout":
        if result["status"] == "passed":
            result["status"] = "no_results"
        return result
    cases = []
    for test in ET.parse(xml).iter("testcase"):
        outcome = next(
            (tag for tag in ("failure", "error", "skipped") if test.find(tag) is not None), "passed"
        )
        case = {"id": f"{test.get('classname')}::{test.get('name')}", "outcome": outcome}
        for tag in ("system-out", "system-err"):
            output = test.findtext(tag) or ""
            if output:
                case[tag] = hashlib.sha256(output.encode()).hexdigest()
        cases.append(case)
    result["cases"] = sorted(cases, key=lambda item: item["id"])
    if result["status"] == "passed" and (not cases or any(c["outcome"] != "passed" for c in cases)):
        result["status"] = "incomplete"
    return result


def _compare_runs(report, key, before, after):
    check = report[key] = {"before": before, "after": after, "status": "incomplete"}
    if before["status"] != "passed":
        report["reasons"].append(
            f"{key} baseline {before['status']}. Cannot attribute a regression."
        )
    elif after["status"] == "failed" and (
        after["exit"] == 1 or any(c["outcome"] == "error" for c in after.get("cases", []))
    ):
        check["status"] = "regression"
        report["verdict"] = "REJECT"
        report["reasons"].append(f"{key} failed only after the move.")
    elif after["status"] != "passed":
        report["reasons"].append(f"{key} did not produce comparable passing results.")
    elif before.get("cases") != after.get("cases"):
        report["reasons"].append(
            "Test identities or captured outputs changed. Inspect the test evidence."
        )
    else:
        check["status"] = "passed"


def _dangling(root):
    rules = find_dangling_rules(load_suggested_workflow(root), load_graph0(root), load_graph1(root))
    return {(rule.rule_id, rule.side) for rule in rules}


def _compare_graphs(report, base, head, actual, calls):
    moves = report["moves"]
    ids = {node: f"{dest}::{node.split('::')[1]}" for node, dest in moves.items()}
    predicted = {(ids.get(a, a), ids.get(b, b)) for a, b in calls}
    symbols, _, observed, counts = call_snapshot(actual)
    report["observed"] = _metrics(counts)[0]
    report["reconciliation"] = {
        "missing_definitions": sorted(set(ids.values()) - symbols.keys()),
        "old_definitions": sorted(set(moves) & symbols.keys()),
        "missing_calls": sorted(predicted - observed),
        "unexpected_calls": sorted(observed - predicted),
        "metrics_match": report["observed"] == report["after"],
    }
    report["matches"] = (
        predicted == observed
        and report["observed"] == report["after"]
        and set(ids.values()) <= symbols.keys()
        and not set(moves) & symbols.keys()
    )
    if not report["matches"]:
        report["reasons"].append("The rebuilt graph differs from the forecast.")
    review = review_pull_request(base, head)
    report["review"] = review
    review["new_dangling_rules"] = sorted(_dangling(head) - _dangling(base))
    linked = {node for test in review["suggested_tests"] for node in test["triggering_nodes"]}
    review["uncovered_moves"] = sorted(
        old for old, new in ids.items() if old not in linked and new not in linked
    )
    if review["uncovered_moves"]:
        report["reasons"].append("Some moved functions have no indexed test path.")
    if review["has_blocking_findings"]:
        report["verdict"] = "REJECT"
        report["reasons"].append("New function call cycle or blocking rule violation.")
    elif review["new_policy_violations"] or review["new_dangling_rules"]:
        report["reasons"].append("Review new policy warnings or rules that lost their targets.")


def verify_moves(root, report, snapshot, calls, run_tests, type_check, timeout):
    """Never apply a diff to the user's checkout. A copy is not an OS sandbox."""
    report["source"] = {"status": "incomplete"}
    try:
        with tempfile.TemporaryDirectory(prefix="cg-move-") as tmp:
            base, head = Path(tmp) / "base", Path(tmp) / "head"
            if root in base.resolve().parents:
                raise UnsupportedMoveError("Choose a temporary directory outside the project.")
            _copy_inputs(root, base)
            shutil.copytree(base, head)
            original = _build(base, timeout)
            if current_snapshot(base, original) != snapshot or call_snapshot(original)[2] != calls:
                raise UnsupportedMoveError("The clean baseline differs from the original build.")
            report["source"] = rewrite_copy(head, report["moves"])
            actual = _build(head, timeout)
            _compare_graphs(report, base, head, actual, calls)
            if type_check:
                args = [
                    "-m",
                    "mypy",
                    "--no-incremental",
                    "--no-pretty",
                    "--",
                    *report["source"]["files"],
                ]
                _compare_runs(
                    report, "type_check", _run(base, args, timeout), _run(head, args, timeout)
                )
            if run_tests:
                files = sorted({t["file"] for t in report["review"]["suggested_tests"]})
                if not files:
                    report["tests"] = {"status": "no_linked_tests"}
                    report["reasons"].append("No affected test files found.")
                else:
                    _compare_runs(
                        report,
                        "tests",
                        _pytest(base, files, timeout),
                        _pytest(head, files, timeout),
                    )
                    report["tests"]["files"] = files
            else:
                report["reasons"].append(
                    "Behavior unverified. Use --run-tests only on trusted code."
                )
            if current_snapshot(root, original) != snapshot:
                raise UnsupportedMoveError("Project files changed during verification.")
        if not report["reasons"] and report["tests"]["status"] == "passed":
            report["verdict"] = "ACCEPT"
    except (SyntaxError, OSError, ValueError, ET.ParseError) as exc:
        report["source"]["status"] = "incomplete"
        report["reasons"].append(str(exc))
