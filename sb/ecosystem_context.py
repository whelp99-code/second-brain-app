"""Read-only cross-system ecosystem context aggregator for SB, JARVIS, Core5 CRM, and Price."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sb.observability import collect_ops_overview
from sb.ontology_bridge import ontology_state_summary


def ontology_state_path(*, state_root: Path | None = None) -> Path | None:
    """Return configured ontology state path, or default `<state_root>/ontology-state.json` if present."""
    raw = os.environ.get("SB_ONTOLOGY_STATE_PATH", "").strip()
    if raw:
        return Path(raw).expanduser()
    if state_root is not None:
        candidate = state_root / "ontology-state.json"
        if candidate.is_file():
            return candidate
    return None


def collect_ecosystem_context(
    *,
    state_root: Path | None = None,
    share_root: Path | None = None,
    backup_root: Path | None = None,
    refresh_receipt_path: Path | None = None,
    probe_system: bool = True,
) -> dict[str, Any]:
    """Assemble a read-only cross-system context summary across SB, JARVIS, Core5, and Price."""
    overview = collect_ops_overview(
        state_root=state_root,
        share_root=share_root,
        backup_root=backup_root,
        refresh_receipt_path=refresh_receipt_path,
        probe_system=probe_system,
    )
    services = overview.get("ecosystem", [])
    by_domain: dict[str, list[dict[str, str]]] = {
        "second_brain": [],
        "jarvis": [],
        "core5_crm": [],
        "price": [],
        "doriterm": [],
    }
    for svc in services:
        name = str(svc.get("name", ""))
        if name.startswith(("second-brain", "sb-")):
            by_domain["second_brain"].append(svc)
        elif name.startswith("jarvis"):
            by_domain["jarvis"].append(svc)
        elif name.startswith("core5"):
            by_domain["core5_crm"].append(svc)
        elif name.startswith("price"):
            by_domain["price"].append(svc)
        elif name.startswith("doriterm"):
            by_domain["doriterm"].append(svc)

    ont_path = ontology_state_path(state_root=state_root)
    ont_summary = (
        ontology_state_summary(ont_path)
        if ont_path is not None
        else {"state_loaded": False}
    )
    devices = overview.get("devices", [])
    online_devices = [d for d in devices if d.get("online")]

    return {
        "observed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "release": overview["release"],
        "refresh": overview["refresh"],
        "storage": overview["storage"],
        "domains": {
            domain: {
                "total": len(items),
                "active": sum(1 for i in items if i.get("state") == "active"),
                "services": items,
            }
            for domain, items in by_domain.items()
        },
        "company_memory": {
            "status": (overview.get("company_backlog") or {}).get("status"),
            "pending_count": (overview.get("company_backlog") or {}).get("pending_count"),
            "drain_authorized": (overview.get("company_backlog") or {}).get("drain_authorized"),
        },
        "ontology": {
            "configured": ont_path is not None,
            "state_present": ont_path.is_file() if ont_path is not None else False,
            **ont_summary,
        },
        "devices": {
            "total": len(devices),
            "online": len(online_devices),
            "online_names": [str(d.get("name", "")) for d in online_devices],
        },
        "capabilities": {
            **overview["capabilities"],
            "obligations_core": True,
            "prediction_metrics": True,
            "recommendation_selection": True,
            "ecosystem_context": True,
            "ontology_indexer": True,
            "hybrid_graph_recall": True,
        },
    }
