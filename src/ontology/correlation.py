"""Event correlation engine.

Groups events into candidate decision trace groups using:
1. Shared entity IDs (at least one common value)
2. Temporal window (configurable, default 72 hours)
"""

from __future__ import annotations

import sys
from datetime import timedelta
from itertools import combinations

from .models import Event

DEFAULT_WINDOW_HOURS = 72


def correlate_events(
    events: list[Event], window_hours: int = DEFAULT_WINDOW_HOURS
) -> list[list[Event]]:
    """Group events into candidate decision trace groups.

    Returns a list of event groups, each sorted by timestamp.
    """
    if len(events) <= 1:
        return []

    window = timedelta(hours=window_hours)
    groups: list[set[int]] = []  # sets of event indices
    index_map: dict[int, int] = {}  # event index -> group index

    # Build adjacency: two events are related if they share an entity ID
    # AND fall within the temporal window
    for i, j in combinations(range(len(events)), 2):
        a, b = events[i], events[j]

        if not _shares_entity(a, b):
            continue

        if abs(a.timestamp - b.timestamp) > window:
            continue

        # Merge into same group
        gi = index_map.get(i)
        gj = index_map.get(j)

        if gi is not None and gj is not None:
            if gi != gj:
                # Merge groups
                groups[gi] |= groups[gj]
                for idx in groups[gj]:
                    index_map[idx] = gi
                groups[gj] = set()
        elif gi is not None:
            groups[gi].add(j)
            index_map[j] = gi
        elif gj is not None:
            groups[gj].add(i)
            index_map[i] = gj
        else:
            new_group = {i, j}
            gi = len(groups)
            groups.append(new_group)
            index_map[i] = gi
            index_map[j] = gi

    result = []
    for group in groups:
        if not group:
            continue
        group_events = sorted([events[i] for i in group], key=lambda e: e.timestamp)
        result.append(group_events)

    return result


def _shares_entity(a: Event, b: Event) -> bool:
    """Check if two events share at least one entity ID value."""
    a_values = set(a.entity_ids.values())
    b_values = set(b.entity_ids.values())
    return bool(a_values & b_values)


def validate_events(raw_events: list[dict]) -> list[Event]:
    """Parse raw dicts into Events, skipping invalid ones with warnings."""
    valid = []
    for raw in raw_events:
        if "entity_ids" not in raw or not raw.get("entity_ids"):
            print(
                f"Warning: Event '{raw.get('id', 'unknown')}' missing entity_ids, skipping.",
                file=sys.stderr,
            )
            continue
        try:
            valid.append(Event.from_dict(raw))
        except (KeyError, ValueError) as e:
            print(f"Warning: Event '{raw.get('id', 'unknown')}' invalid ({e}), skipping.", file=sys.stderr)
    return valid
