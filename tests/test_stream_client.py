import json

import httpx

from kubbiai import client_stream
from kubbiai.demo import demo_settings
from kubbiai.sse import encode_event


def test_terminal_text_filters_escape_and_c1_controls():
    assert client_stream.safe_text("ação\n\t\x1b[31m\x9b2J\x00\x7f") == "ação\n\t[31m2J"


def test_follow_drains_terminal_events_after_reconnect(tmp_path, monkeypatch, capsys):
    (tmp_path / "analyst.token").write_text("synthetic")
    settings = demo_settings(tmp_path)
    requests = []

    def handler(request):
        requests.append((request.url.path, request.headers.get("last-event-id")))
        if request.url.path.endswith("/events"):
            if request.headers["last-event-id"] == "0":
                body = encode_event("run.created", {"provider": "demo"}, 1)
                body += encode_event("stream.reconnect", {"after": 1})
            else:
                assert request.headers["last-event-id"] == "1"
                body = encode_event("message.delta", {"text": "Final answer"}, 2)
                body += encode_event("run.completed", {"status": "completed"}, 3)
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=body)
        return httpx.Response(200, json={"status": "completed", "next_seq": 3})

    actual_client = httpx.Client(transport=httpx.MockTransport(handler), base_url=settings.api_url)
    monkeypatch.setattr(client_stream.httpx, "Client", lambda **_: actual_client)
    monkeypatch.setattr(client_stream.time, "sleep", lambda _: None)
    assert client_stream.follow(settings, "run-id", json_output=True) == 0
    output = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert any(e["data"].get("text") == "Final answer" for e in output)
    assert len([r for r in requests if r[0].endswith("/events")]) == 2
