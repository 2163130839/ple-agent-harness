# 04 — 加固计划：Mock 扩展 + Playbook 扩展 + websockets 钉死版本验证

日期：2026-12-10（深夜轮）。状态：**计划已写完，代码未改、测试未跑**——原因见 §1。按本文件逐项实施即可，不需要再设计。

## 1. 本轮为什么只写计划（执行风险检查）

- 本轮一次 `exec` 的目录清单触发了执行风险检查：该目录树含已克隆的上游仓库（`upstream-ple/.git`，含 hooks）与既有 `.git`，系统判定其内容可在常规处理中执行代码。
- 因此本轮**没有**改 `mvp/` 下任何 `.py` 文件、**没有**跑任何测试、**没有** `pip install`、**没有**在该目录跑 git、**没有**对该目录调 Codex。所有结论来自纯文本阅读（`muse.read`）+ 官方 changelog 的公开资料。
- 继续实施须主代理确认（或用户放行）后，按 §6 的清单在该目录恢复执行；实施时仍遵守：不复制上游 sample、不读 grader、不碰 Docker（Docker 仍须换机器，见 03 清单 U3）。

## 2. Mock 扩展：新增场景（全部在 `mvp/tests/mock_evaluator.py` 内实现）

### 2.1 设计原则

- 每个场景 = 一个独立的 fake-evaluator 运行（独立临时 workdir + 独立 fake-model 脚本 + 独立断言），不要把多场景塞进一个 `_run_test`。
- Fake-model 一律是“按调用序号返回固定帧”的脚本模型（与现有 `FakeModelHandler` 同构），不要接真实模型。
- 场景用的任务 instruction 必须是**简化版仿真任务**（形状照抄 dev 集任务，数值与文件均为自编），绝不使用真实 dev 任务内容（本轮无数据集，也不得硬编码真实任务答案）。
- 每个场景跑完打印 `PASS <场景名>` / `FAIL <场景名> <原因>`，汇总退出码非 0 即失败。

### 2.2 四类学科场景（T1–T4）

**T1 — structural / calculation：`wind-diaphragm-shear-lite`**
- Fixture：`loads.csv`（两行风压表：墙面风压 1.2 kPa、屋面风压 0.9 kPa，含单位）；`roof-plan.txt`（隔板长 60 m、宽 30 m，剪力墙两道）。
- Instruction（仿真，自编）：“Calculate the roof diaphragm shear and the shear-wall loads for the single-storey hall. Write the calculation book to /app/calculation.md and the result table to /app/results.csv. Use the wind pressures in loads.csv. Do not exceed the allowable diaphragm shear of 15 kN/m.”
- Fake-model 调用序列（5 次）：① exec 写算式脚本并运行（`python3 calc.py`，输出剪力值）；② write_file `/app/calculation.md`（含算式 `60 * 1.2 = 72` 一类显式二元算式）；③ write_file `/app/results.csv`；④ exec 读回文件确认；⑤ finish 文本。
- 断言：`done` 收到；两交付物存在且非空；`calculation.md` 含复算通过的算式；`final_message` 含两路径；**不触发 repair 轮**（模型调用总数 = 5，不多于 5）。

**T2 — civil / memo：`footing-settlement-lite`**
- Fixture：`borehole-log.csv`（黏土层厚 4 m、压缩指数 0.35）；`settlement-table.txt`（三级荷载下沉降 12/25/41 mm）。
- Instruction（仿真，自编）：“Verify the long-term settlement of the pad footing on clay and issue a verification memo to /app/memo.md. State whether the predicted 41 mm settlement is within the 50 mm limit.”
- Fake-model 调用序列（3 次）：① exec `ls -la`；② write_file `/app/memo.md`（结论先行：41 mm < 50 mm 限值，附依据）；③ finish。
- 断言：`done`；`memo.md` 非空且含 `41 mm` 与 `50 mm`；约束重读通过（上限类约束 `50 mm` 被数值比对覆盖）。

