"""FastAPI web server for the timeline viewer."""

from __future__ import annotations

from pathlib import Path

import logging

from fastapi import FastAPI, HTTPException, Header, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..db import Database
from ..graph import graph_from_json, graph_to_json, replay_deltas
from ..sanitize import sanitize_trace_dict, sanitize_graph_data
from ..connectors.webhook import WebhookConnector
from ..pipeline import IngestPipeline

logger = logging.getLogger(__name__)
app = FastAPI(title="Decision Trace Viewer")

# Webhook connectors registered at startup (configured via API or config)
_webhook_connectors: dict[str, WebhookConnector] = {}
_pipeline: IngestPipeline | None = None


def get_pipeline() -> IngestPipeline:
    global _pipeline
    if _pipeline is None:
        _pipeline = IngestPipeline(Database())
    return _pipeline


def register_webhook_connector(name: str, secret: str, mapping_path: Path | None = None):
    """Register a webhook connector for receiving inbound events."""
    connector = WebhookConnector(name=name, config={"webhook_secret": secret}, mapping_path=mapping_path)
    _webhook_connectors[name] = connector
    get_pipeline().register_connector(connector)

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
async def index():
    html_file = STATIC_DIR / "index.html"
    return html_file.read_text()


@app.get("/api/ontology")
async def get_current_ontology(sanitized: bool = Query(False)):
    """Return the current graph state."""
    db = Database()
    state = db.get_graph_state()
    db.close()
    if not state:
        return {"version": 0, "nodes": [], "edges": []}
    version, graph_json = state
    data = _graph_json_to_api(version, graph_json)
    return sanitize_graph_data(data) if sanitized else data


@app.get("/api/ontology/{version}")
async def get_ontology_at_version(version: int, sanitized: bool = Query(False)):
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
    data = _graph_json_to_api(version, graph_to_json(G))
    return sanitize_graph_data(data) if sanitized else data


@app.get("/api/traces")
async def get_traces(sanitized: bool = Query(False)):
    """Return all decision traces."""
    db = Database()
    traces = db.get_traces()
    db.close()
    trace_dicts = [t.to_dict() for t in traces]
    if sanitized:
        trace_dicts = [sanitize_trace_dict(t) for t in trace_dicts]
    return trace_dicts


@app.get("/api/trace/{trace_id}")
async def get_trace(trace_id: str, sanitized: bool = Query(False)):
    """Return a single decision trace."""
    db = Database()
    trace = db.get_trace(trace_id)
    db.close()
    if not trace:
        raise HTTPException(status_code=404, detail=f"Trace {trace_id} not found")
    d = trace.to_dict()
    return sanitize_trace_dict(d) if sanitized else d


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


# -- Sharing endpoints --

@app.post("/api/share/{trace_id}")
async def create_share_link(trace_id: str):
    """Create a shareable URL for a decision trace."""
    db = Database()
    trace = db.get_trace(trace_id)
    if not trace:
        db.close()
        raise HTTPException(status_code=404, detail=f"Trace {trace_id} not found")
    token = db.create_shared_token(trace_id)
    db.close()
    return {"token": token, "url": f"/shared/{token}"}


@app.get("/shared/{token}", response_class=HTMLResponse)
async def shared_trace_view(token: str):
    """View a shared decision trace (always sanitized)."""
    db = Database()
    token_data = db.get_shared_token(token)
    if not token_data:
        db.close()
        raise HTTPException(status_code=404, detail="Invalid or expired share link")
    trace = db.get_trace(token_data["trace_id"])
    db.close()
    if not trace:
        raise HTTPException(status_code=404, detail="Trace no longer exists")

    sanitized = sanitize_trace_dict(trace.to_dict())
    return _render_shared_trace(sanitized, token_data["expires_at"])


@app.get("/api/shared/{token}")
async def shared_trace_api(token: str):
    """API endpoint for shared trace (always sanitized)."""
    db = Database()
    token_data = db.get_shared_token(token)
    if not token_data:
        db.close()
        raise HTTPException(status_code=404, detail="Invalid or expired share link")
    trace = db.get_trace(token_data["trace_id"])
    db.close()
    if not trace:
        raise HTTPException(status_code=404, detail="Trace no longer exists")
    return sanitize_trace_dict(trace.to_dict())


