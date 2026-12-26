# CanDoIt — 多智能体协作平台

启动前后端后，首页可体验 **电商客服工作台**。选择顾客 A 或 B，并点击对话下方的示例问题。
品牌商城的现行满赠门槛为 399 元，顾客 A 的 `DEMO-1001` 可查到下单时的 299 元规则及引用。
选择顾客 A，点击“DEMO-1001 那盒旅行装怎么没跟包裹一起来？”。回复会引用下单时的规则，说明仍需核实的实付金额和出库记录。点击“请人工核实赠品”，确认提交后，客服可在工单中查看这次答复引用的规则和待核实项。

- **顾客端**支持订单查询、补充信息、转人工和模拟售后申请。申请按会话和订单去重，状态随人工受理和结单更新，也可通过提问查询进度。
- **客服工作台**从顾客端右上角进入。接单时可查看订单、诉求、近期会话和规则引用。回复与结单说明会回到顾客原会话。退回待受理时可填写内部交接备注，记录已核实的事项和下一步。备注仅在有权查看该工单的客服详情中展示，按最新时间优先排列，顾客只收到退回通知。
- **工单查找**支持按诉求、订单号或工单号搜索，并组合受理状态、有交接备注、仅售后申请等条件。点击「筛选工单」后从当前客服可见的全部工单中匹配，最多展示 100 张。搜索不包含内部备注正文。筛选时会保留已打开的工单，刷新和处理后沿用已应用的条件。
- **规则知识库**支持保存和编辑草稿。预览会显示旧版截止时间及空档。离线试跑默认选草稿生效日，也可切换到失效日、演示日期或自选日期，对照现行与草稿的回复、引用版本及核对日期。失效日当天规则停止适用，历史订单仍按下单日核对。报告单独提示原本可回答、发布后需要转人工的规则空档。草稿并发编辑会提示重新打开。发布后可在规则目录跳转同一适用范围的上一版或下一版。
- **客服质检**按当前发布的规则执行模拟回归用例，可查看最近十次评估。选择一次评估后可以下载 Markdown 报告，保留规则目录指纹、判定口径和逐轮证据。

发布前可点击“试跑全部关键日期”，一次检查新旧规则交接、生效和到期。点击日期可核对具体回复，并下载 Markdown 报告。发布时可填写说明，版本记录会保留模拟客服编号和发布时间。完成全部关键日期试跑后直接发布，系统会核验并归档结果。草稿或规则目录有更新时需重新试跑。从历史版本仍可下载发布时归档的报告。

发布记录可指定核对日期，按状态或关键词筛选。打开“比对版本”可选同一范围内的任意另一版，查看生效区间和逐行正文差异。要重新采用旧版措辞，可点击“用此版本正文起草”，基于同范围最新版本选择新的生效日期，随后走原有预览和发布流程。

复用旧版正文时，草稿和发布记录会保存来源，可以点击版本号查看原文。如果其他客服先发布了同范围的新规则，重新打开草稿即可对照最新正文和建议日期。确认“以最新版本为基准”后，若生效日需要顺延，原有效时长会保留。草稿随后可以继续编辑或重新试跑。

政策草稿列表默认显示待处理，可按状态、标题、编号或正文查找。暂不使用的草稿可以归档，之后从“已归档”恢复并重新试跑。如果保存新草稿时未收到回执，在同一编辑页面保持内容不变并重试，已保存的请求会打开原草稿。

打开草稿后可查看“操作记录”。新建、编辑、调整基准、归档、恢复和发布会记录模拟客服编号、时间及保存时的内容。展开一条记录可对照当前草稿的正文、日期和状态变化。操作记录从功能启用后开始保存。

待发布草稿还可以从历史记录预览并复用正文。确认后只更新草稿正文，保留当前基准和生效日期，先前的试跑结果随之失效。新的“复用历史正文”记录可以打开来源快照。

在发布预览中打开“自定义对话试跑”，可选模拟顾客、商品和渠道，并用当前选中的试跑日期核对最多 6 轮问题。可以从规则咨询或历史订单追问示例开始。结果逐轮对照现行与草稿的答复、引用和新增转人工情况，仅使用本地规则和模拟订单。

常用问句和模拟条件可以命名保存到该草稿。更新草稿后，从已保存场景直接复测，系统会沿用保存的输入并读取当前草稿。闲置场景可归档，需要时勾选“显示已归档场景”后恢复。

可按名称或问句搜索已保存场景，并按商品、渠道及来源组合筛选。点击「加入当前结果」会按列表顺序勾选可复测的场景，最多选 12 个。切换筛选后仍可在「核对已选场景」中查看或移出已选用例。

批量复测完成后可筛出答复或引用有变化、新增转人工的场景，展开查看逐轮详情。保存记录和下载 Markdown 报告均包含整批场景。若草稿或现行规则目录在下载前更新，重新复测即可下载。

需要保留某次结果时，点击「保存批量复测记录」。在草稿的「查看历史复测」中可以回看逐轮答复、下载当时的报告，以及选择使用同一组场景的另一份记录，对照草稿答复、引用和新增转人工。草稿继续修改、发布或归档后，历史报告仍可下载。

选择「与上一次同组记录对照」可以直接找到更早的最近一次同组复测。要指定其他记录，可用「跨页查找同组记录」补充下拉列表。只有同一草稿内场景编号完全相同的批次才算同组，勾选顺序不影响匹配。

对照时，工作台按保存顺序展示较早和较晚的草稿。可组合筛选商品、渠道和变化类型（新增转人工、取消转人工、仅引用变化）。搜索框支持场景名、提问、前后答复、引用原文、规则版本、快照和片段编号。

筛选有结果时，点击「下载当前筛选结果」只导出命中的轮次。文件名以 `-filtered.md` 结尾，报告保留原对话轮次编号，并按命中范围统计转人工和引用变化。点击「下载全部差异报告」始终导出两次记录的全部变化，即使当前筛选没有结果。

草稿可复测时，点击「仅勾选当前差异场景」会用筛选命中的场景替换原勾选。确认后点击「批量复测所选场景」，按当前草稿重跑这些场景的完整对话。

从历史记录恢复整批勾选或只勾选差异场景时，若有场景已归档，工作台会先保留当前仍可用的勾选。可跳过归档场景，也可勾选要取消归档的项目，确认后按原批次顺序加入。点击「取消替换」可保留原勾选。若核对期间归档状态变化，系统会拒绝过期请求，点击「重新核对场景」后再选择。

打开与当前草稿和规则目录一致的复测记录，可以选择「作为发布附件」。草稿或目录更新后，可从历史记录恢复原批次的勾选并重新复测。发布时会再次核验快照。成功后可从该规则版本的发布记录下载附件，后续版本发布后仍可查阅。

新草稿可以展开「从发布附件复用场景」，查看并勾选同一适用范围内的历史场景。模拟日期默认保留，也可按生效日或失效日平移。新活动持续时间变长时，选「按失效日平移」可让旧活动最后有效日的问句仍在新活动最后有效日试跑。此模式要求两个版本都设有失效日，并以来源规则发布时的日期为准。预览会逐项标出前后日期，并提示这组选中场景失去了哪些边界覆盖。

同一批既要测活动开始也要测活动结束时，可将批次设为按生效日平移，再给结束相关的场景单独选「按失效日平移」。预览里也可以直接调整失去边界覆盖的单个场景。点击「所选场景恢复批次设置」可清除这些单独设置，保留勾选名单。

导入时保留顾客、商品、渠道和问句，并自动勾选其中可复测的场景。重复导入同一附件、同一场景及同一目标日期时，预览会列出将复用的已有记录。同名的其他场景会自动区分。

已归档的复用场景默认保持归档。要用于本次复测，可在日期预览中勾选对应场景的恢复选项，再执行导入。如果场景在预览后被重新归档，请重新预览确认。导入回执会提示仍保持归档的数量。

工作台和 Markdown 复测报告可查到来源版本。新导入的场景还会记录首次日期策略，平移时同时记录来源规则与导入时草稿的基准日。即使后来用另一种策略算出同一目标日期，复用的记录仍显示首次策略。早期记录按已有信息展示。

演示日期固定为 2026-11-23。适用范围、生效日期和失效日期决定规则是否用于回答。模拟数据、对话、工单、售后和规则版本保存在 `temp/customer-service.sqlite`。同一浏览器标签页可在刷新后恢复两个顾客身份及其记录。客服为独立演示身份，真实业务接入需要独立登录、权限管理和订单接口。

默认使用本地规则，可离线体验。要启用模型理解口语，在平台配置 LLM 供应商，将后端环境变量 `SUPPORT_INTENT_MODEL` 设为该供应商提供的聊天模型 ID，再启动后端。使用 Docker Compose 时可将该变量写入项目的 `.env`，然后运行 `docker compose up -d --build backend frontend`。模型只接收当前问题，并返回分类标签。发送前会替换模拟订单号、常见手机号和邮箱。订单归属、政策版本和工单仍由后端核实。模型请求超时或标签无效时使用本地规则。

客服工作台的“客服质检”使用同一批问题对照旧关键词流程和当前配置。报告保留两条路径的回复，并记录模型返回有效分类的轮数；默认离线配置下该数为 0。

### 口语场景模型开关对照

另建 24 个预先标注的模拟场景（共 27 轮），覆盖赠品漏发、下单时规则、物流、退换、多轮追问和超出服务范围的问题。这组题由开发侧编写，使用固定演示订单和规则；两组使用同一客服流程，仅改变模型开关。每轮按期望的处理分支以及题目指定的规则、订单或关键回复内容判分，一个场景的所有轮次均符合预期才计为通过。

