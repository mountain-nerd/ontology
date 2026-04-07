"""Tests for decision trace extraction."""

from datetime import datetime, timedelta

from ontology.extraction import extract_traces, normalize_action
from ontology.models import Event


def _make_event(id, ts_offset=0, action=None, notes=None, source="salesforce"):
    base = datetime(2026, 1, 15, 12, 0, 0)
    return Event(
        id=id,
        source=source,
        type="test_event",
        entity_ids={"account": "acct-1"},
        timestamp=base + timedelta(hours=ts_offset),
        actor="test@co.com",
        action=action,
        notes=notes,
    )


def test_extract_happy_path():
    """Group with clear decision event + evidence produces a trace."""
    group = [
        _make_event("e1", 0, notes="SLA breach confirmed", source="servicenow"),
        _make_event("e2", 24, notes="Customer requesting discount"),
        _make_event("e3", 48, action="approved_discount", notes="Approved 20% discount"),
    ]
    traces = extract_traces([group])
    assert len(traces) == 1
    t = traces[0]
    assert t.actor == "test@co.com"
    assert "Approved 20% discount" in t.decision
    assert len(t.reasoning) == 2  # two evidence events with notes
    assert len(t.events) == 3
    assert t.contributing_events_ordered == ["e1", "e2", "e3"]


def test_extract_no_action_field():
    """Group with no action field produces no trace."""
    group = [
        _make_event("e1", 0, notes="Some event"),
        _make_event("e2", 1, notes="Another event"),
    ]
    traces = extract_traces([group])
    assert len(traces) == 0


def test_extract_multiple_actions_latest_wins():
    """When multiple events have actions, the latest one is the decision."""
    group = [
        _make_event("e1", 0, action="escalated_priority", notes="Escalated"),
        _make_event("e2", 24, action="approved_discount", notes="Approved"),
    ]
    traces = extract_traces([group])
    assert len(traces) == 1
    assert "Approved" in traces[0].decision


def test_normalize_action():
    """Action normalization converts verb_noun to noun_verb_nominalized."""
    assert normalize_action("approved_discount") == "discount_approval"
    assert normalize_action("escalated_priority") == "priority_escalation"
    assert normalize_action("confirmed_sla_breach") == "sla_breach_confirmation"
    assert normalize_action("upgraded_support_tier") == "support_tier_upgrade"


def test_extract_single_event_with_action():
    """Single event with action but no evidence still produces trace with empty reasoning."""
    group = [_make_event("e1", 0, action="approved_discount", notes="Quick approval")]
    # extract_traces expects groups; single-event group
    traces = extract_traces([group])
    assert len(traces) == 1
    assert traces[0].reasoning == []  # no evidence events
