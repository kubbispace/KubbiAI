---
slug: docker-container-patterns
title: Hardened Docker and Container Patterns
description: "Security and efficiency rules for Dockerfiles and Compose: multi-stage builds, non-root users, read-only rootfs, drop ALL capabilities, pinned images, and zero secrets in images."
category: architecture
tags:
  - docker
  - containers
  - kubernetes
  - security
origin: affaan-m/ecc@4adeee6 (skills/docker-patterns)
license: MIT
order: 120
---
# Hardened Docker and Container Patterns

Use when authoring or reviewing `Dockerfile`, `compose.yaml`, or Kubernetes Pod and container manifests.

## Image hardening

- **Multi-stage builds:** separate the build stage (compilers, SDKs, caches) from the slim final runtime image.
- **Pinned base images:** specify an exact version tag (and `@sha256:...` digest for critical workloads) — never use `:latest` in production.
- **Non-root user:** configure an unprivileged `USER` (`65534` or a dedicated UID) in the final stage.
- **Zero secrets in the image:** never copy `.env`, private keys, or tokens via `COPY` or bake them into permanent `ARG`/`ENV` layers; enforce a strict `.dockerignore` and inject secrets at runtime.

## Runtime hardening

- Mount the root filesystem read-only (`--read-only` / `readOnlyRootFilesystem: true`) with bounded `tmpfs` mounts only where the process genuinely writes.
- Drop all Linux capabilities (`--cap-drop ALL` / `drop: ["ALL"]`) and enable `no-new-privileges`.
- Set explicit limits for CPU, memory, PIDs, and process execution timeouts.
- Restrict networking to the minimum needed (no outbound network in code sandboxes; restrictive `NetworkPolicy` in Kubernetes).
- Include lightweight `HEALTHCHECK` or HTTP probes that never expose sensitive data.
