import json
import sys
import tomllib

import pytest

from kubbiai.codex_stream import CodexRuntime, RuntimeFailure, runtime_config
from kubbiai.config import Settings

FAKE_SERVER = r"""
import json, os, sys, tomllib
from pathlib import Path
assert "KUBBI_DATABASE_URL" not in os.environ
config=tomllib.loads((Path(os.environ["CODEX_HOME"])/"config.toml").read_text())
assert config["features"]["shell_tool"] is False
assert config["permissions"]["harness_read"]["network"]["enabled"] is False
def send(message):
 print(json.dumps(message),flush=True)
for line in sys.stdin:
 request=json.loads(line)
 method=request.get("method")
 if method=="initialize":
  assert "item/reasoning/textDelta" in request["params"]["capabilities"]["optOutNotificationMethods"]
  send({"id":request["id"],"result":{}})
 elif method=="thread/start":
  assert request["params"]["permissions"]=="harness_read"
  assert request["params"]["dynamicTools"][0]["name"]=="harness_query"
  send({"id":request["id"],"result":{"thread":{"id":"thread-1"}}})
 elif method=="turn/start":
  bad="bad-tool" in request["params"]["input"][0]["text"]
  send({"id":request["id"],"result":{"turn":{"id":"turn-1"}}})
  base={"threadId":"thread-1","turnId":"turn-1"}
  send({"method":"item/reasoning/summaryTextDelta",
        "params":{**base,"itemId":"r1","summaryIndex":0,"delta":"Resumo público. "}})
  send({"method":"item/reasoning/textDelta","params":{**base,"itemId":"r1","delta":"RAW_SHOULD_NOT_APPEAR"}})
  send({"id":99,"method":"item/tool/call","params":{**base,"callId":"call-1",
        "tool":"shell" if bad else "harness_query","namespace":None,
        "arguments":{"tool":"inventory.host"}}})
  result=json.loads(next(sys.stdin))
  if bad:
   continue
  assert result["id"]==99 and result["result"]["success"] is True
  send({"method":"item/started","params":{**base,"item":{"id":"m1","type":"agentMessage","phase":"final_answer"}}})
  for part in ["Evidência ","recebida."]:
   send({"method":"item/agentMessage/delta","params":{**base,"itemId":"m1","delta":part}})
  send({"method":"item/completed","params":{**base,"item":{"id":"m1",
        "type":"agentMessage","phase":"final_answer","text":"Evidência recebida."}}})
  send({"method":"turn/completed","params":{"threadId":"thread-1","turn":{"id":"turn-1","status":"completed"}}})
"""


def settings(tmp_path):
    binary = tmp_path / "fake-codex"
    binary.write_text(f"#!{sys.executable}\n" + FAKE_SERVER)
    binary.chmod(0o700)
    key = tmp_path / "model-key"
    key.write_text("synthetic-only")
    return Settings(
        mode="demo",
        agent_runtime="codex",
        agent_model="test-model",
        codex_binary=str(binary),
        codex_api_key_file=key,
    )


@pytest.mark.asyncio
async def test_real_stdio_transport_maps_public_events_and_executes_only_registered_callback(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("KUBBI_DATABASE_URL", "must-not-reach-child")
    collected, calls = [], []

    async def publish(event):
        collected.append(event.model_dump())

    async def query(call_id, arguments):
        assert collected[0]["kind"] == "reasoning.summary.delta"
        calls.append((call_id, arguments))
        return {"id": "job-1", "status": "succeeded"}

    run = {
        "tools": ["inventory.host"],
        "model": "test-model",
        "asset": {"id": "asset-1"},
        "question": "Investigate",
    }
    result = await CodexRuntime(settings(tmp_path)).run(run, publish, query)
    assert result == "completed"
    assert calls == [("call-1", {"tool": "inventory.host"})]
    assert "RAW_SHOULD_NOT_APPEAR" not in json.dumps(collected)
    assert (
        "".join(e.get("text", "") or "" for e in collected if e["kind"].startswith("message."))
        == "Evidência recebida."
    )


@pytest.mark.asyncio
async def test_unregistered_runtime_tool_is_denied(tmp_path):
    async def publish(_event):
        pass

    async def query(*_):
        pytest.fail("unexpected tool must not reach the API")

    run = {"tools": ["inventory.host"], "model": "test-model", "asset": {}, "question": "bad-tool"}
    with pytest.raises(RuntimeFailure, match="runtime_policy_violation"):
        await CodexRuntime(settings(tmp_path)).run(run, publish, query)


def test_runtime_profile_does_not_inherit_operator_capabilities(tmp_path):
    profile = tomllib.loads(runtime_config(settings(tmp_path)))
    assert profile["permissions"]["harness_read"]["filesystem"][":root"] == "deny"
    assert profile["permissions"]["harness_read"]["filesystem"][":workspace_roots"] == "read"
    assert profile["apps"]["_default"]["enabled"] is False
    assert profile["features"]["multi_agent"] is False
    assert profile["web_search"] == "disabled"
