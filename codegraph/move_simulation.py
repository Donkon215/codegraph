"""Recompute one joint forecast from explicit, one-based Graphify selections."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from codegraph.architecture_graph import ArchitectureGraph
from codegraph.git_utils import get_current_commit
from codegraph.graphify_search import (
    _is_test,
    _metrics,
    current_snapshot,
    production_calls,
    project_moves,
)
from codegraph.utils.file_discovery import discover_source_files


def call_snapshot(graph: ArchitectureGraph):
    """Use precisely the same production call population as search."""
    symbols, files, calls, _ = production_calls(graph)
    counts = Counter((files[a], files[b]) for a, b in calls if files[a] != files[b])
    return symbols, files, calls, counts


def _select(root, plan, numbers, symbols, files, calls):
    candidates = plan.get("candidates")
    if not isinstance(candidates, list):
        raise ValueError("Expected a list of Graphify candidates.")
    paths = {p.relative_to(root).as_posix() for p in discover_source_files(root, [".py"])}
    moves = {}
    targets = set()
    for number in numbers:
        if not 1 <= number <= len(candidates):
            raise ValueError(f"Candidate {number} is outside this report.")
        item = candidates[number - 1]
        if not isinstance(item, dict) or item.get("action") != "move_function":
            raise ValueError("Expected a move_function candidate.")
        node, dest = item.get("node"), item.get("to")
        if not isinstance(node, str) or not isinstance(dest, str):
            raise ValueError("Expected a node and a destination file.")
        src, _, name = node.partition("::")
        if (
            src not in paths
            or dest not in paths
            or src == dest
            or src != item.get("from")
            or files.get(node) != src
            or symbols[node]["type"] != "function"
            or not name.isidentifier()
            or name.startswith("__")
            or _is_test(src)
            or _is_test(dest)
        ):
            raise ValueError(f"Invalid production function or destination for candidate {number}.")
        target = f"{dest}::{name}"
        if node in moves or target in targets or target in symbols:
            raise ValueError(f"Conflicting move for {node} to {dest}.")
        if not any(
            (a == node and files[b] == dest) or (b == node and files[a] == dest) for a, b in calls
        ):
            raise ValueError(f"No static call supports moving {node} to {dest}.")
        moves[node] = dest
        targets.add(target)
    return moves


def simulate_moves(
    root: Path,
    plan: dict,
    numbers: tuple[int, ...],
    *,
    verify_source=False,
    run_tests=False,
    type_check=False,
    timeout=120,
) -> dict:
    root = root.resolve()
    if not numbers:
        raise ValueError("Select a Graphify move with --candidate 1 (repeat to combine).")
    graph = ArchitectureGraph.load(root)
    snapshot = current_snapshot(root, graph)
    if (
        plan.get("head") != get_current_commit(root)
        or plan.get("python_snapshot") != snapshot
        or graph.metadata.get("build_quality", {}).get("python_snapshot") != snapshot
    ):
        raise ValueError("Stale or unversioned report. Rebuild both graphs and save a new search.")
    symbols, files, calls, counts = call_snapshot(graph)
    before, groups = _metrics(counts)
    if before != plan.get("baseline"):
        raise ValueError("Graph baseline changed. Rebuild both graphs and save a new search.")
    moves = _select(root, plan, numbers, symbols, files, calls)
    membership = {m: i for i, group in enumerate(groups) for m in group}
    after, cycles, removed, added = project_moves(moves, files, calls, counts, membership)
    report = {
        "simulated": True,
        "scope": "static production calls",
        "moves": moves,
        "baseline": before,
        "after": after,
        "new_cycles": cycles,
        "removed_dependencies": removed,
        "added_dependencies": added,
        "verdict": "REJECT" if cycles else "REVIEW",
        "reasons": [],
        "source": {"status": "not_requested"},
        "tests": {"status": "not_requested"},
        "type_check": {"status": "not_requested"},
    }
    if cycles:
        report["reasons"].append("The combined move creates a module call cycle.")
        return report
    if any(after[key] > value for key, value in before.items()):
        report["reasons"].append("At least one structural metric regresses.")
    elif before == after:
        report["reasons"].append("The combined move does not improve the structural metrics.")
    if verify_source or run_tests or type_check:
        from codegraph.move_verification import verify_moves

        verify_moves(root, report, snapshot, calls, run_tests, type_check, timeout)
    else:
        report["reasons"].append("Forecast only. Use --verify-source to inspect the proposed edit.")
    return report


def format_moves(report: dict) -> str:
    lines = [report["verdict"]]
    lines.extend(f"{node} -> {dest}" for node, dest in report["moves"].items())
    for name, value in report["baseline"].items():
        line = f"{name}: {value} -> {report['after'][name]}"
        if "observed" in report:
            line += f" (rebuilt {report['observed'][name]})"
        lines.append(line)
    for check in ("source", "tests", "type_check"):
        lines.append(f"{check}: {report[check]['status']}")
    for module, dependency in report["source"].get("retained_imports", []):
        lines.append(f"Remaining import: {module} -> {dependency}")
    lines.extend(report["reasons"])
    if "diff" in report["source"]:
        lines.append(report["source"]["diff"])
    return "\n".join(lines)
