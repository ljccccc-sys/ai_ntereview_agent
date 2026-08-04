# AI 面试助手技术改造设计报告

## 1. 报告说明

### 1.1 报告目标

本报告基于当前项目源码，对 AI 面试助手的技术实现进行分析，并给出下一阶段的工程化改造方案。目标是将项目从“功能完整、可演示”提升到“结果稳定、流程可控、支持并发、可持续评测和迭代”。

### 1.2 本次范围

本报告重点讨论以下内容：

- 题库 RAG 的召回、重排、出题和评测
- 岗位匹配 Agent 的工作流设计
- 面试答题流程的并发、幂等和事务一致性
- 大模型结构化输出和异常兜底
- Celery 异步任务及高并发架构
- 前后端交互和 SSE 流式响应
- 可观测性、自动化测试和 RAG 评测体系
- Docker 部署和运行稳定性

本阶段暂不讨论：

- Agent 越权与 Prompt Injection 防护
- 简历文件的隐私存储和访问控制

---

## 2. 项目现状总结

### 2.1 当前技术栈

| 层级 | 技术 |
| --- | --- |
| 用户端 | Vue 3、Vite、Vue Router、Pinia、Axios |
| 管理端 | Vue 3、Vite、Vue Router、Pinia、Axios |
| API | FastAPI、Pydantic、Uvicorn |
| 数据访问 | SQLAlchemy 2.x Async、asyncpg、Alembic |
| 数据存储 | PostgreSQL、pgvector、Redis |
| 异步任务 | Celery、Celery Beat |
| 大模型 | DeepSeek OpenAI Compatible API |
| Embedding | DashScope text-embedding-v3 |
| Agent | LangChain Tool Calling Agent、AgentExecutor |
| 文档处理 | pdfplumber、RecursiveCharacterTextSplitter |
| 部署 | Docker、Docker Compose、Nginx |

### 2.2 当前业务闭环

```text
简历上传
  -> PDF 文本提取
  -> AI 结构化解析
  -> AI 简历分析
  -> 岗位匹配 Agent
  -> 题库 RAG 出题
  -> 用户逐题回答
  -> AI 参考标准答案和采分点评分
  -> 生成面试报告
```

项目已经具备完整产品链路，并且题库 RAG、岗位工具调用、SSE 流式输出、异步数据库和管理后台均有实际代码实现，不属于简单 Prompt Demo。

### 2.3 当前后端分层

```text
app/api       接口和依赖注入
app/schemas   请求与响应模型
app/services  业务、RAG、Agent 和 AI 调用
app/models    SQLAlchemy 数据模型
app/core      配置、认证、日志和 Celery
app/schedule  定时任务和异步任务
```

该分层适合继续演进，不需要进行大规模目录重构。后续应重点强化 Service 层的领域边界、事务边界和输入输出契约。

---

## 3. 核心问题分析

## 3.1 RAG 岗位标签契约不统一

题库中的 `position_tag` 使用 `python_backend`、`java_backend` 等机器标签，而面试流程传入检索服务的 `target_position` 通常是“Python 后端开发工程师”等展示名称。

当前严格检索使用：

```python
QuestionBank.position_tag.contains(position_tag)
```

这会造成第一阶段岗位过滤经常无法命中。系统随后通过取消岗位过滤进行二次召回，虽然保证了流程能够继续，但可能召回其他岗位的题目。

影响：

- 岗位相关性不稳定
- 严格召回和宽松召回的效果难以解释
- 题库数量增加后，跨岗位误召回会更加明显
- 无法准确统计每个岗位的真实召回率

## 3.2 RAG 只有向量召回，缺少重排和配额控制

当前主要使用 cosine similarity 进行单路向量检索。候选题返回后由大模型选择或补齐，但缺少确定性的题型、难度和知识点配额控制。

可能出现：

- 多道题考查同一个知识点
- 项目题、基础题和系统设计题比例失衡
- 难度没有稳定递进
- 候选人多次面试时重复命中相同题目
- 大模型选择结果难以复现

## 3.3 模型输出缺少强类型校验

