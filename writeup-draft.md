# Writeup draft — tao-chen-ple (PLE Agent Harness)

- Team: **tao chen** (solo). Kaggle account: `chentao201314` (ct201314ct@gmail.com).
- Competition: Google — Agent Harness on Physical-Engineering's Last Exam (PLE). Deadline: **2027-01-05 23:59 UTC**.
- Submission model (`submission.yaml` `model_api`): **TBD — `google-cloud/<id>`, decided from the dev-set score–cost curve** (candidates: `gemini-3.8-flash`, `claude-opus-5-5`).
- Local development model: `gpt-6.2-astra` through a personal API subscription (apikey.casa). The submitted `artifacts/` will be generated with `eval/run.py` and the model declared in `submission.yaml`; the local model and the judge configuration are disclosed here and in §6 because the rules require it.
- Repository / commit SHA: **TBD** (repo to be created; SHA frozen on 2027-01-03).
- Status of this draft: **methodology and architecture are written from the real MVP code** (see `mvp/`). Every number that depends on the dev set — scores, costs, curves, failure counts — is a marked placeholder. **No dev-set number in this draft is real.**

Approximate length of the body below: ~1,550 words (limit 2,000; exact count to be verified with `wc -w` before submitting).

---

## Headline

The bottleneck in physical-engineering agent work is not model strength. It is reading the project folder completely, and checking your own arithmetic. Our harness therefore spends its effort in two deterministic places — a full project digest before the model sees anything, and a script-based self-check after every deliverable — and treats the model as a planner and writer, never as a calculator.

## 1. Architecture

Each task is one WebSocket session. The evaluator sends one `task` message; the harness answers with `exec` / `read_file` / `write_file` / `http` requests and finishes with `done` (or `error`). The harness never touches the task container directly and never reads a grader or its own `artifacts/`.

```mermaid
flowchart TB
    E[Evaluator<br/>one task, one WebSocket] --> S[serve.py<br/>0.0.0.0:$PORT, 120 s to accept]
    S --> C[protocol.py — TaskClient<br/>8 concurrent requests, 16 MiB frames,<br/>schema check, cancel handling]
    C --> H[harness.py — AgentLoop]
    H --> D[digest.py — deterministic digest]
    H --> P[planner — playbook + deliverables<br/>+ hard-constraint checklist]
    H --> A[actor — one tool call per turn]
    H --> V[verifier — deterministic self-check]
    H --> F[finisher — final_message + done]
    A --> M[model_client.py<br/>OpenAI-compatible streaming,<br/>stdlib urllib only]
    M --> C
```

**Figure 1 — Architecture.** *Status: diagram drafted as Mermaid above; render to PNG/SVG before submitting (Kaggle Writeups do not render Mermaid).*

The five-step loop, in order:

1. **Digest.** A deterministic script inventories the workdir, copies small tables (`.csv` / `.tsv` / `.md` / `.txt` under 200 KB) **in full** into `digest.md`, surveys DXF files (layers, block names, every `TEXT`/`MTEXT` label grouped by layer), attempts PDF text extraction with `pdftotext`, and lists every literal number-with-unit found in the instruction and tables. The model reads this digest plus on-demand source files; it never has to chew the raw project folder.
2. **Plan.** A playbook is selected by keyword and digest features (`calculation`, `memo`, `drawing-revision`, `model-build`, `review-response`). The planner lists deliverables (paths and formats the grader extracts directly: `.md`, `.csv`, `.json`, `.docx`, `.xlsx`, `.pdf`) and a numbered hard-constraint checklist drawn from the instruction.
3. **Act.** One tool call per model turn, at most 40 turns, stopping at 80% of `agent_timeout_sec`. All numbers come from scripts the model writes and the container executes; the model never mental-arithmetics, and mental arithmetic is never trusted.
4. **Verify.** A deterministic script re-reads every deliverable (present and non-empty), re-checks each hard constraint against the re-read text (including numeric bounds with matching units), and re-computes key arithmetic with an independently written script. A failure sends the findings back to the model for one repair round.
5. **Finish.** `final_message` lists deliverable paths and conclusions, then `done`. On `cancel`, `done` with the best summary so far goes out within the 10-second window. On any other failure, already-written deliverables are kept and reported; the harness never exits empty-handed without saying so.

Three invariants hold throughout: the model only judges and writes; every number is produced and re-checked by code; every step is logged and every model call reports token usage.

## 2. Why this design

Two observations from the task set and from third-party field notes shaped the design. First, the scoring formula `s = 0.4p + 0.6·G·O'` makes a single broken hard constraint cost 60% of a task, so a cheap deterministic check that catches one broken constraint is worth more than a stronger model. Second, partial credit is capped at 0.4 when any hard constraint fails, which means "mostly right" is not a safe fallback — the harness must verify before it finishes, not after.

Digest-first follows from the same logic. A 15-row table handed to the model as 6 rows is the same as not handing it over at all: the numbers the model needs are simply absent, and no amount of reasoning recovers them. Full-table ingestion, a DXF label census, and a literal quantity list are the cheapest way to put the task's own facts in front of the model.

## 3. What local verification actually showed

Everything in this section is **mock-level evidence only** — a local fake evaluator and a fake model endpoint, no Docker, no real dev task, no real model. It is reported here because the rules reward showing real failures, and because it is the only measured evidence we have until the dev set runs.

