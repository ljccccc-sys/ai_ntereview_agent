from app.route.route import _sanitize_validation_errors


def test_validation_errors_do_not_expose_submitted_answer():
    errors = _sanitize_validation_errors([
        {
            "type": "string_too_long",
            "loc": ("body", "answer"),
            "msg": "String should have at most 20000 characters",
            "input": "candidate private answer",
            "ctx": {"max_length": 20000},
            "url": "https://errors.pydantic.dev/example",
        }
    ])

    assert errors == [
        {
            "type": "string_too_long",
            "loc": ("body", "answer"),
            "msg": "String should have at most 20000 characters",
            "ctx": {"max_length": 20000},
        }
    ]