def _graph_json_to_api(version: int, graph_json: str) -> dict:
    """Convert NetworkX JSON to a simpler API format."""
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


def _render_shared_trace(trace: dict, expires_at: str) -> str:
    """Render a minimal HTML page for a shared decision trace."""
    reasoning_html = "".join(
        f"<li>{r}</li>" for r in trace.get("reasoning", [])
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Decision Trace: {trace['decision'][:60]}</title>
<style>
  body {{ font-family: -apple-system, system-ui, sans-serif; background: #0a0a0a;
         color: #e0e0e0; max-width: 640px; margin: 40px auto; padding: 0 20px; }}
  .card {{ background: #151515; border: 1px solid #222; border-radius: 12px;
           padding: 24px; }}
  h1 {{ font-size: 20px; font-weight: 500; margin-bottom: 8px; }}
  .meta {{ color: #888; font-size: 13px; margin-bottom: 16px; }}
  .reasoning {{ border-top: 1px solid #222; padding-top: 16px; margin-top: 16px; }}
  .reasoning h2 {{ font-size: 14px; color: #888; text-transform: uppercase;
                   letter-spacing: 0.05em; margin-bottom: 8px; }}
  .reasoning li {{ margin-bottom: 6px; font-size: 14px; color: #bbb; }}
  .badge {{ display: inline-block; background: #1a3a1a; color: #4f9; font-size: 11px;
            padding: 2px 8px; border-radius: 4px; margin-bottom: 12px; }}
  .footer {{ color: #555; font-size: 11px; margin-top: 24px; text-align: center; }}
</style>
</head>
<body>
<div class="card">
  <div class="badge">Sanitized view</div>
  <h1>{trace['decision']}</h1>
  <div class="meta">
    Actor: {trace.get('actor', 'unknown')} |
    Date: {trace['timestamp'][:10]}
  </div>
  {f'<div class="reasoning"><h2>Reasoning</h2><ul>{reasoning_html}</ul></div>' if reasoning_html else ''}
</div>
<div class="footer">
  Shared decision trace. Expires {expires_at[:10]}.
  Powered by Decision Trace Viewer.
</div>
</body>
</html>"""


# -- Webhook receiver endpoints --

@app.post("/api/webhook/{connector_name}")
async def receive_webhook(connector_name: str, request: Request,
                          x_signature: str = Header(None, alias="X-Hub-Signature-256")):
    """Receive an inbound webhook event from an external system."""
    connector = _webhook_connectors.get(connector_name)
    if not connector:
        raise HTTPException(status_code=404, detail=f"No webhook connector registered for '{connector_name}'")

    body = await request.body()

    # Verify HMAC signature if provided
    if x_signature:
        if not connector.verify_signature(body, x_signature):
            raise HTTPException(status_code=401, detail="Invalid webhook signature")
    elif connector._secret:
        raise HTTPException(status_code=401, detail="Webhook signature required but not provided")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    event = connector.receive_payload(payload)
    if event:
        # Process through the pipeline immediately
        pipeline = get_pipeline()
        result = pipeline.process_events([event])
        return {"accepted": True, "event_id": event.id, **result}
    else:
        return {"accepted": False, "reason": "Event could not be mapped (missing entity IDs)"}


@app.get("/api/connectors/health")
async def connectors_health():
    """Health check for all registered connectors."""
    pipeline = get_pipeline()
    results = await pipeline.registry.health_check_all()
    return results


@app.post("/api/connectors/register")
async def register_connector_api(name: str = Query(...), secret: str = Query("")):
    """Register a new webhook connector via API."""
    if name in _webhook_connectors:
        return {"status": "already_registered", "name": name}
    register_webhook_connector(name, secret)
    return {"status": "registered", "name": name, "endpoint": f"/api/webhook/{name}"}
