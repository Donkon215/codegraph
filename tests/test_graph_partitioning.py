from __future__ import annotations

import pytest

from codegraph.architecture_graph import ArchitectureGraph
from codegraph.graph_partitioning import build_partitions, load_partitions, save_partitions
from codegraph.models.graph0 import Graph0, Graph0Node
from codegraph.models.graph1 import Graph1
from codegraph.models.workflow import Workflow, WorkflowEdge


def _graph() -> ArchitectureGraph:
    g0 = Graph0(
        nodes=[
            Graph0Node(
                id="payment.py::PaymentService",
                body_hash="1",
                file="payment.py",
                type="class",
                line=1,
            ),
            Graph0Node(
                id="payment.py::PaymentRepo", body_hash="2", file="payment.py", type="class", line=2
            ),
            Graph0Node(
                id="order.py::OrderService", body_hash="3", file="order.py", type="class", line=1
            ),
            Graph0Node(
                id="order.py::OrderRepo", body_hash="4", file="order.py", type="class", line=2
            ),
        ]
    )
    wf = Workflow(
        edges=[
            WorkflowEdge(
                source="payment.py::PaymentService",
                target="payment.py::PaymentRepo",
                edge_type="call",
            ),
            WorkflowEdge(
                source="order.py::OrderService", target="order.py::OrderRepo", edge_type="call"
            ),
            WorkflowEdge(
                source="order.py::OrderService",
                target="payment.py::PaymentService",
                edge_type="call",
            ),
        ]
    )
    return ArchitectureGraph.from_views(
        structure_graph=g0, intent_graph=Graph1(nodes=[]), workflow_graph=wf
    )


def test_build_partitions_assigns_nodes_and_boundaries(tmp_path):
    graph = _graph()
    partitions = build_partitions(graph, min_size=1)

    assert partitions.partitions
    payment_partition = partitions.partition_for_node("payment.py::PaymentService")
    assert payment_partition is not None
    assert "payment.py::PaymentService" in payment_partition.nodes
    assert payment_partition.id


def test_partition_persistence_roundtrip(tmp_path):
    graph = _graph()
    partitions = build_partitions(graph, min_size=1)
    save_partitions(tmp_path, partitions)

    loaded = load_partitions(tmp_path)
    assert loaded is not None
    assert loaded.partitions.keys() == partitions.partitions.keys()
    assert loaded.node_to_partition


def test_unsupported_louvain_does_not_mislabel_artifact():
    with pytest.raises(ValueError, match="louvain is not implemented"):
        build_partitions(_graph(), method="louvain")
    assert build_partitions(_graph()).metadata["method"] == "label_propagation"


def test_dropped_module_nodes_stay_in_one_partition():
    """Guard for #77: nodes of a module whose community is below min_size are
    attached to a single partition for that module, not one partition per node.
    A kept partition must exist elsewhere, otherwise the small-graph fallback
    keeps every community."""
    big = [
        Graph0Node(
            id=f"big.py::Big{i}", body_hash=f"b{i}", file="big.py", type="class", line=i + 1
        )
        for i in range(6)
    ]
    tiny = [
        Graph0Node(
            id=f"tiny.py::Thing{i}", body_hash=f"t{i}", file="tiny.py", type="class", line=i + 1
        )
        for i in range(3)
    ]
    wf = Workflow(
        edges=[
            WorkflowEdge(source=f"big.py::Big{i}", target=f"big.py::Big{i + 1}", edge_type="call")
            for i in range(5)
        ]
        + [
            WorkflowEdge(source="tiny.py::Thing0", target="tiny.py::Thing1", edge_type="call"),
            WorkflowEdge(source="tiny.py::Thing1", target="tiny.py::Thing2", edge_type="call"),
        ]
    )
    graph = ArchitectureGraph.from_views(
        structure_graph=Graph0(nodes=big + tiny),
        intent_graph=Graph1(nodes=[]),
        workflow_graph=wf,
    )
    partitions = build_partitions(graph, min_size=4)
    tiny_pids = {partitions.node_to_partition[f"tiny.py::Thing{i}"] for i in range(3)}
    assert len(tiny_pids) == 1
    assert len(partitions.partitions[next(iter(tiny_pids))].nodes) == 3
