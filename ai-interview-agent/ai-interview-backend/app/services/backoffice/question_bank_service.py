import logging
import time
from sqlalchemy import and_, select, delete, update, func, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.question_bank import QuestionApplicablePosition, QuestionBank
from app.core.config import settings
from app.middleware.request_context import get_request_id
from app.services.common.embedding import embed_text, embed_texts, embed_texts_sync
from app.services.common.metrics import metrics
from app.services.common.retrieval import (
    build_search_text,
    decorate_vector_results,
    reciprocal_rank_fusion,
)
from app.utils.text_normalizer import normalize_text
from app.utils.union_find import UnionFind
from app.services.common.question_scope import (
    TIER_ORDER,
    infer_domain_tag,
    normalize_applicable_positions,
    normalize_scope_fields,
    resolve_selection_tier,
)

logger = logging.getLogger(__name__)


def _build_embedding_text(question: str, reference_answer: str | None) -> str:
    """构造用于向量化的文本：题面 + 参考答案"""
    parts = [question.strip()]
    if reference_answer and reference_answer.strip():
        parts.append(f"参考答案：{reference_answer.strip()}")
    return "\n\n".join(parts)


def build_question_search_text(data: dict) -> str:
    return build_search_text(
        data.get("question"),
        data.get("reference_answer"),
        data.get("tags"),
        data.get("key_points"),
    )


