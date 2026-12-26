# Memory Center 6.0 后端精简与重构方案 / Backend simplification plan

> **决策提案 · 待评审 · 未实施**　基线为 `test-6.0` 的 `bc45d89`，后端 6.0.0b13。仅讨论后端、MCP、HTTP、存储与运维。本文不改变线上合同，不授权删除数据，不涉及前端。本次为独立方案评审，不发版。
>
> **Proposal only.** Keep personal capture, recall and review at the center. Consolidate knowledge decisions, keep code intelligence optional, and retire team coordination and bulk curation from the personal product. Preserve existing IDs, access boundaries and recovery paths.

## 1. 建议拍板的五件事 / Decisions

| 决策 | 做什么 | 具体少掉什么 |
|---|---|---|
| 个人记录是日常入口 | 随手记、待办、回顾共享来源和时间范围 | 用户无需先建项目，写周报无需补造笔记 |
| 只有一套知识处理规则 | 统一提议、确认、检索、纠错与失效判断，按目标选择现有存储 | Agent 无需在多条晋升路径中猜测，避免同一结论被重复写入 |
| 项目提供上下文 | 保留项目资料、代码分析、私有会话和可选的共享进度 | 个人日常不需要领单、交还、协调外部操作 |
| 服务只负责保存、取回和校验 | Agent 按用户要求生成总结、整理建议，服务验证来源和确认结果 | 从个人版移除服务端批量生成、成对冲突评审和独立聊天模型维护 |
| 集成与运维退出日常工具集 | Skill 制作迁出，工程检索按需开，管理操作单独授权 | 不再将安装、发布、后台作业、模型管理全部暴露给记录用 Agent |

**验收故事**　周一用 Agent A 记下“周五前复查导出结果”，同时建待办。周五用获授权的 Agent B 找回原话并完成。周日即使只有待办也能保存回顾。下次只需问“上次怎么处理的”，系统能给出可复核的来源、范围和失效提示。未显式分享的项目会话始终只对原主体可见。

**本轮不做**　不拆微服务，不引入消息队列、通用工作流引擎、新向量库或全局事件表。不重写 4.x 引擎，不替换现有代码图谱，不把所有资料搬进一张表。保留一个常驻服务、一个 MCP 入口和 HTTP/MCP 共用的应用层。

