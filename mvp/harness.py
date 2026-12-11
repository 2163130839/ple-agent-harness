"""Task agent loop: digest, plan, act, verify, and finish."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import shlex
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any

from digest import ProjectFile, extract_quantities, ifc_census, render_digest
from model_client import ChatCompletionResult, ModelClient, ModelError
from protocol import TaskCancelled, TaskClient


MAX_MODEL_TURNS = 40
WRITE_CHUNK_BYTES = 7_500_000
PLAYBOOK_KEYWORDS = {
    "calculation": ("calculation", "calculate", "compute", "sizing", "size", "shear", "load"),
    "memo": ("memo", "memorandum", "verify", "issue", "review", "write a memo", "write an engineering memo"),
    "drawing-revision": ("drawing revision", "revise the drawing", "redline", "revised sheet", "revision cloud"),
    "model-build": ("ifc", "build a model", "create a model", "route", "geometry"),
    "review-response": ("review response", "respond to", "response to comments", "review comments", "close the review"),
}

PLAYBOOK_NAMES = tuple(PLAYBOOK_KEYWORDS)
CALCULATION_VERB_RE = re.compile(r"\b(?:calculate|compute|size|check)\b", re.IGNORECASE)
CALCULATION_HEADER_TERMS = (
    "load", "loads", "quantity", "quantities", "pressure", "pressures", "current", "voltage",
    "settle", "settlement", "shear", "force", "moment", "capacity", "demand", "power",
)
REVIEW_FILE_RE = re.compile(r"(?:review|comment|comments|markup|redline)", re.IGNORECASE)

PLAYBOOK_INSTRUCTIONS = {
    "calculation": """Calculation playbook
1. Copy every input used by the task from the deterministic digest. Record the literal value, unit, and source file for each input. Do not use typical values. If an input is absent, write that it was not provided and do not invent it.
2. Write `calc.py` with explicit formulas and explicit unit conversions. Add a source-file comment beside every input value. Run `calc.py` in the task container.
3. Write `/app/results.csv` with exactly these columns: `quantity,value,unit,source`. Include the source file for every result and input row that is reported.
4. Write `/app/calculation.md` using this complete skeleton and fill every section.
   # Calculation book
   ## Inputs
   ## Method
   ## Calculations
   ## Results
   ## Constraint check
   ## Notes
   The Calculations section must show independent binary equations in the form `a op b = c` for every material arithmetic step. The Constraint check section must compare each constraint numerically and label it PASS or FAIL. Put missing inputs, limits, and assumptions in Notes.
5. Self-check by running an independent recheck script over every explicit binary equation, comparing every constraint numerically, and confirming that all requested files are present and non-empty.""",
    "memo": """Memo playbook
1. Put the conclusion first in one sentence. State whether the requirement is met or not met and include the key number.
2. Trace every conclusion to evidence in the deterministic digest. Cite the digest filename and the line or table name after each item. Do not make unsourced assertions.
3. Write `/app/memo.md`, or the path specified by the instruction, with this structure.
   To / From / Date / Subject header
   Conclusion
   Basis, with per-item evidence and numbers
   Attachments, listing every supporting file
   Open items, with an honest statement of unfinished work
4. Self-check that every conclusion number matches the digest item by item, every attachment file exists, and the memo is non-empty.
5. The final response must repeat the conclusion and every deliverable path. Do not finish with only a status such as “done”.""",
    "drawing-revision": """Drawing-revision playbook outline
1. Write change notes for each requested revision.
2. Add a comment-handling table with original comment, disposition, and drawing location.
3. Add a drawing index and list each drawing file.
4. Self-check that every comment has a disposition and every indexed file exists.""",
    "model-build": """Model-build playbook outline
1. Write a component list with at least one component.
2. Write and run a geometry-generation script, recording its output.
3. Perform a clash self-check and record the result.
4. Self-check that the component count is greater than zero and the component list matches the script output.""",
    "review-response": """Review-response playbook outline