2026-11-24 单次实测，关闭模型通过 11/24，开启硅基流动 `Qwen/Qwen2.5-7B-Instruct` 后通过 23/24。12 个场景从失败变为通过，0 个从通过变为失败。开启组有 22 轮采用模型标签，4 轮直接走规则，1 轮回退。在“开箱只有正装，搭的那一份去哪儿了”一题中，模型识别出赠品缺失，后端据此核对下单时的 299 元规则。第 23 题同时询问出仓和退换，模型将其识别为售后进度，系统仅追问订单号，漏掉了第二项诉求。

逐题查看[两组回复及判分结果](backend/tools/examples/support-ab-results.json)。配置支持该模型的 LLM 供应商后，从仓库根目录运行：

```shell
python -m backend.tools.support_ab --model Qwen/Qwen2.5-7B-Instruct --output support-ab-local.json
python -m backend.tools.support_ab --offline-only --output support-offline-local.json
```

`--offline-only` 只跑规则组，即使环境中配置了分类模型也不会调用。输出使用新文件路径，已有报告不会覆盖。

一个基于 **LangGraph 主干图**编排的多智能体协作 Web 应用。监督者 LLM 将用户请求拆解为任务依赖图，调度器将就绪任务分派给研究、分析、制图、图像、视频、代码和 PPT 等 Worker，并实时展示任务进度。

## 功能特性

- **🧠 智能计划分解** — 监督者生成执行计划，调度器校验任务依赖并并行执行就绪任务
- **🔍 联网搜索** — 研究智能体多轮搜索 + 网页抓取，获取实时数据；支持 Bing 和 Tavily API
- **📊 数据图表** — 分析师从文本中提取结构化数据，图表师渲染 matplotlib 可视化图表（支持中文）
- **🎨 文生图 / 🎬 文生视频** — 调用 AI 模型生成图像和视频
- **💻 代码生成** — 编程智能体生成代码
- **📽️ PPT 自动生成** — 从研究到幻灯片全自动流水线：规划大纲 → 并行生成各页 → 组装为动画 HTML 演示，支持导出 PPTX
- **🔌 Skill 插件系统** — 支持 Python 模块技能和标准 SKILL.md 包两种格式，放入 `backend/skills/` 即自动发现注册
- **🔗 MCP 兼容层** — 将外部 MCP (Model Context Protocol) 工具桥接为平台 Skill 代理
- **🧪 研究缓存与知识库** — 语义查询缓存（embedding 相似度匹配）+ ChromaDB 跨会话知识库
- **💬 会话管理** — 创建/切换/删除会话，进度持久化
- **📡 SSE 实时流式** — 前端实时展示智能体思考过程和生成结果
- **🖼️ PPTX 导出** — Playwright 渲染 HTML 幻灯片为高质量 PPTX 文件
- **🔒 Agent 安全层** — 执行前计划审查、高风险动作人工审批、输出脱敏、任务完成确认与哈希链审计日志
- **🔁 自我纠错** — 任务失败自动重试（瞬时故障退避重试、产出不合格回灌原因自修），目标未达成时增量重规划剩余步骤
- **🧭 多跳研究** — 检索 → 缺口分析 → 再检索，来源统一编号并要求 [n] 引用
- **🧪 代码自测** — 程序员 agent 生成的 Python 会在受限子进程中真实运行，失败则回灌 traceback 自我修复
- **🧠 跨会话记忆** — 偏好与事实自动沉淀并召回；研究结论先暂存，人工确认后才生效
- **📈 运行可观测** — 每次运行的 token 用量（按 agent 归属）、任务耗时、重试与失败率
- **🎨 明亮主题前端** — 白卡片 + slate 浅灰底 + 靛蓝强调色，代码块使用 GitHub 浅色高亮
- **🐳 Docker 部署** — 一键 `docker compose up`

## 1. 架构说明

### 1.1 总体架构

CanDoIt 采用“控制平面 + 执行平面 + 产物平面”的分层设计：

```text
┌──────────────────────────────── Frontend ────────────────────────────────┐
│ Vue 3 / Pinia                                                            │
│ Chat、PPT、图片、视频、Skill 管理、模型选择、SSE 时间线                   │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │ REST + SSE
┌───────────────────────────────▼──────────────────────────────────────────┐
│ FastAPI API Layer                                                        │
│ 请求校验、会话、模型、Skill、PPTX、研究缓存、MCP 配置、安全审查/审计      │
└───────────────────────────────┬──────────────────────────────────────────┘
                                │
┌───────────────────────────────▼──────────────────────────────────────────┐
│ Agent Control Plane                                                     │
│ Supervisor → Plan JSON → 依赖补全 → Wave 调度 → Synthesizer             │
│                   DAG 就绪队列与并发控制                                │
├──────────────────────────────────────────────────────────────────────────┤
│ Safety Plane（backend/safety）                                           │
│ 计划审查 → 动作门禁/人工审批 → 输出审查与脱敏 → 目标完成确认 → 审计链     │
└───────────────┬───────────────────┬───────────────────────┬──────────────┘
                │                   │                       │
┌───────────────▼──────┐ ┌──────────▼─────────┐ ┌──────────▼─────────────┐
│ Built-in Workers     │ │ Skill Runtime      │ │ MCP Compatibility      │
│ research / analyst   │ │ Python Skill       │ │ stdio / streamable HTTP│
│ chart / image / code │ │ SKILL.md Package   │ │ schema → arguments     │
│ PPT pipeline         │ │ LLM-as-worker      │ │ → call_tool            │
└───────────────┬──────┘ └──────────┬─────────┘ └──────────┬─────────────┘
                └───────────────────┴───────────────────────┘
                                    │
┌───────────────────────────────────▼──────────────────────────────────────┐
│ Data & Artifact Plane                                                   │
│ Redis/内存缓存、ChromaDB、sessions、图片/图表/视频、HTML、PPTX           │
└──────────────────────────────────────────────────────────────────────────┘
```

核心原则：

- **LangGraph 主干图**：`backend/agents/graph_flow.py` 定义节点与条件边（`plan` → `review_plan` → `gate` ⇄ `execute` → `verify` → `remediate`），`backend/agents/runner.py` 驱动执行。审批中断（`interrupt()`）只发生在 `gate` 节点，每次只处理一个待审批任务，因此恢复时不会重放正在执行的一波。
- **状态可恢复**：每个节点边界都由 checkpointer 持久化（默认 SQLite，`outputs/checkpoints/graph.sqlite`），进程重启后用同一 `thread_id` 即可继续。
- **长任务不绑连接**：`POST /api/runs` 立即返回 `run_id` 并派发执行，`GET /api/runs/{run_id}/events?last_id=` 断线续传；`MQ_BACKEND=celery` 时由 RabbitMQ + Celery worker 执行，默认 `inline` 无需任何 broker。
- **声明式注册**：内置 Agent 由 `agents.yaml` 描述，Skill 和 MCP Tool 最终都注册到统一的 `SkillRegistry`。
- **依赖驱动并行**。调度器用 `asyncio.FIRST_COMPLETED` 等待任务完成。上游结果通过审查后，满足依赖的下游即可启动。
- **共享状态归并**：普通结果采用列表追加语义，`skill_outputs` 采用按 Skill 名称合并语义，动态任务通过 `_add_tasks` 注入。
- **产物与服务解耦**：生成文件统一落到 `outputs/`，既供 `/outputs/` 静态访问，也作为 Docker 持久化卷。
- **安全层旁路可关**：`backend/safety/` 在四个检查点介入执行，`SAFETY_MODE=off` 时完全不介入也不记录。
- **双后端边界**：Web 后端使用 `backend.main:app`；飞书/Lark 使用独立的 `backend_lark.main:app`，两者不互相挂载路由。

### 1.2 一次请求的生命周期

1. API 将用户输入、会话历史和模型选择构造成统一 state（并分配 `run_id`）。
2. Supervisor 使用低温度模型输出结构化 Plan JSON：`step / agent / prompt / depends_on / reason`。
3. `validate_and_complete_plan()` 校验计划，并补齐必要的研究、PPT 等上下游任务。
4. **执行前审查**：丢弃引用未注册代理的步骤，按策略检查破坏性/凭据外传/注入意图；命中高风险时暂停等待人工审批。
5. `execute` 维护就绪队列，对每个任务做动作审查。遇到人工审批时，等在途任务结束并保存检查点，再由 `gate` 暂停和恢复。
6. 任务执行失败后先按策略重试。重试耗尽时阻塞依赖该产物的任务，独立分支继续执行。
7. Worker 结果先做输出审查与凭据脱敏，再合并回共享 state；PPT planner 等 Worker 还可以动态注入后续任务。
8. **目标完成确认**：核对每个步骤产出与用户明确要求的交付物是否真实存在；未完成时按预算追加补救步骤。
9. 所有任务结束后，Synthesizer 读取完整 state，生成面向用户的最终答案（未完成事项会被强制如实说明）。
10. 运行结束后抽取跨会话记忆（偏好/事实直接生效，结论待确认），并把本次运行的 token、耗时与失败情况写入运行记录。
11. 流式模式下，生命周期事件、审查结论和最终文本通过 SSE 持续推送到前端。

### 1.3 PPT 专用流水线

```text
research
   ↓
ppt_planner（大纲、主题、每页表达目标与视觉规格）
   ↓
ppt_slide × N（限流并行生成独立 section）
   ↓
ppt_assembler（统一主题、动画契约、导航、页码与进度条）
   ↓
单文件 HTML ── Playwright 截图 ── python-pptx ── PPTX
```

PPT HTML 遵循 16:9、单文件、无外部脚本依赖、逐层缓入、键盘/滚轮/触控/左右点击翻页等约束。PPTX 默认捕获动画完成后的最终帧；`keyframes` 模式可将动画过程采样成多张 PowerPoint 页面。

