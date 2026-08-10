from typing import Optional, Dict, Any
from pydantic import Field
from ..base import BaseSchema


class ResumeUploadResponse(BaseSchema):
    resume_id: int
    task_id: int
    status: str
    status_url: str
    message: str


class ResumeDetail(BaseSchema):
    resume_id: int
    status: str
    file_name: Optional[str] = None
    target_position: Optional[str] = None
    parsed_content: Optional[Dict[str, Any]] = None
    analysis: Optional[Dict[str, Any]] = None
    progress: int = 0
    stage: str = "pending"
    retry_count: int = 0
    error_message: Optional[str] = None
    created_at: Optional[str] = None


class ResumeTaskStatus(BaseSchema):
    resume_id: int
    task_id: int
    status: str
    progress: int
    stage: str
    retry_count: int
    error_message: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None
