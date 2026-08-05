# AI 面试助手题库适用性阶段一更新报告

## 更新时间

- 2026-08-05 11:04:50 +08:00

## 阶段范围

本阶段完成“数据模型、迁移和兼容读取”，为后续分层召回准备可靠的岗位适用性数据。正式面试仍按原有 `position_tag` 逻辑选题，未启用分层召回，也未改变 AI 补题行为。

## 已完成改动

### 数据模型

- 保留 `question_bank.position_tag`。
- 新增 `scope`：`position_specific / domain_shared / general`。
- 新增 `primary_position_tag`，过渡期允许为空，读取时回退到 `position_tag`。
- 新增 `domain_tag`：`backend / frontend / ai / general`。
- 新增 `review_status`：`pending / approved / rejected`。
- 新增 `question_applicable_positions` 关系表，包含 `question_id`、`position_tag`、`applicability`、`created_by`、`created_at`。
- 增加枚举 Check Constraint、常用查询索引、级联删除外键，以及“每题最多一个 primary”的部分唯一索引。

### 历史迁移

- 新增 Alembic 迁移 `j7e8f9a0b1c2`。
- 历史题目的 `primary_position_tag` 回填为原 `position_tag`。
- 每道历史题只建立原岗位的 `primary` 适用关系。
- 历史 `scope` 保守回填为 `position_specific`，不会自动扩大到共享岗位。
- `domain_tag` 仅按岗位名称推断领域，不改变题目适用范围。
- 历史题目回填为 `pending`，供管理端后续人工审核。

### 兼容读写

- 旧客户端只提交 `position_tag` 时仍可创建和更新题目。
- 新字段缺失或旧实例在迁移后写入空 `primary_position_tag` 时，API 读取会回退到旧字段。
- 创建、更新和批量导入支持新字段及多岗位适用关系。
- 适用岗位输入会去重，并规范化为唯一 primary。
- 管理端列表 API 已支持 `scope`、`domain_tag`、`review_status` 筛选，但本阶段未改管理端页面。

### 审核建议工具

- 新增 `scripts/generate_question_scope_suggestions.py`。
- 数据库、Redis、API、消息队列等题目可生成后端共享建议。
- 行为题可生成全局通用建议。
- `asyncio`、JVM、Vue、Prompt 等保持专属，不生成扩域建议。
- 工具只输出带 `approved: false` 的 JSON，不修改数据库、不自动批准。

### 配置

- `QUESTION_SCOPE_MODE=legacy`
- `AI_QUESTION_FALLBACK_ENABLED=true`
- `AI_QUESTION_MAX_RATIO=0.2`

这些配置在本阶段只完成声明，尚未接入正式选题控制流。

## 验证证据

### 已完成验证

- 全量后端测试：`28 passed, 3 skipped`。
- 新增适用性兼容测试：`7 passed`。
- Python 编译检查通过。
- Alembic 迁移图检查通过，唯一 head 为 `j7e8f9a0b1c2`。
- 本次迁移段 `i6d7e8f9a0b1:j7e8f9a0b1c2` 的 PostgreSQL 离线 DDL 生成通过。
- 已验证旧创建载荷默认值、历史空字段读取回退、适用岗位去重、唯一 primary、primary 切换顺序和保守建议规则。

### 跳过或受阻验证

- 3 个 PostgreSQL 集成测试因未配置 `TEST_DATABASE_URL` 而跳过。
- 未对配置中的目标数据库实际执行 `alembic upgrade head`；当前连接在驱动建立连接时发生编码错误。因此本阶段没有修改实际数据库数据。
- 从初始版本生成全链路离线 SQL 会被已有的 `g4b5c6d7e8f9` 迁移阻断，该历史迁移在离线模式中使用了 Inspector。本次新增迁移段可独立正常生成 DDL。

## 数据库与部署影响

- 部署时应先备份数据库，再执行 `alembic upgrade head`，最后发布应用代码。
- 迁移会更新全部历史题库行并为每题插入一条 primary 关系，数据量较小时锁表时间可控，仍建议在低峰执行。
- `primary_position_tag` 暂时允许为空以兼容滚动发布中的旧应用实例，后续确认所有写入方升级后可再收紧为非空。
- 应保持 `QUESTION_SCOPE_MODE=legacy`，直至人工审核、管理端改造、影子模式和覆盖率评估完成。
- 回滚迁移会删除新增关系表和四个适用性字段，不影响保留的 `position_tag` 和历史面试记录。

## 已知问题与风险

- 管理端编辑页、多选适用岗位、覆盖矩阵和检索解释页尚未实现。
- `review_status` 尚未参与正式召回过滤，这是保持现有选题行为不变的刻意安排。
- 分层召回、影子模式、AI 比例阻断和蓝图缺口补题尚未实现。
- 共享范围建议尚未针对实际题库生成，因为目标数据库连接不可用。
- 验收目标要求 AI 补题占比不高于 10%，但计划给出的配置值为 `AI_QUESTION_MAX_RATIO=0.2`（20%）。本阶段按计划原值落地；切换 layered 前需要统一为 10% 或调整验收口径。

## 下一步

1. 修复测试/目标 PostgreSQL 连接并执行迁移升级、降级、再升级验证。
2. 生成实际题库的未批准共享范围建议，完成约 36 道题的人工审核。
3. 改造管理端题目编辑、列表筛选与审核操作。
4. 增加岗位覆盖矩阵和题型/难度缺口预警。
5. 实现 layered 与 shadow 选题服务，保持默认 `legacy`。
6. 接入 AI 兜底上限、蓝图完整性、同场去重和历史降权测试。
