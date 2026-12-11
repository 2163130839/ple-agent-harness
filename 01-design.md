# 01 — 设计：PLE Agent Harness（tao chen 队）

日期：2026-12-10。依据：`00-official-recheck.md`（全部规则已核实）+ google-research/ple 一手文档 + Norwin Yu 第三方实测手记（2026-11，设计参考，非官方）。
目标：2027-01-05 23:59 UTC 前交出一次合规、可跑通的提交；先保 Stage 1 高分、争取进前 100，再谈 Stage 2 名次。

## 1. 比赛本质：不是做题，是干 6 小时工程活

- 每项任务 = 一个真实项目文件夹（多页 PDF 图纸、IFC4/DXF 模型、荷载表、地质记录、规范摘录、本地 MCP 应用），隔离容器，无网络，6 小时时限。
- 交付物 = 工程文件：计算书、图纸修订、备忘录、IFC 模型、Excel 成本表、技术方案。不是选择题答案。
- 评分 = 约束满足度（p）+ 硬约束全过才能拿的 60%（G）+ 设计目标优化度（O'）；rubric 类由 Claude Opus 5.5 当评委。
- 一句话：这是“工程 agent”的比赛，赢在读图读表、算数准确、不破硬约束，而不是赢在模型最强。

## 2. 难度与可行性评估

### 难在哪里

1. 跨 4 大学科 85 项任务：结构、土木、电气、机械的图纸、规范、计算各不相同；没有放之四海皆准的解题模板。
2. 硬约束悬崖：任一硬约束（安全/可行性）失败，该项 60% 直接归零；只拿 partial 最多 0.4。
3. 交付物要“像工程师交的活”：格式、单位、引用、签字口径都要对；rubric 评委按专家标准打分。
4. 只有 1 次提交机会：Writeup + commit SHA 交上去就不能改；dev 集必须先跑出可信分数。
5. 本地验证链很重：Docker + uv + Harbor + HF gated 数据集 + 模型代理 + 17 GB 世界镜像；全量 dev 串行理论上限 174 小时。

### 现实目标（按优先级）

1. **P0——交出合规的完整提交**：`kit check` 全过、artifacts 真实生成、Writeup 达标。这是 100% 可控的部分，做到就已经超过大量只有想法没有提交的参赛者。
2. **P1——Stage 1 拿高分**：Writeup 的 100 分里，Insight（25）+ Engineering Reasoning（25）+ Clarity（15）= 65 分主要取决于写得好不好，不依赖模型运气；Cross-Model（15）+ Efficiency（20）= 35 分取决于 dev 实测数据。
3. **P2——进前 100（Stage 2）**：取决于 dev 分数与成本；须 dev 实测后才知道有没有戏。
4. **P3——冲奖（前 3，$250k/$100k/$50k）**：须在 56 项隐藏任务上平均分进 Pareto 前沿且 ≥0.138，同时与全球顶尖 agent 团队拼成本；诚实评估：极难，本轮不作为承诺目标。

### 本机可行性（2026-12-10 实测）

- 本机：Python 3.12.3，4 核，7 GB 内存，/home 可用 59 GB；`uv`、`harbor`、`hf` 均未安装；Docker 客户端 29.1.3 在，但 **daemon 无法启动**（`dockerd` 报 `iptables: Failed to initialize nft: Operation not permitted`，容器网络建不起来）。
- 结论：**本机跑不了 `kit check` 与 `eval/run.py`**（二者都须本地 Docker daemon）。MVP 骨架可以在本机写 + 用 mock 评估器做协议级验证；官方 kit 验证与 dev 集实测必须换一台能跑 Docker 的机器（用户电脑或云主机）。这是当前最大的一道门，见 `03-submission-checklist.md`。
- 全量 dev 集（29 项）即使有 Docker，本机 4 核/7 GB 也只能一次跑 1 项（官方单槽位建议 6 CPU / 16.25 GB）；须并行或挑任务，且 12 项 rubric 任务的世界镜像约 17 GB，磁盘与时间都要预留。

## 3. 整体架构

