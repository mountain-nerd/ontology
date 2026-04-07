"""Tests for CLI commands."""

import json
import os
from pathlib import Path

from typer.testing import CliRunner

from ontology.cli import app

runner = CliRunner()


def test_ingest_valid_file(tmp_path):
    os.chdir(tmp_path)
    events_file = tmp_path / "events.json"
    events_file.write_text(json.dumps([
        {"id": "e1", "source": "sf", "type": "t", "entity_ids": {"a": "1"},
         "timestamp": "2026-01-15T12:00:00Z", "action": "approved_test"},
        {"id": "e2", "source": "sn", "type": "t", "entity_ids": {"a": "1"},
         "timestamp": "2026-01-15T13:00:00Z"},
    ]))
    result = runner.invoke(app, ["ingest", str(events_file)])
    assert result.exit_code == 0
    assert "Ingested 2 events" in result.output


def test_ingest_malformed_json(tmp_path):
    os.chdir(tmp_path)
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("{not valid json")
    result = runner.invoke(app, ["ingest", str(bad_file)])
    assert result.exit_code == 1


def test_ingest_file_not_found(tmp_path):
    os.chdir(tmp_path)
    result = runner.invoke(app, ["ingest", "/nonexistent/file.json"])
    assert result.exit_code == 1


def test_ingest_not_array(tmp_path):
    os.chdir(tmp_path)
    f = tmp_path / "obj.json"
    f.write_text('{"not": "an array"}')
    result = runner.invoke(app, ["ingest", str(f)])
    assert result.exit_code == 1


def test_ontology_show_no_data(tmp_path):
    os.chdir(tmp_path)
    result = runner.invoke(app, ["ontology", "show"])
    assert result.exit_code == 0
    assert "No graph data" in result.output


def test_ontology_at_version_0(tmp_path):
    os.chdir(tmp_path)
    result = runner.invoke(app, ["ontology", "at", "0"])
    assert result.exit_code == 0
    assert "empty graph" in result.output.lower()


def test_trace_no_data(tmp_path):
    os.chdir(tmp_path)
    result = runner.invoke(app, ["trace", "--account", "acct-1", "--decision", "test"])
    assert result.exit_code == 0
    assert "No graph data" in result.output


def test_full_cli_workflow(tmp_path):
    """End-to-end: ingest -> show -> log -> diff -> trace."""
    os.chdir(tmp_path)

    # Create test events
    events = [
        {"id": "e1", "source": "servicenow", "type": "incident",
         "entity_ids": {"account": "acct-1"}, "timestamp": "2026-01-15T10:00:00Z",
         "notes": "SLA breach"},
        {"id": "e2", "source": "salesforce", "type": "opp_update",
         "entity_ids": {"account": "acct-1"}, "timestamp": "2026-01-15T14:00:00Z",
         "action": "approved_discount", "notes": "20% discount approved"},
    ]
    f = tmp_path / "events.json"
    f.write_text(json.dumps(events))

    # Ingest
    result = runner.invoke(app, ["ingest", str(f)])
    assert result.exit_code == 0
    assert "Extracted 1 decision" in result.output

    # Show
    result = runner.invoke(app, ["ontology", "show"])
    assert result.exit_code == 0
    assert "discount_approval" in result.output

    # Log
    result = runner.invoke(app, ["ontology", "log"])
    assert result.exit_code == 0
    assert "v  1" in result.output

    # Diff
    result = runner.invoke(app, ["ontology", "diff", "0", "1"])
    assert result.exit_code == 0
    assert "+" in result.output  # added edges

    # Trace
    result = runner.invoke(app, ["trace", "--account", "acct-1", "--decision", "discount"])
    assert result.exit_code == 0
    assert "discount_approval" in result.output
