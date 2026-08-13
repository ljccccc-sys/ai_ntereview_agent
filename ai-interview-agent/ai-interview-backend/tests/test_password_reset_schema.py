import pytest
from pydantic import ValidationError

from app.schemas.client.auth import ResetPassword


def test_password_reset_accepts_matching_strong_passwords():
    payload = ResetPassword(
        reset_token="token",
        new_password="Valid123!",
        confirm_password="Valid123!",
    )

    assert payload.new_password == "Valid123!"


def test_password_reset_rejects_mismatched_passwords():
    with pytest.raises(ValidationError, match="确认密码与新密码不一致"):
        ResetPassword(
            reset_token="token",
            new_password="Valid123!",
            confirm_password="Other123!",
        )


def test_password_reset_rejects_weak_passwords():
    with pytest.raises(ValidationError, match="密码至少8个字符"):
        ResetPassword(
            reset_token="token",
            new_password="weak",
            confirm_password="weak",
        )
