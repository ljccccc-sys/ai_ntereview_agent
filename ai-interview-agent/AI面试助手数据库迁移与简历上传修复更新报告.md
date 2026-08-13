# AI 面试助手数据库迁移与简历上传修复更新报告

## 更新时间

2026-08-11 19:13（Asia/Shanghai）

## 更新范围

本次仅修复本地 Docker 开发环境中的数据库结构版本落后问题，没有修改业务源代码、前端代码或运行配置。

## 问题现象

用户在简历上传页面提交 PDF 后，接口返回“服务器内部错误”，简历无法进入异步解析流程。

后端日志中的实际错误为：

```text
asyncpg.exceptions.UndefinedColumnError:
column "progress" of relation "resumes" does not exist
```

上传接口已经把 PDF 写入 `uploads/resumes`，但在创建 `resumes` 数据库记录时失败并回滚，因此没有投递 Celery 解析任务。

## 根本原因

运行中的数据库 Alembic 版本为：

```text
j7e8f9a0b1c2
```

当前代码和迁移目录的最新版本为：

```text
l9a0b1c2d3e4
```

数据库缺少以下两次迁移：

- `k8f9a0b1c2d3`：评分结果持久缓存、题目 revision 和面试消息评分审计字段。
- `l9a0b1c2d3e4`：简历异步任务的进度、阶段、错误、重试次数和 Celery 任务字段。

## 执行前备份

迁移前已通过 PostgreSQL `pg_dump` 生成完整自定义格式备份：

```text
G:\ai-interview-agent\tmp\ai_interview_pre_l9_20260811_191234.dump
```

备份大小为 1,595,886 字节。报告未记录数据库密码、API Key 或其他敏感配置。

## 具体变更

由于当前受限会话无法通过 Docker 管道执行 Alembic 命令，本次通过 PostgreSQL 公开到本机的开发端口连接数据库，并严格按照仓库中以下迁移文件的 `upgrade()` 内容执行：

- `migrations/versions/k8f9a0b1c2d3_add_answer_evaluation_cache.py`
- `migrations/versions/l9a0b1c2d3e4_add_resume_parse_task_state.py`

所有 DDL 和 `alembic_version` 更新放在同一个 PostgreSQL 事务中执行。执行过程中无错误，事务成功提交。

主要数据库变化：

- `question_bank` 增加 `revision`。
- `interview_messages` 增加评分指纹、版本、来源和详情字段。
- 新增 `answer_evaluation_cache` 表及相关索引。
- `resumes` 增加 `progress`、`stage`、`error_message`、`retry_count`、`celery_task_id`、`started_at`、`completed_at`。
- `resumes.status` 改为非空并设置默认值。
- 增加简历状态索引和 Celery 任务 ID 唯一约束。
- `alembic_version` 更新为 `l9a0b1c2d3e4`。

## 验证证据

迁移后执行只读结构检查，结果如下：

```text
alembic_version: l9a0b1c2d3e4
resume task columns:
celery_task_id, completed_at, error_message, progress,
retry_count, stage, started_at
cache table: answer_evaluation_cache
```

应用健康检查通过：

```json
{
  "status": "healthy",
  "services": {
    "api": "up",
    "database": "up",
    "redis": "up"
  }
}
```

本次没有读取用户浏览器令牌，也没有代表用户重新提交简历。最终上传和 Celery 解析仍需用户在页面重新上传一次进行端到端确认。

## 数据库与部署影响

- 数据库结构已从 `j7e8f9a0b1c2` 升级到 `l9a0b1c2d3e4`。
- 未删除或改写已有用户、简历、面试、题库和知识库业务记录。
- 新列使用迁移文件声明的默认值，现有数据可继续读取。
- 应用和 Celery 使用当前挂载代码，可以直接识别新增字段，不要求为了本次 DDL 强制重启。

## 已知问题

- 失败上传已经在 `uploads/resumes` 留下多份孤立 PDF，因为文件保存发生在数据库提交之前。本次没有自动删除，避免误删仍可能被引用的文件。
- 日志中的历史 `UndefinedColumnError` 仍会保留；它们发生在迁移之前，不代表迁移后仍在报错。
- 当前 Docker 开发镜像的完整重新构建此前因命令超时未得到确认，但容器和挂载代码当前均在运行。

## 下一步

1. 使用页面重新上传一份 PDF，确认接口返回 202。
2. 轮询简历状态，确认状态经过 `queued -> parsing -> completed` 或返回明确的模型错误。
3. 检查 Celery Worker 日志，确认任务实际执行。
4. 根据数据库记录核对 `uploads/resumes`，再单独清理没有任何记录引用的孤立文件。
5. 在后续部署流程中把 `alembic upgrade head` 设为应用启动前的强制步骤，避免代码和数据库再次漂移。
