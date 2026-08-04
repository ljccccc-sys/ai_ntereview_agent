import logging
from sqlalchemy import select, delete, update, func, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.question_bank import QuestionBank
from app.services.common.embedding import embed_text, embed_texts, embed_texts_sync
from app.utils.text_normalizer import normalize_text
from app.utils.union_find import UnionFind

logger = logging.getLogger(__name__)


def _build_embedding_text(question: str, reference_answer: str | None) -> str:
    """构造用于向量化的文本：题面 + 参考答案"""
    parts = [question.strip()]
    if reference_answer and reference_answer.strip():
        parts.append(f"参考答案：{reference_answer.strip()}")
    return "\n\n".join(parts)


class QuestionBankService:

    # ── CRUD ────────────────────────────────────────────────────────────

    @staticmethod
    async def create(db: AsyncSession, data: dict) -> QuestionBank:
        """新增题目，保存后自动向量化"""
        emb_text = _build_embedding_text(data["question"], data.get("reference_answer"))
        embedding = await embed_text(emb_text)

        q = QuestionBank(
            category=data["category"],
            position_tag=data["position_tag"],
            difficulty=data["difficulty"],
            question=data["question"],
            reference_answer=data.get("reference_answer"),
            key_points=data.get("key_points"),
            tags=data.get("tags"),
            source=data.get("source", "manual"),
            created_by=data.get("created_by"),
            embedding=embedding,
            embedding_text=emb_text,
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
    async def update(db: AsyncSession, question_id: int, data: dict) -> QuestionBank | None:
        """更新题目，若修改了题面或答案则重新向量化"""
        q = await db.get(QuestionBank, question_id)
        if not q:
            return None

        need_reembed = False
        for field in ("question", "reference_answer"):
            if field in data and data[field] != getattr(q, field):
                need_reembed = True

        for field, val in data.items():
            if hasattr(q, field):
                setattr(q, field, val)

        if need_reembed:
            emb_text = _build_embedding_text(q.question, q.reference_answer)
            q.embedding = await embed_text(emb_text)
            q.embedding_text = emb_text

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
    ) -> dict:
        """按条件分页查询题库列表，供后台管理页展示和筛选。"""
        stmt = select(QuestionBank)
        if category:
            stmt = stmt.where(QuestionBank.category == category)
        if position_tag:
            stmt = stmt.where(QuestionBank.position_tag.contains(position_tag))
        if difficulty:
            stmt = stmt.where(QuestionBank.difficulty == difficulty)
        if is_active is not None:
            stmt = stmt.where(QuestionBank.is_active == is_active)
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

                texts = [_build_embedding_text(q.question, q.reference_answer) for q in rows]
                embeddings = await embed_texts(texts)  # async batch

                for q, emb, txt in zip(rows, embeddings, texts):
                    q.embedding = emb
                    q.embedding_text = txt

                await db.commit()
                return len(rows)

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
                stmt = select(QuestionBank)
                rows = (await db.execute(stmt)).scalars().all()
                ids = [q.id for q in rows]

            # 分批处理
            batch_size = 50
            total = 0
            for i in range(0, len(ids), batch_size):
                batch_ids = ids[i: i + batch_size]
                result = QuestionBankService.batch_embed_sync(batch_ids)
                total += result["embedded"]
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
        min_score: float = 0.7,
    ) -> list[dict]:
        """
        题库语义检索，返回相似度 >= min_score 的题目。
        返回列表：[{id, category, position_tag, difficulty, question, reference_answer, key_points, similarity}, ...]
        """
        query_vec = await embed_text(query)
        distance_threshold = 1.0 - min_score

        stmt = (
            select(
                QuestionBank.id,
                QuestionBank.category,
                QuestionBank.position_tag,
                QuestionBank.difficulty,
                QuestionBank.question,
                QuestionBank.reference_answer,
                QuestionBank.key_points,
                QuestionBank.embedding.cosine_distance(query_vec).label("distance"),
            )
            .where(
                QuestionBank.is_active == True,
                QuestionBank.embedding.is_not(None),
                QuestionBank.embedding.cosine_distance(query_vec) <= distance_threshold,
            )
            .order_by(QuestionBank.embedding.cosine_distance(query_vec))
            .limit(k)
        )

        if position_tag:
            stmt = stmt.where(QuestionBank.position_tag.contains(position_tag))
        if difficulty:
            stmt = stmt.where(QuestionBank.difficulty == difficulty)

        result = await db.execute(stmt)
        rows = result.mappings().all()
        return [
            {
                "id": row["id"],
                "category": row["category"],
                "position_tag": row["position_tag"],
                "difficulty": row["difficulty"],
                "question": row["question"],
                "reference_answer": row["reference_answer"],
                "key_points": row["key_points"],
                "similarity": round(1.0 - float(row["distance"]), 4),
                "source": "from_bank",
            }
            for row in rows
        ]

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
