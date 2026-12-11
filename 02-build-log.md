# 02 — 构建日志：PLE Agent Harness MVP

## 1. 本轮构建（2026-12-10）

- 工具：Codex 经 wrapper `~/workspace/tools/codex-apikeycasa.sh`，apikey.casa，模型 gpt-6.2-astra，推理 max；`codex exec -s workspace-write --trust`；stdin 已关闭（`< /dev/null`）；日志 `logs/codex-mvp-1.log`。
- 提示词：`prompts/mvp-prompt.md`（设计见 `01-design.md`，协议见 `upstream-ple/docs/protocol.md`）。
- 调用中解决的两个问题：
  1. 裸 `codex "prompt"` 走交互 CLI（报 `stdin is not a terminal`），改用 `codex exec` 子命令。
  2. 工作目录不在 git 仓库内，Codex 拒绝运行——在 ple-agent-harness 目录 `git init` 解决。**全程没有传 `--skip-git-repo-check`**（任务要求）。
- Codex 耗时：约 47 分钟（23:19–00:06），token 315,782，EXIT 0，写出 11 个文件。
- 约束遵守：MVP 为按协议文档写的原创代码；**没有复制** `upstream-ple/sample_submissions/` 的任何文件（经 grep 核查：代码中无 taskbridge/sample_submissions/upstream-ple 引用）；没有运行上游 kit 代码（`kit check` / `eval/run.py` 均未跑——一是安全要求，二是本机无 Docker）。

## 2. 交付文件（`mvp/`，我方实测行数，与 Codex 自报一致）

| 文件 | 行数 | 说明 |
| --- | --- | --- |
| serve.py | 63 | WebSocket 服务器，0.0.0.0:$PORT，16 MiB 帧，ping_interval=None，首帧 120 秒超时 |
| protocol.py | 258 | TaskClient：exec/read/write/http，8 并发，帧 schema 自检，cancel 处理 |
| model_client.py | 264 | OpenAI 兼容客户端（仅标准库 urllib + 线程），流式、5 次指数退避重试、usage 上报 |
| digest.py | 245 | 项目消化：文件清单、小文件全文、DXF 普查、数值清单 |
| harness.py | 599 | Agent 循环：digest → plan → act（≤40 轮）→ 确定性自检 → done；超时 80% 预算 |
| submission.yaml | 8 | name tao-chen-ple；本地 `model_api: openai-compatible/gpt-6.2-astra`（提交前改 google-cloud） |
| requirements.txt | 1 | `websockets==15.0.1`（钉死版本） |
| README.md | 53 | 安装、架构、mock 测试方法、复现说明 |
| LICENSE | 201 | Apache License 2.0 全文 |
| .gitignore | 5 | `__pycache__/`、`.venv/`、`runs/`、`*.env` 等 |
| tests/mock_evaluator.py | 307 | 假评估器 + 假模型服务器（3 次固定调用），无 Docker、无真实模型 |

合计 2,004 行。

## 3. 我方验证（全部自己跑，不只写 Codex 自报）

| 检查 | 方法 | 结果 |
| --- | --- | --- |
| 文件存在 + 行数 | `wc -l` | 通过，与 Codex 自报逐行一致 |
| 语法 | `python3 -m py_compile` 全部 6 个 .py | 通过 |
| 无复制上游 sample | grep taskbridge/sample_submissions/upstream-ple | 通过，零命中 |
| 无密钥 | grep 密钥模式 | 通过（仅 Base64 描述文字等误报，无真实密钥） |
| 换行 | grep CR | 通过，无 CRLF |
| submission.yaml 格式 | 人工核对 kit 字段规则 | 通过（name 合规；install/serve 按 kit 规范） |
| mock 评估器 | `python3 tests/mock_evaluator.py` | **首次 FAIL，后修复，通过（PASS，约 1.2 秒，exit 0）** |
| digest 独立测试 | 自建 /tmp/digest-test（含 CSV、DXF、TXT）跑 `digest.py` | 通过：清单、小文件全文、DXF 图层/标签分组、带单位数值均正确 |
| cancel 测试 | 慢速假模型 + 2 秒后发 cancel | 通过：cancel 后立即收到 done（最佳总结），exit 0 |
| 重试行为 | 首次 mock 失败时实证 | 通过：HTTP 500 重试 5 次后报 ModelError（符合设计） |

### Mock 首次失败的根因（我方诊断 + 修复）

