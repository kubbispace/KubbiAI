"""Isolated Python and shell for the agent: code over job results, without credentials.

Each workspace owner has a pod of their own: the gateway sends the code and the results the
session may already read, and the pod keeps the owner's files in its data directory (the
volume mounted at /tmp) for a bounded retention. The pod mounts no service token, reaches only
the operator's egress allowlist (NetworkPolicy) and runs one execution at a time; every process
left behind is killed before the next run.
"""

import asyncio
import base64
import binascii
import contextlib
import os
import resource
import secrets
import shutil
import signal
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from kubbiai.models import Model

OUTPUT_CHARS = 24_000
FILE_BYTES = 8_000_000
TOTAL_BYTES = 24_000_000
WRITTEN_BYTES = 1 << 30
EXPIRY_INTERVAL = 3600


class SandboxFile(Model):
    name: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]
    content: Annotated[str, Field(max_length=FILE_BYTES * 4 // 3 + 4)]  # base64


class RunRequest(Model):
    code: Annotated[str, Field(min_length=1, max_length=20_000)]
    language: Literal["python", "bash"] = "python"
    files: Annotated[list[SandboxFile], Field(max_length=10)] = Field(default_factory=list)
    timeout: Annotated[int, Field(strict=True, ge=1, le=300)] = 60
    # Gateway ticket of this execution, for the kubbi SDK; it expires when the run ends.
    token: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{20,128}$")] | None = None


class RunResult(Model):
    exit_code: int | None
    timed_out: bool
    output: str
    truncated: bool


def limits(seconds: int):
    # Runs in the child before exec: bounded CPU, written bytes and descriptors, no core dumps.
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (WRITTEN_BYTES, WRITTEN_BYTES))
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # Memory is bounded by the pod: if a script exhausts it, the kernel kills the script first.
    with contextlib.suppress(OSError):
        Path("/proc/self/oom_score_adj").write_text("1000")


def reap_strays():
    """Kill every other process of this user: a script may have detached from its session."""
    me, uid = os.getpid(), os.getuid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            if entry.stat().st_uid == uid:
                os.kill(int(entry.name), signal.SIGKILL)
        except OSError:
            pass


def expire(data: Path, retention_seconds: float):
    """Delete the owner's files not modified within the retention, then the emptied folders."""
    cutoff = time.time() - retention_seconds
    for directory, folders, names in os.walk(data, topdown=False):
        base = Path(directory)
        for name in names:
            path = base / name
            with contextlib.suppress(OSError):
                if path.lstat().st_mtime < cutoff:
                    path.unlink()
        for name in folders:
            path = base / name
            with contextlib.suppress(OSError):
                if path.is_symlink():
                    if path.lstat().st_mtime < cutoff:
                        path.unlink()
                elif not any(path.iterdir()):
                    path.rmdir()


class Output:
    def __init__(self):
        self.kept, self.size = bytearray(), 0

    async def drain(self, stream):
        while chunk := await stream.read(65536):
            room = OUTPUT_CHARS * 4 - len(self.kept)
            if room > 0:
                self.kept += chunk[:room]
            self.size += len(chunk)  # Keep draining so the script never blocks on a full pipe.

    def text(self) -> tuple[str, bool]:
        text = self.kept.decode("utf-8", errors="replace")
        return text[:OUTPUT_CHARS], self.size > len(self.kept) or len(text) > OUTPUT_CHARS


def prepare(request: RunRequest, work_root: Path, data: Path | None) -> tuple[Path, Path]:
    files = {}
    for item in request.files:
        try:
            files[item.name] = base64.b64decode(item.content, validate=True)
        except (ValueError, binascii.Error):
            raise HTTPException(422, "invalid_file") from None
    if len(files) != len(request.files) or sum(map(len, files.values())) > TOTAL_BYTES:
        raise HTTPException(422, "invalid_files")
    # The script itself stays outside the owner's files; it runs from their data directory.
    scratch = Path(tempfile.mkdtemp(dir=work_root))
    try:
        home = data or scratch
        (home / "jobs").mkdir(exist_ok=True)
        for name, content in files.items():
            (home / "jobs" / name).write_bytes(content)
        (scratch / ("main.py" if request.language == "python" else "main.sh")).write_text(request.code)
    except BaseException:
        shutil.rmtree(scratch, ignore_errors=True)
        raise
    return scratch, home


def environment(home: Path, gateway: str | None = None, token: str | None = None) -> dict[str, str]:
    # pip installs go to the owner's folder (the image's virtualenv is read-only) and expire with it.
    packages = home / ".python"
    return {
        "HOME": str(home),
        "TMPDIR": str(home),
        "LANG": "C.UTF-8",
        "PATH": f"{packages / 'bin'}:{Path(sys.executable).parent}:/usr/local/bin:/usr/bin:/bin",
        "PYTHONPATH": f"{packages}:{home}",
        "PIP_TARGET": str(packages),
        "PIP_CACHE_DIR": str(home / ".cache" / "pip"),
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        **({"KUBBI_GATEWAY_URL": gateway, "KUBBI_TOKEN": token} if gateway and token else {}),
    }


async def execute(
    request: RunRequest,
    work_root: Path,
    data: Path | None,
    *,
    python: str,
    reap: bool,
    gateway: str | None = None,
) -> RunResult:
    scratch, home = await asyncio.to_thread(prepare, request, work_root, data)
    try:
        # Fixed interpreter and argv; the code is a file outside the owner's folder.
        if request.language == "python":
            argv = [python, "-P", str(scratch / "main.py")]
        else:
            argv = ["/bin/bash", "--noprofile", "--norc", str(scratch / "main.sh")]
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=home,
            env=environment(home, gateway, request.token),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
            preexec_fn=lambda: limits(request.timeout),
        )
        output = Output()
        reader = asyncio.create_task(output.drain(process.stdout))
        timed_out = False
        try:
            await asyncio.wait_for(process.wait(), request.timeout)
        except TimeoutError:
            timed_out = True
        finally:
            # Children inherit the pipe: end the whole group before waiting for end of output.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            if reap:
                reap_strays()
            await process.wait()
            try:
                await asyncio.wait_for(reader, 5)
            except TimeoutError:
                pass  # A detached process still holds the pipe; keep what was read.
        text, truncated = output.text()
        return RunResult(
            exit_code=None if timed_out else process.returncode,
            timed_out=timed_out,
            output=text,
            truncated=truncated,
        )
    finally:
        await asyncio.to_thread(shutil.rmtree, scratch, ignore_errors=True)


