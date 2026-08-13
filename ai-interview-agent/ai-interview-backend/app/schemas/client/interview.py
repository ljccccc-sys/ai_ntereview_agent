from typing import Optional, List, Dict, Any, Literal
from uuid import UUID
from pydantic import Field
from ..base import BaseSchema


ANSWER_MAX_LENGTH = 20_000


class InterviewStart(BaseSchema):
    resume_id: int
    position_tag: str = Field(default="python_backend", min_length=1, max_length=100, pattern=r"^[a-z0-9_]+$")
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    total_questions: int = Field(default=5, ge=3, le=10)


class InterviewStartResponse(BaseSchema):
    interview_id: int
    position_tag: str
    target_position: str
    first_question: str
    question_index: int
    total_questions: int


class AnswerSubmit(BaseSchema):
    question_index: int = Field(..., ge=0)
    answer: str = Field(..., min_length=1, max_length=ANSWER_MAX_LENGTH)
    idempotency_key: UUID


class AnswerResponse(BaseSchema):
    score: float
    feedback: str
    evaluation_details: Optional[Dict[str, Any]] = None
    evaluation_version: Optional[str] = None
    evaluation_source: Optional[Literal["model", "cache"]] = None
    next_question: Optional[str] = None
    question_index: int
    is_finished: bool


class QuestionScore(BaseSchema):
    question: str
    score: float
    feedback: str


class InterviewReport(BaseSchema):
    interview_id: int
    overall_score: float
    total_questions: int
    report: Dict[str, Any]


class InterviewListItem(BaseSchema):
    interview_id: int
    target_position: str
    difficulty: str
    overall_score: Optional[float] = None
    total_questions: int
    status: str
    created_at: Optional[str] = None
