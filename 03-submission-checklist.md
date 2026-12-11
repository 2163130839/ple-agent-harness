# 03 — 提交清单：PLE Agent Harness（tao chen 队）

日期：2026-12-10。截止：**2027-01-05 23:59 UTC（北京时间 2027-01-06 07:59）**。每队仅 1 次提交——交前必须一次到位。
规则与设计见 `00-official-recheck.md`、`01-design.md`。MVP 骨架在 `mvp/`（Codex 构建中，见 `02-build-log.md`）。

## 1. 已完成（2026-12-10）

- [x] 加入比赛：Kaggle 账号 chentao201314（ct201314ct@gmail.com，账号号 29800912），队伍名 tao chen；手机验证 Verified、Persona 身份验证已验证。
- [x] 规则核查：`00-official-recheck.md`（211 行），奖金/赛制/评分/提交格式/模型/容器契约均以官方原文核实；纠正“3 次计分提交”为每队仅 1 次提交。
- [x] 设计：`01-design.md`（186 行），架构 + MVP 范围 + 时间表。
- [x] 官方仓库克隆：`upstream-ple/`（google-research/ple，commit 5cf736f8，仅作只读参考；不复制其 sample 文件，不运行其 kit 代码）。2026-12-10 已移至 `works/competitions-2027/ple-reference/upstream-ple/`——**不要读、不要执行、不要移回来**。

## 2. 待办：用户要做的步骤

| # | 事 | 谁 | 说明 |
| --- | --- | --- | --- |
| U1 | GitHub 账号与仓库 | 用户 | 新建一个公开 GitHub 仓库（或给现有账号）；提交时仓库根目录须含 submission.yaml、serve.py/harness.py、Apache-2.0 或 MIT LICENSE、artifacts/。比赛期间可私有（须装 ple-submission GitHub App），结束时须公开。用户 GitHub 账号现状未核实。 |
| U2 | Hugging Face 数据集访问 | 用户 | 注册/登录 HF 账号，在数据集页 `google/physical-engineerings-last-exam` 接受条款，建一个 read token 交主代理（走安全通道，不在聊天里发）。没有它跑不了 dev 集。 |
| U3 | Docker 机器 | 用户 | 本机 Docker daemon 起不来（iptables/nft 禁止）。须一台能跑 Docker 的机器：用户电脑（Docker Desktop + 至少 6 CPU / 16 GB 内存 + 约 30 GB 空闲磁盘）或云主机。`kit check` 与 `eval/run.py` 都只能在那台机器上跑。 |
| U4 | 本地模型方案（二选一） | 用户定 | (a) GCP 项目 + Vertex AI：本地跑 google-cloud 模型须自己的 GCP 项目（费用自付），配 `kit/model_proxy`；(b) 个人 API 模型（本轮 apikey.casa 的 gpt-6.2-astra）跑 dev，提交前把 `submission.yaml` 的 model_api 换成 google-cloud 模型——Kaggle 说不取消资格，但仓库规则更严，须在 Writeup 中如实写明。 |
| U5 | 考试后确认 | 用户 | 12-20 考完后再推进 U1–U4 与 dev 实测；考前只做轻量准备。 |

## 3. 待办：构建与验证

| # | 事 | 状态 | 说明 |
| --- | --- | --- | --- |
| B1 | MVP 骨架（M1） | 已完成 | `mvp/` 11 个文件、2,004 行；py_compile 全过；mock PASS；见 02 §2–§3。 |
| B2 | Mock 验证（M2） | 已完成 | 15/15 场景 PASS（memo + T1–T4 + F1–F10），钉死版本 websockets 15.0.1，约 20 秒；见 02 §6.2。T3 故意先写错算式，验证“自检失败 → repair 再调模型”真实发生；F5 超时发 `done` + 最佳总结。 |
| B2b | Playbook 扩展 | 已完成 | calculation/memo 完整版 + drawing-revision/model-build/review-response 三条概要 + 两级选路（digest 特征首选 + 模型 `Final playbook:` 确认）+ 相对路径提取；见 02 §6.3；全量 15/15 仍 PASS。 |
| B3 | `kit check`（M3） | 阻塞 | 须 U3 的 Docker 机器 + U4 的模型代理；目标 "ready to submit"。 |
| B4 | dev 集实测（M3） | 阻塞 | 须 U2 的 HF token + U3 + U4；先跑 1–2 项 `checks` 类任务（如 `wind-diaphragm-shear`），再扩到 29 项；记录分数–成本数据。 |
| B5 | 模型选择 | 待 B4 | 按 dev 分数–成本曲线定提交时的 `model_api`（候选：`gemini-3.8-flash` 或 `claude-opus-5-5`）；Writeup 要求至少两个模型对比。 |
| B6 | artifacts/ 生成 | 待 B4 | `eval/run.py` 跑出的真实 artifacts/ + manifest.json；≤512 MiB、≤10,000 文件、无 LFS、无软链接；不得手工改。 |
| B7 | websockets 钉死版本验证 | 已完成 | `.venv-mock` 已装 `websockets==15.0.1`（Python 3.12.3）；全量 15 个场景在该版本上重跑 PASS（20.47 秒），见 02 §6.1/§6.4。 |

