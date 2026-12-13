"""Read-only operations, storage, ecosystem, and multi-device observability for Second Brain."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sb.retention_gc import storage_summary

_USER_UNITS: tuple[tuple[str, str], ...] = (
    ("second-brain-web", "second-brain-web.service"),
    ("sb-mcp-broker", "second-brain-mcp-broker.socket"),
    ("sb-cli-broker", "second-brain-cli-broker.socket"),
    ("sb-company-reader", "second-brain-company-reader.socket"),
    ("jarvis-phone-gateway", "jm-jarvis-phone-gateway.service"),
    ("core5-api", "core5-api.service"),
    ("core5-web", "core5-web.service"),
    ("core5-jarvis-reader", "core5-jarvis-candidate-reader.service"),
    ("core5-mail-reader", "core5-mail-reader.service"),
    ("price-api", "price-api.service"),
    ("doriterm-host", "doriface-host.service"),
)

_SYSTEM_UNITS: tuple[tuple[str, str], ...] = (
    ("jarvis-authority", "jm-jarvis.service"),
    ("jarvis-dashboard", "jm-jarvis-dashboard.service"),
)


def _state_root() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local/state") / "second-brain"


def _share_root() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local/share") / "second-brain"


def _read_json_file(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _systemctl_state(unit: str, *, system: bool = False) -> str:
    cmd = ["systemctl", "is-active", unit] if system else ["systemctl", "--user", "is-active", unit]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1.5, check=False)
    except (OSError, subprocess.SubprocessError):
        return "unavailable"
    state = (proc.stdout or proc.stderr).strip().splitlines()
    return state[0] if state else "unknown"


_INFRA_HOSTNAMES: frozenset[str] = frozenset({"funnel-ingress-node", "localhost"})


def _parse_tailscale_devices(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract real user devices from `tailscale status --json`, excluding Funnel ingress nodes."""
    devices: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    self_node = payload.get("Self")
    if isinstance(self_node, dict):
        node_id = str(self_node.get("ID", "self"))
        seen_ids.add(node_id)
        devices.append(
            {
                "name": str(self_node.get("HostName", "self")),
                "os": str(self_node.get("OS", "")),
                "online": bool(self_node.get("Online", True)),
                "self": True,
            }
        )
    peers = payload.get("Peer")
    if isinstance(peers, dict):
        for peer_key, peer in peers.items():
            if not isinstance(peer, dict):
                continue
            hostname = str(peer.get("HostName", "unknown"))
            dns_name = str(peer.get("DNSName", ""))
            if (
                hostname in _INFRA_HOSTNAMES
                or hostname.startswith("funnel-ingress")
                or dns_name.startswith("funnel-ingress")
            ):
                continue
            node_id = str(peer.get("ID", peer_key))
            if node_id in seen_ids:
                continue
            seen_ids.add(node_id)
            devices.append(
                {
                    "name": hostname,
                    "os": str(peer.get("OS", "")),
                    "online": bool(peer.get("Online", False)),
                    "self": False,
                }
            )
    devices.sort(key=lambda item: (not item["self"], not item["online"], item["name"]))
    return devices


def _tailscale_devices() -> list[dict[str, Any]]:
    try:
        proc = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        payload = json.loads(proc.stdout)
    except ValueError:
        return []
    if not isinstance(payload, dict):
        return []
    return _parse_tailscale_devices(payload)


def _vector_chunks_count(share_root: Path) -> int | None:
    db_path = share_root / "vault" / ".sb" / "vectors.db"
    if not db_path.is_file():
        return None
    try:
        with closing(sqlite3.connect(f"file:{db_path.resolve()}?mode=ro", uri=True)) as conn:
            has_record_vectors = conn.execute(
                "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'record_vectors'"
            ).fetchone()
            query = "SELECT COUNT(*) FROM chunks"
            if has_record_vectors is not None:
                query = "SELECT COUNT(*) FROM record_vectors"
            row = conn.execute(query).fetchone()
            return int(row[0]) if row is not None else 0
    except (OSError, sqlite3.Error):
        return None


def _disk_usage_summary(path: Path) -> dict[str, float] | None:
    target = path if path.exists() else path.parent
    if not target.exists():
        return None
    try:
        usage = shutil.disk_usage(target)
    except OSError:
        return None
    pct = round((usage.used / usage.total) * 100.0, 1) if usage.total > 0 else 0.0
    return {
        "free_gb": round(usage.free / (1024**3), 1),
        "total_gb": round(usage.total / (1024**3), 1),
        "used_pct": pct,
    }


