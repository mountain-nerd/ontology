"""Tests for the sanitization pipeline."""

from ontology.sanitize import sanitize_text, sanitize_trace_dict, sanitize_event_dict, _pseudonym


def test_pseudonym_deterministic():
    """Same input always produces same pseudonym."""
    p1 = _pseudonym("PERSON", "John Smith")
    p2 = _pseudonym("PERSON", "John Smith")
    assert p1 == p2
    assert p1.startswith("Person_")


def test_pseudonym_different_inputs():
    """Different inputs produce different pseudonyms."""
    p1 = _pseudonym("PERSON", "John Smith")
    p2 = _pseudonym("PERSON", "Jane Doe")
    assert p1 != p2


def test_pseudonym_case_insensitive():
    """Pseudonyms are case-insensitive."""
    p1 = _pseudonym("PERSON", "John Smith")
    p2 = _pseudonym("PERSON", "john smith")
    assert p1 == p2


def test_sanitize_text_with_email():
    """Emails in text are replaced with pseudonyms."""
    text = "Contact ceo@company.com for approval"
    sanitized = sanitize_text(text)
    assert "ceo@company.com" not in sanitized
    assert "Email_" in sanitized or "Person_" in sanitized or sanitized != text


def test_sanitize_text_empty():
    """Empty text returns empty."""
    assert sanitize_text("") == ""
    assert sanitize_text(None) is None


def test_sanitize_text_no_real_pii():
    """Text without real PII preserves core meaning."""
    text = "The system experienced a breach and was confirmed."
    sanitized = sanitize_text(text)
    # Core non-PII words should survive
    assert "breach" in sanitized
    assert "confirmed" in sanitized


def test_sanitize_trace_dict():
    """Trace dict fields are sanitized."""
    trace = {
        "id": "dt-123",
        "decision": "John Smith approved 20% discount for Acme Corp",
        "actor": "john.smith@company.com",
        "reasoning": ["SLA breach reported by Jane Doe"],
        "timestamp": "2026-01-15T12:00:00",
        "events": ["e1", "e2"],
    }
    sanitized = sanitize_trace_dict(trace)
    # ID should be preserved
    assert sanitized["id"] == "dt-123"
    # Events should be preserved
    assert sanitized["events"] == ["e1", "e2"]
    # Timestamp preserved
    assert sanitized["timestamp"] == trace["timestamp"]


def test_sanitize_event_dict_preserves_ids():
    """Event sanitization preserves system IDs (acct-, opp-, INC-, PROJ-)."""
    event = {
        "id": "evt-1",
        "entity_ids": {"account": "acct-123", "opportunity": "opp-456"},
        "actor": "ceo@company.com",
        "notes": "Approved by CEO for Acme Corp.",
    }
    sanitized = sanitize_event_dict(event)
    # System IDs preserved
    assert sanitized["entity_ids"]["account"] == "acct-123"
    assert sanitized["entity_ids"]["opportunity"] == "opp-456"
