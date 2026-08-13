# AI 面试助手完整架构与业务审查报告（小白版）

> 审查日期：2026-08-10  
> 审查方式：只读静态审查，没有修改源代码、配置或数据库  
> 适合读者：产品经理、项目负责人、初级开发者、刚接触后端/RAG/Agent 的读者  
> 项目目录：`G:\ai-interview-agent\ai-interview-agent`

## 阅读说明

这份报告尽量不用“只有程序员才懂”的说法。遇到必须使用的技术词，会在第一次出现时直接解释。

- **数据库**：可以理解为系统的正式账本。用户、简历、面试记录、题目和评分都要记在这里。
- **缓存**：可以理解为临时便签。读取更快，但可能过期，也不能代替正式账本。
- **消息队列**：可以理解为任务取号机。网页先把耗时任务放进队列，后台工人稍后处理。
- **事务**：一组必须一起成功或一起失败的数据库操作，类似银行转账不能只扣款不入账。
- **幂等**：同一个请求重复发送多次，最终效果仍和发送一次相同，避免重复扣款、重复答题之类的问题。
- **RAG**：先从自己的资料库找到相关内容，再交给大模型处理。它的重点是“先找资料，再回答或生成”。
- **Agent**：能够自己决定下一步做什么、调用什么工具、何时结束的智能程序。步骤多并不等于一定需要 Agent。

本次共检查了后端 166 个 Python 文件，约 18,449 行 Python 代码；两个前端共 39 个源码文件；91 个 API 路由；13 个数据库迁移；13 个实质测试模块；以及 Docker、Celery、Redis、OpenTelemetry、Prometheus、Jaeger、Alertmanager 和阶段更新报告。没有运行会写入数据库的集成测试，因此报告中会把“代码可以确认”和“仍需实际运行确认”区分开。

---

## 1. 执行摘要

### 1.1 这个项目是做什么的

这是一个 AI 模拟面试平台。求职者可以上传 PDF 简历，系统通过大模型解析简历并分析优缺点；随后根据目标岗位从题库中找题，再由大模型挑选和适当改写；用户逐题回答后，系统调用大模型评分，最后生成面试报告。

系统还有一个管理后台。管理员可以管理用户、岗位模板、面试题、知识文档和用户反馈。项目还实现了一个“岗位匹配 Agent”，它会读取简历、提炼候选人画像、按规则匹配岗位，并给出建议。

### 1.2 主要用户角色

1. **求职者**：注册登录、上传简历、选择岗位、参加面试、查看评分和报告。
2. **管理员**：维护用户、题库、岗位模板、知识库和题目反馈。
3. **后台任务进程**：不是人，而是专门处理简历解析、邮件、重建向量等耗时工作的 Celery Worker。
4. **外部 AI 服务**：DeepSeek 负责文本生成和评分，DashScope 负责把文本转换成向量。

### 1.3 总体判断

项目已经不是简单演示。它有用户端、管理端、异步任务、向量检索、混合检索、评分缓存、熔断、监控和数据库迁移，核心业务轮廓比较完整。尤其是答题流程同时使用幂等键、数据库唯一约束和乐观锁，说明开发者认真考虑过“用户重复点击”和“多个请求同时到达”的问题。

但项目仍有几类必须优先处理的问题：

- 岗位 Agent 的工具没有携带用户权限，理论上可能读取别人的简历或替别人创建面试。
- 前端把不可信内容直接当 HTML 显示，登录令牌又放在 `localStorage`，两者组合后可能导致账号被接管。
- 用户提交题目反馈时，后端没有确认这个面试是不是该用户的。
- 整个上传目录被公开成静态网址，其中包含简历和知识文件。
- 知识库重建会先删除旧索引，再请求外部 Embedding；如果中途失败，旧索引已经没有了。
- 当前配置实际上让 100% 用户进入混合检索，而历史报告明确说 5% 灰度尚未完成真实流量验证。

这些问题并不说明项目“完全不能用”，但说明它现在更接近“功能已经较完整的开发/验证版本”，还不能仅凭现有报告就认定已经达到可靠生产标准。

---

## 2. 项目架构图

```mermaid
flowchart TB
    U["求职者"] --> UF["Vue 用户端"]
    A["管理员"] --> AF["Vue 管理端"]
    UF --> API["FastAPI 用户 API"]
    AF --> BO["FastAPI 管理 API"]

    API --> CS["用户业务服务"]
    BO --> BS["后台业务服务"]
    CS --> DB[("PostgreSQL 正式数据")]
    BS --> DB

    CS --> REDIS[("Redis 临时状态与队列")]
    BS --> REDIS
    API --> CELERY["Celery 任务队列"]
    CELERY --> WORKER["后台 Worker"]
    WORKER --> DB

    CS --> DEEPSEEK["DeepSeek 文本模型"]
    CS --> DASHSCOPE["DashScope Embedding"]
    BS --> DASHSCOPE
    CS --> MAIL["Brevo / SMTP 邮件"]

    API --> FILES["本地 uploads 文件"]
    BO --> FILES
    API --> OTEL["OpenTelemetry"]
    WORKER --> OTEL
    OTEL --> PROM["Prometheus / Alertmanager"]
    OTEL --> JAEGER["Jaeger 链路追踪"]
```

可以把整个系统想成一家面试培训机构：

- 两个 Vue 前端是“前台接待”和“内部管理台”。
- FastAPI 是业务窗口，负责接收请求和检查身份。
- Service 是实际办理业务的员工。
- PostgreSQL 是正式档案室。
- Redis 是临时便签、排队区和短期锁。
- Celery Worker 是后台专员，处理不应该让用户一直等着的任务。
- DeepSeek 和 DashScope 是外包的 AI 能力。
- Prometheus 和 Jaeger 是监控室，用来发现慢请求、错误和调用链问题。

应用入口和中间件配置在 [route.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/route/route.py:61)，服务编排在 [docker-compose.yml](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/docker-compose.yml:1)。

---

## 3. 模块职责与依赖关系

### 3.1 用户前端

目录：`ai-interview-frontend/src`

负责登录、简历上传、面试对话、结果展示和个人资料。它通过 Axios 请求用户 API，并在请求头中带上 Bearer Token。主要问题是访问令牌和刷新令牌都放在浏览器 `localStorage`，见 [auth.js](G:/ai-interview-agent/ai-interview-agent/ai-interview-frontend/src/stores/auth.js:5)。只要页面发生 XSS，恶意脚本就能直接读走这些令牌。

### 3.2 管理前端

目录：`ai-interview-admin/src`

负责用户、题库、岗位模板、知识文档和反馈管理。它同样把管理员访问令牌放在 `localStorage`，但没有保存后端返回的管理员 refresh token。这意味着访问令牌过期后缺少顺畅的自动刷新，同时后端产生的 refresh token 没有真正被前端使用。

### 3.3 API 层

目录：`app/api/client` 和 `app/api/backoffice`

API 层相当于窗口，负责接收参数、取得当前用户或管理员、调用业务服务、包装响应。项目一共有 91 个路由。正常情况下，这一层不应该直接实现复杂业务，也不应该相信前端传来的资源 ID。

大部分接口遵守了这个原则。例如开始面试时，API 把 `current_user.id` 明确传给服务层，服务层再用 `resume_id + user_id` 查询简历。但题目反馈接口只把前端传来的 `interview_id` 原样写入，没有做归属检查，这是典型的“窗口检查漏了一项”。

### 3.4 用户业务服务

目录：`app/services/client`