**T3 — electrical / calculation + repair 分支：`lv-cable-sizing-lite`**
- Fixture：`cable-table.csv`（3 回路：电流 120/180/240 A，长度 45/60/80 m，电压降限值 3%）。
- Instruction（仿真，自编）：“Size the LV cables and write the cable schedule to /app/cable-schedule.csv and the design basis to /app/basis.md. Voltage drop must not exceed 3%.”
- Fake-model 调用序列（故意先错后修）：① exec 算电压降脚本；② write_file `/app/basis.md`（**故意写错一个算式**，如 `240 * 0.05 = 13`，让独立复算 FAIL）；③ write_file `/app/cable-schedule.csv`；④ finish 文本（第一次 verify 应 FAIL，触发 repair）；⑤ repair 轮：exec 重算；⑥ write_file 修正后的 `/app/basis.md`（算式改为正确值）；⑦ finish。
- 断言：**repair 轮确实发生**（模型调用总数 > 4）；最终 `done`；最终复算 PASS；`basis.md` 最终版含正确算式。

**T4 — mechanical / memo + PDF 分支：`heat-rejection-lite`**
- Fixture：`lcc-table.csv`（两方案 20 年全生命周期成本：A 1,240,000 美元、B 1,180,000 美元）；`existing-plant.pdf`（**故意放一个最小合法 PDF**，内容为纯文本页，`pdftotext` 在本机 mock 环境无该工具时走 note 分支）。
- Instruction（仿真，自编）：“Prepare a life-cycle-cost memo recommending one heat-rejection retrofit option. Write the memo to /app/lcc-memo.md.”
- Fake-model 调用序列（3 次）：① exec `ls`；② write_file `/app/lcc-memo.md`（推荐 B，附两方案成本）；③ finish。
- 断言：`done`；`lcc-memo.md` 非空；`digest.md` 中 PDF 一节出现（提取成功则有文本，无 `pdftotext` 则有明确 note，二者必居其一）。

### 2.3 故障注入场景（F1–F10）

**F1 — 模型 500 重试后恢复。** Fake-model 前 2 次调用返回 HTTP 500，第 3 次返回正常工具调用。断言：最终 `done`；模型总调用次数 = 3 次“逻辑调用”（重试不计为新逻辑调用）；`ModelError` 未抛出。
**F2 — 模型 400 不重试。** Fake-model 始终返回 HTTP 400。断言：harness 发 `error`（不是 `done`）；模型只尝试 1 次（无重试）；退出码非 0 的路径不崩溃（进程正常结束）。
**F3 — digest 阶段 cancel。** Evaluator 在发 task 后 0.5 秒发 `cancel`（fake-model 极慢）。断言：10 秒内收到 `done`；`final_message` 含当前最好总结（未写交付物时应诚实说明）；进程退出 0。
**F4 — verify/repair 阶段 cancel。** T3 场景的 repair 轮进行中发 `cancel`。断言：10 秒内收到 `done`；已写出的交付物仍在 workdir 中（可评分状态）。
**F5 — agent 超时。** `agent_timeout_sec=8`，fake-model 每次调用 sleep 20 秒。断言：harness 在预算 80%（约 6.4 秒）处收尾，`done` 带最好总结；不出现 evaluator 侧超时杀死（即 harness 自己先收尾）。
**F6 — 8 并发上限（协议单元测试，不走 agent 循环）。** 直接对 `TaskClient` 发 8 个并发 `exec`（`asyncio.gather`），再发第 9 个。断言：8 个全部完成；第 9 个在其中一个完成后才执行（用 fake-evaluator 的接收时间戳证明，不靠推测）。注：agent 循环本身每轮只发 1 个工具调用，触发不了并发上限，所以必须单独测 `protocol.py`。
**F7 — 超大写帧拒绝。** 直接调 `client.write_file` 写 >10 MB 内容。断言：发送前抛 `ProtocolError`，且 evaluator 侧**没收到**该帧（计数为 0）。
**F8 — NUL 字节帧拒绝。** 构造含 `\x00` 的 exec 命令。断言：发送前抛 `ProtocolError`。
**F9 — MCP http 全流程。** 本地起一个 Streamable HTTP 假 MCP 服务（`initialize` → `notifications/initialized` → `tools/list` → `tools/call`，返回固定 `Mcp-Session-Id`，第二次请求须带回该 id）；task 消息带 `mcp_servers=[{"name":"apps","url":"http://127.0.0.1:<port>/mcp/"}]`；fake-model 发一次 `http` 工具调用。断言：`result.ok`；`Mcp-Session-Id` 被复用（假服务记录到 2 次带同一 id 的请求）；`http` 的 URL 校验拒绝非 MCP 域名（另测一次非法 URL，断言 `ProtocolError`）。
**F10 — digest 边界。** 三个小 case（可并进一个场景跑三次 digest）：① 空 workdir（digest 含“no files found”，不崩）；② 250 KB 的 CSV（超 `TABLE_TEXT_LIMIT` 200 KB：清单里有，**不全文抄入**）；③ 带多图层的 DXF（含 3 个图层、2 个块、每层 ≥1 个标签）。断言：三者输出与预期一致。