当前通过 `_extract_json` 从模型文本中提取 JSON。该方法能兼容 Markdown 代码块和前后解释文字，但提取成功不代表业务数据正确。

当前缺少：

- 题目数量校验
- `index` 连续性校验
- `bank_id` 与候选题的对应关系校验
- `score` 的 0 到 10 值域校验
- 必填字段校验
- 重复题目校验
- 模型输出修复和有限重试

模型一旦少返回题目或字段类型错误，后续 `questions[0]`、`questions[next_index]` 等代码可能出现运行时异常。

## 3.4 答题状态缺少并发控制和幂等

当前提交答案的主要步骤为：

```text
读取 interview.current_question_index
  -> 调用模型评分
  -> 保存候选人回答
  -> current_question_index + 1
  -> 提交事务
```

如果用户双击、浏览器重试、网络代理重放或两个请求同时到达，两个请求可能读取到同一个 `current_question_index`，从而重复保存答案并重复推进状态。

同时，当前总分统计在 SQLAlchemy 默认 autoflush 下可能已经查询到当前回答，随后又手动追加当前分数，导致最后一题被重复计入平均分。

## 3.5 长耗时 AI 操作仍位于同步请求链路

简历解析、题库召回、出题、岗位 Agent 和最终报告生成都可能持续数秒到数分钟。当前部分流程直接在 FastAPI 请求中等待模型结果。

主要问题：

- 请求长时间占用 Web Worker
- 数据库 Session 生命周期过长
- 外部模型接口波动会直接放大 API 延迟
- 客户端断开后，服务端任务状态难以恢复
- 同时大量请求容易耗尽数据库连接池或模型并发额度

知识库上传目前使用 FastAPI `BackgroundTasks`，项目中虽然存在对应 Celery 任务，但主上传接口没有使用 Celery。

## 3.6 SSE 流式评分协议不够稳健

当前 SSE 能逐块返回模型反馈，但还存在以下问题：

- 评分依靠正则表达式从流式文本中提取
- 客户端没有完整检查 `response.ok`
- 没有事件 ID 和断线续传能力
- 没有心跳事件
- 客户端取消请求后，服务端缺少明确的取消处理
- 评分、反馈保存和 `done` 事件之间缺少可恢复状态

## 3.7 测试覆盖不足

现有测试主要是示例测试和应用创建测试，尚未覆盖核心业务风险。

缺少的关键测试包括：

- RAG 召回过滤和阈值测试
- AI 输出异常测试
- 同一道题并发提交测试
- 最后一题总分计算测试
- SSE 完整事件流测试
- Celery 任务失败重试测试
- 完整面试 E2E 测试

## 3.8 部署配置存在不一致

基础 `docker-compose.yml` 中 PostgreSQL、Redis、Nginx 和 Celery 使用 `app-network`，但 `app` 服务没有显式加入该网络。开发覆盖配置补充了网络，生产覆盖配置没有补充。

此外，项目中存在 8001、8006 等多个默认端口，Dockerfile、Compose、`.env.example` 和健康检查之间需要统一。

---

## 4. 目标架构设计

### 4.1 总体架构

```text
[Vue 用户端]          [Vue 管理端]
       \                 /
        \               /
        [Nginx / API Gateway]
                 |
             [FastAPI]
        /        |         \
       /         |          \
[Interview]  [RAG Service]  [Agent Workflow]
       \         |          /
        \        |         /
          [LLM Gateway]
          /      |       \
   DeepSeek  DashScope  Fallback Model

[PostgreSQL + pgvector] [Redis] [Celery Worker]
              \          |          /
               [Metrics / Trace / Logs]
```

### 4.2 设计原则

1. Agent 负责推理和解释，不负责维护核心业务状态。
2. 面试进度由数据库事务和状态机控制。
3. RAG 的召回、过滤、重排和配额由确定性代码控制。
4. 所有模型输出必须先通过 Schema 校验，再进入业务流程。
5. 长耗时、可重试任务进入 Celery。
6. API 返回任务状态，前端能够恢复和重试。
7. 每个 AI 调用记录模型、Prompt 版本、token、延迟和结果状态。

