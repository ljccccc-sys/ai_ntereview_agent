# AI 面试助手

AI 面试助手是一个面向求职者和面试运营人员的智能模拟面试平台。求职者可以上传简历、选择目标岗位、完成多轮问答并获得 AI 评分与面试报告；管理员可以维护用户、岗位模板、题库、知识库和题目反馈。

项目由 Vue 用户端、Vue 管理端和 FastAPI 后端组成，并使用 PostgreSQL/pgvector 保存业务数据与向量索引，使用 Redis + Celery 执行缓存、队列和耗时任务。

## 功能概览

### 求职者端

- 邮箱注册、登录、忘记密码和 JWT 鉴权
- PDF/Word 简历上传、解析和个人资料管理
- 按岗位模板生成模拟面试
- 基于题库、知识库和岗位信息进行题目召回
- 逐题提交回答，获得 AI 评分、优缺点和改进建议
- 查看面试记录、评分明细和完整报告
- 岗位匹配 Agent：根据简历画像匹配岗位并给出建议
- 面试题反馈与等待名单

### 管理端

- 用户和面试记录管理
- 岗位模板管理
- 题库导入、编辑、测试、适用性配置和反馈处理
- 知识文档上传、向量化、检索测试和详情查看
- RAG 检索参数、题库召回和 AI 兜底策略配置

### 平台能力

- PostgreSQL + pgvector 向量检索
- 支持向量检索和混合检索（RRF）
- Redis 缓存、分布式锁、模型熔断和 Celery 消息队列
- 答案评分缓存，降低重复模型调用
- OpenTelemetry、Prometheus、Jaeger、Alertmanager 可观测性组件
- Alembic 数据库迁移和 pytest 自动化测试

## 系统架构

```mermaid
flowchart LR
    User[求职者] --> Web[Vue 用户端 :3000]
    Admin[管理员] --> Console[Vue 管理端 :3001]
    Web --> API[FastAPI API :8006]
    Console --> API
    API --> DB[(PostgreSQL + pgvector)]
    API --> Redis[(Redis)]
    API --> AI[DeepSeek]
    API --> Embedding[DashScope Embedding]
    Redis --> Worker[Celery Worker]
    Worker --> DB
    API --> Files[uploads 本地文件存储]
```

后端提供两组 API：

- 用户 API：`/api/v1/...`
- 管理 API：`/api/v1/backoffice/...`

开发环境下会挂载分离的接口文档应用：

- 用户 Swagger：`http://localhost:8006/client/docs`
- 用户 ReDoc：`http://localhost:8006/client/redoc`
- 管理 Swagger：`http://localhost:8006/backoffice/docs`
- API 文档导出：`http://localhost:8006/api-docs/`
- 健康检查：`http://localhost:8006/api/v1/config/health`

## 技术栈

| 层次 | 技术 |
| --- | --- |
| 用户端 / 管理端 | Vue 3、Vue Router、Pinia、Axios、Vite |
| API 服务 | Python 3.12、FastAPI、Pydantic、Uvicorn |
| 数据访问 | SQLAlchemy 2、asyncpg、Alembic |
| 数据存储 | PostgreSQL 16、pgvector |
| 缓存与异步任务 | Redis 7、Celery、Celery Beat |
| AI 能力 | DeepSeek 文本模型、阿里云 DashScope Embedding、LangChain |
| 文件处理 | pdfplumber、PyPDF2、python-docx |
| 质量与监控 | pytest、OpenTelemetry、Prometheus、Jaeger、Alertmanager |
| 部署 | Docker、Docker Compose、Nginx |

## 目录结构

```text
ai-interview-agent/
├── ai-interview-backend/       # FastAPI 后端、模型、服务、迁移和测试
│   ├── app/api/client/         # 用户端 API
│   ├── app/api/backoffice/     # 管理端 API
│   ├── app/models/             # ORM 模型
│   ├── app/services/           # 业务服务
│   ├── app/scripts/            # 数据导入、评测和维护脚本
│   ├── migrations/             # Alembic 迁移
│   └── tests/                  # 自动化测试
├── ai-interview-frontend/      # 求职者端 Vue 应用
├── ai-interview-admin/         # 管理后台 Vue 应用
├── 项目截图/                   # 功能截图
└── .github/workflows/          # CI 工作流
```

## 环境要求

- Python 3.12+
- Node.js 20+
- npm 10+ 或 pnpm
- Docker Desktop / Docker Engine 及 Docker Compose v2
- 可访问的 DeepSeek API Key
- 可访问的 DashScope API Key（知识库向量化需要）

## 快速启动（Docker，推荐）

以下命令在 `ai-interview-backend` 目录执行。

### 1. 配置环境变量

```powershell
cd ai-interview-backend
Copy-Item .env.example .env
```

编辑 `.env`，至少设置以下配置：

```dotenv
DEEPSEEK_API_KEY=你的-DeepSeek-Key
DASHSCOPE_API_KEY=你的-DashScope-Key
SECRET_KEY=请替换为随机长字符串
ADMIN_INITIAL_PASSWORD=请替换为管理员初始密码
```

生产环境请同时修改数据库密码、管理员邮箱、JWT 密钥以及文件存储配置。不要把 `.env` 或真实密钥提交到版本库。

### 2. 启动后端及依赖服务

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

默认端口：

| 服务 | 地址 |
| --- | --- |
| FastAPI | `http://localhost:8006` |
| PostgreSQL | `localhost:5434` |
| Redis | `localhost:6382` |

如果使用生产编排，可执行：

```powershell
docker compose up -d --build
```

