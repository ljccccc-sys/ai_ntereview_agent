#!/usr/bin/env node
/**
 * Build knowledge graph for ai-interview-agent project.
 * Schema-compliant: uses `project`, valid node types, layers with nodeIds.
 */
import { readFileSync, writeFileSync } from "fs";
import { join } from "path";
import { execSync } from "child_process";

const PROJECT_ROOT = "G:\\ai-interview-agent\\ai-interview-agent";
const INTERMEDIATE = join(PROJECT_ROOT, ".understand-anything", "intermediate");
const SCAN_FILE = join(INTERMEDIATE, "scan-output.json");
const OUTPUT = join(PROJECT_ROOT, ".understand-anything", "knowledge-graph.json");

const scan = JSON.parse(readFileSync(SCAN_FILE, "utf-8"));

// Try to get git commit hash
let gitCommitHash = "unknown";
try {
  gitCommitHash = execSync("git rev-parse HEAD", { cwd: PROJECT_ROOT, encoding: "utf-8" }).trim();
} catch {}

// ============================================================
// Architecture layers
// ============================================================
const LAYER_DEFS = [
  { id: "layer-frontend",     name: "用户前端 (Vue 3)",        description: "Vue 3 面试候选人端 — 简历上传、AI 面试、评估报告、岗位匹配、个人中心",             pattern: /^ai-interview-frontend\// },
  { id: "layer-admin",        name: "管理后台 (Vue 3)",        description: "Vue 3 管理后台 — 题库管理、知识库索引、面试记录查看、用户管理、岗位模板配置",       pattern: /^ai-interview-admin\// },
  { id: "layer-api-gateway",  name: "API 网关层 (FastAPI)",    description: "路由注册中心、全局异常处理、CORS 中间件、API 文档分离（client/backoffice）",          pattern: /ai-interview-backend\/app\/(route|configs|exceptions|schemas\/response)|\/main\.py/ },
  { id: "layer-client-api",   name: "客户端 API",              description: "面向面试候选人的 REST API：面试会话、简历上传、用户认证",                             pattern: /ai-interview-backend\/app\/api\/client\// },
  { id: "layer-backoffice-api", name: "后台管理 API",           description: "面向 HR/管理员的 REST API：题库 CRUD、知识库管理、面试数据、用户管理",                pattern: /ai-interview-backend\/app\/api\/backoffice\// },
  { id: "layer-business",     name: "业务服务层",              description: "核心业务逻辑：AI 面试编排、RAG 出题、简历解析、岗位匹配、知识库索引、邮件服务",       pattern: /ai-interview-backend\/app\/services\// },
  { id: "layer-data-models",  name: "数据模型层",              description: "SQLAlchemy ORM 模型：User、Interview、Resume、KnowledgeDocument、KnowledgeChunk",     pattern: /ai-interview-backend\/app\/models\// },
  { id: "layer-infrastructure", name: "基础设施层",            description: "PostgreSQL+pgvector、Redis、Celery、JWT 认证、S3 存储、邮件、日志、定时任务",         pattern: /ai-interview-backend\/app\/(core|db|schedule|common|utils)\// },
  { id: "layer-docs",         name: "项目文档",                description: "部署教程、RAG 实现原理、面试要点、工程化能力说明",                                   pattern: /\.md$/ },
];

// ============================================================
// Build nodes & track layer nodeIds
// ============================================================
const nodes = [];
const edges = [];
const layerNodeIds = {};
for (const l of LAYER_DEFS) layerNodeIds[l.id] = [];

let c = 0;
function nid() { return `n-${++c}`; }

// File nodes
const fileNodeMap = {};
for (const file of scan.files) {
  const id = nid();
  const parts = file.path.replace(/\\/g, "/").split("/");
  const name = parts[parts.length - 1];
  const fpath = file.path.replace(/\\/g, "/");

  // Determine layer
  let layerId = null;
  for (const layer of LAYER_DEFS) {
    if (layer.pattern && layer.pattern.test(fpath)) {
      layerId = layer.id;
      break;
    }
  }

  nodes.push({
    id,
    name,
    type: "file",
    summary: `${file.language} | ${file.sizeLines}行 | ${file.fileCategory}`,
    tags: [file.language, file.fileCategory],
    complexity: file.sizeLines > 300 ? "complex" : file.sizeLines > 100 ? "moderate" : "simple",
    filePath: fpath,
  });

  fileNodeMap[fpath] = id;
  if (layerId) layerNodeIds[layerId].push(id);
}

// Service nodes (subsystems)
const frontendServices = [
  { name: "Interview 页面", summary: "AI 面试核心交互页面：实时对话、题目展示、回答提交、SSE 流式评估", tags: ["Vue3", "SSE"] },
  { name: "ResumeUpload 页面", summary: "简历上传页面：PDF 文件上传、目标岗位选择、AI 解析进度", tags: ["Vue3", "PDF解析"] },
  { name: "Report 页面", summary: "面试评估报告页面：总分、各题得分、技能雷达图、AI 建议", tags: ["Vue3", "报告"] },
  { name: "Dashboard 页面", summary: "用户仪表板：面试记录列表、简历管理、快速开始面试入口", tags: ["Vue3", "仪表板"] },
  { name: "PositionMatch 页面", summary: "岗位匹配分析：简历 vs 岗位要求，技能差距分析图", tags: ["Vue3", "Agent"] },
];
for (const svc of frontendServices) {
  const id = nid();
  nodes.push({ id, name: svc.name, type: "module", summary: svc.summary, tags: svc.tags, complexity: "moderate" });
  layerNodeIds["layer-frontend"].push(id);
}

const adminServices = [
  { name: "QuestionBank 页面", summary: "题库管理：题目 CRUD、分类筛选、批量导入导出", tags: ["Vue3", "题库"] },
  { name: "Knowledge 页面", summary: "知识库管理：文档上传、索引状态监控、检索测试", tags: ["Vue3", "知识库"] },
  { name: "Interviews 页面", summary: "面试记录管理：所有候选人面试列表、详情查看", tags: ["Vue3", "面试管理"] },
  { name: "Users 页面", summary: "用户管理：候选人账号管理、面试历史和统计数据", tags: ["Vue3", "用户管理"] },
  { name: "PositionTemplate 页面", summary: "岗位模板配置：预设岗位、技能要求、出题策略", tags: ["Vue3", "岗位模板"] },
];
for (const svc of adminServices) {
  const id = nid();
  nodes.push({ id, name: svc.name, type: "module", summary: svc.summary, tags: svc.tags, complexity: "moderate" });
  layerNodeIds["layer-admin"].push(id);
}

const backendServiceNodes = [
  { name: "InterviewService", summary: "AI 面试核心编排：RAG 出题 → 逐题对话 → AI 评估 → 生成报告。三级兜底策略保证题目质量。", tags: ["RAG", "面试", "DeepSeek"] },
  { name: "ResumeService", summary: "简历处理：PDF 文本提取 → AI 结构化解析（技能/经验/学历）→ 向量化存储", tags: ["简历", "PDF", "AI解析"] },
  { name: "AIService", summary: "DeepSeek LLM 统一调用封装：chat()、chatStream()、extractJson()。所有 AI 能力的底层入口。", tags: ["DeepSeek", "LLM", "流式"] },
  { name: "QuestionBankService", summary: "题库检索服务：pgvector 向量相似度搜索 + 岗位标签过滤 + 难度筛选", tags: ["题库", "pgvector", "向量检索"] },
  { name: "KnowledgeService", summary: "知识库索引服务：文档分块、Embedding 向量化、检索问答、答案评分", tags: ["知识库", "Embedding", "LangChain"] },
  { name: "EmbeddingService", summary: "DashScope Embedding 封装：单条/批量文本向量化，支持同步（Celery）和异步（API）调用", tags: ["Embedding", "DashScope"] },
  { name: "PositionAgentService", summary: "岗位匹配 Agent：简历评估 → 岗位匹配度 → 技能差距 → 学习建议（Tools 模式）", tags: ["Agent", "岗位匹配", "Tools"] },
  { name: "AuthService", summary: "用户认证：邮箱注册、登录、JWT 双令牌签发、验证码验证", tags: ["JWT", "认证", "安全"] },
  { name: "EmailService", summary: "邮件服务：SMTP + Brevo (Sendinblue) 双通道发送", tags: ["邮件", "SMTP", "Brevo"] },
  { name: "CeleryWorker", summary: "异步任务队列：知识库向量化、邮件批量发送、定时清理任务", tags: ["Celery", "异步", "定时"] },
];
for (const svc of backendServiceNodes) {
  const id = nid();
  nodes.push({ id, name: svc.name, type: "service", summary: svc.summary, tags: svc.tags, complexity: "complex" });
  layerNodeIds["layer-business"].push(id);
}

// Concept nodes (business domains)
const concepts = [
  { name: "RAG 智能出题", summary: "简历解析 + 向量检索题库 → LLM 选题/微调/补全 → 个性化面试题。三级兜底：AI选题 > AI补全 > 完全AI生成。", tags: ["RAG", "向量检索", "题库", "DeepSeek"] },
  { name: "AI 实时面试评估", summary: "DeepSeek LLM 一对一面试模拟：实时追问、多维评分、SSE 流式返回评估。流程：开始→问答→完成→报告。", tags: ["AI面试", "SSE", "DeepSeek", "实时评估"] },
  { name: "简历智能解析", summary: "PDF上传 → pdfplumber提取文本 → LLM结构化提取（技能/经验/学历/项目）→ 向量化匹配题库", tags: ["简历", "PDF", "技能提取"] },
  { name: "知识库 RAG", summary: "文档上传 → LangChain分块 → DashScope Embedding(1024维) → pgvector存储 → 向量检索QA", tags: ["知识库", "Embedding", "LangChain", "pgvector"] },
  { name: "岗位匹配 Agent", summary: "Agent+Tools 模式：简历评估→岗位匹配度→技能差距分析→学习建议。Function Calling 驱动。", tags: ["Agent", "岗位匹配", "Function Calling"] },
  { name: "JWT 双令牌认证", summary: "Access Token(30min) + Refresh Token(7天)。区分 client/backoffice 权限 scope。bcrypt 密码哈希。", tags: ["JWT", "认证", "安全", "权限"] },
  { name: "异步任务队列", summary: "Celery + Redis：邮件发送、知识库向量化、定时清理。支持 Celery Beat 定时调度。", tags: ["Celery", "Redis", "异步", "定时"] },
];
for (const cpt of concepts) {
  const id = nid();
  nodes.push({ id, name: cpt.name, type: "concept", summary: cpt.summary, tags: cpt.tags, complexity: "complex" });
  layerNodeIds["layer-business"].push(id);
}

// Data model nodes
const modelNodes = [
  { name: "User 模型", summary: "用户表：email、hashed_password、full_name、phone、country_code、avatar_url", tags: ["SQLAlchemy", "用户"] },
  { name: "Interview 模型", summary: "面试表：user_id、resume_id、difficulty、status、questions_data(JSONB)、overall_score、report", tags: ["SQLAlchemy", "面试"] },
  { name: "Resume 模型", summary: "简历表：user_id、file_url、parsed_data(JSONB 技能/经验/学历)、analysis_report", tags: ["SQLAlchemy", "简历"] },
  { name: "KnowledgeDocument 模型", summary: "知识文档表：title、file_type、category、tags(JSONB)、chunk_count、status(pending/indexing/indexed)", tags: ["SQLAlchemy", "知识库"] },
  { name: "KnowledgeChunk 模型", summary: "知识分块表：document_id、content、embedding(Vector 1024维)、metadata(JSONB)", tags: ["SQLAlchemy", "pgvector", "向量"] },
  { name: "Admin 模型", summary: "管理员表：email、hashed_password、role(super_admin/admin)", tags: ["SQLAlchemy", "管理员"] },
];
for (const m of modelNodes) {
  const id = nid();
  nodes.push({ id, name: m.name, type: "table", summary: m.summary, tags: m.tags, complexity: "moderate" });
  layerNodeIds["layer-data-models"].push(id);
}

// Infrastructure config nodes
const infraNodes = [
  { name: "Settings 配置", summary: "Pydantic Settings：数据库、Redis、Celery、JWT、S3、DeepSeek、DashScope、邮件等全部配置项", tags: ["Pydantic", "配置", "环境变量"] },
  { name: "Database Session", summary: "SQLAlchemy async engine + session factory，支持 pgvector 扩展", tags: ["SQLAlchemy", "PostgreSQL", "异步"] },
  { name: "Redis Client", summary: "Redis 异步客户端：缓存、Celery broker、验证码临时存储", tags: ["Redis", "缓存", "异步"] },
  { name: "JWT Security", summary: "JWT 令牌创建/验证/哈希：Access Token + Refresh Token，scope 权限区分", tags: ["JWT", "安全", "bcrypt"] },
  { name: "Logging Config", summary: "结构化日志配置：JSON 格式、日志收集与消费线程", tags: ["日志", "结构化"] },
];
for (const infra of infraNodes) {
  const id = nid();
  nodes.push({ id, name: infra.name, type: "config", summary: infra.summary, tags: infra.tags, complexity: "moderate" });
  layerNodeIds["layer-infrastructure"].push(id);
}

// External service nodes
const externalNodes = [
  { name: "DeepSeek API", summary: "LLM 推理服务 — 面试对话生成、题目微调、简历解析、评估报告、岗位匹配", tags: ["LLM", "DeepSeek", "外部服务"] },
  { name: "DashScope (阿里云)", summary: "Embedding 向量化服务 — text-embedding-v3 模型，1024 维向量输出", tags: ["Embedding", "阿里云", "外部服务"] },
  { name: "PostgreSQL + pgvector", summary: "主数据库 + 向量扩展 — 存储所有业务数据 + 知识库向量索引", tags: ["数据库", "pgvector", "外部服务"] },
  { name: "Redis", summary: "缓存 + Celery 消息代理 + 验证码临时存储", tags: ["缓存", "消息队列", "外部服务"] },
  { name: "AWS S3", summary: "对象存储 — 上传文件（简历PDF、知识库文档、用户头像）", tags: ["对象存储", "AWS", "外部服务"] },
  { name: "Brevo (Sendinblue)", summary: "邮件发送服务 API — 注册验证码、通知邮件批量发送", tags: ["邮件", "Brevo", "外部服务"] },
];
for (const ext of externalNodes) {
  const id = nid();
  nodes.push({ id, name: ext.name, type: "resource", summary: ext.summary, tags: ext.tags, complexity: "moderate" });
  layerNodeIds["layer-infrastructure"].push(id);
}

// Dependency edges between key services
const deps = [
  ["ai-interview-backend/app/api/client/v1/interview.py", "ai-interview-backend/app/services/client/interview_service.py"],
  ["ai-interview-backend/app/api/client/v1/resume.py", "ai-interview-backend/app/services/client/resume_service.py"],
  ["ai-interview-backend/app/api/client/v1/auth.py", "ai-interview-backend/app/services/client/auth.py"],
  ["ai-interview-backend/app/route/route.py", "ai-interview-backend/app/core/config.py"],
  ["ai-interview-backend/app/route/route.py", "ai-interview-backend/app/services/common/redis.py"],
  ["ai-interview-backend/app/route/route.py", "ai-interview-backend/app/services/common/thread_pool.py"],
  ["ai-interview-backend/main.py", "ai-interview-backend/app/route/route.py"],
];
for (const [from, to] of deps) {
  const fid = fileNodeMap[from.replace(/\\/g, "/")];
  const tid = fileNodeMap[to.replace(/\\/g, "/")];
  if (fid && tid) {
    edges.push({ id: `e-dep-${fid}-${tid}`, source: fid, target: tid, type: "depends_on" });
  }
}

// ============================================================
// Build layers (with nodeIds)
// ============================================================
const layers = LAYER_DEFS.map(l => ({
  id: l.id,
  name: l.name,
  description: l.description,
  nodeIds: layerNodeIds[l.id] || [],
}));

// ============================================================
// Build tour
// ============================================================
const tour = [
  { order: 1,  title: "项目概览",            description: "AI 智能面试系统 — 基于 RAG+LLM 的全流程在线面试平台。Vue3+FastAPI+PostgreSQL/pgvector+DeepSeek。", nodeIds: [] },
  { order: 2,  title: "API 网关层",           description: "FastAPI 应用生命周期管理、双 API 文档系统（client/backoffice）、全局异常处理和 CORS 中间件。", nodeIds: layerNodeIds["layer-api-gateway"]?.slice(0,6) || [] },
  { order: 3,  title: "数据模型层",            description: "SQLAlchemy ORM 数据模型：User、Interview、Resume、KnowledgeDocument、KnowledgeChunk(pgvector)、Admin。", nodeIds: layerNodeIds["layer-data-models"]?.slice(0,8) || [] },
  { order: 4,  title: "业务服务层 — RAG 出题",  description: "面试出题核心链路：简历解析→构造检索query→pgvector向量召回→LLM选题/微调/补全。三级兜底保证题目质量。", nodeIds: layerNodeIds["layer-business"]?.filter((_,i) => [0,2,3].includes(i)) || [] },
  { order: 5,  title: "业务服务层 — AI 面试",   description: "DeepSeek LLM 一对一面试模拟：开始面试→逐题问答(SSE流式)→AI实时评估→生成多维度报告。", nodeIds: layerNodeIds["layer-business"]?.filter((_,i) => [1].includes(i)) || [] },
  { order: 6,  title: "业务服务层 — 知识库 RAG", description: "文档上传→LangChain分块(chunk_size=500/overlap=50)→DashScope Embedding(1024维)→pgvector存储→向量检索QA。", nodeIds: layerNodeIds["layer-business"]?.filter((_,i) => [4,5].includes(i)) || [] },
  { order: 7,  title: "用户前端 (Vue 3)",       description: "面试候选人端：简历上传→AI解析→开始面试→实时对话→查看评估报告→岗位匹配分析。", nodeIds: layerNodeIds["layer-frontend"]?.slice(0,6) || [] },
  { order: 8,  title: "管理后台 (Vue 3)",       description: "HR/管理员端：题库管理(CRUD+批量导入)→知识库索引→面试数据查看→用户管理→岗位模板配置。", nodeIds: layerNodeIds["layer-admin"]?.slice(0,6) || [] },
  { order: 9,  title: "基础设施层",            description: "PostgreSQL+pgvector、Redis缓存/消息代理、Celery异步任务队列、JWT双令牌认证、AWS S3存储、Brevo邮件、结构化日志。", nodeIds: layerNodeIds["layer-infrastructure"]?.slice(0,8) || [] },
  { order: 10, title: "外部服务依赖",            description: "DeepSeek(LLM推理)、DashScope(Embedding向量化)、PostgreSQL+pgvector(向量数据库)、Redis(缓存/消息)、AWS S3(文件存储)、Brevo(邮件)。", nodeIds: layerNodeIds["layer-infrastructure"]?.slice(-6) || [] },
];

// ============================================================
// Assemble final graph (schema-compliant)
// ============================================================
const graph = {
  version: "1.0.0",
  kind: "codebase",
  project: {
    name: "ai-interview-agent",
    languages: Object.keys(scan.stats.byLanguage).filter(k => scan.stats.byLanguage[k] > 2),
    frameworks: ["FastAPI", "Vue3", "SQLAlchemy", "Celery", "LangChain", "pgvector"],
    description: "AI 智能面试系统 — 基于 RAG + LLM 的在线面试平台。支持简历上传解析、向量化题库出题、AI 实时对话评估、岗位匹配分析。",
    analyzedAt: new Date().toISOString(),
    gitCommitHash,
  },
  nodes,
  edges,
  layers,
  tour,
};

writeFileSync(OUTPUT, JSON.stringify(graph, null, 2), "utf-8");
console.log(`Graph written: ${OUTPUT}`);
console.log(`  Nodes: ${nodes.length}`);
console.log(`  Edges: ${edges.length}`);
console.log(`  Layers: ${layers.length} (total nodeIds: ${layers.reduce((s,l) => s+l.nodeIds.length, 0)})`);
console.log(`  Tour steps: ${tour.length}`);