- 现象：mock 首次运行 FAIL——harness 在模型第 3 次调用结束后又发了第 4 次调用，假模型 500，ModelClient 重试 5 次后抛 ModelError。
- 诊断：用 /tmp 的调试副本打印 verification——deliverable 与 constraint 检查均 PASS，失败的是独立数值复算：`python3: can't open file '/tmp/ple-mock-task-XXX-XXX/__tmp__/ple-number-recheck.py'`。
- 根因：**mock 的 `_translate_command` 替换顺序错误**。它先把 `/tmp/ple-number-recheck.py` 换成含真实临时目录名的 helper 路径，再把虚拟 workdir 前缀 `/tmp/ple-mock-task` 换成同一临时目录——临时目录名本身以 `ple-mock-task` 开头，第二次替换把 helper 路径又套了一层前缀，路径损坏。错在 Codex 写的测试文件，不在 harness。
- 修复：`tests/mock_evaluator.py` 的 `_translate_command` 改顺序——先换虚拟 workdir，再换 helper 路径，最后换 `/app`（已加注释说明原因）。重跑 mock：PASS。
- 顺带结论：harness 的“自检失败 → repair 再调模型”分支是按设计工作的；真实模型下这只多花一轮，不会崩溃。

## 4. 已知限制（本轮未解决）

- Mock 跑的是本地装的 websockets 17.4（`pip --user`），不是 requirements.txt 钉死的 15.0.1；serve.py 的单参数 handler 在两个版本下 API 兼容，但不等于按钉死版本测过。
- `kit check` 与 `eval/run.py` 均未跑：本机 Docker daemon 起不来（iptables/nft Operation not permitted，2026-12-10 实测），且无 HF 数据集、无模型代理。见 `03-submission-checklist.md` 的 U2/U3/U4。
- MCP 只实现了基础 `http` 调用 + tools/list/call 桩；IFC/DXF 写模型未做（设计 01 §8 已列为 M3 后）。
- 假模型只覆盖 3 次固定调用的 happy path；真实模型行为（多轮工具调用、长推理、400 错误）须 dev 实测。
- Codex 自述：初版命令中多读了 `upstream-ple/kit/README.md` 的非指定章节，但实现只用了指定的字段规则部分。

## 5. 本轮加固（2026-12-10 深夜轮，计划 + Writeup 草稿；代码未动）

### 5.1 本轮做了什么

- 通读全部规则/设计/日志/清单与 MVP 源码（serve.py、protocol.py、model_client.py、digest.py、harness.py、tests/mock_evaluator.py、requirements.txt、submission.yaml、README.md、prompts/mvp-prompt.md）及上游 `docs/protocol.md`；核对 Kaggle 账号状态（memory：chentao201314 已加入 PLE，队伍名 tao chen，不重复加入）。
- 写出 Writeup 草稿 `writeup-draft.md`（约 10.5 KB，约 1,550 词）：方法论与架构按真实 MVP 代码写实；架构图以 Mermaid 草稿给出（提交前须渲染为 PNG）；分数–成本曲线图、dev 集失败分析图、≥2 模型对比表均留空位并标明“待 dev 数据回填”，**未编任何 dev 分数/成本数字**；本地模型（gpt-6.2-astra 个人 API）与评委配置如实披露，fair-play 争议点写明。
- 写出加固计划 `04-hardening-plan.md`：14 个 mock 场景的完整规格（T1–T4 四类学科 + F1–F10 故障注入，含 fixture、fake-model 调用序列、断言）；calculation/memo 两条 playbook 的完整扩展与三条概要；两级选路升级；websockets 15.0.1 vs 17.4 的 changelog 级差异分析；读代码发现的 8 个加固项。
- websockets 版本分析（按官方 changelog，非实测）：本项目用到的 API（`serve`/`connect`/`send`/`recv`/异步迭代、`max_size`、`ping_interval`、`open_timeout`、`proxy`）在 15.0.1 与 17.4 下签名相同；真实差异点：15.0 起客户端自动用环境代理（mock 已传 `proxy=None`）、16.0 起 `max_size` 可分设消息/分片上限（传单值仍合法）、17.0 起若干布尔参数仅关键字（本项目均为关键字传参）、17.4 起 `recv` 拒绝 >4096 帧分片消息。**结论：changelog 层面兼容，但“按钉死版本测过”仍不成立**，须在 15.0.1 上重跑 mock 才能写进日志。

### 5.2 本轮没做什么（执行风险检查，须主代理确认后继续）

