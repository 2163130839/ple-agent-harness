# 00 — 官方规则核实：Kaggle PLE Agent Harness

核实时间：2026-12-10（UTC 23:14 前后）。核实方式：Kaggle 比赛页 Overview / Rules / Data 原文 + google-research/ple 仓库一手文档（docs/rules.md、protocol.md、models.md、kit/README.md、eval/README.md）+ 第三方交叉核对（devgrantsdaily、Norwin Yu 实测手记——仅作设计参考，非官方）。

比赛页：https://www.kaggle.com/competitions/physical-engineerings-last-exam
仓库：https://github.com/google-research/ple（公开，Apache-2.0，2026-12-10 抓取时 177 stars、73 forks、commit 5cf736f8）
论文：https://arxiv.org/abs/2610.30537（Han 等，PLE-Bench，2026）

## 1. 比赛身份

- 名称：Google — Agent Harness on Physical-Engineering's Last Exam
- 主办：Google LLC，Kaggle 承办。Featured Hackathon。
- 费用：免费。组队：单人可报，队伍上限 5 人；可合并队伍（合并后总提交数不得超过上限）。
- 规模：85 项任务的基准——29 项公开 dev 任务 + 56 项隐藏测试任务。四大学科：Structural 10、Civil 18、Electrical 27、Mechanical 30。
- 许可：优胜者提交按 Apache 2.0（软件）+ CC BY 4.0（Writeup 与文档）开源；数据仅限比赛使用。

## 2. 截止时间

- 赛期：2026-11-09 至 2027-01-05；最终提交截止 **2027-01-05 23:59 UTC（北京时间 2027-01-06 07:59）**。
- 来源：规则页 B(3) 写明时间见 Overview > Timeline；devgrantsdaily（2026-11-22）写 "2026-11-09 to 2027-01-05"、"Submissions close on 5 January 2027"；量子赛核查文件 §11 同样核实为 2027-01-05 23:59 UTC；比赛页页头 2026-12-10 抓取显示 "a month to go"，与 1 月 5 日吻合。
- （未核实）Timeline 标签上的确切时刻未通过文本抓取直接读到（页为 JS 标签页）；提交前必须在比赛页 Overview > Timeline 上再核一次。建议 2027-01-03 前交出第一版。

## 3. 奖金（规则页 B 原文）

- 总额 **$400,000**：第 1 名 $250,000；第 2 名 $100,000；第 3 名 $50,000。
- （未核实）Kaggle 积分与奖牌细节，规则页未列。

## 4. 资格（规则页 C(1) 原文）

- 须为 Kaggle 注册用户；年满 18 岁或居住地成年年龄（取较大者）。
- 排除居住地：克里米亚、顿涅茨克人民共和国、卢甘斯克人民共和国、古巴、伊朗、朝鲜；以及受美国出口管制/制裁的人员。**中国不在排除名单内。**
- 优胜者义务：交付可复现获奖提交的完整代码与文档（方法、架构、超参数等），签署奖金接受文件与美国税表（非美居民为 W-8BEN）。
- （未核实）中国参赛者领奖方式（Kaggle 奖金一般经 Hyperwallet 支付，中国是否可收）。

## 5. 赛制：两阶段

### Stage 1：Writeup + 预筛（100 分）

四项最低要求，全部通过才进入 Stage 1 评分：

1. 提交 Kaggle Writeup（≤2,000 词），覆盖 5 项评分标准，含 3 张必备图：(1) 架构图，(2) 分数–成本曲线图，(3) dev 集失败分析图。未提交的草稿不评分。
2. 在 Project Links 挂 GitHub 仓库 + 40 字符 commit SHA（`git rev-parse HEAD`）。仓库根目录须含 `submission.yaml`、`serve.py` / `harness.py`、Apache-2.0 或 MIT 许可证、解包后的 `artifacts/` 目录。比赛期间仓库可设私有（须安装 ple-submission GitHub App），比赛结束时须公开。
3. `submission.yaml` 的 `model_api` 须为官方 `google-cloud/<id>` 模型（规则页此处写 "8 个"，为旧文未更新；Overview 页已扩到 11 个，以 11 个为准，见 §8）。本地开发时无需 Google Cloud / Vertex AI 账单账号，可用自托管开源权重模型或个人 LLM 订阅/API 密钥跑本地实验并生成 `artifacts/`；Stage 2 评估代理会屏蔽自定义 API 密钥（.env）、外部模型服务器与网络搜索，Google 免费提供评估密钥。
4. 通过 PLE Competition Kit 的 `uv run python -m kit check` 与 `uv run python -m kit artifacts`。提交的 `artifacts/` 须为解包目录（≤512 MiB，≤10,000 个文件，无 Git LFS、无软链接），由 `uv run python eval/run.py` 生成。本地用个人模型生成 artifacts 后再把 `submission.yaml` 的 `model_api` 换成目标 `google-cloud/<id>` 提交，不会被取消资格；本地开发不要求付费 LLM 评委调用，但须在 Writeup 中写明本地用的模型与评委配置；组织者会用官方评委重评 `artifacts/`。

