# Getting started

CodeGraph targets Python projects. Install it in an activated virtual environment with Python 3.9 or later.

```sh
git clone https://github.com/Donkon215/codegraph.git
cd codegraph
python -m pip install .
```

The PyPI distribution for the release is `codegraph-architecture`. Once published, it can be installed with `python -m pip install codegraph-architecture`. Use `codegraph version` to verify which CLI is installed.

## Explore the bundled example

From the checkout root, run:

```sh
cd examples/trading
codegraph build
codegraph query "callers('src/signal.py::generate_signal')"
codegraph test-impact --nodes "src/signal.py::generate_signal"
codegraph viewer --output architecture.html
```

The caller query prints `src/pipeline.py::run_pipeline` and `src/trade.py::execute_order`. Open `architecture.html` in your browser to inspect the graph. The [refactor walkthrough](refactor-walkthrough.md) uses the same sample to demonstrate a rejected plan and a prediction that matches the rebuild.

## Explore your own project

Run `codegraph build` from your project root. Use `codegraph status` for a snapshot and `codegraph explain "src/service.py::handle"` to inspect a known symbol. After a source edit, `codegraph delta` updates the graph and index. Use `codegraph index check` to verify the stored index.

```text
.codegraph/
  graphs/graph0.json               Extracted Python structure
  graphs/graph1.json               Intent metadata
  workflow/workflow.json          Calls and other workflow relationships
  workflow/suggested_workflow.json  Optional project rules
  index/codegraph.db               Rebuildable SQLite query index
```

Generated artifacts can stay local. If you share architecture rules through version control, commit the policy file deliberately. See [configuration](configuration.md), [the CLI reference](cli-reference.md), and [PR review](pull-request-review.md) for the next steps.
