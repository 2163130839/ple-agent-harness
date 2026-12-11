"""Deterministic inventory, text, DXF, PDF, and quantity digester."""

from __future__ import annotations

import argparse
from collections import Counter
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


TEXT_SUFFIXES = {".csv", ".tsv", ".md", ".txt"}
TABLE_TEXT_LIMIT = 200_000
DXF_READ_LIMIT = 10_000_000
IFC_READ_LIMIT = 10_000_000

_UNIT_ATOMS = (
    "kips", "kip", "lbs", "lb", "psig", "psia", "psf", "psi", "ksi", "MPa", "GPa", "kPa",
    "Pa", "MN", "kN", "KN", "mN", "N", "ft", "feet", "inches", "inch", "in", "mm", "cm",
    "km", "m", "mi", "mile", "miles", "yd", "yard", "yards", "ft²", "in²", "mm²", "m²",
    "ft³", "in³", "mm³", "m³", "kV", "MV", "mV", "V", "kA", "mA", "A", "MW", "kW", "mW",
    "W", "MVA", "kVA", "VA", "kVAR", "MWh", "kWh", "Wh", "hp", "rpm", "MHz", "kHz", "Hz", "°F", "°C", "degF", "degC",
    "gpm", "cfm", "L/s", "mL", "L", "gal", "gallon", "gallons", "ft/s", "in/s", "m/s", "mm/s",
    "ft/min", "m/min", "ft²/s", "m²/s", "ft³/s", "m³/s", "lb/ft²", "lb/ft³", "lb/in²", "lb/yd³",
    "kN/m²", "kN/m³", "N/mm²", "N/m²", "kg", "g", "mg", "ton", "tons", "tonne", "tonnes",
    "sec", "second", "seconds", "s", "min", "minute", "minutes", "hr", "hour", "hours", "h",
    "day", "days", "week", "weeks", "month", "months", "year", "years", "ft2", "ft3", "in2", "in3",
    "m2", "m3", "KB", "MB", "GB", "KiB", "MiB", "GiB", "byte", "bytes", "%", "percent", "°",
)
_UNIT_ALT = "(?i:" + "|".join(re.escape(unit) for unit in sorted(_UNIT_ATOMS, key=len, reverse=True)) + ")"
_UNIT_PATTERN = rf"(?:{_UNIT_ALT})(?:(?:\s*(?:/|\*|·|⋅|-|\^)\s*(?:{_UNIT_ALT}|[23]|[²³])))*(?![A-Za-z])"
_NUMBER_PATTERN = r"[-+]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\d+\s*/\s*\d+)(?:[eE][-+]?\d+)?"
NUMBER_WITH_UNIT = re.compile(rf"(?<![A-Za-z0-9])({_NUMBER_PATTERN})\s*({_UNIT_PATTERN})")


@dataclass(frozen=True)
class ProjectFile:
    relative_path: str
    size: int
    content: bytes | None = None
    ifc_census_text: str | None = None
    line_count: int | None = None


def classify_file(relative_path: str) -> str:
    suffix = Path(relative_path).suffix.lower()
    return suffix[1:] if suffix else "no extension"


def extract_quantities(text: str) -> list[str]:
    """Return literal number-and-unit strings in source order."""
    return [match.group(0).strip() for match in NUMBER_WITH_UNIT.finditer(text)]


def dxf_census(text: str) -> str:
    """Summarize layer tables, block names, and all TEXT/MTEXT labels."""
    lines = text.splitlines()
    pairs: list[tuple[int, str]] = []
    for index in range(0, len(lines) - 1, 2):
        try:
            code = int(lines[index].strip())
        except ValueError:
            continue
        pairs.append((code, lines[index + 1].rstrip("\r\n")))

    layers: set[str] = set()
    blocks: set[str] = set()
    labels: dict[str, list[str]] = {}
    section = ""
    index = 0
    while index < len(pairs):
        code, value = pairs[index]
        if code == 0 and value == "SECTION" and index + 1 < len(pairs) and pairs[index + 1][0] == 2:
            section = pairs[index + 1][1]
            index += 2
            continue
        if code == 0 and value == "ENDSEC":
            section = ""
            index += 1
            continue
        if section in {"TABLES", "BLOCKS", "ENTITIES"} and code == 0:
            record_type = value
            end = index + 1
            while end < len(pairs) and pairs[end][0] != 0:
                end += 1
            record = pairs[index + 1:end]
            if section == "TABLES" and record_type == "LAYER":
                layer_name = next((item for item_code, item in record if item_code == 2), None)
                if layer_name:
                    layers.add(layer_name)
            elif section == "BLOCKS" and record_type == "BLOCK":
                block_name = next((item for item_code, item in record if item_code == 2), None)
                if block_name:
                    blocks.add(block_name)
            elif section == "ENTITIES" and record_type in {"TEXT", "MTEXT"}:
                layer_name = next((item for item_code, item in record if item_code == 8), "0")
                text_values = [item for item_code, item in record if item_code in {1, 3}]
                labels.setdefault(layer_name, []).append("".join(text_values))
            index = end
            continue
        index += 1

    output = ["Layers: " + (", ".join(sorted(layers)) if layers else "none found")]
    output.append("Block names: " + (", ".join(sorted(blocks)) if blocks else "none found"))
    output.append("Labels by layer:")
    if not labels:
        output.append("  none found")
    else:
        for layer_name in sorted(labels):
            output.append(f"  {layer_name}:")
            for label in labels[layer_name]:
                output.append(f"    - {label}")
    return "\n".join(output)