Writeup 评分（100 分）：

| 标准 | 分 | 评委看什么 |
| --- | --- | --- |
| 1. Insight & Failure Analysis | 25 | 教出非显而易见的东西；展示真实 dev 集失败（读错图纸标注、选错规范条款、单位错误、过早停止）、对照消融（"加了 X，dev 分从 A 到 B"）、失败的想法 |
| 2. Engineering Reasoning | 25 | 走一遍具体 dev 任务，对照持证工程师的工作流比较 agent 的轨迹；推理哪里站得住、哪里走了捷径、哪些领域技能（读 CAD/PDF 图纸、查规范表、跑求解器）决定了成败 |
| 3. Cross-Model Generalizability | 15 | 在 29 项公开 dev 任务上至少用两个模型测试（含本地开源权重或个人 API 模型），最好跨模型家族；报告哪些改动对所有模型有效、哪些只对一个有效、模型选择如何改变准确率与 token 成本；比较表放进 Writeup，`submission.yaml` 提交单个目标 `google-cloud/<id>` 模型 |
| 4. Efficiency & Scaling | 20 | 画 dev 集分数随计算预算（调用数、token、运行时间、并行验证次数）的曲线；标出准确率 plateau 的位置，估计剩余 headroom |
| 5. Clarity & Visuals | 15 | 写给没有土木、机械、电气背景的 ML 研究者看； headline 发现放最前面；含 3 张必备图；≤2,000 词（不是 6,000 词的堆砌） |

- **前 100 名进 Stage 2**。进入评分前须通过 `kit check / artifacts/` 自动验证；可能在小规模隐藏任务子集上预筛。

### Stage 2：隐藏测试实测

- 前 100 名，在全部 **56 项隐藏任务**上实测：6 Structural、9 Civil、18 Electrical、23 Mechanical。
- 流程：评估器克隆提交的 commit，在 `debian:bookworm` 构建容器中运行一次 `install`（30 分钟超时，`/opt/harness` 压缩后上限 2 GiB），跑冒烟测试（`serve` 在 120 秒内绑定 `0.0.0.0:$PORT`、写测试文件、发 `done`）。
- 接着对提交的 `artifacts/` 在 29 项公开 dev 任务上打分，并随机抽 dev 样本现场重跑；复现性检查失败或硬编码输出者取消资格。
- 每项隐藏任务：隔离容器（2 CPU、4 GB 内存、只读 `/opt/harness`、1 GB 可写 `/tmp` 与 `$HOME`、**每任务 6 小时上限**），经 WebSocket 运行。验证脚本检查定量计算、CAD/IFC 几何与约束；LLM 评委（Claude Opus 5.5）对开放式交付物按 0.0–1.0 打分；未评分或超时且无 `done`/`error` 帧的任务得 0.0。
- 每位决赛选手在全部 56 项任务上各跑 **3 次独立运行**。Stage 2 结果按 3 次运行 × 56 项任务的**平均分**（168 次任务运行，0.0–1.0）与**平均成本**的性能–成本 Pareto 前沿排定。
- 奖金授予 Pareto 前沿上按平均分排名的**前 3 个系统**；决赛选手须 Stage 2 平均分至少 **0.138** 才有资格进入 Pareto 前沿与获奖。
- 组织者公布所有系统的分数与成本；评估器故障与赞助端点限流/宕机自动重试，不扣分；无效请求（HTTP 400）或未恢复的 agent 崩溃与超时计入分数。

### 最终名次

- Stage 1 仅为资格门槛。Pareto 前沿上按 Stage 2 平均分定第 1/2/3 名；平局先比 Stage 1 Writeup 分，再比 Kaggle 提交时间戳先后。