## 2. 本项目的 Prompt 与 Vibe 思路

### 2.1 Prompt 不是一句话，而是一套控制协议

项目将 Prompt 分为四层，每层只承担一种责任：

| 层级 | 责任 | 典型约束 |
|------|------|----------|
| Supervisor Prompt | 理解意图并规划任务 | 只输出 Plan JSON、声明依赖、选择 Agent |
| Worker Prompt | 完成单一专业任务 | 研究、分析、图表、代码、图片或单页 PPT |
| Skill Prompt | 注入可复用领域方法 | SKILL.md 指令、触发词、资源与输出格式 |
| Synthesizer Prompt | 汇总证据并面向用户表达 | 不泄漏内部状态、保留产物链接和事实边界 |

这种拆分避免一个“万能 Prompt”同时承担路由、执行和写作，降低指令冲突，也使每一层可以独立测试和替换。

### 2.2 推荐的 Vibe：像一个冷静的创意总监，也像一个可靠的工程经理

项目希望生成结果具有以下气质：

- **先理解交付物，再选择技术动作**：先判断用户要答案、研究报告、图表、PPT 还是可运行代码。
- **结构先于装饰**：先建立叙事和信息层级，再决定配色、动画与视觉风格。
- **证据和观点分离**：研究 Worker 提供来源，分析 Worker 提炼结构，Synthesizer 负责解释意义。
- **视觉有意图**：每张 PPT 只表达一个中心观点，每个图形都服务当前观点，不为了“炫”而增加组件。
- **对失败诚实但不中断体验**：搜索、视频、浏览器或模型调用失败时，保留错误信息并进入可解释的降级路径。
- **产物优先**：最终回复不仅描述“做了什么”，还应给出可打开的 HTML、图片、视频、PPTX 或代码文件。

### 2.3 一份理想的用户 Prompt

用户不需要了解 Agent 名称，只要描述目标、受众、材料、交付物与限制：

```text
请为产品评审会制作一份 8 页 PPT，受众是研发负责人。
主题是“多智能体客服系统的上线方案”，重点回答架构、风险、成本和两周实施计划。
使用暗色科技风，适合会议室投屏；关键数字需要注明来源。
同时输出可播放的 HTML 和 PPTX。
```

系统会将它转化为更细的内部任务，例如：

```json
{
  "plan": [
    {
      "step": 1,
      "agent": "research",
      "prompt": "收集多智能体客服架构、成本和风险资料",
      "depends_on": []
    },
    {
      "step": 2,
      "agent": "ppt_planner",
      "prompt": "规划面向研发负责人的 8 页评审叙事",
      "depends_on": [1]
    }
  ]
}
```

内部 Prompt 应尽量满足：明确角色、明确输入、明确输出 schema、列出硬性约束、说明失败时的 fallback；不要用大量形容词代替可验证标准。

## 3. AI 调用逻辑

### 3.1 模型适配与路由

- 模型通过 `ChatOpenAI` 连接任意 OpenAI-compatible `/v1` 接口。
- Provider 配置优先级为 `outputs/providers.yaml` → 根目录 `providers.yaml` → 旧版 `API.json`。
- 模型注册中心读取 Provider 的 `/models`，并按能力划分 chat、image、video。
- `router_model_id` 可与主对话模型分离：路由使用低温度和较小 token 预算，专业 Worker 使用各自参数。
- 图片和视频调用独立端点；视频 Provider 不支持时可降级为图片关键帧。

### 3.2 SSE 流式协议

`POST /api/chat` 和 `POST /api/generate-ppt` 使用 `text/event-stream`。服务端不是只流式输出最终文字，而是发送完整的 Agent 生命周期：

| Event | 含义 |
|-------|------|
| `phase` | 当前处于规划、执行或综合阶段 |
| `plan` | Supervisor 生成的任务计划（含被丢弃的未注册代理） |
| `agent_start` | 某个 Worker 开始执行，含任务 ID 和 PPT 页码等元数据 |
| `agent_done` | Worker 完成及结果摘要（`status=blocked` 表示被安全审查拦截） |
| `safety_review` | 一次执行审查结论：阶段、风险等级、决策与依据 |
| `approval_required` | 执行已暂停，等待人工审批（前端可直接批准/拒绝） |
| `approval_resolved` | 审批已决定，执行继续或终止 |
| `verification` | 目标完成确认结论：状态、得分、逐项核验与模型复核 |
| `remediation` | 针对未完成事项追加的补救轮次 |
| `budget_exceeded` | 触达步骤/波次/时长预算上限 |
| `heartbeat` | 长任务每 30 秒保活，避免代理或网关关闭连接 |
| `token` | Synthesizer 的增量文本 |
| `final` | 最终回复、HTML 产物列表、`run_id` 与本次安全摘要 |
| `done` | 本次流结束 |
| `error` | 可展示的错误事件 |

前端使用原生 `fetch` 读取 SSE 流，Pinia 分别维护 Agent 时间线和增量文本。Markdown 渲染采用短间隔 debounce，避免 token 高频到达时反复重排页面。

### 3.3 Function Calling / Tool Calling

项目采用分层工具调用模型，而不是把所有能力直接绑定到一个大模型：

1. **平台内部函数调用**

   Supervisor 输出结构化任务，编排器根据 `agent` 查找已注册 Worker，然后直接调用异步 Python 函数。搜索、图表、图片、视频、PPT 等属于平台可观测、可超时控制的服务调用。

2. **MCP Tool Calling**

   MCP Server 启动时执行 `list_tools`，工具的名称、描述和 JSON Schema 被转换为 Skill。执行时优先使用显式 `arguments`；没有参数时，模型根据 JSON Schema生成参数，再由 MCP Client 执行 `call_tool`。支持 `stdio` 和 `streamable_http`。

3. **Provider 原生 Function Calling 的定位**

   当前核心编排不依赖特定 Provider 的 `tool_calls` 字段，因此兼容只实现基础 Chat Completions 的服务。未来可以在单个 Worker 内使用原生 function calling，但不应绕过编排器的权限、超时、状态归并和事件追踪。

4. **结构化输出与容错**

   Supervisor、PPT planner 和 MCP 参数构造都要求 JSON 输出。解析失败时使用回退逻辑，Worker 异常会转成结构化错误。

### 3.4 并发、缓存与上下文控制

- 单次运行默认最多同时调度 8 个 DAG 任务，同一主模型最多 4 个。收到 429 或超时后，该模型的并发额度减半，最低为 1。首次尝试成功时逐个恢复名额。PPT 单页生成另有信号量限制。
- 每个 Agent 类型可配置独立超时，外层编排器再提供硬超时保护。
- 研究请求先查精确缓存，再做 embedding 相似度匹配，最后访问网络。相似度采用两段式判定：近重复直接复用，模糊区间必须由模型确认信息需求一致，确认不了按未命中处理（fail-closed）。
- 研究综合结果写入 ChromaDB，可跨会话召回。条目以问题的稳定哈希为 id、写入用 `upsert`，同一个问题重跑会覆盖旧结论而不是堆出重复行。
- 知识库检索先**过采样**（`max(top_k × 10, 50)`，上限 200）再按阈值过滤、最后截断到 `top_k`。若先按 `top_k` 取候选再过滤，排在截断线之后的好结果会被静默丢弃，表现为「库里有匹配却返回空」。
- Worker 只接收当前任务和所需共享状态，避免把全部历史无差别塞入每次模型调用。
- 研究路径抓取到的外部文本会先做注入筛查并加上不可信内容围栏，再交给模型综合。
- 安全层的 LLM 计划评审与目标完成确认各受 `SAFETY_MAX_LLM_REVIEWS` 限制，避免审查本身失控。

### 3.5 Agent 安全与执行审查（backend/safety）

Agent 安全层是编排循环的旁路守卫，不改变 Wave 调度语义：

```text
计划生成
   │
   ├─[1] 计划审查 review_plan    未知代理丢弃、破坏性/凭据/注入意图、预算检查
   │                             └─ 高风险 → 人工审批（approval_required）
   ├─[2] 动作门禁 review_action  每个任务执行前逐条判定
   │                             └─ high → 暂停等审批；critical → 直接拦截
   ├─[3] 输出审查 review_output  Worker 返回后：密钥扫描、错误/空结果、外部内容注入
   │                             └─ 凭据在进入 state 前替换为占位符
   └─[4] 目标完成确认 verify      步骤产出 + 交付物关键词核验 + LLM 复核
                                 └─ 未完成 → 预算内追加补救步骤
   ↓
全程写入哈希链审计日志 outputs/audit/audit-YYYY-MM-DD.jsonl
```

**风险 → 决策映射**（由 `SAFETY_MODE` 决定是否真正执行）：

| 风险 | enforce | monitor |
|------|---------|---------|
| low | allow | allow（记录意图 allow） |
| medium | notify | allow（记录意图 notify） |
| high | review（人工审批） | allow（记录意图 review） |
| critical | block（拒绝执行） | allow（记录意图 block） |

关键实现要点：

- **代理能力分级**：内置 Worker 只调用模型与本地渲染，标记为 `executes=false`；Skill 包与 MCP 工具属于第三方扩展，标记为 `executes=true`，因此同一句话在不同代理下的判定不同。
- **注入防护**：`injection.py` 覆盖中英文指令覆盖、角色切换、系统分隔符伪造、工具调用伪造、提示词套取、数据外传、凭据读取、破坏性命令等规则；外部内容统一用 `<<<UNTRUSTED_EXTERNAL_CONTENT>>>` 围栏包裹。
- **审批失败即拒绝**：审批超时（默认 180s）按拒绝处理，`block` 决策不因任何配置而放行。
- **运行预算**：`AGENT_MAX_STEPS` / `AGENT_MAX_WAVES` / `AGENT_MAX_REPLANS` / `AGENT_MAX_WALL_SECONDS` 限制单次运行，补救轮次不会重启已耗尽的预算。
- **审计链**：每条记录包含 `prev_hash` 与 `hash`，`GET /api/safety/audit/verify` 可校验链是否被篡改；日志写入前对凭据脱敏。
- **前端可交互**：对话时间线内嵌审查结论与审批按钮，`🔒 安全` 选项卡提供总览开关、审批队列、审计检索、风险规则表和文本审查试运行。