---

## 5. RAG 改造设计

### 5.1 统一岗位标识

面试请求同时保存：

```json
{
  "position_tag": "python_backend",
  "position_title": "Python 后端开发工程师"
}
```

检索和统计只使用 `position_tag`，展示和 Prompt 使用 `position_title`。

`Interview` 表建议新增：

- `position_tag`
- `question_set_version`
- `retrieval_trace`

岗位模板、题库和面试记录通过 `position_tag` 建立稳定契约。

### 5.2 改造检索 Query

当前 Query 只使用岗位和技能。建议扩展为结构化检索上下文：

```python
RetrievalContext(
    position_tag="python_backend",
    position_title="Python 后端开发工程师",
    experience_level="junior",
    primary_skills=["Python", "FastAPI", "PostgreSQL"],
    focus_topics=["异步编程", "数据库", "工程化"],
    difficulty="medium",
    excluded_question_ids=[...],
)
```

Embedding Query 使用自然语言描述，元数据过滤使用结构化字段，避免把所有条件都交给向量相似度。

### 5.3 混合召回

建议使用三路候选集：

1. 向量召回：理解语义相关性。
2. 标签召回：保证岗位、难度和知识点一致。
3. 关键词召回：补充具体技术名词，如 GIL、MVCC、SSE。

候选集合并后进行去重和重排：

```text
final_score =
    vector_similarity * 0.55
  + tag_match * 0.20
  + skill_match * 0.15
  + quality_score * 0.10
```

权重应通过离线评测确定，而不是长期硬编码。

### 5.4 题目配额控制

在调用大模型之前，先由代码确定面试蓝图：

```json
{
  "self_intro": 1,
  "project": 2,
  "technical": 3,
  "coding": 1,
  "system_design": 1
}
```

同时控制：

- 难度比例
- 知识点多样性
- 题库题与 AI 兜底题比例
- 历史题目排除
- 必问题和可选题

模型负责对候选题进行轻量改写和排序，不负责决定全部配额。

### 5.5 保证题目来源可追溯

AI 不应自由返回 `bank_id`。推荐改为：

1. 模型只返回选中的候选题 ID 和改写后的题面。
2. 服务端根据候选集合校验 ID。
3. `reference_answer` 和 `key_points` 始终从数据库回填。
4. AI 兜底题使用独立 `generated_question_id`。

这样可以防止模型返回不存在的题库 ID 或修改参考答案。

### 5.6 RAG 评测指标

建立固定评测集，每个岗位至少准备 30 到 50 个检索场景。

核心指标：

| 指标 | 说明 | 初期目标 |
| --- | --- | --- |
| Recall@20 | 标准相关题是否进入候选集 | >= 0.90 |
| Precision@8 | 最终题目中相关题比例 | >= 0.85 |
| 岗位误召回率 | 最终题目属于其他岗位的比例 | <= 0.05 |
| AI 兜底率 | 需要纯 AI 补题的会话比例 | <= 0.20 |
| 重复题率 | 同场或近期面试重复比例 | <= 0.05 |
| 评分依据覆盖率 | 具有答案和采分点的题目比例 | >= 0.95 |

---

## 6. Agent 与 LangGraph 改造设计

### 6.1 是否需要 LangGraph

当前岗位匹配流程顺序固定：

```text
读取简历 -> 构建画像 -> 匹配岗位 -> 获取面试重点 -> 输出建议
```

使用 `AgentExecutor` 可以展示工具调用能力，但业务流程本质上更适合显式状态图。LangGraph 的价值不在于增加“智能”，而在于：

- 状态可持久化
- 节点输入输出明确
- 路由可测试
- 失败后可以从节点恢复
- 便于增加人工确认
- 避免模型跳步或重复调用

### 6.2 PositionMatchGraph

建议状态：

```python
class PositionMatchState(TypedDict):
    resume_id: int
    target_direction: str | None
    parsed_resume: dict | None
    candidate_profile: dict | None
    matched_positions: list[dict]
    top_position_focus: dict | None
    final_result: dict | None
    error: str | None
```

