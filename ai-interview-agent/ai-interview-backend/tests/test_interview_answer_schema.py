from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.client.interview import ANSWER_MAX_LENGTH, AnswerSubmit


def test_answer_submit_accepts_large_code_answer():
    payload = AnswerSubmit(
        question_index=0,
        answer="x" * ANSWER_MAX_LENGTH,
        idempotency_key=uuid4(),
    )

    assert len(payload.answer) == ANSWER_MAX_LENGTH


def test_answer_submit_rejects_answer_over_limit():
    with pytest.raises(ValidationError, match="at most 20000 characters"):
        AnswerSubmit(
            question_index=0,
            answer="x" * (ANSWER_MAX_LENGTH + 1),
            idempotency_key=uuid4(),
        )
