---
slug: guardrail-owasp-perimeter
title: Guardrail · Passive Web Perimeter Audit (OWASP)
description: Passive, non-destructive HTTP/CDN edge inspection guide (headers, CORS, .git/env exposure, and isolated cache poisoning checks) under a strict safety contract.
category: guardrails
tags:
  - guardrail
  - owasp
  - secops
  - perimeter
origin: affaan-m/ecc@4adeee6 (skills/web-perimeter-owasp-2025-audit)
license: MIT
order: 50
---
# Guardrail · Passive Web Perimeter Audit (OWASP)

Use when auditing staging or production domains, reviewing edge configurations (Cloudflare, Nginx, CloudFront, Kubernetes ingress), or investigating external exposure alerts.

## Safety contract

- **Never send** destructive payloads, brute-force traffic, or cache poisoning probes against shared production cache keys.
- Before sending any `X-Forwarded-Host` or `X-Forwarded-Scheme` probe, prove query-string cache-key isolation using two random cache-busters (`?__cb=<hex16>`): confirm repeated `HIT` on the first and `MISS` on the second; without that proof, **abort in production** and run the probe in staging only.
- Use short timeouts (`--connect-timeout 3 --max-time 5`) and a private temporary directory with guaranteed cleanup.
- Never print sensitive values discovered in exposed files — record only a boolean indicator and the exposed path.

## Edge verification checklist

1. **Sensitive artifact exposure:**
   - A `403` on `/.git/` is not enough: verify direct objects (`/.git/HEAD`, `/.git/config`), `/docker-compose.yml`, and publicly reachable `.env` files or source maps.
2. **Arbitrary CORS reflection:**
   - Send `Origin: https://evil-probe.invalid`. Reflecting an untrusted origin together with `Access-Control-Allow-Credentials: true` on authenticated endpoints is a critical/high finding.
3. **Actual response security headers** (do not rely solely on application code — proxies strip or rewrite headers):
   - `Strict-Transport-Security`, `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options` / `frame-ancestors`, `Referrer-Policy`, and cookie flags (`HttpOnly`, `Secure`, `SameSite`).
4. **Crawler and public metadata governance:** `robots.txt`, `security.txt`, and unintended exposure of Swagger/OpenAPI specs or internal metrics endpoints.

## Mandatory scope disclaimer

Always state clearly in the report that a perimeter audit **does not validate** internal application controls (BOLA/IDOR, MFA/session logic, internal SQLi/SSRF, or SIEM alerting), which require code review and authenticated testing.
