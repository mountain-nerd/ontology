"""Tests for SQLite persistence layer."""

import json
from datetime import datetime

from ontology.db import Database
from ontology.models import DecisionTrace, EdgeChange, Event, GraphDelta


def test_insert_and_get_events(tmp_db):
    event = Event(
        id="e1", source="salesforce", type="opp_update",
        entity_ids={"account": "a1"}, timestamp=datetime(2026, 1, 15),
        actor="test@co.com", action="approved",
    )
    assert tmp_db.insert_event(event) is True
    events = tmp_db.get_events()
    assert len(events) == 1
    assert events[0].id == "e1"
    assert events[0].entity_ids == {"account": "a1"}


def test_duplicate_event_skipped(tmp_db):
    event = Event(
        id="e1", source="sf", type="t", entity_ids={"a": "1"},
        timestamp=datetime(2026, 1, 15),
    )
    assert tmp_db.insert_event(event) is True
    assert tmp_db.insert_event(event) is False  # duplicate


def test_insert_and_get_traces(tmp_db):
    trace = DecisionTrace(
        id="dt-1", events=["e1", "e2"], decision="test decision",
        reasoning=["reason 1"], actor="test@co.com",
        timestamp=datetime(2026, 1, 15),
        contributing_events_ordered=["e1", "e2"],
    )
    tmp_db.insert_trace(trace)
    traces = tmp_db.get_traces()
    assert len(traces) == 1
    assert traces[0].decision == "test decision"
    assert traces[0].reasoning == ["reason 1"]


def test_get_trace_by_id(tmp_db):
    trace = DecisionTrace(
        id="dt-1", events=["e1"], decision="d", reasoning=[],
        timestamp=datetime(2026, 1, 15), contributing_events_ordered=["e1"],
    )
    tmp_db.insert_trace(trace)
    assert tmp_db.get_trace("dt-1") is not None
    assert tmp_db.get_trace("nonexistent") is None


def test_insert_and_get_deltas(tmp_db):
    delta = GraphDelta(
        version=0, timestamp=datetime(2026, 1, 15),
        decision_trace_id="dt-1",
        edges_added=[EdgeChange("A", "B", "caused_by", 0.5)],
        nodes_added=["A", "B"],
    )
    version = tmp_db.insert_delta(delta)
    assert version == 1  # autoincrement starts at 1

    deltas = tmp_db.get_deltas()
    assert len(deltas) == 1
    assert deltas[0].version == 1
    assert len(deltas[0].edges_added) == 1


def test_get_deltas_up_to_version(tmp_db):
    for i in range(3):
        d = GraphDelta(
            version=0, timestamp=datetime(2026, 1, 15 + i),
            decision_trace_id=f"dt-{i}",
            edges_added=[EdgeChange("A", f"B{i}", "t", 0.5)],
            nodes_added=[f"B{i}"],
        )
        tmp_db.insert_delta(d)

    assert len(tmp_db.get_deltas(up_to_version=2)) == 2
    assert len(tmp_db.get_deltas(up_to_version=1)) == 1
    assert len(tmp_db.get_deltas()) == 3


def test_graph_state_save_and_get(tmp_db):
    assert tmp_db.get_graph_state() is None
    tmp_db.save_graph_state(1, '{"nodes": [], "links": []}')
    state = tmp_db.get_graph_state()
    assert state is not None
    assert state[0] == 1
    assert "nodes" in state[1]


def test_graph_state_update(tmp_db):
    tmp_db.save_graph_state(1, '{"v": 1}')
    tmp_db.save_graph_state(2, '{"v": 2}')
    state = tmp_db.get_graph_state()
    assert state[0] == 2


def test_schema_created_on_connect(tmp_path):
    db = Database(str(tmp_path / "new.db"))
    # Tables should exist after first access
    tables = db.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()
    table_names = {r["name"] for r in tables}
    assert "events" in table_names
    assert "decision_traces" in table_names
    assert "graph_deltas" in table_names
    assert "graph_state" in table_names
    db.close()
