// Decision Trace Viewer - Graph rendering + version scrubber

const canvas = document.getElementById('graph-canvas');
const ctx = canvas.getContext('2d');
const scrubber = document.getElementById('version-scrubber');
const versionLabel = document.getElementById('version-label');
const scrubberCurrent = document.getElementById('scrubber-current');
const scrubberMin = document.getElementById('scrubber-min');
const scrubberMax = document.getElementById('scrubber-max');
const tracesList = document.getElementById('traces-list');

let currentGraph = { nodes: [], edges: [] };
let nodePositions = {};
let maxVersion = 0;
let allTraces = [];
let hoveredNode = null;
let selectedNode = null;
let viewMode = 'raw'; // 'raw' or 'sanitized'

// Force-directed layout state
let simulation = null;
let nodeVelocities = {};

function resizeCanvas() {
  const rect = canvas.parentElement.getBoundingClientRect();
  canvas.width = rect.width * devicePixelRatio;
  canvas.height = (rect.height - 60) * devicePixelRatio; // scrubber space
  canvas.style.width = rect.width + 'px';
  canvas.style.height = (rect.height - 60) + 'px';
  ctx.scale(devicePixelRatio, devicePixelRatio);
}

async function init() {
  resizeCanvas();
  window.addEventListener('resize', () => { resizeCanvas(); draw(); });

  // Load versions
  const versions = await fetch('/api/versions').then(r => r.json());
  maxVersion = versions.length > 0 ? Math.max(...versions.map(v => v.version)) : 0;

  scrubber.min = 0;
  scrubber.max = maxVersion;
  scrubber.value = maxVersion;
  scrubberMin.textContent = 'v0';
  scrubberMax.textContent = `v${maxVersion}`;

  // Load traces
  allTraces = await fetch(`/api/traces?sanitized=${viewMode === 'sanitized'}`).then(r => r.json());
  renderTraces(allTraces);

  // Load current graph
  await loadVersion(maxVersion);

  scrubber.addEventListener('input', async () => {
    const v = parseInt(scrubber.value);
    scrubberCurrent.textContent = `v${v}`;
    await loadVersion(v);
  });

  canvas.addEventListener('mousemove', onMouseMove);
  canvas.addEventListener('click', onClick);
}

// View mode toggle (exposed to window for onclick)
window.setViewMode = async function(mode) {
  viewMode = mode;
  document.getElementById('btn-raw').classList.toggle('active', mode === 'raw');
  document.getElementById('btn-sanitized').classList.toggle('active', mode === 'sanitized');
  allTraces = await fetch(`/api/traces?sanitized=${mode === 'sanitized'}`).then(r => r.json());
  renderTraces(allTraces);
  await loadVersion(parseInt(scrubber.value));
};

async function loadVersion(version) {
  const san = viewMode === 'sanitized' ? '?sanitized=true' : '';
  const url = version === 0 ? `/api/ontology/0${san}` : `/api/ontology/${version}${san}`;
  try {
    const data = await fetch(url).then(r => r.json());
    currentGraph = data;
    versionLabel.textContent = `v${data.version} | ${data.nodes.length} nodes, ${data.edges.length} edges`;
    scrubberCurrent.textContent = `v${data.version}`;
    layoutGraph();
    draw();
  } catch (e) {
    currentGraph = { nodes: [], edges: [] };
    versionLabel.textContent = `v${version} (empty)`;
    draw();
  }
}

