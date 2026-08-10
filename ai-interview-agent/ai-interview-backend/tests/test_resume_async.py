from pathlib import Path
from io import BytesIO
from types import SimpleNamespace

import pytest

import app.services.client.resume_service as resume_service_module
from app.services.client.resume_service import ResumeService
from app.api.client.v1 import resume as resume_api
from fastapi import UploadFile
from app.exceptions.http_exceptions import ServerError


class FakeDb:
    def __init__(self):
        self.added = None
        self.commits = 0

    def add(self, value):
        self.added = value

    async def commit(self):
        self.commits += 1

    async def refresh(self, value):
        value.id = value.id or 42

    async def rollback(self):
        pass


@pytest.mark.asyncio
async def test_upload_persists_and_enqueues_without_parsing(tmp_path, monkeypatch):
    db = FakeDb()
    enqueue_calls = []

    monkeypatch.setattr(resume_service_module, "UPLOAD_DIR", str(tmp_path))

    from app.schedule.jobs.resume_tasks import parse_resume_task
    monkeypatch.setattr(
        parse_resume_task,
        "apply_async",
        lambda args, task_id: enqueue_calls.append((args, task_id)) or SimpleNamespace(id=task_id),
    )

    result = await ResumeService.create_and_enqueue(
        db=db,
        user_id=7,
        file_content=b"%PDF-1.4 test",
        file_name="../unsafe-name.pdf",
        target_position="Python backend",
    )

    assert result == {
        "resume_id": 42,
        "task_id": 42,
        "status": "queued",
        "status_url": "/api/v1/resumes/42/status",
        "message": "简历已上传，正在异步解析",
    }
    assert enqueue_calls[0][0] == [42]
    assert len(enqueue_calls[0][1]) == 32
    assert db.added.file_name == "../unsafe-name.pdf"
    assert db.added.file_url != str(tmp_path / "7_../unsafe-name.pdf")
    assert Path(db.added.file_url).parent == tmp_path
    assert db.added.celery_task_id == enqueue_calls[0][1]
    assert db.commits == 2


@pytest.mark.asyncio
async def test_status_returns_only_durable_task_fields():
    resume = SimpleNamespace(
        id=9,
        status="retrying",
        progress=25,
        stage="retrying",
        retry_count=2,
        error_message="temporary",
        created_at=None,
        updated_at=None,
        started_at=None,
        completed_at=None,
    )

    class Result:
        def scalar_one_or_none(self):
            return resume

    class StatusDb:
        async def execute(self, _query):
            return Result()

    result = await ResumeService.get_status(StatusDb(), resume_id=9, user_id=3)

    assert result["task_id"] == 9
    assert result["status"] == "retrying"
    assert result["retry_count"] == 2
    assert "parsed_content" not in result


@pytest.mark.asyncio
async def test_enqueue_failure_is_persisted_as_terminal_failure(tmp_path, monkeypatch):
    db = FakeDb()
    monkeypatch.setattr(resume_service_module, "UPLOAD_DIR", str(tmp_path))

    from app.schedule.jobs.resume_tasks import parse_resume_task

    def fail_enqueue(**_kwargs):
        raise ConnectionError("broker unavailable")

    monkeypatch.setattr(parse_resume_task, "apply_async", fail_enqueue)

    with pytest.raises(ServerError):
        await ResumeService.create_and_enqueue(
            db=db,
            user_id=7,
            file_content=b"%PDF-1.4 test",
            file_name="resume.pdf",
            target_position="Python backend",
        )

    assert db.added.status == "failed"
    assert db.added.stage == "enqueue_failed"
    assert db.added.progress == 100
    assert db.added.completed_at is not None


@pytest.mark.asyncio
async def test_upload_endpoint_returns_202_with_task_contract(monkeypatch):
    expected = {
        "resume_id": 12,
        "task_id": 12,
        "status": "queued",
        "status_url": "/api/v1/resumes/12/status",
    }

    async def fake_enqueue(**_kwargs):
        return expected

    monkeypatch.setattr(resume_api.resume_service, "create_and_enqueue", fake_enqueue)
    response = await resume_api.upload_resume(
        file=UploadFile(filename="resume.pdf", file=BytesIO(b"%PDF")),
        target_position="Python backend",
        current_user=SimpleNamespace(id=3),
        db=SimpleNamespace(),
    )

    assert response.status_code == 202
    assert b'"task_id":12' in response.body