### 3.6 安全 REST API

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/safety/status` | 安全态势总览（模式、计数、预算、代理风险分布） |
| GET/PATCH | `/api/safety/settings` | 读取 / 修改运行期开关 |
| GET | `/api/safety/policy` | 代理风险分级与全部检测规则 |
| GET | `/api/safety/audit` | 审计日志检索（run_id / event / severity / decision / day） |
| GET | `/api/safety/audit/verify` | 校验审计哈希链完整性 |
| GET | `/api/safety/audit/{run_id}` | 单次运行的全部审计记录 |
| GET | `/api/safety/approvals` | 待审批与历史审批 |
| POST | `/api/safety/approvals/{id}` | 批准 / 拒绝一个被暂停的动作 |
| POST | `/api/safety/review` | 对任意文本做一次策略试审查（不执行任何操作） |

### 3.7 Agent 能力增强

编排内核还提供以下能力。

| 能力 | 行为 | 关键开关 |
|------|------|----------|
| 本地 A2A V1.0 | 同一进程内按名称发现、请求、回复和委派，复用现有 Worker | `AGENT_LOCAL_A2A` |
| 自主协作 V2.0 | 由模型按当前分支的证据决定补查、委派、修订、提交或报告缺口 | `AGENT_A2A_AUTONOMY`、`AGENT_A2A_MAX_ROUNDS` |
| 协作治理 V3.0 | 限制通信和模型开销，处理重复投递、循环等待与中断 | `AGENT_A2A_ROUTES`、`AGENT_MAX_TOKENS`、`AGENT_MAX_COST_USD` |
| 协作可视化 V4.0 | 查看实时协作拓扑，在运行历史按任务回放 | 沿用本地 A2A 配置 |
| 外部互操作 V5.0 | A2A 1.0 JSON-RPC 文本问答，支持发现、任务查询与取消 | `A2A_PUBLIC_URL`、`A2A_REMOTE_URL`，默认关闭 |
| 自我纠错重试 | 产出不可用时重跑任务；瞬时失败（429/5xx/超时/连接）指数退避后原样重试，语义失败（空产出/报错）把原因追加到任务提示词让 agent 自己修 | `AGENT_TASK_MAX_ATTEMPTS`、`AGENT_MAX_RETRIES` |
| 增量重规划 | 目标确认发现缺口时，让 supervisor 基于「已执行步骤 + 失败原因 + 已产出物 + 缺口」重新规划**剩余**步骤，模型不可用时回退到按缺口补齐 | `AGENT_LLM_REPLAN`、`AGENT_MAX_REPLANS` |
| 多跳研究 | 检索 → 缺口分析 → 再检索；已搜查询不重复，空轮改为换问法；来源编号并要求 `[n]` 引用 | `AGENT_RESEARCH_MAX_HOPS` |
| 代码自测闭环 | 生成的 Python 在受限子进程真实运行，失败回灌 traceback 修复；执行前先按注入规则筛查源码 | `AGENT_CODE_EXEC`、`AGENT_CODE_EXEC_ATTEMPTS` |
| 跨会话记忆 | 计划阶段按请求召回并注入提示词；运行后抽取记忆，偏好/事实自动生效，结论需人工确认 | `AGENT_MEMORY`、`AGENT_MEMORY_TOP_K` |
| 运行可观测 | 采集 token / 耗时 / 重试 / 失败，按 agent 归属，落盘 `outputs/runs/` | `AGENT_MODEL_PRICING`（成本估算，可选） |

#### V1.5 任务编排

模型输出的数字依赖是本次计划里的步骤编号，从 1 开始。调度器先把编号转换为任务 ID，再自动插入前置任务。字符串依赖直接引用任务 ID。指定同类型的具体上游时只用该分支，否则按 `agents.yaml` 汇合该类型的任务。初始计划、动态追加、补救计划均检查重复 ID、未知引用、自依赖和环路。

例如 `r1 → a1 → c1` 和 `r2 → a2 → c2` 分别代表两组调研、分析与制图任务。只要明确声明对应的 `depends_on`，两组即可交错执行。每个 Worker 只读取上游分支的产物，最终汇总保留完整结果。新增任务时重新发送 `plan` 快照，前端按 ID 显示状态。

图状态中的 `_task_status` 记录等待、运行、成功、无数据、失败、阻塞、拒绝和取消，`_task_outputs` 按任务 ID 保存审查后的产物。空结果只允许有相应补救能力的内置 Worker 继续。人工审批恢复复用检查点，运行中的本地任务无法跨进程迁移。

可通过 `_budget` 查看峰值并发、各模型峰值、累计排队秒数和限流或超时次数。并发限制只覆盖单次运行里的 DAG 任务，嵌套 A2A 请求消耗运行步数，Worker 内部的模型调用和其他运行独立计数。执行链中的 `a2a` 记录关联父任务、尝试、子任务、消息和回复 ID。离线验证可运行 `python -m pytest backend/tests/test_task_dag.py backend/tests/test_local_a2a.py -q`。

#### 本地 A2A V1.0

默认开启。每个 DAG 任务使用独立的内存队列，可以请求已完成上游工作的 Agent。通信本身无需额外服务，模型和搜索仍使用项目原有配置。本地总线使用项目内部消息格式，外部网络端点由 V5.0 适配器单独启用。

- V1.0 规则模式下，Research 已执行但没有可用文本或结构化数据时，Analyst 可以再请求一次调研。补查跳过旧缓存。
- 规则模式下，Chart 有调研文本、缺少图表数据，且分析结果为空或全部报错时，它可以委派 Analyst 提取数据。已有可用数据时直接绘图。
- 直接请求会执行目标 Worker，不会展开它的依赖图。接收方只读取本次请求和 V3.0 允许的输入。只有调用方明确返回的字段才会合并进图状态。队列和等待中的回复不会写入检查点。

在异步 Worker 中可以通过以下方式请求协助。

```python
from backend.agents.a2a import LocalCallError, current_context

ctx = current_context()
if ctx and ctx.discover("research"):
    try:
        reply = await ctx.ask("research", "补充 2023 年的销量和来源", timeout=60)
        rows = reply.artifact.data.get("research_results", [])
    except (LocalCallError, TimeoutError):
        rows = []