function layoutGraph() {
  // Simple force-directed layout
  const w = canvas.width / devicePixelRatio;
  const h = (canvas.height / devicePixelRatio);
  const cx = w / 2;
  const cy = h / 2;
  const nodes = currentGraph.nodes;

  // Initialize positions (keep existing if node already positioned)
  nodes.forEach((n, i) => {
    if (!nodePositions[n.id]) {
      const angle = (i / nodes.length) * Math.PI * 2;
      const r = Math.min(w, h) * 0.3;
      nodePositions[n.id] = {
        x: cx + r * Math.cos(angle) + (Math.random() - 0.5) * 40,
        y: cy + r * Math.sin(angle) + (Math.random() - 0.5) * 40,
        vx: 0, vy: 0,
      };
    }
  });

  // Run simple force simulation (50 iterations)
  for (let iter = 0; iter < 80; iter++) {
    // Repulsion between all nodes
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = nodePositions[nodes[i].id];
        const b = nodePositions[nodes[j].id];
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const dist = Math.max(Math.sqrt(dx * dx + dy * dy), 1);
        const force = 5000 / (dist * dist);
        const fx = (dx / dist) * force;
        const fy = (dy / dist) * force;
        a.vx -= fx; a.vy -= fy;
        b.vx += fx; b.vy += fy;
      }
    }

    // Attraction along edges
    currentGraph.edges.forEach(e => {
      const a = nodePositions[e.source];
      const b = nodePositions[e.target];
      if (!a || !b) return;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.sqrt(dx * dx + dy * dy);
      const force = (dist - 120) * 0.01;
      const fx = (dx / Math.max(dist, 1)) * force;
      const fy = (dy / Math.max(dist, 1)) * force;
      a.vx += fx; a.vy += fy;
      b.vx -= fx; b.vy -= fy;
    });

    // Center gravity
    nodes.forEach(n => {
      const p = nodePositions[n.id];
      p.vx += (cx - p.x) * 0.005;
      p.vy += (cy - p.y) * 0.005;
    });

    // Apply velocities with damping
    nodes.forEach(n => {
      const p = nodePositions[n.id];
      p.vx *= 0.85;
      p.vy *= 0.85;
      p.x += p.vx;
      p.y += p.vy;
      // Keep in bounds
      p.x = Math.max(60, Math.min(w - 60, p.x));
      p.y = Math.max(40, Math.min(h - 40, p.y));
    });
  }
}

function draw() {
  const w = canvas.width / devicePixelRatio;
  const h = canvas.height / devicePixelRatio;

  ctx.clearRect(0, 0, w, h);

  if (currentGraph.nodes.length === 0) {
    ctx.fillStyle = '#555';
    ctx.font = '14px -apple-system, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('Empty graph. Scrub to a version with data, or run ingest.', w / 2, h / 2);
    return;
  }

  // Draw edges
  currentGraph.edges.forEach(e => {
    const from = nodePositions[e.source];
    const to = nodePositions[e.target];
    if (!from || !to) return;

    const weight = e.weight || 0.5;
    const isHighlighted = selectedNode && (e.source === selectedNode || e.target === selectedNode);

    ctx.beginPath();
    ctx.moveTo(from.x, from.y);
    ctx.lineTo(to.x, to.y);
    ctx.strokeStyle = isHighlighted ? `rgba(68, 255, 153, ${weight})` : `rgba(100, 100, 120, ${weight * 0.8})`;
    ctx.lineWidth = isHighlighted ? 2.5 : 1.5;
    ctx.stroke();

    // Arrow
    const angle = Math.atan2(to.y - from.y, to.x - from.x);
    const arrowLen = 8;
    const midX = (from.x + to.x) / 2;
    const midY = (from.y + to.y) / 2;
    ctx.beginPath();
    ctx.moveTo(midX + arrowLen * Math.cos(angle - 0.4), midY + arrowLen * Math.sin(angle - 0.4));
    ctx.lineTo(midX, midY);
    ctx.lineTo(midX + arrowLen * Math.cos(angle + 0.4), midY + arrowLen * Math.sin(angle + 0.4));
    ctx.strokeStyle = isHighlighted ? '#4f9' : '#556';
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Weight label
    ctx.fillStyle = '#666';
    ctx.font = '10px monospace';
    ctx.textAlign = 'center';
    ctx.fillText(weight.toFixed(2), midX, midY - 6);
  });

  // Draw nodes
  currentGraph.nodes.forEach(n => {
    const p = nodePositions[n.id];
    if (!p) return;

    const isHovered = hoveredNode === n.id;
    const isSelected = selectedNode === n.id;
    const radius = isHovered || isSelected ? 10 : 7;

    ctx.beginPath();
    ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
    ctx.fillStyle = isSelected ? '#4f9' : isHovered ? '#6fb' : '#3a7';
    ctx.fill();
    ctx.strokeStyle = '#222';
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Label
    ctx.fillStyle = isHovered || isSelected ? '#fff' : '#bbb';
    ctx.font = `${isHovered || isSelected ? 12 : 11}px -apple-system, sans-serif`;
    ctx.textAlign = 'center';
    const label = n.id.replace(/_/g, ' ');
    ctx.fillText(label, p.x, p.y - radius - 6);
  });
}

