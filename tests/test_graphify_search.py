"""Regression tests for Graphify planning without an installed Graphify or network."""

import json
from copy import deepcopy

import pytest
from click.testing import CliRunner

from codegraph import graphify_search as search
from codegraph.architecture_graph import ArchitectureGraph
from codegraph.cli import architecture as cli


def fixture():
    functions = [
        ("a.py", "caller"),
        ("b.py", "helper"),
        ("a.py", "other"),
        ("tests/test_api.py", "test_helper"),
    ]
    ids = [f"{path}::{name}" for path, name in functions]
    graph = ArchitectureGraph(
        nodes=[
            {"id": ids[i], "file": path, "type": "function", "line": i + 1}
            for i, (path, _) in enumerate(functions)
        ],
        edges=[
            {"source": ids[i], "target": ids[j], "confidence": "static", "edge_type": "call"}
            for i, j in [(0, 1), (1, 2), (3, 1)]
        ],
    )
    export = {
        "nodes": [
            {
                "id": str(i),
                "label": name + "()",
                "source_file": path,
                "source_location": f"L{i + 1}",
                "community": 0,
            }
            for i, (path, name) in enumerate(functions)
        ],
        "links": [{"source": "1", "target": "0", "relation": "calls", "confidence": "EXTRACTED"}],
    }
    return graph, export


def run(root, graph, export, limit=5):
    return search.plan_moves(graph, export["nodes"], export["links"], root, limit)


def test_rank_moves_preserves_graph_and_excludes_test_edges(tmp_path):
    graph, data = fixture()
    original = deepcopy(graph)
    result = run(tmp_path, graph, data, limit=1)
    assert graph == original
    assert result["simulated"] == 2
    assert result["improving"] == 2
    assert len(result["candidates"]) == 1
    best = result["candidates"][0]
    assert best["node"] == "b.py::helper"
    assert best["to"] == "a.py"
    assert best["delta"] == {
        "cyclic_modules": -2,
        "cross_file_calls": -2,
        "module_dependencies": -2,
    }
    assert best["direct_test_files"] == ["tests/test_api.py"]
    assert best["callers"] == ["a.py::caller"]
    data["nodes"].reverse()
    assert run(tmp_path, graph, data, limit=1) == result


@pytest.mark.parametrize(
    "key,value",
    [
        ("community", 1),
        ("source_location", "L99"),
        ("source_file", "wrong.py"),
        ("label", "other()"),
        ("_origin", "semantic"),
        ("file_type", "doc"),
    ],
)
def test_unconfirmed_mapping_does_not_generate_moves(tmp_path, key, value):
    graph, data = fixture()
    data["nodes"][0][key] = value
    assert run(tmp_path, graph, data)["simulated"] == 0


def test_requires_real_evidence(tmp_path):
    graph, data = fixture()
    assert (
        search.plan_moves(graph, data["nodes"], data["links"], tmp_path, 3, True)["simulated"] == 0
    )
    data["links"][0]["confidence"] = "INFERRED"
    assert run(tmp_path, graph, data)["simulated"] == 0
    data["links"][0]["confidence"] = "EXTRACTED"
    data["nodes"].append(dict(data["nodes"][0], id="alias"))
    assert run(tmp_path, graph, data)["simulated"] == 0


def test_new_cycle_rejected_even_when_old_cycle_is_larger(tmp_path):
    # Originally a -> b -> c -> a and d -> a. Moving helper b -> d
    # breaks the old cycle but creates a new a <-> d cycle.
    graph, data = fixture()
    graph.nodes[0]["type"] = "method"
    graph.nodes[2]["file"] = "c.py"
    graph.nodes[2]["id"] = "c.py::other"
    graph.edges[1]["target"] = "c.py::other"
    graph.nodes.append({"id": "d.py::peer", "file": "d.py", "line": 1, "type": "method"})
    data["nodes"].append(
        {
            "id": "4",
            "source_file": "d.py",
            "source_location": "L1",
            "community": 0,
            "label": "peer()",
        }
    )
    data["links"][0].update(source="1", target="4")
    for a, b in [
        ("c.py::other", "a.py::caller"),
        ("d.py::peer", "a.py::caller"),
        ("d.py::peer", "b.py::helper"),
    ]:
        graph.edges.append({"source": a, "target": b, "edge_type": "call", "confidence": "static"})
    # c -> a and b -> c would keep c in the new cycle. Use a second
    # b function for b -> c so the moved helper has no outgoing c call.
    graph.nodes.append({"id": "b.py::stay", "file": "b.py", "line": 5, "type": "function"})
    graph.edges[1]["source"] = "b.py::stay"
    result = run(tmp_path, graph, data)
    assert result["baseline"]["cyclic_modules"] == 3
    assert result["rejected"] == {"new_cycle": 1}
    assert result["candidates"] == []


def test_cli_handles_custom_file_and_only_saves_when_requested(tmp_path, monkeypatch):
    graph, data = fixture()
    data["edges"] = data.pop("links")
    path = tmp_path / "custom.json"
    path.write_text(json.dumps(data), encoding="utf8")
    monkeypatch.setattr(cli, "find_project_root", lambda: tmp_path)
    monkeypatch.setattr(ArchitectureGraph, "load", lambda root: graph)
    monkeypatch.setattr(search, "get_current_commit", lambda root: None)
    args = ["--graphify-file", str(path), "--json"]
    runner = CliRunner()
    result = runner.invoke(cli.arch_search_cmd, args)
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["simulated"] == 2
    saved = tmp_path / ".codegraph/planning/graphify_search.json"
    assert not saved.exists()
    result = runner.invoke(cli.arch_search_cmd, args + ["--save"])
    assert result.exit_code == 0, result.output
    assert json.loads(saved.read_text(encoding="utf8")) == report


def test_invalid_or_stale_exports_fail_closed(tmp_path):
    path = tmp_path / "graph.json"
    with pytest.raises(ValueError, match="graphify update"):
        search._read_graph(path, None)
    path.write_text('{"nodes":[]}', encoding="utf8")
    with pytest.raises(ValueError, match="arrays"):
        search._read_graph(path, None)
    path.write_text('{"nodes":[],"edges":[],"built_at_commit":"old"}', encoding="utf8")
    with pytest.raises(ValueError, match="HEAD"):
        search._read_graph(path, "current")
