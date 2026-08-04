from pydantic import BaseModel, Field
from typing import Optional, Literal
from datetime import datetime


# ── 请求模型 ───────────────────────────────────────────────────────────

class QuestionFeedbackCreate(BaseModel):
    """用户提交质疑请求"""
    question_text: str = Field(..., min_length=1)
    question_bank_id: Optional[int] = None
    feedback_type: Literal["question_error", "answer_error", "difficulty_wrong", "category_wrong", "other"] = Field(...)
    content: str = Field(..., min_length=1, max_length=2000)


class QuestionFeedbackReview(BaseModel):
    """管理员审核反馈"""
    status: Literal["reviewed", "resolved", "dismissed"] = Field(...)
    admin_notes: Optional[str] = None


class QuestionFeedbackApply(BaseModel):
    """管理员应用反馈修正题库题目"""
    category: Optional[str] = None
    position_tag: Optional[str] = None
    difficulty: Optional[str] = None
    question: Optional[str] = None
    reference_answer: Optional[str] = None
    key_points: Optional[list[str]] = None
    tags: Optional[list[str]] = None


# ── 响应模型 ───────────────────────────────────────────────────────────

class QuestionFeedbackResponse(BaseModel):
    """反馈响应"""
    id: int
    user_id: int
    interview_id: int
    question_bank_id: Optional[int] = None
    question_text: str
    feedback_type: str
    content: str
    status: str
    admin_notes: Optional[str] = None
    resolved_by: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    user_email: Optional[str] = None

    class Config:
        from_attributes = True
