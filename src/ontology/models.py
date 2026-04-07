"""Core data models for the Decision Trace system."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class Event:
    id: str
    source: str  # salesforce, servicenow, jira
    type: str  # opportunity_update, incident_created, etc.
    entity_ids: dict[str, str]  # {"account": "acct-123", "opportunity": "opp-456"}
    timestamp: datetime
    actor: str | None = None
    action: str | None = None  # approved_discount, escalated_priority, etc.
    notes: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source": self.source,
            "type": self.type,
            "entity_ids": self.entity_ids,
            "actor": self.actor,
            "action": self.action,
            "notes": self.notes,
            "timestamp": self.timestamp.isoformat(),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Event:
        return cls(
            id=d["id"],
            source=d["source"],
            type=d["type"],
            entity_ids=d["entity_ids"],
            timestamp=datetime.fromisoformat(d["timestamp"]),
            actor=d.get("actor"),
            action=d.get("action"),
            notes=d.get("notes"),
        )


@dataclass
class DecisionTrace:
    id: str
    events: list[str]  # event IDs
    decision: str  # human-readable summary
    reasoning: list[str]
    timestamp: datetime
    contributing_events_ordered: list[str]  # temporal order
    actor: str | None = None
    confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "events": self.events,
            "decision": self.decision,
            "reasoning": self.reasoning,
            "actor": self.actor,
            "timestamp": self.timestamp.isoformat(),
            "confidence": self.confidence,
            "contributing_events_ordered": self.contributing_events_ordered,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DecisionTrace:
        return cls(
            id=d["id"],
            events=d["events"],
            decision=d["decision"],
            reasoning=d["reasoning"],
            actor=d.get("actor"),
            timestamp=datetime.fromisoformat(d["timestamp"]),
            confidence=d.get("confidence"),
            contributing_events_ordered=d.get("contributing_events_ordered", []),
        )


@dataclass
class EdgeChange:
    source: str
    target: str
    edge_type: str
    weight: float
    old_weight: float | None = None  # None for new edges


@dataclass
class GraphDelta:
    version: int
    timestamp: datetime
    decision_trace_id: str | None
    edges_added: list[EdgeChange] = field(default_factory=list)
    edges_updated: list[EdgeChange] = field(default_factory=list)
    nodes_added: list[str] = field(default_factory=list)

    @property
    def snapshot_hash(self) -> str:
        """Placeholder, real hash computed from the full graph state."""
        content = json.dumps(self.to_dict(), sort_keys=True)
        return hashlib.sha256(content.encode()).hexdigest()[:12]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "timestamp": self.timestamp.isoformat(),
            "decision_trace_id": self.decision_trace_id,
            "edges_added": [
                {"from": e.source, "to": e.target, "type": e.edge_type, "weight": e.weight}
                for e in self.edges_added
            ],
            "edges_updated": [
                {
                    "from": e.source,
                    "to": e.target,
                    "type": e.edge_type,
                    "old_weight": e.old_weight,
                    "new_weight": e.weight,
                }
                for e in self.edges_updated
            ],
            "nodes_added": self.nodes_added,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> GraphDelta:
        edges_added = [
            EdgeChange(source=e["from"], target=e["to"], edge_type=e["type"], weight=e["weight"])
            for e in d.get("edges_added", [])
        ]
        edges_updated = [
            EdgeChange(
                source=e["from"],
                target=e["to"],
                edge_type=e["type"],
                weight=e["new_weight"],
                old_weight=e.get("old_weight"),
            )
            for e in d.get("edges_updated", [])
        ]
        return cls(
            version=d["version"],
            timestamp=datetime.fromisoformat(d["timestamp"]),
            decision_trace_id=d.get("decision_trace_id"),
            edges_added=edges_added,
            edges_updated=edges_updated,
            nodes_added=d.get("nodes_added", []),
        )