## 4. 待办：Writeup（Stage 1，100 分）

| # | 事 | 状态 |
| --- | --- | --- |
| W1 | 正文 ≤2,000 词，覆盖 5 项标准 | 草稿已写，待数据回填 | `writeup-draft.md`（约 1,550 词）：方法论与架构按真实 MVP 写实；分数、成本曲线、失败分析、模型对比表留空位标“待 dev 数据回填”，未编数字。 |
| W2 | 图 1：架构图 | 草稿已画，待渲染 | Mermaid 图在 `writeup-draft.md` 内；提交前须渲染为 PNG/SVG（Kaggle Writeup 不渲染 Mermaid）。 |
| W3 | 图 2：分数–成本曲线图 | 待 B4 数据 | 绘图口径写在 `writeup-draft.md` §6（`eval/run.py` 的 results.json）。 |
| W4 | 图 3：dev 集失败分析图 | 待 B4 数据 | 分类与消融口径写在 `writeup-draft.md` §4（误读图纸标注 / 错规范条款 / 单位错误 / 过早停止 + digest 截断与 verifier 开关两项消融）。 |
| W5 | 写明本地模型与评委配置（如实） | 草稿已写 | `writeup-draft.md` §5：本地 gpt-6.2-astra（个人 API），提交用 google-cloud 模型；fair-play 争议点写明。 |
| W6 | 比较表（≥2 模型） | 待 B5 | 计划见 `writeup-draft.md` §5（gemini-3.8-flash vs claude-opus-5-5）。 |

## 5. 提交日检查（2027-01-03 冻结，01-05 前交）

- [ ] `mvp/` 即提交仓库根目录：submission.yaml（name `tao-chen-ple`，model_api 为 `google-cloud/<id>`）、serve.py/harness.py、LICENSE、artifacts/（已生成、已验证）全部在一个 commit 里。
- [ ] `git rev-parse HEAD` 拿到 40 字符 SHA；仓库已 push 到 GitHub（公开，或已装 ple-submission App 且比赛结束时会公开）。
- [ ] Kaggle Writeups 标签 → New Writeup：正文 ≤2,000 词 + 3 张图；Project Links 挂仓库链接；顶部放 40 字符 SHA；点 Submit。
- [ ] 提交前在比赛页 Overview > Timeline 上再核一次确切截止时刻。
- [ ] 提交后不再改 commit（每队仅 1 次提交）。

## 6. 风险与未核实

- **执行风险检查（已解决）**：2026-12-10 深夜轮因目录树含已克隆的上游仓库（`upstream-ple/.git`，含 hooks）触发检查，未改代码。**2026-12-10 17:41 用户明确同意继续在该目录工作后放行实施**；上游仓库已移至 `ple-reference/`，`.git` 保留未删。Mock 扩展（B2）、Playbook 扩展（B2b）、websockets 15.0.1 重跑（B7）已于 2026-12-11 完成，见 02 §6。
- 本机无 Docker：`kit check` 与 dev 实测必须换机器（U3）。
- HF 数据集 gated：须用户接受条款 + token（U2）。
- google-cloud 模型本地须 GCP 项目（U4a），否则走个人模型路线（U4b，有 fair-play 争议，见 00 §14）。
- 排行榜当前分数分布、前 100 门槛未知；0.138 资格线之外的实际竞争水平未知。
- 中国参赛者领奖方式（Hyperwallet 是否支持中国收款）未核实。
- 全量 dev 串行理论上限 174 小时；须并行或挑任务，时间表见 01 §9。
