# PLE Agent Harness MVP

This MVP is an original harness implementation written for the PLE competition. It implements the serve protocol from its specification and does not copy or adapt code from upstream sample submissions.

## Setup

The submission installs Python 3.12 and the pinned WebSocket dependency under `/opt/harness`:

```sh
uv venv --python 3.12 /opt/harness/venv
uv pip install --python /opt/harness/venv/bin/python -r requirements.txt
```

For local operation, install the single dependency into a Python 3.12 environment and set `PORT`, `MODEL_BASE_URL`, and `MODEL_NAME`. Set `MODEL_API_KEY` in the environment when the selected endpoint requires it. Keep credentials outside this repository.

```sh
python3 -m pip install -r requirements.txt
PORT=8765 MODEL_BASE_URL=http://127.0.0.1:4000/v1 MODEL_NAME=gpt-6.2-astra python3 serve.py
```

The `model_api` value in `submission.yaml` is a local-development placeholder. Change it to the selected `google-cloud/<id>` model before submitting.

## Architecture

- `serve.py` accepts one task message per WebSocket connection and delegates each session to `harness.run_session`.
- `protocol.py` validates outbound protocol frames, limits in-flight requests to eight, matches results by request id, and raises `TaskCancelled` when the evaluator sends `cancel`.
- `digest.py` creates a deterministic file inventory, includes small text and tabular files, surveys DXF layers, blocks, and labels, attempts PDF extraction with `pdftotext`, and lists literal quantities with recognized units.
- `model_client.py` streams OpenAI-compatible Chat Completions with function tools using the Python standard library. It never enables provider-hosted tools and reports observed token usage to the protocol callback.
- `harness.py` selects a playbook, builds a deliverable and constraint plan, runs the model tool loop, re-reads deliverables, and executes an independent arithmetic check.
- `tests/mock_evaluator.py` starts the harness and a local fake model endpoint. Its three predetermined responses exercise `exec`, `write_file`, and final completion without calling a real model.

## Mock test

Run from this directory after installing `requirements.txt`:

```sh
python3 tests/mock_evaluator.py
```

The test creates a temporary task directory with a text note and CSV, starts an HTTP server on localhost that returns the fixed streamed model responses, then connects a fake evaluator to the harness WebSocket server. It checks that the evaluator receives `done` and that `/app/memo.md` is present and non-empty. It prints `PASS` and exits zero on success.

## Reproduce checks

```sh
python3 -m py_compile serve.py protocol.py model_client.py digest.py harness.py tests/mock_evaluator.py
python3 tests/mock_evaluator.py
```

The project digest can also be run directly against a local project directory:

```sh
python3 digest.py /path/to/project --instruction "Summarize the project files."
```
