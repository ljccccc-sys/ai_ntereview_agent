"""
题库管理 API（管理端）
"""
import logging
from fastapi import APIRouter, Depends, Query, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional, Literal

from app.db.session import get_db
from app.api.backoffice.deps import get_current_admin
from app.models.admin import Admin
from app.schemas.response import ApiResponse
from app.schemas.backoffice.question_bank import (
    QuestionBankCreate,
    QuestionBankUpdate,
    QuestionBankToggle,
    QuestionBankBatchImport,
    QuestionBankTestRetrieve,
    QuestionBankResponse,
    QuestionBankRetrievedItem,
    QuestionBankCheckDuplicateRequest,
    QuestionBankDedupExecuteRequest,
    QuestionScopeBatchReview,
)
from app.schemas.backoffice.question_feedback import (
    QuestionFeedbackReview,
    QuestionFeedbackApply,
)
from app.services.backoffice.question_feedback_service import QuestionFeedbackService
from app.core.config import settings
from app.services.backoffice.question_bank_service import (
    QuestionBankService,
    build_question_search_text,
)
from app.services.common.question_scope import normalize_scope_fields

logger = logging.getLogger(__name__)
router = APIRouter()


def _to_response(q) -> dict:
    """ORM 对象 → 响应字典（含 has_embedding 标志）"""
    primary_position_tag = (
        getattr(q, "primary_position_tag", None) or q.position_tag
    )
    relation_rows = getattr(q, "applicable_positions", None) or []
    applicable_positions = [
        {
            "position_tag": item.position_tag,
            "applicability": item.applicability,
            "created_by": item.created_by,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }
        for item in relation_rows
    ]
    if not applicable_positions:
        applicable_positions = [{
            "position_tag": primary_position_tag,
            "applicability": "primary",
            "created_by": getattr(q, "created_by", None),
            "created_at": q.created_at.isoformat() if q.created_at else None,
        }]
    return {
        "id": q.id,
        "category": q.category,
        "position_tag": q.position_tag,
        "scope": getattr(q, "scope", None) or "position_specific",
        "primary_position_tag": primary_position_tag,
        "domain_tag": getattr(q, "domain_tag", None) or "general",
        "review_status": getattr(q, "review_status", None) or "pending",
        "applicable_positions": applicable_positions,
        "difficulty": q.difficulty,
        "question": q.question,
        "reference_answer": q.reference_answer,
        "key_points": q.key_points,
        "tags": q.tags,
        "source": q.source,
        "use_count": q.use_count,
        "is_active": q.is_active,
        "has_embedding": q.embedding is not None,
        "created_at": q.created_at.isoformat() if q.created_at else None,
        "updated_at": q.updated_at.isoformat() if q.updated_at else None,
    }


# ── 1. 列表 ────────────────────────────────────────────────────────────