```

| 接口 | 行为 |
|---|---|
| `ctx.discover(query)` | 在当前允许联系的 Agent 名称、显示名、描述中查找，省略参数时列出允许的同伴 |
| `await ctx.send(name, text)` | 等待目标处理，返回发出的消息 ID，丢弃业务结果 |
| `await ctx.ask(name, text, data=payload)` | 返回带有 `reply_to` 和 `artifact.data` 的消息 |
| `await ctx.delegate(name, {"prompt": text, "data": payload})` | 委派带独立任务 ID 的子任务并等待返回，接收方可从 `ctx.incoming.task.data` 读取参数 |
| `await ctx.reply(ctx.incoming, result)` | 接收方显式回复一次，Worker 结束后经审查投递。省略时自动使用 Worker 返回的字典 |

请求默认超时 60 秒。每次获准执行的子请求占用一个 `AGENT_MAX_STEPS` 步数，可在安全审计中按 `a2a.request` 查询。循环请求、预算不足、被拦截或需人工审批的请求会抛出 `LocalCallError`。需要人工审批的操作应交给主流程。将 `AGENT_LOCAL_A2A=0` 并重启后端及使用中的 Celery Worker 即可关闭。离线验证可运行 `python -m pytest backend/tests/test_local_a2a.py -q`。

#### 本地 A2A V2.0 自主协作

默认启用。内置 Research 在检索后检查结果，Analyst、Chart 和 PPT Planner 在生成产物前检查输入。模型每轮返回一个 JSON 动作，由[协作模块](backend/agents/a2a/collaboration.py)校验并执行。消息在进程内传递，决策会调用配置的路由模型或对话模型。要完全离线运行，还需要配置本地模型和本地数据源。

例如，绘制三年销量时，Analyst 可以向 Research 追问缺失的年份。Chart 若发现单位冲突，可以把当前数据和修订要求发给 Analyst，再根据回复决定是否制图。

- 模型能发现同伴、提问、委派、请求修订、提交产物和报告问题。只能联系当前允许的 Research 或 Analyst。收到请求的同伴执行一次专业任务，PPT 分页与组装仍由 DAG 调度。
- 每个参与的顶层任务通常增加至少一次模型调用。单次决策超时 30 秒，首轮模型不可用时退回 V1.0 规则。轮次包含发现与提交，默认最多 5 轮。需审批、预算不足、反复请求或证据不可用时终止当前协作，交由主管验证和按预算补救。
- 在安全审计中查询 `a2a.collaboration` 可查看任务的决策、消息关联 ID、耗时、模型返回的 Token 用量和停止原因。仍未解决的缺口会附在答复末尾。

设置 `AGENT_A2A_AUTONOMY=0` 保留 V1.0 通信和规则协作。更新配置后重启后端和使用中的 Celery Worker。运行 `python -m pytest backend/tests/test_a2a_collaboration.py -q -s` 可用模拟模型和检索数据进行离线对照。

#### 本地 A2A V3.0 协作治理

**通信权限**覆盖 DAG 中的规则协作和模型自主协作。Research 可联系 Analyst，Analyst 可联系 Research，Chart 与 PPT Planner 可联系二者。其他路由默认拒绝。用 `AGENT_A2A_ROUTES` 收窄范围，例如 `{"analyst":["research"],"chart":["analyst"]}`。配置中省略的发送方没有权限，非法 JSON 禁用全部路由。

子请求只携带任务、运行 ID 和模型选择，消息正文最多 4000 字符。`data` 可带布尔值 `collaboration`，发给 Analyst 时还可带最多 5500 字符的 `evidence` 文本。规则模式下 Analyst 还可读取本分支检索摘要、文本和结构化数据。回复只允许目标结果通道和 `text`。代码、文件写入和 PPT 生成仍走主任务审批。

**运行预算**在同一运行的 DAG Worker、协作决策和同伴之间共享。默认关闭 Token 和美元上限，配置后按输入 UTF-8 字节数、消息开销和最大输出预留额度。并发请求共用预留量，返回后按模型的输入和输出 Token 结算。用量缺失、超时或取消时保留整笔预估。设置美元上限时，`AGENT_MODEL_PRICING` 必须包含匹配模型的 `input`、`output` 价格（美元/百万 Token），缺价会拦截调用。

预算覆盖接入 `invoke_model` 的文本模型请求。主管规划、验证、最终汇总、图片和视频生成、外部搜索及自行调用 SDK 的扩展不在计费范围内。预留值可能高于实际用量，供应商计费口径也可能不同。查看 `_budget` 的 `tokens`、`cost_usd`、`estimated_calls`、`unpriced_calls` 和 `denied_calls` 可核对估算与拦截情况。Worker 模型关闭 SDK 自动重试，由调度器统一控制任务重试，默认最多重试两次。

**重复投递与中断**

- `ctx.ask` 和 `ctx.send` 可传 `request_id`，委派和修订可复用 `Task.id`。ID 在本次运行内应唯一，省略时自动生成。相同 ID 和内容只执行一次，同步等待或复用已审查的回复副本。ID 冲突、循环等待、超过委派层数时拒绝请求。最后一个等待方退出时取消子调用，超时上限为 60 秒。
- SQLite 模式在检查点数据库的 `run_claims` 表登记运行 ID。正常审批仍沿用图检查点继续执行。驱动收到同一运行 ID 的重复启动请求时拒绝重放，包括无法确定副作用的异常中断。此时先核对审计与已生成文件，再决定是否以新 ID 发起任务。消息回复仅在当前运行的内存中复用。内存模式仅保护当前进程，保留在途记录和最近完成记录，总数超过 1024 时先淘汰已结束记录。
- 安全审计可查 `a2a.delivery`、`model.budget`、`run.cancelled` 和 `run.replay_blocked`。运行 `python -m pytest backend/tests/test_a2a_governance.py -q` 验证。

#### 本地 A2A V4.0 协作可视化与回放

有协作事件时，展开聊天执行面板即可查看调用方向、进度与时间线。按父任务或子任务筛选，展开事件可对照执行链的 span ID、消息和回复编号。在运行历史中展开对应运行，拖动进度条、单步查看或按事件顺序播放，统计随回放位置变化。回放只读取记录，不会再次调用模型或工具。

- 消息量统计实际接收的消息和非单向通知的回复，按 ID 去重。请求次数包含重试，成功率只计算已有终态的请求，拦截和超时计入未成功。累计请求耗时为各次调用之和，并行调用可能有重叠。
- 轮次和 Token 只统计自主协作决策。缺少用量时展示有记录的轮数。聊天运行记录最多保留前 900 条协作事件，截断时面板会提示。旧记录没有事件时隐藏面板。
- `a2a` 事件只携带经过脱敏的关联信息、状态与计量数据。普通聊天通过 `POST /api/runs` 提交一次，随后订阅 `GET /api/runs/{run_id}/events`。连接中断后，页面用最后一个完整事件的 `Last-Event-ID` 续读，最多连续重试 5 次。手动指定的 `last_id` 查询参数在没有此请求头时生效。多次重试失败可以手动重新连接，放弃恢复不会停止后台任务。
- 同一标签页刷新时，页面用 `sessionStorage` 暂存的运行编号、会话编号、消息时间和取消令牌恢复原任务。仅当本地会话和最后一条用户消息匹配时，页面才重读仍保留的事件，重建进度和回答。提交尚未返回、浏览器禁用存储或本地记录被覆盖时无法自动恢复。恢复期间暂停切换、删除当前会话和新建会话，防止回复写入其他会话。
- 当 `X-Run-History` 为 `partial` 时，执行面板提示进度可能不完整，并继续接收后续事件和最终回复。图审批通过运行专属接口提交，重复、过期或与运行不符的决定返回 HTTP 409。
- 点击停止会携带提交时返回的 `cancel_token`，通过 `X-Cancel-Token` 请求头调用 `POST /api/runs/{run_id}/cancel`。Worker 检查排队中的取消请求，执行期间每半秒检查一次。取消无法撤销已经产生的外部操作。
- 默认单进程模式只保留当前服务进程的事件。多进程部署需共用 Redis 和运行记录目录。Celery 在每次任务的事件循环内创建并关闭事件和审批连接。续读范围受事件保留条数与过期时间限制。

**代码执行的隔离边界**（重要）：临时工作目录、环境变量白名单（provider 凭据不会出现在子进程里）、`python -I` 隔离模式、墙钟超时、输出上限，POSIX 上还有 CPU/内存/进程数 rlimit，并且执行前会用注入规则扫描源码。这**不是容器级隔离**；若对模型产出的代码不放心，设 `AGENT_CODE_EXEC=0` 关闭，或把后端整体跑在容器里。

**记忆的信任分级**：研究结论写错会静默污染后续所有回答，因此 `conclusion` 类记忆一律先进 `pending`，需在「🧠 记忆」选项卡确认后才参与召回；`fact` / `preference` 则自动生效。含密钥、密码等凭据的内容一律拒收。

#### 外部 A2A V5.0

平台版本 V5.0 实现 [A2A 1.0](https://a2a-protocol.org/latest/specification/) 的 JSON-RPC 文本子集。收发两端独立启用。未配置时不发布名片，也不注册远程技能，本地协作保持原有路径。使用 Python 3.11 及以上版本。

| 用途 | 环境变量 | 生效范围 |
|---|---|---|
| 接收外部问题 | `A2A_PUBLIC_URL`，并设置 `A2A_TOKEN` 或 `A2A_PEER_TOKENS` | API，每个可信接入方独立管理任务 |
| 共享入站任务 | `A2A_TASK_DB` | 可选，同机 API 进程使用同一个私有 SQLite 文件 |
| 询问远程助手 | `A2A_REMOTE_URL`、`A2A_REMOTE_TOKEN` | API 和 Celery Worker，通过 `remote_a2a` 技能执行 |

地址填写服务源站，例如 `https://agent.example.com`，不附加路径。只有本机回环地址允许 HTTP。两端分别使用随机生成的 Bearer 令牌，至少 24 个可打印 ASCII 字符，不含空格。通过环境注入，变更后重启对应服务。Compose 已透传这些变量。发布到外部时仅代理以下两个后端路径，其他管理接口保持私有。

- `GET /.well-known/agent-card.json` 公开技能、接口地址和鉴权方式。
- `POST /a2a` 使用 `Authorization: Bearer <令牌>` 与 `A2A-Version: 1.0`。支持 `SendMessage`、`GetTask` 和 `CancelTask`。传入 `configuration.returnImmediately=true` 后可用 `result.task.id` 查询或取消，否则等待任务结束。

仅接收单轮纯文本问题，最多 1000 字。按现有演示店铺的生效日期查询已发布的商品规格、赠品和退换规则，默认网页渠道、舒缓面霜。不会读取顾客会话、授权订单查询或提交售后。当前未支持流式对外响应、文件及推送通知。

**接入方和任务隔离**

- `A2A_TOKEN` 对应保留名称 `default`。可用 `A2A_PEER_TOKENS` 传入 JSON 对象，键为稳定的接入方名称，值为各自的随机令牌。名称可用 1 至 64 个字母、数字、下划线或短横线。重复名称或令牌会阻止服务启动。轮换令牌时保留名称，切勿将旧名称分配给其他接入方。
- 同一接入方在保留期内重发相同的 `messageId`、文本和上下文编号会复用任务。不同接入方可以使用同一个消息编号，跨接入方查询或取消均返回任务不存在。所有接入方共用店铺公开规则，任务隔离不覆盖其他业务数据。
- 每个接入方最多保留 256 个任务。任务限时 15 秒，终态可查 15 分钟。默认保存在进程内，重启后失效。

**可选的跨进程存储**

本地运行可设 `A2A_TASK_DB=temp/a2a/tasks.sqlite`。使用 Compose 时设 `A2A_TASK_DB=/var/lib/candoit-a2a/tasks.sqlite`，文件保存在 API 专用卷 `a2a_tasks`。不要放入公开的 `outputs` 目录。所有共享任务的 API 进程须使用同一文件和相同的接入方配置。只适用于同机部署。

SQLite 保存接入方名称、消息和任务编号、上下文编号、请求指纹、状态、期限与文本产物。请求正文和鉴权令牌不单独落库。到期记录无法读取，下一次提交时清理。一个进程提交的任务可在另一个进程中查询和取消。执行进程异常退出后，在途任务到达截止时间即视为失败，不会自动重跑。取消后原进程会停止等待，已经开始的只读查询可能继续到结束，结果不会覆盖取消状态。

可运行 `python -m pytest backend/tests/test_interop_sqlite.py backend/tests/test_interop_process.py backend/tests/test_interop_server.py -q` 验证跨进程取消、接入方隔离、重启与过期行为。

