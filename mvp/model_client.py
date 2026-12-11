"""Streaming OpenAI-compatible Chat Completions client using urllib only."""

from __future__ import annotations

import asyncio
import http.client
import inspect
import json
import logging
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit


LOGGER = logging.getLogger(__name__)


class ModelError(Exception):
    """Base error for model configuration and response failures."""


class ModelHTTPError(ModelError):
    def __init__(self, status: int, message: str):
        super().__init__(f"Model endpoint returned HTTP {status}: {message}")
        self.status = status
        self.message = message


class ModelStreamError(ModelError):
    """Raised when an SSE response is incomplete or invalid."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request: Any, response: Any, code: int, message: str, headers: Any, new_url: str) -> None:
        return None


@dataclass
class ChatCompletionResult:
    content: str
    tool_calls: list[dict[str, Any]]
    input_tokens: int
    output_tokens: int
    finish_reason: str


UsageCallback = Callable[[str, int, int], Any]


class ModelClient:
    """Call one configured model and discard incomplete streamed responses."""

    def __init__(self, usage_callback: UsageCallback | None = None):
        self.base_url = os.environ.get("MODEL_BASE_URL", "").strip().rstrip("/")
        self.api_key = os.environ.get("MODEL_API_KEY", "")
        self.model = os.environ.get("MODEL_NAME", "").strip()
        self.usage_callback = usage_callback
        self._usage_lock = threading.Lock()
        self._partial_usage: tuple[int, int] | None = None
        self._usage_reported = False
        if not self.base_url:
            raise ModelError("MODEL_BASE_URL is not set")
        if not self.model:
            raise ModelError("MODEL_NAME is not set")
        parsed_base = urlsplit(self.base_url)
        if parsed_base.scheme not in {"http", "https"} or not parsed_base.hostname:
            raise ModelError("MODEL_BASE_URL must be an HTTP or HTTPS URL with a host")
        self.opener = urllib.request.build_opener(_NoRedirectHandler)
        self.endpoint = (
            self.base_url
            if self.base_url.endswith("/chat/completions")
            else f"{self.base_url}/chat/completions"
        )

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        timeout_sec: float = 1800,
    ) -> ChatCompletionResult:
        self._set_partial_usage(None)
        self._usage_reported = False
        result = await self._run_sync(self._complete_sync, messages, tools, timeout_sec)
        if self.usage_callback is not None:
            callback_result = self.usage_callback(self.model, result.input_tokens, result.output_tokens)
            if inspect.isawaitable(callback_result):
                await callback_result
            self._usage_reported = True
        return result

    @staticmethod
    async def _run_sync(function: Callable[..., ChatCompletionResult], *args: Any) -> ChatCompletionResult:
        """Run blocking urllib I/O without making loop shutdown wait on a pool."""
        loop = asyncio.get_running_loop()
        future: asyncio.Future[ChatCompletionResult] = loop.create_future()

        def finish(value: ChatCompletionResult | None, error: Exception | None) -> None:
            if future.done():
                return
            if error is not None:
                future.set_exception(error)
            else:
                future.set_result(value)  # type: ignore[arg-type]

        def worker() -> None:
            try:
                value = function(*args)
            except Exception as exc:
                try:
                    loop.call_soon_threadsafe(finish, None, exc)
                except RuntimeError:
                    pass
            else:
                try:
                    loop.call_soon_threadsafe(finish, value, None)
                except RuntimeError:
                    pass

        threading.Thread(target=worker, name="ple-model-request", daemon=True).start()
        return await future

    def _complete_sync(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        timeout_sec: float,
    ) -> ChatCompletionResult:
        self._set_partial_usage(None)
        deadline = time.monotonic() + max(1.0, timeout_sec)
        last_error: Exception | None = None
        include_stream_options = True
        stream_options_retry_used = False
        attempt = 0
        while attempt < 5:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                return self._stream_once(
                    messages,
                    tools,
                    min(remaining, 1800.0),
                    include_stream_options=include_stream_options,
                )
            except ModelHTTPError as exc:
                if exc.status == 400:
                    if (
                        include_stream_options
                        and not stream_options_retry_used
                        and self._points_to_stream_options(exc)
                    ):
                        include_stream_options = False
                        stream_options_retry_used = True
                        last_error = exc
                        LOGGER.warning(
                            "Model returned HTTP 400 for stream_options. "
                            "Retrying once without stream_options."
                        )
                        continue
                    raise
                if not (exc.status == 429 or exc.status >= 500):
                    raise
                last_error = exc
            except (
                urllib.error.URLError,
                TimeoutError,
                socket.timeout,
                http.client.IncompleteRead,
                ConnectionError,
                UnicodeDecodeError,
                ModelStreamError,
            ) as exc:
                last_error = exc
            attempt += 1
            if attempt >= 5:
                break
            delay = min(float(2 ** (attempt - 1)), 30.0, max(0.0, deadline - time.monotonic()))
            if delay > 0:
                time.sleep(delay)
        if last_error is None:
            raise ModelError("Model request exceeded its time budget")
        raise ModelError(f"Model request failed after 5 attempts: {last_error}") from last_error

    def _stream_once(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        timeout_sec: float,
        *,
        include_stream_options: bool = True,
    ) -> ChatCompletionResult:
        stream_deadline = time.monotonic() + max(1.0, timeout_sec)
        body = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "stream": True,
            "max_tokens": self._configured_max_tokens(),
        }
        if include_stream_options:
            body["stream_options"] = {"include_usage": True}
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(self.endpoint, data=payload, headers=headers, method="POST")

        try:
            response = self.opener.open(request, timeout=max(1.0, timeout_sec))
        except urllib.error.HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", errors="replace").strip()
            raise ModelHTTPError(exc.code, detail) from exc

        content_parts: list[str] = []
        tool_parts: dict[int, dict[str, Any]] = {}
        input_tokens = 0
        output_tokens = 0
        finish_reason: str | None = None
        with response:
            for raw_line in response:
                if time.monotonic() > stream_deadline:
                    raise ModelStreamError("Model stream exceeded its read deadline")
                if not raw_line:
                    continue
                line = raw_line.decode("utf-8", errors="strict").strip()
                if not line or line.startswith(":") or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                except json.JSONDecodeError as exc:
                    raise ModelStreamError("Model stream contained invalid JSON") from exc
                if isinstance(event, dict) and "error" in event:
                    raise ModelStreamError(f"Model stream error: {event['error']}")
                usage = event.get("usage") if isinstance(event, dict) else None
                if isinstance(usage, dict):
                    input_tokens = self._token_count(usage, "prompt_tokens", "input_tokens")
                    output_tokens = self._token_count(usage, "completion_tokens", "output_tokens")
                    self._set_partial_usage((input_tokens, output_tokens))
                choices = event.get("choices", []) if isinstance(event, dict) else []
                for choice in choices:
                    if not isinstance(choice, dict):
                        continue
                    reason = choice.get("finish_reason")
                    if reason is not None:
                        finish_reason = str(reason)
                    delta = choice.get("delta") or {}
                    if isinstance(delta.get("content"), str):
                        content_parts.append(delta["content"])
                    for tool_delta in delta.get("tool_calls") or []:
                        self._merge_tool_delta(tool_parts, tool_delta)

        if finish_reason is None:
            raise ModelStreamError("Model stream ended without a finish reason")
        tool_calls = []
        for index in sorted(tool_parts):
            partial = tool_parts[index]
            raw_arguments = partial["arguments"]
            try:
                arguments = json.loads(raw_arguments or "{}")
            except json.JSONDecodeError as exc:
                raise ModelStreamError("Model returned invalid JSON tool arguments") from exc
            if not isinstance(arguments, dict):
                raise ModelStreamError("Model tool arguments must be a JSON object")
            tool_calls.append(
                {
                    "id": partial.get("id") or f"call_{index}",
                    "name": partial.get("name", ""),
                    "arguments": arguments,
                }
            )
        return ChatCompletionResult(
            content="".join(content_parts),
            tool_calls=tool_calls,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            finish_reason=finish_reason,
        )

    @staticmethod
    def _configured_max_tokens() -> int:
        raw_value = os.environ.get("MODEL_MAX_TOKENS", "32000").strip()
        try:
            value = int(raw_value)
        except ValueError:
            return 32000
        return value if value > 0 else 32000

    @staticmethod
    def _points_to_stream_options(error: ModelHTTPError) -> bool:
        detail = error.message.lower()
        return "stream_options" in detail or "stream options" in detail

    def _set_partial_usage(self, usage: tuple[int, int] | None) -> None:
        with self._usage_lock:
            self._partial_usage = usage

    def partial_usage(self) -> tuple[int, int] | None:
        with self._usage_lock:
            return self._partial_usage

    def usage_reported(self) -> bool:
        return self._usage_reported

    @staticmethod
    def _token_count(usage: dict[str, Any], primary: str, alternate: str) -> int:
        value = usage.get(primary, usage.get(alternate, 0))
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0

    @staticmethod
    def _merge_tool_delta(parts: dict[int, dict[str, Any]], delta: Any) -> None:
        if not isinstance(delta, dict):
            return
        index = delta.get("index", 0)
        if not isinstance(index, int) or index < 0:
            raise ModelStreamError("Model returned an invalid tool-call index")
        part = parts.setdefault(index, {"id": "", "name": "", "arguments": ""})
        if isinstance(delta.get("id"), str):
            part["id"] += delta["id"]
        function = delta.get("function") or {}
        if isinstance(function.get("name"), str):
            part["name"] += function["name"]
        if isinstance(function.get("arguments"), str):
            part["arguments"] += function["arguments"]