```
评估器 (evaluator)
   │ WebSocket, 一任务一连接
   ▼
serve.py ── 0.0.0.0:$PORT, 120 秒内接受连接, ping_interval=None
   │  每任务一个 Session
   ▼
TaskClient（协议客户端，见 §4）
   │  exec / read_file / write_file / http(MCP)
   ▼
AgentLoop（harness.py，见 §5）
   ├─ digest.py —— 项目消化：把原始项目文件夹翻译成结构化摘要
   ├─ planner —— 选 playbook，列交付物 + 硬约束清单
   ├─ actor —— 工具调用循环：模型 → 写计算脚本 → 容器内执行 → 写交付物
   ├─ verifier —— 确定性自检：硬约束逐项核对 + 数值复算 + 文件完整性
   └─ finisher —— final_message（交付物路径 + 摘要）→ done
ModelClient（model_client.py，见 §6）
   └─ OpenAI 兼容 Chat Completions（stdlib urllib），env 读模型地址与密钥
```

### 关键不变量

- harness 永远只通过 TaskClient 与任务容器交互；不直接碰任务容器、不读 grader、不读自己的 `artifacts/`。
- 模型只出“判断与文字”，数值一律落脚本验算；交付物写完先自检再 `done`。
- 全程记账：每次模型调用的 token 数经 `usage` 帧上报；每一步写 `log`。

## 4. 协议客户端（TaskClient）

按 `docs/protocol.md` v1 实现，全部走标准库 + `websockets`：

- 连接：`websockets.serve(session, "0.0.0.0", PORT, max_size=16MiB, ping_interval=None)`；收到首帧 `task` 消息后开工。
- 请求：`exec`（bash -c，默认超时 120 秒，上限 `exec_timeout_sec`）、`read_file` / `write_file`（Base64，单次 ≤10 MB，大文件分片 append）、`http`（仅向 `mcp_servers` 的 URL 发 JSON-RPC，Streamable HTTP：initialize → tools/list → tools/call，复用 `Mcp-Session-Id`）。
- 并发：最多 8 个在途请求；`done`/`error`/`log`/`usage` 不占槽位；第 9 个请求会堵住读循环，所以 `done` 绝不能排在未完成的请求后面。
- 帧：单帧 ≤16 MiB；格式错误帧 >20 个即终止任务——所有外发帧先做 schema 自检（必填字段、id 非空、无 NUL 字节）。
- 超时：收到 `cancel` 后 10 秒内必须发 `done`（带当前最好总结）；`agent_timeout_sec` 由 harness 自己倒计时，预留收尾时间。
- 错误：任务容器侧 `ok: false` 只当普通失败处理（重试或换路），不崩溃；模型侧 400 不重试、429/5xx 指数退避。

## 5. Agent 循环（harness.py）

五步，顺序不可乱：

### 5.1 Digest（消化）——确定性脚本先行，模型后看摘要

- 扫描 workdir：文件清单（路径、大小、类型）→ `digest.md`。
- 表格全文：小表（进度表、算量表、荷载表）**全文**抄进摘要；Norwin Yu 实测：15 行的表只给 6 行等于没给。
- 图纸普查：DXF 做实体普查（图层、块、**每个标签按图层分组**）；IFC 做构件清单与属性摘要；PDF 用容器内工具提文本（`pdftotext`，若无则用 Python 库兜底）。
- 数值清单：从 instruction + 图纸 + 表格中抽出全部带单位的数值（荷载、尺寸、容量、限值），逐条列出，不做推断、不填“典型值”。
- 产出：一份结构化 `digest.md`（约束清单、数值表、图纸要点、文件地图）。模型只读这份摘要 + 按需点读原文，**不直接啃原始项目文件夹**。
- 第三方实测依据：只改这一项，partial 分数约 +1/5；模型算得出来，只是之前没读到数。

### 5.2 Plan（计划）——选 playbook，列出硬约束

- 按任务类型选 playbook（先按关键词 + digest 特征分流，后用模型确认）：
  - `calculation`（风/地震隔板剪力、屋面、电缆选型、沉降核实）：算式 + 脚本 + 计算书；
  - `memo`（验证备忘录、审查回复、许可建议）：结论先行 + 依据 + 附件清单；
  - `drawing-revision`（图纸修订、景观改图）：改图说明 + 意见处理表 + 图纸目录；
  - `model-build`（IFC 场地/路由模型）：构件清单 + 几何生成脚本 + 碰撞自查；
  - `review-response`（估算审核、见证测试、容量回复）：逐项核对表 + 结论 + 待办。