远程技能仅发送当前任务的提示文本，发现阶段不发送令牌，只调用同源接口，拒绝重定向。启用前确认对端可信并允许问题文本外发。凭据检测覆盖常见格式，无法识别所有个人信息。远程请求默认 30 秒超时，取得任务编号后若超时或本地取消，会额外尝试最多 2 秒通知对端取消。返回的文本产物进入 `skill_outputs.remote_a2a`。

**官方 SDK 联测**使用两个独立进程和本机随机端口。主项目继续使用锁定的依赖，官方 SDK 只安装在测试目录。安装后可离线重复验收，无需真实令牌、模型或消息队列。仓库根目录下的 PowerShell 示例为

```powershell
python -m pip install --target temp/a2a-interop a2a-sdk==1.4.1
$env:A2A_SDK_PATH = "temp/a2a-interop"
python -m backend.tools.verify_a2a
```

### 3.8 运行历史与记忆 API

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/runs` | 运行记录列表（可按会话过滤） |
| GET | `/api/runs/stats` | 聚合统计：次数、调用数、token、平均耗时、失败与重试 |
| GET/DELETE | `/api/runs/{run_id}` | 单次运行详情 / 删除 |
| GET | `/api/runs/{run_id}/chain` | 执行链路 span 树（`?format=text` 返回可粘贴的文本树） |
| GET | `/api/runs/pricing` | 是否已配置模型价格 |
| GET | `/api/memory` | 记忆列表（按状态、类型筛选） |
| GET | `/api/memory/stats` | 记忆计数（生效 / 待确认 / 已否决） |
| POST | `/api/memory` | 手动添加记忆（人工添加直接生效） |
| POST | `/api/memory/search` | 语义召回试运行 |
| POST | `/api/memory/{id}/confirm` | 确认一条待确认结论 |
| POST | `/api/memory/{id}/reject` | 否决一条记忆 |
| DELETE | `/api/memory/{id}` | 删除一条记忆 |

### 3.10 可追踪的 skill 执行链路

审计日志记录**决策**、运行记录记录**总量**，但都回答不了「这次运行按什么顺序做了什么、时间花在哪」。执行链路补上这一层：每个环节是一个 span。

```text
✓ run:整个运行 [0.02s] request=搜索最新销量数据并画一个柱状图 tasks=3
├─ ✓ memory:召回长期记忆 [0.00s] recalled=2
├─ ✓ plan:supervisor 规划 [0.00s] steps=3
├─ ✓ review:计划审查 [0.00s] decision=allow risk=low
├─ ✓ task:research [1.9s] attempts=1
│  ├─ ✓ attempt:第 1 次尝试 [1.9s] ok=True
│  └─ ✓ review:输出审查 [0.00s] decision=allow
├─ 🔁 task:chart [0.4s] attempts=2
│  ├─ ✗ attempt:第 1 次尝试 [0.1s]  ⚠ HTTP 429 Too Many Requests
│  └─ ✓ attempt:第 2 次尝试 [0.3s] ok=True
└─ ✓ verify:目标完成确认 [0.1s] verdict=complete score=1.0
```

- 覆盖环节：run / plan / review（计划与输出）/ task / attempt（每次重试）/ verify / remediate / memory（召回与抽取）/ synth / 代码沙箱执行 / 预算
- 父子关系用 `ContextVar` 维护，**并行波次不会互相串父**（有并发隔离测试）
- 状态如实标注：被审查拒绝的运行，根 span 是 `blocked`，不会伪装成成功
- 查看：`GET /api/runs/{run_id}/chain`，或在前端「📈 运行」展开某次运行后直接查看并一键复制
- 链路随运行记录落盘（`outputs/runs/<run_id>.json` 的 `chain` 字段），有 span 上限保护

链路的价值不只是调试——它是唯一能看见「某一步被 `except` 静默吞掉」的地方：跨会话记忆召回因为引用了一个尚未赋值的变量而长期失效，单元测试与日志都没发现，第一次渲染链路就暴露了。

## 4. 部署步骤说明

### 4.1 环境要求

- Python 3.12+
- Node.js 22+
- Docker Engine + Docker Compose v2（容器部署时）
- 至少一个 OpenAI-compatible LLM Provider
- 可选：Redis、Tavily、支持图片/视频/Embedding 的 Provider

### 4.2 配置 Provider

推荐使用 YAML 配置：

```bash
# Windows PowerShell
Copy-Item providers.yaml.example providers.yaml

# Linux / macOS
cp providers.yaml.example providers.yaml
```

编辑 `providers.yaml`：

```yaml
providers:
  - name: primary-llm
    type: llm
    base_url: https://api.example.com/v1
    api_key: sk-your-key

  - name: image-provider
    type: image
    base_url: https://api.example.com/v1
    api_key: sk-your-key
```

`providers.yaml`、`API.json` 和 `mcp_servers.json` 均包含敏感信息，已加入 `.gitignore`。生产环境应使用 Secret 管理或只读挂载，不要写入镜像。

### 3.9 语义阈值是量出来的，不是猜的

研究缓存原先用 `0.85`，但这个数字没有依据（无注释、无测试、引入它的提交也没提）。用真实 provider 标定后（`python -m backend.tools.threshold_calibration`，SiliconFlow / `BAAI/bge-large-zh-v1.5`，每组 12 对）：

| 组 | min | p25 | 中位 | p75 | max |
|----|-----|-----|------|-----|-----|
| paraphrase（应命中） | 0.433 | 0.743 | 0.796 | 0.843 | 0.918 |
| same_topic（必须拒绝） | 0.574 | 0.659 | 0.770 | 0.820 | **0.904** |
| unrelated（必须拒绝） | 0.050 | 0.156 | 0.207 | 0.229 | 0.281 |

结论是**余弦相似度区分不了"同一个问题换个说法"和"同一话题另一个问题"**——最危险的负样本（「Python 读取大文件」↔「写入大文件」）得 0.904，比 75% 的真同义对还高；两组分布几乎完全重合。因此：

- **不能**靠调阈值解决。高相似度只当作"相关"的证据，不当作"同题"的证明
- 缓存改为两段式：`≥0.92` 近重复直接复用；`0.40 ~ 0.92` 先让模型判定是否为同一信息需求，**确认失败或判定不可用一律按未命中处理**（fail-closed），绝不静默返回另一个问题的答案
- 知识库检索与记忆召回只把候选**呈现**出来（人能看见、模型能忽略），误命中代价低，因此下限取在 unrelated 上界（0.281）之上：0.40 与 0.35
- 另外实测否掉了一个常见说法：给查询侧加 BGE 指令前缀**没有改善**（间隔 -0.474 vs -0.472），因此不加

标定结果会写入 `outputs/calibration/embedding-thresholds.json`；**换嵌入模型或换 provider 后应当重跑**——阈值是模型相关的属性，不是常数。

### 4.3 本地开发部署

后端：

```bash
python -m venv .venv

# Windows
.\.venv\Scripts\activate

# Linux / macOS
source .venv/bin/activate

pip install -r backend/requirements.txt
python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```

前端（新终端）：

```bash
cd frontend
npm install
npm run dev
```

访问地址：

- 前端：`http://localhost:3000`
- 后端：`http://localhost:8000`
- OpenAPI：`http://localhost:8000/docs`

也可以使用 `run_dev.bat`（Windows）或 `./run_dev.sh`（Linux/macOS）。

### 4.4 Docker Compose 部署

确认 `providers.yaml` 已配置后执行：

```bash
docker compose up --build -d
docker compose ps
docker compose logs -f backend
```

Compose 会启动：

- `frontend`：Nginx 静态站点，端口 `3000`
- `backend`：FastAPI/Uvicorn，端口 `8000`
- `worker`：Celery worker，执行被派发的运行（`--pool=threads`）
- `rabbitmq`：任务 broker，端口 `5672`，管理界面 `http://localhost:15672`（guest/guest）
- `redis`：缓存 + 运行事件总线 + Celery 结果后端，端口 `6379`

`backend` 与 `worker` 共享 `./outputs` 卷，因此共用同一份 SQLite checkpoint。

> `MQ_BACKEND=celery` 依赖 **共享的 `REDIS_URL`**：worker 发布事件、API 进程订阅事件，两者必须是同一个 Redis。没配 `REDIS_URL` 时本条运行会自动退回 inline（否则表现为「提交后一直没有反应」）。

想跳过 broker、让后端自己跑图，设 `MQ_BACKEND=inline` 即可。

**异步任务的重复投递保护**

提交时 API 原子创建状态、取消令牌和一次性执行凭据。API 只向提交者返回取消令牌。Worker 和投递失败后的内联任务共用执行凭据，只有领取成功的一方会进入工作流、处理取消和写入历史。状态接口的 `dispatch_pending` 为真时任务还在等待领取，查询失败时该字段为 `null`。

Redis 预留失败时 API 返回 503。凭据过期或领取后进程崩溃时，重复投递不会自动接管，请先核实外部操作再决定是否新建任务。保护范围是同一个运行 ID，重新提交请求会产生新 ID。升级前先排空旧队列，旧消息缺少执行凭据，新 Worker 会拒绝执行。

**跨进程验收**

在仓库根目录运行以下任一命令。脚本使用临时目录，向两个随机队列投递同一任务，分别由两个独立 Celery Worker 消费。一个进程等待审批，另一个进程必须明确拒绝重复执行。脚本还验证重复决定拒绝、取消清理、历史记录和 SSE 续读，全程使用固定工作流，不调用模型。