### 2.4 实施后 mock 覆盖对照表

| 场景 | 覆盖分支 | 原有覆盖 |
| --- | --- | --- |
| T1 | calculation playbook 全流程、数值复算 PASS | 无 |
| T2 | memo playbook、civil 学科形状、上限约束数值比对 | memo happy path（已有） |
| T3 | **自检失败 → repair 再调模型**（真实修复，不是注释） | repair 分支仅在 mock 首次失败时“顺带”触发过一次 |
| T4 | memo + PDF 分支（提取成功 / note） | 无 |
| F1 | HTTP 500 重试后恢复 | 500 重试 5 次后报 ModelError（失败路径已有） |
| F2 | HTTP 400 不重试、发 error | 无 |
| F3/F4 | cancel（digest 期 / verify 期） | cancel 仅测过 act 期 |
| F5 | agent 超时自收尾 | 无 |
| F6 | 8 并发、9 排队 | 无 |
| F7/F8 | 帧 schema 自检（超大、NUL） | 无（只测过正常帧） |
| F9 | MCP http 全流程 + URL 校验 | http 仅有桩，未跑通 |
| F10 | digest 边界（空、超大表、DXF） | digest 只测过常规 case |

实施后 mock 场景数：现有 1 个 → **14 个**（T1–T4 + F1–F10）。每个场景独立进程跑（避免 fake-model 的 `calls` 计数器跨场景污染——现有 `FakeModelHandler.calls` 是类变量，拆场景时必须每场景重置）。

## 3. Playbook 扩展（写进 `harness.py` 的 `_select_playbook` / `_plan` / `SYSTEM_PROMPT`）

### 3.1 `calculation`（数值验算任务，如风/地震隔板剪力、电缆选型、沉降核实）

- 选路信号（除现有关键词外）：digest 含荷载/算量类表格（`.csv` 表头含 load/pressure/current/voltage/settle 等）或 instruction 含“calculate/compute/size/check”+ 数值。
- 执行步骤（写进给模型的 playbook 提示词）：
  1. 从 digest 的数值清单里逐条抄出本任务要用的输入值（值 + 单位 + 来源文件），**不抄“典型值”**；缺失输入时在交付物中明写“未提供”，不编。
  2. 写计算脚本（`calc.py`，显式公式、显式单位换算、输入值逐行注释来源），容器内执行，结果写 `/app/results.csv`（列：quantity, value, unit, source）。
  3. 写计算书 `/app/calculation.md`：输入表 → 公式 → 逐项算式（显式二元算式 `a op b = c`，供独立复算脚本抓取）→ 结论 → 约束对照表（每条硬约束 PASS/FAIL + 数值）。
  4. 自检：独立复算脚本重算全部显式算式；约束逐条数值比对；文件非空。
- 交付物模板（`calculation.md` 骨架，模型按此填）：`# Calculation book` / `## Inputs`（表）/ `## Method`（公式）/ `## Calculations`（逐项算式）/ `## Results`（表）/ `## Constraint check`（表）/ `## Notes`（未提供项、假设）。

### 3.2 `memo`（文档交付任务，如验证备忘录、审查回复、许可建议）

- 选路信号：instruction 含 memo/memorandum/verify/issue/review；digest 无数值计算主导的表格。
- 执行步骤：
  1. 结论先行：先定一句话结论（满足/不满足 + 关键数值），再列依据。
  2. 依据逐条溯源：每个结论后标注来源（digest 文件名 + 行/表名），不写无来源的断言。
  3. 交付物 `/app/memo.md`（或 instruction 指定路径）：`To/From/Date/Subject` 头 → `Conclusion` → `Basis`（逐条依据 + 数值）→ `Attachments`（清单）→ `Open items`（未完成项诚实说明）。
  4. 自检：结论数值与 digest 数值逐项比对；附件清单中的文件均存在；文件非空。
- 注意：memo 类任务常为 rubric 评分（LLM 评委读 `final_message` + 文件），`final_message` 必须复述结论与路径，不能只写“已完成”。

### 3.3 其余三条（概要，先按骨架跑，dev 实测后再扩）

