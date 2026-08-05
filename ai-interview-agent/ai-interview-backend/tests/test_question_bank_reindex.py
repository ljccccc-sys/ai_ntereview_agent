from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.services.backoffice.question_bank_service import QuestionBankService


class _FakeSession:
    def __init__(self):
        self.commits = 0

    async def commit(self):
        self.commits += 1


class _FakeResult:
    def __init__(self, values):
        self.values = values

    def scalars(self):
        return self

    def all(self):
        return self.values


class _FakeSessionContext(_FakeSession):
    def __init__(self, values):
        super().__init__()
        self.values = values

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def execute(self, _statement):
        return _FakeResult(self.values)


class _FakeSessionFactory:
    def __init__(self, sessions):
        self.sessions = iter(sessions)

    def __call__(self):
        return next(self.sessions)


@pytest.mark.asyncio
async def test_embedding_rebuild_refreshes_search_metadata(monkeypatch):
    question = SimpleNamespace(
        position_tag="python_backend",
        category="technical",
        difficulty="medium",
        question="Explain the Python event loop",
        reference_answer="It schedules coroutine execution.",
        tags=["asyncio"],
        key_points=["coroutines"],
        embedding=None,
        embedding_text=None,
        search_text="stale",
        embedding_version="old-model",
    )
    session = _FakeSession()

    async def fake_embed_texts(texts):
        assert texts == [
            "Explain the Python event loop\n\n"
            "参考答案：It schedules coroutine execution."
        ]
        return [[0.25, 0.75]]

    monkeypatch.setattr(
        "app.services.backoffice.question_bank_service.embed_texts",
        fake_embed_texts,
    )

    count = await QuestionBankService._embed_rows(session, [question])

    assert count == 1
    assert session.commits == 1
    assert question.embedding == [0.25, 0.75]
    assert question.embedding_version == settings.KNOWLEDGE_EMBEDDING_MODEL
    assert "python_backend" not in question.search_text
    assert "technical" not in question.search_text
    assert "asyncio" in question.search_text
    assert "coroutines" in question.search_text


def test_full_reindex_uses_one_event_loop_and_batches(monkeypatch):
    ids = list(range(1, 102))
    batches = [ids[:50], ids[50:100], ids[100:]]
    sessions = _FakeSessionFactory([
        _FakeSessionContext(ids),
        *[
            _FakeSessionContext([SimpleNamespace(id=item) for item in batch])
            for batch in batches
        ],
    ])
    embedded_batches = []

    async def fake_embed_rows(_db, rows):
        embedded_batches.append([row.id for row in rows])
        return len(rows)

    monkeypatch.setattr("app.db.base.get_session_local", lambda: sessions)
    monkeypatch.setattr(
        QuestionBankService,
        "_embed_rows",
        staticmethod(fake_embed_rows),
    )

    result = QuestionBankService.reindex_all_sync()

    assert result == {"total_reindexed": 101}
    assert embedded_batches == batches
