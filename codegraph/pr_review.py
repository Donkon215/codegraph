"""Review new architecture findings between two independently built snapshots."""

from __future__ import annotations

from dataclasses import asdict
from html import escape
from pathlib import Path
from typing import Any

from codegraph.annotator import load_graph1
from codegraph.architecture_graph import ArchitectureGraph
from codegraph.architecture_metrics import compute_cycles
from codegraph.constants import GRAPHS_DIR, WORKFLOW_DIR, WORKFLOW_FILE
from codegraph.extractor import load_graph0
from codegraph.index import IndexStore
from codegraph.models.suggested_workflow import RuleType
from codegraph.models.workflow import Workflow
from codegraph.storage import resolve_path
from codegraph.suggest import detect_violations, load_suggested_workflow
from codegraph.test_impact import analyze_test_impact

_SUMMARY_LIMIT = 20


def _snapshot(root: Path) -> dict[str, Any]:
    graph_path = resolve_path(root, GRAPHS_DIR, "graph0.json")
    workflow_path = resolve_path(root, WORKFLOW_DIR, WORKFLOW_FILE)
    if not graph_path.is_file() or not workflow_path.is_file():
        raise FileNotFoundError(f"Run `codegraph build` in {root} before reviewing it.")

    graph = load_graph0(root)
    workflow = Workflow.from_json(workflow_path.read_text(encoding="utf-8"))
    nodes = {node.id: node for node in graph.nodes}
    calls = {
        (edge.source, edge.target)
        for edge in workflow.edges
        if edge.edge_type == "call" and edge.source in nodes and edge.target in nodes
    }
    call_graph = ArchitectureGraph(
        nodes=[{"id": node} for node in sorted(nodes)],
        edges=[{"source": source, "target": target, "edge_type": "call"}
               for source, target in sorted(calls)],
    )
    policy = load_suggested_workflow(root)
    violations = detect_violations(policy, workflow, graph, load_graph1(root))
    return {
        "nodes": nodes,
        "calls": calls,
        "cycles": {tuple(cycle.nodes): cycle for cycle in compute_cycles(call_graph)},
        "violations": {
            (item.rule_id, item.rule_type, item.source, item.target, item.severity): item
            for item in violations
        },
        "rules": sum(rule.type in (RuleType.REQUIRED_CALL, RuleType.FORBIDDEN_CALL)
                     for rule in policy.rules),
    }


def review_pull_request(base: Path, head: Path) -> dict[str, Any]:
    """Compare call cycles, configured call policies, and statically affected tests."""
    previous = _snapshot(base)
    current = _snapshot(head)
    old_nodes = previous["nodes"]
    new_nodes = current["nodes"]
    changed = set(old_nodes) ^ set(new_nodes)
    changed.update(
        node_id for node_id in old_nodes.keys() & new_nodes.keys()
        if old_nodes[node_id].body_hash != new_nodes[node_id].body_hash
    )
    changed.update(source for source, _ in previous["calls"] ^ current["calls"])

    # A deleted edge or symbol may only be reachable in the base. Retain tests
    # still present in the proposed revision and merge their evidence by ID.
    tests: dict[str, set[str]] = {}
    for root, nodes in ((base, old_nodes), (head, new_nodes)):
        with IndexStore(root) as index:
            if set(index.get_all_node_ids()) != nodes.keys():
                raise ValueError(f"The index in {root} does not match its graph. Run `codegraph build`.")
            impact = analyze_test_impact(changed & nodes.keys(), index)
        for test in impact.affected_tests:
            if test.test_id in new_nodes:
                tests.setdefault(test.test_id, set()).update(test.triggering_nodes)

    cycles = []
    for key in sorted(current["cycles"].keys() - previous["cycles"].keys()):
        cycle = current["cycles"][key].to_dict()
        for edge in cycle["edges"]:
            edge["introduced"] = (edge["source"], edge["target"]) not in previous["calls"]
        cycles.append(cycle)
    violations = [
        asdict(current["violations"][key])
        for key in sorted(current["violations"].keys() - previous["violations"].keys())
    ]
    return {
        "changed_nodes": sorted(changed),
        "new_call_cycles": cycles,
        "new_policy_violations": violations,
        "head_policy_rules": current["rules"],
        "suggested_tests": [
            {"id": test, "file": new_nodes[test].file, "triggering_nodes": sorted(nodes)}
            for test, nodes in sorted(tests.items())
        ],
        "has_blocking_findings": bool(cycles or any(v["severity"] == "error" for v in violations)),
    }


