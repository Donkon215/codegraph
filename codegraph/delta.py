"""codegraph.delta — Incremental delta engine.

Group K: K-001 through K-023.
"""

from __future__ import annotations

import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from codegraph.constants import DELTA_FILE
from codegraph.extractor import CallSite  # lazily used by cache loader

_CALLSITE_CACHE_FILE = "callsites_cache.json"
from codegraph.logging_config import get_logger
from codegraph.models.delta import DeltaResult
from codegraph.models.graph0 import Graph0, Graph0Node
from codegraph.models.graph1 import Graph1
from codegraph.models.workflow import Workflow
from codegraph.storage import atomic_write, resolve_path
from codegraph.utils.formatting import iso_now

logger = get_logger("delta")


# ═══════════════════════════════════════════════════════════════════════
# K-002 — Git Diff Parser
# K-003 — Uncommitted Changes Detection
# K-014 — Delta Baseline Commit Tracking
# K-015 — File Rename Tracking
# ═══════════════════════════════════════════════════════════════════════


@dataclass
class ChangedFiles:
    """Result of git diff analysis (K-002)."""

    added: List[str] = field(default_factory=list)
    modified: List[str] = field(default_factory=list)
    deleted: List[str] = field(default_factory=list)
    renamed: List[Tuple[str, str]] = field(default_factory=list)  # (old, new)
    includes_uncommitted: bool = False

    @property
    def all_changed(self) -> List[str]:
        """All files that need re-extraction (excludes deleted)."""
        files = self.added + self.modified + [new for _, new in self.renamed]
        return list(dict.fromkeys(files))

    @property
    def is_empty(self) -> bool:
        return not (self.added or self.modified or self.deleted or self.renamed)


def _get_last_build_commit(project_root: Path) -> Optional[str]:
    """Read the commit hash recorded at the last build/delta (K-014)."""
    meta_path = resolve_path(project_root, "metadata.json")
    if not meta_path.exists():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return data.get("last_build_commit")
    except (json.JSONDecodeError, OSError):
        return None


def _store_build_commit(project_root: Path, commit: str) -> None:
    """Store the current commit hash after a successful build/delta (K-014)."""
    meta_path = resolve_path(project_root, "metadata.json")
    meta_path.parent.mkdir(parents=True, exist_ok=True)

    data: Dict[str, Any] = {}
    if meta_path.exists():
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass

    data["last_build_commit"] = commit
    data["last_build_at"] = iso_now()
    meta_path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _detect_uncommitted(project_root: Path) -> bool:
    """Check for uncommitted changes in the working tree (K-003)."""
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(project_root),
            capture_output=True,
            timeout=10,
        )
        if result.returncode == 0 and result.stdout.strip():
            return True
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return False


def _parse_name_status(stdout: bytes, target: ChangedFiles) -> None:
    """Read Git's NUL-delimited records without quoting or splitting paths."""
    fields = iter(stdout.split(b"\0"))
    for status in fields:
        if not status:
            break
        path = os.fsdecode(next(fields))
        if status.startswith((b"R", b"C")):
            destination = os.fsdecode(next(fields))
            # Only a Python-to-Python move can carry intent metadata.
            if status.startswith(b"C") or not path.endswith(".py"):
                target.added.append(destination)
            elif not destination.endswith(".py"):
                target.deleted.append(path)
            else:
                target.renamed.append((path, destination))
        elif status == b"A":
            target.added.append(path)
        elif status == b"M":
            target.modified.append(path)
        elif status == b"D":
            target.deleted.append(path)


