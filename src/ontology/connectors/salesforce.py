"""Salesforce REST polling connector.

Polls Salesforce REST API for recently modified records at configurable intervals.
Uses OAuth 2.0 client credentials flow for server-to-server auth.
Tracks a cursor (last poll timestamp) for deduplication.

This is the pragmatic fallback from CometD (the CometD Python library landscape
is sparse). REST polling requires managing cursors and dedup independently but
is more reliable and debuggable.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..models import Event
from .base import BaseConnector

logger = logging.getLogger(__name__)


class SalesforceConnector(BaseConnector):
    """Salesforce REST polling connector."""

    def __init__(self, config: dict[str, Any], mapping_path: Path | None = None):
        super().__init__(name="salesforce", config=config, mapping_path=mapping_path)
        self.instance_url: str | None = None
        self.access_token: str | None = None
        self._cursor: str | None = config.get("cursor")  # ISO timestamp of last poll
        self._poll_objects: list[str] = config.get("poll_objects", ["Opportunity", "Account"])
        self._seen_ids: set[str] = set()

    async def connect(self):
        """Authenticate with Salesforce using OAuth 2.0 client credentials."""
        import httpx

        token_url = self.config.get("token_url", "https://login.salesforce.com/services/oauth2/token")
        client_id = self.config["client_id"]
        client_secret = self.config["client_secret"]

        async with httpx.AsyncClient() as client:
            response = await client.post(token_url, data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            })
            response.raise_for_status()
            data = response.json()
            self.instance_url = data["instance_url"]
            self.access_token = data["access_token"]
            logger.info(f"Salesforce connected: {self.instance_url}")

    async def disconnect(self):
        self.access_token = None
        self.instance_url = None

    async def poll(self) -> list[Event]:
        """Poll Salesforce for recently modified records."""
        if not self.access_token:
            logger.warning("Salesforce not connected, skipping poll")
            return []

        import httpx

        all_events = []
        now = datetime.now(timezone.utc).isoformat()

        for obj_name in self._poll_objects:
            try:
                events = await self._poll_object(obj_name)
                all_events.extend(events)
            except Exception as e:
                logger.error(f"Error polling {obj_name}: {e}")

        self._cursor = now
        return all_events

    async def _poll_object(self, obj_name: str) -> list[Event]:
        """Poll a single Salesforce object for recent changes."""
        import httpx

        where_clause = ""
        if self._cursor:
            where_clause = f" WHERE LastModifiedDate > {self._cursor}"

        query = f"SELECT Id, Name, LastModifiedDate, LastModifiedById FROM {obj_name}{where_clause} ORDER BY LastModifiedDate DESC LIMIT 100"

        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{self.instance_url}/services/data/v59.0/query",
                params={"q": query},
                headers={"Authorization": f"Bearer {self.access_token}"},
            )
            response.raise_for_status()
            data = response.json()

        events = []
        for record in data.get("records", []):
            record_id = record["Id"]
            if record_id in self._seen_ids:
                continue
            self._seen_ids.add(record_id)

            event = self.map_event({
                "object_type": obj_name,
                **record,
            })
            if event:
                events.append(event)

        return events

    def map_event(self, raw: dict[str, Any]) -> Event | None:
        """Map a Salesforce record to an ontology Event."""
        obj_type = raw.get("object_type", "Unknown")
        record_id = raw.get("Id", "")

        # Use mapping config for action and entity IDs
        entity_ids = self._map_entity_ids(raw)
        if not entity_ids:
            # Fallback: use object type + ID
            entity_ids = {obj_type.lower(): record_id}

        # Map the event type to an action (if configured)
        raw_action = f"{obj_type}.modified"
        action = self._map_action(raw_action)

        # Extract notes from Name or other fields
        notes = raw.get("Name", "")
        notes_field = self.mapping.get("notes_field")
        if notes_field and raw.get(notes_field):
            notes = raw[notes_field]

        timestamp_str = raw.get("LastModifiedDate", datetime.now(timezone.utc).isoformat())
        try:
            timestamp = datetime.fromisoformat(timestamp_str.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            timestamp = datetime.now(timezone.utc)

        return Event(
            id=f"sf-{record_id}-{timestamp.strftime('%Y%m%d%H%M%S')}",
            source="salesforce",
            type=f"{obj_type.lower()}_modified",
            entity_ids=entity_ids,
            timestamp=timestamp,
            actor=raw.get("LastModifiedById"),
            action=action,
            notes=notes,
        )

    async def health_check(self) -> dict[str, Any]:
        if not self.access_token:
            return {"healthy": False, "message": "Not connected"}
        try:
            import httpx
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.instance_url}/services/data/v59.0/limits",
                    headers={"Authorization": f"Bearer {self.access_token}"},
                )
                response.raise_for_status()
                return {"healthy": True, "message": "Connected", "instance_url": self.instance_url}
        except Exception as e:
            return {"healthy": False, "message": str(e)}