function getNodeAt(x, y) {
  for (const n of currentGraph.nodes) {
    const p = nodePositions[n.id];
    if (!p) continue;
    const dx = x - p.x;
    const dy = y - p.y;
    if (dx * dx + dy * dy < 144) return n.id; // 12px radius
  }
  return null;
}

function onMouseMove(e) {
  const rect = canvas.getBoundingClientRect();
  const x = e.clientX - rect.left;
  const y = e.clientY - rect.top;
  const node = getNodeAt(x, y);
  if (node !== hoveredNode) {
    hoveredNode = node;
    canvas.style.cursor = node ? 'pointer' : 'default';
    draw();
  }
}

function onClick(e) {
  const rect = canvas.getBoundingClientRect();
  const x = e.clientX - rect.left;
  const y = e.clientY - rect.top;
  const node = getNodeAt(x, y);
  selectedNode = node === selectedNode ? null : node;
  draw();
  // Filter traces by selected node
  if (selectedNode) {
    const filtered = allTraces.filter(t =>
      t.decision.toLowerCase().includes(selectedNode.replace(/_/g, ' ').toLowerCase()) ||
      t.reasoning.some(r => r.toLowerCase().includes(selectedNode.replace(/_/g, ' ').toLowerCase()))
    );
    renderTraces(filtered.length > 0 ? filtered : allTraces);
  } else {
    renderTraces(allTraces);
  }
}

function renderTraces(traces) {
  if (traces.length === 0) {
    tracesList.innerHTML = '<div class="empty">No traces yet. Run ingest first.</div>';
    return;
  }
  tracesList.innerHTML = traces.map(t => `
    <div class="trace-card">
      <div class="decision">${escapeHtml(t.decision)}</div>
      <div class="meta">${escapeHtml(t.actor || 'unknown')} | ${t.timestamp.substring(0, 10)}</div>
      ${t.reasoning.length > 0 ? `
        <div class="reasoning">
          ${t.reasoning.map(r => `<div>- ${escapeHtml(r)}</div>`).join('')}
        </div>
      ` : ''}
      <button class="share-btn" onclick="shareTrace('${t.id}', this)">Share</button>
      <div class="share-link" id="share-${t.id}"></div>
    </div>
  `).join('');
}

window.shareTrace = async function(traceId, btn) {
  btn.textContent = 'Creating...';
  try {
    const res = await fetch(`/api/share/${traceId}`, { method: 'POST' });
    const data = await res.json();
    const fullUrl = `${window.location.origin}${data.url}`;
    const el = document.getElementById(`share-${traceId}`);
    el.textContent = fullUrl;
    await navigator.clipboard.writeText(fullUrl).catch(() => {});
    btn.textContent = 'Copied!';
    setTimeout(() => { btn.textContent = 'Share'; }, 2000);
  } catch (e) {
    btn.textContent = 'Error';
    setTimeout(() => { btn.textContent = 'Share'; }, 2000);
  }
};

function escapeHtml(s) {
  const div = document.createElement('div');
  div.textContent = s;
  return div.innerHTML;
}

init();