def create_sandbox(
    key_file: Path,
    work_root: Path,
    *,
    data: Path | None = None,
    retention_days: float = 7,
    python: str = sys.executable,
    reap=False,
    gateway_url: str | None = None,
) -> FastAPI:
    work_root.mkdir(parents=True, exist_ok=True)
    if data is not None:
        data.mkdir(parents=True, exist_ok=True)
    one_at_a_time = asyncio.Lock()
    retention = retention_days * 86400

    async def expiry():
        while True:
            async with one_at_a_time:
                await asyncio.to_thread(expire, data, retention)
            await asyncio.sleep(EXPIRY_INTERVAL)

    @asynccontextmanager
    async def lifespan(_):
        task = asyncio.create_task(expiry()) if data is not None else None
        yield
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def bounded_body(request: Request, call_next):
        if request.method == "POST":
            chunks, total = [], 0
            async for chunk in request.stream():
                total += len(chunk)
                if total > TOTAL_BYTES * 4 // 3 + 200_000:
                    return JSONResponse({"detail": "request_too_large"}, status_code=413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
        return await call_next(request)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.post("/run")
    async def run(body: RunRequest, authorization: Annotated[str, Header()] = "") -> RunResult:
        key = await asyncio.to_thread(key_file.read_text)
        if not secrets.compare_digest(authorization, "Bearer " + key.strip()):
            raise HTTPException(401, "invalid_credentials")
        async with one_at_a_time:
            if data is not None:
                await asyncio.to_thread(expire, data, retention)
            return await execute(body, work_root, data, python=python, reap=reap, gateway=gateway_url)

    return app