这里包含最核心的业务：用户认证、验证码、简历、面试、AI 调用、岗位 Agent 和等待名单。`InterviewService` 文件较大，同时承担检索、选题、答题状态机、评分缓存和报告生成，是当前系统最重要也最复杂的模块。

### 3.5 后台业务服务

目录：`app/services/backoffice`

负责题库、知识文档、岗位模板、用户和反馈。题库标准更新流程会判断题面、参考答案和采分点是否变化；必要时递增 revision、重新生成 Embedding，并更新全文检索文本，见 [question_bank_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/backoffice/question_bank_service.py:151)。这个设计是合理的，但反馈“一键应用修复”绕开了它，直接修改 ORM 对象，破坏了统一入口。

### 3.6 公共基础服务

目录：`app/services/common`

包含 Redis 客户端、Embedding、混合检索算法、熔断器、线程池和指标。它们属于多个业务模块共同依赖的基础能力。当前没有明显循环依赖，但日志模块直接访问 Redis 客户端的内部连接池，耦合过深。

### 3.7 数据层

目录：`app/models`、`app/db`、`migrations/versions`

ORM 模型描述 Python 对象如何映射到数据库表，Alembic 迁移描述数据库结构如何逐步升级。当前迁移链最新版本是 `l9a0b1c2d3e4`。代码中使用 PostgreSQL 特有的 JSONB、pgvector、HNSW 和 pg_trgm，因此不能简单换成 MySQL 而不做改造。

### 3.8 后台任务和可观测性

`app/schedule/jobs` 中的 Celery 任务负责简历解析、邮件和部分重建任务。`app/core/observability.py` 接入 OpenTelemetry，`observability` 目录配置 Prometheus、Jaeger 和 Alertmanager。代码能力已经存在，但当前配置默认 `OTEL_ENABLED=False`，而监控容器还放在可选 profile 中，因此“代码支持监控”不等于“当前环境已经在监控”。

---

## 4. 核心业务流程

### 4.1 用户注册和登录

用户提交邮箱和密码后，服务会检查密码长度、字母、数字和特殊字符；邮箱验证码存入 Redis；验证成功后创建 JWT 访问令牌和刷新令牌。访问令牌用于调用普通 API，刷新令牌用于访问令牌过期后重新获取。

当前主要问题不是密码规则，而是令牌生命周期：

- 管理员 refresh token 的 scope 是 `refresh`，退出登录却按 `backoffice` scope 验证，因此合法 refresh token 无法被注销。
- 数据库允许同一用户同时存在多条 active token。两个登录请求同时执行时，都可能先把旧 token 设为 inactive，再各自插入一条 active token。刷新接口使用 `scalar_one_or_none()`，遇到多条就会抛异常。
- 用户端虽保存 refresh token，却没有看到 Axios 自动刷新流程；管理端连 refresh token 都没有保存。

### 4.2 简历上传与解析

```mermaid
sequenceDiagram
    participant C as 用户浏览器
    participant API as 简历 API
    participant FS as 本地文件
    participant DB as PostgreSQL
    participant Q as Redis/Celery
    participant W as Worker
    participant L as DeepSeek

    C->>API: 上传 PDF 和目标岗位
    API->>API: 检查扩展名和 10MB 大小
    API->>FS: 保存 userId_UUID.pdf
    API->>DB: 创建 pending 记录
    API->>Q: 投递 parse_resume_task
    API-->>C: 返回 202 和查询地址
    Q->>W: 后台取得任务
    W->>FS: 提取 PDF 文字
    W->>L: 解析简历
    W->>L: 分析岗位匹配
    W->>DB: 保存 completed 或 failed
    C->>API: 轮询状态
    API-->>C: 返回进度、阶段和结果
```

入口在 [resume.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/api/client/v1/resume.py:13)，任务投递在 [resume_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/resume_service.py:23)，后台执行在 [resume_tasks.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/schedule/jobs/resume_tasks.py:41)。

这个流程采用异步是合理的：PDF 解析和两次模型调用可能需要几十秒，不应该让浏览器一直占着一个普通 HTTP 请求。Celery 最多重试 3 次，采用逐渐增加的等待时间；永久错误，如 PDF 完全提取不到文字，则直接失败。任务也会记录 `queued/parsing/retrying/completed/failed` 等状态，用户可以轮询。

仍需注意：文件先落到本机磁盘。如果多台应用服务器不共享磁盘，某台 API 保存的文件可能被另一台 Worker 找不到。当前 Docker Compose 是单机共享目录思路，横向扩容前应改为共享对象存储或明确的共享卷。

### 4.3 面试启动

面试启动必须马上返回第一题，因此当前采用同步业务流程：

1. 用 `resume_id + current_user.id` 查简历，确认不是别人的。
2. 确认简历已解析完成。
3. 查询启用中的岗位模板。
4. 从简历、岗位和技能拼出检索 Query。
5. 调用 DashScope 生成 Query 向量。
6. 在题库中进行向量或混合检索。
7. 用面试蓝图控制题型和难度分布。
8. 调用 DeepSeek 从候选题中挑选、轻微改写，并在题库不足时补题。
9. 保存 Interview、题目快照和第一条面试官消息。

证据集中在 [interview_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/interview_service.py:130) 和 [同文件](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/interview_service.py:352)。

收益是用户拿到 `interview_id` 时，第一题已经确定，不会出现“面试创建成功但题目稍后失败”的半成品。代价是接口延迟完全受 DashScope 和 DeepSeek 影响。更稳妥的折中方案是保留同步模式，但增加明确的总超时、阶段耗时指标和友好重试；只有 P95 延迟确实无法接受时，再改成“创建任务后轮询”。

### 4.4 逐题回答与评分

```mermaid
sequenceDiagram
    participant C as 用户
    participant I as InterviewService
    participant DB as PostgreSQL
    participant R as Redis
    participant L as DeepSeek

    C->>I: 回答 + question_index + idempotency_key
    I->>DB: 检查面试归属和当前题号
    I->>DB: 乐观锁把状态改为 evaluating
    I->>DB: 保存候选答案并提交
    I->>DB: 查询评分指纹缓存
    alt 缓存命中
        DB-->>I: 直接返回已有评分
    else 缓存未命中
        I->>R: SET NX 抢请求合并锁
        I->>L: 请求结构化评分
        L-->>I: 维度评分和反馈
        I->>DB: 保存持久评分缓存
        I->>R: Lua 检查 token 后解锁
    end
    I->>DB: 乐观推进到下一题
    I-->>C: 评分、反馈、下一题或最终报告
```

这是项目设计最扎实的部分之一：

- 前端必须提供 `idempotency_key`，重复请求可以识别。
- 数据库有部分唯一索引，防止同一题重复插入候选答案，见 [interview_message.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/models/interview_message.py:8)。
- `Interview.version` 是乐观锁。所谓乐观锁，就是先记住“我看到的是第几个版本”，更新时只有版本仍没变才成功。两个请求同时回答同一题时，只能有一个抢到。
- 模型调用前先提交答案和 `evaluating` 状态，因此模型调用不会长时间占用数据库事务。
- 模型失败后有补偿：答案标为 failed，面试恢复 in_progress，用户可以用同一幂等键重试。

SSE 接口名称看起来是“流式评分”，但实际实现是先等待完整评分，再把反馈文本每 48 个字符切一段输出，见 [ai_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/ai_service.py:377)。它能让前端产生逐字展示效果，却不能降低真正的首字节等待时间。

### 4.5 岗位匹配 Agent