## 6. 评分公式（仓库 docs/rules.md 原文）

- 每项任务 0–1 分（grader 返回的 reward 除以任务最大值）。
- 约束 + 设计目标类任务（dev 集中 grader 含 `tests/paper_score.py` 的任务）：每个交付物项 `s = 0.4p + 0.6·G·O'`，再对各项目取平均：
  - `p`：满足的约束比例；
  - `G`：全部硬约束（安全与可行性）满足为 1，否则为 0——任一硬约束破了，该项得分上限 0.4；
  - `O' = clip((O − O_naive) / (1 − O_naive), 0, 1)`，设计目标 O 与未优化合规基线 O_naive 比较（O 仅在任务认证界处为 1；成本最小化时为认证下界除以设计成本）。
- 一次运行的分数为全集任务平均；无结果的任务计 0。
- harness 失败即计为该任务结果：崩溃、协议违规、6 小时超时、模型无效请求（如 400）。失败前已写入任务容器的交付物仍评分。模型未产生任何输出就出错退出的 harness 视为未开始，最多重跑 3 次；从未开始的任务该轮计 0。
- Rubric 与 checks-judge 类任务由 LLM 评委打分；本地 dev 运行用你配置的评委（eval/README），不同评委分数略有差异。
- 评分类型有三种：`checks`（纯程序检查）、`rubric`（LLM 评委）、`checks-judge`（程序 + LLM 评委）。

## 7. 提交格式（Overview + 仓库 README/kit 原文）

提交物 = 一个 GitHub commit，仓库根目录：

```
submission.yaml   # 入口名、调用的 google-cloud 模型、安装与启动命令
serve.py          # WebSocket 服务器（任意语言；serve 运行你给的命令）
harness.py        # agent 编排循环（或经 taskbridge.py 包装）
artifacts/        # dev 集输出 + manifest.json，由 eval/run.py 写出
LICENSE           # OSI 批准的开源许可（Apache-2.0 或 MIT）
README.md         # 安装、架构概述、复现说明
```

提交步骤（Overview 原文）：

1. 克隆 `google-research/ple`，从 `physical-engineerings-last-exam/submission-template`（或 `sample_submissions/pi-opus`、`hermes-opus`、`agy-gemini`）起步；
2. `uv run python -m kit check ../my-harness` 验证，`uv run python eval/run.py ../my-harness` 生成 dev 输出，`uv run python -m kit artifacts ../my-harness` 检查；
3. 一次 commit 提交代码 + `submission.yaml` + `artifacts/` 并 push 到 GitHub；
4. 在 Kaggle 上打开 Writeups 标签 → New Writeup，在 Project Links 附 GitHub 仓库链接，顶部放 40 字符 commit SHA，点 Submit。

注：ple-bench.com 上的直接注册/提交已关闭，所有官方参赛均须经 Kaggle Writeups 提交。

**提交次数（规则页 B(1)(2) 原文）：每队仅 1 次提交。——纠正：任务简报里写的“每人只有 3 次计分提交”不成立；"3" 是 Stage 2 每位决赛选手的 3 次独立运行（见 §5），不是提交次数。1 次提交意味着没有“先交一版再改”的机会，Writeup + commit SHA 提交前必须一次到位。**

## 8. 赞助模型（Overview + docs/models.md，11 个）

| `model_api` | 模型 | 支持的 API |
| --- | --- | --- |
| `google-cloud/gemini-4-carbon` | Gemini 4 Carbon（赛后新增） | OpenAI Chat Completions、Gemini API |
| `google-cloud/gemini-4-neon` | Gemini 4 Neon（赛后新增） | OpenAI Chat Completions、Gemini API |
| `google-cloud/gemini-4-hydrogen` | Gemini 4 Hydrogen（赛后新增） | OpenAI Chat Completions、Gemini API |
| `google-cloud/gemini-4-argon` | Gemini 4 Argon | OpenAI Chat Completions、Gemini API |
| `google-cloud/gemini-3.8-flash` | Gemini 3.8 Flash | OpenAI Chat Completions、Gemini API |
| `google-cloud/gemini-3.1-pro-preview` | Gemini 3.1 Pro（预览） | OpenAI Chat Completions、Gemini API |
| `google-cloud/gemma-4-26b` | Gemma 4 26B A4B | OpenAI Chat Completions |
| `google-cloud/claude-opus-5-5` | Claude Opus 5.5 | OpenAI Chat Completions、Anthropic Messages |
| `google-cloud/gpt-oss-120b` | gpt-oss 120B | OpenAI Chat Completions |
| `google-cloud/glm-5.2` | GLM 5.2 | OpenAI Chat Completions |
| `google-cloud/llama-4-maverick` | Llama 4 Maverick 17B 128E | OpenAI Chat Completions |

