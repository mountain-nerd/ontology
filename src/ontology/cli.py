"""CLI entry point using Typer."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import networkx as nx
import typer

from .correlation import correlate_events, validate_events
from .db import Database
from .extraction import extract_traces
from .graph import (
    build_delta,
    compute_snapshot_hash,
    graph_from_json,
    graph_to_json,
    replay_deltas,
    trace_why,
)

app = typer.Typer(help="Decision Trace CLI - Cross-system ontology with versioned graph deltas")
ontology_app = typer.Typer(help="Ontology inspection commands")
app.add_typer(ontology_app, name="ontology")


def _get_db() -> Database:
    return Database()


@app.command()
def ingest(events_file: Path = typer.Argument(..., help="Path to JSON events file")):
    """Ingest events from a JSON file, extract decision traces, and write graph deltas."""
    if not events_file.exists():
        print(f"Error: File not found: {events_file}", file=sys.stderr)
        raise typer.Exit(1)

    try:
        raw_events = json.loads(events_file.read_text())
    except json.JSONDecodeError as e:
        print(f"Error: Invalid JSON in {events_file}: {e}", file=sys.stderr)
        raise typer.Exit(1)

    if not isinstance(raw_events, list):
        print(f"Error: Expected a JSON array, got {type(raw_events).__name__}", file=sys.stderr)
        raise typer.Exit(1)

    events = validate_events(raw_events)
    if not events:
        print("No valid events found.", file=sys.stderr)
        raise typer.Exit(0)

    db = _get_db()

    # Insert events, skip duplicates
    new_count = 0
    dup_count = 0
    for event in events:
        if db.insert_event(event):
            new_count += 1
        else:
            dup_count += 1
            print(f"Warning: Duplicate event '{event.id}', skipping.", file=sys.stderr)

    # Correlate all events (not just new ones, to catch cross-file correlations)
    all_events = db.get_events()
    groups = correlate_events(all_events)

    # Extract decision traces
    traces = extract_traces(groups)
    for trace in traces:
        db.insert_trace(trace)

    # Build graph delta
    events_by_id = {e.id: e for e in all_events}
    state = db.get_graph_state()
    current_graph = graph_from_json(state[1]) if state else nx.DiGraph()

    if traces:
        new_graph, delta = build_delta(current_graph, traces, events_by_id)
        version = db.insert_delta(delta)
        db.save_graph_state(version, graph_to_json(new_graph))

        print(f"Ingested {new_count} events ({dup_count} duplicates skipped)")
        print(f"Extracted {len(traces)} decision traces")
        print(f"Graph delta v{version}: +{len(delta.edges_added)} edges, "
              f"~{len(delta.edges_updated)} updated, +{len(delta.nodes_added)} nodes")
    else:
        print(f"Ingested {new_count} events ({dup_count} duplicates skipped)")
        print("No decision traces extracted (no events with action fields in correlated groups)")

    db.close()


@app.command("trace")
def trace_command(
    account: str = typer.Option(..., "--account", help="Account ID to trace"),
    decision: str = typer.Option(..., "--decision", help="Decision query string"),
):
    """Trace why a decision was made. Walks the graph backward from the decision node."""
    db = _get_db()
    state = db.get_graph_state()
    if not state:
        print("No graph data. Run 'ingest' first.")
        raise typer.Exit(0)

    G = graph_from_json(state[1])

    # Find nodes matching the decision query
    matching_nodes = [n for n in G.nodes if decision.lower() in n.lower()]
    if not matching_nodes:
        print(f"No decision traces found matching '{decision}'")
        raise typer.Exit(0)

    # Also filter traces by account
    traces = db.get_traces()
    account_traces = [t for t in traces if any(account in eid for eid in t.events)]

    for node in matching_nodes:
        paths = trace_why(G, node)
        if paths:
            print(f"\n=== Decision: {node} ===")
            for i, path in enumerate(paths, 1):
                print(f"\n  Causal chain {i}:")
                for source, target, data in reversed(path):
                    weight = data.get("weight", 0)
                    edge_type = data.get("type", "related")
                    print(f"    {source} --[{edge_type} w={weight:.2f}]--> {target}")

    # Show related decision trace details
    if account_traces:
        print(f"\n--- Related decision traces for account '{account}' ---")
        for trace in account_traces:
            print(f"\n  [{trace.id}] {trace.decision}")
            print(f"  Actor: {trace.actor}")
            print(f"  Time: {trace.timestamp.isoformat()}")
            if trace.reasoning:
                print("  Reasoning:")
                for r in trace.reasoning:
                    print(f"    - {r}")

    db.close()


@ontology_app.command("show")
def ontology_show():
    """Display the current ontology as an edge table."""
    db = _get_db()
    state = db.get_graph_state()
    if not state:
        print("No graph data. Run 'ingest' first.")
        raise typer.Exit(0)

    G = graph_from_json(state[1])
    version = state[0]

    print(f"Ontology v{version} ({G.number_of_nodes()} nodes, {G.number_of_edges()} edges)")
    print()
    print(f"{'SOURCE':<30} {'TARGET':<30} {'TYPE':<15} {'WEIGHT':<8}")
    print("-" * 83)
    for u, v, data in sorted(G.edges(data=True)):
        print(f"{u:<30} {v:<30} {data.get('type', '-'):<15} {data.get('weight', 0):.2f}")

    db.close()


@ontology_app.command("diff")
def ontology_diff(
    version1: int = typer.Argument(..., help="Start version"),
    version2: int = typer.Argument(..., help="End version"),
):
    """Show what changed between two ontology versions."""
    db = _get_db()
    deltas = db.get_deltas()

    relevant = [d for d in deltas if version1 < d.version <= version2]
    if not relevant:
        print(f"No changes between v{version1} and v{version2}")
        raise typer.Exit(0)

    print(f"Changes from v{version1} to v{version2} ({len(relevant)} deltas):")
    for delta in relevant:
        print(f"\n  --- Delta v{delta.version} (trace: {delta.decision_trace_id}) ---")
        for e in delta.nodes_added:
            print(f"    + node: {e}")
        for e in delta.edges_added:
            print(f"    + edge: {e.source} -> {e.target} [{e.edge_type}] w={e.weight:.2f}")
        for e in delta.edges_updated:
            print(f"    ~ edge: {e.source} -> {e.target} [{e.edge_type}] "
                  f"w={e.old_weight:.2f} -> {e.weight:.2f}")

    db.close()


@ontology_app.command("log")
def ontology_log():
    """Show all graph deltas chronologically (the epistemological changelog)."""
    db = _get_db()
    deltas = db.get_deltas()

    if not deltas:
        print("No deltas. Run 'ingest' first.")
        raise typer.Exit(0)

    print(f"Ontology changelog ({len(deltas)} versions):")
    for delta in deltas:
        changes = len(delta.edges_added) + len(delta.edges_updated) + len(delta.nodes_added)
        print(
            f"  v{delta.version:>3}  {delta.timestamp.isoformat()[:19]}  "
            f"+{len(delta.edges_added)}e ~{len(delta.edges_updated)}e +{len(delta.nodes_added)}n  "
            f"trace={delta.decision_trace_id or '-'}"
        )

    db.close()


@ontology_app.command("at")
def ontology_at(version: int = typer.Argument(..., help="Version to reconstruct")):
    """Reconstruct and display the graph state at a specific version."""
    db = _get_db()
    deltas = db.get_deltas(up_to_version=version)

    if not deltas:
        if version == 0:
            print("Version 0: empty graph")
        else:
            print(f"Error: No deltas found up to version {version}", file=sys.stderr)
            raise typer.Exit(1)
        db.close()
        return

    G = replay_deltas(deltas)

    print(f"Ontology at v{version} ({G.number_of_nodes()} nodes, {G.number_of_edges()} edges)")
    print()
    print(f"{'SOURCE':<30} {'TARGET':<30} {'TYPE':<15} {'WEIGHT':<8}")
    print("-" * 83)
    for u, v, data in sorted(G.edges(data=True)):
        print(f"{u:<30} {v:<30} {data.get('type', '-'):<15} {data.get('weight', 0):.2f}")

    db.close()


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Host to bind to"),
    port: int = typer.Option(8080, help="Port to bind to"),
):
    """Start the web timeline viewer."""
    import uvicorn
    print(f"Starting Decision Trace Viewer at http://{host}:{port}")
    uvicorn.run("ontology.web.server:app", host=host, port=port, reload=False)


def main():
    app()


if __name__ == "__main__":
    main()