监控组件使用 `monitoring` profile 启动：

```powershell
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml --profile monitoring up -d --build
```

### 3. 初始化或升级数据库

```powershell
docker compose exec app alembic upgrade head
```

### 4. 启动前端

在仓库根目录分别打开两个终端：

```powershell
cd ai-interview-frontend
npm ci
npm run dev
```

```powershell
cd ai-interview-admin
npm ci
npm run dev
```

访问：

- 用户端：`http://localhost:3000`
- 管理端：`http://localhost:3001`

前端开发服务器会把 `/api` 和 `/uploads` 代理到 `http://127.0.0.1:8006`。如需修改后端地址，可在对应前端目录创建 `.env.local`：

```dotenv
LOCAL_API_TARGET=http://127.0.0.1:8006
```

## 本地开发启动

### 后端

建议先用 Docker 启动 PostgreSQL 和 Redis，再在本机运行 FastAPI。

```powershell
cd ai-interview-backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
alembic upgrade head
python main.py
```

后端默认监听 `0.0.0.0:8006`。开发环境下会启用自动重载。

### Celery

需要执行简历解析、邮件或其他异步任务时，另开终端启动 Worker 和 Beat：

```powershell
cd ai-interview-backend
.\.venv\Scripts\Activate.ps1
celery -A app.core.celery_app worker --loglevel=info
celery -A app.core.celery_app beat --loglevel=info
```

## 测试与构建

运行后端测试：

```powershell
cd ai-interview-backend
pytest -q
```

运行前端生产构建：

```powershell
cd ai-interview-frontend
npm ci
npm run build

cd ..\ai-interview-admin
npm ci
npm run build
```

CI 工作流位于 `.github/workflows/phase2-quality.yml`，会检查后端测试、RAG 数据集校验、Docker Compose 配置以及两个前端的生产构建。

## RAG 与题库流程

1. 管理员上传知识文档或导入题库。
2. 后端切分文档，调用 DashScope 生成 Embedding，并写入 PostgreSQL/pgvector。
3. 面试开始时，根据岗位、简历和历史面试记录召回候选题目。
4. 根据 `RAG_RETRIEVAL_MODE` 选择向量检索或混合检索。
5. DeepSeek 负责题目生成、答案评分和报告生成。
6. 评分结果按内容哈希和版本缓存，避免重复调用模型。

相关配置集中在 `.env`，常用参数包括：

```dotenv
KNOWLEDGE_EMBEDDING_MODEL=text-embedding-v3
KNOWLEDGE_EMBEDDING_DIM=1024
KNOWLEDGE_TOP_K=4
QUESTION_BANK_TOP_K=20
RAG_RETRIEVAL_MODE=vector
RAG_HYBRID_PERCENT=0
QUESTION_SCOPE_MODE=legacy
```

修改 Embedding 维度或模型后，需要重新构建对应向量索引并重新向量化数据。

## 数据与文件

- PostgreSQL 数据存放在 Docker volume `postgres-data`。
- Redis 数据存放在 Docker volume `redis-data`。
- 上传的简历、头像和知识文件默认位于后端 `uploads/`。
- 生产环境应使用独立持久化磁盘或对象存储，并建立备份与恢复流程。

常用维护命令：

```powershell
docker compose ps
docker compose logs -f app
docker compose exec app alembic current
docker compose exec app alembic upgrade head
docker compose down
```

## 部署注意事项

- 必须替换 `.env` 中的默认密码、JWT `SECRET_KEY`、管理员初始密码和第三方 API Key。
- 生产环境应将 CORS 配置为明确的前端域名，并通过 HTTPS 保护登录和简历传输。
- 上传目录包含简历等敏感信息，部署时应限制静态访问权限，并为下载接口增加归属校验。
- 管理 API 只能暴露给可信网络或经过认证的反向代理。
- `OTEL_ENABLED` 默认关闭；启用监控时需要同时启动 monitoring profile，并检查 Prometheus、Jaeger 和 Alertmanager 的数据链路。
- 外部模型调用依赖网络和 API 配额，建议配置超时、重试、熔断和告警参数。
- 数据库迁移、向量重建和生产发布前应先完成备份，并在预发布环境验证。

## 已知限制

当前仓库仍处于持续迭代阶段，以下事项需要在正式生产前进一步确认：

- 部分安全加固项（文件访问、资源归属校验、生产 CORS 等）仍需结合部署环境复核。
- 监控组件虽然已提供编排和配置，但默认不开启，不能仅凭代码存在判断监控已生效。
- AI 输出受外部模型版本、网络和提示词影响，题目质量与评分结果应通过评测集持续回归。
- 混合检索和分层出题策略由环境变量控制，变更前应记录版本、灰度比例和评测结果。

## 项目截图

截图位于 [`项目截图/`](./项目截图/)，包括题库导入、知识库向量化、岗位模板、简历解析、面试流程、岗位匹配和面试报告等页面。

## 相关文档

- [AI 面试助手完整架构与业务审查报告（小白版）](./AI面试助手完整架构与业务审查报告（小白版）.md)
- [AI 面试助手第三阶段生产化更新报告](./AI面试助手第三阶段生产化更新报告.md)
- [AI 面试助手阶段二混合检索调优与验收报告](./AI面试助手阶段二混合检索调优与验收报告.md)
- [题库和知识库文档](./题库和知识库文档（用于后台上传）/)

## 许可证

仓库当前未声明开源许可证。除非项目维护者另行授权，请不要将代码、题库、知识文档或生成内容用于未授权的商业分发。
