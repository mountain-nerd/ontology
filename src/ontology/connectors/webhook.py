"""Generic webhook receiver connector.

Receives inbound webhooks from systems that push (Jira, ServiceNow, etc.).
Each webhook source has its own shared secret for HMAC-SHA256 verification.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..models import Event
from .base import BaseConnector

logger = logging.getLogger(__name__)


class WebhookConnector(BaseConnector):
    """Generic webhook receiver that accepts inbound events from any system."""

    def __init__(self, name: str, config: dict[str, Any], mapping_path: Path | None = None):
        super().__init__(name=name, config=config, mapping_path=mapping_path)
        self._secret: str = config.get("webhook_secret", "")
        self._received_events: list[Event] = []

    async def connect(self):
        """No-op for webhook connectors (they receive, not connect)."""
        logger.info(f"Webhook connector '{self.name}' ready to receive events")

    async def disconnect(self):
        """No-op."""
        pass

    async def poll(self) -> list[Event]:
        """Return events received since last poll, then clear the buffer."""
        events = list(self._received_events)
        self._received_events.clear()
        return events

    def map_event(self, raw: dict[str, Any]) -> Event | None:
        """Map a raw webhook payload to an ontology Event."""
        entity_ids = self._map_entity_ids(raw)
        if not entity_ids:
            # Try to extract entity IDs from common webhook payload patterns
            entity_ids = self._extract_entity_ids_heuristic(raw)

        if not entity_ids:
            logger.warning(f"Webhook event from '{self.name}' has no entity IDs, skipping")
            return None

        # Map action
        raw_action = raw.get("action") or raw.get("event_type") or raw.get("webhookEvent", "")
        action = self._map_action(raw_action)

        # Extract timestamp
        ts_str = raw.get("timestamp") or raw.get("created_at") or raw.get("updated_at")
        if ts_str:
            try:
                timestamp = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            except ValueError:
                timestamp = datetime.now(timezone.utc)
        else:
            timestamp = datetime.now(timezone.utc)

        # Extract notes
        notes = raw.get("description") or raw.get("summary") or raw.get("body", "")

        event_id = raw.get("id") or raw.get("key") or f"wh-{self.name}-{timestamp.strftime('%Y%m%d%H%M%S%f')}"

        return Event(
            id=str(event_id),
            source=self.name,
            type=raw.get("type", f"{self.name}_webhook"),
            entity_ids=entity_ids,
            timestamp=timestamp,
            actor=raw.get("actor") or raw.get("user") or raw.get("user_email"),
            action=action,
            notes=str(notes)[:500] if notes else None,
        )

    def receive_payload(self, payload: dict[str, Any]) -> Event | None:
        """Process an inbound webhook payload. Called by the HTTP handler."""
        event = self.map_event(payload)
        if event:
            self._received_events.append(event)
            self._emit_events([event])
        return event

    def verify_signature(self, body: bytes, signature: str) -> bool:
        """Verify HMAC-SHA256 signature of the webhook payload.

        Signature format: sha256=<hex digest>
        """
        if not self._secret:
            logger.warning(f"Webhook connector '{self.name}' has no secret configured, skipping verification")
            return True

        expected = hmac.new(
            self._secret.encode(),
            body,
            hashlib.sha256,
        ).hexdigest()

        # Support both "sha256=<hex>" and bare "<hex>" formats
        if signature.startswith("sha256="):
            signature = signature[7:]

        return hmac.compare_digest(expected, signature)

    async def health_check(self) -> dict[str, Any]:
        return {
            "healthy": True,
            "message": f"Webhook receiver '{self.name}' active",
            "secret_configured": bool(self._secret),
            "buffered_events": len(self._received_events),
        }

    def _extract_entity_ids_heuristic(self, raw: dict[str, Any]) -> dict[str, str]:
        """Try to extract entity IDs from common webhook payload patterns."""
        ids = {}
        # Jira-style
        if "issue" in raw and isinstance(raw["issue"], dict):
            issue = raw["issue"]
            if "key" in issue:
                ids["issue"] = issue["key"]
            if "fields" in issue and "project" in issue["fields"]:
                proj = issue["fields"]["project"]
                if isinstance(proj, dict) and "key" in proj:
                    ids["project"] = proj["key"]

        # ServiceNow-style
        if "sys_id" in raw:
            ids["incident"] = raw["sys_id"]
        if "number" in raw and str(raw["number"]).startswith("INC"):
            ids["incident"] = raw["number"]

        # Generic: look for *_id fields
        for key, value in raw.items():
            if key.endswith("_id") and isinstance(value, str) and value:
                entity_type = key[:-3]  # strip _id
                ids[entity_type] = value

        return ids
