# AI 面试助手项目 — 学习笔记

> 项目地址：`G:\ai-interview-agent\ai-interview-agent\`
> 技术栈：FastAPI + PostgreSQL(pgvector) + Redis + Celery + Vue 3 + DeepSeek + DashScope

---

## 阶段一：基础设施层

### 1.1 FastAPI 项目启动流程

**核心文件**：`main.py`（20行）、`app/route/route.py`（188行）

**启动链路**：

```
main.py → create_app() → 返回 FastAPI 实例 → uvicorn.run()
```

**`create_app()` 做了什么（7步）**：

1. 创建 FastAPI 实例，绑定 `lifespan` 回调
2. 配置 CORS 中间件（开发环境 `*` 全放行）
3. 注册三组路由（client + backoffice + common）
4. 挂载两套分离的 Swagger 文档（`/client/docs` + `/backoffice/docs`）
5. 挂载静态文件（`/uploads`）
6. 注册 4 层异常处理器（APIException → HTTPException → RequestValidationError → Exception）
7. 返回 app 实例

**`lifespan` 生命周期**：

```python
@asynccontextmanager
async def lifespan(app):
    # 启动：setup_logging() → 启动日志消费线程
    yield   # ← 应用运行中
    # 关闭：close_db_engine() → redis.close() → thread_pool.shutdown()
```

**面试要点**：
- `lifespan` 替代了旧版 `@app.on_event("startup")`
- `is_master_process()` 确保日志线程只在主进程启动一次
- 开发环境 `workers=1`，生产 `workers=4`
- 默认 Swagger 文档被禁用（`docs_url=None`），改挂子应用

---

### 1.2 路由注册机制

**核心文件**：`app/route/router_registry.py`（165行）

**设计模式：声明式配置 + 动态导入**

```python
class RouteConfig:
    module_path: str    # "app.api.client.v1.auth"
    prefix: str         # "/api/v1/auth"
    tags: List[str]     # ["client-auth"]

CLIENT_ROUTES      = [RouteConfig(...), ...]   # 8 条
BACKOFFICE_ROUTES  = [RouteConfig(...), ...]   # 9 条
COMMON_ROUTES      = [RouteConfig(...), ...]   # 1 条
```

**动态注册核心**：

```python
def register_routes(app, route_configs):
    for config in route_configs:
        module = __import__(config.module_path, fromlist=[...])
        app.include_router(module.router, prefix=config.prefix, tags=config.tags)
```

**约定**：每个路由模块必须暴露名为 `router` 的 `APIRouter` 实例。

**面试要点**：
- `__import__` 的 `fromlist` 参数确保返回最内层模块
- 优点是新增路由只需加一行配置，不改 `create_app()`
- 代价是 IDE 无法追溯字符串引用，重构需手动同步

---

### 1.3 数据库会话管理

**核心文件**：`app/db/base.py`、`app/db/session.py`

**连接串**：

```python
SQLALCHEMY_DATABASE_URL = "postgresql+asyncpg://demo:demo123@192.168.110.90:5432/demo"
#                          ────────── ──────
#                          数据库类型   异步驱动（支持 await）
```

**懒加载 engine 和 session**：

```python
engine = None
AsyncSessionLocal = None

def get_engine():       # 第一次调用时才 create_async_engine
def get_session_local(): # 第一次调用时才 async_sessionmaker
```

原因：Alembic 迁移时会 import 所有 model，懒加载防止迁移前就尝试连接数据库。

**连接池配置**：

| 参数 | 值 | 含义 |
|------|-----|------|
| `pool_size` | 20 | 常驻连接数 |
| `max_overflow` | 10 | 临时连接数上限 |
| `pool_pre_ping` | True | 取连接前 `SELECT 1` 检测存活 |
| `pool_recycle` | 1800 | 30分钟强制回收 |
| `pool_timeout` | 30 | 等连接超时秒数 |

**双引擎设计**：

| 引擎 | pool_size | 使用者 | 原因 |
|------|-----------|--------|------|
| `get_engine()` | 20 | FastAPI Web 服务 | 请求量大 |
| `create_scheduler_engine()` | 5 | Celery Worker | asyncpg 连接绑定事件循环，跨进程不能共用 |

**FastAPI 依赖注入**：

```python
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session   # ← 每个请求一个独立会话
```

**事务管理器**：

```python
@asynccontextmanager
async def transaction(db: AsyncSession):
    try:
        yield db
        await db.commit()
    except Exception:
        await db.rollback()
        raise
```

**面试要点**：
- `expire_on_commit=False` 避免在 async 上下文外访问属性的报错
- `pool_pre_ping` 每次取连接多一次网络往返（~1ms），但防止"connection closed"异常
- Celery 需要独立引擎因为 `asyncio.run()` 创建了全新的事件循环

---

### 1.4 配置管理

**核心文件**：`app/core/config.py`（118行）

**Pydantic Settings 三层加载**：

```
① 类定义默认值 → ② .env 文件覆盖 → ③ 系统环境变量覆盖
优先级：环境变量 > .env > 类默认值
```

**配置分组**：

| 分组 | 关键配置 |
|------|---------|
| 基础 | `ENV`, `PROJECT_NAME`, `API_PORT` |
| 数据库 | `POSTGRES_USER/PASSWORD/HOST/PORT/DB` |
| Redis | `REDIS_HOST/PORT/PASSWORD` |
| Celery | `CELERY_BROKER_URL`（`__init__` 中动态拼接） |
| JWT | `SECRET_KEY`, `ALGORITHM`, `TOKEN_EXPIRE` |
| AI | `DEEPSEEK_API_KEY/BASE_URL/MODEL`, `DASHSCOPE_API_KEY` |
| RAG | `KNOWLEDGE_CHUNK_SIZE/OVERLAP`, `QUESTION_BANK_MIN_SCORE` |
| 邮件 | `MAIL_HOST/PORT/USERNAME` |
| S3 | `AWS_ACCESS_KEY/SECRET/BUCKET` |

**全局单例**：`settings = Settings()`，任何地方 `from app.core.config import settings` 即可。

**面试要点**：
- Pydantic 自动类型转换（字符串 `"8001"` → 整数 `8001`）和校验
- 动态字段必须在 `__init__` 中拼接（字段之间不能互相引用）
- `.env` 不能提交 git，用 `.env.example` 占位

---

### 1.5 Docker 容器编排

**核心文件**：`docker-compose.yml`、`docker-compose.dev.yml`、`docker-compose.prod.yml`

**6 个容器**：

| 容器 | 镜像 | 命令 | 端口 |
|------|------|------|------|
| app | 自构建 | `uvicorn main:app` | 8001 |
| celery-worker | 同 app 镜像 | `celery worker` | — |
| celery-beat | 同 app 镜像 | `celery beat` | — |
| postgres | `pgvector/pgvector:pg16` | pg 自带 | 5432→5434 |
| redis | `redis:7-alpine` | `redis-server` | 6379→6382 |
| nginx | `nginx:alpine` | nginx | 80:8080, 443:8443 |

**app、celery-worker、celery-beat 共用同一个镜像，只是启动命令不同。**

**健康检查与启动顺序**：

```yaml
app:
  depends_on:
    redis:
      condition: service_healthy    # Redis PING 通过才行
    postgres:
      condition: service_healthy    # pg_isready 通过才行
```

**三环境叠加**：

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up   # 开发
docker compose -f docker-compose.yml -f docker-compose.prod.yml up  # 生产
```

| 差异 | 开发 | 生产 |
|------|------|------|
| 数据库端口 | 暴露 `5434` | `ports: []` |
| 代码 | `./app:/app/app` 热挂载 | 无挂载 |
| Nginx | 禁用 | 启用 |
| 日志 | 无限制 | `max-size: 10m`, `max-file: 3` |