- `python -m backend.tools.verify_run_queue --simulate` 使用本机回环地址上的模拟 Redis，需额外安装 `fakeredis==2.42.0`。模拟模式使用 Redis 协议投递消息。
- `python -m backend.tools.verify_run_queue --live` 读取专用测试环境的 `REDIS_URL` 和 `CELERY_BROKER_URL`，分别连接 Redis 和 RabbitMQ。脚本自行启动测试 Worker，请勿指向生产服务。

`./outputs`、Skill 包目录和 Provider 配置会挂载进容器。升级时可执行：

```bash
git pull
docker compose up --build -d
```

停止服务：

```bash
docker compose down
```

如需同时删除 Redis 命名卷，使用 `docker compose down -v`；该操作会清除缓存数据，请谨慎执行。

### 4.5 生产部署建议

- 只暴露前端入口，由 Nginx/Traefik 将 `/api/` 和 `/outputs/` 反向代理到后端。
- 为 SSE 关闭代理缓冲，并将读取超时设置为至少 10 分钟。
- 将 `outputs/` 挂载到持久化磁盘；它包含会话、PPT 运行记录和 ChromaDB。
- Redis 建议启用持久化和认证，不要直接暴露公网端口。
- Provider Key 使用环境 Secret、Docker Secret 或平台密钥管理服务。
- 图片、PPT 和视频生成耗时较长，应保留 SSE heartbeat，并根据模型延迟调整 Agent 超时环境变量。
- 部署后至少检查 `/api/models`、`/api/skills`、一次普通对话和一次 PPT 生成。

### 4.6 飞书/Lark 独立后端

飞书集成是平行运行时，不挂载到普通 Web 后端：

```bash
python -m uvicorn backend_lark.main:app --host 0.0.0.0 --port 8001 --reload

# 或
docker compose -f docker-compose.lark.yml up --build -d
```

## 项目结构

```
CanDoIt/
├── providers.yaml            # Provider 配置（推荐，不提交到 Git）
├── providers.yaml.example    # Provider 配置模板
├── API.json                  # 旧版 Provider 配置（兼容，不提交到 Git）
├── mcp_servers.json          # MCP 工具服务器配置（可选）
├── docker-compose.yml        # Docker 编排
├── Dockerfile.backend
├── Dockerfile.frontend
├── outputs/                  # 生成文件：图表/图像/视频/PPT 帧/ChromaDB/会话
│   ├── chroma_db/            # ChromaDB 向量知识库
│   └── sessions/             # 会话持久化文件
│
├── backend/
│   ├── main.py               # FastAPI 入口（路由组装）
│   ├── config.py             # providers.yaml / API.json 解析
│   ├── prompts.py            # 集中式 Prompt 模板
│   ├── cache.py              # Redis 缓存（可选，回退到内存）
│   ├── embedding.py          # 嵌入向量客户端
│   ├── research_cache.py     # 研究缓存 + ChromaDB 知识库
│   ├── memory.py             # 跨会话长期记忆
│   ├── mcp_adapter.py        # MCP 兼容层
│   ├── sessions.py           # 会话管理
│   │
│   ├── agents/
│   │   ├── graph_flow.py     # LangGraph 主干图（节点、条件边、审批中断）
│   │   ├── runner.py         # 图驱动（事件发布、审批恢复）
│   │   ├── checkpoint.py     # checkpointer 工厂（sqlite/memory/none）
│   │   ├── orchestrator.py   # 计划补全、上游产物选择与结果合并
│   │   ├── dag.py            # 稳定任务 ID、依赖校验、就绪队列
│   │   ├── builtin_workers.py# 内置 Worker 函数
│   │   ├── graph.py          # 兼容性包装器
│   │   ├── agent_loader.py   # 从 agents.yaml 加载代理
│   │   └── agents.yaml       # 声明式代理配置
│   │
│   ├── mq/
│   │   ├── bus.py            # 运行事件总线（Redis Streams + 内存降级）
│   │   ├── decisions.py      # 跨进程审批决定存储
│   │   ├── dispatch.py       # inline / celery 派发
│   │   ├── celery_app.py     # Celery 应用（RabbitMQ broker）
│   │   └── worker.py         # worker 侧驱动与终帧
│   │
│   ├── api/                  # 模块化 API 路由
│   │   ├── chat.py           # 聊天 SSE 流式
│   │   ├── models.py         # 模型列表
│   │   ├── skills.py         # 技能管理
│   │   ├── packages.py       # Skill 包安装/卸载
│   │   ├── sessions.py       # 会话 CRUD
│   │   ├── research_cache.py # 研究缓存 API
│   │   ├── pptx.py           # PPTX 导出
│   │   ├── ppt_runs.py       # PPT 运行追踪
│   │   ├── safety.py         # 安全审查 / 审计 / 审批 API
│   │   └── mcp.py            # MCP 工具配置
│   │
│   ├── safety/               # Agent 安全层
│   │   ├── reviewer.py       # SafetyReviewer — 四个检查点的门面
│   │   ├── policy.py         # 策略引擎：风险分级 → 决策
│   │   ├── injection.py      # 提示词注入 / 外部内容围栏
│   │   ├── verifier.py       # 目标完成确认 + 补救任务生成
│   │   ├── approvals.py      # 人在回路审批（超时即拒绝）
│   │   ├── audit.py          # 哈希链审计日志
│   │   ├── budget.py         # 步骤/波次/补救/时长预算
│   │   ├── redact.py         # 凭据脱敏
│   │   └── settings.py       # 运行期开关
│   │
│   ├── skills/               # Skill 插件目录
│   │   ├── base.py           # Skill 基类
│   │   ├── registry.py       # SkillRegistry 自动发现
│   │   ├── translator.py     # 翻译技能（Python 模块）
│   │   ├── package_installer.py # 标准 Skill 包安装器
│   │   └── packages/         # 已安装的 Skill 包
│   │       ├── ppt-animation/     # PPT 动画 HTML
│   │       ├── 学霸笔记/          # 手写笔记本风格笔记
│   │       └── ...               # 更多 skill 包
│   │
│   ├── models/
│   │   ├── registry.py       # 模型自动发现
│   │   └── provider.py       # LLM 工厂
│   │
│   └── tools/
│       ├── web_search.py     # 网页搜索（Bing + Tavily）
│       ├── data_scraper.py   # 网页抓取 + LLM 数据提取
│       ├── chart_gen.py      # matplotlib 图表渲染
│       ├── image_gen.py      # 图像生成
│       ├── video_gen.py      # 视频生成
│       ├── ppt_export.py     # HTML → PPTX 导出
│       ├── code_runner.py    # 受限执行生成的 Python
│       ├── code_exec_bootstrap.py # 子进程资源限制引导
│       └── ppt_run_store.py  # PPT 运行记录存储
│
├── backend/tests/
│   ├── test_safety.py        # 安全层测试（策略/审计/审批/完成确认/编排接线）
│   └── test_ppt_animation_contract.py
│
└── frontend/
    └── src/
        ├── App.vue           # 根组件
        ├── api/index.js      # API 层（含 SSE 流式）
        ├── stores/chat.js    # Pinia 状态管理
        └── components/
            ├── ChatPanel.vue       # 主聊天界面
            ├── RunHistory.vue      # 运行历史：token / 耗时 / 失败率
            ├── MemoryPanel.vue     # 长期记忆：待确认结论与生效记忆
            ├── ThinkingPanel.vue   # 智能体思考时间线（含审查/审批/完成确认）
            ├── SafetyPanel.vue     # 安全总览、审批队列、审计检索
            ├── ModelSelector.vue   # 模型选择器
            ├── ImageGenerator.vue  # 图像生成标签页
            ├── VideoGenerator.vue  # 视频生成标签页
            └── SkillManager.vue    # 技能管理面板
```

### 运行测试

```bash
python -m pytest backend/tests -q
```

检索评估可独立读取本地排名 JSON，支持 MRR@K、业务标签分组、基线退步题汇总、
验收门槛与 JSON/Markdown 报告，运行时不加载模型或训练。
支持最低样本量和逐题退步比例约束，并可导出双侧排名和漏检条目供人工复核。
操作步骤及可直接运行的离线演示见 [检索评估说明](backend/tools/RETRIEVAL.md)。
排名导出工具会调用实际知识库和 embedding 服务，与离线评分分开运行。
导出支持严格检索、逐题等待超时与 `--validate-only` 离线预检查，服务故障会终止导出。

层级检索的文档准备工具支持按章节和段落分块、块间重叠、父子 ID、JSON 导出及 Markdown
预览，见 [分块准备说明](backend/tools/CHUNKING.md)。它目前用于离线检查，尚未接入生产知识库。
已提供独立 SQLite 快照、显式版本切换、父章节上下文取回及完整性检查，见
[离线层级存储说明](backend/tools/HIERARCHY.md)。
离线检索现支持章节 BM25 筛选、分块正文/标题两路 RRF、带上下文的查询和评估排名导出；
该词法基线不加载模型，尚未接入生产向量检索。
支持只读查询、固定版本评估视图、来源筛选及围绕命中位置截取上下文，便于检查长章节尾部命中。
固定视图复用查询索引并限制候选索引缓存为四组；支持正文单路对照、逐阶段诊断和检索条件指纹。
可停用来源而保留历史、按快照 ID 重现实验并导出标注清单；评估前会校验相关分块 ID 的语料归属。
支持绑定语料版本的待审核标注、审核进度检查及单文件实验导出；离线评分和退步题复核可核验
实验指纹并保留参数，避免混用不同语料或把未审核问题当成无答案。真实业务标注仍需人工完成。
双份人工标注可比较分歧、生成待裁决稿、按来源/章节查看证据分布，并用带理由的裁决文件
完成审核后再导出；命令见 [离线层级存储说明](backend/tools/HIERARCHY.md)。
支持按人工相关分块诊断章节筛选、词法匹配与 Top K 排名丢失，批量生成 JSON/Markdown 报告，
并可检查已返回证据在上下文字符预算下是否完整展示。