- 列出交付物清单（路径 + 格式，优先 grader 直接提取的格式：.md/.txt/.csv/.json/.docx/.xlsx/.pdf）与硬约束清单（从 instruction + digest 抽出的“必须满足”项，逐条编号）。

### 5.3 Act（执行）——模型指挥，脚本算数

- 工具调用循环：模型每步只发一个动作（exec/read/write/http），harness 执行后把结果原样还给模型。
- 数值计算：模型写 Python 脚本（公式 + 输入引用 + 单位换算显式写出），在任务容器内执行，输出结果文件；**模型不心算**，心算结果不采信。
- 交付物：模型写初稿 → harness 落盘 → 下一步自检。
- 预算：每任务设 token 与轮次上限（见 §7）；预算耗尽即收尾，不恋战。

### 5.4 Verify（自检）——确定性脚本，不用模型复读

- 硬约束逐项核对：对照 §5.2 的清单，逐条给 pass/fail + 证据（文件路径 + 行号/数值）；fail 的回 Act 修，最多 N 轮。
- 数值复算：关键数值换独立脚本重算一遍（不同写法），两边不一致即 fail。
- 完整性：交付物文件存在、非空、格式可打开（.docx/.xlsx 用 zip 完整性检查；.pdf 检查页数 >0；.ifc 检查实体数 >0）。
- 第三方实测依据：让模型自己检查自己的工作（self-check）全部无效；自检必须用确定性脚本。

### 5.5 Finish（收尾）

- 写 `final_message`：交付物清单（路径）+ 关键结论 + 未完成项诚实说明；发 `done`。
- 任何异常（模型 400、超时、容器错误）：先写已产出的交付物，再发 `error` 或 `done`（带当前最好总结），绝不空手崩溃。

## 6. 模型客户端（model_client.py）

- OpenAI 兼容 Chat Completions，标准库 `urllib` 实现（不引 openai SDK，减少依赖）；流式读 chunk，30 分钟无字节断连前保持心跳。
- 配置全从环境变量读：`MODEL_BASE_URL`、`MODEL_API_KEY`、`MODEL_NAME`（另有 `OPENAI_*` 同名；Claude 用 `ANTHROPIC_*`，Gemini 用 `GOOGLE_GEMINI_BASE_URL` / `GEMINI_API_KEY`）。仓库里不出现任何密钥。
- 重试：429、超时、5xx、断流、缺 finish reason——指数退避重试，丢弃不完整回合；400 不重试（改请求）。
- 模型相关禁区（docs/models.md）：不启用任何提供方托管工具（搜索、URL 上下文、代码执行、web_search_options 等，网关会直接 400）；Claude 不设 temperature/top_p/top_k/budget_tokens，不强制工具选择，max_tokens 给足（32000），cache breakpoint 打在系统提示 + 最新消息；Gemini 4 Argon 只传 thinking level（low/medium/high），不传 thinkingBudget。
- 用量上报：每次调用后发 `usage` 帧（model、input/output token）。

## 7. 预算与成本策略

- 每任务预算封顶：token 上限 + 工具调用轮次上限 + 时间上限（`agent_timeout_sec` 减收尾预留）。第三方实测：预算砍到原来的 1/3，分数不降——先设紧预算，留出跑完 29 项 dev 的成本空间。
- 模型选择（待 dev 实测定）：
  - 本地开发：个人 API 模型走 `openai-compatible/<model>` + `--model-base-url`（本轮用 apikey.casa 的 gpt-6.2-astra，max 推理）；或本地开源权重。
  - 提交时 `model_api`：11 个 google-cloud 模型中选。候选：`gemini-3.8-flash`（快、便宜，适合拉通全量 dev）与 `claude-opus-5-5`（最强推理，适合 rubric 与复杂计算，但成本高，Pareto 上可能吃亏）。最终按 dev 集分数–成本曲线定；Writeup 要求至少两个模型对比。
  - 注意 fair-play 争议（见 00 §14）：本地 artifacts 尽量就用提交时声明的同一个 google-cloud 模型生成；若本地无 GCP 项目跑不了 google-cloud 模型，则用个人模型跑 dev、提交前换 model_api——Kaggle Overview 说这样不取消资格，但仓库规则更严，须在 Writeup 中如实写明本地模型与评委配置。
- 成本记账：`eval/run.py` 的 results.json 记 token 用量；Writeup 的分数–成本图就用这份数据。