- `drawing-revision`：改图说明 + 意见处理表（每条批注：原文 → 处理 → 图纸位置）+ 图纸目录；自检：意见逐条有处理结果、目录文件均存在。
- `model-build`：构件清单 + 几何生成脚本 + 碰撞自查（先只做清单与脚本，IFC 写模型待 M3 的 ifcopenshell 方案）；自检：构件数 >0、清单与脚本输出一致。
- `review-response`：逐项核对表（审查意见 → 回复 → 证据路径）+ 结论 + 待办；自检：无未回复意见、证据路径均存在。

### 3.4 选路升级（与 playbook 扩展一起做）

- 现状：只按关键词计数，零命中默认 `memo`。
- 改为两级：① 关键词 + digest 特征（有 `.dxf`/`.ifc` → drawing-revision/model-build 方向；有荷载/算量表 + 计算动词 → calculation；有审查/批注类文件 → review-response）；② 把初选结果写进给模型的提示词，由模型确认或纠正（模型确认的 playbook 记入 log）。选路错误本身也要可追踪：`send_log` 记录初选与终选。

## 4. websockets 钉死版本问题（15.0.1 vs 本地 17.4）

### 4.1 结论（按官方 changelog 查到，非实测）

- `requirements.txt` 钉死 `websockets==15.0.1`（2025-02-16 发布，支持 Python ≥3.9）；本地 mock 跑的是 17.4（2026-10-30 发布，要求 Python ≥3.11）。本机 Python 3.12、提交容器 Python 3.12，两版本都满足。
- **本项目用到的 API 在两个版本下相同**（`websockets.serve(handler, host, port, max_size=..., ping_interval=None)` 单参数 handler；`websockets.connect(uri, open_timeout=..., proxy=None)`；`send` / `recv` / `async for` 迭代）。自 14.0 起顶层 `websockets.serve` / `websockets.connect` 就是新 asyncio 实现的别名，15.0/16.0/17.0 的 changelog 里没有改动这几个调用签名的条目。
- **版本间真实差异点（与本项目有关）**：
  1. **15.0 起客户端自动用环境代理**（SOCKS/HTTP）：`connect()` 默认读 `HTTP_PROXY` 等环境变量。Mock 里已传 `proxy=None`（`tests/mock_evaluator.py`），所以本地 mock 不受影响；但 `serve.py` 不涉及客户端，无此问题。注意：提交容器内若存在代理环境变量，模型客户端是 `urllib`（不是 websockets），不受这条影响。
  2. **16.0 起 `max_size` 可分别设消息/分片上限**：传单个 int 仍合法，行为与 15.0 一致；本项目传 `16 MiB` 单值，无需改。
  3. **17.0 起若干布尔参数改为仅关键字**：本项目 `ping_interval=None`、`max_size` 均为关键字传参，无影响；17.0 还删了 9.0 弃用的旧模块别名——本项目没用那些别名。
  4. **17.4 安全修复：`recv` 拒绝拆成 >4096 帧的分片消息**：本项目帧 ≤16 MiB 且不主动分片，正常流量不受影响；极端情况下对方发超多分片会触发关闭——这是 17.4 更严，不是 15.0.1 的行为，**反向说明在 17.4 上跑通不等于在 15.0.1 上跑通**。
  5. **16.0 修了 `recv()` 偶发返回 `bytearray` 的 bug**：15.0.1 可能存在该边缘行为；本项目 `protocol.py` 的 `_read_replies` 对收到的消息直接 `json.loads`——`json.loads` 接受 `bytes`/`bytearray` 均可，无影响。
- **因此：changelog 层面兼容，但“按钉死版本测过”仍未成立。** Mock 必须在 15.0.1 上重跑一次才能把这句话写进日志。

### 4.2 待执行的验证步骤（§6 清单里）

1. 在 `.venv-mock` 里装 `websockets==15.0.1`（`pip install websockets==15.0.1`，不要动系统 Python 的 17.4）。
2. 依次跑：`python3 -m py_compile` 全部 `.py`；`python3 tests/mock_evaluator.py`（扩展后的 14 个场景）。
3. 在 `02-build-log.md` 记实测版本号（`pip show websockets` 输出）与 14 个场景的 PASS/FAIL。
4. 若 15.0.1 下任何场景失败：先判断是版本差异还是场景本身问题，修场景或记差异，**不要悄悄放宽 requirements.txt**；改 pin 须主代理定。

## 5. 读代码发现的其他加固项（未验证，实施时逐项确认）

