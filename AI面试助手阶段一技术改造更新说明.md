# AI 面试助手阶段一技术改造更新说明

> 更新日期：2026-08-04  
> 文档性质：阶段一实施结果说明  
> 当前状态：代码实现完成，本地单元测试与构建通过，真实 PostgreSQL 迁移及并发验收待执行

## 1. 改造概述

本阶段没有引入 LangGraph、完整混合召回、Celery 长任务工作流或可观测平台，而是优先修复现有面试主链路中的数据正确性和运行稳定性问题。

改造前，一次答题基本属于“读取当前题号 -> 调用模型 -> 保存评分 -> 推进题号”的普通请求。该流程在双击、网络重试、多标签页并发、模型输出异常或客户端断开时，可能出现重复回答、重复计分、题号被推进多次、默认分数污染数据等问题。

改造后，答题流程由数据库状态、版本号和幂等键共同控制。模型只负责生成受约束的内容，数据库负责决定请求能否执行以及结果能否提交。

## 2. 改造目标与结果

| 改造目标 | 实施结果 |
| --- | --- |
| 修复岗位检索标签不一致 | 使用 `position_tag` 检索，展示标题仅用于页面和 Prompt |
| 防止重复答题和重复推进 | 增加 UUID 幂等键、部分唯一索引和 `version` 乐观锁 |
| 防止最后一题重复计分 | 总分改为数据库按唯一成功回答执行 `AVG(score)` |
| 控制模型输出 | 引入 Pydantic 强类型模型、业务校验和一次修复重试 |
| 评分失败可恢复 | 回答标记为 `failed`，面试恢复为 `in_progress` |
| 统一普通接口与 SSE | 两种接口共用答题声明、评估、提交和重放逻辑 |
| 前端不再请求云端 | 用户端和管理端通过 Vite 代理访问本地 `8006` 服务 |
| 统一部署配置 | 应用端口统一为 `8006`，服务显式加入 `app-network` |

## 3. 数据库与岗位契约

### 3.1 新增字段

`interviews` 表新增：

- `position_tag`：可空机器标签，例如 `python_backend`。
- `version`：非空整数，默认 `0`，用于并发条件更新。

`interview_messages` 表新增：

- `idempotency_key`：请求 UUID，历史消息保持为空。
- `evaluation_status`：评分状态，取值为 `evaluating`、`succeeded` 或 `failed`。

### 3.2 部分唯一索引

新增两个 PostgreSQL 部分唯一索引：

```sql
CREATE UNIQUE INDEX uq_new_candidate_answer_per_question
ON interview_messages (interview_id, question_index)
WHERE role = 'candidate' AND idempotency_key IS NOT NULL;

CREATE UNIQUE INDEX uq_interview_message_idempotency_key
ON interview_messages (idempotency_key)
WHERE idempotency_key IS NOT NULL;
```

使用部分索引的原因是历史消息没有幂等键，而且可能已经存在重复数据。只约束新版请求既能保留历史记录，又能保证新数据不再重复。

### 3.3 历史岗位回填

迁移按照以下顺序匹配岗位模板：

1. 展示名称与岗位标签忽略大小写、去除首尾空格后匹配。
2. 展示名称与模板标题转小写并移除全部空白后匹配。
3. 无法识别的历史记录保留 `position_tag = NULL`。

历史已完成面试仍可查看。缺少岗位标签的历史未完成面试不能继续答题，服务返回 HTTP `409` 和当前面试状态。

### 3.4 新岗位输入契约

启动面试接口不再接收自由文本岗位名，改为接收：

```json
{
  "resume_id": 1,
  "position_tag": "python_backend",
  "difficulty": "medium",
  "total_questions": 5
}
```

服务端根据启用的岗位模板解析 `target_position`：

- `position_tag` 用于题库元数据过滤。
- `target_position` 用于页面显示和模型 Prompt。
- 未启用或不存在的标签直接拒绝启动。

这样可以避免中文岗位名称、别名或空格差异导致题库严格过滤失效。

## 4. 答题状态机与事务逻辑

### 4.1 新答题契约

普通答题和 SSE 答题统一要求：

```json
{
  "question_index": 0,
  "answer": "候选人的回答",
  "idempotency_key": "f02ff125-d8c8-44c2-8cf7-3e30d8aa3623"
}
```

`question_index`、非空答案和合法 UUID 均为必填项，前后端不保留旧契约兼容层。

### 4.2 处理流程

```text
接收答题请求
  -> 查询幂等键
  -> 校验面试状态和当前题号
  -> 使用题号、version、status 条件更新抢占题目
  -> 写入 evaluating 回答并提交短事务
  -> 在事务外调用评分模型
  -> 成功时条件更新面试状态并保存评分
  -> 失败时标记 failed，并恢复面试为 in_progress
```

抢占语义等价于：

```sql
UPDATE interviews
SET status = 'evaluating', version = version + 1
WHERE id = :interview_id
  AND current_question_index = :question_index
  AND version = :expected_version
  AND status = 'in_progress';
```

