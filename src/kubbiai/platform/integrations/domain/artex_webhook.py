"""Pure parser for ARTEX outbound webhook deliveries (notify/webhook.go) into OCSF findings.

ARTEX's generic webhook channel sends either:
- its default template `{title, batch, count, items: [{finding_id, name, vulnclass, severity, summary,
  assets, detail_url, from_status, to_status, status_label}], sent_at}`, or
- a single-item finding JSON payload `{finding_id | id, name, vulnclass, severity, summary, assets, ...}`.

Both normalize into the same OCSF Detection Finding (`finding.py`) that polling produces, with matching
external UIDs (`finding_id`) so real-time webhooks and periodic polling deduplicate cleanly.
"""

from __future__ import annotations

import hmac
import re
import time

from kubbiai.platform.integrations.domain.finding import Finding
from kubbiai.platform.integrations.domain.template import parse_time
from kubbiai.platform.shared.domain.errors import Invalid

MAX_WEBHOOK_BYTES = 262_144
MAX_WEBHOOK_ITEMS = 100

SEVERITY_MAP = {
    "critical": 5,
    "high": 4,
    "medium": 3,
    "low": 2,
    "info": 1,
    "informational": 1,
}

STATUS_MAP = {
    "pending": 1,
    "open": 1,
    "new": 1,
    "in_progress": 2,
    "confirmed": 2,
    "triaged": 2,
    "resolved": 4,
    "fixed": 4,
    "closed": 4,
    "false_positive": 3,
    "ignored": 3,
    "duplicate": 3,
    "risk_accepted": 3,
}


def verify_webhook_secret(
    expected: str | None, *, header_secret: str | None, authorization: str | None
) -> bool:
    """Constant-time check against `X-Webhook-Secret` or `Authorization: Bearer <secret>`."""
    if not expected:
        return False
    candidate = (header_secret or "").strip()
    if not candidate and authorization:
        parts = authorization.strip().split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            candidate = parts[1].strip()
    if not candidate:
        return False
    return hmac.compare_digest(expected, candidate)


def _clean_line(value, limit: int = 300) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split()).strip()
    return text[:limit] or None


def _asset_labels(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    labels: list[str] = []
    for entry in raw[:20]:
        if isinstance(entry, str):
            text = _clean_line(entry, 300)
        elif isinstance(entry, dict):
            text = _clean_line(
                entry.get("label") or entry.get("url") or entry.get("domain") or entry.get("ip"), 300
            )
        else:
            text = None
        if text and text not in labels:
            labels.append(text)
    return labels


def _host_from_asset(label: str | None) -> str | None:
    if not label:
        return None
    text = re.sub(r"^[A-Z]+\s+", "", label).strip()
    text = re.sub(r"^https?://", "", text, flags=re.IGNORECASE)
    host = text.split("/", 1)[0].strip()
    return host[:120] or None


def parse_artex_webhook(
    payload,
    *,
    base_url: str | None = None,
    now: float | None = None,
) -> list[Finding]:
    """Converts a decoded ARTEX webhook JSON body into OCSF `Finding` instances."""
    if not isinstance(payload, dict):
        raise Invalid("invalid_webhook_payload")
    raw_items = payload.get("items")
    if raw_items is None:
        raw_items = (
            [payload] if (payload.get("finding_id") is not None or payload.get("id") is not None) else []
        )
    if not isinstance(raw_items, list):
        raise Invalid("invalid_webhook_items")
    if len(raw_items) > MAX_WEBHOOK_ITEMS:
        raise Invalid("webhook_too_many_items")

    fallback_time = parse_time(payload.get("sent_at") or payload.get("ts")) or (
        now if now is not None else time.time()
    )
    root = (base_url or "").rstrip("/")
    findings: list[Finding] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        uid_raw = raw.get("finding_id") if raw.get("finding_id") is not None else raw.get("id")
        if uid_raw in (None, ""):
            continue
        uid = str(uid_raw).strip()[:200]
        title = _clean_line(raw.get("name") or raw.get("vulnclass") or payload.get("title"), 200)
        if not title:
            continue
        severity_key = str(raw.get("severity") or "").strip().lower()
        severity_id = SEVERITY_MAP.get(severity_key, 0)
        raw_status = (
            raw.get("to_status")
            or raw.get("status")
            or ("pending" if not raw.get("from_status") else None)
            or "pending"
        )
        status = str(raw_status).strip().lower()[:40]
        status_id = STATUS_MAP.get(status, 99)
        created = parse_time(raw.get("ts") or raw.get("created_at")) or fallback_time
        assets = _asset_labels(raw.get("assets"))
        observables = [{"name": "Asset", "value": label} for label in assets[:10]]
        if raw.get("task_id") not in (None, ""):
            observables.append({"name": "Task ID", "value": str(raw["task_id"])[:64]})
        if raw.get("status_label"):
            observables.append({"name": "Transition", "value": str(raw["status_label"])[:120]})
        detail_url = _clean_line(raw.get("detail_url"), 1000)
        if not detail_url and root:
            detail_url = f"{root}/findings/{uid}"
        desc = _clean_line(raw.get("summary") or raw.get("evidence"), 500)
        version_parts = [status, severity_key or "unknown", str(raw.get("evidence_version") or "webhook")]
        if raw.get("from_status"):
            version_parts.append(str(raw["from_status"]).strip().lower())
        findings.append(
            Finding(
                uid=uid,
                version="|".join(version_parts)[:200],
                title=title,
                created_time=created,
                severity_id=severity_id,
                status_id=status_id,
                status=status,
                desc=desc,
                src_url=detail_url,
                modified_time=fallback_time,
                rule_name=_clean_line(raw.get("vulnclass"), 200),
                product="ARTEX",
                device_hostname=_host_from_asset(assets[0]) if assets else None,
                observables=tuple(observables[:20]),
            )
        )
    if not findings:
        raise Invalid("webhook_no_findings")
    return findings