_IFC_ENTITY_START = re.compile(r"#(?P<id>\d+)\s*=\s*(?P<type>IFC[A-Z0-9_]+)\s*\(", re.IGNORECASE)
_IFC_ATTRIBUTE_POSITIONS = {
    "IFCDOOR": {"OverallHeight": 8, "OverallWidth": 9},
    "IFCDOORSTANDARDCASE": {"OverallHeight": 8, "OverallWidth": 9},
    "IFCWINDOW": {"OverallHeight": 8, "OverallWidth": 9},
    "IFCWINDOWSTANDARDCASE": {"OverallHeight": 8, "OverallWidth": 9},
    "IFCBUILDINGSTOREY": {"Elevation": 9},
    "IFCSPACE": {"LongName": 7},
}


def _ifc_record_end(text: str, opening_parenthesis: int) -> int | None:
    depth = 1
    quoted = False
    index = opening_parenthesis + 1
    while index < len(text):
        character = text[index]
        if quoted:
            if character == "'":
                if index + 1 < len(text) and text[index + 1] == "'":
                    index += 2
                    continue
                quoted = False
        elif character == "'":
            quoted = True
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        elif character == ";" and depth == 0:
            return index
        index += 1
    return None


def _iter_ifc_records(chunks: Iterable[str]) -> Iterable[tuple[str, str, str]]:
    buffer = ""
    for chunk in chunks:
        if not chunk:
            continue
        buffer += chunk
        while buffer:
            match = _IFC_ENTITY_START.search(buffer)
            if match is None:
                buffer = buffer[-256:]
                break
            record_end = _ifc_record_end(buffer, match.end() - 1)
            if record_end is None:
                buffer = buffer[match.start():]
                break
            body_start = match.end()
            body = buffer[body_start:record_end]
            yield match.group("id"), match.group("type").upper(), body
            buffer = buffer[record_end + 1:]


def _iter_ifc_entity_types(chunks: Iterable[str]) -> Iterable[str]:
    buffer = ""
    for chunk in chunks:
        if not chunk:
            continue
        buffer += chunk
        cutoff = max(0, len(buffer) - 1024)
        matches = list(_IFC_ENTITY_START.finditer(buffer))
        pending_start = min(
            (match.start() for match in matches if match.end() > cutoff),
            default=cutoff,
        )
        cutoff = min(cutoff, pending_start)
        for match in matches:
            if match.end() <= cutoff:
                yield match.group("type").upper()
        buffer = buffer[cutoff:]

    for match in _IFC_ENTITY_START.finditer(buffer):
        yield match.group("type").upper()


def _split_ifc_arguments(body: str) -> list[str]:
    arguments: list[str] = []
    current: list[str] = []
    depth = 0
    quoted = False
    index = 0
    while index < len(body):
        character = body[index]
        if quoted:
            current.append(character)
            if character == "'":
                if index + 1 < len(body) and body[index + 1] == "'":
                    current.append(body[index + 1])
                    index += 1
                else:
                    quoted = False
        elif character == "'":
            quoted = True
            current.append(character)
        elif character == "(":
            depth += 1
            current.append(character)
        elif character == ")":
            depth -= 1
            current.append(character)
        elif character == "," and depth == 0:
            arguments.append("".join(current).strip())
            current = []
        else:
            current.append(character)
        index += 1
    arguments.append("".join(current).strip())
    return arguments