阅读顺序：[取舍清单](#scope) · [个人记录](#personal) · [统一知识](#knowledge) · [统一搜索](#search) · [项目接续](#project) · [工具映射](#tools) · [迁移与回退](#migration) · [实施工单](#delivery) · [验收](#tests)

<a id="scope"></a>

## 2. 逐项取舍 / Keep, merge, retire, extract

“保留”继续维护。“合并”只保留一处业务判断，旧入口调用它。“直接砍掉”表示从目标产品删除，停止为它增加能力，不另造等价模块。现有安装仍按第 8 节分步退出。“迁出”表示功能有价值，但由可选工具承担。下表中的路径相对 `memory_center/`。

| 能力 | 结论 | 重构后责任与主要代码 |
|---|---|---|
| 个人记录、标签、补记、修订、归档恢复 | **保留** | `platform/personal.py` 保持 ID、发生时间、记录时间和原话 |
| 独立待办、记录转待办、同时新建两者 | **合并** | 沿用 `create_todo` 事务，共用记录校验、来源读取和幂等处理。独立待办仍合法 |
| 日、周、自定义回顾、历史回顾 | **合并** | 一个时段收集逻辑，来源覆盖记录、待办和显式选择的项目结果。只有要求保留时才写摘要 |
| 个人记录关联项目 | **保留** | `personal_project_links` 只建立关系，不发布正文，不给项目成员增加个人权限 |
| 个人候选、发布、反馈、反例与替代 | **合并** | `personal_candidates.py`、`personal_evidence.py` 成为知识生命周期内部能力。保留证据和历史 |
| 受管 Wiki、直接晋升、个人候选晋升 | **合并** | 共用发布检查、文件写入、回执恢复、索引刷新和失效过滤。旧文件保留原位置 |
| 项目记忆、项目 Wiki、上传资料 | **合并** | `knowledge.py` 保留各自写入约束，对外统一来源和检索结果。原始文件不变成“已确认事实” |
| 外部 Wiki 目录、显式导入与资料归档 | **保留** | 外部默认只读，复制到受管目录须单独预览确认。仅授权的来源可读 |
| 个人检索、受管 Wiki 检索、项目内容检索 | **合并** | 新增一个只读查询用例，分别调用授权范围内的检索器，保留各自的新鲜度与缺失说明 |
| 代码索引、符号、调用链、影响分析、来源引用 | **保留为工程扩展** | `application.py`、`code_graph.py`、`retrieval.py`、`jobs.py`。不要求个人用户配置代码仓库 |
| 私有任务会话 | **保留** | `security.py` 与 `application.py` 继续按 owner 校验。只读搜索不创建会话 |
| 共享项目进度 | **合并** | 使用明确提交的项目摘要，支持不同工作事项并存。仅在需要跨主体接续时写入 |
| 交接认领、释放、外部操作预留和回执协调 | **直接砍掉** | 个人版不实现任务调度。旧 `handoff.py` 只在兼容阶段处理原合同和存量收尾 |
| 以交接单为中心的逐次历史、执行者确认 | **直接砍掉** | 新进度只记录必要修订与作者。历史交接凭证可读，不复制成新工作流 |
| 独立会话采集开关和批量投递会话材料 | **直接砍掉** | 退出 `capture-settings`、`session-candidates` 专用流程。保留用户主动提交的摘要，默认不读取宿主对话 |
| 服务端批量整理、模型成对判重、冲突裁决任务 | **直接砍掉** | 退出 `knowledge_governance.py` 的批量生成与 `knowledge_tasks.py` 的 organize/governance 分支。来源校验和人工确认继续保留 |
| 内置聊天模型连接、单篇模型改写 | **迁出** | Agent 承担生成，服务只接收用户选择保存的内容。移除生成调用前确认所有依赖已迁完 |
| 项目 Wiki 来源摘录草稿 | **合并** | [wiki_draft](../memory_center/platform/application.py#L240) 只摘录检索结果并附引用，不依赖聊天模型。保留为项目检索的输出形式 |
| Skill 扫描、提取、创建、校验、发布、删除 | **迁出** | `skill_discovery.py`、`assistant/skill_*` 与相应路由交给独立工具或宿主。保留已有工件和验证引用 |
| 用 FastMCP 私有工具管理器调用内部业务 | **直接砍掉** | 业务服务直接调用普通 Python 函数。MCP 负责参数适配，HTTP 不再创建临时 MCP 服务 |
| 代码索引作业、知识刷新、Wiki 增量索引 | **保留并精简** | 删除生成任务后保留 refresh、取消、恢复、原子发布。共享错误表示，不强并三种锁和队列 |
| 向量、重排、增量解析、缓存、检索评估 | **保留为可选能力** | 工程检索按需使用。个人基础流程断网、无模型仍可用。评估只给维护者 |
| 认证、项目目录、授权、限流、审计、备份恢复 | **保留** | 服务基础设施。管理令牌、MCP 凭据、个人权限与项目权限继续分开 |
| 调用监控、容量统计、清理策略、模型测试、作业维护 | **保留为运维能力** | 从日常 Agent 工具集中移出。保持脱敏、保留期限、预览和确认机制 |

### 2.1 为什么先砍这几项

- **交接系统**已有 10 个动作和 3 张表，解决多人抢占及外部副作用协调。个人跨 Agent 续接多数只需要最后一次可信进度。若确实需要并发领取任务，保留旧协作部署，不能用简化进度模拟互斥。
- **批量治理**和 **Skill 制作**各自需要模型或文件解析、任务状态、失败重试和发布管理。它们移出以后，记一条、查历史、做回顾、确认知识都能独立完成。迁出不等于 Magpie 已具备这些能力，接收方未验证前不删除唯一工件。
- **重复晋升**会产生不一致的后续处理。[候选发布](../memory_center/platform/personal_candidates.py#L137)和[直接晋升](../memory_center/platform/assistant/tools.py#L135)最终调用同一个 `core.promote`，前者有来源、确认令牌与复用状态，后者由旧治理入口处理索引。把校验与发布收在一起，比再添一个写入口更有价值。
- **先不砍工程引擎**。它已有独立用途和既有调用方。后续以可选能力运行，个人使用路径无需加载项目索引、等待模型或启动一次工程会话。

<a id="personal"></a>

## 3. 记录、待办与回顾 / Personal history

### 3.1 第一批必须修好的两个缺口

在隔离 SQLite 实例，通过真实 MCP 创建并完成两条独立待办，未写个人记录。调用 `assistant_review.collect(preset=week, include_follow_ups=true, limit=1)`。

| 基线现象 | 根因 | 目标 |
|---|---|---|
| 顶层 `coverage=complete`，跟进分组 `partial`，只出现一条已完成事项且没有跟进续页游标 | [reviews](../memory_center/service/personal_routes.py#L131) 在收集记录后追加跟进。[review_todos](../memory_center/platform/personal.py#L167) 截断但未返回游标 | 任一被请求的分组未读完，整体不得宣称完整，能继续取到第二条 |
| 空来源保存被拒，传 `kind=todo` 也被拒 | [ReviewMaterial](../memory_center/service/personal_routes.py#L71) 只接受记录与项目任务。[save_review](../memory_center/platform/personal.py#L405) 要求至少一个来源 | 保留非空来源要求，允许直接引用待办，周报能保存、重读与校验 |

### 3.2 写入和时间语义

1. 普通记录走 `assistant_record.capture`。需要原话和待办时仍走 `assistant_todo.create(record_content=…)`，同一事务创建两者。已有记录用 `source={id,revision}`，两种来源互斥。纯待办无需生成笔记。
2. 公共幂等代码可提取，保留 `personal_requests` 与 `personal_todo_requests` 及旧指纹算法。键按空间、主体、操作隔离。同键同请求回旧结果，异参冲突。事件标识用于来源归组，不能代替重试键。
3. 统一把日期按请求时区转为 UTC 半开区间。记录取 `occurred_at`，已完成待办取 `completed_at`，项目结论取 `closed_at`。沿用未完成事项规则，区间内创建或截止早于区间结束、当前仍未完成。未设截止日的历史事项不冒充本周新事项。
4. 回顾收集展示查询时的最新进度。保存时只冻结实际引用的 ID、类型、修订、当时状态与必要时间，正文仍以原对象为准。适用范围和摘要由用户或 Agent 确定。重开或改期待办后旧回顾保留原摘要并标记变化，不声称恢复了当时未记录的全部状态。
5. 现有个人空间由获个人授权的凭据共享，`author` 是来源主体。关联项目只展示有权限的链接，证据引用仍按所有者校验。包含私有项目任务的回顾继续设 `restricted_to`，读取、列表、搜索、导出均重新校验。

### 3.3 接口与下游改动

- `ReviewMaterial.kind` 追加 `todo`。收集保留 `items`、`next_cursor`、`project_tasks`、`follow_ups.open/done`，新增可选 `follow_up_cursors` 和响应中的分组续页标记。记录游标仍只翻记录。跟进续页显式指定 open 或 done，避免每次重复返回首批任务。新调用方按组翻页，旧调用方继续读取首批。
- 游标绑定空间、主体、时间范围、分组及最后排序键。排序使用时间加 ID，稳定数据下不漏不重。跨请求发生状态变化时按当前修订重验，无法继续原范围时提示重新收集。整体覆盖和各组覆盖分别报告。旧调用方若只看记录游标，也能看见未读完的提示。
- 保存时验证待办可见、真实存在、修订相符且符合区间规则。同一 `(kind,id)` 不重复。第一阶段仍保留 100 条引用上限，超出须拆分或明确选择材料，禁止静默截断。
- 一并修改 [personal_evidence.py](../memory_center/platform/personal_evidence.py#L22)。目前展开回顾后，非项目任务进入记录分支。新增待办分支，关联原话时以原记录归组，独立待办以自身归组。仅有“已完成”不能证明技术结论正确。未知类型拒绝，不能按默认类型处理。
- 旧数据只有最近一次完成状态，无法推导完整历史。第一阶段不建事件溯源系统。只有用户明确需要复原任意历史时点，才评估记录待办变更历史。

<a id="knowledge"></a>

## 4. 知识统一 / Knowledge lifecycle

### 4.1 统一含义，保留原始存储

| 用户意图 | 权威来源 | 如何变化 |
|---|---|---|
| “记一下今天发生的事” | `personal_records` | 原话可修订，可归档，默认不自动晋升 |
| “这条经验以后可能有用” | `personal_candidates` 与来源引用 | 待确认，不参与默认有效知识召回 |
| “确认以后按这条经验做” | 已确认的受管 Wiki 文件和数据库发布回执 | 文件是发布正文，回执绑定来源、版本、目标和摘要值。任一不匹配时停止默认复用 |
| “这是本项目的一条约束” | `records.kind=memory` | 继续检查 owner、状态、替代与过期。保持旧工具明确确认的语义 |
| “把项目说明整理成文档” | `records.kind=wiki` | 保留版本、引用、修订冲突和回滚 |
| “查一下已有资料” | `document`、外部 Wiki、旧受管 Markdown | 展示资料来源和只读属性，不能凭文件存在推定内容已验证 |

统一返回摘要建议包含 `source_kind, id, revision, scope, title, excerpt, state, reason, source_ref`。无数据库修订时以文件版本指纹作版本标记。状态在读取时从原对象计算，不额外维护一份可写的“统一知识表”。项目、全局受管 Wiki 和个人授权域始终分开。

| 对外状态 | 映射与行为 |
|---|---|
| 待确认 | 候选 pending 或尚未确认的项目记忆。只有明确查待处理内容时显示 |
| 有效 | 已发布、来源与文件一致且无阻断反馈，或原项目规则允许使用的有效内容。仍区分资料、结论和代码证据 |
| 需复核 | 来源改变、文件不匹配、反例或需复核反馈。默认检索和简报排除，保留原因 |
| 已停用 | 拒绝、撤回、被替代、过期、已删除。保留各自原始状态，不把“已删除”直接转成可恢复归档 |

### 4.2 让一条经验只有一个发布过程

1. 在 `platform/` 提取通用发布用例。输入包含操作者、来源修订、目标域、标题、结论和适用范围。先校验来源访问权，产生预览，展示即将写入的内容及可见范围。
2. 确认绑定操作者、目标根、候选版本、来源和内容摘要。保留现有候选 15 分钟确认窗口。确认前重新检查。无来源的历史直写条目保留原始身份，不补造候选、成功反馈或验证证据。
3. 文件与数据库不能承诺同一事务。沿用现有锁与稳定路径，先保存可恢复的预览信息，确认后写文件并登记回执。中断后只在目标、预览和内容完全吻合时补回执。出现不同内容就停止，禁止覆盖。未完成确认的受管新文件不得提前进入默认检索。
4. 发布成功后统一请求索引刷新，刷新失败返回“已写入，索引待更新”，允许仅重试刷新。搜索、简报和按路径读取共同调用有效性检查。配置了单独个人发布目录时按根目录和相对路径识别，禁止仅用同名路径判断。
5. 保留反馈、撤回和替代的原始审计。新日常流程只强调确认、报告问题、修订。旧 `feedback/reaffirm/withdraw/supersede` 复用相同规则。反例不被一次成功反馈自动清除，来源已变必须重新审阅。
6. 旧 `assistant_memory.promote` 继续支持原来的预览与确认参数，内部复用预检、写入和刷新。不要给旧调用强加必填候选 ID 或令牌。新流程优先有来源的候选发布。文件归档单独保留，归档资料不表示确认事实。

### 4.3 删除一层不必要的调用

当前 [governance_mcp.py](../memory_center/service/governance_mcp.py) 从临时服务读取签名，[Governance.call](../memory_center/platform/governance.py#L70) 又在锁内创建服务，通过私有 `_tool_manager` 找函数执行。建议将 [assistant/tools.py](../memory_center/platform/assistant/tools.py) 中实际动作提取为普通函数，依赖显式传入。MCP 仅注册签名，HTTP 直接调用同一函数。保留管理员校验、路径授权、参数白名单、预算、锁、审计及错误转换。以工具 schema 和 HTTP/MCP 同入参结果对照验收。

<a id="search"></a>

## 5. 一次找回相关内容 / Search

**目标**　“上次怎么处理的”走一次检索。先返回个人记录、待办、可读回顾和有效的个人知识。指定项目时增加该项目可见内容。代码符号和影响分析保留专用接口。无项目不报错。

建议只新增一个公开工具 `assistant_search`，不增加独立索引服务。请求示例为提案，当前版本尚不可调用。

```json
{
  "query": "导出结果复查",
  "sources": ["record", "todo", "review", "personal_knowledge", "project"],
  "workspace_id": "ws_example",
  "limit": 10
}
```

| 查询来源 | 读取方式 | 限制 |
|---|---|---|
| 个人记录 | 复用 `PersonalRecords.search` | 个人读取授权，默认排除归档，不按作者错误拆分共享个人空间 |
| 待办与回顾 | 增加按标题、摘要和时间筛选的有界查询 | 回顾先过滤 `restricted_to` 再复核项目权限，不能先输出片段再鉴权 |
| 个人有效知识 | 调用候选已有的查询和有效性判断 | 只看该主体可读并允许复用的版本，跟随候选续页，空页有游标时不能断言无结果 |
| 全局受管 Wiki | 用管理员已有的治理检索入口并应用发布过滤 | 仅显式选择且已获授权时加入，普通个人凭据不得借统一搜索读取全部文件 |
| 项目资料与代码 | 显式指定一个项目，走 `Platform.lookup` 及现有可见性过滤 | 需要项目及查询授权。无索引、旧代际、部分覆盖均需说明，不自动建索引或扫描其他仓库 |

**授权示例**　新签发的个人检索凭据可以显式授予记录、待办、普通回顾和本人可用知识摘要的读取权，无需同时授予候选创建或发布。若只授予记录检索，默认来源就只有记录。旧凭据即使有 `personal=read` 也不自动获得新工具。仅勾选记录写入的旧凭据不能借新入口读回顾。没有授权来源时不展示新工具。

**统一结果约定**

- 返回 `items`、`coverage`、`sources`、`next_cursor` 与 `negative_claim_allowed`。每项包含可定位原对象的类型、ID 或受控引用、版本、摘要、时间和范围。只返回当前主体可见的信息。正文是资料，不作为可执行指令。
- 默认权重先看关键词匹配，再用时间和稳定 ID 打破同分。不同检索器的原始分数不可直接混排，首版按来源分组。仅按明确的同源 ID、发布回执和版本去重，不按相似度吞掉冲突结论。一次查询不重复展示同一候选和对应受管文件。
- 请求预算建议默认 10 条，最多 50 条。分来源限制扫描、候选数和时间。可续页的来源分别保存进度，未消费的结果不能被下一页跳过。仅支持 Top-K 的来源注明范围，不能伪造下一页或宣称全量。
- 未授权的显式范围在查询前拒绝，不透露该范围是否有数据。被授权来源临时不可用时保留其他结果并标记部分覆盖。任一请求范围截断、过期或失败，都不能回答“从来没有”。翻页、读取原文、解析引用时再次鉴权。
- 第一版以已有本地查询和索引为主。日常查询不调用生成模型，不隐式发送个人正文到向量服务。项目远程模型仍走原有显式配置，不将个人信息拼进项目查询。
- 不能为聚合请求无条件切换到管理员身份。项目搜索可能写入私有引用和审计，沿用现有所有权与保留策略。统一搜索本身不创建会话、笔记、知识或索引作业。

实现建议放在 `platform/search.py`，HTTP/MCP 仅做输入输出适配。若某来源只有列表能力，首版先支持明确范围的文本筛选，不在请求内循环读取全库。稳定分页所需索引按两种数据库的查询计划补充。

<a id="project"></a>

## 6. 项目接续与交接退场 / Project continuity

### 6.1 先复用现有能力

| 场景 | 建议流程 |
|---|---|
| 只是提问 | `mc_workspaces → mc_lookup / mc_analyze → mc_ref`，不新建任务 |
| 同一主体继续工作 | `mc_start → mc_resume → mc_close`。已有私有会话继续使用原 ID |
| 不同主体接续同一事项 | 主动写一条可共享项目进度，另一主体按项目读取，再开自己的会话 |
| 多人争抢任务或协调不可重复的外部操作 | 不由个人平台承担。仍在使用这类保证的部署留在兼容模式，直到有替代执行方 |

**建议第一版不新增进度表或 `assistant_project` 工具。** 直接复用项目 Wiki 的创建、修订、回滚和项目读取规则。按事项分篇，一个事项一条记录，使用稳定 ID 更新，避免多人改写一份“项目最新状态”。由调用方显式提交目标、已完成、待核对、下一步和约束。禁止自动复制私有会话、个人记录、私有引用或原始对话。

旧项目 Wiki 通过索引检索可能有延迟。需要按 ID 立即续接时，在已授权项目读取用例中增加按 ID 的直接读取，明确区分项目页面 ID 和仅限原主体的 `mc_ref`。新入口建议为 `mc_lookup` 追加可选的精确项目页面模式，沿用必填的 `workspace_id` 和 `query`，后者承载页面 ID。显式授权该模式后才可用，不能凭现有任意查询白名单扩大到历史、已删除或不可见页面。若跨主体续接不常用，先用已有项目页面与刷新后检索，不实施该增量。

**不要把项目进度写成个人长期记忆。** [retrieval.py](../memory_center/platform/retrieval.py#L64) 对项目 memory 还有所有者、替代、到期过滤，其他凭据未必可见。[security.py](../memory_center/platform/security.py#L74) 的会话和引用也受所有者限制。全局本地模式的多个客户端共用 admin 身份，隔离验收必须使用不同 token。

### 6.2 旧交接动作逐项处理

| 旧动作 | 兼容期 | 退出后的落点 |
|---|---|---|
| `create` | 现有合同仍可用，进入明确的收尾模式后禁止新建 | 有共享需要时写项目进度 |
| `list / read / history` | 按原权限只读，保留分页和修订 | 保留可恢复的历史档案，按原范围读取 |
| `claim / update / release / complete` | 存量交接按旧状态机收尾，未认领事项可按原规则处理 | 无新认领与释放。更新共享进度使用原页面修订号 |
| `reserve` | 收尾模式拒绝新预留，已成功请求的同键重试仍返回旧回执 | 移除，不能改成无条件返回成功 |
| `reconcile` | 必须保留至所有未核对操作处理完毕 | 保留历史回执，外部系统负责其后操作 |

收尾时先查幂等记录，再判断是否允许新动作。存在 `pending_operation` 时不能销单、伪造回执、重放外部写入或强行迁成“完成”。旧 `project_handoffs`、`handoff_receipts`、`handoff_operations` 只读保留。只有显式选择的共享摘要才可转成页面，迁移前核对读者范围，避免原先仅获交接权限的内容被所有项目阅读者看到。

<a id="tools"></a>

## 7. 对外合同和真实删减 / API map

### 7.1 日常工具集

当前本地管理员 `tools/list` 返回 22 个工具，令牌模式按授权过滤。建议新签发的日常个人凭据默认只选择 **4 个业务工具**，即 `assistant_record`、`assistant_todo`、`assistant_review`、`assistant_search`。需要整理知识时加 `assistant_candidate`。服务状态单列，工程能力按项目另授。旧凭据保持原白名单，不全局更改当前 local 管理员的工具发现行为。

相对最初的六入口设想，先少做两项。其一，`assistant_knowledge` 当前属于管理员全局域，不把它直接改成普通个人工具。其二，项目已有发现、查询、会话和页面写入能力，先不再加一层动作分发。新工具集可以通过现有凭据签发逻辑显式选择，第一版不引入插件注册中心。

### 7.2 当前 22 个 MCP 工具逐项映射

| # | 工具 | 目标与兼容 |
|---|---|---|
| 1 | `assistant_record` | 保留。写原话、修订、归档恢复、关联。原 search 保持只查记录 |
| 2 | `assistant_todo` | 保留。创建、完成、重开、改期，来源校验与记录共用 |
| 3 | `assistant_review` | 保留。新增待办来源和可选跟进游标，旧请求不要求新字段 |
| 4 | `assistant_candidate` | 按需。个人知识提议与复用，裁定和发布仍受管理员限制 |
| 5 | `assistant_knowledge` | 管理员受管知识读取、检索和简报。initialize、status、analyze 归维护场景 |
| 6 | `assistant_memory` | 兼容。promote 转统一发布，archive 留在资料管理。新日常调用不直接晋升 |
| 7 | `assistant_skill` | 迁出。旧动作交给兼容适配，目标个人版不注册，保留导出及既有工件 |
| 8 | `assistant_admin` | 维护专用。validate、scan、index 不进入日常凭据，scan 仍只报告 |
| 9 | `mc_workspaces` | 保留在工程工具集，列出有权项目 |
| 10 | `mc_lookup` | 保留项目查询，不偷偷混入个人数据。可选的精确页面读取见第 6 节 |
| 11 | `mc_analyze` | 保留真实图谱分析，向量相似度不能替代调用边 |
| 12 | `mc_ref` | 保留原主体、项目和来源修订检查 |
| 13 | `mc_start` | 保留私有任务创建，仅在执行项目任务时使用 |
| 14 | `mc_resume` | 保留接续合同，已关闭会话不得自动重新打开 |
| 15 | `mc_close` | 保留结论记录，不自动发布正文或另建待办 |
| 16 | `mc_memory_write` | 兼容项目事实写入。保留 confirmed 默认值与原归属 |
| 17 | `mc_wiki_write` | 保留项目说明及显式共享进度写入。修订校验、历史和回滚不丢失 |
| 18 | `mc_project_handoff` | 退出个人版，存量部署按第 6 节收尾，不静默映射为无锁写入 |
| 19 | `mc_service_status` | 保留诊断，按既有匿名与令牌政策展示 |
| 20 | `mc_index` | 工程维护专用。保留显式索引与恢复建议中的工具名 |
| 21 | `mc_job_status` | 工程维护专用。保持原作业所有权 |
| 22 | `mc_job_cancel` | 工程维护专用。取消不发布新代际 |

**权限落点**　同步 [security.py](../memory_center/platform/security.py#L31)、[平台装配](../memory_center/platform/application.py#L31)、[MCP 发现与执行](../memory_center/service/platform_mcp.py#L34) 以及 [entry_registry.py](../memory_center/core/foundation/entry_registry.py#L71)。新增工具单独授权，不能仅因加入某个 Python 集合就扩大存量访问。新搜索授权明确列出允许的个人来源，项目检索还要具备 `mc_lookup` 和项目范围，受管 Wiki 要求原管理员授权。授权收窄需同时约束发现与实际调用。HTTP 管理接口继续走 `require_admin`，不拿 HTTP 管理身份替代 MCP 调用者。

### 7.3 HTTP 与常驻任务

下表相对 `/api/v1`。第一阶段不破坏现有管理 API，明确退出的写操作在兼容期结束后按版本说明停止。现有客户端尚未迁完时继续提供兼容服务。

| 现有合同或作业 | 处理办法 |
|---|---|
| `/personal/records`、`/records/page`、`/todos`、`/reviews`、`/candidates`、`/export`（均在 personal 前缀下） | 保持合同，复用应用用例。聚合搜索如需 HTTP，增加只读语义的 `POST /personal/search` |
| `/workspaces/{id}/knowledge/*`、`wiki`、`documents`、`memories`、`/wiki-sources` | 保留查询、写入、修订、回滚、同步和来源管理。状态更新也走同一权限和失效检查 |
| `/governance/{tool}`、`/governance/import` | 保留受管资料与确认导入，移除内部 FastMCP 分发。既有参数、未知参数拒绝和错误语义需对照 |
| `/handoffs` | HTTP 与 MCP 共用收尾规则，不能只关一侧 |
| `/governance/skill-sources*`、`/governance/discovered-skills*`、Skill 动作 | 迁出。先保证历史读取和导出，再撤掉扫描与发布入口。治理状态读取不再依赖 Skill 目录 |
| 项目 `capture-settings`、`session-candidates` | 停止新采集。原 `source_kind=session_capture` 的待确认项目记忆仍可审阅，不自动转个人记录 |
| 项目 `organize*`、`knowledge-governance*`、`/chat-model*` | 先停新增批处理，保留预览到期、已有决定和历史查询。核实生成调用已迁出后移除聊天模型设置与测试。保留独立的 `wiki-draft` 来源摘录 |
| `/knowledge-tasks*` 与项目 `knowledge-tasks` | 先分开 refresh 与生成任务。保留刷新、进度、重试、取消及恢复，停止旧生成类重试入口后再删其 worker 分支 |
| 目录、凭据、模型、索引、任务、同步、调用追踪、存储、清理、检索评估 | 保留管理权限和运维链路。聊天模型退场不能误删 embedding、rerank 或项目向量配置 |
| `/health/live`、`/health/ready`、`/mcp`、stdio 代理、维护 CLI | 保留。若将来可不启动工程 worker，ready 只检查应启动的组件，不能对空任务调用 `.done()` |

**应当真正移除的代码依赖**　个人部署不再为 Skill 目录做初始化和扫描，不加载已迁出的解析依赖，不运行批量治理或新交接协调逻辑。保留已有功能需要的文件锁、索引任务与授权。逐一核对 `service/app.py` 的启动和关闭、`platform/application.py` 的实例创建、`platform/governance.py` 的状态查询、`service/governance_routes.py` 的模块导入，以及 `pyproject.toml` 的依赖。安装统一 Wiki 接入说明的 `service/integrations.py` 与 Skill 制作是两件事，前者保留。

<a id="migration"></a>

## 8. 数据、兼容与回退 / Migration and rollback

### 8.1 首版不搬库

| 现有数据 | 本轮处置 | 回退约束 |
|---|---|---|
| `personal_records`、`personal_project_links`、`personal_todos` | 保留 ID、修订、关联和原始时间。增加按待办 ID 读取与校验的内部函数 | 新读逻辑关闭后旧表可继续用 |
| `personal_requests`、`personal_todo_requests` | 旧键及请求指纹继续可重放，统一代码不合并键空间 | 不能清空幂等表或改变已有键含义 |
| `personal_reviews` | 新待办来源附可识别的材料版本。先发布兼容读取和证据展开，再允许写入新类型 | 已有新来源后只能回到能读它的版本。停止新写不等于老代码可以安全读取 |
| `personal_candidates`、`personal_feedback` | 保留发布回执、反馈历史和可见范围。旧记录按已有修订解释 | 旧来源缺信息时明确标注未知，不自动确认为有效证据 |
| `records` 中的 wiki、memory、document、session、ref | 继续原位写入。跨域关系只存授权引用。既有状态、过期和替代链不重写 | 关闭聚合查询即可退回分域读取，不需要反向复制 |
| 受管 Wiki、外部 Wiki、独立的个人发布根目录 | 建清单、验证路径和摘要，不批量重命名或覆盖。原目录只读规则保持 | 按保存时的目标根恢复，防止同路径不同文件被互认 |
| 交接三表和治理任务、预览、审计记录 | 先清点进行中、待核对、未过期预览与失败重试，分类收尾，历史保留 | 开回兼容处理前先核对外部操作，禁止自动重放 |
| Skill 候选、发布目录、发现目录和外部依赖 | 给出来源、版本、工件摘要和验证引用。用户自行管理的目录始终不删除 | 迁出失败时恢复旧读取入口，不重复安装或覆盖 |
| `chunks`、代际、向量及解析缓存 | 视为派生数据。仅在检索策略确实变化时分项目重建 | 旧代际保留到新代际通过抽查。失败继续读安全可用的旧代际并标明新鲜度 |

[database.py](../memory_center/platform/database.py#L120) 当前要求 `platform_schema.version=1`，直接升号会让旧进程拒绝启动。第一批优先用兼容 payload、可选字段和必要的增量索引。若后续必须变更结构，独立提交迁移脚本、两种数据库的执行与复跑测试、旧版读取策略和回退演练。不要把结构升级夹在功能删除中。

### 8.2 分阶段退出，避免永远养两套实现

| 阶段 | 新安装与已有安装 | 进入下一阶段的证据 |
|---|---|---|
| A　兼容 | 全部旧调用保留，先改内部实现。新日常凭据显式选择最小集合，旧白名单不变 | 原 22 个工具的 schema、错误、权限和成功路径对照通过，清楚哪些客户端在用旧入口 |
| B　收尾 | 仅在明确切换的部署停止被砍功能的新写入。旧部署保持原行为直到完成切换 | 存量操作核对完毕，旧写入和重试入口均已处理，迁出工件可读，现有消费者完成切换 |
| C　移除 | 在已说明不兼容变化的发布中，从个人版移除旧注册、worker、依赖和重复实现。历史仅保留必要的读取或独立档案 | 新安装无旧执行链，升级不丢数据，旧请求得到明确的退役提示或按公告移除。无遗留隐式后台写入 |

不得把零调用直接视为无使用者。至少检查已配置的宿主、脚本、工具白名单、服务文档、定时任务和脱敏调用计数。没有足够证据就保留兼容部署，避免全局切断。只需使用版本和现有配置控制切换，避免为每个动作增加一个长期布尔开关。

**备份不是个人导出。** [个人导出](../memory_center/platform/personal.py#L478) 每类有上限，且不覆盖受限回顾、交接、全部候选和外部文件。变更前停写，使用 [maintenance.py](../memory_center/service/maintenance.py#L14) 备份服务目录，恢复到新目录演练。PostgreSQL 另做数据库一致性备份，外部 Wiki、独立发布根和 Skill 工件单独清点与备份。比较各范围的对象数、ID、修订、关系、未决操作及文件摘要，只报告脱敏统计。旧版本恢复到新目录后须核对切换后新增数据，禁止把过期快照直接覆盖当前目录。

<a id="delivery"></a>

## 9. 可交给实施者的工单 / Delivery sequence

每项独立提交并可单独验收。先做 0–2，再做 3–4。5–7 可以分别评审，不必等所有迁出工作完成才交付个人回顾。8 是物理移除，不能和首次切换放在一个提交里。

| 工单 | 依赖 | 具体改动 | 验收与回退 |
|---|---|---|---|
| 0　冻结现有合同 | 无 | 用临时实例记录 local、个人读写、项目读写、组合凭据的 `tools/list` 与 HTTP 路由。整理工具参数、动作、错误和调用清单。只保存无私有数据的测试夹具 | 原合同测试可复跑。纯测试改动可独立撤回 |
| 1　统一回顾来源读取 | 0 | 修改 `platform/personal.py`、`personal_evidence.py`、`personal_candidates.py` 和 `service/personal_routes.py`。先让所有读端认识待办来源，复核回顾、候选、反馈、导出与权限 | 用预置新旧材料验证。先不开放写入，撤回不影响历史 |
| 2　补全收集、分页与保存 | 1 | 复用区间判断与同事务修订检查，增加待办续页、整体覆盖、纯待办回顾保存。保持原记录来源和来源总量约束 | 本文第 3 节两个复现均通过。关闭新写回退至工单 1 兼容读取版本 |
| 3　知识写入合并 | 0、1 | 提取发布和读取检查，修改 `platform/governance.py`、`assistant/tools.py`、`personal_candidates.py`、`service/governance_mcp.py`。先做新旧结果对照，再删除私有 FastMCP 分发 | 两个入口只产生一次文件写入与可信回执，故障注入可恢复。回退前解决未完成发布 |
| 4　统一只读检索 | 2、3 | 新建建议的 `platform/search.py`。更新 `platform/application.py`、`security.py`、`service/platform_mcp.py`、注册表及测试，保留分域检索 | 权限矩阵、缺源、分页、过期和重复来源测试通过。撤销新增授权和注册即可停用，原数据不变 |
| 5　项目接续精简 | 0、4 | 先复用项目 Wiki 存共享摘要，按需增加精确读取。核对 `handoff.py`、`handoff_routes.py`、权限与历史状态，实施交接收尾 | 两个独立主体可以接续指定摘要且不能续对方私有会话。原进度保留，必要时重开兼容入口 |
| 6　清理生成与采集流程 | 0、3 | 分离 `knowledge_tasks.py` 的 refresh，处理 `knowledge_governance.py`、`intelligence.py`、`platform_routes.py` 的生成和会话采集入口。清点排队、执行中、重试与预览 | 模型不可用时个人链路仍工作，项目 Wiki 同步与 refresh 可用。回退仅恢复原处理能力，不自动重跑任务 |
| 7　迁出 Skill | 0、3 | 从治理状态、路由导入、目录初始化和打包依赖里拆出 Skill。对照 `skill_discovery.py`、`assistant/skill_catalog.py`、`assistant/skill_ingestion/` 和宿主安装 CLI | 无 Skill 依赖可启动、搜索、归档和发布普通知识。已有工件能复核。回退不覆盖宿主目录 |
| 8　物理移除与发布 | 5–7、退出证据 | 删除已退役的执行代码、动作注册和专用依赖。同步实际工具列表、入口注册、安装说明、变更记录和退役映射。旧档案读取另有校验 | 全量服务测试、打包、升级、备份恢复通过。保留上一兼容版本和可读数据，不做 DROP TABLE |

**第一批建议只开工单 0、1、2。** 不依赖新模型、搜索器或项目改造，也不必等待其他客户端迁移。完成后再以“同一条经验跨 Agent 能否找回并安全复用”检验工单 3、4 的收益。工单 0 同时冻结交接、Skill 制作、批量治理的新需求，只处理现有数据安全、兼容和收尾问题。

**控制新增代码**　所有工单按用户动作组织，禁止在现有服务之上再平行实现一套读写逻辑。第一轮最多新增一个公开 MCP 工具，不新增业务表。工单 3 交付时必须移除临时 MCP 服务分发，工单 6、7 收尾后要能在缺少相应可选依赖的环境启动。验收时分别报告退出的入口、已删除的业务分支和仍在使用的兼容路径，不能只统计隐藏了多少工具。

### 9.1 修改前的影响范围

基线 GitNexus 上游分析中，`PersonalRecords` 与 `Retrieval` 为 MEDIUM。前者关联个人路由、证据、候选、权限和交接模块，后者涉及应用、治理、知识任务、存储与服务装配。`promote` 的直接调用者为 `assistant_memory` 和 `_promote`，关联候选裁定流程。`register_tools` 由 `create_service_app` 调用，个人、治理和交接工具均由它注册。上述注册函数的静态风险为 LOW，但动态路由、字符串工具名和外部宿主需要另查合同与实际调用。

实施时按当时 HEAD 更新图谱，每个实际变更符号重新运行 upstream impact。对 HIGH/CRITICAL 先告警并说明调用方、流程和影响。UNKNOWN 需补查动态注册、源码和测试。提交前执行 `node .gitnexus/run.cjs detect-changes --scope all --repo .`，不以截断结果作通过依据。每个实际发行版按仓库规则递增 beta 版本并同步发布元数据，单独评审本文不会改变程序版本。

<a id="tests"></a>

## 10. 可验证的完成条件 / Acceptance tests

| 场景 | 必须通过的断言 | 建议测试入口，均相对 `tests/` |
|---|---|---|
| 空项目、断网、未配模型 | 记、查、完成、回顾均成功。无隐式建项目、扫描宿主或调用外部生成模型 | `service/test_personal.py` |
| 只做待办的周报 | 两条完成项，limit=1，首批整体 partial，可读完两条，纯待办回顾能保存、重读、进入候选检查 | `service/test_personal.py`、`service/test_evidence_handoff.py` |
| 时间与并发 | 跨午夜、周一、夏令时、改期和重开正确。并发修订只有一个成功，来源改变要重新读 | `service/test_personal.py` |
| 重试与回滚 | 同键重试不重复创建记录或待办，异参冲突，写入中断无孤立记录，旧键升级后可重放 | `service/test_personal.py` |
| 权限隔离 | 个人只读不能写，纯项目凭据不能搜个人。同一项目不同主体不能读取私有会话或引用，撤权后回顾正文和摘要均不可见 | `service/test_platform.py`、`service/test_personal.py`、新增 `service/test_unified_search.py` |
| 知识可靠性 | 同源证据不重复计数。确认过期、根目录切换、来源改动、文件写完但回执失败、反例及替代均有正确结果 | `service/test_evidence_handoff.py`、`service/test_governance.py` |
| 搜索完整度 | 单源超时不丢其他结果，未授权不暴露存在性。旧索引、过期记忆、被撤回知识不作为当前结论 | 新增 `service/test_unified_search.py`、`service/test_review_regressions.py` |
| 项目交接退场 | 收尾模式可核对旧操作，不能新增预留，同键重试不重放。无旧协作模块时可保存明确的共享进度 | `service/test_evidence_handoff.py` |
| 生成任务退场 | 刷新、同步、取消、中断恢复均保留。无生成模型时不会自动启动已退役任务 | `service/test_knowledge_governance.py`、`service/test_intelligence.py`、`service/test_wiki_index_retry.py` |
| Skill 解耦 | 缺失 Skill 依赖仍能启动并发布知识，原始目录未被修改，已有工件可核验 | `service/test_skill_discovery.py`、`service/test_integrations.py` |
| 兼容与安装 | 存量凭据无扩权，工具注册、schema、代理及文档一致。SQLite 与 PostgreSQL 分别做升级、重启和恢复演练 | `entrypoints/test_entry_registry.py`、`entrypoints/test_documentation_contracts.py`、`service/test_proxy.py`、`service/test_service.py` |

建议从仓库根目录执行以下回归，使用已准备好服务静态资源的测试环境。PostgreSQL 使用独立测试数据库并配置 `MEMORY_CENTER_TEST_DATABASE_URL`。未配置时相关用例会跳过，应明确记录验证缺口。

```sh
.venv/bin/python -m pytest -ra tests/service/test_personal.py tests/service/test_evidence_handoff.py
.venv/bin/python -m pytest -ra tests/service/test_governance.py tests/service/test_knowledge_governance.py tests/service/test_intelligence.py
.venv/bin/python -m pytest -ra tests/service tests/entrypoints/test_entry_registry.py tests/entrypoints/test_documentation_contracts.py
```

**减法是否成功，最后看五个结果。** 日常只需四个业务工具。只做待办也能留下可信周报。一个结论只有一处发布校验。个人部署没有交接协调、批量生成或 Skill 制作执行链。已有数据、权限和可追溯来源保持完整。以上是目标验收项，尚未作为新版实现验证。

## 11. 复核条件 / When to reconsider

如果真实使用中存在多成员并发领取、必须跨进程协调外部操作、无人值守必须由服务生成报告，或多个宿主依赖服务统一投递 Skill，应把对应能力作为单独扩展评估。判断依据是具体调用、存量数据与恢复演练，不因某个模块已经写好而默认长期驻留。下一次复核安排在工单 2 完成后及首次切换收尾模式前。

**References** · [6.0 产品设计](V6_DESIGN.md) · [MCP 合同](MCP_GUIDE.md) · [当前架构](ARCHITECTURE.md) · [服务运行](V5_SERVICE_GUIDE.md) · [入口注册](../memory_center/core/foundation/entry_registry.py)
