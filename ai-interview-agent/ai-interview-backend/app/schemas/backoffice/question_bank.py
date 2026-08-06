from pydantic import BaseModel, Field, model_validator
from typing import Optional, List, Literal
from datetime import datetime


QuestionScope = Literal["position_specific", "domain_shared", "general"]
QuestionDomain = Literal["backend", "frontend", "ai", "general"]
QuestionReviewStatus = Literal["pending", "approved", "rejected"]
QuestionApplicability = Literal["primary", "compatible"]


class ApplicablePositionInput(BaseModel):
    position_tag: str = Field(..., min_length=1, max_length=100)
    applicability: QuestionApplicability = "compatible"


class ApplicablePositionResponse(BaseModel):
    position_tag: str
    applicability: QuestionApplicability
    created_by: Optional[int] = None
    created_at: Optional[datetime] = None


# ── 请求模型 ───────────────────────────────────────────────────────────

class QuestionBankCreate(BaseModel):
    """新增题目请求"""
    category: str = Field(..., description="分类：technical / behavioral / system_design / project")
    position_tag: str = Field(..., description="岗位标签：python_backend / java_backend / vue_frontend")
    difficulty: Literal["easy", "medium", "hard"] = Field(..., description="难度")
    question: str = Field(..., min_length=1, description="题面")
    reference_answer: Optional[str] = Field(None, description="参考答案")
    key_points: Optional[List[str]] = Field(None, description="答题要点列表")
    tags: Optional[List[str]] = Field(None, description="标签数组")
    source: Optional[str] = Field("manual", description="来源")
    scope: QuestionScope = "position_specific"
    primary_position_tag: Optional[str] = Field(None, min_length=1, max_length=100)
    domain_tag: Optional[QuestionDomain] = None
    review_status: QuestionReviewStatus = "pending"
    applicable_positions: Optional[List[ApplicablePositionInput]] = None


class QuestionBankUpdate(BaseModel):
    """更新题目请求（所有字段可选）"""
    category: Optional[str] = None
    position_tag: Optional[str] = None
    difficulty: Optional[Literal["easy", "medium", "hard"]] = None
    question: Optional[str] = Field(None, min_length=1)
    reference_answer: Optional[str] = None
    key_points: Optional[List[str]] = None
    tags: Optional[List[str]] = None
    scope: Optional[QuestionScope] = None
    primary_position_tag: Optional[str] = Field(None, min_length=1, max_length=100)
    domain_tag: Optional[QuestionDomain] = None
    review_status: Optional[QuestionReviewStatus] = None
    applicable_positions: Optional[List[ApplicablePositionInput]] = None


class QuestionBankToggle(BaseModel):
    is_active: bool


class QuestionBankBatchImport(BaseModel):
    """批量导入请求"""
    items: List[QuestionBankCreate] = Field(..., min_length=1, max_length=500)


class QuestionBankTestRetrieve(BaseModel):
    """检索测试请求"""
    query: str = Field(..., description="查询文本（如 'Python 协程 异步'）")
    k: int = Field(20, ge=1, le=50, description="返回数量")
    position_tag: Optional[str] = Field(None, description="岗位筛选")
    difficulty: Optional[Literal["easy", "medium", "hard"]] = None
    category: Optional[Literal["technical", "project", "system_design", "behavioral"]] = None
    min_score: float = Field(0.7, ge=0, le=1, description="最低相似度")
    mode: Optional[Literal["vector", "hybrid"]] = None
    scope_mode: Optional[Literal["legacy", "shadow", "layered"]] = None
    position_domain: Optional[QuestionDomain] = None

    @model_validator(mode="after")
    def validate_scope_target(self):
        if self.scope_mode in {"shadow", "layered"} and not self.position_tag:
            raise ValueError("position_tag is required for shadow or layered retrieval")
        return self


class QuestionScopeBatchReview(BaseModel):
    question_ids: List[int] = Field(..., min_length=1, max_length=500)
    review_status: Literal["approved", "rejected"]


# ── 响应模型 ───────────────────────────────────────────────────────────

class QuestionBankResponse(BaseModel):
    """题目响应（不含 embedding 向量本身，太大）"""
    id: int
    category: str
    position_tag: str
    scope: QuestionScope
    primary_position_tag: str
    domain_tag: QuestionDomain
    review_status: QuestionReviewStatus
    applicable_positions: List[ApplicablePositionResponse] = Field(default_factory=list)
    difficulty: str
    question: str
    reference_answer: Optional[str]
    key_points: Optional[List[str]] = None
    tags: Optional[List[str]] = None
    source: str
    use_count: int
    is_active: bool
    has_embedding: bool = Field(False, description="是否已向量化")
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class QuestionBankRetrievedItem(BaseModel):
    """检索返回的题目"""
    id: int
    category: str
    position_tag: str
    difficulty: str
    question: str
    reference_answer: Optional[str]
    key_points: Optional[List[str]] = None
    similarity: float
    source: str = "from_bank"
    vector_score: Optional[float] = None
    vector_rank: Optional[int] = None
    lexical_score: Optional[float] = None
    lexical_rank: Optional[int] = None
    rrf_score: Optional[float] = None
    final_score: float
    match_reasons: List[str] = Field(default_factory=list)
    retrieval_mode: Literal["vector", "hybrid"]
    selection_tier: Literal["primary", "compatible", "domain_shared", "general"] = "primary"
    scope: QuestionScope = "position_specific"
    primary_position_tag: Optional[str] = None
    domain_tag: QuestionDomain = "general"
    review_status: QuestionReviewStatus = "pending"


# ── 去重相关 ───────────────────────────────────────────────────────────

class QuestionBankCheckDuplicateRequest(BaseModel):
    """单题重复检查请求"""
    question: str = Field(..., min_length=1, description="要检查的题面文本")


class DedupGroupDecision(BaseModel):
    """单个去重组的决策"""
    keep_id: int
    remove_ids: list[int] = Field(..., min_length=1)


class QuestionBankDedupExecuteRequest(BaseModel):
    """执行去重请求"""
    groups: list[DedupGroupDecision] = Field(..., min_length=1)


class DedupSkippedItem(BaseModel):
    """被跳过的题目信息"""
    index: int
    question: str
    reason: str  # "exact_match" | "internal_duplicate" | "semantic_similarity"
    duplicate_of_id: Optional[int] = None
    similar_to: Optional[str] = None


class DedupGroupItem(BaseModel):
    """去重组中的单个题目"""
    id: int
    question: str
    use_count: int
    is_active: bool
    created_at: Optional[str] = None
    category: str
    position_tag: str
    difficulty: str
    similarity: Optional[float] = None


class DedupGroup(BaseModel):
    """一个去重组"""
    group_id: int
    match_type: str  # "exact" | "semantic"
    items: list[DedupGroupItem]
    keep_suggestion_id: int
    remove_suggestion_ids: list[int]