**面试要点**：
- 一个容器一个进程（Docker 哲学）
- 容器间用容器名通信（`postgres://demo:demo@postgres:5432/demo`）
- volumes 持久化数据，容器删了数据还在
- `restart: unless-stopped`：崩溃重启，手动 stop 不重启

---

### 1.6 JWT 认证体系

**核心文件**：`app/core/security.py`、`app/api/client/deps.py`、`app/api/backoffice/deps.py`、`app/models/token.py`

**两种令牌**：

| | access_token | refresh_token |
|------|------------|--------------|
| scope | `"client"` 或 `"backoffice"` | `"refresh"` |
| 有效期 | 30 分钟 | 7 天（记住我 30 天） |
| 存储 | 浏览器内存 | 数据库（bcrypt 哈希） |
| 验证 | 纯 JWT 解码，不查数据库 | JWT + 查数据库 + bcrypt 对比 |
| 能否撤销 | 不能（无状态） | 能（改 `is_active=false`） |

**JWT Payload 结构**：

```json
{
  "sub": "42",
  "scope": "client",
  "jti": "a1b2c3-...",
  "exp": 1719500000
}
```

**scope 的作用**：

```
用户的 access_token（scope="client"）→ 不能访问 backoffice 接口
管理员的 access_token（scope="backoffice"）→ 不能访问 client 接口
即使 token 被盗，攻击范围也被 scope 限制。
```

**两种依赖注入链**：

```python
# 用户端
async def get_current_user(
    token = Depends(OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")),
    db = Depends(get_db)
) -> User:
    payload = AuthBase.verify_token(token, scope="client")  # 验 scope
    user = await db.get(User, int(payload["sub"]))          # 查用户
    if not user.is_active: raise 403
    return user

# 管理端（完全相同的逻辑，scope="backoffice"）
async def get_current_admin(...) -> Admin:
    payload = AuthBase.verify_token(token, scope="backoffice")
    ...
```

**Refresh Token 存储**：

```python
class Token(BaseModel):
    user_id       # FK → users.id
    token         # bcrypt 哈希后的原始 refresh_token
    expires_at    # 过期时间
    last_used_at  # 最后使用时间
    is_active     # 软开关
```

**刷新流程**：

```
前端收到 401 → 用 refresh_token 调 /auth/refresh
  → 验 JWT (scope="refresh")
  → 查数据库找活跃 token
  → bcrypt.verify(raw_token, stored_hash)
  → 发新 access_token
```

**安全措施**：
- 登录时吊销所有旧 token（`UPDATE is_active=false`）
- 改密码时吊销所有 token
- refresh_token 存 bcrypt 哈希，数据库泄露也无法利用
- 当前实现不旋转 refresh_token（每次刷新不换新的 refresh_token）

---

### 阶段一 专题问答

**Q1: scope 是什么？**
scope 是 JWT 里的权限标记，区分 token 能访问什么（client/backoffice/refresh/password-reset）。它让系统不用查数据库就能判断"这个请求能放行吗"。

**Q2: 令牌的刷新机制是什么？**
access_token 30 分钟过期 → 前端自动用 refresh_token 调 `/auth/refresh` → 后端验 JWT + 查数据库 + bcrypt 比对 → 签发新 access_token。7 天里 access_token 刷新了 336 次，但用户只登录了 1 次。

**Q3: bcrypt 是什么？**
专门为密码存储设计的哈希算法。三个特性：(1) 故意慢（0.3 秒）防暴力破解 (2) 每次结果不同（内置随机盐）(3) 验证时从哈希串中提取盐，不需要单独存盐。

**Q4: JWT 是什么？**
三段式 `Header.Payload.Signature`。Header 含算法，Payload 含数据，Signature 用 HMAC-SHA256 防篡改。JWT 不防窃取（需 HTTPS）、不能主动撤销（需 refresh_token + 数据库弥补）、不隐藏内容（Payload 只是 base64 不是加密）。

---

## 阶段二：业务核心层

### 2.1 简历上传与解析

**核心文件**：`app/services/client/resume_service.py`、`app/api/client/v1/resume.py`、`app/models/resume.py`

**完整数据流**：

```
POST /resumes/upload (multipart: file + target_position)
  ├── 验证：文件后缀 .pdf + 大小 ≤ 10MB
  └── ResumeService.upload_and_parse()
        ├── ① 保存 PDF → uploads/resumes/{user_id}_{filename}
        ├── ② 创建 Resume 记录（status="parsing"）
        ├── ③ pdfplumber 逐页提取文本
        ├── ④ AI 解析简历（第 1 次调 DeepSeek）
        │     → {name, education, skills[], experience[], projects[]}
        ├── ⑤ AI 分析简历（第 2 次调 DeepSeek）
        │     → {overall_score, strengths[], weaknesses[], suggestions[]}
        └── ⑥ 更新 status="completed"
```

**为什么 AI 调两次**：
- `parse_resume`：文本 → 结构化 JSON（复用于岗位匹配 Agent）
- `analyze_resume`：结构化 JSON + 目标岗位 → 评估报告（利用岗位信息做针对性评价）
- 职责单一、出错能精确定位

**状态机**：`pending → parsing → completed | failed`

**Resume 表结构**：

```python
class Resume:
    user_id          # FK → users.id
    file_url         # "uploads/resumes/1_resume.pdf"
    parsed_content   # Text — AI 解析结果（JSON 字符串）
    analysis         # Text — AI 分析报告（JSON 字符串）
    target_position  # 目标岗位
    status           # pending/parsing/completed/failed
```

---

### 2.2 面试生命周期

**核心文件**：`app/services/client/interview_service.py`、`app/models/interview.py`、`app/models/interview_message.py`

**核心表结构**：

```python
class Interview:
    user_id, resume_id
    target_position, difficulty
    total_questions
    current_question_index  # 进度指针
    questions_data          # JSONB — 全部题目快照
    status                  # in_progress / completed
    overall_score           # DECIMAL(3,1)
    report                  # Text — 最终评估报告 JSON

class InterviewMessage:
    interview_id    # FK → interviews.id
    role            # "interviewer" | "candidate"
    content         # 消息正文
    question_index  # 第几题
    score           # DECIMAL(3,1)
    feedback        # 评语
```

**完整状态流转**：

```
POST /interviews/start
  → RAG 出题 → 创建 Interview(status="in_progress")
  → 存第 1 题 InterviewMessage(role="interviewer")
  → 返回 {interview_id, first_question}

POST /interviews/{id}/answer  (每道题循环)
  → 存回答 InterviewMessage(role="candidate")
  → AI 评估 → 更新 score + feedback
  → 不是最后一题：index++，存下一题
  → 是最后一题：status="completed"，计算总分，生成报告

GET /interviews/{id}/report
  → 返回 {overall_score, report: {summary, strengths, weaknesses, ...}}
```

**questions_data 为什么用 JSONB**：

```json
[{
  "index": 0, "question": "...", "category": "self-intro",
  "bank_id": 12, "reference_answer": "...",
  "key_points": ["..."], "source": "from_bank"
}]
```

面试题是一次性快照 → JSONB 自包含 → 题库题被删也不影响历史记录。不需要外键关联。

**对话消息为什么用独立表**：
- 可以按 role/score 查询（找出所有低分回答分析弱项）
- 可以分页（取最近 6 条评分用）
- 索引友好

---

### 2.3 AI 服务封装

**核心文件**：`app/services/client/ai_service.py`（478行）

**底层连接**：

