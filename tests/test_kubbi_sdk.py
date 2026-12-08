import io
import json

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import kubbi
from kubbi import cli

JOB = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def gateway(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("KUBBI_GATEWAY_URL", "http://gateway.test:8081")
    monkeypatch.setenv("KUBBI_TOKEN", "execution-ticket")
    monkeypatch.setattr(kubbi.time, "sleep", lambda _: None)
    calls, polls = [], {"left": 1}
    buffer = io.BytesIO()
    pq.write_table(pa.table({"src": ["10.0.0.1"]}), buffer)

    def handler(request):
        assert request.headers["authorization"] == "Bearer execution-ticket"
        calls.append((request.method, request.url.path, json.loads(request.content or b"null")))
        if request.url.path.endswith("/artifact"):
            return httpx.Response(200, content=buffer.getvalue())
        if request.url.path.endswith("/dashboards"):
            return httpx.Response(200, json={"id": "d1", "url": "http://gateway.test/kubbi/dashboards/d1"})
        if request.method == "POST":
            return httpx.Response(200, json={"id": JOB, "status": "pending"})
        polls["left"] -= 1
        done = polls["left"] < 0
        return httpx.Response(
            200,
            json={
                "id": JOB,
                "status": "succeeded" if done else "running",
                "result": {"records": [{"type": "worker_read", "data": {"artifact": "x"}}], "query": {}},
            },
        )

    real = httpx.Client

    def client(**kwargs):
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(kubbi.httpx, "Client", client)
    return calls, tmp_path


def test_query_waits_and_keeps_results_in_the_owner_folder(gateway):
    calls, home = gateway
    job = kubbi.read("elastic", "query_and_export", {"index": "logs-*"}, limit=5)
    assert job["status"] == "succeeded"
    assert calls[0] == (
        "POST",
        "/kubbi/sandbox/query",
        {
            "tool": "workers.read",
            "parameters": {
                "module": "elastic",
                "function": "query_and_export",
                "parameters": {"index": "logs-*"},
            },
            "limit": 5,
        },
    )
    assert json.loads((home / "jobs" / (JOB + ".json")).read_text())["records"][0]["type"] == "worker_read"
    assert kubbi.frame(job)["src"].tolist() == ["10.0.0.1"]


def test_cli_prints_a_short_summary(gateway, capsys):
    cli.main(["query", "elk.search", "--params", '{"index": "logs-*"}'])
    summary = json.loads(capsys.readouterr().out)
    assert summary["status"] == "succeeded" and summary["records"] == 1
    assert [p.rsplit("/", 1)[-1] for p in summary["files"]] == [JOB + ".json", JOB + ".parquet"]


def test_cli_read_sends_the_function_parameters_as_the_module_reads_them(gateway, capsys):
    calls, _ = gateway
    # paloalto `nat` splits a raw string; a JSON list and an object go through as they are.
    for raw, sent in (
        ("172.18.143.17", "172.18.143.17"),
        ('["h1", "h2"]', ["h1", "h2"]),
        ('{"a": 1}', {"a": 1}),
    ):
        cli.main(["read", "paloalto", "nat", "--params", raw])
        posted = [body for method, path, body in calls if method == "POST" and path == "/kubbi/sandbox/query"]
        assert posted[-1]["parameters"]["parameters"] == sent
    capsys.readouterr()
    # A catalog query still takes an object.
    with pytest.raises(SystemExit):
        cli.main(["query", "elk.search", "--params", '["logs-*"]'])


def test_full_brings_back_the_whole_output_the_model_only_previewed(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("KUBBI_GATEWAY_URL", "http://gateway.test:8081")
    monkeypatch.setenv("KUBBI_TOKEN", "execution-ticket")
    rules = [{"name": "nat-" + str(n), "source": "172.18.143.17"} for n in range(500)]
    preview = {"type": "worker_read", "data": json.dumps(rules)[:8000], "truncated": True, "size": 1}

    def handler(request):
        if request.url.path.endswith("/artifact"):
            return httpx.Response(200, content=json.dumps(rules).encode())
        return httpx.Response(200, json={"id": JOB, "status": "succeeded", "result": {"records": [preview]}})

    real = httpx.Client
    monkeypatch.setattr(
        kubbi.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    # A job the agent ran through the query tool, read back by id from the sandbox.
    assert kubbi.full(kubbi.job(JOB)) == rules


def test_full_without_a_kept_output_returns_the_preview(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    job = {"id": JOB, "result": {"records": [{"type": "worker_read", "data": {"total": 3}}]}}
    assert kubbi.full(job) == {"total": 3}


def test_outside_a_harness_execution_there_is_no_gateway(monkeypatch):
    monkeypatch.delenv("KUBBI_TOKEN", raising=False)
    with pytest.raises(kubbi.Error, match="python ou bash do Harness"):
        kubbi.context()


def test_dashboard_publishes_a_file_or_html(gateway, tmp_path):
    calls, _ = gateway
    page = tmp_path / "painel.html"
    page.write_text("<h1>Alertas</h1>")
    assert kubbi.dashboard(str(page), "Alertas")["id"] == "d1"
    assert kubbi.dashboard("<p>direto</p>", "Direto")["url"].endswith("/d1")
    assert [c[2] for c in calls] == [
        {"title": "Alertas", "html": "<h1>Alertas</h1>"},
        {"title": "Direto", "html": "<p>direto</p>"},
    ]