- 一次 `exec` 的目录清单触发了执行风险检查：该目录树含已克隆的上游仓库（`upstream-ple/.git`，含 hooks）与既有 `.git`，系统判定其内容可在常规处理中执行代码。
- 因此本轮**没有**改 `mvp/` 下任何 `.py` 文件、**没有**跑任何测试（含原有 mock）、**没有** `pip install`（websockets 15.0.1 未装）、**没有**在该目录跑 git、**没有**对该目录调 Codex。所有结论来自纯文本阅读 + 公开 changelog。
- 待确认后按 `04-hardening-plan.md` §6 的清单实施：先跑原有 mock 确认基线，再逐个加 14 个场景、改 playbook、处理 §5 的 8 个加固项、装 15.0.1 重跑全量、更新日志与清单。

### 5.3 Mock 覆盖现状（实施前）

- 仍为 1 个场景（memo happy path，3 次固定调用）+ 首次失败时顺带验证的 repair 分支 + cancel（act 期）+ HTTP 500 重试后报 ModelError。
- 计划实施后为 14 个场景（T1–T4 + F1–F10），见 `04-hardening-plan.md` §2.4 对照表。

## 6. 加固实施（2026-12-11 实施轮，用户同意后放行）

### 6.0 放行背景

- 2026-12-10 17:41 用户明确同意继续在 ple-agent-harness 目录里工作（“同意，继续在那个目录里做”），实施放行。用户同意前两轮被执行风险检查拦住：目录树曾含克隆的上游仓库 upstream-ple/.git（带 hooks）；主代理已把它整个移到 works/competitions-2027/ple-reference/upstream-ple（参考资料还在，只是换了地方），**不要读、不要执行、不要移回来**。实施时只动 ple-agent-harness 目录里的东西；**没有删 .git**（Codex 需要工作目录在 git 仓库内，任务禁止传 --skip-git-repo-check）。
- 工具：Codex 经 wrapper `~/workspace/tools/codex-apikeycasa.sh`，apikey.casa，模型 gpt-6.2-astra，推理 max；`codex exec -s workspace-write`；stdin 已关闭（`< /dev/null`）；每轮提示词在 `prompts/codex-0*.txt`，日志在 `logs/codex-0*.log`。每轮调用前 Codex 按制作规范读了 `works/payathon-2026/leaderboard-study/catalog.md` 与 `08-official-site-design-teardown.md` + `design-language-demo.html`（结构/手法借鉴，不复制文案、品牌、图片、代码）。

### 6.1 基线核对

- `.venv-mock` 在 ple-agent-harness/ 下（Python 3.12.3），但**没有 pip、没有 websockets**（之前“17.4 环境”已不存在）。`ensurepip` 后装了 `websockets==15.0.1`（注意 pip 可执行文件是 `pip3` 不是 `pip`）。`py_compile` 全部 .py 通过；原有 mock 基线（1 个场景）在钉死版本 15.0.1 上 **PASS（约 0.9 秒）**。

### 6.2 Mock 扩展：1 个场景 → 15 个场景

| 调用 | 内容 | Codex 结果 | 我方独立验证 |
| --- | --- | --- | --- |
| call 6 | T1–T4 + F1–F5（提示词 `prompts/codex-06-mock-t1-f5.txt`，日志 `logs/codex-06-mock-t1-f5.log`，163,993 tokens，EXIT 0） | Codex 沙箱内 0/10——全部 `PermissionError` 建假模型服务器 socket（Codex 沙箱限制，不是代码 bug）。首次调用因两个 stdin 重定向（`< prompt.txt` + `< /dev/null`）报 “No prompt provided via stdin”，只留 prompt 文件作 stdin 后解决。 | 沙箱外重跑 **7/10，46.06 秒**。PASS：memo、T1、T3、T4、F1、F2、F4。FAIL：**T2**（harness `_constraint_checks` 把指令里的 “whether” 当必填词，备忘录诚实地没有这个词）、**F3**（mock 评估器竞态：内联回包，延迟的 digest 回复在 harness 已发 `done` 关连接后才到，发送旧结果抛错——测试侧 bug）、**F5**（harness 超时后发 `error`，计划要求发 `done` + 最佳总结——harness 行为缺口）。 |
| call 7 | 修 T2/F3/F5（提示词 `prompts/codex-07-fix-t2-f3-f5.txt`，日志 `logs/codex-07-fix-t2-f3-f5.log`） | Codex 进程内三项检查全 PASS（T2 约束检查、F3 竞态检查 0.51 秒、F5 超时检查 6.41 秒）；随后会话因 runtime 重启中断，未出最终报告。改动均已落盘。 | 全量重跑 **10/10，24.63 秒，exit 0**。 |
| call 8 | F6–F10（提示词 `prompts/codex-08-mock-f6-f10.txt`，日志 `logs/codex-08-mock-f6-f10.log`，476,259 tokens，EXIT 0） | 沙箱内 4/15：F6/F7/F8/F10 用内存/直接检查 PASS；F9 与原有 10 个场景因沙箱禁 socket 失败；无 harness bug 证据。 | 沙箱外重跑 **14/15，24.77 秒**。唯一 FAIL：**F9** `AttributeError: 'ProtocolFakeEvaluator' object has no attribute 'run'`——测试代码 bug：`_run_illegal_http_url` 把只有 `receive` 的内存评估器当 WebSocket handler 传给 `websockets.serve`。我方直接修复（加一个 handler，把收到的帧喂给 `evaluator.receive`），重跑 **15/15，19.95 秒，exit 0**。 |