```python
from openai import AsyncOpenAI

client = AsyncOpenAI(
    api_key=settings.DEEPSEEK_API_KEY,
    base_url="https://api.deepseek.com",   # DeepSeek 兼容 OpenAI 格式
)
```

**两层设计**：

```python
# 底层：统一调用接口
_chat(messages, temperature)       → str        # 普通调用
_chat_stream(messages, temperature) → Generator  # 流式调用

# 上层：业务方法（全部基于 _chat/_chat_stream）
parse_resume()              # temp=0.3  文本→结构化JSON
analyze_resume()            # temp=0.4  简历+岗位→评分报告
generate_questions()        # temp=0.7  纯AI出题
evaluate_answer()           # temp=0.5  评估回答
evaluate_answer_stream()    # temp=0.5  流式评估
select_and_adapt_questions()# temp=0.3  RAG选题+微调
generate_with_seeds()       # temp=0.5  RAG种子+AI补全
generate_report()           # temp=0.5  面试记录→综合报告
```

**温度策略**：0.3 解析/选题（稳定）→ 0.5 评分/补全（适中）→ 0.7 纯生成（创造）

**三层 JSON 提取**：

```python
def _extract_json(text):
    # 第 1 层：整段就是 JSON → json.loads()
    # 第 2 层：```json...``` 包裹 → 正则提取
    # 第 3 层：夹在自然语言中 → raw_decode 找第一个 { 或 [
    raise ValueError  # 三层都失败
```

**System Prompt 设计模式**：角色定位 → 输出格式约束 → 规则/标准 → 上下文数据 → 具体任务 → 指令

---

### 2.4 流式评分（SSE）

**核心文件**：`app/api/client/v1/interview.py`、`app/services/client/interview_service.py`

**为什么用 SSE**：单向推送（服务端→客户端）、基于 HTTP、浏览器原生支持、比 WebSocket 简单。

**后端实现**：

```python
@router.post("/{interview_id}/answer/stream")
async def submit_answer_stream(...):
    return StreamingResponse(
        generator,                       # 异步生成器
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"    # 告诉 Nginx 不要缓冲
        }
    )
```

**SSE 消息格式**：

```
data: {"type":"chunk","content":"你"}\n\n
data: {"type":"chunk","content":"的"}\n\n
...
data: {"type":"done","score":7.5,"feedback":"...","is_finished":false}\n\n
```

**分数提取**：AI 先写评语最后吐 `{"score": 7.5}`，用正则 `\{[^}]*"score"\s*:\s*([\d.]+)[^}]*\}` 从全文提取。

**`X-Accel-Buffering: no`**：Nginx 默认缓冲 8KB 再转发，加此头后即收即发，保证"逐字出现"的流式体验。

**容错**：正则匹配不到 score → 默认 5.0，评语用全文前 200 字符。

---

### 2.5 数据模型关系

**12 张表，三条主线**：

```
主线 1 — 认证链：
  users ──< tokens
  admins ──< admin_tokens
  （User 和 Admin 完全隔离，无继承无关联）

主线 2 — 面试业务链：
  users ──< resumes ──< interviews ──< interview_messages
    │         │            │
    │         │            └── questions_data(JSONB) ← 题库快照，无外键
    │         └── parsed_content + analysis(Text-JSON)
    │
    └── Interview.user_id 是冗余（可通过 resume → user），为高频查询优化

主线 3 — 知识库链：
  knowledge_documents ──< knowledge_chunks (ON DELETE CASCADE)
        │
        └── uploaded_by → admins.id

独立表：
  question_bank、position_templates、waiting_list
```

**JSONB/Text 字段汇总**：

| 表 | 字段 | 类型 | 原因 |
|------|------|------|------|
| resumes | parsed_content | Text (JSON) | AI 输出结构不稳定 |
| resumes | analysis | Text (JSON) | 同上 |
| interviews | questions_data | JSONB | 结构固定，需按索引读取 |
| interviews | report | Text (JSON) | AI 输出结构不稳定 |
| question_bank | key_points | JSONB | 固定数组，偶尔 SQL 查询 |
| question_bank | tags | JSONB | 固定数组 |
| position_template | core_skills 等 | JSONB | 固定数组 |

**通用规则**：需要 SQL 查询 + 结构固定 → JSONB；AI 输出 + 结构不稳定 → Text (JSON)。

---

### 阶段二 专题问答

**Q5: 本项目用的什么数据结构？JSONB 和 Text 的区别？**
JSONB 用于结构固定、需要按索引读的数据（questions_data、key_points、tags），可 SQL 查询内部字段。Text (JSON) 用于 AI 输出、结构不稳定的数据（parsed_content、analysis、report），灵活不受限但不能 SQL 查字段。

**Q6: 为什么 AI 调了两次（parse_resume + analyze_resume）？**
职责单一：解析是解析，评估是评估。解析结果复用于岗位匹配 Agent，分析时能利用目标岗位针对性评价。

**Q7: questions_data 为什么不建独立表？**
面试题是一次性快照，JSONB 自包含——题库题被删也不影响历史记录。不需要外键关联。

---

## 阶段三：RAG 系统

### 3.1 数据模型与存储层

**两张核心表**：

```python
# 题库表（一道一行）
class QuestionBank:
    id, category, position_tag, difficulty
    question, reference_answer, key_points(JSONB)
    embedding = Column(Vector(1024))       # ← pgvector 向量
    embedding_text                         # 生成向量的原始文本（调试用）
    source, use_count, is_active

# 知识库（一个文档多行 chunk）
class KnowledgeDocument:
    id, title, file_type, category, status, chunk_count

class KnowledgeChunk:
    id, document_id(FK, CASCADE), chunk_index
    content, embedding = Column(Vector(1024))
```

**HNSW 索引**：

```sql
CREATE INDEX ON question_bank USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON knowledge_chunks USING hnsw (embedding vector_cosine_ops);
```

HNSW = Hierarchical Navigable Small World（分层可导航小世界）。把向量组织成多层跳表结构，搜索 O(log N)，比暴力搜索 O(N) 快几个数量级。

**pgvector 的其他索引方式**：

| 索引类型 | 速度 | 构建速度 | 召回率 | 内存 |
|---------|------|---------|--------|------|
| 暴力搜索 | O(N) 最慢 | 无需构建 | 100% | 最低 |
| IVFFlat | O(√N) | 快 | 近似 | 中等 |
| HNSW | O(log N) 最快 | 较慢 | 近似 | 较高 |

本项目选 HNSW 因为数据量小、在线服务对查询延迟敏感。

**为什么用 pgvector 而非独立向量库**：数据和向量在同一事务中、少一个基础设施、SQL 过滤 + 向量检索一个查询搞定。

---

### 3.2 向量化（Embedding）

**核心文件**：`app/services/common/embedding.py`

**模型**：阿里云 DashScope `text-embedding-v3`，输出 1024 维。

**架构**：单例懒加载

```python
_embeddings = None   # 模块级全局变量

def get_embeddings():
    if _embeddings is None:        # 第一次调用时才初始化
        _embeddings = DashScopeEmbeddings(
            model="text-embedding-v3",
            dashscope_api_key=settings.DASHSCOPE_API_KEY,
        )
    return _embeddings
```

**四函数两路径**：

| 函数 | 底层调用 | 场景 |
|------|---------|------|
| `embed_text()` | `aembed_query()` | Web 单文本 |
| `embed_texts()` | `aembed_documents()` | Web 批量（25条/批） |
| `embed_text_sync()` | `embed_query()` | Celery 单文本 |
| `embed_texts_sync()` | `embed_documents()` | Celery 批量 |

`aembed_query` 和 `aembed_documents` 的区别：前者给 model 传 `input_type="query"`，后者传 `input_type="document"`。模型对不同前缀编码策略不同，提升检索精度。

