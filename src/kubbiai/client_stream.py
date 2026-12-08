import json
import time

import httpx


def parse_sse(lines):
    kind, sequence, data = "message", None, []
    for line in lines:
        if len(line) > 128_000:
            raise ValueError("oversized_sse_line")
        if line == "":
            if data:
                yield {"event": kind, "id": sequence, "data": json.loads("\n".join(data))}
            kind, sequence, data = "message", None, []
        elif not line.startswith(":"):
            key, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if key == "event":
                kind = value
            elif key == "id":
                sequence = int(value)
            elif key == "data":
                data.append(value)


def safe_text(value):
    return "".join(c for c in str(value) if c in "\n\t" or (ord(c) >= 32 and not 127 <= ord(c) <= 159))


def follow(settings, run_id, *, after=0, json_output=False, timeout=1800):
    deadline, attempts, channel = time.monotonic() + timeout, 0, None
    with httpx.Client(
        base_url=settings.api_url,
        timeout=httpx.Timeout(30, read=45),
        follow_redirects=False,
        trust_env=False,
        verify=settings.tls_context(mtls=True),
    ) as client:
        while time.monotonic() < deadline:
            headers = {
                "Authorization": "Bearer " + settings.token_file.read_text().strip(),
                "Accept": "text/event-stream",
                "Last-Event-ID": str(after),
            }
            try:
                with client.stream("GET", f"/v1/investigations/{run_id}/events", headers=headers) as response:
                    response.raise_for_status()
                    if not response.headers.get("Content-Type", "").startswith("text/event-stream"):
                        raise ValueError("expected_sse")
                    for event in parse_sse(response.iter_lines()):
                        if event["id"] is not None:
                            if event["id"] <= after:
                                continue
                            after = event["id"]
                        kind, data = event["event"], event["data"]
                        if json_output:
                            print(json.dumps(event, ensure_ascii=False), flush=True)
                        elif kind in ("reasoning.summary.delta", "message.delta", "message.completed"):
                            label = (
                                "resumo da análise"
                                if kind.startswith("reasoning.")
                                else "atualização"
                                if data.get("phase") == "commentary"
                                else "resposta"
                            )
                            if label != channel:
                                print(f"\n[{label}] ", end="", flush=True)
                                channel = label
                            print(safe_text(data.get("text", "")), end="", flush=True)
                        else:
                            print(
                                "\n["
                                + safe_text(kind)
                                + "] "
                                + safe_text(json.dumps(data, ensure_ascii=False)),
                                flush=True,
                            )
                            channel = None
                        if kind in (
                            "run.completed",
                            "run.failed",
                            "run.interrupted",
                            "run.expired",
                            "run.cancelled",
                        ):
                            return 0 if kind == "run.completed" else 2
                        if kind == "stream.error":
                            return 1
                # A reconnect after a terminal event was already acknowledged has no more data.
                state = client.get(f"/v1/investigations/{run_id}", headers=headers)
                state.raise_for_status()
                current = state.json()
                if (
                    current["status"] in ("completed", "failed", "interrupted", "expired", "cancelled")
                    and after >= current["next_seq"]
                ):
                    return 0 if current["status"] == "completed" else 2
                attempts = 0
            except httpx.TransportError:
                attempts += 1
                if attempts >= 5:
                    raise
            time.sleep(0.5)
    return 2
