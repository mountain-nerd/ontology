"""SQLite persistence layer. Single source of truth for all data."""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .models import DecisionTrace, Event, GraphDelta

DEFAULT_DB_PATH = "ontology.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    type TEXT NOT NULL,
    entity_ids TEXT NOT NULL,
    actor TEXT,
    action TEXT,
    notes TEXT,
    timestamp TEXT NOT NULL,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decision_traces (
    id TEXT PRIMARY KEY,
    events TEXT NOT NULL,
    decision TEXT NOT NULL,
    reasoning TEXT NOT NULL,
    actor TEXT,
    timestamp TEXT NOT NULL,
    contributing_events_ordered TEXT,
    confidence REAL
);

CREATE TABLE IF NOT EXISTS graph_deltas (
    version INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    decision_trace_id TEXT,
    delta TEXT NOT NULL,
    snapshot_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shared_tokens (
    token TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS graph_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    version INTEGER NOT NULL,
    graph_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class Database:
    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        self._conn: sqlite3.Connection | None = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            try:
                self._conn = sqlite3.connect(self.db_path)
                self._conn.row_factory = sqlite3.Row
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.executescript(SCHEMA)
            except sqlite3.OperationalError as e:
                print(f"Error: Cannot open database at {self.db_path}: {e}", file=sys.stderr)
                raise SystemExit(1)
        return self._conn

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None

    # -- Events --

    def insert_event(self, event: Event) -> bool:
        """Insert an event. Returns False if duplicate ID (skipped)."""
        try:
            self.conn.execute(
                "INSERT INTO events (id, source, type, entity_ids, actor, action, notes, timestamp, ingested_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event.id,
                    event.source,
                    event.type,
                    json.dumps(event.entity_ids),
                    event.actor,
                    event.action,
                    event.notes,
                    event.timestamp.isoformat(),
                    datetime.now(tz=None).isoformat(),
                ),
            )
            self.conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def get_events(self) -> list[Event]:
        rows = self.conn.execute("SELECT * FROM events ORDER BY timestamp").fetchall()
        return [self._row_to_event(r) for r in rows]

    def _row_to_event(self, row: sqlite3.Row) -> Event:
        return Event(
            id=row["id"],
            source=row["source"],
            type=row["type"],
            entity_ids=json.loads(row["entity_ids"]),
            actor=row["actor"],
            action=row["action"],
            notes=row["notes"],
            timestamp=datetime.fromisoformat(row["timestamp"]),
        )

    # -- Decision Traces --

    def insert_trace(self, trace: DecisionTrace):
        self.conn.execute(
            "INSERT OR REPLACE INTO decision_traces "
            "(id, events, decision, reasoning, actor, timestamp, contributing_events_ordered, confidence) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                trace.id,
                json.dumps(trace.events),
                trace.decision,
                json.dumps(trace.reasoning),
                trace.actor,
                trace.timestamp.isoformat(),
                json.dumps(trace.contributing_events_ordered),
                trace.confidence,
            ),
        )
        self.conn.commit()

    def get_traces(self) -> list[DecisionTrace]:
        rows = self.conn.execute("SELECT * FROM decision_traces ORDER BY timestamp").fetchall()
        return [self._row_to_trace(r) for r in rows]

    def get_trace(self, trace_id: str) -> DecisionTrace | None:
        row = self.conn.execute("SELECT * FROM decision_traces WHERE id = ?", (trace_id,)).fetchone()
        return self._row_to_trace(row) if row else None

    def _row_to_trace(self, row: sqlite3.Row) -> DecisionTrace:
        return DecisionTrace(
            id=row["id"],
            events=json.loads(row["events"]),
            decision=row["decision"],
            reasoning=json.loads(row["reasoning"]),
            actor=row["actor"],
            timestamp=datetime.fromisoformat(row["timestamp"]),
            contributing_events_ordered=json.loads(row["contributing_events_ordered"]) if row["contributing_events_ordered"] else [],
            confidence=row["confidence"],
        )

    # -- Graph Deltas --

    def insert_delta(self, delta: GraphDelta) -> int:
        """Insert a delta. Returns the auto-assigned version number."""
        cursor = self.conn.execute(
            "INSERT INTO graph_deltas (timestamp, decision_trace_id, delta, snapshot_hash) "
            "VALUES (?, ?, ?, ?)",
            (
                delta.timestamp.isoformat(),
                delta.decision_trace_id,
                json.dumps(delta.to_dict()),
                delta.snapshot_hash,
            ),
        )
        self.conn.commit()
        return cursor.lastrowid

    def get_deltas(self, up_to_version: int | None = None) -> list[GraphDelta]:
        if up_to_version is not None:
            rows = self.conn.execute(
                "SELECT * FROM graph_deltas WHERE version <= ? ORDER BY version", (up_to_version,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM graph_deltas ORDER BY version").fetchall()
        return [self._row_to_delta(r) for r in rows]

    def get_latest_version(self) -> int:
        row = self.conn.execute("SELECT MAX(version) as v FROM graph_deltas").fetchone()
        return row["v"] or 0

    def _row_to_delta(self, row: sqlite3.Row) -> GraphDelta:
        d = json.loads(row["delta"])
        delta = GraphDelta.from_dict(d)
        delta.version = row["version"]
        return delta

    # -- Graph State (cached current graph) --

    def save_graph_state(self, version: int, graph_json: str):
        self.conn.execute(
            "INSERT OR REPLACE INTO graph_state (id, version, graph_json, updated_at) "
            "VALUES (1, ?, ?, ?)",
            (version, graph_json, datetime.now(tz=None).isoformat()),
        )
        self.conn.commit()

    def get_graph_state(self) -> tuple[int, str] | None:
        """Returns (version, graph_json) or None if no state exists."""
        row = self.conn.execute("SELECT version, graph_json FROM graph_state WHERE id = 1").fetchone()
        if row:
            return row["version"], row["graph_json"]
        return None

    # -- Shared Tokens --

    def create_shared_token(self, trace_id: str, ttl_days: int = 30) -> str:
        """Create a shareable token for a decision trace. Returns the token."""
        import secrets
        token = secrets.token_urlsafe(32)
        now = datetime.now(tz=None)
        expires = now + timedelta(days=ttl_days)
        self.conn.execute(
            "INSERT INTO shared_tokens (token, trace_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, trace_id, now.isoformat(), expires.isoformat()),
        )
        self.conn.commit()
        return token

    def get_shared_token(self, token: str) -> dict | None:
        """Look up a shared token. Returns None if not found, expired, or revoked."""
        row = self.conn.execute(
            "SELECT * FROM shared_tokens WHERE token = ? AND revoked = 0", (token,)
        ).fetchone()
        if not row:
            return None
        expires = datetime.fromisoformat(row["expires_at"])
        if datetime.now(tz=None) > expires:
            return None
        return {"token": row["token"], "trace_id": row["trace_id"],
                "created_at": row["created_at"], "expires_at": row["expires_at"]}

    def revoke_shared_token(self, token: str) -> bool:
        """Revoke a shared token. Returns True if found and revoked."""
        cursor = self.conn.execute(
            "UPDATE shared_tokens SET revoked = 1 WHERE token = ? AND revoked = 0", (token,)
        )
        self.conn.commit()
        return cursor.rowcount > 0