class QuestionBankService:

    @staticmethod
    def _set_applicable_positions(
        question: QuestionBank,
        positions: list[dict] | None,
        created_by: int | None,
    ) -> None:
        normalized = normalize_applicable_positions(
            positions,
            question.effective_primary_position_tag,
        )
        question.applicable_positions = [
            QuestionApplicablePosition(
                position_tag=item["position_tag"],
                applicability=item["applicability"],
                created_by=created_by,
            )
            for item in normalized
        ]

    @staticmethod
    async def _replace_applicable_positions(
        db: AsyncSession,
        question: QuestionBank,
        positions: list[dict] | None,
        created_by: int | None,
    ) -> None:
        normalized = normalize_applicable_positions(
            positions,
            question.effective_primary_position_tag,
        )
        desired = {item["position_tag"]: item["applicability"] for item in normalized}

        # Demote the old primary first so the partial unique index is released
        # before a different relation is promoted or inserted.
        for existing in question.applicable_positions:
            if existing.applicability == "primary":
                existing.applicability = "compatible"
        await db.flush()

        existing_by_tag = {item.position_tag: item for item in question.applicable_positions}
        for existing in list(question.applicable_positions):
            if existing.position_tag not in desired:
                question.applicable_positions.remove(existing)

        for position_tag, applicability in desired.items():
            existing = existing_by_tag.get(position_tag)
            if existing:
                existing.applicability = applicability
            else:
                question.applicable_positions.append(
                    QuestionApplicablePosition(
                        position_tag=position_tag,
                        applicability=applicability,
                        created_by=created_by,
                    )
                )

    # ── CRUD ────────────────────────────────────────────────────────────

    @staticmethod
    async def create(db: AsyncSession, data: dict) -> QuestionBank:
        """新增题目，保存后自动向量化"""
        data = normalize_scope_fields(data)
        applicable_positions = data.pop("applicable_positions", None)
        emb_text = _build_embedding_text(data["question"], data.get("reference_answer"))
        embedding = await embed_text(emb_text)

        q = QuestionBank(
            category=data["category"],
            position_tag=data["position_tag"],
            scope=data["scope"],
            primary_position_tag=data["primary_position_tag"],
            domain_tag=data["domain_tag"],
            review_status=data["review_status"],
            difficulty=data["difficulty"],
            question=data["question"],
            reference_answer=data.get("reference_answer"),
            key_points=data.get("key_points"),
            tags=data.get("tags"),
            source=data.get("source", "manual"),
            created_by=data.get("created_by"),
            embedding=embedding,
            embedding_text=emb_text,
            search_text=build_question_search_text(data),
            embedding_version=settings.KNOWLEDGE_EMBEDDING_MODEL,
        )
        QuestionBankService._set_applicable_positions(
            q,
            applicable_positions,
            data.get("created_by"),
        )
        db.add(q)
        await db.commit()
        await db.refresh(q)
        logger.info(f"题目 {q.id} 已创建并向量化")
        return q

    @staticmethod
    async def get_by_id(db: AsyncSession, question_id: int) -> QuestionBank | None:
        """按主键获取单道题目，不存在时返回 None。"""
        return await db.get(QuestionBank, question_id)

    @staticmethod
    async def update(
        db: AsyncSession,
        question_id: int,
        data: dict,
        updated_by: int | None = None,
    ) -> QuestionBank | None:
        """更新题目，若修改了题面或答案则重新向量化"""
        q = await db.get(QuestionBank, question_id)
        if not q:
            return None

        applicable_positions_supplied = "applicable_positions" in data
        applicable_positions = data.pop("applicable_positions", None)
        data.pop("revision", None)  # revision is controlled by the service
        old_position_tag = q.position_tag
        old_primary_position_tag = q.effective_primary_position_tag
        if (
            "position_tag" in data
            and "primary_position_tag" not in data
            and old_primary_position_tag == old_position_tag
        ):
            data["primary_position_tag"] = data["position_tag"]
            if "domain_tag" not in data:
                data["domain_tag"] = infer_domain_tag(data["position_tag"])

        need_reembed = False
        scoring_inputs_changed = False
        for field in ("question", "reference_answer"):
            if field in data and data[field] != getattr(q, field):
                need_reembed = True
                scoring_inputs_changed = True
        if "key_points" in data and data["key_points"] != q.key_points:
            scoring_inputs_changed = True

        for field, val in data.items():
            if hasattr(q, field):
                setattr(q, field, val)

        if scoring_inputs_changed:
            q.revision = int(q.revision or 1) + 1

        if applicable_positions_supplied:
            await QuestionBankService._replace_applicable_positions(
                db,
                q,
                applicable_positions,
                updated_by,
            )
        elif q.effective_primary_position_tag != old_primary_position_tag:
            compatible = [
                {
                    "position_tag": item.position_tag,
                    "applicability": item.applicability,
                }
                for item in q.applicable_positions
                if item.applicability == "compatible"
            ]
            await QuestionBankService._replace_applicable_positions(
                db,
                q,
                compatible,
                updated_by,
            )

        if need_reembed:
            emb_text = _build_embedding_text(q.question, q.reference_answer)
            q.embedding = await embed_text(emb_text)
            q.embedding_text = emb_text
            q.embedding_version = settings.KNOWLEDGE_EMBEDDING_MODEL

        q.search_text = build_question_search_text({
            "position_tag": q.position_tag,
            "category": q.category,
            "difficulty": q.difficulty,
            "question": q.question,
            "reference_answer": q.reference_answer,
            "tags": q.tags,
            "key_points": q.key_points,
        })

        await db.commit()
        await db.refresh(q)
        return q

    @staticmethod
    async def delete(db: AsyncSession, question_id: int) -> bool:
        """删除单道题目，返回是否删除成功。"""
        result = await db.execute(
            delete(QuestionBank).where(QuestionBank.id == question_id)
        )
        await db.commit()
        return result.rowcount > 0

    @staticmethod
    async def toggle(db: AsyncSession, question_id: int, is_active: bool) -> bool:
        """启用或禁用题目，返回是否更新成功。"""
        result = await db.execute(
            update(QuestionBank)
            .where(QuestionBank.id == question_id)
            .values(is_active=is_active)
        )
        await db.commit()
        return result.rowcount > 0

    @staticmethod
    async def get_list(
        db: AsyncSession,
        page: int = 1,
        size: int = 20,
        category: str | None = None,
        position_tag: str | None = None,
        difficulty: str | None = None,
        is_active: bool | None = None,
        search: str | None = None,
        scope: str | None = None,
        domain_tag: str | None = None,
        review_status: str | None = None,
    ) -> dict:
        """按条件分页查询题库列表，供后台管理页展示和筛选。"""
        stmt = select(QuestionBank)
        if category:
            stmt = stmt.where(QuestionBank.category == category)
        if position_tag:
            stmt = stmt.where(QuestionBank.position_tag == position_tag)
        if difficulty:
            stmt = stmt.where(QuestionBank.difficulty == difficulty)
        if is_active is not None:
            stmt = stmt.where(QuestionBank.is_active == is_active)
        if scope:
            stmt = stmt.where(QuestionBank.scope == scope)
        if domain_tag:
            stmt = stmt.where(QuestionBank.domain_tag == domain_tag)
        if review_status:
            stmt = stmt.where(QuestionBank.review_status == review_status)
        if search:
            stmt = stmt.where(
                or_(
                    QuestionBank.question.ilike(f"%{search}%"),
                    QuestionBank.reference_answer.ilike(f"%{search}%"),
                )
            )

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = (await db.execute(count_stmt)).scalar_one()

        stmt = stmt.order_by(QuestionBank.created_at.desc()).offset((page - 1) * size).limit(size)
        items = (await db.execute(stmt)).scalars().all()
        return {"items": items, "total": total, "page": page, "size": size}

    # ── 向量化 ──────────────────────────────────────────────────────────

    @staticmethod
    async def embed_question(db: AsyncSession, question_id: int) -> bool:
        """单题重新向量化"""
        q = await db.get(QuestionBank, question_id)
        if not q:
            return False
        emb_text = _build_embedding_text(q.question, q.reference_answer)
        q.embedding = await embed_text(emb_text)
        q.embedding_text = emb_text
        await db.commit()
        return True

    @staticmethod
    async def _embed_rows(db: AsyncSession, rows: list[QuestionBank]) -> int:
        texts = [_build_embedding_text(q.question, q.reference_answer) for q in rows]
        embeddings = await embed_texts(texts)

        for question, embedding, embedding_text in zip(rows, embeddings, texts):
            question.embedding = embedding
            question.embedding_text = embedding_text
            question.search_text = build_question_search_text({
                "position_tag": question.position_tag,
                "category": question.category,
                "difficulty": question.difficulty,
                "question": question.question,
                "reference_answer": question.reference_answer,
                "tags": question.tags,
                "key_points": question.key_points,
            })
            question.embedding_version = settings.KNOWLEDGE_EMBEDDING_MODEL

        await db.commit()
        return len(rows)

    @staticmethod
    def batch_embed_sync(question_ids: list[int]) -> dict:
        """
        同步批量向量化（供 Celery 任务调用）。
        因 Celery 无事件循环，这里直接操作数据库。
        """
        import asyncio
        from app.db.base import get_session_local

        async def _run():
            """在独立会话中批量生成 embedding 并回写数据库。"""
            async with get_session_local()() as db:
                stmt = select(QuestionBank).where(QuestionBank.id.in_(question_ids))
                rows = (await db.execute(stmt)).scalars().all()
                return await QuestionBankService._embed_rows(db, rows)

        count = asyncio.run(_run())
        logger.info(f"批量向量化完成：{count} 题")
        return {"embedded": count}

    @staticmethod
    def reindex_all_sync() -> dict:
        """全量重建 embedding（升级模型时使用）"""
        import asyncio
        from app.db.base import get_session_local

        async def _run():
            """遍历全量题目 ID，并按批次调用批量向量化逻辑。"""
            async with get_session_local()() as db:
                ids = (await db.execute(select(QuestionBank.id))).scalars().all()

            # Keep all batches in the same event loop used by this Celery task.
            batch_size = 50
            total = 0
            for i in range(0, len(ids), batch_size):
                batch_ids = ids[i: i + batch_size]
                async with get_session_local()() as db:
                    stmt = select(QuestionBank).where(QuestionBank.id.in_(batch_ids))
                    rows = (await db.execute(stmt)).scalars().all()
                    total += await QuestionBankService._embed_rows(db, rows)
            return total

        total = asyncio.run(_run())
        return {"total_reindexed": total}

    # ── 去重 ─────────────────────────────────────────────────────────────

    DEDUP_SEMANTIC_THRESHOLD = 0.15  # cosine_distance < 0.15 即 similarity > 0.85（保守阈值）

    @staticmethod
    async def check_duplicates(
        db: AsyncSession,
        items: list[dict],
        use_semantic: bool = False,
    ) -> dict:
        """
        检查一批候选题目与数据库的重复情况。
        返回 {"to_insert": [...], "skipped_items": [...], "skipped_count": int}
        """
        # 加载所有已有题目的规范化文本
        existing = (await db.execute(select(QuestionBank))).scalars().all()
        existing_map: dict[str, int] = {}  # normalized_text -> id
        existing_objs: dict[int, QuestionBank] = {}
        for q in existing:
            norm = normalize_text(q.question)
            existing_map[norm] = q.id
            existing_objs[q.id] = q

        to_insert: list[dict] = []
        skipped_items: list[dict] = []
        seen_in_batch: set[str] = set()

        for idx, item in enumerate(items):
            norm = normalize_text(item["question"])

            if norm in existing_map:
                skipped_items.append({
                    "index": idx,
                    "question": item["question"][:80],
                    "reason": "exact_match",
                    "duplicate_of_id": existing_map[norm],
                })
                continue

            if norm in seen_in_batch:
                skipped_items.append({
                    "index": idx,
                    "question": item["question"][:80],
                    "reason": "internal_duplicate",
                    "duplicate_of_id": None,
                })
                continue

            to_insert.append(item)
            seen_in_batch.add(norm)

        # 语义检测：对通过精确匹配的题目再用向量搜索查一遍
        if use_semantic and to_insert:
            for idx, item in enumerate(list(to_insert)):
                try:
                    query_vec = await embed_text(item["question"])
                except Exception:
                    continue

                # 用原始文本检索最相近的已有题目
                stmt = (
                    select(QuestionBank.id, QuestionBank.question)
                    .where(
                        QuestionBank.is_active == True,
                        QuestionBank.embedding.is_not(None),
                        QuestionBank.embedding.cosine_distance(query_vec) < QuestionBankService.DEDUP_SEMANTIC_THRESHOLD,
                    )
                    .order_by(QuestionBank.embedding.cosine_distance(query_vec))
                    .limit(3)
                )
                similar = (await db.execute(stmt)).all()
                if similar:
                    to_insert.remove(item)
                    skipped_items.append({
                        "index": items.index(item),
                        "question": item["question"][:80],
                        "reason": "semantic_similarity",
                        "duplicate_of_id": similar[0][0],
                        "similar_to": similar[0][1][:80],
                    })

        return {
            "to_insert": to_insert,
            "skipped_items": skipped_items,
            "skipped_count": len(skipped_items),
        }

    @staticmethod
    async def scan_duplicate_groups(db: AsyncSession) -> list[dict]:
        """
        全量扫描题库，返回所有重复分组（仅扫描启用中的题目）。
        第一阶段：精确匹配分组；第二阶段：语义相似度聚类（并查集）。
        """
        all_qs = (await db.execute(
            select(QuestionBank)
            .where(QuestionBank.is_active == True)
            .order_by(QuestionBank.id)
        )).scalars().all()

        if len(all_qs) < 2:
            return []

        # Phase 1: 精确匹配分组
        norm_groups: dict[str, list[QuestionBank]] = {}
        for q in all_qs:
            norm = normalize_text(q.question)
            norm_groups.setdefault(norm, []).append(q)

        exact_groups = [g for g in norm_groups.values() if len(g) > 1]
        grouped_ids: set[int] = set()
        for g in exact_groups:
            for q in g:
                grouped_ids.add(q.id)

        # Phase 2: 语义相似度聚类（对未分组的题目）
        remaining = [q for q in all_qs if q.id not in grouped_ids and q.embedding is not None]
        semantic_groups: list[list[QuestionBank]] = []

        if len(remaining) >= 2:
            uf = UnionFind([q.id for q in remaining])
            id_to_q = {q.id: q for q in remaining}

            for i in range(len(remaining)):
                qi = remaining[i]
                stmt = (
                    select(QuestionBank.id)
                    .where(
                        QuestionBank.id != qi.id,
                        QuestionBank.embedding.is_not(None),
                        QuestionBank.embedding.cosine_distance(qi.embedding) < QuestionBankService.DEDUP_SEMANTIC_THRESHOLD,
                    )
                )
                neighbors = (await db.execute(stmt)).scalars().all()
                for nid in neighbors:
                    if nid in uf.parent:
                        uf.union(qi.id, nid)

            for root, members in uf.groups().items():
                if len(members) > 1:
                    semantic_groups.append([id_to_q[mid] for mid in members])

        # 构建返回结果
        groups: list[dict] = []
        group_id = 0

        for g in exact_groups:
            group_id += 1
            groups.append(_build_dedup_group(group_id, "exact", g))

        for g in semantic_groups:
            group_id += 1
            groups.append(_build_dedup_group(group_id, "semantic", g))

        return groups

    @staticmethod
    async def execute_dedup(db: AsyncSession, group_decisions: list[dict]) -> dict:
        """
        执行去重：将每组的 remove_ids 对应题目软删除（is_active=False + 打标签）。
        """
        groups_processed = 0
        total_removed = 0

        for decision in group_decisions:
            keep_id = decision["keep_id"]
            remove_ids = decision["remove_ids"]
            if not remove_ids:
                continue

            for rid in remove_ids:
                q = await db.get(QuestionBank, rid)
                if q is None:
                    continue
                q.is_active = False
                tags = list(q.tags or [])
                if f"deprecated_duplicate_of_{keep_id}" not in tags:
                    tags.append(f"deprecated_duplicate_of_{keep_id}")
                q.tags = tags
                total_removed += 1

            groups_processed += 1

        await db.commit()
        return {"groups_processed": groups_processed, "total_removed": total_removed}

    # ── 检索 ─────────────────────────────────────────────────────────────

    @staticmethod
    async def retrieve_questions(
        query: str,
        db: AsyncSession,
        k: int = 20,
        position_tag: str | None = None,
        difficulty: str | None = None,
        category: str | None = None,
        min_score: float = 0.7,
        mode: str | None = None,
        recent_question_ids: set[int] | None = None,
        scope_mode: str = "legacy",
        position_domain: str | None = None,
    ) -> list[dict]:
        """Retrieve questions with strict legacy or reviewed layered applicability."""
        started = time.perf_counter()
        mode = mode or settings.RAG_RETRIEVAL_MODE
        if scope_mode not in {"legacy", "layered"}:
            raise ValueError("scope_mode must be legacy or layered")
        candidate_limit = min(200, max(k, k * settings.RAG_CANDIDATE_FACTOR))
        conditions = [QuestionBank.is_active == True]
        compatible_ids: set[int] = set()
        position_domain = position_domain or infer_domain_tag(position_tag)
        if scope_mode == "layered":
            if not position_tag:
                raise ValueError("position_tag is required for layered retrieval")
            compatible_ids = set((await db.execute(
                select(QuestionApplicablePosition.question_id).where(
                    QuestionApplicablePosition.position_tag == position_tag,
                    QuestionApplicablePosition.applicability == "compatible",
                )
            )).scalars().all())
            primary_condition = func.coalesce(
                QuestionBank.primary_position_tag,
                QuestionBank.position_tag,
            ) == position_tag
            reviewed_shared_conditions = [
                and_(
                    QuestionBank.scope == "domain_shared",
                    QuestionBank.domain_tag == position_domain,
                ),
                QuestionBank.scope == "general",
            ]
            if compatible_ids:
                reviewed_shared_conditions.insert(0, QuestionBank.id.in_(compatible_ids))
            conditions.append(or_(
                primary_condition,
                and_(
                    QuestionBank.review_status == "approved",
                    or_(*reviewed_shared_conditions),
                ),
            ))
        elif position_tag:
            conditions.append(QuestionBank.position_tag == position_tag)
        if difficulty:
            conditions.append(QuestionBank.difficulty == difficulty)
        if category:
            conditions.append(QuestionBank.category == category)

        columns = (
            QuestionBank.id,
            QuestionBank.category,
            QuestionBank.position_tag,
            QuestionBank.scope,
            QuestionBank.primary_position_tag,
            QuestionBank.domain_tag,
            QuestionBank.review_status,
            QuestionBank.difficulty,
            QuestionBank.revision,
            QuestionBank.question,
            QuestionBank.reference_answer,
            QuestionBank.key_points,
            QuestionBank.tags,
            QuestionBank.use_count,
        )

        vector_rows: list[dict] = []
        try:
            query_vec = await embed_text(query)
            distance_threshold = 1.0 - min_score
            vector_stmt = (
            select(
                *columns,
                QuestionBank.embedding.cosine_distance(query_vec).label("distance"),
            )
            .where(
                *conditions,
                QuestionBank.embedding.is_not(None),
                QuestionBank.embedding.cosine_distance(query_vec) <= distance_threshold,
            )
            .order_by(QuestionBank.embedding.cosine_distance(query_vec))
            .limit(candidate_limit)
            )
            result = await db.execute(vector_stmt)
            vector_rows = [
                {
                    **{key: value for key, value in row.items() if key != "distance"},
                    "vector_score": round(1.0 - float(row["distance"]), 4),
                    "source": "from_bank",
                }
                for row in result.mappings().all()
            ]
        except Exception:
            if mode == "vector":
                raise
            logger.exception("Hybrid vector branch failed; continuing with lexical retrieval")
            metrics.increment("rag_retrieval_branch_failures_total", branch="vector", resource="question")

        if mode == "vector":
            items = decorate_vector_results(
                vector_rows,
                candidate_limit if scope_mode == "layered" else k,
                recent_ids=recent_question_ids,
                recent_penalty=settings.RAG_RECENT_PENALTY,
                use_count_penalty=settings.RAG_USE_COUNT_PENALTY,
            )
        else:
            normalized_query = build_search_text(query)
            lexical_score = func.greatest(
                func.word_similarity(normalized_query, QuestionBank.search_text),
                func.similarity(QuestionBank.search_text, normalized_query),
            ).label("lexical_score")
            lexical_stmt = (
                select(*columns, lexical_score)
                .where(
                    *conditions,
                    QuestionBank.search_text != "",
                    lexical_score >= settings.RAG_LEXICAL_MIN_SCORE,
                )
                .order_by(lexical_score.desc(), QuestionBank.id)
                .limit(candidate_limit)
            )
            lexical_result = await db.execute(lexical_stmt)
            lexical_rows = [
                {
                    **dict(row),
                    "lexical_score": round(float(row["lexical_score"]), 4),
                    "source": "from_bank",
                }
                for row in lexical_result.mappings().all()
            ]
            items = reciprocal_rank_fusion(
                vector_rows,
                lexical_rows,
                limit=candidate_limit if scope_mode == "layered" else k,
                rrf_k=settings.RAG_RRF_K,
                vector_weight=settings.RAG_VECTOR_WEIGHT,
                lexical_weight=settings.RAG_LEXICAL_WEIGHT,
                recent_ids=recent_question_ids,
                recent_penalty=settings.RAG_RECENT_PENALTY,
                use_count_penalty=settings.RAG_USE_COUNT_PENALTY,
            )

        for item in items:
            tier = resolve_selection_tier(
                item,
                position_tag=position_tag or item.get("position_tag") or "",
                position_domain=position_domain,
                compatible_ids=compatible_ids,
            ) if scope_mode == "layered" else "primary"
            item["selection_tier"] = tier
            item["scope"] = item.get("scope") or "position_specific"
            item["primary_position_tag"] = (
                item.get("primary_position_tag") or item.get("position_tag")
            )
            item["domain_tag"] = item.get("domain_tag") or "general"
            item["review_status"] = item.get("review_status") or "pending"
            if scope_mode == "layered":
                item["match_reasons"] = [*item.get("match_reasons", []), f"scope:{tier}"]

        if scope_mode == "layered":
            items = sorted(
                items,
                key=lambda item: (
                    TIER_ORDER[item["selection_tier"]],
                    -float(item["final_score"]),
                    int(item["id"]),
                ),
            )[:k]

        duration_ms = (time.perf_counter() - started) * 1000
        metrics.increment(
            "rag_retrieval_total",
            mode=mode,
            resource="question",
            scope_mode=scope_mode,
        )
        metrics.observe(
            "rag_retrieval_duration_ms",
            duration_ms,
            mode=mode,
            resource="question",
            scope_mode=scope_mode,
        )
        logger.info(
            "rag_retrieval request_id=%s resource=question mode=%s position_tag=%s "
            "scope_mode=%s difficulty=%s category=%s candidates=%s duration_ms=%.2f version=%s",
            get_request_id(),
            mode,
            position_tag,
            scope_mode,
            difficulty,
            category,
            len(items),
            duration_ms,
            settings.RAG_RETRIEVAL_VERSION,
        )
        return items

    @staticmethod
    async def batch_review_scope(
        db: AsyncSession,
        question_ids: list[int],
        review_status: str,
    ) -> dict:
        unique_ids = sorted(set(question_ids))
        result = await db.execute(
            update(QuestionBank)
            .where(QuestionBank.id.in_(unique_ids))
            .values(review_status=review_status)
        )
        await db.commit()
        return {
            "requested": len(unique_ids),
            "updated": result.rowcount,
            "review_status": review_status,
        }

    @staticmethod
    async def get_scope_suggestions(
        db: AsyncSession,
        limit: int = 50,
    ) -> list[dict]:
        questions = (await db.execute(
            select(QuestionBank)
            .where(QuestionBank.review_status == "pending")
            .order_by(QuestionBank.id)
            .limit(limit)
        )).scalars().all()
        return [
            {
                "question_id": item.id,
                "question": item.question,
                "primary_position_tag": item.effective_primary_position_tag,
                "suggested_scope": item.effective_scope,
                "suggested_domain_tag": item.effective_domain_tag,
                "suggested_applicable_positions": [
                    relation.position_tag
                    for relation in item.applicable_positions
                    if relation.applicability == "compatible"
                ],
                "reason": "导入或规则生成的适用范围待人工确认",
                "approved": False,
            }
            for item in questions
        ]

    @staticmethod
    async def get_scope_coverage(db: AsyncSession) -> dict:
        total = await db.scalar(select(func.count()).select_from(QuestionBank))
        active = await db.scalar(
            select(func.count()).select_from(QuestionBank).where(QuestionBank.is_active == True)
        )
        embedded = await db.scalar(
            select(func.count()).select_from(QuestionBank).where(QuestionBank.embedding.is_not(None))
        )
        scope_rows = (await db.execute(
            select(QuestionBank.scope, func.count())
            .group_by(QuestionBank.scope)
            .order_by(QuestionBank.scope)
        )).all()
        review_rows = (await db.execute(
            select(QuestionBank.review_status, func.count())
            .group_by(QuestionBank.review_status)
            .order_by(QuestionBank.review_status)
        )).all()
        primary_tag_expression = func.coalesce(
            QuestionBank.primary_position_tag,
            QuestionBank.position_tag,
        )
        matrix_rows = (await db.execute(
            select(
                primary_tag_expression.label("position_tag"),
                QuestionBank.category,
                QuestionBank.difficulty,
                func.count().label("count"),
            )
            .where(QuestionBank.is_active == True)
            .group_by(
                primary_tag_expression,
                QuestionBank.category,
                QuestionBank.difficulty,
            )
            .order_by(
                primary_tag_expression,
                QuestionBank.category,
                QuestionBank.difficulty,
            )
        )).mappings().all()
        approved_shared = await db.scalar(
            select(func.count()).select_from(QuestionBank).where(
                QuestionBank.review_status == "approved",
                QuestionBank.scope.in_(["domain_shared", "general"]),
                QuestionBank.is_active == True,
            )
        )
        return {
            "total": total or 0,
            "active": active or 0,
            "embedded": embedded or 0,
            "approved_shared": approved_shared or 0,
            "by_scope": {key or "position_specific": count for key, count in scope_rows},
            "by_review_status": {key or "pending": count for key, count in review_rows},
            "matrix": [dict(row) for row in matrix_rows],
        }

    @staticmethod
    async def increment_use_count(db: AsyncSession, question_ids: list[int]) -> None:
        """面试选题后增加使用次数"""
        if not question_ids:
            return
        await db.execute(
            update(QuestionBank)
            .where(QuestionBank.id.in_(question_ids))
            .values(use_count=QuestionBank.use_count + 1)
        )
        await db.commit()

    @staticmethod
    async def get_stats(db: AsyncSession) -> dict:
        """题库统计：按分类、难度的分布 + 使用率排行"""
        by_category = (
            await db.execute(
                select(QuestionBank.category, func.count().label("cnt"))
                .group_by(QuestionBank.category)
            )
        ).all()

        by_difficulty = (
            await db.execute(
                select(QuestionBank.difficulty, func.count().label("cnt"))
                .group_by(QuestionBank.difficulty)
            )
        ).all()

        top_used = (
            await db.execute(
                select(QuestionBank.id, QuestionBank.question, QuestionBank.use_count)
                .order_by(QuestionBank.use_count.desc())
                .limit(10)
            )
        ).all()

        total = (await db.execute(select(func.count()).select_from(QuestionBank))).scalar_one()
        embedded = (
            await db.execute(
                select(func.count()).select_from(QuestionBank).where(QuestionBank.embedding.is_not(None))
            )
        ).scalar_one()

        return {
            "total": total,
            "embedded": embedded,
            "by_category": {row[0]: row[1] for row in by_category},
            "by_difficulty": {row[0]: row[1] for row in by_difficulty},
            "top_used": [{"id": r[0], "question": r[1][:50], "use_count": r[2]} for r in top_used],
        }


def _build_dedup_group(group_id: int, match_type: str, questions: list[QuestionBank]) -> dict:
    """构建一个去重分组的返回数据，自动确定 keep_suggestion（use_count 高、创建早的优先）"""
    sorted_qs = sorted(questions, key=lambda q: (-q.use_count, q.created_at))
    keep = sorted_qs[0]

    items = []
    for q in sorted_qs:
        item = {
            "id": q.id,
            "question": q.question,
            "use_count": q.use_count,
            "is_active": q.is_active,
            "created_at": q.created_at.isoformat() if q.created_at else None,
            "category": q.category,
            "position_tag": q.position_tag,
            "difficulty": q.difficulty,
        }
        if match_type == "semantic" and q.id != keep.id and keep.embedding is not None and q.embedding is not None:
            item["similarity"] = round(1.0 - float(keep.embedding.cosine_distance(q.embedding)), 3)
        elif match_type == "exact":
            item["similarity"] = 1.0
        items.append(item)

    return {
        "group_id": group_id,
        "match_type": match_type,
        "items": items,
        "keep_suggestion_id": keep.id,
        "remove_suggestion_ids": [q.id for q in sorted_qs[1:]],
    }
