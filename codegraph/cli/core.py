"""codegraph.cli — Command-line interface for codegraph.

All CLI commands are defined here using Click. Entry point: ``main()``.

Tasks N-001 through N-032.
"""

from __future__ import annotations

import functools
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Callable

import click

from codegraph import __version__
from codegraph.config import find_project_root, load_config
from codegraph.logging_config import configure_logging, get_logger
from codegraph.storage import ensure_codegraph_dir, generate_gitignore

logger = get_logger("cli")

# ── N-028 — Exit code convention ───────────────────────────────────────
EXIT_SUCCESS = 0
EXIT_ERROR = 1
EXIT_VALIDATION_FAIL = 2
EXIT_VERSION_MISMATCH = 3
EXIT_CONFIG_ERROR = 4
EXIT_WARNING = 5


# ── N-021 — Unified error display ─────────────────────────────────────
def handle_error(error: Exception, verbose: bool = False) -> None:
    """Display a user-friendly error message with recovery guidance."""
    from codegraph.exceptions import (
        ASTParseError,
        DanglingRuleError,
        GraphDriftError,
        IndexInconsistencyError,
        LayerViolationError,
        ProjectNotFoundError,
        RepairConflictError,
        VersionMismatchError,
    )

    guidance: dict[type, str] = {
        ASTParseError: "Fix the syntax error in the source file, then re-run build.",
        VersionMismatchError: "Re-run 'codegraph tasks' to get a fresh task batch.",
        IndexInconsistencyError: "Run 'codegraph index rebuild' to repair.",
        ProjectNotFoundError: "Run 'codegraph init' to initialize the project.",
        LayerViolationError: "Only layers 3 (project) and 4 (test) are modifiable.",
        DanglingRuleError: "Run 'codegraph suggest validate' to find stale rules.",
        RepairConflictError: "Review the agent response for overlapping edits.",
        GraphDriftError: "Run 'codegraph build' to refresh the graph.",
    }

    click.echo(click.style(f"Error: {error}", fg="red"), err=True)

    hint = guidance.get(type(error))
    if hint:
        click.echo(click.style(f"  Hint: {hint}", fg="yellow"), err=True)

    if verbose:
        click.echo(traceback.format_exc(), err=True)