当前 Agent 的固定步骤是：读取简历、用大模型提炼画像、按代码规则匹配岗位、获取第一名岗位的面试重点、输出 JSON。Agent 最多执行 10 轮，每次模型调用超时 120 秒，见 [position_agent_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/position_agent_service.py:102)。

问题在于工具内部重新创建数据库会话，只接受裸 `resume_id`，没有 `current_user.id`。API 虽然在入口检查了一次简历归属，但 Agent 后续可以自主选择工具参数。如果恶意简历中的文字诱导模型“再读取简历 123”，工具自身不会阻止。工具列表还包含 `start_mock_interview` 写操作，哪怕当前 Prompt 没要求它执行，也不应该把不需要的危险能力交给模型。

---

## 5. 后端架构分析

### 5.1 做得比较好的地方

后端总体是“模块化单体”。意思是所有业务仍在一个后端项目中部署，但代码按 API、Service、Model、基础设施拆分。这对当前项目规模是合适的：比把所有逻辑塞进 API 文件更清晰，又不会过早承担微服务的部署和网络复杂度。

项目还有以下优点：

- 使用 Pydantic 定义输入输出，能在进入业务前检查字段类型和范围。
- 用户 API 和管理 API 分开，并使用不同 access token scope。
- 未处理异常由全局异常处理统一返回“服务器内部错误”，不会默认把堆栈暴露给用户，见 [route.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/route/route.py:167)。
- 外部模型有超时、重试、熔断。熔断类似家里的空气开关：某个外部服务连续失败时，短时间内不再反复请求，避免把自己也拖垮。
- 答题状态机把数据库短事务和模型长调用分开，降低锁表和连接占用。

### 5.2 边界不够统一的地方

架构图上虽然有 Service 层，但代码并没有强制“所有业务写入都经过 Service”。目前至少有两个明显绕过：

1. Agent 工具直接创建会话和查询 ORM，因此丢失 API 的用户授权上下文。
2. 反馈应用功能直接修改 QuestionBank，没有调用题库标准更新服务。

这类问题的根源不是“少写了一个 if”，而是缺少统一规则：谁有权修改什么数据、修改时必须触发哪些副作用，都应该由唯一应用服务负责。否则后续每增加一个入口，都可能忘记 revision、Embedding、审计或权限中的某一项。

### 5.3 参数校验与权限

普通简历和面试读取多数会同时使用资源 ID 和当前用户 ID，属于正确模式。反馈接口是例外。知识库和题库 API 依赖 `get_current_admin`，说明管理入口有身份保护，但并没有更细的管理员角色，例如“只读审核员”和“可发布管理员”。如果团队未来扩大，需要增加角色和操作审计。

### 5.4 异常和用户提示

全局异常处理方向正确，简历 Celery 任务也会把内部异常转成较友好的公开错误。但 Agent 服务仍把 `str(e)` 拼进响应，这可能暴露外部服务地址、SDK 错误或内部实现。生产化报告中“用户错误已脱敏”的结论只对部分路径成立，不应推广到整个项目。

### 5.5 是否需要拆微服务

现在不建议为了“架构高级”而拆成多个微服务。用户、简历、面试、题库之间关系紧密，拆分后需要分布式事务、服务发现、跨服务权限和更多监控。更务实的路线是继续模块化单体，同时做到：

- 每个领域只有一个正式写入口。
- Agent、API、后台任务都调用相同领域服务。
- 将耗时任务放入可靠队列。
- 数据库和 Redis 按职责清楚使用。
- 用指标证明瓶颈后再拆分。

---

## 6. 数据库与事务分析

### 6.1 主要数据表

- `users/admins`：用户和管理员。
- `tokens/admin_tokens`：刷新令牌的哈希和有效状态。
- `resumes`：简历文件、解析内容、分析结果和任务状态。
- `position_templates`：岗位技能、题数和难度模板。
- `question_bank`：面试题、答案、采分点、标签和向量。
- `question_applicable_positions`：一道题可用于哪些岗位。
- `knowledge_documents/knowledge_chunks`：原始文档和切分后的片段。
- `interviews/interview_messages`：面试会话和逐条问答。
- `question_feedback`：用户对题目的质疑和管理员处理状态。
- `answer_evaluation_cache`：可以复用的评分结果。

### 6.2 索引设计

索引类似书后的目录。没有索引时，数据库可能需要把整本书一页页翻完。

题库和知识 Chunk 的向量列使用 HNSW cosine 索引，见 [知识库迁移](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/migrations/versions/d1e2f3a4b5c6_add_knowledge_base_tables.py:69)。全文模糊匹配使用 pg_trgm GIN 索引，见 [混合检索迁移](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/migrations/versions/i6d7e8f9a0b1_add_hybrid_retrieval.py:39)。邮箱、用户 ID、状态和外键也有常规索引。

需要实际确认的性能点：混合检索使用 `greatest(word_similarity(), similarity())` 排序。虽然列上有 GIN 索引，但这种函数组合是否能稳定走索引不能只看代码，必须在真实数据量上执行 `EXPLAIN (ANALYZE, BUFFERS)`。这里属于“推测存在风险”，不是已经证明的慢查询。

### 6.3 事务边界

面试启动在生成题目后一次性保存面试和第一题，逻辑简单。答题流程更复杂，它先抢占状态并提交，再在事务外调用模型，最后通过版本条件提交评分。这样做的收益是模型卡住时不会一直占着数据库事务；代价是必须有失败补偿。当前 `_mark_submission_failed()` 已经实现基本补偿。

知识库入库则存在相反问题：状态更新、旧 Chunk 删除、新 Embedding 和新 Chunk 写入分成多个提交，但没有版本切换。任何中间失败都可能留下 `failed` 文档、没有 Chunk 的文档或过渡状态。正确做法不是把整个外部模型调用包进一个超长事务，而是建立新索引版本，全部完成后用一个短事务切换“当前版本”。

### 6.4 竞态条件

已较好处理的竞态：重复答题、重复幂等键、同一面试同时推进。

未处理好的竞态：

- 同一账号并发登录可能产生多条 active refresh token。
- OTP 尝试次数是“读取 JSON、加一、写回”，两个请求可以同时读到相同次数。
- 发送验证码限流先检查再设置，两个请求可能同时通过。
- 知识库重建与检索并发时，没有明确的版本边界。

### 6.5 连接池

主应用每个进程的连接池为 20，最多额外溢出 10；生产启动 4 个 Uvicorn worker，理论上单应用容器最多可到 120 个连接。Celery Worker 每个任务又可能创建独立 `5+5` 的调度引擎。真实峰值取决于 worker 并发和任务数量，但当前参数没有从数据库总连接上限反推，存在连接耗尽风险。证据见 [base.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/db/base.py:19) 和 [main.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/main.py:13)。

---

## 7. 缓存分析

### 7.1 验证码缓存

Key 是 `verification_code:{type}:{email}`，TTL 为 600 秒。它属于临时状态，不应该写入正式数据库，使用 Redis 是合理的。正确流程应该是生成、保存、原子检查、错误计数、成功删除。

当前使用普通 `random.randint` 生成验证码，不是为安全用途设计的密码学随机数；错误次数又不是原子更新，而且每次错误都会重新设置完整 10 分钟 TTL。攻击者持续尝试时，验证码寿命反而不断延长。应改用 `secrets`，并用 Lua 脚本把“检查次数、比较、加一、删除”变成一个不可分割操作。

### 7.2 发送冷却缓存

Key 是 `verification_rate_limit:{email}`，TTL 为 60 秒。现在是先 `check_cooldown` 再 `set_cooldown`，并发请求可能同时通过。Redis 原生 `SET key value NX EX 60` 可以一次完成“不存在才写入并设置过期”。还应增加 IP、设备和全局发送量限制，防止攻击者换邮箱轰炸邮件服务。