只有更新行数为 `1` 的请求获得处理权。其他并发请求读取最新状态并返回 `409`。

### 4.3 幂等分支

| 请求情况 | 处理结果 |
| --- | --- |
| 相同键、相同面试、相同题号、相同答案，且已成功 | 返回已保存结果，不再次调用模型 |
| 相同键正在评分 | 返回 `409` 和当前状态 |
| 相同键此前评分失败 | 恢复该消息为 `evaluating`，允许原内容重试 |
| 相同键对应不同请求内容 | 返回 `409` |
| 不同键重复提交同一题 | 条件更新或唯一索引阻止，返回 `409` |
| 提交旧题或未来题 | 返回 `409` 和当前题号 |

### 4.4 失败恢复

评分模型失败时不再写入默认分数：

- 当前回答状态改为 `failed`。
- `score` 和 `feedback` 保持为空。
- 面试状态从 `evaluating` 恢复为 `in_progress`。
- `version` 再次递增，避免旧请求迟到后覆盖新状态。
- 前端保留原答案和原幂等键进行重试。

### 4.5 最后一题与总分

最后一题完成时，系统在同一个提交事务中完成：

1. 保存最后一题真实评分和反馈。
2. 将回答状态改为 `succeeded`。
3. 从数据库按题号选择唯一有效评分。
4. 使用数据库 `AVG(score)` 计算总分。
5. 保存最终报告。
6. 将面试状态改为 `completed`。

历史重复回答通过窗口函数按题号只取第一条有效评分，因此不会重复计入平均值。

## 5. 模型结构化输出

### 5.1 强类型模型

新增以下 Pydantic 模型：

- `GeneratedQuestion` / `QuestionSet`
- `AnswerEvaluation`
- `InterviewReportOutput`

所有模型禁止未声明字段，并对字符串、数值范围和必要字段进行校验。

### 5.2 题目校验

生成题目必须满足：

- 数量与请求完全一致。
- `index` 从 `0` 开始连续排列。
- 规范化后的题面不重复。
- `source` 只能是 `from_bank` 或 `ai_fallback`。
- `from_bank` 必须带有 `bank_id`。
- `ai_fallback` 不允许伪装成题库题。
- 所有题库 ID 必须来自本次召回候选集。

模型返回的题库参考答案和采分点不被直接信任。服务端根据合法 `bank_id` 从候选数据重新回填，防止模型改写评分依据。

### 5.3 评分和报告校验

评分输出要求：

- `score` 位于 `0-10`。
- `feedback` 非空。
- 采分点覆盖情况为结构化数组。
- `confidence` 位于 `0-1`。

报告输出固定包含摘要、优势、不足、建议、录用建议和逐题评分字段。

### 5.4 修复重试和兜底

JSON 提取、Schema 校验或业务校验失败时，系统将校验错误反馈给模型，并仅修复重试一次。

- 候选题充足但模型选题持续失败：按召回顺序使用确定性候选集。
- 候选题不足且模型补题持续失败：终止启动，不创建残缺面试。
- 评分持续失败：恢复当前题，不写入假分数。
- 报告持续失败：根据真实逐题分数生成确定性兜底报告。

## 6. SSE 与前端交互

### 6.1 SSE 协议

新的 SSE 事件包括：

| 事件 | 内容 |
| --- | --- |
| `feedback_delta` | 已验证反馈的分块文本 |
| `evaluation_completed` | 完整评分、题号、结束状态和下一题 |
| `error` | 流建立后发生的错误 |

系统采用“先校验、先落库、后流式”：模型结果完整通过校验并保存后，再将反馈分块发送给前端。

这不是模型 Token 的实时透传，因此首个反馈片段会稍晚；优势是用户看到的内容一定与数据库最终结果一致。

### 6.2 HTTP 错误边界

SSE 响应创建前先执行答题声明。重复、乱序或并发冲突因此能够通过真实 HTTP `409` 返回，而不是先返回 HTTP `200`，再把冲突包装成流事件。

### 6.3 前端行为

用户端现在会：

- 检查 `response.ok`。
- 按完整 SSE 事件块解析事件和数据。
- 请求期间禁用重复提交。
- 第一次提交生成 `crypto.randomUUID()`。
- 失败后保留原答案和原幂等键。
- 当前请求未成功时，禁止用新内容覆盖旧的待重试请求。
- 直接使用结构化评分，不再正则提取或隐藏模型 JSON。

## 7. 本地代理与部署配置

### 7.1 前端本地代理

两个 Vite 开发服务使用相对 API 地址，并默认代理到本地后端：

| 应用 | 本地端口 | 代理目标 |
| --- | --- | --- |
| 用户端 | `3000` | `http://127.0.0.1:8006` |
| 管理端 | `3001` | `http://127.0.0.1:8006` |

代理路径包括：

- `/api`
- `/uploads`