# ── N-024 — Command timing decorator ──────────────────────────────────
def timed_command(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator that prints elapsed time in verbose mode."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        start = time.monotonic()
        try:
            return fn(*args, **kwargs)
        finally:
            elapsed = time.monotonic() - start
            ctx = click.get_current_context(silent=True)
            if ctx and ctx.obj and ctx.obj.get("verbose"):
                click.echo(f"  [{fn.__name__}] completed in {elapsed:.2f}s", err=True)

    return wrapper


def _force_utf8_streams() -> None:
    """Write UTF-8 to stdout/stderr so non-ASCII output (e.g. '→') cannot crash.

    On Windows consoles the default codepage is often cp1252, which cannot encode
    characters used in codegraph's messages (#61). ``errors="replace"`` keeps a
    stray character from aborting a command.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


@click.group()
@click.version_option(version=__version__, prog_name="codegraph")
@click.option("--verbose", "-v", is_flag=True, help="Enable verbose output.")
@click.option("--quiet", "-q", is_flag=True, help="Suppress informational output.")
@click.option("--json-log", is_flag=True, help="Emit logs as JSON for agent consumption.")
@click.pass_context
def main(ctx: click.Context, verbose: bool, quiet: bool, json_log: bool) -> None:
    """codegraph — A CLI-driven graph system for AI agents."""
    _force_utf8_streams()
    ctx.ensure_object(dict)
    level = "DEBUG" if verbose else ("WARNING" if quiet else "INFO")
    configure_logging(level=level, json_format=json_log)
    ctx.obj["verbose"] = verbose
    ctx.obj["quiet"] = quiet


# ── init ───────────────────────────────────────────────────────────────
@main.command()
@click.argument("path", default=".", type=click.Path(exists=True))
def init(path: str) -> None:
    """Initialize a project for codegraph analysis."""
    project_root = Path(path).resolve()
    ensure_codegraph_dir(project_root)
    generate_gitignore(project_root)
    click.echo(f"Initialized .codegraph/ in {project_root}")


# ── status ─────────────────────────────────────────────────────────────
# ── status ─────────────────────────────────────────────────────────────
# ── status ─────────────────────────────────────────────────────────────
# ── status ─────────────────────────────────────────────────────────────
@main.command()
@click.pass_context
def status(ctx: click.Context) -> None:
    """Show current codegraph project status."""
    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)
    config = load_config(root)
    click.echo(f"Project root: {root}")
    click.echo(f"Config: {config}")

    # Report system graphs and statistics
    _report_system_statistics(root)

    # Report configuration and policy state
    _report_configuration_state(root, config)


# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
# Status Reporting Helpers (reduce fan-out)
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────


def _report_system_statistics(root: Path) -> None:
    """Report layer, workflow, and index statistics."""
    from codegraph.constants import INDEX_DIR, WORKFLOW_DIR, WORKFLOW_FILE
    from codegraph.storage import resolve_path as _rp

    # D-014 — Layer statistics if graph1 exists
    g1_path = _rp(root, "graphs", "graph1.json")
    if g1_path.exists():
        from codegraph.layers import format_layer_stats, layer_statistics
        from codegraph.models.graph1 import Graph1

        g1 = Graph1.from_json(g1_path.read_text(encoding="utf-8"))
        stats = layer_statistics(g1)
        click.echo(format_layer_stats(stats))

        # E-024 — Annotation statistics
        g0_path = _rp(root, "graphs", "graph0.json")
        if g0_path.exists():
            from codegraph.annotator import graph1_statistics
            from codegraph.models.graph0 import Graph0

            g0 = Graph0.from_json(g0_path.read_text(encoding="utf-8"))
            astats = graph1_statistics(g0, g1)
            click.echo(astats.format())

    # F — Workflow statistics
    wf_path = _rp(root, WORKFLOW_DIR, WORKFLOW_FILE)
    if wf_path.exists():
        from codegraph.workflow import edge_statistics, load_workflow

        wf = load_workflow(root)
        if wf.edges:
            es = edge_statistics(wf)
            click.echo(
                f"Workflow:  {es.total} edges  "
                f"({', '.join(f'{k}={v}' for k,v in sorted(es.by_type.items()))})"
            )

    # G — Index statistics
    idx_path = _rp(root, INDEX_DIR, "codegraph.db")
    if idx_path.exists():
        from codegraph.index import index_statistics

        istats = index_statistics(root)
        click.echo(istats.format())


def _report_configuration_state(root: Path, config: Any) -> None:
    """Report configuration, policy, and task state."""
    from codegraph.config import config_changed_since_build
    from codegraph.constants import (
        SUGGESTED_WORKFLOW_FILE,
        TASKS_DIR,
        TASKS_FILE,
        WORKFLOW_DIR,
    )
    from codegraph.storage import get_stored_config_hash
    from codegraph.storage import resolve_path as _rp

    # D-018 — Config change detection
    stored = get_stored_config_hash(root)
    if stored and config_changed_since_build(root, stored):
        click.echo("⚠  config.yaml has changed since last build — run 'codegraph build'.")

    # H — Suggested workflow statistics
    sw_path = _rp(root, WORKFLOW_DIR, SUGGESTED_WORKFLOW_FILE)
    if sw_path.exists():
        from codegraph.suggest import load_suggested_workflow

        sw = load_suggested_workflow(root)
        click.echo(f"Policy rules: {len(sw.rules)}")

    # I — Task statistics
    tasks_path = _rp(root, TASKS_DIR, TASKS_FILE)
    if tasks_path.exists():
        from codegraph.tasks import load_tasks, task_statistics

        tb = load_tasks(root)
        if tb.tasks:
            tstats = task_statistics(tb)
            click.echo(tstats.format())


def _build_init(root):
    """Initialize codegraph directory and load config."""
    ensure_codegraph_dir(root)
    return load_config(root)


# ── build ──────────────────────────────────────────────────────────────
# ── build ──────────────────────────────────────────────────────────────
@main.command()
@click.option("--no-cache", is_flag=True, help="Ignore extraction cache.")
@click.option("--parallel", is_flag=True, help="Use parallel extraction for large projects.")
@click.option(
    "--layer-override",
    "layer_overrides",
    multiple=True,
    help="Override layer detection: path:layer_number (e.g. src/legacy/:2).",
)
@click.pass_context
def build(
    ctx: click.Context, no_cache: bool, parallel: bool, layer_overrides: tuple[str, ...]
) -> None:
    """Extract structure and build all graphs."""
    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    config = _build_init(root)
    quiet = ctx.obj.get("quiet", False)

    # Keep the previous source graph in memory so stale overlay entries can be
    # classified and archived before the new Graph_0 replaces it.
    from codegraph.extractor import load_graph0, save_graph0

    previous_graph0 = load_graph0(root)

    click.echo(f"Building graphs for {root} …")

    graph0, report, overrides = _build_extract(
        root, config, no_cache, parallel, quiet, layer_overrides
    )
    if not graph0.nodes and previous_graph0.nodes:
        click.echo(
            "Graph_0 extraction is empty; preserving the previous graph and all "
            "annotations. Run `codegraph prune` to review stale entries."
        )
        return
    layers = _build_layers(root, graph0, config, overrides, quiet)
    _build_store_config(root)
    click.echo(report.summary())
    g1, reconciled = _build_annotate(root, graph0, layers, quiet, previous_graph0)
    save_graph0(graph0, root)
    from codegraph.annotator import save_graph1

    save_graph1(g1, root)
    _build_workflow_and_index(
        root,
        config,
        graph0,
        g1,
        quiet,
        graph1_removed=reconciled.removed_count,
    )
    from pathlib import Path

    from codegraph.storage import atomic_write
    from codegraph.utils.hashing import python_snapshot
    from codegraph.workflow import load_workflow

    quality = {
        "unresolved_calls": 0,
        "resolved_static_calls": 0,
        **load_workflow(root).metadata.get("build_quality", {}),
    }
    quality["collisions"] = len(report.collisions)
    try:
        quality["python_snapshot"] = python_snapshot(root, graph0.source_files)
    except (OSError, ValueError) as exc:
        logger.warning("Cannot fingerprint Python sources for move previews: %s", exc)
    quality["collision_ids"] = sorted(report.collisions)
    quality["collision_affected_edges"] = sum(
        1
        for edge in load_workflow(root).edges
        if any(
            edge.source == collision.partition(" → ")[0] or edge.target == collision.partition(" → ")[0]
            for collision in report.collisions
        )
    )
    quality["extractor_warnings"] = [
        {
            "extractor": Path(warning.file).suffix or "unknown",
            "file": warning.file,
            "line": warning.line,
            "message": warning.message,
        }
        for warning in sorted(
            report.warnings, key=lambda item: (item.file, item.line or 0, item.message)
        )
    ]
    atomic_write(root / ".codegraph" / "graphs" / "build_quality.json", quality)
    if not quiet:
        click.echo(
            f"Build quality: {quality['unresolved_calls']} unresolved calls, "
            f"{quality['collisions']} collisions, "
            f"{len(quality['extractor_warnings'])} extractor warnings"
        )
    # Emit the stable community/overview artifact during build (advisory; never
    # fails the build). Partitions are computed once and reused for both the
    # partition files and the overview, avoiding duplicate costly work.
    try:
        from codegraph.architecture_overview import emit_build_artifacts

        emit_build_artifacts(root)
    except Exception as exc:  # noqa: BLE001 - advisory output must not break a build
        if not quiet:
            click.echo(f"Community artifact warning: {exc}")
    _build_track_commit(root)


def _build_extract(root, config, no_cache, parallel, quiet, layer_overrides):
    """Extract Graph_0 without replacing the persisted snapshot yet."""
    from codegraph.extractor import extract_project

    overrides: dict[str, int] = {}
    if layer_overrides:
        from codegraph.layers import parse_layer_overrides

        try:
            overrides = parse_layer_overrides(layer_overrides)
        except ValueError as exc:
            click.echo(f"Error: {exc}", err=True)
            sys.exit(1)

    graph0, report = extract_project(
        root,
        config,
        use_cache=not no_cache,
        parallel=parallel,
        progress=not quiet,
    )
    return graph0, report, overrides


def _build_layers(root, graph0, config, overrides, quiet):
    """Assign layers and report."""
    from codegraph.layers import assign_layers

    layers = assign_layers(
        graph0.nodes,
        config,
        project_root=str(root),
        overrides=overrides or None,
    )
    if not quiet:
        click.echo(f"Layer assignments: {len(layers)} nodes classified")
    return layers


def _build_store_config(root):
    """Store config hash for change detection."""
    from codegraph.config import compute_config_hash
    from codegraph.storage import store_config_hash

    store_config_hash(root, compute_config_hash(root))


def _build_annotate(root, graph0, layers, quiet, previous_graph0=None):
    """Initialize or merge Graph_1, check for stale intents."""
    from codegraph.annotator import (
        detect_stale_intents,
        format_stale_warnings,
        initialize_graph1,
        load_graph1,
        merge_graph1,
        reconcile_graph1,
    )

    existing_g1 = load_graph1(root)
    if not existing_g1.nodes:
        g1 = initialize_graph1(graph0, layers)
    else:
        g1 = merge_graph1(existing_g1, graph0, layers)

    reconciled = reconcile_graph1(graph0, g1, root, previous_graph0)
    if reconciled.removed_count and not quiet:
        click.echo(
            f"Graph_1 reconciled: removed {reconciled.removed_count} stale nodes; "
            f"archived {reconciled.archived_count} annotation records."
        )

    stale = detect_stale_intents(graph0, g1)
    g0_ids = frozenset(n.id for n in graph0.nodes)
    ghosts = g1.get_stale_nodes(g0_ids)
    warning_text = format_stale_warnings(stale, ghosts)
    if warning_text:
        click.echo(warning_text)

    return g1, reconciled


def _build_workflow_and_index(root, config, graph0, g1, quiet, *, graph1_removed=0):
    """Build workflow edges and search indexes."""
    import json

    from codegraph.context_flow_graph import enrich_workflow_with_context_flows
    from codegraph.graph_build import build_graph_build
    from codegraph.graph_module import build_module_graph
    from codegraph.index import build_all_indexes
    from codegraph.runtime_graph import extract_runtime_edges, save_runtime_graph
    from codegraph.system_architecture_layer import build_system_layer_mapping
    from codegraph.workflow import build_workflow, workflow_summary, write_workflow

    graphs_dir = root / ".codegraph" / "graphs"
    old_runtime_sources: set[str] = set()
    old_module_nodes: set[str] = set()
    old_system_nodes: set[str] = set()
    old_runtime_path = graphs_dir / "graph3_runtime.json"
    old_module_path = graphs_dir / "graph_module.json"
    old_system_path = root / ".codegraph" / "architecture" / "system_layers.json"
    if old_runtime_path.exists():
        old_runtime_data = json.loads(old_runtime_path.read_text(encoding="utf-8"))
        old_runtime_sources = {
            str(edge.get("source_file", "")) for edge in old_runtime_data.get("edges", [])
        }
    if old_module_path.exists():
        old_module_data = json.loads(old_module_path.read_text(encoding="utf-8"))
        old_module_nodes = {str(node.get("id", "")) for node in old_module_data.get("nodes", [])}
    if old_system_path.exists():
        old_system_data = json.loads(old_system_path.read_text(encoding="utf-8"))
        old_system_nodes = {
            node_id for ids in old_system_data.get("layers", {}).values() for node_id in ids
        }

    wf = build_workflow(root, config, trace=False, level="function")
    wf = enrich_workflow_with_context_flows(root, wf)
    write_workflow(wf, root)

    # Compute content-addressable dependency hashes so a full build produces
    # the same dependency_hashes / nodes.dependency_hash as an incremental
    # delta (Issue #9). Without this, full build leaves them empty while
    # delta populates them, breaking the equivalence invariant.
    from codegraph.cas import load_hash_snapshot, run_cas_pipeline, save_hash_snapshot
    from codegraph.models.graph0 import Graph0 as _Graph0
    from codegraph.storage import get_graph_version

    cached_hashes = load_hash_snapshot(root)
    _, new_hashes = run_cas_pipeline(_Graph0(), graph0, wf, cached_hashes)
    graph0.update_dependency_hashes(new_hashes)
    save_hash_snapshot(new_hashes, root, get_graph_version(root))
    if not quiet:
        click.echo(workflow_summary(wf, graph0))

    # Graph3 runtime interactions (cross-language aware)
    runtime_graph = extract_runtime_edges(root)
    new_runtime_sources = {edge.source_file for edge in runtime_graph.edges}
    runtime_path = save_runtime_graph(root, runtime_graph)
    if not quiet:
        click.echo(f"Runtime graph saved: {runtime_path} ({len(runtime_graph.edges)} edges)")

    # GraphModule and GraphBuild layers
    module_graph = build_module_graph(root)
    new_module_nodes = {node.id for node in module_graph.nodes}
    module_path = module_graph.save(root)
    build_graph = build_graph_build(root)
    build_path = build_graph.save(root)
    layer_mapping = build_system_layer_mapping(root)
    new_system_nodes = {node_id for ids in layer_mapping.layers.values() for node_id in ids}
    layer_path = layer_mapping.save(root)
    if not quiet:
        click.echo(f"Module graph saved: {module_path}")
        click.echo(f"Build graph saved: {build_path}")
        click.echo(f"System layer mapping saved: {layer_path}")

    idx_result = build_all_indexes(graph0, g1, wf, root)
    if not quiet:
        total = sum(idx_result.values())
        click.echo(f"Index built: {total} rows across {len(idx_result)} tables")

    if not quiet:
        click.echo(
            "Stale derived references removed: "
            f"Graph_1={graph1_removed}, "
            f"runtime source files={len(old_runtime_sources - new_runtime_sources)}, "
            f"module nodes={len(old_module_nodes - new_module_nodes)}, "
            f"system-layer nodes={len(old_system_nodes - new_system_nodes)}."
        )

    # Architecture pattern detection after indexes are available
    try:
        from codegraph.architecture_graph import ArchitectureGraph
        from codegraph.architecture_memory import learn_interaction_patterns
        from codegraph.architecture_patterns import detect_patterns
        from codegraph.architecture_reasoning import explain_architecture_problems
        from codegraph.architecture_smells import detect_architecture_smells
        from codegraph.index import IndexStore

        with IndexStore(root) as index:
            pattern_report = detect_patterns(root, graph0, index)
        pattern_path = pattern_report.save(root)

        arch_graph = ArchitectureGraph.load(root)
        smell_index = detect_architecture_smells(arch_graph, root)
        reasoning = explain_architecture_problems(smell_index)
        reasoning_path = root / ".codegraph" / "architecture" / "architecture_reasoning.json"
        reasoning_path.parent.mkdir(parents=True, exist_ok=True)
        import json as _json

        reasoning_path.write_text(_json.dumps(reasoning.to_dict(), indent=2), encoding="utf-8")

        learn_interaction_patterns(root)

        if not quiet:
            click.echo(f"Architecture patterns saved: {pattern_path}")
            click.echo(f"Architecture reasoning saved: {reasoning_path}")
    except Exception as exc:
        if not quiet:
            click.echo(f"Pattern detection warning: {exc}")


def _build_track_commit(root):
    """Store build commit for delta tracking."""
    from codegraph.delta import _store_build_commit
    from codegraph.git_utils import get_current_commit

    commit = get_current_commit(root)
    if commit:
        _store_build_commit(root, commit)


# ── prune ──────────────────────────────────────────────────────────────
# ── prune ──────────────────────────────────────────────────────────────
@main.command()
@click.pass_context
def prune(ctx: click.Context) -> None:
    """Report stale Graph_1/orphan entries without deleting user data."""
    from codegraph.annotator import load_graph1, prune_graph1
    from codegraph.extractor import load_graph0

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    graph0 = load_graph0(root)
    graph1 = load_graph1(root)
    report = prune_graph1(graph0, graph1, root)
    if report.stale_count:
        for entry in report.entries:
            click.echo(
                f"{entry['id']} -> {entry['reason']} "
                f"(file: {entry['file']}; last seen in Graph_0: "
                f"{entry['last_seen_graph0']})"
            )
        click.echo(f"Stale entries: {report.stale_count} (report only; nothing deleted).")
    else:
        click.echo("No stale entries to prune.")


@main.command("orphan-restore")
@click.argument("orphan_id")
@click.pass_context
def orphan_restore(ctx: click.Context, orphan_id: str) -> None:
    """Restore archived intent metadata after its exact source node returns."""
    from codegraph.annotator import load_graph1, restore_orphan, save_graph1
    from codegraph.extractor import load_graph0

    root = find_project_root()
    graph0 = load_graph0(root)
    graph1 = load_graph1(root)
    restored = restore_orphan(root, orphan_id, graph0, graph1)
    save_graph1(graph1, root)
    click.echo(f"Restored archived metadata for {restored.id}.")


# ── intent-missing ─────────────────────────────────────────────────────
# ── intent-missing ─────────────────────────────────────────────────────
@main.command("intent-missing")
@click.pass_context
def intent_missing(ctx: click.Context) -> None:
    """List nodes missing intent annotations."""
    from codegraph.annotator import get_missing_intents, load_graph1
    from codegraph.extractor import load_graph0

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    graph0 = load_graph0(root)
    graph1 = load_graph1(root)
    missing = get_missing_intents(graph0, graph1)
    if missing:
        click.echo(f"Nodes missing intent ({len(missing)}):")
        for nid in missing:
            click.echo(f"  {nid}")
    else:
        click.echo("All nodes have intent annotations.")


# ── intent-apply ───────────────────────────────────────────────────────
# ── intent-apply ───────────────────────────────────────────────────────
@main.command("intent-apply")
@click.argument("intent_file", type=click.Path(exists=True))
@click.option("--author", default="human", help="Author of the intents.")
@click.pass_context
def intent_apply(ctx: click.Context, intent_file: str, author: str) -> None:
    """Apply intent annotations from a JSON file."""
    from codegraph.annotator import (
        apply_intents_batch,
        load_graph1,
        load_intent_file,
        save_graph1,
    )
    from codegraph.extractor import load_graph0

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    config = load_config(root)
    graph0 = load_graph0(root)
    graph1 = load_graph1(root)

    try:
        proposals = load_intent_file(Path(intent_file))
    except ValueError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    result = apply_intents_batch(
        graph1,
        proposals,
        author,
        graph0=graph0,
        track_history=config.track_intent_history,
    )
    save_graph1(graph1, root)
    click.echo(f"Applied: {result.applied}, Rejected: {result.rejected}")
    for w in result.warnings:
        click.echo(f"  Warning: {w}")
    for e in result.errors:
        click.echo(f"  Error: {e}", err=True)


# ── annotate ───────────────────────────────────────────────────────────
# ── annotate ───────────────────────────────────────────────────────────
@main.command()
@click.option("--node", required=True, help="Node ID to annotate.")
@click.option("--intent", default=None, help="Intent description.")
@click.option("--arch-layer", default=None, help="Architectural layer label.")
@click.option("--tag", "tags", multiple=True, help="Tags (repeatable).")
@click.option("--author", default="human", help="Author of the annotation.")
@click.pass_context
def annotate(
    ctx: click.Context,
    node: str,
    intent: str | None,
    arch_layer: str | None,
    tags: tuple[str, ...],
    author: str,
) -> None:
    """Annotate a single node with intent, arch-layer, or tags."""
    from codegraph.annotator import add_tags, apply_intent, load_graph1, save_graph1, set_arch_layer

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    graph1 = load_graph1(root)

    if intent is not None:
        config = load_config(root)
        try:
            w = apply_intent(
                graph1,
                node,
                intent,
                author,
                arch_layer=arch_layer,
                tags=list(tags) if tags else None,
                track_history=config.track_intent_history,
            )
            for msg in w:
                click.echo(f"Warning: {msg}")
        except Exception as exc:
            click.echo(f"Error: {exc}", err=True)
            sys.exit(1)
    else:
        if arch_layer is not None:
            try:
                set_arch_layer(graph1, node, arch_layer)
            except Exception as exc:
                click.echo(f"Error: {exc}", err=True)
                sys.exit(1)
        if tags:
            try:
                add_tags(graph1, node, list(tags))
            except Exception as exc:
                click.echo(f"Error: {exc}", err=True)
                sys.exit(1)

    save_graph1(graph1, root)
    click.echo(f"Annotated {node}.")


# ── Placeholder groups for future commands ─────────────────────────────
# ── suggest ─────────────────────────────────────────────────────────────
@main.command()
@click.option("--dry-run", is_flag=True, help="Preview delta without modifying graphs.")
@click.option("--json", "json_output", is_flag=True, help="Emit JSON output.")
@click.option("--history", is_flag=True, help="Show delta history.")
@click.option("--verbose", "-v", "delta_verbose", is_flag=True, help="Verbose delta output.")
@click.pass_context
def delta(
    ctx: click.Context, dry_run: bool, json_output: bool, history: bool, delta_verbose: bool
) -> None:
    """Compute incremental change log."""
    from codegraph.delta import format_delta_history, format_delta_result, run_delta

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    if history:
        click.echo(format_delta_history(root))
        return

    config = load_config(root)
    result = run_delta(root, config, dry_run=dry_run)
    output = format_delta_result(result, as_json=json_output, verbose=delta_verbose)
    click.echo(output)


@main.command()
@click.argument("expression", nargs=-1, required=True)
@click.option("--depth", type=int, default=None, help="Maximum traversal depth.")
@click.option("--limit", type=int, default=None, help="Maximum number of results.")
@click.option(
    "--format",
    "output_format",
    default="text",
    type=click.Choice(["text", "json", "tree", "count"]),
    help="Output format.",
)
@click.option("--verbose", "-v", "query_verbose", is_flag=True, help="Show file/line details.")
@click.pass_context
def query(
    ctx: click.Context,
    expression: tuple,
    depth: int | None,
    limit: int | None,
    output_format: str,
    query_verbose: bool,
) -> None:
    """Query the graph index."""
    from codegraph.query import run_query

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    # L-020 — Batch: multiple expressions
    had_error = False
    for expr in expression:
        try:
            output = run_query(
                expr,
                root,
                depth=depth,
                limit=limit,
                output_format=output_format,
                verbose=query_verbose,
            )
            click.echo(output)
            if len(expression) > 1:
                click.echo("")  # separator between queries
        except ValueError as exc:
            click.echo(f"Error: {exc}", err=True)
            had_error = True
    if had_error:
        sys.exit(1)


@main.command("explain")
@click.argument("node_id")
@click.option("--json", "json_output", is_flag=True, help="Emit JSON output.")
@click.pass_context
def explain_cmd(ctx: click.Context, node_id: str, json_output: bool) -> None:
    """Show comprehensive information about a node."""
    from codegraph.query import run_query

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    fmt = "json" if json_output else "text"
    output = run_query(f'explain("{node_id}")', root, output_format=fmt)
    click.echo(output)


# ── workflow ───────────────────────────────────────────────────────────
@main.command()
@click.option("--trace", is_flag=True, help="Run tests with coverage.py for runtime tracing.")
@click.option(
    "--archi", is_flag=True, help="Trace against .codegraph/test_archi/ instead of tests/."
)
@click.option("--trace-all", is_flag=True, help="Trace both tests/ and test_archi/.")
@click.option("--include-imports", is_flag=True, help="Include import-level edges.")
@click.option(
    "--level",
    "level",
    default="function",
    type=click.Choice(["function", "class", "module"]),
    help="Graph compression level.",
)
@click.pass_context
def workflow(
    ctx: click.Context,
    trace: bool,
    archi: bool,
    trace_all: bool,
    include_imports: bool,
    level: str,
) -> None:
    """Build the workflow (execution) graph."""
    from codegraph.workflow import build_workflow, workflow_summary

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    config = load_config(root)
    quiet = ctx.obj.get("quiet", False)

    click.echo(f"Building workflow graph (level={level}) …")
    wf = build_workflow(
        root,
        config,
        trace=trace,
        archi=archi,
        trace_all=trace_all,
        include_imports=include_imports,
        level=level,
    )

    if not quiet:
        from codegraph.extractor import load_graph0

        graph0 = load_graph0(root)
        click.echo(workflow_summary(wf, graph0))

    # Build indexes after workflow
    from codegraph.annotator import load_graph1
    from codegraph.extractor import load_graph0
    from codegraph.index import build_all_indexes

    graph0 = load_graph0(root)
    graph1 = load_graph1(root)
    idx_result = build_all_indexes(graph0, graph1, wf, root)
    if not quiet:
        total = sum(idx_result.values())
        click.echo(f"Index built: {total} rows across {len(idx_result)} tables")


# ── validate ───────────────────────────────────────────────────────────
# ── validate ───────────────────────────────────────────────────────────
@main.command()
@click.pass_context
def validate(ctx: click.Context) -> None:
    """Validate workflow graph integrity."""
    from codegraph.extractor import load_graph0
    from codegraph.workflow import load_workflow, validate_workflow

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    graph0 = load_graph0(root)
    wf = load_workflow(root)

    if not wf.edges:
        click.echo("No workflow found — run 'codegraph workflow' first.")
        sys.exit(1)

    issues = validate_workflow(wf, graph0)
    if issues:
        for issue in issues:
            click.echo(f"  [{issue.severity}] {issue.message}")
        errors = sum(1 for i in issues if i.severity == "error")
        warnings = sum(1 for i in issues if i.severity == "warning")
        click.echo(f"\n{errors} errors, {warnings} warnings")
    else:
        click.echo("Workflow validation passed — no issues found.")


# ── index ──────────────────────────────────────────────────────────────
# ── index ──────────────────────────────────────────────────────────────
@main.group("index")
def index_group() -> None:
    """Manage graph indexes."""
    pass


@index_group.command("rebuild")
@click.pass_context
def index_rebuild(ctx: click.Context) -> None:
    """Rebuild index from committed graph files."""
    from codegraph.index import rebuild_index

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    click.echo("Rebuilding index …")
    result = rebuild_index(root)
    total = sum(result.values())
    click.echo(f"Index rebuilt: {total} rows across {len(result)} tables")
    for table, count in sorted(result.items()):
        click.echo(f"  {table}: {count}")


@index_group.command("dump")
@click.argument("table", required=False, default=None)
@click.pass_context
def index_dump(ctx: click.Context, table: str | None) -> None:
    """Export index contents as JSON for debugging."""
    import json as _json

    from codegraph.index import export_index

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    data = export_index(root, table_name=table)
    click.echo(_json.dumps(data, indent=2))


@index_group.command("check")
@click.pass_context
def index_check(ctx: click.Context) -> None:
    """Check index consistency against graph files."""
    from codegraph.index import check_index_consistency

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(1)

    issues = check_index_consistency(root)
    if issues:
        for issue in issues:
            click.echo(f"  [{issue.table}] {issue.message}")
        click.echo(f"\n{len(issues)} issue(s) found")
    else:
        click.echo("Index is consistent with graph files.")


@main.command()
@click.argument(
    "schema_type",
    type=click.Choice(
        [
            "graph0",
            "graph1",
            "graph2",
            "workflow",
            "suggested_workflow",
            "tasks",
            "agent_response",
            "delta",
        ],
    ),
)
def schema(schema_type: str) -> None:
    """Print the JSON Schema for a data model."""
    import importlib.resources as _res

    schema_file = f"{schema_type}.schema.json"
    try:
        text = (_res.files("codegraph.schemas") / schema_file).read_text(encoding="utf-8")
        click.echo(text)
    except FileNotFoundError:
        click.echo(f"Schema file not found: {schema_file}", err=True)
        sys.exit(1)


# ── N-013 — diff ───────────────────────────────────────────────────────
# ── N-013 — diff ───────────────────────────────────────────────────────
@main.command("diff")
@click.option(
    "--target", default="all", type=click.Choice(["graph", "workflow", "all"]), help="What to diff."
)
@click.option("--json", "json_output", is_flag=True, help="Emit JSON output.")
@click.pass_context
def diff_cmd(ctx: click.Context, target: str, json_output: bool) -> None:
    """Show differences between current and previous graph state."""
    import json as _json

    try:
        root = find_project_root()
    except FileNotFoundError as exc:
        click.echo(str(exc), err=True)
        sys.exit(EXIT_ERROR)

    delta_path = root / ".codegraph" / "delta" / "delta.json"
    if not delta_path.exists():
        click.echo("No delta found — run 'codegraph delta' first.", err=True)
        sys.exit(EXIT_ERROR)

    from codegraph.models.delta import DeltaResult

    delta_data = _json.loads(delta_path.read_text(encoding="utf-8"))
    delta_result = DeltaResult.from_json(_json.dumps(delta_data))

    changes: list[dict[str, Any]] = []
    for rec in delta_result.changes:
        if target == "graph" and rec.change_type not in ("added", "removed", "modified"):
            continue
        if target == "workflow" and rec.change_type not in ("edge_added", "edge_removed"):
            continue
        changes.append(
            {
                "node_id": rec.node_id,
                "change_type": rec.change_type,
                "file": rec.file,
            }
        )

    if json_output:
        click.echo(_json.dumps(changes, indent=2))
        return

    if not changes:
        click.echo("No differences found.")
        return

    added = [c for c in changes if "added" in c["change_type"]]
    removed = [c for c in changes if "removed" in c["change_type"]]
    modified = [c for c in changes if "modified" in c["change_type"]]

    if added:
        click.echo(click.style(f"\n+ Added ({len(added)}):", fg="green"))
        for c in added:
            click.echo(f"  + {c['node_id']}")
    if removed:
        click.echo(click.style(f"\n- Removed ({len(removed)}):", fg="red"))
        for c in removed:
            click.echo(f"  - {c['node_id']}")
    if modified:
        click.echo(click.style(f"\n~ Modified ({len(modified)}):", fg="yellow"))
        for c in modified:
            click.echo(f"  ~ {c['node_id']}")

    click.echo(f"\nTotal: {len(changes)} change(s)")


# ── N-032 — repair ────────────────────────────────────────────────────
# ── N-027 — version (detailed) ────────────────────────────────────────
@main.command("version")
@click.pass_context
def version_cmd(ctx: click.Context) -> None:
    """Display codegraph version and environment information."""
    click.echo(f"codegraph {__version__}")
    click.echo(f"Python {sys.version}")
    click.echo(f"Python path: {sys.executable}")

    if ctx.obj.get("verbose"):
        import importlib.metadata as meta

        click.echo("\nInstalled dependencies:")
        for dep in ("click", "pyyaml", "coverage"):
            try:
                ver = meta.version(dep)
                click.echo(f"  {dep}: {ver}")
            except meta.PackageNotFoundError:
                click.echo(f"  {dep}: not installed")


# ── N-025 — Shell completion support ──────────────────────────────────
# ── N-025 — Shell completion support ──────────────────────────────────
@main.command("completion")
@click.argument("shell", type=click.Choice(["bash", "zsh", "fish"]))
def completion(shell: str) -> None:
    """Generate shell completion script."""
    import os

    env_var = "_CODEGRAPH_COMPLETE"
    shell_map = {"bash": "bash_source", "zsh": "zsh_source", "fish": "fish_source"}
    os.environ[env_var] = shell_map[shell]
    try:
        main.main(standalone_mode=False)
    except SystemExit:
        pass
    finally:
        os.environ.pop(env_var, None)


# ── Command Registration ──────────────────────────────────────────────
# Extracted commands are registered from sub-modules to keep core lean.

from codegraph.cli.architecture import COMMANDS as _arch_cmds
from codegraph.cli.governance import COMMANDS as _gov_cmds
from codegraph.cli.governance import GROUPS as _gov_groups
from codegraph.cli.intelligence import COMMANDS as _intel_cmds
from codegraph.cli.intelligence import GROUPS as _intel_groups
from codegraph.cli.runtime import COMMANDS as _rt_cmds
from codegraph.cli.runtime import GROUPS as _rt_groups

for _cmd in _arch_cmds + _gov_cmds + _intel_cmds + _rt_cmds:
    main.add_command(_cmd)

for _grp in _gov_groups + _intel_groups + _rt_groups:
    main.add_command(_grp)
