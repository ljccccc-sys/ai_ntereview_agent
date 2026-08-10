from sqlalchemy import Column, Integer, String, Text, ForeignKey, DECIMAL, Index, text
from sqlalchemy.orm import relationship
from .base import BaseModel


class InterviewMessage(BaseModel):
    __tablename__ = "interview_messages"
    __table_args__ = (
        Index(
            "uq_new_candidate_answer_per_question",
            "interview_id",
            "question_index",
            unique=True,
            postgresql_where=text("role = 'candidate' AND idempotency_key IS NOT NULL"),
        ),
        Index(
            "uq_interview_message_idempotency_key",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    interview_id = Column(Integer, ForeignKey("interviews.id"), nullable=False, index=True)
    role = Column(String(20), nullable=False)  # interviewer(面试官)/candidate(候选人)
    content = Column(Text, nullable=False)
    question_index = Column(Integer, nullable=True)
    idempotency_key = Column(String(36), nullable=True)
    evaluation_status = Column(String(20), nullable=True)  # evaluating/succeeded/failed
    score = Column(DECIMAL(3, 1), nullable=True)
    feedback = Column(Text, nullable=True)
    evaluation_fingerprint = Column(String(64), nullable=True, index=True)
    evaluation_version = Column(String(50), nullable=True)
    evaluation_source = Column(String(20), nullable=True)  # model / cache
    evaluation_details = Column(Text, nullable=True)  # JSON for database portability

    # 关联关系
    interview = relationship("Interview", back_populates="messages")
