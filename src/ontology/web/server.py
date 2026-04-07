"""FastAPI web server for the timeline viewer."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from ..db import Database
from ..graph import graph_from_json, graph_to_json, replay_deltas

app = FastAPI(title="Decision Trace Viewer")

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
async def index():
    html_file = STATIC_DIR / "index.html"
    return html_file.read_text()


@app.get("/api/ontology")
async def get_current_ontology():
    """Return the current graph state."""
    db = Database()
    state = db.get_graph_state()
    db.close()
    if not state:
        return {"version": 0, "nodes": [], "edges": []}
    version, graph_json = state
    return _graph_json_to_api(version, graph_json)


@app.get("/api/ontology/{version}")
async def get_ontology_at_version(version: int):
    """Return the graph state at a specific version."""
    db = Database()
    if version == 0:
        db.close()
        return {"version": 0, "nodes": [], "edges": []}
    latest = db.get_latest_version()
    if version > latest:
        db.close()
        raise HTTPException(status_code=404, detail=f"Version {version} not found (latest: {latest})")
    deltas = db.get_deltas(up_to_version=version)
    db.close()
    G = replay_deltas(deltas)
    import json
    return _graph_json_to_api(version, graph_to_json(G))


@app.get("/api/traces")
async def get_traces():
    """Return all decision traces."""
    db = Database()
    traces = db.get_traces()
    db.close()
    return [t.to_dict() for t in traces]


@app.get("/api/trace/{trace_id}")
async def get_trace(trace_id: str):
    """Return a single decision trace."""
    db = Database()
    trace = db.get_trace(trace_id)
    db.close()
    if not trace:
        raise HTTPException(status_code=404, detail=f"Trace {trace_id} not found")
    return trace.to_dict()


@app.get("/api/versions")
async def get_versions():
    """Return list of all delta versions with summary info."""
    db = Database()
    deltas = db.get_deltas()
    db.close()
    return [
        {
            "version": d.version,
            "timestamp": d.timestamp.isoformat(),
            "edges_added": len(d.edges_added),
            "edges_updated": len(d.edges_updated),
            "nodes_added": len(d.nodes_added),
            "trace_id": d.decision_trace_id,
        }
        for d in deltas
    ]


def _graph_json_to_api(version: int, graph_json: str) -> dict:
    """Convert NetworkX JSON to a simpler API format."""
    import json
    G = graph_from_json(graph_json)
    nodes = [{"id": n, **G.nodes[n]} for n in G.nodes]
    edges = [
        {
            "source": u,
            "target": v,
            "type": d.get("type", ""),
            "weight": d.get("weight", 0),
        }
        for u, v, d in G.edges(data=True)
    ]
    return {"version": version, "nodes": nodes, "edges": edges}