def _diff_name_status(project_root: Path, rev_range: str) -> ChangedFiles:
    """Run `git diff --name-status -M <rev_range>` and parse the result."""
    out = ChangedFiles()
    try:
        proc = subprocess.run(
            ["git", "diff", "--name-status", "-z", "-M", rev_range, "--"],
            cwd=str(project_root),
            capture_output=True,
            timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        logger.warning("git not available: %s", exc)
        return out
    if proc.returncode != 0:
        # Commit might not exist (rebase) — fall back
        logger.warning("git diff failed (%s): %s", rev_range, proc.stderr.strip())
        return out
    _parse_name_status(proc.stdout, out)
    return out


def _merge_changed(base: ChangedFiles, extra: ChangedFiles) -> ChangedFiles:
    """Merge *extra* change sets into *base* (lists may hold duplicates)."""
    base.added.extend(extra.added)
    base.modified.extend(extra.modified)
    base.deleted.extend(extra.deleted)
    base.renamed.extend(extra.renamed)
    return base


def _dedup_changed(cf: ChangedFiles) -> ChangedFiles:
    """Drop duplicate entries within each change list."""
    cf.added = list(dict.fromkeys(cf.added))
    cf.modified = list(dict.fromkeys(cf.modified))
    cf.deleted = list(dict.fromkeys(cf.deleted))
    cf.renamed = list(dict.fromkeys(cf.renamed))
    return cf


def get_changed_files(
    project_root: Path,
    since_commit: Optional[str] = None,
) -> ChangedFiles:
    """Parse git diff to determine changed files (K-002, K-015)."""
    result = ChangedFiles()

    if since_commit is None:
        since_commit = _get_last_build_commit(project_root)

    # K-003 — Check for uncommitted changes (informational warning only)
    if _detect_uncommitted(project_root):
        result.includes_uncommitted = True
        logger.warning("Processing uncommitted changes")

    if since_commit is None:
        # No previous commit — indicate full rebuild needed
        logger.info("No previous build commit — all files are 'changed'")
        return result

    # K-002/K-015 — Committed changes since the last build baseline.
    result = _merge_changed(result, _diff_name_status(project_root, f"{since_commit}..HEAD"))

    # K-003 — Staged AND unstaged changes relative to HEAD.
    # `git diff HEAD` compares the index + working tree against HEAD, so the
    # previously-missed staged modifications/deletions/renames are now caught.
    # ponytail: relies on `git diff HEAD` covering index+worktree; untracked
    # files remain excluded (unchanged prior behavior).
    result = _merge_changed(result, _diff_name_status(project_root, "HEAD"))

    result = _dedup_changed(result)

    # Filter to Python files that exist
    result.added = [f for f in result.added if f.endswith(".py") and (project_root / f).exists()]
    result.modified = [f for f in result.modified if f.endswith(".py") and (project_root / f).exists()]
    result.deleted = [f for f in result.deleted if f.endswith(".py")]
    result.renamed = [(o, n) for o, n in result.renamed
                      if n.endswith(".py") and (project_root / n).exists()]

    return result


# ═══════════════════════════════════════════════════════════════════════
# K-019 — Delta Trigger Detection
# ═══════════════════════════════════════════════════════════════════════


def needs_delta(project_root: Path) -> bool:
    """Quick check: have any files changed since the last build? (K-019)."""
    from codegraph.git_utils import get_current_commit

    since = _get_last_build_commit(project_root)
    if since is None:
        return True

    current = get_current_commit(project_root)
    if current and current != since:
        return True

    return _detect_uncommitted(project_root)


# ═══════════════════════════════════════════════════════════════════════
# K-004 — Incremental AST Re-Extraction
# K-006 — Body Hash Change Detection
# ═══════════════════════════════════════════════════════════════════════


@dataclass
class LogicChange:
    """A node whose body_hash changed (K-006)."""

    node_id: str
    old_hash: str
    new_hash: str
    file: str


@dataclass
class Graph0Updates:
    """Result of incremental re-extraction (K-004)."""

    added_nodes: List[Graph0Node] = field(default_factory=list)
    removed_node_ids: List[str] = field(default_factory=list)
    modified_nodes: List[Graph0Node] = field(default_factory=list)
    logic_changes: List[LogicChange] = field(default_factory=list)
    call_sites: Dict[str, List[Any]] = field(default_factory=dict)
    imports: Dict[str, List[Any]] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


def reextract_changed(
    changed: ChangedFiles,
    graph0: Graph0,
    project_root: Path,
    *,
    parallel: bool = False,
) -> Graph0Updates:
    """Re-extract AST only for changed files (K-004, K-006)."""
    from codegraph.extractor import extract_file

    updates = Graph0Updates()

    # Build map of old nodes by file
    old_nodes_by_file: Dict[str, List[Graph0Node]] = {}
    for node in graph0.nodes:
        old_nodes_by_file.setdefault(node.file, []).append(node)

    # Handle deleted files — mark all their nodes as removed
    for deleted_file in changed.deleted:
        for node in old_nodes_by_file.get(deleted_file, []):
            updates.removed_node_ids.append(node.id)

    # Handle renamed files — mark old nodes removed
    for old_path, new_path in changed.renamed:
        for node in old_nodes_by_file.get(old_path, []):
            updates.removed_node_ids.append(node.id)

    # Files to re-extract
    files_to_extract = changed.all_changed

    def _extract_one(rel_path: str) -> Optional[Any]:
        fp = project_root / rel_path
        if not fp.exists():
            return None
        try:
            return extract_file(fp, project_root)
        except Exception as exc:
            updates.warnings.append(f"{rel_path}: {exc}")
            return None

    # K-016 — Parallel extraction for many files
    results: Dict[str, Any] = {}
    if parallel and len(files_to_extract) > 10:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(_extract_one, f): f for f in files_to_extract}
            for future in futures:
                f = futures[future]
                try:
                    results[f] = future.result()
                except Exception as exc:
                    updates.warnings.append(f"{f}: {exc}")
    else:
        for f in files_to_extract:
            results[f] = _extract_one(f)

    # Compare old vs new nodes
    old_node_index = {n.id: n for n in graph0.nodes}

    for rel_path, file_result in results.items():
        if file_result is None:
            continue

        # Call sites / imports for the workflow rebuild are collected in full by
        # _delta_update_graphs (see _collect_call_sites_and_imports) so every
        # source file's edges can be re-resolved, not just re-extracted ones.

        # Remove old nodes for this file (they'll be replaced)
        for old_node in old_nodes_by_file.get(rel_path, []):
            if old_node.id not in updates.removed_node_ids:
                updates.removed_node_ids.append(old_node.id)

        # Add new nodes, detect logic changes
        for new_node in file_result.nodes:
            old_node = old_node_index.get(new_node.id)

            if old_node is None:
                updates.added_nodes.append(new_node)
            elif old_node.body_hash != new_node.body_hash:
                updates.modified_nodes.append(new_node)
                updates.logic_changes.append(LogicChange(
                    node_id=new_node.id,
                    old_hash=old_node.body_hash,
                    new_hash=new_node.body_hash,
                    file=new_node.file,
                ))
            else:
                # Unchanged — re-add (still part of the file)
                updates.modified_nodes.append(new_node)

    return updates


