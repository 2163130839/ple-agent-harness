"""Scenario tests for the task protocol, harness playbooks, and failure paths."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
import urllib.error
import urllib.request

import websockets
from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from digest import digest_project
from protocol import ProtocolError, TaskClient


MEMO_TEXT = (
    "Conclusion: the sample workdir inventory is recorded.\n"
    "Basis: notes.txt and quantities.csv were present in the supplied workdir.\n"
)
WORKDIR = "/tmp/ple-mock-task"
PDF_NOTE = "Fixture note: plant uses a dry cooler."
PDFTO_TEXT_NOTE = "`pdftotext` is unavailable in the task container."
MCP_SESSION_ID = "mock-session-fixed-2026"


def exec_step(command: str) -> dict[str, Any]:
    return {"tool": "exec", "arguments": {"command": command, "timeout_sec": 30}}


def write_step(path: str, content: str) -> dict[str, Any]:
    return {
        "tool": "write_file",
        "arguments": {"path": path, "content": content, "append": False},
    }


def finish_step(content: str) -> dict[str, Any]:
    return {"content": content}


def http_step(body: dict[str, Any], session_id: str | None = None) -> dict[str, Any]:
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if session_id is not None:
        headers["Mcp-Session-Id"] = session_id
    encoded_body = json.dumps(body, separators=(",", ":")).encode("utf-8")
    return {
        "tool": "http",
        "arguments": {
            "method": "POST",
            "url": "__MCP_URL__",
            "headers": headers,
            "body_b64": base64.b64encode(encoded_body).decode("ascii"),
        },
    }


@dataclass
class Scenario:
    name: str
    instruction: str
    fixtures: dict[str, bytes]
    model_steps: list[dict[str, Any]] = field(default_factory=list)
    fail_status: int | None = None
    fail_count: int = 0
    fail_always: bool = False
    limits: dict[str, int] = field(default_factory=dict)
    cancel_after_task_sec: float | None = None
    delay_digest_reply: bool = False
    cancel_repair_round: bool = False
    terminal_timeout_sec: float = 30.0
    mcp_servers: list[dict[str, str]] = field(default_factory=list)
    mcp_url: str = ""


def _minimal_pdf() -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({PDF_NOTE}) Tj ET\n".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"endstream",
    ]

    document = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for object_number, obj in enumerate(objects, start=1):
        offsets.append(len(document))
        document.extend(f"{object_number} 0 obj\n".encode("ascii"))
        document.extend(obj)
        document.extend(b"\nendobj\n")

    xref_offset = len(document)
    document.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    document.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        document.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    document.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    return bytes(document)


def _build_scenarios() -> list[Scenario]:
    memo = Scenario(
        name="memo",
        instruction="Write a short memo to /app/memo.md summarising the workdir listing.",
        fixtures={
            "notes.txt": b"Site walk notes for the mock task.\n",
            "quantities.csv": b"item,quantity,unit\nconduit,12,ft\n",
        },
        model_steps=[
            exec_step("ls -la"),
            write_step("/app/memo.md", MEMO_TEXT),
            finish_step("Wrote /app/memo.md summarizing the workdir listing."),
        ],
    )

    t1 = Scenario(
        name="wind-diaphragm-shear-lite",
        instruction=(
            "Calculate the roof diaphragm shear and the shear-wall loads for the single-storey hall. "
            "Write the calculation book to /app/calculation.md and the result table to /app/results.csv. "
            "Use the wind pressures in loads.csv. Do not exceed the allowable diaphragm shear of 15 kN/m."
        ),
        fixtures={
            "loads.csv": b"surface,wind_pressure,unit\nwall,1.2,kPa\nroof,0.9,kPa\n",
            "roof-plan.txt": b"Diaphragm plan: 60 m by 30 m. Two shear walls share the roof load.\n",
        },
        model_steps=[
            exec_step(
                "cat > calc.py <<'PY'\n"
                "roof_pressure = 0.9\n"
                "roof_width = 30\n"
                "wall_count = 2\n"
                "line_load = roof_pressure * roof_width\n"
                "per_wall = line_load / wall_count\n"
                "print(f'Roof line-load product: {line_load}; per-wall share: {per_wall}')\n"
                "PY\npython3 calc.py"
            ),
            write_step(
                "/app/calculation.md",
                "# Calculation book\n\n"
                "## Inputs\n"
                "- Wall pressure: 1.2 kPa from loads.csv.\n"
                "- Roof pressure: 0.9 kPa from loads.csv.\n"
                "- Roof diaphragm: 60 m by 30 m from roof-plan.txt.\n"
                "- Two shear walls share the simplified roof load.\n\n"
                "## Calculations\n"
                "Using the 30 m plan width: `0.9 * 30 = 27`.\n"
                "Equal share between two walls: `27 / 2 = 13.5`.\n"
                "The resulting per-wall diaphragm shear is 13.5 kN/m, below the 15 kN/m limit.\n\n"
                "The wall pressure is recorded, but a wall resultant is not calculated because wall height "
                "is not provided.\n",
            ),
            write_step(
                "/app/results.csv",
                "quantity,value,unit,source\n"
                "roof_shear_per_wall,13.5,kN/m,loads.csv and roof-plan.txt\n"
                "wall_pressure_input,1.2,kPa,loads.csv\n",
            ),
            exec_step("cat calculation.md && test -s results.csv"),
            finish_step("The simplified roof check gives 13.5 kN/m per wall, within the 15 kN/m limit."),
        ],
    )

    t2 = Scenario(
        name="footing-settlement-lite",
        instruction=(
            "Verify the long-term settlement of the pad footing on clay and issue a verification memo to /app/memo.md. "
            "The predicted settlement must not exceed 50 mm. State whether the predicted 41 mm settlement is within "
            "the 50 mm limit."
        ),
        fixtures={
            "borehole-log.csv": b"layer,thickness_m,soil,compression_index\n1,4,clay,0.35\n",
            "settlement-table.txt": b"Load stage 1: 12 mm\nLoad stage 2: 25 mm\nLoad stage 3: 41 mm\n",
        },
        model_steps=[
            exec_step("ls -la"),
            write_step(
                "/app/memo.md",
                "# Settlement verification memo\n\n"
                "Conclusion: the predicted 41 mm settlement is within the 50 mm limit.\n\n"
                "Basis: settlement-table.txt reports 12 mm, 25 mm, and 41 mm for the three load stages. "
                "borehole-log.csv records a 4 m clay layer with compression index 0.35.\n",
            ),
            finish_step("The settlement check is 41 mm against the 50 mm limit. See /app/memo.md."),
        ],
    )

    cable_instruction = (
        "Size the LV cables and write the cable schedule to /app/cable-schedule.csv and the design basis to "
        "/app/basis.md. Voltage drop must not exceed 3%."
    )
    cable_fixtures = {
        "cable-table.csv": (
            b"circuit,current_A,length_m,voltage_drop_limit_pct\n"
            b"A,120,45,3\nB,180,60,3\nC,240,80,3\n"
        ),
    }
    cable_schedule = (
        "circuit,current_A,length_m,estimated_drop_pct\n"
        "A,120,45,2.1\nB,180,60,2.6\nC,240,80,2.9\n"
    )
    t3 = Scenario(
        name="lv-cable-sizing-lite",
        instruction=cable_instruction,
        fixtures=cable_fixtures,
        model_steps=[
            exec_step("python3 -c \"print('Sample LV cable calculation inputs loaded')\""),
            write_step(
                "/app/basis.md",
                "# Design basis\nThe initial arithmetic check is deliberately incorrect: `240 * 0.05 = 13`.\n",
            ),
            write_step("/app/cable-schedule.csv", cable_schedule),
            finish_step("The initial cable schedule and basis are ready for checking."),
            exec_step("python3 -c \"print('repair recalculation complete')\""),
            write_step(
                "/app/basis.md",
                "# Design basis\n"
                "The independent recheck identified an arithmetic error. Corrected check: `240 * 0.05 = 12`.\n"
                "The supplied table sets a 3% voltage-drop limit for all listed circuits.\n",
            ),
            finish_step("Repaired the basis arithmetic. See /app/cable-schedule.csv and /app/basis.md."),
        ],
    )

    t4 = Scenario(
        name="heat-rejection-lite",
        instruction=(
            "Prepare a life-cycle-cost memo recommending one heat-rejection retrofit option. "
            "Write the memo to /app/lcc-memo.md."
        ),
        fixtures={
            "lcc-table.csv": (
                b"option,life_cycle_cost_usd,period_years\n"
                b"A,1240000,20\nB,1180000,20\n"
            ),
            "existing-plant.pdf": _minimal_pdf(),
        },
        model_steps=[
            exec_step("ls -la"),
            write_step(
                "/app/lcc-memo.md",
                "# Heat-rejection retrofit life-cycle-cost memo\n\n"
                "Recommendation: select option B for the simulated comparison.\n\n"
                "Basis: lcc-table.csv reports 20-year costs of $1,240,000 for option A and $1,180,000 for option B.\n",
            ),
            finish_step("Option B has the lower listed 20-year cost. See /app/lcc-memo.md."),
        ],
    )

    f1 = Scenario(
        name="F1-model-500-retry",
        instruction="Write a short retry memo to /app/retry-memo.md using the supplied input.",
        fixtures={"input.txt": b"Simulated retry fixture for the mock evaluator.\n"},
        model_steps=[
            exec_step("ls -la"),
            write_step("/app/retry-memo.md", "# Retry memo\nThe simulated input was inventoried.\n"),
            finish_step("Wrote the retry memo to /app/retry-memo.md."),
        ],
        fail_status=500,
        fail_count=2,
    )

    f2 = Scenario(
        name="F2-model-400-no-retry",
        instruction="Write a short memo to /app/unavailable-memo.md using the supplied input.",
        fixtures={"input.txt": b"Simulated permanent model failure fixture.\n"},
        fail_status=400,
        fail_always=True,
    )

    f3 = Scenario(
        name="F3-cancel-digest",
        instruction="Write an honest digest-stage memo to /app/cancel-memo.md using the supplied note.",
        fixtures={"input.txt": b"A simulated source note for the cancellation test.\n"},
        cancel_after_task_sec=0.5,
        delay_digest_reply=True,
        terminal_timeout_sec=10,
    )

    f4 = Scenario(
        name="F4-cancel-repair",
        instruction=cable_instruction,
        fixtures=cable_fixtures,
        model_steps=t3.model_steps,
        cancel_repair_round=True,
        terminal_timeout_sec=10,
    )

    f5 = Scenario(
        name="F5-agent-timeout",
        instruction="Write a short memo to /app/timeout-summary.md summarising the supplied input.",
        fixtures={"input.txt": b"Simulated input for a bounded agent-timeout test.\n"},
        model_steps=[
            finish_step("This delayed response should be cut off by the agent budget."),
        ],
        limits={"agent_timeout_sec": 8},
        terminal_timeout_sec=10,
    )

    f6 = Scenario(
        name="F6-concurrency-limit",
        instruction="Exercise a simulated set of independent evaluator commands.",
        fixtures={},
    )
    f7 = Scenario(
        name="F7-oversize-frame-rejected",
        instruction="Check that a simulated oversized file write is rejected locally.",
        fixtures={},
    )
    f8 = Scenario(
        name="F8-nul-frame-rejected",
        instruction="Check that a simulated command with an invalid byte is rejected locally.",
        fixtures={},
    )
    f9 = Scenario(
        name="F9-mcp-http-flow",
        instruction=(
            "Use the local apps MCP service to list its simulated tools, call the mock_echo tool with a test payload, "
            "and write the returned text to /app/mcp-result.txt."
        ),
        fixtures={},
        model_steps=[
            http_step(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "mock-agent", "version": "1"},
                    },
                }
            ),
            http_step({"jsonrpc": "2.0", "method": "notifications/initialized"}, MCP_SESSION_ID),
            http_step({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, MCP_SESSION_ID),
            http_step(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "mock_echo", "arguments": {"text": "simulated payload"}},
                },
                MCP_SESSION_ID,
            ),
            write_step("/app/mcp-result.txt", "mock echo completed\n"),
            finish_step("The simulated MCP tool returned its fixed test response."),
        ],
    )
    f10 = Scenario(
        name="F10-digest-boundaries",
        instruction="Inspect simulated empty, oversized-table, and drawing fixtures.",
        fixtures={},
    )
    return [memo, t1, t2, t3, t4, f1, f2, f3, f4, f5, f6, f7, f8, f9, f10]


class FakeModelHandler(BaseHTTPRequestHandler):
    calls = 0
    calls_lock = threading.Lock()
    scenario: Scenario

    def log_message(self, format_string: str, *args: Any) -> None:
        return

    def do_POST(self) -> None:
        content_length = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(content_length))
        if request.get("model") != "gpt-6.2-astra" or request.get("stream") is not True:
            self.send_error(400, "Expected a streamed request for the configured test model")
            return

        with self.calls_lock:
            type(self).calls += 1
            call_number = type(self).calls

        scenario = type(self).scenario
        should_fail = scenario.fail_always or call_number <= scenario.fail_count
        if should_fail:
            self.send_error(scenario.fail_status or 500, "Injected fake-model failure")
            return

        step_number = call_number - scenario.fail_count - 1
        if scenario.fail_always or step_number < 0 or step_number >= len(scenario.model_steps):
            self.send_error(500, "The fake model received an unexpected request")
            return

        step = scenario.model_steps[step_number]
        if scenario.name == "F5-agent-timeout":
            # The response stalls beyond the configured agent budget.
            time.sleep(20)

        if "tool" in step:
            arguments = dict(step["arguments"])
            if scenario.name == "F9-mcp-http-flow":
                arguments["url"] = scenario.mcp_url
            event = self._tool_event(step["tool"], arguments)
            finish_reason = "tool_calls"
        else:
            event = {
                "choices": [
                    {
                        "index": 0,
                        "delta": {"content": step["content"]},
                        "finish_reason": None,
                    }
                ]
            }
            finish_reason = "stop"

        frames = [event]
        frames.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}]})
        frames.append({"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 8}})
        body = b"".join(
            b"data: " + json.dumps(frame, separators=(",", ":")).encode("utf-8") + b"\n\n"
            for frame in frames
        ) + b"data: [DONE]\n\n"

        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            midpoint = len(body) // 2
            self.wfile.write(body[:midpoint])
            self.wfile.flush()
            self.wfile.write(body[midpoint:])
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return

    @staticmethod
    def _tool_event(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": f"call_{name}",
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": json.dumps(arguments),
                                },
                            }
                        ],
                    },
                    "finish_reason": None,
                }
            ]
        }


class FakeMCPHandler(BaseHTTPRequestHandler):
    requests: list[dict[str, Any]] = []
    requests_lock = threading.Lock()

    def log_message(self, format_string: str, *args: Any) -> None:
        return

    def do_POST(self) -> None:
        content_length = int(self.headers.get("Content-Length", "0"))
        try:
            request = json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "invalid JSON"})
            return

        session_id = self.headers.get("Mcp-Session-Id")
        with self.requests_lock:
            type(self).requests.append(
                {
                    "path": self.path,
                    "request": request,
                    "session_id": session_id,
                    "received_at": time.monotonic(),
                }
            )

        if self.path != "/mcp/":
            self._send_json(404, {"error": "unknown MCP endpoint"})
            return

        method = request.get("method")
        if method == "initialize":
            self._send_json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request.get("id"),
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mock-apps", "version": "1"},
                    },
                },
                include_session=True,
            )
            return

        if session_id != MCP_SESSION_ID:
            self._send_json(400, {"error": "missing or incorrect MCP session id"})
            return

        if method == "notifications/initialized":
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if method == "tools/list":
            self._send_json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request.get("id"),
                    "result": {
                        "tools": [
                            {
                                "name": "mock_echo",
                                "description": "Return the supplied simulated text.",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"text": {"type": "string"}},
                                    "required": ["text"],
                                },
                            }
                        ]
                    },
                },
            )
            return

        if method == "tools/call" and request.get("params", {}).get("name") == "mock_echo":
            self._send_json(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request.get("id"),
                    "result": {"content": [{"type": "text", "text": "mock echo completed"}]},
                },
            )
            return

        self._send_json(400, {"error": "unsupported MCP request"})

    def _send_json(self, status: int, payload: dict[str, Any], include_session: bool = False) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if include_session:
            self.send_header("Mcp-Session-Id", MCP_SESSION_ID)
        self.end_headers()
        self.wfile.write(body)


class FakeEvaluator:
    def __init__(self, task_root: Path, scenario: Scenario):
        self.task_root = task_root
        self.scenario = scenario
        self.final_message = ""
        self.error_message = ""
        self.terminal_type = ""
        self.usage_frames = 0
        self.cancel_sent = False
        self.elapsed_sec = 0.0
        self.requests: list[dict[str, Any]] = []
        self.http_results: list[dict[str, Any]] = []

    def _map_path(self, virtual_path: str) -> Path:
        if virtual_path == "/app":
            return self.task_root
        if virtual_path.startswith("/app/"):
            return self.task_root / virtual_path[len("/app/"):]
        virtual_workdir = WORKDIR
        if virtual_path == virtual_workdir:
            return self.task_root
        if virtual_path.startswith(virtual_workdir + "/"):
            return self.task_root / virtual_path[len(virtual_workdir) + 1:]
        if virtual_path.startswith("/tmp/"):
            return self.task_root / "__tmp__" / virtual_path[len("/tmp/"):]
        return self.task_root / virtual_path.lstrip("/")

    def _translate_command(self, command: str) -> str:
        # Preserve this order: translate the virtual workdir before the helper path and /app.
        command = command.replace("/tmp/ple-mock-task", str(self.task_root))
        helper_path = self._map_path("/tmp/ple-number-recheck.py")
        command = command.replace("/tmp/ple-number-recheck.py", str(helper_path))
        command = command.replace("/app", str(self.task_root))
        return command

    async def run(self, websocket: Any) -> None:
        task_message = {
            "type": "task",
            "protocol": 1,
            "session": f"mock-{self.scenario.name}",
            "instruction": self.scenario.instruction,
            "workdir": WORKDIR,
            "limits": {
                "agent_timeout_sec": self.scenario.limits.get("agent_timeout_sec", 600),
                "exec_timeout_sec": 120,
                "max_output_bytes": 100_000,
                "max_write_bytes": 10_000_000,
            },
            "mcp_servers": self.scenario.mcp_servers,
        }
        started = asyncio.get_running_loop().time()
        await websocket.send(json.dumps(task_message))
        deadline = started + self.scenario.terminal_timeout_sec
        cancel_task = None
        if self.scenario.cancel_after_task_sec is not None:
            cancel_task = asyncio.create_task(
                self._send_cancel_after(websocket, self.scenario.cancel_after_task_sec)
            )

        pending_answers: set[asyncio.Task[dict[str, Any]]] = set()
        receive_task = asyncio.create_task(websocket.recv())
        try:
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError("No terminal frame arrived before the scenario deadline")
                waiting = set(pending_answers)
                waiting.add(receive_task)
                completed, _ = await asyncio.wait(
                    waiting,
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not completed:
                    raise TimeoutError("No terminal frame arrived before the scenario deadline")

                if receive_task in completed:
                    try:
                        raw = receive_task.result()
                    except (ConnectionClosedOK, ConnectionClosedError) as exc:
                        self.terminal_type = "done" if isinstance(exc, ConnectionClosedOK) else "error"
                        self.elapsed_sec = asyncio.get_running_loop().time() - started
                        return
                    receive_task = asyncio.create_task(websocket.recv())
                    message = json.loads(raw)
                    message_type = message.get("type")
                    if message_type == "log":
                        pass
                    elif message_type == "usage":
                        self.usage_frames += 1
                    elif message_type in {"done", "error"}:
                        self._record_terminal(message, started)
                        return
                    else:
                        if message_type not in {"exec", "read_file", "write_file", "http"}:
                            raise RuntimeError(f"Unexpected harness frame type: {message_type}")

                        self.requests.append(message)
                        if self.scenario.cancel_repair_round and self._is_repair_exec(message):
                            await websocket.send(
                                json.dumps({"type": "cancel", "reason": "repair-round test cancel"})
                            )
                            self.cancel_sent = True
                        else:
                            pending_answers.add(asyncio.create_task(self._answer(message)))

                for answer_task in tuple(pending_answers.intersection(completed)):
                    pending_answers.remove(answer_task)
                    result = answer_task.result()
                    try:
                        await websocket.send(json.dumps(result))
                    except (ConnectionClosedOK, ConnectionClosedError) as exc:
                        await asyncio.sleep(0)
                        if receive_task.done():
                            try:
                                raw = receive_task.result()
                            except (ConnectionClosedOK, ConnectionClosedError):
                                raw = None
                            if raw is not None:
                                message = json.loads(raw)
                                if message.get("type") in {"done", "error"}:
                                    self._record_terminal(message, started)
                                    return
                        if not self.terminal_type:
                            self.terminal_type = "done" if isinstance(exc, ConnectionClosedOK) else "error"
                        self.elapsed_sec = asyncio.get_running_loop().time() - started
                        return
        finally:
            tasks_to_close = list(pending_answers)
            if receive_task is not None:
                tasks_to_close.append(receive_task)
            for task in tasks_to_close:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks_to_close, return_exceptions=True)
            if cancel_task is not None and not cancel_task.done():
                cancel_task.cancel()
                await asyncio.gather(cancel_task, return_exceptions=True)

    def _record_terminal(self, message: dict[str, Any], started: float) -> None:
        message_type = message.get("type")
        self.terminal_type = str(message_type)
        if message_type == "done":
            self.final_message = message.get("final_message", "")
        else:
            self.error_message = message.get("message", "unknown harness error")
        self.elapsed_sec = asyncio.get_running_loop().time() - started

    async def _send_cancel_after(self, websocket: Any, delay_sec: float) -> None:
        await asyncio.sleep(delay_sec)
        await websocket.send(json.dumps({"type": "cancel", "reason": "digest-stage test cancel"}))
        self.cancel_sent = True

    @staticmethod
    def _is_repair_exec(request: dict[str, Any]) -> bool:
        return request.get("type") == "exec" and "repair recalculation" in request.get("command", "")

    async def _answer(self, request: dict[str, Any]) -> dict[str, Any]:
        response: dict[str, Any] = {"type": "result", "id": request.get("id")}
        try:
            request_type = request["type"]
            if request_type == "exec":
                command = self._translate_command(request["command"])
                if self.scenario.delay_digest_reply and command.startswith("find . -type f"):
                    await asyncio.sleep(0.8)
                completed = subprocess.run(
                    ["bash", "-c", command],
                    cwd=self.task_root,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=int(request.get("timeout_sec", 120)),
                    check=False,
                )
                output = completed.stdout.decode("utf-8", errors="replace")
                max_output = 100_000
                truncated = len(output.encode("utf-8")) > max_output
                if truncated:
                    output = output[: max_output // 2] + "\n[truncated]\n" + output[-max_output // 2:]
                response.update(
                    {"exit_code": completed.returncode, "output": output, "truncated": truncated, "timed_out": False}
                )
            elif request_type == "read_file":
                path = self._map_path(request["path"])
                raw_content = path.read_bytes()
                response.update(
                    {
                        "ok": True,
                        "content_b64": base64.b64encode(raw_content[:10_000_000]).decode("ascii"),
                        "size": len(raw_content),
                        "truncated": len(raw_content) > 10_000_000,
                    }
                )
            elif request_type == "write_file":
                raw_content = base64.b64decode(request["content_b64"], validate=True)
                if len(raw_content) > 10_000_000:
                    raise ValueError("write payload exceeds 10 MB")
                path = self._map_path(request["path"])
                path.parent.mkdir(parents=True, exist_ok=True)
                mode = "ab" if request.get("append") else "wb"
                with path.open(mode) as destination:
                    destination.write(raw_content)
                response.update({"ok": True, "size": path.stat().st_size})
            elif request_type == "http":
                body = base64.b64decode(request.get("body_b64", ""), validate=True)
                http_request = urllib.request.Request(
                    request["url"],
                    data=body,
                    headers=request.get("headers", {}),
                    method=request["method"],
                )
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                try:
                    with opener.open(http_request, timeout=5) as http_response:
                        status = http_response.status
                        response_headers = dict(http_response.headers.items())
                        response_body = http_response.read()
                except urllib.error.HTTPError as exc:
                    status = exc.code
                    response_headers = dict(exc.headers.items())
                    response_body = exc.read()
                response.update(
                    {
                        "ok": 200 <= status < 300,
                        "status": status,
                        "headers": response_headers,
                        "body_b64": base64.b64encode(response_body).decode("ascii"),
                        "truncated": False,
                    }
                )
                self.http_results.append({"request": request, "response": dict(response)})
            else:
                response.update({"ok": False, "status": 501, "headers": {}, "body_b64": "", "truncated": False})
        except subprocess.TimeoutExpired as exc:
            response.update({"exit_code": 124, "output": str(exc), "truncated": False, "timed_out": True})
        except Exception as exc:
            response.update({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return response


class ProtocolFakeEvaluator:
    def __init__(self, gated_replies: bool = False):
        self.gated_replies = gated_replies
        self.incoming: asyncio.Queue[str | None] = asyncio.Queue()
        self.received: list[dict[str, Any]] = []
        self.receipt_times: dict[str, float] = {}
        self.completion_times: dict[str, float] = {}
        self.release_events: dict[str, asyncio.Event] = {}
        self.completion_events: dict[str, asyncio.Event] = {}
        self.eight_received = asyncio.Event()
        self.ninth_received = asyncio.Event()
        self.reply_tasks: list[asyncio.Task[None]] = []

    async def receive(self, raw: str) -> None:
        request = json.loads(raw)
        request_id = request.get("id")
        self.received.append(request)
        if isinstance(request_id, str):
            self.receipt_times[request_id] = asyncio.get_running_loop().time()
        if len(self.received) == 8:
            self.eight_received.set()
        elif len(self.received) >= 9:
            self.ninth_received.set()

        if self.gated_replies and isinstance(request_id, str):
            release = asyncio.Event()
            self.release_events[request_id] = release
            self.completion_events[request_id] = asyncio.Event()
            self.reply_tasks.append(
                asyncio.create_task(self._reply_when_released(request, release))
            )
        else:
            await self.incoming.put(self._result(request))

    async def _reply_when_released(self, request: dict[str, Any], release: asyncio.Event) -> None:
        request_id = str(request["id"])
        await release.wait()
        await self.incoming.put(self._result(request))
        self.completion_times[request_id] = asyncio.get_running_loop().time()
        self.completion_events[request_id].set()

    async def close(self) -> None:
        for release in self.release_events.values():
            release.set()
        if self.reply_tasks:
            await asyncio.gather(*self.reply_tasks, return_exceptions=True)
        await self.incoming.put(None)

    @staticmethod
    def _result(request: dict[str, Any]) -> str:
        return json.dumps(
            {
                "type": "result",
                "id": request.get("id"),
                "exit_code": 0,
                "output": request.get("command", ""),
                "truncated": False,
                "timed_out": False,
            }
        )


class InMemoryProtocolWebSocket:
    def __init__(self, evaluator: ProtocolFakeEvaluator):
        self.evaluator = evaluator

    def __aiter__(self) -> InMemoryProtocolWebSocket:
        return self

    async def __anext__(self) -> str:
        message = await self.evaluator.incoming.get()
        if message is None:
            raise StopAsyncIteration
        return message

    async def send(self, raw: str) -> None:
        await self.evaluator.receive(raw)


async def _reserve_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


async def _run_concurrency_limit() -> None:
    evaluator = ProtocolFakeEvaluator(gated_replies=True)
    websocket = InMemoryProtocolWebSocket(evaluator)
    client = TaskClient(websocket)
    first_eight_task = asyncio.gather(
        *(client.exec(f"simulated request {index}") for index in range(8))
    )
    ninth_task: asyncio.Task[dict[str, Any]] | None = None
    try:
        await asyncio.wait_for(evaluator.eight_received.wait(), timeout=2)
        _assert(len(evaluator.received) == 8, "evaluator did not receive exactly eight initial requests")
        _assert(not evaluator.completion_times, "an initial request completed before the ninth was queued")

        ninth_task = asyncio.create_task(client.exec("simulated ninth request"))
        await asyncio.sleep(0.05)
        _assert(
            not evaluator.ninth_received.is_set(),
            "the ninth request reached the evaluator before any of the first eight completed",
        )

        first_request_id = str(evaluator.received[0]["id"])
        evaluator.release_events[first_request_id].set()
        await asyncio.wait_for(evaluator.completion_events[first_request_id].wait(), timeout=2)
        await asyncio.wait_for(evaluator.ninth_received.wait(), timeout=2)
        ninth_request_id = str(evaluator.received[8]["id"])
        _assert(
            evaluator.receipt_times[ninth_request_id] > evaluator.completion_times[first_request_id],
            "the ninth request receipt timestamp did not follow the first completion timestamp",
        )

        for release_event in evaluator.release_events.values():
            release_event.set()
        results = await asyncio.wait_for(asyncio.gather(first_eight_task, ninth_task), timeout=2)
        _assert(len(results[0]) == 8, f"expected eight completed initial calls, got {len(results[0])}")
        _assert(
            all(isinstance(result, dict) and result.get("exit_code") == 0 for result in results[0]),
            "one or more of the first eight calls did not complete successfully",
        )
        _assert(
            isinstance(results[1], dict) and results[1].get("exit_code") == 0,
            "the ninth call did not complete successfully",
        )
        _assert(len(evaluator.received) == 9, f"expected nine received frames, got {len(evaluator.received)}")
    finally:
        for release_event in evaluator.release_events.values():
            release_event.set()
        outstanding: list[asyncio.Future[Any]] = [first_eight_task]
        if ninth_task is not None:
            outstanding.append(ninth_task)
        if outstanding:
            await asyncio.sleep(0)
            _, pending = await asyncio.wait(outstanding, timeout=2)
            for task in pending:
                task.cancel()
            await asyncio.gather(*outstanding, return_exceptions=True)
        await client.close()
        await evaluator.close()


async def _run_rejected_protocol_frame(scenario_name: str) -> None:
    evaluator = ProtocolFakeEvaluator()
    websocket = InMemoryProtocolWebSocket(evaluator)
    client = TaskClient(websocket)
    caught: ProtocolError | None = None
    try:
        try:
            if scenario_name == "F7-oversize-frame-rejected":
                await client.write_file("oversized.bin", b"x" * 10_000_001)
            else:
                await client.exec("printf 'simulated\x00command'")
        except ProtocolError as exc:
            caught = exc
        _assert(caught is not None, f"{scenario_name} did not raise ProtocolError")
        await asyncio.sleep(0)
        _assert(
            len(evaluator.received) == 0,
            f"{scenario_name} sent {len(evaluator.received)} frame(s) before rejection",
        )
    finally:
        await client.close()
        await evaluator.close()


def _minimal_dxf_fixture() -> bytes:
    pairs = [
        (0, "SECTION"), (2, "TABLES"),
        (0, "LAYER"), (2, "ARCH"), (70, "0"),
        (0, "LAYER"), (2, "MEP"), (70, "0"),
        (0, "LAYER"), (2, "STRUCT"), (70, "0"),
        (0, "ENDSEC"),
        (0, "SECTION"), (2, "BLOCKS"),
        (0, "BLOCK"), (8, "0"), (2, "TITLE_BLOCK"), (70, "0"),
        (0, "ENDBLK"),
        (0, "BLOCK"), (8, "0"), (2, "NORTH_ARROW"), (70, "0"),
        (0, "ENDBLK"),
        (0, "ENDSEC"),
        (0, "SECTION"), (2, "ENTITIES"),
        (0, "TEXT"), (8, "ARCH"), (1, "ARCH_LABEL"),
        (0, "TEXT"), (8, "MEP"), (1, "MEP_LABEL"),
        (0, "TEXT"), (8, "STRUCT"), (1, "STRUCT_LABEL"),
        (0, "ENDSEC"),
        (0, "EOF"),
    ]
    return ("\n".join(str(value) for pair in pairs for value in pair) + "\n").encode("utf-8")


def _minimal_ifc_fixture() -> bytes:
    return (
        "ISO-10303-21;\n"
        "DATA;\n"
        "#1=IFCWALL('wall-guid',$,'Main Wall',$,$,$,$,'W-01',$);\n"
        "#2=IFCPIPESEGMENT('pipe-guid',$,'Cooling Pipe',$,$,$,$,'P-01',$);\n"
        "#3=IFCCABLECARRIERSEGMENT('cable-guid',$,'Power Tray',$,$,$,$,'C-01',$);\n"
        "#4=IFCDOOR('door-guid',$,'Entry Door',$,$,$,$,'D-01',2100.,900.,$);\n"
        "ENDSEC;\n"
        "END-ISO-10303-21;\n"
    ).encode("utf-8")


def _run_digest_boundary_cases(task_root: Path) -> None:
    empty_root = task_root / "empty"
    empty_root.mkdir()
    empty_digest = digest_project(empty_root, "Inspect the simulated empty workdir.").read_text(encoding="utf-8")
    _assert("*(no files found)*" in empty_digest, "empty workdir digest omitted its no-files inventory entry")

    large_table_root = task_root / "large-table"
    large_table_root.mkdir()
    table_payload = (
        b"row,value\n" + b"SYNTHETIC_OVERSIZE_ROW,123\n" * 10_000
    )[:250_000].ljust(250_000, b"x")
    (large_table_root / "large.csv").write_bytes(table_payload)
    table_digest = digest_project(large_table_root, "Inspect the simulated CSV inventory.").read_text(encoding="utf-8")
    _assert(
        f"| `large.csv` | {len(table_payload)} | csv |" in table_digest,
        "oversized CSV was missing from the digest inventory",
    )
    _assert("SYNTHETIC_OVERSIZE_ROW" not in table_digest, "oversized CSV content was inlined in the digest")
    _assert(table_payload.decode("utf-8") not in table_digest, "the full oversized CSV was copied into the digest")
    _assert("## Large text and tabular files" in table_digest, "oversized CSV has no truncation section")
    _assert("Line count:" in table_digest and "250000 bytes" in table_digest,
            "oversized CSV truncation notice omitted line count or size")
    _assert("head" in table_digest and "awk" in table_digest,
            "oversized CSV truncation notice omitted on-demand exec guidance")

    ifc_root = task_root / "ifc"
    ifc_root.mkdir()
    (ifc_root / "model.ifc").write_bytes(_minimal_ifc_fixture())
    ifc_digest = digest_project(ifc_root, "Inspect the simulated IFC model census.").read_text(encoding="utf-8")
    _assert("## IFC census" in ifc_digest, "IFC census section was omitted")
    _assert("IFCWALL: 1" in ifc_digest, "IFC wall entity count was omitted")
    _assert("IFCPIPESEGMENT: 1" in ifc_digest, "IFC pipe entity count was omitted")
    _assert("IFCCABLECARRIERSEGMENT: 1" in ifc_digest, "IFC cable-carrier entity count was omitted")
    _assert("IFCWALL #1: Main Wall" in ifc_digest, "IFC Name attribute was omitted")
    _assert("IFCDOOR #4: 2100." in ifc_digest, "IFC OverallHeight attribute was omitted")

    dxf_root = task_root / "drawing"
    dxf_root.mkdir()
    (dxf_root / "simulated.dxf").write_bytes(_minimal_dxf_fixture())
    dxf_digest = digest_project(dxf_root, "Inspect the simulated drawing census.").read_text(encoding="utf-8")
    _assert("Layers: ARCH, MEP, STRUCT" in dxf_digest, "DXF census omitted one or more layer table entries")
    _assert("Block names: NORTH_ARROW, TITLE_BLOCK" in dxf_digest, "DXF census omitted one or more blocks")
    for layer_name, label in (
        ("ARCH", "ARCH_LABEL"),
        ("MEP", "MEP_LABEL"),
        ("STRUCT", "STRUCT_LABEL"),
    ):
        _assert(
            f"  {layer_name}:\n    - {label}" in dxf_digest,
            f"DXF census omitted the label for layer {layer_name}",
        )


async def _run_illegal_http_url(mcp_servers: list[dict[str, str]]) -> None:
    evaluator = ProtocolFakeEvaluator()

    async def handler(websocket: Any) -> None:
        try:
            async for raw in websocket:
                await evaluator.receive(raw)
        except (ConnectionClosedOK, ConnectionClosedError):
            return

    async with websockets.serve(handler, "127.0.0.1", 0, ping_interval=None) as server:
        address = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        async with websockets.connect(address, open_timeout=2, proxy=None) as websocket:
            client = TaskClient(websocket, {"mcp_servers": mcp_servers})
            try:
                caught: ProtocolError | None = None
                try:
                    await client.http("POST", "https://not-listed.invalid/mcp/", {}, b"{}")
                except ProtocolError as exc:
                    caught = exc
                _assert(caught is not None, "an http URL outside task mcp_servers was accepted")
                _assert(not evaluator.received, "the illegal http URL produced an evaluator frame")
            finally:
                await client.close()


def _assert_scenario(
    scenario: Scenario,
    evaluator: FakeEvaluator,
    task_root: Path,
    process: subprocess.Popen[bytes],
) -> None:
    name = scenario.name
    _assert(process.poll() is None, f"serve process exited before terminal frame: {process.returncode}")

    if name == "memo":
        memo_path = task_root / "memo.md"
        _assert(evaluator.terminal_type == "done", evaluator.error_message or "memo scenario did not finish")
        _assert(memo_path.is_file() and memo_path.stat().st_size > 0, "memo.md was not written")
        _assert(FakeModelHandler.calls == 3, f"expected 3 model calls, got {FakeModelHandler.calls}")
        _assert("/app/memo.md" in evaluator.final_message, "final_message omitted /app/memo.md")
        return

    if name == "wind-diaphragm-shear-lite":
        calculation = task_root / "calculation.md"
        results = task_root / "results.csv"
        _assert(evaluator.terminal_type == "done", evaluator.error_message or "T1 did not finish")
        _assert(calculation.is_file() and calculation.stat().st_size > 0, "calculation.md is missing or empty")
        _assert(results.is_file() and results.stat().st_size > 0, "results.csv is missing or empty")
        calculation_text = calculation.read_text(encoding="utf-8")
        _assert("0.9 * 30 = 27" in calculation_text, "calculation.md omitted the first rechecked equation")
        _assert("27 / 2 = 13.5" in calculation_text, "calculation.md omitted the second rechecked equation")
        _assert("Independent number check: PASS" in evaluator.final_message, "independent recheck did not pass")
        _assert("/app/calculation.md" in evaluator.final_message, "final_message omitted calculation.md")
        _assert("/app/results.csv" in evaluator.final_message, "final_message omitted results.csv")
        _assert(FakeModelHandler.calls == 5, f"T1 should avoid repair, got {FakeModelHandler.calls} model calls")
        return

    if name == "footing-settlement-lite":
        memo_path = task_root / "memo.md"
        _assert(evaluator.terminal_type == "done", evaluator.error_message or "T2 did not finish")
        _assert(memo_path.is_file() and memo_path.stat().st_size > 0, "memo.md is missing or empty")
        memo_text = memo_path.read_text(encoding="utf-8")
        _assert("41 mm" in memo_text and "50 mm" in memo_text, "memo omitted the settlement and limit values")
        _assert("PASS: re-read quantities compared with 50 mm" in evaluator.final_message,
                "upper-bound settlement constraint did not pass re-read")
        _assert(FakeModelHandler.calls == 3, f"T2 expected 3 model calls, got {FakeModelHandler.calls}")
        return

    if name == "lv-cable-sizing-lite":
        basis_path = task_root / "basis.md"
        schedule_path = task_root / "cable-schedule.csv"
        _assert(evaluator.terminal_type == "done", evaluator.error_message or "T3 did not finish")
        _assert(basis_path.is_file() and schedule_path.is_file(), "T3 deliverables are missing")
        basis_text = basis_path.read_text(encoding="utf-8")
        _assert("240 * 0.05 = 12" in basis_text, "repair did not write the correct basis equation")
        _assert("Independent number check: PASS" in evaluator.final_message, "T3 final independent recheck failed")
        _assert(FakeModelHandler.calls > 4, "T3 did not enter the repair round")
        _assert(FakeModelHandler.calls == 7, f"T3 expected 7 scripted model calls, got {FakeModelHandler.calls}")
        return

    if name == "heat-rejection-lite":
        memo_path = task_root / "lcc-memo.md"
        digest_path = task_root / "digest.md"
        _assert(evaluator.terminal_type == "done", evaluator.error_message or "T4 did not finish")
        _assert(memo_path.is_file() and memo_path.stat().st_size > 0, "lcc-memo.md is missing or empty")
        _assert(digest_path.is_file(), "digest.md is missing")
        digest_text = digest_path.read_text(encoding="utf-8")
        extracted = PDF_NOTE in digest_text
        unavailable_note = PDFTO_TEXT_NOTE in digest_text
        _assert("pdf" in digest_text.lower(), "digest.md has no PDF section")
        _assert(extracted != unavailable_note, "digest must contain exactly one PDF extraction outcome")
        _assert(FakeModelHandler.calls == 3, f"T4 expected 3 model calls, got {FakeModelHandler.calls}")
        return

    if name == "F1-model-500-retry":
        memo_path = task_root / "retry-memo.md"
        _assert(evaluator.terminal_type == "done", evaluator.error_message or "F1 did not recover to done")
        _assert(memo_path.is_file() and memo_path.stat().st_size > 0, "retry memo was not written")
        _assert("ModelError" not in evaluator.final_message, "ModelError appeared after retry recovery")
        _assert(FakeModelHandler.calls == 5, f"F1 expected two 500s plus three model steps, got {FakeModelHandler.calls}")
        return

    if name == "F2-model-400-no-retry":
        _assert(evaluator.terminal_type == "error", "F2 should send error rather than done")
        _assert("ModelHTTPError" in evaluator.error_message, "F2 error did not report the HTTP 400 failure")
        _assert(FakeModelHandler.calls == 1, f"HTTP 400 should not retry, got {FakeModelHandler.calls} requests")
        return

    if name == "F3-cancel-digest":
        _assert(evaluator.terminal_type == "done", evaluator.error_message or "F3 did not send done")
        _assert(evaluator.cancel_sent, "F3 did not send cancel")
        _assert("No deliverable has been written yet." in evaluator.final_message,
                "F3 did not provide an honest best-summary")
        _assert(evaluator.elapsed_sec <= 10, f"F3 terminal frame took {evaluator.elapsed_sec:.2f}s")
        _assert(FakeModelHandler.calls == 0, "F3 unexpectedly called the fake model")
        return

    if name == "F4-cancel-repair":
        _assert(evaluator.terminal_type == "done", evaluator.error_message or "F4 did not send done")
        _assert(evaluator.cancel_sent, "F4 did not cancel in the repair round")
        _assert((task_root / "basis.md").is_file(), "F4 cancellation lost the written basis.md")
        _assert((task_root / "cable-schedule.csv").is_file(), "F4 cancellation lost the written schedule")
        _assert(FakeModelHandler.calls == 5, f"F4 cancellation did not occur at repair call 5: {FakeModelHandler.calls}")
        _assert(evaluator.elapsed_sec <= 10, f"F4 terminal frame took {evaluator.elapsed_sec:.2f}s")
        return

    if name == "F5-agent-timeout":
        _assert(5.0 <= evaluator.elapsed_sec <= 8.5,
                f"F5 returned outside the expected 80% timeout window: {evaluator.elapsed_sec:.2f}s")
        _assert(
            evaluator.terminal_type == "done",
            "F5 expected done with the best summary, "
            f"got {evaluator.terminal_type!r} after {evaluator.elapsed_sec:.2f}s: "
            f"{evaluator.error_message or evaluator.final_message}",
        )
        _assert("No deliverable has been written yet." in evaluator.final_message,
                "F5 did not return the best available summary")
        _assert(FakeModelHandler.calls >= 1, "F5 did not reach the sleeping fake model")
        return

    if name == "F9-mcp-http-flow":
        result_path = task_root / "mcp-result.txt"
        _assert(evaluator.terminal_type == "done", evaluator.error_message or "F9 did not finish")
        _assert(result_path.is_file() and result_path.read_text(encoding="utf-8") == "mock echo completed\n",
                "F9 did not write the simulated MCP result")
        _assert(FakeModelHandler.calls == 6, f"F9 expected four MCP calls, a result write, and a final response, got {FakeModelHandler.calls}")
        _assert(len(evaluator.http_results) == 4, f"F9 expected four HTTP results, got {len(evaluator.http_results)}")
        tool_result = evaluator.http_results[-1]["response"]
        _assert(tool_result.get("ok") is True, "the MCP tools/call HTTP result did not report ok")
        _assert(tool_result.get("status") == 200, f"MCP tools/call returned HTTP {tool_result.get('status')}")
        tool_body = json.loads(base64.b64decode(tool_result["body_b64"], validate=True))
        _assert(
            tool_body.get("result", {}).get("content", [{}])[0].get("text") == "mock echo completed",
            "MCP tools/call did not return the fake tool response",
        )
        requests = FakeMCPHandler.requests
        _assert(len(requests) == 4, f"fake MCP server expected four protocol requests, got {len(requests)}")
        methods = [item["request"].get("method") for item in requests]
        _assert(
            methods == ["initialize", "notifications/initialized", "tools/list", "tools/call"],
            f"MCP request sequence was {methods}",
        )
        session_ids = [item["session_id"] for item in requests]
        _assert(session_ids[0] is None, "initialize unexpectedly carried an MCP session id")
        _assert(
            session_ids[1:] == [MCP_SESSION_ID, MCP_SESSION_ID, MCP_SESSION_ID],
            f"MCP session id was not reused by subsequent requests: {session_ids}",
        )
        _assert(sum(session_id == MCP_SESSION_ID for session_id in session_ids) >= 2,
                "fake MCP server did not receive at least two requests with the fixed session id")
        return

    raise AssertionError(f"No assertions registered for {name}")


async def _run_scenario(scenario: Scenario) -> tuple[bool, str]:
    # calls is a class variable, so reset it before each independent fake-model server.
    FakeModelHandler.calls = 0
    FakeModelHandler.scenario = scenario
    model_server: ThreadingHTTPServer | None = None
    model_thread: threading.Thread | None = None
    mcp_server: ThreadingHTTPServer | None = None
    mcp_thread: threading.Thread | None = None
    process: subprocess.Popen[bytes] | None = None
    try:
        if scenario.name == "F9-mcp-http-flow":
            FakeMCPHandler.requests = []
            mcp_server = ThreadingHTTPServer(("127.0.0.1", 0), FakeMCPHandler)
            mcp_server.daemon_threads = True
            mcp_thread = threading.Thread(target=mcp_server.serve_forever, daemon=True)
            mcp_thread.start()
            scenario.mcp_url = f"http://127.0.0.1:{mcp_server.server_port}/mcp/"
            scenario.mcp_servers = [{"name": "apps", "url": scenario.mcp_url}]

        with tempfile.TemporaryDirectory(prefix=f"ple-{scenario.name}-") as temp_dir:
            task_root = Path(temp_dir)
            for relative_path, content in scenario.fixtures.items():
                fixture_path = task_root / relative_path
                fixture_path.parent.mkdir(parents=True, exist_ok=True)
                fixture_path.write_bytes(content)

            if scenario.name == "F6-concurrency-limit":
                await _run_concurrency_limit()
                _assert(FakeModelHandler.calls == 0, "F6 unexpectedly called the fake model")
                return True, ""
            if scenario.name in {"F7-oversize-frame-rejected", "F8-nul-frame-rejected"}:
                await _run_rejected_protocol_frame(scenario.name)
                _assert(FakeModelHandler.calls == 0, f"{scenario.name} unexpectedly called the fake model")
                return True, ""
            if scenario.name == "F10-digest-boundaries":
                _run_digest_boundary_cases(task_root)
                _assert(FakeModelHandler.calls == 0, "F10 unexpectedly called the fake model")
                return True, ""

            model_server = ThreadingHTTPServer(("127.0.0.1", 0), FakeModelHandler)
            model_server.daemon_threads = True
            model_thread = threading.Thread(target=model_server.serve_forever, daemon=True)
            model_thread.start()
            port = await _reserve_port()
            env = os.environ.copy()
            env.update(
                {
                    "PORT": str(port),
                    "MODEL_BASE_URL": f"http://127.0.0.1:{model_server.server_port}/v1",
                    "MODEL_API_KEY": "",
                    "MODEL_NAME": "gpt-6.2-astra",
                    "LOG_LEVEL": "warning",
                    "NO_PROXY": "127.0.0.1,localhost",
                    "no_proxy": "127.0.0.1,localhost",
                }
            )
            serve_path = Path(__file__).resolve().parents[1] / "serve.py"
            process = subprocess.Popen(
                [sys.executable, str(serve_path)],
                cwd=serve_path.parent,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            evaluator = FakeEvaluator(task_root, scenario)
            try:
                address = f"ws://127.0.0.1:{port}"
                websocket = None
                for _ in range(100):
                    if process.poll() is not None:
                        break
                    try:
                        websocket = await websockets.connect(address, open_timeout=1, proxy=None)
                        break
                    except (OSError, asyncio.TimeoutError):
                        await asyncio.sleep(0.1)
                if websocket is None:
                    raise RuntimeError("Harness server did not accept a WebSocket connection")
                async with websocket:
                    await evaluator.run(websocket)
                _assert_scenario(scenario, evaluator, task_root, process)
                if scenario.name == "F9-mcp-http-flow":
                    await _run_illegal_http_url(scenario.mcp_servers)
                return True, ""
            except Exception as exc:
                detail = f"{type(exc).__name__}: {exc}"
                if process.poll() is not None:
                    stdout, stderr = process.communicate()
                    process_output = (stdout + stderr).decode("utf-8", errors="replace").strip()
                    if process_output:
                        detail += f"; serve output: {process_output}"
                return False, detail
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                if process.stdout is not None and process.stderr is not None:
                    process.communicate()
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        if model_server is not None:
            model_server.shutdown()
            model_server.server_close()
        if model_thread is not None:
            model_thread.join(timeout=2)
        if mcp_server is not None:
            mcp_server.shutdown()
            mcp_server.server_close()
        if mcp_thread is not None:
            mcp_thread.join(timeout=2)


async def _run_suite() -> bool:
    scenarios = _build_scenarios()
    failures = 0
    for scenario in scenarios:
        passed, reason = await _run_scenario(scenario)
        if passed:
            print(f"PASS {scenario.name}")
        else:
            failures += 1
            print(f"FAIL {scenario.name} {reason}")
    print(f"RESULT {len(scenarios) - failures}/{len(scenarios)} scenarios passed")
    return failures == 0


if __name__ == "__main__":
    suite_started = time.monotonic()
    suite_passed = asyncio.run(_run_suite())
    print(f"TOTAL RUNTIME {time.monotonic() - suite_started:.2f}s")
    sys.exit(0 if suite_passed else 1)
