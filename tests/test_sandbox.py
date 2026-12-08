import base64
import io
import os
import time

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from kubbiai.sandbox import OUTPUT_CHARS, create_sandbox, expire

KEY = "sandbox-key-" + "x" * 40


@pytest.fixture
def sandbox(tmp_path):
    (tmp_path / "key").write_text(KEY)
    with TestClient(create_sandbox(tmp_path / "key", tmp_path / "work")) as client:
        yield client, tmp_path / "work"


@pytest.fixture
def owner(tmp_path):
    (tmp_path / "key").write_text(KEY)
    app = create_sandbox(tmp_path / "key", tmp_path / "work", data=tmp_path / "data")
    with TestClient(app) as client:
        yield client, tmp_path / "data", tmp_path / "work"


def run(client, code, files=None, timeout=20, key=KEY, language="python"):
    return client.post(
        "/run",
        headers={"Authorization": "Bearer " + key},
        json={
            "code": code,
            "language": language,
            "timeout": timeout,
            "files": [{"name": n, "content": base64.b64encode(c).decode()} for n, c in (files or {}).items()],
        },
    )


def test_owner_files_persist_across_runs_and_languages(owner):
    client, data, work = owner
    first = run(client, "open('iocs.txt', 'w').write('10.0.0.9')", {"j1.json": b'{"total": 1}'}).json()
    assert first["exit_code"] == 0, first
    shell = run(client, "cat iocs.txt; echo; ls jobs; pwd", language="bash").json()
    assert shell["exit_code"] == 0, shell
    assert shell["output"].splitlines() == ["10.0.0.9", "j1.json", str(data)]
    # The script itself never lands among the owner's files, and scratch space is cleared.
    assert sorted(p.name for p in data.iterdir()) == ["iocs.txt", "jobs"]
    assert list(work.iterdir()) == []


def test_files_older_than_the_retention_are_removed(tmp_path):
    old, fresh = tmp_path / "jobs" / "old.json", tmp_path / "notes" / "fresh.txt"
    for path in (old, fresh):
        path.parent.mkdir()
        path.write_text("x")
    week_ago = time.time() - 8 * 86400
    os.utime(old, (week_ago, week_ago))
    (tmp_path / "stale").symlink_to(old)
    os.utime(tmp_path / "stale", (week_ago, week_ago), follow_symlinks=False)
    expire(tmp_path, 7 * 86400)
    assert not old.exists() and not (tmp_path / "jobs").exists() and not (tmp_path / "stale").is_symlink()
    assert fresh.read_text() == "x"


def test_pip_installs_into_the_owner_folder(owner):
    client, data, _ = owner
    result = run(client, 'echo "$PIP_TARGET"; python -c "import sys; print(sys.path[1])"', language="bash")
    target, path = result.json()["output"].splitlines()
    assert target == str(data / ".python") and path == target


def test_reads_job_results_including_parquet_and_leaves_nothing_behind(sandbox):
    client, work = sandbox
    table = pa.table({"src": ["10.0.0.1", "10.0.0.2", "10.0.0.1"], "bytes": [10, 20, 30]})
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    code = (
        "import json, pandas as pd\n"
        "frame = pd.read_parquet('jobs/a.parquet')\n"
        "print(frame.groupby('src')['bytes'].sum().to_dict())\n"
        "print(json.load(open('jobs/a.json'))['total'])\n"
    )
    response = run(client, code, {"a.parquet": buffer.getvalue(), "a.json": b'{"total": 3}'})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["exit_code"] == 0 and not result["timed_out"]
    assert result["output"].splitlines() == ["{'10.0.0.1': 40, '10.0.0.2': 20}", "3"]
    assert list(work.iterdir()) == []


def test_timeout_and_spawned_processes_are_killed(sandbox):
    client, _ = sandbox
    code = "import subprocess\nsubprocess.Popen(['sleep', '60'])\nwhile True: pass\n"
    started = time.monotonic()
    result = run(client, code, timeout=2).json()
    assert result["timed_out"] and result["exit_code"] is None
    assert time.monotonic() - started < 15


def test_child_left_running_after_exit_is_killed(sandbox):
    client, _ = sandbox
    result = run(client, "import subprocess\nprint(subprocess.Popen(['sleep', '60']).pid)\n").json()
    pid = int(result["output"])
    time.sleep(0.2)
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_output_is_bounded_and_errors_are_returned(sandbox):
    client, _ = sandbox
    result = run(client, "print('x' * 200_000)").json()
    assert result["truncated"] and len(result["output"]) == OUTPUT_CHARS
    failed = run(client, "raise ValueError('coluna inexistente')").json()
    assert failed["exit_code"] == 1 and "ValueError: coluna inexistente" in failed["output"]


@pytest.mark.parametrize("name", ["../escape", "jobs/x", ".hidden", ""])
def test_rejects_wrong_key_and_file_names_outside_the_job_folder(sandbox, name):
    client, _ = sandbox
    assert run(client, "print(1)", key="wrong").status_code == 401
    assert run(client, "print(1)", {name: b"x"}).status_code == 422