def _ifc_value(value: str) -> str | None:
    value = value.strip()
    if not value or value == "$" or value == "*":
        return None
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def ifc_census(source: str | bytes | Iterable[str], *, streaming: bool = False) -> str:
    """Count IFC STEP entities and report common positional attributes.

    IFC STEP records do not carry attribute names, so the census uses the
    standard schema positions for Name and the common dimensional fields.
    The source can be an iterable of chunks to keep large files streaming.
    """
    if isinstance(source, bytes):
        source = source.decode("utf-8", errors="replace")
    chunks: Iterable[str] = [source] if isinstance(source, str) else source
    entity_counts: Counter[str] = Counter()
    attributes: dict[str, list[str]] = {}
    if streaming:
        for entity_type in _iter_ifc_entity_types(chunks):
            entity_counts[entity_type] += 1
        output = ["Scan mode: streaming because the IFC file exceeds 10 MB.", "Entity counts:"]
        if entity_counts:
            output.extend(
                f"- {entity_type}: {entity_counts[entity_type]}"
                for entity_type in sorted(entity_counts)
            )
        else:
            output.append("- none found")
        output.extend(
            [
                "Attributes:",
                "  omitted during streaming count to avoid retaining large-file attributes in memory",
            ]
        )
        return "\n".join(output)
    for entity_id, entity_type, body in _iter_ifc_records(chunks):
        entity_counts[entity_type] += 1
        positions = {"Name": 2}
        positions.update(_IFC_ATTRIBUTE_POSITIONS.get(entity_type, {}))
        values = _split_ifc_arguments(body)
        for attribute_name, position in positions.items():
            if position >= len(values):
                continue
            value = _ifc_value(values[position])
            if value is None:
                continue
            attributes.setdefault(attribute_name, []).append(
                f"{entity_type} #{entity_id}: {value}"
            )

    output = []
    output.append("Entity counts:")
    if entity_counts:
        output.extend(f"- {entity_type}: {entity_counts[entity_type]}" for entity_type in sorted(entity_counts))
    else:
        output.append("- none found")
    output.append("Attributes:")
    if attributes:
        for attribute_name in sorted(attributes):
            output.append(f"  {attribute_name}:")
            output.extend(f"    - {value}" for value in attributes[attribute_name])
    else:
        output.append("  none found")
    return "\n".join(output)


def ifc_census_file(path: Path, *, streaming: bool = False) -> str:
    with path.open("r", encoding="utf-8", errors="replace") as source:
        def read_chunks() -> Iterable[str]:
            while chunk := source.read(1024 * 1024):
                yield chunk

        return ifc_census(read_chunks(), streaming=streaming)


def _count_file_lines(path: Path) -> int:
    line_count = 0
    has_bytes = False
    ends_with_newline = False
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            has_bytes = True
            line_count += chunk.count(b"\n")
            ends_with_newline = chunk.endswith(b"\n")
    if has_bytes and not ends_with_newline:
        line_count += 1
    return line_count


def render_digest(
    files: Iterable[ProjectFile],
    instruction: str,
    pdf_texts: dict[str, str] | None = None,
    pdf_notes: dict[str, str] | None = None,
) -> str:
    file_list = sorted(files, key=lambda item: item.relative_path)
    pdf_texts = pdf_texts or {}
    pdf_notes = pdf_notes or {}
    table_texts: list[tuple[str, str]] = []
    dxf_texts: list[tuple[str, str]] = []
    ifc_texts: list[tuple[str, str]] = []

    for item in file_list:
        suffix = Path(item.relative_path).suffix.lower()
        if item.content is not None:
            decoded = item.content.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
            if suffix in TEXT_SUFFIXES and item.size < TABLE_TEXT_LIMIT:
                table_texts.append((item.relative_path, decoded))
            if suffix == ".dxf":
                dxf_texts.append((item.relative_path, dxf_census(decoded)))
            if suffix == ".ifc" and item.ifc_census_text is None:
                ifc_texts.append((item.relative_path, ifc_census(decoded)))
        if suffix == ".ifc" and item.ifc_census_text is not None:
            ifc_texts.append((item.relative_path, item.ifc_census_text))

    output = ["# Deterministic project digest", "", "## File inventory", "", "| Relative path | Size (bytes) | Type |", "| --- | ---: | --- |"]
    if file_list:
        for item in file_list:
            output.append(f"| `{item.relative_path}` | {item.size} | {classify_file(item.relative_path)} |")
    else:
        output.append("| *(no files found)* | 0 | — |")

    output.extend(["", "## Small text and tabular files", ""])
    if not table_texts:
        output.append("No eligible `.csv`, `.tsv`, `.md`, or `.txt` files were read.")
    for relative_path, content in table_texts:
        longest_run = max((len(match.group(0)) for match in re.finditer(r"`+", content)), default=0)
        fence = "`" * max(3, longest_run + 1)
        output.extend([f"### `{relative_path}`", "", fence, content, fence, ""])

    large_tables = [
        item
        for item in file_list
        if Path(item.relative_path).suffix.lower() in TEXT_SUFFIXES and item.size >= TABLE_TEXT_LIMIT
    ]
    output.extend(["## Large text and tabular files", ""])
    if not large_tables:
        output.append("No large text or tabular files were omitted.")
    for item in large_tables:
        line_count = item.line_count
        if line_count is None and item.content is not None:
            line_count = item.content.count(b"\n")
            if item.content and not item.content.endswith(b"\n"):
                line_count += 1
        line_text = str(line_count) if line_count is not None else "unknown"
        output.extend(
            [
                f"### `{item.relative_path}`",
                "",
                f"Line count: {line_text}. Size: {item.size} bytes.",
                "This file was not fully inlined because text and table files at or above 200 KB are kept out of the digest.",
                "Use `exec` with commands such as `head` or `awk` to read selected parts on demand.",
                "",
            ]
        )

    output.extend(["## DXF census", ""])
    if not any(Path(item.relative_path).suffix.lower() == ".dxf" for item in file_list):
        output.append("No DXF files found.")
    for relative_path, census in dxf_texts:
        output.extend([f"### `{relative_path}`", "", census, ""])
    for item in file_list:
        if Path(item.relative_path).suffix.lower() == ".dxf" and item.content is None:
            output.append(f"`{item.relative_path}` was not read or exceeded the 10 MB read limit, so its entity census is unavailable.")

    output.extend(["## IFC census", ""])
    if not any(Path(item.relative_path).suffix.lower() == ".ifc" for item in file_list):
        output.append("No IFC files found.")
    for relative_path, census in ifc_texts:
        output.extend([f"### `{relative_path}`", "", census, ""])
    for item in file_list:
        if Path(item.relative_path).suffix.lower() == ".ifc" and item.ifc_census_text is None and item.content is None:
            output.append(f"`{item.relative_path}` was not read, so its entity census is unavailable.")

    output.extend(["## PDF text extraction", ""])
    pdf_paths = [item.relative_path for item in file_list if Path(item.relative_path).suffix.lower() == ".pdf"]
    if not pdf_paths:
        output.append("No PDF files found.")
    for relative_path in pdf_paths:
        if relative_path in pdf_texts:
            output.extend([f"### `{relative_path}`", "", pdf_texts[relative_path], ""])
            if relative_path in pdf_notes:
                output.append(pdf_notes[relative_path])
        else:
            output.append(f"`{relative_path}`: {pdf_notes.get(relative_path, 'PDF text extraction was unavailable.')}")

    output.extend(["## Numbers with units", "", "Values below are literal matches from the task instruction and eligible text/table files.", ""])
    quantity_sources = [("instruction", instruction)] + table_texts
    quantities = [(source, value) for source, text in quantity_sources for value in extract_quantities(text)]
    if quantities:
        for source, value in quantities:
            output.append(f"- `{value}` — {source}")
    else:
        output.append("No values with recognized units were found.")
    output.append("")
    return "\n".join(output)