节点设计：

```text
load_resume
  -> build_profile
  -> deterministic_match
  -> load_top_position_focus
  -> generate_explanation
  -> validate_result
  -> END
```

岗位匹配分数继续使用确定性函数计算，LLM 只负责画像提取和解释生成。

### 6.3 InterviewGraph

面试过程建议使用独立状态机：

```text
CREATED
  -> GENERATING_QUESTIONS
  -> IN_PROGRESS
  -> EVALUATING_ANSWER
  -> IN_PROGRESS
  -> GENERATING_REPORT
  -> COMPLETED
```

失败状态：

```text
QUESTION_GENERATION_FAILED
ANSWER_EVALUATION_FAILED
REPORT_GENERATION_FAILED
```

每种失败状态应支持有限重试或人工重新触发。

### 6.4 不建议让 Agent 负责的工作

- 直接更新面试题号
- 计算最终平均分
- 决定数据库事务提交
- 生成或修改题库 ID
- 判断请求是否重复
- 直接拼装未经校验的最终 API 响应

这些工作应由确定性代码完成。

---

## 7. 并发与事务设计

### 7.1 答题幂等键

客户端提交答案时增加：

```json
{
  "question_index": 2,
  "answer": "...",
  "idempotency_key": "uuid"
}
```

数据库增加唯一约束：

```text
UNIQUE(interview_id, question_index)
UNIQUE(idempotency_key)
```

重复请求直接返回已经保存的评分结果。

### 7.2 乐观锁方案

更新面试进度时使用条件更新：

```sql
UPDATE interviews
SET current_question_index = current_question_index + 1,
    version = version + 1
WHERE id = :interview_id
  AND current_question_index = :expected_index
  AND version = :expected_version;
```

如果 `rowcount == 0`，说明请求已经被其他事务处理，应返回现有状态，而不是再次评分。

### 7.3 缩短数据库事务

不建议在持有数据库事务或行锁期间等待大模型。

推荐拆分为：

```text
短事务 A：声明当前题进入 evaluating 状态
  -> 释放数据库连接
  -> 调用大模型
短事务 B：检查状态和版本
  -> 保存评分
  -> 推进题号
```

若模型调用失败，将题目恢复为可重试状态。

### 7.4 修复总分计算

总分应始终从数据库中已成功保存的唯一回答记录计算，不再手动追加当前分数：

```sql
SELECT AVG(score)
FROM interview_messages
WHERE interview_id = :id
  AND role = 'candidate'
  AND score IS NOT NULL;
```

---

## 8. LLM Gateway 与结构化输出

### 8.1 统一模型入口

当前 `AIService` 承担大量职责。建议拆分为：

```text
LLMGateway
  - chat
  - stream
  - structured_output
  - retry
  - metrics

ResumeAIService
QuestionGenerationService
AnswerEvaluationService
ReportGenerationService
```

`LLMGateway` 处理公共能力，领域 Service 负责 Prompt 和业务 Schema。

### 8.2 强类型模型响应

例如评分结果：

```python
class AnswerEvaluation(BaseModel):
    score: float = Field(ge=0, le=10)
    feedback: str = Field(min_length=1, max_length=1000)
    covered_key_points: list[str] = []
    missing_key_points: list[str] = []
    confidence: float = Field(ge=0, le=1)
```

处理顺序：

```text
调用模型
  -> JSON 解析
  -> Pydantic 校验
  -> 业务规则校验
  -> 失败时携带校验错误重试一次
  -> 仍失败则进入明确兜底
```

### 8.3 超时和重试预算

建议：

- 连接超时：5 秒
- 普通模型调用总超时：60 秒
- Agent 或报告调用总超时：120 秒
- 仅对超时、限流和 5xx 重试
- 指数退避加随机抖动
- 单次请求最多重试 2 次
- 使用全局并发信号量控制模型调用量

### 8.4 Prompt 版本化

每个模型调用记录：

- `prompt_name`
- `prompt_version`
- `model_name`
- `temperature`
- `input_tokens`
- `output_tokens`
- `latency_ms`
- `status`
- `fallback_used`