def collect_ops_overview(
    *,
    state_root: Path | None = None,
    share_root: Path | None = None,
    backup_root: Path | None = None,
    refresh_receipt_path: Path | None = None,
    probe_system: bool = True,
) -> dict[str, Any]:
    """Return a read-only operations snapshot for SB, storage, backlog, ecosystem, and devices."""
    state = state_root if state_root is not None else _state_root()
    share = share_root if share_root is not None else _share_root()

    release_manifest = _read_json_file(state / "app" / "current" / "release-manifest.json")
    refresh_receipt = _read_json_file(refresh_receipt_path or state / "refresh-receipt.json")
    company_backlog = _read_json_file(state / "company-backlog-monitor" / "latest.json")
    storage = storage_summary(state, share, backup_root=backup_root)

    from sb.mental_models import mental_models_summary
    from sb.observations import observations_summary
    from sb.ontology_bridge import ontology_state_summary
    from sb.semantic_onnx import default_models_dir, semantic_index_path, semantic_index_summary

    env_ont = os.environ.get("SB_ONTOLOGY_STATE_PATH", "").strip()
    ont_path = Path(env_ont).expanduser() if env_ont else state / "ontology-state.json"
    ontology_info = ontology_state_summary(ont_path)
    semantic_info = semantic_index_summary(semantic_index_path(state), models_dir=default_models_dir(state))
    observations_info = observations_summary(state_root=state)
    mental_models_info = mental_models_summary(state_root=state)

    services: list[dict[str, str]] = []
    devices: list[dict[str, Any]] = []
    if probe_system:
        for label, unit in _SYSTEM_UNITS:
            services.append({"name": label, "unit": unit, "scope": "system", "state": _systemctl_state(unit, system=True)})
        for label, unit in _USER_UNITS:
            services.append({"name": label, "unit": unit, "scope": "user", "state": _systemctl_state(unit, system=False)})
        devices = _tailscale_devices()

    return {
        "observed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "release": {
            "release_id": release_manifest.get("release_id") if release_manifest else None,
            "source_commit": release_manifest.get("source_commit") if release_manifest else None,
            "contract_profile": release_manifest.get("contract_profile") if release_manifest else None,
        },
        "refresh": refresh_receipt.get("receipt") if isinstance(refresh_receipt, dict) else None,
        "storage": {
            "releases_count": storage.releases_count,
            "releases_mb": round(storage.releases_bytes / (1024 * 1024), 1),
            "backup_sets_count": storage.backup_sets_count,
            "backups_mb": round(storage.backups_bytes / (1024 * 1024), 1),
            "vault_generations_count": storage.vault_generations_count,
            "vectors_chunks": _vector_chunks_count(share),
            "disk": _disk_usage_summary(state),
        },
        "company_backlog": company_backlog,
        "ontology": ontology_info,
        "semantic_onnx": semantic_info,
        "observations": observations_info,
        "mental_models": mental_models_info,
        "ecosystem": services,
        "devices": devices,
        "capabilities": {
            "supersede_schema_7": True,
            "recall_intent": True,
            "ontology_bridge": True,
            "retention_gc": True,
            "semantic_onnx": True,
            "recall_4way": True,
            "observations": True,
            "mental_models": True,
            "reflect": True,
            "memory_defense": True,
            "agent_hooks": True,
        },
    }