- **Happy path (PASS).** A three-call scripted model (exec `ls`, write the memo, finish) completes end to end; the evaluator receives `done` and the deliverable is present and non-empty. Run time ~1.2 s.
- **Cancel (PASS).** With a slow fake model and a `cancel` sent 2 s in, the harness sends `done` with its best summary immediately.
- **Model-side HTTP 500 (observed).** The fake model returning 500 makes the client retry 5 times with exponential backoff and then raise a clean `ModelError` instead of hanging or crashing.
- **A real bug, found by the self-check.** The first mock run failed — not in the harness but in our own test file: a path-translation helper replaced strings in the wrong order and corrupted the recheck script's path. The harness's verifier caught the failure, and the repair branch ran as designed. The fix was a reordering in the mock, and the mock then passed. Two lessons: the verify-then-repair branch works as built, and the cheapest bugs live in test scaffolding, not in the agent.

- **Expanded mock suite: 15/15 PASS on pinned websockets 15.0.1.** The suite grew from 1 scenario to 15 (memo + T1–T4 discipline simulations + F1–F10 fault injections), run in ~20 s with a local fake evaluator and fake model. T3 deliberately writes a wrong equation first, and the run shows the self-check failing and the repair round re-calling the model — the verify-then-repair branch exercised for real, not assumed. F1 (HTTP 500 retry), F2 (HTTP 400 no retry), F4 (cancel during repair), and F5 (agent timeout → `done` with best summary, not `error`) all pass. F6 proves the 8-concurrent-call cap with request timestamps; F7/F8 prove oversize (>10 MB) and NUL-containing frames are rejected before sending; F9 runs a full MCP Streamable HTTP flow (initialize → tools/list → tools/call) with the session id reused, and an off-list URL is rejected; F10 checks digest boundaries (empty workdir, a 250 KB table not fully inlined, DXF layer/block census).
- **Two test-side bugs found and fixed during expansion.** The T2 footing memo failed because the constraint checker treated the word "whether" as a required term; the fix was to exclude interrogative words from required terms. The F9 scenario failed because its fake evaluator had no WebSocket `run` method; the fix was a small handler in the test file. Both were test bugs, not harness bugs, and neither assertion was weakened to pass.

What this does **not** show: nothing here predicts a dev-set score. The fake model is scripted; a real model will take many more turns, misread instructions, and produce wrong numbers that the verifier must catch.

## 4. Failure analysis

**Figure 3 — Dev-set failure analysis. [TODO — pending dev data.]** Planned content: every dev-task failure categorized into misread drawing label, wrong code/spec clause, unit error, early stop, and verifier miss; a bar chart of counts by category and by discipline; and two ablations run on the same 29 tasks — digest with tables truncated vs. in full, and verifier on vs. off — reported as score deltas. The mock run already suggests the shape of the analysis: the one failure we have seen was a path-handling error in scaffolding, caught by verification rather than by the model, which is exactly the class of error the verifier exists for.

## 5. Cross-model generalizability

**[TODO — pending dev data.]** Plan: run the same 29 public dev tasks on at least two models from different families (planned: `gemini-3.8-flash` and `claude-opus-5-5`, via the `google-cloud` model proxy), and report a comparison table — mean score, mean cost, and which design changes (full-table digest, deterministic verify, repair round) help both models versus only one. The submission will declare a single target `google-cloud/<id>` model in `submission.yaml`.

Local-model disclosure: local development and mock testing used `gpt-6.2-astra` through a personal API subscription, because no Google Cloud project was available for local runs. The submitted `artifacts/` will be generated by `eval/run.py` with the declared `google-cloud` model wherever the rules require it; if any artifact is produced with the local model, the Writeup and the repository will say so explicitly, and the local model will be named in the comparison table rather than hidden.

## 6. Efficiency and scaling

**Figure 2 — Score vs. cost curve. [TODO — pending dev data.]** Planned content: dev-set mean score plotted against compute budget (model calls, tokens, wall time, parallel verification rounds) for the two models in §5, with the accuracy plateau marked and remaining headroom estimated. Design intent: per-task budgets are capped (token and turn limits, stop at 80% of `agent_timeout_sec`) so that a full 29-task dev run stays affordable; third-party field notes report that cutting the budget to a third did not lower scores, which is why the caps start tight.

## 7. Limitations and fair play

- **Not built yet:** IFC/DXF model writing (read and census only), full MCP tool orchestration (basic `initialize` / `tools/list` / `tools/call` only), and multi-model comparison (pending dev runs).
- **Not run yet:** `kit check` and `eval/run.py` need a Docker-capable machine, the gated Hugging Face dataset, and a model proxy; none of those were available for this draft. The `artifacts/` directory will be generated only by `eval/run.py`, never by hand.
- **Fair play:** no task answers are hard-coded; no task-specific branching; the harness never reads graders, reference files, or its own `artifacts/`; no network access except the model endpoint through the egress proxy; no provider-hosted tools. Everything the harness does is visible in the repository.
- **Honest scope:** this draft claims a working, protocol-correct harness with mock-level verification. It claims no dev-set score. The score, the cost curve, and the failure analysis will be filled in from real `eval/run.py` output before the 2027-01-03 freeze, or the Writeup will say they could not be obtained.
