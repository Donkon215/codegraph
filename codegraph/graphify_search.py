"""Offline Graphify-assisted search over single-function placement alternatives.

Graphify supplies community membership and corroborating call evidence.
CodeGraph supplies identities, call direction and the baseline for every trial.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath

from codegraph.architecture_graph import ArchitectureGraph
from codegraph.architecture_metrics import _strongly_connected_components
from codegraph.git_utils import get_current_commit
from codegraph.storage import atomic_write, resolve_path
from codegraph.utils.file_discovery import discover_source_files
from codegraph.utils.hashing import python_snapshot


def current_snapshot(root: Path, graph: ArchitectureGraph) -> str:
    files = discover_source_files(root, extensions=[".py"])
    digest = python_snapshot(root, (p.relative_to(root).as_posix() for p in files))
    built = graph.metadata.get("build_quality", {}).get("python_snapshot")
    if built and built != digest:
        raise ValueError("Python files changed since build. Run codegraph build and graphify update .")
    return digest


def _read_graph(path, head):
    if not path.is_file():
        raise ValueError(f"Missing {path}. Run 'graphify update .' in the project root.")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Expected a Graphify JSON object.")
    nodes = data.get("nodes")
    links = data.get("links", data.get("edges"))
    for records in (nodes, links):
        if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
            raise ValueError("Expected Graphify nodes and links (or edges) arrays of objects.")
    commit = data.get("built_at_commit")
    if commit and head and commit != head:
        raise ValueError("Graphify commit differs from HEAD. Refresh with 'graphify update .'.")
    return nodes, links, commit, data.get("directed") is True


def _match(nodes, links, symbols, calls, root, is_directed):
    # Never guess by a bare name. Multiple methods can have the same name.
    keys = defaultdict(list)
    for nid, symbol in symbols.items():
        keys[symbol["file"], nid.split("::")[-1], str(symbol["line"])].append(nid)
    seen = set()
    matches = {}
    communities = {}
    for node in nodes:
        if node.get("file_type", "code") != "code" or node.get("_origin", "ast") != "ast":
            continue
        gid = node.get("id")
        if not isinstance(gid, str) or not gid:
            continue
        if gid in seen:
            raise ValueError(f"Duplicate Graphify ID: {gid}")
        seen.add(gid)
        path = Path(str(node.get("source_file", "")).replace("\\", "/"))
        if path.is_absolute():
            try:
                path = path.relative_to(root)
            except ValueError:
                continue
        label = str(node.get("label", "")).removesuffix("()").split(".")[-1]
        line = str(node.get("source_location", "")).removeprefix("L")
        ids = keys.get((path.as_posix(), label, line), [])
        if len(ids) == 1:
            matches[gid] = ids[0]
            community = node.get("community")
            if isinstance(community, (int, str)) and community != "":
                communities[ids[0]] = community

    # Discard ambiguous aliases instead of using the last community seen.
    counts = Counter(matches.values())
    communities = {k: v for k, v in communities.items() if counts[k] == 1}
    evidence = set()
    for edge in links:
        if edge.get("relation") != "calls" or edge.get("confidence") != "EXTRACTED":
            continue
        a, b = edge.get("source"), edge.get("target")
        if not isinstance(a, str) or not isinstance(b, str):
            continue
        pair = matches.get(a), matches.get(b)
        # Graphify exports undirected graphs too. Only CodeGraph decides direction.
        for directed in (pair,) if is_directed else (pair, pair[::-1]):
            if directed in calls:
                evidence.add(directed)
    return communities, evidence


def _is_test(path):
    p = PurePosixPath(path)
    return (
        bool({"test", "tests"} & set(p.parts))
        or p.name.startswith("test_")
        or p.name.endswith("_test.py")
    )


def _metrics(counts):
    adjacency = defaultdict(set)
    for a, b in counts:
        adjacency[a].add(b)
        adjacency.setdefault(b, set())
    groups = _strongly_connected_components(sorted(adjacency), adjacency)
    cycles = [group for group in groups if len(group) > 1]
    return {
        "cross_file_calls": sum(counts.values()),
        "module_dependencies": len(counts),
        "cyclic_modules": sum(map(len, cycles)),
    }, cycles


def project_moves(destinations, files, incident, baseline, membership):
    """Reassign both endpoints together, counting every affected call exactly once."""
    counts = baseline.copy()
    for a, b in incident:
        old = files[a], files[b]
        new = destinations.get(a, files[a]), destinations.get(b, files[b])
        if old[0] != old[1]:
            counts[old] -= 1
            if not counts[old]:
                del counts[old]
        if new[0] != new[1]:
            counts[new] += 1
    after, groups = _metrics(counts)
    # A smaller total can still conceal an entirely new cycle.
    new_cycles = [g for g in groups if len({membership.get(m, m) for m in g}) > 1]
    return (
        after,
        new_cycles,
        sorted(baseline.keys() - counts.keys()),
        sorted(counts.keys() - baseline.keys()),
    )


def production_calls(graph):
    """Return the same symbol, static call and test populations for search and verification."""
    symbols = {n["id"]: n for n in graph.nodes if n.get("file") and n.get("line")}
    files = {nid: n["file"] for nid, n in symbols.items()}
    production = {nid for nid, path in files.items() if not _is_test(path)}
    calls = set()
    tests = defaultdict(set)
    for edge in graph.edges:
        a, b = edge["source"], edge["target"]
        if a not in files or b not in files:
            continue
        if a not in production and edge.get("edge_type") in ("call", "test"):
            tests[b].add(files[a])
        if (
            a in production
            and b in production
            and edge.get("edge_type") == "call"
            and edge.get("confidence") == "static"
        ):
            calls.add((a, b))
    return symbols, files, calls, tests


def plan_moves(graph, nodes, links, root, limit, is_directed=False):
    """Compare independent moves against a single unmodified baseline."""
    symbols, files, calls, tests = production_calls(graph)
    communities, evidence = _match(nodes, links, symbols, calls, root, is_directed)
    incident = defaultdict(set)
    baseline = Counter()
    for a, b in calls:
        incident[a].add((a, b))
        incident[b].add((a, b))
        if files[a] != files[b]:
            baseline[files[a], files[b]] += 1
    before, groups = _metrics(baseline)
    membership = {m: i for i, group in enumerate(groups) for m in group}
    options = defaultdict(set)
    for a, b in evidence:
        if files[a] == files[b] or a not in communities or communities[a] != communities.get(b):
            continue
        for nid, peer in ((a, b), (b, a)):
            name = nid.split("::")[-1]
            if (
                symbols[nid]["type"] == "function"
                and nid.count("::") == 1
                and files[nid].endswith(".py")
                and files[peer].endswith(".py")
                and not name.startswith("__")
                and f"{files[peer]}::{name}" not in symbols
            ):
                options[nid, files[peer]].add(peer)

    trials = []
    rejected = Counter()
    for (nid, dest), peers in sorted(options.items()):
        after, new_cycles, removed, added = project_moves(
            {nid: dest}, files, incident[nid], baseline, membership
        )
        delta = {key: after[key] - value for key, value in before.items()}
        if new_cycles:
            rejected["new_cycle"] += 1
        elif any(v > 0 for v in delta.values()):
            rejected["regression"] += 1
        elif not any(delta.values()):
            rejected["unchanged"] += 1
        else:
            callers = sorted(a for a, b in incident[nid] if b == nid and a != nid)
            trials.append(
                {
                    "action": "move_function",
                    "node": nid,
                    "from": files[nid],
                    "to": dest,
                    "community": communities[nid],
                    "supporting_peers": sorted(peers),
                    "callers": callers,
                    "direct_test_files": sorted(tests[nid]),
                    "removed_dependencies": removed,
                    "added_dependencies": added,
                    "after": after,
                    "delta": delta,
                    "verdict": "REVIEW",
                    "steps": [
                        f"Check globals, decorators, name conflicts and architecture rules in {dest}.",
                        f"Move {nid} to {dest}, preserving its signature and dependencies.",
                        "Update callers and imports. Check public re-exports and dynamic references.",
                        "Run affected tests and rebuild both graphs to verify the prediction.",
                    ],
                }
            )
    trials.sort(
        key=lambda t: (
            t["delta"]["cyclic_modules"],
            t["delta"]["module_dependencies"],
            t["delta"]["cross_file_calls"],
            -len(t["supporting_peers"]),
            t["node"],
            t["to"],
        )
    )
    return {
        "status": "review" if trials else "no_improvement" if options else "no_supported_moves",
        "scope": "Independent moves on static production calls. Imports, behavior and policy require review.",
        "baseline": before,
        "matched_symbols_with_community": len(communities),
        "corroborated_calls": len(evidence),
        "simulated": len(options),
        "rejected": dict(rejected),
        "improving": len(trials),
        "candidates": trials[:limit],
    }


def graphify_search(root: Path, path: Path | None, limit: int, save: bool = False) -> dict:
    if limit < 1:
        raise ValueError("--max-candidates must be positive.")
    root = root.resolve()
    head = get_current_commit(root)
    nodes, links, commit, is_directed = _read_graph(
        path or root / "graphify-out" / "graph.json", head
    )
    from codegraph.delta import _get_last_build_commit

    baseline_commit = _get_last_build_commit(root)
    if baseline_commit and (head or commit) and baseline_commit != (head or commit):
        raise ValueError("CodeGraph baseline is stale. Run 'codegraph build' first.")
    graph = ArchitectureGraph.load(root)
    if not graph.nodes:
        raise ValueError("Missing CodeGraph structure. Run 'codegraph build' first.")
    report = plan_moves(graph, nodes, links, root, limit, is_directed)
    report["python_snapshot"] = current_snapshot(root, graph)
    report["codegraph_commit"] = baseline_commit
    report["graphify_commit"] = commit
    report["head"] = head
    if save:
        atomic_write(resolve_path(root, "planning", "graphify_search.json"), report)
    return report


def format_search(report: dict) -> str:
    lines = [
        f"Graphify: {report['corroborated_calls']} confirmed calls, {report['simulated']} moves simulated, "
        f"{report['improving']} improvements.",
        report["scope"],
    ]
    for i, trial in enumerate(report["candidates"], 1):
        lines.append(f"{i}. REVIEW {trial['node']} -> {trial['to']}")
        lines.append(
            "   "
            + ", ".join(f"{k}: {v} -> {trial['after'][k]}" for k, v in report["baseline"].items())
        )
    if not report["simulated"]:
        lines.append(
            "No eligible same-community moves. Check graph freshness and matching file paths."
        )
    return "\n".join(lines)