- 全部 11 个支持工具调用（含流式）。harness 从环境变量读模型地址与密钥（`MODEL_BASE_URL` / `MODEL_API_KEY`；`OPENAI_*` 与之相同；Claude 另有 `ANTHROPIC_*`；Gemini 另有 `GOOGLE_GEMINI_BASE_URL` / `GEMINI_API_KEY`）。仓库内不含任何 API 密钥。
- 本地跑 google-cloud 模型须用 `kit/model_proxy`（LiteLLM 代理 + 自己 GCP 项目的 Vertex AI，费用自付）；或任何同名 OpenAI 兼容代理。
- 本地开发也可用自己的模型（仅限本地）：`openai/<model>`、`anthropic/<model>`、`gemini/<model>`、`openai-compatible/<model>` + 公开 HTTPS `model_base_url`；密钥放环境变量或 `--env-file`，绝不进仓库。
- 模型调用要点（docs/models.md）：流式长生成；429/超时/5xx 指数退避重试，400 不重试；Claude 须显式 cache breakpoint（系统提示 + 最新消息）；Claude Opus 5.5 禁止 temperature/top_p/top_k/budget_tokens/thinking 禁用/强制工具选择，max_tokens 建议 32000；Gemini 4 Argon 思考级别 low/medium/high（不要传 thinkingBudget，否则 400），输出上限 65,536 token，上下文 1,048,576 token；默认推理强度：Claude/GLM 为 max，Gemini/gpt-oss 为 high；提供方托管工具一律禁用（400）。
- 评委：排行榜用 Claude Opus 5.5；本地可用 `JUDGE_BASE_URL`/`JUDGE_API_KEY` 或 MODEL_PROXY（`<model>-judge`，用标准默认推理强度而非最高）。

## 9. 运行方式与容器契约（kit/README + protocol.md 原文）

- harness 是 WebSocket 服务器；评估器每任务开一个连接发任务，harness 发回 JSON 请求，评估器在任务容器内执行。
- 协议 v1：每帧 UTF-8 文本 JSON，≤16 MiB；请求 `exec` / `read_file` / `write_file` / `http`（http 仅用于任务本地 MCP 服务器）；最多 8 个并发请求；单向消息 `log` / `usage` / `done` / `error`；格式错误帧 >20 个即终止任务。
- 任务消息含 instruction（原样）、workdir（/app）、limits（agent_timeout_sec 21600、exec_timeout_sec 600、max_output_bytes 100000、max_write_bytes 10000000）、mcp_servers（通常为空；有时为项目应用的 MCP 服务：文档、电子表格、邮件、CAD）。
- 每任务 6 小时；超时评估器发 `cancel`，留 10 秒发 `done`/总结；出站流量只走 egress 代理到模型 API；网络搜索与外部 API 禁止；长模型调用须流式（代理 30 分钟无字节即断连）。
- serve 容器：2 CPU、4 GB 内存、512 进程、1 GB /tmp、1 GB $HOME，只读根文件系统；120 秒内在 `0.0.0.0:$PORT` 接受 WebSocket 连接。
- 构建容器：`debian:bookworm` + uv + Node 22，一次 install（30 分钟超时），`/opt/harness` 打包上限 2 GiB；依赖须装在 `/opt/harness` 下（apt 包不带入 serve 容器；Python 环境用 `uv venv --python 3.12 /opt/harness/venv`）。
- 任务容器：无网络；交付物路径外的文件不评分；可交付文件单文件 ≤1 GiB、总计 ≤4 GiB。
- `kit check` 阶段：submission.yaml → model 设置 → files（无密钥、无 LFS、LF 换行、已提交）→ build → model 连通 → listen → smoke（写 `/app/hello.txt` + done）→ mcp → cancel（--cancel-test）→ artifacts；全部通过且 `model_api` 为 `google-cloud/<id>`、仓库已提交才打印 "ready to submit"。
- `eval/run.py`：跑 29 项 dev 任务并打分，写 `artifacts/` + `manifest.json`；需要 Docker（约 10 GB 基础镜像空间）、uv、Harbor 0.20.0 + websockets、HF 数据集访问、评委配置；全量串行 6h×29=174 小时理论上限（多数远短于此时限）；12 项 rubric 任务的世界镜像约 17 GB；单槽位建议 6 CPU / 16.25 GB。

