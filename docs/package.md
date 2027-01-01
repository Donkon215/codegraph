# CodeGraph

Preview the impact of a Python refactor before you edit. CodeGraph builds a local call graph,
helps you find affected code and tests, and checks proposed changes against the graph.

```sh
python -m pip install codegraph-architecture
codegraph version
```

From the root of a Python project:

```sh
codegraph build
codegraph query "callers('src/service.py::handle')"
```

Replace the example symbol with one from your own code. For a ready-made demo, open
the [repository quickstart](https://github.com/Donkon215/codegraph#try-it-in-60-seconds)
or the [worked refactor](https://github.com/Donkon215/codegraph/blob/main/docs/refactor-walkthrough.md).
See the [PR review setup](https://github.com/Donkon215/codegraph/blob/main/docs/pull-request-review.md)
to check new call cycles and rules in GitHub Actions.
