"""Decision trace extraction from correlated event groups.

Rules:
- The latest event with an `action` field is THE decision event.
- Earlier events (with or without actions) are contributing evidence.
- Action fields are normalized to canonical noun phrases.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime

from .models import DecisionTrace, Event


def extract_traces(event_groups: list[list[Event]]) -> list[DecisionTrace]:
    """Extract decision traces from correlated event groups."""
    traces = []
    for group in event_groups:
        trace = _extract_single_trace(group)
        if trace:
            traces.append(trace)
    return traces


def _extract_single_trace(events: list[Event]) -> DecisionTrace | None:
    """Extract a single decision trace from a group of correlated events.

    The group is already sorted by timestamp (ascending).
    """
    # Find the latest event with an action field (the decision)
    action_events = [e for e in events if e.action]
    if not action_events:
        return None

    decision_event = action_events[-1]  # latest action wins

    # All other events are evidence
    evidence_events = [e for e in events if e.id != decision_event.id]

    # Build reasoning from evidence notes
    reasoning = []
    for e in evidence_events:
        if e.notes:
            source_label = e.source.capitalize()
            reasoning.append(f"{source_label}: {e.notes}")

    # Build the decision summary from the decision event
    decision_summary = decision_event.notes or normalize_action(decision_event.action)

    return DecisionTrace(
        id=f"dt-{uuid.uuid4().hex[:8]}",
        events=[e.id for e in events],
        decision=decision_summary,
        reasoning=reasoning,
        actor=decision_event.actor,
        timestamp=decision_event.timestamp,
        contributing_events_ordered=[e.id for e in events],
        confidence=None,
    )


def normalize_action(action: str) -> str:
    """Normalize action field to a canonical noun phrase.

    approved_discount -> discount_approval
    escalated_priority -> priority_escalation
    confirmed_sla_breach -> sla_breach_confirmation
    """
    if not action:
        return action

    # Split on underscores
    parts = action.lower().split("_")
    if len(parts) < 2:
        return action

    # Simple heuristic: verb_noun -> noun_verb_nominalized
    verb = parts[0]
    noun_parts = parts[1:]

    nominalized = _nominalize_verb(verb)
    return "_".join(noun_parts + [nominalized])


def _nominalize_verb(verb: str) -> str:
    """Convert a verb to its nominal form."""
    mappings = {
        "approved": "approval",
        "confirmed": "confirmation",
        "escalated": "escalation",
        "resolved": "resolution",
        "upgraded": "upgrade",
        "closed": "closure",
        "created": "creation",
        "updated": "update",
    }
    return mappings.get(verb, verb)
