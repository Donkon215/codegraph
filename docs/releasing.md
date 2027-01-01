# Release CodeGraph 1.1.0

1. Merge the release changes after CI passes. Confirm that `1.1.0` is the version in `codegraph/__init__.py` and use the matching `v1.1.0` GitHub release tag.
2. If this is the first PyPI release, configure a pending Trusted Publisher for `codegraph-architecture`, owner `Donkon215`, repository `codegraph`, workflow `publish.yml`, and GitHub environment `pypi`. Restrict that environment to release tags. [PyPI setup](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
3. Use the 1.1.0 section of the [changelog](../CHANGELOG.md) for the GitHub release notes. Publishing the GitHub release starts the build, Linux and Windows wheel smoke tests, and PyPI publication.
4. Verify the PyPI install and the reusable GitHub Actions workflow from a fresh Python repo. After successful publication, put the PyPI install command in the quickstart and remove the publication qualifiers in the docs.

## GitHub repository metadata

Set the repo description to **Local architecture checks and refactor previews for Python.** Add the topics `python`, `static-analysis`, `software-architecture`, `call-graph`, `refactoring`, and `developer-tools`. Link the repository website field to the documentation if you publish a documentation site.

## Launch post draft

**CodeGraph 1.1.0 previews the impact of a Python refactor before you edit.** In the demo, we follow two callers, reject a proposed recursive call, and verify that removing a redundant fetch produces the predicted graph. The same checks can report new call cycles, policy violations, and suggested tests on GitHub pull requests. The project runs locally and includes a small example you can try in about a minute.

[Repository and demo](https://github.com/Donkon215/codegraph) · [Release notes](https://github.com/Donkon215/codegraph/releases/tag/v1.1.0)

After sharing the release, compare weekly stars with GitHub's unique visitors, clones, and referring sites. GitHub's traffic view covers a rolling 14-day window.
