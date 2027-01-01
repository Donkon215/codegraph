# CLI Reference

Reference for the main CodeGraph workflows. Run `codegraph --help` for
a summary or `codegraph <command> --help` for command-specific options.

## Global Options

```
--verbose / -v    Enable verbose output (debug logging, timing)
--quiet / -q      Suppress non-essential output
--json-log        Emit logs as JSON on stderr
```

## Preview Python function moves

```sh
codegraph build
graphify update .
codegraph arch-search --graphify --save --json
codegraph arch-simulate --plan .codegraph/planning/graphify_search.json --candidate 1 --verify-source --json
```

Repeat `--candidate N` for a combined forecast. Add `--run-tests` or `--type-check` for trusted projects only. Set `--timeout SECONDS` to change the per-process limit. See [verification and verdicts](graphify.md#verify-a-selected-move).

## Project Management

### `codegraph init`

Initialize a new codegraph project in the current directory.

```bash
codegraph init [PATH]
```

Creates `.codegraph/` with default configuration.

### `codegraph status`

Show project status — node counts, edge counts, graph health.

```bash
codegraph status
```

### `codegraph version`

Display version information.

```bash
codegraph version
```

Shows codegraph version, Python version, and executable path.

## Building

### `codegraph build`

Extract graphs from source code.

```bash
codegraph build [--no-cache] [--layer-override PATH:LAYER]
```

Options:
- `--no-cache` — ignore the extraction cache
- `--layer-override` — override layer for specific paths (repeatable)

### `codegraph validate`

Validate graph consistency and schema compliance.

```bash
codegraph validate
```

## Querying

### `codegraph query`

Run a graph query.

```bash
codegraph query "EXPRESSION" [--format FORMAT] [--limit N]
```

Query expressions:
- `callers('NODE_ID')` — find callers
- `callees('NODE_ID')` — find callees
- `dependencies('NODE_ID')` — traverse dependencies
- `path('SOURCE_ID', 'TARGET_ID')` — show a call path
- `layer(3)` — filter by layer

### `codegraph explain`

Explain a node's role, callers, callees, and intent.

```bash
codegraph explain NODE_ID [--json]
```

## Intent Annotations

### `codegraph intent-missing`

List nodes missing intent annotations.

```bash
codegraph intent-missing
```

### `codegraph intent-apply`

Apply intent annotations from a JSON payload.

```bash
codegraph intent-apply PAYLOAD_FILE [--author NAME]
```

### `codegraph annotate`

Add an intent to a node in the Graph_1 overlay.

```bash
codegraph annotate --node "src/service.py::handle" --intent "Handle a request"
```

## Workflow & Policy

### `codegraph workflow`

Rebuild the workflow graph. `--trace` can execute the project's tests.

```bash
codegraph workflow [--include-imports] [--trace] [--level function|class|module]
```

### `codegraph suggest`

Manage suggested workflow rules.

```bash
codegraph suggest add --type forbidden_call --source SOURCE_ID --target TARGET_ID --reason REASON
codegraph suggest remove RULE_ID
codegraph suggest list [--type RULE_TYPE]
codegraph suggest validate
codegraph suggest diff
codegraph suggest stats
codegraph suggest import-template TEMPLATE
```

## Analysis

### `codegraph analyze`

Analyze the current graphs and policy findings.

```bash
codegraph analyze [--json]
```

### `codegraph archi-test`

Run architecture tests (layer violations, circular deps).

```bash
codegraph archi-test --generate [--json]
codegraph archi-test --run
codegraph archi-test --coverage
```

### `codegraph test-impact`

Analyze test impact from selected symbols or the last delta.

```bash
codegraph test-impact --nodes "src/service.py::handle" [--json]
codegraph test-impact --from-delta [--json]
```

### `codegraph pr-review`

Compare two built checkouts and report new call cycles, call-rule violations,
and suggested tests. Markdown is the default format.

```bash
codegraph pr-review --base DIRECTORY [--json] [--json-file FILE] [--fail-on-findings]
```

See [pull request review](pull-request-review.md) for GitHub Actions and rule setup.

## Task Management

### `codegraph tasks`

Generate or display tasks.

```bash
codegraph tasks [--json] [--max-priority N]
```

### `codegraph apply`

Apply repair actions.

```bash
codegraph apply RESPONSE_FILE [--dry-run] [--json]
```

## Change Detection

### `codegraph delta`

Compute changes since last build.

```bash
codegraph delta [--json]
```

### `codegraph diff`

Show human-readable diff of graph changes.

```bash
codegraph diff [--target graph|workflow|all] [--json]
```

## Maintenance

### `codegraph prune`

Report stale and orphaned graph metadata.

```bash
codegraph prune
```

### `codegraph repair`

Run automated repair loop (analyze → apply → delta).

```bash
codegraph repair [--max-cycles N] [--dry-run] [--json]
```

### `codegraph index`

Manage the SQLite index.

```bash
codegraph index rebuild
codegraph index dump [--table TABLE]
codegraph index check
```

### `codegraph schema`

Print a bundled JSON schema.

```bash
codegraph schema graph0
```

## Shell Completion

### `codegraph completion`

Generate shell completion scripts.

```bash
codegraph completion --shell bash >> ~/.bashrc
codegraph completion --shell zsh >> ~/.zshrc
codegraph completion --shell fish > ~/.config/fish/completions/codegraph.fish
```

## Exit Codes

| Code | Meaning              |
|------|----------------------|
| 0    | Success              |
| 1    | General error        |
| 2    | Validation failure   |
| 3    | Version mismatch     |
| 4    | Configuration error  |