这样才能进行模型和 Prompt 的回归对比。

---

## 9. Celery 异步任务设计

### 9.1 应进入 Celery 的任务

- 简历解析和分析
- 知识文档切分及向量化
- 题库批量向量化
- 全量索引重建
- 面试题生成
- 最终报告生成

逐题评分是否异步化可按体验决定。当前 SSE 实时反馈可以保留同步流式模式，但必须限制并发。

### 9.2 统一任务状态

建议任务状态：

```text
PENDING -> RUNNING -> SUCCEEDED
                   -> RETRYING
                   -> FAILED
```

业务表保留任务 ID 和错误摘要，前端通过统一任务接口查询：

```text
GET /api/v1/tasks/{task_id}
```

### 9.3 Celery 配置建议

- 为解析、Embedding、报告生成设置不同 Queue
- 按任务类型设置独立并发数
- 设置 soft time limit 和 hard time limit
- 失败任务进入死信队列或失败表
- 使用 `acks_late` 时保证任务幂等
- Embedding 任务使用批处理减少 API 调用次数

---

## 10. SSE 和前端交互设计

### 10.1 SSE 事件协议

建议统一事件类型：

```text
event: heartbeat
event: feedback_delta
event: evaluation_completed
event: interview_advanced
event: error
```

完成事件返回完整结构化结果，而不是让前端从文本中推断：

```json
{
  "event_id": "...",
  "question_index": 2,
  "score": 8.2,
  "feedback": "...",
  "is_finished": false,
  "next_question": "..."
}
```

### 10.2 前端请求状态

面试页应显式维护：

```text
idle
submitting
streaming
committing
completed
failed
```

在 `submitting` 到 `committing` 期间禁用重复提交，但后端仍必须提供幂等保障。

### 10.3 中断恢复

页面重新加载后，通过以下接口恢复：

```text
GET /interviews/{id}/state
```

返回当前题号、已提交答案、评分状态和下一题，不依赖浏览器内存保存流程状态。

---

## 11. 可观测性设计

### 11.1 技术指标

- API P50/P95/P99 延迟
- 数据库连接池使用率
- Celery Queue 长度和失败率
- DeepSeek 调用延迟、错误率和限流次数
- DashScope 调用延迟和批处理大小
- SSE 活跃连接数和中断率

### 11.2 AI 与 RAG 指标

- 题库严格召回数量
- 放宽召回触发率
- AI 补题率
- 纯 AI 兜底率
- 平均候选题数量
- 最终题目来源分布
- 输出 Schema 校验失败率
- 评分置信度和人工质疑率
- 单场面试 token 与成本

### 11.3 Trace 链路

一次面试启动应具有统一 `trace_id`：

```text
HTTP Request
  -> Resume Load
  -> Query Embedding
  -> Vector Retrieval
  -> Rerank
  -> Question Generation
  -> Database Commit
```

日志使用结构化字段，避免仅依靠文本搜索定位问题。

---

## 12. 测试体系

### 12.1 单元测试

- `_build_retrieval_query`
- 岗位匹配分数计算
- 题目配额分配
- 输出 Schema 校验
- 总分计算
- 状态机路由
- 重试条件判断

### 12.2 集成测试

- PostgreSQL + pgvector 真实检索
- HNSW 索引迁移
- Redis 限流和任务状态
- Celery 重试及幂等
- FastAPI SSE 事件流

可使用 Testcontainers 或测试专用 Docker Compose 启动依赖。

### 12.3 并发测试

必须包含：

1. 同一个答案请求并发提交 10 次，只生成一条有效回答。
2. 两个不同问题索引不能乱序提交。
3. 模型调用超时时面试状态可以恢复。
4. 100 个并发 SSE 请求不会耗尽数据库连接池。

### 12.4 RAG 回归测试

每次调整以下内容时自动运行评测：

- Embedding 模型
- chunk 参数
- 召回阈值
- 重排权重
- Prompt
- 题库数据

评测结果未达到基线时阻止发布。

---

## 13. 部署改造

