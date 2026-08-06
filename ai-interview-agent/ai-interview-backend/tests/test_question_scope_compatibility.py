from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.api.backoffice.v1.question_bank import _to_response
from app.core.config import settings
from app.models.question_bank import QuestionApplicablePosition, QuestionBank
from app.schemas.backoffice.question_bank import QuestionBankCreate
from app.services.common.question_scope import (
    infer_domain_tag,
    max_ai_questions,
    normalize_applicable_positions,
    normalize_scope_fields,
    resolve_selection_tier,
)
from app.services.backoffice.question_bank_service import QuestionBankService
from scripts.generate_question_scope_suggestions import suggest_scope


def test_legacy_create_payload_remains_valid_and_gets_safe_defaults():
    payload = QuestionBankCreate(
        category="technical",
        position_tag="python_backend",
        difficulty="medium",
        question="Explain database transactions",
    )

    normalized = normalize_scope_fields(payload.model_dump())

    assert normalized["primary_position_tag"] == "python_backend"
    assert normalized["scope"] == "position_specific"
    assert normalized["domain_tag"] == "backend"
    assert normalized["review_status"] == "pending"


def test_applicable_positions_have_exactly_one_primary():
    positions = normalize_applicable_positions(
        [
            {"position_tag": "java_backend", "applicability": "primary"},
            {"position_tag": "fullstack", "applicability": "compatible"},
            {"position_tag": "fullstack", "applicability": "compatible"},
        ],
        primary_position_tag="python_backend",
    )

    assert positions == [
        {"position_tag": "fullstack", "applicability": "compatible"},
        {"position_tag": "java_backend", "applicability": "compatible"},
        {"position_tag": "python_backend", "applicability": "primary"},
    ]


@pytest.mark.asyncio
async def test_replacing_primary_demotes_old_row_before_promoting_new_one():
    class FakeSession:
        def __init__(self):
            self.flushes = 0

        async def flush(self):
            self.flushes += 1

    question = QuestionBank(
        position_tag="python_backend",
        primary_position_tag="java_backend",
    )
    question.applicable_positions = [
        QuestionApplicablePosition(
            position_tag="python_backend",
            applicability="primary",
        ),
        QuestionApplicablePosition(
            position_tag="fullstack",
            applicability="compatible",
        ),
    ]
    db = FakeSession()

    await QuestionBankService._replace_applicable_positions(
        db,
        question,
        [{"position_tag": "fullstack", "applicability": "compatible"}],
        created_by=9,
    )

    assert db.flushes == 1
    assert sorted(
        (item.position_tag, item.applicability)
        for item in question.applicable_positions
    ) == [
        ("fullstack", "compatible"),
        ("java_backend", "primary"),
    ]


def test_model_and_api_read_pre_migration_nulls_through_legacy_fields():
    question = QuestionBank(
        id=7,
        category="technical",
        position_tag="java_backend",
        primary_position_tag=None,
        scope=None,
        domain_tag=None,
        review_status=None,
        difficulty="hard",
        question="What is the JVM memory model?",
        source="manual",
        use_count=0,
        is_active=True,
    )
    question.embedding = None
    question.created_at = datetime(2026, 8, 5, tzinfo=UTC)
    question.updated_at = question.created_at

    response = _to_response(question)

    assert question.effective_primary_position_tag == "java_backend"
    assert response["primary_position_tag"] == "java_backend"
    assert response["scope"] == "position_specific"
    assert response["domain_tag"] == "general"
    assert response["review_status"] == "pending"
    assert response["applicable_positions"][0]["applicability"] == "primary"


def test_domain_inference_does_not_change_question_scope():
    assert infer_domain_tag("vue_frontend") == "frontend"
    assert infer_domain_tag("ai_application") == "ai"
    assert infer_domain_tag("fullstack") == "general"
    assert normalize_scope_fields({"position_tag": "vue_frontend"})["scope"] == "position_specific"
    assert normalize_scope_fields({
        "position_tag": "python_backend",
        "scope": "general",
    })["domain_tag"] == "general"


def test_suggestion_generator_is_review_only_and_conservative():
    database_question = SimpleNamespace(
        id=1,
        question="MySQL 事务有哪些隔离级别？",
        tags=["database", "事务"],
        position_tag="python_backend",
        category="technical",
    )
    asyncio_question = SimpleNamespace(
        id=2,
        question="Explain asyncio scheduling",
        tags=["asyncio"],
        position_tag="python_backend",
        category="technical",
    )

    suggestion = suggest_scope(database_question)

    assert suggestion["suggested_scope"] == "domain_shared"
    assert "java_backend" in suggestion["suggested_applicable_positions"]
    assert suggest_scope(asyncio_question) is None


def test_rollout_switch_keeps_formal_selection_in_legacy_mode():
    assert settings.QUESTION_SCOPE_MODE == "legacy"
    assert settings.AI_QUESTION_FALLBACK_ENABLED is True
    assert settings.AI_QUESTION_MAX_RATIO == 0.1


def test_ai_question_limit_is_one_per_interview_and_can_be_disabled():
    assert max_ai_questions(5, 0.1) == 1
    assert max_ai_questions(10, 0.1) == 1
    assert max_ai_questions(5, 0.0) == 0
    assert max_ai_questions(5, 0.1, enabled=False) == 0


def test_selection_tier_prefers_primary_then_reviewed_expansion():
    base = {
        "id": 10,
        "position_tag": "java_backend",
        "primary_position_tag": "java_backend",
        "scope": "domain_shared",
        "domain_tag": "backend",
    }
    assert resolve_selection_tier(
        base,
        position_tag="java_backend",
        position_domain="backend",
    ) == "primary"
    assert resolve_selection_tier(
        base,
        position_tag="python_backend",
        position_domain="backend",
        compatible_ids={10},
    ) == "compatible"
    assert resolve_selection_tier(
        base,
        position_tag="python_backend",
        position_domain="backend",
    ) == "domain_shared"
