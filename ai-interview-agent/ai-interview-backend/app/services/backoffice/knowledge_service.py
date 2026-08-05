import io
import logging
import time
from sqlalchemy import select, delete, update, func
from sqlalchemy.ext.asyncio import AsyncSession
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.models.knowledge import KnowledgeDocument, KnowledgeChunk
from app.core.config import settings
from app.middleware.request_context import get_request_id
from app.services.common.embedding import embed_texts, embed_text
from app.services.common.metrics import metrics
from app.services.common.retrieval import (
    build_search_text,
    decorate_vector_results,
    reciprocal_rank_fusion,
)

logger = logging.getLogger(__name__)

_splitter = RecursiveCharacterTextSplitter(
    chunk_size=500,
    chunk_overlap=50,
    separators=["\n\n", "\n", "。", "！", "？", ".", " "],
)


def _extract_text(file_bytes: bytes, file_type: str) -> str:
    """从文件字节中提取纯文本"""
    file_type = file_type.lower().lstrip(".")

    if file_type == "pdf":
        import pdfplumber
        text = ""
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text()
                if page_text:
                    text += page_text + "\n"
        return text

    # txt / md / markdown
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return file_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return file_bytes.decode("utf-8", errors="ignore")


class KnowledgeService:

    @staticmethod
    async def ingest_document(
        doc_id: int,
        file_bytes: bytes,
        file_type: str,
        db: AsyncSession,
    ) -> int:
        """摄入文档：提取文本 → 切分 → 批量向量化 → 写入 knowledge_chunks"""
        await db.execute(
            update(KnowledgeDocument)
            .where(KnowledgeDocument.id == doc_id)
            .values(status="indexing")
        )
        await db.commit()

        try:
            raw_text = _extract_text(file_bytes, file_type)
            if not raw_text.strip():
                raise ValueError("文档提取不到文本内容")

            chunks = _splitter.split_text(raw_text)
            if not chunks:
                raise ValueError("文档切分后为空")

            embeddings = await embed_texts(chunks)

            chunk_records = [
                KnowledgeChunk(
                    document_id=doc_id,
                    chunk_index=i,
                    content=chunk,
                    embedding=emb,
                    search_text=build_search_text(chunk),
                    embedding_version=settings.KNOWLEDGE_EMBEDDING_MODEL,
                )
                for i, (chunk, emb) in enumerate(zip(chunks, embeddings))
            ]
            db.add_all(chunk_records)

            await db.execute(
                update(KnowledgeDocument)
                .where(KnowledgeDocument.id == doc_id)
                .values(status="indexed", chunk_count=len(chunks))
            )
            await db.commit()
            logger.info(f"文档 {doc_id} 索引完成，共 {len(chunks)} 个 chunk")
            return len(chunks)

        except Exception as e:
            await db.execute(
                update(KnowledgeDocument)
                .where(KnowledgeDocument.id == doc_id)
                .values(status="failed", error_message=str(e))
            )
            await db.commit()
            logger.error(f"文档 {doc_id} 索引失败: {e}")
            raise

    @staticmethod
    async def ingest_from_path(doc_id: int, file_path: str, file_type: str) -> int:
        """
        从本地磁盘路径摄入。用于 BackgroundTasks（自带独立 DB 会话）。
        """
        from app.db.base import get_session_local

        with open(file_path, "rb") as f:
            file_bytes = f.read()

        async with get_session_local()() as db:
            return await KnowledgeService.ingest_document(doc_id, file_bytes, file_type, db)

    @staticmethod
    async def delete_document(doc_id: int, db: AsyncSession) -> None:
        """删除文档及其所有 chunk（CASCADE 已在外键上配置）"""
        await db.execute(
            delete(KnowledgeDocument).where(KnowledgeDocument.id == doc_id)
        )
        await db.commit()

    @staticmethod
    async def reindex_document(
        doc_id: int,
        file_bytes: bytes,
        file_type: str,
        db: AsyncSession,
    ) -> int:
        """删除旧 chunk，重新索引"""
        await db.execute(
            delete(KnowledgeChunk).where(KnowledgeChunk.document_id == doc_id)
        )
        await db.commit()
        return await KnowledgeService.ingest_document(doc_id, file_bytes, file_type, db)

    @staticmethod
    async def retrieve_chunks(
        query: str,
        db: AsyncSession,
        k: int = 4,
        category: str | None = None,
        min_score: float = 0.3,
        mode: str | None = None,
    ) -> list[dict]:
        """Retrieve knowledge chunks with vector or PostgreSQL hybrid ranking."""
        started = time.perf_counter()
        mode = mode or settings.RAG_RETRIEVAL_MODE
        candidate_limit = min(100, max(k, k * settings.RAG_CANDIDATE_FACTOR))
        conditions = [KnowledgeDocument.is_active == True]
        if category:
            conditions.append(KnowledgeDocument.category == category)
        columns = (
            KnowledgeChunk.id,
            KnowledgeChunk.document_id,
            KnowledgeChunk.content,
            KnowledgeDocument.title.label("document_title"),
            KnowledgeDocument.category.label("document_category"),
        )

        vector_rows: list[dict] = []
        try:
            query_vec = await embed_text(query)
            distance_threshold = 1.0 - min_score
            stmt = (
                select(
                    *columns,
                    KnowledgeChunk.embedding.cosine_distance(query_vec).label("distance"),
                )
                .join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.id)
                .where(
                    *conditions,
                    KnowledgeChunk.embedding.is_not(None),
                    KnowledgeChunk.embedding.cosine_distance(query_vec) <= distance_threshold,
                )
                .order_by(KnowledgeChunk.embedding.cosine_distance(query_vec))
                .limit(candidate_limit)
            )
            result = await db.execute(stmt)
            vector_rows = [
                {
                    **{key: value for key, value in row.items() if key != "distance"},
                    "vector_score": round(1.0 - float(row["distance"]), 4),
                }
                for row in result.mappings().all()
            ]
        except Exception:
            if mode == "vector":
                raise
            logger.exception("Hybrid vector branch failed; continuing with lexical retrieval")
            metrics.increment("rag_retrieval_branch_failures_total", branch="vector", resource="knowledge")

        if mode == "vector":
            items = decorate_vector_results(vector_rows, k)
        else:
            normalized_query = build_search_text(query)
            lexical_score = func.greatest(
                func.word_similarity(normalized_query, KnowledgeChunk.search_text),
                func.similarity(KnowledgeChunk.search_text, normalized_query),
            ).label("lexical_score")
            lexical_stmt = (
                select(*columns, lexical_score)
                .join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.id)
                .where(
                    *conditions,
                    KnowledgeChunk.search_text != "",
                    lexical_score >= settings.RAG_LEXICAL_MIN_SCORE,
                )
                .order_by(lexical_score.desc(), KnowledgeChunk.id)
                .limit(candidate_limit)
            )
            lexical_result = await db.execute(lexical_stmt)
            lexical_rows = [
                {**dict(row), "lexical_score": round(float(row["lexical_score"]), 4)}
                for row in lexical_result.mappings().all()
            ]
            items = reciprocal_rank_fusion(
                vector_rows,
                lexical_rows,
                limit=k,
                rrf_k=settings.RAG_RRF_K,
                vector_weight=settings.RAG_VECTOR_WEIGHT,
                lexical_weight=settings.RAG_LEXICAL_WEIGHT,
            )

        duration_ms = (time.perf_counter() - started) * 1000
        metrics.increment("rag_retrieval_total", mode=mode, resource="knowledge")
        metrics.observe("rag_retrieval_duration_ms", duration_ms, mode=mode, resource="knowledge")
        logger.info(
            "rag_retrieval request_id=%s resource=knowledge mode=%s category=%s "
            "candidates=%s duration_ms=%.2f version=%s",
            get_request_id(),
            mode,
            category,
            len(items),
            duration_ms,
            settings.RAG_RETRIEVAL_VERSION,
        )
        return items

    @staticmethod
    async def get_document_list(
        db: AsyncSession,
        page: int = 1,
        size: int = 20,
        category: str | None = None,
        status: str | None = None,
        search: str | None = None,
    ) -> dict:
        stmt = select(KnowledgeDocument).where(KnowledgeDocument.id > 0)
        if category:
            stmt = stmt.where(KnowledgeDocument.category == category)
        if status:
            stmt = stmt.where(KnowledgeDocument.status == status)
        if search:
            stmt = stmt.where(KnowledgeDocument.title.ilike(f"%{search}%"))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = (await db.execute(count_stmt)).scalar_one()

        stmt = stmt.order_by(KnowledgeDocument.created_at.desc()).offset((page - 1) * size).limit(size)
        items = (await db.execute(stmt)).scalars().all()
        return {"items": items, "total": total, "page": page, "size": size}
