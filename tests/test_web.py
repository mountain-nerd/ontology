"""Tests for the web API endpoints."""

import json
from pathlib import Path
from .conftest import DATA_DIR

import pytest
from fastapi.testclient import TestClient

from ontology.correlation import correlate_events, validate_events
from ontology.db import Database
from ontology.extraction import extract_traces
from ontology.graph import build_delta, graph_to_json
from ontology.web.server import app

import networkx as nx


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Create a test client with a temp database."""
    db_path = str(tmp_path / "test_web.db")
    monkeypatch.setattr("ontology.web.server.Database", lambda: Database(db_path))

    # Ingest some test data
    db = Database(db_path)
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
    db.close()

    return TestClient(app)


def test_index_returns_html(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Decision Trace Viewer" in response.text


def test_get_current_ontology(client):
    response = client.get("/api/ontology")
    assert response.status_code == 200
    data = response.json()
    assert "version" in data
    assert "nodes" in data
    assert "edges" in data
    assert data["version"] >= 1
    assert len(data["nodes"]) > 0


def test_get_ontology_at_version(client):
    response = client.get("/api/ontology/1")
    assert response.status_code == 200
    data = response.json()
    assert data["version"] == 1


def test_get_ontology_at_version_0(client):
    response = client.get("/api/ontology/0")
    assert response.status_code == 200
    data = response.json()
    assert data["nodes"] == []


def test_get_ontology_invalid_version(client):
    response = client.get("/api/ontology/999")
    assert response.status_code == 404


def test_get_traces(client):
    response = client.get("/api/traces")
    assert response.status_code == 200
    traces = response.json()
    assert len(traces) > 0
    assert "decision" in traces[0]


def test_get_trace_not_found(client):
    response = client.get("/api/trace/nonexistent")
    assert response.status_code == 404


def test_get_versions(client):
    response = client.get("/api/versions")
    assert response.status_code == 200
    versions = response.json()
    assert len(versions) >= 1
    assert "version" in versions[0]
    assert "edges_added" in versions[0]
