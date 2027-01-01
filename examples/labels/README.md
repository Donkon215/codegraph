# Try a function move without editing your checkout

Install this branch from the repository root with `python -m pip install -e ".[dev]"`. Use a separate [Graphify installation](https://github.com/Graphify-Labs/graphify) on PATH. The example was tested with Graphify 0.9.67.

```sh
cd examples/labels
codegraph build
graphify update .
codegraph arch-search --graphify --save
```

Look for `cleanups.py::clean -> labels.py`. Use its one-based number below. With the example's four functions this was candidate 1. If your Graphify version groups them differently, inspect the search results first.

```sh
codegraph arch-simulate --plan .codegraph/planning/graphify_search.json --candidate 1 --verify-source
```

The preview imports `PREFIX` so the moved function can still prefix each label with `@`. The three calls from `title`, `caption` and `tag` become local. One import from `cleanups` remains. The verdict is `REVIEW` until there is behavioral evidence.

Run this only in a trusted project. A temporary copy does not isolate code execution from your computer.

```sh
codegraph arch-simulate --plan .codegraph/planning/graphify_search.json --candidate 1 --run-tests --type-check --json
```

Expect `ACCEPT`, `matches: true`, and successful before and after results in both `tests` and `type_check`. The source files stay unchanged.

## Reproduce a rejection

From the repository root, this regression test copies this example, adds a test of the public import `from cleanups import clean`, and runs both copies. The move breaks the import. The graph still matches the forecast, but the verdict becomes `REJECT`.

```sh
python -m pytest tests/test_move_simulation.py -k breaking_old_public_import -q
```

See [verification and its limits](../../docs/graphify.md#verify-a-selected-move) for the full contract.