# ═══════════════════════════════════════════════════════════════════════
# K-005 — Graph_0 Merge
# ═══════════════════════════════════════════════════════════════════════


def merge_graph0(current: Graph0, updates: Graph0Updates) -> Graph0:
    """Merge delta node updates into existing Graph_0 (K-005)."""
    # Build new node list: keep existing nodes not in removed set, add new/modified
    removed_set = set(updates.removed_node_ids)
    kept_nodes = [n for n in current.nodes if n.id not in removed_set]

    # Add new and modified nodes
    existing_ids = {n.id for n in kept_nodes}
    for node in updates.added_nodes + updates.modified_nodes:
        if node.id not in existing_ids:
            kept_nodes.append(node)
            existing_ids.add(node.id)

    return Graph0(
        graph_version=current.graph_version,
        format_version=current.format_version,
        extracted_at=iso_now(),
        source_files=current.source_files,
        nodes=kept_nodes,
    )


# ═══════════════════════════════════════════════════════════════════════
# K-018 — Graph_0 Snapshot Comparison
# ═══════════════════════════════════════════════════════════════════════


@dataclass
class Graph0Diff:
    """Detailed diff between two Graph_0 snapshots (K-018)."""

    added: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    modified: List[str] = field(default_factory=list)
    unchanged: int = 0


def diff_graph0(old: Graph0, new: Graph0) -> Graph0Diff:
    """Compare two Graph_0 snapshots (K-018)."""
    old_map = {n.id: n for n in old.nodes}
    new_map = {n.id: n for n in new.nodes}
    result = Graph0Diff()

    for nid, node in new_map.items():
        if nid not in old_map:
            result.added.append(nid)
        elif old_map[nid].body_hash != node.body_hash:
            result.modified.append(nid)
        else:
            result.unchanged += 1

    for nid in old_map:
        if nid not in new_map:
            result.removed.append(nid)

    return result


# ═══════════════════════════════════════════════════════════════════════
# K-007 — Stale Intent Flagging
# ═══════════════════════════════════════════════════════════════════════


def flag_stale_intents(
    logic_changes: List[LogicChange],
    graph1: Graph1,
) -> List[str]:
    """Mark intents as stale when body_hash changed (K-007)."""
    stale_ids: List[str] = []
    for change in logic_changes:
        g1_node = graph1.get_node(change.node_id)
        if g1_node and g1_node.intent:
            # Update the intent_body_hash to reflect the current state
            # The intent is now stale because code changed
            stale_ids.append(change.node_id)
            logger.info("Intent stale: %s (hash %s → %s)",
                        change.node_id, change.old_hash, change.new_hash)
    return stale_ids


# ═══════════════════════════════════════════════════════════════════════
# K-008 — Workflow Edge Recomputation
# ═══════════════════════════════════════════════════════════════════════