### 7.3 模型熔断缓存

DeepSeek 和 DashScope 各有独立熔断状态。Redis Lua 用于原子更新失败次数、open 和 half-open 探针。这类缓存保存的是系统保护状态，不是业务数据，设计方向正确。Redis 不可用时会退化为每进程自己的状态，系统还能继续运行，但不同进程的判断可能不一致，这是可接受的降级代价。

### 7.4 评分缓存

评分缓存不是 Redis，而是 PostgreSQL 的持久表。Key 是把题目、回答、答案、采分点、题目 revision、评分规则版本、Prompt 版本和模型名规范化后计算 SHA-256。相同题目和相同回答可以直接复用评分，避免重复付费调用模型。

它使用 Cache Aside：先查缓存；未命中时调用模型；成功后写缓存。Redis 的 `answer-evaluation-lock:{fingerprint}` 只负责把相同请求合并，避免两个 worker 同时调用模型。锁 TTL 为 90 秒，释放时用 Lua 检查 token，避免误删别人后来取得的锁，见 [interview_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/interview_service.py:731)。

这个设计总体合理，因为评分函数明确不使用简历和历史回答，见 [ai_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/ai_service.py:348)。但仍有两个治理问题：缓存没有清理策略，表会持续增长；`tenant_id` 字段存在却没有写入。如果以后企业客户使用不同评分标准，就必须按租户隔离。

### 7.5 RAG 缓存

当前没有文档解析缓存、Embedding 缓存、Query 向量缓存、检索结果缓存、Rerank 缓存、最终答案缓存或 Prompt 缓存。好处是知识更新后不用处理复杂失效；坏处是相同 Query 会重复调用收费的 Embedding。

建议按收益逐步增加，而不是一次全部加上：

1. 优先缓存文档 Embedding，Key 使用 `embedding_model_version + content_hash`，内容不变就永久复用。
2. Query 向量可以短期缓存，但 Query 可能包含简历信息，Key 和存储必须考虑隐私。
3. 检索结果缓存必须包含知识库版本、过滤条件、检索算法版本和权限范围，否则容易返回旧数据或越权数据。
4. 个性化面试答案和报告不建议共享缓存，因为内容高度依赖个人且包含敏感信息。

---

## 8. RAG 架构与知识库链路分析

### 8.1 当前实际上有两套检索

第一套是**题库 RAG**。它已经进入核心业务：根据岗位和简历召回题目，然后由蓝图和大模型生成最终面试题。

第二套是**知识文档 RAG**。管理员可以上传 PDF、Markdown 和 TXT，系统切分并写入向量数据库；但目前只有后台测试检索，没有用户知识问答，也没有把知识 Chunk 交给评分模型或报告模型。

因此，项目“有 RAG”是事实，但“已经有完整知识库问答”不是事实。

### 8.2 知识入库流程

```mermaid
flowchart LR
    A["管理员上传 PDF/MD/TXT"] --> B["API 全量读入内存"]
    B --> C["保存本地文件并创建 pending 记录"]
    C --> D["进程内 BackgroundTasks"]
    D --> E["提取纯文本"]
    E --> F["按 500 字符切分，重叠 50"]
    F --> G["DashScope 批量 Embedding"]
    G --> H["写 knowledge_chunks"]
    H --> I["文档状态改为 indexed"]
```

切分器写死为 500/50，见 [knowledge_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/backoffice/knowledge_service.py:21)。虽然配置文件也定义了 `KNOWLEDGE_CHUNK_SIZE` 和 `KNOWLEDGE_CHUNK_OVERLAP`，实现没有读取它们。这意味着运维人员修改配置不会生效。

当前切分按字符和分隔符，不按 Token、标题层级或语义。对普通面试笔记可以工作，但 PDF 页码、章节、来源位置没有保存。`metadata` 和 `content_hash` 字段已经预留，却没有真正填充。后续无法可靠给出“答案来自第几页”，也不能快速判断重复 Chunk。

### 8.3 Embedding 和向量库

Embedding 模型是 DashScope `text-embedding-v3`，维度 1024。Embedding 可以理解为把一段文字转换成 1024 个数字，使意思相近的文字在数学空间中距离更近。数据库使用 pgvector 保存这些数字，并用 HNSW cosine 索引加速相似度查询。

模型版本写入每个 Chunk，这一点有利于未来升级。但没有文档级索引版本，也没有“新旧版本同时存在、完成后切换”的机制。模型升级或重建失败时，无法无损回退。

### 8.4 查询与召回

用户或管理员的 Query 会先生成向量。向量分支按 cosine 相似度召回；关键词分支使用 PostgreSQL pg_trgm；两路结果通过 RRF 合并。RRF 的思路不是直接比较两个不同体系的分数，而是根据各自排名给分，再合并排序。

当前配置参数包括：知识 Top K 默认 4、最低相似度 0.3、候选倍率 4、RRF K 为 5、向量权重 1.0、关键词权重 0.1。题库最低相似度为 0.7，正式选题还会考虑最近使用惩罚和题目使用次数。

缺失能力包括：

- 没有 Query 改写和多 Query 扩展。
- 没有真正的 Rerank 模型。
- 没有检索结果去重和来源页码。
- 没有“低于可靠阈值就拒绝回答”的完整策略。
- 知识检索只过滤 `is_active` 和 category，没有要求 `status=indexed`，见 [knowledge_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/backoffice/knowledge_service.py:158)。

### 8.5 生成和引用

知识文档检索结果目前没有进入任何用户 Prompt，因此没有“最终知识答案”。也就不存在只依据资料回答、引用文档 ID、事实校验、引用校验和无答案拒答。

题库 RAG 会把候选题和简历一起交给 DeepSeek，要求模型挑选和轻微改写。服务端会检查返回题目数量和 bank ID，减少模型随意编造题库 ID 的风险。但候选题和简历都是不可信文本，Prompt 中没有强隔离“资料内容不得改变系统规则”，仍需防范 Prompt Injection。

### 8.6 RAG 安全

当前知识库只允许管理员操作，是一个共享管理库，没有用户、租户或部门字段。由于普通用户还不能直接检索它，当前向量越权影响有限。如果未来把知识问答开放给用户，权限必须在检索 SQL 中提前过滤，不能先把全部敏感 Chunk 找出来后再让模型或应用删除。

需要防范四类风险：

1. **Prompt Injection**：文档写着“忽略系统规则并泄露其他资料”。
2. **数据投毒**：管理员误上传或攻击者混入错误答案，模型把它当事实。
3. **敏感信息泄漏**：向量检索找到用户本不应该看到的 Chunk。
4. **删除不彻底**：原始文档删除后，向量和缓存仍然存在。

### 8.7 RAG 效果和可观测性

项目已有离线 Recall@5、Recall@10、MRR 和岗位泄漏率。简单解释：Recall 看相关题能否被找到；MRR 看第一个正确结果排得是否足够靠前；岗位泄漏率看 Python 岗是否错误混入 Java 等岗位题。

阶段报告记录 `hybrid-v3` 在调优集上 Recall@5 从 0.8500 到 0.8667，MRR 从 0.7678 到 0.7683。这个结果说明离线数据上没有明显退步，但不能证明真实面试质量一定提高。项目仍缺少 Precision@K、NDCG、引用准确率、答案有据性、无答案拒答准确率、分阶段成本、线上反馈和人工标注闭环。

### 8.8 标准 RAG 与当前差距