def render_ops_dashboard_html() -> str:
    """Self-contained dark-mode operations & ecosystem observability dashboard."""
    return """<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Second Brain · Operations & Ecosystem</title>
  <style>
    :root { --bg:#0d1117; --card:#161b22; --border:#30363d; --text:#e6edf3; --muted:#8b949e; --ok:#3fb950; --warn:#d29922; --bad:#f85149; --accent:#58a6ff; }
    * { box-sizing:border-box; }
    body { margin:0; font-family:system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--text); line-height:1.45; }
    header { display:flex; justify-content:space-between; align-items:center; padding:16px 24px; border-bottom:1px solid var(--border); background:var(--card); }
    header h1 { margin:0; font-size:18px; }
    header nav a, header button { color:var(--accent); background:none; border:1px solid var(--border); border-radius:6px; padding:6px 12px; text-decoration:none; cursor:pointer; font-size:13px; margin-left:8px; }
    main { max-width:1180px; margin:20px auto; padding:0 16px 40px; display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:16px; }
    .card { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:16px; }
    .card h2 { margin:0 0 12px; font-size:15px; color:var(--accent); }
    .kv { display:flex; justify-content:space-between; padding:4px 0; border-bottom:1px solid #21262d; font-size:13px; }
    .kv:last-child { border-bottom:none; }
    .badge { padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; }
    .ok { background:rgba(63,185,80,.18); color:var(--ok); }
    .warn { background:rgba(210,153,34,.18); color:var(--warn); }
    .bad { background:rgba(248,81,73,.18); color:var(--bad); }
    .muted { color:var(--muted); font-size:12px; }
    input { width:100%; padding:8px 10px; border-radius:6px; border:1px solid var(--border); background:#0d1117; color:var(--text); margin-bottom:8px; }
    pre { background:#0d1117; border:1px solid var(--border); border-radius:6px; padding:10px; font-size:12px; overflow:auto; max-height:220px; }
  </style>
</head>
<body>
  <header>
    <h1>Second Brain · Operations &amp; Ecosystem</h1>
    <div>
      <a href="/">Main App</a>
      <button id="refreshBtn" type="button">Refresh</button>
    </div>
  </header>
  <main>
    <section class="card"><h2>Release &amp; Refresh</h2><div id="releaseBox" class="muted">Loading…</div></section>
    <section class="card"><h2>Storage &amp; Retention GC</h2><div id="storageBox" class="muted">Loading…</div></section>
    <section class="card"><h2>Company Mail Backlog</h2><div id="backlogBox" class="muted">Loading…</div></section>
    <section class="card"><h2>Ecosystem (JARVIS · CRM · Price · SB)</h2><div id="ecoBox" class="muted">Loading…</div></section>
    <section class="card"><h2>Multi-Device (Tailscale)</h2><div id="devBox" class="muted">Loading…</div></section>
    <section class="card">
      <h2>Ontology Knowledge Graph</h2>
      <div id="ontStatsBox" class="muted">Loading…</div>
      <input id="ontInput" placeholder="온톨로지 그래프 검색 (예: 견적, 프로젝트, 고객)" value="견적" style="margin-top:10px">
      <button id="ontBtn" type="button" style="color:var(--text);background:#21262d;border:1px solid var(--border);border-radius:6px;padding:6px 12px;cursor:pointer;">Query Graph</button>
      <pre id="ontOut">Ready.</pre>
    </section>
    <section class="card">
      <h2>Cognitive Memory (ONNX · 4-Way · Reflect)</h2>
      <div id="cogStatsBox" class="muted">Loading…</div>
      <input id="cogInput" placeholder="4-Way Recall / Reflect 질의 (예: 지난주 견적, JARVIS 연계)" value="견적" style="margin-top:10px">
      <div style="display:flex;gap:8px;margin-bottom:8px;">
        <button id="recall4Btn" type="button" style="color:var(--text);background:#21262d;border:1px solid var(--border);border-radius:6px;padding:6px 12px;cursor:pointer;">4-Way Recall</button>
        <button id="reflectBtn" type="button" style="color:var(--text);background:#21262d;border:1px solid var(--border);border-radius:6px;padding:6px 12px;cursor:pointer;">Reflect</button>
      </div>
      <pre id="cogOut">Ready.</pre>
    </section>
    <section class="card">
      <h2>Recall Intent Inspector</h2>
      <input id="intentInput" placeholder="예: 보고서의 일정은?" value="보고서의 일정은?">
      <button id="intentBtn" type="button" style="color:var(--text);background:#21262d;border:1px solid var(--border);border-radius:6px;padding:6px 12px;cursor:pointer;">Parse Variants</button>
      <pre id="intentOut">Ready.</pre>
    </section>
  </main>
  <script>
    const esc = (s) => String(s ?? '').replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
    const badge = (state) => {
      const ok = ['active','completed','CLEAR','online',true].includes(state);
      const warn = ['STALE','PENDING','inactive'].includes(state);
      const cls = ok ? 'ok' : (warn ? 'warn' : 'bad');
      return `<span class="badge ${cls}">${esc(state)}</span>`;
    };
    const kv = (k, v) => `<div class="kv"><span class="muted">${esc(k)}</span><span>${v}</span></div>`;
    async function api(path) {
      const token = localStorage.getItem('sb_token') || '';
      const headers = token ? {'Authorization': 'Bearer ' + token} : {};
      const response = await fetch(path, {headers});
      if (response.status === 401) {
        throw new Error('Save a valid token in the Main App.');
      }
      if (!response.ok) {
        throw new Error(`Request failed (HTTP ${response.status}).`);
      }
      return response.json();
    }
    async function load() {
      let d;
      try {
        d = await api('/api/ops/overview');
      } catch (error) {
        for (const id of ['releaseBox', 'storageBox', 'backlogBox', 'ecoBox', 'devBox']) {
          document.getElementById(id).textContent = error.message;
        }
        return;
      }
      document.getElementById('releaseBox').innerHTML =
        kv('Observed', esc(d.observed_at)) +
        kv('Release ID', esc((d.release.release_id || 'local').slice(0, 12))) +
        kv('Commit', esc((d.release.source_commit || 'n/a').slice(0, 10))) +
        kv('Refresh', d.refresh ? badge(d.refresh.state) + ' ' + esc(d.refresh.completed_at) : badge('none'));
      const st = d.storage;
      const diskText = st.disk ? `${st.disk.free_gb} GB free (${st.disk.used_pct}% used)` : 'n/a';
      const vecText = st.vectors_chunks === null ? 'n/a' : `${st.vectors_chunks} chunks`;
      document.getElementById('storageBox').innerHTML =
        kv('Releases', `${st.releases_count} (${st.releases_mb} MB)`) +
        kv('Backup Sets', `${st.backup_sets_count} (${st.backups_mb} MB)`) +
        kv('Vault Generations', `${st.vault_generations_count}`) +
        kv('Vector Index', esc(vecText)) +
        kv('Host Disk', esc(diskText));
      const bl = d.company_backlog;
      document.getElementById('backlogBox').innerHTML = bl
        ? kv('Status', badge(bl.status)) +
          kv('Pending Count', esc(bl.pending_count)) +
          kv('Last 24h', esc(bl.pending_received_last_24h)) +
          kv('Drain Authorized', badge(bl.drain_authorized ? 'active' : 'receive-only'))
        : '<div class="muted">No backlog snapshot found.</div>';
      document.getElementById('ecoBox').innerHTML = (d.ecosystem || []).map(s => kv(s.name, badge(s.state))).join('') || '<div class="muted">No systemd probes.</div>';
      document.getElementById('devBox').innerHTML = (d.devices || []).map(dev => kv(`${dev.name} (${dev.os})`, badge(dev.online ? 'online' : 'offline'))).join('') || '<div class="muted">No Tailscale peers.</div>';
      const ont = d.ontology || {};
      document.getElementById('ontStatsBox').innerHTML = ont.state_loaded
        ? kv('Status', badge('active')) +
          kv('Entities', esc(ont.entities_total)) +
          kv('Relations', esc(ont.relations_total)) +
          kv('Superseded', esc(ont.superseded_count)) +
          kv('Built At', esc(ont.built_at || 'n/a'))
        : kv('Status', badge('inactive')) + '<div class="muted">Run sb ontology build to generate state.</div>';
      const sem = d.semantic_onnx || {};
      const obs = d.observations || {};
      const mm = d.mental_models || {};
      document.getElementById('cogStatsBox').innerHTML =
        kv('ONNX Semantic', sem.state_loaded ? badge('active') + ` ${esc(sem.pages_total)} pages` : badge('inactive')) +
        kv('Reranker (hs-rerank-1)', badge(sem.reranker_ready ? 'active' : 'inactive')) +
        kv('Observations', obs.state_loaded ? badge('active') + ` ${esc(obs.active_total)} active` : badge('inactive')) +
        kv('Mental Models', mm.state_loaded ? badge('active') + ` ${esc(mm.refreshed_total)}/${esc(mm.models_total)}` : badge('inactive'));
    }
    async function runRecall4() {
      const q = document.getElementById('cogInput').value;
      const output = document.getElementById('cogOut');
      try {
        const res = await api('/api/recall4?limit=5&q=' + encodeURIComponent(q));
        output.textContent = JSON.stringify(res, null, 2);
      } catch (error) {
        output.textContent = error.message;
      }
    }
    async function runReflect() {
      const q = document.getElementById('cogInput').value;
      const output = document.getElementById('cogOut');
      try {
        const res = await api('/api/reflect?limit=5&q=' + encodeURIComponent(q));
        output.textContent = res.answer || JSON.stringify(res, null, 2);
      } catch (error) {
        output.textContent = error.message;
      }
    }
    async function runOntology() {
      const q = document.getElementById('ontInput').value;
      const output = document.getElementById('ontOut');
      try {
        const res = await api('/api/ontology/query?scope=vault&limit=5&q=' + encodeURIComponent(q));
        output.textContent = JSON.stringify(res, null, 2);
      } catch (error) {
        output.textContent = error.message;
      }
    }
    async function runIntent() {
      const q = document.getElementById('intentInput').value;
      const output = document.getElementById('intentOut');
      try {
        const intent = await api('/api/recall/intent?q=' + encodeURIComponent(q));
        output.textContent = JSON.stringify(intent, null, 2);
      } catch (error) {
        output.textContent = error.message;
      }
    }
    document.getElementById('refreshBtn').onclick = load;
    document.getElementById('intentBtn').onclick = runIntent;
    document.getElementById('ontBtn').onclick = runOntology;
    document.getElementById('recall4Btn').onclick = runRecall4;
    document.getElementById('reflectBtn').onclick = runReflect;
    load();
    runIntent();
    runOntology();
  </script>
</body>
</html>
"""
