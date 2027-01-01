from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

from codegraph.constants import GRAPHS_DIR
from codegraph.index_connection import IndexSchemaError, read_index

# Keep existing import paths for downstream index tooling.
from codegraph.index_connection import SCHEMA_VERSION as SCHEMA_VERSION
from codegraph.index_connection import _check_version as _check_version
from codegraph.index_connection import _index_dir as _index_dir
from codegraph.index_snapshot import diff_index_snapshots, snapshot_conn
from codegraph.storage import resolve_path


@dataclass
class ConsistencyIssue:
    table: str
    message: str


def rebuild_index(project_root: Path, build_all_indexes_fn) -> Dict[str, int]:
    from codegraph.extractor import load_graph0
    from codegraph.models.graph1 import Graph1
    from codegraph.workflow import load_workflow

    graph0 = load_graph0(project_root)
    workflow = load_workflow(project_root)

    graph1_path = resolve_path(project_root, GRAPHS_DIR, "graph1.json")
    if graph1_path.exists():
        graph1 = Graph1.from_json(graph1_path.read_text(encoding="utf-8"))
    else:
        graph1 = Graph1()

    return build_all_indexes_fn(graph0, graph1, workflow, project_root)


def check_index_consistency(project_root: Path) -> List[ConsistencyIssue]:
    from codegraph.extractor import load_graph0
    from codegraph.models.graph1 import Graph1
    from codegraph.workflow import load_workflow

    issues: List[ConsistencyIssue] = []
    try:
        with read_index(project_root) as conn:
            if conn is None:
                return [ConsistencyIssue("all", "Index database does not exist")]

            tables = {
                row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            actual = snapshot_conn(conn)
    except IndexSchemaError:
        return [ConsistencyIssue("schema", "Schema version mismatch - rebuild needed")]

    graph0 = load_graph0(project_root)

    graph1_path = resolve_path(project_root, GRAPHS_DIR, "graph1.json")
    if graph1_path.exists():
        graph1 = Graph1.from_json(graph1_path.read_text(encoding="utf-8"))
    else:
        graph1 = Graph1()

    workflow = load_workflow(project_root)

    # Reuse the snapshot for counts and membership, so all checks see the
    # same rows even if a delta commits while we build the reference.
    if "nodes" in tables:
        indexed_ids = {row[0] for row in actual.tables["nodes"]}
        graph_ids = {n.id for n in graph0.nodes}
        missing = graph_ids - indexed_ids
        extra = indexed_ids - graph_ids
        if missing:
            issues.append(
                ConsistencyIssue("nodes", f"{len(missing)} Graph_0 nodes missing from index")
            )
        if extra:
            issues.append(ConsistencyIssue("nodes", f"{len(extra)} extra nodes in index"))
    else:
        issues.append(ConsistencyIssue("nodes", "Table does not exist"))

    if {"callers", "callees"} <= tables:
        expected = len(workflow.edges)
        for table in ("callers", "callees"):
            count = len(actual.tables[table])
            if count != expected:
                issues.append(ConsistencyIssue(table, f"Row count {count} != expected {expected}"))
    else:
        issues.append(ConsistencyIssue("callers/callees", "Table(s) do not exist"))

    # Logical divergence: does the on-disk index equal a fresh build of the
    # current source? Reuses the canonical snapshot/diff machinery (G-010) so
    # content is compared semantically — a corrupted row with the same count
    # (e.g. A→B rewritten to A→C) is still detected.
    try:
        from codegraph.index import build_reference_snapshot

        reference, dep_ok = build_reference_snapshot(graph0, graph1, workflow, project_root)
        if not dep_ok:
            # CAS was unavailable when building the reference; compare the actual
            # index structurally too so a missing hash column cannot be reported
            # as a divergence.
            from codegraph.index import _strip_dependency_hash

            actual = _strip_dependency_hash(actual)
        logical = diff_index_snapshots(
            actual, reference, table_names=tuple(reference.tables.keys())
        )
        for table, diff in logical.items():
            only_delta = diff.get("only_in_delta", [])
            only_full = diff.get("only_in_full", [])
            if only_delta or only_full:
                issues.append(
                    ConsistencyIssue(
                        table,
                        f"Logical mismatch in '{table}': {len(only_delta)} unexpected, "
                        f"{len(only_full)} missing vs expected index",
                    )
                )
    except Exception as exc:  # pragma: no cover - defensive: never break the check
        issues.append(ConsistencyIssue("logical", f"Logical consistency check failed: {exc}"))

    return issues