def _code(value: str) -> str:
    """Keep repo-provided names and policy reasons inert in a GitHub job summary."""
    return f"<code>{escape(' '.join(value.splitlines()))}</code>"


def format_review(report: dict[str, Any]) -> str:
    cycles = report["new_call_cycles"]
    violations = report["new_policy_violations"]
    tests = report["suggested_tests"]
    lines = [
        "## CodeGraph architecture review",
        "",
        f"{len(report['changed_nodes'])} changed symbols · {len(cycles)} new call cycles · "
        f"{len(violations)} new policy violations · {len(tests)} suggested tests",
        "",
        "### New call cycles",
        "",
    ]
    for cycle in cycles[:_SUMMARY_LIMIT]:
        nodes, edges = cycle["nodes"], cycle["edges"]
        label = ", ".join(_code(node) for node in nodes[:_SUMMARY_LIMIT])
        if len(nodes) > _SUMMARY_LIMIT:
            label += f" and {len(nodes) - _SUMMARY_LIMIT} more"
        lines.append(f"- {label}")
        for edge in sorted(edges, key=lambda edge: not edge["introduced"])[:_SUMMARY_LIMIT]:
            added = " (added)" if edge["introduced"] else ""
            lines.append(f"  - {_code(edge['source'])} → {_code(edge['target'])}{added}")
        if len(edges) > _SUMMARY_LIMIT:
            lines.append(f"  - {len(edges) - _SUMMARY_LIMIT} more edges in the JSON report")
    if not cycles:
        lines.append("No new cycles among resolved calls.")
    elif len(cycles) > _SUMMARY_LIMIT:
        lines.append(f"- {len(cycles) - _SUMMARY_LIMIT} more cycles in the JSON report")

    lines.extend(["", "### Boundary policy", ""])
    for violation in violations[:_SUMMARY_LIMIT]:
        relation = "missing call" if violation["rule_type"] == RuleType.REQUIRED_CALL else "call"
        reason = f" — {_code(violation['reason'])}" if violation["reason"] else ""
        lines.append(
            f"- {_code(violation['rule_id'])} ({_code(violation['severity'])}, {relation}): "
            f"{_code(violation['source'])} → {_code(violation['target'])}{reason}"
        )
    if not violations:
        lines.append("No new violations." if report["head_policy_rules"] else "No call rules configured.")
    elif len(violations) > _SUMMARY_LIMIT:
        lines.append(f"- {len(violations) - _SUMMARY_LIMIT} more violations in the JSON report")

    lines.extend(["", "### Suggested tests", ""])
    for test in tests[:_SUMMARY_LIMIT]:
        nodes = test["triggering_nodes"]
        triggers = ", ".join(_code(node) for node in nodes[:_SUMMARY_LIMIT])
        if len(nodes) > _SUMMARY_LIMIT:
            triggers += f" and {len(nodes) - _SUMMARY_LIMIT} more"
        lines.append(f"- {_code(test['id'])} is linked to {triggers}")
    if not tests:
        lines.append("No tests linked to the changed symbols by the indexed graph.")
    elif len(tests) > _SUMMARY_LIMIT:
        lines.append(f"- {len(tests) - _SUMMARY_LIMIT} more tests in the JSON report")
    lines.extend(["", "Suggestions use indexed evidence. Run your usual test suite."])
    return "\n".join(lines)