1. Create an item-by-item check table with review comment, response, and evidence path.
2. Add a conclusion and a to-do list for remaining work.
3. Self-check that no comment is unanswered and every evidence path exists.""",
}

@dataclass
class Verification:
    deliverable_status: dict[str, str]
    constraint_status: list[str]
    number_status: str
    deliverable_contents: dict[str, str] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        constraints_passed = all(re.search(r"\bFAIL:", status) is None for status in self.constraint_status)
        return (
            all(status == "present and non-empty" for status in self.deliverable_status.values())
            and constraints_passed
            and not self.number_status.startswith("FAIL")
        )

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "exec",
            "description": "Run a shell command in the task workdir.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}, "timeout_sec": {"type": "integer"}},
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a task-container file as bytes encoded in Base64.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write text or Base64-encoded bytes to a task-container file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "content_b64": {"type": "string"},
                    "append": {"type": "boolean"},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "http",
            "description": "Call a task-local MCP server listed in the task message.",
            "parameters": {
                "type": "object",
                "properties": {
                    "method": {"type": "string"},
                    "url": {"type": "string"},
                    "headers": {"type": "object", "additionalProperties": {"type": "string"}},
                    "body_b64": {"type": "string"},
                },
                "required": ["method", "url"],
                "additionalProperties": False,
            },
        },
    },
]

SYSTEM_PROMPT = """You are an engineering project agent working only with the task-container tools provided.
Read the instruction, the first-choice routing decision, and the deterministic project digest before acting. Follow the selected playbook and all requested deliverables and hard constraints. The first-choice playbook is a heuristic. Confirm it or correct it based on the instruction and digest, then begin the final response with `Final playbook: <calculation|memo|drawing-revision|model-build|review-response>`.
Use exec to run scripts for calculations and make formulas, inputs, units, and sources explicit. Write deliverables to their requested paths and inspect them before finishing. For memo work, put a one-sentence met/not met conclusion with its key number first, trace each conclusion to a digest filename and line or table name, list attachments, and state open items honestly. The final response must repeat the conclusion and every deliverable path. Do not use provider-hosted tools, external services, or network access. Use at most one tool action per turn. Finish with a concise statement of files produced, conclusions, and the final playbook."""

NUMBER_RECHECK_SCRIPT = r'''import re
import sys
from decimal import Decimal, InvalidOperation

number = r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
equation = re.compile(rf"({number})\s*([+*/-])\s*({number})\s*=\s*({number})")
checked = 0
failed = 0
for path in sys.argv[1:]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as source:
            lines = source.readlines()
    except OSError as exc:
        print(f"FAIL {path}: {exc}")
        failed += 1
        continue
    for line_number, line in enumerate(lines, 1):
        for match in equation.finditer(line):
            left_text, operator, right_text, expected_text = match.groups()
            try:
                left = Decimal(left_text.replace(",", ""))
                right = Decimal(right_text.replace(",", ""))
                expected = Decimal(expected_text.replace(",", ""))
                if operator == "+":
                    actual = left + right
                elif operator == "-":
                    actual = left - right
                elif operator == "*":
                    actual = left * right
                else:
                    actual = left / right
                tolerance = max(Decimal(1), abs(expected)) * Decimal("1e-9")
                passed = abs(actual - expected) <= tolerance
            except (InvalidOperation, ZeroDivisionError):
                passed = False
            checked += 1
            if passed:
                print(f"PASS {path}:{line_number} {match.group(0)}")
            else:
                print(f"FAIL {path}:{line_number} {match.group(0)}")
                failed += 1
if checked == 0:
    print("No explicit binary arithmetic equations found in deliverables.")
sys.exit(1 if failed else 0)
'''


def _stream_ifc_census_command(relative_path: str) -> str:
    path_literal = json.dumps(relative_path, ensure_ascii=True)
    script = f'''import re
from collections import Counter

path = {path_literal}
pattern = re.compile(r"#\\d+\\s*=\\s*(IFC[A-Z0-9_]+)\\s*\\(", re.IGNORECASE)
counts = Counter()
buffer = ""
def count_safe_matches(text, final=False):
    cutoff = len(text) if final else max(0, len(text) - 1024)
    matches = list(pattern.finditer(text))
    if not final:
        cutoff = min(
            cutoff,
            min((match.start() for match in matches if match.end() > cutoff), default=cutoff),
        )
    for match in matches:
        if match.end() <= cutoff:
            counts[match.group(1).upper()] += 1
    return text[cutoff:]

with open(path, "r", encoding="utf-8", errors="replace") as source:
    while chunk := source.read(1024 * 1024):
        buffer = count_safe_matches(buffer + chunk)
count_safe_matches(buffer, final=True)
print("Scan mode: streaming because the IFC file exceeds 10 MB.")
print("Entity counts:")
for entity_type in sorted(counts):
    print(f"- {{entity_type}}: {{counts[entity_type]}}")
if not counts:
    print("- none found")
print("Attributes:")
print("  omitted during streaming count to avoid retaining large-file attributes in memory")
'''
    return f"python3 -c {shlex.quote(script)}"

async def _write_in_chunks(client: TaskClient, path: str, content: bytes) -> dict[str, Any]:
    if not content:
        return await client.write_file(path, b"")
    result: dict[str, Any] = {}
    for offset in range(0, len(content), WRITE_CHUNK_BYTES):
        result = await client.write_file(
            path,
            content[offset:offset + WRITE_CHUNK_BYTES],
            append=offset > 0,
        )
        if result.get("ok") is False:
            return result
    return result

def _parse_inventory(output: str) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for line in output.splitlines():
        relative_path, separator, raw_size = line.partition("\t")
        if not separator or not relative_path:
            continue
        try:
            size = int(raw_size)
        except ValueError:
            continue
        if size >= 0:
            found.append((relative_path.removeprefix("./"), size))
    return sorted(found)

async def _collect_digest(client: TaskClient, instruction: str) -> str:
    listing = await client.exec("find . -type f -printf '%P\\t%s\\n' | sort", timeout_sec=60)
    if listing.get("ok") is False or listing.get("exit_code", 0) != 0:
        raise RuntimeError(f"Could not list workdir files: {listing.get('error', listing.get('output', 'unknown error'))}")
    inventory = _parse_inventory(str(listing.get("output", "")))
    files: list[ProjectFile] = []
    pdf_paths = [path for path, _ in inventory if PurePosixPath(path).suffix.lower() == ".pdf"]
    pdf_texts: dict[str, str] = {}
    pdf_notes: dict[str, str] = {}
    large_text_line_counts: dict[str, int] = {}
    has_pdftotext = False
    if pdf_paths:
        probe = await client.exec("command -v pdftotext >/dev/null 2>&1 && printf yes || printf no", timeout_sec=10)
        has_pdftotext = str(probe.get("output", "")).strip() == "yes"

    for relative_path, size in inventory:
        suffix = PurePosixPath(relative_path).suffix.lower()
        if suffix in {".csv", ".tsv", ".md", ".txt"} and size >= 200_000:
            line_count_result = await client.exec(
                f"wc -l < {shlex.quote(relative_path)}",
                timeout_sec=30,
            )
            if line_count_result.get("exit_code") == 0:
                try:
                    large_text_line_counts[relative_path] = int(str(line_count_result.get("output", "")).strip())
                except ValueError:
                    pass
        needs_content = (suffix in {".csv", ".tsv", ".md", ".txt"} and size < 200_000) or (
            suffix == ".dxf" and size <= 10_000_000
        )
        content = None
        ifc_census_text = None
        if suffix == ".ifc":
            if size <= 10_000_000:
                needs_content = True
            else:
                census_result = await client.exec(_stream_ifc_census_command(relative_path), timeout_sec=120)
                if census_result.get("exit_code") == 0:
                    ifc_census_text = str(census_result.get("output", "")).strip()
        if needs_content:
            result = await client.read_file(relative_path)
            if result.get("ok") and isinstance(result.get("content_b64"), str) and not result.get("truncated"):
                try:
                    content = base64.b64decode(result["content_b64"], validate=True)
                except (ValueError, base64.binascii.Error):
                    content = None
        if suffix == ".ifc" and content is not None:
            ifc_census_text = ifc_census(content.decode("utf-8", errors="replace"))
        files.append(
            ProjectFile(
                relative_path,
                size,
                content,
                ifc_census_text,
                large_text_line_counts.get(relative_path),
            )
        )
        if suffix == ".pdf":
            if not has_pdftotext:
                pdf_notes[relative_path] = "`pdftotext` is unavailable in the task container."
            else:
                command = f"pdftotext -layout {shlex.quote(relative_path)} -"
                extraction = await client.exec(command, timeout_sec=120)
                if extraction.get("exit_code") == 0:
                    pdf_texts[relative_path] = str(extraction.get("output", ""))
                    if extraction.get("truncated"):
                        pdf_notes[relative_path] = "Text was extracted but the evaluator truncated command output."
                else:
                    detail = str(extraction.get("output", extraction.get("error", "unknown error"))).strip()
                    pdf_notes[relative_path] = f"`pdftotext` failed: {detail}"

    digest = render_digest(files, instruction, pdf_texts, pdf_notes)
    if listing.get("truncated"):
        digest += "\nFile inventory warning: the evaluator truncated the listing command output.\n"
    write_result = await _write_in_chunks(client, "digest.md", digest.encode("utf-8"))
    if write_result.get("ok") is False:
        raise RuntimeError(f"Could not write digest.md: {write_result.get('error', 'unknown error')}")
    return digest

def _select_playbook(instruction: str, digest: str = "") -> str:
    lowered = instruction.lower()
    scores = {
        playbook: sum(lowered.count(keyword) for keyword in keywords)
        for playbook, keywords in PLAYBOOK_KEYWORDS.items()
    }

    digest_paths = re.findall(r"(?i)(?<![\w.-])([^\s`|]+\.[A-Za-z0-9_-]+)(?![\w.-])", digest)

    has_dxf = any(path.lower().endswith(".dxf") for path in digest_paths)
    has_ifc = any(path.lower().endswith(".ifc") for path in digest_paths)
    has_review_files = any(REVIEW_FILE_RE.search(PurePosixPath(path).name) for path in digest_paths)

    calculation_table = False
    csv_blocks = re.finditer(
        r"(?ms)^###\s+`[^`]+\.csv`\s*\n\s*(?P<fence>`{3,})[^\n]*\n(?P<table>.*?)^\s*(?P=fence)\s*$",
        digest,
    )
    for block in csv_blocks:
        first_row = next((line.strip() for line in block.group("table").splitlines() if line.strip()), "")
        headers = re.split(r"[,\t;|]", first_row.lower())
        if any(
            re.search(rf"\b{re.escape(term)}\b", re.sub(r"[_-]+", " ", header))
            for header in headers
            for term in CALCULATION_HEADER_TERMS
        ):
            calculation_table = True
            break

    instruction_has_calculation_verb_and_number = bool(
        CALCULATION_VERB_RE.search(instruction) and re.search(r"\d", instruction)
    )
    if calculation_table:
        scores["calculation"] += 4
    if instruction_has_calculation_verb_and_number:
        scores["calculation"] += 3
    if has_dxf:
        scores["drawing-revision"] += 3
    if has_ifc:
        scores["model-build"] += 3
    if has_review_files:
        scores["review-response"] += 3

    if max(scores.values(), default=0) == 0:
        return "memo"
    return max(PLAYBOOK_KEYWORDS, key=lambda playbook: scores[playbook])


def _is_url_reference(instruction: str, position: int) -> bool:
    delimiters = " \t\r\n<>()\"'"
    token_start = max(instruction.rfind(delimiter, 0, position) for delimiter in delimiters)
    return bool(re.search(r"https?://", instruction[token_start + 1:position], re.IGNORECASE))


def _plan(instruction: str, workdir: str, digest: str = "") -> tuple[str, list[str], list[str]]:
    playbook = _select_playbook(instruction, digest)
    absolute_pattern = r"(?<![A-Za-z0-9_./:-])/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.[A-Za-z0-9_-]+"
    relative_pattern = r"(?<![A-Za-z0-9_./:-])(?:\./)?(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.[A-Za-z0-9_-]+"
    paths = [match.group(0) for match in re.finditer(absolute_pattern, instruction)]
    for match in re.finditer(relative_pattern, instruction):
        if not _is_url_reference(instruction, match.start()):
            paths.append(match.group(0))
    deliverables = set()
    for raw_path in paths:
        path = raw_path.rstrip(".,;:)")
        if not path:
            continue
        if path.startswith("/"):
            deliverables.add(path)
        else:
            relative_path = path.removeprefix("./")
            absolute_workdir = PurePosixPath(workdir)
            if not absolute_workdir.is_absolute():
                absolute_workdir = PurePosixPath("/") / absolute_workdir
            deliverables.add(str(absolute_workdir / relative_path))
    deliverables = sorted(deliverables)
    if not deliverables:
        suggested_names = {
            "calculation": ("calculation.md", "results.csv"),
            "memo": ("memo.md",),
            "drawing-revision": ("revision-notes.md",),
            "model-build": ("model-summary.md",),
            "review-response": ("review-response.md",),
        }[playbook]
        absolute_workdir = PurePosixPath(workdir)
        if not absolute_workdir.is_absolute():
            absolute_workdir = PurePosixPath("/") / absolute_workdir
        deliverables = [str(absolute_workdir / name) for name in suggested_names]

    constraint_words = (
        "must", "shall", "required", "do not", "must not", "shall not", "never", "ensure",
        "include", "at least", "no more than", "less than", "greater than", "within", "only",
        "minimum", "maximum", "max", "min", "cannot", "not exceed", "avoid", "prohibited",
    )
    hard_constraints = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", instruction):
        text = sentence.strip(" \t-•")
        if text and any(word in text.lower() for word in constraint_words):
            hard_constraints.append(text)
    hard_constraints.extend(f"Create a non-empty deliverable at {path}." for path in deliverables)
    return playbook, deliverables, list(dict.fromkeys(hard_constraints))

def _task_prompt(task: dict[str, Any], playbook: str, deliverables: list[str], constraints: list[str], digest: str) -> str:
    constraint_text = "\n".join(f"{index}. {item}" for index, item in enumerate(constraints, 1))
    if not constraint_text:
        constraint_text = "No explicit hard constraints were extracted. Preserve the task requirements in the instruction."
    playbook_text = "\n\n".join(
        f"{name}\n{PLAYBOOK_INSTRUCTIONS[name]}"
        for name in PLAYBOOK_NAMES
    )
    return (
        f"Task instruction, verbatim:\n{task.get('instruction', '')}\n\n"
        f"Work directory: {task.get('workdir', '/app')}\n"
        f"First-choice playbook: {playbook}\n"
        "Confirm or correct the first choice after comparing it with the instruction and digest. Use the complete procedure for your final choice below. State your final choice in the final response as `Final playbook: <name>`.\n\n"
        f"Deliverables:\n" + "\n".join(f"- {path}" for path in deliverables) + "\n\n"
        f"Hard-constraint checklist:\n{constraint_text}\n\n"
        f"Playbook procedures:\n{playbook_text}\n\n"
        f"Deterministic project digest:\n{digest}\n"
    )

def _append_result(messages: list[dict[str, Any]], tool_call: dict[str, Any], result: dict[str, Any]) -> None:
    messages.append(
        {
            "role": "tool",
            "tool_call_id": tool_call["id"],
            "name": tool_call["name"],
            "content": json.dumps(result, ensure_ascii=False, separators=(",", ":")),
        }
    )

async def _dispatch_tool(
    tool_call: dict[str, Any], client: TaskClient, written_paths: set[str]
) -> dict[str, Any]:
    name = tool_call.get("name")
    arguments = tool_call.get("arguments") or {}
    try:
        if name == "exec":
            result = await client.exec(str(arguments.get("command", "")), int(arguments.get("timeout_sec", 120)))
        elif name == "read_file":
            result = await client.read_file(str(arguments.get("path", "")))
        elif name == "write_file":
            path = str(arguments.get("path", ""))
            if isinstance(arguments.get("content_b64"), str):
                content = base64.b64decode(arguments["content_b64"], validate=True)
            elif isinstance(arguments.get("content"), str):
                content = arguments["content"].encode("utf-8")
            else:
                raise ValueError("write_file needs content or content_b64")
            result = await client.write_file(path, content, bool(arguments.get("append", False)))
            if result.get("ok"):
                written_paths.add(path)
        elif name == "http":
            body_b64 = arguments.get("body_b64", "")
            body = base64.b64decode(body_b64, validate=True) if body_b64 else b""
            result = await client.http(
                str(arguments.get("method", "POST")),
                str(arguments.get("url", "")),
                arguments.get("headers") or {},
                body,
            )
        else:
            return {"ok": False, "error": f"Unsupported tool name: {name}"}
        return result
    except TaskCancelled:
        raise
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

async def _await_model_or_cancel(
    model: ModelClient,
    messages: list[dict[str, Any]],
    client: TaskClient,
    timeout_sec: float,
) -> ChatCompletionResult:
    model_task = asyncio.create_task(model.complete(messages, TOOLS, timeout_sec=max(1.0, timeout_sec)))
    cancel_task = asyncio.create_task(client.cancel_event.wait())
    done, _ = await asyncio.wait({model_task, cancel_task}, return_when=asyncio.FIRST_COMPLETED)
    if cancel_task in done and client.cancel_event.is_set():
        model_task.cancel()
        await asyncio.gather(model_task, return_exceptions=True)
        partial_usage_reader = getattr(model, "partial_usage", None)
        partial_usage = partial_usage_reader() if callable(partial_usage_reader) else None
        usage_reported_reader = getattr(model, "usage_reported", None)
        usage_reported = usage_reported_reader() if callable(usage_reported_reader) else False
        if partial_usage is not None and not usage_reported:
            try:
                await client.send_usage(getattr(model, "model", None), partial_usage[0], partial_usage[1])
            except Exception:
                pass
        raise TaskCancelled("task cancelled by evaluator")
    cancel_task.cancel()
    await asyncio.gather(cancel_task, return_exceptions=True)
    return await model_task

async def _act(
    messages: list[dict[str, Any]],
    client: TaskClient,
    model: ModelClient,
    state: dict[str, Any],
    deadline: float,
    turn_count: int,
) -> int:
    while turn_count < MAX_MODEL_TURNS:
        if client.cancel_event.is_set():
            raise TaskCancelled("task cancelled by evaluator")
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            state["budget_reached"] = True
            break
        try:
            response = await _await_model_or_cancel(model, messages, client, remaining)
        except ModelError:
            if deadline - time.monotonic() <= 1:
                state["budget_reached"] = True
                break
            raise
        turn_count += 1
        assistant_message: dict[str, Any] = {"role": "assistant", "content": response.content or None}
        if response.tool_calls:
            assistant_message["tool_calls"] = [
                {
                    "id": call["id"],
                    "type": "function",
                    "function": {
                        "name": call["name"],
                        "arguments": json.dumps(call["arguments"], ensure_ascii=False, separators=(",", ":")),
                    },
                }
                for call in response.tool_calls
            ]
        messages.append(assistant_message)
        if not response.tool_calls:
            if response.content:
                state["model_summary"] = response.content.strip()
            break
        for call_index, tool_call in enumerate(response.tool_calls):
            if call_index == 0:
                result = await _dispatch_tool(tool_call, client, state["written_paths"])
            else:
                result = {"ok": False, "error": "Only one tool action is allowed per model turn."}
            _append_result(messages, tool_call, result)
            if tool_call.get("name") == "write_file" and result.get("ok"):
                state["best_summary"] = f"Wrote {tool_call['arguments'].get('path', 'a task file')}."
    return turn_count

def _constraint_checks(
    constraints: list[str], deliverables: list[str], contents: dict[str, str]
) -> list[str]:
    statuses = []
    output_text = "\n".join(contents.values())
    output_words = set(re.findall(r"[a-z0-9]+", output_text.lower()))
    for index, constraint in enumerate(constraints, 1):
        checks = []
        referenced_path = next((path for path in deliverables if path in constraint), None)
        if referenced_path is not None:
            status = "PASS" if referenced_path in contents else "FAIL"
            checks.append(f"{status}: deliverable path {referenced_path}")

        quantities = extract_quantities(constraint)
        numeric_direction = None
        if re.search(r"\b(?:less than)\b", constraint, re.I):
            numeric_direction = "upper_strict"
        elif re.search(r"\b(?:not exceed|no more than|at most|maximum|max(?:imum)?(?: of)?|up to)\b", constraint, re.I):
            numeric_direction = "upper"
        elif re.search(r"\b(?:greater than)\b", constraint, re.I):
            numeric_direction = "lower_strict"
        elif re.search(r"\b(?:at least|minimum|min(?:imum)?(?: of)?|no less than)\b", constraint, re.I):
            numeric_direction = "lower"
        if quantities and numeric_direction:
            threshold = _parse_quantity(quantities[0])
            matching_values = [
                parsed
                for quantity in extract_quantities(output_text)
                if (parsed := _parse_quantity(quantity)) is not None
                and threshold is not None
                and parsed[1] == threshold[1]
            ]
            if threshold is None or not matching_values:
                checks.append("UNVERIFIED: no comparable quantity was found in the re-read deliverables")
            else:
                bound = threshold[0]
                if numeric_direction == "upper":
                    meets_bound = all(value[0] <= bound for value in matching_values)
                elif numeric_direction == "upper_strict":
                    meets_bound = all(value[0] < bound for value in matching_values)
                elif numeric_direction == "lower_strict":
                    meets_bound = all(value[0] > bound for value in matching_values)
                else:
                    meets_bound = all(value[0] >= bound for value in matching_values)
                checks.append(f"{'PASS' if meets_bound else 'FAIL'}: re-read quantities compared with {quantities[0]}")

        required_phrase = re.search(
            r"\b(?:include|includes|including|list|identify|provide|report|state|address)\s+(.+)", constraint, re.I
        )
        if required_phrase:
            stop_words = {
                "a", "an", "the", "all", "any", "of", "to", "in", "on", "for", "with", "and", "or",
                "whether", "if", "how", "what", "when", "where", "which", "whose", "whom",
            }
            phrase = re.sub(r"/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.[A-Za-z0-9_-]+", " ", required_phrase.group(1))
            required_words = [
                word for word in re.findall(r"[a-z0-9]+", phrase.lower())
                if word not in stop_words
            ]
            if required_words:
                found = all(word in output_words for word in required_words)
                checks.append(f"{'PASS' if found else 'FAIL'}: required terms {' '.join(required_words)}")

        if not checks:
            checks.append("RE-READ: no deterministic check was available for this wording")
        statuses.append(f"{index}. " + " | ".join(checks) + f" — {constraint}")
    return statuses

def _parse_quantity(value: str) -> tuple[Decimal, str] | None:
    match = re.match(r"^\s*([-+]?(?:\d[\d,]*(?:\.\d+)?|\d+\s*/\s*\d+))\s*(.+?)\s*$", value)
    if not match:
        return None
    raw_number, raw_unit = match.groups()
    try:
        if "/" in raw_number:
            numerator, denominator = raw_number.split("/", 1)
            number = Decimal(numerator.strip().replace(",", "")) / Decimal(denominator.strip().replace(",", ""))
        else:
            number = Decimal(raw_number.replace(",", ""))
    except (ArithmeticError, ValueError):
        return None
    return number, re.sub(r"\s+", "", raw_unit).lower()

async def _verify(
    client: TaskClient,
    deliverables: list[str],
    constraints: list[str],
    deadline: float | None = None,
) -> Verification:
    contents: dict[str, str] = {}
    deliverable_status: dict[str, str] = {}
    for path in deliverables:
        result = await client.read_file(path)
        if result.get("ok") and isinstance(result.get("content_b64"), str):
            try:
                raw = base64.b64decode(result["content_b64"], validate=True)
            except (ValueError, base64.binascii.Error):
                raw = b""
            if int(result.get("size", len(raw))) > 0:
                contents[path] = raw.decode("utf-8", errors="replace")
                deliverable_status[path] = "present and non-empty"
            else:
                deliverable_status[path] = "FAIL: empty file"
        else:
            deliverable_status[path] = "FAIL: missing or unreadable"

    constraint_status = _constraint_checks(constraints, deliverables, contents)
    script_write = await client.write_file("/tmp/ple-number-recheck.py", NUMBER_RECHECK_SCRIPT.encode("utf-8"))
    if script_write.get("ok") is False:
        number_status = f"FAIL: could not write independent number-check script: {script_write.get('error', 'unknown error')}"
    else:
        paths = " ".join(shlex.quote(path) for path in deliverables)
        command = f"python3 /tmp/ple-number-recheck.py {paths}".rstrip()
        if deadline is not None and deadline - time.monotonic() < 60:
            number_status = "SKIPPED: independent arithmetic check skipped because less than 60 seconds remained."
        else:
            result = await client.exec(command, timeout_sec=30)
            output = str(result.get("output", "")).strip()
            if result.get("exit_code", 1) == 0:
                number_status = output or "PASS: independent arithmetic check completed."
            else:
                number_status = f"FAIL: {output or result.get('error', 'independent arithmetic check failed')}"
    return Verification(deliverable_status, constraint_status, number_status, contents)

def _format_verification(verification: Verification) -> str:
    lines = ["Deterministic self-check:"]
    for path, status in verification.deliverable_status.items():
        lines.append(f"- {path}: {status}")
    lines.append("Hard-constraint checklist re-read:")
    constraint_status = verification.constraint_status or ["No explicit hard constraints were extracted."]
    lines.extend(f"- {status}" for status in constraint_status)
    lines.append(f"Independent number check: {verification.number_status}")
    return "\n".join(lines)

def _final_message(
    deliverables: list[str], playbook: str, summary: str, verification: Verification
) -> str:
    paths = "\n".join(f"- {path}" for path in deliverables)
    conclusion = summary.strip() or "The requested task was processed using the selected playbook."
    if playbook == "memo":
        memo_conclusion = ""
        for content in verification.deliverable_contents.values():
            lines = content.splitlines()
            for index, line in enumerate(lines):
                match = re.match(r"^\s*(?:#{1,6}\s*)?(?:Conclusion|Recommendation)\s*:?[ \t]*(.*)$", line, re.I)
                if not match:
                    continue
                memo_conclusion = match.group(1).strip()
                if not memo_conclusion:
                    for following_line in lines[index + 1:]:
                        candidate = following_line.strip()
                        if candidate:
                            if re.match(r"^#{1,6}\s", candidate):
                                break
                            memo_conclusion = candidate
                            break
                if memo_conclusion:
                    break
            if memo_conclusion:
                break
        if memo_conclusion:
            conclusion = memo_conclusion
    return (
        f"Deliverables:\n{paths}\n\n"
        f"Conclusion: {conclusion}\n"
        f"Playbook: {playbook}\n\n"
        f"{_format_verification(verification)}"
    )


def _model_playbook_choice(summary: str, first_choice: str) -> tuple[str, str]:
    match = re.search(r"(?im)^\s*Final playbook\s*:\s*([a-z-]+)\b", summary)
    if match:
        requested_choice = match.group(1).lower()
        if requested_choice in PLAYBOOK_KEYWORDS:
            return requested_choice, "model"
    return first_choice, "first-choice fallback"


async def run_session(task_msg: dict[str, Any], client: TaskClient, model: ModelClient) -> None:
    """Run one task session and always send a terminal protocol frame."""
    state: dict[str, Any] = {
        "written_paths": set(),
        "best_summary": "No deliverable has been written yet.",
        "model_summary": "",
        "budget_reached": False,
        "first_choice": "",
        "final_choice_logged": False,
    }
    verified_deliverables: list[str] = []
    deadline_guard_triggered = False
    started = time.monotonic()
    try:
        instruction = task_msg.get("instruction")
        workdir = task_msg.get("workdir")
        if not isinstance(instruction, str) or not isinstance(workdir, str):
            raise ValueError("task message must include string instruction and workdir fields")
        limits = task_msg.get("limits") or {}
        timeout_value = limits.get("agent_timeout_sec")
        timeout_sec = float(timeout_value) if isinstance(timeout_value, (int, float)) and timeout_value > 0 else 21_600.0
        deadline = started + timeout_sec * 0.8

        await client.send_log("Starting deterministic project digest.")
        digest = await _collect_digest(client, instruction)
        playbook, deliverables, constraints = _plan(instruction, workdir, digest)
        state["first_choice"] = playbook
        await client.send_log(f"Playbook routing first_choice={playbook}.")
        await client.send_log(f"Selected {playbook} playbook with {len(deliverables)} deliverable(s).")
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _task_prompt(task_msg, playbook, deliverables, constraints, digest)},
        ]
        turn_count = await _act(messages, client, model, state, deadline, 0)
        remaining_before_verify = deadline - time.monotonic()
        if remaining_before_verify < 60:
            deadline_guard_triggered = True
            verification = Verification(
                {path: "not checked because less than 60 seconds remained" for path in deliverables},
                ["SKIPPED: verification and repair were skipped because less than 60 seconds remained."],
                "SKIPPED: independent arithmetic check was skipped because less than 60 seconds remained.",
            )
        else:
            verification = await _verify(client, deliverables, constraints, deadline)
        if any(status == "present and non-empty" for status in verification.deliverable_status.values()):
            verified_deliverables = [
                path for path, status in verification.deliverable_status.items() if status == "present and non-empty"
            ]

        if deadline - time.monotonic() < 60:
            deadline_guard_triggered = True
        if (
            not deadline_guard_triggered
            and not verification.passed
            and turn_count < MAX_MODEL_TURNS
            and deadline - time.monotonic() >= 60
        ):
            feedback = _format_verification(verification)
            messages.append(
                {
                    "role": "user",
                    "content": "Repair the deliverables using the deterministic verification findings below, then finish.\n\n" + feedback,
                }
            )
            turn_count = await _act(messages, client, model, state, deadline, turn_count)
            if deadline - time.monotonic() >= 60:
                verification = await _verify(client, deliverables, constraints, deadline)
            else:
                deadline_guard_triggered = True
            if any(status == "present and non-empty" for status in verification.deliverable_status.values()):
                verified_deliverables = [
                    path for path, status in verification.deliverable_status.items() if status == "present and non-empty"
                ]

        final_playbook, route_source = _model_playbook_choice(state["model_summary"], playbook)
        await client.send_log(
            f"Playbook routing final_choice={final_playbook} source={route_source}; first_choice={playbook}."
        )
        state["final_choice_logged"] = True
        summary = state["model_summary"] or state["best_summary"]
        final_message = _final_message(deliverables, final_playbook, summary, verification)
        if deadline_guard_triggered:
            await client.send_done(final_message)
        elif verified_deliverables:
            await client.send_done(final_message)
        elif state["budget_reached"]:
            await client.send_done(f"{summary}\nAgent time budget reached.")
        else:
            await client.send_error("No non-empty requested deliverable was produced. " + final_message)
    except TaskCancelled:
        if state.get("first_choice") and not state.get("final_choice_logged"):
            try:
                await client.send_log(
                    f"Playbook routing final_choice={state['first_choice']} source=first-choice fallback; "
                    f"first_choice={state['first_choice']} (session cancelled before model selection)."
                )
            except Exception:
                pass
        await client.send_done(str(state.get("best_summary") or "Task cancelled before a deliverable was written."))
    except Exception as exc:
        try:
            await client.send_log(f"Agent session failed: {type(exc).__name__}: {exc}")
            if state.get("first_choice") and not state.get("final_choice_logged"):
                await client.send_log(
                    f"Playbook routing final_choice={state['first_choice']} source=first-choice fallback; "
                    f"first_choice={state['first_choice']} (model selection unavailable)."
                )
        except Exception:
            pass
        if verified_deliverables or state["written_paths"]:
            summary = state.get("model_summary") or state.get("best_summary")
            await client.send_done(f"{summary}\nSession stopped after {type(exc).__name__}: {exc}")
        else:
            await client.send_error(f"{type(exc).__name__}: {exc}")