def _read_pdf_text(path: Path) -> tuple[str | None, str | None]:
    executable = shutil.which("pdftotext")
    if executable is None:
        return None, "`pdftotext` is unavailable in this environment."
    try:
        result = subprocess.run(
            [executable, "-layout", str(path), "-"],
            capture_output=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"`pdftotext` could not extract text: {type(exc).__name__}."
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        return None, f"`pdftotext` failed with exit code {result.returncode}: {detail}"
    return result.stdout.decode("utf-8", errors="replace"), None


def digest_project(workdir: str | os.PathLike[str], instruction: str = "") -> Path:
    """Write `digest.md` into a local project directory and return its path."""
    root = Path(workdir).resolve()
    records: list[ProjectFile] = []
    pdf_texts: dict[str, str] = {}
    pdf_notes: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name == "digest.md":
            continue
        relative_path = path.relative_to(root).as_posix()
        size = path.stat().st_size
        suffix = path.suffix.lower()
        content = None
        line_count = None
        if suffix in TEXT_SUFFIXES and size >= TABLE_TEXT_LIMIT:
            line_count = _count_file_lines(path)
        if suffix in TEXT_SUFFIXES and size < TABLE_TEXT_LIMIT:
            content = path.read_bytes()
        elif suffix == ".dxf" and size <= DXF_READ_LIMIT:
            content = path.read_bytes()
        ifc_census_text = None
        if suffix == ".ifc":
            ifc_census_text = ifc_census_file(path, streaming=size > IFC_READ_LIMIT)
        if suffix == ".pdf":
            extracted, note = _read_pdf_text(path)
            if extracted is not None:
                pdf_texts[relative_path] = extracted
            elif note is not None:
                pdf_notes[relative_path] = note
        records.append(ProjectFile(relative_path, size, content, ifc_census_text, line_count))
    rendered = render_digest(records, instruction, pdf_texts, pdf_notes)
    output_path = root / "digest.md"
    output_path.write_text(rendered, encoding="utf-8", newline="\n")
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Write a deterministic project digest.")
    parser.add_argument("workdir", help="Project directory to inventory")
    parser.add_argument("--instruction", default="", help="Task instruction text for quantity extraction")
    args = parser.parse_args()
    path = digest_project(args.workdir, args.instruction)
    print(path)


if __name__ == "__main__":
    main()
