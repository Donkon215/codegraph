# Graphify-assisted move planning

An existing [Graphify](https://github.com/Graphify-Labs/graphify) installation can propose communities for CodeGraph to use when evaluating Python function moves. Generate both graphs on the same revision:

```sh
codegraph build
graphify update .
codegraph arch-search --graphify --max-candidates 5 --json --save
```

The planner reads `graphify-out/graph.json` by default. Use `--graphify-file PATH` for a saved export. The command prints alternatives and can save them to `.codegraph/planning/graphify_search.json`. It uses Graphify communities and corroborating CodeGraph calls to compare independent moves against the same baseline. Each candidate shows callers, nearby tests, and predicted changes to cross-file calls, module dependencies, and cycles. Candidates that introduce a cycle or increase those metrics are filtered out.

Review each proposed move for imports, globals, decorators, public re-exports, dynamic references and project rules. After making one candidate change, run the affected tests and rebuild both graphs to verify the prediction. The planner reports `REVIEW` for a candidate because these checks still require evidence from the edited code.

## Verify a selected move

This workflow requires a build and search from this checkout. Rebuild both graphs and save a fresh search after edits, including uncommitted changes. Reports from v1.1.0 lack the Python snapshot required for verification.

1. Read the saved candidates and select by **one-based** position. Pass `--candidate` more than once to simulate moves together. CodeGraph recomputes both ends of each call together. Adding up single-move scores would double-count calls between selected functions.
2. Start with a forecast and inspect the proposed source diff. The original project, Git state and saved graphs stay in place.

```sh
codegraph arch-simulate --plan .codegraph/planning/graphify_search.json --candidate 1
codegraph arch-simulate --plan .codegraph/planning/graphify_search.json --candidate 1 --verify-source
```

3. **Only for a trusted project**, opt into running the affected pytest files and optionally mypy on the changed modules. Each flag implies source verification. Use an environment with the project dependencies and the requested tools installed.

```sh
codegraph arch-simulate --plan .codegraph/planning/graphify_search.json --candidate 1 --run-tests --type-check --timeout 120 --json
```

The [labels example](../examples/labels/README.md) exercises the whole flow, including a regression where the metrics match but a public import breaks.

### What is checked

- **Forecast.** The saved selection identifies functions and destinations. CodeGraph checks the Python snapshot, Git revision when available, baseline metrics, paths, and resolved call evidence. It recalculates static production calls, directed file pairs connected by calls, and modules in cycles. Imports are counted separately. A remaining import can still couple two modules even when no calls cross the boundary.
- **Source.** CodeGraph creates two temporary copies, rebuilds the baseline and edits the second copy. It moves ordinary undecorated top-level Python functions, redirects direct imports in production code and imports required globals from the original module. It checks for name conflicts, obvious new import cycles and compilation errors. It leaves tests unchanged. Decorators, wildcard imports, qualified references, package initializers and ambiguous bindings can require manual review. The supported layout uses module names relative to the project root.
- **Reconciliation.** CodeGraph rebuilds the edited copy, checks the moved definitions and every expected static production call, then compares the three counts. It checks new call cycles, configured required and forbidden call rules and newly dangling rules. Look at `source.diff`, `source.retained_imports`, `reconciliation`, `review` and `matches`. This is separate from edge plans and `--save-prediction`.
- **Execution.** Both copies run the same indexed test files. Reports include case identities, outcomes and hashes of reported stdout and stderr. Different output can reflect nondeterminism and needs review. Mypy runs only with `--type-check`. Timeouts apply separately to each subprocess.

### How to use the verdict

| Verdict | Evidence |
|---|---|
| `ACCEPT` | The combined move improves the tracked metrics without regressions. The source rebuild matches, every move has linked tests, those tests pass with matching evidence, and requested checks pass. |
| `REVIEW` | Evidence is incomplete, ambiguous or differs. Examples include a forecast without tests, a failed baseline, unlinked or skipped tests, timeouts and output differences. |
| `REJECT` | A new call cycle, blocking policy finding or regression in a previously passing check was detected. |

An invalid selection or stale input is a CLI error. For valid requests, check the JSON verdict even when the process exits successfully. No verdict applies the diff. Review changes to public imports, dynamic calls and behavior beyond the tests before applying anything.

### Execution boundary

Temporary directories separate the files used by the two runs. **Tests and type-checker plugins execute with your operating system permissions.** They can access the network and files outside the copies. Use a disposable VM or container for untrusted code. The verifier copies discovered source files and selected Python, pytest, mypy and CodeGraph configuration, including suggested call rules. It omits Git history, virtual environments, arbitrary assets and existing indexes. It clears inherited Python paths and disables pytest plugin autoload. Projects depending on other files, plugins or external services may need manual verification. Treat the returned diff and diagnostic output as project data.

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
