"""Tests for graph delta computation and replay."""

from datetime import datetime, timedelta

import networkx as nx

from ontology.extraction import extract_traces
from ontology.graph import (
    build_delta,
    compute_snapshot_hash,
    graph_from_json,
    graph_to_json,
    replay_deltas,
    trace_why,
)
from ontology.models import DecisionTrace, EdgeChange, Event, GraphDelta


def _make_event(id, ts_offset=0, action=None, source="salesforce"):
    base = datetime(2026, 1, 15, 12, 0, 0)
    return Event(
        id=id, source=source, type="test_event",
        entity_ids={"account": "acct-1"},
        timestamp=base + timedelta(hours=ts_offset),
        actor="test@co.com", action=action, notes=f"Notes for {id}",
    )


def test_build_delta_new_edges():
    """First trace against empty graph adds new edges."""
    events = [
        _make_event("e1", 0, source="servicenow"),
        _make_event("e2", 24, action="approved_discount"),
    ]
    events_by_id = {e.id: e for e in events}
    traces = extract_traces([[events[0], events[1]]])
    assert len(traces) == 1

    G, delta = build_delta(nx.DiGraph(), traces, events_by_id)
    assert len(delta.edges_added) > 0
    assert G.number_of_edges() > 0


def test_build_delta_updates_existing_edges():
    """Second trace with same pattern updates edge weight."""
    e1 = _make_event("e1", 0, source="servicenow")
    e2 = _make_event("e2", 24, action="approved_discount")
    events_by_id = {"e1": e1, "e2": e2}
    traces = extract_traces([[e1, e2]])

    # First delta
    G1, d1 = build_delta(nx.DiGraph(), traces, events_by_id)
    initial_edges = G1.number_of_edges()

    # Second delta with same pattern
    e3 = _make_event("e3", 100, source="servicenow")
    e4 = _make_event("e4", 124, action="approved_discount")
    events_by_id.update({"e3": e3, "e4": e4})
    traces2 = extract_traces([[e3, e4]])

    G2, d2 = build_delta(G1, traces2, events_by_id)
    assert len(d2.edges_updated) > 0 or len(d2.edges_added) > 0


def test_replay_from_empty():
    """Replaying no deltas gives empty graph."""
    G = replay_deltas([])
    assert G.number_of_nodes() == 0
    assert G.number_of_edges() == 0


def test_replay_single_delta():
    """Replaying one delta reconstructs the graph."""
    delta = GraphDelta(
        version=1,
        timestamp=datetime(2026, 1, 15),
        decision_trace_id="dt-1",
        edges_added=[EdgeChange("A", "B", "caused_by", 0.5)],
        nodes_added=["A", "B"],
    )
    G = replay_deltas([delta])
    assert G.has_edge("A", "B")
    assert G["A"]["B"]["weight"] == 0.5


def test_replay_multiple_deltas():
    """Replaying multiple deltas builds up the graph correctly."""
    d1 = GraphDelta(
        version=1, timestamp=datetime(2026, 1, 15), decision_trace_id="dt-1",
        edges_added=[EdgeChange("A", "B", "caused_by", 0.5)],
        nodes_added=["A", "B"],
    )
    d2 = GraphDelta(
        version=2, timestamp=datetime(2026, 1, 16), decision_trace_id="dt-2",
        edges_added=[EdgeChange("C", "B", "motivated_by", 0.3)],
        edges_updated=[EdgeChange("A", "B", "caused_by", 0.7, old_weight=0.5)],
        nodes_added=["C"],
    )
    G = replay_deltas([d1, d2])
    assert G.number_of_nodes() == 3
    assert G.number_of_edges() == 2
    assert G["A"]["B"]["weight"] == 0.7  # updated


def test_replay_old_weight_divergence_warning(capsys):
    """Divergence between replayed state and old_weight logs a warning."""
    d1 = GraphDelta(
        version=1, timestamp=datetime(2026, 1, 15), decision_trace_id="dt-1",
        edges_added=[EdgeChange("A", "B", "caused_by", 0.5)],
        nodes_added=["A", "B"],
    )
    d2 = GraphDelta(
        version=2, timestamp=datetime(2026, 1, 16), decision_trace_id="dt-2",
        edges_updated=[EdgeChange("A", "B", "caused_by", 0.8, old_weight=0.3)],  # wrong old_weight
    )
    G = replay_deltas([d1, d2])
    assert G["A"]["B"]["weight"] == 0.8  # new_weight applied unconditionally
    captured = capsys.readouterr()
    assert "Warning" in captured.err
    assert "expected old_weight=0.300" in captured.err


def test_graph_json_roundtrip():
    """Graph serialization/deserialization preserves structure."""
    G = nx.DiGraph()
    G.add_edge("A", "B", type="caused_by", weight=0.5)
    G.add_edge("C", "B", type="motivated_by", weight=0.3)
    G.add_node("D", type="orphan")

    json_str = graph_to_json(G)
    G2 = graph_from_json(json_str)

    assert G2.has_edge("A", "B")
    assert G2["A"]["B"]["weight"] == 0.5
    assert G2.has_node("D")


def test_trace_why_finds_causal_chain():
    """trace_why finds backward paths to a target node."""
    G = nx.DiGraph()
    G.add_edge("sla_breach", "discount_approval", type="caused_by", weight=0.8)
    G.add_edge("churn_risk", "discount_approval", type="motivated_by", weight=0.5)

    paths = trace_why(G, "discount_approval")
    assert len(paths) >= 1
    # Should find sla_breach (higher weight) first
    first_path = paths[0]
    sources = [p[0] for p in first_path]
    assert "sla_breach" in sources


def test_trace_why_no_match():
    """trace_why returns empty for non-existent node."""
    G = nx.DiGraph()
    G.add_edge("A", "B", weight=0.5)
    paths = trace_why(G, "nonexistent")
    assert paths == []


def test_trace_why_respects_min_weight():
    """Edges below min_weight are not traversed."""
    G = nx.DiGraph()
    G.add_edge("A", "B", type="caused_by", weight=0.1)  # below default 0.2
    paths = trace_why(G, "B")
    assert paths == []


def test_snapshot_hash_deterministic():
    """Same graph produces same hash."""
    G = nx.DiGraph()
    G.add_edge("A", "B", type="t", weight=0.5)
    h1 = compute_snapshot_hash(G)
    h2 = compute_snapshot_hash(G)
    assert h1 == h2
