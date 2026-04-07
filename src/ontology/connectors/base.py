"""Base connector interface.

All system connectors (Salesforce, ServiceNow, Jira, etc.) implement this
interface. The connector is responsible for:
1. Authenticating with the external system
2. Subscribing to or polling for events
3. Mapping raw system events to the ontology Event schema
4. Reporting health status
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable

from ..models import Event


class BaseConnector(ABC):
    """Abstract base class for system connectors."""

    def __init__(self, name: str, config: dict[str, Any], mapping_path: Path | None = None):
        self.name = name
        self.config = config
        self.mapping = self._load_mapping(mapping_path) if mapping_path else {}
        self._on_events: Callable[[list[Event]], None] | None = None

    @abstractmethod
    async def connect(self):
        """Establish connection / authenticate with the external system."""
        ...

    @abstractmethod
    async def disconnect(self):
        """Clean up connection resources."""
        ...

    @abstractmethod
    async def poll(self) -> list[Event]:
        """Poll for new events. Returns a list of mapped Events.

        For push-based connectors (webhooks), this is a no-op that returns [].
        """
        ...

    @abstractmethod
    def map_event(self, raw: dict[str, Any]) -> Event | None:
        """Map a raw system event to the ontology Event schema.

        Returns None if the event should be skipped (unmapped type, etc.).
        Uses the schema mapping config to translate field names and action types.
        """
        ...

    @abstractmethod
    async def health_check(self) -> dict[str, Any]:
        """Return health status of this connector.

        Returns dict with at least: {"healthy": bool, "message": str}
        """
        ...

    def on_events(self, callback: Callable[[list[Event]], None]):
        """Register a callback for when new events arrive (push-based connectors)."""
        self._on_events = callback

    def _emit_events(self, events: list[Event]):
        """Emit events to the registered callback."""
        if self._on_events and events:
            self._on_events(events)

    def _load_mapping(self, path: Path) -> dict[str, Any]:
        """Load schema mapping from a JSON file."""
        if path and path.exists():
            return json.loads(path.read_text())
        return {}

    def _map_action(self, raw_action: str) -> str | None:
        """Map a raw system action to a canonical action name using the mapping config.

        Real system events have names like 'OpportunityLineItem.Quantity__c updated'.
        The mapping config translates these to canonical names like 'approved_discount'.
        """
        action_mapping = self.mapping.get("action_mapping", {})
        return action_mapping.get(raw_action)

    def _map_entity_ids(self, raw: dict[str, Any]) -> dict[str, str]:
        """Map raw system IDs to ontology entity IDs using the mapping config."""
        id_mapping = self.mapping.get("entity_id_mapping", {})
        result = {}
        for raw_field, ontology_field in id_mapping.items():
            value = raw.get(raw_field)
            if value:
                result[ontology_field] = str(value)
        return result


class ConnectorRegistry:
    """Registry of available connectors."""

    def __init__(self):
        self._connectors: dict[str, BaseConnector] = {}

    def register(self, connector: BaseConnector):
        self._connectors[connector.name] = connector

    def get(self, name: str) -> BaseConnector | None:
        return self._connectors.get(name)

    def all(self) -> list[BaseConnector]:
        return list(self._connectors.values())

    async def health_check_all(self) -> dict[str, dict]:
        results = {}
        for name, connector in self._connectors.items():
            try:
                results[name] = await connector.health_check()
            except Exception as e:
                results[name] = {"healthy": False, "message": str(e)}
        return results
