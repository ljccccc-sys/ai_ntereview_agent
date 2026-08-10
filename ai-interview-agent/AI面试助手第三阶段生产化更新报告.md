# AI 面试助手第三阶段生产化更新报告

## 更新时间

- 2026-08-10 16:19:04 +08:00

## 更新范围

- 简历 PDF 解析与 AI 分析异步化。
- 持久化任务状态与用户端状态轮询。
- OpenTelemetry 指标和 Trace 采集。
- Prometheus、Jaeger、Alertmanager 自托管监控栈。
- DeepSeek 与 DashScope Redis 共享熔断、传输重试和超时治理。

## 具体变更

### 简历异步解析

- 上传接口改为创建简历记录、持久化预生成的 Celery task id 后投递任务，并返回 HTTP 202。
- 对外继续使用 `resume_id`，同时返回相同值的 `task_id` 和 `status_url`。
- 新增 `/api/v1/resumes/{resume_id}/status`，只返回状态、进度、阶段、重试次数、错误和时间戳。
- 新增 `pending/queued/parsing/retrying/completed/failed` 状态流转、三次递增退避重试和重复投递保护。
- 上传文件使用用户 ID 加 UUID 的安全存储名，避免同名覆盖和路径穿越。
- 前端改为轮询状态接口，并展示服务端持久化进度和重试状态。

### 可观测性与告警

- FastAPI 和 Celery worker 可通过 OTLP 上报 Trace 与指标，并自动采集 FastAPI、SQLAlchemy、Redis、Celery 和 HTTPX 链路。
- 响应保留 `X-Request-ID`，有活动 Trace 时增加 `X-Trace-ID`。
- 现有进程内指标快照保持兼容，同时写入 OTel Counter、Histogram 和 Gauge。
- 新增 HTTP、简历任务、模型调用、token、熔断和状态存储异常指标。
- 新增 OTLP Collector、Prometheus 持久化卷、Jaeger Badger 持久化卷和 Alertmanager。
- 新增 HTTP 错误率/P95、简历失败率、模型错误率和熔断打开告警。
- `ALERTMANAGER_WEBHOOK_URL` 为空时告警只在 Alertmanager UI 展示，配置后发送通用 Webhook。

### 外部模型治理

- DeepSeek 与 DashScope 使用独立 provider 熔断状态。
- Redis Lua 脚本原子处理 open/half-open 探测和失败计数；Redis 异常时降级为进程内隔离状态。
- 默认连续 5 次瞬时错误打开 30 秒，半开只允许一个探测请求。
- HTTP 429、5xx、连接错误和超时最多重试两次；业务校验和 JSON 格式错误不进入熔断计数。
- 熔断打开时 HTTP 返回统一 503，Celery 任务进入 retrying，不生成默认解析或伪造结果。
- 用户可见任务错误已脱敏，详细异常仅进入服务日志和 Trace 状态。

## API 与数据库影响

- 新迁移 head：`l9a0b1c2d3e4`。
- `resumes` 新增 `progress`、`stage`、`error_message`、`retry_count`、`celery_task_id`、`started_at`、`completed_at`。
- `status` 改为非空并增加索引；`celery_task_id` 增加唯一约束。
- 上线前必须执行 `alembic upgrade head`，并同时更新 API 与 Celery worker 镜像。
- 上传接口从同步 200 改为异步 202；现有详情接口保持兼容。

## 部署影响

- 后端新增 OpenTelemetry Python 依赖，需要重新构建 API、worker 和 beat 镜像。
- 默认 `OTEL_ENABLED=false`，基础服务不依赖监控栈。
- 启用完整监控栈：

  `docker compose -f docker-compose.yml -f docker-compose.monitoring.yml --profile monitoring up -d --build`

- 生产环境可在上述命令中叠加 `docker-compose.prod.yml`。
- Prometheus、Jaeger 和 Alertmanager 默认仅绑定本机端口；保留期和 Webhook 通过环境变量配置。

## 验证证据

### 已完成

- 修改文件 Python 编译：通过。
- 新增异步任务/熔断/API 针对性测试：最终 `10 passed`。
- 完整后端测试：`57 passed, 5 skipped`；跳过项为原有需显式测试数据库条件的集成测试。
- 前端 Vite 生产构建：通过，107 个模块完成转换。
- Base、dev、prod、monitoring 四套 Compose 配置解析：通过。
- Alembic 在独立临时 PostgreSQL 数据库从空库完整升级到 `l9a0b1c2d3e4`：通过。
- 新增 OpenTelemetry 固定版本在 Python 3.12 一次性容器中执行 pip dry-run：全部依赖可解析。

### 阻断或未完成

- 最终一次全量后端复跑因本地审批服务返回 503 未执行；最后的增量改动已由最终 10 个针对性测试覆盖。
- 后端镜像实际重建被 Dockerfile 配置的阿里云 PyPI 镜像 SSL EOF 阻断；失败发生在下载既有 `asyncpg`，新增 OTel 依赖解析已另行验证。
- 全仓 `compileall` 仍被既有 `app/exceptions/db_exceptions.py` 的字符串引号语法错误阻断；本次修改的 Python 文件均单独编译通过。
- 临时迁移验证库 `ai_interview_phase3_verify_019fea83` 的清理操作因审批服务 503 未获执行授权，需要后续人工删除。
- 未调用真实 DeepSeek、DashScope 或告警 Webhook，避免产生外部费用和通知。

## 已知问题

- 未启用 monitoring override 时不会导出 OTel 数据，这是为了避免未部署 Collector 时产生持续连接错误。
- 同步 Embedding 入口仍受供应商 SDK 自身连接超时和 Celery 任务硬超时共同约束；正式批处理链路当前使用异步 Embedding 入口。
- Prometheus 告警阈值是初始默认值，上线获得真实 QPS 和延迟数据后需要重新校准。

## 下一步

1. 网络恢复后重新构建镜像并在预览环境启动 monitoring profile。
2. 执行生产迁移前备份，再运行 `alembic upgrade head`。
3. 使用测试账号上传 PDF，验收 202、状态轮询、Celery worker 和 Trace 串联。
4. 配置告警 Webhook，执行一次可控测试告警并确认恢复通知。
5. 根据一至两周真实指标调整告警阈值、Trace 采样率和 Prometheus 保留期。
