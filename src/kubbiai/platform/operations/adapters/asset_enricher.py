"""Passive, non-destructive DNS/TLS/HTTP metadata enricher for KubbiAI's Asset Graph.

Inspired by ARTEX's `enrich/enrich.go`, strictly bounded for defensive SOC/ASM operations:
- Only runs after `check_target_scope()` authorizes the target.
- Performs passive DNS lookup (`socket.getaddrinfo`) and a single non-redirecting HTTPS HEAD/GET
  metadata check (status code, Server header, security headers, TLS certificate expiry/subject).
- Never sends offensive payloads, never follows redirects to untrusted hosts, and bounds I/O to 5s.
- In `--demo` mode, returns deterministic synthetic telemetry for TEST-NET / `.kubbiai.example`
  hosts without any external network traffic.
"""

from __future__ import annotations

import asyncio
import hashlib
import socket
import ssl
from urllib.parse import urlsplit

import httpx

_SECURITY_HEADERS = (
    "strict-transport-security",
    "content-security-policy",
    "x-frame-options",
    "x-content-type-options",
    "referrer-policy",
    "server",
)


class AssetEnricher:
    def __init__(self, *, demo: bool = False, transport=None, verify=True):
        self.demo = demo
        self.transport = transport
        self.verify = verify

    async def enrich(self, asset: dict, *, seconds: float = 5.0) -> dict:
        """Returns `{resolved_ips, http, tls, summary}` for a scope-authorized asset."""
        if self.demo:
            return self._synthetic(asset)
        asset_type = asset["type"]
        value = asset["value"]
        host = value
        probe_url = None
        if asset_type == "url":
            parts = urlsplit(value)
            host = parts.hostname or value
            probe_url = value
        elif asset_type in ("root_domain", "subdomain", "host"):
            probe_url = f"https://{value}/"
        elif asset_type == "port" and ":" in value:
            host = value.split(":", 1)[0]

        resolved_ips: list[str] = []
        if asset_type in ("root_domain", "subdomain", "host", "url", "port"):
            resolved_ips = await asyncio.to_thread(self._resolve_dns, host)

        tls_info = await asyncio.to_thread(self._tls_metadata, host, seconds) if host else None
        http_info = await self._http_metadata(probe_url, seconds) if probe_url else None
        summary = self._summarize(host, resolved_ips, http_info, tls_info)
        return {
            "resolved_ips": resolved_ips,
            "http": http_info,
            "tls": tls_info,
            "summary": summary,
        }

    @staticmethod
    def _resolve_dns(host: str) -> list[str]:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError:
            return []
        ips = sorted({str(info[4][0]) for info in infos if info[4]})
        return ips[:12]

    @staticmethod
    def _tls_metadata(host: str, seconds: float) -> dict | None:
        ctx = ssl.create_default_context()
        try:
            with socket.create_connection((host, 443), timeout=seconds) as sock:
                with ctx.wrap_socket(sock, server_hostname=host) as tls_sock:
                    cert = tls_sock.getpeercert() or {}
                    subject = dict(x[0] for x in cert.get("subject", ()) if x)
                    issuer = dict(x[0] for x in cert.get("issuer", ()) if x)
                    return {
                        "protocol": tls_sock.version(),
                        "subject_cn": subject.get("commonName"),
                        "issuer_cn": issuer.get("commonName"),
                        "not_after": cert.get("notAfter"),
                    }
        except OSError:
            return None

    async def _http_metadata(self, url: str, seconds: float) -> dict | None:
        try:
            async with httpx.AsyncClient(
                transport=self.transport,
                verify=self.verify,
                timeout=httpx.Timeout(seconds),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                resp = await client.head(url, headers={"User-Agent": "KubbiAI-Surface-Enricher/1.0"})
        except httpx.HTTPError:
            return None
        headers = {k.lower(): v[:200] for k, v in resp.headers.items() if k.lower() in _SECURITY_HEADERS}
        missing = [
            h
            for h in ("strict-transport-security", "content-security-policy", "x-content-type-options")
            if h not in headers
        ]
        return {
            "url": url,
            "status_code": resp.status_code,
            "headers": headers,
            "missing_security_headers": missing,
        }

    @staticmethod
    def _summarize(host: str, ips: list[str], http_info: dict | None, tls_info: dict | None) -> str:
        parts = [f"Passive enrichment for {host}"]
        if ips:
            parts.append(f"DNS -> {', '.join(ips[:3])}")
        if http_info:
            parts.append(f"HTTP {http_info['status_code']}")
            if http_info.get("missing_security_headers"):
                parts.append(f"missing headers: {', '.join(http_info['missing_security_headers'])}")
        if tls_info and tls_info.get("protocol"):
            parts.append(f"TLS {tls_info['protocol']}")
        return " · ".join(parts)

    @staticmethod
    def _synthetic(asset: dict) -> dict:
        value = str(asset["value"])
        digest = hashlib.sha256(value.encode()).digest()
        ip = f"203.0.113.{10 + (digest[0] % 200)}"
        host = urlsplit(value).hostname or value if asset["type"] == "url" else value
        ips = [value] if asset["type"] == "ip" else [ip]
        http_info = {
            "url": value if asset["type"] == "url" else f"https://{host}/",
            "status_code": 200 if "api" in host or "gateway" in host else 403,
            "headers": {
                "server": "envoy" if "gateway" in host else "nginx",
                "x-content-type-options": "nosniff",
            },
            "missing_security_headers": ["strict-transport-security", "content-security-policy"],
        }
        tls_info = {
            "protocol": "TLSv1.3",
            "subject_cn": f"*.{'.'.join(host.split('.')[-2:])}" if "." in host else host,
            "issuer_cn": "KubbiAI Demo Internal CA",
            "not_after": "Dec 31 23:59:59 2027 GMT",
        }
        return {
            "resolved_ips": ips,
            "http": http_info,
            "tls": tls_info,
            "summary": AssetEnricher._summarize(host, ips, http_info, tls_info),
        }
