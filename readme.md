# CodeGraph

**Preview the impact of a Python refactor before you edit.** CodeGraph builds a local call graph, checks proposed changes against it, and shows the affected code and tests. It works from the terminal and gives coding agents the same evidence in JSON.

[![CI](https://github.com/Donkon215/codegraph/actions/workflows/ci.yml/badge.svg)](https://github.com/Donkon215/codegraph/actions/workflows/ci.yml)
[MIT license](LICENSE) · [Documentation](docs/index.md) · [Pull request checks](docs/pull-request-review.md)

![CodeGraph builds a Python example, finds two callers, and rejects a proposed edge that creates a cycle](assets/refactor-demo.gif)

## Try it in 60 seconds

From a terminal with Python 3.9 or later:

```sh
git clone https://github.com/Donkon215/codegraph.git
cd codegraph
python -m pip install .
cd examples/trading
codegraph build
codegraph query "callers('src/signal.py::generate_signal')"
```

```text
src/pipeline.py::run_pipeline
src/trade.py::execute_order
```

Run `codegraph arch-simulate --plan plans/reject-cycle.json` to see why calling the pipeline from the signal generator would create a cycle. Run `codegraph viewer --output architecture.html` to explore the built graph in a browser. The [worked example](examples/trading/README.md) also walks through saving a prediction and checking it after the edit.

The release distribution is named `codegraph-architecture`. After it is published, install it with `python -m pip install codegraph-architecture`. The executable is `codegraph`.

## Use it on your repo

| Goal | Command |
|---|---|
| Find callers or trace a path | `codegraph query "callers('src/service.py::handle')"` |
| See which indexed tests reach a symbol | `codegraph test-impact --nodes "src/service.py::handle"` |
| Try a Graphify move in a temporary copy | [Check a source diff, rebuild and run affected tests](examples/labels/README.md) |
| Preview an edge-level change and save the predicted graph | `codegraph arch-simulate --plan plan.json --save-prediction` |
| Compare the prediction with a rebuild | `codegraph build` then `codegraph arch-reconcile` |
| Check a PR for new cycles and call-rule violations | [Add the GitHub Actions workflow](docs/pull-request-review.md) |

The static workflow runs locally without an API key. A simulation describes the graph and checks it covered. Dynamic dispatch and test paths that the index could not resolve require separate review. See [graph and evidence concepts](docs/concepts.md) and [simulation coverage](docs/architecture-change.md).

CodeGraph used this workflow on [its own predicted-graph writer](docs/dogfooding.md#verified-example). After the edit and test run, the rebuilt graph had the same node IDs, typed edges, and constraints as the prediction.

## Docs and contributions

- [Getting started](docs/getting-started.md) · [CLI reference](docs/cli-reference.md) · [Agent integration](docs/agent-integration.md)
- [Graphify-assisted move planning](docs/graphify.md) · [Benchmark methodology](docs/benchmarks.md)
- [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

If CodeGraph helps you review a change, star the repo to follow its releases.
