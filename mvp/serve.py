"""WebSocket entry point for one PLE task per connection."""

from __future__ import annotations

import asyncio
import json
import logging
import os

import websockets

from harness import run_session
from model_client import ModelClient
from protocol import TaskClient


MAX_FRAME_BYTES = 16 * 1024 * 1024
LOGGER = logging.getLogger("ple_harness")


async def handle_connection(websocket: object) -> None:
    client = TaskClient(websocket)
    try:
        raw_task = await asyncio.wait_for(websocket.recv(), timeout=120)
        try:
            task_message = json.loads(raw_task)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError(f"First WebSocket frame is not valid JSON: {exc}") from exc
        if not isinstance(task_message, dict) or task_message.get("type") != "task":
            raise ValueError("First WebSocket frame must be a task message")
        if task_message.get("protocol") != 1:
            raise ValueError("Unsupported task protocol version")
        client.task_message = task_message
        client.limits = task_message.get("limits") or {}
        model = ModelClient(usage_callback=client.send_usage)
        await run_session(task_message, client, model)
    except Exception as exc:
        LOGGER.exception("Task session failed")
        try:
            await client.send_error(f"{type(exc).__name__}: {exc}")
        except Exception:
            LOGGER.exception("Could not send task error frame")
    finally:
        await client.close()


async def main() -> None:
    port = int(os.environ["PORT"])
    log_level = os.environ.get("LOG_LEVEL", "info").upper()
    logging.basicConfig(level=getattr(logging, log_level, logging.INFO))
    async with websockets.serve(
        handle_connection,
        "0.0.0.0",
        port,
        max_size=MAX_FRAME_BYTES,
        ping_interval=None,
    ):
        LOGGER.info("PLE harness listening on 0.0.0.0:%d", port)
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