def recompute_edges(
    changed: ChangedFiles,
    graph0: Graph0,
    workflow: Workflow,
    call_sites: Dict[str, List[Any]],
    imports: Dict[str, List[Any]],
    affected_source_files: Optional[Set[str]] = None,
    deleted_nodes: Optional[Set[str]] = None,
) -> Tuple[Workflow, List[Tuple[str, str]], List[Tuple[str, str]]]:
    """Recompute workflow edges for changed files (K-008).

    Returns (new_workflow, edges_added, edges_removed).
    """
    from codegraph.workflow import update_workflow_incremental, diff_workflows

    old_workflow = workflow
    changed_files = changed.all_changed + changed.deleted

    new_workflow = update_workflow_incremental(
        workflow, changed_files, graph0, call_sites, imports,
        affected_source_files=affected_source_files, deleted_nodes=deleted_nodes,
    )

    # Compute edge diff
    wf_diff = diff_workflows(old_workflow, new_workflow)
    edges_added = [(e.source, e.target) for e in wf_diff.added]
    edges_removed = [(e.source, e.target) for e in wf_diff.removed]

    return new_workflow, edges_added, edges_removed


def _affected_source_files(changed, updates, graph0, call_sites):
    """Expand changed files to every source file whose resolution may flip.

    A call site in an unchanged file can still re-resolve when a symbol it
    references (by name, or via an imported module) is added, removed, or
    renamed in a changed file. Returning that expanded file set keeps the
    incremental update correct without recomputing the whole graph (Issue #9).
    """
    changed_files = set(changed.all_changed + changed.deleted)
    # Re-extraction temporarily removes every definition in a touched file.
    # Only a change in symbol identity can redirect calls in other files.
    surviving = {node.id for node in graph0.nodes}
    removed = set(updates.removed_node_ids) - surviving
    changed_names = {nid.rsplit("::", 1)[-1] for nid in removed}
    changed_names.update(n.id.rsplit("::", 1)[-1] for n in updates.added_nodes)

    affected = set(changed_files)
    for node_id, calls in call_sites.items():
        src_file = node_id.split("::")[0] if "::" in node_id else node_id
        if src_file in affected:
            continue
        for c in calls:
            name = getattr(c, "raw_name", None) or getattr(c, "name", None)
            if name and name.rsplit(".", 1)[-1] in changed_names:
                affected.add(src_file)
                break
    return affected


# ═══════════════════════════════════════════════════════════════════════
# Issue #16 — Incremental call-site collection
# ═══════════════════════════════════════════════════════════════════════


def _load_callsite_cache(project_root: Path):
    """Load the persisted call-site/import cache, or None if absent/stale."""
    from codegraph.extraction_types import ImportInfo

    path = resolve_path(project_root, _CALLSITE_CACHE_FILE)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None

    call_sites: Dict[str, List[Any]] = {}
    for nid, calls in data.get("call_sites", {}).items():
        lst: List[Any] = [CallSite(**d) for d in calls]
        call_sites[nid] = lst

    imports: Dict[str, List[Any]] = {}
    for f, imps in data.get("imports", {}).items():
        imports[f] = [ImportInfo(**d) for d in imps]

    return call_sites, imports


def _save_callsite_cache(project_root: Path, call_sites, imports) -> None:
    """Persist call sites/imports so the next delta need not re-parse all files."""
    from codegraph.storage import atomic_write, ensure_codegraph_dir

    ensure_codegraph_dir(project_root)
    path = resolve_path(project_root, _CALLSITE_CACHE_FILE)
    data = {
        "call_sites": {
            nid: [vars(c) for c in calls] for nid, calls in call_sites.items()
        },
        "imports": {
            f: [imp.__dict__ for imp in imps] for f, imps in imports.items()
        },
    }
    atomic_write(path, data)