## Skill 技能系统

Skill 是自包含的插件模块，支持两种形式：

### A. Python 模块 Skill

在 `backend/skills/` 下创建 `.py` 文件，暴露 `SKILL` 实例即可自动注册：

```python
# backend/skills/my_skill.py
from backend.skills.base import Skill

async def my_worker(state: dict) -> dict:
    tasks = [t for t in state.get("tasks", []) if t.get("agent") == "my_skill"]
    if not tasks:
        return {"skill_outputs": {}}
    # ... 处理任务 ...
    return {"skill_outputs": {"my_skill": [{"result": "done"}]}}

SKILL = Skill(
    name="my_skill",
    display_name="My Skill",
    description="我的自定义技能",
    emoji="⚡",
    worker=my_worker,
    depends_on=[],  # 空 = 并行执行；非空 = 串行
)
```

### B. 标准 Skill 包（SKILL.md 格式）

遵循 [agentskills.io](https://agentskills.io) 规范的 zip 包，含 `SKILL.md`（YAML frontmatter + Markdown 指令）。可通过前端 Skill Manager 上传安装，或直接放入 `backend/skills/packages/`。

### Skill API

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/skills` | 列出所有技能 |
| GET | `/api/skills/{name}` | 查看技能详情 |
| POST | `/api/skills/{name}/toggle?enabled=true/false` | 启用/禁用技能 |
| POST | `/api/skills/packages/install` | 上传安装 Skill 包（zip） |
| DELETE | `/api/skills/packages/{name}` | 卸载 Skill 包 |

### 其他 API

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/chat` | 发送消息（SSE 流式响应） |
| GET | `/api/models` | 获取可用模型列表 |
| POST | `/api/models/refresh` | 刷新模型列表 |
| GET/POST | `/api/sessions` | 会话列表 / 创建 |
| GET/PUT/DELETE | `/api/sessions/{id}` | 会话详情 / 保存 / 删除 |
| GET/POST/DELETE | `/api/research/cache` | 研究缓存管理 |
| POST | `/api/skills/ppt-animation/export-pptx` | HTML → PPTX 导出 |
| GET/POST | `/api/mcp/tools` | MCP 工具管理 |

## 技术栈

| 层级 | 技术 |
|------|------|
| 智能体编排 | LangGraph 主干图、事件驱动的 DAG 调度、LangChain |
| 后端 | FastAPI, Pydantic |
| 前端 | Vue 3, Pinia, TailwindCSS, Vite |
| 图表 | matplotlib（思源黑体中文支持） |
| PPT 导出 | Playwright (Chromium), python-pptx |
| 网页抓取 | trafilatura, BeautifulSoup4 |
| 向量知识库 | ChromaDB |
| 嵌入向量 | Provider `/v1/embeddings` 端点（BAAI/bge-large-zh-v1.5） |
| 缓存 | Redis（可选），内存 LRU 降级 |
| 部署 | Docker, Nginx |

## 环境变量

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `REDIS_URL` | Redis 连接地址 | `redis://redis:6379/0` |
| `TAVILY_API_KEY` | Tavily 搜索 API 密钥（可选） | 空（使用 Bing） |
| `RESEARCH_CACHE_TTL` | 研究缓存 TTL（秒） | `86400`（24h） |
| `RESEARCH_CACHE_THRESHOLD` | 近重复命中阈值（高于该值直接复用缓存） | `0.92` |
| `RESEARCH_CACHE_SIMILARITY_FLOOR` | 候选下限（该值到命中阈值之间需模型确认同题） | `0.40` |
| `RESEARCH_CACHE_CONFIRM` | 是否启用同题确认（关闭后只有近重复命中） | `true` |
| `RETRIEVAL_SIMILARITY_THRESHOLD` | 知识库检索的相似度下限 | `0.40` |
| `EMBEDDING_MODEL` | 嵌入模型 ID | `BAAI/bge-large-zh-v1.5` |
| `SAFETY_MODE` | 安全审查模式：`off` / `monitor` / `enforce` | `enforce` |
| `SAFETY_AUTO_APPROVE` | 跳过人工审批直接放行（仅记录审计） | `false` |
| `SAFETY_LLM_REVIEW` | 静态扫描命中风险时调用 LLM 复核计划 | `true` |
| `SAFETY_GOAL_VERIFICATION` | 执行结束后做目标完成确认 | `true` |
| `SAFETY_AUTO_REMEDIATE` | 未完成时自动追加补救步骤 | `true` |
| `SAFETY_NONSTREAM_REVIEW` | 非流式运行遇到需审批动作时的处理：`allow` / `deny` / `review` | `allow` |
| `SAFETY_APPROVAL_TIMEOUT_SECONDS` | 人工审批超时（超时按拒绝） | `180` |
| `SAFETY_REDACT_OUTPUTS` | Worker 输出中的凭据入库前脱敏 | `true` |
| `SAFETY_MAX_LLM_REVIEWS` | 单次运行允许的审查类 LLM 调用次数上限 | `6` |
| `AGENT_MAX_STEPS` / `AGENT_MAX_WAVES` / `AGENT_MAX_REPLANS` | 单次运行的步骤数、依赖深度（含补救批次）、补救轮次上限 | `32` / `12` / `1` |
| `AGENT_MAX_CONCURRENCY` / `AGENT_MAX_MODEL_CONCURRENCY` | 单次运行的 DAG 任务并发上限、按主模型 ID 的并发上限 | `8` / `4` |
| `AGENT_MAX_WALL_SECONDS` | 单次运行墙钟上限（秒） | `1800` |
| `AGENT_TASK_TIMEOUT_SECONDS` | 单个任务硬超时（秒，可按代理覆盖） | `600` |
| `AGENT_LOCAL_A2A` | 启用进程内 Agent 通信，设为 `0` 关闭 | `1` |
| `AGENT_A2A_AUTONOMY` | 启用模型自主协作，设为 `0` 使用 V1.0 规则 | `1` |
| `AGENT_A2A_MAX_ROUNDS` | 每个顶层任务的决策轮次上限，取值 1 到 10 | `5` |
| `AGENT_A2A_MAX_DEPTH` | 本地委派最大层数，取值 1 到 10 | `3` |
| `AGENT_A2A_ROUTES` | 允许的发送方到接收方列表，JSON 对象，只能收窄内置权限 | 未设置 |
| `AGENT_MAX_TOKENS` | 单次运行的 Worker 文本模型 Token 上限，0 关闭 | `0` |
| `AGENT_MAX_COST_USD` | 单次运行的 Worker 文本模型预估美元上限，0 关闭 | `0` |
| `AGENT_TASK_MAX_ATTEMPTS` | 单个任务的尝试次数（含首次） | `3` |
| `AGENT_MAX_RETRIES` | 单次运行允许的总重试次数 | `12` |
| `AGENT_RETRY_BASE_SECONDS` / `AGENT_RETRY_MAX_SECONDS` | 瞬时失败退避的基数与上限 | `2` / `20` |
| `AGENT_LLM_REPLAN` | 目标未达成时用 LLM 增量重规划（否则按缺口补齐） | `true` |
| `AGENT_RESEARCH_MAX_HOPS` | 研究最多追加几轮检索 | `2` |
| `AGENT_RESEARCH_QUERIES_PER_HOP` / `AGENT_RESEARCH_MAX_SOURCES` | 每轮查询数 / 引用来源上限 | 视 Tavily 而定 / `10` |
| `AGENT_CODE_EXEC` | 是否真实执行生成的 Python | `true` |
| `AGENT_CODE_EXEC_ATTEMPTS` / `AGENT_CODE_EXEC_TIMEOUT` | 自测修复次数 / 单次执行超时（秒） | `2` / `25` |
| `AGENT_CODE_EXEC_MEMORY_MB` / `AGENT_CODE_EXEC_CPU_SECONDS` | 子进程内存与 CPU 上限（POSIX） | `768` / `20` |
| `AGENT_MEMORY` | 跨会话长期记忆 | `true` |
| `AGENT_MEMORY_TOP_K` / `AGENT_MEMORY_MIN_SCORE` | 每次召回条数 / 相似度下限 | `5` / `0.35` |
| `AGENT_MODEL_PRICING` | 模型价格 JSON（美元/百万 token），配置后才估算成本 | 空 |

## 注意事项

- **API.json 包含 API 密钥**，已加入 `.gitignore`，请勿提交到仓库
- **模型 ID 格式**: `provider/model-name`（如 `deepseek-ai/DeepSeek-V3`）
- 搜索引擎使用 cn.bing.com（面向国内网络环境），可通过 `TAVILY_API_KEY` 切换为 Tavily
- 视频生成在不支持的提供商上会回退到图像关键帧
- PPT 动画预览页面 nginx 超时 10 分钟，SSE 有心跳保活
- Skill 包上传限制 200 MB
- **安全审查默认开启（`SAFETY_MODE=enforce`）**：只有「高风险」动作会被暂停等待审批；确认可信任的环境可用 `SAFETY_AUTO_APPROVE=true` 放行，或先切 `monitor` 观察一段时间
- **审计日志写入 `outputs/audit/`**，属于运行期数据，已加入 `.gitignore`，请按需做轮转与归档
- `outputs/safety/settings.json` 保存运行期开关覆盖值；删除该文件即恢复环境变量默认值
- **前端为明亮主题**：`frontend/tailwind.config.js` 把 `gray-*` / `surface-*` 两套 token 反转成浅色，因此大数字号代表更浅的表面、`text-gray-100` 代表最深文本；新增样式请沿用同一套 token（`bg-surface-*` / `text-gray-*` / `border-gray-*`），不要写死颜色。
