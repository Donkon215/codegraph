# Agent Integration Guide

codegraph is designed to be consumed by AI agents (GitHub Copilot, Claude,
GPT-based coding assistants, etc.). This guide explains how agents interact
with codegraph's JSON interfaces.

## JSON Mode

Use each command's machine-readable output option when available.

```bash
codegraph query "callers('auth.py::validate')" --format json
codegraph tasks --json
codegraph delta --json
```

JSON output goes to stdout. Logs and progress go to stderr.

## Agent Workflow

For [Graphify function moves](graphify.md#verify-a-selected-move), run `codegraph arch-search --graphify --save --json` after building both graphs. Choose the candidate by node and destination, then pass its one-based position to `codegraph arch-simulate --plan .codegraph/planning/graphify_search.json --candidate 1 --verify-source --json`. Check the diff, retained imports and policy findings. Only enable `--run-tests` or `--type-check` when trusted project execution is authorized. Stop on errors or `REJECT`, investigate `REVIEW`, and inspect the evidence even for `ACCEPT`. Changes are confined to temporary copies.

A typical agent session follows this loop:

### 1. Discover the graph

```bash
codegraph status
```

Returns node count, edge count, and health metrics.

### 2. Query for context

```bash
codegraph explain NODE_ID --json
codegraph query "callers('NODE_ID')" --format json
```

The agent uses these to understand what a function does and who calls it.

### 3. Check for problems

```bash
codegraph analyze --json
codegraph tasks --json
```

Returns prioritized issues the agent should fix.

### 4. Apply fixes

After making code changes, the agent runs:

```bash
codegraph delta --json
```

The delta output tells the agent what changed.

### 5. Validate repairs

```bash
codegraph validate
codegraph index check
```

If violations remain, the agent loops back to step 3.

## Repair Loop

For automated convergence, use the `repair` command:

```bash
codegraph repair --max-cycles 5 --json
```

This runs the full analyze → apply → delta loop until convergence
or the cycle limit is reached.

## Intent Payloads

Agents can annotate code with intents by producing a JSON payload:

```json
{
  "intents": [
    {
      "node_id": "src/auth.py::validate_token",
      "intent": "Validates JWT tokens from incoming requests",
      "status": "approved"
    }
  ]
}
```

Then apply it:

```bash
codegraph intent-apply payload.json
```

## Task Consumption

Tasks in `tasks.json` follow this schema:

```json
{
  "id": "T-001",
  "priority": "P1",
  "category": "missing-intent",
  "node_id": "src/auth.py::validate_token",
  "description": "Add intent annotation for validate_token",
  "suggested_fix": {
    "action": "add_intent",
    "target": "src/auth.py::validate_token"
  }
}
```

Priority levels:
- **P0**: Critical — blocks convergence
- **P1**: High — should be fixed soon
- **P2**: Medium — standard maintenance
- **P3**: Low — improvement opportunity
- **P4**: Informational — nice to have

## Error Handling

When a command fails, the exit code indicates the category:

| Exit Code | Meaning            | Agent Action                        |
|-----------|--------------------|------------------------------------|
| 0         | Success            | Continue                           |
| 1         | General error      | Log and report to user             |
| 2         | Validation failure | Fix validation issues and retry    |
| 3         | Version mismatch   | Update agent_response version      |
| 4         | Config error       | Check .codegraph/config.yaml       |

Some commands serialize structured errors in JSON mode. Check both the exit
status and stderr when invoking the CLI.

```json
{
  "error": "VersionMismatchError",
  "message": "Graph version mismatch: expected 3, got 2",
  "recovery": "Re-read the current graph_0.json version before responding"
}
```

## Test Impact

After modifying files, determine which tests to run:

```bash
codegraph test-impact --nodes "src/auth.py::validate_token" --json
codegraph test-impact --from-delta --json
```

Returns a list of test files and functions affected by the change.

## Best Practices for Agents

1. Use the documented JSON option when parsing output.
2. Check `codegraph status` before starting work.
3. Run `codegraph validate` after making changes.
4. Use `codegraph explain` to understand unfamiliar code.
5. Respect layer boundaries — don't modify layer 0/1/2 code.
6. Apply intents to document what you changed and why.
7. Use `codegraph delta` to verify your changes had the intended effect.
