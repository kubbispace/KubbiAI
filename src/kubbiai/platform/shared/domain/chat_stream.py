"""Reading an OpenAI-compatible chat stream (`text/event-stream`) as it arrives, without a client SDK."""

from __future__ import annotations

import json

LINE_LIMIT = 1_000_000


class ChatDeltas:
    """`feed(bytes)` returns the text the model added (`choices[0].delta.content`); `tokens` comes from
    the final usage chunk (`stream_options.include_usage`). Only the current partial line is kept."""

    def __init__(self):
        self._partial = b""
        self.input_tokens = self.output_tokens = 0
        self.finish_reason: str | None = None

    def feed(self, chunk: bytes) -> str:
        data = self._partial + chunk
        lines = data.split(b"\n")
        self._partial = lines.pop()
        if len(self._partial) > LINE_LIMIT:
            self._partial = b""
        return "".join(self._line(line.strip()) for line in lines)

    def _line(self, line: bytes) -> str:
        if not line.startswith(b"data:"):
            return ""
        text = line[5:].strip()
        if not text or text == b"[DONE]":
            return ""
        try:
            event = json.loads(text)
        except ValueError:
            return ""
        if not isinstance(event, dict):
            return ""
        usage = event.get("usage")
        if isinstance(usage, dict):
            self.input_tokens = max(self.input_tokens, int(usage.get("prompt_tokens") or 0))
            self.output_tokens = max(self.output_tokens, int(usage.get("completion_tokens") or 0))
        choices = event.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            return ""
        choice = choices[0]
        self.finish_reason = choice.get("finish_reason") or self.finish_reason
        delta = choice.get("delta")
        content = delta.get("content") if isinstance(delta, dict) else None
        return content if isinstance(content, str) else ""

    @property
    def tokens(self) -> tuple[int, int]:
        return self.input_tokens, self.output_tokens