以下均来自本轮纯文本阅读，未跑测试，实施时须逐项验证后才能写进日志为“已修复/已确认”：

1. **Verify 无 deadline 守卫**：`run_session` 的 deadline 是 `agent_timeout_sec` 的 80%；`_act` 循环内会停，但 `_verify` 与 repair 后的第二次 `_verify` 没有时间守卫。接近 deadline 时一次慢 verify 可能吃掉收尾时间，导致错过 cancel 后 10 秒发 `done` 的窗口。加固：verify 前算剩余时间，<60 秒则跳过 repair、直接用当前最好结果发 `done`；`_verify` 内每次 `exec` 前也检查剩余时间。
2. **模型流式读取无超时守卫**：`model_client.py` 的 `_stream_once` 只把 `timeout_sec` 传给 `opener.open`，建连后的逐行读取没有时间上限；对方慢速 drip 时单次调用可能拖过 deadline。加固：读循环里每收到一个 chunk 检查一次 `time.monotonic()`，超 deadline 即抛 `ModelStreamError`（走已有重试/丢弃逻辑）。
3. **Digest 的 IFC 只有清单、无普查**：`digest.py` 对 `.ifc` 只列路径与大小，不像 DXF 那样做实体普查。dev 集里 IFC 模型任务不少（`data-hall-mep-routing`、`data-center-site-model`）。加固（stdlib only）：用正则扫 IFC STEP 文本，按实体类型计数（如 `IFCWALL`、`IFCPIPESEGMENT`、`IFCCABLECARRIERSEGMENT` 等）+ 抽属性（`Name`、`OverallHeight` 等），写进 digest；大文件（>10 MB）只做流式计数，不全文读入。
4. **交付物路径提取只认绝对路径**：`_plan` 的正则只抓 `/.../file.ext` 形绝对路径；instruction 里写相对路径（如 `calculation.md`、`out/report.pdf`）时抓不到，会回落到按 playbook 猜默认名。加固：再补一条相对路径模式（带扩展名的 `xxx/yyy.ext` 与裸 `xxx.ext`，排除 URL 与已抓到的绝对路径），并用 `workdir` 拼接成绝对路径。
5. **`max_tokens` 写死 32000**：`model_client.py` 每次调用都传 `max_tokens: 32000`。Claude Opus 5.5 建议值正是 32000，没问题；但 Gemini 4 Argon 上限 65536、flash 类模型可能另有默认值。加固：把 `max_tokens` 做成环境变量（默认 32000），dev 实测时按模型调。
6. **`stream_options: {"include_usage": True}` 的兼容性**：部分 OpenAI 兼容网关不支持该字段，会 400。加固：400 时若错误信息指向 `stream_options`，去掉该字段重试一次（仅此一种 400 可重试的例外，其余 400 仍不重试），并记 log。
7. **Digest 大表截断无提示**：≥200 KB 的文本/表格文件只列清单、不抄全文，digest 里没有明确标注“该表未全文抄入”。模型可能误以为表已读完。加固：在 digest 对应文件下加一行提示（行数、大小、未全文抄入原因），并建议模型用 `exec`（如 `head`/`awk`）按需点读。
8. **Cancel 后 `usage` 帧可能丢失**：`_await_model_or_cancel` 在 cancel 时直接取消模型任务；`complete()` 里的 usage 回调在取消后不执行。影响小（用量少记一次），但 Writeup 的成本曲线依赖 usage 全。加固：cancel 路径上若已有部分 usage，仍尝试发一帧 `usage`（best-effort，失败忽略）。

## 6. 实施清单（主代理确认后，按顺序做）

1. 确认执行风险检查放行（或用户明确同意继续在该目录工作）。
2. 按 §2 改 `tests/mock_evaluator.py`：拆场景、每场景独立 fake-model 与断言、汇总退出码。先跑原有 1 个场景确认基线仍 PASS，再逐个加 T1–T4、F1–F10。
3. 按 §3 改 `harness.py`：calculation/memo 完整 playbook、其余三条概要、两级选路 + log。
4. 按 §5 逐项处理 8 个加固项（能修的修，修不了的写清原因与替代方案）。
5. 按 §4.2 在 `.venv-mock` 装 `websockets==15.0.1`，全量重跑 14 个场景 + `py_compile`，记录实测版本号。
6. 更新 `02-build-log.md`（每项结果 + 实测数据）与 `03-submission-checklist.md`（B2、W1–W4 状态），再汇报。