**懒加载**：模块 import 时不初始化，第一次调用 `get_embeddings()` 时才创建。好处：(1) 避免初始化顺序问题（settings 未加载完）(2) 不调用就不消耗资源 (3) 之后复用同一个实例。

**向量化时机**：

```
创建题目 → 同步向量化（0.2s）
更新题目 → 条件向量化（只题面/答案变了才重算）
批量导入 → 先入库、后 Celery 异步向量化
全量重建 → Celery 遍历所有题
文档上传 → BackgroundTasks 异步向量化
```

---

### 3.3 文档切分策略

**核心文件**：`app/services/backoffice/knowledge_service.py`

**切分配置**：

```python
_splitter = RecursiveCharacterTextSplitter(
    chunk_size=500,       # 每块最多 500 字符
    chunk_overlap=50,     # 相邻块重叠 50 字符（10%）
    separators=["\n\n", "\n", "。", "！", "？", ".", " "],
)
```

**递归降级算法**：

```
第 1 轮：用 \n\n 切（段落边界）
  某段 > 500 → 第 2 轮：用 \n 切（行边界）
    某行 > 500 → 第 3 轮：用 。切（中文句子）
      某句 > 500 → 第 4 轮：用 ！切
        ... 继续降级 ...
          某词 > 500 → 第 7 轮：用空格切 → 强制按 500 字符截断

优先在自然边界断开，保证每个 chunk 语义完整。
```

**合并阶段**：切完后碎片太小（如 40 字、28 字），开始贪心拼接——从第一个碎片往后加，只要不超过 500 就合并，超了就封口开新 chunk。

**overlap 滑动窗口**：

```
chunk1: "...通过 async/await 语法可以编写高效的并发代码。"
        ←────────── 50 字重叠 ──────────→
chunk2: "通过 async/await 语法可以编写高效的并发代码。事件循环..."
```

防止关键信息恰好在边界上被切断。

**分隔符优先级**：`\n\n` > `\n` > `。` > `！` > `？` > `.` > ` `。中文标点排在英文前面，匹配中文文档特征。

**为什么是 500**：500 字符 ≈ 250 个中文词，恰好是一个技术知识点的粒度。太小碎片化，太大信息稀释。

---

### 3.4 知识库文档 RAG 管线

**核心文件**：`app/services/backoffice/knowledge_service.py`

**写入链路**：

```
上传 PDF/MD/TXT
  → 创建 knowledge_documents (status="pending")
  → BackgroundTasks.ingest_from_path()
    → 读文件 → 调 ingest_document()
      → UPDATE status="indexing"
      → pdfplumber 提取文本（MD/TXT 多编码尝试）
      → 递归切分
      → embed_texts() 批量向量化
      → INSERT knowledge_chunks
      → UPDATE status="indexed"
```

**状态机**：`pending → indexing → indexed | failed`

**检索链路**：

```python
async def retrieve_chunks(query, db, k=4, min_score=0.3):
    query_vec = await embed_text(query)
    distance_threshold = 1.0 - min_score   # 0.7
    stmt = select(KnowledgeChunk...)
        .join(KnowledgeDocument)
        .where(
            KnowledgeChunk.embedding.is_not(None),
            KnowledgeDocument.is_active == True,
            cosine_distance(query_vec) <= distance_threshold,
        )
        .order_by(cosine_distance(query_vec))
        .limit(k)
```

**知识库 vs 题库参数差异**：

| 参数 | 知识库 | 题库 |
|------|--------|------|
| `min_score` | 0.3（宽松）| 0.7（严格）|
| `top_k` | 4 | 20 |
| 用途 | 知识问答 | 面试出题 |

---

### 3.5 题库检索与三路分支决策

**核心文件**：`app/services/client/interview_service.py:33-108`

**Query 重写**：

```python
def _build_retrieval_query(target_position, parsed_resume):
    skills = parsed_resume["skills"][:8]    # 只取前 8 个
    return f"{target_position} {' '.join(skills)}"
# → "Python后端 Python Django Flask MySQL Redis Celery Docker Linux"
```

岗位名提供领域锚点，技能列表提供技术细节。

**两阶段检索**：

```
第 1 轮：position_tag = "python_backend" + difficulty = "medium"
  → 不够 → 第 2 轮：position_tag = None + 去重合并
```

先严后宽，兼顾精确率和召回率。

**三路分支**（`recall_k = N × 2`）：

```
cnt >= N     → select_and_adapt_questions (AI 选题+微调, temp=0.3)
0 < cnt < N  → generate_with_seeds (题库全留+AI 补全, temp=0.5)
cnt == 0     → generate_questions (纯 AI 生成, temp=0.7, 无 RAG)
```

| 分支 | source | bank_id | reference_answer | use_count |
|------|--------|---------|-----------------|-----------|
| A | from_bank | 有 | 题库原文 | ✅ +1 |
| B | 混合 | 有的有 | 题库原文/AI写 | 题库题+1 |
| C | ai_fallback | null | AI写(弱) | 无 |

**position_tag 和 difficulty**：管理员给题目打的标签，检索时作为 SQL WHERE 硬过滤，与向量相似度软匹配互补。

---

### 3.6 评分增强与 Agent 集成

**核心文件**：`app/services/client/ai_service.py`、`app/services/client/position_agent_tools.py`

**评分增强（RAG 的 "A"）**：

```
出题时：candidates[i].reference_answer + key_points
  → 存入 interview.questions_data (JSONB)
    → 评分时取出 → 注入 evaluate_answer() prompt
      → "【参考答案要点（评分依据，不要直接读给候选人）】"
      → AI 对照 ground truth 打分，减少幻觉
```

**Agent 5 个 Tool**：

```
Tool 1: get_parsed_resume       → 读简历
Tool 2: build_candidate_profile → AI 提炼画像
Tool 3: match_positions         → 匹配岗位（规则匹配，非向量）
Tool 4: get_position_interview_focus → 获取面试方向
Tool 5: start_mock_interview    → 触发 RAG 出题流程
```

每个 Tool 自己管理 DB session（LangChain `@tool` 拿不到 FastAPI Depends）。

---

### 阶段三 专题问答

**Q8: HNSW 是什么？除了它还有其他索引方式吗？**
HNSW = 分层可导航小世界，把向量组织成多层跳表结构，搜索 O(log N)。pgvector 还支持 IVFFlat（先 K-means 聚类再搜，O(√N)）和暴力搜索（O(N)，100% 精确）。

**Q9: Celery 是什么？和 Web 有什么关系？**
Celery 是 Python 异步任务队列。Web 发任务到 Redis → Celery Worker 从 Redis 取任务执行。Web 负责"接客"（秒回），Celery 负责"干活"（慢慢来），Redis 是中间人。Web 不是把活全丢给 Celery——简单的自己来，复杂的才叫人。单题向量化（0.2s）→ Web 自己做；批量导入 100 题（5s）→ Celery。

**Q10: Redis 消息队列是什么角色？**
Redis 是 Web 和 Celery 之间的"待办篮子"——Web 往里放任务就忘掉（LPUSH），Celery 有空了从里面取出来干（BRPOP）。两队人马各干各的，互不依赖。

**Q11: 文本是怎么解析的？是数据库自带的吗？**
不是。文本提取用 pdfplumber（外部 Python 库），切分用 LangChain RecursiveCharacterTextSplitter，向量化用阿里云 DashScope API，数据库只负责存向量（pgvector）和搜向量（cosine_distance）。

**Q12: 怎么检索的？**
查询文本 → DashScope API → 1024 维向量 → pgvector `cosine_distance()` → WHERE distance ≤ 阈值 → ORDER BY distance → LIMIT k。核心公式：similarity = 1 - distance。

