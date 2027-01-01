"""Exercise the CLI through real builds, disposable edits and opt-in test runs."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from codegraph import move_verification as verification
from codegraph.cli import main
from codegraph.move_source import UnsupportedMoveError, rewrite_copy

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "labels"
REPORT = ".codegraph/planning/graphify_search.json"
PREVIEW = ["arch-simulate", "--plan", REPORT, "--candidate", "1", "--json"]


def cli(*args, fail=False):
    result = CliRunner().invoke(main, list(args))
    assert (result.exit_code != 0) == fail, (result.output, result.exception)
    return result.output


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project"
    shutil.copytree(EXAMPLE, root)
    monkeypatch.chdir(root)
    # Use a deterministic Graphify export, with real Python sources and CodeGraph indexes.
    nodes = []
    for filename, name in [
        ("cleanups.py", "clean"),
        ("labels.py", "title"),
        ("labels.py", "caption"),
        ("labels.py", "tag"),
    ]:
        lines = (root / filename).read_text().splitlines()
        i = next(i for i, line in enumerate(lines, 1) if line.startswith(f"def {name}("))
        nodes.append(
            {
                "id": name,
                "source_file": filename,
                "label": name,
                "source_location": f"L{i}",
                "community": 1,
            }
        )
    links = [
        {"source": n["id"], "target": "clean", "relation": "calls", "confidence": "EXTRACTED"}
        for n in nodes[1:]
    ]
    (root / "export.json").write_text(json.dumps({"nodes": nodes, "links": links}))
    return root


def search():
    cli("build")
    return json.loads(cli("arch-search", "--graphify-file", "export.json", "--json", "--save"))


def tree(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_forecast_is_joint_and_recomputed(project):
    report = search()
    assert report["simulated"] == 4
    report["candidates"][0]["after"]["module_dependencies"] = 100
    Path(REPORT).write_text(json.dumps(report))
    single = json.loads(cli(*PREVIEW))
    assert single["after"]["module_dependencies"] == 0
    assert single["verdict"] == "REVIEW"
    assert single["source"]["status"] == "not_requested"
    # Moving clean and caption in opposite directions keeps one cross-file call.
    joint = json.loads(cli(*PREVIEW, "--candidate", "2"))
    assert joint["after"] == {"module_dependencies": 1, "cross_file_calls": 1, "cyclic_modules": 0}
    assert joint["added_dependencies"] == [["cleanups.py", "labels.py"]]
    assert joint["removed_dependencies"] == [["labels.py", "cleanups.py"]]
    assert "cross_file_calls: 3 -> 0" in cli(*PREVIEW[:-1])


def test_invalid_stale_and_conflicting_inputs(project):
    report = search()
    assert "--candidate" in cli("arch-simulate", REPORT, fail=True)
    assert "outside" in cli(*PREVIEW, "--candidate", "6", fail=True)
    assert "Conflicting" in cli(*PREVIEW, "--candidate", "1", fail=True)
    assert "do not apply" in cli(*PREVIEW, "--save-prediction", fail=True)
    assert "require" in cli("arch-simulate", "billing", "--run-tests", fail=True)
    Path("edge.json").write_text("[]")
    assert "require" in cli("arch-simulate", "edge.json", "--candidate", "1", fail=True)
    report["candidates"][0]["to"] = "../other.py"
    Path(REPORT).write_text(json.dumps(report))
    assert "Invalid" in cli(*PREVIEW, "--run-tests", fail=True)
    search()
    path = project / "cleanups.py"
    path.write_text(path.read_text().replace('"@"', '"$"'))
    assert "changed since build" in cli(*PREVIEW, fail=True)
    assert "changed since build" in cli("arch-search", "--graphify-file", "export.json", fail=True)
    cli("build")
    assert "Stale" in cli(*PREVIEW, fail=True)


def test_verified_move_preserves_global_and_originals(project, monkeypatch):
    search()
    before = tree(project)
    temp_dirs = []
    original = verification._build

    def capture(root, timeout):
        temp_dirs.append(root)
        return original(root, timeout)

    monkeypatch.setattr(verification, "_build", capture)
    result = json.loads(cli(*PREVIEW, "--run-tests"))
    assert result["verdict"] == "ACCEPT", result
    assert result["matches"] and result["observed"] == result["after"]
    assert "+from cleanups import PREFIX" in result["source"]["diff"]
    assert result["source"]["retained_imports"] == [["labels", "cleanups"]]
    assert result["tests"]["files"] == ["tests/test_labels.py"]
    assert result["tests"]["before"] == result["tests"]["after"]
    assert result["tests"]["before"]["cases"][0]["outcome"] == "passed"
    assert len(temp_dirs) == 2 and not any(p.exists() for p in temp_dirs)
    assert tree(project) == before


def test_breaking_old_public_import_rejects_even_if_graph_matches(project):
    test = project / "tests/test_labels.py"
    test.write_text(
        test.read_text() + "\n\ndef test_public_api():\n"
        '    from cleanups import clean\n    assert clean("a") == "@a"\n'
    )
    search()
    before = tree(project)
    result = json.loads(cli(*PREVIEW, "--run-tests"))
    assert result["matches"], result
    assert result["tests"]["status"] == "regression"
    assert result["tests"]["before"]["status"] == "passed"
    assert result["tests"]["after"]["status"] == "failed"
    assert result["verdict"] == "REJECT"
    assert tree(project) == before


def test_static_preview_skips_pytest_and_checks_call_rules(project, monkeypatch):
    search()
    cli(
        "suggest",
        "add",
        "--type",
        "forbidden_call",
        "--source",
        "labels.py::title",
        "--target",
        "labels.py::clean",
        "--reason",
        "No direct title to clean calls",
    )
    monkeypatch.setattr(verification, "_pytest", lambda *args: pytest.fail("executed tests"))
    result = json.loads(cli(*PREVIEW, "--verify-source"))
    assert result["tests"]["status"] == "not_requested"
    assert result["verdict"] == "REJECT", result
    assert result["review"]["new_policy_violations"][0]["target"] == "labels.py::clean"


def test_no_linked_tests_cannot_accept(project):
    (project / "tests/test_labels.py").write_text("def test_unrelated():\n    pass\n")
    search()
    result = json.loads(cli(*PREVIEW, "--run-tests"))
    assert result["matches"]
    assert result["tests"]["status"] == "no_linked_tests"
    assert result["verdict"] == "REVIEW"


def test_changed_output_requires_review_even_on_passing_assertions(project):
    test = project / "tests/test_labels.py"
    test.write_text(test.read_text() + "\n    print(title.__globals__['clean'].__module__)\n")
    search()
    result = json.loads(cli(*PREVIEW, "--run-tests"))
    assert result["tests"]["before"]["status"] == result["tests"]["after"]["status"] == "passed"
    assert result["verdict"] == "REVIEW"
    assert any("outputs changed" in reason for reason in result["reasons"])


def test_rebuild_failure_keeps_original_and_cleans_up(project, monkeypatch):
    search()
    before = tree(project)
    roots = []

    def timeout(root, args, seconds):
        roots.append(root)
        assert seconds == 2
        return {"status": "timeout"}

    monkeypatch.setattr(verification, "_run", timeout)
    result = json.loads(cli(*PREVIEW, "--run-tests", "--timeout", "2"))
    assert result["verdict"] == "REVIEW"
    assert result["source"]["status"] == "incomplete"
    assert "timeout" in result["reasons"][0]
    assert len(roots) == 1 and not roots[0].exists()
    assert tree(project) == before


def test_prediction_compares_actual_edges_even_when_totals_match(project, monkeypatch):
    search()
    run_build = verification._build

    def wrong_edge(root, timeout):
        graph = run_build(root, timeout)
        if root.name == "head":
            edge = next(
                e
                for e in graph.edges
                if e["source"] == "labels.py::title" and e["target"] == "labels.py::clean"
            )
            edge["target"] = "labels.py::tag"
        return graph

    monkeypatch.setattr(verification, "_build", wrong_edge)
    result = json.loads(cli(*PREVIEW, "--run-tests"))
    assert result["after"] == result["observed"]
    assert not result["matches"] and result["verdict"] == "REVIEW"
    assert result["reconciliation"]["missing_calls"] == [["labels.py::title", "labels.py::clean"]]


def test_multiple_callers_can_move_together(project):
    search()
    result = json.loads(
        cli(
            "arch-simulate",
            REPORT,
            "--candidate",
            "2",
            "--candidate",
            "3",
            "--verify-source",
            "--json",
        )
    )
    assert result.get("matches"), result["reasons"]
    assert result["observed"]["cross_file_calls"] == 1
    assert result["tests"]["status"] == "not_requested"
    assert result["verdict"] == "REVIEW"


@pytest.mark.parametrize(
    ("source", "dest", "reason"),
    [
        ("@decorator\ndef f(x): return x", "", "undecorated"),
        ("def f(x): return MISSING+x", "", "Unresolved global"),
        ("def f(x): return x", "f = 10", "already binds"),
        ("PREFIX = 1\ndef f(x): return PREFIX+x", "PREFIX = 42", "conflicting binding"),
        ("PREFIX = 1\ndef f(x): return PREFIX+x\ndef g(): return f(1)", "", "import cycle"),
        ("def f(x): return x", "import a", "qualified references"),
        ("def f(x): return globals()", "", "context-dependent"),
    ],
)
def test_unsupported_rewrites_do_not_touch_source(tmp_path, source, dest, reason):
    (tmp_path / "a.py").write_text(source + "\n")
    (tmp_path / "b.py").write_text("from a import f\n" + dest + "\n")
    before = tree(tmp_path)
    with pytest.raises(UnsupportedMoveError, match=reason):
        rewrite_copy(tmp_path, {"a.py::f": "b.py"})
    assert tree(tmp_path) == before


def test_dotted_modules_direct_callers_and_aliases(tmp_path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "a.py").write_text("def f(): return 1\n\ndef start(): return f()\n")
    (pkg / "b.py").write_text("from .a import f\n\ndef call(): return f()\n")
    (pkg / "c.py").write_text("from pkg.a import f as alias, start\n")
    report = rewrite_copy(tmp_path, {"pkg/a.py::f": "pkg/b.py"})
    assert report["status"] == "passed"
    assert "from pkg.b import f as alias" in (pkg / "c.py").read_text()
    assert "from pkg.b import f" in (pkg / "a.py").read_text()
    assert "from pkg.a import start" in (pkg / "c.py").read_text()


@pytest.mark.parametrize(
    ("before", "after", "verdict"),
    [
        ("failed", "failed", "REVIEW"),
        ("passed", "timeout", "REVIEW"),
        ("passed", "incomplete", "REVIEW"),
        ("passed", "failed", "REJECT"),
    ],
)
def test_checks_require_comparable_evidence(before, after, verdict):
    report = {"reasons": [], "verdict": "REVIEW"}
    verification._compare_runs(
        report, "type_check", {"status": before}, {"status": after, "exit": 1}
    )
    assert report["verdict"] == verdict
    assert report["reasons"]