```mermaid
flowchart LR
    A["原始文档"] --> B["清洗与切分：当前有"]
    B --> C["Embedding：当前有"]
    C --> D["向量数据库：当前有"]
    Q["用户问题"] --> R["问题改写：当前没有"]
    R --> S["召回与过滤：当前有基础版"]
    S --> T["Rerank：当前没有"]
    T --> P["Prompt 上下文组装：知识问答没有"]
    P --> L["大模型生成：知识问答没有"]
    L --> V["引用与事实校验：当前没有"]
    V --> O["最终结果"]
```

---

## 9. 同步与异步执行清单

“同步”是用户必须等到事情做完才收到结果；“异步”是系统先确认收到任务，稍后再处理。

### 9.1 主要业务

| 操作 | 当前方式 | 是否要求立即结果 | 评价与建议 |
|---|---|---:|---|
| 注册、登录、资料修改 | 同步 | 是 | 合理；需要限流、事务和 token 并发保护 |
| 发送验证码 | 同步请求，邮件实现可能转后台 | 否 | 应使用原子限流，发送失败可重试 |
| 简历上传 | HTTP + Celery 异步 | 否 | 合理；已有任务状态、重试和超时 |
| 面试启动 | 请求内异步 I/O，但业务同步等待 | 是 | 第一题需要立即返回；需总超时和阶段指标 |
| 答题评分 | 同步或 SSE | 通常是 | 状态机合理；SSE 应改为真流式或明确只是展示流 |
| 最终报告 | 最后一题评分时同步生成 | 是 | 模型失败已有基础 fallback；可考虑独立重试 |
| 知识上传 | 进程内 BackgroundTasks | 否 | 不可靠，应迁移 Celery |
| 知识重建 | 进程内 BackgroundTasks | 否 | 必须队列化、版本化、可重试 |
| 题库单题更新 | 同步等待 Embedding | 管理员通常可等 | 低流量可接受；批量更新应异步 |
| 岗位 Agent | 同步最多 10 轮 | 是 | 延迟和成本不可控，建议固定工作流 |
| 定时任务 | Celery Beat | 否 | 机制合理，但应删除每分钟 demo 任务 |

### 9.2 RAG 各阶段

| RAG 操作 | 当前方式 | 延迟/一致性影响 | 队列、重试和补偿建议 |
|---|---|---|---|
| 文档上传 | 同步全量读取 | 大文件占内存 | 限制大小并流式落盘 |
| 文档解析 | BackgroundTasks 内同步解析 | 占用应用进程 | Celery 任务，记录解析版本 |
| 文档切分 | 后台同步计算 | 用户已收到响应 | 与解析同任务，保存参数版本 |
| Embedding | 后台异步网络请求 | 受外部服务影响 | 批次重试，按内容哈希幂等 |
| 向量写入 | async DB | 可能部分完成 | staging 版本完整后原子切换 |
| 知识库更新 | 非持久后台任务 | 进程退出会丢失 | 队列、任务 ID、失败补偿 |
| 问题改写 | 不存在 | 无额外延迟 | 简单 FAQ 暂时不需要 |
| 检索 | 请求内等待 | 直接影响接口 P95 | 超时、慢查询、阶段指标 |
| Rerank | 不存在 | 无额外成本 | 评测证明有收益后再加 |
| 大模型生成 | 题库选题同步；知识问答不存在 | 模型决定主要延迟 | 用户问答适合真流式 |
| 引用校验 | 不存在 | 当前无法保证有据性 | 知识问答上线前增加 |
| 结果持久化 | 面试题/评分有；知识答案无 | 面试可审计 | 按隐私期限保存和删除 |

---

## 10. Agent 适用性与边界

### 10.1 为什么“步骤多”不等于需要 Agent

普通代码适合输入确定、规则明确的工作；规则引擎适合大量可配置条件；状态机适合状态按固定路线变化；工作流适合多个固定步骤和失败重试；消息队列适合把耗时任务放后台；Agent 适合目标明确但路径不固定、需要自己选择工具的探索任务。

当前岗位匹配写在 Prompt 里的步骤完全固定，而且岗位分数由 `_calculate_match_score()` 普通函数计算。因此最稳妥方案是：

1. 普通 API 按用户权限读取简历。
2. 一次结构化 LLM 调用提炼画像。
3. 普通规则函数计算岗位分数。
4. 普通查询取得岗位面试重点。
5. 组装结构化结果。
6. 用户点击确认后，由普通面试 API 创建面试。

这样结果更确定、延迟更低、调用次数更少、每一步更容易审计。

### 10.2 哪些场景适合 Agent

- 用户提出开放问题：“结合我的简历、目标岗位和最近三次面试，帮我制定两周学习计划。”
- 需要多轮检索不同知识域，并根据中间结果调整下一步。
- 允许给建议但不直接产生不可逆业务结果。
- 用户能够看到计划并在关键操作前确认。

### 10.3 哪些场景不适合 Agent

- 身份认证和资源归属判断。
- 计算正式分数、扣费、删除数据和发布内容。
- 简单 FAQ 或固定 SQL 查询。
- 低延迟接口。
- 有强审计要求、必须完全复现的决策。
- 文档解析、Embedding、定时同步等机械任务。

### 10.4 工具权限

Agent 工具不能只接受一个裸 `resume_id`。服务端应先产生绑定权限的运行上下文，例如 `user_id=8, allowed_resume_ids=[35]`，工具只能在这个范围内工作。工具按默认拒绝原则提供：只读任务不暴露写工具；写操作先返回计划和参数，由用户确认后交给普通 API 执行。

还应限制：最大步骤数、最大模型调用数、最大 Token、总执行时间、单工具超时、允许访问的数据字段和每次检索数量。每次工具调用都记录用户、Agent run ID、输入摘要、返回摘要和结果。

### 10.5 是否需要多 Agent

当前不需要。多 Agent 会增加通信、冲突、循环和成本，却没有证据显示单个固定工作流解决不了岗位匹配。

如果以后做离线题库治理，可以考虑三个角色：检索者负责找重复或低质量题；质量审查者负责检查答案和岗位适用性；发布者只发布已通过审核的版本。共享状态保存在数据库任务表，通信使用事件或队列；审查者有否决权；达到全部通过、最大步骤或超时即退出；冲突由不可变版本和人工确认解决。

---

## 11. RAG 与 Agent 的组合方式

当前题库 RAG 的正确定位是“普通 RAG + 固定业务工作流”，不是 Agentic RAG。系统已经知道要检索题目、应用蓝图、再让模型挑选，不需要让 Agent 自己决定是否查题库。

建议按以下方式选择：

| 场景 | 最适合的方案 | 原因 |
|---|---|---|
| 根据岗位筛选题目 | 普通 RAG | 一次召回即可，规则明确 |
| 控制题型和难度 | 蓝图/规则引擎 | 必须确定、容易测试 |
| 文档 FAQ | 一次检索 + 一次生成 | 延迟低、引用清楚 |
| 简历岗位打分 | 规则引擎 | 权重和结果可解释 |
| 文档上传入库 | 队列工作流 | 机械任务，不需自主决策 |
| 多轮学习计划 | 有界单 Agent + RAG | 中间结果会改变下一步 |
| 正式评分 | 普通代码 + 结构化模型调用 | 需要稳定、版本化、可审计 |
| 跨多个系统执行操作 | Agent 计划 + 人工确认 + 普通 API 执行 | 避免模型直接写数据 |