**Q13: 怎么测试召回率？怎么验证 RAG 召回是否准确？**
项目有管理后台手工测试页面（test-retrieve），可以单条验证。要做系统化评测需要：构建标注数据集 → 批量跑 → 算 Precision/Recall/MRR/NDCG。省钱方案：用题库题搜自己看 self-hit rate。

**Q14: 文档清洗怎么做的？**
本项目几乎没有显式清洗。依赖 pdfplumber 提取质量 + 切分时的自然边界断开 + 低检索阈值兜底。常见清洗策略包括：格式清洗（去 HTML/MD 标记）、文本标准化（全角转半角、去多余空白）、结构清洗（去页眉页脚页码）、段落清洗（合并被 PDF 截断的句子）、语义清洗（去无意义内容）。

**Q15: 召回不准怎么办？**
先判断是漏了还是错了。排查顺序：query 重写是否合理 → embedding 质量（自检）→ 阈值是否合适 → 过滤是否太严 → 题库是否缺题。调参：min_score 从 0.7→0.6 提高召回，0.7→0.8 提高精确。最终方案：增加题库覆盖面。

---

## RAG 系统速记核心公式

```
查询文本 → DashScope API → 1024维向量 → pgvector cosine_distance → Top-K → 三路分支 → AI 加工
```

**5 个核心参数**：

| 参数 | 值 | 含义 |
|------|-----|------|
| `KNOWLEDGE_EMBEDDING_DIM` | 1024 | 向量维度 |
| `KNOWLEDGE_CHUNK_SIZE` | 500 | 文档每块大小 |
| `KNOWLEDGE_CHUNK_OVERLAP` | 50 | 相邻块重叠 |
| `QUESTION_BANK_MIN_SCORE` | 0.7 | 题库检索阈值 |
| `QUESTION_BANK_RECALL_FACTOR` | 2 | 召回 N×2 候选 |

---

## 架构全景图

```
┌──────────────────────────────────────────┐
│              前端层                        │
│  ai-interview-frontend (用户端)            │
│  ai-interview-admin (管理端)              │
│  Vue 3 + Pinia + Vue Router              │
└──────────────────┬───────────────────────┘
                   │ HTTP + SSE
┌──────────────────▼───────────────────────┐
│              API 层                       │
│  FastAPI + uvicorn (app:8001)            │
│  18 条路由（8 client + 9 backoffice + 1） │
└──────────────────┬───────────────────────┘
                   │
      ┌────────────┼────────────┐
      ▼            ▼            ▼
┌──────────┐ ┌──────────┐ ┌──────────┐
│PostgreSQL│ │  Redis   │ │  Celery  │
│+pgvector │ │ 缓存+队列 │ │  Worker  │
└──────────┘ └──────────┘ └──────────┘
      │                          │
      └──────────┬───────────────┘
                 ▼
      ┌──────────────────┐
      │   外部 AI 服务     │
      │  DeepSeek (LLM)   │
      │  DashScope (向量)  │
      └──────────────────┘
```

---

---

## 阶段四：进阶架构

### 4.1 Agent 系统

**核心文件**：`app/services/client/position_agent_service.py`、`app/services/client/position_agent_tools.py`

**架构**：

```
POST /position-agent/match
  → PositionAgentService.run_agent()
    → AgentExecutor.ainvoke({"input": "resume_id=42"})
      → LLM 自主决策 → 调 Tool → 拿到结果 → 再决策 → ... → 输出最终 JSON
```

**LLM 配置**：

```python
_llm = ChatOpenAI(
    model="deepseek-chat",
    base_url="https://api.deepseek.com",
    temperature=0.3,      # 低温度，Agent 决策要稳定
    timeout=120,           # 可能调 5 次 tool
)
```

用 LangChain 的 `ChatOpenAI`（不是项目的 `AsyncOpenAI`），因为 `create_tool_calling_agent` 要求 LLM 实现 `BaseChatModel` 接口。

**AgentExecutor 配置**：

```python
AgentExecutor(
    agent=create_tool_calling_agent(llm, tools, prompt),
    tools=POSITION_AGENT_TOOLS,         # 5 个 @tool 函数
    max_iterations=10,                  # 防死循环
    handle_parsing_errors=True,         # 格式错自动重试
    return_intermediate_steps=True,     # 返回中间步骤供前端展示
    verbose=True,                       # 终端打印推理过程
)
```

**5 个 Tool**：

| Tool | 功能 | DB Session |
|------|------|-----------|
| `get_parsed_resume` | 读简历 | 自己开 |
| `build_candidate_profile` | DeepSeek 提炼画像 | 无 |
| `match_positions` | 规则匹配岗位 | 自己开 |
| `get_position_interview_focus` | 获取面试方向 | 自己开 |
| `start_mock_interview` | 触发 RAG 面试 | 自己开 |

每个 Tool 自己管理 DB session——LangChain `@tool` 拿不到 FastAPI `Depends(get_db)`。

**Tool 3 匹配算法**（非向量，纯规则）：

```python
score = core_score * 0.6       # 核心技能匹配
      + nice_score * 0.15     # 加分技能
      + project_score * 0.1   # 项目方向
      + hints_bonus           # 画像指向 +0.15
```

**System Prompt 设计**：

```
5 步严格工作流：
  1. get_parsed_resume → 2. build_candidate_profile → 3. match_positions
  → 4. get_position_interview_focus → 5. 输出最终 JSON

约束：不要跳过步骤、不要编造信息、输出纯 JSON
```

---

### 4.2 Celery 异步任务体系

**核心文件**：`app/core/celery_app.py`、`app/schedule/jobs/`

**三类任务**：

| 任务 | 触发 | 耗时 | 重试 |
|------|------|------|------|
| `ingest_document_task` | 文档上传 | 5-30s | 3次 |
| `batch_embed_questions_task` | 批量导入题 | 5-60s | 3次 |
| `reindex_all_questions_task` | 升级模型 | 1-60min | 无 |

**重试策略**：指数退避 60s → 120s → 180s，`time_limit=600` 硬超时。

**Celery vs BackgroundTasks**：

| | BackgroundTasks | Celery |
|------|----------|--------|
| 运行位置 | 同 Web 进程 | 独立 Worker 进程 |
| 可靠性 | 进程挂任务丢 | Redis 持久化 |
| 重试 | 无 | 3 次 + 退避 |
| 适用 | 轻量可丢 | 重量不可丢 |

**Celery 任务内 `asyncio.run()` 的原因**：Celery Worker 没有事件循环，但 embedding API 和数据库都是 async 的。`asyncio.run()` 临时创建事件循环执行 async 代码。

**Celery Beat**：定时调度器，每分钟触发 demo 任务。可扩展为定期清理过期 token、定期重建索引等。

---

### 4.3 前端架构

**两个 Vue 3 项目，技术栈一致**：Vue 3 + Pinia + Vue Router + Axios + Vite。

| | 用户端 | 管理端 |
|------|------|------|
| 路由 | 8 个 | 12 个 |
| API 前缀 | `/api/v1` | `/api/v1/backoffice` |
| Token key | `token` | `admin_token` |
| 超时 | 60s（Agent 120-180s） | 30s |

**三处锁定**：

```
① 路由守卫（beforeEach）→ 前端体验，没登录弹登录页
② Axios 拦截器 → 自动带 token + 401 自动登出
③ 后端 get_current_user → 安全底线，直接调 API 也通不过
```

**SSE 流式消费**（用户端核心亮点）：