## 10. 任务集（eval/README 原文，29 项 dev 任务全表）

| 任务 | 学科 | 评分 | 任务内容 |
| --- | --- | --- | --- |
| `data-hall-mep-routing` | Mechanical | checks | 按 7 张图纸重建数据大厅，生成无碰撞 IFC4 模型，布电缆桥架、母线与冷冻水管 |
| `fire-test-validation-memo` | Mechanical | rubric | 对照炉火试验数据评估耐火模拟，写 Word 工程验证备忘录 |
| `data-hall-mep-routing-offset` | Mechanical | checks | 结构网格与地板砖错位的数据大厅布 MEP，穿 cross-aisle、绕 104 个喷淋头 |
| `eor-review-corrections` | Structural | checks-judge | 把工程师复核批注改成正式图纸修订，跨两个招标包，含意见处理、图纸目录与变更文件 |
| `foundation-strategy` | Civil | checks-judge | 按地质记录在扩展基础与碎石桩之间为 6 个建筑垫层选型，交设计依据、进度与约束登记表 |
| `landscape-sheet-revision` | Civil | rubric | 把行道树意见并入景观图纸集，核对整包以便报审 |
| `data-center-site-model` | Civil | checks | 按批文全部约束条件布置两期数据中心园区，交 IFC 模型 |
| `engineers-estimate-check` | Civil | rubric | 在送交担保经纪人前，审核一段工程师估算与项目图纸是否一致 |
| `footing-settlement-verification` | Civil | rubric | 核实建筑砌块扩展基础在黏土上的长期沉降，发出核实备忘录 |
| `solar-supplemental-review` | Electrical | rubric | 为配电馈线上的太阳能申请写补充并网审查备忘录 |
| `solar-witness-test-package` | Electrical | rubric | 为市政太阳能阵列准备见证测试范围与进度，列出不需要测试的阵列 |
| `frame-extension-method` | Civil | checks | 为占用楼层上的钢框架扩建准备施工方法包，按安全法规核对 |
| `fire-solve-convergence` | Mechanical | rubric | 对不收敛的稳态火灾模拟作出签署的工程处理意见，第四次运行前定夺 |
| `les-mesh-resolution` | Mechanical | rubric | 为大涡模拟写网格分辨率依据，关闭同行评审项 |
| `mv-conveyance-study` | Electrical | checks | 为 7 回 13.8 kV 中压配电回路做输送研究与成本工作簿 |
| `data-hall-device-takeoff` | Electrical | checks | 按数据大厅图纸集完成电气设备算量并为材料清单计价 |
| `division-26-specifications` | Electrical | checks | 按协调设计包为陆军设施写 Division 26 电气规范 |
| `heat-rejection-life-cycle-cost` | Mechanical | checks | 为联邦园区设计冷凝水排热改造并用全生命周期成本论证 |
| `cooling-water-flush-plan` | Mechanical | checks | 为数据大厅工艺冷却水系统在移交前做清洗、冲洗与钝化计划 |
| `wind-diaphragm-shear` | Structural | checks | 计算单层数据大厅风荷载屋面隔板剪力与剪力墙荷载 |
| `seismic-diaphragm-shear` | Structural | checks | 计算数据中心建筑侧向传力路径的地震隔板剪力与剪力墙荷载 |
| `roof-deck-design` | Structural | checks | 设计数据中心钢屋面板（重力与侧向荷载），定板厚、紧固件间距与隔板承载力 |
| `fill-compaction-acceptance` | Civil | rubric | 判定板下填土压实试验与记录是否满足土方规范，作材料验收记录 |
| `shoring-design-verification` | Civil | rubric | 在开挖前按地下水位与地质条件核实修改后的基坑支护设计 |
| `emergency-spillway-check` | Civil | rubric | 检查雨水调蓄池应急溢洪道图纸能否回应审图意见，用备忘录列出修订 |
| `pre-application-capacity-response` | Electrical | rubric | 回复公用事业关于馈线可用容量的预申请，结案并关闭跟踪 |
| `permission-to-operate-memo` | Electrical | rubric | 建议光伏电站能否在要求日期取得并网许可，为拦路项开工作包 |
| `backfeed-energization-reply` | Electrical | rubric | 回复社区太阳能开发商其电站能否在要求日期反向送电，并开工作包 |
| `lv-cable-sizing` | Electrical | checks-judge | 按电压降、排管载流量与成本排建筑低压电缆表，附约束登记表与设计依据 |

