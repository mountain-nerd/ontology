"""CRITICAL TEST: Round-trip ingest -> deltas -> replay -> compare.

This is the single most important test. If it passes, the core architecture is sound.
"""

import json
from datetime import datetime
from pathlib import Path
from .conftest import DATA_DIR

import networkx as nx

from ontology.correlation import correlate_events, validate_events
from ontology.db import Database
from ontology.extraction import extract_traces
from ontology.graph import (
    build_delta,
    compute_snapshot_hash,
    graph_from_json,
    graph_to_json,
    replay_deltas,
)


def test_full_roundtrip(tmp_path):
    """Ingest all scenarios, build deltas, replay from v0, compare with current state."""
    db = Database(str(tmp_path / "roundtrip.db"))

    data_dir = DATA_DIR
    scenario_files = sorted(data_dir.glob("scenario_*.json"))
    assert len(scenario_files) == 4, f"Expected 4 scenarios, found {len(scenario_files)}"

    current_graph = nx.DiGraph()
    all_versions = []

    for scenario_file in scenario_files:
        raw_events = json.loads(scenario_file.read_text())
        events = validate_events(raw_events)

        for event in events:
            db.insert_event(event)

        # Correlate ALL events (not just this batch)
        all_events = db.get_events()
        groups = correlate_events(all_events)
        traces = extract_traces(groups)

        for trace in traces:
            db.insert_trace(trace)

        if traces:
            events_by_id = {e.id: e for e in all_events}
            current_graph, delta = build_delta(current_graph, traces, events_by_id)
            version = db.insert_delta(delta)
            db.save_graph_state(version, graph_to_json(current_graph))
            all_versions.append(version)

    # Verify we have multiple versions
    assert len(all_versions) >= 4, f"Expected at least 4 versions, got {len(all_versions)}"

    # THE CRITICAL TEST: replay all deltas and compare
    all_deltas = db.get_deltas()
    replayed_graph = replay_deltas(all_deltas)

    # Compare node sets
    current_nodes = set(current_graph.nodes())
    replayed_nodes = set(replayed_graph.nodes())
    assert current_nodes == replayed_nodes, (
        f"Node mismatch. Current: {current_nodes}, Replayed: {replayed_nodes}"
    )

    # Compare edge sets and weights
    for u, v, data in current_graph.edges(data=True):
        assert replayed_graph.has_edge(u, v), f"Missing edge: {u} -> {v}"
        replayed_weight = replayed_graph[u][v].get("weight", 0)
        current_weight = data.get("weight", 0)
        assert abs(replayed_weight - current_weight) < 0.001, (
            f"Weight mismatch for {u}->{v}: current={current_weight}, replayed={replayed_weight}"
        )

    # Compare snapshot hashes
    current_hash = compute_snapshot_hash(current_graph)
    replayed_hash = compute_snapshot_hash(replayed_graph)
    assert current_hash == replayed_hash, (
        f"Hash mismatch: current={current_hash}, replayed={replayed_hash}"
    )

    # Verify intermediate versions are reconstructable
    for v in all_versions:
        partial_deltas = db.get_deltas(up_to_version=v)
        partial_graph = replay_deltas(partial_deltas)
        assert partial_graph.number_of_nodes() > 0
        assert partial_graph.number_of_edges() > 0

    db.close()


def test_roundtrip_with_cached_state(tmp_path):
    """Verify cached graph_state matches replay."""
    db = Database(str(tmp_path / "cached.db"))

    raw = json.loads((DATA_DIR / "scenario_1_discount.json").read_text())
    events = validate_events(raw)
    for e in events:
        db.insert_event(e)

    all_events = db.get_events()
    groups = correlate_events(all_events)
    traces = extract_traces(groups)
    for t in traces:
        db.insert_trace(t)

    events_by_id = {e.id: e for e in all_events}
    G, delta = build_delta(nx.DiGraph(), traces, events_by_id)
    version = db.insert_delta(delta)
    db.save_graph_state(version, graph_to_json(G))

    # Read cached state
    cached_version, cached_json = db.get_graph_state()
    cached_graph = graph_from_json(cached_json)

    # Replay from deltas
    replayed = replay_deltas(db.get_deltas())

    # Should match
    assert compute_snapshot_hash(cached_graph) == compute_snapshot_hash(replayed)
    db.close()