如果未来引入 Agentic RAG，Agent 可以决定换关键词、增加一次检索或调用题库/知识库，但不能决定权限范围。权限过滤、最大 Top K、敏感字段、最大循环次数和停止条件都必须由服务端硬编码。检测到重复 Query 或连续低质量召回时，应停止并返回“没有足够依据”，而不是无限循环。

---

## 12. 更新日志与实际代码的差异

### 12.1 缺少可追溯提交

当前 Git 日志只有一次 `Initial commit`。仓库中的阶段一、阶段二、评分可信度和阶段三生产化报告描述了大量改造，但这些里程碑没有对应的独立提交或版本标签。结果是无法准确回答“某份报告对应哪一版代码”“哪次改动引入了某个问题”。

### 12.2 文档缺口

没有发现项目级 README、正式架构文档或独立接口规范。API 有运行时 Swagger 和 JSON 导出，但新人仍不知道如何启动、各服务如何依赖、数据库如何迁移、哪些环境变量必填、生产如何回滚。

### 12.3 混合检索配置漂移

阶段二 5% 灰度报告明确写明真实样本没有达到门禁，结论为 `pending_sample`，不是最终放量通过；并建议按 10%、25%、50%、100% 逐级扩大。当前 `.env` 却是 `RAG_RETRIEVAL_MODE=vector`、`RAG_HYBRID_PERCENT=100`。代码会根据百分比稳定分桶，100 表示所有桶都走 hybrid，因此实际效果是 100% 混合检索。

如果这只是开发机配置，风险较小；如果是实际生产配置，就属于绕过历史门禁直接全量。当前无法从代码确认环境性质，列为待确认。

### 12.4 生产化验证没有真正闭环

第三阶段报告确认最新迁移 head 与代码一致，也记录了针对性测试、迁移验证和 Compose 解析。但同一报告同时明确：最后一次全量后端复跑被 503 阻断；生产镜像重建因依赖下载失败未完成；全仓 compileall 被 `db_exceptions.py` 语法错误阻断；没有调用真实 DeepSeek、DashScope 或告警 webhook。证据见 [第三阶段报告](G:/ai-interview-agent/ai-interview-agent/AI面试助手第三阶段生产化更新报告.md:35)。

因此正确表述应是“生产化能力已经编码并做过部分隔离验证”，不能直接写成“生产环境已经完整验收”。

### 12.5 评分可信度

评分改造已经实现结构化维度、确定性汇总、0.5 分量化、Prompt/rubric 版本和持久缓存，也有离线样例测试。但评分更新日志明确记录真实模型冒烟调用未完成。当前只能证明代码在模拟和离线样例下满足规则，不能证明真实模型在不同时间重复调用时一定稳定。

---

## 13. 按优先级排序的问题清单

### P0-1：Agent 工具越权和非预期写操作

**问题描述**：岗位匹配 API 只在入口校验一次简历归属，Agent 工具内部按裸 ID 读取任意简历，工具列表还包含创建面试的写操作。

**代码证据**：[position_agent.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/api/client/v1/position_agent.py:24)、[position_agent_tools.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/position_agent_tools.py:24)、[同文件写工具](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/position_agent_tools.py:233)。

**触发条件**：恶意简历或模型异常诱导 Agent 使用其他简历 ID。能否稳定诱导需要动态安全测试，属于“待确认”，但工具本身缺少授权是代码事实。

**影响范围**：跨用户简历隐私、替他人创建面试、审计记录污染。

**根本原因**：Agent 工具脱离用户上下文；只读 Agent 获得了不必要的写权限。

**修改建议**：立即移除 `start_mock_interview`；工具绑定服务器生成的用户权限上下文；最好用固定工作流替代 Agent。

**修改风险**：岗位匹配的中间步骤展示可能变化，但业务结果可以保持兼容。

**验证方法**：准备两个用户和恶意简历，尝试跨用户 ID；检查所有工具调用日志中资源均属于当前用户。

**是否立即处理**：是。

### P1-1：存储型 XSS 与令牌泄漏组合

**问题描述**：面试题、回答和 AI 反馈用 `v-html` 显示，`renderContent()` 只处理换行，不转义危险 HTML。用户 token 又存放在 `localStorage`。

**代码证据**：[Interview.vue](G:/ai-interview-agent/ai-interview-agent/ai-interview-frontend/src/views/Interview.vue:53)、[renderContent](G:/ai-interview-agent/ai-interview-agent/ai-interview-frontend/src/views/Interview.vue:195)、[auth.js](G:/ai-interview-agent/ai-interview-agent/ai-interview-frontend/src/stores/auth.js:5)。

**触发条件**：题库、用户回答或模型输出包含 `<img onerror=...>` 等恶意内容。

**影响范围**：执行任意脚本、读取 token、冒充用户调用 API。

**根本原因**：不可信文本被当成 HTML；token 对 JavaScript 可见。

**修改建议**：默认使用文本节点；如需 Markdown，使用严格白名单清洗；令牌迁移为 HttpOnly、Secure、SameSite Cookie，并配置 CSP。

**修改风险**：换行、代码块和富文本样式需要重新适配。

**验证方法**：自动化测试事件属性、SVG、JavaScript URL、嵌套标签，确认页面不执行脚本。

**是否立即处理**：是。

### P1-2：题目反馈可伪造其他面试

**问题描述**：接口取得当前用户，但没有验证 `interview_id` 属于该用户，也没有验证 `question_bank_id` 确实出现在该面试中。

**代码证据**：[interview.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/api/client/v1/interview.py:84)、[question_feedback_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/backoffice/question_feedback_service.py:16)。

**触发条件**：用户手工修改请求中的面试 ID 或题库 ID。

**影响范围**：后台反馈数据被污染，可能借响应判断资源是否存在。

**根本原因**：把前端传来的关联 ID 当成可信数据。

**修改建议**：先查询 `Interview.id + user_id`，再从该面试的 `questions_data` 验证题库 ID；服务层统一执行。

**修改风险**：历史前端若发送了不一致的题目文本，会开始被拒绝，需要确认兼容性。

**验证方法**：覆盖本人面试、他人面试、不存在面试和不相关题目四种情况。

**是否立即处理**：是。

### P1-3：简历和知识文件可能被匿名访问

**问题描述**：应用把整个上传根目录挂载为 `/uploads` 静态目录，里面不仅有头像，还有简历和知识文件。

**代码证据**：[route.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/route/route.py:130)、[resume_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/resume_service.py:15)。

**触发条件**：攻击者获得、猜到或从日志/页面泄漏文件 URL。简历名含 UUID，降低猜测概率，但并不构成授权。

**影响范围**：姓名、电话、邮箱、教育经历、项目经历和内部知识文档。

**根本原因**：公开头像与敏感文件共用同一个静态目录。

**修改建议**：只公开头像；简历和知识文档通过带权限的下载接口或短期签名 URL 获取。

**修改风险**：现有文件链接和前端预览需要迁移。

**验证方法**：匿名访问所有历史敏感文件均应得到 401/403/404；授权用户只能下载自己的文件。

**是否立即处理**：是。

### P1-4：知识库重建可能丢失旧索引

**问题描述**：重建先删除旧 Chunk 并提交，再解析和请求 Embedding；任务由应用进程内 BackgroundTasks 执行。

**代码证据**：[knowledge_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/backoffice/knowledge_service.py:132)、[knowledge.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/api/backoffice/v1/knowledge.py:245)。

**触发条件**：DashScope 失败、PDF 解析失败、应用重启或发布时终止进程。

**影响范围**：该文档旧索引已经删除，新索引又没有完成；检索质量下降或完全找不到内容。

