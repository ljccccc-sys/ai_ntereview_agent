# AI面试助手 README 更新报告

## 更新时间

2026-08-19

## 更新范围

补充项目根目录 README，覆盖项目定位、功能、技术栈、目录结构、环境变量、Docker/本地启动、数据库迁移、Celery、测试、RAG 流程、部署注意事项和已知限制。

## 具体变更

- 新增 `README.md`。
- 根据现有前端 `package.json`、Vite 代理配置、FastAPI 路由注册、Docker Compose、`.env.example`、迁移目录和 pytest 配置整理命令与端口。
- 增加用户端、管理端、后端及 RAG/Agent 能力说明。
- 增加生产环境密钥、上传文件、CORS、监控和外部模型依赖等风险提示。

## 验证证据

- 已读取并核对两个前端的 `package.json` 与 `vite.config.js`。
- 已读取并核对后端 `main.py`、路由注册、`.env.example`、Docker Compose、Dockerfile、Alembic 和 pytest 配置。
- 已确认 README 中使用的默认端口：用户端 3000、管理端 3001、后端 8006、PostgreSQL 外部端口 5434、Redis 外部端口 6382。
- 未执行完整安装、Docker 构建或测试套件；本次变更仅涉及文档。

## 数据库或部署影响

无。未修改应用代码、数据库结构、环境文件或部署编排。

## 已知问题

- README 中的 Docker 命令需要本机安装 Docker Compose v2，并且后端 `.env` 中的第三方 API Key 需要由部署者补齐。
- 监控、对象存储和生产域名配置仍需按实际部署环境调整。

## 后续建议

- 在 CI 中增加 Markdown 链接和命令示例检查。
- 发布前补充正式许可证、贡献指南和生产部署示例。
- 安全整改完成后同步更新 README 的“已知限制”和部署章节。
