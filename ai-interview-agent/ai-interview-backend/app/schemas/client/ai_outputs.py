from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator


class StrictAIModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GeneratedQuestion(StrictAIModel):
    index: int = Field(ge=0)
    question: str = Field(min_length=1, max_length=2000)
    category: str = Field(min_length=1, max_length=50)
    bank_id: int | None = None
    reference_answer: str | None = None
    key_points: list[str] | None = None
    question_revision: int = Field(default=1, ge=1)
    source: Literal["from_bank", "ai_fallback"] = "ai_fallback"

    @model_validator(mode="after")
    def validate_source(self):
        if self.source == "from_bank" and self.bank_id is None:
            raise ValueError("from_bank questions require bank_id")
        if self.source == "ai_fallback" and self.bank_id is not None:
            raise ValueError("ai_fallback questions cannot have bank_id")
        if self.source == "ai_fallback" and not (self.reference_answer or "").strip():
            raise ValueError("ai_fallback questions require reference_answer")
        if self.source == "ai_fallback" and not self.key_points:
            raise ValueError("ai_fallback questions require key_points")
        return self


class QuestionSet(StrictAIModel):
    questions: list[GeneratedQuestion]

    @model_validator(mode="before")
    @classmethod
    def accept_root_list(cls, value: Any):
        return {"questions": value} if isinstance(value, list) else value

    @model_validator(mode="after")
    def validate_business_rules(self, info: ValidationInfo):
        expected_count = (info.context or {}).get("expected_count")
        if expected_count is not None and len(self.questions) != expected_count:
            raise ValueError(f"expected {expected_count} questions, got {len(self.questions)}")

        expected_indexes = list(range(len(self.questions)))
        actual_indexes = [question.index for question in self.questions]
        if actual_indexes != expected_indexes:
            raise ValueError(f"question indexes must be consecutive: {expected_indexes}")

        normalized = ["".join(question.question.lower().split()) for question in self.questions]
        if len(normalized) != len(set(normalized)):
            raise ValueError("duplicate questions are not allowed")
        return self


class EvaluationDimensions(StrictAIModel):
    correctness: float = Field(ge=0, le=10)
    completeness: float = Field(ge=0, le=10)
    relevance: float = Field(ge=0, le=10)
    clarity: float = Field(ge=0, le=10)


class AnswerEvaluationDraft(StrictAIModel):
    dimensions: EvaluationDimensions
    feedback: str = Field(min_length=1, max_length=1000)
    covered_key_points: list[str] = Field(default_factory=list, max_length=20)
    missing_key_points: list[str] = Field(default_factory=list, max_length=20)
    evidence: list[str] = Field(default_factory=list, max_length=20)
    confidence: float = Field(default=0.5, ge=0, le=1)
    follow_up: bool = False


class AnswerEvaluation(StrictAIModel):
    score: float = Field(ge=0, le=10)
    feedback: str = Field(min_length=1, max_length=1000)
    dimensions: EvaluationDimensions | None = None
    covered_key_points: list[str] = Field(default_factory=list)
    missing_key_points: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0, le=1)
    follow_up: bool = False
    rubric_version: str | None = None
    prompt_version: str | None = None


class ReportQuestionScore(StrictAIModel):
    question: str = Field(min_length=1, max_length=2000)
    score: float = Field(ge=0, le=10)
    feedback: str = Field(default="", max_length=1000)


class InterviewReportOutput(StrictAIModel):
    summary: str = Field(min_length=1, max_length=1000)
    strengths: list[str]
    weaknesses: list[str]
    suggestions: list[str]
    hire_recommendation: str = Field(min_length=1, max_length=100)
    question_scores: list[ReportQuestionScore] = Field(default_factory=list)