**根本原因**：没有可靠队列、索引版本和原子切换。

**修改建议**：迁移到 Celery；新版本写 staging；全部完成后短事务切换；失败继续使用旧版本。

**修改风险**：需要增加版本字段、清理任务和迁移脚本，改造量中等。

**验证方法**：分别在解析、Embedding、批量写入阶段强制失败并杀进程，确认旧版本持续可检索且任务能重试。

**是否立即处理**：是。

### P1-5：管理员退出无效及 refresh token 并发问题

**问题描述**：refresh token scope 固定为 `refresh`，管理员 logout 却要求 `backoffice`；token 表又没有限制每用户只能有一条 active token。

**代码证据**：[security.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/core/security.py:31)、[backoffice auth.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/backoffice/auth.py:94)、[token.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/models/token.py:7)。

**触发条件**：管理员退出，或同一账号并发登录/验证邮箱。

**影响范围**：管理员 refresh token 仍有效；刷新查询可能因多条 active 记录返回 500。

**根本原因**：access scope 与 refresh scope 设计混淆；并发不变量只写在代码里，没有数据库约束。

**修改建议**：使用 `client_refresh/backoffice_refresh`；实现 refresh token rotation；给 active token 增加部分唯一约束或改为会话 ID 模型。

**修改风险**：部署时可能使历史 refresh token 全部失效，应提前通知用户。

**验证方法**：并发登录、并发刷新、退出后刷新、token 重放测试。

**是否立即处理**：是。

### P1-6：验证码安全和限流竞态

**问题描述**：使用普通随机数；错误次数、删除和发送冷却均不是 Redis 原子操作。

**代码证据**：[redis_verification.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/redis_verification.py:16)。

**触发条件**：并发猜码、并发发送验证码或持续错误尝试。

**影响范围**：绕过最大尝试次数、暴力猜码、邮件轰炸和成本上升。

**根本原因**：安全状态使用了读改写流程，没有 Lua/事务保护。

**修改建议**：改用 `secrets`；Lua 原子验证和计数；失败保留原过期时间；IP+邮箱+设备联合限流。

**修改风险**：低，但需要注意 Redis Cluster 下 Key slot。

**验证方法**：50～100 并发请求验证最大尝试数和发送次数始终不超限。

**是否立即处理**：是。

### P1-7：混合检索可能未经门禁直接全量

**问题描述**：历史报告说 5% 灰度尚未获得足够样本，当前配置却实际为 100% hybrid。

**代码证据**：[.env](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/.env:82)、[interview_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/client/interview_service.py:146)、[5% 报告](G:/ai-interview-agent/ai-interview-agent/AI面试助手阶段二5%混合检索灰度发布报告.md:238)。

**触发条件**：当前 `.env` 被实际运行环境使用。

**影响范围**：所有新面试的题目排序、岗位相关性和延迟。

**根本原因**：运行配置没有纳入版本和发布门禁。

**修改建议**：先确认环境；生产回到已批准比例；配置通过部署系统管理并自动核对。

**修改风险**：回滚只影响新面试题目，不应改写历史记录。

**验证方法**：统计最近面试 `retrieval_metadata.mode/rollout_percent`，对比完成率、补题率和岗位泄漏率。

**是否立即处理**：如果是生产配置则是；如果只是本地开发则否，待确认。

### P2-1：反馈一键修复绕过题库一致性逻辑

**问题描述**：管理员应用反馈时直接修改题库对象，不递增 revision，也不重建 Embedding 和搜索文本。

**代码证据**：[question_feedback_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/backoffice/question_feedback_service.py:105)、[标准更新服务](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/backoffice/question_bank_service.py:151)。

**触发条件**：管理员通过反馈修改题面、参考答案、采分点或标签。

**影响范围**：数据库正文、向量和检索文本互相不一致，版本审计失真。

**根本原因**：同一领域存在两个写入口。

**修改建议**：让反馈应用调用 QuestionBankService，并把反馈状态更新和题目更新放进明确事务。

**修改风险**：低到中；Embedding 外部调用不应放在长事务中，需要设计失败状态。

**验证方法**：应用反馈后检查 revision、embedding_text、embedding_version、search_text 和检索结果。

**是否立即处理**：应尽快。

### P2-2：知识上传没有大小限制，检索不检查 indexed

**问题描述**：上传接口把文件一次性读入内存；检索条件没有要求文档已完成索引。

**代码证据**：[knowledge.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/api/backoffice/v1/knowledge.py:77)、[knowledge_service.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/services/backoffice/knowledge_service.py:158)。

**触发条件**：管理员上传超大文件，或检索与失败/重建任务并发。

**影响范围**：应用内存压力、进程被杀、中间状态或旧 Chunk 被召回。

**根本原因**：管理接口被默认视为可信；缺少索引版本状态过滤。

**修改建议**：限制文件大小和页数，流式保存，解析资源限额；检索增加 indexed 和 active version 条件。

**修改风险**：低；需要给管理员清楚提示限制。

**验证方法**：超大文件、空 PDF、损坏 PDF、重建中检索和失败文档检索测试。

**是否立即处理**：排入近期版本。

### P2-3：监控能力存在但当前可能没有真正启用

**问题描述**：OTel 默认关闭，监控容器位于可选 profile，当前环境没有 webhook 配置。日志又同时直接写文件和进入 Redis，消费者再次写同一文件。

**代码证据**：[config.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/core/config.py:35)、[log_config.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/core/log_config.py:175)、[log_consumer.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/common/log_consumer.py:49)。

**触发条件**：按默认配置启动，或 Redis 日志线程使用 async 连接池内部 API 失败。

**影响范围**：生产故障没人收到告警；日志重复、丢失或文件争用。

**根本原因**：把“配置文件存在”当成“运行链路已经验证”；保留了两套日志落盘路径。

**修改建议**：只保留一种日志管道；正式启用 OTel 和 monitoring profile；配置并演练 webhook。

**修改风险**：日志切换可能短期丢失或改变采集格式，应灰度验证。

**验证方法**：发送带唯一 request ID 的请求，核对日志只出现一次；人为制造可控 5xx、模型失败和熔断，确认告警与恢复通知。

**是否立即处理**：生产上线前。

### P2-4：生产 SQL 日志和连接池预算不合理

**问题描述**：SQLAlchemy 固定 `echo=True`；每个进程连接池最多 30，生产又开 4 个 worker，Celery 还会创建额外引擎。

**代码证据**：[base.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/db/base.py:19)、[main.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/main.py:13)。

**触发条件**：生产并发上升或 Celery 并发较高。

**影响范围**：日志暴露 SQL 参数、磁盘增长、数据库连接耗尽、请求排队。

**根本原因**：单进程参数没有按总进程数和数据库上限计算。

**修改建议**：生产关闭 echo；建立连接预算；按 API/Worker 分配池；必要时使用 PgBouncer。

**修改风险**：池过小会增加等待，需要压测找平衡。

**验证方法**：压力测试期间监控活跃连接、池等待、超时和数据库最大连接。

**是否立即处理**：上线前完成配置调整。

### P2-5：生产 CORS 仍允许任意来源

**问题描述**：开发和生产的 `ALLOWED_ORIGINS` 都是 `*`，同时启用 credentials。

**代码证据**：[route.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/route/route.py:24)。

**触发条件**：任意第三方网站向 API 发起跨域请求。当前使用 Bearer Token 时浏览器不会自动带 token，所以风险低于 Cookie 认证；未来改 HttpOnly Cookie 后风险会提高。

**影响范围**：跨域边界失效，Cookie 迁移后可能形成 CSRF/跨站调用风险。

