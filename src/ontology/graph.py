"""Graph delta computation and replay engine.

The ontology is represented as a directed weighted graph (NetworkX).
- Nodes: entity types and action types derived from events
- Edges: causal relationships (caused_by, motivated_by) with weights

Graph deltas are the key differentiator: every change to the ontology is
captured as a versioned delta, enabling temporal diffing and replay.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime

import networkx as nx

from .extraction import normalize_action
from .models import DecisionTrace, EdgeChange, Event, GraphDelta


def compute_snapshot_hash(G: nx.DiGraph) -> str:
    """SHA-256 hash of the sorted edge list for integrity checking."""
    edges = []
    for u, v, data in sorted(G.edges(data=True)):
        edges.append(f"{u}|{v}|{data.get('type', '')}|{data.get('weight', 0):.4f}")
    content = "\n".join(edges)
    return hashlib.sha256(content.encode()).hexdigest()[:12]


def build_delta(
    current_graph: nx.DiGraph,
    traces: list[DecisionTrace],
    events_by_id: dict[str, Event],
) -> tuple[nx.DiGraph, GraphDelta]:
    """Compute a graph delta from new decision traces.

    Returns the updated graph and the delta describing what changed.
    """
    new_graph = current_graph.copy()
    edges_added: list[EdgeChange] = []
    edges_updated: list[EdgeChange] = []
    nodes_added: list[str] = []
    trace_id = traces[0].id if traces else None

    for trace in traces:
        decision_event = None
        evidence_events = []

        for eid in trace.events:
            ev = events_by_id.get(eid)
            if ev is None:
                continue
            if ev.action and eid == trace.contributing_events_ordered[-1]:
                decision_event = ev
            else:
                evidence_events.append(ev)

        if decision_event is None:
            continue

        # The decision node
        decision_node = normalize_action(decision_event.action)
        if decision_node not in new_graph:
            new_graph.add_node(decision_node, type="action")
            nodes_added.append(decision_node)

        # Create causal edges from evidence to decision
        for ev in evidence_events:
            # Determine the cause node from the evidence event
            cause_node = _derive_cause_node(ev)
            if cause_node not in new_graph:
                new_graph.add_node(cause_node, type="cause")
                nodes_added.append(cause_node)

            edge_type = "caused_by" if ev.source != decision_event.source else "motivated_by"
            edge_key = (cause_node, decision_node)

            if new_graph.has_edge(*edge_key):
                old_weight = new_graph[cause_node][decision_node]["weight"]
                new_weight = min(old_weight + 0.2, 1.0)  # increment, cap at 1.0
                new_graph[cause_node][decision_node]["weight"] = new_weight
                edges_updated.append(
                    EdgeChange(
                        source=cause_node,
                        target=decision_node,
                        edge_type=edge_type,
                        weight=new_weight,
                        old_weight=old_weight,
                    )
                )
            else:
                new_graph.add_edge(cause_node, decision_node, type=edge_type, weight=0.5)
                edges_added.append(
                    EdgeChange(
                        source=cause_node,
                        target=decision_node,
                        edge_type=edge_type,
                        weight=0.5,
                    )
                )

    delta = GraphDelta(
        version=0,  # assigned by DB on insert
        timestamp=datetime.now(tz=None),
        decision_trace_id=trace_id,
        edges_added=edges_added,
        edges_updated=edges_updated,
        nodes_added=list(set(nodes_added)),
    )

    return new_graph, delta


def _derive_cause_node(ev: Event) -> str:
    """Derive a cause node name from an evidence event.

    Uses the event type + source to create a meaningful node name.
    """
    if ev.action:
        return normalize_action(ev.action)

    # No action: use the event type as the cause
    # incident_created -> incident, epic_updated -> epic_update
    parts = ev.type.split("_")
    if len(parts) >= 2:
        return "_".join(parts)
    return ev.type


def replay_deltas(deltas: list[GraphDelta]) -> nx.DiGraph:
    """Reconstruct a graph by replaying deltas from version 0.

    old_weight is informational only. new_weight is applied unconditionally.
    Divergence between replayed state and old_weight is logged as a warning.
    """
    G = nx.DiGraph()

    for delta in sorted(deltas, key=lambda d: d.version):
        for node in delta.nodes_added:
            if not G.has_node(node):
                G.add_node(node)

        for edge in delta.edges_added:
            G.add_edge(edge.source, edge.target, type=edge.edge_type, weight=edge.weight)

        for edge in delta.edges_updated:
            if G.has_edge(edge.source, edge.target):
                actual_weight = G[edge.source][edge.target]["weight"]
                if edge.old_weight is not None and abs(actual_weight - edge.old_weight) > 0.001:
                    print(
                        f"Warning: Delta v{delta.version} edge {edge.source}->{edge.target}: "
                        f"expected old_weight={edge.old_weight:.3f}, "
                        f"actual={actual_weight:.3f}",
                        file=sys.stderr,
                    )
            G.add_edge(edge.source, edge.target, type=edge.edge_type, weight=edge.weight)

    return G


def graph_to_json(G: nx.DiGraph) -> str:
    """Serialize a NetworkX graph to JSON."""
    data = nx.node_link_data(G)
    return json.dumps(data, default=str)


def graph_from_json(json_str: str) -> nx.DiGraph:
    """Deserialize a NetworkX graph from JSON."""
    data = json.loads(json_str)
    return nx.node_link_graph(data, directed=True)


def trace_why(
    G: nx.DiGraph,
    target_node: str,
    max_depth: int = 4,
    min_weight: float = 0.2,
) -> list[list[tuple[str, str, dict]]]:
    """Reverse BFS from a target node, returning causal chains.

    Returns a list of paths, each path is a list of (source, target, edge_data) tuples.
    """
    if target_node not in G:
        return []

    paths = []
    _bfs_backward(G, target_node, [], paths, max_depth, min_weight, set())
    return paths


def _bfs_backward(
    G: nx.DiGraph,
    node: str,
    current_path: list[tuple[str, str, dict]],
    all_paths: list,
    max_depth: int,
    min_weight: float,
    visited: set,
):
    """Recursive backward traversal collecting causal chains."""
    if max_depth <= 0:
        if current_path:
            all_paths.append(list(current_path))
        return

    predecessors = list(G.predecessors(node))
    # Sort by weight descending
    predecessors.sort(
        key=lambda p: G[p][node].get("weight", 0),
        reverse=True,
    )

    found_any = False
    for pred in predecessors:
        edge_data = G[pred][node]
        weight = edge_data.get("weight", 0)
        if weight < min_weight:
            continue
        if pred in visited:
            continue

        found_any = True
        visited.add(pred)
        current_path.append((pred, node, dict(edge_data)))
        _bfs_backward(G, pred, current_path, all_paths, max_depth - 1, min_weight, visited)
        current_path.pop()
        visited.discard(pred)

    if not found_any and current_path:
        all_paths.append(list(current_path))