@router.get("")
async def list_questions(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    category: Optional[str] = Query(None),
    position_tag: Optional[str] = Query(None),
    difficulty: Optional[Literal["easy", "medium", "hard"]] = Query(None),
    is_active: Optional[bool] = Query(None),
    scope: Optional[Literal["position_specific", "domain_shared", "general"]] = Query(None),
    domain_tag: Optional[Literal["backend", "frontend", "ai", "general"]] = Query(None),
    review_status: Optional[Literal["pending", "approved", "rejected"]] = Query(None),
    search: Optional[str] = Query(None, description="题面/参考答案关键字"),
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """题库列表（分页 + 筛选）"""
    result = await QuestionBankService.get_list(
        db=db, page=page, size=per_page,
        category=category, position_tag=position_tag,
        difficulty=difficulty, is_active=is_active, search=search,
        scope=scope, domain_tag=domain_tag, review_status=review_status,
    )
    return ApiResponse.success({
        "items": [_to_response(q) for q in result["items"]],
        "total": result["total"],
        "page": page,
        "per_page": per_page,
    })


# ── 2. 创建 ────────────────────────────────────────────────────────────

@router.post("")
async def create_question(
    payload: QuestionBankCreate,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """新增题目（自动去重检查）"""
    data = payload.model_dump()
    data["created_by"] = current_admin.id

    dedup_result = await QuestionBankService.check_duplicates(db, [data], use_semantic=False)
    if dedup_result["skipped_count"] > 0:
        dup = dedup_result["skipped_items"][0]
        return ApiResponse.failed(
            message=f"题目已存在（重复原因: {dup['reason']}），请勿重复添加",
            body_code=2001,
            http_code=409,
            data=dup,
        )

    q = await QuestionBankService.create(db, data)
    return ApiResponse.success(_to_response(q), message="创建成功")


# ── 3. 详情 ────────────────────────────────────────────────────────────

@router.get("/stats")
async def get_question_stats(
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """题库统计（总数、按分类/难度分布、热门题）"""
    stats = await QuestionBankService.get_stats(db)
    return ApiResponse.success(stats)


@router.get("/scope-coverage")
async def get_scope_coverage(
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """Return the review summary and position/category/difficulty coverage matrix."""
    return ApiResponse.success(await QuestionBankService.get_scope_coverage(db))


@router.get("/scope-suggestions")
async def get_scope_suggestions(
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """Preview pending scope metadata without approving or changing any question."""
    items = await QuestionBankService.get_scope_suggestions(db, limit=limit)
    return ApiResponse.success({"items": items, "count": len(items)})


@router.patch("/scope-review/batch")
async def batch_review_scope(
    payload: QuestionScopeBatchReview,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """Approve or reject existing scope metadata for selected questions."""
    result = await QuestionBankService.batch_review_scope(
        db,
        payload.question_ids,
        payload.review_status,
    )
    return ApiResponse.success(result, message="审核状态已更新")


# ── 去重端点 ──────────────────────────────────────────────────────────

@router.post("/dedup-scan")
async def dedup_scan(
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """全量扫描题库，返回所有重复分组"""
    groups = await QuestionBankService.scan_duplicate_groups(db)
    total_dup = sum(len(g["items"]) - 1 for g in groups)
    return ApiResponse.success({
        "total_groups": len(groups),
        "total_duplicate_count": total_dup,
        "groups": groups,
    })


@router.post("/dedup-execute")
async def dedup_execute(
    payload: QuestionBankDedupExecuteRequest,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """执行去重（软删除标记为重复的题目）"""
    decisions = [g.model_dump() for g in payload.groups]
    result = await QuestionBankService.execute_dedup(db, decisions)
    return ApiResponse.success(
        result,
        message=f"已处理 {result['groups_processed']} 组，共移除 {result['total_removed']} 条重复题目",
    )


@router.post("/check-duplicate")
async def check_duplicate(
    payload: QuestionBankCheckDuplicateRequest,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """检查单道题目是否与题库重复"""
    result = await QuestionBankService.check_duplicates(
        db,
        [{"question": payload.question}],
        use_semantic=False,
    )
    return ApiResponse.success({
        "is_duplicate": result["skipped_count"] > 0,
        "duplicates": result["skipped_items"],
    })


# ── 题目反馈审核 ─────────────────────────────────────────────────────

@router.get("/feedback")
async def list_feedback(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """反馈列表（分页 + 状态筛选）"""
    result = await QuestionFeedbackService.get_list(db, page=page, size=per_page, status=status)
    return ApiResponse.success(result)


@router.get("/feedback/{feedback_id}")
async def get_feedback(
    feedback_id: int,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """反馈详情"""
    fb = await QuestionFeedbackService.get_by_id(db, feedback_id)
    if not fb:
        return ApiResponse.failed("反馈不存在", body_code=404, http_code=404)
    return ApiResponse.success(fb)


@router.patch("/feedback/{feedback_id}/review")
async def review_feedback(
    feedback_id: int,
    payload: QuestionFeedbackReview,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """审核反馈（标记状态 + 备注）"""
    ok = await QuestionFeedbackService.review(
        db, feedback_id, current_admin.id, payload.status, payload.admin_notes
    )
    if not ok:
        return ApiResponse.failed("反馈不存在", body_code=404, http_code=404)
    return ApiResponse.success(message="审核完成")


@router.post("/feedback/{feedback_id}/apply")
async def apply_feedback(
    feedback_id: int,
    payload: QuestionFeedbackApply,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """应用反馈到题库（修改题目）"""
    ok = await QuestionFeedbackService.apply_and_fix(
        db, feedback_id, current_admin.id, payload.model_dump(exclude_unset=True)
    )
    if not ok:
        return ApiResponse.failed("反馈不存在或未关联题库题目", body_code=400)
    return ApiResponse.success(message="题目已更新，反馈已标记为已解决")


@router.get("/{question_id}")
async def get_question(
    question_id: int,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    q = await QuestionBankService.get_by_id(db, question_id)
    if not q:
        return ApiResponse.failed("题目不存在", body_code=404, http_code=404)
    return ApiResponse.success(_to_response(q))


# ── 4. 更新 ────────────────────────────────────────────────────────────

@router.put("/{question_id}")
async def update_question(
    question_id: int,
    payload: QuestionBankUpdate,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """更新题目（若改了 question/reference_answer 则自动重新向量化）"""
    data = payload.model_dump(exclude_unset=True)
    if not data:
        return ApiResponse.failed("没有任何更新字段", body_code=400)
    q = await QuestionBankService.update(
        db,
        question_id,
        data,
        updated_by=current_admin.id,
    )
    if not q:
        return ApiResponse.failed("题目不存在", body_code=404, http_code=404)
    return ApiResponse.success(_to_response(q), message="更新成功")


# ── 5. 删除 ────────────────────────────────────────────────────────────

@router.delete("/{question_id}")
async def delete_question(
    question_id: int,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    ok = await QuestionBankService.delete(db, question_id)
    if not ok:
        return ApiResponse.failed("题目不存在", body_code=404, http_code=404)
    return ApiResponse.success(message="删除成功")


# ── 6. 启用/禁用 ───────────────────────────────────────────────────────

@router.patch("/{question_id}/toggle")
async def toggle_question(
    question_id: int,
    payload: QuestionBankToggle,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    ok = await QuestionBankService.toggle(db, question_id, payload.is_active)
    if not ok:
        return ApiResponse.failed("题目不存在", body_code=404, http_code=404)
    return ApiResponse.success(message="状态已更新")


# ── 7. 批量导入 ────────────────────────────────────────────────────────

@router.post("/batch-import")
async def batch_import_questions(
    payload: QuestionBankBatchImport,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """
    批量导入题目（自动去重，跳过重复题），再后台异步向量化。
    """
    from app.models.question_bank import QuestionBank

    # 去重检查
    items_data = [item.model_dump() for item in payload.items]
    dedup_result = await QuestionBankService.check_duplicates(db, items_data, use_semantic=False)

    # 仅插入非重复项
    inserted_ids = []
    for item_data in dedup_result["to_insert"]:
        item_data["created_by"] = current_admin.id
        item_data["search_text"] = build_question_search_text(item_data)
        item_data = normalize_scope_fields(item_data)
        applicable_positions = item_data.pop("applicable_positions", None)
        q = QuestionBank(**item_data)
        QuestionBankService._set_applicable_positions(
            q,
            applicable_positions,
            current_admin.id,
        )
        db.add(q)
        await db.flush()
        inserted_ids.append(q.id)
    await db.commit()

    # 后台向量化
    if inserted_ids:
        from app.schedule.jobs.knowledge_tasks import batch_embed_questions_task
        batch_embed_questions_task.delay(inserted_ids)

    return ApiResponse.success({
        "inserted_count": len(inserted_ids),
        "skipped_count": dedup_result["skipped_count"],
        "ids": inserted_ids,
        "skipped_items": dedup_result["skipped_items"],
    }, message=f"导入 {len(inserted_ids)} 题，跳过 {dedup_result['skipped_count']} 条重复题")


# ── 8. 全量重建 ────────────────────────────────────────────────────────

@router.post("/reindex-all")
async def reindex_all_questions(
    current_admin: Admin = Depends(get_current_admin),
):
    """异步全量重建题库 embedding（升级模型时用）"""
    from app.schedule.jobs.knowledge_tasks import reindex_all_questions_task
    task = reindex_all_questions_task.delay()
    return ApiResponse.success(
        {"task_id": task.id},
        message="全量重建任务已提交，请稍后查看",
    )


# ── 9. 检索测试 ────────────────────────────────────────────────────────

@router.post("/test-retrieve")
async def test_retrieve_questions(
    payload: QuestionBankTestRetrieve,
    db: AsyncSession = Depends(get_db),
    current_admin: Admin = Depends(get_current_admin),
):
    """测试题库召回效果（输入岗位/技能，看返回的 Top N 题）"""
    scope_mode = payload.scope_mode or settings.QUESTION_SCOPE_MODE
    common = {
        "query": payload.query,
        "db": db,
        "k": payload.k,
        "position_tag": payload.position_tag,
        "difficulty": payload.difficulty,
        "category": payload.category,
        "min_score": payload.min_score,
        "mode": payload.mode,
        "position_domain": payload.position_domain,
    }
    effective_scope_mode = "layered" if scope_mode == "layered" else "legacy"
    items = await QuestionBankService.retrieve_questions(
        **common,
        scope_mode=effective_scope_mode,
    )
    shadow = None
    if scope_mode == "shadow":
        shadow_items = await QuestionBankService.retrieve_questions(
            **common,
            scope_mode="layered",
        )
        formal_ids = [item["id"] for item in items]
        shadow_ids = [item["id"] for item in shadow_items]
        shadow = {
            "count": len(shadow_items),
            "result_ids": shadow_ids,
            "overlap_count": len(set(formal_ids).intersection(shadow_ids)),
            "tier_counts": {
                tier: sum(item["selection_tier"] == tier for item in shadow_items)
                for tier in ("primary", "compatible", "domain_shared", "general")
            },
            "items": shadow_items,
        }
    return ApiResponse.success({
        "query": payload.query,
        "mode": payload.mode or settings.RAG_RETRIEVAL_MODE,
        "scope_mode": scope_mode,
        "retrieval_version": settings.RAG_RETRIEVAL_VERSION,
        "count": len(items),
        "items": items,
        "shadow": shadow,
    })
