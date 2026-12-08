"""SDK do sandbox do Harness: as consultas do workspace a partir de scripts do agente.

Funciona só dentro das ferramentas python e bash do Harness, que entregam ao processo o
endereço do gateway e um ticket válido enquanto a execução durar. Cada consulta é a mesma do
MCP: mesmo analista, grants, IAM e job. O resultado de cada job fica em ~/jobs (o /tmp do
dono, retido por 7 dias): <id>.json e, quando o job exportou um arquivo, <id>.parquet. Uma
leitura maior que o preview do modelo deixa o resultado inteiro em <id>.full (kubbi.full).

    import kubbi
    job = kubbi.query("elk.search", {"index": "winlogbeat-*", "query": {"size": 0}})
    sinais = kubbi.read("kibana", "search_signals", {"payload": {...}, "spaces": ["default"]})
    df = kubbi.frame(job)
    regras = kubbi.full(kubbi.job("<id de um job feito pela ferramenta query>"))
    kubbi.dashboard("painel.html", "Alertas por space")  # abre ao lado do chat, só para o dono
"""

import json
import os
import time
from pathlib import Path

import httpx

__all__ = ["Error", "context", "dashboard", "frame", "full", "job", "query", "read", "records"]

FINISHED = ("succeeded", "failed", "cancelled", "expired")


class Error(RuntimeError):
    pass


def _client() -> httpx.Client:
    url, token = os.environ.get("KUBBI_GATEWAY_URL"), os.environ.get("KUBBI_TOKEN")
    if not url or not token:
        raise Error("sem acesso ao gateway: use o SDK dentro das ferramentas python ou bash do Harness")
    return httpx.Client(
        base_url=url,
        headers={"Authorization": "Bearer " + token},
        timeout=httpx.Timeout(30, read=330),
        trust_env=False,
    )


def _checked(response: httpx.Response):
    if response.status_code == 422:
        raise Error("parâmetros recusados: " + response.text[:500])
    if response.status_code in (401, 403, 404):
        raise Error("consulta não autorizada para este workspace, ou a execução já terminou")
    response.raise_for_status()
    return response


def jobs_folder() -> Path:
    folder = Path(os.environ.get("HOME", ".")) / "jobs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def context() -> dict:
    """Ativo do workspace e contratos (parameters_schema) das consultas deste workspace."""
    with _client() as client:
        return _checked(client.get("/kubbi/sandbox/context")).json()


def query(
    tool: str, parameters: dict | None = None, *, limit: int = 25, cursor=None, wait: float = 280
) -> dict:
    """Roda uma consulta do catálogo e espera o job terminar (até `wait` segundos)."""
    body = {"tool": tool, "parameters": parameters or {}, "limit": limit}
    if cursor is not None:
        body["cursor"] = cursor
    with _client() as client:
        job = _checked(client.post("/kubbi/sandbox/query", json=body)).json()
        deadline = time.monotonic() + wait
        while job.get("status") not in FINISHED and time.monotonic() < deadline:
            time.sleep(2)
            job = _checked(client.get("/kubbi/sandbox/jobs/" + job["id"])).json()
        _save(client, job)
    return job


def read(module: str, function: str, parameters: dict | list | str | None = None, **options) -> dict:
    """Shortcut for workers.read: runs a read-only cluster worker function.

    `parameters` segue a função: objeto, lista ou texto cru (veja a referência do módulo).
    """
    return query(
        "workers.read", {"module": module, "function": function, "parameters": parameters or {}}, **options
    )


def dashboard(html: str | Path, title: str) -> dict:
    """Publica um HTML autocontido (scripts, estilos e dados inline) no painel ao lado do chat.

    Só o dono do workspace vê o painel, que fica 7 dias. A página roda isolada e sem rede:
    recursos externos (CDN, fontes, imagens por URL) não carregam. Aceita o HTML ou um caminho.
    """
    text = html.read_text() if isinstance(html, Path) else html
    if isinstance(html, str) and not html.lstrip().startswith("<") and Path(html).is_file():
        text = Path(html).read_text()
    with _client() as client:
        return _checked(client.post("/kubbi/sandbox/dashboards", json={"title": title, "html": text})).json()


def job(job_id: str) -> dict:
    """Um job já feito, inclusive pela ferramenta query fora do sandbox, salvo em jobs/<id>.json."""
    with _client() as client:
        found = _checked(client.get("/kubbi/sandbox/jobs/" + job_id)).json()
        _save(client, found)
    return found


def records(job: dict) -> list[dict]:
    return list((job.get("result") or {}).get("records") or [])


def full(job: dict):
    """O resultado inteiro de uma leitura maior que o preview do modelo (jobs/<id>.full).

    Sem o arquivo (resultado pequeno, ou guardado há mais de 24 h), devolve o `data` dos registros.
    """
    saved = jobs_folder() / (job["id"] + ".full")
    if not saved.exists():
        data = [r.get("data") for r in records(job)]
        return data[0] if len(data) == 1 else data
    text = saved.read_text()
    try:
        return json.loads(text)
    except ValueError:
        return text


def frame(job: dict):
    """Registros do job como DataFrame; o parquet exportado, quando existir, tem precedência."""
    import pandas as pd

    exported = jobs_folder() / (job["id"] + ".parquet")
    if exported.exists():
        return pd.read_parquet(exported)
    return pd.json_normalize(records(job))


def _save(client: httpx.Client, job: dict):
    if job.get("status") != "succeeded":
        return
    folder = jobs_folder()
    (folder / (job["id"] + ".json")).write_text(json.dumps(job.get("result"), ensure_ascii=False))
    if any(isinstance(r.get("data"), dict) and "artifact" in r["data"] for r in records(job)):
        content = _checked(client.get("/kubbi/sandbox/jobs/" + job["id"] + "/artifact")).content
        (folder / (job["id"] + ".parquet")).write_bytes(content)
    elif any(r.get("truncated") for r in records(job)):
        # The model saw a prefix; the whole output stays 24 h for its owner. Gone after that.
        response = client.get("/kubbi/sandbox/jobs/" + job["id"] + "/artifact")
        if response.status_code == 200:
            (folder / (job["id"] + ".full")).write_bytes(response.content)
