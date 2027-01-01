# Release CodeGraph 1.1.0

1. Merge the release changes after CI passes. Confirm that `1.1.0` is the version in `codegraph/__init__.py` and use the matching `v1.1.0` GitHub release tag.
2. Build the distributions with `python -m build` in a clean checkout. To reproduce the 1.1.0 wheel, use Python 3.12.2 on Windows, setuptools 82.0.0, wheel 0.46.3, `SOURCE_DATE_EPOCH=1798761600` and `python -m build --no-isolation` on a Git archive. Run `python -m twine check --strict dist/*`, install the wheel in a fresh environment and run `python scripts/smoke_wheel.py`. Check that the wheel name and SHA-256 match the installer in the reusable architecture review workflow.
3. Use the 1.1.0 section of the [changelog](../CHANGELOG.md) for the GitHub release notes. Attach the validated wheel, source distribution and checksums. Verify the public wheel URL from a fresh environment.

## Optional PyPI publication

1. Configure a Trusted Publisher for `codegraph-architecture`, owner `Donkon215`, repository `codegraph`, workflow `publish.yml`, and GitHub environment `pypi`. Restrict that environment to release tags. [PyPI setup](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
2. When ready to publish to PyPI, run `gh workflow run publish.yml --ref v1.1.0`. The manual workflow checks the tag against the package version, builds the distributions and runs Linux and Windows wheel smoke tests before publishing.
3. Verify the PyPI install. After successful publication, put the PyPI install command in the quickstart and remove the publication qualifiers in the docs.

## GitHub repository metadata

Set the repo description to **Local architecture checks and refactor previews for Python.** Add the topics `python`, `static-analysis`, `software-architecture`, `call-graph`, `refactoring`, and `developer-tools`. Link the repository website field to the documentation if you publish a documentation site.

## Launch post draft

**CodeGraph 1.1.0 previews the impact of a Python refactor before you edit.** In the demo, we follow two callers, reject a proposed recursive call, and verify that removing a redundant fetch produces the predicted graph. The same checks can report new call cycles, policy violations, and suggested tests on GitHub pull requests. The project runs locally and includes a small example you can try in about a minute.

[Repository and demo](https://github.com/Donkon215/codegraph) · [Release notes](https://github.com/Donkon215/codegraph/releases/tag/v1.1.0)

After sharing the release, compare weekly stars with GitHub's unique visitors, clones, and referring sites. GitHub's traffic view covers a rolling 14-day window.