### 13.1 统一配置

统一以下参数来源：

- `API_PORT`
- PostgreSQL 和 Redis 地址
- Worker 并发数
- 模型超时
- Embedding 维度
- RAG 阈值

Dockerfile 不应持有与 `.env` 不一致的默认端口。

### 13.2 修复 Compose 网络

`app`、`celery-worker`、`celery-beat`、`postgres`、`redis` 应加入同一个内部网络。只有需要外部访问的服务暴露端口。

### 13.3 启动顺序

推荐启动流程：

```text
PostgreSQL / Redis healthy
  -> Alembic migration
  -> FastAPI
  -> Celery Worker
  -> 前端 / Nginx
```

迁移应由独立一次性 Job 执行，不建议所有 Web Worker 同时运行迁移。

---

## 14. 分阶段实施路线

### 阶段一：修复数据正确性

目标周期：1 周。

- 统一 `position_tag` 和 `position_title`
- 修复最后一题重复计分
- 增加答题唯一约束和幂等键
- 删除重复面试删除路由
- 为模型输出增加 Pydantic Schema
- 修复 Docker Compose 网络和端口

验收标准：

- 并发提交不会产生重复回答
- 总分计算测试全部通过
- 严格岗位召回能够正常命中
- 两套前端和后端镜像均可构建

### 阶段二：改造 RAG

目标周期：1 到 2 周。

- 引入 `RetrievalContext`
- 增加标签过滤、向量召回和关键词召回
- 实现确定性配额和去重
- 服务端回填题库答案及采分点
- 建立首批 RAG 评测集

验收标准：

- Recall@20 >= 0.90
- 岗位误召回率 <= 0.05
- AI 兜底率可统计并低于设定基线
- 每道题来源均可追溯

### 阶段三：工作流和高并发

目标周期：1 到 2 周。

- 岗位匹配迁移为 LangGraph
- 引入显式面试状态机
- 简历、Embedding 和报告任务迁移到 Celery
- LLM Gateway 增加重试、并发限制和指标
- 优化 SSE 状态和中断恢复

验收标准：

- 任务失败后可以重试和恢复
- Web Worker 不再承担长时间后台任务
- 压测期间数据库连接池无持续耗尽
- Agent 每个节点可单独测试

### 阶段四：质量闭环

目标周期：持续进行。

- Prompt 和模型版本化
- 建立评分一致性评测
- 建立 RAG 自动回归
- 增加成本、延迟和兜底率看板
- 补齐核心 E2E 测试

---

## 15. 建议的第一批代码任务

按收益和依赖关系排序：

1. 为 `Interview` 增加 `position_tag` 和 `version`。
2. 为回答增加 `(interview_id, question_index)` 唯一约束。
3. 修改答题接口，要求提交 `question_index` 和 `idempotency_key`。
4. 使用条件更新或行锁推进面试状态。
5. 使用 SQL `AVG` 重新实现总分计算。
6. 定义 `GeneratedQuestion`、`AnswerEvaluation` 和 `InterviewReport` Schema。
7. 将题库检索参数从展示岗位名改为 `position_tag`。
8. 增加题型、难度和历史题目配额。
9. 抽取统一 `LLMGateway`。
10. 将知识库上传和简历解析切换为 Celery 任务。
11. 修复生产 Compose 网络和统一端口。
12. 增加 RAG、并发提交、SSE 和报告生成测试。

---

## 16. 最终结论

当前项目最有价值的部分是已经完成了从简历到报告的完整 AI 产品闭环，并且题库 RAG、标准答案评分、岗位工具调用和前后端管理能力都已经真实落地。

下一阶段不需要继续堆叠更多功能，而应优先提升三个核心能力：

1. **确定性**：用状态机、事务和 Schema 控制业务结果。
2. **可评测性**：用固定数据集衡量 RAG 和评分效果。
3. **可扩展性**：用 Celery、限流、幂等和可观测性承接并发请求。

完成上述改造后，该项目会从“具备完整功能的 AI 面试项目”升级为“具有明确质量标准和工程边界的生产型 AI 应用”。
