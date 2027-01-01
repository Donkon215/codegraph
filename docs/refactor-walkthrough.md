# Preview and verify a refactor

These commands use the bundled example. Install CodeGraph using the [getting started guide](getting-started.md), then enter `examples/trading` and run `codegraph build`.

## Catch a recursive call before editing

```sh
codegraph query "callers('src/signal.py::generate_signal')"
codegraph arch-simulate --plan plans/reject-cycle.json
```

The pipeline already calls the signal generator. The plan adds the opposite call, from `src/signal.py::generate_signal` to `src/pipeline.py::run_pipeline`. The simulator returns `REJECT` and shows the cycle evidence. The checks listed immediately after the verdict name the full architecture graph or the selected partition and the full function index. A skipped check includes its reason.

## Remove a redundant fetch and verify the prediction

The sample's `run_pipeline` fetches data directly and discards it. `generate_signal` still fetches its own data through a separate call. Save a prediction for removing the unused call:

```sh
codegraph arch-simulate --plan plans/remove-redundant-fetch.json --save-prediction
```

In `src/pipeline.py`, remove the unused `from src.data import fetch_data` import and the `data = fetch_data(symbol)` line. Run the sample tests with pytest installed in your environment, rebuild, and reconcile:

```sh
python -m pytest -q
codegraph build
codegraph arch-reconcile --json
```

The reconciliation reports `"matches": true`. It compares node IDs, typed edges, and constraints. The test run separately checks behavior covered by the sample tests.

[CodeGraph's self-review](dogfooding.md#verified-example) follows the same pattern on its predicted-graph writer.