def _collect_call_sites_incremental(
    new_graph0: Graph0,
    project_root: Path,
    changed: ChangedFiles,
    updates: Graph0Updates,
    cached_cs: Dict[str, List[Any]],
    cached_imp: Dict[str, List[Any]],
) -> Tuple[Dict[str, List[Any]], Dict[str, List[Any]]]:
    """Build full call-site/import maps without re-parsing unchanged files.

    Unchanged files keep their cached call sites/imports verbatim (their call
    sites cannot change unless the file changes). Only the *affected* set —
    changed files expanded to unchanged callers of changed symbols — is
    re-extracted. The merged result is identical to a fresh full
    ``_collect_call_sites_and_imports`` but skips the bulk of the repo.
    """
    from codegraph.extractor import extract_file
    from codegraph.extractors import get_extractor

    all_files = {n.file for n in new_graph0.nodes}

    # Cached call sites are stable for unchanged files, so scanning them yields
    # the correct affected set without re-parsing the whole project.
    affected = _affected_source_files(changed, updates, new_graph0, cached_cs)

    # Seed from cache entries that still belong to an existing file.
    full_cs: Dict[str, List[Any]] = {}
    full_imp: Dict[str, List[Any]] = {}
    for nid, calls in cached_cs.items():
        if nid.split("::", 1)[0] in all_files:
            full_cs[nid] = calls
    for f, imps in cached_imp.items():
        if f in all_files:
            full_imp[f] = imps

    # Drop cached entries for affected files so re-extraction replaces them.
    for f in affected:
        full_imp.pop(f, None)
        for nid in [k for k in full_cs if k.split("::", 1)[0] == f]:
            del full_cs[nid]

    # Re-extract only the affected files.
    for rel_file in affected:
        abs_path = project_root / rel_file
        if not abs_path.exists():
            continue
        try:
            extractor = get_extractor(abs_path)
            if extractor is not None and abs_path.suffix != ".py":
                result = extractor.extract_all(abs_path)
            else:
                result = extract_file(abs_path, project_root)
        except Exception:
            continue
        full_imp[rel_file] = result.imports
        for node in result.nodes:
            fname = node.id.rsplit("::", 1)[-1] if "::" in node.id else ""
            if fname in result.call_sites:
                full_cs[node.id] = result.call_sites[fname]

    return full_cs, full_imp


# ═══════════════════════════════════════════════════════════════════════
# K-009 — Index Incremental Update
# ═══════════════════════════════════════════════════════════════════════


def update_index(
    updates: Graph0Updates,
    graph0: Graph0,
    graph1: Graph1,
    workflow: Workflow,
    project_root: Path,
    affected_set: Any = None,
    changed_callers: Optional[Set[str]] = None,
) -> int:
    """Incrementally update the graph index (K-009)."""
    from codegraph.index import update_index_delta

    changed_ids = (
        [n.id for n in updates.added_nodes]
        + [n.id for n in updates.modified_nodes]
        + updates.removed_node_ids
        + sorted(changed_callers or ())
    )

    if not changed_ids:
        return 0

    return update_index_delta(
        changed_ids, graph0, graph1, workflow, project_root,
        affected_set=affected_set,
    )


# ═══════════════════════════════════════════════════════════════════════
# K-010 — Graph Version Increment
# ═══════════════════════════════════════════════════════════════════════


def _increment_version(project_root: Path) -> int:
    """Increment graph_version after successful delta (K-010)."""
    from codegraph.storage import increment_graph_version
    return increment_graph_version(project_root)


# ═══════════════════════════════════════════════════════════════════════
# K-011 — Delta Result Output
# K-012 — Delta History Log
# ═══════════════════════════════════════════════════════════════════════


def _delta_dir(project_root: Path) -> Path:
    return resolve_path(project_root, "delta")


def write_delta_result(result: DeltaResult, project_root: Path) -> Path:
    """Write delta.json atomically (K-011)."""
    dest = _delta_dir(project_root) / DELTA_FILE
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(result.to_json())
    atomic_write(dest, data)
    logger.info("Delta result → %s", dest)
    return dest


_MAX_HISTORY = 100


