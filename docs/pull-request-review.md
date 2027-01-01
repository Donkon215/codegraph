# Architecture checks on pull requests

Add this as `.github/workflows/architecture-review.yml` in your Python repository. The workflow installs the wheel from the CodeGraph 1.1.0 GitHub release and checks its SHA-256.

```yaml
name: Architecture review

on: pull_request

permissions:
  contents: read

jobs:
  codegraph:
    uses: Donkon215/codegraph/.github/workflows/architecture-review.yml@v1.1.0
```

The workflow builds the PR base SHA and proposed merge in separate directories using the same installed CodeGraph release. It attaches the full JSON report, and the Actions job summary shows:

- Newly cyclic groups of resolved calls, with exact source and target IDs and newly introduced edges marked.
- New violations of configured `required_call` and `forbidden_call` rules, with their rule IDs, source and target.
- Suggested tests from the base and proposed graphs, including the changed symbols that triggered each suggestion. Only tests present in the proposed graph are listed.

Add a call boundary at your repository root, replacing the two symbol IDs with ones from your graph:

```sh
codegraph suggest add --type forbidden_call --source "src/views.py::render" --target "src/db.py::query" --reason "Views call the service layer"
git add -f .codegraph/workflow/suggested_workflow.json
```

Commit the rule file so GitHub Actions can build with it. You can start with reporting and add `fail-on-findings: true` under the reusable workflow job's `with:` to fail on new call cycles and error-level call rules. Test suggestions remain advisory. Check the scope of the configured rules and run your normal test suite.

## Review two checkouts locally

Run `codegraph build` in both checkouts, then run this from the proposed checkout:

```sh
codegraph pr-review --base /path/to/base-checkout
codegraph pr-review --base /path/to/base-checkout --json
codegraph pr-review --base /path/to/base-checkout --json-file review.json
```

The report compares the built artifacts. Rebuild after editing either checkout to review those edits.
