"""Live ingest pipeline.

Wires connectors into the existing ingest flow:
  connector events → correlation → extraction → delta computation → persistence

Can run as a polling loop (for REST connectors) or receive push events
(for webhook connectors).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import networkx as nx

from .connectors.base import BaseConnector, ConnectorRegistry
from .correlation import correlate_events
from .db import Database
from .extraction import extract_traces
from .graph import build_delta, graph_from_json, graph_to_json

logger = logging.getLogger(__name__)


class IngestPipeline:
    """Orchestrates the flow from raw events to graph deltas."""

    def __init__(self, db: Database):
        self.db = db
        self.registry = ConnectorRegistry()

    def register_connector(self, connector: BaseConnector):
        """Register a connector and wire its push callback."""
        self.registry.register(connector)
        connector.on_events(self._handle_push_events)

    def _handle_push_events(self, events):
        """Callback for push-based connectors (webhooks)."""
        self.process_events(events)

    def process_events(self, events) -> dict[str, Any]:
        """Process a batch of events through the full pipeline.

        Returns a summary dict with counts.
        """
        new_count = 0
        dup_count = 0
        for event in events:
            if self.db.insert_event(event):
                new_count += 1
            else:
                dup_count += 1

        if new_count == 0:
            return {"new": 0, "duplicates": dup_count, "traces": 0, "delta_version": None}

        # Re-correlate all events
        all_events = self.db.get_events()
        groups = correlate_events(all_events)
        traces = extract_traces(groups)

        for trace in traces:
            self.db.insert_trace(trace)

        # Build graph delta
        events_by_id = {e.id: e for e in all_events}
        state = self.db.get_graph_state()
        current_graph = graph_from_json(state[1]) if state else nx.DiGraph()

        delta_version = None
        if traces:
            new_graph, delta = build_delta(current_graph, traces, events_by_id)
            delta_version = self.db.insert_delta(delta)
            self.db.save_graph_state(delta_version, graph_to_json(new_graph))

        return {
            "new": new_count,
            "duplicates": dup_count,
            "traces": len(traces),
            "delta_version": delta_version,
        }

    async def poll_all(self) -> dict[str, Any]:
        """Poll all registered connectors and process their events."""
        all_events = []
        for connector in self.registry.all():
            try:
                events = await connector.poll()
                all_events.extend(events)
            except Exception as e:
                logger.error(f"Error polling {connector.name}: {e}")

        if not all_events:
            return {"new": 0, "duplicates": 0, "traces": 0, "delta_version": None}

        return self.process_events(all_events)

    async def run_polling_loop(self, interval_seconds: int = 30):
        """Run the polling loop indefinitely."""
        logger.info(f"Starting polling loop (interval: {interval_seconds}s)")
        while True:
            try:
                result = await self.poll_all()
                if result["new"] > 0:
                    logger.info(
                        f"Poll: {result['new']} new events, {result['traces']} traces, "
                        f"delta v{result['delta_version']}"
                    )
            except Exception as e:
                logger.error(f"Poll error: {e}")
            await asyncio.sleep(interval_seconds)
