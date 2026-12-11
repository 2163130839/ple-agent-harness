"""Protocol v1 client for the PLE task evaluator."""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any
from urllib.parse import unquote, urlsplit


MAX_FRAME_BYTES = 16 * 1024 * 1024
MAX_FILE_BYTES = 10_000_000
MAX_USAGE_COUNT = 2**53 - 1
REQUEST_TYPES = {"exec", "read_file", "write_file", "http"}
ONE_WAY_TYPES = {"log", "usage", "done", "error"}


class TaskCancelled(Exception):
    """Raised when the evaluator cancels the active task."""


class ProtocolError(Exception):
    """Raised when a frame cannot be represented by protocol v1."""


class TaskClient:
    """Send task requests and match evaluator results by request id."""

    def __init__(self, websocket: Any, task_message: dict[str, Any] | None = None):
        self.websocket = websocket
        self.task_message = task_message or {}
        self.limits = self.task_message.get("limits") or {}
        self._semaphore = asyncio.Semaphore(8)
        self._send_lock = asyncio.Lock()
        self._next_id = 0
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._reader_task: asyncio.Task[None] | None = None
        self._cancel_event = asyncio.Event()

    @property
    def cancel_event(self) -> asyncio.Event:
        return self._cancel_event

    def _start_reader(self) -> None:
        if self._reader_task is None:
            self._reader_task = asyncio.create_task(self._read_replies())

    async def _read_replies(self) -> None:
        failure: Exception = ConnectionError("WebSocket closed before a result arrived")
        try:
            async for raw_message in self.websocket:
                try:
                    message = json.loads(raw_message)
                except (json.JSONDecodeError, TypeError):
                    continue
                if not isinstance(message, dict):
                    continue
                if message.get("type") == "cancel":
                    self._cancel_event.set()
                    for future in tuple(self._pending.values()):
                        if not future.done():
                            future.set_exception(TaskCancelled(str(message.get("reason", "cancelled"))))
                    failure = TaskCancelled(str(message.get("reason", "cancelled")))
                    continue
                if message.get("type") != "result":
                    continue
                request_id = message.get("id")
                future = self._pending.get(request_id) if isinstance(request_id, str) else None
                if future is not None and not future.done():
                    future.set_result(message)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            failure = exc
        finally:
            for future in tuple(self._pending.values()):
                if not future.done():
                    future.set_exception(failure)

    @staticmethod
    def _check_no_nul(value: Any) -> None:
        if isinstance(value, str):
            if "\x00" in value:
                raise ProtocolError("Outgoing frames cannot contain NUL characters")
        elif isinstance(value, dict):
            for key, item in value.items():
                TaskClient._check_no_nul(key)
                TaskClient._check_no_nul(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                TaskClient._check_no_nul(item)

    @classmethod
    def _encode_frame(cls, frame: dict[str, Any]) -> str:
        if not isinstance(frame, dict) or frame.get("type") not in REQUEST_TYPES | ONE_WAY_TYPES:
            raise ProtocolError("Outgoing frame must have a supported type")
        frame_type = frame["type"]
        if frame_type in REQUEST_TYPES:
            request_id = frame.get("id")
            if not isinstance(request_id, str) or not request_id or len(request_id) > 128:
                raise ProtocolError("Request id must be a non-empty UTF-8 string of at most 128 characters")
        cls._check_no_nul(frame)
        try:
            encoded = json.dumps(frame, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            frame_bytes = encoded.encode("utf-8", errors="strict")
        except (TypeError, ValueError, UnicodeEncodeError) as exc:
            raise ProtocolError(f"Outgoing frame is not valid JSON: {exc}") from exc
        if b"\x00" in frame_bytes:
            raise ProtocolError("Outgoing frame contains a NUL byte")
        if len(frame_bytes) > MAX_FRAME_BYTES:
            raise ProtocolError("Outgoing frame exceeds 16 MiB")
        return encoded

    async def _send(self, frame: dict[str, Any]) -> None:
        encoded = self._encode_frame(frame)
        async with self._send_lock:
            await self.websocket.send(encoded)

    async def _request(self, request: dict[str, Any]) -> dict[str, Any]:
        if self._cancel_event.is_set():
            raise TaskCancelled("task cancelled by evaluator")
        self._start_reader()
        async with self._semaphore:
            if self._cancel_event.is_set():
                raise TaskCancelled("task cancelled by evaluator")
            self._next_id += 1
            request_id = str(self._next_id)
            frame = {**request, "id": request_id}
            future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
            self._pending[request_id] = future
            try:
                await self._send(frame)
                return await future
            finally:
                self._pending.pop(request_id, None)

    async def exec(self, command: str, timeout_sec: int = 120) -> dict[str, Any]:
        if not isinstance(command, str) or not command:
            raise ProtocolError("exec command must be a non-empty string")
        if not isinstance(timeout_sec, int) or isinstance(timeout_sec, bool) or timeout_sec < 1:
            raise ProtocolError("exec timeout_sec must be a positive integer")
        task_limit = self.limits.get("exec_timeout_sec")
        if isinstance(task_limit, int) and task_limit > 0:
            timeout_sec = min(timeout_sec, task_limit)
        return await self._request({"type": "exec", "command": command, "timeout_sec": timeout_sec})

    async def read_file(self, path: str) -> dict[str, Any]:
        if not isinstance(path, str) or not path:
            raise ProtocolError("read_file path must be a non-empty string")
        return await self._request({"type": "read_file", "path": path})

    async def write_file(self, path: str, content: bytes, append: bool = False) -> dict[str, Any]:
        if not isinstance(path, str) or not path:
            raise ProtocolError("write_file path must be a non-empty string")
        if not isinstance(content, bytes):
            raise TypeError("write_file content must be bytes")
        if len(content) > MAX_FILE_BYTES:
            raise ProtocolError("A single write_file request cannot exceed 10 MB")
        if not isinstance(append, bool):
            raise ProtocolError("write_file append must be a boolean")
        payload = base64.b64encode(content).decode("ascii")
        return await self._request(
            {"type": "write_file", "path": path, "content_b64": payload, "append": append}
        )

    async def http(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None,
        body_bytes: bytes,
    ) -> dict[str, Any]:
        if not isinstance(method, str) or not method:
            raise ProtocolError("http method must be a non-empty string")
        if not isinstance(url, str) or not url:
            raise ProtocolError("http url must be a non-empty string")
        if not self._is_task_mcp_url(url):
            raise ProtocolError("http url must match a task mcp_servers URL or a path beneath it")
        if not isinstance(body_bytes, bytes):
            raise TypeError("http body_bytes must be bytes")
        if len(body_bytes) > MAX_FILE_BYTES:
            raise ProtocolError("An HTTP request body cannot exceed 10 MB")
        request_headers = headers or {}
        if not isinstance(request_headers, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in request_headers.items()
        ):
            raise ProtocolError("http headers must be a string-to-string object")
        return await self._request(
            {
                "type": "http",
                "method": method,
                "url": url,
                "headers": request_headers,
                "body_b64": base64.b64encode(body_bytes).decode("ascii"),
            }
        )

    def _is_task_mcp_url(self, url: str) -> bool:
        candidate = urlsplit(url)
        decoded_path = unquote(candidate.path)
        if (
            "\\" in candidate.path
            or "%2f" in candidate.path.lower()
            or "%5c" in candidate.path.lower()
            or ";" in candidate.path
            or "%3b" in candidate.path.lower()
            or any(segment in {".", ".."} for segment in decoded_path.split("/"))
        ):
            return False
        for server in self.task_message.get("mcp_servers", []):
            if not isinstance(server, dict) or not isinstance(server.get("url"), str):
                continue
            base = urlsplit(server["url"])
            if candidate.scheme != base.scheme or candidate.netloc != base.netloc:
                continue
            base_path = base.path.rstrip("/") or "/"
            if candidate.path == base_path or candidate.path.startswith(base_path.rstrip("/") + "/"):
                return True
        return False

    async def send_log(self, text: str) -> None:
        await self._send({"type": "log", "text": str(text)})

    async def send_usage(
        self,
        model: str | None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_read_tokens: int = 0,
    ) -> None:
        for value in (input_tokens, output_tokens, cache_read_tokens):
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= MAX_USAGE_COUNT:
                raise ProtocolError("Usage token counts must be integers between 0 and 2^53 - 1")
        if model is not None and not isinstance(model, str):
            raise ProtocolError("Usage model must be a string or null")
        await self._send(
            {
                "type": "usage",
                "model": model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_tokens": cache_read_tokens,
            }
        )

    async def send_done(self, final_message: str) -> None:
        await self._send({"type": "done", "final_message": str(final_message)})

    async def send_error(self, message: str) -> None:
        await self._send({"type": "error", "message": str(message)})

    async def close(self) -> None:
        task = self._reader_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
