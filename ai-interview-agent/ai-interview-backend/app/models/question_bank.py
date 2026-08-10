from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TIMESTAMP,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from pgvector.sqlalchemy import Vector
from app.db.base import Base
from .base import BaseModel


class QuestionBank(BaseModel):
    __tablename__ = "question_bank"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('position_specific', 'domain_shared', 'general')",
            name="ck_question_bank_scope",
        ),
        CheckConstraint(
            "domain_tag IN ('backend', 'frontend', 'ai', 'general')",
            name="ck_question_bank_domain_tag",
        ),
        CheckConstraint(
            "review_status IN ('pending', 'approved', 'rejected')",
            name="ck_question_bank_review_status",
        ),
    )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    category = Column(String(50), nullable=False, index=True)        # technical / behavioral / system_design / project
    position_tag = Column(String(100), nullable=False, index=True)   # python_backend / java_backend / vue_frontend
    # position_tag remains the legacy selection key until QUESTION_SCOPE_MODE is switched.
    scope = Column(String(30), nullable=False, default="position_specific", index=True)
    primary_position_tag = Column(String(100), nullable=True, index=True)
    domain_tag = Column(String(30), nullable=False, default="general", index=True)
    review_status = Column(String(20), nullable=False, default="pending", index=True)
    difficulty = Column(String(20), nullable=False, index=True)      # easy / medium / hard
    revision = Column(Integer, nullable=False, default=1)
    question = Column(Text, nullable=False)
    reference_answer = Column(Text, nullable=True)
    key_points = Column(JSONB, nullable=True)   # ["要点1", "要点2"]
    tags = Column(JSONB, nullable=True)         # ["GIL", "并发"]
    embedding = Column(Vector(1024), nullable=True)     # 题面+答案拼接后的向量
    embedding_text = Column(Text, nullable=True)        # 用于生成 embedding 的原始文本（便于调试/重建）
    search_text = Column(Text, nullable=False, default="")
    embedding_version = Column(String(50), nullable=True)
    source = Column(String(50), default="manual")       # manual / imported / ai_generated
    use_count = Column(Integer, default=0)
    is_active = Column(Boolean, default=True, index=True)
    created_by = Column(Integer, ForeignKey("admins.id"), nullable=True)

    applicable_positions = relationship(
        "QuestionApplicablePosition",
        back_populates="question",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    @property
    def effective_primary_position_tag(self) -> str:
        """Read pre-migration rows through the legacy position_tag contract."""
        return self.primary_position_tag or self.position_tag

    @property
    def effective_scope(self) -> str:
        return self.scope or "position_specific"

    @property
    def effective_domain_tag(self) -> str:
        return self.domain_tag or "general"

    @property
    def effective_review_status(self) -> str:
        return self.review_status or "pending"


class QuestionApplicablePosition(Base):
    __tablename__ = "question_applicable_positions"
    __table_args__ = (
        CheckConstraint(
            "applicability IN ('primary', 'compatible')",
            name="ck_question_applicable_positions_applicability",
        ),
        Index("ix_question_applicable_positions_position_tag", "position_tag"),
        Index(
            "uq_question_applicable_positions_primary",
            "question_id",
            unique=True,
            postgresql_where=text("applicability = 'primary'"),
        ),
    )

    question_id = Column(
        Integer,
        ForeignKey("question_bank.id", ondelete="CASCADE"),
        primary_key=True,
    )
    position_tag = Column(String(100), primary_key=True)
    applicability = Column(String(20), nullable=False, default="compatible")
    created_by = Column(Integer, ForeignKey("admins.id"), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    question = relationship("QuestionBank", back_populates="applicable_positions")