- 15 个场景构成：memo（3 次固定调用 happy path）+ T1 风荷载隔墙剪力 + T2 基础沉降 + T3 低压电缆选型（**故意先写错算式，自检失败 → repair 再调模型**，断言 calls == 7 且修后算式 `240 * 0.05 = 12` 在 basis.md 里）+ T4 热排 + F1 500 重试 + F2 400 不重试 + F3 cancel-digest + F4 cancel-repair + F5 agent 超时（`done` + 最佳总结）+ F6 8 并发上限（时间戳证明第 9 个请求只在第 1 个完成后才到评估器）+ F7 超大帧（>10 MB）发送前拒 + F8 含 NUL 帧发送前拒 + F9 MCP Streamable HTTP 全流程（initialize → notifications/initialized → tools/list → tools/call，session id 复用，非法 URL 拒）+ F10 digest 边界（空目录、250 KB 表不全文抄入、DXF 图层/块普查）。
- 约束遵守：`FakeModelHandler.calls` 是类变量，每个场景开始前重置；`_translate_command` 替换顺序保留（先虚拟 workdir、再 helper 路径、最后 `/app`）；场景指令均为简化模拟任务，**未用真实 dev 任务内容、未硬编码真实任务答案**；未改弱任何断言。

### 6.3 Playbook 扩展（call 9）

- 提示词 `prompts/codex-09-playbooks.txt`，日志 `logs/codex-09-playbooks.log`，EXIT 0；只改 `mvp/harness.py`（599 → 793 行）。
- calculation 完整版：选路信号（digest 含荷载/数量表或指令有计算动词 + 数字）；模型提示词写入完整步骤（输入值抄 digest，值 + 单位 + 来源文件；缺失输入明说未提供，绝不编；写 `calc.py` 显式公式与单位换算，容器内执行，结果写 `/app/results.csv`（quantity, value, unit, source 列）；写 `/app/calculation.md` 六节骨架，`## Calculations` 用显式二元算式 `a op b = c` 供独立复算；自检：独立复算脚本 + 逐条约束数值比对 + 文件非空）。
- memo 完整版：结论先行（一句 met/not met + 关键数字），每条结论溯源到 digest 文件名 + 行/表名；交付物 `/app/memo.md`（To/From/Date/Subject → Conclusion → Basis → Attachments → Open items）；`final_message` 重述结论与路径（不只写 done）。
- drawing-revision / model-build / review-response 三条概要（可跑的骨架，待 dev 实测后扩展）。
- 两级选路：`_select_playbook(instruction, digest)`——第一级关键词 + digest 特征（`.dxf`/`.ifc` 存在 → 绘图/建模方向；荷载/数量表 + 计算动词 → calculation；审查/批注文件 → review-response）；第二级把首选结果写进模型提示词，模型确认或纠正，首选与最终选择均 `send_log` 记录；零命中默认 memo。
- `_plan` 交付物路径提取：补相对路径模式（带扩展名的 `xxx/yyy.ext` 与裸 `xxx.ext`，排除 URL 与已抓的绝对路径），与 workdir 拼成绝对路径（04 §5 第 4 项，随 playbook 轮一并完成）。
- 我方独立验证：全量重跑 **15/15，36.43 秒，exit 0**；grep 核实 `Final playbook:` 确认机制、两级选路打分、相对路径模式均在 harness.py 中。

