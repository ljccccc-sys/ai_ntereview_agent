from sqlalchemy import Column, DECIMAL, Integer, String, Index
from sqlalchemy.dialects.postgresql import JSONB

from .base import BaseModel


class AnswerEvaluationCache(BaseModel):
    """Durable, versioned answer evaluations shared across interview sessions."""

    __tablename__ = "answer_evaluation_cache"
    __table_args__ = (
        Index("ix_answer_evaluation_cache_question", "question_id", "question_revision"),
    )

    fingerprint = Column(String(64), primary_key=True)
    tenant_id = Column(Integer, nullable=True, index=True)
    question_id = Column(Integer, nullable=True, index=True)
    question_revision = Column(Integer, nullable=False, default=1)
    rubric_version = Column(String(50), nullable=False)
    prompt_version = Column(String(50), nullable=False)
    model_name = Column(String(100), nullable=False)
    score = Column(DECIMAL(3, 1), nullable=False)
    evaluation = Column(JSONB, nullable=False)
    hit_count = Column(Integer, nullable=False, default=0)