可以通过 `LOCAL_API_TARGET` 覆盖目标地址。该代理只用于 Vite 本地开发；生产部署仍由 Nginx 或其他反向代理负责。

### 7.2 端口与容器网络

以下配置统一使用容器内 API 端口 `8006`：

- 应用默认配置。
- `.env.example`。
- Dockerfile 暴露端口。
- Compose 端口映射。
- Docker 健康检查。

`app`、PostgreSQL、Redis、Celery 和 Nginx 显式加入 `app-network`，避免 Compose 合并后服务不在同一网络。

### 7.3 上传目录

简历和知识库上传目录统一基于 `UPLOAD_ROOT` 创建，不再依赖只适用于容器的固定绝对路径，从而兼容 Windows 本地运行和容器运行。

## 8. 主要变更文件

| 文件 | 主要职责 |
| --- | --- |
| `migrations/versions/h5c6d7e8f9a0_harden_interview_workflow.py` | 字段、历史回填和部分唯一索引 |
| `app/models/interview.py` | 岗位标签和版本字段 |
| `app/models/interview_message.py` | 幂等键、评分状态和唯一索引 |
| `app/schemas/client/interview.py` | 启动和答题 API 新契约 |
| `app/schemas/client/ai_outputs.py` | 三类模型结构化输出定义 |
| `app/services/client/ai_service.py` | JSON 解析、强校验、修复重试和题库字段回填 |
| `app/services/client/interview_service.py` | 状态机、事务、幂等、评分、报告和 SSE 共用逻辑 |
| `app/api/client/v1/interview.py` | 普通答题和 SSE 路由 |
| `ai-interview-frontend/src/api/interview.js` | HTTP 检查和标准 SSE 解析 |
| `ai-interview-frontend/src/views/Interview.vue` | UUID、重复提交控制和失败重试 |
| 两个前端的 `vite.config.js` | 本地 `/api`、`/uploads` 代理 |
| Dockerfile 与 Compose 配置 | `8006` 端口、健康检查和统一网络 |

## 9. 相比改造前的优势

### 9.1 数据正确性

- 同一道题不能被新请求重复写入。
- 同一个请求不会因为网络重试而重复评分。
- 最后一题只计算一次。
- 模型失败不会产生伪造的默认分数。

### 9.2 并发安全

- `version` 条件更新决定唯一处理者。
- 数据库唯一索引提供最终约束。
- 前端禁用按钮只是体验优化，不再承担数据一致性责任。

### 9.3 可恢复性

- 评分失败后面试不会永久卡在 `evaluating`。
- 相同请求可安全重试。
- 已成功请求可以稳定重放结果。
- 报告失败不会丢失已完成的真实评分。

### 9.4 模型可控性

- 模型输出必须满足机器可验证的契约。
- 题库来源和评分依据由服务端控制。
- 非法 JSON、重复题、越界分数和伪造 ID 会被拒绝或修复。

### 9.5 开发与部署一致性

- 本地前端不再意外请求云端服务。
- 用户端、管理端和后端端口关系明确。
- Docker 服务处于同一网络并使用同一健康检查端口。

## 10. 验证结果

已完成验证：

- 后端测试：`11 passed, 1 skipped`。
- 两个 Vue 项目生产构建通过。
- 用户端和管理端代理请求本地后端均返回 HTTP `200`。
- 基础、开发和生产 Compose 合并配置解析通过。
- Alembic 最新版本为 `h5c6d7e8f9a0`。

已覆盖测试包括：

- 题目数量、连续索引和重复题校验。
- 评分范围校验。
- 结构化输出修复重试。
- 伪造题库 ID 修复和服务端字段回填。
- RAG 使用机器岗位标签。
- 确定性候选题和报告兜底。
- SSE 只重放已验证反馈。

## 11. 待执行验收与当前边界

### 11.1 待执行

- 迁移前备份真实 PostgreSQL 数据库。
- 在真实数据库执行 `alembic upgrade head`。
- 验证历史岗位回填结果和未知岗位记录。
- 启动 Docker 或配置 `TEST_DATABASE_URL`，执行 PostgreSQL 十请求并发测试。
- 验证本地管理员种子账号及后台登录链路。当前后台登录接口返回 HTTP `500`，需要继续检查数据库初始化和认证运行环境。

### 11.2 本阶段未包含

- 混合召回和重排模型。
- 题目类型、难度和知识点配额。
- RAG 离线评测集。
- LangGraph 工作流。
- 长任务 Celery 化。
- SSE 断线续传。
- 监控、链路追踪和可观测看板。

## 12. 回滚原则

- 应用代码可以回滚到上一版本。
- 数据库新增字段保持不删除，避免破坏已写入的新数据。
- 历史问题、答案和评分不改写、不删除。
- 回滚旧应用前，应确认旧代码能够忽略新增字段。
- 若新版数据已经写入，不建议直接执行迁移的 `downgrade()` 删除幂等和岗位字段。

