"""Running the code the Chat's AI writes (ADR 0016): each run is a job that a runner pulls.

Runners connect out to the platform and ask for work (the edge executor's and GitHub's self-hosted
runner's pattern): no inbound port, behind any NAT. Two kinds:
- `cluster`: the platform's pool in Kubernetes (admin token), process isolation inside a locked pod;
- `pessoal`: the person's own computer (`kubbi ai runner`, their login), container isolation only.
Where a job may run is the person's choice per conversation: `auto` (the cluster first; the person's
computer when the cluster leaves it waiting), `cluster` or `local`.

Pure rules: limits, who may take which job, what a result may carry.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import secrets

LANGUAGES = ("python", "bash")
PLACEMENTS = ("auto", "cluster", "local")
KINDS = ("cluster", "pessoal")
# kubernetes: the pool's runner starts one pod per job (no network at all, gVisor where the cluster
# has it); process: the job runs inside the runner's own locked pod.
ISOLATIONS = ("container", "process", "kubernetes")

CODE_BYTES = 64_000
# Files from the conversation (earlier tool results) the code may read in ./dados.
INPUTS = 8
INPUT_BYTES = 400_000
OUTPUT_BYTES = 64_000
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 300
# A job no runner took in this long fails ("no capacity now"); `auto` leaves it to the cluster first.
QUEUE_SECONDS = 90
AUTO_GRACE_SECONDS = 5
# A claimed job whose runner stopped answering: failed after its timeout and this margin.
LEASE_MARGIN_SECONDS = 30
# A runner is online while it keeps asking for work.
ONLINE_SECONDS = 60
PER_PERSON = 2
TOKEN_PREFIX = "kbai_"  # nosec B105


# The approved image the admin picks (pandas, matplotlib…): runners pull it; a person's computer
# runs it with the same isolation. A reference, never a flag (no leading "-").
IMAGE = re.compile(
    r"^[a-z0-9][a-z0-9._-]*(:[0-9]+)?(/[a-z0-9._-]+)*(:[A-Za-z0-9._-]{1,128})?(@sha256:[a-f0-9]{64})?$"
)

# Files the code leaves in ./saida come back with the result (charts, CSV, reports).
FILES = 8
FILE_BYTES = 1_000_000
FILES_BYTES = 2_000_000
FILE_DAYS = 30
FILE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
MEDIA = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "csv": "text/csv",
    "txt": "text/plain",
    "md": "text/markdown",
    "json": "application/json",
    "svg": "image/svg+xml",
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
# Shown in the page (an <img>); everything else downloads, SVG included (it may carry scripts).
INLINE = ("image/png", "image/jpeg")
TEXT = ("text/csv", "text/plain", "text/markdown", "application/json")
PREVIEW_CHARS = 1500


def media_type(name: str) -> str:
    return MEDIA.get(name.rsplit(".", 1)[-1].lower() if "." in name else "", "application/octet-stream")


def check_files(files) -> list[tuple[str, bytes]] | str:
    """The decoded output files, or why they are refused."""
    if files is None:
        return []
    if not isinstance(files, list) or len(files) > FILES:
        return "invalid_files"
    found, total = [], 0
    for item in files:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not FILE_NAME.fullmatch(item["name"])
        ):
            return "invalid_files"
        try:
            content = base64.b64decode(str(item.get("content") or ""), validate=True)
        except (ValueError, binascii.Error):
            return "invalid_files"
        total += len(content)
        if len(content) > FILE_BYTES or total > FILES_BYTES:
            return "files_too_large"
        found.append((item["name"], content))
    return found


def preview(media: str, content: bytes) -> str | None:
    """The start of a text file, for the AI to describe what the code produced."""
    if media not in TEXT:
        return None
    return content[: PREVIEW_CHARS * 4].decode(errors="replace")[:PREVIEW_CHARS]


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def same_token(given: str, stored: str | None) -> bool:
    # Compared even without a stored hash, so a refusal takes the same time either way.
    return hmac.compare_digest(digest(given or ""), stored or "0" * 64) and bool(given and stored)


def check_job(language, code, inputs) -> str | None:
    """Why a job request is refused, or None."""
    if language not in LANGUAGES:
        return "invalid_language"
    if not isinstance(code, str) or not code.strip() or len(code.encode()) > CODE_BYTES:
        return "invalid_code"
    if not isinstance(inputs, list) or len(inputs) > INPUTS:
        return "invalid_inputs"
    return None


def file_name(call_id: str) -> str:
    """The name of an earlier result in ./dados: only safe characters, no path."""
    clean = "".join(ch for ch in call_id if ch.isalnum() or ch in "-_")[:60]
    return (clean or "resultado") + ".json"


def can_take(runner: dict, job: dict, now: float) -> bool:
    """May this runner take this job now? A person's computer only runs that person's jobs."""
    if runner["kind"] == "cluster":
        return job["placement"] in ("auto", "cluster")
    if runner["subject"] != job["subject"] or job["placement"] not in ("auto", "local"):
        return False
    # `auto`: the cluster gets the first seconds; the person's computer takes what is left waiting.
    return job["placement"] == "local" or now - job["created_at"] >= AUTO_GRACE_SECONDS


def clip(text, limit: int = OUTPUT_BYTES) -> tuple[str, bool]:
    raw = str(text or "")
    encoded = raw.encode()
    if len(encoded) <= limit:
        return raw, False
    return encoded[:limit].decode(errors="ignore"), True


def online(runner: dict, now: float) -> bool:
    return bool(runner["last_seen"]) and now - runner["last_seen"] <= ONLINE_SECONDS


INSTANCE = 80
MAX_INSTANCES = 64


def heartbeat(instances: dict | None, instance: str, slots: int, now: float) -> dict:
    """The runner's live processes (the pool's pods share one token), the stale ones dropped."""
    fresh = {k: v for k, v in (instances or {}).items() if now - v[0] <= ONLINE_SECONDS}
    fresh[instance] = [now, slots]
    newest = sorted(fresh.items(), key=lambda item: item[1][0], reverse=True)[:MAX_INSTANCES]
    return dict(newest)


def capacity(runner: dict, now: float) -> tuple[int, int]:
    """(processes online, slots online) of a runner."""
    alive = [v for v in (runner.get("instances") or {}).values() if now - v[0] <= ONLINE_SECONDS]
    return len(alive), sum(int(v[1]) for v in alive)


def where(runner_kind: str | None) -> str:
    return "seu computador" if runner_kind == "pessoal" else "cluster"


# Which isolation each kind of runner must use: a person's machine never runs code bare.
REQUIRED_ISOLATION = {
    "pessoal": ("container",),
    "cluster": ("container", "process", "kubernetes"),
}


# The Chat's tool (ADR 0015): the AI writes the code; a runner runs it with no network.
TOOL = {
    "name": "executar_codigo",
    "label": "Código",
    "code": True,
    "definition": {
        "type": "function",
        "function": {
            "name": "executar_codigo",
            "description": (
                "Roda Python 3 ou bash numa sandbox sem rede e devolve stdout, stderr e o código de saída. "
                "Para analisar dados que outra ferramenta já trouxe nesta conversa, passe os ids das "
                "chamadas em `arquivos`: cada um vira ./dados/<id>.json. Arquivos que o código grava em "
                f"./saida (gráficos PNG, CSV, até {FILES}) voltam para a pessoa. Até {MAX_TIMEOUT} s."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "linguagem": {"type": "string", "enum": list(LANGUAGES)},
                    "codigo": {"type": "string", "description": "O programa inteiro."},
                    "arquivos": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Ids de chamadas anteriores desta conversa que o código lê.",
                    },
                    "tempo_limite": {"type": "integer", "minimum": 5, "maximum": MAX_TIMEOUT},
                },
                "required": ["linguagem", "codigo"],
            },
        },
    },
}
