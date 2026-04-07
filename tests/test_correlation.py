"""Tests for the event correlation engine."""

from datetime import datetime, timedelta

from ontology.correlation import correlate_events, validate_events
from ontology.models import Event


def _make_event(id, account, ts_offset_hours=0, source="salesforce", action=None):
    base = datetime(2026, 1, 15, 12, 0, 0)
    return Event(
        id=id,
        source=source,
        type="test_event",
        entity_ids={"account": account},
        timestamp=base + timedelta(hours=ts_offset_hours),
        actor="test@co.com",
        action=action,
    )


def test_happy_path_shared_ids_within_window():
    """Events with shared entity IDs within 72h window should correlate."""
    events = [
        _make_event("e1", "acct-1", 0),
        _make_event("e2", "acct-1", 24),
        _make_event("e3", "acct-1", 48, action="approved"),
    ]
    groups = correlate_events(events)
    assert len(groups) == 1
    assert len(groups[0]) == 3


def test_events_outside_window_dont_correlate():
    """Events outside the 72h window should NOT correlate."""
    events = [
        _make_event("e1", "acct-1", 0),
        _make_event("e2", "acct-1", 100),  # >72h apart
    ]
    groups = correlate_events(events)
    assert len(groups) == 0


def test_no_shared_entity_ids():
    """Events with different entity IDs should NOT correlate."""
    events = [
        _make_event("e1", "acct-1", 0),
        _make_event("e2", "acct-2", 1),
    ]
    groups = correlate_events(events)
    assert len(groups) == 0


def test_single_event_no_correlation():
    """A single event cannot form a group."""
    events = [_make_event("e1", "acct-1")]
    groups = correlate_events(events)
    assert len(groups) == 0


def test_empty_events():
    """Empty list returns empty groups."""
    groups = correlate_events([])
    assert groups == []


def test_multiple_accounts_separate_groups():
    """Events for different accounts form separate groups."""
    events = [
        _make_event("e1", "acct-1", 0),
        _make_event("e2", "acct-1", 1, action="approved"),
        _make_event("e3", "acct-2", 0),
        _make_event("e4", "acct-2", 2, action="denied"),
    ]
    groups = correlate_events(events)
    assert len(groups) == 2


def test_custom_window():
    """Custom window size is respected."""
    events = [
        _make_event("e1", "acct-1", 0),
        _make_event("e2", "acct-1", 25),
    ]
    # 24h window: should NOT correlate
    assert len(correlate_events(events, window_hours=24)) == 0
    # 48h window: should correlate
    assert len(correlate_events(events, window_hours=48)) == 1


def test_validate_events_skips_missing_entity_ids(capsys):
    """Events missing entity_ids are skipped with a warning."""
    raw = [
        {"id": "e1", "source": "sf", "type": "t", "entity_ids": {"a": "1"}, "timestamp": "2026-01-01T00:00:00Z"},
        {"id": "e2", "source": "sf", "type": "t", "timestamp": "2026-01-01T00:00:00Z"},
    ]
    events = validate_events(raw)
    assert len(events) == 1
    assert events[0].id == "e1"
    captured = capsys.readouterr()
    assert "e2" in captured.err
    assert "missing entity_ids" in captured.err


def test_validate_events_skips_empty_entity_ids(capsys):
    """Events with empty entity_ids are skipped."""
    raw = [
        {"id": "e1", "source": "sf", "type": "t", "entity_ids": {}, "timestamp": "2026-01-01T00:00:00Z"},
    ]
    events = validate_events(raw)
    assert len(events) == 0