def _append_history(result: DeltaResult, project_root: Path) -> None:
    """Append delta summary to history log (K-012)."""
    hist_path = _delta_dir(project_root) / "history.json"
    hist_path.parent.mkdir(parents=True, exist_ok=True)

    entries: List[Dict[str, Any]] = []
    if hist_path.exists():
        try:
            entries = json.loads(hist_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass

    entries.append({
        "version": result.current_graph_version,
        "timestamp": result.computed_at,
        "files_changed": len(result.files_changed),
        "nodes_added": len(result.nodes_added),
        "nodes_removed": len(result.nodes_removed),
        "nodes_modified": len(result.nodes_modified),
        "edges_added": len(result.workflow_edges_added),
        "edges_removed": len(result.workflow_edges_removed),
        "stale_intents": len(result.stale_intents),
    })

    # Enforce size limit
    if len(entries) > _MAX_HISTORY:
        entries = entries[-_MAX_HISTORY:]

    hist_path.write_text(json.dumps(entries, indent=2), encoding="utf-8")


# ═══════════════════════════════════════════════════════════════════════
# K-020 / K-022 — Delta Output Formatter
# ═══════════════════════════════════════════════════════════════════════


def format_delta_result(
    result: DeltaResult,
    *,
    as_json: bool = False,
    verbose: bool = False,
) -> str:
    """Format delta results for CLI display (K-020, K-022)."""
    if as_json:
        return result.to_json()

    lines = [result.summary()]

    if verbose:
        if result.files_changed:
            lines.append("\nFiles changed:")
            for f in result.files_changed:
                lines.append(f"  {f}")
        if result.nodes_added:
            lines.append(f"\nNodes added ({len(result.nodes_added)}):")
            for n in result.nodes_added[:20]:
                lines.append(f"  + {n}")
            if len(result.nodes_added) > 20:
                lines.append(f"  … and {len(result.nodes_added) - 20} more")
        if result.nodes_removed:
            lines.append(f"\nNodes removed ({len(result.nodes_removed)}):")
            for n in result.nodes_removed[:20]:
                lines.append(f"  - {n}")
            if len(result.nodes_removed) > 20:
                lines.append(f"  … and {len(result.nodes_removed) - 20} more")
        if result.stale_intents:
            lines.append(f"\nStale intents ({len(result.stale_intents)}):")
            for n in result.stale_intents:
                lines.append(f"  ⚠ {n}")

    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════════
# K-015 — File Rename Tracking (Graph_1 migration)
# ═══════════════════════════════════════════════════════════════════════


def _migrate_renames(
    renamed: List[Tuple[str, str]],
    graph1: Graph1,
) -> int:
    """Migrate Graph_1 intents from old → new file paths (K-015)."""
    migrated = 0
    for old_path, new_path in renamed:
        # Find all Graph_1 nodes for old path
        to_migrate: List[Any] = []
        for node in graph1.nodes:
            if node.id.startswith(old_path + "::"):
                to_migrate.append(node)

        for node in to_migrate:
            new_id = node.id.replace(old_path + "::", new_path + "::", 1)
            # Remove old, add with new ID
            graph1.remove_intent_node(node.id)
            node.id = new_id
            graph1.upsert_node(node)
            migrated += 1
            logger.info("Migrated intent: %s → %s", node.id, new_id)

    return migrated


# ═══════════════════════════════════════════════════════════════════════
# K-017 — Conflict with Pending Apply
# ═══════════════════════════════════════════════════════════════════════


def _check_pending_apply(project_root: Path) -> List[str]:
    """Check for pending codegraph apply changes (K-017)."""
    pending_path = resolve_path(project_root, ".pending_changes")
    if not pending_path.exists():
        return []
    try:
        data = json.loads(pending_path.read_text(encoding="utf-8"))
        return data.get("files", [])
    except (json.JSONDecodeError, OSError):
        return []


# ═══════════════════════════════════════════════════════════════════════
# K-021 / K-023 — CAS Pipeline Integration & Fallback
# ═══════════════════════════════════════════════════════════════════════


def _try_cas_pipeline(
    updates: Graph0Updates,
    old_graph0: Graph0,
    new_graph0: Graph0,
    new_workflow: Any,
    old_workflow: Any,
    result: DeltaResult,
    project_root: Path,
) -> Optional[Set[str]]:
    """Attempt CAS invalidation propagation (K-021, Q-010).

    Returns affected_set if CAS succeeds, None on failure (K-023 fallback).
    """
    try:
        from codegraph.cas import (
            run_cas_pipeline,
            load_hash_snapshot,
            save_hash_snapshot,
            detect_node_changes,
        )
        from codegraph.storage import get_graph_version

        cached_hashes = load_hash_snapshot(project_root)
        # An edge change (e.g. import flip re-resolving a callee) must re-hash
        # its source node even when no node body changed (Issue #9).
        edge_changed = set()
        for e in (getattr(result, "workflow_edges_added", []) or []):
            edge_changed.add(e[0])
        for e in (getattr(result, "workflow_edges_removed", []) or []):
            edge_changed.add(e[0])
        affected_set, new_hashes = run_cas_pipeline(
            old_graph0, new_graph0, new_workflow, cached_hashes,
            old_workflow=old_workflow, extra_changed=edge_changed or None,
        )

        # Persist updated hashes on Graph0 nodes
        new_graph0.update_dependency_hashes(new_hashes)

        # Save snapshot for next delta
        version = get_graph_version(project_root)
        save_hash_snapshot(new_hashes, project_root, version)

        # Populate CAS stats on result
        node_changes = detect_node_changes(old_graph0, new_graph0)
        result.cas_enabled = True
        result.cas_body_changed_nodes = len(node_changes.body_changed)
        result.cas_affected_nodes = len(affected_set)
        total = len(new_graph0.nodes)
        result.cas_nodes_skipped = total - len(affected_set)
        if node_changes.body_changed:
            result.cas_propagation_factor = len(affected_set) / len(node_changes.body_changed)

        logger.info("CAS pipeline: %d affected nodes", len(affected_set))
        return affected_set

    except Exception as exc:
        logger.warning("CAS pipeline failed: %s. Falling back to file-level delta.", exc)
        result.cas_enabled = False

    return None  # CAS not available or failed


# ═══════════════════════════════════════════════════════════════════════
# K-001 — Delta Engine Core
# K-013 — Delta Dry Run
# K-016 — Performance Optimization
# ═══════════════════════════════════════════════════════════════════════


def run_delta(
    project_root: Path,
    config: Any = None,
    *,
    dry_run: bool = False,
    parallel: bool = False,
    force_full_rebuild: bool = False,
) -> DeltaResult:
    """Run incremental delta: detect changes, update graphs (K-001)."""
    state = _delta_load_state(project_root)
    graph0, current_version, current_commit = state

    result = DeltaResult(
        previous_graph_version=current_version,
        current_graph_version=current_version,
    )

    # K-002 — Get changed files
    changed = get_changed_files(project_root)
    result.files_changed = changed.all_changed + changed.deleted

    if changed.is_empty and not result.files_changed:
        logger.info("No changes detected — graph is current")
        return result

    # K-016 — Full rebuild if too many files changed
    total_files = len(set(n.file for n in graph0.nodes))
    if total_files > 0 and len(result.files_changed) > total_files * 0.5:
        logger.info(
            "Large change set (%d/%d files) — consider full rebuild",
            len(result.files_changed), total_files,
        )
        if force_full_rebuild:
            logger.info("Forcing full rebuild via flag")
            return result

    # K-017 — Check pending apply
    pending = _check_pending_apply(project_root)
    if pending:
        logger.warning(
            "Pending apply changes detected: %s", ", ".join(pending[:5]),
        )
        for f in pending:
            if f not in changed.modified and f not in changed.added:
                changed.modified.append(f)

    # K-004 — Re-extract changed files
    updates = reextract_changed(changed, graph0, project_root, parallel=parallel)

    if dry_run:
        result.nodes_added = [n.id for n in updates.added_nodes]
        result.nodes_removed = updates.removed_node_ids
        result.nodes_modified = [n.id for n in updates.modified_nodes]
        result.stale_intents = [lc.node_id for lc in updates.logic_changes]
        return result

    # K-005 — Merge and update
    new_graph0 = merge_graph0(graph0, updates)
    result.nodes_added = [n.id for n in updates.added_nodes]
    result.nodes_removed = updates.removed_node_ids
    result.nodes_modified = [n.id for n in updates.modified_nodes]

    new_graph0, new_workflow, result, graph1, affected_set = _delta_update_graphs(
        project_root, changed, updates, graph0, new_graph0, result, config,
    )

    _delta_persist(project_root, new_graph0, new_workflow, updates, result, current_commit, graph1, affected_set)

    return result


def _delta_load_state(project_root: Path):
    """Load current graph state for delta computation."""
    from codegraph.extractor import load_graph0
    from codegraph.git_utils import get_current_commit
    from codegraph.storage import get_graph_version

    graph0 = load_graph0(project_root)
    current_version = get_graph_version(project_root)
    current_commit = get_current_commit(project_root)
    return graph0, current_version, current_commit


def _delta_update_graphs(project_root, changed, updates, graph0, new_graph0, result, config=None):
    """Update workflow edges and graph1 intents."""
    from codegraph.workflow import load_workflow
    from codegraph.layers import assign_layers
    from codegraph.annotator import (
        initialize_graph1,
        load_graph1,
        merge_graph1,
        reconcile_graph1,
    )

    workflow = load_workflow(project_root)

    # The incremental edge recompute needs the call sites and imports of
    # *every* source file, not just the re-extracted (changed) ones: an
    # unchanged caller of a changed symbol must re-resolve its edges, and a
    # newly added symbol gains callers whose call sites live in files that were
    # never re-extracted. Reuse the same full call-site collection the full
    # build uses so the delta's workflow exactly matches a fresh full build
    # (Issue #9). Without this, unaffected edges whose source file was not
    # re-extracted are silently dropped.
    from codegraph.workflow import _collect_call_sites_and_imports as _collect_cs

    # Issue #16 — collect call sites incrementally: reuse the persisted cache
    # for unchanged files and re-extract only the affected set, instead of
    # re-parsing every source file on every delta. The first delta after a
    # build (no cache yet) falls back to the full collection and seeds the
    # cache, so subsequent deltas stay incremental and still equivalent.
    cached = _load_callsite_cache(project_root)
    if cached is not None:
        full_call_sites, full_imports = _collect_call_sites_incremental(
            new_graph0, project_root, changed, updates, cached[0], cached[1],
        )
    else:
        full_call_sites, full_imports = _collect_cs(new_graph0, project_root)
    updates.call_sites = full_call_sites
    updates.imports = full_imports
    _save_callsite_cache(project_root, full_call_sites, full_imports)

    # Expand changed files to every source file whose call sites may have
    # re-resolved (a referenced symbol was added/removed/renamed in a changed
    # file). Without this, an unchanged caller keeps a stale edge and the
    # build<->delta equivalence invariant (Issue #9) breaks.
    affected = _affected_source_files(changed, updates, new_graph0, full_call_sites)
    deleted_nodes = set(updates.removed_node_ids) - {n.id for n in new_graph0.nodes}

    # Recompute edges FIRST so CAS and Graph_1 see the *new* graph, not the
    # stale pre-delta one. CAS adjacency is keyed on workflow edges
    # (cas._build_adjacency), so running it against the v1 workflow would
    # compute dependency hashes that diverge from a fresh full build whenever
    # a resolved edge changes between versions (Issue #9).
    new_workflow, edges_added, edges_removed = recompute_edges(
        changed, new_graph0, workflow, full_call_sites, full_imports,
        affected_source_files=affected, deleted_nodes=deleted_nodes,
    )
    result.workflow_edges_added = edges_added
    result.workflow_edges_removed = edges_removed

    affected_set = _try_cas_pipeline(
        updates, graph0, new_graph0, new_workflow, workflow, result, project_root,
    )

    # Recompute Graph_1 (layer assignments) for the *new* graph0 so the
    # incremental index stays in lock-step with a fresh full build (Issue #9).
    # Reusing the stale on-disk g1 would omit layer rows for added nodes, and
    # rebuilding it from scratch (initialize_graph1) would discard user intents
    # on every delta — so merge the existing overlay exactly like a full
    # rebuild does.
    layers = assign_layers(new_graph0.nodes, config)
    existing_g1 = load_graph1(project_root)
    if existing_g1.nodes:
        graph1 = merge_graph1(existing_g1, new_graph0, layers)
    else:
        graph1 = initialize_graph1(new_graph0, layers)

    # Rename migrations must run before stale reconciliation so annotations
    # follow a known rename instead of being archived as a deleted node.
    if changed.renamed:
        _migrate_renames(changed.renamed, graph1)

    # Archive stale metadata before removing its structural overlay node, then
    # keep Graph_1 and the layers index aligned with Graph_0 (#58/#59).
    reconcile_graph1(new_graph0, graph1, project_root, graph0)

    stale = flag_stale_intents(updates.logic_changes, graph1)
    result.stale_intents = stale

    return new_graph0, new_workflow, result, graph1, affected_set


def _delta_persist(project_root, new_graph0, new_workflow, updates, result, current_commit, graph1, affected_set=None):
    """Save all delta artifacts to disk."""
    from codegraph.extractor import save_graph0
    from codegraph.annotator import save_graph1
    from codegraph.workflow import write_workflow

    save_graph0(new_graph0, project_root)
    save_graph1(graph1, project_root)
    write_workflow(new_workflow, project_root)

    # A re-resolved call may lose an edge whose two endpoints were both
    # untouched. Refresh all rows of that caller, including test mappings.
    changed_callers = {
        source for source, _ in result.workflow_edges_added + result.workflow_edges_removed
    }
    update_index(
        updates, new_graph0, graph1, new_workflow, project_root,
        affected_set=affected_set, changed_callers=changed_callers,
    )

    new_version = _increment_version(project_root)
    result.current_graph_version = new_version

    if current_commit:
        _store_build_commit(project_root, current_commit)

    write_delta_result(result, project_root)
    _append_history(result, project_root)


# ═══════════════════════════════════════════════════════════════════════
# Delta History Display
# ═══════════════════════════════════════════════════════════════════════


def format_delta_history(project_root: Path) -> str:
    """Format delta history for display (K-012)."""
    hist_path = _delta_dir(project_root) / "history.json"
    if not hist_path.exists():
        return "No delta history."

    entries = json.loads(hist_path.read_text(encoding="utf-8"))
    if not entries:
        return "No delta history."

    lines = [f"Delta History ({len(entries)} entries):"]
    for e in entries[-10:]:  # Show last 10
        lines.append(
            f"  v{e['version']} [{e['timestamp']}]: "
            f"{e['files_changed']} files, "
            f"+{e['nodes_added']}/-{e['nodes_removed']}~{e['nodes_modified']} nodes, "
            f"+{e['edges_added']}/-{e['edges_removed']} edges"
        )
    return "\n".join(lines)