## 8. MVP 范围（本轮，2026-12-10）

### M1——骨架（本轮做完）

- `mvp/serve.py`：WebSocket 服务器 + 会话管理 + cancel 处理 + 120 秒启动要求。
- `mvp/protocol.py`：TaskClient（exec/read/write/http，8 并发，16 MiB 帧，schema 自检，cancel 捕获）。
- `mvp/model_client.py`：OpenAI 兼容客户端（流式、重试、usage 上报）。
- `mvp/digest.py`：项目消化脚本（文件清单、CSV/表格全文、文本提取、DXF 实体普查正则版、数值清单）。
- `mvp/harness.py`：Agent 循环（digest → plan → act → verify → done），5 个 playbook 桩 + 硬约束清单 + 确定性自检。
- `mvp/submission.yaml`：name `tao-chen-ple`，本地调试用 `model_api: openai-compatible/gpt-6.2-astra`（提交前改成 `google-cloud/<id>`），install/serve 按 kit 规范写。
- `mvp/requirements.txt`：只有 `websockets`（版本钉死）。
- `mvp/README.md` + `mvp/LICENSE`（Apache-2.0）+ `mvp/.gitignore`。
- 全部原创代码：读协议文档写实现，**不复制** `upstream-ple/sample_submissions/` 的任何文件（官方起步流程是复制 starter，但本轮按安全要求只读文档、自己写）。

### M2——本机验证（本轮做完，不依赖 Docker）

- mock 评估器（`mvp/tests/mock_evaluator.py`）：本地脚本模拟评估器——发 task 消息、回 result、收 done；跑通 smoke（写 `/app/hello.txt` + done）与一轮完整工具调用（exec → read → write → done）。
- `python -m py_compile` 全部 MVP 文件；`node --check` 不适用（无 JS）。
- 逐项核对协议要点：帧 ≤16 MiB、8 并发、cancel 后 10 秒内 done、格式错误帧自检。

### M3——官方验证（须 Docker + 数据集 + 模型代理，本轮做不了）

- `uv run python -m kit check` 跑通，拿到 "ready to submit"。
- `eval/run.py` 跑 1–2 项 dev 任务（先挑 `checks` 类，如 `wind-diaphragm-shear`），再扩到 29 项。
- 生成真实 `artifacts/` + 分数–成本曲线；Writeup 初稿 + 3 张图。

### 不做（本轮）

- MCP 完整实现：MVP 只留 `http` 接口 + 基础 initialize/tools/list/tools/call，完整工具编排放 M3 后。
- IFC/DXF 写模型：先实现读与普查；写模型（ifcopenshell 等）放 M3 后，且依赖须在 install 阶段装好。
- 多模型对比：Writeup 要求 ≥2 模型，留到 dev 实测后。

## 9. 时间表（到 2027-01-05）

| 时间 | 事 |
| --- | --- |
| 12-10–12-12 | M1 骨架 + M2 mock 验证（本轮） |
| 12-13–12-20（考前，轻量） | 用户提供 HF token + GitHub 仓库；确认 Docker 机器与本地模型方案；考试优先，不打扰 |
| 12-21–12-27 | Docker 机器上 `kit check` + 跑 3–5 项 dev 任务调通；digest 迭代 |
| 12-28–01-02 | 全量 29 项 dev 跑通（串行，预留多天；必要时并行/挑任务），分数–成本曲线，Writeup 初稿 + 3 张图 |
| 01-03 | 冻结提交版（commit SHA），Writeup 提交；留 2 天缓冲 |
| 01-05 23:59 UTC | 截止 |

风险：全量 dev 串行理论上限 174 小时，必须并行或挑任务；本机 4 核 7 GB 跑不动全量，须换机器；HF 数据集 gated，须用户接受条款 + token；google-cloud 模型本地须 GCP 项目，否则走“个人模型跑 dev、提交前换 model_api”路线（有 fair-play 争议，见 00 §14）。

## 10. 待定项

- 提交时声明的 `model_api`：等 dev 分数–成本曲线。
- 本地模型方案：GCP 项目 + Vertex 代理，还是个人 API 模型（apikey.casa）+ 提交前换 model_api。
- GitHub 仓库地址与是否公开：用户定。
- HF 数据集 token：用户给。
- Docker 机器：用户电脑或云主机。
- Writeup 的 3 张图：等 dev 数据。