```javascript
// 必须用 fetch 不用 axios（axios 不支持 ReadableStream）
const response = await fetch('/api/v1/interviews/{id}/answer/stream', {
    headers: { 'Authorization': `Bearer ${token}` },
    body: JSON.stringify({ answer })
})
const reader = response.body.getReader()
while (true) {
    const { done, value } = await reader.read()
    // 解析 "data: {...}\n\n" → chunk → 逐字追加 UI / done → 最终分数
}
```

**检索测试页面**（管理端核心）：`QuestionBankTest.vue` 和 `KnowledgeTest.vue`，输入 query + k + min_score → 实时看检索结果及相似度，是 RAG 调试的核心工具。

---

### 4.4 部署与运维

**核心文件**：`Dockerfile`、`docker-compose.yml`、`docker-compose.prod.yml`

**多阶段构建**：先 `pip install` 依赖，再拷贝代码，利用 Docker 层缓存加速构建。

**三环境叠加**：

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up   # 开发
docker compose -f docker-compose.yml -f docker-compose.prod.yml up  # 生产
```

| 差异 | 开发 | 生产 |
|------|------|------|
| 代码挂载 | `./app:/app/app` 热重载 | 无挂载 |
| Nginx | 禁用 | 启用（唯一对外入口） |
| 数据库端口 | 暴露 `5434` | `ports: []`（不暴露） |
| 日志 | 无限制 | `max-size: 10m`, `max-file: 3` |
| 用户 | root（方便） | 非 root `app` 用户 |

**Nginx 角色**：反向代理 + SSL 终结。所有外部请求 → Nginx:443 → 内部 app:8001。静态文件直接由 Nginx 服务。

**6 个容器**：app、celery-worker、celery-beat、postgres(pgvector)、redis、nginx。app/celery-worker/celery-beat 用同一镜像，不同命令。

---

### 阶段四 专题问答

**Q16: Agent 和直接写 if/else 有什么区别？**

Agent 的 LLM 自主决策调用链——能处理意外情况（tool 返回 error 知道停止）、Prompt 即逻辑（改行为不用改代码）、中间结果可视化。代价：延迟高（4-5 次 LLM 调用）、不稳定（偶尔跳过步骤）、成本高（3-5 倍 token 消耗）。本项目场景合理：工具少（5 个）、步骤固定、对延迟不敏感。

**Q17: Celery 任务内为什么要 `asyncio.run()`？**

Celery Worker 进程没有运行中的事件循环，但 embedding HTTP 调用和 asyncpg 数据库操作都需要 `await`。`asyncio.run()` 临时创建一个事件循环来执行 async 代码，执行完销毁。代价是无法复用连接池，但低频任务影响不大。

**Q18: 为什么 SSE 用 fetch 不用 axios？**

axios 不支持 ReadableStream——它等整个响应接收完才返回。fetch 的 `response.body.getReader()` 可以逐块消费数据，实现"逐字吐出"的流式体验。

**Q19: Token 为什么存 localStorage？**

前端完全控制（不依赖服务端 Set-Cookie）、移动端友好、跨域天然支持。代价是 XSS 攻击可以窃取 token——但本项目用 localStorage 是 Vite 前端项目的常见选择。

---

---

## 阶段五：项目深度解读与面试问答

> 本章汇集了模拟面试中面试官针对该项目的深度追问及参考答案，涵盖架构决策、安全边界、工程实践等方面。

---

### 5.1 题库系统

#### Q1: 题库是怎么上传的？

**三种入库路径**：

1. **管理后台单条录入**：在后台页面填表——分类、岗位标签、难度、题目内容、参考答案、关键得分点。提交后同步向量化，一条龙完成。

2. **JSON 批量导入**：后台导入页面支持粘贴 JSON 数组或上传 `.json` 文件，一次最多 500 条。后端分两步处理——第一步同步写入数据库（embedding=NULL，接口秒回），第二步通过 Celery 异步向量化。这个"先落库、后加工"的设计是为了避免 500 道题逐条向量化导致 HTTP 超时。

3. **AI 临时生成（不入库）**：面试出题时如果题库召回不够，DeepSeek 现场生成题目补足数量。这些题标了 `source="ai_fallback"`，存进当次面试的 `questions_data` JSON 字段里，但**不回写题库**，用完就丢了。

**为什么 JSON 而不是 CSV**：题库每条都有数组字段（key_points、tags），CSV 处理嵌套结构很别扭，JSON 天然适配。

---

#### Q2: 如果两道题差不多，怎么去重？

**当前状态：整个系统几乎没有去重逻辑。**

- **入库时**：`question_bank` 表连唯一约束都没有，同一道题导入十遍就有十条记录，只差 ID。
- **检索时**：RAG 只按余弦相似度排序取 Top K，没有做多样性过滤。如果库里有十道"Python GIL 是什么"的变体题，全会被捞出来。
- **仅有的去重**：两轮检索结果合并时按 ID 去重，但那只是防同一条记录出现两次，对于"不同记录问同一个知识点"无能为力。

**改进方案（按实现难度递进）**：

1. 数据库加 MD5 hash 唯一索引——防完全相同的题，改个表述就绕过。
2. 入库时做语义相似度检查——拿题目向量去 pgvector 查一下，相似度 > 0.95 弹警告或自动跳过。
3. 检索阶段加 MMR（最大边际相关性）——在"与查询相关"和"彼此之间不重复"之间做平衡，保证最终选出的题目扎堆在不同知识点上。

---

#### Q3: AI 补全出题，怎么判断出的题对不对？

**当前做法：信任 AI，不做验证。**

三种出题分支的质量可控性差距很大：

| 分支 | 质量 | 说明 |
|------|------|------|
| 题库充分（AI 选题+微调） | 可控 | 题目和答案都是人工审核过的，AI 只做选择和措辞调整 |
| 题库不足（AI 补全） | 有风险 | AI 补的题没有 bank_id，答案没有人工审核 |
| 纯 AI 生成 | 最不可控 | AI 既出题又评分，自己出的题自己判，幻觉风险最高 |

**改进方案**：

- **约束出题范围**：Prompt 限制 AI 只出"有标准答案的基础知识题"，不出开放题。
- **用户反馈闭环**：AI 出的题如果用户对评分有异议，标记进入审核队列，管理员一键"通过并入库"或"驳回"。
- **降低降级概率**：与其阈值 0.7 截断导致走到纯生成分支，不如把阈值降到 0.5，让 AI 做"编辑"而不是"创作"。

---

### 5.2 状态机设计

#### Q4: 项目里的状态机是怎么设计的？

**两套状态机，用"字符串状态 + 守卫检查"实现，没有引入状态机框架。**

**简历解析状态机**：`pending → parsing → completed/failed`

```
上传PDF → status="parsing"
  → pdfplumber提取文本 → 失败: status="failed"
  → 提取成功 → AI解析简历 → AI分析简历 → 成功: status="completed"
                                     → 失败: status="failed"