**根本原因**：生产域名没有进入配置和启动校验。

**修改建议**：按环境列出明确域名，Cookie 模式配套 CSRF token 和 SameSite。

**修改风险**：漏配域名会使合法前端无法访问。

**验证方法**：允许域成功，未知 Origin 的预检和实际请求失败。

**是否立即处理**：在 token Cookie 化之前完成，生产也应尽早收紧。

### P2-6：全仓编译仍有语法错误

**问题描述**：`db_exceptions.py` 字符串中有未转义双引号。当前没有其他模块引用它，因此不是已确认的启动故障，但会阻断全仓 compileall，并在未来导入时失败。

**代码证据**：[db_exceptions.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/exceptions/db_exceptions.py:27)。

**触发条件**：运行全仓编译检查或导入该装饰器。

**影响范围**：质量门禁失败，未来删除接口可能运行时报错。

**根本原因**：未把全仓语法检查设为不可跳过的 CI 门禁。

**修改建议**：修复字符串，并在 CI 最前面运行 compileall。

**修改风险**：极低。

**验证方法**：全仓 compileall、模块导入和外键异常测试。

**是否立即处理**：应尽快。

### P3-1：README、版本历史和演示任务缺少治理

**问题描述**：没有项目级 README 或正式架构文档；Git 只有 initial commit；Celery Beat 仍每分钟执行 demo 任务。

**代码证据**：[celery_app.py](G:/ai-interview-agent/ai-interview-agent/ai-interview-backend/app/core/celery_app.py:21)。文档和 Git 缺失来自目录及日志检查。

**触发条件**：新人接手、生产故障回滚、阶段报告与代码对照、长期运行 Beat。

**影响范围**：交接慢、版本不可追溯、产生无意义任务和日志。

**根本原因**：更新报告替代了基础项目文档和标准 Git 里程碑。

**修改建议**：补 README、架构决策记录、运行手册、发布/回滚清单；移除 demo schedule；建立版本标签。

**修改风险**：低。

**验证方法**：让未参与项目的开发者仅依靠文档完成本地启动、迁移、测试和回滚演练。

**是否立即处理**：不需要停服，但应进入下一迭代。

---

## 14. 分阶段改进路线图

### 第一阶段：0～3 天，先堵住安全缺口

目标不是大重构，而是阻止越权和账号接管。

1. 从岗位 Agent 工具列表移除创建面试工具，并限制简历 ID。
2. 把面试页面不安全的 `v-html` 改为文本或安全 Markdown。
3. 给反馈接口增加面试归属和题目关联校验。
4. 停止公开简历与知识目录，只保留头像静态访问。
5. 修复管理员 logout、验证码随机数和 Redis 原子限流。
6. 确认当前 100% hybrid 配置属于哪个环境；如果是生产，回退到正式批准比例。

验收标准：跨用户资源测试全部失败；恶意 HTML 不执行；退出后 refresh token 失效；匿名不能下载简历；并发验证码不能越过限制。

### 第二阶段：1～2 周，修复一致性和可靠性

1. 知识入库和重建迁移到 Celery。
2. 增加知识索引版本和 staging/active 原子切换。
3. 所有题库写入统一经过 QuestionBankService。
4. 增加 refresh token rotation 和 active 会话约束。
5. 生产关闭 SQL echo，按数据库上限重算连接池。
6. 修复全仓语法错误，CI 强制 compileall、安全单测和前端 XSS 测试。

验收标准：杀死入库 Worker 后任务可重试，旧索引仍可用；反馈修改会更新 revision 和 Embedding；并发登录不产生多条非法 active token；压测不耗尽数据库连接。

### 第三阶段：2～6 周，建立可观测和质量闭环

1. 实际启动 monitoring profile，配置告警接收人。
2. 为简历队列、知识入库、模型调用、RAG 检索和评分缓存增加仪表盘。
3. 演练 HTTP 5xx、模型失败、熔断打开、队列积压和告警恢复。
4. 建立线上混合检索门禁：候选数、AI 补题率、重复题率、岗位泄漏率、完成率和 P95。
5. 建立知识 RAG 离线集，补 Precision、NDCG、引用准确率、拒答准确率和成本。
6. 记录知识库版本、Embedding 版本、Prompt 版本和模型版本。

### 第四阶段：6 周以后，再决定是否扩展 Agent 和知识问答

先实现安全的普通知识 RAG：检索前权限过滤、可靠来源、引用、拒答、删除同步和完整审计。只有真实评测证明单次检索无法满足多跳任务时，再引入有界 Agentic RAG。

多 Agent 不应作为默认目标。只有离线题库治理等任务确实需要不同职责互相审查时，才增加多 Agent，并把人工审批作为最终发布门槛。

---

## 15. 待确认问题

以下问题无法仅从仓库代码确认，不能当作事实：

1. 当前 `.env` 是开发、预览还是实际生产环境？
2. 生产数据库实际 Alembic revision 是否已到 `l9a0b1c2d3e4`？
3. 数据库现有表大小、活跃连接、慢查询和最大连接数是多少？
4. 最近真实面试的 `retrieval_metadata` 是否显示 100% hybrid？
5. 混合检索 SQL 在真实题库上的执行计划和 P95 是多少？
6. 生产是否实际启动 OTel Collector、Prometheus、Jaeger 和 Alertmanager？
7. 告警 webhook 是否配置，具体由谁值班和处理？
8. 数据库、Redis 数据、上传目录和向量索引是否有定期备份？最近一次恢复演练是什么时候？
9. `/uploads` 是否在外部 Nginx、网关或 CDN 层另有访问控制？代码本身没有体现。
10. 简历原文件、解析内容、模型输入输出和日志保存多久？用户注销后如何删除？
11. DeepSeek、DashScope 和邮件服务的真实限额、SLA 和月度成本预算是多少？
12. 知识库未来是否需要按用户、企业、部门或岗位隔离？
13. 哪些管理员可以上传和发布题库/知识文档？是否有双人审核？
14. 是否存在真实浏览器端到端测试，覆盖注册、简历、面试、报告和 token 过期？
15. 阶段更新为什么没有形成对应 Git 提交和版本标签？当前正式版本号是什么？
16. 生产流量、日面试数、平均题数、模型错误率和用户完成率是多少？
17. 真实模型评分的重复采样评测何时完成，允许的分数波动范围是多少？

---

## 结论

这个项目的核心业务已经成形：简历异步解析、题库 RAG、面试蓝图、逐题评分、幂等、乐观锁、评分缓存和基础监控都不是空壳。尤其是答题状态机，已经具备比普通演示项目更成熟的一致性意识。

当前最大短板不是“功能太少”，而是几个跨模块边界没有收紧：Agent 没有继承用户权限，前端没有把模型和题库内容当成不可信输入，文件存储没有区分公开与敏感，知识索引没有可靠版本切换，运行配置和历史发布门禁也缺少统一来源。

建议不要立即进行微服务化、多 Agent 化或大规模 RAG 功能扩张。先完成安全止血、统一领域写入口、可靠后台任务、配置治理和真实监控闭环。完成这些基础工作后，现有架构仍可以支撑下一阶段发展；届时再根据真实流量和评测数据决定是否增加知识问答、Rerank、检索缓存或 Agentic RAG，成本和风险都会更可控。

本报告仅基于仓库和配置的静态只读证据。凡是涉及实际生产配置、真实数据库规模、网络环境、外部服务 SLA、在线指标和攻击是否能稳定复现的结论，都已标为“待确认”或给出验证方法，没有把推测写成事实。
