"""Tests for connector framework, webhook receiver, and pipeline."""

import hashlib
import hmac
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

import networkx as nx
from ontology.connectors.base import BaseConnector, ConnectorRegistry
from ontology.connectors.salesforce import SalesforceConnector
from ontology.connectors.webhook import WebhookConnector
from ontology.correlation import validate_events
from ontology.db import Database
from ontology.models import Event
from ontology.pipeline import IngestPipeline
from ontology.web.server import app, register_webhook_connector, _webhook_connectors
from .conftest import DATA_DIR


# -- BaseConnector tests --

class DummyConnector(BaseConnector):
    async def connect(self): pass
    async def disconnect(self): pass
    async def poll(self): return []
    def map_event(self, raw): return None
    async def health_check(self): return {"healthy": True, "message": "ok"}


def test_connector_registry():
    reg = ConnectorRegistry()
    c = DummyConnector("test", {})
    reg.register(c)
    assert reg.get("test") is c
    assert reg.get("nonexistent") is None
    assert len(reg.all()) == 1


def test_connector_action_mapping():
    mapping = {"action_mapping": {"Opportunity.won": "closed_won"}}
    c = DummyConnector("test", {})
    c.mapping = mapping
    assert c._map_action("Opportunity.won") == "closed_won"
    assert c._map_action("unknown.action") is None


def test_connector_entity_id_mapping():
    mapping = {"entity_id_mapping": {"AccountId": "account", "Id": "opportunity"}}
    c = DummyConnector("test", {})
    c.mapping = mapping
    result = c._map_entity_ids({"AccountId": "001ABC", "Id": "006XYZ", "extra": "ignored"})
    assert result == {"account": "001ABC", "opportunity": "006XYZ"}


# -- WebhookConnector tests --

def test_webhook_verify_signature():
    connector = WebhookConnector("test", {"webhook_secret": "mysecret"})
    body = b'{"event": "test"}'
    expected = hmac.new(b"mysecret", body, hashlib.sha256).hexdigest()

    assert connector.verify_signature(body, f"sha256={expected}") is True
    assert connector.verify_signature(body, expected) is True  # bare hex
    assert connector.verify_signature(body, "sha256=wrong") is False


def test_webhook_verify_no_secret():
    connector = WebhookConnector("test", {})
    assert connector.verify_signature(b"anything", "any") is True


def test_webhook_map_event_jira_style():
    connector = WebhookConnector("jira", {})
    raw = {
        "issue": {"key": "PROJ-42", "fields": {"project": {"key": "PROJ"}}},
        "action": "issue_updated",
        "timestamp": "2026-01-15T12:00:00Z",
        "description": "Bug fix deployed",
    }
    event = connector.map_event(raw)
    assert event is not None
    assert "PROJ-42" in event.entity_ids.values()
    assert event.source == "jira"


def test_webhook_map_event_servicenow_style():
    connector = WebhookConnector("servicenow", {})
    raw = {
        "number": "INC-501",
        "sys_id": "abc123",
        "timestamp": "2026-01-15T12:00:00Z",
        "description": "SLA breach confirmed",
        "account_id": "acct-alpha",
    }
    event = connector.map_event(raw)
    assert event is not None
    assert "INC-501" in event.entity_ids.values() or "abc123" in event.entity_ids.values()


def test_webhook_map_event_no_entity_ids():
    connector = WebhookConnector("test", {})
    event = connector.map_event({"data": "no ids here"})
    assert event is None


def test_webhook_receive_buffers_events():
    connector = WebhookConnector("test", {})
    connector.receive_payload({
        "id": "evt-1",
        "account_id": "acct-1",
        "timestamp": "2026-01-15T12:00:00Z",
    })
    assert len(connector._received_events) == 1


# -- Salesforce connector tests --

def test_salesforce_map_event():
    mapping_path = DATA_DIR.parent / "mappings" / "salesforce.json"
    connector = SalesforceConnector(
        config={"client_id": "x", "client_secret": "y"},
        mapping_path=mapping_path,
    )
    event = connector.map_event({
        "object_type": "Opportunity",
        "Id": "006ABC",
        "AccountId": "001XYZ",
        "Name": "Q1 Renewal",
        "LastModifiedDate": "2026-01-15T12:00:00Z",
        "LastModifiedById": "005USER",
    })
    assert event is not None
    assert event.source == "salesforce"
    assert "account" in event.entity_ids or "opportunity" in event.entity_ids


# -- Pipeline tests --

def test_pipeline_process_events(tmp_path):
    db = Database(str(tmp_path / "pipeline.db"))
    pipeline = IngestPipeline(db)

    raw = json.loads((DATA_DIR / "scenario_1_discount.json").read_text())
    events = validate_events(raw)

    result = pipeline.process_events(events)
    assert result["new"] == 6
    assert result["traces"] > 0
    assert result["delta_version"] is not None
    db.close()


def test_pipeline_dedup(tmp_path):
    db = Database(str(tmp_path / "dedup.db"))
    pipeline = IngestPipeline(db)

    raw = json.loads((DATA_DIR / "scenario_1_discount.json").read_text())
    events = validate_events(raw)

    r1 = pipeline.process_events(events)
    r2 = pipeline.process_events(events)  # same events again
    assert r1["new"] == 6
    assert r2["new"] == 0
    assert r2["duplicates"] == 6
    db.close()


# -- Web API webhook tests --

@pytest.fixture
def webhook_client(tmp_path, monkeypatch):
    db_path = str(tmp_path / "webhook_test.db")
    monkeypatch.setattr("ontology.web.server.Database", lambda: Database(db_path))
    # Clear any registered connectors from prior tests
    _webhook_connectors.clear()
    monkeypatch.setattr("ontology.web.server._pipeline", None)
    return TestClient(app)


def test_webhook_endpoint_unregistered(webhook_client):
    response = webhook_client.post("/api/webhook/unknown", json={"test": 1})
    assert response.status_code == 404


def test_webhook_register_and_receive(webhook_client):
    # Register
    response = webhook_client.post("/api/connectors/register?name=jira&secret=s3cret")
    assert response.status_code == 200
    assert response.json()["status"] == "registered"

    # Send event with valid signature
    body = json.dumps({"id": "JIRA-1", "account_id": "acct-1", "timestamp": "2026-01-15T12:00:00Z", "description": "Test"})
    sig = hmac.new(b"s3cret", body.encode(), hashlib.sha256).hexdigest()

    response = webhook_client.post(
        "/api/webhook/jira",
        content=body,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": f"sha256={sig}"},
    )
    assert response.status_code == 200
    assert response.json()["accepted"] is True


def test_webhook_invalid_signature(webhook_client):
    webhook_client.post("/api/connectors/register?name=secure&secret=real_secret")
    response = webhook_client.post(
        "/api/webhook/secure",
        json={"id": "1", "account_id": "a"},
        headers={"X-Hub-Signature-256": "sha256=wrong"},
    )
    assert response.status_code == 401


def test_webhook_missing_required_signature(webhook_client):
    webhook_client.post("/api/connectors/register?name=strict&secret=must_sign")
    response = webhook_client.post("/api/webhook/strict", json={"id": "1", "account_id": "a"})
    assert response.status_code == 401


def test_connectors_health(webhook_client):
    webhook_client.post("/api/connectors/register?name=health_test")
    response = webhook_client.get("/api/connectors/health")
    assert response.status_code == 200
    data = response.json()
    assert "health_test" in data