```

核心守卫：`start_interview` 里检查 `resume.status != "completed"` 直接拒绝，防止简历还在解析中就开始面试。

**面试流程状态机**：`in_progress → completed`

- `start_interview`：创建记录时设 `status="in_progress"`，返回第一道题
- `submit_answer`：先检查 `if interview.status == "completed"` 拒绝，不是最后一题推进 index，是最后一题则 `status="completed"` + 计算总分 + 生成报告
- `get_report`：检查 `if interview.status != "completed"` 拒绝

**设计价值**：每一条守卫都对应一个真实的用户误操作场景——解析中就点开始、面试结束了又提交答案、没完成就想看报告。全堵住了。

---

### 5.3 RAG 检索深挖

#### Q5: 三路分支的兜底逻辑有没有隐患？

如果两轮检索都因为 `min_score=0.7` 返回 0 条，代码走到"纯 AI 生成"分支。**三个隐患**：

1. **阈值太硬**：冷门岗位题库稀疏，相似度 0.65 的题被丢弃。热门和冷门岗位用同一个阈值不合理。
2. **评分质量下降**：AI 生成的题没有 `reference_answer` 和 `key_points`，评分缺少锚点，同一用户两次面试标准不一致。
3. **生成结果不回收**：AI 临时生成的题用完丢弃，下次同岗位还得重新生成，浪费 API 成本。

**改进**：加降级阈值——第一轮不够时降到 0.5 再搜一轮；AI 纯生成的结果加异步回写逻辑。

---

#### Q6: 知识库设计——到底有几个知识库？

**两套独立的向量存储，存在同一个 pgvector 里**：

| | 题库（Question Bank） | 知识库（Knowledge Base） |
|------|------|------|
| 粒度 | 一题一行 | 一个文档多行 chunk |
| 向量内容 | question + reference_answer 拼接 | 文档切片 |
| 检索阈值 | 0.7（严格） | 0.3（宽松） |
| 面试中使用 | ✅ RAG 出题主数据源 | ❌ 未接入业务 |
| 用途 | 面试出题 | 文档语义搜索（后台测试用） |

**知识库的处理管线**：上传 PDF/MD/TXT → pdfplumber 提取文本 → RecursiveCharacterTextSplitter 切块（500字/50重叠，支持中文标点分隔）→ DashScope 批量向量化（每批25条，1024维）→ 写入 knowledge_chunks 表。

**知识库目前是半成品**——文档可以上传、索引、检索、管理，但 `retrieve_chunks` 在面试流程中没有任何地方调用。当初设计的意图是弥补题库冷启动覆盖不足，优先级原因没来得及集成。接入方案：出题时并行检索题库和知识库，知识库结果作为出题的上下文参考。

---

### 5.4 安全与并发

#### Q7: 用户改密码后，旧的 access token 还能用吗？

**能用，这是一个安全漏洞。**

项目 access token 是纯 JWT 无状态校验——只查签名和过期时间，不查数据库。Refresh token 虽然存了 `Token` 表有 `is_active` 字段，但只在 refresh 接口里校验。改密码后，旧的 access token 在 30 分钟内依然有效。

**修复方案（按复杂度递进）**：

1. **token_version**：用户表加 `token_version` 字段，签 JWT 时写入 payload，改密码时 +1。中间件比对，不匹配就拒绝。全部旧 token 瞬间失效，不需要黑名单。
2. **Redis 黑名单**：改密码时把旧的 `jti` 写入 Redis，过期时间设为剩余有效期。多一次网络调用。
3. **接受风险窗口**：30 分钟对于非金融业务可接受，Google/GitHub 也是短 access token + refresh token 轮换。

---

#### Q8: SSE 流式提交的并发问题

`submit_answer_stream` 没有锁。如果网络抖动导致前端重试时两个请求同时跑：

1. 两者都通过 `status == "completed"` 守卫检查
2. 同一道题存了**两份候选人消息**
3. `current_question_index` 被推了两次，**跳题**
4. 报告可能被生成两次

**修复方案**：

- **数据库行锁**（推荐）：`SELECT ... FOR UPDATE`，第二个请求阻塞等第一个提交
- **乐观锁**：Interview 表加 version 字段，WHERE 带 version 条件
- **Redis 分布式锁**：适合多实例部署

面试场景本质是单用户串行答题，加行锁几乎没有性能损失。更根本的思路是：前端 SSE 断了应该先查 `current_question_index` 再决定是否重放，而不是无脑重试。

---

### 5.5 Agent 系统深度问答

#### Q9: 既然 Tool 调用顺序是固定的，为什么用 Agent 而不是顺序函数？

**Agent 的价值**：

1. **LLM 负责"判断"，不负责"执行"**：build_candidate_profile 返回的画像如果 primary_stack 为空，LLM 可以决定"情报不够，不再继续"，而不需要硬编码 if-else 处理所有异常分支。
2. **自然语言输出没法用函数生成**：推荐理由（"该候选人 Django 项目经验与岗位契合"）、next_actions，需要 LLM 综合前面所有结果做语义归纳。
3. **Tool 输入输出自动映射**：LLM 自己从上一个 Tool 返回的 dict 里提取需要的字段传下一个，不需要胶水代码。

**Agent 的代价**：

1. **不确定性**：温度 0.3 只是降低，同一份简历两次推荐结果可能不同
2. **延迟和成本**：5 个 Tool + 最终输出 = 至少 6 次 LLM 调用，顺序函数只需要 2 次
3. **不可控**：Prompt 里写死了流程，但 LLM 不保证严格遵守

**结论**：对于 5 步固定流程，Agent 是"大材小用"。更合理做法——`match_positions` 评分用纯 Python 直接调用，AI 只负责画像构建和最终输出生成。6 次 LLM 调用降到 2 次，结果也更稳定。

---

#### Q10: Agent 中间步骤的可观测性够吗？

**不够。当前 `steps_summary` 每条只截 200 字符，排查困难**：

- `parsed_resume` 可能一两千字符，200 字符只看到开头
- `match_positions` 返回的推荐列表每个有 reasons 和 missing_skills，上千字符
- Agent 跑一半挂了，异常时 `steps_summary` 返回空列表，丢失全部中间信息

**改进方案**：

1. 每次 Agent 运行分配 `run_id`（UUID），全链路日志带这个 ID
2. 完整记录每个 Tool 的输入输出到数据库，不截断
3. 加耗时统计——每个 Tool 调了多久，LLM 思考了多久
4. 接入 LangSmith/LangFuse，自动记录完整 trace
5. 把 LLM 的 agent_scratchpad 也落库，排查"为什么做了这个决策"时能看到每一步的 reasoning

---

#### Q11: Agent 怎么测试？

**可分层的测试策略**：

| 层级 | 内容 | 方式 |
|------|------|------|
| 纯函数单测 | `_calculate_match_score`、`_extract_json`、`_build_retrieval_query` | Table-driven test，20+ 用例 |
| Mock 单测 | 单个 Tool（mock AI + mock DB），验证输出结构 | 注入假数据 |
| VCR 集成测试 | 完整 Agent 流程，首次录 AI 响应到 fixture，后续回放 | `vcrpy` 录播回放 |
| 稳定性测试 | 同一份简历跑 10 次，Top 1 岗位至少 8 次一致 | Nightly build，不应放 CI |

**关键认知**：确定性逻辑从 Agent 里剥离出来单独测。`_calculate_match_score` 的排序结果就是"正确答案"，Agent 的选择和这个算法一致就是对的。LLM 生成的自然语言部分（reasons、next_actions）没法严格断言，只能人工抽查。

---

#### Q12: Agent 的工具链事务怎么处理？

**每个 Tool 自己开 DB session（`async with get_session_local()()`），没有全局事务。**

但 5 个 Tool 里前 4 个是只读操作，只有 Tool 5（`start_mock_interview`）真正写数据库。所以"Tool 3 失败要不要回滚 Tool 1、2"在当前业务下不成立——前面没有写入。

Tool 5 的隐患：`start_interview` 内部有多次 `commit()`，如果第一次 commit 成功后第二次抛异常，会留下孤立的 interview 记录（status=in_progress 但没有面试官消息）。

**改进**：Tool 5 的事务边界外移——要么全成功要么全失败。或者外层 `run_agent` 加 try-except，捕获异常后清理垃圾数据（补偿事务）。

---

#### Q13: 为什么做成链式设计？

**数据依赖天然是线性的，不是刻意设计**。每一步都强依赖上一步的输出——没有简历画不了画像，没有画像算不了匹配分，不知道岗位查不了面试方向。写成普通代码也必须是这个顺序。

**链式的核心价值**：

1. **中间结果可见**：每一步的输出都是透明的，出问题能定位到具体环节。如果一步到位全扔给 AI，排查只能靠猜。
2. **AI 幻觉被隔离**：每一步有检查点——Tool 1 返回空则链断，不会让错误数据级联放大。
3. **中间产物独立复用**：画像可以单独展示给用户，匹配结果可以让用户自己对比选择，不需要系统替他做主。
4. **确定性逻辑和 AI 推理分开**：能写死的就写死（匹配公式是纯 Python），AI 只在语义理解环节介入。
5. **独立可测**：每个环节可以 mock 掉上下游单独测。

---

#### Q14: 如果中间加一个环节会怎么样？

**充分体现了链式设计的扩展性**。比如在匹配完岗位之后加一个"技能差距分析"：

Agent 模式下：写一个新 Tool 函数 → 塞进 `POSITION_AGENT_TOOLS` 列表 → Prompt 里加一行步骤。改两行代码五分钟搞定。但风险是 LLM 可能不按顺序调，需要回去改 Prompt 加更强约束。

普通代码模式下：在 `match_positions` 和 `get_position_interview_focus` 之间插一行函数调用。一分钟搞定，执行顺序硬保证。

**关键结论**：插入一个不吃下游输入的新环节——上下游接口完全不动，就像水管中间接一段新管子。但如果新环节要改变下游的输入（比如差距分析结果影响出题方向），就需要改下游接口。这取决于当初接口有没有预留扩展空间。

---

### 5.6 数据可靠性

#### Q15: JSON 提取的健壮性如何？

**`_extract_json` 有三层兜底，但都有盲区**：

1. 第一层：整段 `json.loads`，最理想
2. 第二层：正则找 `\`\`\`json ... \`\`\`` 代码块逐个解析
3. 第三层：`raw_decode` 从第一个 `{` 或 `[` 开始扫描——但如果 LLM 返回里先有一个示例 JSON 再给真正的结果，会抓到错误的 JSON