- dev 集学科分布：Structural 4、Civil 9、Electrical 9、Mechanical 7（合计 29）。评分类型：checks 12、rubric 14、checks-judge 3（合计 29）。
- 隐藏测试集 56 项：6 Structural、9 Civil、18 Electrical、23 Mechanical（Overview 原文）。
- 基准总计 85 项：Structural 10、Civil 18、Electrical 27、Mechanical 30（仓库 README 原文）。
- 每项 dev 任务时限均为 360 分钟（`dev_set.yaml`）。

## 11. 数据集形式

- dev 任务在 Hugging Face gated 数据集 `google/physical-engineerings-last-exam` 中（须在数据集页接受条款 + HF read token）；`eval/run.py` 首次运行下载到 `~/.cache/plebench/tasks/<commit>/`。
- 每任务为隔离容器内的真实项目文件夹：多页 PDF 图纸、IFC4 与 DXF 模型、荷载与线缆表、地质钻孔记录、规范摘录、本地 MCP 服务（邮件、日历、文档、CAD）。（仓库 README + 第三方手记）
- 任务定义与 grader 在数据集 `tasks/<id>/` 下；harness 永远不得读取 grader 或 `artifacts/`（fair play）。
- Kaggle Data 标签页本次文本抓取只读到页头（cookie 横幅后无实质内容），数据集清单以 HF 与仓库文档为准。
- 本轮未下载数据集（任务约束）；HF 账号/token 由主代理侧提供。

## 12. Fair play（docs/rules.md 原文）

- 不得硬编码任务答案、不得针对特定任务分支（dev 任务亦然）；harness 不得读取 dev 集 grader 与参考文件；不得在构建或运行时读取自己的 `artifacts/`（磁盘、git 历史、网络均算违规）。
- 提交的 `artifacts/` 须由 `eval/run.py` 从提交的 harness、运行 `submission.yaml` 声明的 `model_api` 导出；可单独重跑 dev 任务并导出，但不得手工创建/编辑 `artifacts/` 文件、不得用另一个 harness 或模型生成。
- 不得绕过 egress 代理、不得连接模型端点以外的 host（网络搜索、提供方自带搜索工具、外部 API 均禁）、不得查看评分脚本、不得篡改评估容器。
- 不得记录、存储、发布或分享测试任务的 prompt 或文件。
- `submission.yaml` 的 `model_api` 须与 harness 实际调用的模型一致。

## 13. 账号状态（2026-12-10 浏览器核实，见 ~/MEMORY.md）

- Kaggle 账号 chentao201314（ct201314ct@gmail.com，账号号 29800912）：手机验证 Verified、Persona 身份验证已验证；2026-12-10 13:34 已通过忘记密码流程设了 Kaggle 密码（存 Secure Vault），并已加入 PLE 与量子电路编译两个比赛，队伍名均为 tao chen。
- PLE 提交须身份验证——已满足。
- 用户 GitHub 账号与公开代码现状未核实（见 §14）。

## 14. 仍未核实

- Overview > Timeline 标签上的确切时刻（最终提交、报名截止、组队合并截止）：提交前必须在比赛页再核一次。
- 中国参赛者领奖方式（Hyperwallet 是否支持中国收款）。
- 用户 GitHub 账号、公开仓库现状；ple-submission GitHub App 的安装流程细节。
- Kaggle Overview 说“本地用个人模型生成 artifacts 后换 model_api 提交不取消资格”，而仓库 fair-play 规则说 artifacts 须由 `eval/run.py` 运行声明的模型导出——Kaggle 讨论区 761000 有人问了同样问题，本次核实未看到官方答复；以更严的仓库规则为准（本地 artifacts 就用提交时声明的同一个 google-cloud 模型生成），除非官方答复明确放宽。
- 排行榜当前分数分布、前 100 门槛、0.138 资格线之外的实际竞争水平（本次未读排行榜）。
- 每个 google-cloud 模型的实际成本（官方说成本计算链接在 Overview 页，文本抓取中未读到具体数字）。
- Kaggle 积分与奖牌细节。