### 6.4 8 个加固项（call 10，04 §5）

- 提示词 `prompts/codex-10-hardening-8.txt`，日志 `logs/codex-10-hardening-8.log`。Codex 会话跑了约 60 分钟后因 runtime 重启中断，**未出最终报告**；但三处文件改动均已落盘，我方逐项 grep 核实 + 定向检查 + 全量重跑验证（见下）。
- 逐项结果（全部已落实）：

| # | 加固项 | 落点与验证 |
| --- | --- | --- |
| 1 | verify 无 deadline 守卫 | harness.py：verify 前算剩余时间，< 60 秒跳过 repair、直接 `done` 最佳结果；`_verify` 内每次 `exec` 前也查剩余时间。原 “剩余 > 5 秒才 repair” 门改成 60 秒口径。 |
| 2 | 模型流式读取无超时守卫 | model_client.py：`_stream_once` 读循环每收到 chunk 查 `time.monotonic()`，超 deadline 抛 `ModelStreamError`（进现有重试/丢弃逻辑）。 |
| 3 | digest IFC 只有清单、无普查 | digest.py：正则扫 IFC STEP 文本，按实体类型计数（`IFCWALL`、`IFCPIPESEGMENT` 等）+ 抽属性（`Name` 等）写进 digest；> 10 MB 文件只流式计数、不全文读入。定向验证：自建 IFC（5 个 IFCWALL、3 个 IFCPIPESEGMENT、1 个 IFCDOOR）跑 `digest.py`，digest.md 出 “## IFC census”，计数 5/3/1 全对，属性行齐全。 |
| 4 | 交付物路径提取只认绝对路径 | 6.3 已做并验证（相对路径模式在 `_plan`），本轮 grep 复核在位。 |
| 5 | `max_tokens` 硬编码 32000 | model_client.py：改环境变量 `MODEL_MAX_TOKENS`，默认 32000。 |
| 6 | `stream_options include_usage` 兼容性 | model_client.py：HTTP 400 且报错指向 `stream_options` 时，去掉该字段重试一次（唯一可重试的 400；其余 400 仍不重试），并记日志。 |
| 7 | digest 大表截断无提示 | digest.py：≥200 KB 文本/表格文件在 digest 对应文件下加一行提示（行数、大小、未全文抄入原因），并建议模型用 `exec`（如 `head`/`awk`）按需点读。定向验证：自建 210,030 字节 CSV 跑 `digest.py`，提示行在位。 |
| 8 | cancel 可能丢 `usage` 帧 | harness.py：cancel 路径上若已收集到部分 usage，仍尽力发一帧 `usage`（失败忽略）。 |

- 我方独立验证：`py_compile` 全部 .py 通过；全量重跑 **15/15，20.47 秒，exit 0**（钉死版本 websockets 15.0.1，`.venv-mock`）。80% deadline 规则、`MAX_MODEL_TURNS`、重试策略未动（第 6 项唯一一次 400 重试例外除外）。

### 6.5 本轮后文件规模（我方实测行数）

| 文件 | 行数 | 说明 |
| --- | --- | --- |
| serve.py | 63 | 未变 |
| protocol.py | 258 | 未变 |
| model_client.py | 332 | +68（流式超时守卫、max_tokens 环境变量、stream_options 重试） |
| digest.py | 500 | +255（IFC 普查、大表截断提示） |
| harness.py | 895 | +296（playbook 扩展、两级选路、相对路径提取、verify 60 秒守卫、cancel usage 补发） |
| tests/mock_evaluator.py | 1,401 | +1,094（15 个场景：memo + T1–T4 + F1–F10） |
| submission.yaml / requirements.txt / README.md / LICENSE / .gitignore | 未变 | requirements.txt 仍为 `websockets==15.0.1` |

合计 3,449 行（MVP 轮 2,004 行）。

### 6.6 仍未解决（与 02 §4 相同，须用户步骤）

- `kit check` 与 `eval/run.py` 均未跑：本机 Docker daemon 起不来；HF 数据集未下；模型代理未定。见 `03-submission-checklist.md` 的 U2/U3/U4。
- 无 dev 集实测分数/成本数据：Writeup 的图 2、图 3、模型对比表仍为空位；未编任何 dev 数字。
- Codex 沙箱禁建 socket：Codex 进程内跑全量 mock 永远 0/15 左右，须协调员在沙箱外重跑验证——本轮每次均如此操作，结论以协调员实测为准。
