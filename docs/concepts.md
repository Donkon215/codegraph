# Core Concepts

codegraph models your codebase as a layered graph system. This document
explains the key abstractions.

## Graph Layers

### Graph\_0 — Structural Graph

The foundation layer, extracted directly from Python AST:

- **Nodes**: functions, methods, classes, and modules
- **Properties**: `id`, `file`, `line`, `type`, `body_hash`
- **Automatic**: fully derived from source code, no manual input

Each node has a deterministic **node ID** in the format `file.py::ClassName::method`
or `file.py::function_name`.

### Graph\_1 — Intent Graph

Annotations that describe *why* code exists:

- **Intent**: human-readable purpose (e.g., "Validates JWT tokens")
- **Classification**: origin `layer`, optional architecture role `arch_layer`, and `tags`

Use `codegraph annotate` for one node or `codegraph intent-apply` for a batch.

### Workflow — Call Graph

Directed edges representing function calls:

- **Source → Target**: caller → callee
- **Edge type**: `call`, `test`, `trace`, `dynamic`, and other supported workflow relationships
- **Confidence**: `static` (from AST), `runtime` (from trace), `ai_inferred`

### Suggested Workflow — Policy Layer

Rules that define how code *should* be connected:

- **required_call**: A must call B, such as a handler calling `log_request`.
- **forbidden_call**: A is forbidden from calling B, such as a view calling the database directly.
- **forbidden_path**: A dependency path between two scopes violates policy.

## Node Identity

Every code entity gets a stable, deterministic identifier:

```
path/to/file.py::ClassName::method_name
path/to/file.py::function_name
path/to/file.py  (module node)
```

**Body hash**: a content hash of the function body (excluding docstrings and
comments) that detects meaningful code changes while ignoring formatting.

## Layer System

Code is classified into layers based on location:

| Layer | Name         | Modifiable | Example                    |
|-------|-------------|------------|----------------------------|
| 0     | STDLIB      | No         | `os`, `sys`, `json`        |
| 1     | EXTERNAL    | No         | `click`, `pytest`, `numpy` |
| 2     | INTERNAL_LIB| No         | Internal shared libraries  |
| 3     | PROJECT     | Yes        | Your application code      |
| 4     | TEST        | Yes        | Test files                 |

Layers enforce boundaries: project code (3) should not be modified to depend
on test code (4), and nobody should modify external libraries (1).

## Confidence Levels

Workflow edges have confidence that indicates how the relationship was discovered:

| Level          | Source                   | Reliability |
|----------------|-------------------------|-------------|
| `static`       | AST analysis            | High        |
| `runtime`      | Coverage trace          | High        |
| `ai_inferred`  | AI agent suggestion     | Medium      |

Workflows can keep separate edge records for the same endpoints when the evidence differs.
An unresolved `dynamic` edge records a call site whose target the extractor could not identify.

## Local index

The SQLite index at `.codegraph/index/codegraph.db` supports callers, callees,
node lookups, and test impact. `codegraph build` creates it and `codegraph delta`
updates it after edits. `codegraph index check` compares the index with the graph
files, and `codegraph index rebuild` regenerates it from those files.

## Task System

The task generator produces prioritized work items:

- **Priority**: P0 (critical) through P4 (nice-to-have)
- **Categories**: missing-intent, dead-code, layer-violation, policy-breach
- **Fix suggestions**: each task includes a `SuggestedFix` with action type

## Delta Engine

Tracks changes between builds:

- **Added**: new nodes since last build
- **Removed**: nodes that no longer exist
- **Modified**: nodes whose `body_hash` changed

Used by `codegraph delta` and the repair loop to enable incremental workflows.

## Convergence

The analyzer runs iterative repair cycles:

1. Analyze → find violations
2. Generate tasks
3. Apply fixes
4. Re-analyze
5. Repeat until no violations remain (convergence) or max cycles reached

## Further Reading

- [ArchitectureChange IR](architecture-change.md) — canonical proposed-change representation and simulation boundary
- [Configuration](configuration.md) — customize analysis behavior
- [CLI Reference](cli-reference.md) — command documentation
- [Schema Reference](schema-reference.md) — JSON schema details
- [Failure Modes](failure-modes.md) — error handling and recovery
