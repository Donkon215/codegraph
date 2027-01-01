# Graphify-assisted move planning

An existing [Graphify](https://github.com/Graphify-Labs/graphify) installation can propose communities for CodeGraph to use when evaluating Python function moves. Generate both graphs on the same revision:

```sh
codegraph build
graphify update .
codegraph arch-search --graphify --max-candidates 5 --json --save
```

The planner reads `graphify-out/graph.json` by default. Use `--graphify-file PATH` for a saved export. The command prints alternatives and can save them to `.codegraph/planning/graphify_search.json`. It uses Graphify communities and corroborating CodeGraph calls to compare independent moves against the same baseline. Each candidate shows callers, nearby tests, and predicted changes to cross-file calls, module dependencies, and cycles. Candidates that introduce a cycle or increase those metrics are filtered out.

Review each proposed move for imports, globals, decorators, public re-exports, dynamic references and project rules. After making one candidate change, run the affected tests and rebuild both graphs to verify the prediction. The planner reports `REVIEW` for a candidate because these checks still require evidence from the edited code.

## Verified move in CodeGraph

On CodeGraph commit `66ebc7b`, Graphify 0.9.67 and CodeGraph proposed moving
`save_report` from `codegraph/architecture_metrics.py` to `codegraph/build_quality.py`.
The evidence was two calls from `save_report` to functions in `build_quality.py`.
The plan identified `tests/test_architecture_metrics.py` and `tests/test_build_quality.py`.

In a disposable copy, the function and its report-path constant were moved together.
The old module re-exported the function to preserve its existing import path.
Both test files passed, with 33 tests total. After rebuilding CodeGraph and Graphify,
the observed static production-call counts matched the forecast.

| Metric | Before | Predicted | Rebuilt |
|---|---:|---:|---:|
| Cross-file calls | 1,204 | 1,202 | 1,202 |
| Directed module dependencies | 426 | 425 | 425 |
| Modules in cycles | 4 | 4 | 4 |