**降级策略**：全部失败抛 `ValueError`。调用方如 `build_candidate_profile` 捕获后返回 `{"error": "AI 输出解析失败", "raw": raw[:200]}`。Agent 的 System Prompt 虽然要求"看到 error 不要继续调后续 Tool"，但这是靠文字约束 LLM 行为，不是代码强制。

**改进**：第三步改成从**最后一个** `{` 开始扫描（LLM 习惯先解释再给 JSON）；关键路径解析失败应重试一次 LLM 调用，而不是带 error 继续跑。

---

#### Q16: 多租户是怎么实现的？

**当前代码没有多租户实现。** User、Resume、Interview 等所有业务表都没有 `tenant_id` 字段。项目描述里的"共享数据表 + 租户 ID 字段"只是设计阶段的想法，没落地。当前的隔离方式是每个用户只能看自己的数据（`WHERE user_id = xxx`），这是普通用户级隔离，不是多租户。

**如果要实现**：所有业务表加 `tenant_id`、JWT 里带 tenant_id、SQLAlchemy 查询自动注入 `WHERE tenant_id = ?`、中间件拦截跨租户访问。

---

#### Q17: Tool 自己开 session 有什么问题？

工具函数用 `async with get_session_local()() as db` 每次开独立 session。本身 `async with` 退出时会归还连接，`pool_recycle=1800` 是兜底。真正的风险：

1. **事务边界不可控**：Agent 流程是逻辑上的长事务（5 步），物理上是 5 个独立小事务，前面的读和后面的写之间数据可能被外部改动。
2. **连接泄漏风险**：Celery 任务里如果异常退出没正确 close，独立引擎的连接池会一直占着。但好在 pool_size=5 不大，影响有限。

---

### 5.7 画像构建

#### Q18: 画像构建是什么？为什么不直接用简历数据匹配？

画像构建是 Agent 的 Tool 2，**把简历的散装数据提炼成结构化画像**。

简历解析出来的数据是散的——技能列表是一堆字符串，项目经历是长文本。直接拿去匹配岗位模板，纯字符串匹配不知道"用过 Docker 部署项目"和"容器化经验"算不算匹配。

所以让 DeepSeek 重新组织成固定结构：`experience_level`（校招/初级/中级/高级）、`primary_stack`（核心技能最多 8 个）、`secondary_stack`、`project_directions`（项目方向标签）、`strong_points`、`weak_points`、`position_hints`（建议匹配的岗位）。

然后 `match_positions` 拿这个结构化的画像做**纯数学计算**——核心技能匹配 60%、加分技能 15%、项目方向 10%、hints_bonus 15%。把"判断"和"计算"分开：AI 只负责它擅长的语义归纳，后续评分是确定性的。

**风险**：画像质量完全依赖一次 LLM 调用。如果 `build_candidate_profile` 把 primary_stack 写歪了，后面的匹配全偏。越靠前的步骤越关键。

---

### 5.8 全链路走通

#### Q19: 从头到尾每个环节做了什么？

```
注册登录 → 上传简历 → AI解析简历 → Agent岗位匹配
                                        ↓
                                RAG出题 ← 面试方向
                                   ↓
                              一题一题回答
                              AI逐题评分
                                   ↓
                              最后一题 → 生成报告
```

**环节一：注册登录**。邮箱注册 → 密码校验（8位+字母+数字+特殊字符）→ 异步发验证邮件（Celery + Brevo）。登录返回两个 JWT：access token 30 分钟，refresh token 7 天存数据库。

**环节二：上传简历**。PDF 存磁盘 → 状态 `parsing` → pdfplumber 提取文本 → DeepSeek 做两件事：parse_resume（文本→结构化 JSON）和 analyze_resume（JSON + 岗位 → 优劣势评估）→ 都成功标 `completed`。对实习岗位和正式岗位用不同的评价标准。

**环节三：Agent 岗位匹配**。5 个 Tool 按序执行：读简历 → AI 画像构建 → 规则匹配岗位 → 获取面试方向 → 启动面试。最终输出结构化推荐 JSON 含 Top 3 岗位、匹配分、缺失技能、下一步建议。

**环节四：模拟面试**。构造检索 query → pgvector 余弦距离搜索（首次带岗位标签，不够则放宽再搜，两轮去重合并）→ 三路分支（够/不够/没有）→ 出题完成，逐题回答，AI 对照 key_points 评分，支持 SSE 流式推送。

**环节五：生成报告**。所有题目、回答、得分打包 → DeepSeek 生成综合评估 → 含总分、优势维度、薄弱维度、逐题明细、改进建议 → 以 JSON 存 `interviews.report`。

整个链路 AI 调用集中在四个节点：简历解析、画像构建、题目生成、答题评分。其他节点全是确定性逻辑。

---

### 5.9 项目使用体验

#### Q20: 这个项目你自己用过吗？

面试前用项目做了四五轮模拟面试，主攻 Python 后端和 AI 应用方向。用下来发现两个问题：

1. **冷门方向题库太薄**：AI 应用开发的题大部分是通用 Python 题，跟 AI 落地的业务场景关联不够，后来自己补了一波 JSON 导入。
2. **评分偏严**：初始评分提示词把得分点卡太死，导致经常出 6-7 分。后来把提示词调松了。

项目写完不是放着的——自己就是第一个用户，靠自己的使用反馈迭代改进。最好的需求来源就是自己每天在用。

---

> 生成时间：2026/06/26
> 更新时间：2026/07/19
> 学习进度：阶段一 ✅ | 阶段二 ✅ | 阶段三 ✅ | 阶段四 ✅ | 阶段五 ✅
